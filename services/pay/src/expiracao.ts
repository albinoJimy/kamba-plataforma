/**
 * A expiração automática das cobranças de encomenda (KAM-289, decisões 1A e 4A
 * do fundador, 2026-12-03).
 *
 * ```text
 * 1  as cobranças `emitida` cujo `valid_until` passou há mais da folga (15 min)
 * 2  para cada uma, a reconciliação fresca da conta (`antesDeExpirar`): o
 *    pagamento que está na fila do facilitador entra no *ledger* antes
 * 3  paga, ou já não `emitida`              nada a fazer
 *    volta suja, ou facilitador sem resposta adia; alerta ao fim de 1 h
 *    volta limpa e por pagar                 `cobranca_expirada` pela porta
 * ```
 *
 * O `cobranca_expirada` com `sistema` passa a cobrança a `expirada` e publica o
 * `payment.expired` na mesma transacção (o mapa é da revisão `0035`). Quem
 * liberta a reserva e passa a encomenda a `expirada` é o COM, ao ler esse
 * evento, numa transacção sua: este serviço **não escreve a encomenda** (o papel
 * próprio do KAM-288 também não a escreveria).
 *
 * ## Nunca expira por falta de resposta
 *
 * O `antesDeExpirar` levanta quando a volta não é limpa (fila bloqueada, um
 * pagamento ilegível, um processamento falhado), e a leitura da fila levanta
 * quando o facilitador não responde. As duas coisas **adiam**: a cobrança fica
 * `emitida`, e a volta do minuto seguinte pergunta outra vez. Não há tecto de
 * tentativas; há um alerta (`pay_expiracao_adiada`, com o `tenant_id` e o motivo
 * no `error_code`), uma vez por cobrança e por processo, quando a cobrança devia
 * ter expirado há mais de uma hora.
 *
 * ## Duas voltas, uma escrita
 *
 * A porta só aceita `cobranca_expirada` a partir de `emitida`, e a escrita relê
 * o estado na sua transacção antes de escrever: uma segunda volta, ou um
 * pagamento que chegou entre a reconciliação e a escrita, encontra a cobrança
 * noutro estado e não escreve. Se o pagamento chegar **depois** da expiração, é
 * o veredicto `tardio`, que confirma (3A).
 *
 * ## A conta manual, sem facilitador (KAM-401)
 *
 * A transferência e o numerário não têm fila a que perguntar: a `expirarManuais` lê as
 * vencidas da conta manual, com a mesma folga, e escreve. Não corre com a
 * `KAMBA_NUMERARIO` desligada, e então uma encomenda por pagar prende o stock até alguém
 * a cancelar. Uma cobrança em `pendente_confirmacao` nunca expira aqui: o cliente disse que
 * pagou, ou o dono já recebeu o dinheiro. E a que a loja recusou espera 24 h pela emenda.
 *
 * Com a `KAMBA_PAGAMENTOS_INCOMPLETOS` (KAM-403), a declaração a que a loja não respondeu em
 * 23 h volta primeiro a por pagar (`voltarSemResposta`), e o cliente sabe-o. A fase que isso
 * grava dá-lhe mais 24 h antes de o pedido expirar.
 */

import * as pagamentos from "@kamba/core-ts/pagamentos";

import type { TransaccaoDeTenant } from "./emissao.ts";
import type { Alertar } from "./recepcao.ts";
import type { ReconciliadorNaBase } from "./reconciliacao.ts";
import {
  SQL_COBRANCAS_MANUAIS_VENCIDAS,
  SQL_COBRANCAS_VENCIDAS,
  SQL_CONFIRMACAO_SEM_RESPOSTA,
  SQL_DECLARACOES_POR_RESPONDER,
  SQL_ESTADO_DA_COBRANCA,
} from "./sql.ts";

const { proxypay } = pagamentos;

/** Uma volta por minuto (*proposta*, como o *job* repetível do `03` §6.5). */
export const PERIODO_DA_EXPIRACAO_MS = 60_000;

/** Quantas cobranças uma volta trata por loja (*proposta*); o resto fica para a seguinte. */
export const LOTE_DA_EXPIRACAO = 100;

