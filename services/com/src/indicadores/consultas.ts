/**
 * O SQL dos indicadores de vendas (KAM-412).
 *
 * O que cada número conta, e o que não diz, está em `docs/com/indicadores-de-vendas.md`.
 *
 * **A volta corre como `kamba_batch`, que passa por cima da RLS**: cada leitura de uma tabela leva o
 * `tenant_id = $1` dela. É o único papel que lê a `tool_audit`.
 */
import { jaDevolvido } from "../orders/consultas.ts";

/** As lojas de que se fazem contas: as que já abriram e não encerraram. */
export const SQL_LOJAS = `
SELECT id::text FROM platform.tenants
 WHERE estado IN ('ativo', 'restrito', 'suspenso') AND deleted_at IS NULL
 ORDER BY id`;

/**
 * Quem é a mesma pessoa, e quem já foi o dono. `$1` a loja; **corre como `kamba_app`**, porque o `kamba_batch`
 * não lê a `contacts`, que é o cofre de identidade.
 *
 * Duas fichas do mesmo cliente fundem-se (KAM-008), e as encomendas e a auditoria ficam na antiga: `para` é a
 * ficha que vale no fim da cadeia. O `papel_mudou_at` só se escreve na troca do telefone do dono, nos dois.
 */
export const SQL_PESSOAS = `
WITH RECURSIVE cadeia(de, para, passos) AS (
  SELECT contact_id, merged_into, 1 FROM platform.contacts WHERE tenant_id = $1 AND merged_into IS NOT NULL
  UNION ALL
  SELECT k.de, c.merged_into, k.passos + 1
    FROM cadeia k JOIN platform.contacts c ON c.tenant_id = $1 AND c.contact_id = k.para
   WHERE c.merged_into IS NOT NULL AND k.passos < 16
), fundidos AS (
  SELECT DISTINCT ON (de) de, para FROM cadeia ORDER BY de, passos DESC
)
SELECT coalesce((SELECT jsonb_agg(jsonb_build_object('de', de, 'para', para)) FROM fundidos), '[]')::text AS fundidos,
       coalesce((SELECT jsonb_agg(contact_id) FROM platform.contacts
                  WHERE tenant_id = $1 AND papel_mudou_at IS NOT NULL), '[]')::text AS donos`;

/**
 * As janelas de uma loja, todas de uma vez. `$1` a loja, `$2` o dia de hoje em Luanda, `$3` se o carrinho
 * guardado está ligado, `$4` e `$5` o que a `SQL_PESSOAS` devolveu.
 *
 * São 35: os últimos trinta dias um a um, quatro semanas de sete dias a acabar ontem, e os trinta juntos.
 * **Hoje não entra**: um dia a meio parecia uma quebra. Os trinta dias refazem-se em cada volta, porque
 * uma encomenda de há uma semana ainda pode ser paga hoje, e porque assim uma volta que falhou se repara
 * na seguinte.
 */
