/**
 * As dependências reais do `sandbox.ts` (KAM-297): a base com o papel do
 * serviço e o contexto do tenant, a chave do ambiente do Pod e o `fetch` com o
 * prazo do facilitador. É a casca do comando, como o `server.ts` é a do
 * serviço; quem a usa é só o ponto de entrada do `sandbox.ts`, e só depois das
 * duas recusas.
 *
 * A ligação à base não abre aqui: o `Pool` do `pg` liga no primeiro pedido.
 */

import { Pool } from "pg";
import * as pagamentos from "@kamba/core-ts/pagamentos";
import { EnvSecretProvider } from "@kamba/core-ts/secrets";
import { comTenant } from "@kamba/core-ts/tenant_guard";

import { AMBIENTE_DAS_FLAGS, VARIAVEIS } from "./config.ts";
import type { TransaccaoDeTenant } from "./emissao.ts";
import type { DependenciasDaSandbox } from "./sandbox.ts";
import type { Sql } from "./worker.ts";

/** O prazo de cada pedido à *sandbox*, o mesmo do `server.ts` (*proposta*). */
export const PRAZO_DA_SANDBOX_MS = 10_000;

export function dependenciasReais(
  env: Readonly<Record<string, string | undefined>>,
  fechar: Array<() => Promise<void>>,
): DependenciasDaSandbox {
  const pool = new Pool({ connectionString: env[VARIAVEIS.base], application_name: "pay:sandbox" });
  fechar.push(() => pool.end());
  const transaccao: TransaccaoDeTenant = async (tenantId, trabalho) => {
    const cliente = await pool.connect();
    try {
      return await comTenant(cliente, tenantId, () => trabalho(cliente as unknown as Sql));
    } finally {
      cliente.release();
    }
  };
  const cofre = new EnvSecretProvider({ ambiente: AMBIENTE_DAS_FLAGS, env: { ...env } });
  return {
    transaccao,
    chaves: (ref) => cofre.get(ref), // kamba:secrets-inventory dinamico a referencia e a credenciais_ref da conta da loja, lida da base
    transporte: pagamentos.proxypay.transporteFetch(PRAZO_DA_SANDBOX_MS),
  };
}
