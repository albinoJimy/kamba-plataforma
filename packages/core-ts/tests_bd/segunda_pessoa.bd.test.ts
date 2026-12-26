/**
 * A segunda pessoa da loja contra um PostgreSQL real (KAM-433): a porta do painel como
 * `kamba_identity`, a prova como `kamba_app` e a volta do lote como `kamba_batch`, sobre a `0127`.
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
import { activarTenant, criarCanal, criarTenant, ligar, poolDe } from "./apoio.ts";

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

async function codigoDe(tenant: string): Promise<string> {
  const r = await painel.pedir(tenant);
  assert.ok(typeof r === "object", String(r));
  return r.codigo;
}

/** O que o AGR faz ao receber o código: a prova e, com o aviso entregue, as 72 h. */
async function escreve(tenant: string, codigo: string, quem: string, avisado = true): Promise<string> {
  return comTenant(app, tenant, async () => {
    const r = await app.query("SELECT platform.confirmador_provar($1, $2) AS r", [resumoDoCodigo(codigo), quem]);
    if (avisado) await app.query("SELECT platform.confirmador_avisado(platform.confirmador_por_avisar())");
    return String(r.rows[0]?.r);
  });
}

/** O envio do aviso, como o Outbound o deixa; `estado` é o que a Meta disse. */
async function oAvisoSaiu(tenant: string, estado = "sent"): Promise<void> {
  await admin.query("DELETE FROM platform.outbound_messages WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.conversations WHERE tenant_id = $1", [tenant]);
  await admin.query("DELETE FROM platform.tenant_channels WHERE tenant_id = $1", [tenant]);
  const quem = await contacto(tenant);
  const { id: canal } = await criarCanal(admin, tenant);
  const { rows } = await admin.query(
    "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id) VALUES ($1, $2, $3) RETURNING id", [tenant, quem, canal]);
  await admin.query(
    `INSERT INTO platform.outbound_messages (tenant_id, channel_id, contact_id, conversation_id, idempotency_key, kind, state)
     SELECT r.tenant_id, $2, $3, $4, 'segunda_pessoa:' || r.id || ':aviso_ao_dono:2026-12-24', 'service', $5
       FROM platform.payment_confirmer_requests r WHERE r.tenant_id = $1 AND r.estado = 'em_espera'`,
    [tenant, canal, quem, rows[0]?.["id"], estado]);
}

