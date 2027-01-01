/**
 * A página «Preparação» do painel (KAM-406): o que há a preparar, e o que falta.
 *
 *     GET   /painel/preparacao   as encomendas a preparar, com o pagamento à parte
 *     POST  /painel/preparacao   uma acção do dono, em JSON (`lerAccao`)
 *
 * **O pagamento e a preparação leem-se lado a lado, e nenhum se deduz do outro** (decisão do
 * fundador de 2026-12-23, «Separados»). Quem decide e guarda é o COM (`preparacao/` de lá). A
 * plataforma não move dinheiro (ADR-004): a página regista o que a loja fez.
 *
 * Sem a `COM_PREPARACAO`, as rotas respondem 404 e o menu não mostra a página.
 */

import { randomBytes } from "node:crypto";

import type { Hono } from "hono";

import type { Actor, Resposta } from "./comercio.ts";
import { FORMA_DA_CHAVE, type Deduplicacao, type Guardada } from "./idempotencia.ts";
import { lerAte } from "@kamba/core-ts";
import type { MotivoDeErro, RotaDoPainel } from "./metricas.ts";
import {
  type AccaoDaEntrega,
  blocoDaEntrega,
  blocoDaSaida,
  esperaPeloPagamento,
  type EntregaDaEncomenda,
  jaSaiu,
  lembreteDasEntregas,
  lerAccaoDaEntrega,
  saidaLigada,
  TEXTOS_DAS_RECUSAS_DA_ENTREGA,
} from "./saida.ts";
import { AVISO_POR_DAR, cabecalhos, diaEmLuanda, escapar, horaEmLuanda, kz, moldura, paginaNaoEncontrada, paginaSemSessao, valorPorVer } from "./pagina.ts";

export interface LinhaAPreparar {
  readonly sku: string;
  readonly nome: string;
  readonly qty: number;
}

/** Uma encomenda, como o COM a devolve ao dono. */
export interface EncomendaAPreparar {
  readonly orderId: string;
  readonly numeroPublico: string;
  /** O estado da encomenda: `paga`, ou por pagar com numerário escolhido. */
  readonly estado: string;
  readonly version: number;
  readonly entregaModo: string;
  readonly criadoAt: string;
  /** O que há a preparar, já sem o que o cliente aceitou não levar. */
  readonly linhas: readonly LinhaAPreparar[];
  readonly semEle: readonly LinhaAPreparar[];
  /** De que ponto de stock sai cada artigo repartido (KAM-391). */
  readonly saiDe?: readonly { readonly ponto: string; readonly sku: string; readonly qty: number }[];
  /** `null` enquanto a preparação não começou. */
  readonly preparacao: {
    readonly estado: string;
    readonly version: number;
    readonly prazoAt: string;
    readonly atrasada: boolean;
  } | null;
  /** `null` enquanto não saiu nem se levantou (KAM-408). Ver o `./saida.ts`. */
  readonly entrega?: EntregaDaEncomenda | null;
  /** `false` quando já não se prepara: há uma diferença por devolver, ou parou a meio. */
  readonly prepara: boolean;
  /** Há um aviso desta encomenda que o cliente ainda não recebeu (KAM-475). */
  readonly clientePorAvisar: boolean;
  /** O cliente deixou uma observação (KAM-637). Ausente sem ela, e de um COM que ainda não a diz. */
  readonly observacao?: "ver" | "ao_comecar" | "depois" | "por_ler" | null;
  /** O cliente pediu para a cancelar, e a loja ainda não respondeu (KAM-399). */
  readonly cancelamentoPedido?: boolean;
  readonly falta: {
    readonly id: string;
    readonly pedeReembolso: boolean;
    readonly linhas: readonly LinhaAPreparar[];
    readonly valorMinor: bigint;
    /** O que o cliente pode escolher na conversa (KAM-633). Vazio, a conversa passa a uma pessoa da loja. */
    readonly saidas?: readonly string[];
  } | null;
  readonly porDevolverMinor: bigint;
  readonly devolvidoMinor: bigint;
}

