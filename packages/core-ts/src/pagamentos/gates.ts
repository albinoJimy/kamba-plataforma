/**
 * G2–G7: o que o *worker* decide antes de escrever no ledger (KAM-053).
 *
 * Os «Detalhes Técnicos» do bloco escrevem «o *worker* avalia G2–G7 e escreve
 * `pagamento_recebido` + `pagamento_confirmado`/`pagamento_divergente`». Esta é
 * a parte **avaliar**, isolada numa função pura.
 *
 * ## Porque é pura, e porque é que isso não é uma fuga
 *
 * A orquestração do *worker* — ler o *inbox*, abrir transacção, chamar a porta,
 * marcar o recibo — é I/O, e vive no serviço `pay` (`services/pay/src/worker.ts`,
 * KAM-278). O que **não** tem de esperar pelo serviço é
 * a decisão: dado o estado da cobrança e um evento já autenticado, que *gate*
 * falha e o que se escreve. Essa é uma função da tabela do §5 e de nada mais, e
 * uma função dessas prova-se sem base de dados nem fila.
 *
 * O que fica por fazer, e está dito no relatório: o processo que liga isto ao
 * `append_payment_event`. O que **não** fica frouxo é a barreira — mesmo um
 * *worker* mal escrito não consegue escrever `paga` sem passar pela porta, que
 * é a razão de o ledger não confiar nesta função para nada.
 *
 * ## G1 não está aqui, e G8 também não
 *
 * O **G1** (origem autenticada) é do *handler*: `hooks.ts` chama o
 * `verifyCallback` e devolve 401 quando ele lança. Um evento que chegue aqui já
 * passou G1 — ou veio por `status()`, que é a outra forma do §5 — e é por isso
 * que o parâmetro se chama `VerifiedEvent`.
 *
 * O **G8** (limites da confirmação humana, M-2..M-5) é do **KAM-054**: só se
 * aplica ao `ManualProvider`, e os tectos que ele mede são *propostas* a
 * calibrar no Piloto. Avaliá-lo aqui era inventar os valores.
 */

import type { Minor, Moeda, Uuid, VerifiedEvent } from "./tipos.ts";

/** Os *gates* que esta função avalia, pela ordem do §5. */
export const GATES_DO_WORKER = ["G2", "G3", "G4", "G5", "G6", "G7"] as const;
export type GateDoWorker = (typeof GATES_DO_WORKER)[number];

/** Os estados em que uma cobrança aceita um pagamento (G6). */
export const ESTADOS_QUE_ACEITAM = [
  "emitida",
  "aguarda_cliente",
  "pendente_confirmacao",
] as const;

/**
 * `expirada` aceita **com a regra do pagamento tardio** (G6, `03` §6.6).
 *
 * Fica à parte e não dentro de `ESTADOS_QUE_ACEITAM` porque não é o mesmo
 * facto: o §7.1 desenha `expirada --> paga: pagamento tardio autenticado`, e o
 * §6.6 do documento 03 põe condições que **este módulo não conhece** — se a
 * reserva se consegue refazer. O *ledger* confirma (o dinheiro é real), e o
 * que fazer à encomenda decide-o o COM ao ler o `payment.confirmed` (KAM-289).
 */
export const ESTADO_TARDIO = "expirada" as const;

/**
 * `cancelada` aceita, **com a encomenda por cancelar** (KAM-555). O cliente mudou de meio de
 * pagamento (KAM-400) e pagou a referência que já tinha: o valor e a conta são os certos, e o
 * dinheiro é da encomenda. Guardar só o facto deixava-a por pagar, com o cliente a dever o que
 * já pagou. Segue o caminho do tardio: a cobrança passa a `paga`, e o COM paga a encomenda ou,
 * se ela já estiver paga, abre a devolução.
 */
export const ESTADO_ANULADO = "cancelada" as const;

