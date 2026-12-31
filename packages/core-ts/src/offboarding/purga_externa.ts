/**
 * O resto da purga, deste lado (KAM-332, critério 6): a conta do Chatwoot e os
 * trabalhos da fila com o tenant, no D30, **antes** da purga do lado dos dados.
 *
 * ```text
 * D30, revogação concluída     a conta lê-se da `handoff_accounts`, apaga-se pela
 *                              Platform API; os trabalhos do tenant saem da Valkey;
 *                              uma linha no `purge_log` por unidade
 * a purga Python               só apaga a `handoff_accounts` com as duas em `ok`
 * ```
 *
 * ## Porque deste lado
 *
 * O `chatwoot_platform_token` e a `KAMBA_QUEUE_URL` estão no `onboarding-lote`, e
 * não no `offboarding-dados`. E a conta lê-se da `handoff_accounts`, que a purga
 * apaga: por isso a purga **espera** por estas linhas (`purga.py`, a unidade da
 * `handoff_accounts`), e sem elas, ou com uma em `falhou`, não apaga a tabela nem
 * conclui a fase.
 *
 * ## Disputa aberta: nada sai
 *
 * A pergunta é a da purga (`retencao/hold.py` e a encomenda `em_disputa`): com um
 * *hold* activo, de tenant ou de contacto, ou uma encomenda em disputa, este passo
 * não chama ninguém nem escreve nada, e a purga suspende-se a seguir, pela sua
 * própria pergunta. Apagar a conta era destruir as conversas que a disputa guarda.
 *
 * ## Idempotente
 *
 * Cada unidade corre enquanto a última linha dela não for `ok`: uma segunda volta
 * não chama nada nem escreve outra linha. Uma conta que já não existe conta como
 * apagada (o 404 com a sonda, no adaptador). Uma falha que persiste escreve
 * `falhou` **uma vez**, e não a cada volta: o `purge_log` é *append-only*, e a
 * fase parada dá o alerta. Duas corridas do mesmo tenant não correm juntas: o
 * trinco é o da purga Python, e por isso também não corre ao mesmo tempo que ela.
 *
 * **Nada do tenant nem da conta sai no resultado** — só o desfecho.
 */

import { randomUUID } from "node:crypto";

import { comBatch } from "../tenant_guard/index.ts";
import type { ClienteSql } from "./encerramento.ts";

/** A unidade do Chatwoot no `purge_log`, na forma `<esquema>.<nome>` do `purge_log_tabela_ck`. */
export const UNIDADE_DO_CHATWOOT = "chatwoot.conta";
/** A unidade da fila no `purge_log`. */
export const UNIDADE_DA_FILA = "valkey.trabalhos";
export const UNIDADES_DA_PURGA_EXTERNA = [UNIDADE_DO_CHATWOOT, UNIDADE_DA_FILA] as const;
export type UnidadeDaPurgaExterna = (typeof UNIDADES_DA_PURGA_EXTERNA)[number];

/**
 * A classe e a versão da política com que a purga escreve o `purge_log`: as do
 * `kamba_core.retencao.politica`. Um ensaio do `py-core` confronta-as com estas.
 */
export const CLASSE_DA_PURGA = "relacao";
export const VERSAO_DA_POLITICA_DA_PURGA = "2026-12-28.2";

/** As portas de fora: a Platform API do Chatwoot e a fila. */
export interface PortasDaPurgaExterna {
  /** `inexistente` só com a base confirmada como um Chatwoot (ver `ArquivoDoChatwoot.apagarConta`). */
  readonly chatwoot: {
    apagarConta(accountId: number): Promise<"apagada" | "inexistente">;
    /** Levanta se a conta ainda lá estiver: o `apagarConta` só diz que o pedido ficou na fila do Chatwoot. */
    esperarQueDesapareca(accountId: number): Promise<void>;
  };
  /** Remove os trabalhos com o tenant, e devolve quantos. Levanta se algum ficou. */
  readonly fila: { removerDoTenant(tenantId: string): Promise<number> };
  /**
   * Os segredos do atendimento da loja no cofre (KAM-448): apagam-se com a conta,
   * na mesma unidade, que só fica `ok` com os dois feitos. Mesmo sem linha: uma
   * ligação que parou a meio deixa segredos sem ela.
   */
  readonly segredos: { apagarDoTenant(tenantId: string, temConta: boolean): Promise<void> };
}