export interface ListaDePreparacoes {
  readonly encomendas: readonly EncomendaAPreparar[];
  readonly haMais: boolean;
  /** A loja confere antes de dar por pronta. */
  readonly conferencia: boolean;
  readonly prazoHoras: number;
  /** As saídas que a loja activou para um artigo em falta (KAM-633). */
  readonly saidasActivas?: readonly string[];
}

/** `motivo` diz porque a acção não se fez: uma das chaves dos `TEXTOS_DAS_RECUSAS`. */
export type Feito = { readonly feito: true } | { readonly feito: false; readonly motivo: string };

export type Accao =
  | { readonly tipo: "passo"; readonly orderId: string; readonly para: string; readonly version: number }
  | { readonly tipo: "falta"; readonly orderId: string; readonly linhas: readonly { readonly sku: string; readonly qty: number }[] }
  | { readonly tipo: "resolvida"; readonly faltaId: string }
  | { readonly tipo: "devolvida"; readonly orderId: string; readonly valorMinor: bigint }
  | { readonly tipo: "reembolso"; readonly orderId: string; readonly version: number; readonly porque: PorqueDoReembolso }
  | AccaoDaEntrega;

/** A `causa` da transição, no registo da encomenda: de onde nasceu o reembolso. */
export type PorqueDoReembolso = "artigo_em_falta" | "entrega_falhada";

/** O que a página pede ao COM. O tenant é o da sessão, como no `Comercio`. */
export interface PreparacaoDoPainel {
  listarPreparacoes(tenantId: string, a: Actor): Promise<Resposta<ListaDePreparacoes>>;
  /** `conflito`: outra pessoa mudou a encomenda primeiro. */
  preparar(tenantId: string, a: Actor, accao: Accao): Promise<Resposta<Feito>>;
}

/** Cabe uma encomenda com todas as linhas em falta. */
export const CORPO_MAXIMO_DA_ACCAO = 16 * 1024;

/** O prefixo do campo de uma quantidade em falta. O que se segue é o `sku`. */
const CAMPO_DA_FALTA = "falta:";

export const NOMES_DA_PREPARACAO: Readonly<Record<string, string>> = {
  em_preparacao: "Em preparação",
  em_conferencia: "Em conferência",
  pronta: "Pronta",
};

/** Porque uma acção da preparação não se fez. As chaves são as do COM, que o ensaio confronta. */
export const TEXTOS_DAS_RECUSAS: Readonly<Record<string, string>> = {
  encomenda_nao_prepara: "Esta encomenda já não se prepara. Recarregue a página para ver como ficou.",
  passo_errado: "A encomenda já não está nesse ponto. Recarregue a página.",
  conferencia_em_falta: "Falta conferir a encomenda. Se a loja não confere, desligue a conferência nas definições.",
  artigo_em_falta: "Há um artigo em falta por resolver. Resolva-o antes de dar a encomenda por pronta.",
  sem_preparacao: "A preparação ainda não começou. Recarregue a página.",
  ja_pronta: "A encomenda já foi dada por pronta. Fale com o cliente.",
  falta_por_resolver: "Já há um artigo em falta por resolver nesta encomenda.",
  falta_ja_resolvida: "O cliente já respondeu a este artigo em falta. Recarregue a página.",
  saida_indisponivel: "Essa escolha já não está disponível. Recarregue a página.",
  linhas_erradas: "Confirme as quantidades: não podem passar das que a encomenda tem.",
  falta_desconhecida: "Este artigo em falta já não existe. Recarregue a página.",
  diferenca_mudou: "O valor por devolver mudou entretanto. Recarregue a página para ver o novo.",
};

/** Porque uma encomenda que a loja já preparava parou. As outras chaves são de encomendas por pagar. */
const PARADAS: Readonly<Record<string, string>> = {
  expirada: "O prazo para pagar acabou, e a encomenda expirou.",
  cancelada: "A encomenda foi cancelada. Arrume os artigos que já tinha separado.",
  reembolso_pendente:
    "A encomenda foi cancelada, e a loja tem de devolver o dinheiro. Arrume os artigos que já tinha separado, e reponha a quantidade deles na página dos produtos.",
};
const MUDOU_DE_MEIO = "O cliente deixou de pagar em dinheiro, e o pagamento ainda não chegou. A preparação continua quando chegar.";

