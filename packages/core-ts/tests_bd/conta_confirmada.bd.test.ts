/**
 * A mudança de conta que o dono confirmou no WhatsApp (KAM-504), com os ciclos do
 * processo de lote e as funções da base que o painel e o AGR chamam.
 *
 * **O que só aqui se prova:** quantas mudanças confirmadas forem, a loja fica
 * sem passo automático e no nível de confiança em que estava, e há um caso para
 * uma pessoa ver. As mesmas, por fora da função, dão o que davam. O que faz um
 * sinal ser destes mede-o o `db/tests_pagamentos/test_transferencia.py`.
 */

import assert from "node:assert/strict";
import { createHash, randomBytes, randomUUID } from "node:crypto";
import { after, before, describe, it } from "node:test";

import pg from "pg";

import { BASE_DESCARTAVEL, activarTenant, criarTenant, ligar } from "./apoio.ts";
import { CicloDaConfianca, MetricasDaConfianca, RecalculoDaConfianca } from "../src/confianca/index.ts";
import { AuditoriaSql, OnboardingsSql, RevisaoSql, ServicoDeRevisao, type ConjuntoSql, type Revisor } from "../src/revisao/index.ts";
import {
  CicloDoTrust,
  EstadoDosTenantsSql,
  MetricasDoTrust,
  RepositorioDeTrustSql,
  SQL_CONTAS_CONFIRMADAS_DO_CASO,
  SQL_CONTAS_CONFIRMADAS_SEM_CASO,
  ServicoDeTrust,
} from "../src/trust/index.ts";

let admin: pg.Client;
let lote: pg.Pool;
let app: pg.Pool;
const lojas: string[] = [];

function conjunto(papel: "batch" | "app"): pg.Pool {
  const nome = `KAMBA_SECRET_DB_${papel.toUpperCase()}_PASSWORD`;
  const senha = process.env[nome] ?? "";
  if (senha === "") throw new Error(`a variável de ambiente ${nome} não está definida`);
  if (process.env.KAMBA_DB_NAME !== BASE_DESCARTAVEL) throw new Error(`KAMBA_DB_NAME não é ${BASE_DESCARTAVEL}`);
  return new pg.Pool({
    host: process.env.KAMBA_DB_HOST ?? "127.0.0.1",
    port: Number(process.env.KAMBA_DB_PORT ?? "5432"),
    database: BASE_DESCARTAVEL,
    user: `kamba_${papel}`,
    password: senha,
    application_name: `kamba-conta-teste:${papel}`,
    max: 6,
  });
}

const naoSeUsa = new Proxy({}, { get: () => () => Promise.reject(new Error("nao se usa aqui")) }) as never;

/**
 * As peças do processo de lote, montadas como o `montarProcesso` as monta mas
 * **da fonte**: ele importa o pacote construído, e uma mutação da fonte não se
 * via aqui. `antes` corre antes de uma consulta do ciclo, para meter outra
 * pessoa a meio de uma volta.
 */
function processo(antes: (sql: string) => Promise<void> = async () => {}) {
  const bd = lote as unknown as ConjuntoSql;
  const metricasDoTrust = new MetricasDoTrust();
  const trust = new ServicoDeTrust({
    repositorio: new RepositorioDeTrustSql(bd, "lote"),
    tenants: new EstadoDosTenantsSql(bd),
    aviso: { avisar: async () => {} },
    fila: { abrir: (p) => servico.abrir(p), abrirRecurso: (id) => servico.abrirRecurso(id) },
    contadores: metricasDoTrust,
  });
  const servico: ServicoDeRevisao = new ServicoDeRevisao({
    repositorio: new RevisaoSql(bd, { conjunto: bd }),
    onboardings: new OnboardingsSql(bd),
    auditoria: new AuditoriaSql(bd),
    aviso: naoSeUsa,
    alerta: () => {},
    cifra: naoSeUsa,
    dados: naoSeUsa,
    documentos: naoSeUsa,
    screening: naoSeUsa,
    trust,
  });
  const comAntes: ConjuntoSql = {
    connect: () => bd.connect(),
    query: async (sql, valores) => {
      await antes(sql);
      return bd.query(sql, valores);
    },
  };
  const recalculo = new RecalculoDaConfianca({
    lote: bd,
    app: app as unknown as ConjuntoSql,
    consumidorDeTrust: "trust",
    metricas: new MetricasDaConfianca(),
  });
  return {
    trust,
    servico,
    metricasDoTrust,
    cicloDoTrust: new CicloDoTrust({ lote: comAntes, servico: trust, metricas: metricasDoTrust }),
    cicloDaConfianca: new CicloDaConfianca({ lote: bd, recalculo }),
  };
}