/**
 * Os estados em que um `duplo` é o F-08 — **a cobrança já foi paga** — e só
 * esses escrevem `pagamento_duplicado` (KAM-197).
 *
 * Desde a revisão `0051` o `pagamento_duplicado` sai como `payment.confirmed`, que
 * é o que a regra 4 do KAM-050 lê. Fora destes três estados ele mentia: o G6
 * devolve `duplo` também em `iniciada`, `falhada` e `cancelada`, e numa
 * `falhada` por valor divergente (F-02) a encomenda continua em
 * `aguarda_pagamento` — um `payment.confirmed` pagava-a sem o humano que o F-02
 * exige. Achado da revisão adversarial. **Nos outros, fica o facto**
 * (`pagamento_recebido`) e mais nada, como no `divergente` fora de `emitida`:
 * ops é alertado pelo veredicto, e quem decide é uma pessoa.
 *
 * **Com uma excepção (KAM-399): a cobrança `cancelada` de uma encomenda também `cancelada`.** Aí
 * não há nada a pagar, e o COM abre a devolução ao ler o `payment.confirmed`. Com a encomenda
 * viva, a `cancelada` não é um `duplo`: ver o `ESTADO_ANULADO`.
 */
export const ESTADOS_DO_DUPLICADO = [
  "paga",
  "reembolso_pendente",
  "reembolsada",
] as const;

/** A cobrança, como o *worker* a lê (G3 já resolvido: ela existe). */
export type CobrancaParaGates = {
  readonly chargeId: Uuid;
  readonly accountId: Uuid;
  readonly referencia: string | null;
  readonly amountMinor: Minor;
  readonly currency: Moeda;
  readonly estado: string;
  /** A encomenda dela cancelou-se (KAM-399)? Sem se dizer, é como não. */
  readonly encomendaCancelada?: boolean;
};

/** A conta que o *token* resolveu, para o G2. */
export type ContaParaGates = {
  readonly accountId: Uuid;
  readonly entidade: string | null;
  readonly posId: string | null;
};

/** O que o evento diz sobre a conta de destino, quando o diz (G2). */
export type DestinoDoEvento = {
  readonly entidade?: string | null;
  readonly posId?: string | null;
};

/**
 * O veredicto. Chama-se `VeredictoDosGates` e nao `Veredicto` porque o
 * `conformidade.ts` (KAM-052) ja exporta um `Veredicto` — o da suite de
 * conformidade do §3.5 —, e dois tipos com o mesmo nome no `index.ts` do modulo
 * davam `TS2300`. Medido no gate 2. O sufixo e feio e e preferivel a renomear o
 * tipo de um ticket fundido.
 */
export type VeredictoDosGates =
  /** G2–G7 todos cumpridos: confirma. */
  | { readonly tipo: "confirmado" }
  /**
   * G6 em `expirada`: autenticado; confirma, e o COM aplica o `03` §6.6. Ou em `cancelada` com
   * a encomenda viva (KAM-555), e o estado vai aqui porque quem chama alerta só nessa.
   */
  | { readonly tipo: "tardio"; readonly estadoDaCobranca: typeof ESTADO_TARDIO | typeof ESTADO_ANULADO }
  /** G7: já registado. 200 sem efeito, recibo `duplicado`. */
  | { readonly tipo: "duplicado" }
  /** G3: não há cobrança. Alerta a ops; **não** reconhece no facilitador. */
  | { readonly tipo: "orfao" }
  /** G2, G4, G5: divergência com motivo. */
  | {
      readonly tipo: "divergente";
      readonly gate: GateDoWorker;
      readonly motivo: MotivoDeDivergencia;
      /**
       * O estado da cobrança quando a divergência foi vista.
       *
       * Vai no veredicto porque o `escritasDoVeredicto` precisa dele: o §7.1
       * desenha a aresta do `pagamento_divergente` **só** a partir de
       * `emitida`, e escrevê-la de outro estado faz a porta reverter a
       * transacção inteira — ver o `escritasDoVeredicto`.
       */
      readonly estadoDaCobranca: string;
    }
  /** G6 num estado terminal ou já pago. */
  | {
      readonly tipo: "duplo";
      readonly gate: "G6";
      /**
       * O estado da cobrança, pela razão do `divergente`: o
       * `escritasDoVeredicto` só escreve `pagamento_duplicado` nos
       * `ESTADOS_DO_DUPLICADO` (KAM-197), ou quando não há encomenda a pagar.
       */
      readonly estadoDaCobranca: string;
      /** Ver o `CobrancaParaGates.encomendaCancelada`. */
      readonly encomendaCancelada: boolean;
    };

