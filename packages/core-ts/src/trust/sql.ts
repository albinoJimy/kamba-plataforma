/**
 * O adaptador PostgreSQL de Trust & Safety (KAM-097).
 *
 * As consultas são constantes **literais** exportadas: a suite de base de dados
 * (`db/tests/test_trust_schema.py`) executa estas cadeias pela
 * `ConsultaDoTypeScript`, e não uma cópia delas — e um `${...}` dentro de uma
 * delas chegava ao PostgreSQL tal e qual (a armadilha do KAM-089).
 *
 * ## Dois papéis, e o que cada um lê
 *
 * * **`kamba_app`** — o consumidor de eventos. Corre na transacção do
 *   `consumir`, com o `app.tenant_id` do envelope, e lê só o seu tenant. Na
 *   `ts_signal` e na `ts_sanction` lê **as colunas que a escada precisa** e não
 *   o motivo interno, a regra, os sinais nem o `detalhe` (revisão `0056`): por
 *   isso o modo `app` devolve esses campos vazios.
 * * **`kamba_batch`** — a fila de revisão e as varreduras. Lê tudo, e é o único
 *   que muda o estado do tenant (`0007`).
 */

import type { ConjuntoSql } from "../revisao/sql.ts";
import { comTenant } from "../tenant_guard/index.ts";
import type {
  DesfechoDoRecurso,
  EstadoDosTenants,
  Independencia,
  MotivoPublicoDaSancao,
  Origem,
  RepositorioDeTrust,
  SancaoGravada,
  SancaoNova,
  SinalGravado,
  SinalNovo,
} from "./contrato.ts";
import { SEVERIDADE_DO_TIPO, type Passo, type Severidade, type TipoDeSinal } from "./regras.ts";

/**
 * O que o T&S pede a uma ligação: uma consulta que devolve linhas. **O mais
 * largo dos três `ClienteSql` do pacote**, e de propósito: o do publicador
 * (que o `consumir` entrega ao efeito) e o da revisão (o `pg.Pool` do processo
 * de lote) cumprem-no os dois, e o T&S só lê `rows`.
 */
export interface ClienteSql {
  query(sql: string, parametros?: readonly unknown[]): Promise<{ readonly rows: readonly Record<string, unknown>[] }>;
}

/** Grava um sinal; zero linhas quando a chave já existe. */
export const SQL_GRAVAR_SINAL = `
  INSERT INTO platform.ts_signal (tenant_id, tipo, severidade, ref_evento, detalhe, ocorrido_em)
  VALUES ($1, $2, $3, $4, $5::jsonb, $6)
  ON CONFLICT (tenant_id, tipo, ref_evento) DO NOTHING
  RETURNING id::text AS id
`;

/** O sinal que já tinha a chave. Só colunas que o `kamba_app` lê. */
export const SQL_SINAL_POR_CHAVE = `
  SELECT id::text AS id, ocorrido_em
    FROM platform.ts_signal
   WHERE tenant_id = $1 AND tipo = $2 AND ref_evento = $3
`;

/** Os sinais de um tenant, para o risco. Ordem total, para a resposta não depender do plano. */
export const SQL_SINAIS_DO_TENANT = `
  SELECT id::text AS id, tipo, severidade, ref_evento::text AS ref_evento, ocorrido_em
    FROM platform.ts_signal
   WHERE tenant_id = $1
   ORDER BY ocorrido_em, id
`;

export const SQL_GRAVAR_SANCAO = `
  INSERT INTO platform.ts_sanction
    (tenant_id, chave, passo, origem, motivo_interno, motivo_publico, autor, regra, sinais,
     case_id, justificacao_salto, recurso_de, recurso_estado)
  VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb, $10, $11, $12, $13)
  ON CONFLICT (tenant_id, chave) DO NOTHING
  RETURNING id::text AS id, em
`;

/** As sanções de um tenant, com as colunas que o `kamba_app` lê. */
export const SQL_SANCOES_DO_TENANT_APP = `
  SELECT id::text AS id, tenant_id::text AS tenant_id, chave, passo, origem, motivo_publico,
         recurso_de::text AS recurso_de, recurso_estado, em
    FROM platform.ts_sanction
   WHERE tenant_id = $1
   ORDER BY em, id
`;

/** As sanções de um tenant, inteiras. Só o lote. */
export const SQL_SANCOES_DO_TENANT_LOTE = `
  SELECT id::text AS id, tenant_id::text AS tenant_id, chave, passo, origem, motivo_interno,
         motivo_publico, autor, regra, sinais, case_id::text AS case_id, justificacao_salto,
         recurso_de::text AS recurso_de, recurso_estado, em
    FROM platform.ts_sanction
   WHERE tenant_id = $1
   ORDER BY em, id
`;

