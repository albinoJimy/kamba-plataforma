/** Os meses seguintes das tabelas partidas (KAM-582). O SQL prova-se contra a base, em `db/tests_lote/test_particoes_da_base.py`. */

import assert from "node:assert/strict";
import { test } from "node:test";

import { ParticoesDaBase, SQL_DAS_PARTICOES } from "../src/lote/particoes.ts";

const mes = (tabela: string, qual: string, existe: boolean, omissao = 0) => ({ tabela, mes: qual, existe, omissao });
const series = (m: ParticoesDaBase) => m.exposicao().split("\n").filter((l) => l !== "" && !l.startsWith("#"));

test("diz mês a mês o que existe, e o que a partição por omissão ocupa uma vez por tabela", async () => {
  const m = new ParticoesDaBase();
  assert.deepEqual(series(m), [], "sem leitura não há série");
  const pedidos: string[] = [];
  const rows = [mes("a.b", "corrente", false, 8192), mes("a.b", "seguinte", true, 8192), mes("a.b", "segundo", false, 8192)];
  await m.ler({ query: async (sql: string) => (pedidos.push(sql), { rows }) } as never, { error: () => assert.fail() });
  assert.deepEqual(pedidos, [SQL_DAS_PARTICOES]);
  assert.deepEqual(series(m), [
    'base_particao_existe{tabela="a.b",mes="corrente"} 0',
    'base_particao_existe{tabela="a.b",mes="seguinte"} 1',
    'base_particao_existe{tabela="a.b",mes="segundo"} 0',
    'base_particao_omissao_bytes{tabela="a.b"} 8192',
  ]);
});

test("uma leitura que falha tira as séries e diz só o código", async () => {
  const m = new ParticoesDaBase();
  await m.ler({ query: async () => ({ rows: [mes("a.b", "corrente", true)] }) } as never, { error: () => assert.fail() });
  const ditos: unknown[] = [];
  const falha = Object.assign(new Error("texto da base"), { code: "57014" });
  await m.ler({ query: async () => Promise.reject(falha) } as never, { error: (c: unknown) => void ditos.push(c) } as never);
  assert.deepEqual(series(m), []);
  assert.deepEqual(ditos, [{ outcome: "particoes_por_ler", error_code: "57014" }]);
});
