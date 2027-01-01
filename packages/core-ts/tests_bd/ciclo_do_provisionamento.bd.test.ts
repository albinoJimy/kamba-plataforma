/**
 * De um registo aprovado a uma loja, contra a base verdadeira (KAM-530).
 *
 * A primeira parte corre o ciclo pela montagem do processo de lote (`montarProcesso`), com um LiteLLM, um
 * Chatwoot e um Doppler que guardam estado. A segunda arranca o `src/lote.ts` como em produção, uma e duas
 * vezes, mata-o a meio, e fala com os mesmos três por HTTP. O que nenhuma prova: que os três verdadeiros
 * aceitam estes pedidos.
 *
 * Corre num módulo Python seu (`db/tests_lote/test_ciclo_do_provisionamento.py`), antes do resto da suite:
 * o ciclo pega em qualquer caso aprovado da base, e os dos outros ensaios não são dele.
 */

import assert from "node:assert/strict";
import { spawn, type ChildProcess } from "node:child_process";
import { randomBytes, randomInt, randomUUID } from "node:crypto";
import { once } from "node:events";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { after, before, describe, it } from "node:test";
import { fileURLToPath } from "node:url";

import pg from "pg";

import { ArquivoDoChatwoot, ProvisionadorDoChatwoot, ligarAtendimento, tenantDaConta } from "../src/hnd/index.ts";
import { ChaveDoLlmPeloProxy } from "../src/offboarding/index.ts";
import {
  CicloDoProvisionamento,
  DIREITOS_DO_PLANO,
  PLANO_INICIAL,
  resumoDaChave,
  type PortasDoProvisionamento,
  type ResultadoDoProvisionamento,
} from "../src/provisioning/index.ts";
import type { ConjuntoSql } from "../src/revisao/index.ts";
import { EnvSecretProvider, cofreDeEscritaDasChavesDoLlm } from "../src/secrets/index.ts";
import { comTenant } from "../src/tenant_guard/index.ts";
import { ChatwootFalso, ProjectoFalso, nomesDaLoja } from "../tests/atendimento.apoio.ts";
import { LiteLlmFalso } from "../tests/litellm.apoio.ts";
import { SQL_CASOS_POR_CRIAR, SQL_DESTRANCAR_PROVISIONAMENTO, SQL_TRANCAR_PROVISIONAMENTO } from "../src/provisioning/ciclo.ts";
import { SQL_LOJAS_POR_CONFERIR } from "../../../services/onboarding-web/src/atendimento.ts";
import { efeitosDoLote, montarProcesso } from "../../../services/onboarding-web/src/lote/processo.ts";
import { aceitarVigentes, criarCanal, ligar, poolDe } from "./apoio.ts";

let admin: pg.Client;
let lote: pg.Pool;
let app: pg.Pool;
const lojas: { caso: string; tenant: string }[] = [];

interface Loja {
  readonly caso: string;
  readonly tenant: string;
}

before(async () => {
  admin = await ligar("admin");
  lote = poolDe("batch", 6);
  app = poolDe("app", 6);
});

after(async () => {
  // Nada destes casos fica: os ensaios que vêm depois limpam as tabelas inteiras, e uma linha presa prendia-os.
  const casos = lojas.map((l) => l.caso);
  try {
    await admin.query("BEGIN");
    // As duas *append-only* recusam também ao dono: só o administrador lhes desliga os *triggers*, na base de ensaio.
    await admin.query("SET LOCAL session_replication_role = replica");
    await admin.query("DELETE FROM platform.review_decision_log WHERE case_id IN (SELECT id FROM platform.review_case WHERE onboarding_id = ANY($1::uuid[]))", [casos]);
    for (const tabela of ["review_case", "screening_decision", "kyc_check", "provisioning_step", "onboarding_gate"]) {
      await admin.query(`DELETE FROM platform.${tabela} WHERE onboarding_id = ANY($1::uuid[])`, [casos]);
    }
    await admin.query("SET LOCAL session_replication_role = origin");
    await admin.query("DELETE FROM platform.onboarding_case WHERE id = ANY($1::uuid[])", [casos]);
    await admin.query("COMMIT");
  } finally {
    await Promise.all([admin?.end(), lote?.end(), app?.end()]);
  }
});

/** Um registo na `fase`, sem loja: a forma em que a aprovação o deixa. */
async function registo(fase = "aprovado"): Promise<Loja> {
  const [caso, tenant] = [randomUUID(), randomUUID()];
  await admin.query(
    `INSERT INTO platform.onboarding_case
       (id, tenant_id, fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
     VALUES ($1, $2, $3, 'convite', 'Loja da Ana', 'alimentar', $4, $5, $4, $6)`,
    [caso, tenant, fase, randomBytes(40), randomBytes(32), randomBytes(32)],
  );
  await admin.query(
    `INSERT INTO platform.kyc_check (onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, resultado, versao_regras)
     VALUES ($1, $2, 'bi', $3, $4, 'k1_ok', '1.0.0')`,
    [caso, tenant, `t/${tenant}/kyc_documento/2026/11/${randomUUID()}`, randomBytes(32)],
  );
  lojas.push({ caso, tenant });
  return { caso, tenant };
}

/** O registo aprovado pela porta da aprovação, com tudo o que ela exige. Sai um `tenant.approved`. */
async function aprovado(): Promise<Loja> {
  const l = await registo("kyc_pendente");
  await admin.query(
    `INSERT INTO platform.screening_decision (tenant_id, onboarding_id, sujeito_tipo, sujeito_ref, decisao,
       regras, versao_politica, origem, conteudo_sha256)
     VALUES ($1, $2, 'categoria', 'alimentar', 'permitida', ARRAY['alimentar'], '1.0.0+ensaio', 'regra', $3)`,
    [l.tenant, l.caso, randomBytes(32)],
  );
  await aceitarVigentes(admin, l.tenant);
  const bd = await lote.connect();
  try {
    await comTenant(bd as never, l.tenant, () => bd.query("SELECT platform.advance_case($1, 'aprovar', 'ensaio')", [l.caso]));
  } finally {
    bd.release();
  }
  return l;
}

