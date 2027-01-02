/**
 * As rotas da API interna do COM sobre o carrinho e as encomendas (KAM-431).
 *
 * O caminho de cada uma está na tabela `TRATADORES` do `interna.ts`, que é também
 * quem autentica e responde. Ver o `comum.ts`.
 */

import { eUuid, ok, type OrderFilter, type OrderState, type OrderView } from "../port/index.ts";
import { DRAFT_ID_MAXIMO, type PedidoDeCriacao, type RascunhoDoCarrinho } from "../orders/index.ts";
import { quemCancela, type QuemCancela } from "../cancelamento/index.ts";
import { semPonto } from "../levantamento/index.ts";
import { eMeio } from "../meios/index.ts";
import { eEstadoDaPreparacao } from "../preparacao/index.ts";
import {
  eEstadoDaEntrega,
  eMotivoDaFalha,
  ePeriodoDaEntrega,
  eQuemRecebe,
  type PassoDaEntrega,
} from "../saida/index.ts";
import { eNumeroDeixado } from "../clientes/index.ts";
import { CORPO_INVALIDO, type DependenciasDaApi, emMinor, type Tratador } from "./comum.ts";

/**
 * As unidades de uma linha do carrinho (KAM-426). ***Proposta***, a calibrar: apanha um
 * engano de digitação, e quem limita uma compra é o stock e o tecto em dinheiro. O mesmo
 * número está no contrato da *tool* (`QUANTIDADE_MAXIMA`, `tls/vendedor.py` do AGR), que
 * recusa antes de cá chegar.
 */
export const QUANTIDADE_MAXIMA_POR_LINHA = 9_999;

/** O rascunho do carrinho que o corpo descreve, ou `null`. */
function rascunhoDoCorpo(
  corpo: Record<string, unknown>,
): RascunhoDoCarrinho | null {
  const contactId = corpo["contact_id"];
  const draftId = corpo["draft_id"];
  const draftVersion = corpo["draft_version"];
  const entregaModo = corpo["entrega_modo"];
  const linhas = corpo["linhas"];
  const zonaId = corpo["entrega_zona_id"] ?? undefined;
  const pontoId = corpo["levantamento_ponto_id"] ?? undefined;
  if (!eUuid(contactId)) return null;
  // KAM-396: uma zona só com entrega. Quem levanta e traz uma zona está enganado numa delas.
  if (zonaId !== undefined && (!eUuid(zonaId) || entregaModo !== "entrega")) return null;
  // KAM-397: e um ponto só com levantamento.
  if (pontoId !== undefined && (!eUuid(pontoId) || entregaModo !== "levantamento")) return null;
  if (typeof draftId !== "string" || draftId.length === 0) return null;
  if (!Number.isInteger(draftVersion) || (draftVersion as number) < 1) return null;
  if (entregaModo !== "levantamento" && entregaModo !== "entrega") return null;
  if (!Array.isArray(linhas) || linhas.length === 0) return null;

  const resolvidas: { sku: string; qty: number }[] = [];
  for (const item of linhas) {
    if (typeof item !== "object" || item === null) return null;
    const sku = (item as Record<string, unknown>)["sku"];
    const qty = (item as Record<string, unknown>)["qty"];
    if (typeof sku !== "string" || sku.length === 0) return null;
    if (!Number.isInteger(qty) || (qty as number) < 1) return null;
    if ((qty as number) > QUANTIDADE_MAXIMA_POR_LINHA) return null;
    resolvidas.push({ sku, qty: qty as number });
  }
  return {
    contactId: contactId.toLowerCase(),
    draftId,
    draftVersion: draftVersion as number,
    entregaModo,
    ...(zonaId === undefined ? {} : { entregaZonaId: zonaId.toLowerCase() }),
    ...(pontoId === undefined ? {} : { levantamentoPontoId: pontoId.toLowerCase() }),
    linhas: resolvidas,
  };
}