export const SQL_CALCULAR = `
WITH janelas AS (
  SELECT ($2::date - n) AS dia, 1 AS dias FROM generate_series(1, 30) n
  UNION ALL SELECT $2::date - 1 - 7 * n, 7 FROM generate_series(0, 3) n
  UNION ALL SELECT $2::date - 1, 30
), limites AS (
  SELECT dia, dias,
         (dia - dias + 1)::timestamp AT TIME ZONE 'Africa/Luanda' AS de,
         (dia + 1)::timestamp AT TIME ZONE 'Africa/Luanda' AS ate
    FROM janelas
), inicio AS (
  SELECT min(de) AS de FROM limites
), fundidos AS MATERIALIZED (
  SELECT de, para FROM jsonb_to_recordset($4::jsonb) AS f(de uuid, para uuid)
), da_casa AS MATERIALIZED (
  -- Os números do dono, o de agora e os de antes, e quem fez a conversa de ensaio da loja: nenhum é cliente.
  SELECT coalesce(f.para, x.contact_id) AS contact_id
    FROM (SELECT owner_contact_id AS contact_id FROM platform.tenants WHERE id = $1 AND owner_contact_id IS NOT NULL
          UNION SELECT contact_id FROM platform.conversations WHERE tenant_id = $1 AND is_test
          UNION SELECT d::uuid FROM jsonb_array_elements_text($5::jsonb) d) x
    LEFT JOIN fundidos f ON f.de = x.contact_id
), pedidos AS MATERIALIZED (
  SELECT coalesce(f.para, o.contact_id) AS contact_id, estado, total_minor, criado_at, paga_at,
         -- O que voltou para o cliente (KAM-520): tudo, ou as partes. O que a loja recebeu a mais e devolveu não é daqui.
         CASE WHEN paga_at IS NULL THEN 0 WHEN estado = 'reembolsada' THEN total_minor
              ELSE least(total_minor, ${jaDevolvido("o")}) END AS devolvido_minor
    FROM platform.orders_mirror o LEFT JOIN fundidos f ON f.de = o.contact_id
   WHERE tenant_id = $1 AND deleted_at IS NULL AND criado_at >= (SELECT de FROM inicio)
     AND coalesce(f.para, o.contact_id) NOT IN (SELECT contact_id FROM da_casa)
     -- A que o cliente trocou por uma versão corrigida (KAM-411) continua noutra: é uma venda só.
     AND NOT EXISTS (SELECT 1 FROM platform.order_corrections k
                      WHERE k.tenant_id = o.tenant_id AND k.order_id = o.id AND k.estado = 'aceite')
), consultas AS MATERIALIZED (
  SELECT coalesce(f.para, a.contact_id) AS contact_id, ts
    FROM platform.tool_audit a LEFT JOIN fundidos f ON f.de = a.contact_id
   WHERE tenant_id = $1 AND tool = 'search_catalog' AND status = 'ok' AND ts >= (SELECT de FROM inicio)
     AND a.contact_id IS NOT NULL AND coalesce(f.para, a.contact_id) NOT IN (SELECT contact_id FROM da_casa)
), mensagens AS (
  SELECT criado_at, lag(criado_at) OVER (PARTITION BY coalesce(f.para, m.contact_id) ORDER BY criado_at) AS anterior
    FROM platform.agent_messages m LEFT JOIN fundidos f ON f.de = m.contact_id
   WHERE tenant_id = $1 AND canal = 'whatsapp' AND criado_at >= (SELECT de FROM inicio) - interval '24 hours'
     AND coalesce(f.para, m.contact_id) NOT IN (SELECT contact_id FROM da_casa)
), conversas AS MATERIALIZED (
  -- Uma mensagem abre conversa quando não há outra da mesma pessoa nas 24 horas antes.
  SELECT criado_at FROM mensagens WHERE anterior IS NULL OR criado_at - anterior > interval '24 hours'
), carrinhos AS MATERIALIZED (
  SELECT x.contact_id, x.criado_at, x.itens, x.estado = 'encomendado' AS encomendado,
         -- Quem encomendou depois de lhe mexer não o abandonou: o assistente é que não chegou a fechá-lo (KAM-393).
         x.estado = 'largado' OR ((x.estado = 'expirado' OR (x.estado = 'aberto' AND x.expira_at <= now()))
           AND NOT EXISTS (SELECT 1 FROM pedidos p WHERE p.contact_id = x.contact_id AND p.criado_at >= x.mexido_at)) AS abandonado
    FROM (SELECT coalesce(f.para, s.contact_id) AS contact_id, criado_at, mexido_at, expira_at, estado,
                 jsonb_array_length(linhas) AS itens
            FROM platform.saved_carts s LEFT JOIN fundidos f ON f.de = s.contact_id
           WHERE tenant_id = $1 AND criado_at >= (SELECT de FROM inicio)) x
   WHERE x.contact_id NOT IN (SELECT contact_id FROM da_casa)
), desde AS (
  -- O primeiro dia de cada fonte. Antes dele não se sabe, e não é zero.
  SELECT (SELECT (min(criado_at) AT TIME ZONE 'Africa/Luanda')::date FROM platform.agent_messages
           WHERE tenant_id = $1 AND canal = 'whatsapp') AS conversas,
         (SELECT (min(ts) AT TIME ZONE 'Africa/Luanda')::date FROM platform.tool_audit
           WHERE tenant_id = $1 AND tool = 'search_catalog') AS consultas,
         (SELECT (min(criado_at) AT TIME ZONE 'Africa/Luanda')::date FROM platform.saved_carts
           WHERE tenant_id = $1 AND $3::boolean) AS carrinhos
)
INSERT INTO dat.agg_tenant_dia AS a (
  tenant_id, dia, dias, conversas, conversas_desde, consultas, clientes_consulta, consultas_desde,
  carrinhos, carrinhos_itens, carrinhos_encomendados, carrinhos_abandonados, clientes_carrinho, carrinhos_desde,
  pedidos_criados, clientes_pedido, pedidos_pagos, clientes_pago, pedidos_cancelados, pedidos_expirados,
  gmv_pago_minor, pago_mediana_s, pedidos_devolvidos, devolvido_minor)
SELECT $1::uuid, l.dia, l.dias,
       CASE WHEN d.conversas <= l.dia THEN v.n END, CASE WHEN d.conversas <= l.dia THEN d.conversas END,
       CASE WHEN d.consultas <= l.dia THEN q.n END, CASE WHEN d.consultas <= l.dia THEN q.pessoas END,
       CASE WHEN d.consultas <= l.dia THEN d.consultas END,
       CASE WHEN d.carrinhos <= l.dia THEN c.n END, CASE WHEN d.carrinhos <= l.dia THEN c.itens END,
       CASE WHEN d.carrinhos <= l.dia THEN c.encomendados END, CASE WHEN d.carrinhos <= l.dia THEN c.abandonados END,
       CASE WHEN d.carrinhos <= l.dia THEN c.pessoas END, CASE WHEN d.carrinhos <= l.dia THEN d.carrinhos END,
       p.n, p.pessoas, p.pagos, p.pessoas_pagas, p.cancelados, p.expirados, p.pago_minor, p.mediana_s, p.devolvidos, p.devolvido_minor
  FROM limites l CROSS JOIN desde d
 CROSS JOIN LATERAL (SELECT count(*)::int AS n FROM conversas x WHERE x.criado_at >= l.de AND x.criado_at < l.ate) v
 CROSS JOIN LATERAL (
   SELECT count(*)::int AS n, count(DISTINCT x.contact_id)::int AS pessoas
     FROM consultas x WHERE x.ts >= l.de AND x.ts < l.ate) q
 CROSS JOIN LATERAL (
   SELECT count(*)::int AS n, coalesce(sum(x.itens), 0)::int AS itens, count(DISTINCT x.contact_id)::int AS pessoas,
          (count(*) FILTER (WHERE x.encomendado))::int AS encomendados,
          (count(*) FILTER (WHERE x.abandonado))::int AS abandonados
     FROM carrinhos x WHERE x.criado_at >= l.de AND x.criado_at < l.ate) c
 CROSS JOIN LATERAL (
   SELECT count(*)::int AS n, count(DISTINCT x.contact_id)::int AS pessoas,
          count(x.paga_at)::int AS pagos,
          (count(DISTINCT x.contact_id) FILTER (WHERE x.paga_at IS NOT NULL))::int AS pessoas_pagas,
          (count(*) FILTER (WHERE x.paga_at IS NULL AND x.estado = 'cancelada'))::int AS cancelados,
          (count(*) FILTER (WHERE x.paga_at IS NULL AND x.estado = 'expirada'))::int AS expirados,
          coalesce(sum(x.total_minor) FILTER (WHERE x.paga_at IS NOT NULL), 0)::bigint AS pago_minor,
          percentile_disc(0.5) WITHIN GROUP (ORDER BY greatest(0, floor(extract(epoch FROM x.paga_at - x.criado_at)))::bigint)
            FILTER (WHERE x.paga_at IS NOT NULL) AS mediana_s,
          (count(*) FILTER (WHERE x.paga_at IS NOT NULL AND x.total_minor > 0 AND x.devolvido_minor = x.total_minor))::int AS devolvidos,
          coalesce(sum(x.devolvido_minor), 0)::bigint AS devolvido_minor
     FROM pedidos x WHERE x.criado_at >= l.de AND x.criado_at < l.ate) p
ON CONFLICT (tenant_id, dia, dias) DO UPDATE SET
  conversas = EXCLUDED.conversas, conversas_desde = EXCLUDED.conversas_desde,
  consultas = EXCLUDED.consultas, clientes_consulta = EXCLUDED.clientes_consulta, consultas_desde = EXCLUDED.consultas_desde,
  carrinhos = EXCLUDED.carrinhos, carrinhos_itens = EXCLUDED.carrinhos_itens,
  carrinhos_encomendados = EXCLUDED.carrinhos_encomendados, carrinhos_abandonados = EXCLUDED.carrinhos_abandonados,
  clientes_carrinho = EXCLUDED.clientes_carrinho, carrinhos_desde = EXCLUDED.carrinhos_desde,
  pedidos_criados = EXCLUDED.pedidos_criados, clientes_pedido = EXCLUDED.clientes_pedido,
  pedidos_pagos = EXCLUDED.pedidos_pagos, clientes_pago = EXCLUDED.clientes_pago,
  pedidos_cancelados = EXCLUDED.pedidos_cancelados, pedidos_expirados = EXCLUDED.pedidos_expirados,
  gmv_pago_minor = EXCLUDED.gmv_pago_minor, pago_mediana_s = EXCLUDED.pago_mediana_s,
  pedidos_devolvidos = EXCLUDED.pedidos_devolvidos, devolvido_minor = EXCLUDED.devolvido_minor, calculado_at = now()`;

