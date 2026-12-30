/**
 * O resto da purga contra um PostgreSQL real (KAM-332, critério 6): a conta do
 * Chatwoot e os trabalhos da fila, pelo processo de lote, antes da purga Python.
 *
 * O que só aqui se prova: a listagem escolhe o tenant no D30 com a revogação
 * concluída e deixa de o escolher com as duas unidades em `ok`; a conta lê-se da
 * `handoff_accounts` **como `kamba_batch`**; as linhas entram no `platform.purge_log`
 * real (os `CHECK` da `0042` aceitam-nas) e uma segunda volta não escreve outra;
 * um *hold* do tenant no `audit_log` pára tudo; e o trinco é o da purga Python.
 * O Chatwoot e a fila são duplos espiões: o contrato do `DELETE` está nos ensaios
 * sem base, e a fila a sério no `offboarding_fila.bd.test.ts`, que precisa da
 * Valkey que a suite `tests_lote` não levanta e por isso corre no gate 5 (KAM-335).
 *
 * As fases do pedido semeiam-se como administrador, com a forma do `abrirPedido`.
 * Nada aqui é um dado real.
 */

import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import {
  SQL_PURGAS_EXTERNAS_POR_CORRER,
  UNIDADES_DA_PURGA_EXTERNA,
  UNIDADE_DA_FILA,
  UNIDADE_DO_CHATWOOT,
  PurgaEmCursoError,
  purgarExternas,
  type PortasDaPurgaExterna,
} from "../src/offboarding/index.ts";
import { criarTenant, ligar } from "./apoio.ts";

const MS_POR_DIA = 86_400_000;
const D0 = new Date(Date.now() - 31 * MS_POR_DIA);
const D31 = new Date(D0.getTime() + 31 * MS_POR_DIA);
const DIAS: Record<string, number> = {
  verificacao: 0, canal: 1, pendentes: 7, exportacao: 7, revogacao: 7, purga: 30, certificado: 30,
};

let admin: pg.Client;
let lote: pg.Client;
const meus: string[] = [];

before(async () => {
  admin = await ligar("admin");
  lote = await ligar("batch");
});

after(async () => {
  if (meus.length > 0) {
    // O `purge_log` é append-only por privilégio; o administrador limpa o que o ensaio escreveu.
    await admin.query("DELETE FROM platform.purge_log WHERE tenant_id = ANY($1::uuid[])", [meus]);
    await admin.query("DELETE FROM platform.handoff_accounts WHERE tenant_id = ANY($1::uuid[])", [meus]);
    await admin.query("DELETE FROM platform.offboarding_run WHERE tenant_id = ANY($1::uuid[])", [meus]);
  }
  await lote?.end();
  await admin?.end();
});

/** Um tenant com as sete fases semeadas e, por omissão, a revogação concluída e uma conta no Chatwoot. */
async function tenantNoD30(rotulo: string, o: { revogacao?: string; conta?: boolean } = {}): Promise<string> {
  const tenant = await criarTenant(admin, rotulo);
  meus.push(tenant);
  for (const [fase, dia] of Object.entries(DIAS)) {
    const concluida = ["verificacao", "canal", "pendentes", "exportacao"].includes(fase);
    const estado = fase === "revogacao" ? (o.revogacao ?? "concluida") : concluida ? "concluida" : "pendente";
    await admin.query(
      "INSERT INTO platform.offboarding_run (tenant_id, fase, estado, prazo_at, resultado) VALUES ($1, $2, $3, $4, $5::jsonb)",
      [tenant, fase, estado, new Date(D0.getTime() + dia * MS_POR_DIA),
        JSON.stringify(fase === "verificacao" ? { origem: "titular", d0: D0.toISOString() } : {})],
    );
  }
  if (o.conta ?? true) {
    const conta = Math.floor(Math.random() * 1e9) + 1;
    await admin.query(
      "INSERT INTO platform.handoff_accounts (tenant_id, provedor, account_id, inbox_id, bot_id, provider_user_id, token_ref, user_token_ref) " +
        "VALUES ($1, 'chatwoot', $2, 1, 1, $2, 'ref-do-bot', 'ref-do-utilizador')",
      [tenant, conta],
    );
  }
  return tenant;
}

function espias(): { portas: PortasDaPurgaExterna; chamadas: string[] } {
  const chamadas: string[] = [];
  return {
    chamadas,
    portas: {
      chatwoot: {
        apagarConta: async (id) => (chamadas.push(`chatwoot:${id}`), "apagada"),
        esperarQueDesapareca: async (id) => void chamadas.push(`desapareceu:${id}`),
      },
      fila: { removerDoTenant: async (t) => (chamadas.push(`fila:${t}`), 2) },
      segredos: { apagarDoTenant: async (t) => void chamadas.push(`segredos:${t}`) },
    },
  };
}

async function listados(agora: Date): Promise<string[]> {
  const { rows } = await lote.query(SQL_PURGAS_EXTERNAS_POR_CORRER, [agora, [...UNIDADES_DA_PURGA_EXTERNA]]);
  return rows.map((r) => String(r.tenant_id)).filter((t) => meus.includes(t));
}

