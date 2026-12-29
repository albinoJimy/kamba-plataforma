/**
 * A página onde um cliente abre a cópia dos dados que pediu na conversa (KAM-576, critério 11).
 *
 * ```text
 * GET  /os-meus-dados   a página com o botão. Não sabe de quem é: a chave vem depois do `#`, que o navegador não manda
 * POST /os-meus-dados   a chave no corpo: a cópia para ler, ou, com `formato=ficheiro`, o mesmo em JSON
 * ```
 *
 * **O botão é de propósito**: quem abre um endereço só para o espreitar (um antivírus, uma pré-visualização) não chega aos
 * dados. Uma chave que não existe, que passou os cinco minutos ou que outra substituiu dá a mesma página.
 *
 * A cópia escreve-a o lote (`../lote/copia_dos_dados.ts`), que tem as ligações; daqui não sai nada para registo nenhum.
 */

import { randomBytes } from "node:crypto";

import { bodyLimit } from "hono/body-limit";
import { Hono } from "hono";

import type { Contadores } from "@kamba/core-ts/inscricao";
import type { Logger } from "@kamba/core-ts/logger";
import { CAMINHO_DA_COPIA, FORMA_DA_CHAVE } from "@kamba/core-ts/resposta";

import type { LerCopia } from "../lote/copia_dos_dados.ts";
import { cabecalhos } from "../pagina.ts";
import { redeDoPedido } from "../painel/rotas_comum.ts";
import { paginaDaCopia, paginaParaAbrir, paginaSemCopia } from "./pagina.ts";

export interface OpcoesDaCopia {
  readonly ler: LerCopia;
  readonly pepper: Uint8Array;
  readonly contadores: Pick<Contadores, "anotar">;
  readonly proxiesDeConfianca?: number | undefined;
  readonly log?: Logger | undefined;
}

/**
 * Os clientes de uma operadora saem pelo mesmo endereço: o limite só protege a base, que adivinhar 256 bits não é o risco. É
 * por minuto para que quem o esgote não feche a página aos outros por mais do que isso. ***Proposta***.
 */
const TECTO_DA_REDE = 200;
const JANELA_MS = 60_000;

export function rotasDaCopia(o: OpcoesDaCopia): Hono {
  const app = new Hono();

  app.get(CAMINHO_DA_COPIA, (c) => {
    const nonce = randomBytes(12).toString("hex");
    return c.html(paginaParaAbrir(nonce), 200, cabecalhos(nonce));
  });

  app.post(CAMINHO_DA_COPIA, bodyLimit({ maxSize: 1_024 }), async (c) => {
    const nonce = randomBytes(12).toString("hex");
    const recusar = (estado: 404 | 429 | 503) => c.html(paginaSemCopia(nonce, estado), estado, cabecalhos(nonce));
    const corpo = new URLSearchParams(await c.req.text());
    const chave = corpo.get("chave") ?? "";
    if (!FORMA_DA_CHAVE.test(chave)) return recusar(404);
    if ((await o.contadores.anotar(`copia:${redeDoPedido(c, o, o.pepper)}`, new Date(), JANELA_MS)) > TECTO_DA_REDE) {
      o.log?.warn({ outcome: "copia_dos_dados_recusada", error_code: "limite" });
      return recusar(429);
    }
    let copia: Awaited<ReturnType<LerCopia>>;
    try {
      copia = await o.ler(chave);
    } catch (erro) {
      o.log?.warn({ outcome: "copia_dos_dados_indisponivel", error_code: erro instanceof Error ? erro.name : "desconhecido" });
      return recusar(503);
    }
    if (copia === null) return recusar(404);
    o.log?.info({ outcome: "copia_dos_dados_aberta" });
    if (corpo.get("formato") === "ficheiro") {
      return c.body(JSON.stringify(copia, null, 2), 200, {
        ...cabecalhos(nonce),
        "content-type": "application/json; charset=utf-8",
        "content-disposition": 'attachment; filename="os-meus-dados.json"',
      });
    }
    return c.html(paginaDaCopia(nonce, copia, chave), 200, cabecalhos(nonce));
  });

  return app;
}
