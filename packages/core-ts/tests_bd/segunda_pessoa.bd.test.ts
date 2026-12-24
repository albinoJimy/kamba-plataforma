/**
 * A segunda pessoa da loja contra um PostgreSQL real (KAM-433): a porta do painel como
 * `kamba_identity`, a prova como `kamba_app` e a volta do lote como `kamba_batch`, sobre a `0120`.
 *
 * As 72 h não se esperam: o administrador recua o `prazo`. O que o AGR faz com o texto e com o
 * aviso ao dono mede-se em `db/tests_agr/test_registo_da_segunda.py`.
 */

import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import {
  resumoDoCodigo,
  segundaPessoaPeloPool,
  type SegundaPessoaDoPainel,
} from "../../../services/onboarding-web/src/painel/segunda_pessoa.ts";
import { registarSegundasPessoas } from "../../../services/onboarding-web/src/lote/segunda_pessoa.ts";
import { comTenant } from "../src/tenant_guard/index.ts";
import { criarTenant, ligar, poolDe } from "./apoio.ts";

const CASO = "0c0c0c0c-0c0c-4c0c-8c0c-0c0c0c0c0c0c";
let admin: pg.Client;
let app: pg.Client;
let lote: pg.Pool;
let identidade: pg.Pool;
let painel: SegundaPessoaDoPainel;

before(async () => {
  admin = await ligar("admin");
  app = await ligar("app");
  lote = poolDe("batch", 2);
  identidade = poolDe("identity", 4);
  painel = segundaPessoaPeloPool(identidade);
});
after(async () => {
  await Promise.allSettled([lote?.end(), identidade?.end(), app?.end(), admin?.end()]);
});

async function contacto(tenant: string): Promise<string> {
  const { rows } = await admin.query("INSERT INTO platform.contacts (tenant_id) VALUES ($1) RETURNING contact_id::text AS id", [tenant]);
  return String(rows[0]?.id);
}

/** O que o AGR faz ao receber o código: a prova e, com o aviso entregue, as 72 h. */
async function escreve(tenant: string, codigo: string, quem: string, avisado = true): Promise<string> {
  return comTenant(app, tenant, async () => {
    const r = await app.query("SELECT platform.confirmador_provar($1, $2) AS r", [resumoDoCodigo(codigo), quem]);
    if (avisado) await app.query("SELECT platform.confirmador_avisado(platform.confirmador_por_avisar())");
    return String(r.rows[0]?.r);
  });
}

async function passam72Horas(tenant: string): Promise<void> {
  await admin.query("UPDATE platform.payment_confirmer_requests SET prazo = now() WHERE tenant_id = $1 AND estado = 'em_espera'", [tenant]);
}

async function registo(tenant: string): Promise<string[][]> {
  const { rows } = await admin.query(
    "SELECT actor_type, actor_id, entity, entity_id FROM platform.audit_log WHERE tenant_id = $1 ORDER BY id", [tenant]);
  return rows.map((r) => [r.actor_type, r.actor_id, r.entity, r.entity_id].map(String));
}

/** Uma loja com o código pedido e escrito, à espera das 72 h. */
async function aEspera(): Promise<{ tenant: string; pessoa: string }> {
  const tenant = await criarTenant(admin, "segunda");
  const pessoa = await contacto(tenant);
  assert.equal(await escreve(tenant, String(await painel.pedir(tenant)), pessoa), "provado");
  return { tenant, pessoa };
}