const fase = async (l: Loja) =>
  (await admin.query<{ fase: string }>("SELECT fase FROM platform.onboarding_case WHERE id = $1", [l.caso])).rows[0]?.fase;

const passos = async (l: Loja): Promise<Record<string, string>> =>
  Object.fromEntries(
    (await admin.query<{ step: string; dito: string }>(
      "SELECT step, status || ':' || attempt AS dito FROM platform.provisioning_step WHERE onboarding_id = $1", [l.caso],
    )).rows.map((r) => [r.step, r.dito]),
  );

const revisoes = async (l: Loja) =>
  (await admin.query<{ id: string; motivo_codigo: string; motivo_interno: string; estado: string }>(
    "SELECT id::text, motivo_codigo, motivo_interno, estado FROM platform.review_case WHERE onboarding_id = $1 ORDER BY criado_at", [l.caso],
  )).rows;

const TUDO_FEITO = (n = 1) => ({
  tenant_e_caso: `concluido:${n}`, chave_llm: `concluido:${n}`, conta_atendimento: `concluido:${n}`, entitlements: `concluido:${n}`,
});

/** O mundo de fora, com estado. */
class Mundo {
  readonly llm = new LiteLlmFalso();
  // A conta do Chatwoot é única na base inteira: cada mundo começa num número seu.
  readonly chatwoot = new ChatwootFalso(randomInt(1, 1_000_000) * 1_000);
  readonly atendimento = new ProjectoFalso();
  readonly chaves = new ProjectoFalso();

  async portas(): Promise<PortasDoProvisionamento> {
    const transporte = { base: "http://chatwoot:3000", tokenDaPlataforma: "plataforma", buscar: this.chatwoot.buscar };
    const cofreDeChaves = await cofreDeEscritaDasChavesDoLlm({
      base: new EnvSecretProvider({ ambiente: "prod", env: { KAMBA_SECRET_DOPPLER_LLM_CHAVES_ESCRITA: "chave-de-ensaio" } }),
      env: {},
      transporte: this.chaves.ler,
      transporteDeEscrita: this.chaves.escrever,
    });
    assert.ok(cofreDeChaves !== null);
    return {
      chaveDeLlm: new ChaveDoLlmPeloProxy({ base: "http://litellm:4000", chaveMestra: "mestra", buscar: this.llm.buscar }),
      cofreDeChaves,
      cofreDoAtendimento: await this.atendimento.cofre(),
      provisionador: (tenantId) =>
        new ProvisionadorDoChatwoot({
          ...transporte,
          urlDeSaida: `http://hnd/${tenantId}`,
          palavraPasseDoUtilizador: async () => "palavra-de-ensaio",
        }),
      arquivo: new ArquivoDoChatwoot(transporte),
      orcamento: 7,
    };
  }

  contas(l: Loja): number {
    return this.chatwoot.contas.filter((c) => tenantDaConta(c.name) === l.tenant).length;
  }

  segredos(): string[] {
    return [...this.chatwoot.segredos(), ...Object.values(this.chaves.segredos)];
  }
}

const nomeDaChave = (l: Loja) => `LITELLM_VIRTUAL_KEY__${l.tenant.replaceAll("-", "_").toUpperCase()}`;

function processo(provisionamento: PortasDoProvisionamento | "sem_configuracao" | "desligado" | undefined, dePool: pg.Pool = lote) {
  return montarProcesso({
    lote: dePool as unknown as ConjuntoSql,
    app: app as unknown as ConjuntoSql,
    efeitos: efeitosDoLote(dePool as unknown as ConjuntoSql, { carenciaMs: 0 }),
    log: { warn: () => {} },
    ...(provisionamento === undefined ? {} : { provisionamento }),
  });
}

interface ComoCorre {
  readonly dePool?: ConjuntoSql;
  readonly esperas?: readonly [number, number];
  readonly nascidas?: string[];
}

/**
 * O ciclo lido de `src`. O `processo` traz o de `dist`: prova a montagem, e não vê uma mutação do ciclo. Cada
 * ramo do ciclo mede-se por aqui.
 */
function doCodigo(portas: PortasDoProvisionamento | "sem_configuracao" | "desligado", o: ComoCorre = {}): CicloDoProvisionamento {
  return new CicloDoProvisionamento({
    lote: o.dePool ?? (lote as unknown as ConjuntoSql), app: app as unknown as ConjuntoSql, portas,
    servico: processo(undefined).servico,
    aoNascer: async (tenantId) => void o.nascidas?.push(tenantId),
    ...(o.esperas === undefined ? {} : { esperas: o.esperas }),
  });
}

const semEsperas = (portas: PortasDoProvisionamento) => doCodigo(portas, { esperas: [0, 0] });

/** Um *trigger* guarda o `fase_at`: só sem ele se envelhece um caso. */
async function envelhecer(...casos: string[]): Promise<void> {
  await admin.query("SET session_replication_role = replica");
  await admin.query("UPDATE platform.onboarding_case SET fase_at = now() - interval '31 minutes' WHERE id = ANY($1::uuid[])", [casos]);
  await admin.query("RESET session_replication_role");
}