/**
 * Os tenants cujo passo pode correr: o pedido vivo, a revogação concluída, a
 * purga por fazer e com o D30 passado — as condições da purga Python —, e alguma
 * das duas unidades ainda sem `ok`. Sem `LIMIT`, pela razão do `SQL_FASES_POR_CORRER`.
 */
export const SQL_PURGAS_EXTERNAS_POR_CORRER = `
  SELECT o.tenant_id::text AS tenant_id
    FROM platform.offboarding_run o
    JOIN platform.offboarding_run v
      ON v.tenant_id = o.tenant_id AND v.fase = 'verificacao'
    JOIN platform.offboarding_run r
      ON r.tenant_id = o.tenant_id AND r.fase = 'revogacao'
   WHERE v.estado = 'concluida'
     AND NOT (v.resultado ? 'cancelado_at')
     AND r.estado = 'concluida'
     AND o.fase = 'purga'
     AND o.estado IN ('pendente', 'em_curso')
     AND o.prazo_at <= $1
     AND (SELECT count(*) FROM (
            SELECT DISTINCT ON (p.tabela) p.resultado
              FROM platform.purge_log p
             WHERE p.tenant_id = o.tenant_id AND p.tabela = ANY($2::text[])
             ORDER BY p.tabela, p.iniciado_at DESC, p.registado_at DESC) u
          WHERE u.resultado = 'ok') < cardinality($2::text[])
   ORDER BY o.prazo_at, o.tenant_id
`;

/** A última linha de cada unidade deste passo, para o tenant. A purga Python lê a mesma. */
export const SQL_ULTIMAS_DAS_UNIDADES = `
  SELECT DISTINCT ON (tabela) tabela, resultado
    FROM platform.purge_log
   WHERE tenant_id = $1 AND tabela = ANY($2::text[])
   ORDER BY tabela, iniciado_at DESC, registado_at DESC
`;

/** A disputa da purga: um *hold* activo do tenant (de tenant ou de contacto), ou uma encomenda em disputa. */
export const SQL_DISPUTA_DO_TENANT = `
  SELECT EXISTS (
           SELECT 1 FROM (
             SELECT DISTINCT ON (entity, entity_id) action
               FROM platform.audit_log
              WHERE tenant_id = $1
                AND action IN ('retention.hold_aplicado', 'retention.hold_levantado')
              ORDER BY entity, entity_id, id DESC) u
            WHERE u.action = 'retention.hold_aplicado')
      OR EXISTS (SELECT 1 FROM platform.orders_mirror WHERE tenant_id = $1 AND estado = 'em_disputa')
         AS disputa
`;

/** A conta do Chatwoot do tenant: a mesma linha do `SQL_CONTA` do HND. */
export const SQL_CONTA_DO_CHATWOOT = `
  SELECT account_id FROM platform.handoff_accounts WHERE tenant_id = $1 AND provedor = 'chatwoot'
`;

export const SQL_ESCREVER_NO_PURGE_LOG = `
  INSERT INTO platform.purge_log
         (execucao_id, classe, tabela, tenant_id, modo, resultado, motivo,
          linhas, objectos, janela_ate, politica_versao, iniciado_at)
  VALUES ($1::uuid, $2, $3, $4::uuid, 'efectiva', $5, $6, 0, $7, NULL, $8, $9)
`;

/** O trinco da purga Python (`SQL_TRANCAR` do `purga.py`): uma corrida de cada vez por tenant. */
export const SQL_TRANCAR_A_PURGA = `SELECT pg_try_advisory_lock(hashtextextended('offboarding_purga:' || $1, 0)) AS tomado`;
export const SQL_DESTRANCAR_A_PURGA = `SELECT pg_advisory_unlock(hashtextextended('offboarding_purga:' || $1, 0))`;

