/**
 * A correcção de uma encomenda e a ficha do cliente dela (KAM-411).
 *
 *     GET   /painel/encomendas/:id/correccao   o que já se corrigiu, e o que ainda se pode
 *     POST  /painel/encomendas/:id/cliente     a ficha de quem a fez, a pedido do dono e auditada no COM
 *
 * Antes de paga, corrigir é propor uma versão nova, que só vale quando o cliente a aceita no
 * WhatsApp. Depois de paga, só se devolve uma parte, e quem devolve é a loja (ADR-004). Grava-se tudo
 * pelo `POST /painel/gestao` (`./gestao.ts`).
 */

import type { Hono } from "hono";

import type { Actor, Comercio, Encomenda, LinhaDaEncomenda, Oferta, Resposta } from "./comercio.ts";
import { TEXTOS_DOS_DESFECHOS } from "./devolucoes.ts";
import {
  type CorreccaoDaEncomenda,
  type CorreccoesDaEncomenda,
  eIdentificador,
  type FichaDoCliente,
  guiaoDaGestao,
  ligacaoDaEncomenda,
  listaDeArtigos,
  TEXTOS_DAS_RECUSAS_DA_GESTAO,
  TEXTOS_DOS_MOTIVOS_DA_CORRECCAO,
} from "./gestao.ts";
import {
  dataEmLuanda,
  escapar,
  horaEmLuanda,
  kz,
  moldura,
  NOMES_DOS_ESTADOS,
  paginaIndisponivel,
  paginaNaoEncontrada,
  paginaSemSessao,
  valorPorVer,
} from "./pagina.ts";
import type { Ponto } from "./pontos.ts";
import { actor, html, nonce, type ContextoDoPainel } from "./rotas_comum.ts";
import type { Zona } from "./zonas.ts";

/** O que se pode escolher para a versão nova. */
export interface EscolhasDaCorreccao {
  readonly ofertas: readonly Oferta[];
  readonly zonas: readonly Zona[];
  readonly pontos: readonly Ponto[];
}

const quando = (iso: string): string => `${dataEmLuanda(iso)} às ${horaEmLuanda(iso)}`;

/** As duas ligações da página da encomenda. */
export function parteDaGestao(e: Encomenda): string {
  const base = `/painel/encomendas/${encodeURIComponent(e.orderId)}`;
  return `<div class="cartao"><p><a href="${base}/correccao">Corrigir a encomenda, ou devolver uma parte do dinheiro</a></p>
<form method="post" action="${base}/cliente"><p>Quer ver o que este cliente já comprou? O pedido fica registado.</p><button type="submit">Ver a ficha do cliente</button></form></div>`;
}

const ESTADOS_DA_CORRECCAO: Readonly<Record<string, string>> = {
  proposta: "À espera da resposta do cliente",
  aceite: "O cliente aceitou",
  recusada: "O cliente quis manter a encomenda como estava",
  retirada: "A mudança foi retirada",
  pedida: "Dinheiro por devolver",
};

const motivos = `<label>Motivo <select name="motivo">${Object.entries(TEXTOS_DOS_MOTIVOS_DA_CORRECCAO)
  .map(([k, v]) => `<option value="${k}">${v}</option>`)
  .join("")}</select></label>`;

function cartaoDaCorreccao(c: CorreccaoDaEncomenda): string {
  const quem = c.por === "dono" ? "pela loja" : "pela KAMBÁ";
  const cabeca = `<p>${escapar(quando(c.criadoAt))}, ${quem}. ${escapar(TEXTOS_DOS_MOTIVOS_DA_CORRECCAO[c.motivo] ?? "")}.</p>`;
  if (c.tipo === "reembolso_parcial") {
    const estado = c.desfecho === null ? ESTADOS_DA_CORRECCAO["pedida"] : (TEXTOS_DOS_DESFECHOS[c.desfecho] ?? c.desfecho);
    return `<div class="cartao"><p>Devolver ${escapar(kz(c.valorMinor ?? 0n))}: ${escapar(estado ?? "")}.</p>${cabeca}</div>`;
  }
  const onde = c.entregaModo === "entrega" ? `Entrega em ${escapar(c.zona ?? "")}` : `Levantar${c.ponto === null ? " na loja" : ` em ${escapar(c.ponto)}`}`;
  const nova = c.nova === null ? "" : `<p>Passou a ser a encomenda ${ligacaoDaEncomenda(c.nova)}.</p>`;
  const retirar =
    c.estado === "proposta"
      ? `<form class="gestao" data-accao="retirar" data-correccao="${escapar(c.id)}"><button type="submit" data-confirmar="Retirar a mudança? A encomenda fica como está.">Retirar a mudança</button><div class="saida" role="status"></div></form>`
      : "";
  return `<div class="cartao"><p><strong>${escapar(ESTADOS_DA_CORRECCAO[c.estado] ?? "")}.</strong></p>${cabeca}${listaDeArtigos(c.artigos)}<p>${onde}</p>${nova}${retirar}</div>`;
}