/**
 * Os encerramentos cujo prazo de recurso passou: passo `encerramento`, sem
 * desfecho de recurso, e com o caso ainda em `decidido` — um caso em
 * `recurso_aberto` está a ser recorrido e não fecha. **E com o tenant ainda
 * `suspenso`** (KAM-200): agendada, a varredura corre de hora a hora, e sem isto
 * os já encerrados ocupavam a cabeça do `LIMIT` para sempre e os novos nunca
 * chegavam a ser lidos (achado 4 da revisão adversarial; a lição do achado 11
 * do KAM-097).
 */
export const SQL_ENCERRAMENTOS_POR_FECHAR = `
  SELECT s.id::text AS id, s.tenant_id::text AS tenant_id, s.chave, s.passo, s.origem,
         s.motivo_interno, s.motivo_publico, s.autor, s.regra, s.sinais,
         s.case_id::text AS case_id, s.justificacao_salto, s.recurso_de::text AS recurso_de,
         s.recurso_estado, s.em
    FROM platform.ts_sanction s
    JOIN platform.review_case c ON c.id = s.case_id AND c.tenant_id = s.tenant_id
   WHERE s.passo = 'encerramento' AND s.recurso_de IS NULL AND s.em <= $1
     AND c.estado = 'decidido'
     AND EXISTS (SELECT 1 FROM platform.tenants t
                  WHERE t.id = s.tenant_id AND t.estado = 'suspenso')
     AND NOT EXISTS (SELECT 1 FROM platform.ts_sanction r
                      WHERE r.tenant_id = s.tenant_id AND r.recurso_de = s.id)
   ORDER BY s.em, s.id
   LIMIT 500
`;

/**
 * O estado do tenant, **sem trinco**: quem tranca é o `transition_tenant`, pela
 * ordem dele (o caso e depois o tenant). Trancar aqui antes invertia essa ordem
 * e dava `40P01` contra uma activação concorrente (a lição da régua do KAM-058).
 * A janela entre esta leitura e a transição fecha-a o `SQL_TRUST_DE_ONDE_VEIO`.
 */
export const SQL_ESTADO_DO_TENANT = `
  SELECT estado FROM platform.tenants WHERE id = $1
`;

/**
 * O motivo que T&S escreve no `tenant_state_log` numa suspensão ou num
 * encerramento, e o de um regresso a `ativo` por recurso provido. É também o
 * `payload.motivo` do `tenant.suspended` e do `tenant.closed`: a «decisão T&S»
 * do `docs/tecnica/00` §6.2. **Um código, e não o motivo interno**: o *payload*
 * é lido por consumidores, e o motivo interno é só de T&S.
 */
export const MOTIVO_DO_TRUST = "decisao_ts";
export const MOTIVO_DO_RECURSO_PROVIDO = "decisao_ts_recurso_provido";

/** A porta do KAM-092. O grafo das arestas é dela, e repetir devolve `false`. */
export const SQL_TRUST_TRANSITAR = `
  SELECT platform.transition_tenant($1::uuid, $2, $3, $4) AS mudou
`;

/** De onde a transição acabou de vir: a última linha do registo do tenant. */
export const SQL_TRUST_DE_ONDE_VEIO = `
  SELECT de FROM platform.tenant_state_log
   WHERE tenant_id = $1 ORDER BY em DESC LIMIT 1
`;

/**
 * **A suspensão em vigor é de T&S, e partiu de `ativo`?** A última passagem a
 * `suspenso` do registo tem o motivo de T&S **e** veio de `ativo`. Fecha três
 * casos, e falha fechado nos três — o tenant fica `suspenso` e o recurso não o
 * levanta:
 *
 * * uma suspensão da régua de cobrança de antes do KAM-534: era dela, e não de T&S;
 * * uma suspensão de T&S que partiu de `restrito` (a restrição da Meta): voltar
 *   a `ativo` apagava-a, e o grafo da `0058` não tem `suspenso → restrito` (a
 *   razão do critério 7 da régua; achado 1 da revisão adversarial);
 * * uma suspensão sem linha no registo (escrita por fora da porta): não se sabe
 *   de quem é, e o `kamba_batch` ainda tem `UPDATE` directo no estado.
 *
 * `$2` é o motivo de T&S.
 */
export const SQL_TRUST_SUSPENSAO_E_DO_TRUST = `
  SELECT EXISTS (
           SELECT 1
             FROM (SELECT l.motivo, l.de FROM platform.tenant_state_log l
                    WHERE l.tenant_id = $1 AND l.para = 'suspenso'
                    ORDER BY l.em DESC LIMIT 1) u
            WHERE u.motivo = $2 AND u.de = 'ativo') AS do_trust
`;

/** O evento da transição, na transacção dela. */
export const SQL_TRUST_EMITIR = `
  SELECT platform.evt_emitir(
    $1, 1::smallint, $2::uuid, 'tenant', $2::text, $3::jsonb
  ) AS event_id
`;