async function linhas(tenant: string): Promise<string[]> {
  const { rows } = await admin.query(
    "SELECT tabela, resultado, objectos, classe FROM platform.purge_log WHERE tenant_id = $1 ORDER BY registado_at, tabela",
    [tenant],
  );
  return rows.map((r) => `${r.tabela}:${r.resultado}:${r.objectos}:${r.classe}`);
}

describe("o resto da purga contra a base", () => {
  it("a listagem traz o tenant no D30 com a revogação concluída, e deixa de o trazer com as duas unidades em ok", async () => {
    const pronto = await tenantNoD30("purga-pronto");
    const semRevogacao = await tenantNoD30("purga-sem-revogacao", { revogacao: "em_curso" });
    assert.deepEqual(await listados(new Date(D0.getTime() + 29 * MS_POR_DIA)), [], "antes do D30, nenhum");
    assert.deepEqual(await listados(D31), [pronto]);
    assert.ok(!(await listados(D31)).includes(semRevogacao));

    const e = espias();
    const conta = (await admin.query("SELECT account_id FROM platform.handoff_accounts WHERE tenant_id = $1", [pronto])).rows[0]?.account_id;
    assert.equal(await purgarExternas(lote, { tenantId: pronto, portas: e.portas, agora: D31 }), "concluida");
    assert.deepEqual(e.chamadas, [`chatwoot:${conta}`, `desapareceu:${conta}`, `segredos:${pronto}`, `fila:${pronto}`], "a conta lida da handoff_accounts como kamba_batch");
    assert.deepEqual(await linhas(pronto), [`${UNIDADE_DO_CHATWOOT}:ok:1:relacao`, `${UNIDADE_DA_FILA}:ok:2:relacao`]);
    assert.deepEqual(await listados(D31), [], "com as duas em ok, sai da lista");

    // Uma segunda volta não chama nada nem escreve outra linha.
    const outra = espias();
    assert.equal(await purgarExternas(lote, { tenantId: pronto, portas: outra.portas, agora: new Date(D31.getTime() + 60_000) }), "concluida");
    assert.deepEqual(outra.chamadas, []);
    assert.equal((await linhas(pronto)).length, 2);
    // A handoff_accounts fica: quem a apaga é a purga Python, depois destas linhas.
    assert.equal((await admin.query("SELECT 1 FROM platform.handoff_accounts WHERE tenant_id = $1", [pronto])).rowCount, 1);
  });

  it("uma unidade que falha volta à lista, e só ela corre outra vez", async () => {
    const tenant = await tenantNoD30("purga-falha", { conta: false });
    const falha: PortasDaPurgaExterna = {
      chatwoot: {
        apagarConta: async () => assert.fail("sem conta, o Chatwoot não se chama"),
        esperarQueDesapareca: async () => assert.fail("sem conta, não se espera por ela"),
      },
      fila: { removerDoTenant: async () => { throw new Error("fila em baixo"); } },
      segredos: { apagarDoTenant: async () => {} },
    };
    assert.equal(await purgarExternas(lote, { tenantId: tenant, portas: falha, agora: D31 }), "falhou");
    assert.deepEqual(await linhas(tenant), [`${UNIDADE_DO_CHATWOOT}:ok:0:relacao`, `${UNIDADE_DA_FILA}:falhou:0:relacao`]);
    assert.deepEqual(await listados(D31), [tenant]);
    const e = espias();
    assert.equal(await purgarExternas(lote, { tenantId: tenant, portas: e.portas, agora: new Date(D31.getTime() + 60_000) }), "concluida");
    assert.deepEqual(e.chamadas, [`fila:${tenant}`]);
    assert.ok(!(await listados(D31)).includes(tenant));
  });

  it("com um hold do tenant no audit_log nada se chama nem se escreve", async () => {
    const tenant = await tenantNoD30("purga-hold");
    await admin.query(
      // A forma do `SQL_AUDITAR_HOLD` de `kamba_core.retencao.hold`.
      "SELECT platform.audit_append($1::uuid, $2, $3, $4, $5, $6, NULL, sha256($7::bytea))",
      [tenant, "staff", "ensaio", "retention.hold_aplicado", "retention_hold_tenant", tenant, Buffer.from("disputa-de-ensaio")],
    );
    const e = espias();
    assert.equal(await purgarExternas(lote, { tenantId: tenant, portas: e.portas, agora: D31 }), "suspensa");
    assert.deepEqual(e.chamadas, []);
    assert.deepEqual(await linhas(tenant), []);
  });

  it("o trinco é o da purga Python: com ele tomado noutra sessão, não corre", async () => {
    const tenant = await tenantNoD30("purga-trinco");
    await admin.query("SELECT pg_advisory_lock(hashtextextended('offboarding_purga:' || $1, 0))", [tenant]);
    try {
      const e = espias();
      await assert.rejects(purgarExternas(lote, { tenantId: tenant, portas: e.portas, agora: D31 }), PurgaEmCursoError);
      assert.deepEqual(e.chamadas, []);
    } finally {
      await admin.query("SELECT pg_advisory_unlock(hashtextextended('offboarding_purga:' || $1, 0))", [tenant]);
    }
  });
});