function campoDaLinha(l: LinhaDaEncomenda): string {
  const dados = `data-sku="${escapar(l.sku ?? "")}" data-nome="${escapar(l.nome)}"`;
  // Um preço combinado vale para aquela quantidade: a linha fica ou sai.
  const campo = l.cotada
    ? `<select ${dados}><option value="${l.qty}" selected>${l.qty}, preço combinado</option><option value="0">Tirar</option></select>`
    : `<input type="number" inputmode="numeric" min="0" step="1" value="${l.qty}" required ${dados}>`;
  return `<label>${escapar(l.nome)} ${campo}</label>`;
}

function formularioDaVersaoNova(e: Encomenda, { ofertas, zonas, pontos }: EscolhasDaCorreccao): string {
  // Um produto com variantes não se junta por aqui: a opção escolhe-a o cliente.
  const vendaveis = ofertas.filter((o) => o.estado === "publicado" && o.comVariantes !== true && o.precoMinor !== null);
  const juntar =
    vendaveis.length === 0
      ? ""
      : `<h3>Juntar um artigo</h3><div class="novo"><label>Artigo <select><option value="">Nenhum</option>${vendaveis
          .map((o) => `<option value="${escapar(o.sku)}">${escapar(o.nome)}</option>`)
          .join("")}</select></label><label>Quantidade <input type="number" inputmode="numeric" min="1" step="1" value="1"></label></div>
<button type="button" class="juntar">Juntar outro artigo</button>`;
  const destinos = [
    ...(e.entrega === undefined ? [] : zonas.filter((z) => z.activa).map((z) => [`zona:${z.id}`, `Entregar em ${z.nome}`] as const)),
    ...pontos.filter((p) => p.activo).map((p) => [`ponto:${p.id}`, `Levantar em ${p.nome}`] as const),
    ...(e.entrega !== undefined && pontos.length === 0 ? [["levantamento", "Levantar na loja"] as const] : []),
  ];
  const entrega =
    `<label>Entrega <select name="entrega"><option value="">Como está</option>` +
    `${destinos.map(([v, t]) => `<option value="${escapar(v)}">${escapar(t)}</option>`).join("")}</select></label>`;
  return `<form class="gestao cartao" data-accao="corrigir" data-encomenda="${escapar(e.orderId)}">
<p>Escreva as quantidades certas. Zero tira o artigo. Os artigos que já estavam ficam com o preço que o cliente aceitou, e os novos entram com o preço de hoje.</p>
${(e.linhas ?? []).map(campoDaLinha).join("")}${juntar}<h3>Entrega e motivo</h3>${entrega}${motivos}
<p>O cliente recebe a mudança no WhatsApp, com o valor novo, e só vale se ele a aceitar. Até lá a encomenda fica como está. Uma mudança nova substitui a que ainda espera resposta.</p>
<button type="submit" data-confirmar="Enviar esta mudança ao cliente?">Propor ao cliente</button><div class="saida" role="status"></div></form>`;
}

