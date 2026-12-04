/**
 * O pagamento simulado na *sandbox* do facilitador, para o guião da compra real
 * (KAM-297). Corre **dentro** do Pod do `pay` em `staging`, pelo lançador dele:
 *
 * ```text
 * node services/pay/src/sandbox.ts pagar --loja <tenant> [--cobranca <charge>]
 * node services/pay/src/sandbox.ts cancelamento --loja <tenant>
 * ```
 *
 * Quem o chama é o `python -m compra_real pagar` e `… cancelamento`, por
 * `kubectl exec` (`tools/compra_real/cluster.py`). Vive aqui, e não no guião,
 * por três razões: a chave da *sandbox* só existe no ambiente deste Pod (vem do
 * Secret do nó pelo lançador, e nunca sai dele); a saída de rede para a
 * *sandbox* é a deste serviço (`egress.yaml`); e a leitura da cobrança é a do
 * papel do serviço, sob RLS, com o SQL do `sql.ts`.
 *
 * ## As duas recusas, antes de abrir ligação
 *
 * `KAMBA_ENV` tem de ser `staging`, e a base do facilitador
 * (`KAMBA_PAY_PROXYPAY_BASE`) tem de ser exactamente a *sandbox*, em HTTPS. Uma
 * ou outra falha recusa **antes** de se criar a ligação à base ou ao
 * facilitador: as dependências constroem-se só depois das duas.
 *
 * ## O pedido, e o estado de cada peça
 *
 * `POST /payments` com `reference_id` (inteiro) e `amount` (texto `decimal2`),
 * só no anfitrião da *sandbox*. A existência do pagamento simulado é
 * **CONFIRMADA** (E2 §1); a forma do pedido é **INDÍCIO** (documentação pública
 * da v2, lida a 2026-12-04; resposta 200 documentada) até a primeira corrida
 * com a chave a mostrar a medida.
 *
 * ## `cancelamento`: a rota do `cancelCharge`, medida
 *
 Cria duas referências de 1,00 Kz pelo `createCharge` do adaptador, com
 * `chargeId` que não são de cobrança nenhuma da base. A de **controlo** paga-se:
 * prova que o pedido do pagamento tem a forma que a *sandbox* aceita. A outra
 * cancela-se pelo `cancelCharge`, cancela-se **outra vez** (o segundo `DELETE`
 * mede o que o 404 quer dizer) e tenta pagar-se. Os pagamentos aceites tiram-se
 * da fila no fim (`DELETE /payments/{id}`), para não ficarem órfãos. Nada disto
 * toca na base.
 *
 * ## O que sai: só o *logger*, com `outcome` de vocabulário fechado
 *
 * O comando corre num serviço, e o `log_policy` (KAM-068) não lhe deixa outro
 * caminho até ao `stdout` senão o *logger*. Por isso o desfecho sai em linhas do
 * *logger*, cada uma com um `outcome` deste vocabulário (`outcomes`):
 *
 * ```text
 * sandbox_cobranca_<estado>                o estado da cobrança paga (pagar)
 * sandbox_<metodo>_<rota>_<estado|sem_resposta>   um por pedido, pela ordem
 * sandbox_pagar_aceite | _recusado | _ja_na_fila   o desfecho do pagar
 * sandbox_fila_limpa | _por_limpar         os pagamentos da medição, tirados da fila
 * sandbox_cancelamento_verificado | _sem_controlo | _delete_falhou
 *                      | _nao_cancela | _por_verificar   o desfecho do cancelamento
 * sandbox_recusado_<motivo>                a recusa, sem pedido nenhum
 * sandbox_falhou                           o resto, com a classe no error_code
 * ```
 *
 * A rota leva só as palavras do caminho (`/references/{id}` dá `references`),
 * e o *logger* recusa um valor com mais de seis algarismos: a chave, a
 * referência e o corpo da resposta não têm por onde sair. Saída 0 quando o
 * desfecho é o esperado, 1 quando não, 2 recusado.
 */

import { randomUUID } from "node:crypto";
import { resolve } from "node:path";

import { instalar } from "@kamba/core-ts/logger";
import * as pagamentos from "@kamba/core-ts/pagamentos";

