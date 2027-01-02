/** Entrar, sair e preparar uma chave (KAM-652). Nenhuma destas rotas escreve na lista de pessoas. */

import { randomBytes } from "node:crypto";

import { lerAte } from "@kamba/core-ts";
import type { Context, Hono } from "hono";

import { type Recusa, codigoDoErro } from "./chaves.ts";
import { COOKIE, type Entrada, segredoDoCookie } from "./entrada.ts";
import { cabecalhos, paginaDaLinha, paginaDeEntrada, paginaDeInscricao, paginaSimples } from "./pagina.ts";
import { LISTAS_DO_PERFIL } from "./textos.ts";

const CORPO_MAXIMO_DA_CHAVE = 16_384;
const ATRIBUTOS = "Path=/; Secure; HttpOnly; SameSite=Strict";

/** Ao inscrever, a pessoa está à frente de quem a ajuda: diz-se porquê. Ao entrar, não. */
const PORQUE: Partial<Record<Recusa, string>> = {
  copia_se: "Esta chave pode ser copiada para outros aparelhos, por exemplo pela conta Google, Apple ou Microsoft. Não serve aqui. Use uma chave física, ou uma guardada só neste computador.",
  sem_pessoa: "A chave não pediu PIN nem impressão digital. Configure um PIN nela e tente outra vez.",
  desafio: "Passou demasiado tempo desde que abriu a página. Tente outra vez.",
};

/** O formulário, se veio desta página. De outro sítio, ou grande de mais, é `null`. */
export async function formulario(c: Context, entrada: Entrada, maximo = CORPO_MAXIMO_DA_CHAVE): Promise<URLSearchParams | null> {
  if (c.req.header("origin") !== entrada.sitio.origem) return null;
  const bytes = await lerAte(c.req.raw, maximo);
  return bytes === null ? null : new URLSearchParams(new TextDecoder().decode(bytes));
}

export const campo = (f: URLSearchParams, nome: string): string => f.get(nome) ?? "";

type Falhou = ((nomeDoErro: string) => void) | undefined;
type Fazer = (nonce: string) => Promise<readonly [estado: 200 | 303 | 403, pagina: string, comGuiao?: boolean]>;

async function pagina(c: Context, falhou: Falhou, fazer: Fazer): Promise<Response> {
  const nonce = randomBytes(16).toString("hex");
  try {
    const [estado, texto, comGuiao] = await fazer(nonce);
    return estado === 303 ? c.redirect(texto, 303) : c.html(texto, estado, cabecalhos(nonce, comGuiao));
  } catch (erro) {
    falhou?.(codigoDoErro(erro));
    return c.html(paginaSimples(nonce, "Agora não dá para entrar", "Tente daqui a um minuto. Se for urgente, use a consola do servidor."), 503, cabecalhos(nonce));
  }
}

export function rotasDaEntrada(app: Hono, entrada: Entrada, falhou: Falhou): void {
  app.get("/entrar", (c) => pagina(c, falhou, async (nonce) => [200, paginaDeEntrada(nonce, entrada.desafio("entrar"), entrada.sitio.nome), true]));

  app.post("/entrar", (c) =>
    pagina(c, falhou, async (nonce) => {
      const f = await formulario(c, entrada);
      if (f === null) await entrada.recusar("origem");
      const segredo = f === null ? null : await entrada.entrar({
        credencial: campo(f, "credencial"), cliente: campo(f, "cliente"), autenticador: campo(f, "autenticador"), assinatura: campo(f, "assinatura"),
      }, segredoDoCookie(c.req.header("cookie") ?? null));
      if (segredo === null) {
        return [403, paginaSimples(nonce, "Não deu para entrar", "Esta chave não abre a página, ou passou o tempo. Se a chave é nova, quem administra o servidor tem de a pôr na lista.", ["/entrar", "Tentar outra vez"])];
      }
      c.header("Set-Cookie", `${COOKIE}=${segredo}; ${ATRIBUTOS}`);
      return [303, "/"];
    }));

  app.post("/sair", (c) =>
    pagina(c, falhou, async (nonce) => {
      if (c.req.header("origin") !== entrada.sitio.origem) return [403, paginaSimples(nonce, "Não deu para sair", "Abra a página outra vez e carregue em Sair.", ["/", "Voltar"])];
      c.header("Set-Cookie", `${COOKIE}=; ${ATRIBUTOS}; Max-Age=0`);
      await entrada.sair(segredoDoCookie(c.req.header("cookie") ?? null));
      return [303, "/entrar"];
    }));

  app.get("/inscrever", (c) =>
    pagina(c, falhou, async (nonce) => [200, paginaDeInscricao(nonce, entrada.desafio("inscrever"), entrada.sitio.nome, Object.keys(LISTAS_DO_PERFIL).filter((p) => !p.includes("+"))), true]));

  app.post("/inscrever", (c) =>
    pagina(c, falhou, async (nonce) => {
      const f = await formulario(c, entrada);
      const feito = f === null ? ({ recusa: "origem" } as const) : entrada.inscrever({
        pessoa: campo(f, "pessoa"), perfil: campo(f, "perfil"), credencial: campo(f, "credencial"), algoritmo: campo(f, "algoritmo"),
        publica: campo(f, "publica"), cliente: campo(f, "cliente"), autenticador: campo(f, "autenticador"),
      });
      if ("linha" in feito) return [200, paginaDaLinha(nonce, feito.linha)];
      return [403, paginaSimples(nonce, "Esta chave não serve", PORQUE[feito.recusa] ?? "Não conseguimos confirmar a chave. Tente outra vez.", ["/inscrever", "Tentar outra vez"])];
    }));
}
