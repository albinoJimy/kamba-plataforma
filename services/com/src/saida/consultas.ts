/** O SQL da saída e da entrega (KAM-408). O `$1` é sempre o tenant, e cada `$n` aparece uma só vez. */

import { cancelamentoPedido, contactoVigente } from "../orders/consultas.ts";

/**
 * A tranca vem numa instrução à parte. Lido na mesma, o que não é da linha trancada (a cobrança, o
 * cancelamento pedido) era o de antes da espera: a encomenda saía com a cobrança acabada de expirar.
 */
export const SQL_TRANCAR_ENCOMENDA = `
  SELECT id FROM platform.orders_mirror WHERE tenant_id = $1 AND id = $2 FOR UPDATE
`;

/**
 * A encomenda, a preparação e a última cobrança, depois da tranca. O pagamento que chegue a
 * meio espera pelo `COMMIT` e vê a entrega; a expiração da cobrança também (o gatilho da `0134`).
 */
export const SQL_ENCOMENDA_A_ENTREGAR = `
  SELECT o.id, o.numero_publico, o.estado, o.version, o.entrega_modo, o.meio_pagamento,
         ${contactoVigente("o")} AS contact_id,
         (SELECT p.estado FROM platform.order_preparations p
           WHERE p.tenant_id = o.tenant_id AND p.order_id = o.id) AS preparacao,
         ${cancelamentoPedido("o")} AS cancelamento_pedido,
         (SELECT c.estado FROM platform.payment_charges c
           WHERE c.tenant_id = o.tenant_id AND c.order_id = o.id
           ORDER BY c.tentativa DESC LIMIT 1) AS cobranca_estado
    FROM platform.orders_mirror o
   WHERE o.tenant_id = $1 AND o.id = $2 AND o.deleted_at IS NULL
`;

export const SQL_TRANCAR_ENTREGA = `
  SELECT order_id, estado, version, falhas, motivo_falha, nova_data::text AS nova_data, novo_periodo, actor_kind, actor_id,
         recebeu
    FROM platform.order_deliveries
   WHERE tenant_id = $1 AND order_id = $2
     FOR UPDATE
`;

/**
 * O primeiro passo: o `INSERT` constrói-o o repo-base, que escreve o `tenant_id`. A base recusa uma
 * encomenda que não esteja pronta, ou por pagar sem ser em numerário na entrega.
 */
export const TABELA_DAS_ENTREGAS = "platform.order_deliveries";
export const SUFIXO_DA_ENTREGA = "RETURNING order_id, estado, version";

/** O passo seguinte. Fora de uma falhada não há motivo nem dia combinado; o registo guarda os que houve. */
export const SQL_AVANCAR_ENTREGA = `
  UPDATE platform.order_deliveries
     SET estado = $4, version = version + 1, prazo_at = coalesce($5::timestamptz, prazo_at), motivo_falha = $6,
         recebido_por = $7, nova_data = NULL, novo_periodo = NULL, actor_kind = $8, actor_id = $9
   WHERE tenant_id = $1 AND order_id = $2 AND version = $3
  RETURNING order_id, estado, version
`;

/** O dia que o cliente escolheu. Só uma falhada ainda sem dia o aceita. */
export const SQL_REAGENDAR_ENTREGA = `
  UPDATE platform.order_deliveries
     SET version = version + 1, nova_data = $4::date, novo_periodo = $5, actor_kind = $6, actor_id = $7
   WHERE tenant_id = $1 AND order_id = $2 AND version = $3
  RETURNING order_id, estado, version
`;

/** O que o cliente respondeu (KAM-675). Não é um passo: a `version` fica, e a hora escreve-a a base. */
export const SQL_RESPONDER_SE_RECEBEU = `
  UPDATE platform.order_deliveries SET recebeu = $3 WHERE tenant_id = $1 AND order_id = $2 RETURNING recebeu
`;

/** O que a conversa diz da entrega. */
export const SQL_ENTREGA_DA_CONVERSA = `
  SELECT o.entrega_modo, o.estado AS estado_da_encomenda, d.order_id, d.estado, d.version, d.falhas, d.motivo_falha,
         d.nova_data::text AS nova_data, d.novo_periodo, d.recebeu
    FROM platform.orders_mirror o
    JOIN platform.order_deliveries d ON d.tenant_id = o.tenant_id AND d.order_id = o.id
   WHERE o.tenant_id = $1 AND o.id = $2 AND o.deleted_at IS NULL
`;

/** A encomenda acompanha a entrega quando se paga: se falhar, desfaz-se só isto, e fica paga na mesma. */
export const SQL_ABRIR_ACOMPANHAMENTO = `SAVEPOINT com_entrega`;
export const SQL_DESFAZER_ACOMPANHAMENTO = `ROLLBACK TO SAVEPOINT com_entrega`;
export const SQL_FECHAR_ACOMPANHAMENTO = `RELEASE SAVEPOINT com_entrega`;