/** O que uma loja nascida tem, em cada sítio, e só uma vez. */
async function nasceu(m: Mundo, l: Loja): Promise<void> {
  const { rows } = await admin.query(
    `SELECT t.nome, t.tipo, t.estado, t.plano, t.litellm_key_id, t.chatwoot_account_id::int AS conta, a.account_id::int AS ligada,
            (SELECT count(*)::int FROM platform.tenants x WHERE x.id = t.id) AS linhas
       FROM platform.tenants t JOIN platform.handoff_accounts a ON a.tenant_id = t.id WHERE t.id = $1`, [l.tenant],
  );
  const valor = m.chaves.segredos[`KAMBA_SECRET_${nomeDaChave(l)}`];
  assert.ok(valor !== undefined, "a chave está no cofre");
  const conta = m.chatwoot.contas.find((c) => tenantDaConta(c.name) === l.tenant)?.id;
  assert.deepEqual(rows, [{
    nome: "Loja da Ana", tipo: "pme", estado: "onboarding", plano: PLANO_INICIAL, litellm_key_id: resumoDaChave(valor),
    conta, ligada: conta, linhas: 1,
  }]);
  assert.equal(m.contas(l), 1);
  assert.deepEqual(m.llm.de(l.tenant).map((k) => [k["token"], (k["metadata"] as { tenant_id: string }).tenant_id]), [
    [resumoDaChave(valor), l.tenant],
  ]);
  assert.deepEqual(m.atendimento.nomes().filter((n) => nomesDaLoja(l.tenant).includes(n)), nomesDaLoja(l.tenant));
  const direitos = await admin.query<{ modulo: string; limites: unknown }>(
    "SELECT modulo, limites FROM platform.entitlements WHERE tenant_id = $1 AND ativo", [l.tenant],
  );
  assert.deepEqual(Object.fromEntries(direitos.rows.map((d) => [d.modulo, d.limites])), DIREITOS_DO_PLANO[PLANO_INICIAL]);
}

const sossegada = (r: ResultadoDoProvisionamento) => assert.deepEqual(r.falhas, []);