export type DependenciasDaExpiracao = {
  /**
   * As lojas desta volta: as da `pay_lojas_a_reconciliar` (KAM-288, 2A), as
   * mesmas da reconciliação, e não uma lista da configuração.
   */
  readonly lojas: () => Promise<readonly string[]>;
  readonly transaccao: TransaccaoDeTenant;
  readonly reconciliador: ReconciliadorNaBase;
  readonly alertar: Alertar;
  readonly agora?: () => number;
  readonly lote?: number;
};

/** O que aconteceu a uma cobrança vencida. */
export type DesfechoDaExpiracao = "expirada" | "paga" | "adiada";

export type VoltaDaExpiracao = {
  readonly vistas: number;
  readonly expiradas: number;
  readonly pagas: number;
  readonly adiadas: number;
};

type Vencida = {
  readonly chargeId: string;
  readonly accountId: string;
  readonly validUntil: number;
};

/**
 * Uma volta sobre todas as lojas. **Uma loja que falhe não pára as outras**, e
 * uma conta que adia não pára as outras contas da mesma loja.
 *
 * **Uma reconciliação fresca por conta e por volta**, e não por cobrança
 * (achado da revisão adversarial): com várias vencidas na mesma conta, ler a
 * fila do facilitador uma vez por cobrança fazia uma volta de um minuto durar
 * horas com o facilitador em baixo (cada leitura passa pelo recuo), e todas
 * adiavam pelo mesmo motivo. A volta limpa põe no *ledger* o que estava na fila;
 * depois, cada cobrança decide-se pela releitura do estado dela, na transacção
 * que escreve.
 *
 * `alertadas` guarda as cobranças já alertadas neste processo: o alerta da 1 h
 * sai uma vez, e não a cada minuto. Uma cobrança que deixa de adiar sai dele.
 */
export async function expirarVencidas(
  deps: DependenciasDaExpiracao,
  alertadas: Set<string> = new Set(),
): Promise<VoltaDaExpiracao> {
  const agora = (deps.agora ?? Date.now)();
  const limite = new Date(agora - pagamentos.FOLGA_DA_EXPIRACAO_MS).toISOString();
  let vistas = 0;
  let expiradas = 0;
  let pagas = 0;
  let adiadas = 0;
  const aindaAdiadas = new Set<string>();
  for (const tenantId of await deps.lojas()) {
    let contas: readonly pagamentos.proxypay.ContaParaReconciliar[];
    let vencidas: readonly Vencida[];
    try {
      contas = await deps.reconciliador.conhecerLoja(tenantId);
      vencidas = await _vencidas(deps, tenantId, proxypay.ID_PROXYPAY_RPS, limite);
    } catch (erro) {
      deps.alertar(pagamentos.ALERTA_DA_EXPIRACAO_ADIADA, { tenant_id: tenantId, error_code: motivoDoAdiamento(erro) });
      continue;
    }
    const segredos = new Map(contas.map((c) => [c.segredos.accountId, c.segredos]));
    const porConta = new Map<string, Vencida[]>();
    for (const vencida of vencidas) {
      const lista = porConta.get(vencida.accountId) ?? [];
      lista.push(vencida);
      porConta.set(vencida.accountId, lista);
    }
    for (const [accountId, daConta] of porConta) {
      vistas += daConta.length;
      const adiar = (motivo: string): void => {
        for (const vencida of daConta) {
          adiadas += 1;
          aindaAdiadas.add(vencida.chargeId);
          const devia = vencida.validUntil + pagamentos.FOLGA_DA_EXPIRACAO_MS;
          if (agora - devia >= pagamentos.ALERTA_DA_EXPIRACAO_ADIADA_MS && !alertadas.has(vencida.chargeId)) {
            alertadas.add(vencida.chargeId);
            deps.alertar(pagamentos.ALERTA_DA_EXPIRACAO_ADIADA, { tenant_id: tenantId, error_code: motivo });
          }
        }
      };
      // A conta da cobrança tem de estar entre as da loja: sem os segredos dela
      // não se lê a fila, e sem ler a fila não se expira.
      const acct = segredos.get(accountId);
      if (acct === undefined) {
        adiar("conta_desconhecida");
        continue;
      }
      try {
        // A decisão de cada cobrança é a releitura da escrita, depois desta volta:
        // por isso o `estaPaga` daqui não decide nada, e o que se aproveita do
        // `antesDeExpirar` é a ordem (a volta fresca primeiro) e a recusa da
        // volta suja.
        await proxypay.antesDeExpirar(deps.reconciliador, acct, async () => false);
      } catch (erro) {
        adiar(motivoDoAdiamento(erro));
        continue;
      }
      for (const vencida of daConta) {
        const desfecho = await _escrever(deps, tenantId, vencida);
        if (desfecho === "expirada") expiradas += 1;
        else if (desfecho === "paga") pagas += 1;
        else {
          adiadas += 1;
          aindaAdiadas.add(vencida.chargeId);
        }
      }
    }
  }
  for (const id of alertadas) if (!aindaAdiadas.has(id)) alertadas.delete(id);
  return { vistas, expiradas, pagas, adiadas };
}