describe("a segunda pessoa da loja contra a base (KAM-433)", () => {
  it("KAM-433: o código dá a espera, e só o lote regista, passadas as 72 h, uma vez e com rasto", async () => {
    const { tenant, pessoa } = await aEspera();
    const espera = (await painel.ler(tenant)).pedido;
    assert.equal(espera?.estado, "em_espera");
    const horas = (Number(espera?.prazo) - Date.now()) / 3_600_000;
    assert.ok(horas > 71.9 && horas <= 72.1, String(horas));

    // Controlo: antes do prazo, a volta não regista.
    await registarSegundasPessoas(lote);
    assert.deepEqual((await painel.ler(tenant)).pessoas, []);

    await passam72Horas(tenant);
    // Duas voltas ao mesmo tempo registam uma vez.
    const voltas = await Promise.all([registarSegundasPessoas(lote), registarSegundasPessoas(lote)]);
    assert.deepEqual(voltas.flatMap((v) => v.falhas), []);
    const depois = await painel.ler(tenant);
    assert.deepEqual([depois.pessoas.map((p) => p.contactId), depois.pedido], [[pessoa], null]);
    assert.deepEqual(await registo(tenant), [["system", "kamba_batch:segunda_pessoa", "payment_confirmers", `${pessoa}:registado`]]);
    const { rows } = await admin.query("SELECT papel, pode_segunda_aprovacao, ativo FROM platform.payment_confirmers WHERE tenant_id = $1", [tenant]);
    assert.deepEqual(rows, [{ papel: "funcionario", pode_segunda_aprovacao: true, ativo: true }]);
  });

  it("KAM-433: cancelar durante a espera impede o registo, e depois pode pedir-se outro código", async () => {
    const { tenant } = await aEspera();
    assert.equal(await painel.pedir(tenant), null, "com alguém à espera não há outro código");
    assert.equal(await painel.cancelar(tenant), true);
    assert.equal(await painel.cancelar(tenant), false);
    await passam72Horas(tenant);
    await registarSegundasPessoas(lote);
    assert.deepEqual(await painel.ler(tenant), { pessoas: [], pedido: null });
    assert.notEqual(await painel.pedir(tenant), null);
  });

  it("KAM-433: um código novo mata o anterior, e dez pedidos ao mesmo tempo deixam um só vivo", async () => {
    const tenant = await criarTenant(admin, "segunda");
    const pessoa = await contacto(tenant);
    const velho = String(await painel.pedir(tenant));
    const novo = String(await painel.pedir(tenant));
    assert.equal(await escreve(tenant, velho, pessoa), "invalido");
    await Promise.all(Array.from({ length: 10 }, () => painel.pedir(tenant)));
    assert.equal(await escreve(tenant, novo, pessoa), "invalido");
    const { rows } = await admin.query(
      "SELECT count(*)::int AS n FROM platform.payment_confirmer_requests WHERE tenant_id = $1 AND estado = 'pedido'", [tenant]);
    assert.equal(rows[0]?.n, 1);
  });

  it("KAM-433: quem passou a dono, ou foi apagado, durante a espera não fica registado", async () => {
    for (const mudar of ["papel = 'dono'", "erased_at = now()"]) {
      const { tenant, pessoa } = await aEspera();
      await admin.query(`UPDATE platform.contacts SET ${mudar} WHERE contact_id = $1`, [pessoa]);
      await passam72Horas(tenant);
      await registarSegundasPessoas(lote);
      assert.deepEqual(await painel.ler(tenant), { pessoas: [], pedido: null }, mudar);
      const { rows } = await admin.query("SELECT 1 FROM platform.payment_confirmers WHERE tenant_id = $1", [tenant]);
      assert.equal(rows.length, 0, mudar);
    }
  });

  it("KAM-433: sem o aviso ao dono não há prazo, e o código por usar expira", async () => {
    const tenant = await criarTenant(admin, "segunda");
    const pessoa = await contacto(tenant);
    assert.equal(await escreve(tenant, String(await painel.pedir(tenant)), pessoa, false), "provado");
    await admin.query("UPDATE platform.payment_confirmer_requests SET prazo = now() - interval '9 days' WHERE tenant_id = $1", [tenant]);
    await registarSegundasPessoas(lote);
    assert.equal((await painel.ler(tenant)).pedido?.estado, "provado");

    const outro = await criarTenant(admin, "segunda");
    await painel.pedir(outro);
    await admin.query("UPDATE platform.payment_confirmer_requests SET prazo = now() WHERE tenant_id = $1", [outro]);
    await registarSegundasPessoas(lote);
    const { rows } = await admin.query("SELECT estado FROM platform.payment_confirmer_requests WHERE tenant_id = $1", [outro]);
    assert.deepEqual(rows, [{ estado: "expirado" }]);
  });

  it("KAM-433: retirar desactiva com o dono no rasto, uma vez, e registar outra vez volta a activar", async () => {
    const { tenant, pessoa } = await aEspera();
    await passam72Horas(tenant);
    await registarSegundasPessoas(lote);
    assert.equal(await painel.retirar(tenant, CASO, pessoa), "retirado");
    assert.equal(await painel.retirar(tenant, CASO, pessoa), "nao_existe");
    assert.deepEqual((await painel.ler(tenant)).pessoas, []);
    assert.deepEqual((await registo(tenant))[1], ["owner", CASO, "payment_confirmers", `${pessoa}:retirado`]);
    assert.equal(await escreve(tenant, String(await painel.pedir(tenant)), pessoa), "provado");
    await passam72Horas(tenant);
    await registarSegundasPessoas(lote);
    assert.deepEqual((await painel.ler(tenant)).pessoas.map((p) => p.contactId), [pessoa]);
  });

  it("KAM-433: uma loja não vê, não cancela e não retira o que é de outra, e o painel não regista ninguém", async () => {
    const a = await aEspera();
    const b = await criarTenant(admin, "segunda");
    assert.deepEqual(await painel.ler(b), { pessoas: [], pedido: null });
    assert.equal(await painel.cancelar(b), false);
    await passam72Horas(a.tenant);
    await registarSegundasPessoas(lote);
    assert.equal(await painel.retirar(b, CASO, a.pessoa), "nao_existe");
    assert.equal((await painel.ler(a.tenant)).pessoas.length, 1);

    const c = await identidade.connect();
    try {
      for (const sql of [
        `INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel) VALUES ('${b}', '${randomUUID()}', 'funcionario')`,
        "UPDATE platform.payment_confirmers SET ativo = true",
        "UPDATE platform.payment_confirmer_requests SET prazo = now()",
        "UPDATE platform.payment_confirmer_requests SET contact_id = NULL",
        "SELECT platform.confirmador_provar('x', NULL)",
        "SELECT platform.confirmador_avisado(NULL)",
      ]) {
        await assert.rejects(() => comTenant(c, b, () => c.query(sql)), { code: "42501" }, sql);
      }
    } finally {
      c.release();
    }
  });
});