/** Os 36 meses do `docs/tecnica/06` §9.3 para o que é agregado. `$1` a loja, `$2` hoje. */
export const SQL_LIMPAR = [
  "DELETE FROM dat.agg_tenant_dia WHERE tenant_id = $1 AND dia < $2::date - interval '36 months'",
  "DELETE FROM dat.procura_dia WHERE tenant_id = $1 AND dia < $2::date - interval '36 months'",
] as const;

/** As janelas da última volta: a de 30, as quatro semanas e os trinta dias. `$1` a loja. */
export const SQL_LER = `
WITH ultima AS (SELECT max(dia) AS dia FROM dat.agg_tenant_dia WHERE tenant_id = $1 AND dias = 30)
SELECT to_char(a.dia, 'YYYY-MM-DD') AS dia, a.dias, a.conversas, to_char(a.conversas_desde, 'YYYY-MM-DD') AS conversas_desde,
       a.consultas, a.clientes_consulta, to_char(a.consultas_desde, 'YYYY-MM-DD') AS consultas_desde,
       a.carrinhos, a.carrinhos_itens, a.carrinhos_encomendados, a.carrinhos_abandonados, a.clientes_carrinho,
       to_char(a.carrinhos_desde, 'YYYY-MM-DD') AS carrinhos_desde,
       a.pedidos_criados, a.clientes_pedido, a.pedidos_pagos, a.clientes_pago, a.pedidos_cancelados, a.pedidos_expirados,
       a.gmv_pago_minor::text AS gmv_pago_minor, a.pago_mediana_s::text AS pago_mediana_s,
       a.pedidos_devolvidos, a.devolvido_minor::text AS devolvido_minor, a.calculado_at
  FROM dat.agg_tenant_dia a JOIN ultima u ON a.dia BETWEEN u.dia - 29 AND u.dia
 WHERE a.tenant_id = $1 AND (a.dias = 1 OR (u.dia - a.dia) % 7 = 0) AND (a.dias < 30 OR a.dia = u.dia)
 ORDER BY a.dia DESC, a.dias`;