import type { TransaccaoDeTenant } from "./emissao.ts";
import { SERVICE } from "./meta.ts";
import { SQL_COBRANCA_POR_ID, SQL_COBRANCAS_PAGAVEIS, SQL_CONTA_DA_LOJA } from "./sql.ts";

const { proxypay } = pagamentos;

/** O anfitrião da *sandbox* (CONFIRMADO, E2 §1.2; o mesmo do `rps.ts`). */
export const ANFITRIAO_DA_SANDBOX = "api.sandbox.proxypay.co.ao";
export const BASE_DA_SANDBOX = `https://${ANFITRIAO_DA_SANDBOX}`;
/** O único ambiente em que o comando corre. */
export const AMBIENTE_DA_SANDBOX = "staging";

/** O montante da referência do `cancelamento`: 1,00 Kz. */
export const VALOR_DO_CANCELAMENTO: pagamentos.Minor = 100n;
/** A validade da referência do `cancelamento`: uma hora, que é muito mais do que a medição dura. */
export const VALIDADE_DO_CANCELAMENTO_MS = 60 * 60_000;

/** Porque se recusou: a última palavra do `outcome` `sandbox_recusado_<motivo>`. */
export type MotivoDaRecusa =
  | "fora_de_staging"
  | "fora_da_sandbox"
  | "argumentos"
  | "sem_conta"
  | "chave_vazia"
  | "nenhuma_pagavel"
  | "varias_pagaveis"
  | "cobranca_nao_se_ve"
  | "sem_referencia"
  | "referencia_ilegivel";

/** Uma recusa: o comando não fez pedido nenhum. Saída 2. */
export class SandboxRecusada extends Error {
  readonly motivo: MotivoDaRecusa;
  constructor(motivo: MotivoDaRecusa, mensagem: string) {
    super(mensagem);
    this.name = "SandboxRecusada";
    this.motivo = motivo;
  }
}

export type DependenciasDaSandbox = {
  readonly transaccao: TransaccaoDeTenant;
  readonly chaves: pagamentos.proxypay.ResolverDeChave;
  readonly transporte: pagamentos.proxypay.Transporte;
  readonly agora?: () => number;
  readonly gerarId?: () => string;
};

/** Um pedido feito: o `outcomeDoPedido` dá a linha dele. */
export type PedidoFeito = {
  readonly metodo: string;
  readonly rota: string;
  /** O estado HTTP, ou `null` quando a resposta não chegou. */
  readonly estado: number | null;
};

export type Desfecho = {
  readonly saida: 0 | 1;
  readonly linha: Record<string, unknown>;
};

/**
 * As duas recusas. Devolve a base que o comando usa, que é sempre a da
 * *sandbox*, escrita aqui e não copiada do ambiente.
 */
export function exigirSandboxDeStaging(env: Readonly<Record<string, string | undefined>>): string {
  const ambiente = env.KAMBA_ENV?.trim() ?? "";
  if (ambiente !== AMBIENTE_DA_SANDBOX) {
    throw new SandboxRecusada("fora_de_staging", `o pagamento simulado so corre em ${AMBIENTE_DA_SANDBOX}`);
  }
  const bruta = env.KAMBA_PAY_PROXYPAY_BASE?.trim() ?? "";
  let url: URL | undefined;
  try {
    url = new URL(bruta);
  } catch {
    url = undefined;
  }
  const soOAnfitriao =
    url !== undefined &&
    url.protocol === "https:" &&
    url.hostname === ANFITRIAO_DA_SANDBOX &&
    url.port === "" &&
    url.username === "" &&
    url.password === "" &&
    (url.pathname === "/" || url.pathname === "") &&
    url.search === "" &&
    url.hash === "";
  if (!soOAnfitriao) {
    throw new SandboxRecusada("fora_da_sandbox", `a base do facilitador nao e a sandbox (${BASE_DA_SANDBOX})`);
  }
  return BASE_DA_SANDBOX;
}

