/**
 * O stock por loja ou armazém, no painel (KAM-391).
 *
 *     GET   /painel/pontos-de-stock        os pontos da loja, um por formulário, e um vazio no fim
 *     POST  /painel/pontos-de-stock        grava um: sem `id` é novo, com `id` pede a versão lida
 *     POST  /painel/produtos/:id/stock     quanto há de um artigo em cada ponto (`./rotas_produtos.ts`)
 *
 * Quem valida, conta os dez activos e soma é o COM (`stock/pontos.ts` de lá). Um ponto não se
 * apaga, desliga-se, e só sem stock.
 *
 * A secção do artigo só aparece com dois pontos activos: com um só, a loja escreve o total como
 * sempre escreveu. Num artigo já repartido o campo do total sai da página, porque é a soma.
 *
 * Sem a `COM_PONTOS_DE_STOCK`, as três rotas respondem 404 e nada disto se mostra.
 */

import type { Hono } from "hono";

import type { Actor, Resposta } from "./comercio.ts";
import type { Guardada } from "./idempotencia.ts";
import { guiaoDaLista, tratadoresDaLista, type OpcoesDaLista } from "./lista_da_loja.ts";
import { escapar, moldura } from "./pagina.ts";
import { guiaoDaSeccao } from "./seccao.ts";
import { STOCK_MAXIMO } from "./validacao.ts";

export interface PontoDeStock {
  readonly id: string;
  readonly nome: string;
  /** O ponto de levantamento que se serve daqui. `null` é um armazém. */
  readonly levantamentoPontoId: string | null;
  readonly activo: boolean;
  readonly versao: number;
  /** Quantos artigos têm aqui unidades. */
  readonly artigos: number;
}

export type GravacaoDePontoDeStock = Omit<PontoDeStock, "id" | "artigos"> & { readonly id: string | null };

export interface ArtigoPorPontos {
  readonly sku: string;
  readonly versao: string;
  readonly quantidade: number | null;
  readonly reservada: number;
  /** Vazio: um só total, sem pontos. */
  readonly pontos: readonly { readonly id: string; readonly quantidade: number; readonly reservada: number }[];
}

/** O que o COM devolve à leitura. Ver o `PontosDaLoja` de lá. */
export interface StockDaLoja {
  readonly pontos: readonly PontoDeStock[];
  readonly levantamento: readonly { readonly id: string; readonly nome: string }[];
  readonly porRepartir: number;
  readonly artigo?: ArtigoPorPontos;
}

export interface Reparticao {
  readonly versao: string;
  /** Vazio volta a um só total. */
  readonly pontos: readonly { readonly id: string; readonly quantidade: number }[];
}

export interface DesfechoDaReparticao {
  readonly desfecho: "gravada" | "mudou" | "abaixo_do_reservado" | "encomenda_por_caber" | "reservas_por_acertar" | "ponto_desligado";
  readonly artigo?: ArtigoPorPontos;
}

/** O que o painel pede ao COM. O tenant é o da sessão, como no `Comercio`. */
export interface StockPorPontoDoPainel {
  lerStock(tenantId: string, a: Actor, sku: string | null): Promise<Resposta<StockDaLoja>>;
  gravarPontoDeStock(tenantId: string, a: Actor, ponto: GravacaoDePontoDeStock): Promise<Resposta<PontoDeStock>>;
  repartirStock(tenantId: string, a: Actor, sku: string, r: Reparticao): Promise<Resposta<DesfechoDaReparticao>>;
}

/** Os limites do COM (`LIMITES_DO_PONTO_DE_STOCK`), que o ensaio confronta. */
export const LIMITES = { nome: 24, activos: 10 } as const;
const CORPO_MAXIMO = 1024;

