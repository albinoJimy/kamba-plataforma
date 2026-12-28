/**
 * O efeito do consumidor de `payment.*` no COM (KAM-055), e desde o KAM-279
 * também da referência emitida (`aplicarReferencia`, no fim do ficheiro) e desde
 * o KAM-289 da cobrança expirada (`aplicarExpiracao`, a seguir a ela).
 *
 * É a peça que faltava: o `packages/core-ts/src/eventos/` traz a transacção
 * idempotente, a ordem, o adiamento e a DLQ; o `../orders/transition.ts` traz o
 * CAS, o `paga_via`, o `paga_at`, o `order_state_log` e o `order.paid`; o
 * `../reservations/reserve.ts` traz o consumo das reservas. Nenhum deles sabia
 * que um `payment.confirmed` os liga, e este módulo é esse saber.
 *
 * ## O que corre, por esta ordem, e tudo na **mesma** transacção
 *
 *     0  o payload contra o contrato publicado (`validarPayload`)
 *     1  o `order_id` do payload contra o `agregado.id` do envelope
 *     2  ler a encomenda (estado, version, total_minor)
 *     3  se o valor difere do `total_minor`: emitir `payment.failed` e **parar**
 *     4  `transition(... para: "paga" ...)` — que grava o registo e emite o
 *        `order.paid` por dentro
 *     5  `commitReservation` — as reservas passam a `consumida`
 *
 * A transacção é a do `consumir`, que já escreveu a linha de `events_consumed`
 * **antes** de chamar este efeito. Isso não é um detalhe de ordem: o
 * `CONSTRAINT TRIGGER` diferido `order_estado_exige_log` da revisão `0030`
 * exige, no `COMMIT`, que uma encomenda que chega a `paga` cite um evento com
 * recibo de consumo **neste tenant**. Isto é, a barreira que o KAM-044 escreveu
 * só é satisfazível de dentro de um consumidor — e um `UPDATE` à mão com
 * `causa: "payment.confirmed"` e um `evento_id` inventado é recusado pela base.
 * O que este módulo faz é passar por essa barreira em vez de a contornar.
 *
 * ## Porque é que o `order.paid` não se emite aqui
 *
 * Porque o `transition` já o emite quando o `para` é `paga`
 * (`EVENTO_POR_ESTADO`), na mesma transacção e com o `payloadDePaga`. Emiti-lo
 * aqui dava **dois** `order.paid` por pagamento — e o critério 3 conta-os.
 *
 * ## Porque é que o `paga_via` não se passa
 *
 * Porque ele **deriva da causa**: o `VIA_POR_CAUSA` do `../orders/contrato.ts`
 * mapeia `payment.confirmed → provider_autenticado` e
 * `payment.manual_confirmed → manual_auditado`, que é o critério 5 à letra.
 * Passá-lo por argumento abria a porta a um chamador que dissesse
 * `manual_auditado` sobre um evento do facilitador.
 *
 * ## O que este módulo **não** decide
 *
 * O estado de partida e a ordem. Quem recusa um `payment.*` que chega antes de
 * `aguarda_pagamento` é o `consumir`, pela pré-condição do
 * `ESTADO_PRETENDIDO`. Repetir essa decisão aqui era tê-la em dois sítios, e o
 * sítio que falhasse primeiro decidia.
 *
 * **O que mudou com o KAM-050:** o `consumir` deixou de mandar para a DLQ um
 * pagamento sobre uma encomenda `expirada` ou `cancelada` (ver a
 * `ESTADOS_DE_EXCEPCAO` do `packages/core-ts/src/eventos/estados.ts`). Esses, e
 * o segundo pagamento de uma encomenda já paga, chegam aqui, e o
 * `../orders/late_payment.ts` aplica as quatro regras do `docs/tecnica/03` §6.6.
 */

import { validarPayload } from "@kamba/core-ts/eventos";
import type { ClienteSql, Efeito, Envelope } from "@kamba/core-ts/eventos";