function formularioDaDevolucao(e: Encomenda, maximoMinor: bigint, comDevolucoes: boolean): string {
  const maximo = maximoMinor / 100n;
  if (maximo === 0n) return "<p>Não há mais nada desta encomenda para devolver por aqui.</p>";
  const depois = comDevolucoes ? ' Depois de a devolver, marque-a na página <a href="/painel/devolucoes">Devoluções</a>.' : "";
  return `<form class="gestao cartao" data-accao="reembolsar" data-encomenda="${escapar(e.orderId)}" data-maximo="${maximoMinor}">
<p>Uma encomenda paga já não se altera. Pode devolver uma parte do dinheiro, até ${escapar(kz(maximo * 100n))}.</p>
<label>Valor a devolver, em Kz <input name="valor_kz" inputmode="numeric" pattern="[1-9][0-9]*" required></label>${motivos}
<p>A KAMBÁ não move o dinheiro: é a loja que o devolve ao cliente.${depois}</p>
<button type="submit" data-confirmar="Registar que vai devolver esta parte ao cliente?">Registar a devolução</button><div class="saida" role="status"></div></form>`;
}

export function paginaDaCorreccao(
  n: string,
  e: Encomenda,
  { correccoes, naoCorrige, maximoMinor }: CorreccoesDaEncomenda,
  escolhas: EscolhasDaCorreccao,
  comDevolucoes: boolean,
): string {
  const agora =
    naoCorrige === null
      ? formularioDaVersaoNova(e, escolhas)
      : naoCorrige === "ja_paga" || maximoMinor > 0n
        ? formularioDaDevolucao(e, maximoMinor, comDevolucoes)
        : `<p>${escapar(TEXTOS_DAS_RECUSAS_DA_GESTAO[naoCorrige] ?? "")}</p>`;
  const feitas = correccoes.length === 0 ? "" : `<h2>O que já se corrigiu</h2>${correccoes.map(cartaoDaCorreccao).join("\n")}`;
  return moldura(n, `Corrigir ${e.numeroPublico}`, `<p>Encomenda ${ligacaoDaEncomenda(e)}</p>${agora}${feitas}`, guiaoDaGestao(n));
}

/** Os motivos que o COM deixa sair. Os outros chegam como `outro`, e não se dizem. */
export const TEXTOS_DAS_PASSAGENS: Readonly<Record<string, string>> = {
  pedido_humano: "Pediu para falar com uma pessoa",
  falar_com_a_loja: "Pediu para falar com a loja",
  sem_escolha_no_aviso: "Não chegou a escolher entre o Assistente e a loja",
  reclamacao_grave: "Fez uma reclamação",
  orcamento_aceite: "Aceitou um orçamento",
  artigo_em_falta: "Faltou um artigo da encomenda",
  entrega_falhada: "A entrega falhou",
};

export function paginaDaFicha(n: string, e: Encomenda, f: FichaDoCliente): string {
  const { encomendas, totais, passagens } = f;
  const mais = (l: { readonly haMais: boolean; readonly linhas: readonly unknown[] }): string =>
    l.haMais ? `<p class="aviso">Mostram-se as ${l.linhas.length} mais novas.</p>` : "";
  const compras = encomendas.linhas.map(
    (o) =>
      `<li>${ligacaoDaEncomenda(o)}, ${escapar(dataEmLuanda(o.criadoAt))}, ${escapar(NOMES_DOS_ESTADOS[o.estado] ?? o.estado)}${valorPorVer(o.estado) ? "" : `, ${escapar(kz(o.totalMinor))}`}</li>`,
  );
  const conversas = passagens.linhas.map(
    (p) =>
      `<li>${escapar(quando(p.abertaAt))}. ${TEXTOS_DAS_PASSAGENS[p.motivo] ?? "A conversa passou para uma pessoa"}. ${p.retomadaAt === null ? "O Assistente ainda não a retomou." : `O Assistente retomou-a a ${escapar(quando(p.retomadaAt))}.`}</li>`,
  );
  return moldura(
    n,
    "Ficha do cliente",
    `<p>Cliente da encomenda ${ligacaoDaEncomenda(e)}. Esta consulta ficou registada.</p>
<div class="cartao"><p>Nome: ${f.nome === null ? "não deu" : escapar(f.nome)}</p><p>Encomendas: ${totais.encomendas}. Pagas: ${totais.pagas}.</p><p>Total pago: ${escapar(kz(totais.pagoMinor))}</p></div>
<h2>Encomendas</h2>${mais(encomendas)}<ul>${compras.join("")}</ul>
<h2>Conversas que passaram para uma pessoa</h2>${mais(passagens)}${conversas.length === 0 ? "<p>Nenhuma.</p>" : `<ul>${conversas.join("")}</ul>`}`,
  );
}