function revisor(): Revisor {
  return { id: randomUUID(), papeis: ["ts_revisor"], mfa: true, nifHmac: null, telefoneHmac: null } as Revisor;
}

/** Um IBAN de ensaio: o algarismo de controlo está certo, e a conta não existe. */
function iban(conta: number): string {
  const bban = String(conta).padStart(21, "0");
  return `AO${String(98n - (BigInt(`${bban}102400`) % 97n)).padStart(2, "0")}${bban}`;
}

interface Loja {
  readonly tenant: string;
  readonly dono: string;
  /** Quantas mudanças já fez: dá um IBAN e um código novos a cada uma. */
  mudancas: number;
}

/** Uma loja activa, com dono, conta manual por preencher, e o nível de confiança pedido. */
async function loja(rotulo: string, nivel: 0 | 1): Promise<Loja> {
  const tenant = await criarTenant(admin, `conta-${rotulo}`);
  lojas.push(tenant);
  const { rows } = await admin.query<{ dono: string }>(
    "INSERT INTO platform.contacts (tenant_id, papel) VALUES ($1, 'dono') RETURNING contact_id::text AS dono",
    [tenant],
  );
  const dono = rows[0]!.dono;
  await admin.query("UPDATE platform.tenants SET owner_contact_id = $2 WHERE id = $1", [tenant, dono]);
  await admin.query(
    "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, estado) " +
      "VALUES ('pme', $1, 'manual', $2, 'ativo')",
    [tenant, `cc${randomUUID().replaceAll("-", "")}`],
  );
  await activarTenant(admin, tenant);
  // O K1, sem o qual a base não aceita nível.
  const onboarding = randomUUID();
  await admin.query(
    "INSERT INTO platform.onboarding_case (id, tenant_id, fase, origem, nome_negocio, categoria_declarada, " +
      "nif_enc, nif_hmac, phone_enc, phone_hmac, ip_prefix_hash) " +
      "VALUES ($1, $2, 'activo', 'convite', 'Loja de ensaio', 'alimentar', $3, $4, $3, $5, $6)",
    [onboarding, tenant, randomBytes(40), randomBytes(32), randomBytes(32), randomBytes(32)],
  );
  await admin.query(
    "INSERT INTO platform.kyc_check (onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, resultado, versao_regras) " +
      "VALUES ($1, $2, 'bi', $3, $4, 'k1_ok', '1.0.0')",
    [onboarding, tenant, `t/${tenant}/kyc_documento/2026/12/${randomUUID()}`, randomBytes(32)],
  );
  await lote.query(
    "INSERT INTO platform.trust_level (tenant_id, nivel, tecto_pedido_minor, motivo, actor, versao_config) " +
      "VALUES ($1, $2, $3, $4, 'sistema:2026-11-16.1', '2026-11-16.1')",
    [tenant, nivel, nivel === 1 ? 15_000_000 : 5_000_000, nivel === 1 ? "historico_independente" : "k1_completo"],
  );
  return { tenant, dono, mudancas: 0 };
}

/** O dono pede no painel e escreve o código no WhatsApp: as duas funções, cada uma na sua transacção. */
async function confirmada(l: Loja): Promise<void> {
  l.mudancas++;
  const codigo = createHash("sha256").update(randomUUID()).digest("hex");
  for (const [sql, valores, desfecho] of [
    ["SELECT platform.conta_bancaria_pedir('BAI', 'Loja de ensaio', $1, $2) AS r", [iban(l.mudancas), codigo], "pedido"],
    ["SELECT platform.conta_bancaria_confirmar($1, $2) AS r", [codigo, l.dono], "aplicado"],
  ] as const) {
    await admin.query("BEGIN");
    await admin.query("SELECT set_config('app.tenant_id', $1, true)", [l.tenant]);
    const { rows } = await admin.query<{ r: string }>(sql, [...valores]);
    await admin.query("COMMIT");
    assert.equal(rows[0]!.r, desfecho);
  }
}