import {
  ACTOR_DO_PAGAMENTO,
  CAUSA_DA_EXPIRACAO,
  CAUSA_DA_REFERENCIA,
  CAUSAS_QUE_PAGAM,
  VIA_POR_CAUSA,
  type CausaQuePaga,
} from "../orders/contrato.ts";
import type { OrderState } from "../orders/contrato.ts";
import { EMISSOES, emitir, payloadDeReembolsoPedido } from "../orders/eventos.ts";
import {
  aplicarPagamentoExcedente,
  excepcionar,
  aplicarPagamentoTardio,
  linhasARefazer,
  ramoDoPagamento,
  type PagamentoRecebido,
} from "../orders/late_payment.ts";
import {
  lerEncomenda,
  transition,
  type Encomendas,
} from "../orders/transition.ts";
import { SQL_TRANCAR_ENCOMENDA } from "../orders/consultas.ts";
import { fixarPrazo, prazoDoEvento } from "../reservations/consumers.ts";
import { ATIVA, TTL_OMISSAO_MS } from "../reservations/contrato.ts";
import {
  commitReservation,
  extendReservation,
  lerReservas,
  releaseReservation,
} from "../reservations/reserve.ts";
import { comecar, SQL_ABRIR_PREPARACAO, SQL_DESFAZER_PREPARACAO, SQL_FECHAR_PREPARACAO } from "../preparacao/index.ts";
import { exigirTenant, repoBase } from "../repo-base/index.ts";
import {
  acompanharPagamento,
  SQL_ABRIR_ACOMPANHAMENTO,
  SQL_DESFAZER_ACOMPANHAMENTO,
  SQL_FECHAR_ACOMPANHAMENTO,
} from "../saida/index.ts";

/**
 * O `motivo` do `payment.failed` quando o valor não bate (critério 6).
 *
 * É um dos **nove** `MOTIVOS_DE_FALHA` da revisão `0029`, que é o domínio que o
 * `payment_charges_motivo_falha_ck` fecha — e não um texto novo: quem abrir a
 * entrada no HND lê o mesmo nome que o ledger escreve.
 *
 * **`valor_divergente` e não `valor`**, e a diferença foi medida: o
 * `../../../../docs/tecnica/04` §5 escreve a forma curta (`motivo='valor'`) e o
 * DDL fecha a coluna na forma longa. Passar a curta dá `23514` — apanhado pelo
 * gerador das mil sequências de `db/tests_pagamentos/test_maquina.py`. Os dois
 * documentos não escrevem o mesmo vocabulário, e quem manda na coluna é o DDL.
 */
export const MOTIVO_DE_VALOR = "valor_divergente";

/**
 * O `provider` que o `payment.failed` leva quando o evento é o manual.
 *
 * O `payment.manual_confirmed` **não tem** `provider` no payload — o contrato
 * fecha-o em `order_id`, `valor_minor`, `currency` e `autenticacao` —, e o
 * `payment.failed` exige-o. O nome é o do adaptador do §3.2 e do ADR-013
 * (`ManualProvider`), e não um valor de enchimento: quem abrir a entrada no HND
 * precisa de saber que não houve facilitador nenhum.
 */
export const PROVIDER_MANUAL = "manual";

/** A versão dos eventos que este consumidor emite. A do mapa da `0035`. */
export const VERSAO_DO_FAILED = 1;

/** O payload do evento não é coerente com o envelope que o trouxe. */
export class PagamentoIncoerenteError extends Error {
  override readonly name = "PagamentoIncoerenteError";

  constructor(envelope: Envelope, orderId: string) {
    super(
      `o ${envelope.tipo} ${envelope.id} agrega por ${envelope.agregado.id} e ` +
        `o payload fala da encomenda ${orderId}: a garantia de ordem foi ` +
        "calculada para o agregado, pelo que aplicar o payload era transitar " +
        "uma encomenda que nunca foi ordenada",
    );
  }
}

/** A encomenda do evento não existe neste tenant. */
export class EncomendaAusenteError extends Error {
  override readonly name = "EncomendaAusenteError";

  constructor(orderId: string) {
    super(
      `a encomenda ${orderId} nao existe neste tenant; o consumir ja verificou ` +
        "o estado dela, pelo que isto e uma corrida ou um soft delete a meio",
    );
  }
}

/** O CAS perdeu: alguém mudou a encomenda entre a leitura e o `UPDATE`. */
export class ConflitoDeTransicaoError extends Error {
  override readonly name = "ConflitoDeTransicaoError";

  constructor(orderId: string, version: number) {
    super(
      `o CAS da encomenda ${orderId} falhou com version ${version}: reler e ` +
        "reavaliar, nunca forcar (§6.2)",
    );
  }
}

/**
 * O evento diz que a autenticação **não** correu bem, e o tipo diz que pagou.
 *
 * O `validarPayload` não a apanha: ele compara o conjunto de nomes de campo de
 * topo contra o catálogo gerado, e `autenticacao` é um objecto encaixado — um
 * `authn_ok: false` lá dentro tem o nome todo certo. O contrato publicado
 * declara-o com `"const": true` nos dois tipos que pagam, pelo que esta classe
 * é a leitura dessa cláusula do lado de quem **aplica** o dinheiro.
 *
 * **Hoje é profundidade e não furo aberto**, e vale dizê-lo: o único produtor
 * é a porta do ledger, e a `payment_evt_payload` da `0035` recusa construir um
 * `payment.confirmed` sem `authn_ok`. Mas a caixa 2 do DoD diz «sem atalho», e
 * as três barreiras que ela enumera estão **todas** do lado do produtor ou da
 * base: o `pagamentoAutenticado` olha para o `actor.kind` e para a causa, e o
 * `order_estado_exige_log` exige o recibo de consumo, que este consumidor
 * acabou de escrever. Nenhuma delas lê o `payload`.
 *
 * Vai para a DLQ pela escada normal, que é o destino certo: um pagamento
 * confirmado sem autenticação é anomalia de dinheiro, e o `PREFIXOS_SEV1`
 * trata `payment.` como Sev1.
 */
