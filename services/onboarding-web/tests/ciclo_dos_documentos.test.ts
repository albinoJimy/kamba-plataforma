/** A volta dos documentos com o fecho dos registos parados (KAM-537): só com a bandeira, e o que falha vê-se na limpeza. */

import assert from "node:assert/strict";
import { test } from "node:test";

import { SQL_AVISAR_DO_FECHO, SQL_CALAR_AVISOS_DE_FECHO, SQL_POR_ABANDONAR } from "../src/lote/documentos/abandono.ts";
import { VARIAVEL_DO_ABANDONO, abandonoLigado } from "../src/lote/documentos/montagem.ts";
import { ASSINATURAS, CicloDosDocumentos, LIMPEZA, SQL_ABANDONAR } from "../src/lote/documentos/ciclo.ts";

const REGISTO = { id: "0f8b7a4e-0000-4000-8000-000000000001", tenant_id: "0f8b7a4e-0000-4000-8000-000000000002" };

/** Uma volta contra uma base que só regista o que lhe pedem. Com `falha`, o fecho do registo dá erro. */
async function volta(abandono: boolean | undefined, falha = false, assinaturas = async () => new Date()) {
  const [pedidos, ditos]: [string[], Record<string, unknown>[]] = [[], []];
  const query = async (sql: string, valores?: readonly unknown[]) => {
    pedidos.push(sql);
    if (falha && sql.includes("advance_case")) throw Object.assign(new Error("o telefone 923000000"), { code: "23514" });
    if (sql === SQL_POR_ABANDONAR) return { rows: [REGISTO] };
    if (sql.includes("set_config") || sql.includes("current_setting")) return { rows: [{ tenant_id: valores?.[0] ?? REGISTO.tenant_id }] };
    return { rows: [] };
  };
  const log = { info: (l: Record<string, unknown>) => void ditos.push(l), error: (l: Record<string, unknown>) => void ditos.push(l) };
  await new CicloDosDocumentos({
    lote: { query, connect: async () => ({ query, release: () => undefined }) },
    documentos: { avaliar: async () => undefined, categoria: async () => undefined },
    kyc: { purgar: async () => 0 },
    mortos: {},
    mandar: async () => undefined,
    antivirus: { assinaturas },
    log,
    ...(abandono === undefined ? {} : { abandono }),
  } as never).correr();
  return { pedidos, ditos };
}

test("sem a bandeira nenhum registo fecha aos 14 dias, e a regra dos 30 continua", async () => {
  for (const abandono of [undefined, false]) {
    const { pedidos } = await volta(abandono);
    assert.ok(!pedidos.includes(SQL_AVISAR_DO_FECHO) && !pedidos.includes(SQL_POR_ABANDONAR));
    assert.ok(pedidos.includes(SQL_ABANDONAR));
    assert.ok(pedidos.includes(SQL_CALAR_AVISOS_DE_FECHO), "um aviso escrito antes de desligar não sai");
  }
  for (const valor of [undefined, "", "1", "ligada", "true"]) assert.equal(abandonoLigado({ [VARIAVEL_DO_ABANDONO]: valor }), false);
  assert.equal(abandonoLigado({ [VARIAVEL_DO_ABANDONO]: "ligado" }), true);
});

test("com a bandeira avisa e fecha, diz quantos fechou, e a regra dos 30 dias não corre", async () => {
  const { pedidos, ditos } = await volta(true);
  assert.ok(!pedidos.includes(SQL_ABANDONAR) && !pedidos.includes(SQL_CALAR_AVISOS_DE_FECHO));
  assert.ok(pedidos.indexOf(SQL_AVISAR_DO_FECHO) < pedidos.indexOf(SQL_POR_ABANDONAR));
  assert.equal(ditos.filter((l) => l["outcome"] === "registo_abandonado").length, 1);
});

test("um fecho que falha diz-se sem a mensagem da base, e a limpeza não conta como acabada", async () => {
  LIMPEZA.em = 1;
  const { ditos } = await volta(true, true);
  assert.deepEqual(ditos.filter((l) => String(l["outcome"]).includes("abandon")), [{ outcome: "registos_abandonar_falhou", error_code: "registo_por_fechar" }]);
  assert.equal(LIMPEZA.em, 1);
  assert.ok(!JSON.stringify(ditos).includes("923000000"));
  await volta(true);
  assert.ok(LIMPEZA.em !== null && LIMPEZA.em > 1);
});

test("a idade das assinaturas não desaparece a meio da volta, e desaparece quando o antivírus não responde", async () => {
  await volta(undefined);
  let aMeio: string | null = null;
  await volta(undefined, false, async () => {
    aMeio = ASSINATURAS.exposicao();
    return new Date();
  });
  assert.match(aMeio ?? "", /^antivirus_assinaturas_age_seconds \d+$/m);
  await volta(undefined, false, async () => Promise.reject(new Error("sem resposta")));
  assert.equal(ASSINATURAS.exposicao(), "");
});