/** Quem decide é a página da encomenda, que tem os botões. */
const CANCELAMENTO_POR_DECIDIR =
  '<p class="aviso">O cliente pediu para cancelar esta encomenda. Abra-a e responda antes de continuar.</p>';

/** O aviso ao cliente nem sempre sai, e a loja não pode contar com ele. */
const QUANDO_SE_AVISA =
  "O cliente só é avisado se tiver escrito nas últimas 24 horas. Se um colega estiver a falar com ele, o aviso espera. Enquanto não sair, a encomenda mostra «Cliente por avisar».";

/** KAM-633: o que acontece à conversa, dito antes de registar a falta. *Proposta*. */
const PASSA_A_UMA_PESSOA =
  "a conversa passa para uma pessoa da loja, e enquanto lá estiver o assistente não responde a este cliente. Fale com ele no atendimento.";

/** Só uma encomenda paga dá escolhas ao cliente, e só as que a loja activou: é a regra do COM (`saidasDaFalta`). */
function oQueAconteceAoCliente(estado: string, activas: readonly string[]): string {
  if (estado !== "paga") return `Esta encomenda ainda não está paga, e por isso o cliente não escolhe o que fazer: ${PASSA_A_UMA_PESSOA}`;
  if (activas.length === 0) {
    return `O cliente não pode escolher o que fazer: ${PASSA_A_UMA_PESSOA} Para lhe dar a escolha, mude «Artigo em falta» nas definições antes de registar.`;
  }
  if (activas.includes("pedir_reembolso")) return "O cliente escolhe na conversa o que prefere.";
  return `O cliente escolhe na conversa se o pedido segue sem eles. Se não puder seguir, ${PASSA_A_UMA_PESSOA}`;
}

const ERROS = {
  campos: "Escreva quantas unidades faltam, com um número inteiro.",
  conflito: "Outra pessoa mexeu nesta encomenda primeiro. Recarregue a página para ver como ficou.",
  mudou: "A encomenda mudou entretanto. Recarregue a página.",
  indisponivel: "Não foi possível gravar. Tente outra vez daqui a pouco.",
} as const;

/** O guião da página. **Literal**, pela razão do `GUIAO_DOS_PRODUTOS`; a chave, como nas devoluções. */
export const GUIAO_DA_PREPARACAO = [
  "document.querySelectorAll('form.accao').forEach(function (f) {",
  "  var saida = f.querySelector('.saida'), botoes = f.querySelectorAll('button');",
  "  var ultimo = '', chave = '';",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var b = ev.submitter;",
  "    if (b && b.dataset.confirmar && !window.confirm(b.dataset.confirmar)) return;",
  "    var o = Object.assign({}, f.dataset);",
  "    new FormData(f).forEach(function (v, k) { o[k] = String(v).trim(); });",
  "    if (b && b.name) o[b.name] = b.value;",
  "    var corpo = JSON.stringify(o);",
  "    if (corpo !== ultimo) { ultimo = corpo; chave = crypto.randomUUID(); }",
  "    botoes.forEach(function (x) { x.disabled = true; });",
  "    saida.textContent = 'A gravar...';",
  "    try {",
  "      var r = await fetch('/painel/preparacao', { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json', 'idempotency-key': chave }, body: corpo });",
  "      var j = await r.json().catch(function () { return {}; });",
  "      if (r.ok) { window.location.reload(); return; }",
  "      saida.textContent = r.status === 401 ? 'A sessão terminou. Entre outra vez.' : (j.texto || 'Não foi possível gravar.');",
  "    } catch (x) { saida.textContent = 'Sem ligação. Tente outra vez.'; }",
  "    botoes.forEach(function (x) { x.disabled = false; });",
  "  });",
  "});",
].join("\n");

const SAIDA = '<div class="saida" role="status"></div>';

/** Um instante UTC como o dono o lê: `24/12/2026 às 15:30`. */
export function quando(iso: string): string {
  return `${diaEmLuanda(iso).split("-").reverse().join("/")} às ${horaEmLuanda(iso)}`;
}

const linhasEmTexto = (linhas: readonly LinhaAPreparar[]): string => linhas.map((l) => `${l.qty} × ${l.nome}`).join(", ");