const encomendaDaLoja = async (com: Comercio, tenantId: string, a: Actor, id: string): Promise<Resposta<Encomenda>> =>
  eIdentificador(id) ? await com.obterEncomenda(tenantId, a, id.toLowerCase()) : { tipo: "erro", erro: "NOT_FOUND" };
const naoHa = (r: Resposta<unknown>): boolean => r.tipo === "erro" && (r.erro === "NOT_FOUND" || r.erro === "VALIDATION_ERROR");

export function rotasDaCorreccao(app: Hono, { opcoes, comercio, log, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  app.get("/painel/encomendas/:id/correccao", async (c) => {
    metricas.pedido("correccao");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("correccao", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const { s, renovar } = sessao;
    const { gestao } = opcoes;
    const [t, a] = [s.tenantId, actor(s)];
    const e = gestao === undefined ? ({ tipo: "erro", erro: "NOT_FOUND" } as const) : await encomendaDaLoja(comercio, t, a, c.req.param("id"));
    if (gestao === undefined || naoHa(e)) {
      falhou("correccao", "nao_encontrado");
      return html(paginaNaoEncontrada(n), 404, n, renovar);
    }
    const feitas = e.tipo === "ok" ? await gestao.correccoesDaEncomenda(t, a, e.valor.orderId) : e;
    const corrige = feitas.tipo === "ok" && feitas.valor.naoCorrige === null;
    const vazia = { tipo: "ok", valor: [] } as const;
    const [ofertas, zonas, pontos] = await Promise.all([
      corrige ? comercio.listarOfertas(t, a) : ({ tipo: "ok", valor: { itens: [] } } as const),
      corrige && opcoes.zonas !== undefined ? opcoes.zonas.listarZonas(t, a) : vazia,
      corrige && opcoes.pontos !== undefined ? opcoes.pontos.listarPontos(t, a) : vazia,
    ]);
    if (e.tipo !== "ok" || feitas.tipo !== "ok" || ofertas.tipo !== "ok" || zonas.tipo !== "ok" || pontos.tipo !== "ok") {
      falhou("correccao", "indisponivel");
      return html(paginaIndisponivel(n), 503, n, renovar);
    }
    const escolhas = { ofertas: ofertas.valor.itens, zonas: zonas.valor, pontos: pontos.valor };
    return html(paginaDaCorreccao(n, e.valor, feitas.valor, escolhas, opcoes.devolucoes !== undefined), 200, n, renovar);
  });

  // Um `POST`, e com o `Sec-Fetch-Site`, pela razão do contacto (`./rotas_encomendas.ts`): cada ficha
  // aberta é uma linha do `audit_log` em nome do dono, e um engano do navegador não a pode escrever.
  app.post("/painel/encomendas/:id/cliente", async (c) => {
    metricas.pedido("cliente");
    const n = nonce();
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      falhou("cliente", "sem_sessao");
      return html(paginaSemSessao(n), 401, n);
    }
    const { s, renovar } = sessao;
    const sitio = c.req.header("sec-fetch-site");
    if (sitio !== undefined && sitio !== "same-origin") {
      falhou("cliente", "invalido");
      return html(paginaNaoEncontrada(n), 403, n, renovar);
    }
    const { gestao } = opcoes;
    const e = gestao === undefined ? ({ tipo: "erro", erro: "NOT_FOUND" } as const) : await encomendaDaLoja(comercio, s.tenantId, actor(s), c.req.param("id"));
    const ficha = gestao !== undefined && e.tipo === "ok" ? await gestao.fichaDoCliente(s.tenantId, actor(s), e.valor.orderId) : e;
    if (e.tipo !== "ok" || ficha.tipo !== "ok") {
      const semEla = naoHa(e) || naoHa(ficha);
      falhou("cliente", semEla ? "nao_encontrado" : "indisponivel");
      return html(semEla ? paginaNaoEncontrada(n) : paginaIndisponivel(n), semEla ? 404 : 503, n, renovar);
    }
    log?.info({ outcome: "painel_ficha_do_cliente_mostrada" });
    return html(paginaDaFicha(n, e.valor, ficha.valor as FichaDoCliente), 200, n, renovar);
  });
}