/** O filtro do `listOrders` que o corpo descreve. A validação é do módulo. */
function filtroDoCorpo(corpo: Record<string, unknown>): OrderFilter {
  const filtro: {
    estado?: OrderState;
    contactId?: string;
    cursor?: string | null;
    limite?: number;
    criadoDesde?: string;
    criadoAte?: string;
    naoConcluidas?: boolean;
  } = {};
  if (typeof corpo["estado"] === "string") {
    filtro.estado = corpo["estado"] as OrderState;
  }
  if (typeof corpo["contact_id"] === "string") {
    filtro.contactId = corpo["contact_id"];
  }
  if (typeof corpo["cursor"] === "string") filtro.cursor = corpo["cursor"];
  if (typeof corpo["limite"] === "number") filtro.limite = corpo["limite"];
  // KAM-409. Passa o valor tal como veio: um que não é booleano recusa-o o módulo.
  if (corpo["nao_concluidas"] !== undefined) {
    filtro.naoConcluidas = corpo["nao_concluidas"] as boolean;
  }
  // O intervalo do painel (KAM-190). Um valor que não é cadeia passa como cadeia
  // vazia, que o módulo recusa: ignorá-lo devolvia o histórico inteiro a quem
  // pediu um intervalo mal escrito.
  for (const [campo, chave] of [["criado_desde", "criadoDesde"], ["criado_ate", "criadoAte"]] as const) {
    const valor = corpo[campo];
    // O `null` é «sem esta ponta», como o contrato escreve (`string | null`).
    if (valor !== undefined && valor !== null) filtro[chave] = typeof valor === "string" ? valor : "";
  }
  return filtro;
}

/** `POST /internal/propose-cart` */
export const proporCarrinho: Tratador = async (ctx, corpo, deps) => {
  const rascunho = rascunhoDoCorpo(corpo);
  if (rascunho === null) {
    return CORPO_INVALIDO;
  }
  // KAM-392: quem sabe ler as `recusadas` pede-as; os outros têm a recusa inteira.
  const porLinha = corpo["recusa_por_linha"] === true;
  const resultado = await deps.operacoes.proposeCart(ctx, rascunho, porLinha, corpo["com_ponto"] === true, corpo["com_meios"] === true, corpo["com_prazos"] === true, corpo["com_opcoes_de_entrega"] === true, corpo["com_maximo"] === true);
  if (resultado.tipo === "erro") return resultado;
  // O `draftHash` é um `Buffer` e **não sai**: é estado interno da saga, e um
  // *hash* de rascunho na resposta de uma tool `read` era um valor que o
  // modelo podia citar sem o entender.
  const { cartId, subtotalMinor, entrega, totalMinor, currency, linhas, recusadas, exigeConfirmacaoDoDono, levantamento, meios, prazos, opcoesDeEntrega: opcoes, maximoMinor } =
    resultado.valor;
  if (levantamento !== null && semPonto(levantamento)) {
    const linha = { outcome: "levantamento_por_escolher", error_code: levantamento.motivo };
    // Ter vários pontos é o normal. O resto trava a venda, e alguém tem de o ver.
    if (levantamento.motivo === "ponto_em_falta") deps.log?.info(linha);
    else deps.log?.warn(linha);
  }
  // Uma loja que não recebe por lado nenhum não vende, e alguém tem de o ver (KAM-400).
  if (meios?.length === 0) deps.log?.warn({ outcome: "meio_por_escolher", error_code: "loja_sem_meios" });
  if (maximoMinor !== undefined) deps.log?.info({ outcome: "carrinho_acima_do_maximo", error_code: "LIMIT_EXCEEDED" });
  if (porLinha) {
    for (const recusada of recusadas) {
      deps.log?.info({ outcome: "linha_do_carrinho_recusada", error_code: recusada.erro });
    }
  }
  return {
    tipo: "ok",
    valor: {
      cart_id: cartId,
      subtotal_minor: subtotalMinor,
      entrega_minor: entrega?.precoMinor ?? 0n,
      entrega_zona: entrega === null ? null : { id: entrega.zonaId, nome: entrega.zonaNome },
      total_minor: totalMinor,
      currency,
      exige_confirmacao_do_dono: exigeConfirmacaoDoDono,
      linhas,
      ...(porLinha ? { recusadas } : {}),
      ...(levantamento === null ? {} : { levantamento }),
      ...(meios === undefined ? {} : { meios }),
      ...(opcoes === undefined ? {} : { opcoes_de_entrega: opcoes }),
      ...(prazos === undefined ? {} : { prazos }),
      ...(maximoMinor === undefined ? {} : { maximo_minor: maximoMinor }),
    },
  };
};