export function botaoDoPasso(para: string, texto: string, confirmar = ""): string {
  const pergunta = confirmar === "" ? "" : ` data-confirmar="${escapar(confirmar)}"`;
  return `<button type="submit" name="para" value="${para}"${pergunta}>${escapar(texto)}</button>`;
}

export const BOTAO_DA_PRONTA = botaoDoPasso("pronta", "Está pronta", `A encomenda está mesmo pronta? Não se volta atrás. ${QUANDO_SE_AVISA}`);

/** O formulário que o `GUIAO_DA_PREPARACAO` manda. A versão é a da preparação, e a de uma por começar é a zero. */
export const formularioDoPasso = (orderId: string, version: number, botoes: readonly string[]): string =>
  `<form class="accao" data-accao="passo" data-encomenda="${escapar(orderId)}" data-versao="${version}">${botoes.join(" ")}${SAIDA}</form>`;

/** Os botões do passo seguinte. «Pronta» só se oferece quando o COM a aceita. */
function passos(e: EncomendaAPreparar, conferencia: boolean): string {
  const estado = e.preparacao?.estado;
  if (!e.prepara || estado === "pronta" || e.falta !== null) return "";
  const botoes =
    estado === undefined
      ? [botaoDoPasso("em_preparacao", "Começar a preparar")]
      : estado === "em_preparacao"
        ? [botaoDoPasso("em_conferencia", "Passar à conferência"), ...(conferencia ? [] : [BOTAO_DA_PRONTA])]
        : [BOTAO_DA_PRONTA];
  return formularioDoPasso(e.orderId, e.preparacao?.version ?? 0, botoes);
}

/** O formulário do artigo em falta, com uma linha por `sku`. */
function formularioDaFalta(e: EncomendaAPreparar, activas: readonly string[] | undefined): string {
  if (!e.prepara || e.falta !== null || e.preparacao === null || e.preparacao.estado === "pronta") return "";
  const porSku = new Map<string, LinhaAPreparar>();
  for (const l of e.linhas) porSku.set(l.sku, { ...l, qty: l.qty + (porSku.get(l.sku)?.qty ?? 0) });
  const campos = [...porSku.values()]
    .map(
      (l) =>
        `<label>${escapar(l.nome)}, de ${l.qty} <input name="${escapar(CAMPO_DA_FALTA + l.sku)}" type="number" inputmode="numeric" step="1" min="0" max="${l.qty}" value="0"></label>`,
    )
    .join("\n");
  // Um COM anterior ao KAM-633 não diz as saídas, e a página não as inventa.
  const conversa = activas === undefined ? "" : `${oQueAconteceAoCliente(e.estado, activas)} `;
  return `<details><summary>Falta um artigo</summary><form class="accao" data-accao="falta" data-encomenda="${escapar(e.orderId)}">
<p>Quantas unidades faltam de cada um?</p>${campos}
<button type="submit" data-confirmar="Registar que faltam estes artigos? ${escapar(conversa)}${QUANDO_SE_AVISA}">Registar a falta</button>${SAIDA}</form></details>`;
}

/** KAM-633: sem nada para escolher, o cliente não está a decidir, e quem tem de agir é a loja. */
function quemDecide(e: EncomendaAPreparar): string {
  const saidas = e.falta?.saidas;
  if (saidas === undefined) return "O cliente ainda não decidiu.";
  // As saídas são as de agora: uma falta registada antes de a loja as activar já passou a conversa a uma pessoa.
  if (saidas.length > 0) return "O cliente ainda não decidiu. Se a conversa estiver com uma pessoa da loja, decida com ele no atendimento.";
  return e.clientePorAvisar
    ? "O cliente ainda não sabe, e não tem como escolher na conversa: fale com ele."
    : "O cliente não tem como escolher na conversa: fale com ele no atendimento. Enquanto a conversa estiver com uma pessoa da loja, o assistente não lhe responde.";
}

