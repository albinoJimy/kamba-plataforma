/**
 * O anfitrião do HND: as duas rotas que levam o *handoff* à máquina de modos
 * (KAM-329, critérios 1 e 2).
 *
 * - `POST /internal/handoff` — o AGR pede uma pessoa. Autenticada pelo
 *   `x-kamba-interno` (a credencial de rede do KAM-025). O HND abre a passagem
 *   no provedor e, **só se ele aceitou** (`waiting`), a máquina dispara
 *   `handoff_pedido`. Responde 200 com o `external_id`, ou 503 numa passagem
 *   `degraded` — e o AGR degrada (§11.5).
 * - `POST /hnd/callback/:tenantId` — o *agent bot* do Chatwoot. Autenticada pelo
 *   `secret` do bot deste tenant (o `receber` do HND, §3.15); com `resolved`, a
 *   máquina dispara `handoff_resolvido`.
 *
 * O processo que monta isto (o `Handoff` com o cliente do Chatwoot, os *tokens*
 * do cofre, a fila do espelho e a retoma) não nasce aqui: o Chatwoot de
 * *staging* não tem conta nenhuma, e o seu arranque é o credor nomeado na
 * verificação do KAM-329.
 */

import { CABECALHO_DO_BOT, type Corpo, type Veredicto } from "@kamba/core-ts/hnd";
import type { Logger } from "@kamba/core-ts/logger";
import type { PedidoDaPassagem, passagemPelaMaquina } from "@kamba/core-ts/modos";
import { Hono } from "hono";

/** A credencial de rede, o mesmo cabeçalho do `agr_shim.ts` e do AGR. */
export const CABECALHO_INTERNO = "x-kamba-interno";

export interface MontagemDoHnd {
  readonly passagem: ReturnType<typeof passagemPelaMaquina>;
  /** Lida a cada pedido: o segredo roda (`agr_internal_token`). */
  readonly credencial: () => Promise<string> | string;
  readonly log?: Logger;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Os seis campos, todos texto não vazio; os três identificadores em UUID. */
function lerPedido(corpo: unknown): PedidoDaPassagem | null {
  if (typeof corpo !== "object" || corpo === null) return null;
  const c = corpo as Record<string, unknown>;
  const campos = ["tenant_id", "contact_id", "conversation_id", "handoff_id", "motivo", "resumo"];
  if (!campos.every((k) => typeof c[k] === "string" && (c[k] as string).length > 0)) return null;
  if (![c.tenant_id, c.contact_id, c.conversation_id].every((v) => UUID.test(v as string))) return null;
  return {
    tenantId: c.tenant_id as string,
    contactId: c.contact_id as string,
    conversationId: c.conversation_id as string,
    handoffId: c.handoff_id as string,
    motivo: c.motivo as string,
    resumo: c.resumo as string,
  };
}

function igual(a: string, b: string): boolean {
  // Tempo constante sobre o comprimento esperado; o vazio nunca confere.
  if (b.length === 0 || a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i += 1) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

export function criarAppDoHnd(m: MontagemDoHnd): Hono {
  const app = new Hono();
  app.onError((erro, c) => {
    m.log?.excepcao(erro, "tratador_falhou");
    return c.json({ error: "internal" }, 500);
  });

  app.post("/internal/handoff", async (c) => {
    if (!igual(c.req.header(CABECALHO_INTERNO) ?? "", await m.credencial())) {
      return c.json({ error: "unauthorized" }, 401);
    }
    const pedido = lerPedido(await c.req.json().catch(() => null));
    if (pedido === null) return c.json({ error: "invalid" }, 400);
    const { aberto } = await m.passagem.abrir(pedido);
    if (aberto.estado !== "waiting") {
      return c.json({ estado: aberto.estado }, 503);
    }
    return c.json({ external_id: aberto.externalId, estado: aberto.estado }, 200);
  });

  app.post("/hnd/callback/:tenantId", async (c) => {
    const tenantId = c.req.param("tenantId");
    if (!UUID.test(tenantId)) return c.json({ error: "unauthorized" }, 401);
    const corpo = (await c.req.json().catch(() => ({}))) as Corpo;
    const v: Veredicto = await m.passagem.receber(tenantId, c.req.header(CABECALHO_DO_BOT) ?? null, corpo);
    return v.aceite ? c.json({ ok: true }, 200) : c.json({ error: v.motivo }, v.estado as 401);
  });

  return app;
}
