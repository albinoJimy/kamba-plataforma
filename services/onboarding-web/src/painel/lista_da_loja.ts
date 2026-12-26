/**
 * Uma página do painel com uma lista que o dono escreve, um cartão por linha (KAM-397).
 *
 *     GET    os cartões da loja, e um vazio no fim
 *     POST   grava um: sem `id` é novo, com `id` pede a versão lida
 *
 * As zonas de entrega, os pontos de levantamento e os de stock são destas. Cada uma traz a leitura do
 * corpo, os textos e o desenho, e regista as duas rotas pelo caminho escrito, que é o que os
 * leitores de rotas da borda e do isolamento lêem. As barreiras e a tradução das respostas do
 * COM estão aqui.
 */

import { randomBytes } from "node:crypto";

import type { Context } from "hono";

import type { Actor, Resposta } from "./comercio.ts";
import { FORMA_DA_CHAVE, type Deduplicacao, type Guardada } from "./idempotencia.ts";
import type { MotivoDeErro, RotaDoPainel } from "./metricas.ts";
import { cabecalhos, paginaNaoEncontrada, paginaSemSessao } from "./pagina.ts";

/** A sessão já verificada, como o `./rotas.ts` a entrega. */
interface SessaoAberta {
  readonly tenantId: string;
  readonly actor: Actor;
  readonly renovar: Record<string, string>;
  readonly revogada: () => Promise<boolean>;
}

/** O que o `./rotas.ts` dá a todas. */
export interface OpcoesDaLista {
  readonly idempotencia: Deduplicacao;
  readonly sessaoDe: (cookie: string | undefined) => Promise<SessaoAberta | null>;
  readonly pedido: (rota: RotaDoPainel) => void;
  readonly falhou: (rota: RotaDoPainel, motivo: MotivoDeErro) => void;
}

/** Os textos que toda a lista tem. A mais, os que o `ler` devolver. */
export interface TextosDaLista {
  readonly campos: string;
  readonly cheia: string;
  readonly nome_repetido: string;
}

const TEXTOS_COMUNS = {
  conflito: "Outra alteração chegou primeiro. Recarregue a página para ver o que está gravado.",
  indisponivel: "Não foi possível gravar. Tente outra vez daqui a pouco.",
} as const;

/** `L` é o que a leitura devolve: a lista, ou a lista com o que a página diz à volta dela. */
export interface ListaDaLoja<T extends { readonly id: string; readonly versao: number }, G extends { readonly id?: string | null }, E extends string, L = readonly T[]> {
  readonly rotas: { readonly ler: RotaDoPainel; readonly gravar: RotaDoPainel };
  readonly corpoMaximo: number;
  readonly textos: TextosDaLista & Readonly<Record<E, string>>;
  /** Ausente com a flag desligada, e as duas rotas dão 404. */
  readonly operacoes:
    | {
        listar(tenantId: string, a: Actor): Promise<Resposta<L>>;
        gravar(tenantId: string, a: Actor, g: G): Promise<Resposta<T>>;
      }
    | undefined;
  /** O corpo do `POST`, ou a chave do texto que diz o que está mal. */
  ler(corpo: unknown): G | "campos" | E;
  desenhar(nonce: string, lido: L): string;
}

/**
 * O guião da página. `corpo` são as linhas do objecto que se envia, com `e` os campos do
 * formulário. A chave é uma por conteúdo: repetir o mesmo toque depois de uma resposta
 * perdida não grava duas vezes.
 */