function blocoDaFalta(e: EncomendaAPreparar): string {
  const { falta } = e;
  if (falta === null) return "";
  const resolvida = `<form class="accao" data-accao="resolvida" data-falta="${escapar(falta.id)}">
<button type="submit" data-confirmar="Já falou com o cliente, ou encontrou o artigo? A KAMBÁ não o avisa disto. A preparação continua com a encomenda inteira.">Já está resolvido</button>${SAIDA}</form>`;
  // Por pagar, o valor não se diz: ver o `valorPorVer`.
  const valor = falta.valorMinor > 0n && !valorPorVer(e.estado) ? ` (${escapar(kz(falta.valorMinor))})` : "";
  const artigos = `${escapar(linhasEmTexto(falta.linhas))}${valor}`;
  const descontar = e.devolvidoMinor > 0n ? ` Já devolveu ${kz(e.devolvidoMinor)} desta encomenda: desconte-os.` : "";
  if (!falta.pedeReembolso) {
    return `<p class="aviso">Em falta: ${artigos}. ${quemDecide(e)}</p>${resolvida}`;
  }
  return `<p class="aviso">Em falta: ${artigos}. O cliente pediu o reembolso.</p>
<form class="accao" data-accao="reembolso" data-encomenda="${escapar(e.orderId)}" data-versao="${e.version}">
<button type="submit" data-confirmar="Aceitar o reembolso da encomenda inteira? A encomenda deixa de se preparar. A KAMBÁ não move o dinheiro: é a loja que o devolve.${escapar(descontar)}">Aceitar o reembolso</button>${SAIDA}</form>${resolvida}`;
}

function blocoDaDiferenca(e: EncomendaAPreparar): string {
  if (e.porDevolverMinor <= 0n) return "";
  return `<p class="aviso">Por devolver ao cliente: ${escapar(kz(e.porDevolverMinor))}, dos artigos que faltaram.</p>
<form class="accao" data-accao="devolvida" data-encomenda="${escapar(e.orderId)}" data-valor="${e.porDevolverMinor}">
<button type="submit" data-confirmar="Já devolveu este valor ao cliente? A KAMBÁ não move o dinheiro: isto só regista que a loja o devolveu.">Já devolvi</button>${SAIDA}</form>`;
}

/** O que a loja tem de saber quando uma encomenda que já preparava deixa de se preparar. */
function blocoDaParada(e: EncomendaAPreparar): string {
  if (e.prepara || jaSaiu(e) || e.preparacao === null || e.porDevolverMinor > 0n) return "";
  const razao = PARADAS[e.estado];
  return razao === undefined
    ? `<p class="aviso">Pare de preparar. ${MUDOU_DE_MEIO}</p>`
    : `<p class="aviso">Não a prepare nem a entregue. ${razao}</p>`;
}

/** «2 × Arroz»; com o stock por pontos, também onde se vai buscar cada parte (KAM-391). */
function linhasAPreparar(e: EncomendaAPreparar): string {
  const ditos = new Set<string>();
  return e.linhas
    .map((l) => {
      // O mesmo artigo em duas linhas sai dos mesmos pontos: diz-se uma vez.
      const partes = ditos.has(l.sku) ? [] : (e.saiDe ?? []).filter((s) => s.sku === l.sku);
      ditos.add(l.sku);
      const deOnde = partes.length === 0 ? "" : ` <small>Tirar de: ${escapar(partes.map((s) => `${s.ponto} (${s.qty})`).join(", "))}</small>`;
      return `<li>${l.qty} × ${escapar(l.nome)}${deOnde}</li>`;
    })
    .join("");
}

/**
 * Que o cliente deixou uma observação (KAM-637), à frente dos artigos: quem prepara não abre o contacto
 * para saber o que pôr no saco. O texto só se abre com o botão, que é o mesmo pedido registado do
 * contacto, e nunca vem na lista.
 */
function blocoDaObservacao(e: EncomendaAPreparar): string {
  switch (e.observacao) {
    case "ver":
      return `<form method="post" action="/painel/encomendas/${escapar(encodeURIComponent(e.orderId))}/contacto"><p class="aviso">O cliente deixou uma observação nesta encomenda.${e.prepara && e.preparacao?.estado !== "pronta" ? " Leia-a antes de preparar." : ""}</p>
<button type="submit">Ver a observação</button> Fica registado que a viu.</form>`;
    case "depois":
      return '<p class="aviso">O cliente deixou uma observação. Só a pode ler aqui depois de confirmar o pagamento: até lá, pergunte-lhe no atendimento.</p>';
    case "ao_comecar":
      return '<p class="aviso">O cliente deixou uma observação. Pode lê-la aqui assim que carregar em «Começar a preparar».</p>';
    default:
      return "";
  }
}