/** O evento de cada destino, e o *payload* dele (contratos `tenant.*` v1). */
export const EVENTO_DA_TRANSICAO: Readonly<Record<string, { readonly tipo: string; readonly payload: Readonly<Record<string, string>> }>> = {
  suspenso: { tipo: "tenant.suspended", payload: { motivo: MOTIVO_DO_TRUST } },
  encerrado: { tipo: "tenant.closed", payload: { motivo: MOTIVO_DO_TRUST } },
  ativo: { tipo: "tenant.reactivated", payload: {} },
};

/**
 * A independência de um pedido, como o KAM-096 a lê. **Fail-closed**: sem o
 * `order.paid` consumido por este consumidor, o pedido está `por_avaliar` e
 * não conta. Avaliado e sem sinal de auto-compra, é independente.
 */
export const SQL_INDEPENDENCIA = `
  SELECT
    EXISTS (SELECT 1 FROM platform.ts_signal s
             WHERE s.tenant_id = $1 AND s.tipo = 'auto_compra'
               AND s.ref_evento = CAST($2::text AS uuid)) AS auto,
    EXISTS (SELECT 1 FROM platform.events_consumed c
              JOIN platform.events_log l ON l.event_id = c.event_id AND l.tenant_id = c.tenant_id
             WHERE c.consumer = $3 AND c.tenant_id = $1 AND c.agregado_tipo = 'order'
               AND c.agregado_id = $2::text AND l.tipo = 'order.paid') AS avaliado
`;

// ------------------------------------------------------- factos do consumidor

/**
 * Os contactos que são o dono neste tenant: o `owner_contact_id` e os
 * confirmadores com papel `dono` activos (KAM-054), cada um levado ao seu
 * contacto **canónico** pela cadeia de fusões (`merged_into`). É a resolução de
 * identidade (KAM-008) que junta o mesmo telefone em formatos diferentes, e o
 * mesmo BSUID, no mesmo contacto: comparar o canónico é comparar os HMAC sem os
 * ler — o `kamba_app` não tem `SELECT` no `phone_hmac` nem no `bsuid_hmac`.
 */
export const SQL_CONTACTOS_DO_DONO = `
  WITH RECURSIVE dono(contact_id) AS (
      SELECT t.owner_contact_id FROM platform.tenants t
       WHERE t.id = $1 AND t.owner_contact_id IS NOT NULL
      UNION
      SELECT pc.contact_id FROM platform.payment_confirmers pc
       WHERE pc.tenant_id = $1 AND pc.papel = 'dono' AND pc.ativo
    ), cadeia(origem, actual, passos) AS (
      SELECT d.contact_id, d.contact_id, 0 FROM dono d
      UNION ALL
      SELECT k.origem, c.merged_into, k.passos + 1
        FROM cadeia k
        JOIN platform.contacts c ON c.tenant_id = $1 AND c.contact_id = k.actual
       WHERE c.merged_into IS NOT NULL AND k.passos < 8
    )
  SELECT DISTINCT actual::text AS contact_id FROM cadeia
`;

/** O contacto canónico de um contacto (a mesma cadeia), e o pedido de que ele é comprador. */
export const SQL_PEDIDO_E_COMPRADOR = `
  WITH RECURSIVE cadeia(actual, passos) AS (
      SELECT o.contact_id, 0 FROM platform.orders_mirror o WHERE o.tenant_id = $1 AND o.id = $2
      UNION ALL
      SELECT c.merged_into, k.passos + 1
        FROM cadeia k
        JOIN platform.contacts c ON c.tenant_id = $1 AND c.contact_id = k.actual
       WHERE c.merged_into IS NOT NULL AND k.passos < 8
    )
  SELECT o.id::text AS order_id, o.total_minor, o.paga_via, o.criado_at, o.paga_at,
         array(SELECT k.actual::text FROM cadeia k) AS contactos
    FROM platform.orders_mirror o
   WHERE o.tenant_id = $1 AND o.id = $2
`;

/**
 * A activação e o tecto por pedido do tenant: o menor entre os entitlements activos e o nível de confiança, que é o que ele
 * consegue cobrar. Só com o do plano, uma loja nova no plano pago nunca chegava aos 80 % da `burlaProvavel` (KAM-439).
 * O `least` ignora o `NULL` de quem não tem nível.
 */
export const SQL_TENANT_E_TECTO = `
  SELECT t.primeira_activacao_at,
         least(
           (SELECT min((e.limites ->> 'valor_max_pedido_minor')::bigint)
              FROM platform.entitlements e
             WHERE e.tenant_id = $1 AND e.ativo AND e.limites ? 'valor_max_pedido_minor'),
           (SELECT n.tecto_pedido_minor FROM platform.trust_level n WHERE n.tenant_id = $1)) AS tecto
    FROM platform.tenants t
   WHERE t.id = $1
`;

