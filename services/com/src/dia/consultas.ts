/** O SQL do painel do dia (KAM-410). O `$1` é sempre o tenant, e cada `$n` aparece uma só vez. */

import { cancelamentoPedido, contactoVigente } from "../orders/consultas.ts";
import { A_PREPARAR, colunasDaEntrega } from "../preparacao/consultas.ts";

const POR_PAGAR = "('aguarda_pagamento', 'pendente_confirmacao')";

/**
 * As contagens. O `$2` e o `$3` são a mesma meia-noite de Luanda, para o que entrou e para o que se
 * pagou hoje. As outras duas são de agora: uma encomenda de ontem por pagar continua por pagar.
 */
export const SQL_CONTAGENS_DO_DIA = `
  SELECT count(*) FILTER (WHERE o.criado_at >= $2) AS encomendas,
         count(*) FILTER (WHERE o.paga_at >= $3) AS pagas,
         count(*) FILTER (WHERE o.estado IN ${POR_PAGAR}) AS por_pagar,
         count(*) FILTER (WHERE p.estado IN ('em_preparacao', 'em_conferencia') AND ${A_PREPARAR}) AS em_preparacao
    FROM platform.orders_mirror o
    LEFT JOIN platform.order_preparations p ON p.tenant_id = o.tenant_id AND p.order_id = o.id
   WHERE o.tenant_id = $1 AND o.deleted_at IS NULL
`;

/**
 * Quem falta a um pagamento que a loja já confirmou: `exige_segunda` é outra pessoa da loja, e `retem`
 * é a KAMBÁ. Nulo enquanto espera pelo dono. As confirmações de antes de uma declaração nova, de
 * uma parte recebida ou de uma recusa já não contam, como na `pagamento_manual_receber` (`0128`).
 *
 * A de quem a KAMBÁ parou depois de a dar também não conta (KAM-495).
 *
 * Em numerário, um limite não espera pela KAMBÁ: quem o encontrou volta a escrever (KAM-401), e fica
 * por confirmar por quem faltava antes dele.
 */
const FALTA_ALGUEM = `(
           SELECT m.decisao FROM platform.manual_confirmations m
            WHERE m.tenant_id = c.tenant_id AND m.charge_id = c.id AND (m.decisao = 'exige_segunda' OR (m.decisao = 'retem' AND c.metodo <> 'cod'))
              AND NOT EXISTS (
                    SELECT 1 FROM platform.manual_confirmations r
                     WHERE r.tenant_id = m.tenant_id AND r.charge_id = m.charge_id AND r.id <> m.id AND r.criado_at >= m.criado_at
                       AND (r.fase = 'declaracao_cliente' OR r.decisao = 'parcial'
                            OR r.motivo IN ('silencio_do_dono', 'nao_recebido', 'recusado_pela_kamba')))
              AND NOT platform.primeira_anulada(m.actor_contact_id, m.criado_at)
            ORDER BY m.criado_at DESC, m.id DESC LIMIT 1)`;

/**
 * O que espera por um passo da loja, ou por quem falta a um pagamento que ela já confirmou. As prontas e as que vão a caminho dentro do prazo vêm no fim, para serem as primeiras a não caber: quem
 * põe a fila pela idade é o `index.ts`, depois do corte.
 *
 * Entram os pagamentos manuais que o cliente disse ter feito e, com a preparação ligada (`$2`), o que
 * há a preparar. Uma paga por começar, ou uma pronta que ainda não saiu, deixa a fila ao fim dos dias do `$3`.
 *
 * Com a entrega ligada (`$5`, KAM-408), uma que saiu fica até a loja dizer como correu, uma falhada
 * até voltar a sair, e uma entregue por pagar até o dinheiro se confirmar. Uma falhada cujo cliente
 * mudou de meio espera por ele, e não pela loja: só entra quando disser que pagou.
 *
 * O `estado_da_venda` lê-se só das que ficam: cada leitura procura as passagens a um colega.
 */
export const SQL_FILA_DO_DIA = `
  WITH fila AS (
    SELECT o.id, o.tenant_id, o.contact_id, o.numero_publico, o.estado, o.total_minor, o.criado_at,
           o.version, o.entrega_modo, o.meio_pagamento, ${A_PREPARAR} AS prepara,
           p.estado AS preparacao, p.version AS preparacao_version, p.prazo_at,
           c.a_confirmar, c.falta_alguem, c.recebido_minor, ${cancelamentoPedido("o")} AS cancelamento_pedido,
           ${colunasDaEntrega("d")},
           EXISTS (SELECT 1 FROM platform.order_missing_items f
                    WHERE f.tenant_id = o.tenant_id AND f.order_id = o.id
                      AND (f.resolucao IS NULL OR f.resolucao = 'pedir_reembolso')) AS com_falta,
           (p.estado IS NOT DISTINCT FROM 'pronta' AND c.a_confirmar IS NOT TRUE
             AND (d.order_id IS NULL OR (d.estado = 'em_transito' AND d.prazo_at >= now()) IS TRUE)) AS por_ultimo
      FROM platform.orders_mirror o
      LEFT JOIN platform.order_preparations p ON p.tenant_id = o.tenant_id AND p.order_id = o.id
      LEFT JOIN platform.order_deliveries d ON d.tenant_id = o.tenant_id AND d.order_id = o.id AND $5::boolean
      LEFT JOIN LATERAL (
             SELECT u.*, CASE WHEN u.a_confirmar THEN u.falta END AS falta_alguem
               FROM (SELECT ${FALTA_ALGUEM} AS falta,
                            (SELECT s.recebido_minor FROM platform.cobranca_situacao(c.id) s WHERE s.situacao <> 'expirado') AS recebido_minor,
                            c.estado = 'pendente_confirmacao' OR (c.estado = 'emitida' AND
                              (SELECT s.situacao FROM platform.cobranca_situacao(c.id) s) = 'sem_resposta') AS a_confirmar
                       FROM platform.payment_charges c
                      WHERE c.tenant_id = o.tenant_id AND c.order_id = o.id AND c.provider = 'manual'
                        AND o.estado IN ${POR_PAGAR}
                      ORDER BY c.tentativa DESC LIMIT 1) u) c ON true
     WHERE o.tenant_id = $1 AND o.deleted_at IS NULL AND o.estado IN ('aguarda_pagamento', 'pendente_confirmacao', 'paga', 'em_entrega', 'entrega_falhada')
       AND (c.a_confirmar
            OR (d.order_id IS NOT NULL AND (${A_PREPARAR} OR o.estado IN ('em_entrega', 'entrega_falhada')))
            OR ($2::boolean AND d.order_id IS NULL AND ${A_PREPARAR}
                AND (p.estado IN ('em_preparacao', 'em_conferencia') OR o.criado_at > now() - make_interval(days => $3))))
     ORDER BY por_ultimo, o.criado_at, o.id
     LIMIT $4)
  SELECT o.*, EXISTS (
           SELECT 1 FROM platform.conversations v
            WHERE v.tenant_id = o.tenant_id AND v.contact_id = ${contactoVigente("o")}
              AND platform.estado_da_venda(v.id) = 'atendimento_humano') AS com_um_colega,
         platform.confirmacoes_suspensas(NULL) AS paradas
    FROM fila o
   ORDER BY o.por_ultimo, o.criado_at, o.id
`;