function cartao(e: EncomendaAPreparar, { conferencia, saidasActivas }: ListaDePreparacoes): string {
  const { preparacao: p } = e;
  const saiu = jaSaiu(e);
  const porPagar = e.estado === "aguarda_pagamento" || e.estado === "pendente_confirmacao";
  const pagamento = !e.prepara && !saiu ? "" : porPagar ? (esperaPeloPagamento(e) ? "Por pagar" : "Por pagar, em dinheiro") : "Paga";
  const estado = p === null ? "Por começar" : (NOMES_DA_PREPARACAO[p.estado] ?? p.estado);
  const prazo =
    p === null || p.estado === "pronta" || !e.prepara
      ? ""
      : p.atrasada
        ? `<p class="aviso">Passou do prazo da loja (${quando(p.prazoAt)}) e ainda não está pronta.</p>`
        : `<p>Preparar até ${quando(p.prazoAt)}.</p>`;
  const linhas = linhasAPreparar(e);
  const semEle = e.semEle.length === 0 ? "" : `<p>Segue sem: ${escapar(linhasEmTexto(e.semEle))}.</p>`;
  const passo = saiu ? "" : `Preparação: <strong>${escapar(estado)}</strong><br>`;
  const daSaida = saidaLigada() ? blocoDaEntrega(e) + blocoDaSaida(e) : "";
  return `<div class="cartao"><h3>Encomenda <a href="/painel/encomendas/${escapar(encodeURIComponent(e.orderId))}">${escapar(e.numeroPublico)}</a></h3>
<p>${passo}${pagamento === "" ? "" : `Pagamento: <strong>${pagamento}</strong><br>`}${e.entregaModo === "entrega" ? "Para entregar" : "Para levantar na loja"}, pedida a ${quando(e.criadoAt)}</p>
${e.clientePorAvisar ? AVISO_POR_DAR : ""}${e.cancelamentoPedido === true ? CANCELAMENTO_POR_DECIDIR : ""}${(e.prepara || saiu) && e.entrega?.estado !== "entregue" ? blocoDaObservacao(e) : ""}<ul>${linhas}</ul>${semEle}${prazo}${blocoDaParada(e)}${blocoDaFalta(e)}${blocoDaDiferenca(e)}${daSaida}${passos(e, conferencia)}${formularioDaFalta(e, saidasActivas)}</div>`;
}

export function paginaDaPreparacao(nonce: string, l: ListaDePreparacoes): string {
  const saidas = l.encomendas.filter(jaSaiu);
  const prontas = l.encomendas.filter((e) => e.prepara && !saidas.includes(e) && e.preparacao?.estado === "pronta" && e.porDevolverMinor <= 0n);
  const abertas = l.encomendas.filter((e) => !prontas.includes(e) && !saidas.includes(e));
  const atrasadas = abertas.filter((e) => e.preparacao?.atrasada === true).length;
  const lembrete =
    atrasadas === 0
      ? ""
      : `<p class="aviso" role="alert">${atrasadas === 1 ? "Há 1 encomenda que passou" : `Há ${atrasadas} encomendas que passaram`} do prazo de ${l.prazoHoras} ${l.prazoHoras === 1 ? "hora" : "horas"} da loja sem ficar ${atrasadas === 1 ? "pronta" : "prontas"}.</p>`;
  const porLer = l.encomendas.some((e) => e.observacao === "por_ler")
    ? '<p class="aviso" role="alert">Não conseguimos ver que encomendas têm uma observação do cliente. Actualize a página antes de preparar.</p>'
    : "";
  const cartoes = (as: readonly EncomendaAPreparar[]): string => as.map((e) => cartao(e, l)).join("\n");
  return moldura(
    nonce,
    "Preparação",
    `${lembrete}${porLer}${lembreteDasEntregas(saidas)}<p>Uma encomenda paga entra aqui sozinha. Uma que se paga em dinheiro começa quando carregar em «Começar a preparar». Uma paga há mais de duas semanas e por começar não aparece.</p>
<h2>Por preparar</h2>${l.haMais ? `<p>Mostram-se ${l.encomendas.length} encomendas, das por preparar às prontas. As outras aparecem à medida que estas saem.</p>` : ""}${abertas.length === 0 ? "<p>Não há encomendas por preparar.</p>" : cartoes(abertas)}
${saidas.length === 0 ? "" : `<h2>Entregas</h2>${cartoes(saidas)}`}
${prontas.length === 0 ? "" : `<h2>Prontas</h2>${cartoes(prontas)}`}`,
    `<script nonce="${escapar(nonce)}">${GUIAO_DA_PREPARACAO}</script>`,
  );
}