/** A rota sem os números: a referência e os ids não saem na linha. */
export function rotaSemNumeros(url: string): string {
  let caminho: string;
  try {
    caminho = new URL(url).pathname;
  } catch {
    caminho = "?";
  }
  return caminho.replace(/\/[0-9]+(?=\/|$)/g, "/{id}");
}

/** O transporte que regista cada pedido, sem corpo nem cabeçalhos. */
export function transporteQueRegista(
  transporte: pagamentos.proxypay.Transporte,
  registo: PedidoFeito[],
): pagamentos.proxypay.Transporte {
  return async (pedido) => {
    const rota = rotaSemNumeros(pedido.url);
    try {
      const resposta = await transporte(pedido);
      registo.push({ metodo: pedido.metodo, rota, estado: resposta.estado });
      return resposta;
    } catch (erro) {
      registo.push({ metodo: pedido.metodo, rota, estado: null });
      throw erro;
    }
  };
}

type Conta = { readonly accountId: string; readonly credenciaisRef: string };

async function _contaDaLoja(deps: DependenciasDaSandbox, loja: string): Promise<Conta> {
  const linha = await deps.transaccao(loja, async (bd) =>
    (
      await bd.query(SQL_CONTA_DA_LOJA, [loja, proxypay.ID_PROXYPAY_RPS, [...pagamentos.ESTADOS_QUE_OCUPAM]])
    ).rows[0],
  );
  if (linha === undefined || typeof linha.credenciais_ref !== "string") {
    throw new SandboxRecusada("sem_conta", "a loja nao tem conta do facilitador que possa cobrar");
  }
  return { accountId: String(linha.id), credenciaisRef: linha.credenciais_ref };
}

async function _chave(deps: DependenciasDaSandbox, conta: Conta): Promise<string> {
  const chave = await deps.chaves(conta.credenciaisRef);
  if (!proxypay.chaveUtilizavel(chave)) {
    throw new SandboxRecusada("chave_vazia", "a chave da sandbox esta vazia no cofre do no");
  }
  return chave;
}

/** `POST /payments`. Devolve o estado HTTP; o corpo não se lê. */
async function _pagar(
  base: string,
  transporte: pagamentos.proxypay.Transporte,
  chave: string,
  referencia: string,
  valor: pagamentos.Minor,
): Promise<number | null> {
  if (!/^[0-9]{1,9}$/.test(referencia)) {
    throw new SandboxRecusada("referencia_ilegivel", "a referencia nao e um numero de ate nove algarismos");
  }
  try {
    const resposta = await transporte({
      metodo: "POST",
      url: `${base}/payments`,
      cabecalhos: { Authorization: `Token ${chave}`, Accept: proxypay.ACEITA_V2, "Content-Type": "application/json" },
      corpo: JSON.stringify({ reference_id: Number(referencia), amount: pagamentos.minorParaDecimal2(valor) }),
    });
    return resposta.estado;
  } catch {
    return null;
  }
}

function _aceite(estado: number | null): boolean {
  return estado !== null && estado >= 200 && estado < 300;
}

/** O adaptador desta corrida, sobre a conta da loja, a chave já lida e o transporte que regista. */
function _rpsDaSandbox(
  base: string,
  deps: DependenciasDaSandbox,
  conta: Conta,
  chave: string,
  transporte: pagamentos.proxypay.Transporte,
): { readonly rps: pagamentos.proxypay.ProxyPayRps; readonly segredos: pagamentos.AccountSecrets } {
  const segredos: pagamentos.AccountSecrets = { accountId: conta.accountId, credenciaisRef: conta.credenciaisRef };
  const rps = new proxypay.ProxyPayRps({
    base,
    transporte,
    contas: { conta: async (id) => (id === conta.accountId ? { segredos, entidade: "" } : undefined) },
    chaves: async () => chave,
    referencias: new proxypay.ReferenciasEmMemoria(),
    ...(deps.agora === undefined ? {} : { agora: deps.agora }),
  });
  return { rps, segredos };
}

/**
 * Paga a cobrança pagável da loja, ou a que `--cobranca` nomeia. Com o nome, a
 * cobrança paga-se seja qual for o estado, e é a *sandbox* que diz se aceita.
 *
 * **Antes de pagar, lê a fila** (`GET /payments`): se já lá está um pagamento
 * desta referência, não paga outra vez. É o caso de um `POST /payments` aceite
 * cuja resposta se perdeu no prazo, a que o operador responde a repetir; sem
 * isto, a mesma referência levava dois pagamentos.
 */