/**
 * Uma volta sobre as cobranças da conta manual (KAM-401): por transferência e em numerário.
 * **Uma loja que falhe não pára as outras**, e a volta seguinte tenta-a de novo.
 */
export async function expirarManuais(
  deps: Omit<DependenciasDaExpiracao, "reconciliador">,
): Promise<{ readonly vistas: number; readonly expiradas: number }> {
  const limite = new Date((deps.agora ?? Date.now)() - pagamentos.FOLGA_DA_EXPIRACAO_MS).toISOString();
  let vistas = 0;
  let expiradas = 0;
  for (const tenantId of await deps.lojas()) {
    try {
      const vencidas = await _vencidas(deps, tenantId, pagamentos.PROVIDER_MANUAL, limite);
      vistas += vencidas.length;
      for (const vencida of vencidas) {
        if ((await _escrever(deps, tenantId, vencida)) === "expirada") expiradas += 1;
      }
    } catch (erro) {
      deps.alertar(pagamentos.ALERTA_DA_EXPIRACAO_ADIADA, { tenant_id: tenantId, error_code: motivoDoAdiamento(erro) });
    }
  }
  return { vistas, expiradas };
}

/**
 * O cliente disse que pagou e a loja não respondeu em 23 h (KAM-403). Cada cobrança na sua
 * transacção: a função relê e tranca, e por isso uma volta que caia a meio repete-se sem
 * avisar o cliente duas vezes.
 */
export async function voltarSemResposta(
  deps: Omit<DependenciasDaExpiracao, "reconciliador">,
): Promise<{ readonly voltaram: number }> {
  let voltaram = 0;
  for (const tenantId of await deps.lojas()) {
    try {
      const ids = await deps.transaccao(tenantId, async (bd) =>
        (await bd.query(SQL_DECLARACOES_POR_RESPONDER, [tenantId, pagamentos.PROVIDER_MANUAL, deps.lote ?? LOTE_DA_EXPIRACAO])).rows.map(
          (l) => String(l.id),
        ),
      );
      for (const id of ids) {
        const voltou = await deps.transaccao(
          tenantId,
          async (bd) => (await bd.query(SQL_CONFIRMACAO_SEM_RESPOSTA, [id])).rows[0]?.voltou === true,
        );
        if (voltou) voltaram += 1;
      }
    } catch (erro) {
      deps.alertar(pagamentos.ALERTA_DA_EXPIRACAO_ADIADA, { tenant_id: tenantId, error_code: motivoDoAdiamento(erro) });
    }
  }
  return { voltaram };
}

/** As vencidas de uma loja num facilitador, as mais antigas primeiro. */
async function _vencidas(
  deps: Pick<DependenciasDaExpiracao, "transaccao" | "lote">,
  tenantId: string,
  provider: string,
  limite: string,
): Promise<readonly Vencida[]> {
  return deps.transaccao(tenantId, async (bd) =>
    (await bd.query(provider === pagamentos.PROVIDER_MANUAL ? SQL_COBRANCAS_MANUAIS_VENCIDAS : SQL_COBRANCAS_VENCIDAS, [tenantId, provider, limite, deps.lote ?? LOTE_DA_EXPIRACAO])).rows.map((l) => ({
      chargeId: String(l.id),
      accountId: String(l.account_id),
      validUntil: new Date(l.valid_until as string | Date).getTime(),
    })),
  );
}

