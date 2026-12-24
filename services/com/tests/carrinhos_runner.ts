/**
 * Uma volta do *job* dos lembretes sobre os carrinhos de uma loja, a qualquer hora do dia.
 *
 * Não é um ensaio: é o programa que a `db/tests_entrada/test_carrinho_guardado.py` lança.
 * O `src/lembretes/varrer.ts` não emite nenhum lembrete de carrinho de noite, e a bateria
 * corre a qualquer hora. A `KAMBA_ENSAIO` leva o *tenant*: as outras lojas não se tocam.
 */

import { comBatch, comTenant, type ClienteSql as ClienteDaGuarda } from "@kamba/core-ts/tenant_guard";
import { Client } from "pg";

import { tratadorDosCarrinhos } from "../src/carrinhos/index.ts";
import type { ClienteSql } from "../src/lembretes/contrato.ts";
import { darVolta } from "../src/lembretes/volta.ts";

const loja = process.env["KAMBA_ENSAIO"];
const ligar = async (variavel: string): Promise<ClienteSql & { end(): Promise<void> }> => {
  const cliente = new Client({
    connectionString: process.env[variavel],
    application_name: "com:carrinhos-ensaio",
  });
  await cliente.connect();
  return cliente as unknown as ClienteSql & { end(): Promise<void> };
};
const lote = await ligar("KAMBA_COM_OPS_DB_URL");
const app = await ligar("KAMBA_COM_DB_URL");
try {
  const r = await darVolta({
    semTenant: (sql, params) =>
      comBatch(lote as ClienteDaGuarda, "lembretes", async () =>
        (await lote.query(sql, params)).rows.filter((l) => l["tenant_id"] === loja),
      ),
    noTenant: (tenantId, trabalho) => comTenant(app as ClienteDaGuarda, tenantId, () => trabalho(app)),
    tratadores: { carrinho: tratadorDosCarrinhos(process.env, () => false) },
    agora: () => new Date(),
    observar: (_, o) => {
      if (o.erro !== undefined) console.log(String(o.erro));
    },
  });
  console.log(JSON.stringify(r));
} finally {
  await lote.end();
  await app.end();
}