export class PagamentoNaoAutenticadoError extends Error {
  override readonly name = "PagamentoNaoAutenticadoError";

  constructor(tipo: string, orderId: string) {
    super(
      `o ${tipo} da encomenda ${orderId} traz authn_ok diferente de true: o ` +
        "contrato declara const true, e uma encomenda nao se paga por um " +
        "evento que diz que a autenticacao falhou (ADR-013)",
    );
  }
}

/** A transição ou o consumo das reservas foram recusados. */
export class EfeitoRecusadoError extends Error {
  override readonly name = "EfeitoRecusadoError";

  constructor(passo: string, motivo: string) {
    super(`o ${passo} do pagamento foi recusado com ${motivo}`);
  }
}

export interface DependenciasDoPagamento {
  /**
   * O nome do consumidor, que vai para o `order_state_log.actor_id`.
   *
   * O `actor_kind` é `sistema` e não é escolha deste módulo: o
   * `order_estado_exige_log` da `0030` exige-o, e o `ACTOR_DO_PAGAMENTO` é a
   * constante que o diz. O `actor_id` é texto e o que faz sentido ali é **quem
   * aplicou** — o consumidor —, não um UUID que não identifica pessoa nenhuma.
   */
  readonly consumer: string;
  /** Chamado com o atraso em segundos entre o evento e o `order.paid`. */
  readonly observarLag?: (segundos: number) => void;
  readonly agora?: () => Date;
  /** KAM-406: uma encomenda paga entra em preparação, se ainda não tinha começado. */
  readonly preparar?: boolean;
  /** A preparação não começou, e o pagamento seguiu sem ela. */
  readonly preparacaoFalhou?: () => void;
  /** KAM-408: uma encomenda paga com a entrega já em curso passa a `em_entrega` ou a `entregue`. */
  readonly acompanharEntrega?: boolean;
  /** A encomenda ficou paga e não acompanhou a entrega: a loja fecha-a no painel. */
  readonly acompanhamentoFalhou?: () => void;
}

/** `tipo` é um dos dois eventos que pagam? */
export function eCausaQuePaga(tipo: string): tipo is CausaQuePaga {
  return (CAUSAS_QUE_PAGAM as readonly string[]).includes(tipo);
}

/**
 * O atraso, em segundos, entre o instante do evento e agora.
 *
 * Função pura e exportada para ter ensaio próprio: o critério 9 mede um p95
 * sobre isto, e um cálculo errado dava um número verde sobre uma fila lenta. Um
 * `ocorrido_em` ilegível devolve `null` em vez de `NaN` — um `NaN` num
 * histograma cai num cesto e não se vê.
 */
export function lagEmSegundos(envelope: Envelope, agora: Date): number | null {
  const instante = Date.parse(envelope.ocorrido_em);
  if (!Number.isFinite(instante)) return null;
  return (agora.getTime() - instante) / 1_000;
}

/**
 * O `payload` do `payment.failed` do critério 6.
 *
 * Exportado para ter ensaio próprio contra o esquema publicado: é um envelope
 * que vai para o HND, e um campo errado chega lá como uma entrada que ninguém
 * consegue ler.
 */
export function payloadDeFalha(
  envelope: Envelope,
  orderId: string,
  motivo: string,
): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    order_id: orderId,
    provider:
      typeof envelope.payload["provider"] === "string"
        ? envelope.payload["provider"]
        : PROVIDER_MANUAL,
    motivo,
  };
  // A `referencia` é **opcional** no contrato, e um `null` não é um `string`:
  // omite-se quando não vem. É a mesma distinção que o `expira_at` do
  // `order.expired` faz no `../orders/eventos.ts`.
  if (typeof envelope.payload["referencia"] === "string") {
    payload["referencia"] = envelope.payload["referencia"];
  }
  return payload;
}

/**
 * O efeito, pronto a dar ao `criarTrabalhadores`.
 *
 * Fábrica e não função nua porque o `consumer` e o relógio entram por
 * dependência: um efeito que lesse o nome do processo de uma variável de
 * ambiente não se conseguia exercitar sem a definir.
 */
