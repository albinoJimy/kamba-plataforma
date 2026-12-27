/**
 * A loja aceita ou recusa uma encomenda no painel, antes de o cliente a pagar (KAM-432).
 *
 *     POST  /painel/encomendas/:id/aprovacao   a resposta, em JSON
 *
 * As que esperam mostram-se no topo das encomendas e na página «Hoje», e responde-se na página de cada
 * uma. É o caminho de quem só tem o painel, ou não tem a janela do WhatsApp aberta. Quem decide,
 * reserva e cancela é o COM (`aprovacao/` de lá), e o que chegar primeiro, daqui ou do WhatsApp, é o que
 * vale.
 *
 * Vale também com a `COM_APROVACAO_DO_DONO` desligada: as que já esperavam ainda se respondem.
 */

import type { Hono } from "hono";

import type { Actor, Encomenda, Resposta } from "./comercio.ts";
import { lerAte } from "./importacao.ts";
import type { MotivoDeErro } from "./metricas.ts";
import { dataEmLuanda, escapar, horaEmLuanda } from "./pagina.ts";
import { actor, type ContextoDoPainel } from "./rotas_comum.ts";

const CORPO_MAXIMO_DA_RESPOSTA = 1024;

/** Uma encomenda à espera da loja, como o COM a devolve ao dono. O valor não vem: ver o `valorPorVer`. */
export interface EncomendaPorAceitar {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly linhas: readonly { readonly nome: string; readonly qty: number }[];
  /** Até quando se responde, em ISO UTC. */
  readonly ate: string;
}

export interface RespostaDaLoja {
  readonly desfecho: string;
  /** `false` quando já estava decidida: no WhatsApp, ou noutro separador. */
  readonly mudou: boolean;
}

export interface AprovacoesDoPainel {
  /** Da que acaba primeiro para a última. */
  porAceitar(tenantId: string, a: Actor): Promise<Resposta<readonly EncomendaPorAceitar[]>>;
  /** `recusa` a `null` é aceitar. */
  responderEncomenda(tenantId: string, a: Actor, orderId: string, recusa: string | null): Promise<Resposta<RespostaDaLoja>>;
}

/** As razões de recusar. As chaves são as do COM, que o ensaio confronta. *Proposta*. */
export const RAZOES_DA_RECUSA: Readonly<Record<string, string>> = {
  sem_stock: "Já não há stock",
  loja_fechada: "A loja está fechada",
  entrega: "Não dá para entregar",
  outro: "Outra razão",
};

/** Como a encomenda ficou, quando não foi o que o dono pediu. As chaves são os desfechos do COM. *Proposta*. */
export const TEXTOS_DO_DESFECHO: Readonly<Record<string, string>> = {
  aceite: "Esta encomenda já tinha sido aceite. Nada mudou.",
  sem_stock: "Já não há stock que chegue para esta encomenda, e ela foi cancelada. O cliente fica a saber.",
  recusada: "Esta encomenda já tinha sido recusada. Nada mudou.",
  expirada: "O prazo para responder já passou, e a encomenda foi cancelada. O cliente foi avisado.",
  cancelada: "Esta encomenda já tinha sido cancelada. Nada mudou.",
};
const MUDOU = "A encomenda mudou entretanto. Recarregue a página.";
const INDISPONIVEL = "Não foi possível gravar. A encomenda continua à espera. Tente outra vez daqui a pouco.";

const instante = (iso: string): string => `${dataEmLuanda(iso)} às ${horaEmLuanda(iso)}`;

/** O que espera pela loja, no topo das encomendas e do «Hoje». Vazia sem nada; `null` é «não se leu». */
export function parteDasPorAceitar(lidas: readonly EncomendaPorAceitar[] | null): string {
  if (lidas === null) {
    return '<p class="aviso">Não foi possível ver se há encomendas por aceitar. Recarregue a página.</p>';
  }
  if (lidas.length === 0) return "";
  const linhas = lidas.map(
    (e) =>
      `<li><a href="/painel/encomendas/${encodeURIComponent(e.orderId)}">${escapar(e.numeroPublico)}</a>: ${e.linhas
        .map((l) => `${l.qty} × ${escapar(l.nome)}`)
        .join(", ")}. Responda até ${escapar(instante(e.ate))}.</li>`,
  );
  return `<div class="cartao" data-por-aceitar><p class="aviso">Encomendas por aceitar. O cliente só recebe como pagar depois de a loja aceitar:</p><ul>${linhas.join("\n")}</ul></div>`;
}

/** Lê e desenha. Uma falha não tira o resto da página ao dono: di-lo, e serve-a. */
export async function lerPorAceitar({ opcoes, log }: Pick<ContextoDoPainel, "opcoes" | "log">, tenantId: string, a: Actor): Promise<string> {
  if (opcoes.aprovacoes === undefined) return "";
  const lidas = await opcoes.aprovacoes.porAceitar(tenantId, a).catch((erro: unknown) => {
    log?.excepcao(erro, "encomendas_por_aceitar");
    return null;
  });
  return parteDasPorAceitar(lidas?.tipo === "ok" ? lidas.valor : null);
}

