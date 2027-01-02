/**
 * O cliente mudou de meio de pagamento depois de haver cobrança (KAM-400): anula-se a
 * que havia e emite-se a do meio novo. **Nunca há duas activas**: o índice
 * `payment_charges_activa_uq` da `0029` recusa a segunda, e por isso a ordem é esta.
 *
 * ```text
 * 1  confere que o meio novo se pode cobrar    senão, a cobrança que há fica como está
 * 2  DELETE /references/{número}               só a que tem referência: deixa de se poder pagar
 * 3  volta limpa da fila do facilitador        um pagamento feito antes do passo 2 entra no ledger
 * 4  cobranca_cancelada                        só se ainda `emitida`: a paga fica paga
 * 5  a emissão, com a tentativa seguinte       até ao fim do prazo da encomenda: mudar não o renova
 * ```
 *
 * ## Cada passo confirma-se, e a repetição retoma do estado
 *
 * Os factos vão numa transacção própria, e não na do consumo: o `INSERT` da cobrança
 * nova só entra depois de a anterior estar `cancelada` **e confirmada**. Se falhar a
 * meio, o evento repete-se e lê-se a última cobrança da encomenda outra vez:
 *
 * ```text
 * iniciada     emissão a meio: retoma-a, e volta a olhar. Com referência e de outro
 *              meio, levanta: o `PUT` dessa emissão pode ainda chegar ao facilitador, e
 *              uma referência anulada antes dele voltava a poder ser paga
 * emitida      do meio pedido: acabou. De outro meio: passos 1 a 4, e volta a olhar
 * cancelada    faltou o passo 5
 * paga, …      já não se muda, nem uma de que a loja já recebeu uma parte (KAM-403)
 * ```
 *
 * O evento não diz o meio a cobrar: lê-se da encomenda. Duas mudanças seguidas
 * convergem para a última, seja qual for a ordem em que os eventos chegam.
 *
 * ## O 404 do DELETE
 *
 * Uma volta que falhou depois do passo 2 encontra a referência já apagada, e o adaptador
 * dá um 404 como erro porque a rota é NÃO VERIFICADA. Aqui segue-se em frente, com um
 * alerta: parar deixava o cliente sem referência nenhuma. Se a rota não for esta, o
 * alerta aparece na primeira mudança, e um pagamento da referência antiga chega a uma
 * cobrança `cancelada`: paga a encomenda e alerta (`ALERTA_PAGO_DEPOIS_DE_ANULADA`, KAM-555). A
 * cobrança do meio novo anula-se com o `order.paid`; se também ela já estava paga, o segundo
 * pagamento devolve-se.
 */

import { validarPayload } from "@kamba/core-ts/eventos";
import * as pagamentos from "@kamba/core-ts/pagamentos";

import { type DependenciasDaAnulacao, anularCobranca } from "./anulacao.ts";
import { CobrancaAMeio } from "./cancelamento.ts";
import {
  type DependenciasDaEmissao,
  METODO_DO_MEIO,
  type MeioDePagamento,
  ReferenciasDaEncomenda,
  type ResultadoDaEmissao,
  emitirReferencia,
  meioDaEncomenda,
  servePara,
  tectoDoPrazo,
} from "./emissao.ts";
import {
  SQL_COBRANCA_COM_RECEBIDO,
  SQL_COBRANCA_DA_ENCOMENDA,
  SQL_CONTA_DA_LOJA,
  SQL_ENCOMENDA_A_COBRAR,
  SQL_TECTO_DA_LOJA,
  SQL_TECTO_MANUAL_DA_LOJA,
} from "./sql.ts";
import type { Sql } from "./worker.ts";

const { proxypay } = pagamentos;

export const EVENTO_DA_MUDANCA = "order.payment_method_changed";

/**
 * Um pagamento feito perto do prazo antigo ainda precisa de tempo para o meio novo. É
 * também o mais que as mudanças todas juntas passam do prazo: o da primeira cobrança ou, se
 * for maior, o que a loja dá ao meio novo a contar da criação (KAM-398). A reserva do stock
 * não se renova a trocar de meio.
 */
export const PRAZO_MINIMO_DEPOIS_DE_MUDAR_MS = pagamentos.FOLGA_DA_EXPIRACAO_MS;

/** As voltas de uma mudança: retomar, anular e emitir. Mais do que isto é outra coisa a mexer. */
const PASSOS = 4;

export type DependenciasDaMudanca = DependenciasDaEmissao & DependenciasDaAnulacao;