export function efeitoDePagamento(deps: DependenciasDoPagamento): Efeito {
  const agora = deps.agora ?? (() => new Date());

  return async function aplicarPagamento(
    bd: ClienteSql,
    envelope: Envelope,
  ): Promise<void> {
    // **Numa constante local, e não `envelope.tipo` repetido.** O
    // `eCausaQuePaga` é uma guarda de tipo, e o TypeScript estreita uma
    // variável com fiabilidade onde o estreitamento de um acesso a propriedade
    // depende de regras que mudaram entre versões. O `VIA_POR_CAUSA[tipo]` lá
    // abaixo precisa do tipo estreitado.
    const tipo = envelope.tipo;
    if (tipo === CAUSA_DA_REFERENCIA) {
      await aplicarReferencia(bd, envelope, deps.consumer, agora);
      return;
    }
    if (tipo === CAUSA_DA_EXPIRACAO) {
      await aplicarExpiracao(bd, envelope, deps.consumer, agora);
      return;
    }
    if (!eCausaQuePaga(tipo)) {
      // Fail-closed. A subscrição deste consumidor são os dois eventos de
      // pagamento, a referência (KAM-279) e a expiração (KAM-289), as duas
      // tratadas acima; um quinto tipo a chegar aqui é configuração errada, e
      // aplicar-lhe o caminho do `paga` era transitar uma encomenda por um
      // evento que ninguém decidiu que paga.
      throw new EfeitoRecusadoError("despacho", `tipo inesperado ${tipo}`);
    }
    // A **forma** do payload antes de tudo, e com a versão do envelope. É a
    // mesma barreira que a linha de emissão do `../orders/eventos.ts` já usa,
    // aplicada na entrada — e o que ela mede é exactamente isto: o conjunto de
    // nomes de campo **de topo** contra o catálogo gerado, mais o tipo e a
    // versão. Não valida tipos, `enum`, `const`, `format`, nem desce aos
    // objectos encaixados.
    //
    // **Dizer «o contrato antes de tudo» era dizer mais do que isto**, e foi o
    // que esta linha dizia: a cláusula que mais importa aqui — o
    // `autenticacao.authn_ok` com `"const": true` — está um nível abaixo do que
    // o `validarPayload` lê. Daí a guarda própria logo a seguir.
    validarPayload(tipo, envelope.versao, envelope.payload);

    const orderId = String(envelope.payload["order_id"]);
    if (orderId !== envelope.agregado.id) {
      throw new PagamentoIncoerenteError(envelope, orderId);
    }

    // O `authn_ok` do contrato, lido do payload. Ver o
    // `PagamentoNaoAutenticadoError` para a razão de ela existir com o
    // produtor a recusar isto a montante.
    //
    // **`!== true` e não `=== false`**: ausente, nulo, `"true"` em cadeia ou
    // `1` são todos «não me foi dito que correu bem», e num caminho de dinheiro
    // isso é uma recusa e não uma coerção.
    const autenticacao = envelope.payload["autenticacao"];
    const autenticado =
      typeof autenticacao === "object" &&
      autenticacao !== null &&
      (autenticacao as Record<string, unknown>)["authn_ok"] === true;
    if (!autenticado) {
      throw new PagamentoNaoAutenticadoError(tipo, orderId);
    }

    await exigirTenant(bd, envelope.tenant_id);
    const repo = repoBase(bd, envelope.tenant_id);
    const e: Encomendas = {
      ctx: {
        tenantId: envelope.tenant_id,
        actor: { kind: ACTOR_DO_PAGAMENTO, id: deps.consumer },
        traceId: envelope.trace_id ?? envelope.id,
      },
      repo,
      emitir: bd,
      agora,
    };

    const antes = await lerEncomenda(e, orderId);
    if (antes === null) throw new EncomendaAusenteError(orderId);

    // **O ramo, pelo estado** (KAM-050, `docs/tecnica/03` §6.6). O consumo já
    // deixou passar o estado — `expirada` pelo `podeTransitar`, a `cancelada` e
    // os já pagos pela `ESTADOS_DE_EXCEPCAO` —, e o que se faz com ele é daqui.
    const ramo = ramoDoPagamento(String(antes["estado"]) as OrderState);
    const pagamento: PagamentoRecebido = {
      orderId,
      eventoId: envelope.id,
      causa: tipo,
      valorMinor: BigInt(String(envelope.payload["valor_minor"])),
      currency: String(envelope.payload["currency"]),
    };
    if (ramo === "apos_cancelamento" || ramo === "duplicado") {
      // **Sem a verificação do valor**, e é de propósito: o pagamento não paga
      // a encomenda, pelo que comparar com o total não decide nada — o que se
      // pede de volta é o que entrou, seja qual for.
      await aplicarPagamentoExcedente(e, pagamento, ramo);
      return;
    }

    // **`BigInt` e não `Number`**, nos dois lados. O `total_minor` é `bigint` na
    // base e o condutor devolve-o como cadeia; um `Number()` acima de 2^53
    // arredonda **em silêncio**, e aqui o arredondamento decide entre pagar a
    // encomenda e emitir um `payment.failed`. É a mesma razão do `lerSeq` do
    // consumo, e vale a dobrar num caminho de dinheiro.
    //
    // **A exactidão que isto compra é do lado da base, e não do evento.** O
    // `valor_minor` do envelope já é um `number` quando chega aqui — o envelope
    // vem da fila por `JSON.parse` —, pelo que o `BigInt(String(...))` canoniza
    // um valor que já passou por um `double`. O que o prende é o produtor: a
    // coluna é `bigint` e o `jsonb` sai da base, pelo que nenhum valor real
    // chega acima de 2^53. O lado que podia perder precisão por nossa conta é o
    // `total_minor`, e esse vem como cadeia.
    const total = BigInt(String(antes["total_minor"]));
    const valor = pagamento.valorMinor;
    if (valor !== total) {
      // O critério 6: **não transita** e gera `payment.failed`. O evento fica
      // consumido — a linha de `events_consumed` do `consumir` confirma com
      // esta transacção —, e é isso que se quer: reentregá-lo produzia outro
      // `payment.failed` sobre a mesma divergência.
      await emitir(bd, envelope.tenant_id, {
        tipo: "payment.failed",
        versao: VERSAO_DO_FAILED,
        orderId,
        payload: payloadDeFalha(envelope, orderId, MOTIVO_DE_VALOR),
      });
      return;
    }

    // O pagamento tardio (regras 1 e 2) re-reserva **antes** de transitar e
    // consome as reservas por dentro; o caminho normal transita e consome aqui.
    //
    // **KAM-289: e o mesmo sobre uma encomenda à espera de pagamento cuja
    // reserva já foi libertada** (a segunda linha da tabela do pagamento tardio
    // do KAM-277). Consumir zero reservas devolvia `ok`, e a encomenda ficava
    // paga sem stock e sem excepção. Nenhum processo automático deixa hoje essa
    // encomenda assim — a expiração liberta e expira na mesma transacção —, mas
    // uma limpeza à mão (KAM-276) deixa. Re-reserva, ou paga com a excepção
    // `pagamento_tardio_sem_stock`, como a regra 2 do `03` §6.6.
    const semReservaViva =
      ramo === "normal" && (await linhasARefazer(e, orderId)).length > 0;
    const tardio =
      ramo === "tardio" || semReservaViva
        ? await aplicarPagamentoTardio(e, pagamento, Number(antes["version"]))
        : null;
    const resultado =
      tardio !== null
        ? tardio.resultado
        : await transition(e, {
            orderId,
            para: "paga",
            expectedVersion: Number(antes["version"]),
            causa: { causa: tipo, eventoId: envelope.id },
          });
    if (resultado.tipo === "conflito") {
      throw new ConflitoDeTransicaoError(orderId, resultado.estado.version);
    }
    if (resultado.tipo === "erro") {
      throw new EfeitoRecusadoError("transition", resultado.erro);
    }

    // As reservas, **depois** da transição e na mesma transacção. A ordem é a do
    // §6.2 («reservas `consumida`» é efeito da aresta), e é idempotente pelo
    // `estado = 'ativa'` do `SQL_CONSUMIR`: uma encomenda sem reservas muda zero
    // linhas e devolve `ok`, que é o caso de uma venda de serviço. No ramo
    // tardio o `aplicarPagamentoTardio` já as consumiu, e a segunda chamada muda
    // zero linhas.
    const reservas = await commitReservation({ repo }, orderId);
    if (reservas.tipo === "erro") {
      throw new EfeitoRecusadoError("commitReservation", reservas.erro);
    }

    // KAM-406: a preparação começa com o pagamento, na mesma transacção. Uma encomenda em
    // numerário que a loja já preparou fica onde estava. A paga sem stock não entra: a loja
    // tem primeiro de resolver a excepção, e começa-a à mão se conseguir o artigo.
    //
    // **Uma avaria aqui nunca desfaz o pagamento**: o `SAVEPOINT` deita fora só a preparação, a
    // encomenda fica paga, e a página da loja mostra-a por começar.
    if (deps.preparar === true && tardio?.tipo !== "sem_stock") {
      await bd.query(SQL_ABRIR_PREPARACAO);
      try {
        await comecar(
          { cliente: bd, tenantId: envelope.tenant_id, actor: e.ctx.actor, agora: agora() },
          orderId,
          "pagamento",
          envelope.id,
        );
        await bd.query(SQL_FECHAR_PREPARACAO);
      } catch {
        await bd.query(SQL_DESFAZER_PREPARACAO);
        deps.preparacaoFalhou?.();
      }
    }

    // KAM-408: o dinheiro à porta. A mesma regra: uma avaria aqui deixa a encomenda paga.
    if (deps.acompanharEntrega === true) {
      await bd.query(SQL_ABRIR_ACOMPANHAMENTO);
      try {
        await acompanharPagamento(e, orderId, resultado.estado.version);
        await bd.query(SQL_FECHAR_ACOMPANHAMENTO);
      } catch {
        await bd.query(SQL_DESFAZER_ACOMPANHAMENTO);
        deps.acompanhamentoFalhou?.();
      }
    }

    // **Observa-se aqui, e isso sobre-conta num `COMMIT` que falhe.** O efeito
    // corre dentro da transacção do `consumir`, e o `COMMIT` é depois dele:
    // se falhar, o atraso ficou contado para uma transição que não aconteceu.
    // O sítio certo era um gancho depois do `COMMIT`, e **o laço não tem
    // nenhum** — está dito na ressalva 7 de `docs/consumo.md`. Fica declarado
    // em vez de calado: a alternativa era não medir o critério 9 de todo, e um
    // `COMMIT` que falha deixa também uma entrada na DLQ, pelo que a
    // sobre-contagem é visível ao lado de um sinal que a explica.
    const lag = lagEmSegundos(envelope, agora());
    if (lag !== null) deps.observarLag?.(lag);

    // O `paga_via` **não** se verifica aqui, e a razão é a nota do módulo: ele
    // deriva da causa dentro do `transition`. O que se afirma é o que o
    // `VIA_POR_CAUSA` promete, para que um mapa alterado sem ensaio apareça
    // como erro e não como uma encomenda paga pela via errada.
    const via = VIA_POR_CAUSA[tipo];
    if (resultado.estado.pagaVia !== via) {
      throw new EfeitoRecusadoError(
        "paga_via",
        `esperava ${via} e a base ficou com ${String(resultado.estado.pagaVia)}`,
      );
    }
  };
}