async function passam72Horas(tenant: string, aviso = "sent"): Promise<void> {
  await oAvisoSaiu(tenant, aviso);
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
  assert.equal(await escreve(tenant, await codigoDe(tenant), pessoa), "provado");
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
    assert.equal(await painel.pedir(tenant), "em_curso", "com alguém à espera não há outro código");
    assert.equal(await painel.cancelar(tenant), true);
    assert.equal(await painel.cancelar(tenant), false);
    await passam72Horas(tenant);
    await registarSegundasPessoas(lote);
    assert.deepEqual(await painel.ler(tenant), { pessoas: [], pedido: null, parou: false, paradas: false });
    await codigoDe(tenant);
  });

  it("KAM-433: um código novo mata o anterior, e dez pedidos ao mesmo tempo deixam um só vivo", async () => {
    const tenant = await criarTenant(admin, "segunda");
    const pessoa = await contacto(tenant);
    const velho = await codigoDe(tenant);
    const novo = await codigoDe(tenant);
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
      assert.deepEqual(await painel.ler(tenant), { pessoas: [], pedido: null, parou: true, paradas: false }, mudar);
      const { rows } = await admin.query("SELECT 1 FROM platform.payment_confirmers WHERE tenant_id = $1", [tenant]);
      assert.equal(rows.length, 0, mudar);
    }
  });

  it("KAM-433: um aviso que não saiu volta a pedir-se, e a pessoa não fica registada", async () => {
    const { tenant } = await aEspera();
    await passam72Horas(tenant, "failed");
    assert.ok((await registarSegundasPessoas(lote)).porAvisar >= 1);
    const visto = await painel.ler(tenant);
    assert.deepEqual([visto.pessoas, visto.pedido?.estado], [[], "provado"]);
  });

  it("KAM-433: o dono fica a poder dar a primeira confirmação, uma vez, e o telefone antigo deixa de poder", async () => {
    const tenant = await criarTenant(admin, "segunda");
    const [velho, novo] = [await contacto(tenant), await contacto(tenant)];
    const linhas = async () =>
      (await admin.query(
        "SELECT contact_id::text AS c, papel, ativo, pode_segunda_aprovacao AS p FROM platform.payment_confirmers WHERE tenant_id = $1 ORDER BY criado_at", [tenant])).rows
        .map((r) => [r["c"], r["papel"], r["ativo"], r["p"]]);
    await registarSegundasPessoas(lote);
    assert.deepEqual(await linhas(), [], "sem dono, ninguém");
    await admin.query("UPDATE platform.contacts SET papel = 'dono' WHERE contact_id = $1", [velho]);
    await activarTenant(admin, tenant);
    for (let volta = 0; volta < 2; volta += 1) assert.deepEqual((await registarSegundasPessoas(lote)).falhas, []);
    assert.deepEqual(await linhas(), [[velho, "dono", true, false]]);
    assert.deepEqual(await registo(tenant), [["system", "kamba_batch:segunda_pessoa", "payment_confirmers", `${velho}:dono`]]);

    // A troca de telefone: o antigo sai logo, o novo só passadas 24 h.
    await admin.query("UPDATE platform.contacts SET papel = 'cliente', papel_mudou_at = now() WHERE contact_id = $1", [velho]);
    await admin.query("UPDATE platform.contacts SET papel = 'dono', papel_mudou_at = now() WHERE contact_id = $1", [novo]);
    await registarSegundasPessoas(lote);
    assert.deepEqual(await linhas(), [[velho, "funcionario", false, false]]);
    await admin.query("UPDATE platform.contacts SET papel_mudou_at = now() - interval '25 hours' WHERE contact_id = $1", [novo]);
    // KAM-497: uma loja restrita pela Meta continua a vender, e o dono novo dela também fica registado.
    await admin.query("UPDATE platform.tenants SET estado = 'restrito' WHERE id = $1", [tenant]);
    await registarSegundasPessoas(lote);
    assert.deepEqual(await linhas(), [[velho, "funcionario", false, false], [novo, "dono", true, false]]);

    // Um dono desactivado à mão fica como está.
    await admin.query("UPDATE platform.payment_confirmers SET ativo = false WHERE contact_id = $1", [novo]);
    await registarSegundasPessoas(lote);
    assert.deepEqual((await linhas())[1], [novo, "dono", false, false]);
  });

  it("KAM-433: sem o aviso ao dono não há prazo, e o código por usar expira", async () => {
    const tenant = await criarTenant(admin, "segunda");
    const pessoa = await contacto(tenant);
    assert.equal(await escreve(tenant, await codigoDe(tenant), pessoa, false), "provado");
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
    assert.equal(await escreve(tenant, await codigoDe(tenant), pessoa), "provado");
    await passam72Horas(tenant);
    await registarSegundasPessoas(lote);
    assert.deepEqual((await painel.ler(tenant)).pessoas.map((p) => p.contactId), [pessoa]);
  });

  it("KAM-495: com as confirmações paradas, o painel di-lo, não dá código, e a espera a meio não acaba em registo", async () => {
    const { tenant } = await aEspera();
    await comTenant(admin, tenant, () => admin.query("SELECT platform.confirmacoes_suspender(NULL, 'whatsapp roubado', 'ana')"));
    assert.deepEqual(await painel.ler(tenant), { pessoas: [], pedido: null, parou: false, paradas: true });
    assert.equal(await painel.pedir(tenant), "paradas");
    await passam72Horas(tenant);
    await registarSegundasPessoas(lote);
    assert.deepEqual((await painel.ler(tenant)).pessoas, []);
  });

  it("KAM-433: uma loja não vê, não cancela e não retira o que é de outra, e o painel não regista ninguém", async () => {
    const a = await aEspera();
    const b = await criarTenant(admin, "segunda");
    assert.deepEqual(await painel.ler(b), { pessoas: [], pedido: null, parou: false, paradas: false });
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
        `INSERT INTO platform.payment_confirmer_requests (tenant_id, codigo_resumo, prazo) VALUES ('${b}', '${"0".repeat(64)}', now())`,
        "UPDATE platform.payment_confirmer_requests SET prazo = now()",
        "UPDATE platform.payment_confirmer_requests SET estado = 'em_espera'",
        "SELECT platform.confirmador_do_dono()",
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