/**
 * Os motivos, com os nomes do `payment_charges.motivo_falha` do §6.2.
 *
 * São os nomes canónicos e não uma lista paralela: o que o *worker* decide
 * aqui é o que o `p_motivo` da porta leva, e o que a porta escreve na cobrança
 * quando ela passa a `falhada`. Duas listas com os mesmos significados é como
 * nasce uma divergência de vocabulário.
 */
export type MotivoDeDivergencia =
  | "entidade_divergente"
  | "valor_divergente"
  | "referencia_divergente";

export type EntradaDosGates = {
  readonly evento: VerifiedEvent;
  readonly conta: ContaParaGates;
  readonly destino?: DestinoDoEvento;
  /** `null` quando o G3 falha: não há cobrança para `(conta, referência)`. */
  readonly cobranca: CobrancaParaGates | null;
  /** O G7: esta entrega já está no ledger? */
  readonly jaRegistado: boolean;
  /**
   * O facilitador devolve sempre o `chargeId` nos `custom_fields` (o RPS:
   * enviamo-lo em cada referência, e o `E2` §1.2 dá como CONFIRMADO que passa
   * para o pagamento). Com `true`, um evento sem ele não é de cobrança nossa.
   */
  readonly exigeChargeId?: boolean;
};

/**
 * Avalia G2–G7 **pela ordem do §5**, e devolve o primeiro que falha.
 *
 * A ordem não é cosmética. O G7 (repetido) vem **antes** do G6 (estado
 * compatível), e isso tem uma consequência medida: a reentrega de um callback
 * de um pagamento que já confirmou tem a cobrança em `paga` — isto é, falha
 * G6 — e o que o §7.2 manda devolver é o F-01 («200, sem efeito», recibo
 * `duplicado`) e não o F-08 (pagamento duplo, que é um **segundo** pagamento
 * real). Avaliar G6 primeiro transformava toda a reentrega num caso de
 * reembolso.
 *
 * E o G3 vem antes de tudo, porque sem cobrança nenhum dos outros tem com o que
 * comparar.
 */