/** A mesma mudança, escrita na tabela por quem lá chega sem o código do dono. */
async function porFora(l: Loja): Promise<void> {
  l.mudancas++;
  await lote.query(
    "UPDATE platform.payment_accounts SET banco = 'BAI', titular = 'Loja de ensaio', iban = $2 WHERE tenant_id = $1",
    [l.tenant, iban(l.mudancas)],
  );
}

async function passos(l: Loja): Promise<string[]> {
  const { rows } = await admin.query<{ passo: string }>(
    "SELECT passo FROM platform.ts_sanction WHERE tenant_id = $1 ORDER BY em, id",
    [l.tenant],
  );
  return rows.map((r) => r.passo);
}

async function nivel(l: Loja): Promise<number> {
  return Number((await admin.query("SELECT nivel FROM platform.trust_level WHERE tenant_id = $1", [l.tenant])).rows[0]!.nivel);
}

interface Caso {
  readonly id: string;
  readonly estado: string;
  readonly motivo: string;
  readonly recomendacao: string;
  readonly sinais: number;
}

async function casos(l: Loja): Promise<Caso[]> {
  const { rows } = await admin.query<Caso>(
    "SELECT id::text AS id, estado, motivo_interno AS motivo, recomendacao, " +
      "(SELECT count(*)::int FROM jsonb_array_elements(evidencias) e WHERE e ->> 'tipo' = 'ts_signal') AS sinais " +
      "FROM platform.review_case WHERE tenant_id = $1 AND tipo = 'trust' ORDER BY criado_at, id",
    [l.tenant],
  );
  return rows;
}

before(async () => {
  admin = await ligar("admin");
  lote = conjunto("batch");
  app = conjunto("app");
});

after(async () => {
  try {
    // A `ts_sanction` referencia os casos, e o `limpar` do `lote.bd.test.ts` apaga-os todos.
    await admin.query("ALTER TABLE platform.ts_sanction DISABLE TRIGGER USER");
    try {
      await admin.query("DELETE FROM platform.ts_sanction WHERE tenant_id = ANY($1::uuid[])", [lojas]);
    } finally {
      await admin.query("ALTER TABLE platform.ts_sanction ENABLE TRIGGER USER");
    }
  } finally {
    await Promise.allSettled([lote?.end(), app?.end()]);
    await admin?.end();
  }
});