export async function pagar(
  base: string,
  deps: DependenciasDaSandbox,
  loja: string,
  cobranca: string | undefined,
): Promise<Desfecho> {
  const agora = (deps.agora ?? Date.now)();
  const conta = await _contaDaLoja(deps, loja);
  const linhas = await deps.transaccao(loja, async (bd) =>
    cobranca === undefined
      ? (await bd.query(SQL_COBRANCAS_PAGAVEIS, [loja, proxypay.ID_PROXYPAY_RPS, new Date(agora).toISOString()])).rows
      : (await bd.query(SQL_COBRANCA_POR_ID, [cobranca])).rows,
  );
  if (linhas.length !== 1) {
    if (cobranca !== undefined) throw new SandboxRecusada("cobranca_nao_se_ve", "a cobranca nomeada nao se ve nesta loja");
    throw linhas.length === 0
      ? new SandboxRecusada("nenhuma_pagavel", "a loja nao tem cobranca pagavel")
      : new SandboxRecusada("varias_pagaveis", "a loja tem mais de uma cobranca pagavel: diga --cobranca");
  }
  const [linha] = linhas as [Record<string, unknown>];
  if (linha.referencia === null || linha.referencia === undefined) {
    throw new SandboxRecusada("sem_referencia", "a cobranca ainda nao tem referencia");
  }
  const referencia = String(linha.referencia);
  const chave = await _chave(deps, conta);
  const registo: PedidoFeito[] = [];
  const transporte = transporteQueRegista(deps.transporte, registo);
  const { rps, segredos } = _rpsDaSandbox(base, deps, conta, chave, transporte);
  const naFila = (await rps.pagamentosPorReconhecer(segredos)).some((p) => p.referencia === referencia);
  const estado = naFila ? null : await _pagar(base, transporte, chave, referencia, BigInt(String(linha.amount_minor)));
  return {
    saida: _aceite(estado) ? 0 : 1,
    linha: {
      modo: "pagar",
      estado_da_cobranca: String(linha.estado),
      pedidos: registo,
      pagamento_aceite: _aceite(estado),
      ja_na_fila: naFila,
    },
  };
}

/** Um `cancelCharge`; `ok` quando o adaptador o deu por feito. */
async function _cancelar(rps: pagamentos.proxypay.ProxyPayRps, chargeId: string): Promise<boolean> {
  try {
    await rps.cancelCharge({ providerId: rps.id, providerChargeId: chargeId });
    return true;
  } catch {
    return false;
  }
}

/** Uma referência de 1,00 Kz desta medição, com um `chargeId` que não é de cobrança nenhuma da base. */
async function _referencia(
  rps: pagamentos.proxypay.ProxyPayRps,
  deps: DependenciasDaSandbox,
  loja: string,
  conta: Conta,
): Promise<{ readonly chargeId: string; readonly referencia: string }> {
  const agora = deps.agora ?? Date.now;
  const chargeId = (deps.gerarId ?? randomUUID)();
  const criada = await rps.createCharge({
    chargeId,
    tenantId: loja,
    accountId: conta.accountId,
    numeroPublico: "KAM-297",
    amount: VALOR_DO_CANCELAMENTO,
    currency: "AOA",
    metodo: "referencia",
    validUntil: new Date(agora() + VALIDADE_DO_CANCELAMENTO_MS).toISOString(),
    customFields: { charge: chargeId },
  });
  if (criada.kind !== "referencia") throw new Error("o adaptador nao devolveu uma referencia");
  return { chargeId, referencia: criada.referencia };
}

/**
 * Tira da fila da *sandbox* os pagamentos destas referências (`DELETE
 * /payments/{id}`): não são de cobrança nenhuma da base, e ficavam lá como
 * órfãos que a reconciliação alerta. `true` quando os encontrou todos.
 */
