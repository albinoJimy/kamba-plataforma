/**
 * A saída e a entrega de cada encomenda, nas páginas «Preparação» e «Hoje» do painel (KAM-408).
 *
 * A loja diz que saiu, que se entregou e a quem, ou porque não se conseguiu. Quem decide e guarda é o
 * COM (`saida/` de lá); a página, o guião e o `POST` são os do `./preparacao.ts`.
 *
 * Sem a `COM_SAIDA_E_ENTREGA` nada disto se mostra, e o COM recusa a acção.
 */

import type { EncomendaAPreparar } from "./preparacao.ts";
import { diaEmLuanda, escapar, horaEmLuanda } from "./pagina.ts";

/** A mesma do COM. Só «1» a liga, e pede a `COM_PREPARACAO`, sem a qual não há página. */
export const saidaLigada = (ambiente: Readonly<Record<string, string | undefined>> = process.env): boolean =>
  ambiente["COM_SAIDA_E_ENTREGA"]?.trim() === "1";

/** A entrega de uma encomenda, como o COM a devolve ao dono. */
export interface EntregaDaEncomenda {
  readonly estado: string;
  readonly version: number;
  readonly saiuAt: string | null;
  readonly prazoAt: string | null;
  readonly atrasada: boolean;
  readonly falhas: number;
  readonly motivo: string | null;
  readonly novoDia: { readonly dia: string; readonly periodo: string } | null;
}

/** O que os blocos daqui leem de uma encomenda, na «Preparação» e no painel do dia (KAM-410). */
export type ComEntrega = Pick<
  EncomendaAPreparar,
  "orderId" | "estado" | "version" | "entregaModo" | "entrega" | "prepara" | "cancelamentoPedido"
> & { readonly preparacao: { readonly estado: string } | null };

/** O que a loja marca, já com o que cada passo pede. */
export type AccaoDaEntrega = { readonly tipo: "entrega"; readonly orderId: string; readonly version: number } & (
  | { readonly entrega: "em_transito" }
  | { readonly entrega: "entregue"; readonly recebidoPor: string }
  | { readonly entrega: "falhada"; readonly motivo: string }
);

/** As chaves destes quatro são as do COM, que o ensaio confronta. */
export const NOMES_DA_ENTREGA: Readonly<Record<string, string>> = {
  em_transito: "A caminho",
  falhada: "Não se conseguiu entregar",
  entregue: "Entregue",
};
export const NOMES_DO_MOTIVO: Readonly<Record<string, string>> = {
  cliente_ausente: "Não estava ninguém",
  morada_nao_encontrada: "Não se encontrou a morada",
  cliente_recusou: "O cliente não a quis receber",
  outro: "Outro motivo",
};
export const NOMES_DE_QUEM_RECEBE: Readonly<Record<string, string>> = {
  cliente: "O cliente",
  outra_pessoa: "Outra pessoa por ele",
};
export const TEXTOS_DAS_RECUSAS_DA_ENTREGA: Readonly<Record<string, string>> = {
  ainda_nao_pronta: "A encomenda ainda não está pronta. Dê-a por pronta antes de sair.",
  passo_errado: "A encomenda já não está nesse ponto. Recarregue a página.",
  sem_entrega: "Esta encomenda ainda não saiu. Marque primeiro «Saiu para entrega».",
  por_pagar: "Esta encomenda ainda não está paga. Confirme primeiro o pagamento.",
  cobranca_fechada:
    "O prazo para pagar esta encomenda acabou, e o dinheiro já não se podia confirmar. Não a leve, e fale com o cliente.",
  cancelamento_pedido: "O cliente pediu para cancelar esta encomenda. Responda-lhe antes de a entregar.",
  encomenda_nao_sai: "Esta encomenda já não se entrega. Recarregue a página para ver como ficou.",
  entrega_desligada: "A entrega ao domicílio não está ligada na sua loja. Fale connosco para a ligar.",
};
const PERIODOS: Readonly<Record<string, string>> = { manha: "de manhã", tarde: "à tarde", noite: "à noite" };

const POR_PAGAR: readonly string[] = ["aguarda_pagamento", "pendente_confirmacao"];
/** Os estados de uma encomenda cuja entrega ainda interessa. Cancelada ou em reembolso, a página diz outra coisa. */
const COM_ENTREGA: readonly string[] = [...POR_PAGAR, "paga", "em_entrega", "entrega_falhada", "entregue"];

const AVISA =
  "O cliente só é avisado se tiver escrito nas últimas 24 horas. Se um colega estiver a falar com ele, o aviso espera.";
