/**
 * A página «Zonas de entrega» do painel (KAM-396).
 *
 *     GET   /painel/zonas   as zonas da loja, uma por formulário, e uma vazia no fim
 *     POST  /painel/zonas   grava uma: sem `id` é nova, com `id` pede a versão lida
 *
 * Quem valida, conta as dez activas e guarda é o COM (`entregas/zonas.ts` de lá). Daqui
 * passam o que o dono escreveu e o preço máximo do painel. Uma zona não se apaga,
 * desliga-se: há encomendas que a apontam.
 *
 * Sem a `COM_ZONAS_DE_ENTREGA`, as duas rotas respondem 404 e o menu não mostra a página.
 */

import { randomBytes } from "node:crypto";

import type { Hono } from "hono";

import type { Actor, Resposta } from "./comercio.ts";
import { FORMA_DA_CHAVE, type Deduplicacao, type Guardada } from "./idempotencia.ts";
import type { MotivoDeErro, RotaDoPainel } from "./metricas.ts";
import { cabecalhos, escapar, kz, moldura, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";
import { CENTIMOS_POR_KZ } from "./validacao.ts";

/** Uma zona, como o COM a devolve ao dono. */
export interface Zona {
  readonly id: string;
  readonly nome: string;
  readonly provincia: string;
  readonly municipio: string;
  readonly bairros: readonly string[];
  readonly precoMinor: bigint;
  readonly currency: string;
  readonly activa: boolean;
  readonly versao: number;
}

/** O que o dono grava. Sem `id`, é uma zona nova e a `versao` é 0. */
export type GravacaoDeZona = Omit<Zona, "id" | "currency"> & { readonly id: string | null };

/** O que a página pede ao COM. O tenant é o da sessão, como no `Comercio`. */
export interface ZonasDoPainel {
  listarZonas(tenantId: string, a: Actor): Promise<Resposta<readonly Zona[]>>;
  gravarZona(tenantId: string, a: Actor, zona: GravacaoDeZona): Promise<Resposta<Zona>>;
}

/** Os limites do COM (`LIMITES_DA_ZONA`), que o ensaio confronta. O corpo com todos no máximo cabe no tecto. */
export const LIMITES = { nome: 24, lugar: 40, bairros: 50, activas: 10 } as const;
export const CORPO_MAXIMO_DA_ZONA = 8 * 1024;

const TEXTOS_DOS_ERROS: Readonly<Record<string, string>> = {
  campos: `Confirme os campos. O nome da zona e o de cada bairro têm até ${LIMITES.nome} letras, sem telefones nem ligações, e o preço escreve-se em Kz inteiros.`,
  preco: "O preço passa do máximo que o painel aceita. Confirme os zeros.",
  dez_activas: `A loja já tem ${LIMITES.activas} zonas activas. Desligue uma para ligar outra.`,
  nome_repetido: "Já tem uma zona activa com este nome. Mude essa, ou escolha outro nome.",
  conflito: "Outra alteração chegou primeiro. Recarregue a página para ver o que está gravado.",
  indisponivel: "Não foi possível gravar. Tente outra vez daqui a pouco.",
};

/**
 * O guião da página. **Literal**, pela razão do `GUIAO_DOS_PRODUTOS`. A chave é uma por
 * conteúdo: repetir o mesmo toque depois de uma resposta perdida não grava duas vezes.
 */
export const GUIAO_DAS_ZONAS = [
  "document.querySelectorAll('form.zona').forEach(function (f) {",
  "  var saida = f.querySelector('.saida');",
  "  var botao = f.querySelector('button');",
  "  var ultimo = '', chave = '';",
  "  f.addEventListener('submit', async function (ev) {",
  "    ev.preventDefault();",
  "    var e = f.elements;",
  "    var corpo = JSON.stringify({",
  "      id: f.dataset.id || null, versao: Number(f.dataset.versao), nome: e.nome.value,",
  "      provincia: e.provincia.value, municipio: e.municipio.value,",
  "      bairros: e.bairros.value.split(/[,;\\n]/).map(function (b) { return b.trim(); }).filter(Boolean),",
  "      preco_kz: e.preco_kz.value.trim(), activa: e.activa.checked });",
  "    if (corpo !== ultimo) { ultimo = corpo; chave = crypto.randomUUID(); }",
  "    botao.disabled = true;",
  "    saida.textContent = 'A gravar...';",
  "    try {",
  "      var r = await fetch('/painel/zonas', { method: 'POST', credentials: 'same-origin',",
  "        headers: { 'content-type': 'application/json', 'idempotency-key': chave }, body: corpo });",
  "      if (r.ok) { window.location.reload(); return; }",
  "      if (r.status === 401) { saida.textContent = 'A sessão terminou. Entre outra vez.'; return; }",
  "      var j = await r.json().catch(function () { return {}; });",
  "      saida.textContent = j.texto || 'Não foi possível gravar.';",
  "    } catch (x) {",
  "      saida.textContent = 'Sem ligação. Tente outra vez.';",
  "    } finally { botao.disabled = false; }",
  "  });",
  "});",
].join("\n");

function formulario(z: Zona | null): string {
  const texto = (nome: string, rotulo: string, valor: string, maximo: number): string =>
    `<label>${rotulo} <input name="${nome}" required maxlength="${maximo}" value="${escapar(valor)}"></label>`;
  const preco = z === null ? "" : (z.precoMinor / CENTIMOS_POR_KZ).toString();
  const resumo =
    z === null
      ? "Nova zona"
      : `${escapar(z.nome)}: ${z.precoMinor === 0n ? "entrega grátis" : escapar(kz(z.precoMinor))}${z.activa ? "" : " (desligada)"}`;
  return `<details class="cartao"${z === null ? " open" : ""}><summary>${resumo}</summary>
<form class="zona" data-id="${escapar(z?.id ?? "")}" data-versao="${z?.versao ?? 0}">
${texto("nome", "Nome da zona", z?.nome ?? "", LIMITES.nome)}
${texto("provincia", "Província", z?.provincia ?? "Luanda", LIMITES.lugar)}
${texto("municipio", "Município", z?.municipio ?? "", LIMITES.lugar)}
<label>Bairros, um por linha (vazio: o município inteiro) <textarea name="bairros" rows="4">${escapar((z?.bairros ?? []).join("\n"))}</textarea></label>
<label>Preço da entrega em Kz <input name="preco_kz" required inputmode="numeric" pattern="[0-9]*" value="${preco}"></label>
<label><input type="checkbox" name="activa"${z === null || z.activa ? " checked" : ""}> Entregar nesta zona</label>
<button type="submit">Gravar</button> <span class="saida" role="status"></span></form></details>`;
}

/** A página: uma zona por cartão, e a nova no fim. */
export function paginaDasZonas(nonce: string, zonas: readonly Zona[]): string {
  const activas = zonas.filter((z) => z.activa).length;
  const semZonas =
    activas === 0
      ? '<p class="aviso">Ainda não tem zonas activas. Enquanto for assim, a loja não aceita encomendas para entregar.</p>'
      : `<p>${activas} de ${LIMITES.activas} zonas activas.</p>`;
  return moldura(
    nonce,
    "Zonas de entrega",
    `<p>Diga onde a loja entrega e quanto custa. O preço da zona soma-se ao total da encomenda. Um preço novo vale para as encomendas que ainda não foram confirmadas.</p>
${semZonas}${zonas.map(formulario).join("\n")}${formulario(null)}`,
    `<script nonce="${escapar(nonce)}">${GUIAO_DAS_ZONAS}</script>`,
  );
}

/** O corpo do `POST`, ou a chave do erro. Os limites de cada nome são do COM. */
export function lerZona(corpo: unknown, maximoKz: bigint): GravacaoDeZona | "campos" | "preco" {
  if (typeof corpo !== "object" || corpo === null || Array.isArray(corpo)) return "campos";
  const { id, versao, nome, provincia, municipio, bairros, preco_kz: preco, activa } = corpo as Record<string, unknown>;
  if (id !== null && typeof id !== "string") return "campos";
  if (typeof versao !== "number" || !Number.isInteger(versao) || versao < 0) return "campos";
  if (typeof nome !== "string" || typeof provincia !== "string" || typeof municipio !== "string") return "campos";
  if (!Array.isArray(bairros) || !bairros.every((b) => typeof b === "string")) return "campos";
  if (typeof activa !== "boolean" || typeof preco !== "string" || !/^[0-9]{1,15}$/.test(preco)) return "campos";
  if (BigInt(preco) > maximoKz) return "preco";
  return { id, versao, nome, provincia, municipio, bairros, precoMinor: BigInt(preco) * CENTIMOS_POR_KZ, activa };
}

/** A sessão já verificada, como o `./rotas.ts` a entrega. */
interface SessaoAberta {
  readonly tenantId: string;
  readonly actor: Actor;
  readonly renovar: Record<string, string>;
  readonly revogada: () => Promise<boolean>;
}

export interface OpcoesDasZonas {
  /** Ausente com a `COM_ZONAS_DE_ENTREGA` desligada, e as duas rotas dão 404. */
  readonly zonas: ZonasDoPainel | undefined;
  readonly maximoKz: bigint;
  readonly idempotencia: Deduplicacao;
  readonly sessaoDe: (cookie: string | undefined) => Promise<SessaoAberta | null>;
  readonly pedido: (rota: RotaDoPainel) => void;
  readonly falhou: (rota: RotaDoPainel, motivo: MotivoDeErro) => void;
}

function pagina(corpo: string, estado: number, n: string, extra: Record<string, string> = {}): Response {
  return new Response(corpo, {
    status: estado,
    headers: { "content-type": "text/html; charset=utf-8", ...cabecalhos(n), ...extra },
  });
}

const MOTIVO_POR_ESTADO: Readonly<Record<number, MotivoDeErro>> = {
  401: "sem_sessao",
  404: "nao_encontrado",
  409: "conflito",
  429: "limite",
  503: "indisponivel",
};

/** Monta as duas rotas na aplicação do painel. */
export function rotasDasZonas(app: Hono, o: OpcoesDasZonas): void {
  app.get("/painel/zonas", async (c) => {
    o.pedido("zonas");
    const n = randomBytes(12).toString("hex");
    const sessao = await o.sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      o.falhou("zonas", "sem_sessao");
      return pagina(paginaSemSessao(n), 401, n);
    }
    if (o.zonas === undefined) {
      o.falhou("zonas", "nao_encontrado");
      return pagina(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    const r = await o.zonas.listarZonas(sessao.tenantId, sessao.actor);
    if (r.tipo !== "ok") {
      o.falhou("zonas", "indisponivel");
      return pagina(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    return pagina(paginaDasZonas(n, r.valor), 200, n, sessao.renovar);
  });

  // As mesmas barreiras do `PATCH /painel/produtos/:id`, pelas razões de lá: só JSON,
  // `Idempotency-Key`, corpo com tecto e a segunda leitura da revogação.
  app.post("/painel/zonas", async (c) => {
    o.pedido("zona_gravar");
    const responder = (estado: number, corpo: unknown, extra: Record<string, string> = {}): Response => {
      if (estado !== 200) o.falhou("zona_gravar", MOTIVO_POR_ESTADO[estado] ?? "invalido");
      return new Response(JSON.stringify(corpo), {
        status: estado,
        headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...extra },
      });
    };
    const recusa = (erro: string) => ({ erro, texto: TEXTOS_DOS_ERROS[erro] });
    const sessao = await o.sessaoDe(c.req.header("cookie"));
    if (sessao === null) return responder(401, { erro: "sessao" });
    const { tenantId, actor, renovar } = sessao;
    const { zonas } = o;
    if (zonas === undefined) return responder(404, { erro: "nao_encontrado" }, renovar);
    if (!(c.req.header("content-type") ?? "").toLowerCase().startsWith("application/json")) {
      return responder(415, { erro: "tipo_de_conteudo" }, renovar);
    }
    const chave = c.req.header("idempotency-key") ?? "";
    if (!FORMA_DA_CHAVE.test(chave)) return responder(400, { erro: "idempotency_key" }, renovar);
    const texto = await c.req.text();
    let corpo: unknown = null;
    try {
      if (Buffer.byteLength(texto, "utf8") <= CORPO_MAXIMO_DA_ZONA) corpo = JSON.parse(texto);
    } catch {
      // Fica `null`, e recusa-se já a seguir.
    }
    const zona = lerZona(corpo, o.maximoKz);
    if (typeof zona === "string") return responder(400, recusa(zona), renovar);

    const pedido = JSON.stringify({ ...zona, precoMinor: zona.precoMinor.toString() });
    const desfecho = await o.idempotencia.uma(tenantId, chave, `zona\u0000${pedido}`, async (): Promise<Guardada> => {
      if (await sessao.revogada()) return { estado: 401, corpo: { erro: "sessao" }, guardar: false };
      const r = await zonas.gravarZona(tenantId, actor, zona);
      if (r.tipo === "ok") return { estado: 200, corpo: { id: r.valor.id, versao: r.valor.versao } };
      // **Só um sucesso se guarda**: a loja cheia deixa de o estar quando o dono desliga
      // outra zona, e o mesmo pedido tem de poder entrar.
      const recusada = (estado: number, erro: string): Guardada => ({ estado, corpo: recusa(erro), guardar: false });
      // O COM devolve a zona que está no caminho: a mesma noutra versão, ou outra com o nome.
      if (r.tipo === "conflito") return recusada(409, r.valor.id === zona.id ? "conflito" : "nome_repetido");
      if (r.erro === "LIMIT_EXCEEDED") return recusada(429, "dez_activas");
      if (r.erro === "VALIDATION_ERROR") return recusada(400, "campos");
      if (r.erro === "NOT_FOUND") return recusada(404, "conflito");
      return recusada(503, "indisponivel");
    });
    if (desfecho.tipo === "reutilizada") return responder(422, { erro: "idempotency_key_reutilizada" }, renovar);
    const extra = desfecho.tipo === "repetida" ? { ...renovar, "idempotent-replayed": "true" } : renovar;
    return responder(desfecho.resposta.estado, desfecho.resposta.corpo, extra);
  });
}