const TEXTOS_DO_PONTO = {
  campos: `Confirme os campos. O nome tem até ${LIMITES.nome} letras, sem telefones. Um ponto que ainda tem stock não se desliga: passe primeiro as unidades para outro.`,
  cheia: `A loja já tem ${LIMITES.activos} pontos de stock activos. Desligue um para ligar outro.`,
  nome_repetido: "Já tem um ponto activo com este nome, ou que serve essa loja. Mude esse.",
} as const;

export const GUIAO_DOS_PONTOS_DE_STOCK = guiaoDaLista("ponto-de-stock", "/painel/pontos-de-stock", [
  "nome: e.nome.value, levantamento: e.levantamento.value, activo: e.activo.checked",
]);

// ------------------------------------------------------------- os pontos

function formulario(p: PontoDeStock | null, lojas: StockDaLoja["levantamento"]): string {
  const opcoes = lojas
    .map((l) => `<option value="${escapar(l.id)}"${l.id === p?.levantamentoPontoId ? " selected" : ""}>${escapar(l.nome)}</option>`)
    .join("");
  // Um ponto de levantamento desligado já não vem na lista, e gravar o resto não o pode apagar.
  const antiga =
    p === null || p.levantamentoPontoId === null || lojas.some((l) => l.id === p.levantamentoPontoId)
      ? ""
      : `<option value="${escapar(p.levantamentoPontoId)}" selected>Um ponto de levantamento desligado</option>`;
  const artigos = p === null || p.artigos === 0 ? "" : `<p>Tem ${p.artigos} ${p.artigos === 1 ? "artigo" : "artigos"} com stock.</p>`;
  return `<details class="cartao"${p === null ? " open" : ""}><summary>${p === null ? "Novo ponto de stock" : `${escapar(p.nome)}${p.activo ? "" : " (desligado)"}`}</summary>
<form class="ponto-de-stock" data-id="${escapar(p?.id ?? "")}" data-versao="${p?.versao ?? 0}">${artigos}
<label>Nome, só para si <input name="nome" required maxlength="${LIMITES.nome}" value="${escapar(p?.nome ?? "")}"></label>
<label>O cliente levanta aqui? <select name="levantamento"><option value="">Não, é só armazém</option>${opcoes}${antiga}</select></label>
<label><input type="checkbox" name="activo"${p === null || p.activo ? " checked" : ""}> Este ponto tem stock para vender</label>
<button type="submit">Gravar</button> <span class="saida" role="status"></span></form></details>`;
}

/** A página: um ponto por cartão, e o novo no fim. */
export function paginaDosPontosDeStock(nonce: string, { pontos, levantamento, porRepartir }: StockDaLoja): string {
  const activos = pontos.filter((p) => p.activo);
  const estado: string[] = [];
  if (activos.length < 2) {
    estado.push("<p>Só precisa disto se tiver stock em mais do que um sítio. Com um só ponto, tudo fica como está: a quantidade escreve-se na página de cada produto.</p>");
  } else {
    estado.push(`<p>${activos.length} de ${LIMITES.activos} pontos activos. Diga quanto há em cada um na página de cada produto.</p>`);
    if (porRepartir > 0) {
      estado.push(`<p>${porRepartir === 1 ? "Um produto ainda tem" : `${porRepartir} produtos ainda têm`} um só total. Enquanto for assim, o cliente pode comprá-los em qualquer loja, mesmo que lá não estejam.</p>`);
    }
    const semStock = levantamento.filter((l) => !activos.some((p) => p.levantamentoPontoId === l.id)).map((l) => escapar(l.nome));
    if (semStock.length > 0) {
      estado.push(`<p class="aviso">Sem stock ligado: ${semStock.join(", ")}. Quem lá quiser levantar não consegue comprar os produtos que já repartiu.</p>`);
    }
  }
  return moldura(
    nonce,
    "Pontos de stock",
    `<p>Os sítios onde tem produtos: uma loja, um armazém. O Assistente só deixa levantar onde há o artigo, e conta o stock de todos para as entregas.</p>
${estado.join("\n")}${pontos.map((p) => formulario(p, levantamento)).join("\n")}${formulario(null, levantamento)}`,
    `<script nonce="${escapar(nonce)}">${GUIAO_DOS_PONTOS_DE_STOCK}</script>`,
  );
}

