/** Quem é a pessoa de um pedido, e o que se faz quando não se sabe ou quando algo falha. Vale em todas as rotas (KAM-651). */

import { randomBytes } from "node:crypto";

import type { Context } from "hono";

import { codigoDoErro } from "./chaves.ts";
import type { AbrirDocumento } from "./documentos.ts";
import type { Entrada } from "./entrada.ts";
import type { Gestor, Ler } from "./leituras.ts";
import { type Guiao, cabecalhos, paginaSimples } from "./pagina.ts";
import type { Porteiro } from "./porteiro.ts";
import { LISTAS_DO_PERFIL, type Lista } from "./textos.ts";

/** Quem é a pessoa deste pedido, ou `null`. Só vê os cabeçalhos. Lê-se em cada pedido: uma chave retirada vale logo. */
export type QuemE = (cabecalhos: Headers) => Promise<Gestor | null>;

export interface OpcoesDaGestao {
  readonly ler: Ler;
  /** Sem ela a página recusa tudo. */
  readonly quemE?: QuemE | undefined;
  /** A chave de cada pessoa. Traz o `quemE`, e as rotas de entrar, sair e preparar uma chave. */
  readonly entrada?: Entrada | undefined;
  /** Quem confere a assinatura e decide (KAM-654). Sem ele, ou sem `entrada`, a página só mostra. */
  readonly porteiro?: Porteiro | undefined;
  /** Por onde se abrem os documentos dos registos (KAM-656). Sem isto, ou sem o porteiro, abrem-se na consola. */
  readonly documentos?: AbrirDocumento | undefined;
  /** Uma leitura que falhou. Leva só o nome do erro: a mensagem podia trazer dados. */
  readonly falhou?: (nomeDoErro: string) => void;
  readonly agora?: () => Date;
}

export const listasDe = (perfil: string): readonly Lista[] =>
  Object.hasOwn(LISTAS_DO_PERFIL, perfil) ? LISTAS_DO_PERFIL[perfil as keyof typeof LISTAS_DO_PERFIL] : [];

export type Resposta = readonly [estado: 200 | 403 | 404 | 503, pagina: string, guiao?: Guiao];
export const naoHa = (nonce: string): Resposta =>
  [404, paginaSimples(nonce, "Este caso já não está à espera", "Alguém pode ter-lhe respondido, ou o endereço está incompleto. Volte à lista.")];

/** Pergunta quem é, e só depois lê. Qualquer falha acaba numa página sem caso nenhum. */
export async function servir(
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
  return c.html(resposta[1], resposta[0], cabecalhos(nonce, resposta[2]));
}
