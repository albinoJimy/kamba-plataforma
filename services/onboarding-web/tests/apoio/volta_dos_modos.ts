/**
 * Uma volta das 24 h dos modos, sozinha, para as jornadas do G1 (`db/tests_jornadas`, KAM-353).
 *
 * Corre a **mesma** `voltaDosModos` do processo de lote, com a máquina do lote
 * (`maquinaDoLote`) e a flag do prazo da pausa lida do ambiente
 * (`KAMBA_PAUSA_COM_PRAZO`): o que a jornada mede é a volta do lote, e não uma réplica. Com
 * `KAMBA_QUEUE_URL`, a seguir, a volta das passagens por concluir (`voltaDasPassagensDoLote`),
 * pela fila `hnd-espelho`, como o `lote.ts` as encadeia.
 *
 *     KAMBA_LOTE_DB_URL=... KAMBA_APP_DB_URL=... [KAMBA_PAUSA_COM_PRAZO=ligada] [KAMBA_QUEUE_URL=...] \
 *       node tests/apoio/volta_dos_modos.ts
 *
 * Escreve a linha de registo da volta e `feita`; sai com 0.
 */

import pg from "pg";

import { criarFilaDoEspelho } from "@kamba/core-ts/hnd";

import { maquinaDoLote, voltaDasPassagensDoLote, voltaDosModos } from "../../src/lote/processo.ts";

// KAM-369: o `application_name` e o `produtor` do `conversation.mode_changed` que a volta emite (o
// `evt_emitir` le-o). Sem ele o `produtor` saia vazio, e o publicador recusava o evento para sempre.
const lote = new pg.Pool({ connectionString: process.env["KAMBA_LOTE_DB_URL"], max: 1, application_name: "onboarding-lote:volta-ensaio-lote" });
const app = new pg.Pool({ connectionString: process.env["KAMBA_APP_DB_URL"], max: 1, application_name: "onboarding-lote:volta-ensaio" });
const escrever = (linha?: object): void => {
  process.stdout.write(`${JSON.stringify(linha ?? {})}\n`);
};
try {
  await voltaDosModos(lote, maquinaDoLote(app), { info: escrever, error: escrever });
  const fila = process.env["KAMBA_QUEUE_URL"];
  if (fila !== undefined && fila !== "") {
    const espelho = criarFilaDoEspelho(fila);
    try {
      await voltaDasPassagensDoLote(lote, app, (id, carga) => espelho.enfileirar(id, carga), {
        info: escrever,
        error: escrever,
      });
    } finally {
      await espelho.fechar();
    }
  }
  process.stdout.write("feita\n");
} finally {
  await lote.end();
  await app.end();
}