/**
 * **KAM-279 (1A do KAM-277): a referência emitida passa a encomenda a
 * `aguarda_pagamento`**, na transacção do consumo, e fixa o prazo das reservas.
 *
 * ```text
 * 0  o payload contra o contrato, e o order_id contra o agregado
 * 1  ler a encomenda; só `criada` transita (os outros onze chegam pela
 *    `ESTADOS_DE_EXCEPCAO` e não mudam de estado: uma encomenda já paga, uma
 *    `expirada` cujo pagamento é o tardio do KAM-050). Em `aguarda_pagamento` é a
 *    cobrança de quem mudou de meio: se vive mais, a reserva acompanha-a (KAM-398)
 * 2  recusar o que não pode ter referência: à espera do dono (8A), ou com valor
 *    ou moeda diferentes do total — vai à DLQ, que é Sev1 para `payment.`
 * 3  `fixarPrazo` das reservas provisórias, com o `expira_at` da referência
 * 4  sem reserva activa, recusar: uma encomenda em `aguarda_pagamento` sem
 *    stock guardado pagava-se sem stock (a tabela do pagamento tardio do KAM-277)
 * 5  `transition(... para: "aguarda_pagamento" ...)`, com a causa e o evento
 * ```
 *
 * **Não emite nada**: o `aguarda_pagamento` não tem evento no `EVENTO_POR_ESTADO`,
 * e quem leva a referência ao cliente lê o próprio `payment.reference_issued`
 * (7A, KAM-284).
 */
