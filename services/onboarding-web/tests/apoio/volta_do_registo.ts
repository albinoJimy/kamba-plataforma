/**
 * A volta que regista as segundas pessoas, para as jornadas (`db/tests_jornadas`, KAM-433): a
 * **mesma** `voltaDoRegisto` do `lote.ts`, uma vez. Lê `KAMBA_LOTE_DB_URL`, do papel `kamba_batch`.
 */

import pg from "pg";

import { voltaDoRegisto } from "../../src/lote/segunda_pessoa.ts";

const lote = new pg.Pool({ connectionString: process.env["KAMBA_LOTE_DB_URL"], max: 2, application_name: "onboarding-lote:volta-ensaio" });
const escrever = (linha: object): void => {
  process.stdout.write(`${JSON.stringify(linha)}\n`);
};
try {
  await voltaDoRegisto(lote, { info: escrever, error: escrever });
} finally {
  await lote.end();
}