/** O primeiro dia em que a loja teve procura registada, ou nulo. `$1` a loja. */
export const SQL_PROCURA_DESDE = `
SELECT to_char(min(dia), 'YYYY-MM-DD') AS desde FROM dat.procura_dia WHERE tenant_id = $1`;

/**
 * O que mais se procurou. `$1` a loja, `$2` o último dia, `$3` quantos dias, `$4` o mínimo de vezes, `$5` quantos.
 * Um produto que já não está no catálogo não tem nome, e não aparece. O `encontrados`
 * conta-os a todos, e é nulo quando a janela não tem registo nenhum.
 */
export const SQL_PROCURA = `
WITH janela AS (
  SELECT tipo, chave, sum(vezes)::int AS vezes FROM dat.procura_dia
   WHERE tenant_id = $1 AND dia > $2::date - $3::int AND dia <= $2::date GROUP BY tipo, chave
), nomes AS (
  SELECT j.tipo, CASE j.tipo WHEN 'termo' THEN j.chave ELSE o.nome END AS nome, j.vezes
    FROM janela j LEFT JOIN platform.offer_terms o ON o.tenant_id = $1 AND j.tipo = 'produto' AND o.sku = j.chave
   WHERE j.vezes >= $4::int
), postos AS (
  SELECT tipo, nome, vezes, row_number() OVER (PARTITION BY tipo ORDER BY vezes DESC, nome) AS posto
    FROM nomes WHERE nome IS NOT NULL
)
SELECT tipo, nome, vezes, NULL::int AS encontrados FROM postos WHERE posto <= $5::int
UNION ALL
SELECT 'total', NULL, NULL, CASE WHEN count(*) > 0 THEN coalesce(sum(vezes) FILTER (WHERE tipo = 'produto'), 0) END::int FROM janela
ORDER BY 1, 3 DESC, 2`;