describe("de um registo aprovado a uma loja, contra a base (KAM-530)", () => {
  it("KAM-530: um registo aprovado sem evento dá uma loja com tudo, pára em aguarda_es, e repetir não faz nada", async () => {
    const m = new Mundo();
    const l = await registo();
    const p = processo(await m.portas());
    sossegada(await p.cicloDoProvisionamento.correr());
    await nasceu(m, l);
    assert.deepEqual(await passos(l), TUDO_FEITO());
    const nivel = await admin.query("SELECT nivel FROM platform.trust_level WHERE tenant_id = $1", [l.tenant]);
    assert.deepEqual(nivel.rows, [{ nivel: 0 }], "nasce com nível, e não só na volta do dia seguinte");
    await p.ciclo.correr();
    assert.equal(await fase(l), "aguarda_es");
    const [pedidosAoChatwoot, pedidosAoLlm] = [m.chatwoot.pedidos.length, m.llm.pedidos.length];
    assert.equal((await p.cicloDoProvisionamento.correr()).criadas, 0);
    assert.deepEqual([m.chatwoot.pedidos.length, m.llm.pedidos.length], [pedidosAoChatwoot, pedidosAoLlm]);
  });

  it("KAM-595: a loja nasce com uma conta para receber, vazia e uma só, e sem sinal de mudança de conta", async () => {
    const m = new Mundo();
    const l = await registo();
    const portas = await m.portas();
    const contas = async () =>
      (await admin.query(
        "SELECT provider, estado, beneficiary_kind, iban, manual_instrucoes, liquidacao_destino FROM platform.payment_accounts WHERE tenant_id = $1 ORDER BY criado_at", [l.tenant],
      )).rows;
    const vazia = { provider: "manual", estado: "ativo", beneficiary_kind: "pme", iban: null, manual_instrucoes: null, liquidacao_destino: "conta_pme_fora_plataforma" };
    sossegada(await doCodigo(portas).correr());
    assert.deepEqual(await contas(), [vazia]);
    // Uma loja criada antes disto ganha-a na volta seguinte, também com a criação de lojas desligada, e duas voltas dão uma.
    await admin.query("DELETE FROM platform.payment_accounts WHERE tenant_id = $1", [l.tenant]);
    (await Promise.all([doCodigo("desligado").correr(), doCodigo("desligado").correr()])).forEach(sossegada);
    assert.deepEqual(await contas(), [vazia]);
    const sinais = await admin.query("SELECT 1 FROM platform.ts_signal WHERE tenant_id = $1", [l.tenant]);
    assert.equal(sinais.rows.length, 0);
    // A página do dono já aceita o IBAN: sem a conta, a base respondia `sem_conta`.
    const pedido = await comTenant(admin as never, l.tenant, () =>
      admin.query("SELECT platform.conta_bancaria_pedir('Banco de Ensaio', 'Ana', 'AO06004400006729503010102', repeat('a', 64)) AS dito"));
    assert.equal((pedido as { rows: { dito: string }[] }).rows[0]?.dito, "pedido");
    await admin.query("DELETE FROM platform.payment_account_changes WHERE tenant_id = $1", [l.tenant]);
    // Desfeita, deixa de receber, e a revogada não volta. Ganho o recurso, tem outra.
    await admin.query("UPDATE platform.onboarding_case SET fase = 'rejeitado' WHERE id = $1", [l.caso]);
    sossegada(await doCodigo(portas).correr());
    assert.deepEqual((await contas()).map((c) => c.estado), ["revogado"]);
    sossegada(await doCodigo(portas).correr());
    assert.deepEqual((await contas()).map((c) => c.estado), ["revogado"]);
    await admin.query("UPDATE platform.onboarding_case SET fase = 'aprovado' WHERE id = $1", [l.caso]);
    sossegada(await doCodigo(portas).correr());
    assert.deepEqual((await contas()).map((c) => c.estado), ["revogado", "ativo"]);
  });

  it("KAM-595: uma loja que já abriu, ou que a saga não criou, fica como está", async () => {
    const m = new Mundo();
    const l = await registo();
    sossegada(await doCodigo(await m.portas()).correr());
    const quantas = async () => (await admin.query("SELECT 1 FROM platform.payment_accounts WHERE tenant_id = $1", [l.tenant])).rows.length;
    for (const antes of [
      "UPDATE platform.tenants SET primeira_activacao_at = now() WHERE id = $1",
      "UPDATE platform.tenants SET primeira_activacao_at = NULL, estado = 'suspenso' WHERE id = $1",
    ]) {
      await admin.query("DELETE FROM platform.payment_accounts WHERE tenant_id = $1", [l.tenant]);
      await admin.query("SET session_replication_role = replica");
      await admin.query(antes, [l.tenant]);
      await admin.query("RESET session_replication_role");
      sossegada(await doCodigo("desligado").correr());
      assert.equal(await quantas(), 0, antes);
    }
    await admin.query("SET session_replication_role = replica");
    await admin.query("UPDATE platform.tenants SET estado = 'onboarding' WHERE id = $1", [l.tenant]);
    await admin.query("DELETE FROM platform.provisioning_step WHERE onboarding_id = $1", [l.caso]);
    await admin.query("RESET session_replication_role");
    sossegada(await doCodigo("desligado").correr());
    assert.equal(await quantas(), 0, "sem o passo da saga");
    // Arruma-se: sem os passos, os ensaios seguintes criavam-na outra vez.
    await admin.query("UPDATE platform.onboarding_case SET fase = 'cancelado' WHERE id = $1", [l.caso]);
  });

  it("KAM-530: dois processos ao mesmo tempo e duas lojas dão uma de cada, sem misturar nada", async () => {
    const m = new Mundo();
    const [a, b] = [await registo(), await registo()];
    const outroLote = poolDe("batch", 4);
    try {
      const portas = await m.portas();
      const voltas = await Promise.all([
        processo(portas).cicloDoProvisionamento.correr(), processo(portas, outroLote).cicloDoProvisionamento.correr(),
      ]);
      voltas.forEach(sossegada);
      assert.equal(voltas[0].criadas + voltas[1].criadas, 2);
    } finally {
      await outroLote.end();
    }
    for (const l of [a, b]) {
      await nasceu(m, l);
      assert.deepEqual(await passos(l), TUDO_FEITO(), "cada passo correu uma vez");
    }
    assert.equal(m.chatwoot.contas.length, 2);
    assert.equal(m.llm.chaves.length, 2);
  });

  it("KAM-530: um caso que outro processo tem não se toca, e um que ele já acabou não se repete", async () => {
    const m = new Mundo();
    const l = await registo();
    const portas = await m.portas();
    const nascidas: string[] = [];
    await admin.query(SQL_TRANCAR_PROVISIONAMENTO, [l.caso]);
    try {
      sossegada(await doCodigo(portas, { nascidas }).correr());
      assert.deepEqual([await passos(l), nascidas], [{}, []], "a tranca é de outro");
    } finally {
      await admin.query(SQL_DESTRANCAR_PROVISIONAMENTO, [l.caso]);
    }
    // Entre a lista e a tranca, outro processo cria a loja toda.
    let outro: Promise<ResultadoDoProvisionamento> | null = null;
    const atrasado = {
      query: async (texto: string, valores?: readonly unknown[]) => {
        const r = await lote.query(texto, valores as unknown[]);
        if (texto === SQL_CASOS_POR_CRIAR) await (outro ??= doCodigo(portas, { nascidas }).correr());
        return r;
      },
      connect: () => lote.connect(),
    } as unknown as ConjuntoSql;
    const segunda = await doCodigo(portas, { nascidas, dePool: atrasado }).correr();
    sossegada(segunda);
    assert.deepEqual([(await outro!).criadas, segunda.criadas], [1, 0]);
    assert.deepEqual(nascidas, [l.tenant], "nasce uma vez, e com nível");
    await nasceu(m, l);
  });

  it("KAM-530: um processo morto entre o efeito e o registo dele não duplica nada, em cada passo", async () => {
    const m = new Mundo();
    const l = await registo();
    const ciclo = processo(await m.portas()).cicloDoProvisionamento;
    sossegada(await ciclo.correr());
    for (const [i, passo] of ["tenant_e_caso", "chave_llm", "conta_atendimento", "entitlements"].entries()) {
      // O que a morte deixa: o efeito feito, o passo aberto, e os seguintes por começar.
      await admin.query(
        `DELETE FROM platform.provisioning_step WHERE onboarding_id = $1
            AND array_position(ARRAY['tenant_e_caso','chave_llm','conta_atendimento','entitlements'], step) > $2`, [l.caso, i + 1],
      );
      await admin.query(
        "UPDATE platform.provisioning_step SET status = 'em_curso', external_id = NULL WHERE onboarding_id = $1 AND step = $2",
        [l.caso, passo],
      );
      sossegada(await ciclo.correr());
      await nasceu(m, l);
      assert.equal((await passos(l))[passo], "concluido:2");
    }
    assert.equal(m.llm.pedidos.filter((x) => x === "/key/generate").length, 1, "a chave não se reemitiu");
  });

  it("KAM-530: um passo que falha espera, à terceira abre um caso com o passo e a causa, e uma pessoa repete-o", async () => {
    const m = new Mundo();
    const [l, outra] = [await registo(), await registo()];
    const portas = await m.portas();
    m.chatwoot.falhaEm = "POST /accounts/inboxes";
    const comEsperas = doCodigo(portas);
    await comEsperas.correr();
    assert.equal((await passos(l))["conta_atendimento"], "falhado:1");
    await comEsperas.correr();
    assert.equal((await passos(l))["conta_atendimento"], "falhado:1", "a segunda tentativa espera");
    const ciclo = semEsperas(portas);
    await ciclo.correr();
    const r = await ciclo.correr();
    assert.equal((await passos(l))["conta_atendimento"], "escalado:3");
    assert.deepEqual(r.escaladas.map((e) => e.tenantId).sort(), [l.tenant, outra.tenant].sort());
    assert.equal(r.paradas?.escalada, 2);
    const segunda = await ciclo.correr();
    assert.deepEqual(segunda.escaladas, [], "um caso por paragem");
    const [aberta, ...mais] = await revisoes(l);
    assert.ok(aberta !== undefined && mais.length === 0);
    assert.match(aberta.motivo_codigo, /^saga:conta_atendimento/);
    assert.match(aberta.motivo_interno, /conta_atendimento falhou tres vezes; causa=RespostaInesperadaError/);
    const escrito = JSON.stringify([
      await revisoes(l), (await admin.query("SELECT * FROM platform.provisioning_step WHERE onboarding_id = $1", [l.caso])).rows,
    ]);
    for (const segredo of m.segredos()) assert.ok(!escrito.includes(segredo), "um segredo no que se guardou da falha");

    // Uma pessoa manda repetir (a consola mede-se em `db/tests_pagamentos`); a outra fica à espera.
    m.chatwoot.falhaEm = null;
    await decidir(l, aberta.id, "repetir");
    sossegada(await ciclo.correr());
    await nasceu(m, l);
    assert.equal(m.contas(outra), 1);
    assert.equal((await passos(outra))["conta_atendimento"], "escalado:3");
  });

  it("KAM-530: desfazer apaga a chave, a conta e os segredos de uma loja a meio, e não toca na outra", async () => {
    const m = new Mundo();
    const viva = await registo();
    const portas = await m.portas();
    const ciclo = semEsperas(portas);
    sossegada(await ciclo.correr());
    const l = await registo();
    m.chatwoot.falhaEm = "POST /accounts/inboxes";
    for (let i = 0; i < 3; i += 1) await ciclo.correr();
    assert.equal(m.contas(l), 1, "a conta ficou criada pelo passo que falhou");
    await decidir(l, (await revisoes(l))[0]!.id, "desfazer");
    assert.equal(await fase(l), "cancelado");
    // Com o LiteLLM em baixo nada se dá por apagado, e a volta seguinte repete.
    m.llm.falhaEm = "/key/delete";
    const falhada = await ciclo.correr();
    assert.deepEqual([falhada.desfeitas, falhada.falhas.map((f) => f.tenantId)], [0, [l.tenant]]);
    assert.equal(m.llm.de(l.tenant).length, 1);
    m.llm.falhaEm = null;
    const feita = await ciclo.correr();
    assert.deepEqual([feita.desfeitas, feita.falhas], [1, []]);
    assert.deepEqual([m.contas(l), m.llm.de(l.tenant).length], [0, 0]);
    assert.deepEqual(m.atendimento.nomes(), nomesDaLoja(viva.tenant));
    assert.deepEqual(m.chaves.nomes(), [nomeDaChave(viva)]);
    assert.deepEqual(Object.values(await passos(l)).map((x) => x.split(":")[0]), ["compensado", "compensado", "compensado"]);
    const { rows } = await admin.query(
      `SELECT t.estado, t.litellm_key_id, t.chatwoot_account_id, (SELECT count(*)::int FROM platform.handoff_accounts a WHERE a.tenant_id = t.id) AS ligadas
         FROM platform.tenants t WHERE t.id = $1`, [l.tenant],
    );
    assert.deepEqual(rows, [{ estado: "onboarding", litellm_key_id: null, chatwoot_account_id: null, ligadas: 0 }]);
    await nasceu(m, viva);
    assert.equal((await ciclo.correr()).desfeitas, 0);
    // O comando do KAM-448 não a liga outra vez: o ciclo já não apagava essa conta.
    const bd = await app.connect();
    try {
      await assert.rejects(
        ligarAtendimento({ bd: bd as never, cofre: portas.cofreDoAtendimento, provisionador: portas.provisionador(l.tenant), tenantId: l.tenant }),
        /registo_fechado/,
      );
    } finally {
      bd.release();
    }
    assert.ok(!(await lote.query<{ id: string }>(SQL_LOJAS_POR_CONFERIR)).rows.some((x) => x.id === l.tenant));
  });

  it("KAM-537: uma loja que falha antes de existir abre caso; repetida nasce, e desfeita não deixa nada", async () => {
    const m = new Mundo();
    const [l, outra] = [await registo(), await registo()];
    // A base recusa a linha destas duas lojas: é a única maneira de o primeiro passo falhar.
    await admin.query(`CREATE FUNCTION public.recusa_loja() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
      IF NEW.id IN ('${l.tenant}', '${outra.tenant}') THEN RAISE EXCEPTION 'cheia' USING ERRCODE = '53100'; END IF; RETURN NEW; END $$`);
    await admin.query("CREATE TRIGGER recusa_loja BEFORE INSERT ON platform.tenants FOR EACH ROW EXECUTE FUNCTION public.recusa_loja()");
    const ciclo = semEsperas(await m.portas());
    try {
      for (let i = 0; i < 3; i += 1) await ciclo.correr();
      assert.deepEqual([await passos(l), await passos(outra)], [{ tenant_e_caso: "escalado:3" }, { tenant_e_caso: "escalado:3" }]);
    } finally {
      await admin.query("DROP TRIGGER recusa_loja ON platform.tenants");
      await admin.query("DROP FUNCTION public.recusa_loja()");
    }
    const [dela, daOutra] = [(await revisoes(l))[0]!, (await revisoes(outra))[0]!];
    assert.match(dela.motivo_interno, /tenant_e_caso falhou tres vezes; causa=sql_53100/);
    await decidir(l, dela.id, "repetir");
    await decidir(outra, daOutra.id, "desfazer");
    const r = await ciclo.correr();
    assert.deepEqual([r.criadas, r.desfeitas, r.falhas], [1, 1, []]);
    await nasceu(m, l);
    assert.equal(await fase(outra), "cancelado");
    assert.deepEqual(await passos(outra), { tenant_e_caso: "compensado:3" });
    assert.deepEqual([m.contas(outra), m.llm.de(outra.tenant).length], [0, 0]);
    assert.equal((await admin.query("SELECT 1 FROM platform.tenants WHERE id = $1", [outra.tenant])).rowCount, 0);
  });

  it("KAM-530: uma loja rejeitada depois de aprovada desfaz-se, e o recurso ganho volta a criá-la", async () => {
    const m = new Mundo();
    const l = await registo();
    const ciclo = semEsperas(await m.portas());
    sossegada(await ciclo.correr());
    await admin.query("UPDATE platform.onboarding_case SET fase = 'rejeitado' WHERE id = $1", [l.caso]);
    assert.equal((await ciclo.correr()).desfeitas, 1);
    assert.deepEqual([m.contas(l), m.llm.de(l.tenant).length], [0, 0]);
    assert.deepEqual([m.atendimento.nomes(), m.chaves.nomes()], [[], []], "nem os segredos, que esta chegou a ter");
    await admin.query("UPDATE platform.onboarding_case SET fase = 'aprovado' WHERE id = $1", [l.caso]);
    assert.equal((await ciclo.correr()).criadas, 1);
    await nasceu(m, l);
    assert.deepEqual(await passos(l), TUDO_FEITO());
  });

  it("KAM-530: a parar, a volta em curso acaba e não começa outro caso; e uma recusa ao desfazer diz a causa", async () => {
    const m = new Mundo();
    const [l, outra] = [await registo(), await registo()];
    const portas = await m.portas();
    const parado = semEsperas(portas);
    let acabou = false;
    const volta = parado.correr().then((r) => ((acabou = true), r));
    await parado.parar();
    assert.ok(acabou, "parar esperou pela volta");
    assert.equal((await volta).criadas, 0);
    assert.deepEqual(await passos(l), {});

    const ciclo = semEsperas(portas);
    sossegada(await ciclo.correr());
    // Duas linhas não podem ter a mesma conta: a da outra loja sai do caminho.
    await admin.query("UPDATE platform.handoff_accounts SET account_id = account_id + 100000 WHERE tenant_id = $1", [outra.tenant]);
    const daOutra = (await admin.query<{ id: number }>("SELECT chatwoot_account_id::int AS id FROM platform.tenants WHERE id = $1", [outra.tenant])).rows[0]!.id;
    await admin.query("UPDATE platform.handoff_accounts SET account_id = $2 WHERE tenant_id = $1", [l.tenant, daOutra]);
    await admin.query("UPDATE platform.onboarding_case SET fase = 'cancelado' WHERE id = $1", [l.caso]);
    assert.deepEqual((await ciclo.correr()).falhas, [{ tenantId: l.tenant, codigo: "conta_de_outra" }]);
    assert.equal(m.contas(outra), 1);
    // Arruma-se: por desfazer, entrava nas contagens dos ensaios seguintes.
    await admin.query("DELETE FROM platform.provisioning_step WHERE onboarding_id = $1", [l.caso]);
  });

  it("KAM-530: uma loja com canal, ou já aberta, nunca se cria nem se desfaz", async () => {
    const m = new Mundo();
    const portas = await m.portas();
    const [comCanal, aberta] = [await registo(), await registo()];
    const ciclo = semEsperas(portas);
    sossegada(await ciclo.correr());
    await criarCanal(admin, comCanal.tenant);
    await aceitarVigentes(admin, aberta.tenant);
    await admin.query("UPDATE platform.tenants SET estado = 'ativo' WHERE id = $1", [aberta.tenant]);
    await admin.query("UPDATE platform.onboarding_case SET fase = 'cancelado' WHERE id = ANY($1::uuid[])", [[comCanal.caso, aberta.caso]]);
    // Antes da meia hora não contava nenhuma, com canal ou sem ele.
    await envelhecer(comCanal.caso, aberta.caso);
    const { desfeitas, paradas } = await ciclo.correr();
    assert.deepEqual([desfeitas, paradas?.por_desfazer], [0, 0]);
    await nasceu(m, comCanal);
    assert.equal(m.contas(aberta), 1);
    // Um caso aprovado que aponta para uma loja a funcionar não lhe mexe.
    await admin.query("DELETE FROM platform.provisioning_step WHERE onboarding_id = $1", [aberta.caso]);
    await admin.query("UPDATE platform.onboarding_case SET fase = 'aprovado' WHERE id = $1", [aberta.caso]);
    assert.equal((await ciclo.correr()).criadas, 0);
    assert.deepEqual(await passos(aberta), {});
  });

  it("KAM-530: desligado ou sem configuração não cria nada nem gasta tentativas, e conta quem espera", async () => {
    // As lojas já criadas pelos ensaios de cima seguem: até aí a contagem tem-nas por criar.
    await processo(undefined).ciclo.correr();
    const l = await registo();
    for (const [motivo, ciclo] of [
      ["sem_configuracao", doCodigo("sem_configuracao")], ["desligado", doCodigo("desligado")],
      ["sem_configuracao", processo("sem_configuracao").cicloDoProvisionamento], ["desligado", processo(undefined).cicloDoProvisionamento],
    ] as const) {
      const r = await ciclo.correr();
      const { paradas } = r;
      sossegada(r);
      assert.equal(paradas?.[motivo], 1);
      assert.equal((paradas?.sem_configuracao ?? 0) + (paradas?.desligado ?? 0), 1);
    }
    assert.deepEqual(await passos(l), {});
    assert.equal((await admin.query("SELECT 1 FROM platform.tenants WHERE id = $1", [l.tenant])).rows.length, 0);
    await envelhecer(l.caso);
    const m = new Mundo();
    m.llm.falhaEm = "/key/list";
    assert.equal((await processo(await m.portas()).cicloDoProvisionamento.correr()).paradas?.atrasada, 1);
    assert.equal((await passos(l))["chave_llm"], "falhado:1");
    // Acaba-se: por criar, entrava na contagem do processo verdadeiro, mais abaixo.
    sossegada(await semEsperas(await new Mundo().portas()).correr());
    await processo(undefined).ciclo.correr();
  });
});