async function _limparDaFila(
  rps: pagamentos.proxypay.ProxyPayRps,
  segredos: pagamentos.AccountSecrets,
  referencias: readonly string[],
): Promise<boolean> {
  try {
    const nossos = (await rps.pagamentosPorReconhecer(segredos)).filter((p) => referencias.includes(p.referencia));
    for (const p of nossos) await rps.acknowledge(segredos, p.id);
    return new Set(nossos.map((p) => p.referencia)).size === referencias.length;
  } catch {
    return false;
  }
}

/** O desfecho do `cancelamento`: só `verificado` conta como a rota medida. */
export type FimDoCancelamento =
  | "verificado"
  | "sem_controlo"
  | "delete_falhou"
  | "nao_cancela"
  | "por_verificar";

/**
 * A rota do `cancelCharge`, medida com **controlo positivo**. Duas referências
 * de 1,00 Kz: a de controlo paga-se, e prova que o `POST /payments` tem a forma
 * que a *sandbox* aceita; a outra cancela-se, cancela-se outra vez (o segundo
 * `DELETE` é o que decide a regra do 404 do `rps.ts`) e tenta pagar-se.
 *
 * Sem o controlo, uma forma errada do pedido (400, 401, 415, 422) recusava o
 * pagamento da referência cancelada pela razão errada, e a rota dava-se por
 * medida. Com o primeiro `DELETE` falhado não se paga: não se mede nada, e
 * ficava um órfão. Os pagamentos aceites tiram-se da fila no fim.
 */