/** O corpo do `POST` de um ponto. Os limites do nome são do COM. */
export function lerPontoDeStock(corpo: unknown): GravacaoDePontoDeStock | "campos" {
  if (typeof corpo !== "object" || corpo === null || Array.isArray(corpo)) return "campos";
  const { id, versao, nome, levantamento, activo } = corpo as Record<string, unknown>;
  if (id !== null && typeof id !== "string") return "campos";
  if (typeof versao !== "number" || !Number.isInteger(versao) || versao < 0) return "campos";
  if (typeof nome !== "string" || typeof levantamento !== "string" || typeof activo !== "boolean") return "campos";
  return { id, versao, nome, levantamentoPontoId: levantamento === "" ? null : levantamento, activo };
}

export interface OpcoesDoStockPorPonto extends OpcoesDaLista {
  /** Ausente com a `COM_PONTOS_DE_STOCK` desligada, e as rotas dão 404. */
  readonly stockPorPonto: StockPorPontoDoPainel | undefined;
}

/** Monta as duas rotas da página. A do artigo está nas dos produtos. */
export function rotasDosPontosDeStock(app: Hono, o: OpcoesDoStockPorPonto): void {
  const { stockPorPonto } = o;
  const { pagina, gravar } = tratadoresDaLista<PontoDeStock, GravacaoDePontoDeStock, never, StockDaLoja>(o, {
    rotas: { ler: "pontos_de_stock", gravar: "ponto_de_stock_gravar" },
    corpoMaximo: CORPO_MAXIMO,
    textos: TEXTOS_DO_PONTO,
    operacoes: stockPorPonto && {
      listar: (tenantId, a) => stockPorPonto.lerStock(tenantId, a, null),
      gravar: (tenantId, a, ponto) => stockPorPonto.gravarPontoDeStock(tenantId, a, ponto),
    },
    ler: lerPontoDeStock,
    desenhar: (n, lido) => paginaDosPontosDeStock(n, lido),
  });
  app.get("/painel/pontos-de-stock", pagina);
  app.post("/painel/pontos-de-stock", gravar);
}

// ------------------------------------------------------------- o artigo

const TEXTOS_DO_ARTIGO: Readonly<Record<string, string>> = {
  corpo: "Não foi possível ler o que escreveu. Recarregue a página.",
  quantidade: "Escreva a quantidade em todos os pontos, só com algarismos e até 1 000 000. Se num deles não há, escreva 0.",
  abaixo_do_reservado: "Há encomendas por pagar à espera de unidades de um destes pontos. A quantidade não pode ficar abaixo das reservadas.",
  encomenda_por_caber: "Há uma encomenda por pagar que não cabe em nenhum ponto, ou naquele onde o cliente a vai levantar. Junte num só ponto as unidades dela, ou espere que se pague ou expire.",
  reservas_por_acertar: "As unidades reservadas deste produto não batem certo com as encomendas por pagar. Fale com a KAMBÁ para as acertar antes de o repartir.",
  ponto_desligado: "Um destes pontos já não está activo. Recarregue a página.",
  conflito: "Este produto mudou entretanto, talvez por uma venda. Recarregue a página para ver o que há agora.",
  nao_encontrado: "Este produto já não existe.",
  sessao: "A sessão terminou. Entre outra vez.",
  indisponivel: "Não foi possível gravar. Tente outra vez daqui a pouco.",
};

/** A resposta a uma recusa, com o texto que o dono lê. Não se guarda: o mesmo pedido pode voltar. */
export const recusaDaReparticao = (estado: number, erro: string): Guardada => ({
  estado, corpo: { erro, texto: TEXTOS_DO_ARTIGO[erro] }, guardar: false,
});