/** Os pedidos pagos por confirmação manual desde um instante. */
export const SQL_PEDIDOS_MANUAIS = `
  SELECT id::text AS order_id, total_minor, criado_at, paga_at
    FROM platform.orders_mirror
   WHERE tenant_id = $1 AND paga_via = 'manual_auditado' AND paga_at IS NOT NULL
     AND criado_at >= $2
   ORDER BY criado_at, id
`;

/**
 * As queixas e disputas da janela, com o contacto de quem as fez: o
 * `query.handoff` de motivo `reclamacao_grave` (o contacto é o da conversa do
 * agregado) e cada passagem de uma encomenda a `em_disputa`. Mais os
 * compradores pagos do tenant, que são os únicos cujas queixas contam.
 *
 * **Sem a conversa de teste** (KAM-202, decisão do fundador de 2026-11-20): uma
 * queixa na conversa do «teste» da activação é o dono a experimentar a loja.
 */
export const SQL_QUEIXAS = `
  SELECT cv.contact_id::text AS contact_id, l.ocorrido_em AS em
    FROM platform.events_log l
    JOIN platform.conversations cv ON cv.tenant_id = l.tenant_id AND cv.id::text = l.agregado_id
   WHERE l.tenant_id = $1 AND l.tipo = 'query.handoff' AND l.ocorrido_em >= $2
     AND NOT cv.is_test
     AND l.envelope -> 'payload' ->> 'motivo' = 'reclamacao_grave'
  UNION ALL
  SELECT o.contact_id::text AS contact_id, s.em
    FROM platform.order_state_log s
    JOIN platform.orders_mirror o ON o.tenant_id = s.tenant_id AND o.id = s.order_id
   WHERE s.tenant_id = $1 AND s.para = 'em_disputa' AND s.em >= $2
`;

export const SQL_COMPRADORES_PAGOS = `
  SELECT DISTINCT contact_id::text AS contact_id
    FROM platform.orders_mirror
   WHERE tenant_id = $1 AND paga_at IS NOT NULL
`;

// ------------------------------------------------------------- varreduras (lote)

/**
 * Encomendas `paga` sem entrega há mais de N dias, de todos os tenants, **que
 * ainda não têm o sinal**: sem isso as já sinalizadas ocupavam a cabeça do
 * `LIMIT` para sempre, e as novas nunca chegavam a ser lidas (achado 11). A
 * foto repetida, pela mesma razão.
 */
export const SQL_NAO_ENTREGUES = `
  SELECT o.tenant_id::text AS tenant_id, o.id::text AS order_id, o.paga_at
    FROM platform.orders_mirror o
   WHERE o.estado = 'paga' AND o.entregue_at IS NULL AND o.paga_at < $1
     AND NOT EXISTS (SELECT 1 FROM platform.ts_signal s
                      WHERE s.tenant_id = o.tenant_id AND s.tipo = 'nao_entrega'
                        AND s.ref_evento = o.id)
   ORDER BY o.paga_at, o.id
   LIMIT 1000
`;

/**
 * As fotos de um tenant cujo *phash* coincide **exactamente** com o de outro
 * tenant — a correlação entre tenants que o bloco manda fazer só por papel
 * auditado e só como sinal. Devolve a ingestão **deste** tenant e quantas
 * alheias coincidem; nunca qual nem de quem. «Repetido» é o *phash* igual, a
 * mesma leitura do critério 2 do KAM-049.
 */
export const SQL_FOTOS_REPETIDAS = `
  SELECT a.tenant_id::text AS tenant_id, a.id::text AS ingestao_id, count(*)::int AS contagem
    FROM platform.catalog_ingestions a
    JOIN platform.catalog_ingestions b ON b.phash = a.phash AND b.tenant_id <> a.tenant_id
   WHERE a.phash IS NOT NULL
     AND NOT EXISTS (SELECT 1 FROM platform.ts_signal s
                      WHERE s.tenant_id = a.tenant_id AND s.tipo = 'foto_repetida'
                        AND s.ref_evento = a.id)
   GROUP BY a.tenant_id, a.id
   ORDER BY a.tenant_id, a.id
   LIMIT 1000
`;

/**
 * As ofertas que a varredura do preço anómalo lê (KAM-209): as publicadas, com
 * preço (`fixo` ou `a_partir_de`) e com categoria, **de todos os tenants** — é o
 * `kamba_batch`, o papel auditado que atravessa tenants, quem a corre. **Todas
 * se avaliam; só as de preço fixo são referência** (decisão do fundador de
 * 2026-11-21: a mediana das ofertas publicadas de preço fixo, da mesma moeda e
 * categoria, de **outros** tenants). Um `a_partir_de` diz o mínimo, e comparado
 * com a mediana diz o mesmo que um fixo; como referência puxava-a para baixo. O
 * `sob_consulta` não tem preço, e não se avalia. Quais categorias não se
 * avaliam (a `outra`) e quem é referência decide-o o código (`./precos.ts`), e
 * não esta consulta: uma fonte.
 *
 * Um produto com variantes (KAM-389) conta uma vez, com o preço mais baixo das combinações: cem combinações
 * não podem ser cem referências da categoria.
 *
 * Sem `LIMIT`, e é deliberado: a mediana de uma categoria precisa de todas as
 * ofertas dela, e um corte punha a referência a depender da ordem.
 * shortcut: a volta lê o catálogo publicado inteiro para a memória do processo
 * de lote e, por oferta, percorre as referências da categoria (O(n²) por
 * categoria); revê-se quando uma categoria passar de ~10 mil ofertas
 * publicadas, passando a mediana para a base (`percentile_disc` por categoria,
 * moeda e tenant excluído).
 */