/** O corpo do `POST`, ou `null`. A página manda tudo em cadeias; as regras são do COM. */
export function lerAccao(corpo: unknown): Accao | null {
  if (typeof corpo !== "object" || corpo === null || Array.isArray(corpo)) return null;
  const c = corpo as Record<string, unknown>;
  const texto = (nome: string): string => (typeof c[nome] === "string" ? c[nome] : "").trim();
  const inteiro = (valor: string): number | null => (/^[0-9]{1,9}$/.test(valor) ? Number(valor) : null);
  const orderId = texto("encomenda");
  const version = inteiro(texto("versao"));
  switch (c["accao"]) {
    case "passo":
      return version === null || !(texto("para") in NOMES_DA_PREPARACAO) ? null : { tipo: "passo", orderId, para: texto("para"), version };
    case "reembolso":
      return version === null
        ? null
        : { tipo: "reembolso", orderId, version, porque: texto("porque") === "entrega_falhada" ? "entrega_falhada" : "artigo_em_falta" };
    case "entrega":
      return lerAccaoDaEntrega(orderId, version, texto);
    case "resolvida":
      return { tipo: "resolvida", faltaId: texto("falta") };
    case "devolvida":
      return /^[0-9]{1,18}$/.test(texto("valor")) ? { tipo: "devolvida", orderId, valorMinor: BigInt(texto("valor")) } : null;
    case "falta": {
      const linhas = Object.keys(c)
        .filter((nome) => nome.startsWith(CAMPO_DA_FALTA) && texto(nome) !== "")
        .map((nome) => ({ sku: nome.slice(CAMPO_DA_FALTA.length), qty: inteiro(texto(nome)) }));
      if (linhas.some((l) => l.qty === null)) return null;
      const pedidas = linhas.flatMap((l) => (l.qty === null || l.qty === 0 ? [] : [{ sku: l.sku, qty: l.qty }]));
      return pedidas.length === 0 ? null : { tipo: "falta", orderId, linhas: pedidas };
    }
    default:
      return null;
  }
}

/** **Só um sucesso se guarda**: o mesmo pedido tem de poder entrar quando a razão passa. */
function guardada(r: Resposta<Feito>): Guardada {
  const recusar = (estado: number, erro: string, texto: string): Guardada => ({ estado, corpo: { erro, texto }, guardar: false });
  if (r.tipo === "conflito") return recusar(409, "conflito", ERROS.conflito);
  if (r.tipo === "ok") {
    return r.valor.feito
      ? { estado: 200, corpo: {} }
      : recusar(409, "recusado", TEXTOS_DAS_RECUSAS[r.valor.motivo] ?? TEXTOS_DAS_RECUSAS_DA_ENTREGA[r.valor.motivo] ?? r.valor.motivo);
  }
  if (r.erro === "NOT_FOUND" || r.erro === "VALIDATION_ERROR") return recusar(409, "recusado", ERROS.mudou);
  return recusar(503, "indisponivel", ERROS.indisponivel);
}

/** A sessão já verificada, como o `./rotas.ts` a entrega. */
interface SessaoAberta {
  readonly tenantId: string;
  readonly actor: Actor;
  readonly renovar: Record<string, string>;
  readonly revogada: () => Promise<boolean>;
}

