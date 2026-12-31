/**
 * A página «Conta bancária» do painel (KAM-402): para onde o cliente transfere.
 *
 *     GET   /painel/conta-bancaria            a conta que vale, e a mudança à espera
 *     POST  /painel/conta-bancaria            os dados novos; devolve um código
 *     POST  /painel/conta-bancaria/confirmar  o código que chegou por SMS
 *     POST  /painel/conta-bancaria/cancelar   a mudança à espera deixa de servir
 *
 * **Uma sessão do painel não chega para mudar a conta.** Quem entrasse com a sessão do dono punha o IBAN
 * dele na loja e recebia o dinheiro dos clientes. Por isso os dados novos ficam à espera, e só valem
 * quando o dono escreve o código à loja, do WhatsApp dele (`tls/dados_bancarios.py` do AGR e a
 * `conta_bancaria_confirmar` da revisão `0143`).
 *
 * **Quando o número do dono é o da loja, o código vai por SMS** e escreve-se aqui (KAM-616, decisão do fundador de
 * 2026-12-31): o WhatsApp de um número não escreve a si próprio. Quem diz se é esse o caso é a base
 * (`dono_no_numero_da_loja`), ao pedir e ao confirmar, e o SMS sai para o número com que o dono entra, nunca para um
 * que venha no pedido.
 *
 * O IBAN confere-se aqui e na base: a forma e os algarismos de controlo. Que a conta existe, e que é
 * da loja, ninguém o confere.
 *
 * Antes de a loja abrir não se pede a mudança: o assistente ainda não lê o que o dono escreve à loja, e o
 * código morria sem resposta. A página di-lo, e a `faixaDeReceber` diz-lhe nas outras que a loja ainda não
 * tem por onde receber (KAM-595).
 *
 * Sem a `KAMBA_COMPROVATIVO_DE_TRANSFERENCIA`, 404 em todas e o menu não mostra a página.
 */

import type { Context, Hono } from "hono";

import { HEX_DO_TELEFONE_NA_CHAVE } from "@kamba/core-ts/dono";
import { hmacDoCodigo, type Otp, type RepositorioDeOtp, type Telefone } from "@kamba/core-ts/inscricao";
import { ibanValido } from "@kamba/core-ts/kyc";
import { comTenant, type ClienteSql } from "@kamba/core-ts/tenant_guard";

