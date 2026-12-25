/** O SQL do cancelamento (KAM-399). O `$1` é sempre o tenant, e cada `$n` aparece uma só vez. */

import { contactoVigente, entregaDaEncomenda } from "../orders/consultas.ts";

/**
 * A encomenda e a última cobrança dela, com a encomenda trancada: o pagamento que chegue a meio
 * espera pelo `COMMIT` e encontra-a cancelada, e segue como tardio (`orders/late_payment.ts`).
 */
export const SQL_ENCOMENDA_A_CANCELAR = `
  SELECT o.id, o.numero_publico, o.estado, o.version, o.total_minor, o.currency,
         (SELECT p.estado FROM platform.order_preparations p
           WHERE p.tenant_id = o.tenant_id AND p.order_id = o.id) AS preparacao,
         ${entregaDaEncomenda("o")} AS entrega_estado,
         c.estado AS cobranca_estado,
         (SELECT s.recebido_minor > 0 FROM platform.cobranca_situacao(c.id) s) AS cobranca_com_recebido
    FROM platform.orders_mirror o
    LEFT JOIN LATERAL (
      SELECT id, estado
        FROM platform.payment_charges
       WHERE tenant_id = o.tenant_id AND order_id = o.id
       ORDER BY tentativa DESC
       LIMIT 1
    ) c ON true
   WHERE o.tenant_id = $1 AND o.id = $2 AND ${contactoVigente("o")} = $3::uuid AND o.deleted_at IS NULL
     FOR UPDATE OF o
`;

/** A causa com que ela saiu do último estado: diz se foi o cliente que a cancelou. */
export const SQL_CAUSA_DO_ESTADO = `
  SELECT causa FROM platform.order_state_log
   WHERE tenant_id = $1 AND order_id = $2
   ORDER BY version DESC
   LIMIT 1
`;

/** A tabela dos pedidos. O `INSERT` constrói-o o repo-base, que escreve o `tenant_id`. */
export const TABELA_DOS_PEDIDOS = "platform.order_cancel_requests";

/** Zero linhas: já há um pedido por decidir. */
export const SUFIXO_DO_PEDIDO = "ON CONFLICT (tenant_id, order_id) WHERE decisao IS NULL DO NOTHING RETURNING id";

/** A regra da loja passou a aceitar com um pedido por decidir: fecha-se esse, e não nasce outro. */
export const SQL_ACEITAR_O_ABERTO = `
  UPDATE platform.order_cancel_requests
     SET decisao = 'aceite', decidido_at = now(), decidido_por = $3
   WHERE tenant_id = $1 AND order_id = $2 AND decisao IS NULL
  RETURNING id
`;

/** A encomenda de um pedido, para a trancar antes do pedido. */
export const SQL_ENCOMENDA_DO_PEDIDO = `
  SELECT r.order_id, o.estado, o.version
    FROM platform.order_cancel_requests r
    JOIN platform.orders_mirror o ON o.tenant_id = r.tenant_id AND o.id = r.order_id
   WHERE r.tenant_id = $1 AND r.id = $2 AND o.deleted_at IS NULL
     FOR UPDATE OF o
`;

/** Zero linhas: outro operador já respondeu. */
export const SQL_DECIDIR_CANCELAMENTO = `
  UPDATE platform.order_cancel_requests
     SET decisao = $3, decidido_at = now(), decidido_por = $4
   WHERE tenant_id = $1 AND id = $2 AND decisao IS NULL
  RETURNING order_id
`;