async function aplicarReferencia(
  bd: ClienteSql,
  envelope: Envelope,
  consumer: string,
  agora: () => Date,
): Promise<void> {
  validarPayload(envelope.tipo, envelope.versao, envelope.payload);
  const orderId = String(envelope.payload["order_id"]);
  if (orderId !== envelope.agregado.id) {
    throw new PagamentoIncoerenteError(envelope, orderId);
  }
  await exigirTenant(bd, envelope.tenant_id);
  const repo = repoBase(bd, envelope.tenant_id);
  const e: Encomendas = {
    ctx: {
      tenantId: envelope.tenant_id,
      actor: { kind: ACTOR_DO_PAGAMENTO, id: consumer },
      traceId: envelope.trace_id ?? envelope.id,
    },
    repo,
    emitir: bd,
    agora,
  };

  await repo.noTenant(SQL_TRANCAR_ENCOMENDA, [orderId]);
  const antes = await lerEncomenda(e, orderId);
  if (antes === null) throw new EncomendaAusenteError(orderId);
  const reservas = { repo, agora };
  const fimDaReferencia = {
    orderId,
    validaAte: typeof envelope.payload["expira_at"] === "string" ? envelope.payload["expira_at"] : null,
  };
  if (String(antes["estado"]) === "aguarda_pagamento" && fimDaReferencia.validaAte !== null) {
    // Zero linhas é o normal: a mudança não esticou o prazo, ou o evento é repetido. O
    // `expira_at` da encomenda fica o da primeira: só vai no `order.expired`, e quem expira
    // é a cobrança.
    const ate = prazoDoEvento(agora(), fimDaReferencia, TTL_OMISSAO_MS);
    await extendReservation(reservas, orderId, ate.toISOString());
    return;
  }
  if (String(antes["estado"]) !== "criada") return;

  // Só se cobra a que não espera pela loja, ou a que ela já aceitou (KAM-432).
  if (!["nao_aplicavel", "confirmada"].includes(String(antes["confirmacao_dono"]))) {
    throw new EfeitoRecusadoError(
      "referencia",
      "encomenda que a loja ainda nao aceitou, ou que recusou",
    );
  }
  const valor = BigInt(String(envelope.payload["valor_minor"]));
  if (
    valor !== BigInt(String(antes["total_minor"])) ||
    String(envelope.payload["currency"]) !== String(antes["currency"])
  ) {
    throw new EfeitoRecusadoError("referencia", "valor ou moeda diferentes do total");
  }

  const fixadas = await fixarPrazo(reservas, fimDaReferencia, TTL_OMISSAO_MS);
  if (fixadas.tipo === "erro") {
    throw new EfeitoRecusadoError("fixarPrazo", fixadas.erro);
  }
  const activas = (await lerReservas(reservas, orderId)).filter(
    (r) => r.estado === ATIVA,
  );
  if (activas.length === 0) {
    throw new EfeitoRecusadoError("referencia", "encomenda sem reserva activa");
  }
  // O `SQL_CONFIRMAR` recusa um prazo acima do tecto das 72 h contadas da
  // reserva: uma referência que viva mais deixava a reserva provisória, com o
  // prazo dos dois minutos já passado, e a encomenda a herdá-lo. Não se
  // transita com um prazo que não é o da cobrança.
  if (activas.some((r) => r.confirmadaAt === null)) {
    throw new EfeitoRecusadoError("fixarPrazo", "prazo da referencia fora do tecto das 72 h");
  }
  // O fim da encomenda é o da reserva que vive mais: é até lá que o stock está
  // guardado, e é esse o instante que o `order.expired` levará (KAM-280, 9A).
  const expiraAt = activas
    .map((r) => new Date(r.expiraAt))
    .reduce((a, b) => (a.getTime() >= b.getTime() ? a : b))
    .toISOString();

  const resultado = await transition(e, {
    orderId,
    para: "aguarda_pagamento",
    expectedVersion: Number(antes["version"]),
    causa: { causa: envelope.tipo, eventoId: envelope.id },
    expiraAt,
  });
  if (resultado.tipo === "conflito") {
    throw new ConflitoDeTransicaoError(orderId, resultado.estado.version);
  }
  if (resultado.tipo === "erro") {
    throw new EfeitoRecusadoError("transition", resultado.erro);
  }
}