export type ResultadoDaMudanca =
  | { readonly tipo: "mudada"; readonly chargeId: string }
  | { readonly tipo: "nada"; readonly motivo: "mesmo_meio" | "sem_meio" | "encomenda_fechada" | "nao_mudavel" | "vencida" }
  /** O meio novo não se pode cobrar. `semCobranca` diz se o cliente ficou sem nenhuma. */
  | {
      readonly tipo: "recusada";
      readonly motivo: Extract<ResultadoDaEmissao, { tipo: "recusada" }>["motivo"];
      readonly semCobranca: boolean;
    };

export async function mudarMeioDaEncomenda(
  tenantId: string,
  orderId: string,
  deps: DependenciasDaMudanca,
): Promise<ResultadoDaMudanca> {
  const agora = deps.agora ?? Date.now;
  // Cada facto na sua transacção confirmada: ver a nota do módulo.
  const confirmada: Sql = { query: (texto, valores) => deps.transaccao(tenantId, (bd) => bd.query(texto, valores)) };
  let mudou = false;
  for (let passo = 0; passo < PASSOS; passo += 1) {
    const { encomenda, cobranca } = await deps.transaccao(tenantId, async (bd) => ({
      encomenda: (await bd.query(SQL_ENCOMENDA_A_COBRAR, [orderId])).rows[0],
      cobranca: (await bd.query(SQL_COBRANCA_DA_ENCOMENDA, [orderId])).rows[0],
    }));
    if (encomenda === undefined) throw new Error("a encomenda da mudanca de meio nao se ve no tenant do envelope");
    const meio = meioDaEncomenda(encomenda);
    if (meio === null) return { tipo: "nada", motivo: "sem_meio" };
    // Com a encomenda já cancelada, uma `iniciada` acaba-se na mesma: só esta mudança a retoma, e o
    // `order.cancelled` espera que ela chegue a `emitida` para a anular (KAM-399).
    const fechada = !["criada", "aguarda_pagamento"].includes(String(encomenda.estado));
    if (fechada && String(cobranca?.estado) !== "iniciada") return { tipo: "nada", motivo: "encomenda_fechada" };

    if (cobranca === undefined || String(cobranca.estado) === "iniciada") {
      // Sem cobrança: o `order.created` ainda não passou, ou foi recusado no meio antigo.
      // A retoma de uma `iniciada` é com a tentativa e o prazo que ela já tem.
      if (cobranca !== undefined && cobranca.referencia !== null && String(cobranca.metodo) !== METODO_DO_MEIO[meio]) {
        throw new CobrancaAMeio(String(cobranca.id));
      }
      const retoma =
        cobranca === undefined
          ? undefined
          : { tentativa: Number(cobranca.tentativa), validUntil: new Date(_instante(cobranca.valid_until)).toISOString() };
      const r = await emitirReferencia(confirmada, tenantId, orderId, deps, retoma);
      if (r.tipo === "recusada") return { tipo: "recusada", motivo: r.motivo, semCobranca: true };
      mudou = true;
      continue;
    }
    const chargeId = String(cobranca.id);
    const estado = String(cobranca.estado);
    if (estado === "cancelada") {
      const daEncomenda = _fimDoPrazo(encomenda);
      const limite = Math.min(
        Math.max(_instante(cobranca.prazo_da_primeira), daEncomenda) + PRAZO_MINIMO_DEPOIS_DE_MUDAR_MS,
        tectoDoPrazo(encomenda),
      );
      if (limite <= agora()) return { tipo: "nada", motivo: "vencida" };
      const validUntil = new Date(
        Math.min(
          limite,
          Math.max(_instante(cobranca.valid_until), daEncomenda, agora() + PRAZO_MINIMO_DEPOIS_DE_MUDAR_MS),
        ),
      ).toISOString();
      const r = await emitirReferencia(confirmada, tenantId, orderId, deps, {
        tentativa: Number(cobranca.tentativa) + 1,
        validUntil,
      });
      if (r.tipo === "recusada") return { tipo: "recusada", motivo: r.motivo, semCobranca: true };
      mudou = true;
      continue;
    }
    if (estado !== "emitida") return { tipo: "nada", motivo: "nao_mudavel" };
    if (String(cobranca.metodo) === METODO_DO_MEIO[meio]) {
      return mudou ? { tipo: "mudada", chargeId } : { tipo: "nada", motivo: "mesmo_meio" };
    }
    // KAM-403: parte do dinheiro já está na loja, e uma cobrança nova pedia o total outra vez.
    if ((await confirmada.query(SQL_COBRANCA_COM_RECEBIDO, [chargeId])).rows[0]?.ha === true) {
      return { tipo: "nada", motivo: "nao_mudavel" };
    }
    if (_instante(cobranca.valid_until) <= agora()) return { tipo: "nada", motivo: "vencida" };
    // KAM-398. A minutos das 72 h a cobrança nova podia já não nascer, e a antiga anulada deixava a
    // encomenda sem nenhuma e com o stock preso. Fica a que há.
    if (tectoDoPrazo(encomenda) <= agora() + PRAZO_MINIMO_DEPOIS_DE_MUDAR_MS) return { tipo: "nada", motivo: "vencida" };
    const recusa = await _naoSePodeCobrar(deps, tenantId, orderId, meio, BigInt(String(encomenda.total_minor)));
    if (recusa !== null) return { tipo: "recusada", motivo: recusa, semCobranca: false };
    await anularCobranca(deps, tenantId, orderId, cobranca);
  }
  throw new Error("a mudanca de meio nao assentou: o evento repete-se");
}