export const SQL_OFERTAS_COM_PRECO = `
  SELECT o.tenant_id::text AS tenant_id, o.sku, o.categoria, o.currency, coalesce(r.preco_tipo, o.preco_tipo) AS preco_tipo,
         coalesce(r.preco_minor, o.preco_minor)::text AS preco_minor
    FROM platform.offer_terms o
    LEFT JOIN LATERAL (
         SELECT v.* FROM platform.resumo_das_variantes(o.tenant_id, o.sku) v WHERE o.eixos IS NOT NULL) r ON true
   WHERE o.estado = 'publicado' AND o.deleted_at IS NULL AND o.variante_de IS NULL
     AND coalesce(r.preco_tipo, o.preco_tipo) IN ('fixo', 'a_partir_de') AND o.categoria IS NOT NULL
   ORDER BY o.categoria, o.currency, o.tenant_id, o.sku
`;

/**
 * Quantas ofertas publicadas não têm categoria (KAM-209). São as que já
 * estavam publicadas antes da revisão `0088`: a guarda vale só na publicação,
 * e estas ficam nulas e não se avaliam (decisão do fundador de 2026-11-21). A
 * varredura conta-as, para que o que fica por avaliar se veja.
 */
export const SQL_OFERTAS_SEM_CATEGORIA = `
  SELECT count(*)::int AS n
    FROM platform.offer_terms
   WHERE estado = 'publicado' AND deleted_at IS NULL AND categoria IS NULL AND variante_de IS NULL
`;

/**
 * Das chaves de janela pedidas (`$1`, uma por loja com SKUs anómalos), as que já
 * têm o seu `preco_anomalo`: a volta não grava duas vezes a mesma loja na mesma
 * janela, nem a devolve à escada.
 */
export const SQL_PRECOS_JA_SINALIZADOS = `
  SELECT ref_evento::text AS ref_evento
    FROM platform.ts_signal
   WHERE tipo = 'preco_anomalo' AND ref_evento = ANY($1::uuid[])
`;

/**
 * A correlação entre tenants por comprador (KAM-208): por tenant, quantos
 * compradores (contacto de encomenda paga ou entregue nos últimos 30 dias)
 * compram também noutro tenant **do mesmo dono**, pelo pseudónimo sem tenant
 * visto nos últimos 90. A função é `SECURITY DEFINER` e devolve **só** o
 * tenant e a contagem — nunca o pseudónimo nem o outro tenant (revisão
 * `0087`); o `kamba_batch` não tem `SELECT` na tabela do pseudónimo, só o
 * `EXECUTE` dela. As janelas são da função, e não daqui. **A lista de tenants
 * é a de todos, sempre**: com um subconjunto a função dizia se dois tenants
 * têm o mesmo dono (o limite está escrito na revisão).
 */
export const SQL_COMPRADORES_NOUTRA_LOJA_DO_DONO = `
  SELECT r.tenant_id::text AS tenant_id, r.contagem
    FROM platform.ts_compradores_noutra_loja_do_dono(
           (SELECT coalesce(array_agg(t.id ORDER BY t.id), '{}'::uuid[]) FROM platform.tenants t)) AS r
   ORDER BY r.tenant_id
`;

/**
 * A retenção do pseudónimo sem tenant (KAM-208, D4): apaga os vistos antes de
 * `$1`, em todos os tenants, e devolve quantos.
 */
export const SQL_PURGAR_PSEUDONIMOS = `
  SELECT platform.contact_xtenant_purgar(
           (SELECT coalesce(array_agg(t.id ORDER BY t.id), '{}'::uuid[]) FROM platform.tenants t),
           $1) AS apagados
`;

/** A chave dos casos das vendas por marcar. A `v_limitacoes_por_decidir` da revisão `0163` procura-os por ela. */
export const CHAVE_DAS_VENDAS = "entregas.";

/**
 * As lojas que as vendas pagas por dar por entregues limitavam até ao KAM-529 (`$1` agora, `$2` o peso, `$3` a
 * meia-vida, `$4` o limiar), com os sinais que ninguém viu: nem estão num caso destes, nem são de antes de um recurso
 * aceite. Fora as que já estão limitadas, e as que tiveram um caso nos últimos `$5` dias: uma loja que nunca marca
 * abria um por semana.
 */
