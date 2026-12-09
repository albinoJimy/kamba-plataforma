/**
 * A emissão de `conversation.mode_changed` (KAM-018, critério 6).
 *
 * A forma é a do `chr/eventos.ts`: mapeia o que temos para o payload que o
 * contrato publicado exige, valida-o **antes** de qualquer escrita, e chama
 * `platform.evt_emitir` com o papel `kamba_app` e contexto de tenant.
 *
 * ## A carga é a da `v3`, com os quatro modos (KAM-326)
 *
 * O tipo já existia antes do KAM-018 (`v1` e `v2`, do KAM-007/KAM-159), com
 * `channel_mode ∈ {ai, humano, desligado}`: três valores para quatro modos, e o
 * `dono` e o `humano` saíam os dois como `humano`. A decisão do fundador de
 * 2026-12-09 publicou a `v3`, com `modo ∈ {bot, dono, humano, pausada}` — o
 * domínio de `conversations.mode` sem tradução —, e este produtor emite-a. A
 * tabela de colapso saiu; o `contract_diff dominios` prende o `enum` da v3 ao
 * domínio do dicionário.
 *
 * ## A validação corre **antes** do SQL
 *
 * É a regra do KAM-007 (`eventos/contratos.ts`): o `evt_emitir` grava o envelope
 * e **não** valida o payload contra o contrato. Validar depois é descobrir o
 * defeito com o evento já publicado.
 *
 * ## Privacidade
 *
 * O payload não leva telefone, BSUID, `display_name` nem conteúdo — é o DoD
 * «Privacidade» do ticket e o ADR-010. O `thread_id` é `{tenant_id}:{contact_id}`
 * (dicionário §3.1): dois UUID, e o `contact_id` é a referência opaca que o
 * KAM-008 criou precisamente para não se usar o telefone. O `agregado.id` é o
 * `conversation_id`, também um UUID nosso.
 */

import type { PayloadConversationModeChangedV3 } from "@kamba/contracts";

import { threadIdDe } from "../chr/contrato.ts";
import { validarPayload } from "../eventos/contratos.ts";
import {
  AGREGADO_MODE_CHANGED,
  type ClienteSql,
  type Modo,
  TIPO_MODE_CHANGED,
  VERSAO_MODE_CHANGED,
} from "./contrato.ts";
import { SQL_EMITIR_MODE_CHANGED } from "./consultas.ts";

export { threadIdDe };

/**
 * O payload do contrato publicado, a partir de um modo nosso.
 *
 * O modo vai **como está**: o `enum` da v3 é o domínio de `conversations.mode`,
 * e o compilador recusa um `Modo` que o contrato não tenha.
 */
export function payloadDoModo(
  threadId: string,
  modo: Modo,
): PayloadConversationModeChangedV3 {
  return { thread_id: threadId, modo };
}

/**
 * Emite o `conversation.mode_changed`. Devolve o `event_id`.
 *
 * Corre na transacção de quem chama — é o que a assinatura do `cliente`
 * garante — e por isso o evento e a mudança de modo confirmam juntos.
 *
 * @throws {PayloadInvalidoError} se o payload não bater com o contrato, e isso é
 *   antes de qualquer escrita.
 */
export async function emitirModoMudado(
  cliente: ClienteSql,
  tenantId: string,
  conversationId: string,
  threadId: string,
  modo: Modo,
): Promise<string> {
  const payload = payloadDoModo(threadId, modo);
  validarPayload(TIPO_MODE_CHANGED, VERSAO_MODE_CHANGED, payload);
  const resultado = await cliente.query(SQL_EMITIR_MODE_CHANGED, [
    TIPO_MODE_CHANGED,
    VERSAO_MODE_CHANGED,
    tenantId,
    AGREGADO_MODE_CHANGED,
    conversationId,
    JSON.stringify(payload),
  ]);
  const id = resultado.rows[0]?.event_id;
  if (typeof id !== "string") {
    throw new Error(
      "platform.evt_emitir nao devolveu um event_id: o evento " +
        "`conversation.mode_changed` pode nao ter sido escrito no outbox",
    );
  }
  return id;
}