export async function cancelamento(base: string, deps: DependenciasDaSandbox, loja: string): Promise<Desfecho> {
  const conta = await _contaDaLoja(deps, loja);
  const chave = await _chave(deps, conta);
  const registo: PedidoFeito[] = [];
  const transporte = transporteQueRegista(deps.transporte, registo);
  const { rps, segredos } = _rpsDaSandbox(base, deps, conta, chave, transporte);
  const controlo = await _referencia(rps, deps, loja, conta);
  const alvo = await _referencia(rps, deps, loja, conta);
  const pagos: string[] = [];

  const pagamentoDoControlo = await _pagar(base, transporte, chave, controlo.referencia, VALOR_DO_CANCELAMENTO);
  if (_aceite(pagamentoDoControlo)) pagos.push(controlo.referencia);
  const cancelada = await _cancelar(rps, alvo.chargeId);
  await _cancelar(rps, alvo.chargeId);
  let fim: FimDoCancelamento;
  if (!_aceite(pagamentoDoControlo)) {
    fim = "sem_controlo";
  } else if (!cancelada) {
    fim = "delete_falhou";
  } else {
    const pagamentoDoAlvo = await _pagar(base, transporte, chave, alvo.referencia, VALOR_DO_CANCELAMENTO);
    if (_aceite(pagamentoDoAlvo)) pagos.push(alvo.referencia);
    fim = _aceite(pagamentoDoAlvo) ? "nao_cancela" : pagamentoDoAlvo === null ? "por_verificar" : "verificado";
  }
  const filaLimpa = pagos.length === 0 ? null : await _limparDaFila(rps, segredos, pagos);
  return {
    saida: fim === "verificado" ? 0 : 1,
    linha: { modo: "cancelamento", pedidos: registo, fim, fila_limpa: filaLimpa },
  };
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

function _argumentos(argv: readonly string[]): { modo: "pagar" | "cancelamento"; loja: string; cobranca?: string } {
  const [modo, ...resto] = argv;
  if (modo !== "pagar" && modo !== "cancelamento") {
    throw new SandboxRecusada("argumentos", "uso: sandbox.ts pagar|cancelamento --loja <uuid> [--cobranca <uuid>]");
  }
  const valores = new Map<string, string>();
  for (let i = 0; i < resto.length; i += 2) {
    const nome = resto[i];
    const valor = resto[i + 1];
    const aceites = modo === "pagar" ? ["--loja", "--cobranca"] : ["--loja"];
    if (nome === undefined || !aceites.includes(nome) || valor === undefined || !UUID.test(valor) || valores.has(nome)) {
      throw new SandboxRecusada("argumentos", `argumento invalido para ${modo}`);
    }
    valores.set(nome, valor);
  }
  const loja = valores.get("--loja");
  if (loja === undefined) throw new SandboxRecusada("argumentos", "falta a --loja");
  const cobranca = valores.get("--cobranca");
  return cobranca === undefined ? { modo, loja } : { modo, loja, cobranca };
}

/** A rota em palavras: `/references/{id}` dá `references`. */
function _rotaEmPalavras(rota: string): string {
  const palavras = rota.split("/").filter((p) => p !== "" && p !== "{id}");
  const juntas = palavras.join("_");
  return /^[a-z]+(?:_[a-z]+)*$/.test(juntas) ? juntas : "rota_desconhecida";
}

/** O `outcome` de um pedido feito. */
export function outcomeDoPedido(p: PedidoFeito): string {
  return `sandbox_${p.metodo.toLowerCase()}_${_rotaEmPalavras(p.rota)}_${p.estado ?? "sem_resposta"}`;
}

/** Os `outcome` de um desfecho, pela ordem em que saem. */
export function outcomes(linha: Desfecho["linha"]): string[] {
  const pedidos = (linha.pedidos as readonly PedidoFeito[]).map(outcomeDoPedido);
  if (linha.modo === "pagar") {
    const estado = String(linha.estado_da_cobranca);
    return [
      `sandbox_cobranca_${/^[a-z]+$/.test(estado) ? estado : "desconhecida"}`,
      ...pedidos,
      linha.pagamento_aceite === true
        ? "sandbox_pagar_aceite"
        : linha.ja_na_fila === true
          ? "sandbox_pagar_ja_na_fila"
          : "sandbox_pagar_recusado",
    ];
  }
  const fila = linha.fila_limpa === null ? [] : [linha.fila_limpa === true ? "sandbox_fila_limpa" : "sandbox_fila_por_limpar"];
  return [...pedidos, ...fila, `sandbox_cancelamento_${String(linha.fim)}`];
}

/** Por onde o comando escreve: o *logger* do serviço, e só o `outcome`. */
export type SaidaDoComando = {
  readonly info: (outcome: string) => void;
  readonly warn: (outcome: string) => void;
  readonly excepcao: (erro: unknown, outcome: string) => void;
};

/**
 * O comando inteiro. `criar` só se chama depois das recusas: é ele que abre as
 * ligações. Devolve a saída e escreve os `outcome` em `saida`.
 */
export async function principal(
  argv: readonly string[],
  env: Readonly<Record<string, string | undefined>>,
  criar: () => DependenciasDaSandbox,
  saida: SaidaDoComando,
): Promise<number> {
  try {
    const base = exigirSandboxDeStaging(env);
    const pedido = _argumentos(argv);
    const deps = criar();
    const desfecho =
      pedido.modo === "pagar"
        ? await pagar(base, deps, pedido.loja, pedido.cobranca)
        : await cancelamento(base, deps, pedido.loja);
    const todos = outcomes(desfecho.linha);
    for (const o of todos.slice(0, -1)) saida.info(o);
    (desfecho.saida === 0 ? saida.info : saida.warn)(todos[todos.length - 1] ?? "sandbox_falhou");
    return desfecho.saida;
  } catch (erro) {
    if (erro instanceof SandboxRecusada) {
      saida.warn(`sandbox_recusado_${erro.motivo}`);
      return 2;
    }
    saida.excepcao(erro, "sandbox_falhou");
    return 1;
  }
}

/* Ponto de entrada: as dependências reais, só quando este ficheiro é o processo. */
if (process.argv[1] !== undefined && import.meta.filename === resolve(process.argv[1])) {
  const { dependenciasReais } = await import("./sandbox_real.ts");
  const log = instalar(SERVICE);
  const fechar: Array<() => Promise<void>> = [];
  const saida = await principal(process.argv.slice(2), process.env, () => dependenciasReais(process.env, fechar), {
    info: (outcome) => log.info({ outcome }),
    warn: (outcome) => log.warn({ outcome }),
    excepcao: (erro, outcome) => log.excepcao(erro, outcome, { outcome }),
  });
  await Promise.allSettled(fechar.map((f) => f()));
  process.exit(saida);
}
