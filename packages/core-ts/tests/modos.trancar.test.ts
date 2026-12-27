/** Quanto se espera por uma conversa que já esgotou o prazo há pouco (KAM-466). O prazo em si está em `tests_bd/`. */

import assert from "node:assert/strict";
import { it } from "node:test";

import { EsperaPorConversa } from "../src/modos/index.ts";

it("a conversa presa só espera o prazo inteiro uma vez; as outras, e ela depois de solta, voltam a esperá-lo", async () => {
  let agora = 0;
  let presa = true;
  const prazos: string[] = [];
  const cliente = {
    query: async (sql: string, valores?: readonly unknown[]) => {
      if (sql.includes("set_config")) prazos.push(String(valores?.[0]));
      else if (sql.includes("pg_advisory") && presa && valores?.[1] === "c1") {
        throw Object.assign(new Error("lock timeout"), { code: "55P03" });
      }
      return { rows: [] };
    },
  };
  const espera = new EsperaPorConversa(30_000, 1_000, () => agora);
  const trancar = (contacto: string) => espera.trancar(cliente as never, "t", contacto);

  for (let vez = 0; vez < 4; vez += 1) {
    await assert.rejects(trancar("c1"), /lock timeout/);
    agora += 120_000;
  }
  await trancar("c2");
  assert.deepEqual(prazos, ["30000", "1000", "1000", "1000", "30000"]);

  presa = false;
  await trancar("c1");
  await trancar("c1");
  assert.deepEqual(prazos.slice(5), ["1000", "30000"], "solta, esquece-se");
});

it("passado o tempo de memória, a conversa volta a ter o prazo inteiro", async () => {
  let agora = 0;
  const prazos: string[] = [];
  const cliente = {
    query: async (sql: string, valores?: readonly unknown[]) => {
      if (sql.includes("set_config")) prazos.push(String(valores?.[0]));
      if (sql.includes("pg_advisory")) throw Object.assign(new Error("lock timeout"), { code: "55P03" });
      return { rows: [] };
    },
  };
  const espera = new EsperaPorConversa(30_000, 1_000, () => agora);
  await assert.rejects(espera.trancar(cliente as never, "t", "c1"));
  agora = 180_000;
  await assert.rejects(espera.trancar(cliente as never, "t", "c1"));
  assert.deepEqual(prazos, ["30000", "30000"]);
});