/** O que a consola faz: `platform.revisao_saga_decidir`, no tenant do caso. */
async function decidir(l: Loja, revisao: string, decisao: "repetir" | "desfazer"): Promise<void> {
  await comTenant(admin as never, l.tenant, () =>
    admin.query("SELECT platform.revisao_saga_decidir($1, $2, 'ensaio do ciclo', 'ana')", [revisao, decisao]));
}

/** Um duplo servido por HTTP, para o processo verdadeiro. `segurar` prende a resposta a um pedido já aplicado. */
class Servidor {
  readonly #servidor: Server;
  segurar: ((dito: string) => boolean) | null = null;
  seguro: () => void = () => {};

  constructor(responder: (url: string, init: RequestInit) => Promise<Response>) {
    this.#servidor = createServer((pedido, resposta) => {
      void (async () => {
        const partes: Buffer[] = [];
        for await (const p of pedido) partes.push(p as Buffer);
        const corpo = Buffer.concat(partes).toString("utf8");
        const r = await responder(`http://duplo${pedido.url}`, { method: pedido.method, ...(corpo === "" ? {} : { body: corpo }) } as RequestInit);
        if (this.segurar?.(`${pedido.method} ${pedido.url}`) === true) {
          this.segurar = null;
          this.seguro();
          return;
        }
        resposta.writeHead(r.status, { "content-type": "application/json" });
        resposta.end(await r.text());
      })();
    });
  }

  async abrir(): Promise<string> {
    this.#servidor.listen(0, "127.0.0.1");
    await once(this.#servidor, "listening");
    return `http://127.0.0.1:${(this.#servidor.address() as AddressInfo).port}`;
  }

  fechar(): void {
    this.#servidor.closeAllConnections();
    this.#servidor.close();
  }
}