import { PROCURAR_O_SMS, VALIDADE_DO_CODIGO } from "../procurar_o_sms.ts";
import type { MotivoDeErro, RotaDoPainel } from "./metricas.ts";
import { CONFIRMACOES_PARADAS, escapar, moldura, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { actor, corpoDaReentrada, html, json, nonce, type ContextoDoPainel, type Corpo, type OpcoesDoPainel } from "./rotas_comum.ts";
import { novoCodigo, resumoDoCodigo } from "./segunda_pessoa.ts";
import type { SessaoDoPainel } from "./sessao.ts";

export interface DadosDaConta {
  readonly banco: string;
  readonly titular: string;
  readonly iban: string;
}
export interface EstadoDaConta {
  /** `sem_conta`: a loja não tem a conta de transferências activa. `null`: tem, e faltam os dados. */
  readonly actual: DadosDaConta | "sem_conta" | null;
  /** `smsAte`: o código foi por SMS, e serve até aqui. `null`: escreve-se no WhatsApp. */
  readonly pedido: { readonly iban: string; readonly prazo: Date; readonly smsAte: Date | null } | null;
  /** O número do dono é o da loja, e o código vai por SMS (KAM-616). */
  readonly porSms: boolean;
  /** O dono tem um número que não é o da loja. Sem isso, o dela não lhe serve para escrever o código. */
  readonly foraDoNumeroDaLoja: boolean;
  /** O dono mudou de número há menos de um dia: até aqui a base recusa-lhe o código (`dono_recente`), que só serve uma hora. */
  readonly esperaAte: Date | null;
}
export interface ContaBancariaDoPainel {
  ler(tenantId: string): Promise<EstadoDaConta>;
  /** Com `codigo`, o dono escreve-o no WhatsApp. Sem ele, foi por SMS. */
  pedir(tenantId: string, casoId: string, dados: DadosDaConta): Promise<{ readonly codigo?: string } | "paradas" | "sem_conta" | "limite" | "sms_falhou">;
  confirmar(tenantId: string, casoId: string, codigo: string): Promise<DesfechoDoSms>;
  cancelar(tenantId: string): Promise<boolean>;
  /** O que a loja tem por onde receber. */
  porOndeRecebe(tenantId: string): Promise<PorOndeRecebe>;
}

/** O que a `conta_bancaria_confirmar_por_sms` responde. */
export type DesfechoDoSms = "aplicado" | "errado" | "invalido" | "paradas" | "dono_recente" | "sem_conta";

/** O que mandar o código por SMS pede. Sem isto, todos confirmam pelo WhatsApp. */
export interface SmsDaConta {
  /** O `Otp` do registo, com os contadores e o orçamento dele, sobre o repositório que lhe damos. */
  readonly otp: (repositorio: RepositorioDeOtp) => Pick<Otp, "enviar" | "podeEnviar" | "disponivel">;
  /** O número com que o dono entra hoje (`Registo.telefoneDoCaso`). */
  readonly telefoneDoCaso: (casoId: string) => Promise<Telefone | null>;
  /** A chave com que o `otp` faz o HMAC do código. */
  readonly chave: Uint8Array;
}

/** A conta manual, se ela já diz ao cliente para onde transferir, a do facilitador, e se este a suspendeu. */
export interface PorOndeRecebe {
  readonly manual: boolean;
  readonly transferencia: boolean;
  readonly facilitador: boolean;
  readonly suspensa: boolean;
}

export const SQL_CONTA_ACTUAL = `
  SELECT a.banco, a.titular, a.iban FROM platform.payment_accounts a
   WHERE a.tenant_id = $1 AND a.provider = 'manual' AND a.estado = 'ativo'
`;
export const SQL_POR_ONDE_RECEBE = `
  SELECT coalesce(bool_or(a.provider = 'manual' AND a.estado = 'ativo'), false) AS manual,
         coalesce(bool_or(a.provider = 'manual' AND a.estado = 'ativo' AND a.com_instrucoes), false) AS transferencia,
         coalesce(bool_or(a.provider = 'proxypay_rps' AND a.estado IN ('ativo', 'teste_sandbox_ok')), false) AS facilitador,
         coalesce(bool_or(a.provider = 'proxypay_rps' AND a.estado = 'suspenso'), false) AS suspensa
    FROM platform.payment_accounts a WHERE a.tenant_id = $1
`;
export const SQL_CONTA_PEDIDA = `
  SELECT r.iban, r.prazo, r.sms_prazo, r.id FROM platform.payment_account_changes r
   WHERE r.tenant_id = $1 AND r.aplicado_at IS NULL AND r.prazo > now()
`;
/** Numa loja nova o número do dono **é** o da loja: o registo não aceita outro. Só a troca dele grava aqui `true`. */
export const SQL_FORA_DO_NUMERO_DA_LOJA = `
  SELECT t.owner_channel_wa AS fora,
         CASE WHEN t.decidido_at > now() - interval '24 hours' THEN t.decidido_at + interval '24 hours' END AS espera_ate
    FROM platform.owner_phone_changes t
   WHERE t.tenant_id = $1 AND t.estado = 'feita' ORDER BY t.decidido_at DESC, t.change_id DESC LIMIT 1
`;
export const SQL_CONTA_PEDIR = "SELECT platform.conta_bancaria_pedir($1, $2, $3, $4) AS desfecho";
export const SQL_NO_NUMERO_DA_LOJA = "SELECT platform.dono_no_numero_da_loja() AS sim";
export const SQL_CONTA_SMS_GUARDAR = "SELECT platform.conta_bancaria_sms_guardar($1, $2) AS feito";
export const SQL_CONTA_CONFIRMAR_POR_SMS = "SELECT platform.conta_bancaria_confirmar_por_sms($1, $2) AS desfecho";
export const SQL_CONTA_CANCELAR = "SELECT platform.conta_bancaria_cancelar() AS feito";

interface Ligacao extends ClienteSql {
  query(sql: string, parametros?: readonly unknown[]): Promise<{ readonly rows: readonly Record<string, unknown>[] }>;
  release(erro?: Error): void;
}

/** O código só serve ao pedido (e ao IBAN dele) e ao número a que foi mandado, como na troca de telefone. */
const chaveDoCodigo = (pedidoId: string, telefone: Telefone): string => `conta:${pedidoId}:${telefone.hmac.slice(0, HEX_DO_TELEFONE_NA_CHAVE)}`;

/** Sobre um *pool* do `kamba_identity`: uma ligação por operação. */
export function contaBancariaPeloPool(pool: { connect(): Promise<Ligacao> }, sms?: SmsDaConta): ContaBancariaDoPainel {
  async function noTenant<T>(tenantId: string, uso: (c: Ligacao) => Promise<T>): Promise<T> {
    const c = await pool.connect();
    let estragada: Error | undefined;
    try {
      return await comTenant(c, tenantId, () => uso(c));
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("conta_bancaria");
      throw erro;
    } finally {
      c.release(estragada);
    }
  }
  const noNumeroDaLoja = async (c: Ligacao): Promise<boolean> => (await c.query(SQL_NO_NUMERO_DA_LOJA)).rows[0]?.["sim"] === true;
  const cancelar = (tenantId: string): Promise<boolean> =>
    noTenant(tenantId, async (c) => (await c.query(SQL_CONTA_CANCELAR)).rows[0]?.["feito"] === true);

  /** O `Otp` só gera, conta e manda: quem guarda o código, conta as tentativas e compara é a base. */
  const otpDoPedido = ({ otp }: SmsDaConta, tenantId: string, pedidoId: string) => {
    const soNaBase = (): never => {
      throw new Error("o codigo da conta confere-o a base");
    };
    return otp({
      guardar: async ({ codigoHmac }) => {
        const guardou = await noTenant(tenantId, async (c) => (await c.query(SQL_CONTA_SMS_GUARDAR, [pedidoId, codigoHmac])).rows[0]?.["feito"]);
        // Antes de o SMS sair: um pedido que outro substituiu, ou um dono que mudou de número entretanto.
        if (guardou !== true) throw new Error("o pedido da conta ja nao espera um codigo por SMS");
      },
      apagar: async () => void (await cancelar(tenantId)),
      actual: soNaBase,
      somarTentativa: soNaBase,
    });
  };

  async function pedirPorSms(s: SmsDaConta, tenantId: string, casoId: string, gravar: () => Promise<string>): ReturnType<ContaBancariaDoPainel["pedir"]> {
    const telefone = await s.telefoneDoCaso(casoId);
    if (telefone === null) return "sms_falhou";
    // Antes de gravar: quem carrega outra vez dentro de um minuto não perde o pedido que tem à espera.
    if ((await otpDoPedido(s, tenantId, "").podeEnviar(telefone)) !== null) return "limite";
    const desfecho = await gravar();
    if (desfecho !== "pedido") return desfecho as "paradas" | "sem_conta";
    const id = await pedidoVivo(tenantId);
    if (id === null) return "sms_falhou";
    try {
      if ((await otpDoPedido(s, tenantId, id).enviar(chaveDoCodigo(id, telefone), telefone)).enviado) return {};
    } catch {
      return "sms_falhou";
    }
    await cancelar(tenantId);
    return "limite";
  }

  const pedidoVivo = (tenantId: string): Promise<string | null> =>
    noTenant(tenantId, async (c) => {
      const id = (await c.query(SQL_CONTA_PEDIDA, [tenantId])).rows[0]?.["id"];
      return typeof id === "string" ? id : null;
    });

  return {
    ler: (tenantId) =>
      noTenant(tenantId, async (c) => {
        const [conta] = (await c.query(SQL_CONTA_ACTUAL, [tenantId])).rows;
        const [pedido] = (await c.query(SQL_CONTA_PEDIDA, [tenantId])).rows;
        const [dono] = (await c.query(SQL_FORA_DO_NUMERO_DA_LOJA, [tenantId])).rows;
        return {
          actual:
            conta === undefined
              ? "sem_conta"
              : conta["iban"] === null
                ? null
                : { banco: String(conta["banco"]), titular: String(conta["titular"]), iban: String(conta["iban"]) },
          pedido:
            pedido === undefined
              ? null
              : { iban: String(pedido["iban"]), prazo: pedido["prazo"] as Date, smsAte: (pedido["sms_prazo"] as Date | null | undefined) ?? null },
          porSms: sms !== undefined && (await noNumeroDaLoja(c)),
          foraDoNumeroDaLoja: dono?.["fora"] === true,
          esperaAte: (dono?.["espera_ate"] as Date | null | undefined) ?? null,
        };
      }),
    async pedir(tenantId, casoId, { banco, titular, iban }) {
      const codigo = novoCodigo();
      const gravar = () =>
        noTenant(tenantId, async (c) => String((await c.query(SQL_CONTA_PEDIR, [banco, titular, iban, resumoDoCodigo(codigo)])).rows[0]?.["desfecho"]));
      // Por SMS, o código do WhatsApp não se mostra a ninguém, e por isso não serve.
      if (sms !== undefined && (await noTenant(tenantId, noNumeroDaLoja))) return pedirPorSms(sms, tenantId, casoId, gravar);
      const desfecho = await gravar();
      return desfecho === "pedido" ? { codigo } : (desfecho as "paradas" | "sem_conta");
    },
    async confirmar(tenantId, casoId, codigo) {
      const telefone = sms === undefined ? null : await sms.telefoneDoCaso(casoId);
      const id = telefone === null ? null : await pedidoVivo(tenantId);
      if (sms === undefined || telefone === null || id === null) return "invalido";
      const hmac = hmacDoCodigo(sms.chave, chaveDoCodigo(id, telefone), codigo);
      return noTenant(tenantId, async (c) => (await c.query(SQL_CONTA_CONFIRMAR_POR_SMS, [id, hmac])).rows[0]?.["desfecho"] as DesfechoDoSms);
    },
    cancelar,
    porOndeRecebe: (tenantId) =>
      noTenant(tenantId, async (c) => {
        const l = (await c.query(SQL_POR_ONDE_RECEBE, [tenantId])).rows[0];
        const [manual, transferencia, facilitador, suspensa] = ["manual", "transferencia", "facilitador", "suspensa"].map((k) => l?.[k] === true) as [boolean, boolean, boolean, boolean];
        return { manual, transferencia, facilitador, suspensa };
      }),
  };
}

// *Proposta*, todos os textos: o Armando aprova-os antes de a flag se ligar em produção.
const TEXTOS = {
  banco: "Escreva o nome do banco, com 2 a 60 letras.",
  titular: "Escreva o nome do titular como está no banco, com 2 a 120 letras.",
  iban: "O IBAN não está certo. Copie-o da app do banco: começa por AO e tem mais 23 algarismos.",
  paradas: CONFIRMACOES_PARADAS,
  sem_conta: "A loja ainda não pode receber por transferência. Fale com a KAMBÁ para a activar.",
  sem_pedido: "Não há nenhuma mudança à espera. Recarregue a página.",
  limite: "Já pediu códigos a mais. Espere um minuto e tente outra vez. Se continuar, espere uma hora.",
  sms_falhou: "Não conseguimos mandar o SMS. Tente outra vez daqui a um minuto.",
  errado: "O código não está certo. Veja o último SMS e escreva-o outra vez.",
  invalido: "Este código já não serve. Escreva a conta outra vez, para receber outro.",
  dono_recente: "O número do dono mudou há menos de um dia. Por segurança, a conta só muda depois disso.",
  por_abrir: "A conta escreve-se depois de a loja abrir, porque se confirma por WhatsApp com a loja.",
} as const;

/** Um nome que vai numa mensagem ao cliente: uma linha só, sem caracteres invisíveis. */
function nomeLimpo(valor: unknown, maximo: number): string | null {
  if (typeof valor !== "string") return null;
  const nome = valor.normalize("NFC").replace(/\s+/gu, " ").trim();
  const tamanho = [...nome].length;
  return tamanho >= 2 && tamanho <= maximo && /^[\p{L}\p{M}\p{N} .,&'’()/-]+$/u.test(nome) && /\p{L}/u.test(nome) ? nome : null;
}

/** Os três dados, ou o nome do que está errado. O dono pode escrever o IBAN com espaços. */
export function lerDados(corpo: Corpo): DadosDaConta | "banco" | "titular" | "iban" {
  const banco = nomeLimpo(corpo["banco"], 60);
  if (banco === null) return "banco";
  const titular = nomeLimpo(corpo["titular"], 120);
  if (titular === null) return "titular";
  const iban = typeof corpo["iban"] === "string" ? corpo["iban"].replace(/[\s.-]/gu, "").toUpperCase() : "";
  return /^AO[0-9]{23}$/.test(iban) && ibanValido(iban) ? { banco, titular, iban } : "iban";
}

const DATA = new Intl.DateTimeFormat("pt-PT", { timeZone: "Africa/Luanda", dateStyle: "short", timeStyle: "short" });
const porGrupos = (iban: string): string => iban.replace(/(.{4})(?=.)/g, "$1 ");

export const GUIAO_DA_CONTA = [
  "document.querySelectorAll('form.conta').forEach(function (f) {",
  "  var saida = f.querySelector('.saida');",
  "  var botao = f.querySelector('button[type=submit]');",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    botao.disabled = true;",
  "    saida.textContent = 'A gravar...';",
  "    try {",
  "      var corpo = {};",
  "      ['banco', 'titular', 'iban', 'codigo'].forEach(function (k) { if (f.elements[k]) corpo[k] = f.elements[k].value; });",
  "      var r = await fetch(f.dataset.caminho, { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json' }, body: JSON.stringify(corpo) });",
  "      var j = await r.json().catch(function () { return {}; });",
  "      if (r.ok && j.codigo) {",
  "        document.getElementById('codigo').textContent = 'CONTA ' + j.codigo;",
  "        document.getElementById('novo').hidden = false;",
  "        f.hidden = true;",
  "        return;",
  "      }",
  "      if (r.ok) { window.location.reload(); return; }",
  "      saida.textContent = r.status === 401 ? 'A sessão terminou. Entre outra vez.' : j.texto || 'Não foi possível gravar. Tente outra vez daqui a pouco.';",
  "    } catch (x) {",
  "      saida.textContent = 'Sem ligação. Tente outra vez.';",
  "    } finally { botao.disabled = false; }",
  "  });",
  "});",
].join("\n");

/** A última fase do registo: a loja já abriu. Antes dela, o assistente não lê o que o dono lhe escreve. */
export const FASE_ABERTA = "activo";

const faixaSemMeio = (oQueFazer: string): string =>
  `<p class="aviso" data-receber="sem_meio">A sua loja não tem como receber pagamentos.${oQueFazer}</p>`;

/**
 * A faixa das páginas por onde se entra (KAM-595): a loja não tem por onde receber, e o que fazer. São as regras do
 * `meiosComConta` do COM: uma conta do facilitador suspensa tira todos os meios, e o dinheiro também pede a conta
 * manual. Uma definição que o COM não serve é um meio que a plataforma não oferece; se ele não serve nenhuma, ninguém
 * escolhe o meio e a cobrança vai pela conta. Sem a leitura não se diz nada: era assustar sem saber.
 */
export async function faixaDeReceber(
  { contaBancaria, definicoes }: Pick<OpcoesDoPainel, "contaBancaria" | "definicoes">,
  s: SessaoDoPainel,
  fase: string,
  falhou: (erro: unknown) => void,
): Promise<string> {
  if (contaBancaria === undefined || definicoes === undefined) return "";
  try {
    const [tem, r] = await Promise.all([contaBancaria.porOndeRecebe(s.tenantId), definicoes.listarDefinicoes(s.tenantId, actor(s))]);
    if (r.tipo !== "ok") return "";
    const ligada = (chave: string) => r.valor.find((d) => d.chave === chave)?.valor;
    const numerario = ["pagamento.numerario_loja", "pagamento.numerario_entrega"].map(ligada);
    const escolhe = r.valor.some((d) => d.chave.startsWith("pagamento."));
    const oferece = (chave: string) => !escolhe || ligada(chave) === true;
    if (
      !tem.suspensa &&
      ((tem.manual && numerario.includes(true)) ||
        (tem.transferencia && oferece("pagamento.transferencia")) ||
        (tem.facilitador && oferece("pagamento.multicaixa_express")))
    ) {
      return "";
    }
    // Aberta e sem a conta manual, ou com a do facilitador suspensa, nada do que o dono faça no painel chega.
    if (tem.suspensa || (!tem.manual && fase === FASE_ABERTA)) return faixaSemMeio(" Fale com a KAMBÁ para a activar.");
    const dinheiro = numerario.some((v) => v !== undefined)
      ? ' Pode ligar já o pagamento em dinheiro nas <a href="/painel/definicoes">Definições</a>.'
      : "";
    const conta =
      fase === FASE_ABERTA
        ? ' Escreva a <a href="/painel/conta-bancaria">conta bancária</a> para onde o cliente transfere.'
        : " A conta bancária escreve-se logo que a loja abrir.";
    return faixaSemMeio(`${conta}${dinheiro}`);
  } catch (erro) {
    falhou(erro);
    return "";
  }
}

/** *Proposta*. Diz «se», porque a base não distingue o número da loja de um que ela nunca comparou. */
const DE_OUTRO_NUMERO = `<div class="cartao" data-numero="da_loja"><p><strong>Entra no painel com o número da loja?</strong> Então mude primeiro o <a href="/painel/telefone">Número do dono</a> para outro telemóvel seu com WhatsApp. Volte aqui um dia depois de o número mudar.</p><p>Esta conta confirma-se com uma mensagem do dono para a loja, e uma escrita no WhatsApp da própria loja não serve.</p></div>`;

const FORMULARIO = `<div id="novo" class="cartao" hidden><p>Falta um passo. Escreva à loja, do seu WhatsApp, dentro de uma hora:</p><p><strong id="codigo"></strong></p><p>Só depois disso é que a conta muda. O código não volta a aparecer.</p></div>
<form class="conta cartao" data-caminho="/painel/conta-bancaria">
<label>Banco <input name="banco" maxlength="60" autocomplete="off" required></label>
<label>Titular da conta <input name="titular" maxlength="120" autocomplete="off" required></label>
<label>IBAN <input name="iban" maxlength="40" autocomplete="off" autocapitalize="characters" placeholder="AO06 ..." required></label>
<p>Confira cada algarismo: não sabemos se a conta existe, nem de quem é.</p>
<button type="submit">Continuar</button> <span class="saida" role="status"></span></form>`;

/** *Proposta*. No lugar do `DE_OUTRO_NUMERO`, quando a base sabe que é esse o caso. */
const COMO_VAI_POR_SMS = `<p data-codigo="sms">O seu número é o da loja. Por isso confirma a conta com um código que mandamos por SMS para esse número.</p>`;

const CODIGO_DO_SMS = `<form class="conta" data-caminho="/painel/conta-bancaria/confirmar"><p>Mandámos um código por SMS para o número da loja. ${VALIDADE_DO_CODIGO} Só depois de o escrever aqui é que a conta muda.</p>${PROCURAR_O_SMS}
<label>Código <input name="codigo" inputmode="numeric" pattern="[0-9]*" maxlength="6" autocomplete="one-time-code" required></label>
<button type="submit">Confirmar a conta</button> <span class="saida" role="status"></span></form>`;

export function paginaDaConta(n: string, { actual, pedido, porSms, foraDoNumeroDaLoja, esperaAte }: EstadoDaConta, aberta: boolean, agora: Date): string {
  if (!aberta) return moldura(n, "Conta bancária", `<p class="aviso">${TEXTOS.por_abrir}</p>`);
  if (actual === "sem_conta") return moldura(n, "Conta bancária", `<p class="aviso">${TEXTOS.sem_conta}</p>`);
  const vale =
    actual === null
      ? '<p class="aviso">Ainda não escreveu a conta para onde o cliente transfere.</p>'
      : `<div class="cartao"><p>É para aqui que o cliente transfere:</p><p>${escapar(actual.banco)}<br>${escapar(actual.titular)}<br><strong>${escapar(porGrupos(actual.iban))}</strong></p></div>`;
  // Um código por SMS que já passou do prazo não deixa nada à espera: o dono escreve a conta outra vez.
  const doSms = pedido !== null && pedido.smsAte !== null;
  const viva = pedido !== null && (pedido.smsAte ?? pedido.prazo) > agora;
  const espera =
    pedido === null || !viva
      ? ""
      : `<div class="cartao"><p class="aviso">Há uma mudança à espera, para a conta que acaba em ${escapar(pedido.iban.slice(-4))}. O código serve até ${escapar(DATA.format(pedido.smsAte ?? pedido.prazo))}. Se não a pediu, cancele-a e fale com a KAMBÁ.</p>${doSms ? CODIGO_DO_SMS : ""}<form class="conta" data-caminho="/painel/conta-bancaria/cancelar"><button type="submit">Cancelar a mudança</button> <span class="saida" role="status"></span></form></div>`;
  return moldura(
    n,
    "Conta bancária",
    `${vale}
${espera}
${porSms ? COMO_VAI_POR_SMS : foraDoNumeroDaLoja ? "" : DE_OUTRO_NUMERO}
<h2>${actual === null ? "Escrever a conta" : "Mudar a conta"}</h2>
${doSms && viva ? "<p>Para escrever outra conta, ou receber outro código, cancele primeiro a mudança que está à espera.</p>" : esperaAte === null ? FORMULARIO : `<p class="aviso" data-espera="numero_novo">O número do dono mudou há menos de um dia. Por segurança, a conta só se escreve a partir de ${escapar(DATA.format(esperaAte))}. Volte aqui depois disso.</p>`}
<p>Quem já recebeu a conta antiga numa mensagem pode ainda transferir para ela.</p>`,
    `<script nonce="${escapar(n)}">${GUIAO_DA_CONTA}</script>`,
  );
}

/** Monta as quatro rotas. */
export function rotasDaContaBancaria(app: Hono, contexto: ContextoDoPainel): void {
  const { opcoes, metricas, falhou, sessaoDe } = contexto;
  const porta = opcoes.contaBancaria;

  app.get("/painel/conta-bancaria", async (c) => {
    metricas.pedido("conta_bancaria");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("conta_bancaria", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    if (porta === undefined) {
      falhou("conta_bancaria", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    return html(paginaDaConta(n, await porta.ler(sessao.s.tenantId), sessao.fase === FASE_ABERTA, contexto.relogio()), 200, n, sessao.renovar);
  });

  app.post("/painel/conta-bancaria", (c) =>
    gravar(c, "conta_bancaria_pedir", async (p, { tenantId, dono }, corpo, fase) => {
      if (fase !== FASE_ABERTA) return "por_abrir";
      const dados = lerDados(corpo);
      return typeof dados === "string" ? dados : p.pedir(tenantId, dono, dados);
    }),
  );
  app.post("/painel/conta-bancaria/confirmar", (c) =>
    gravar(c, "conta_bancaria_confirmar", async (p, { tenantId, dono }, corpo) => {
      const codigo = typeof corpo["codigo"] === "string" ? corpo["codigo"].replace(/\s/gu, "") : "";
      if (!/^[0-9]{6}$/.test(codigo)) return "errado";
      const desfecho = await p.confirmar(tenantId, dono, codigo);
      return desfecho === "aplicado" ? {} : desfecho;
    }),
  );
  app.post("/painel/conta-bancaria/cancelar", (c) =>
    gravar(c, "conta_bancaria_cancelar", async (p, { tenantId }) => ((await p.cancelar(tenantId)) ? {} : "sem_pedido")),
  );

  // No fim, para a enumeração do gate 6 nomear as rotas por esta função (ver `redeDoPedido`).
  // Só JSON, que outro sítio não envia com o *cookie*, e a revogação lida outra vez antes de gravar.
  async function gravar(
    c: Context,
    rota: RotaDoPainel,
    trabalho: (p: ContaBancariaDoPainel, s: SessaoDoPainel, corpo: Corpo, fase: string) => Promise<{ readonly codigo?: string } | keyof typeof TEXTOS>,
  ): Promise<Response> {
    metricas.pedido(rota);
    const recusar = (estado: number, motivo: MotivoDeErro, corpo: object, extra: Record<string, string> = {}): Response => {
      falhou(rota, motivo);
      return json(corpo, estado, extra);
    };
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return recusar(401, "sem_sessao", { erro: "sessao" });
    const { s, renovar } = sessao;
    if (porta === undefined) return recusar(404, "nao_encontrado", { erro: "nao_encontrado" }, renovar);
    const corpo = await corpoDaReentrada(c);
    if (corpo === null) return recusar(400, "invalido", { erro: "corpo" }, renovar);
    if (await opcoes.revogacoes.revogada(s)) return recusar(401, "sem_sessao", { erro: "sessao" });
    const r = await trabalho(porta, s, corpo, sessao.fase);
    if (typeof r !== "string") return json(r, 200, renovar);
    const mal = r === "banco" || r === "titular" || r === "iban";
    if (r === "limite") return recusar(429, "limite", { erro: r, texto: TEXTOS[r] }, renovar);
    if (r === "sms_falhou") return recusar(503, "indisponivel", { erro: r, texto: TEXTOS[r] }, renovar);
    return recusar(mal ? 400 : 409, mal ? "invalido" : "conflito", { erro: r, texto: TEXTOS[r] }, renovar);
  }
}