/** O fim do prazo que a encomenda tem gravado, a contar da criação ou da aceitação da loja (KAM-432). */
function _fimDoPrazo(encomenda: Readonly<Record<string, unknown>>): number {
  return _instante(encomenda.cobravel_desde) + pagamentos.prazoDaLinhaMs(encomenda.prazo_reserva_min);
}

function _instante(valor: unknown): number {
  return new Date(valor as string | Date).getTime();
}

/**
 * O meio novo cobra-se? Conferido **antes** de anular, porque anular não se desfaz. O
 * COM só oferece meios que se podem cobrar; isto apanha o que mudou entretanto.
 */
async function _naoSePodeCobrar(
  deps: DependenciasDaMudanca,
  tenantId: string,
  orderId: string,
  meio: MeioDePagamento,
  total: bigint,
): Promise<"sem_conta" | "tecto" | null> {
  const conferido = await deps.transaccao(tenantId, async (bd) => {
    const conta = async (provider: string, estados: readonly string[]) =>
      (await bd.query(SQL_CONTA_DA_LOJA, [tenantId, provider, [...estados]])).rows[0];
    const daLoja = (
      await bd.query(SQL_TECTO_DA_LOJA, [tenantId, METODO_DO_MEIO[meio] === "cod", total.toString(), orderId])
    ).rows[0]?.tecto_pedido_minor;
    const acima = daLoja === null || daLoja === undefined || total > BigInt(String(daLoja));
    if (METODO_DO_MEIO[meio] === "referencia") {
      const doFacilitador = await conta(proxypay.ID_PROXYPAY_RPS, pagamentos.ESTADOS_QUE_OCUPAM);
      if (doFacilitador === undefined) return "sem_conta";
      return acima ? "tecto" : doFacilitador;
    }
    // A suspensa não se contorna pela manual, como na emissão.
    if ((await conta(proxypay.ID_PROXYPAY_RPS, ["suspenso"])) !== undefined) return "sem_conta";
    const manual = await conta(pagamentos.PROVIDER_MANUAL, pagamentos.ESTADOS_QUE_OCUPAM);
    if (manual === undefined || !servePara(METODO_DO_MEIO[meio], manual)) return "sem_conta";
    const max = (await bd.query(SQL_TECTO_MANUAL_DA_LOJA, [tenantId])).rows[0]?.manual_max_minor;
    return acima || max === null || max === undefined || total > BigInt(String(max)) ? "tecto" : null;
  });
  if (conferido === null || typeof conferido === "string") return conferido;
  // Um adaptador que não está activo levanta ao pedir-se: levanta aqui, com a cobrança
  // antiga ainda de pé, e o evento repete-se.
  deps.adaptador(
    {
      segredos: { accountId: String(conferido.id), credenciaisRef: String(conferido.credenciais_ref) },
      entidade: conferido.entidade === null ? "" : String(conferido.entidade),
    },
    new ReferenciasDaEncomenda(deps.transaccao, tenantId, orderId),
  );
  return null;
}

/** O evento, validado contra o contrato. */
export async function consumirMudancaDeMeio(
  envelope: { readonly tipo: string; readonly versao: number; readonly tenant_id: string; readonly payload: Readonly<Record<string, unknown>> },
  deps: DependenciasDaMudanca,
): Promise<ResultadoDaMudanca> {
  validarPayload(envelope.tipo, envelope.versao, envelope.payload);
  return mudarMeioDaEncomenda(envelope.tenant_id, String(envelope.payload.order_id), deps);
}