const COMO_CONFIRMAR =
  "Falta confirmar o dinheiro. Quando o tiver, escreva ao Assistente, pelo WhatsApp do dono, o número da encomenda e o valor recebido.";

/** Uma encomenda que já saiu, ou que já se levantou: mostra-se por isso, e não pela preparação. */
export const jaSaiu = (e: ComEntrega): boolean => (e.entrega ?? null) !== null && COM_ENTREGA.includes(e.estado);

/** Falhou, e o cliente passou a pagar de outra maneira: só volta a sair depois de paga. */
export const esperaPeloPagamento = (e: ComEntrega): boolean =>
  jaSaiu(e) && e.entrega?.estado === "falhada" && POR_PAGAR.includes(e.estado) && !e.prepara;

const quando = (iso: string): string => `${diaEmLuanda(iso).split("-").reverse().join("/")} às ${horaEmLuanda(iso)}`;

function formulario(e: ComEntrega, corpo: string, para: string, botao: string, confirmar: string): string {
  return `<form class="accao" data-accao="entrega" data-encomenda="${escapar(e.orderId)}" data-versao="${e.entrega?.version ?? 0}">
${corpo}<button type="submit" name="entrega" value="${para}" data-confirmar="${escapar(confirmar)}">${escapar(botao)}</button><div class="saida" role="status"></div></form>`;
}

const escolha = (nome: string, rotulo: string, opcoes: Readonly<Record<string, string>>): string =>
  `<label>${escapar(rotulo)} <select name="${nome}">${Object.entries(opcoes)
    .map(([v, t]) => `<option value="${v}">${escapar(t)}</option>`)
    .join("")}</select></label> `;

function entregue(e: ComEntrega, botao: string, confirmar: string): string {
  const dinheiro = POR_PAGAR.includes(e.estado) ? " O dinheiro confirma-se à parte, pelo WhatsApp do dono." : "";
  return formulario(
    e,
    escolha("recebido", "Quem recebeu?", NOMES_DE_QUEM_RECEBE),
    "entregue",
    botao,
    `${confirmar} Não se volta atrás.${dinheiro} ${AVISA}`,
  );
}

const sair = (e: ComEntrega, botao: string): string =>
  formulario(
    e,
    "",
    "em_transito",
    botao,
    `A encomenda vai sair agora? A partir daqui o cliente já não a cancela pelo WhatsApp. ${AVISA}`,
  );

/** O primeiro passo de uma encomenda pronta: sair, ou levantar-se. */
export function blocoDaSaida(e: ComEntrega): string {
  if (!e.prepara || (e.entrega ?? null) !== null || e.preparacao?.estado !== "pronta" || e.cancelamentoPedido === true) return "";
  if (e.entregaModo === "entrega") return sair(e, "Saiu para entrega");
  return POR_PAGAR.includes(e.estado)
    ? "<p>Confirme o pagamento antes de a dar por levantada.</p>"
    : entregue(e, "Foi levantada", "A encomenda já foi levantada?");
}

/** O que aconteceu à entrega, e o passo seguinte. Vazio se ainda não saiu. */
export function blocoDaEntrega(e: ComEntrega): string {
  const x = e.entrega ?? null;
  if (x === null || !jaSaiu(e)) return "";
  const cabeca = `<p>Entrega: <strong>${escapar(NOMES_DA_ENTREGA[x.estado] ?? x.estado)}</strong>${
    x.saiuAt === null || x.estado === "entregue" ? "" : `, saiu a ${quando(x.saiuAt)}`
  }</p>`;
  if (x.estado === "em_transito") {
    const prazo =
      x.prazoAt === null
        ? ""
        : x.atrasada
          ? `<p class="aviso">Passou do prazo da loja (${quando(x.prazoAt)}) e ainda não disse se chegou.</p>`
          : `<p>Diga como correu até ${quando(x.prazoAt)}.</p>`;
    const falhou = formulario(
      e,
      escolha("motivo", "Porquê?", NOMES_DO_MOTIVO),
      "falhada",
      "Não foi possível entregar",
      `A encomenda voltou para a loja? O Assistente fala com o cliente para combinar outra entrega. ${AVISA}`,
    );
    return `${cabeca}${prazo}${entregue(e, "Foi entregue", "A encomenda já foi entregue?")}${falhou}`;
  }
  if (x.estado === "falhada") return `${cabeca}${falhada(e, x)}`;
  if (POR_PAGAR.includes(e.estado)) return `${cabeca}<p class="aviso">${COMO_CONFIRMAR}</p>${corrigir(e)}`;
  // O pagamento confirmou-se e a encomenda não o acompanhou: a loja fecha-a, sem outro aviso ao cliente.
  return e.estado === "paga"
    ? `${cabeca}${formulario(e, '<input type="hidden" name="recebido" value="cliente">', "entregue", "Fechar a encomenda", "A encomenda está entregue e paga. Fechá-la?")}`
    : cabeca;
}