export const SQL_VENDAS_POR_MARCAR_SEM_CASO = `
  SELECT s.tenant_id::text AS tenant_id, array_agg(s.id::text ORDER BY s.ocorrido_em, s.id) AS sinais
    FROM platform.ts_signal s
   WHERE s.tipo = 'nao_entrega'
     AND NOT EXISTS (SELECT 1 FROM platform.review_case c
                      WHERE c.tenant_id = s.tenant_id AND c.tipo = 'trust'
                        AND starts_with(c.motivo_codigo, 'sancao_limitacao:${CHAVE_DAS_VENDAS}')
                        AND (c.criado_at > $1::timestamptz - make_interval(days => $5::int)
                             OR c.evidencias @> jsonb_build_array(jsonb_build_object('tipo', 'ts_signal', 'ref', s.id::text))))
     AND NOT EXISTS (SELECT 1 FROM platform.ts_sanction d
                      WHERE d.tenant_id = s.tenant_id AND d.recurso_estado = 'provido' AND d.em >= s.ocorrido_em)
     AND NOT EXISTS (SELECT 1 FROM platform.ts_sanction v
                      WHERE v.tenant_id = s.tenant_id AND v.recurso_de IS NULL AND v.passo <> 'aviso'
                        AND NOT EXISTS (SELECT 1 FROM platform.ts_sanction d
                                         WHERE d.tenant_id = v.tenant_id AND d.recurso_de = v.id
                                           AND d.recurso_estado = 'provido'))
   GROUP BY s.tenant_id
  HAVING floor(sum($2::float8 * power(0.5, greatest(0, extract(epoch FROM $1::timestamptz - s.ocorrido_em)) / 86400 / $3::float8))) >= $4::float8
   ORDER BY min(s.ocorrido_em), s.tenant_id
   LIMIT 500
`;

/**
 * Os sinais `mudanca_de_conta` que ainda não têm caso `trust` (KAM-200,
 * critério 5). Os sinais nascem nos *triggers* da revisão `0067`, sobre a
 * `payment_accounts` e o `tenants.nif`; o caso abre-o a varredura, pela fila. A
 * chave do caso leva o sinal (`sancao_suspensao:conta.<id>`), e é ela que faz
 * esta pergunta e a abertura idempotentes: um sinal com caso não volta à cabeça
 * do `LIMIT` (a lição do achado 11 do KAM-097).
 */
export const SQL_MUDANCAS_DE_CONTA_SEM_CASO = `
  SELECT s.id::text AS id, s.tenant_id::text AS tenant_id, s.ref_evento::text AS ref_evento,
         s.ocorrido_em
    FROM platform.ts_signal s
   WHERE s.tipo = 'mudanca_de_conta'
     AND NOT EXISTS (SELECT 1 FROM platform.review_case c
                      WHERE c.tenant_id = s.tenant_id AND c.tipo = 'trust'
                        AND c.motivo_codigo = concat('sancao_suspensao:conta.', s.id::text))
   ORDER BY s.ocorrido_em, s.id
   LIMIT 500
`;

/**
 * As mudanças de conta que o dono confirmou (KAM-504) e que ainda não estão em
 * nenhum caso `trust`, com o caso da loja a que se juntam, se houver. Diz se um
 * sinal já está num caso a **evidência** dele, e não a chave: um caso junta
 * várias mudanças.
 *
 * Só se juntam a um caso que **ninguém abriu**: ver um caso passa-o a
 * `em_analise`, e juntar-lhe uma mudança depois disso deixava decidir sem a ter
 * visto. Nesse caso abre-se outro, a que as seguintes se juntam.
 */
export const SQL_CONTAS_CONFIRMADAS_SEM_CASO = `
  SELECT s.id::text AS id, s.tenant_id::text AS tenant_id, s.ocorrido_em,
         coalesce((s.detalhe ->> 'primeira_conta')::boolean, false) AS primeira,
         (SELECT c.motivo_codigo FROM platform.review_case c
           WHERE c.tenant_id = s.tenant_id AND c.tipo = 'trust'
             AND starts_with(c.motivo_codigo, 'sancao_suspensao:conta_confirmada.')
             AND c.estado IN ('em_triagem_automatica', 'aberto')
           ORDER BY c.criado_at DESC, c.id LIMIT 1) AS caso
    FROM platform.ts_signal s
   WHERE s.tipo = 'mudanca_de_conta_confirmada'
     AND NOT EXISTS (SELECT 1 FROM platform.review_case c
                      WHERE c.tenant_id = s.tenant_id AND c.tipo = 'trust'
                        AND c.evidencias @> jsonb_build_array(
                              jsonb_build_object('tipo', 'ts_signal', 'ref', s.id::text)))
   ORDER BY s.ocorrido_em, s.id
   LIMIT 500
`;

