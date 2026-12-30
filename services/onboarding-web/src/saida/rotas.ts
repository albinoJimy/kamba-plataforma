/**
 * O certificado de eliminação por email, a pedido do lote (KAM-098, critério 8): `POST /interno/certificado-da-saida`.
 *
 * Quem tem a chave do email do dono e a caixa é este servidor, que não corre tarefas com hora (KAM-521). Por isso é o lote
 * que pede, um certificado de cada vez, e escreve a entrega com a resposta. Não está na borda pública, e pede a credencial
 * do lote. O endereço não volta: `409` diz só que não há email que sirva.
 */

import { Hono } from "hono";
import { bodyLimit } from "hono/body-limit";

import { mensagemDoCertificado, type EmailDoDono } from "@kamba/core-ts/avisos";
import type { Logger } from "@kamba/core-ts/logger";

import { CABECALHO_DO_LOTE, credencialValida } from "../lote/interno.ts";
import { CAMINHO_DO_CERTIFICADO } from "./contrato.ts";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** O documento tem umas dezenas de tabelas. *Proposta*. */
export const OCTETOS_DO_CERTIFICADO = 262_144;

export interface OpcoesDoCertificado {
  readonly contacto: Pick<EmailDoDono, "mandar">;
  /** A `onboarding_lote_token`, lida a cada pedido: roda. */
  readonly credencial: () => Promise<string>;
  readonly log?: Pick<Logger, "info" | "warn"> | undefined;
}

export function rotasDoCertificado(o: OpcoesDoCertificado): Hono {
  const app = new Hono();

  app.post(CAMINHO_DO_CERTIFICADO, bodyLimit({ maxSize: OCTETOS_DO_CERTIFICADO }), async (c) => {
    if (!credencialValida(c.req.header(CABECALHO_DO_LOTE), await o.credencial())) return c.json({ erro: "credencial" }, 401);
    const corpo = (await c.req.json().catch(() => null)) as Record<string, unknown> | null;
    const tenantId = corpo?.["tenant_id"];
    const documento = corpo?.["documento"];
    if (typeof tenantId !== "string" || !UUID.test(tenantId) || typeof documento !== "object" || documento === null) {
      return c.json({ erro: "pedido" }, 400);
    }
    try {
      const como = await o.contacto.mandar(tenantId, mensagemDoCertificado(documento as Record<string, unknown>));
      if (como === "sem_email") return c.json({ erro: "sem_email" }, 409);
    } catch (erro) {
      o.log?.warn({ outcome: "certificado_nao_saiu", error_code: erro instanceof Error ? erro.name : "desconhecido" });
      return c.json({ erro: "indisponivel" }, 503);
    }
    o.log?.info({ outcome: "certificado_enviado" });
    return c.json({ enviado: true }, 200);
  });

  return app;
}