/** Duas corridas do mesmo tenant ao mesmo tempo, ou esta e a purga Python. */
export class PurgaEmCursoError extends Error {
  override readonly name = "PurgaEmCursoError";
  constructor() {
    super("ja ha uma corrida da purga deste tenant");
  }
}

/**
 * `concluida`: as duas unidades em `ok`. `suspensa`: disputa aberta, nada se fez.
 * `falhou`: uma unidade falhou, e a volta seguinte repete-a.
 */
export type DesfechoDaPurgaExterna = "concluida" | "suspensa" | "falhou";

export async function purgarExternas(
  bd: ClienteSql,
  o: { readonly tenantId: string; readonly portas: PortasDaPurgaExterna; readonly agora: Date },
): Promise<DesfechoDaPurgaExterna> {
  const { rows } = await bd.query(SQL_TRANCAR_A_PURGA, [o.tenantId]);
  if (rows[0]?.tomado !== true) throw new PurgaEmCursoError();
  try {
    return await correr(bd, o);
  } finally {
    await bd.query(SQL_DESTRANCAR_A_PURGA, [o.tenantId]);
  }
}

async function correr(
  bd: ClienteSql,
  o: { readonly tenantId: string; readonly portas: PortasDaPurgaExterna; readonly agora: Date },
): Promise<DesfechoDaPurgaExterna> {
  const unidades = [...UNIDADES_DA_PURGA_EXTERNA];
  const estado = await comBatch(bd, "offboarding_purga_externa", async () => {
    const disputa = (await bd.query(SQL_DISPUTA_DO_TENANT, [o.tenantId])).rows[0]?.disputa === true;
    const ultimas = (await bd.query(SQL_ULTIMAS_DAS_UNIDADES, [o.tenantId, unidades])).rows;
    return { disputa, ultima: new Map(ultimas.map((r) => [String(r.tabela), String(r.resultado)])) };
  });
  if (estado.disputa) return "suspensa";

  const execucaoId = randomUUID();
  let falhou = false;
  for (const unidade of unidades) {
    if (estado.ultima.get(unidade) === "ok") continue;
    let objectos: number | null;
    try {
      objectos = await (unidade === UNIDADE_DO_CHATWOOT ? apagarAConta(bd, o) : o.portas.fila.removerDoTenant(o.tenantId));
    } catch {
      objectos = null;
      falhou = true;
      if (estado.ultima.get(unidade) === "falhou") continue;
    }
    await comBatch(bd, "offboarding_purga_externa", () =>
      bd.query(SQL_ESCREVER_NO_PURGE_LOG, [
        execucaoId, CLASSE_DA_PURGA, unidade, o.tenantId,
        objectos === null ? "falhou" : "ok", objectos === null ? "erro" : null, objectos ?? 0,
        VERSAO_DA_POLITICA_DA_PURGA, o.agora,
      ]),
    );
  }
  return falhou ? "falhou" : "concluida";
}

/**
 * 1 com a conta apagada; 0 sem conta (um tenant que nunca passou a humano) ou com ela já ausente.
 *
 * **Só conta como apagada depois de desaparecer** (KAM-098). Uma conta com muitas conversas pode demorar mais do
 * que a espera: a unidade fica em `falhou`, a volta seguinte repete o pedido, e se a conta já tiver saído a linha
 * é `ok` com 0.
 */
async function apagarAConta(
  bd: ClienteSql,
  o: { readonly tenantId: string; readonly portas: PortasDaPurgaExterna },
): Promise<number> {
  const linha = (await bd.query(SQL_CONTA_DO_CHATWOOT, [o.tenantId])).rows[0];
  const conta = Number(linha?.account_id);
  const apagada = linha !== undefined && (await o.portas.chatwoot.apagarConta(conta)) === "apagada";
  if (apagada) await o.portas.chatwoot.esperarQueDesapareca(conta);
  await o.portas.segredos.apagarDoTenant(o.tenantId, linha !== undefined);
  return apagada ? 1 : 0;
}