/** `POST /internal/create-order` */
export const criarEncomenda: Tratador = async (ctx, corpo, deps) => {
  const rascunho = rascunhoDoCorpo(corpo);
  const total = emMinor(corpo["total_esperado_minor"]);
  const taxa = emMinor(corpo["entrega_esperada_minor"]);
  const cartId = corpo["cart_id"];
  const meio = corpo["meio_pagamento"] ?? undefined;
  const moradaId = corpo["morada_id"] ?? undefined;
  // **O `cart_id` é obrigatório nesta rota, e a primeira versão deixava-o
  // opcional.** O `cartIdValido` do `create_order.ts` — a comparação em tempo
  // constante que liga o botão `confirm:{cart_id}` ao rascunho, e que a
  // revisão adversarial do KAM-046 pôs lá — só corre **se** o pedido o
  // trouxer. Omiti-lo saltava a barreira **sem recusa**, com a identidade da
  // intenção a vir inteiramente do chamador; a superfície nova deixava optar
  // por não ter a barreira. Achado da revisão adversarial.
  //
  // Pela TLS ele vem sempre (`ArgumentosDeCriarPedido.cart_id` tem
  // `min_length=1`), pelo que exigi-lo aqui não fecha nenhum caminho
  // legítimo — fecha o caminho que não devia existir.
  if (
    rascunho === null ||
    total === null ||
    // A taxa que o cliente viu vem com a zona, e só com ela (KAM-396).
    (rascunho.entregaZonaId === undefined) !== ((corpo["entrega_esperada_minor"] ?? null) === null) ||
    (rascunho.entregaZonaId !== undefined && taxa === null) ||
    typeof cartId !== "string" ||
    cartId.length === 0 ||
    (meio !== undefined && !eMeio(meio)) ||
    // KAM-395: a morada é de uma entrega com zona, e de mais nada.
    (moradaId !== undefined && (!eUuid(moradaId) || rascunho.entregaZonaId === undefined))
  ) {
    return CORPO_INVALIDO;
  }
  const pedido: PedidoDeCriacao = {
    rascunho,
    totalEsperadoMinor: total,
    ...(taxa === null ? {} : { entregaEsperadaMinor: taxa }),
    cartId,
    ...(meio === undefined ? {} : { meioPagamento: meio }),
    ...(moradaId === undefined ? {} : { moradaId: moradaId.toLowerCase() }),
  };
  return await deps.operacoes.createOrder(ctx, pedido);
};

/**
 * Com a `COM_PREPARACAO` desligada a preparação não se diz, mesmo que haja alguma começada: a loja
 * já não tem onde a avançar, e o cliente ficava parado em «está a ser preparado» (KAM-406).
 * O contacto antes de paga, que depende dela, também não se diz (KAM-401).
 */
function semPreparacao(encomenda: OrderView, deps: DependenciasDaApi): OrderView {
  if (deps.preparacao !== undefined) return encomenda;
  const { preparacao: _, contactoAntesDePaga: __, ...resto } = encomenda;
  return resto;
}

/** Sem a `COM_PERGUNTA_SE_RECEBEU` não se diz que falta a resposta do cliente (KAM-675). */
function semPergunta(encomenda: OrderView, deps: DependenciasDaApi): OrderView {
  if (deps.saida?.responderSeRecebeu !== undefined) return encomenda;
  const { recepcaoPorConfirmar: _, ...resto } = encomenda;
  return resto;
}

/** A encomenda, com quem a pode cancelar (KAM-399). Sem a flag não se diz, nem um pedido que já houvesse. */
type ComCancelamento = OrderView & { readonly cancelamento?: QuemCancela };

function comCancelamento(encomenda: OrderView, deps: DependenciasDaApi): ComCancelamento {
  if (deps.cancelamento === undefined) {
    const { cancelamentoPedido: _, ...resto } = encomenda;
    return resto;
  }
  const quem = quemCancela(encomenda);
  return quem === null ? encomenda : { ...encomenda, cancelamento: quem };
}

/** `POST /internal/get-order` */
export const obterEncomenda: Tratador = async (ctx, corpo, deps) => {
  const orderId = corpo["order_id"];
  if (typeof orderId !== "string") {
    return CORPO_INVALIDO;
  }
  const lida = await deps.operacoes.porta.getOrder(ctx, orderId);
  return lida.tipo === "ok" ? ok(comCancelamento(semPreparacao(lida.valor, deps), deps)) : lida;
};

/** `POST /internal/list-orders` */
export const listarEncomendas: Tratador = async (ctx, corpo, deps) => {
  const lista = await deps.operacoes.porta.listOrders(ctx, filtroDoCorpo(corpo));
  if (lista.tipo !== "ok") return lista;
  return ok({ ...lista.valor, itens: lista.valor.itens.map((e) => comCancelamento(semPergunta(semPreparacao(e, deps), deps), deps)) });
};

/**
 * `POST /internal/transition`: muda a encomenda (`para`), a preparação dela (`preparacao`,
 * KAM-406) **ou** a entrega (`entrega`, KAM-408), e só uma por pedido. Cada uma tem a sua
 * `expected_version`; a da preparação e a da entrega são `0` enquanto não começaram.
 */