/**
 * **KAM-289 (1A): a cobrança expirada passa a encomenda a `expirada`**, na
 * transacção do consumo, e liberta a reserva na mesma.
 *
 * ```text
 * 0  o payload contra o contrato, e o order_id contra o agregado
 * 1  ler a encomenda; só `aguarda_pagamento` expira (os outros dez chegam pela
 *    `ESTADOS_DE_EXCEPCAO` e não mudam nada: paga entretanto, já expirada,
 *    cancelada; a `criada` adia no consumo e não chega aqui)
 * 2  libertar as reservas activas, com o stock de volta (`releaseReservation`)
 * 3  `transition(... para: "expirada" ...)`, que emite o `order.expired`
 * ```
 *
 * **A ordem «reconciliar, libertar, expirar» está repartida por dois serviços, e
 * é a decisão do fundador.** O serviço de pagamentos reconciliou antes de
 * escrever o `cobranca_expirada`: este evento só existe sobre uma cobrança que
 * a volta limpa disse por pagar. Os passos 2 e 3 correm na **mesma** transacção,
 * com o recibo de consumo: ou a reserva sai e a encomenda expira, ou nenhuma
 * das duas — nenhuma paragem deixa a reserva libertada com a encomenda à espera
 * de pagamento. Uma segunda entrega é `duplicado` no consumo, e uma encomenda
 * já `expirada` não volta a libertar nada.
 *
 * Um pagamento que chegue depois é o `tardio` do serviço, que confirma (3A): o
 * `payment.confirmed` passa na mesma fila, a seguir a este, e encontra a
 * encomenda `expirada` — as regras 1 e 2 do `03` §6.6.
 */