export function avaliarGates(entrada: EntradaDosGates): VeredictoDosGates {
  const { evento, conta, cobranca, destino, jaRegistado } = entrada;

  // G3: cobrança existente para `(provider, account_id, referencia)`.
  if (cobranca === null) {
    return { tipo: "orfao" };
  }
  // G3 e G5: a cobrança é a do `chargeId` dos `custom_fields`, quando o
  // facilitador o devolve (§5: «e `chargeId` em `custom_fields`»). O mesmo
  // critério do `reconcile.ts` para «é nossa»: as duas vias dizem o mesmo.
  if (
    (evento.providerChargeId != null && evento.providerChargeId !== cobranca.chargeId) ||
    (entrada.exigeChargeId === true && evento.providerChargeId == null)
  ) {
    return { tipo: "orfao" };
  }

  // G7: não repetido. **Antes do G6** — ver o cabeçalho.
  if (jaRegistado) {
    return { tipo: "duplicado" };
  }

  // G2: conta correcta. A conta do *token* tem de ser a da cobrança, e a
  // entidade/POS do evento tem de bater com a conta — quando o facilitador os
  // devolve. Quando não os devolve, **não se inventa um veredicto**: a primeira
  // metade do G2 (a conta) basta-se, e a segunda não se pode avaliar.
  const divergente = (
    gate: GateDoWorker,
    motivo: MotivoDeDivergencia,
  ): VeredictoDosGates => ({
    tipo: "divergente",
    gate,
    motivo,
    estadoDaCobranca: cobranca.estado,
  });

  if (conta.accountId !== cobranca.accountId) {
    return divergente("G2", "entidade_divergente");
  }
  if (
    destino?.entidade != null &&
    conta.entidade != null &&
    !mesmaEntidade(destino.entidade, conta.entidade)
  ) {
    return divergente("G2", "entidade_divergente");
  }
  if (destino?.posId != null && conta.posId != null && destino.posId !== conta.posId) {
    return divergente("G2", "entidade_divergente");
  }

  // G4: valor exacto e moeda `AOA`. **Exacto nos dois sentidos** — a mais
  // também é divergência (F-02: «a menos ou a mais»), e é a parte que uma
  // comparação `>=` deixava passar.
  if (evento.valor !== cobranca.amountMinor || evento.currency !== cobranca.currency) {
    return divergente("G4", "valor_divergente");
  }

  // G5: referência bate com a cobrança. Quando a cobrança não tem referência
  // (um `express_push`), não há nada para comparar e o G5 não se aplica.
  if (
    cobranca.referencia !== null &&
    evento.referencia != null &&
    evento.referencia !== cobranca.referencia
  ) {
    return divergente("G5", "referencia_divergente");
  }

  // G6: estado compatível.
  if ((ESTADOS_QUE_ACEITAM as readonly string[]).includes(cobranca.estado)) {
    return { tipo: "confirmado" };
  }
  if (cobranca.estado === ESTADO_TARDIO) {
    return { tipo: "tardio", estadoDaCobranca: ESTADO_TARDIO };
  }
  if (cobranca.estado === ESTADO_ANULADO && cobranca.encomendaCancelada !== true) {
    return { tipo: "tardio", estadoDaCobranca: ESTADO_ANULADO };
  }
  return {
    tipo: "duplo",
    gate: "G6",
    estadoDaCobranca: cobranca.estado,
    encomendaCancelada: cobranca.encomendaCancelada === true,
  };
}

/**
 * A mesma entidade, dita de duas formas (KAM-278).
 *
 * A entidade EMIS e um numero de cinco algarismos que a conta guarda como
 * texto (`00123`). O facilitador pode devolve-la como numero JSON (`123`), e o
 * `lerPagamentoRps` le-a como `"123"`: comparada como texto, um pagamento certo
 * saia `divergente` no G2 (medido pelo KAM-267 contra um servidor local). **So
 * se tiram os zeros a esquerda quando os dois lados sao so algarismos**; tudo o
 * resto compara-se como esta, e `"00123"` contra `"12300"` continua diferente.
 *
 * A forma real so a *sandbox* a mostra; isto trata as duas que se conhecem, e
 * reverte-se aqui se a forma real for outra.
 */
export function mesmaEntidade(a: string, b: string): boolean {
  if (a === b) return true;
  const algarismos = /^[0-9]+$/;
  if (!algarismos.test(a) || !algarismos.test(b)) return false;
  const semZeros = (t: string): string => t.replace(/^0+(?=[0-9])/, "");
  return semZeros(a) === semZeros(b);
}

/**
 * O que o *worker* escreve no ledger, por veredicto, pela ordem do §5.1.
 *
 * O `pagamento_recebido` vem **primeiro** em todos os veredictos que o têm: o
 * facto antes do juízo, que é a razão de o ledger separar factos de decisões
 * (§6.1). O `duplicado` não escreve nada — o
 * `payment_events_entrega_uq` já tem a linha, e escrever outra era repetir o
 * facto que o G7 diz que já existe.
 */