export const transitar: Tratador = async (ctx, corpo, deps) => {
  if (corpo["entrega"] !== undefined) return await transitarEntrega(ctx, corpo, deps);
  if (corpo["preparacao"] !== undefined) return await transitarPreparacao(ctx, corpo, deps);
  const orderId = corpo["order_id"];
  const para = corpo["para"];
  const version = corpo["expected_version"];
  const causa = corpo["causa"];
  if (
    typeof orderId !== "string" ||
    typeof para !== "string" ||
    !Number.isInteger(version) ||
    typeof causa !== "string" ||
    causa.length === 0
  ) {
    return CORPO_INVALIDO;
  }
  const eventoId = corpo["evento_id"];
  return await deps.operacoes.porta.transition(ctx, orderId, para as OrderState, version as number, {
    causa,
    eventoId: typeof eventoId === "string" ? eventoId : null,
  });
};

const transitarPreparacao: Tratador = async (ctx, corpo, deps) => {
  if (deps.preparacao === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { order_id: orderId, preparacao, expected_version: version, para } = corpo;
  if (typeof orderId !== "string" || !eEstadoDaPreparacao(preparacao) || typeof version !== "number" || para !== undefined) {
    return CORPO_INVALIDO;
  }
  return await deps.preparacao.avancar(ctx, orderId, preparacao, version);
};

/** O motivo é de uma falhada, e quem recebeu é de uma entregue: fora do sítio, o corpo está errado. */
function passoDaEntrega({ entrega, motivo, recebido_por: recebidoPor }: Record<string, unknown>): PassoDaEntrega | null {
  if (!eEstadoDaEntrega(entrega)) return null;
  if (entrega === "falhada") return eMotivoDaFalha(motivo) && recebidoPor === undefined ? { entrega, motivo } : null;
  if (motivo !== undefined) return null;
  if (entrega === "entregue") return eQuemRecebe(recebidoPor) ? { entrega, recebidoPor } : null;
  return recebidoPor === undefined ? { entrega } : null;
}

const transitarEntrega: Tratador = async (ctx, corpo, deps) => {
  if (deps.saida === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { order_id: orderId, expected_version: version, para, preparacao } = corpo;
  const passo = passoDaEntrega(corpo);
  if (
    typeof orderId !== "string" ||
    passo === null ||
    typeof version !== "number" ||
    para !== undefined ||
    preparacao !== undefined
  ) {
    return CORPO_INVALIDO;
  }
  return await deps.saida.marcar(ctx, orderId, passo, version);
};

/** `POST /internal/reschedule-delivery`: o cliente escolhe outro dia para uma que falhou (KAM-408). */
export const reagendarEntrega: Tratador = async (ctx, corpo, deps) => {
  if (deps.saida === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { order_id: orderId, contact_id: contactId, dia, periodo } = corpo;
  if (typeof orderId !== "string" || typeof contactId !== "string" || typeof dia !== "string" || !ePeriodoDaEntrega(periodo)) {
    return CORPO_INVALIDO;
  }
  return await deps.saida.reagendar(ctx, orderId, contactId, { dia, periodo });
};

/** `POST /internal/confirm-receipt`: o cliente diz se recebeu a encomenda (KAM-675). */
export const confirmarRecepcao: Tratador = async (ctx, corpo, deps) => {
  if (deps.saida?.responderSeRecebeu === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { order_id: orderId, contact_id: contactId, recebeu } = corpo;
  if (typeof orderId !== "string" || typeof contactId !== "string" || typeof recebeu !== "boolean") return CORPO_INVALIDO;
  return await deps.saida.responderSeRecebeu(ctx, orderId, contactId, recebeu);
};

/** `POST /internal/request-owner-confirmation` */
export const pedirConfirmacaoDoDono: Tratador = async (ctx, corpo, deps) => {
  const orderId = corpo["order_id"];
  if (typeof orderId !== "string") {
    return CORPO_INVALIDO;
  }
  return await deps.operacoes.porta.requestOwnerConfirmation(ctx, orderId);
};

/** `POST /internal/order-contact` */
export const contactoDaEncomenda: Tratador = async (ctx, corpo, deps) => {
  const orderId = corpo["order_id"];
  if (typeof orderId !== "string") {
    return CORPO_INVALIDO;
  }
  const ver = corpo["ver_numero"] ?? null;
  if (ver !== null && !eNumeroDeixado(ver)) return CORPO_INVALIDO;
  // O telefone do WhatsApp em claro nunca chega aqui, e um número que o cliente deixou só com
  // `ver_numero` (KAM-394). Nenhum *log* desta rota leva o identificador, o contacto ou a máscara.
  return await deps.operacoes.contactoDaEncomenda(ctx, orderId, ver);
};

/** `POST /internal/order-payment-reference` */
export const referenciaDaEncomenda: Tratador = async (ctx, corpo, deps) => {
  const orderId = corpo["order_id"];
  if (typeof orderId !== "string") {
    return CORPO_INVALIDO;
  }
  // Sem telefone: a resposta leva o `contact_id`, e o Outbound resolve-o.
  const referencia = await deps.operacoes.referenciaDaEncomenda(ctx, orderId);
  if (referencia.tipo !== "ok") return referencia;
  // KAM-411: a versão nova que a loja propôs, se espera pelo cliente. Sem ela, a resposta é a de sempre.
  const proposta = await deps.gestao?.aoCliente(ctx, orderId);
  if (proposta !== undefined && proposta.tipo !== "ok") return proposta;
  const correccao = (proposta?.valor ?? null) === null ? {} : { correccao: proposta?.valor };
  // KAM-406: a preparação lê-se à parte, e só vem depois de começada.
  const preparacao = await deps.preparacao?.aoCliente(ctx, orderId);
  if (preparacao !== undefined && preparacao.tipo !== "ok") return preparacao;
  if ((preparacao?.valor ?? null) === null) return ok({ ...referencia.valor, ...correccao });
  // KAM-408: e a entrega também. Só há uma com a preparação acabada.
  const saida = await deps.saida?.aoCliente(ctx, orderId);
  if (saida !== undefined && saida.tipo !== "ok") return saida;
  return ok({
    ...referencia.valor,
    ...correccao,
    preparacao: preparacao?.valor,
    ...((saida?.valor ?? null) === null ? {} : { saida: saida?.valor }),
  });
};

/** `POST /internal/payment-methods`: por onde se paga nesta loja, sem encomenda nenhuma (KAM-681). */
export const meiosDaLoja: Tratador = async (ctx, corpo, deps) => {
  const contactId = corpo["contact_id"];
  if (typeof contactId !== "string" || !eUuid(contactId)) return CORPO_INVALIDO;
  const resultado = await deps.operacoes.meiosDaLoja(ctx, contactId);
  return resultado.tipo === "ok" ? { tipo: "ok", valor: { meios: resultado.valor } } : resultado;
};

/** `POST /internal/change-payment-method`: sem `meio`, só lê (KAM-400). */
export const mudarMeioDePagamento: Tratador = async (ctx, corpo, deps) => {
  const orderId = corpo["order_id"];
  const contactId = corpo["contact_id"];
  const meio = corpo["meio"] ?? undefined;
  if (typeof orderId !== "string" || typeof contactId !== "string" || (meio !== undefined && !eMeio(meio))) {
    return CORPO_INVALIDO;
  }
  const resultado = await deps.operacoes.mudarMeio(ctx, { orderId, contactId, meio });
  if (resultado.tipo === "erro") {
    if ("meio" in resultado) deps.log?.warn({ outcome: "meio_por_mudar", error_code: resultado.meio.motivo });
    return resultado;
  }
  if (resultado.valor.mudou) deps.log?.info({ outcome: "meio_mudado" });
  const { orderId: id, numeroPublico, meio: actual, meios, mudou } = resultado.valor;
  return { tipo: "ok", valor: { order_id: id, numero_publico: numeroPublico, meio: actual, meios, mudou } };
};

/**
 * `POST /internal/order-by-intent`: a encomenda que se pediu e ficou sem resposta existe? (KAM-440)
 *
 * Só lê. Com o contacto de outro cliente a chave é outra, e a resposta é `inexistente`.
 */
export const situacaoDaIntencao: Tratador = async (ctx, corpo, deps) => {
  const { contact_id: contactId, draft_id: draftId, draft_version: draftVersion } = corpo;
  if (
    !eUuid(contactId) ||
    typeof draftId !== "string" ||
    draftId.length === 0 ||
    draftId.length > DRAFT_ID_MAXIMO ||
    !Number.isInteger(draftVersion) ||
    (draftVersion as number) < 1
  ) {
    return CORPO_INVALIDO;
  }
  const lida = await deps.operacoes.situacaoDaIntencao(ctx, {
    contactId: contactId.toLowerCase(),
    draftId,
    draftVersion: draftVersion as number,
  });
  if (lida.tipo === "erro") return lida;
  const { intentKey, situacao, encomenda } = lida.valor;
  deps.log?.info({ outcome: "encomenda_incerta", error_code: situacao });
  return ok({
    situacao,
    intent_key: intentKey,
    order_id: encomenda?.orderId ?? null,
    numero_publico: encomenda?.numeroPublico ?? null,
    estado: encomenda?.estado ?? null,
  });
};
