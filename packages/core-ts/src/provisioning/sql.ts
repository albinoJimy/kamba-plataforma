/**
 * O que a saga lê e escreve na base, como `kamba_batch` (KAM-530).
 *
 * **O `kamba_batch` e não o `kamba_app`**: a fila de casos atravessa lojas, a linha da loja ainda não
 * existe quando se começa, e o `kamba_app` não escreve os direitos, não altera a linha da loja nem apaga a
 * conta de atendimento. Por não ter RLS, abrir um passo amarra o `tenant_id` do caso; marcar e ler vão pelo
 * `onboarding_id`, de um passo que já se abriu.
 *
 * O cliente é **uma ligação**, e não um conjunto: é a mesma que segura a tranca do caso.
 */

import { comTenant } from "../tenant_guard/index.ts";
import type {
  ArmazemDePassos,
  Caso,
  ClienteSql,
  Entitlements,
  Espera,
  LinhaDePasso,
  Passo,
} from "./contrato.ts";
import { DIREITOS_DO_PLANO } from "./planos.ts";

const LINHA = "onboarding_id::text, tenant_id::text, step, status, attempt, external_id, error_code";

/** Abre ou reabre o passo e conta a tentativa; um passo desfeito começa do princípio. Não devolve linha se ela for de outra loja. */
export const SQL_ABRIR_PASSO = `
  INSERT INTO platform.provisioning_step AS p (onboarding_id, tenant_id, step, status, attempt)
  VALUES ($1, $2, $3, 'em_curso', 1)
  ON CONFLICT (onboarding_id, step) DO UPDATE
     SET status = 'em_curso', attempt = CASE p.status WHEN 'compensado' THEN 1 ELSE p.attempt + 1 END, error_code = NULL, atualizado_at = now()
   WHERE p.tenant_id = EXCLUDED.tenant_id
  RETURNING ${LINHA}`;

export const SQL_MARCAR_PASSO = `
  UPDATE platform.provisioning_step
     SET status = $3, external_id = coalesce($4, external_id), error_code = $5, status_de_espera = $6,
         attempt = coalesce($7, attempt), atualizado_at = now()
   WHERE onboarding_id = $1 AND step = $2
  RETURNING onboarding_id::text AS id`;

export const SQL_PASSOS_DO_CASO = `SELECT ${LINHA} FROM platform.provisioning_step WHERE onboarding_id = $1`;

export const SQL_GARANTIR_DIREITO = `
  INSERT INTO platform.entitlements (tenant_id, modulo, limites, ativo) VALUES ($1, $2, $3::jsonb, true)
  ON CONFLICT (tenant_id, modulo) DO UPDATE SET limites = EXCLUDED.limites, ativo = true`;

export const SQL_DESACTIVAR_DIREITOS = "UPDATE platform.entitlements SET ativo = false WHERE tenant_id = $1";

export class ArmazemSql implements ArmazemDePassos {
  readonly #bd: ClienteSql;

  constructor(bd: ClienteSql) {
    this.#bd = bd;
  }

  async abrir(caso: Caso, passo: Passo): Promise<LinhaDePasso> {
    const { rows } = await this.#bd.query<LinhaDePasso>(SQL_ABRIR_PASSO, [caso.onboardingId, caso.tenantId, passo]);
    if (rows[0] === undefined) throw new Error("passo_de_outra_loja");
    return rows[0];
  }

  marcarConcluido(onboardingId: string, passo: Passo, externalId: string | null): Promise<void> {
    return this.#marcar(onboardingId, passo, "concluido", { externalId });
  }

  marcarFalhado(onboardingId: string, passo: Passo, codigo: string): Promise<void> {
    return this.#marcar(onboardingId, passo, "falhado", { codigo });
  }

  marcarEscalado(onboardingId: string, passo: Passo, codigo: string): Promise<void> {
    return this.#marcar(onboardingId, passo, "escalado", { codigo });
  }

  marcarCompensado(onboardingId: string, passo: Passo): Promise<void> {
    return this.#marcar(onboardingId, passo, "compensado", {});
  }

  marcarEspera(onboardingId: string, passo: Passo, espera: Espera): Promise<void> {
    return this.#marcar(onboardingId, passo, "em_curso", { espera, tentativa: 0 });
  }

  async passosDoCaso(onboardingId: string): Promise<readonly LinhaDePasso[]> {
    return (await this.#bd.query<LinhaDePasso>(SQL_PASSOS_DO_CASO, [onboardingId])).rows;
  }

  async passo(onboardingId: string, passo: Passo): Promise<LinhaDePasso | null> {
    return (await this.passosDoCaso(onboardingId)).find((l) => l.step === passo) ?? null;
  }

  async #marcar(
    onboardingId: string,
    passo: Passo,
    estado: LinhaDePasso["status"],
    o: { externalId?: string | null; codigo?: string; espera?: Espera; tentativa?: number },
  ): Promise<void> {
    const { rows } = await this.#bd.query(SQL_MARCAR_PASSO, [
      onboardingId, passo, estado, o.externalId ?? null, o.codigo ?? null, o.espera ?? null, o.tentativa ?? null,
    ]);
    if (rows.length === 0) throw new Error("passo_por_abrir");
  }
}

/** Os direitos do plano da loja, do `planos.ts`. */
export class EntitlementsSql implements Entitlements {
  readonly #bd: ClienteSql;

  constructor(bd: ClienteSql) {
    this.#bd = bd;
  }

  async garantir(tenantId: string, plano: string): Promise<readonly string[]> {
    const modulos = Object.entries(DIREITOS_DO_PLANO[plano] ?? {});
    if (modulos.length === 0) throw new Error("plano_sem_direitos");
    await comTenant(this.#bd, tenantId, async () => {
      for (const [modulo, limites] of modulos) {
        await this.#bd.query(SQL_GARANTIR_DIREITO, [tenantId, modulo, JSON.stringify(limites)]);
      }
    });
    return modulos.map(([modulo]) => modulo);
  }

  async desactivar(tenantId: string): Promise<void> {
    await comTenant(this.#bd, tenantId, () => this.#bd.query(SQL_DESACTIVAR_DIREITOS, [tenantId]));
  }
}