/** O guião dos dois botões. **Literal**, pela razão do `GUIAO_DOS_PRODUTOS`. */
export const GUIAO_DA_APROVACAO = [
  "document.querySelectorAll('form.aprovacao').forEach(function (f) {",
  "  var saida = f.querySelector('.saida'), botoes = f.querySelectorAll('button');",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var b = ev.submitter;",
  "    if (!b || !window.confirm(b.dataset.confirmar)) return;",
  "    var corpo = { aceite: b.value === 'sim' };",
  "    if (!corpo.aceite) corpo.motivo = f.querySelector('select').value;",
  "    botoes.forEach(function (x) { x.disabled = true; });",
  "    saida.textContent = 'A gravar...';",
  "    try {",
  "      var r = await fetch(f.action, { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json' }, body: JSON.stringify(corpo) });",
  "      var j = await r.json().catch(function () { return {}; });",
  "      if (r.ok) { window.location.assign(f.dataset.volta); return; }",
  "      saida.textContent = r.status === 401 ? 'A sessão terminou. Entre outra vez.' : (j.texto || 'Não foi possível gravar.');",
  "    } catch (x) { saida.textContent = 'Sem ligação. Tente outra vez.'; }",
  "    botoes.forEach(function (x) { x.disabled = false; });",
  "  });",
  "});",
].join("\n");

/** Os dois botões, na página da encomenda. Vazio quando ela não espera pela loja. */
export function parteDaAprovacao(nonce: string, e: Encomenda): string {
  if (e.aprovacaoAte === undefined) return "";
  const volta = `/painel/encomendas/${encodeURIComponent(e.orderId)}`;
  const razoes = Object.entries(RAZOES_DA_RECUSA)
    .filter(([chave]) => chave !== "entrega" || e.entrega !== undefined)
    .map(([chave, nome]) => `<option value="${chave}"${chave === "outro" ? " selected" : ""}>${escapar(nome)}</option>`);
  return `<form class="cartao aprovacao" method="post" action="${escapar(volta)}/aprovacao" data-volta="${escapar(volta)}">
<p class="aviso">Esta encomenda espera que a loja a aceite, até ${escapar(instante(e.aprovacaoAte))}. Sem resposta até lá, cancela-se.</p>
<p>Se aceitar, os artigos ficam guardados para o cliente e ele recebe como pagar. Se recusar, a encomenda cancela-se e ele lê a razão que escolher.</p>
<button type="submit" value="sim" data-confirmar="Aceitar a encomenda? O cliente recebe logo como a pagar.">Aceitar</button>
<label>Razão, se recusar <select name="motivo">${razoes.join("")}</select></label>
<button type="submit" value="nao" data-confirmar="Recusar a encomenda? Não se volta atrás.">Recusar</button><div class="saida" role="status"></div></form>
<script nonce="${escapar(nonce)}">${GUIAO_DA_APROVACAO}</script>`;
}

const MOTIVO_POR_ESTADO: Readonly<Record<number, MotivoDeErro>> = {
  401: "sem_sessao",
  404: "nao_encontrado",
  409: "conflito",
  503: "indisponivel",
};

/** O que o dono pediu ficou feito? Repetir a mesma resposta também vale: a encomenda está como ele quis. */
function resposta(r: Resposta<RespostaDaLoja>, recusa: string | null): readonly [number, unknown] {
  if (r.tipo === "ok") {
    const pedido = recusa === null ? "aceite" : "recusada";
    if (r.valor.desfecho === pedido) return [200, {}];
    return [409, { erro: "recusado", texto: TEXTOS_DO_DESFECHO[r.valor.desfecho] ?? MUDOU }];
  }
  const mudou = r.tipo === "conflito" || r.erro === "NOT_FOUND" || r.erro === "VALIDATION_ERROR";
  return mudou ? [409, { erro: "conflito", texto: MUDOU }] : [503, { erro: "indisponivel", texto: INDISPONIVEL }];
}

/**
 * Só JSON, corpo com tecto e a segunda leitura da revogação, como as outras gravações do painel.
 * Sem `Idempotency-Key`: a encomenda só se decide uma vez, e a repetição ouve como ela ficou.
 */
export function rotaDaAprovacao(app: Hono, { opcoes, metricas, falhou, sessaoDe }: ContextoDoPainel): void {
  app.post("/painel/encomendas/:id/aprovacao", async (c) => {
    metricas.pedido("aprovacao_responder");
    const responder = (estado: number, corpo: unknown, extra: Record<string, string> = {}): Response => {
      if (estado !== 200) falhou("aprovacao_responder", MOTIVO_POR_ESTADO[estado] ?? "invalido");
      return new Response(JSON.stringify(corpo), {
        status: estado,
        headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...extra },
      });
    };
    const sessao = await sessaoDe(c.req.header("cookie"));
    if (sessao === null) return responder(401, { erro: "sessao" });
    const { s, renovar } = sessao;
    if (opcoes.aprovacoes === undefined) return responder(404, { erro: "nao_encontrado" }, renovar);
    if (!(c.req.header("content-type") ?? "").toLowerCase().startsWith("application/json")) {
      return responder(415, { erro: "tipo_de_conteudo" }, renovar);
    }
    const bytes = await lerAte(c.req.raw, CORPO_MAXIMO_DA_RESPOSTA);
    let corpo: { aceite?: unknown; motivo?: unknown } | null = null;
    try {
      if (bytes !== null) corpo = JSON.parse(Buffer.from(bytes).toString("utf8"));
    } catch {
      // Fica `null`, e recusa-se já a seguir.
    }
    const { aceite, motivo } = corpo ?? {};
    const comRazao = typeof motivo === "string" && Object.hasOwn(RAZOES_DA_RECUSA, motivo);
    if (typeof aceite !== "boolean" || (!aceite && !comRazao)) return responder(400, { erro: "campos", texto: MUDOU }, renovar);
    if (await opcoes.revogacoes.revogada(s)) return responder(401, { erro: "sessao" });
    const recusa = aceite ? null : String(motivo);
    const r = await opcoes.aprovacoes.responderEncomenda(s.tenantId, actor(s), c.req.param("id"), recusa);
    const [estado, dito] = resposta(r, recusa);
    return responder(estado, dito, renovar);
  });
}