/**
 * As partes que a loja já tinha confirmado da cobrança que expirou (KAM-403). Uma a uma, porque
 * são transferências separadas: o extracto do banco casa cada entrada com a devolução do mesmo
 * valor (KAM-404), e uma só com a soma fazia devolver outra vez.
 */
export const SQL_PARTES_DA_EXPIRADA = `
  SELECT m.valor_declarado_minor AS recebido_minor, c.currency
    FROM (SELECT p.id, p.tenant_id, p.currency
            FROM platform.payment_charges p
           WHERE p.tenant_id = $1 AND p.order_id = $2 AND p.estado = 'expirada'
           ORDER BY p.tentativa DESC
           LIMIT 1) c
    JOIN platform.manual_confirmations m
      ON m.tenant_id = c.tenant_id AND m.charge_id = c.id AND m.decisao = 'parcial'
   ORDER BY m.criado_at, m.id
`;

async function aplicarExpiracao(
  bd: ClienteSql,
  envelope: Envelope,
  consumer: string,
  agora: () => Date,
): Promise<void> {
  validarPayload(envelope.tipo, envelope.versao, envelope.payload);
  const orderId = String(envelope.payload["order_id"]);
  if (orderId !== envelope.agregado.id) {
    throw new PagamentoIncoerenteError(envelope, orderId);
  }
  await exigirTenant(bd, envelope.tenant_id);
  const repo = repoBase(bd, envelope.tenant_id);
  const e: Encomendas = {
    ctx: {
      tenantId: envelope.tenant_id,
      actor: { kind: ACTOR_DO_PAGAMENTO, id: consumer },
      traceId: envelope.trace_id ?? envelope.id,
    },
    repo,
    emitir: bd,
    agora,
  };

  await repo.noTenant(SQL_TRANCAR_ENCOMENDA, [orderId]);
  const antes = await lerEncomenda(e, orderId);
  if (antes === null) throw new EncomendaAusenteError(orderId);
  // O cliente cancelou (KAM-399), e a loja confirmou depois uma parte que já vinha a caminho.
  if (String(antes["estado"]) === "cancelada") {
    await devolverPartes(bd, envelope.tenant_id, repo, orderId);
    return;
  }
  // O cliente mudou de meio e pagou pela referência antiga (KAM-555), e desta a loja já tinha recebido uma parte.
  if (ramoDoPagamento(String(antes["estado"]) as OrderState) === "duplicado") {
    const partes = await devolverPartes(bd, envelope.tenant_id, repo, orderId, "pagamento_duplicado");
    // É por ela que o cliente e a loja leem que há dinheiro a mais (KAM-554). Uma só, tenha as partes que tiver.
    if (partes > 0) await excepcionar(e, { orderId, eventoId: envelope.id }, "pagamento_duplicado");
    return;
  }
  if (String(antes["estado"]) !== "aguarda_pagamento") return;

  const libertadas = await releaseReservation({ repo, agora }, orderId, "expirada");
  if (libertadas.tipo === "erro") {
    throw new EfeitoRecusadoError("releaseReservation", libertadas.erro);
  }
  // O `order.expired` leva o fim da encomenda, que a referência fixou; só se a
  // encomenda não o tiver (não devia: o `aplicarReferencia` fixa-o) entra o do
  // evento, que é o fim da validade da cobrança.
  const resultado = await transition(e, {
    orderId,
    para: "expirada",
    expectedVersion: Number(antes["version"]),
    causa: { causa: envelope.tipo, eventoId: envelope.id },
    ...(antes["expira_at"] === null || antes["expira_at"] === undefined
      ? { expiraAt: String(envelope.payload["expira_at"]) }
      : {}),
  });
  if (resultado.tipo === "conflito") {
    throw new ConflitoDeTransicaoError(orderId, resultado.estado.version);
  }
  if (resultado.tipo === "erro") {
    throw new EfeitoRecusadoError("transition", resultado.erro);
  }
  await devolverPartes(bd, envelope.tenant_id, repo, orderId);
}

/** O pedido fechou, ou pagou-se por outra cobrança, com uma parte do dinheiro na loja (KAM-403): abre-se um caso por cada uma. */
async function devolverPartes(
  bd: ClienteSql,
  tenantId: string,
  repo: ReturnType<typeof repoBase>,
  orderId: string,
  motivo: "pagamento_apos_cancelamento" | "pagamento_duplicado" = "pagamento_apos_cancelamento",
): Promise<number> {
  const partes = await repo.noTenant(SQL_PARTES_DA_EXPIRADA, [orderId]);
  for (const parte of partes) {
    const recebido = BigInt(String(parte["recebido_minor"]));
    await emitir(bd, tenantId, {
      ...EMISSOES.reembolso,
      orderId,
      payload: payloadDeReembolsoPedido(orderId, motivo, recebido, String(parte["currency"])),
    });
  }
  return partes.length;
}