/** Por pagar, «entregue» corrige-se: sem isto, um engano ou um cliente que não paga prendia a encomenda e o stock. */
const corrigir = (e: ComEntrega): string =>
  formulario(
    e,
    '<input type="hidden" name="motivo" value="outro">',
    "falhada",
    "Não ficou entregue, ou não foi paga",
    "Marcou «entregue» por engano, ou o cliente não pagou? A encomenda volta a «Não se conseguiu entregar», e se não voltar a sair acaba por expirar. O Assistente não avisa o cliente: fale com ele. Quando expirar, o stock volta à loja: se o cliente ficou com os artigos, acerte-o.",
  );

function falhada(e: ComEntrega, x: EntregaDaEncomenda): string {
  const motivo = NOMES_DO_MOTIVO[x.motivo ?? ""] ?? "Outro motivo";
  const vezes = x.falhas > 1 ? ` Já falhou ${x.falhas} vezes: fale com o cliente antes de voltar a sair.` : "";
  const dia =
    x.novoDia === null
      ? "<p>O cliente ainda não escolheu outro dia. Se não o escolher pelo WhatsApp, combine-o com ele.</p>"
      : `<p class="aviso">O cliente escolheu ${x.novoDia.dia.split("-").reverse().join("/")}, ${escapar(PERIODOS[x.novoDia.periodo] ?? x.novoDia.periodo)}.</p>`;
  const reembolso = ["paga", "entrega_falhada"].includes(e.estado)
    ? `<form class="accao" data-accao="reembolso" data-porque="entrega_falhada" data-encomenda="${escapar(e.orderId)}" data-versao="${e.version}">
<button type="submit" data-confirmar="Desistir da entrega e devolver o dinheiro ao cliente? A KAMBÁ não move o dinheiro: é a loja que o devolve.">Desistir e devolver o dinheiro</button><div class="saida" role="status"></div></form>`
    : "";
  return `<p class="aviso">${escapar(motivo)}.${vezes}</p>${dia}${
    esperaPeloPagamento(e)
      ? '<p class="aviso">O cliente deixou de pagar em dinheiro, e o pagamento ainda não chegou. Só volta a sair depois de paga.</p>'
      : ""
  }${e.cancelamentoPedido === true || esperaPeloPagamento(e) ? "" : sair(e, "Voltar a entregar")}${reembolso}`;
}

/** O aviso no cimo da página: as que passaram do prazo sem se saber se chegaram. */
export function lembreteDasEntregas(encomendas: readonly ComEntrega[]): string {
  const n = encomendas.filter((e) => jaSaiu(e) && e.entrega?.atrasada === true).length;
  if (n === 0) return "";
  return `<p class="aviso" role="alert">${n === 1 ? "Há 1 encomenda que saiu" : `Há ${n} encomendas que saíram`} para entrega, e passou o prazo da loja sem se saber se ${n === 1 ? "chegou" : "chegaram"}.</p>`;
}

/** O corpo de uma acção da entrega, ou `null`. O que falta ou sobra em cada passo é o COM que o recusa. */
export function lerAccaoDaEntrega(orderId: string, version: number | null, texto: (nome: string) => string): AccaoDaEntrega | null {
  if (version === null) return null;
  const base = { tipo: "entrega", orderId, version } as const;
  switch (texto("entrega")) {
    case "em_transito":
      return { ...base, entrega: "em_transito" };
    case "entregue":
      return texto("recebido") in NOMES_DE_QUEM_RECEBE ? { ...base, entrega: "entregue", recebidoPor: texto("recebido") } : null;
    case "falhada":
      return texto("motivo") in NOMES_DO_MOTIVO ? { ...base, entrega: "falhada", motivo: texto("motivo") } : null;
    default:
      return null;
  }
}

/** O pedido ao `/internal/transition`, com os nomes da API interna. */
export function pedidoDaEntrega(x: AccaoDaEntrega): Record<string, unknown> {
  return {
    order_id: x.orderId,
    entrega: x.entrega,
    expected_version: x.version,
    ...(x.entrega === "falhada" ? { motivo: x.motivo } : {}),
    ...(x.entrega === "entregue" ? { recebido_por: x.recebidoPor } : {}),
  };
}