export function escritasDoVeredicto(
  veredicto: VeredictoDosGates,
): readonly { readonly tipo: string; readonly decisao: string }[] {
  switch (veredicto.tipo) {
    case "confirmado":
      return [
        { tipo: "pagamento_recebido", decisao: "informativo" },
        { tipo: "pagamento_confirmado", decisao: "aceite" },
      ];
    case "tardio":
      // F-07 do `04`: o recebido **e** a confirmação, que a `next_state` aceita
      // de `expirada` (`0032`) e de `cancelada` (`0196`). A primeira versão escrevia só o facto e dizia
      // que o COM chamaria a porta outra vez; ninguém a chamava, e a fila do
      // facilitador limpava-se a seguir — o pagamento ficava só no registo
      // (achado do KAM-277). Decisão 3A do fundador (KAM-289, 2026-12-03): o
      // `payment.confirmed` sai, e o COM aplica o `03` §6.6 — re-reserva ou
      // paga com excepção sobre a `expirada`, excepção e reembolso sobre a
      // `cancelada`.
      return [
        { tipo: "pagamento_recebido", decisao: "informativo" },
        { tipo: "pagamento_confirmado", decisao: "aceite" },
      ];
    case "divergente":
      // **A decisão só se escreve de onde o §7.1 a desenha.**
      //
      // O `pagamento_divergente` é aresta a partir de `emitida` e de mais
      // nenhum estado (dívida 166). A primeira versão prescrevia-o sempre, e a
      // revisão adversarial mediu a consequência: a partir de
      // `aguarda_cliente` ou de `pendente_confirmacao` a porta levanta
      // `check_violation` e **reverte a transacção inteira**, incluindo o
      // `pagamento_recebido` que a precede — isto é, o facto perdia-se por
      // causa da decisão.
      //
      // Onde a aresta não existe, fica o **facto** (que é o que o §5.1 manda
      // escrever primeiro, e nunca falha) e a cobrança não se move. O veredicto
      // continua a dizer `divergente`, pelo que ops é alertado do mesmo modo;
      // o que não acontece é perder o registo.
      return veredicto.estadoDaCobranca === "emitida"
        ? [
            { tipo: "pagamento_recebido", decisao: "informativo" },
            { tipo: "pagamento_divergente", decisao: "rejeitada" },
          ]
        : [{ tipo: "pagamento_recebido", decisao: "informativo" }];
    case "orfao":
      // **Nada vai para o ledger, e a revisão adversarial mostrou porquê.**
      //
      // A primeira versão prescrevia aqui `pagamento_orfao`, e esse evento é
      // **impossível de escrever**: um órfão é, por definição, um pagamento
      // *sem* cobrança (G3), e a única porta exige um `charge_id` que exista e
      // seja visível, numa coluna `NOT NULL` com FK. Medido: a chamada devolve
      // `23514 … a cobranca … nao existe ou nao e visivel`.
      //
      // Prescrever uma escrita impossível é pior do que não prescrever
      // nenhuma: o *worker* que a seguisse à letra abortava a transacção e
      // repetia o callback para sempre.
      //
      // O que o §8 manda fazer com um órfão é o que fica: **não reconhecer no
      // facilitador** (a fila dele reentrega, e o G7 absorve) e **alertar
      // ops**. O registo é o recibo `ignorado` no `payment_callbacks_inbox` —
      // que não tem `tenant_id` e por isso não precisa de cobrança — e o
      // alerta. O `tipo_evento` `pagamento_orfao` fica no domínio do §6.2 sem
      // caminho de escrita, e está na dívida documental 169.
      return [];
    case "duplo":
      // F-08: o segundo pagamento autenticado sobre uma cobrança já paga. **Só
      // aí**: ver o `ESTADOS_DO_DUPLICADO` — o `pagamento_duplicado` chega ao
      // COM como `payment.confirmed` desde a revisão `0051` (KAM-197).
      return (ESTADOS_DO_DUPLICADO as readonly string[]).includes(
        veredicto.estadoDaCobranca,
      ) || (veredicto.encomendaCancelada && veredicto.estadoDaCobranca === "cancelada")
        ? [
            { tipo: "pagamento_recebido", decisao: "informativo" },
            { tipo: "pagamento_duplicado", decisao: "informativo" },
          ]
        : [{ tipo: "pagamento_recebido", decisao: "informativo" }];
    case "duplicado":
      return [];
  }
}

/** O recibo que o *worker* escreve no `payment_callbacks_inbox` (§5.1). */
export function reciboDoVeredicto(
  veredicto: VeredictoDosGates,
): "processado" | "duplicado" | "ignorado" {
  if (veredicto.tipo === "duplicado") return "duplicado";
  if (veredicto.tipo === "orfao") return "ignorado";
  return "processado";
}