export interface OpcoesDaPreparacao {
  /** Ausente com a `COM_PREPARACAO` desligada, e as rotas dão 404. */
  readonly preparacao: PreparacaoDoPainel | undefined;
  readonly idempotencia: Deduplicacao;
  readonly sessaoDe: (cookie: string | undefined) => Promise<SessaoAberta | null>;
  readonly pedido: (rota: RotaDoPainel) => void;
  readonly falhou: (rota: RotaDoPainel, motivo: MotivoDeErro) => void;
}

const MOTIVO_POR_ESTADO: Readonly<Record<number, MotivoDeErro>> = {
  401: "sem_sessao",
  404: "nao_encontrado",
  409: "conflito",
  503: "indisponivel",
};

function pagina(corpo: string, estado: number, n: string, extra: Record<string, string> = {}): Response {
  return new Response(corpo, {
    status: estado,
    headers: { "content-type": "text/html; charset=utf-8", ...cabecalhos(n), ...extra },
  });
}

/** Monta as duas rotas na aplicação do painel. */
export function rotasDaPreparacao(app: Hono, o: OpcoesDaPreparacao): void {
  app.get("/painel/preparacao", async (c) => {
    o.pedido("preparacao");
    const n = randomBytes(12).toString("hex");
    const sessao = await o.sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      o.falhou("preparacao", "sem_sessao");
      return pagina(paginaSemSessao(n), 401, n);
    }
    if (o.preparacao === undefined) {
      o.falhou("preparacao", "nao_encontrado");
      return pagina(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    const lista = await o.preparacao.listarPreparacoes(sessao.tenantId, sessao.actor);
    if (lista.tipo !== "ok") {
      o.falhou("preparacao", "indisponivel");
      return pagina(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    return pagina(paginaDaPreparacao(n, lista.valor), 200, n, sessao.renovar);
  });

  // As mesmas barreiras do `PATCH /painel/produtos/:id`, pelas razões de lá: só JSON,
  // `Idempotency-Key`, corpo com tecto e a segunda leitura da revogação.
  app.post("/painel/preparacao", async (c) => {
    o.pedido("preparacao_gravar");
    const responder = (estado: number, corpo: unknown, extra: Record<string, string> = {}): Response => {
      if (estado !== 200) o.falhou("preparacao_gravar", MOTIVO_POR_ESTADO[estado] ?? "invalido");
      return new Response(JSON.stringify(corpo), {
        status: estado,
        headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...extra },
      });
    };
    const sessao = await o.sessaoDe(c.req.header("cookie"));
    if (sessao === null) return responder(401, { erro: "sessao" });
    const { tenantId, actor, renovar } = sessao;
    const { preparacao: com } = o;
    if (com === undefined) return responder(404, { erro: "nao_encontrado" }, renovar);
    if (!(c.req.header("content-type") ?? "").toLowerCase().startsWith("application/json")) {
      return responder(415, { erro: "tipo_de_conteudo" }, renovar);
    }
    const chave = c.req.header("idempotency-key") ?? "";
    if (!FORMA_DA_CHAVE.test(chave)) return responder(400, { erro: "idempotency_key" }, renovar);
    const bytes = await lerAte(c.req.raw, CORPO_MAXIMO_DA_ACCAO);
    let corpo: unknown = null;
    try {
      if (bytes !== null) corpo = JSON.parse(Buffer.from(bytes).toString("utf8"));
    } catch {
      // Fica `null`, e recusa-se já a seguir.
    }
    const accao = lerAccao(corpo);
    if (accao === null) return responder(400, { erro: "campos", texto: ERROS.campos }, renovar);

    const desfecho = await o.idempotencia.uma(tenantId, chave, `preparacao\u0000${JSON.stringify(corpo)}`, async (): Promise<Guardada> => {
      if (await sessao.revogada()) return { estado: 401, corpo: { erro: "sessao" }, guardar: false };
      return guardada(await com.preparar(tenantId, actor, accao));
    });
    if (desfecho.tipo === "reutilizada") return responder(422, { erro: "idempotency_key_reutilizada" }, renovar);
    const extra = desfecho.tipo === "repetida" ? { ...renovar, "idempotent-replayed": "true" } : renovar;
    return responder(desfecho.resposta.estado, desfecho.resposta.corpo, extra);
  });
}
