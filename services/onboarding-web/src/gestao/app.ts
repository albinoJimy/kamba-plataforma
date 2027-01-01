/**
 * As rotas da página dos gestores (KAM-651). Só lê: os `POST` que há são os da chave, em `./rotas_da_entrada.ts` (KAM-652).
 *
 * **Falha fechada, três vezes.** Sem quem prove a identidade (`./entrada.ts`) recusa tudo; sem a linha na auditoria não há leitura
 * (`./leituras.ts`); e se uma das listas falhar não se mostra nenhuma, porque uma página com parte dos casos lê-se como se
 * fossem todos.
 *
 * Serve-a o processo `../gestao.ts`. Nunca se monta no `app.ts`, que é público.
 */

import { randomBytes } from "node:crypto";

import { type Context, Hono } from "hono";

import { SERVICE } from "../meta.ts";
import { codigoDoErro } from "./chaves.ts";
import { type Entrada, segredoDoCookie } from "./entrada.ts";
import type { Gestor, Ler } from "./leituras.ts";
import { cabecalhos, paginaDaLista, paginaDoCaso, paginaSimples } from "./pagina.ts";
import { rotasDaEntrada } from "./rotas_da_entrada.ts";
import { LISTAS_DO_PERFIL, type Lista, casosDaLista } from "./textos.ts";

/** Quem é a pessoa deste pedido, ou `null`. Só vê os cabeçalhos. Lê-se em cada pedido: uma chave retirada vale logo. */
export type QuemE = (cabecalhos: Headers) => Promise<Gestor | null>;

export interface OpcoesDaGestao {
  readonly ler: Ler;
  /** Sem ela a página recusa tudo. */
  readonly quemE?: QuemE | undefined;
  /** A chave de cada pessoa. Traz o `quemE`, e as rotas de entrar, sair e preparar uma chave. */
  readonly entrada?: Entrada | undefined;
  /** Uma leitura que falhou. Leva só o nome do erro: a mensagem podia trazer dados. */
  readonly falhou?: (nomeDoErro: string) => void;
  readonly agora?: () => Date;
}

const listasDe = (perfil: string): readonly Lista[] =>
  Object.hasOwn(LISTAS_DO_PERFIL, perfil) ? LISTAS_DO_PERFIL[perfil as keyof typeof LISTAS_DO_PERFIL] : [];

type Resposta = readonly [estado: 200 | 403 | 404 | 503, pagina: string];
const naoHa = (nonce: string): Resposta =>
  [404, paginaSimples(nonce, "Este caso já não está à espera", "Alguém pode ter-lhe respondido, ou o endereço está incompleto. Volte à lista.")];

/** Pergunta quem é, e só depois lê. Qualquer falha acaba numa página sem caso nenhum. */
async function servir(
  opcoes: OpcoesDaGestao, c: Context, fazer: (nonce: string, gestor: Gestor, listas: readonly Lista[]) => Promise<Resposta>,
): Promise<Response> {
  const nonce = randomBytes(16).toString("hex");
  let resposta: Resposta;
  try {
    const gestor = (await opcoes.quemE?.(new Headers(c.req.header()))) ?? null;
    const listas = gestor === null ? [] : listasDe(gestor.perfil);
    resposta = gestor === null || listas.length === 0
      ? [403, paginaSimples(nonce, "Não pode entrar", "Esta página é só para quem trabalha na KAMBÁ e tem uma chave inscrita. Se já entrou, a sessão acabou.",
          opcoes.entrada === undefined ? undefined : ["/entrar", "Entrar com a chave"])]
      : await fazer(nonce, gestor, listas);
  } catch (erro) {
    opcoes.falhou?.(codigoDoErro(erro));
    resposta = [503, paginaSimples(nonce, "Agora não dá para ver os casos",
      "Não conseguimos ler tudo, e por isso não mostramos nada. Tente daqui a um minuto. Se for urgente, use a consola do servidor.")];
  }
  return c.html(resposta[1], resposta[0], cabecalhos(nonce));
}

export function criarGestao(pedidas: OpcoesDaGestao): Hono {
  const app = new Hono();
  const entrada = pedidas.entrada;
  const opcoes = entrada === undefined ? pedidas
    : { ...pedidas, quemE: (cabecalhos: Headers) => entrada.quemE(segredoDoCookie(cabecalhos.get("cookie"))) };
  app.get("/healthz", (c) => c.json({ status: "ok", service: SERVICE }));
  if (entrada !== undefined) rotasDaEntrada(app, entrada, opcoes.falhou);

  app.get("/", (c) =>
    servir(opcoes, c, async (nonce, gestor, listas) => {
      const grupos: [Lista, ReturnType<typeof casosDaLista>][] = [];
      // Uma a uma: cada abertura tranca a cadeia de auditoria da plataforma até confirmar.
      for (const lista of listas) grupos.push([lista, casosDaLista(lista, await opcoes.ler(lista, gestor))]);
      return [200, paginaDaLista(nonce, gestor.pessoa, grupos, opcoes.agora?.() ?? new Date())];
    }));

  app.get("/caso/:lista/:id", (c) =>
    servir(opcoes, c, async (nonce, gestor, listas) => {
      const lista = listas.find((l) => l === c.req.param("lista"));
      if (lista === undefined) return naoHa(nonce);
      const caso = casosDaLista(lista, await opcoes.ler(lista, gestor)).find((x) => x.id === c.req.param("id"));
      return caso === undefined ? naoHa(nonce) : [200, paginaDoCaso(nonce, gestor.pessoa, caso)];
    }));

  app.notFound((c) => servir(opcoes, c, async (nonce) => naoHa(nonce)));
  return app;
}