/** As mudanças confirmadas que já estão num caso, para o motivo as dizer todas. */
export const SQL_CONTAS_CONFIRMADAS_DO_CASO = `
  SELECT s.id::text AS id, s.ocorrido_em,
         coalesce((s.detalhe ->> 'primeira_conta')::boolean, false) AS primeira
    FROM platform.review_case c
    JOIN platform.ts_signal s
      ON s.tenant_id = c.tenant_id AND s.tipo = 'mudanca_de_conta_confirmada'
     AND c.evidencias @> jsonb_build_array(jsonb_build_object('tipo', 'ts_signal', 'ref', s.id::text))
   WHERE c.tenant_id = $1 AND c.tipo = 'trust' AND c.motivo_codigo = $2
   ORDER BY s.ocorrido_em, s.id
`;

// ------------------------------------------------------------------ adaptadores

type Linha = Record<string, unknown>;

function data(v: unknown): Date {
  return v instanceof Date ? v : new Date(String(v));
}

function textoOuNulo(v: unknown): string | null {
  return v === null || v === undefined ? null : String(v);
}

/** Os modos de leitura: o do consumidor (colunas restritas) e o do lote. */
export type ModoDoRepositorio = "app" | "lote";

export class RepositorioDeTrustSql implements RepositorioDeTrust {
  readonly #bd: ClienteSql;
  readonly #modo: ModoDoRepositorio;

  constructor(bd: ClienteSql, modo: ModoDoRepositorio) {
    this.#bd = bd;
    this.#modo = modo;
  }