/** O corpo do `POST` do artigo, ou a chave do texto que diz o que está mal. */
export function lerReparticao(corpo: Record<string, unknown> | null): Reparticao | "corpo" | "quantidade" {
  const { versao, pontos } = corpo ?? {};
  if (typeof versao !== "string" || !Array.isArray(pontos) || pontos.length > LIMITES.activos) return "corpo";
  const lidos: { id: string; quantidade: number }[] = [];
  for (const bruto of pontos as unknown[]) {
    const { id, quantidade } = (bruto ?? {}) as Record<string, unknown>;
    if (typeof id !== "string" || typeof quantidade !== "string") return "corpo";
    if (!/^[0-9]{1,7}$/.test(quantidade) || Number(quantidade) > STOCK_MAXIMO) return "quantidade";
    lidos.push({ id, quantidade: Number(quantidade) });
  }
  return { versao, pontos: lidos };
}

/** O que o COM respondeu, na resposta da rota. */
export function respostaDaReparticao(r: Resposta<DesfechoDaReparticao>): Guardada {
  if (r.tipo === "conflito") return recusaDaReparticao(409, "conflito");
  if (r.tipo === "erro") {
    if (r.erro === "NOT_FOUND") return recusaDaReparticao(404, "nao_encontrado");
    return r.erro === "VALIDATION_ERROR" ? recusaDaReparticao(400, "corpo") : recusaDaReparticao(503, "indisponivel");
  }
  const { desfecho, artigo } = r.valor;
  return desfecho === "gravada" ? { estado: 200, corpo: { versao: artigo?.versao } } : recusaDaReparticao(409, desfecho);
}

/** O artigo está repartido? Então o total é a soma, e não se escreve. */
export const repartido = (s: StockDaLoja | null): boolean => (s?.artigo?.pontos.length ?? 0) > 0;

/** A secção da página do produto. Com `null` não se leu: não se mostra vazia. */
export function seccaoDoStock(sku: string, s: StockDaLoja | null): string {
  if (s === null) {
    return '<section class="cartao"><h2>Stock em cada ponto</h2><p>Não foi possível ler o stock por ponto. Recarregue a página.</p></section>';
  }
  const activos = s.pontos.filter((p) => p.activo);
  const { artigo } = s;
  if (artigo === undefined || (activos.length < 2 && !repartido(s))) return "";
  const campos = activos.map((p) => {
    const aqui = artigo.pontos.find((n) => n.id === p.id);
    const reservadas = aqui === undefined || aqui.reservada === 0 ? "" : ` (${aqui.reservada} reservadas)`;
    const valor = aqui?.quantidade ?? (repartido(s) ? 0 : "");
    return `<label>${escapar(p.nome)}${reservadas} <input data-ponto="${escapar(p.id)}" required inputmode="numeric" pattern="[0-9]*" value="${valor}"></label>`;
  });
  const como = repartido(s)
    ? "O total é a soma destes. Inclua as reservadas em encomendas por pagar, e não conte o que já está pago e por levantar."
    : "Este produto tem um só total. Se disser quanto há em cada ponto, o total passa a ser a soma, e só se levanta onde houver.";
  const juntar = repartido(s)
    ? ' <button type="submit" name="juntar" formnovalidate>Voltar a um só total</button>'
    : "";
  return `<form class="stock cartao" data-sku="${escapar(sku)}" data-versao="${escapar(artigo.versao)}"><h2>Stock em cada ponto</h2>
<p>${como}</p>
${campos.join("\n")}
<button type="submit">Gravar stock</button>${juntar} <span class="saida" role="status"></span></form>`;
}

export const GUIAO_DO_STOCK = guiaoDaSeccao("stock", [
  "pontos: ev.submitter && ev.submitter.name === 'juntar' ? [] :",
  "  Array.from(f.querySelectorAll('input[data-ponto]')).map(function (i) {",
  "    return { id: i.dataset.ponto, quantidade: i.value.trim() }; })",
]);