/** O `fetch` do processo com o Doppler trocado: o endereço dele é fixo no código, e não há Doppler aqui. */
const DOPPLER_DO_ENSAIO = `data:text/javascript,${encodeURIComponent(
  `const real = globalThis.fetch;
   globalThis.fetch = (url, init) => real(String(url).replace("https://api.doppler.com", process.env.ENSAIO_DOPPLER), init);`,
)}`;

describe("a criação de lojas pelo processo verdadeiro (KAM-530)", () => {
  const m = new Mundo();
  const llm = new Servidor(m.llm.buscar as never);
  const chatwoot = new Servidor(m.chatwoot.buscar as never);
  const doppler = new Servidor(async (url, init) => {
    const u = new URL(url);
    const daEscrita = init.body === undefined ? null : (JSON.parse(String(init.body)) as { project?: string });
    const projecto = (u.searchParams.get("project") ?? daEscrita?.project) === "kamba-atendimento" ? m.atendimento : m.chaves;
    const r = await (init.method === "GET"
      ? projecto.ler({ url, cabecalhos: {} })
      : projecto.escrever({ url, metodo: init.method as never, cabecalhos: {}, corpo: String(init.body ?? "") }));
    return new Response(r.status === 204 ? null : r.corpo, { status: r.status });
  });
  let ambiente: Record<string, string>;
  const filhos: ChildProcess[] = [];

  before(async () => {
    const url = (papel: string, senha: string) => {
      // Pela `URL`: a senha vem do ambiente do gate, e o `scan_secrets` recusa uma credencial embutida no texto.
      const u = new URL(`postgresql://${process.env.KAMBA_DB_HOST ?? "127.0.0.1"}:${process.env.KAMBA_DB_PORT ?? "5432"}/${process.env.KAMBA_DB_NAME}`);
      u.username = papel;
      u.password = process.env[senha] ?? "";
      return u.toString();
    };
    ambiente = {
      PATH: process.env.PATH ?? "",
      KAMBA_AMBIENTE: "prod",
      KAMBA_SMS_ENVIO: "desligado",
      KAMBA_LOTE_DB_URL: url("kamba_batch", "KAMBA_SECRET_DB_BATCH_PASSWORD"),
      KAMBA_LOTE_APP_DB_URL: url("kamba_app", "KAMBA_SECRET_DB_APP_PASSWORD"),
      KAMBA_QUEUE_URL: "redis://127.0.0.1:1",
      HOST: "127.0.0.1",
      LOTE_INTERVALO_MS: "1000",
      KAMBA_PROVISIONAMENTO: "ligado",
      KAMBA_LLM_MENSALIDADE_USD_FREE: "49",
      KAMBA_LLM_PROXY_URL: await llm.abrir(),
      KAMBA_CHATWOOT_URL: await chatwoot.abrir(),
      KAMBA_HND_CALLBACK_URL: "http://hnd:8090",
      ENSAIO_DOPPLER: await doppler.abrir(),
      ...Object.fromEntries(
        ["LITELLM_MASTER_KEY", "CHATWOOT_PLATFORM_TOKEN", "DOPPLER_LLM_CHAVES_ESCRITA", "DOPPLER_ATENDIMENTO_ESCRITA"].map((n) => [
          `KAMBA_SECRET_${n}`, `ensaio-${n.toLowerCase()}`,
        ]),
      ),
    };
  });

  after(() => {
    for (const f of filhos) if (f.exitCode === null && f.signalCode === null) f.kill("SIGKILL");
    [llm, chatwoot, doppler].forEach((s) => s.fechar());
  });

  async function arrancar(mais: Record<string, string> = {}) {
    const sonda = createServer().listen(0, "127.0.0.1");
    await once(sonda, "listening");
    const { port } = sonda.address() as AddressInfo;
    sonda.close();
    const ficheiro = fileURLToPath(new URL("../../../services/onboarding-web/src/lote.ts", import.meta.url));
    const filho = spawn(process.execPath, ["--import", DOPPLER_DO_ENSAIO, ficheiro], {
      env: { ...ambiente, LOTE_PORT: String(port), ...mais }, stdio: ["ignore", "pipe", "pipe"],
    });
    filhos.push(filho);
    const p = { filho, porta: port, saida: "" };
    for (const fluxo of [filho.stdio[1], filho.stdio[2]]) fluxo?.on("data", (b: Buffer) => (p.saida += b.toString("utf8")));
    return p;
  }

  /** O que um processo disse, sem a queixa da fila em baixo, que aqui é de propósito. */
  const dito = (saida: string) => saida.split("\n").filter((x) => x.includes('"outcome"')).join("\n").slice(-4000);

  /** Espera por um facto da base ou do processo, no máximo meio minuto. */
  async function ate(oQue: string, prova: () => Promise<boolean>, saida: () => string): Promise<void> {
    for (let i = 0; i < 100; i += 1) {
      if (await prova()) return;
      await new Promise((r) => setTimeout(r, 250));
    }
    assert.fail(`${oQue}: não chegou.\n${saida().split("\n").filter((x) => x.startsWith("saga_lojas")).join("\n")}\n${dito(saida())}`);
  }

  it("KAM-530: o processo de produção morto a criar a conta, e dois a seguir, dão uma loja; com o canal, sai um tenant.provisioned", async () => {
    const l = await aprovado();
    const emitidos = async (tipo: string) =>
      (await admin.query("SELECT 1 FROM platform.events_outbox WHERE tenant_id = $1 AND tipo = $2", [l.tenant, tipo])).rows.length;
    assert.equal(await emitidos("tenant.approved"), 1);
    // A conta fica criada no Chatwoot, a resposta não chega, e o processo morre sem escrever nada.
    const preso = new Promise<void>((r) => (chatwoot.seguro = r));
    chatwoot.segurar = (dito) => dito === "POST /platform/api/v1/accounts";
    const primeiro = await arrancar();
    await Promise.race([
      preso,
      once(primeiro.filho, "exit").then(() => assert.fail(`o processo saiu:\n${dito(primeiro.saida)}`)),
      new Promise((_, nao) => setTimeout(() => nao(new Error(`não chegou ao Chatwoot:\n${dito(primeiro.saida)}`)), 25_000).unref()),
    ]);
    primeiro.filho.kill("SIGKILL");
    await once(primeiro.filho, "exit");
    assert.equal(m.contas(l), 1);
    assert.equal((await passos(l))["conta_atendimento"], "em_curso:1");

    const dois = await Promise.all([arrancar(), arrancar()]);
    const saidas = () => dois.map((p) => p.saida).join("\n---\n");
    await ate("aguarda_es", async () => (await fase(l)) === "aguarda_es", saidas);
    await nasceu(m, l);
    assert.deepEqual(await passos(l), { ...TUDO_FEITO(), conta_atendimento: "concluido:2" });
    const metricas = await (await fetch(`http://127.0.0.1:${dois[0].porta}/metrics`)).text();
    assert.match(metricas, /^saga_lojas_paradas\{motivo="sem_configuracao"\} 0$/m);

    // Dali em diante é o KAM-443: a linha do canal, e o mesmo processo emite o evento, uma vez.
    await criarCanal(admin, l.tenant);
    await ate("aguarda_catalogo", async () => (await fase(l)) === "aguarda_catalogo", saidas);
    await new Promise((r) => setTimeout(r, 2_500));
    assert.equal(await emitidos("tenant.provisioned"), 1);

    for (const p of dois) p.filho.kill("SIGTERM");
    for (const p of dois) if (p.filho.exitCode === null) await once(p.filho, "exit");
    assert.deepEqual(dois.map((p) => p.filho.exitCode), [0, 0]);
    const tudo = primeiro.saida + saidas();
    assert.match(tudo, /"outcome":"provisionamento_ligado"/);
    for (const segredo of [...m.segredos(), ...Object.entries(ambiente).filter(([n]) => n.startsWith("KAMBA_SECRET_")).map(([, v]) => v)]) {
      assert.ok(!tudo.includes(segredo), "um segredo no registo do processo");
    }
  });

  it("KAM-530: sem uma das configurações o processo diz qual falta, arranca, e não começa loja nenhuma", async () => {
    const l = await registo();
    // Um `/key/list` não começa nada: a leitura dos tectos (KAM-571) faz um ao arrancar.
    const pedidos = () => m.llm.pedidos.filter((x) => x !== "/key/list").length + m.chatwoot.pedidos.length;
    const antes = pedidos();
    const p = await arrancar({ KAMBA_LLM_MENSALIDADE_USD_FREE: "" });
    let metricas = "";
    await ate("a contagem", async () => {
      metricas = await fetch(`http://127.0.0.1:${p.porta}/metrics`).then((r) => r.text(), () => "");
      return /^saga_lojas_paradas\{motivo="sem_configuracao"\} 1$/m.test(metricas);
    }, () => p.saida + metricas);
    p.filho.kill("SIGTERM");
    await once(p.filho, "exit");
    assert.match(p.saida, /"outcome":"provisionamento_sem_configuracao".*kamba_llm_mensalidade_usd_free|kamba_llm_mensalidade_usd_free.*"outcome":"provisionamento_sem_configuracao"/);
    assert.deepEqual(await passos(l), {});
    assert.equal(pedidos(), antes);
  });
});