/**
 * A escrita de uma cobrança, depois da volta limpa da conta: relê o estado e,
 * se ainda `emitida`, escreve `cobranca_expirada`. «Paga» quer dizer aqui «já
 * não está por pagar»: a volta pô-la no *ledger*, ou outra via chegou primeiro.
 */
async function _escrever(
  deps: Pick<DependenciasDaExpiracao, "transaccao">,
  tenantId: string,
  vencida: Vencida,
): Promise<DesfechoDaExpiracao> {
  try {
    const escrita = await deps.transaccao(tenantId, async (bd): Promise<DesfechoDaExpiracao> => {
      // A loja pode estar a dar mais tempo (KAM-411): relê-se com a tranca dela na mão, e não antes.
      const antes = (await bd.query(SQL_ESTADO_DA_COBRANCA, [vencida.chargeId])).rows[0];
      if (antes !== undefined) await bd.query(pagamentos.SQL_TRANCAR_COBRANCA_DA_ENCOMENDA, [antes.order_id]);
      const linha = (await bd.query(SQL_ESTADO_DA_COBRANCA, [vencida.chargeId])).rows[0];
      if (linha === undefined || String(linha.estado) !== "emitida") return "paga";
      if (linha.em_conversa === true) return "adiada";
      await bd.query(pagamentos.SQL_APPEND_PAYMENT_EVENT, [
        vencida.chargeId,
        "cobranca_expirada",
        vencida.accountId,
        String(linha.amount_minor),
        "sistema",
        true,
        "informativo",
        null,
        "sistema",
        null,
        null,
        "{}",
        null,
      ]);
      return "expirada";
    });
    return escrita;
  } catch {
    // Um pagamento que entrou entre a releitura e a escrita faz a porta recusar
    // a aresta, e a transacção reverte: é a outra via a ganhar, e a volta
    // seguinte encontra a cobrança paga.
    return "adiada";
  }
}

/**
 * O motivo, na forma do `error_code` do *logger*: um código, e nunca a mensagem
 * (que podia levar um valor). A volta suja tem três; o resto é o nome da classe
 * do erro (o facilitador sem resposta dá o do transporte).
 */
export function motivoDoAdiamento(erro: unknown): string {
  if (erro instanceof proxypay.ExpiracaoAdiada) {
    if (erro.message.includes("fila bloqueada")) return "fila_bloqueada";
    if (erro.message.includes("ilegivel")) return "pagamento_ilegivel";
    return "processamento_falhado";
  }
  return erro instanceof Error && /^[A-Za-z]+$/.test(erro.name) ? erro.name : "sem_resposta";
}

/**
 * O relógio: uma volta por minuto. Devolve a função que o pára. Uma volta só
 * começa quando a anterior acabou — duas ao mesmo tempo liam as mesmas
 * cobranças (a porta absorvia, mas a fila do facilitador lia-se em dobro).
 */
export function agendarExpiracao(
  deps: DependenciasDaExpiracao,
  aoFalhar: (erro: unknown) => void,
  programar: (fn: () => void, ms: number) => () => void = _setInterval,
): () => void {
  const alertadas = new Set<string>();
  return agendarVoltas(() => expirarVencidas(deps, alertadas), aoFalhar, programar);
}

/** O mesmo relógio para qualquer volta: a da conta manual não espera pela do facilitador. */
export function agendarVoltas(
  volta: () => Promise<unknown>,
  aoFalhar: (erro: unknown) => void,
  programar: (fn: () => void, ms: number) => () => void = _setInterval,
): () => void {
  let emCurso = false;
  return programar(() => {
    if (emCurso) return;
    emCurso = true;
    volta()
      .catch((erro: unknown) => aoFalhar(erro))
      .finally(() => {
        emCurso = false;
      });
  }, PERIODO_DA_EXPIRACAO_MS);
}

function _setInterval(fn: () => void, ms: number): () => void {
  const id = setInterval(fn, ms);
  return () => clearInterval(id);
}