export function guiaoDaLista(formulario: string, caminho: string, corpo: readonly string[]): string {
  return [
    "document.querySelectorAll('form." + formulario + "').forEach(function (f) {",
    "  var saida = f.querySelector('.saida');",
    "  var botao = f.querySelector('button[type=submit]');",
    "  var ultimo = '', chave = '';",
    "  f.addEventListener('submit', async function (ev) {",
    "    ev.preventDefault();",
    "    var e = f.elements;",
    "    var corpo = JSON.stringify({",
    "      id: f.dataset.id || null, versao: Number(f.dataset.versao),",
    ...corpo.map((linha) => "      " + linha),
    "    });",
    "    if (corpo !== ultimo) { ultimo = corpo; chave = crypto.randomUUID(); }",
    "    botao.disabled = true;",
    "    saida.textContent = 'A gravar...';",
    "    try {",
    "      var r = await fetch('" + caminho + "', { method: 'POST', credentials: 'same-origin',",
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

/** Os dois tratadores da página: o do `GET` e o do `POST`. */
export function tratadoresDaLista<
  T extends { readonly id: string; readonly versao: number },
  G extends { readonly id?: string | null },
  E extends string,
  L = readonly T[],
>(o: OpcoesDaLista, l: ListaDaLoja<T, G, E, L>): Record<"pagina" | "gravar", (c: Context) => Promise<Response>> {
  const textos: Readonly<Record<string, string>> = { ...TEXTOS_COMUNS, ...l.textos };

  const daPagina = async (c: Context): Promise<Response> => {
    o.pedido(l.rotas.ler);
    const n = randomBytes(12).toString("hex");
    const sessao = await o.sessaoDe(c.req.header("cookie"));
    if (sessao === null) {
      o.falhou(l.rotas.ler, "sem_sessao");
      return pagina(paginaSemSessao(n), 401, n);
    }
    if (l.operacoes === undefined) {
      o.falhou(l.rotas.ler, "nao_encontrado");
      return pagina(paginaNaoEncontrada(n), 404, n, sessao.renovar);
    }
    const r = await l.operacoes.listar(sessao.tenantId, sessao.actor);
    if (r.tipo !== "ok") {
      o.falhou(l.rotas.ler, "indisponivel");
      return pagina(paginaNaoEncontrada(n), 503, n, sessao.renovar);
    }
    return pagina(l.desenhar(n, r.valor), 200, n, sessao.renovar);
  };

  // As mesmas barreiras do `PATCH /painel/produtos/:id`, pelas razões de lá: só JSON,
  // `Idempotency-Key`, corpo com tecto e a segunda leitura da revogação.
  const gravar = async (c: Context): Promise<Response> => {
    o.pedido(l.rotas.gravar);
    const responder = (estado: number, corpo: unknown, extra: Record<string, string> = {}): Response => {
      if (estado !== 200) o.falhou(l.rotas.gravar, MOTIVO_POR_ESTADO[estado] ?? "invalido");
      return new Response(JSON.stringify(corpo), {
        status: estado,
        headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...extra },
      });
    };
    const recusa = (erro: string) => ({ erro, texto: textos[erro] });
    const sessao = await o.sessaoDe(c.req.header("cookie"));
    if (sessao === null) return responder(401, { erro: "sessao" });
    const { tenantId, actor, renovar } = sessao;
    const { operacoes } = l;
    if (operacoes === undefined) return responder(404, { erro: "nao_encontrado" }, renovar);
    if (!(c.req.header("content-type") ?? "").toLowerCase().startsWith("application/json")) {
      return responder(415, { erro: "tipo_de_conteudo" }, renovar);
    }
    const chave = c.req.header("idempotency-key") ?? "";
    if (!FORMA_DA_CHAVE.test(chave)) return responder(400, { erro: "idempotency_key" }, renovar);
    const texto = await c.req.text();
    let corpo: unknown = null;
    try {
      if (Buffer.byteLength(texto, "utf8") <= l.corpoMaximo) corpo = JSON.parse(texto);
    } catch {
      // Fica `null`, e recusa-se já a seguir.
    }
    const lido = l.ler(corpo);
    if (typeof lido === "string") return responder(400, recusa(lido), renovar);

    const pedido = JSON.stringify(lido, (_, v: unknown) => (typeof v === "bigint" ? v.toString() : v));
    const desfecho = await o.idempotencia.uma(tenantId, chave, `${l.rotas.ler}\u0000${pedido}`, async (): Promise<Guardada> => {
      if (await sessao.revogada()) return { estado: 401, corpo: { erro: "sessao" }, guardar: false };
      const r = await operacoes.gravar(tenantId, actor, lido);
      if (r.tipo === "ok") return { estado: 200, corpo: { id: r.valor.id, versao: r.valor.versao } };
      // **Só um sucesso se guarda**: a lista cheia deixa de o estar quando o dono desliga
      // uma linha, e o mesmo pedido tem de poder entrar.
      const recusada = (estado: number, erro: string): Guardada => ({ estado, corpo: recusa(erro), guardar: false });
      // O COM devolve a linha que está no caminho: a mesma noutra versão, ou outra com o nome.
      if (r.tipo === "conflito") return recusada(409, r.valor.id === lido.id ? "conflito" : "nome_repetido");
      if (r.erro === "LIMIT_EXCEEDED") return recusada(429, "cheia");
      if (r.erro === "VALIDATION_ERROR") return recusada(400, "campos");
      if (r.erro === "NOT_FOUND") return recusada(404, "conflito");
      return recusada(503, "indisponivel");
    });
    if (desfecho.tipo === "reutilizada") return responder(422, { erro: "idempotency_key_reutilizada" }, renovar);
    const extra = desfecho.tipo === "repetida" ? { ...renovar, "idempotent-replayed": "true" } : renovar;
    return responder(desfecho.resposta.estado, desfecho.resposta.corpo, extra);
  };

  return { pagina: daPagina, gravar };
}
