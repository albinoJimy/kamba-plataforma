/**
 * O dono que perdeu o telemóvel volta à loja (KAM-556), no servidor público.
 *
 * ```text
 * GET  /entrar/recuperar    a página. Nenhuma outra a mostra: o endereço dá-o a pessoa da KAMBÁ
 * POST /api/recuperar       as duas metades do código e o número novo; com `codigo`, também o que o SMS trouxe
 * ```
 *
 * **Não há sessão nem loja no pedido**: a loja sai das duas metades (`RecuperacaoDoDono`). Quem não as tem recebe sempre
 * `401 {"erro":"metades"}`, haja ou não loja, pedido ou prazo. Quem as tem foi confirmado por duas pessoas.
 */

import { createHash, randomBytes } from "node:crypto";

import { bodyLimit } from "hono/body-limit";
import { Hono } from "hono";

import { resumoDaMetade, type PassoDaRecuperacao, type RecuperacaoDoDono } from "@kamba/core-ts/dono";
import { IdentificadorInvalidoError, Telefone, type Contadores } from "@kamba/core-ts/inscricao";
import type { Logger } from "@kamba/core-ts/logger";

import { cabecalhos } from "../pagina.ts";
import { corpoDaReentrada, JANELA_DO_LIMITE_MS, LIMITE_POR_REDE, redeDoPedido } from "../painel/rotas_comum.ts";
import { paginaDaRecuperacao } from "./pagina.ts";

export interface OpcoesDaRecuperacao {
  readonly recuperacao: Pick<RecuperacaoDoDono, "avancar" | "confirmar">;
  readonly anelDoPepper: readonly [Uint8Array, ...(Uint8Array | null)[]];
  readonly contadores: Pick<Contadores, "anotar">;
  readonly proxiesDeConfianca?: number | undefined;
  readonly log?: Logger | undefined;
  readonly relogio?: () => Date;
}

/** Duas metades, um número e um código cabem folgados. */
const CORPO_MAXIMO = 1_024;

/**
 * Os clientes de uma operadora saem todos pelo mesmo endereço, e dez pedidos de lixo não podem fechar a página ao dono: o
 * limite apertado é por rede **e** por par de metades. O de rede só protege a base. Adivinhar 120 bits não é o risco.
 */
const TECTO_DA_REDE = 20 * LIMITE_POR_REDE;

/** De que par de metades é o contador, sem as guardar; `null` se não têm a forma de um código. */
function chaveDoPar(uma: unknown, outra: unknown): string | null {
  const [a, b] = [resumoDaMetade(uma), resumoDaMetade(outra)];
  return a === null || b === null ? null : createHash("sha256").update(a).update(b).digest("hex").slice(0, 32);
}

const ESTADO_DA_RECUSA = { metades: 401, codigo: 401, cancelada: 409, novo: 409, limite: 429 } as const;

export function rotasDaRecuperacao(o: OpcoesDaRecuperacao): Hono {
  const app = new Hono();

  app.get("/entrar/recuperar", (c) => {
    const nonce = randomBytes(12).toString("hex");
    return c.html(paginaDaRecuperacao(nonce), 200, cabecalhos(nonce));
  });

  app.post("/api/recuperar", bodyLimit({ maxSize: CORPO_MAXIMO }), async (c) => {
    c.header("cache-control", "no-store");
    const corpo = await corpoDaReentrada(c, CORPO_MAXIMO);
    if (corpo === null) return c.json({ erro: "corpo" }, 400);
    const agora = o.relogio === undefined ? new Date() : o.relogio();
    const rede = `recuperar:${redeDoPedido(c, o, o.anelDoPepper[0])}`;
    const par = chaveDoPar(corpo["metade_1"], corpo["metade_2"]);
    if (
      (await o.contadores.anotar(rede, agora, JANELA_DO_LIMITE_MS)) > TECTO_DA_REDE ||
      (par !== null && (await o.contadores.anotar(`${rede}:${par}`, agora, JANELA_DO_LIMITE_MS)) > LIMITE_POR_REDE)
    ) {
      o.log?.warn({ outcome: "recuperacao_recusada", error_code: "limite" });
      return c.json({ erro: "limite" }, 429);
    }
    let telefone: Telefone;
    try {
      telefone = new Telefone(corpo["telefone"], o.anelDoPepper);
    } catch (erro) {
      if (!(erro instanceof IdentificadorInvalidoError)) throw erro;
      return c.json({ erro: "campo" }, 400);
    }
    const codigo = corpo["codigo"];
    const passo: PassoDaRecuperacao =
      typeof codigo === "string"
        ? await o.recuperacao.confirmar(corpo["metade_1"], corpo["metade_2"], telefone, codigo)
        : await o.recuperacao.avancar(corpo["metade_1"], corpo["metade_2"], telefone);
    if (passo.estado === "recusada") {
      o.log?.warn({ outcome: "recuperacao_recusada", error_code: passo.motivo });
      return c.json({ erro: passo.motivo }, ESTADO_DA_RECUSA[passo.motivo]);
    }
    o.log?.info({ outcome: `recuperacao_${passo.estado}` });
    return c.json(passo.estado === "pendente" ? { estado: "pendente", prazo: passo.prazo?.toISOString() ?? null } : { estado: passo.estado }, 200);
  });

  return app;
}