describe("a conta confirmada pelo dono", () => {
  for (const inicial of [0, 1] as const) {
    it(`uma, duas e três, no nível ${inicial}: nenhum passo, o mesmo nível, um caso com todas`, async () => {
      const l = await loja(`honesta-${inicial}`, inicial);
      const p = processo();
      for (const quantas of [1, 2, 3]) {
        await confirmada(l);
        assert.deepEqual((await p.cicloDoTrust.correr()).falhas, []);
        await p.cicloDaConfianca.descer();
        assert.deepEqual(await passos(l), []);
        assert.equal(await nivel(l), inicial);
        const [caso, ...outros] = await casos(l);
        assert.equal(outros.length, 0);
        assert.equal(caso!.sinais, quantas);
        assert.equal(caso!.recomendacao, "investigar");
        assert.match(caso!.motivo, new RegExp(`WhatsApp: ${quantas} \\(UTC\\)`));
        assert.equal(caso!.motivo.match(/sem conta antes/g)!.length, 1);
        assert.doesNotMatch(caso!.motivo, /AO\d/);
      }
      assert.match(p.metricasDoTrust.exposicao(), /^ts_sinais_total\{tipo="mudanca_de_conta_confirmada"\} 3$/m);
    });

    it(`as mesmas por fora, no nível ${inicial}: aviso à segunda, limitação à terceira, e um caso cada`, async () => {
      const l = await loja(`fora-${inicial}`, inicial);
      const p = processo();
      const esperados = [[], ["aviso"], ["aviso", "limitacao"]];
      for (const [i, esperado] of esperados.entries()) {
        await porFora(l);
        await p.cicloDoTrust.correr();
        await p.cicloDaConfianca.descer();
        assert.deepEqual(await passos(l), esperado);
        assert.equal(await nivel(l), 0);
        assert.deepEqual((await casos(l)).map((c) => c.recomendacao), Array(i + 1).fill("rejeitar"));
      }
    });
  }

  it("não soma ao risco dos outros sinais", async () => {
    const l = await loja("mistura", 1);
    const p = processo();
    for (let i = 0; i < 3; i++) await confirmada(l);
    await p.cicloDoTrust.correr();
    // Uma auto-compra pesa 35: dá o aviso, e nunca a limitação (60).
    await p.trust.sinalizar({ tenantId: l.tenant, tipo: "auto_compra", refEvento: randomUUID(), detalhe: {}, ocorridoEm: new Date() });
    assert.deepEqual(await passos(l), ["aviso"]);
  });

  it("duas antes de o lote correr são um caso, e duas voltas ao mesmo tempo também", async () => {
    const l = await loja("corrida", 1);
    await confirmada(l);
    await confirmada(l);
    const [a, b] = await Promise.all([processo().cicloDoTrust.correr(), processo().cicloDoTrust.correr()]);
    assert.deepEqual([a.falhas, b.falhas], [[], []]);
    assert.deepEqual((await casos(l)).map((c) => c.sinais), [2]);
  });

  it("depois de alguém abrir o caso, a mudança seguinte vai para outro, e a decisão não a cobre", async () => {
    const l = await loja("lida", 1);
    const p = processo();
    await confirmada(l);
    await p.cicloDoTrust.correr();
    const primeiro = (await casos(l))[0]!;
    const quem = revisor();
    // Ler um caso é da consola, e passa-o a `em_analise`; aqui passa-o o pedido de informação.
    await p.servico.decidir(quem, primeiro.id, "pedir_info");
    await confirmada(l);
    await p.cicloDoTrust.correr();
    assert.deepEqual((await casos(l)).map((c) => [c.estado, c.sinais]), [["em_analise", 1], ["aberto", 1]]);
    await p.servico.decidir(quem, primeiro.id, "aprovar");
    await confirmada(l);
    await p.cicloDoTrust.correr();
    assert.deepEqual((await casos(l)).map((c) => [c.estado, c.sinais]), [["decidido", 1], ["aberto", 2]]);
    const { rows } = await lote.query<{ tenant_id: string }>(SQL_CONTAS_CONFIRMADAS_SEM_CASO);
    assert.equal(rows.some((r) => r.tenant_id === l.tenant), false);
    assert.deepEqual(await passos(l), [], "aprovar não penaliza");
  });

  it("se alguém abre o caso a meio da volta, a mudança não se junta, e a volta seguinte abre outro", async () => {
    const l = await loja("a-meio", 1);
    await confirmada(l);
    await processo().cicloDoTrust.correr();
    const primeiro = (await casos(l))[0]!;
    await confirmada(l);
    let abriu = false;
    const p = processo(async (sql) => {
      if (sql !== SQL_CONTAS_CONFIRMADAS_DO_CASO || abriu) return;
      abriu = true;
      await p.servico.decidir(revisor(), primeiro.id, "pedir_info");
    });
    await p.cicloDoTrust.correr();
    assert.equal(abriu, true);
    assert.deepEqual((await casos(l)).map((c) => [c.estado, c.sinais]), [["em_analise", 1]]);
    await p.cicloDoTrust.correr();
    assert.deepEqual((await casos(l)).map((c) => [c.estado, c.sinais]), [["em_analise", 1], ["aberto", 1]]);
  });

  it("quem revê pode suspender a loja a partir do caso", async () => {
    const l = await loja("suspensa", 1);
    const p = processo();
    await confirmada(l);
    await p.cicloDoTrust.correr();
    const [caso] = await casos(l);
    await p.servico.decidir(revisor(), caso!.id, "rejeitar", { regra: "TS-1" });
    assert.deepEqual(await passos(l), ["suspensao"]);
    const { rows } = await admin.query("SELECT estado FROM platform.tenants WHERE id = $1", [l.tenant]);
    assert.equal(rows[0]!.estado, "suspenso");
  });
});