  async gravarSinal(s: SinalNovo): Promise<{ readonly sinal: SinalGravado; readonly repetido: boolean }> {
    const severidade = SEVERIDADE_DO_TIPO[s.tipo];
    const r = await this.#bd.query(SQL_GRAVAR_SINAL, [
      s.tenantId,
      s.tipo,
      severidade,
      s.refEvento,
      JSON.stringify(s.detalhe),
      s.ocorridoEm,
    ]);
    const nova = r.rows[0];
    if (nova !== undefined) return { sinal: { ...s, id: String(nova["id"]), severidade }, repetido: false };
    const e = (await this.#bd.query(SQL_SINAL_POR_CHAVE, [s.tenantId, s.tipo, s.refEvento])).rows[0];
    if (e === undefined) throw new Error("ts_signal: conflito sem linha");
    return { sinal: { ...s, id: String(e["id"]), severidade, ocorridoEm: data(e["ocorrido_em"]) }, repetido: true };
  }

  async sinaisDoTenant(tenantId: string): Promise<readonly SinalGravado[]> {
    const r = await this.#bd.query(SQL_SINAIS_DO_TENANT, [tenantId]);
    return r.rows.map((l: Linha) => ({
      id: String(l["id"]),
      tenantId,
      tipo: l["tipo"] as TipoDeSinal,
      severidade: l["severidade"] as Severidade,
      refEvento: String(l["ref_evento"]),
      detalhe: {},
      ocorridoEm: data(l["ocorrido_em"]),
    }));
  }

  async gravarSancao(s: SancaoNova): Promise<{ readonly sancao: SancaoGravada; readonly repetido: boolean }> {
    const r = await this.#bd.query(SQL_GRAVAR_SANCAO, [
      s.tenantId,
      s.chave,
      s.passo,
      s.origem,
      s.motivoInterno,
      s.motivoPublico,
      s.autor,
      s.regra,
      JSON.stringify(s.sinais),
      s.casoId,
      s.justificacaoDoSalto,
      s.recursoDe,
      s.recursoEstado,
    ]);
    const nova = r.rows[0];
    if (nova !== undefined) return { sancao: { ...s, id: String(nova["id"]), em: data(nova["em"]) }, repetido: false };
    const e = (await this.sancoesDoTenant(s.tenantId)).find((x) => x.chave === s.chave);
    if (e === undefined) throw new Error("ts_sanction: conflito sem linha");
    return { sancao: e, repetido: true };
  }

  async sancoesDoTenant(tenantId: string): Promise<readonly SancaoGravada[]> {
    const lote = this.#modo === "lote";
    const r = await this.#bd.query(lote ? SQL_SANCOES_DO_TENANT_LOTE : SQL_SANCOES_DO_TENANT_APP, [tenantId]);
    return r.rows.map((l: Linha) => sancaoDaLinha(l, lote));
  }

  /** Para o `fecharEncerramentos`. Só no modo do lote. */
  async encerramentosPorFechar(ate: Date): Promise<readonly SancaoGravada[]> {
    if (this.#modo !== "lote") throw new Error("so o lote fecha encerramentos");
    return (await this.#bd.query(SQL_ENCERRAMENTOS_POR_FECHAR, [ate])).rows.map((l: Linha) => sancaoDaLinha(l, true));
  }

  /** A independência de um pedido (KAM-096). `consumer` é o nome deste consumidor. */
  async independencia(tenantId: string, orderId: string, consumer: string): Promise<Independencia> {
    const l = (await this.#bd.query(SQL_INDEPENDENCIA, [tenantId, orderId, consumer])).rows[0];
    if (l === undefined || l["avaliado"] !== true) return "por_avaliar";
    return l["auto"] === true ? "nao_independente" : "independente";
  }
}

function sancaoDaLinha(l: Linha, lote: boolean): SancaoGravada {
  const sinais = lote && Array.isArray(l["sinais"]) ? (l["sinais"] as unknown[]).map(String) : [];
  return {
    id: String(l["id"]),
    tenantId: String(l["tenant_id"]),
    chave: String(l["chave"]),
    passo: l["passo"] as Passo,
    origem: l["origem"] as Origem,
    motivoInterno: lote ? String(l["motivo_interno"]) : "",
    motivoPublico: l["motivo_publico"] as MotivoPublicoDaSancao,
    autor: lote ? String(l["autor"]) : "",
    regra: lote ? textoOuNulo(l["regra"]) : null,
    sinais,
    casoId: lote ? textoOuNulo(l["case_id"]) : null,
    justificacaoDoSalto: lote ? textoOuNulo(l["justificacao_salto"]) : null,
    recursoDe: textoOuNulo(l["recurso_de"]),
    recursoEstado: textoOuNulo(l["recurso_estado"]) as DesfechoDoRecurso | null,
    em: data(l["em"]),
  };
}

/** A transição veio de um estado que quem a pediu não aceitava: desfaz-se. */
export class TransicaoDeOutroEstadoError extends Error {
  override readonly name = "TransicaoDeOutroEstadoError";
}

/**
 * O estado do tenant pelo `kamba_batch`, **pela porta do KAM-092** (critério 8
 * do KAM-200). Até aqui era um `UPDATE` directo, sem `tenant_state_log` nem
 * evento: uma suspensão de T&S não chegava ao IDX nem ao CHR, e a régua de
 * cobrança não a distinguia da sua.
 *
 * Cada transição é uma transacção numa ligação dedicada, sob o `app.tenant_id`
 * do tenant (o `transition_tenant` recusa `42501` fora dele): a leitura do
 * estado, a porta, a confirmação de onde veio, e o evento. Se o evento falhar,
 * a transição desfaz-se com ele.
 */
export class EstadoDosTenantsSql implements EstadoDosTenants {
  readonly #c: ConjuntoSql;
  constructor(conjunto: ConjuntoSql) {
    this.#c = conjunto;
  }

  async estado(tenantId: string): Promise<string | null> {
    const l = (await this.#c.query(SQL_ESTADO_DO_TENANT, [tenantId])).rows[0];
    return l === undefined ? null : String(l["estado"]);
  }

  async transitar(tenantId: string, de: readonly string[], para: string, actor: string): Promise<boolean> {
    const evento = EVENTO_DA_TRANSICAO[para];
    if (evento === undefined) throw new RangeError(`transicao de trust para ${para} nao existe`);
    const ligacao = await this.#c.connect();
    let estragada: Error | undefined;
    try {
      return await comTenant(ligacao, tenantId, async () => {
        const actual = (await ligacao.query(SQL_ESTADO_DO_TENANT, [tenantId])).rows[0]?.["estado"];
        if (actual === undefined || !de.includes(String(actual))) return false;
        if (para === "ativo") {
          const l = (await ligacao.query(SQL_TRUST_SUSPENSAO_E_DO_TRUST, [tenantId, MOTIVO_DO_TRUST])).rows[0];
          if (l?.["do_trust"] !== true) return false;
        }
        const motivo = para === "ativo" ? MOTIVO_DO_RECURSO_PROVIDO : MOTIVO_DO_TRUST;
        const t = await ligacao.query(SQL_TRUST_TRANSITAR, [tenantId, para, motivo, actor]);
        if (t.rows[0]?.["mudou"] !== true) return false;
        const veio = String((await ligacao.query(SQL_TRUST_DE_ONDE_VEIO, [tenantId])).rows[0]?.["de"]);
        if (!de.includes(veio)) throw new TransicaoDeOutroEstadoError(`o tenant passou a ${para} de ${veio}`);
        await ligacao.query(SQL_TRUST_EMITIR, [evento.tipo, tenantId, JSON.stringify(evento.payload)]);
        return true;
      });
    } catch (erro) {
      // O `comTenant` engole uma falha do `ROLLBACK`: a ligação devolve-se com o
      // erro, e o `pg` descarta-a (o padrão do `OnboardingsSql.aprovar`).
      estragada = erro instanceof Error ? erro : new Error("transicao do tenant falhou");
      throw erro;
    } finally {
      ligacao.release(estragada);
    }
  }
}
