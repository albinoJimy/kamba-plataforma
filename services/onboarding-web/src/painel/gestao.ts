/**
 * A gestão das vendas pelo dono (KAM-411): o vocabulário do painel, e a página das reservas e das
 * vendas que não se fizeram.
 *
 *     GET   /painel/gestao   as reservas activas, as vendas perdidas e os carrinhos parados
 *     POST  /painel/gestao   uma acção, em JSON: libertar, prolongar, corrigir, retirar, reembolsar
 *
 * A correcção de uma encomenda e a ficha do cliente estão no `./correccao.ts`. Quem decide, guarda e
 * audita é o COM (`gestao/` de lá). Por pagar, a página não mostra valores (KAM-410).
 *
 * Sem a `COM_PAINEL_DE_GESTAO`, as rotas respondem 404 e nada se mostra.
 */

import type { Hono } from "hono";

import type { Actor, Resposta } from "./comercio.ts";
import { FORMA_DA_CHAVE, type Guardada } from "./idempotencia.ts";
import { lerAte } from "./importacao.ts";
import type { MotivoDeErro } from "./metricas.ts";
import { dataEmLuanda, escapar, horaEmLuanda, kz, moldura, paginaIndisponivel, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { actor, canonico, html, json, nonce, type ContextoDoPainel } from "./rotas_comum.ts";

/** Cabe uma correcção com as vinte linhas que uma encomenda pode ter. */
const CORPO_MAXIMO_DA_GESTAO = 8 * 1024;

export interface ArtigoDaLista {
  readonly nome: string;
  readonly qty: number;
}

export interface Lista<T> {
  readonly linhas: readonly T[];
  readonly haMais: boolean;
}

export interface ReservaActiva {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly artigos: readonly ArtigoDaLista[];
  /** Até quando se pode pagar. `null` se ainda não há dados de pagamento. */
  readonly prazoAt: string | null;
  /** O mais tarde que a loja o pode dar. */
  readonly limiteAt: string;
  /** Porque não se liberta, ou não se prolonga. `null` se se pode. */
  readonly naoLiberta: string | null;
  readonly naoProlonga: string | null;
  /** Há uma versão nova à espera do cliente. */
  readonly correccaoId: string | null;
}

export interface VendaPerdida {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly causa: string;
  readonly perdidaAt: string;
  readonly artigos: readonly ArtigoDaLista[];
}

export interface CarrinhoParado {
  readonly mexidoAt: string;
  readonly vencido: boolean;
  readonly artigos: readonly ArtigoDaLista[];
}

export interface VendasPorFazer {
  readonly perdidas: Lista<VendaPerdida>;
  readonly carrinhos: Lista<CarrinhoParado>;
}

export interface CorreccaoDaEncomenda {
  readonly id: string;
  readonly tipo: "versao_nova" | "reembolso_parcial";
  readonly motivo: string;
  readonly estado: string;
  readonly por: string;
  readonly criadoAt: string;
  readonly artigos: readonly ArtigoDaLista[];
  readonly entregaModo: string | null;
  readonly zona: string | null;
  readonly ponto: string | null;
  readonly nova: { readonly orderId: string; readonly numeroPublico: string } | null;
  readonly valorMinor: bigint | null;
  readonly desfecho: string | null;
}

export interface CorreccoesDaEncomenda {
  readonly correccoes: readonly CorreccaoDaEncomenda[];
  /** Porque já não se propõe uma versão nova. `null` se se pode. */
  readonly naoCorrige: string | null;
  /** Quanto se pode devolver ainda, sem desfazer a encomenda. Zero se não está paga. */
  readonly maximoMinor: bigint;
}

export interface FichaDoCliente {
  readonly nome: string | null;
  readonly encomendas: Lista<{
    readonly orderId: string;
    readonly numeroPublico: string;
    readonly estado: string;
    readonly criadoAt: string;
    readonly totalMinor: bigint;
  }>;
  readonly totais: { readonly encomendas: number; readonly pagas: number; readonly pagoMinor: bigint };
  readonly passagens: Lista<{ readonly motivo: string; readonly abertaAt: string; readonly retomadaAt: string | null }>;
}

export interface PedidoDeCorreccao {
  readonly motivo: string;
  readonly linhas: readonly { readonly sku: string; readonly qty: number }[];
  /** Ausente, a entrega fica como está. */
  readonly entrega?: { readonly modo: "levantamento"; readonly ponto_id?: string } | { readonly modo: "entrega"; readonly zona_id: string };
}

export interface PedidoDeDevolucao {
  readonly valorMinor: bigint;
  readonly motivo: string;
  /** O máximo que a página mostrava: se já não for esse, não se regista. */
  readonly maximoMinor: bigint;
}

/** `motivo` é uma das chaves dos `TEXTOS_DAS_RECUSAS_DA_GESTAO`. */
export type FeitoDaGestao =
  | { readonly feito: true }
  | { readonly feito: false; readonly motivo?: string; readonly sku?: string; readonly maximoMinor?: bigint };

/** O que o painel pede ao COM. O tenant é o da sessão, como no `Comercio`. */
export interface GestaoDoPainel {
  reservasActivas(tenantId: string, a: Actor): Promise<Resposta<Lista<ReservaActiva>>>;
  vendasPorFazer(tenantId: string, a: Actor): Promise<Resposta<VendasPorFazer>>;
  libertarReserva(tenantId: string, a: Actor, orderId: string): Promise<Resposta<FeitoDaGestao>>;
  /** `prazoAt` é o que a página mostrava: se já não for esse, não se prolonga. */
  prolongarReserva(tenantId: string, a: Actor, orderId: string, horas: number, prazoAt: string): Promise<Resposta<FeitoDaGestao>>;
  proporCorreccao(tenantId: string, a: Actor, orderId: string, p: PedidoDeCorreccao): Promise<Resposta<FeitoDaGestao>>;
  retirarCorreccao(tenantId: string, a: Actor, correccaoId: string): Promise<Resposta<FeitoDaGestao>>;
  devolverParte(tenantId: string, a: Actor, orderId: string, p: PedidoDeDevolucao): Promise<Resposta<FeitoDaGestao>>;
  correccoesDaEncomenda(tenantId: string, a: Actor, orderId: string): Promise<Resposta<CorreccoesDaEncomenda>>;
  fichaDoCliente(tenantId: string, a: Actor, orderId: string): Promise<Resposta<FichaDoCliente>>;
}

/** Os motivos de uma correcção. As chaves são as do COM, que o ensaio confronta. */
export const TEXTOS_DOS_MOTIVOS_DA_CORRECCAO: Readonly<Record<string, string>> = {
  pedido_do_cliente: "O cliente pediu",
  erro_no_pedido: "O pedido tinha um erro",
  sem_stock: "Falta um artigo",
  outro: "Outro motivo",
};

/** Porque não se fez. As chaves são as do COM, que o ensaio confronta. */
export const TEXTOS_DAS_RECUSAS_DA_GESTAO: Readonly<Record<string, string>> = {
  ja_paga: "A encomenda já está paga. Agora só se pode devolver uma parte do dinheiro.",
  em_verificacao: "O pagamento desta encomenda está a ser confirmado. Espere pelo resultado.",
  com_recebido: "A loja já recebeu uma parte do dinheiro desta encomenda. Feche o pagamento primeiro.",
  em_entrega: "A encomenda já saiu da loja.",
  por_aceitar: "A loja ainda não aceitou esta encomenda. Aceite-a primeiro, ou recuse-a, e só depois a corrija.",
  ja_fechada: "A encomenda já está fechada.",
  sem_reserva: "Os artigos desta encomenda já não estão reservados.",
  sem_cobranca: "O cliente ainda não recebeu os dados para pagar, e não há prazo para prolongar.",
  por_referencia: "O prazo de um pagamento por referência não se prolonga.",
  no_limite: "Os artigos já estão reservados pelo tempo máximo, que é de 72 horas.",
  sem_mudanca: "A encomenda ficava igual. Mude a quantidade, um artigo ou a entrega.",
  artigo_indisponivel: "Este artigo não está à venda, ou tem de se escolher uma opção dele.",
  sem_stock: "Não há unidades que cheguem.",
  preco_combinado: "O preço deste artigo foi combinado para esta quantidade. Pode tirá-lo, mas não mudar a quantidade.",
  sem_morada: "O cliente não deu morada nesta encomenda. Para a entregar, ele tem de fazer um pedido novo.",
  zona_indisponivel: "A loja não entrega nessa zona agora.",
  ponto_indisponivel: "Não se pode levantar nesse sítio agora.",
  meio_indisponivel: "O meio de pagamento que o cliente escolheu não serve para esta entrega.",
  acima_do_limite: "O valor passa do máximo que uma encomenda pode ter.",
  por_pagar: "A encomenda não está paga. Corrija-a em vez de devolver dinheiro.",
  ja_em_reembolso: "O dinheiro desta encomenda já está todo para devolver.",
  mudou: "Esta encomenda mudou entretanto, ou o pedido já tinha ficado gravado. Recarregue a página e confirme.",
};
const VALOR_A_MAIS = "Por aqui devolve-se menos do que a encomenda toda.";
const MUDOU = "Isto mudou entretanto. Recarregue a página.";
const INDISPONIVEL = "Não foi possível gravar. Tente outra vez daqui a pouco.";
const CAMPOS = "Confirme os campos.";

/** Porque se perdeu a venda. As chaves são as causas do registo de estados do COM. */
export const TEXTOS_DAS_CAUSAS: Readonly<Record<string, string>> = {
  "payment.expired": "Passou o prazo para pagar",
  ttl: "Passou o prazo para confirmar",
  cliente_desiste: "O cliente desistiu",
  dono_recusa: "A loja recusou",
  // KAM-432: as razões que a loja escolhe, e o aceite que já não tinha stock.
  dono_recusa_sem_stock: "A loja recusou: sem stock",
  dono_recusa_loja_fechada: "A loja recusou: estava fechada",
  dono_recusa_entrega: "A loja recusou: não dava para entregar",
  aceite_sem_stock: "Quando a loja aceitou, já não havia stock",
  loja_liberta: "A loja libertou a reserva",
};

const quando = (iso: string): string => `${dataEmLuanda(iso)} às ${horaEmLuanda(iso)}`;
export const listaDeArtigos = (artigos: readonly ArtigoDaLista[]): string =>
  `<ul>${artigos.map((l) => `<li>${l.qty} × ${escapar(l.nome)}</li>`).join("")}</ul>`;
export const ligacaoDaEncomenda = (e: { readonly orderId: string; readonly numeroPublico: string }): string =>
  `<a href="/painel/encomendas/${encodeURIComponent(e.orderId)}">${escapar(e.numeroPublico)}</a>`;

/**
 * O guião de todos os formulários da gestão. **Literal**, pela razão do `GUIAO_DOS_PRODUTOS`. A
 * chave é uma por conteúdo, e o `prazo` e o `maximo` são os que a página mostrava: se a resposta do COM
 * se perdeu depois de ele gravar, repetir o toque ouve que a encomenda mudou, e não grava outra vez.
 */
export const GUIAO_DA_GESTAO = [
  "document.querySelectorAll('form.gestao').forEach(function (f) {",
  "  var saida = f.querySelector('.saida'), ultimo = '', chave = '';",
  "  var juntar = f.querySelector('.juntar'), molde = f.querySelector('.novo');",
  "  if (juntar) juntar.addEventListener('click', function () {",
  "    var outro = molde.cloneNode(true);",
  "    outro.querySelector('select').value = ''; outro.querySelector('input').value = '1';",
  "    juntar.before(outro); });",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var b = ev.submitter;",
  "    if (b && b.dataset.confirmar && !window.confirm(b.dataset.confirmar)) return;",
  "    var o = { accao: f.dataset.accao }, nomes = {}, linhas = [];",
  "    ['encomenda', 'correccao', 'prazo', 'maximo'].forEach(function (k) { if (f.dataset[k]) o[k] = f.dataset[k]; });",
  "    ['horas', 'motivo', 'entrega', 'valor_kz'].forEach(function (k) {",
  "      if (f.elements[k]) o[k] = f.elements[k].value.trim(); });",
  "    f.querySelectorAll('[data-sku]').forEach(function (x) {",
  "      nomes[x.dataset.sku] = x.dataset.nome;",
  "      linhas.push({ sku: x.dataset.sku, qty: Number(x.value) }); });",
  "    f.querySelectorAll('.novo').forEach(function (x) {",
  "      var s = x.querySelector('select'); if (!s.value) return;",
  "      nomes[s.value] = s.options[s.selectedIndex].textContent;",
  "      linhas.push({ sku: s.value, qty: Number(x.querySelector('input').value) }); });",
  "    if (f.dataset.accao === 'corrigir') o.linhas = linhas;",
  "    var corpo = JSON.stringify(o), botoes = f.querySelectorAll('button');",
  "    if (corpo !== ultimo) { ultimo = corpo; chave = crypto.randomUUID(); }",
  "    botoes.forEach(function (x) { x.disabled = true; });",
  "    saida.textContent = 'A gravar...';",
  "    try {",
  "      var r = await fetch('/painel/gestao', { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json', 'idempotency-key': chave }, body: corpo });",
  "      var j = await r.json().catch(function () { return {}; });",
  "      if (r.ok) { window.location.reload(); return; }",
  "      var de = j.sku && nomes[j.sku] ? nomes[j.sku] + ': ' : '';",
  "      saida.textContent = r.status === 401 ? 'A sessão terminou. Entre outra vez.' : de + (j.texto || 'Não foi possível gravar.');",
  "    } catch (x) { saida.textContent = 'Sem ligação. Tente outra vez.'; }",
  "    botoes.forEach(function (x) { x.disabled = false; });",
  "  });",
  "});",
].join("\n");

export const guiaoDaGestao = (n: string): string => `<script nonce="${escapar(n)}">${GUIAO_DA_GESTAO}</script>`;

const recusa = (motivo: string): string => escapar(TEXTOS_DAS_RECUSAS_DA_GESTAO[motivo] ?? "");

function formularioDoPrazo(r: ReservaActiva): string {
  if (r.naoProlonga !== null) return r.naoProlonga === r.naoLiberta ? "" : `<p>${recusa(r.naoProlonga)}</p>`;
  const horas = [3, 6, 12, 24, 48, 72].map((h) => `<option value="${h}"${h === 24 ? " selected" : ""}>${h} horas</option>`).join("");
  return `<form class="gestao" data-accao="prolongar" data-encomenda="${escapar(r.orderId)}" data-prazo="${escapar(r.prazoAt ?? "")}">
<label>Dar mais tempo para pagar <select name="horas">${horas}</select></label><p>No máximo até ${escapar(quando(r.limiteAt))}. O Assistente diz o novo prazo ao cliente.</p>
<button type="submit">Dar mais tempo</button><div class="saida" role="status"></div></form>`;
}

function formularioDeLibertar(r: ReservaActiva): string {
  if (r.naoLiberta !== null) return `<p>${recusa(r.naoLiberta)}</p>`;
  return `<form class="gestao" data-accao="libertar" data-encomenda="${escapar(r.orderId)}">
<button type="submit" data-confirmar="Cancelar a encomenda ${escapar(r.numeroPublico)}? Os artigos voltam à venda, o cliente é avisado, e não se volta atrás.">Cancelar e libertar os artigos</button><div class="saida" role="status"></div></form>`;
}

function cartaoDaReserva(r: ReservaActiva): string {
  const prazo = r.prazoAt === null ? "O cliente ainda não recebeu os dados para pagar." : `Pode pagar até ${escapar(quando(r.prazoAt))}.`;
  const espera = r.correccaoId === null ? "" : `<p class="aviso">Há uma mudança à espera da resposta do cliente.</p>`;
  return `<div class="cartao"><h3>${ligacaoDaEncomenda(r)}</h3>${listaDeArtigos(r.artigos)}<p>${prazo}</p>${espera}
${formularioDoPrazo(r)}<p><a href="/painel/encomendas/${encodeURIComponent(r.orderId)}/correccao">Corrigir a encomenda</a></p>${formularioDeLibertar(r)}</div>`;
}

const cauda = (l: Lista<unknown>): string => (l.haMais ? `<p class="aviso">Mostram-se só ${l.linhas.length}.</p>` : "");
const seccao = <T>(l: Lista<T>, vazia: string, como: (x: T) => string): string =>
  l.linhas.length === 0 ? `<p>${vazia}</p>` : `${cauda(l)}${l.linhas.map(como).join("\n")}`;

export function paginaDaGestao(n: string, reservas: Lista<ReservaActiva>, { perdidas, carrinhos }: VendasPorFazer): string {
  return moldura(
    n,
    "Reservas e vendas perdidas",
    `<h2>Artigos reservados</h2><p>Encomendas por pagar que têm artigos presos.</p>
${seccao(reservas, "Nenhuma encomenda por pagar tem artigos reservados.", cartaoDaReserva)}
<h2>Vendas perdidas</h2><p>Encomendas canceladas ou fora do prazo nos últimos 30 dias.</p>
${seccao(perdidas, "Nenhuma venda perdida.", (p) => {
  const causa = Object.hasOwn(TEXTOS_DAS_CAUSAS, p.causa) ? TEXTOS_DAS_CAUSAS[p.causa] : undefined;
  return `<div class="cartao"><p>${ligacaoDaEncomenda(p)}, ${escapar(quando(p.perdidaAt))}${causa === undefined ? "" : `. ${causa}`}.</p>${listaDeArtigos(p.artigos)}</div>`;
})}
<h2>Carrinhos parados</h2><p>Artigos que um cliente escolheu e não encomendou. Não dizemos de quem são.</p>
${seccao(carrinhos, "Nenhum carrinho parado.", (c) => `<div class="cartao"><p>Parado desde ${escapar(quando(c.mexidoAt))}.${c.vencido ? " Já não volta sozinho ao cliente." : ""}</p>${listaDeArtigos(c.artigos)}</div>`)}`,
    guiaoDaGestao(n),
  );
}

type Accao =
  | { readonly tipo: "libertar"; readonly orderId: string }
  | { readonly tipo: "prolongar"; readonly orderId: string; readonly horas: number; readonly prazoAt: string }
  | { readonly tipo: "corrigir"; readonly orderId: string; readonly pedido: PedidoDeCorreccao }
  | { readonly tipo: "retirar"; readonly correccaoId: string }
  | { readonly tipo: "reembolsar"; readonly orderId: string; readonly motivo: string; readonly valorMinor: bigint; readonly maximoMinor: bigint };

const FORMA_DO_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const eIdentificador = (valor: unknown): valor is string => typeof valor === "string" && FORMA_DO_ID.test(valor);

/** `""` deixa a entrega como está. `null` se não se percebe. */
function lerEntrega(valor: string): PedidoDeCorreccao["entrega"] | null {
  if (valor === "") return undefined;
  if (valor === "levantamento") return { modo: "levantamento" };
  const [tipo, id] = valor.split(":");
  if (!eIdentificador(id)) return null;
  return tipo === "zona" ? { modo: "entrega", zona_id: id } : tipo === "ponto" ? { modo: "levantamento", ponto_id: id } : null;
}

/** Uma quantidade de zero tira o artigo. `null` se uma linha não tem a forma dela. */
function lerLinhas(valor: unknown): PedidoDeCorreccao["linhas"] | null {
  if (!Array.isArray(valor)) return null;
  const quantas = new Map<string, number>();
  for (const bruta of valor as readonly unknown[]) {
    const { sku, qty } = (bruta ?? {}) as Readonly<Record<string, unknown>>;
    if (typeof sku !== "string" || sku === "" || typeof qty !== "number" || !Number.isInteger(qty) || qty < 0) return null;
    // Juntar um artigo que já lá está soma-se ao que há.
    quantas.set(sku, (quantas.get(sku) ?? 0) + qty);
  }
  return [...quantas].filter(([, qty]) => qty > 0).map(([sku, qty]) => ({ sku, qty }));
}

/** O corpo do `POST`, ou `null`. Os limites são do COM. */
export function lerAccaoDaGestao(corpo: unknown): Accao | null {
  if (typeof corpo !== "object" || corpo === null || Array.isArray(corpo)) return null;
  const c = corpo as Readonly<Record<string, unknown>>;
  if (c["accao"] === "retirar") return eIdentificador(c["correccao"]) ? { tipo: "retirar", correccaoId: c["correccao"] } : null;
  const { encomenda: orderId, motivo } = c;
  if (!eIdentificador(orderId)) return null;
  if (c["accao"] === "libertar") return { tipo: "libertar", orderId };
  if (c["accao"] === "prolongar") {
    const { horas, prazo } = c;
    return typeof horas === "string" && /^[1-9]\d?$/.test(horas) && typeof prazo === "string" && !Number.isNaN(Date.parse(prazo))
      ? { tipo: "prolongar", orderId, horas: Number(horas), prazoAt: prazo }
      : null;
  }
  if (typeof motivo !== "string" || !Object.hasOwn(TEXTOS_DOS_MOTIVOS_DA_CORRECCAO, motivo)) return null;
  if (c["accao"] === "corrigir") {
    const [linhas, entrega] = [lerLinhas(c["linhas"]), typeof c["entrega"] === "string" ? lerEntrega(c["entrega"]) : null];
    if (linhas === null || entrega === null) return null;
    return { tipo: "corrigir", orderId, pedido: { motivo, linhas, ...(entrega === undefined ? {} : { entrega }) } };
  }
  const { valor_kz: valor, maximo } = c;
  return c["accao"] === "reembolsar" && typeof valor === "string" && /^[1-9]\d{0,9}$/.test(valor) &&
    typeof maximo === "string" && /^\d{1,15}$/.test(maximo)
    ? { tipo: "reembolsar", orderId, motivo, valorMinor: BigInt(valor) * 100n, maximoMinor: BigInt(maximo) }
    : null;
}

function pedirAoCom(com: GestaoDoPainel, tenantId: string, a: Actor, x: Accao): Promise<Resposta<FeitoDaGestao>> {
  switch (x.tipo) {
    case "libertar":
      return com.libertarReserva(tenantId, a, x.orderId);
    case "prolongar":
      return com.prolongarReserva(tenantId, a, x.orderId, x.horas, x.prazoAt);
    case "corrigir":
      return com.proporCorreccao(tenantId, a, x.orderId, x.pedido);
    case "retirar":
      return com.retirarCorreccao(tenantId, a, x.correccaoId);
    case "reembolsar":
      return com.devolverParte(tenantId, a, x.orderId, x);
  }
}

/** **Só um sucesso se guarda**: o mesmo pedido tem de poder entrar quando a razão passa. */
function guardada(r: Resposta<FeitoDaGestao>): Guardada {
  const recusada = (estado: number, erro: string, texto: string, mais: object = {}): Guardada => ({
    estado,
    corpo: { erro, texto, ...mais },
    guardar: false,
  });
  if (r.tipo === "ok") {
    const v = r.valor;
    if (v.feito) return { estado: 200, corpo: {} };
    if (v.maximoMinor !== undefined) {
      return recusada(409, "recusado", `${VALOR_A_MAIS} O máximo agora é ${kz((v.maximoMinor / 100n) * 100n)}.`);
    }
    const texto = TEXTOS_DAS_RECUSAS_DA_GESTAO[v.motivo ?? ""] ?? MUDOU;
    return recusada(409, "recusado", texto, v.sku === undefined ? {} : { sku: v.sku });
  }
  if (r.tipo === "erro" && r.erro === "VALIDATION_ERROR") return recusada(400, "campos", CAMPOS);
  const mudou = r.tipo === "conflito" || r.erro === "NOT_FOUND";
  return mudou ? recusada(409, "conflito", MUDOU) : recusada(503, "indisponivel", INDISPONIVEL);
}

const MOTIVO_POR_ESTADO: Readonly<Record<number, MotivoDeErro>> = {
  401: "sem_sessao",
  404: "nao_encontrado",
  409: "conflito",
  503: "indisponivel",
};

export function rotasDaGestao(app: Hono, { opcoes, metricas, idempotencia, falhou, sessaoDe }: ContextoDoPainel): void {
  app.get("/painel/gestao", async (c) => {
    metricas.pedido("gestao");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("gestao", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const { s, renovar } = sessao;
    if (opcoes.gestao === undefined) {
      falhou("gestao", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, renovar);
    }
    const [reservas, vendas] = await Promise.all([
      opcoes.gestao.reservasActivas(s.tenantId, actor(s)),
      opcoes.gestao.vendasPorFazer(s.tenantId, actor(s)),
    ]);
    if (reservas.tipo !== "ok" || vendas.tipo !== "ok") {
      falhou("gestao", "indisponivel");
      return html(paginaIndisponivel(n), 503, n, renovar);
    }
    return html(paginaDaGestao(n, reservas.valor, vendas.valor), 200, n, renovar);
  });

  // As mesmas barreiras das devoluções, pelas razões de lá: só JSON, `Idempotency-Key`, corpo com
  // tecto e a segunda leitura da revogação.
  app.post("/painel/gestao", async (c) => {
    metricas.pedido("gestao_gravar");
    const responder = (estado: number, corpo: unknown, extra: Record<string, string> = {}): Response => {
      if (estado !== 200) falhou("gestao_gravar", MOTIVO_POR_ESTADO[estado] ?? "invalido");
      return json(corpo, estado, extra);
    };
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return responder(401, { erro: "sessao" });
    const { s, renovar } = sessao;
    const { gestao: com } = opcoes;
    if (com === undefined) return responder(404, { erro: "nao_encontrado" }, renovar);
    if (!(c.req.header("content-type") ?? "").toLowerCase().startsWith("application/json")) {
      return responder(415, { erro: "tipo_de_conteudo" }, renovar);
    }
    const chave = c.req.header("idempotency-key") ?? "";
    if (!FORMA_DA_CHAVE.test(chave)) return responder(400, { erro: "idempotency_key" }, renovar);
    const bytes = await lerAte(c.req.raw, CORPO_MAXIMO_DA_GESTAO);
    let corpo: unknown = null;
    try {
      if (bytes !== null) corpo = JSON.parse(Buffer.from(bytes).toString("utf8"));
    } catch {
      // Fica `null`, e recusa-se já a seguir.
    }
    const accao = lerAccaoDaGestao(corpo);
    if (accao === null) return responder(400, { erro: "campos", texto: CAMPOS }, renovar);
    const desfecho = await idempotencia.uma(s.tenantId, chave, `gestao\u0000${canonico(corpo)}`, async (): Promise<Guardada> => {
      if (await opcoes.revogacoes.revogada(s)) return { estado: 401, corpo: { erro: "sessao" }, guardar: false };
      return guardada(await pedirAoCom(com, s.tenantId, actor(s), accao));
    });
    if (desfecho.tipo === "reutilizada") return responder(422, { erro: "idempotency_key_reutilizada" }, renovar);
    const extra = desfecho.tipo === "repetida" ? { ...renovar, "idempotent-replayed": "true" } : renovar;
    return responder(desfecho.resposta.estado, desfecho.resposta.corpo, extra);
  });
}
