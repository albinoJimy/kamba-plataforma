/**
 * O `restrito` dos canais projectado no tenant (KAM-325, critério 3 do KAM-021).
 *
 * Um tenant `ativo` passa a `restrito` quando **todos** os seus canais vivos —
 * os que estão em `ativo` ou `restrito` — estão em `restrito`; um `restrito`
 * volta a `ativo` quando essa condição deixa de valer (um canal voltou a
 * `ativo`, ou o último restrito saiu de cena). Decisão do fundador de
 * 2026-12-09.
 *
 * ## Corre como `kamba_batch`, e é de propósito
 *
 * A revisão `0007` tirou o `UPDATE (estado)` ao `kamba_app` — «o sujeito da
 * condição não pode ser quem a retira» — e o `db/tests/test_privilegios.py`
 * prende-o. O *worker* de canal, que restringe o canal, não pode portanto
 * restringir o tenant; quem o faz é o lote, pela porta `transition_tenant` da
 * `0058`, que valida a aresta e deixa cada transição no `tenant_state_log`.
 *
 * ## Só `ativo` e `restrito`
 *
 * `onboarding`, `suspenso` e `encerrado` não se tocam: a lista só os lê para os
 * excluir, e a decisão repete-se por tenant com a linha trancada, pelo que um
 * tenant suspenso entre a listagem e a transição sai da segunda consulta sem
 * linha e não transita.
 *
 * shortcut: os canais não se trancam; um canal que mude a meio da volta deixa o
 * tenant certo só na volta seguinte (um intervalo do lote). Revê-se se a
 * recusa pelo estado do tenant precisar de ser síncrona com a do canal.
 */

import { comTenant, type ClienteSql as ClienteComTransaccao } from "../tenant_guard/index.ts";

/** O motivo no `tenant_state_log` de `ativo → restrito`. */
export const MOTIVO_CANAIS_RESTRITOS = "canais_restritos";
/** O motivo no `tenant_state_log` de `restrito → ativo`. */
export const MOTIVO_CANAIS_SEM_RESTRICAO = "canais_sem_restricao";
/** O actor no `tenant_state_log`, na forma do `kamba_batch:retencao` do KAM-071. */
export const ACTOR_DA_PROJECCAO = "kamba_batch:projeccao_restrito";

/** Verdadeiro quando o estado do tenant (`t`) não é o que os canais dizem. */
const DIVERGE = `
  (t.estado = 'restrito') IS DISTINCT FROM (
        EXISTS (SELECT 1 FROM platform.tenant_channels c
                 WHERE c.tenant_id = t.id AND c.estado = 'restrito')
    AND NOT EXISTS (SELECT 1 FROM platform.tenant_channels c
                     WHERE c.tenant_id = t.id AND c.estado = 'ativo'))
`;

/** Os tenants `ativo` ou `restrito` cujo estado diverge dos canais. */
export const SQL_PROJECCAO_POR_FAZER = `
  SELECT t.id::text AS tenant_id
    FROM platform.tenants t
   WHERE t.estado IN ('ativo', 'restrito') AND ${DIVERGE}
`;

/**
 * **O caso antes do tenant**, pela ordem do `transition_tenant` e do
 * `advance_case` da `0058`: trancar só o tenant invertia-a e dava `40P01`.
 * `$1` o tenant.
 */
export const SQL_PROJECCAO_TRANCAR_CASO = `
  SELECT 1 FROM platform.onboarding_case WHERE tenant_id = $1 FOR UPDATE
`;

/**
 * O destino de um tenant, com a linha trancada: zero linhas quando já não
 * diverge ou saiu de `ativo`/`restrito`. Sem a tranca, um tenant suspenso
 * entre a leitura e a porta ia de `suspenso` a `ativo`, que é aresta. `$1` o
 * tenant.
 */
export const SQL_PROJECCAO_DO_TENANT = `
  SELECT CASE t.estado WHEN 'ativo' THEN 'restrito' ELSE 'ativo' END AS para
    FROM platform.tenants t
   WHERE t.id = $1 AND t.estado IN ('ativo', 'restrito') AND ${DIVERGE}
     FOR UPDATE OF t
`;

/** `$1` o tenant, `$2` o destino, `$3` o motivo, `$4` o actor. */
export const SQL_PROJECCAO_TRANSITAR = `
  SELECT platform.transition_tenant($1, $2, $3, $4) AS mudou
`;

type Resultado = { readonly rows: readonly Record<string, unknown>[] };

/** Uma ligação do `kamba_batch`. */
export interface ClienteDoLote extends ClienteComTransaccao {
  query(sql: string, parametros?: readonly unknown[]): Promise<Resultado>;
}

/** O conjunto de ligações do `kamba_batch`: uma ligação por tenant. */
export interface ConjuntoDoLote extends ClienteDoLote {
  connect(): Promise<ClienteDoLote & { release(erro?: Error | boolean): void }>;
}

export type RelatorioDaProjeccao = {
  readonly restritos: readonly string[];
  readonly repostos: readonly string[];
  readonly falhas: readonly { readonly tenantId: string; readonly erro: string }[];
};

/** Uma volta: cada tenant na sua transacção; a falha de um não pára os outros. */
export async function projectarRestricao(lote: ConjuntoDoLote): Promise<RelatorioDaProjeccao> {
  const restritos: string[] = [];
  const repostos: string[] = [];
  const falhas: { tenantId: string; erro: string }[] = [];
  const { rows } = await lote.query(SQL_PROJECCAO_POR_FAZER);
  for (const linha of rows) {
    const tenantId = String(linha.tenant_id);
    let ligacao: Awaited<ReturnType<ConjuntoDoLote["connect"]>> | undefined;
    let estragada: Error | undefined;
    try {
      const c = (ligacao = await lote.connect());
      const para = await comTenant(c, tenantId, async () => {
        await c.query(SQL_PROJECCAO_TRANCAR_CASO, [tenantId]);
        const destino = (await c.query(SQL_PROJECCAO_DO_TENANT, [tenantId])).rows[0]?.para;
        if (destino !== "restrito" && destino !== "ativo") return null;
        const motivo = destino === "restrito" ? MOTIVO_CANAIS_RESTRITOS : MOTIVO_CANAIS_SEM_RESTRICAO;
        const t = await c.query(SQL_PROJECCAO_TRANSITAR, [tenantId, destino, motivo, ACTOR_DA_PROJECCAO]);
        return t.rows[0]?.mudou === true ? destino : null;
      });
      if (para === "restrito") restritos.push(tenantId);
      if (para === "ativo") repostos.push(tenantId);
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("projeccao do tenant falhou");
      falhas.push({ tenantId, erro: estragada.message });
    } finally {
      ligacao?.release(estragada);
    }
  }
  return { restritos, repostos, falhas };
}
