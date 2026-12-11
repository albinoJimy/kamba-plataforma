/**
 * A purga da fila contra uma Valkey real (KAM-332, critério 6): o
 * `filaPelaValkey` remove os trabalhos do tenant de cada fila, em todos os
 * estados, e deixa os de outro. Precisa da `KAMBA_QUEUE_URL`, e **não está em
 * nenhuma suite do gate 8**: a `tests_lote` não levanta fila. Corre no gate 5
 * (KAM-335), pelo `db/tests_integracao/test_offboarding_fila.py`, que lhe dá a
 * fila do gate e trata o salto como falha.
 * Nada aqui é um dado real.
 */

import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { describe, it } from "node:test";

import { filaPelaValkey } from "../src/offboarding/index.ts";

const URL_DA_FILA = process.env.KAMBA_QUEUE_URL?.trim() ?? "";

describe("a fila a sério (só com a KAMBA_QUEUE_URL)", { skip: URL_DA_FILA === "" ? "sem fila nesta suite" : false }, () => {
  it("remove os trabalhos do tenant de cada fila, em todos os estados, e deixa os de outro", async () => {
    const { Queue } = await import("bullmq");
    const { Redis } = await import("ioredis");
    const { opcoesDaUrl } = await import("../src/eventos/filas_bullmq.ts");
    const cliente = new Redis({ ...opcoesDaUrl(URL_DA_FILA), maxRetriesPerRequest: 1 });
    const a = randomUUID();
    const b = randomUUID();
    // O BullMQ recusa «:» no nome da fila.
    const nomes = [`evt.ensaio_purga_${a.slice(0, 8)}.p0`, `com.ensaio_${a.slice(0, 8)}`];
    try {
      for (const nome of nomes) {
        const fila = new Queue(nome, { connection: cliente });
        await fila.add("x", { tenant_id: a }, { jobId: `${nome}-a1` });
        await fila.add("x", { envelope: { tenant_id: a } }, { jobId: `${nome}-a2`, delay: 3_600_000 });
        await fila.add("x", { tenantId: a, reservationId: "r" }, { jobId: `${nome}-a3` });
        await fila.add("x", { tenant_id: b }, { jobId: `${nome}-b1` });
        await fila.close();
      }
      assert.equal(await filaPelaValkey(URL_DA_FILA).removerDoTenant(a), 6);
      for (const nome of nomes) {
        const fila = new Queue(nome, { connection: cliente });
        const ficaram = (await fila.getJobs(["waiting", "delayed"])).map((j) => j.id).sort();
        assert.deepEqual(ficaram, [`${nome}-b1`], nome);
        await fila.obliterate({ force: true });
        await fila.close();
      }
      assert.equal(await filaPelaValkey(URL_DA_FILA).removerDoTenant(a), 0, "repetir não remove nada");
    } finally {
      cliente.disconnect();
    }
  });
});
