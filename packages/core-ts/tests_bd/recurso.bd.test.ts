/**
 * O recurso de uma loja limitada pela escada automática (KAM-529), com os ciclos do processo de lote e as funções da
 * base que o painel e a consola chamam.
 *
 * **O que só aqui se prova:** as vendas pagas que ninguém marcou como entregues, sozinhas, avisam a loja e abrem um caso;
 * com outro sinal limitam-na, e marcá-las depois não a solta; ela recorre, a decisão de uma pessoa chega à escada pela volta do lote, e volta a poder publicar.
 * Quem executa cada função, e o que ela recusa, mede-se em `db/tests_pagamentos/test_uma_pessoa_decide_o_recurso.py`.
 */

import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import { activarTenant, criarTenant, ligar, pagamentoConfirmado, poolDe } from "./apoio.ts";
import {
  AuditoriaSql,
  CicloDaFila,
  EfeitosPorReaplicarSql,
  LeitorDaFilaSql,
  OnboardingsSql,
  RevisaoSql,
  ServicoDeRevisao,
  type ConjuntoSql,
} from "../src/revisao/index.ts";
import { CicloDoTrust, EstadoDosTenantsSql, MetricasDoTrust, RepositorioDeTrustSql, ServicoDeTrust } from "../src/trust/index.ts";

let admin: pg.Client;
let lote: pg.Pool;
let app: pg.Pool;
const lojas: string[] = [];

const naoSeUsa = new Proxy({}, { get: () => () => Promise.reject(new Error("nao se usa aqui")) }) as never;

/** Os dois ciclos do processo de lote, montados da fonte. O aviso falha: aqui não tem por onde sair. */
function processo(escada?: ServicoDeTrust) {
  const bd = lote as unknown as ConjuntoSql;
  const trust = new ServicoDeTrust({
    repositorio: new RepositorioDeTrustSql(bd, "lote"),
    tenants: new EstadoDosTenantsSql(bd),
    aviso: { avisar: () => Promise.reject(new Error("sem via")) },
    fila: { abrir: (p) => servico.abrir(p), abrirRecurso: (id) => servico.abrirRecurso(id) },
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
    trust: escada ?? trust,
  });
  return {
    trust,
    servico,
    trustDoLote: new CicloDoTrust({ lote: bd, servico: trust, metricas: new MetricasDoTrust() }),
    fila: new CicloDaFila({ servico, leitor: new LeitorDaFilaSql(bd), efeitos: new EfeitosPorReaplicarSql(bd, { carenciaMs: 0 }) }),
  };
}

async function loja(rotulo: string): Promise<string> {
  const tenant = await criarTenant(admin, `recurso-${rotulo}`);
  lojas.push(tenant);
  await activarTenant(admin, tenant);
  return tenant;
}

/** Uma venda paga agora, com um comprador só dela. */
async function venda(tenant: string): Promise<string> {
  const { rows } = await admin.query<{ id: string }>(
    `WITH c AS (INSERT INTO platform.contacts (tenant_id) VALUES ($1) RETURNING contact_id)
     INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot)
     SELECT $1, contact_id, $2, 1200000, '[]'::jsonb FROM c RETURNING id::text AS id`,
    [tenant, `ik-${randomUUID().slice(0, 16)}`],
  );
  const id = rows[0]!.id;
  await passar(tenant, id, "criada", "aguarda_pagamento", 1);
  await passar(tenant, id, "aguarda_pagamento", "paga", 2);
  return id;
}

const CAUSAS: Record<string, string> = { aguarda_pagamento: "charge.issued", paga: "payment.confirmed", entregue: "entregue_pela_loja" };

async function passar(tenant: string, pedido: string, de: string, para: string, versao: number): Promise<void> {
  const evento = para === "paga" ? randomUUID() : null;
  await admin.query("BEGIN");
  if (evento !== null) {
    await pagamentoConfirmado(admin, tenant, pedido);
    await admin.query(
      `INSERT INTO platform.events_consumed (consumer, event_id, tenant_id, agregado_tipo, agregado_id, agregado_seq)
       VALUES ('trust', $1, $2, 'order', $3, 1)`,
      [evento, tenant, pedido],
    );
  }
  await admin.query(
    `UPDATE platform.orders_mirror SET estado = $1, version = $4,
            paga_at = CASE WHEN $1 = 'paga' THEN now() ELSE paga_at END,
            paga_via = CASE WHEN $1 = 'paga' THEN 'provider_autenticado' ELSE paga_via END,
            entregue_at = CASE WHEN $1 = 'entregue' THEN now() END,
            entrega_confirmada_por = CASE WHEN $1 = 'entregue' THEN 'dono' END,
            expira_at = COALESCE(expira_at, now() + interval '48 hours')
      WHERE tenant_id = $2 AND id = $3`,
    [para, tenant, pedido, versao + 1],
  );
  await admin.query(
    `INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, evento_id, actor_kind, actor_id)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $8, 'ensaio')`,
    [tenant, pedido, de, para, versao + 1, CAUSAS[para], evento, para === "entregue" ? "dono" : "sistema"],
  );
  await admin.query("COMMIT");
}

/** Passam `dias` pela loja: a base não aceita um sinal com data de há mais de um dia. */
async function passam(tenant: string, dias: number): Promise<void> {
  await admin.query("BEGIN");
  await admin.query("SET LOCAL session_replication_role = replica");
  for (const [tabela, coluna] of [["ts_signal", "ocorrido_em"], ["orders_mirror", "paga_at"]] as const) {
    await admin.query(`UPDATE platform.${tabela} SET ${coluna} = ${coluna} - make_interval(days => $2) WHERE tenant_id = $1`, [tenant, dias]);
  }
  await admin.query("COMMIT");
}

const sinal = (tenant: string, tipo: string, severidade: string) =>
  admin.query("INSERT INTO platform.ts_signal (tenant_id, tipo, severidade, ref_evento, ocorrido_em) VALUES ($1, $2, $3, $4, now())", [
    tenant, tipo, severidade, randomUUID(),
  ]);

/** Uma venda por marcar por dia durante cinco dias, e outro sinal: a escada limita. */
async function limitar(tenant: string): Promise<string[]> {
  await sinal(tenant, "confirmacao_suspeita", "media");
  return await vendasPorMarcar(tenant);
}

/** Uma venda por dia durante cinco dias, e as varreduras até ao décimo segundo. */
async function vendasPorMarcar(tenant: string): Promise<string[]> {
  const vendas: string[] = [];
  for (let dia = 0; dia <= 11; dia++) {
    if (dia > 0) await passam(tenant, 1);
    if (dia < 5) vendas.push(await venda(tenant));
    assert.deepEqual((await processo().trustDoLote.correr()).falhas, []);
  }
  return vendas;
}

async function noTenant<T>(cliente: { query(q: string, v?: unknown[]): Promise<{ rows: T[] }> }, tenant: string, sql: string, valores: unknown[] = []): Promise<T[]> {
  await cliente.query("BEGIN");
  try {
    await cliente.query("SELECT set_config('app.tenant_id', $1, true)", [tenant]);
    return (await cliente.query(sql, valores)).rows;
  } finally {
    await cliente.query("COMMIT");
  }
}

/** O que o painel faz, com o papel dele. */
async function noPainel<T>(tenant: string, sql: string): Promise<T[]> {
  const c = await app.connect();
  try {
    return await noTenant<T>(c as never, tenant, sql);
  } finally {
    c.release();
  }
}
const recorrer = async (tenant: string): Promise<string> =>
  (await noPainel<{ r: string }>(tenant, "SELECT platform.loja_recorrer_da_limitacao() AS r"))[0]!.r;
const recurso = async (tenant: string): Promise<string | null> =>
  (await noPainel<{ recurso: string }>(tenant, "SELECT recurso FROM platform.loja_limitacao()"))[0]?.recurso ?? null;

interface Pendente {
  readonly origem: string;
  readonly caso_id: string;
  readonly caso_estado: string;
  readonly sinais: Record<string, number>;
  readonly parado: boolean;
}
const pendentes = async (tenant: string): Promise<Pendente[]> =>
  (await lote.query<Pendente>("SELECT origem, caso_id::text, caso_estado, sinais, parado FROM platform.v_limitacoes_por_decidir WHERE tenant_id = $1", [tenant])).rows;

async function decidir(tenant: string, decisao: "aprovar" | "rejeitar", quem = "ana"): Promise<string> {
  const [p] = await pendentes(tenant);
  return (
    await noTenant<{ r: string }>(admin as never, tenant, "SELECT platform.revisao_limitacao_decidir($1, $2, 'visto por uma pessoa', $3) AS r", [
      p!.caso_id,
      decisao,
      quem,
    ])
  )[0]!.r;
}

const eventos = async (tenant: string): Promise<string[]> =>
  (
    await admin.query<{ m: string }>(
      `SELECT envelope -> 'payload' ->> 'mudanca' AS m FROM platform.events_outbox
        WHERE tenant_id = $1 AND tipo = 'tenant.limitation_changed' ORDER BY agregado_seq`,
      [tenant],
    )
  ).rows.map((x) => x.m);

describe("o recurso de uma loja limitada contra a base (KAM-529)", () => {
  before(async () => {
    admin = await ligar("admin");
    lote = poolDe("batch", 5);
    app = poolDe("app", 2);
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

  it("vendas por marcar e outro sinal limitam a loja, o dono sabe, recorre uma vez, e a pessoa que aceita solta-a", async () => {
    const tenant = await loja("aceite");
    const vendas = await limitar(tenant);
    assert.equal(await processo().trust.passoEmVigor(tenant), "limitacao");
    assert.deepEqual(await eventos(tenant), ["avisada", "aplicada"]);
    // Marcá-las agora, e deixar passar o tempo, não a solta: hoje só um recurso.
    for (const v of vendas) await passar(tenant, v, "paga", "entregue", 3);
    await passam(tenant, 365);
    await processo().trustDoLote.correr();
    assert.equal(await recurso(tenant), "por_pedir");

    assert.equal(await recorrer(tenant), "pedido");
    assert.equal(await recorrer(tenant), "ja_pedido");
    assert.equal(await recurso(tenant), "pedido");
    assert.deepEqual((await pendentes(tenant)).map((p) => [p.caso_estado, p.parado]), [["em_triagem_automatica", false]]);
    await processo().fila.correr();
    assert.deepEqual((await pendentes(tenant)).map((p) => [p.caso_estado, p.parado]), [["aberto", false]]);

    assert.equal(await decidir(tenant, "aprovar"), "limitacao_levantada");
    assert.equal(await processo().trust.passoEmVigor(tenant), "limitacao", "quem a levanta é o lote");
    assert.deepEqual((await processo().fila.correr()).falhas, []);
    assert.notEqual(await processo().trust.passoEmVigor(tenant), "limitacao");
    assert.equal(await recurso(tenant), null);
    assert.equal(await recorrer(tenant), "sem_limitacao");
    assert.deepEqual(await pendentes(tenant), []);
    assert.deepEqual(await eventos(tenant), ["avisada", "aplicada", "levantada"]);
  });

  it("quem a mantém também responde ao dono, e ele não volta a recorrer da mesma", async () => {
    const tenant = await loja("mantida");
    await limitar(tenant);
    await recorrer(tenant);
    await processo().fila.correr();
    const [p] = await pendentes(tenant);
    assert.equal(p!.origem, "recurso");
    assert.deepEqual(Object.keys(p!.sinais).sort(), ["confirmacao_suspeita", "nao_entrega"]);
    // As que chegam entre a limitação e a decisão também se veem: aceite o recurso, já não abrem caso.
    await sinal(tenant, "nao_entrega", "media");
    assert.equal((await pendentes(tenant))[0]!.sinais["nao_entrega"], p!.sinais["nao_entrega"]! + 1);
    await decidir(tenant, "rejeitar");
    assert.deepEqual((await processo().fila.correr()).falhas, []);
    assert.equal(await processo().trust.passoEmVigor(tenant), "limitacao");
    assert.equal(await recurso(tenant), "mantido");
    assert.equal(await recorrer(tenant), "ja_pedido");
    assert.deepEqual(await eventos(tenant), ["avisada", "aplicada", "mantida"]);
  });

  it("o recurso entra na fila mesmo com a quota do dia gasta", async () => {
    const tenant = await loja("quota");
    await limitar(tenant);
    const { servico, fila } = processo();
    for (let i = 0; i < 21; i++) {
      await servico.abrir({
        tipo: "catalogo",
        tenantId: tenant,
        onboardingId: null,
        motivoCodigo: `ensaio:${i}`,
        motivoInterno: "ensaio",
        motivoPublico: "categoria_nao_permitida",
        evidencias: [],
        recomendacao: null,
        prioridade: 5,
      });
    }
    await recorrer(tenant);
    await fila.correr();
    assert.deepEqual((await pendentes(tenant)).map((p) => p.caso_estado), ["aberto"]);
    const { rows } = await admin.query("SELECT 1 FROM platform.review_case WHERE tenant_id = $1 AND estado = 'em_triagem_automatica'", [tenant]);
    assert.equal(rows.length, 1, "o vigésimo primeiro do catálogo continua a esperar");
  });

  it("sozinhas, as vendas por marcar avisam o dono, não limitam a loja, e abrem um só caso para uma pessoa", async () => {
    const tenant = await loja("vendas");
    await vendasPorMarcar(tenant);
    assert.equal(await processo().trust.passoEmVigor(tenant), "aviso");
    assert.deepEqual(await eventos(tenant), ["avisada"]);
    assert.equal(await recurso(tenant), null);
    await processo().fila.correr();
    const [p, ...mais] = await pendentes(tenant);
    assert.deepEqual([p!.origem, p!.caso_estado, p!.parado, p!.sinais, mais.length], ["vendas_por_marcar", "aberto", false, { nao_entrega: 5 }, 0]);
    const { rows } = await admin.query("SELECT recomendacao FROM platform.review_case WHERE id = $1", [p!.caso_id]);
    assert.deepEqual(rows, [{ recomendacao: "investigar" }], "pede que se veja, e não que se limite");
    // Uma que falte ver não abre outro caso nos trinta dias seguintes, nem limita.
    await venda(tenant);
    await passam(tenant, 8);
    await processo().trustDoLote.correr();
    assert.equal((await pendentes(tenant)).length, 1);
    assert.equal(await processo().trust.passoEmVigor(tenant), "aviso");

    assert.equal(await decidir(tenant, "aprovar"), "limitacao_dispensada");
    assert.deepEqual((await processo().fila.correr()).falhas, []);
    assert.deepEqual(await pendentes(tenant), []);
    assert.equal(await processo().trust.passoEmVigor(tenant), "aviso");
    assert.deepEqual(await eventos(tenant), ["avisada"]);
    // O sinal de outro tipo que venha depois limita, com estas a contar.
    await sinal(tenant, "confirmacao_suspeita", "media");
    await processo().trust.avaliarEscada(tenant, { id: randomUUID() } as never);
    assert.equal(await processo().trust.passoEmVigor(tenant), "limitacao");
  });

  it("as vendas por ver abrem outro caso ao fim de trinta dias, e as que uma pessoa já viu, ou soltou, não voltam", async () => {
    const tenant = await loja("vendas-outra-vez");
    await vendasPorMarcar(tenant);
    await processo().fila.correr();
    await decidir(tenant, "aprovar");
    await processo().fila.correr();
    const outraVolta = async () => {
      assert.deepEqual((await processo().trustDoLote.correr()).falhas, []);
      return (await pendentes(tenant)).length;
    };
    const envelhecer = (dias: number) =>
      admin.query("UPDATE platform.review_case SET criado_at = criado_at - make_interval(days => $2) WHERE tenant_id = $1", [tenant, dias]);
    await envelhecer(31);
    assert.equal(await outraVolta(), 0, "as cinco que a pessoa já viu");
    await envelhecer(-31);
    for (let i = 0; i < 5; i++) await sinal(tenant, "nao_entrega", "media");
    assert.equal(await outraVolta(), 0, "cinco novas, no mesmo mês");
    await envelhecer(31);
    assert.equal(await outraVolta(), 1);

    const solta = await loja("solta");
    await limitar(solta);
    await recorrer(solta);
    await processo().fila.correr();
    await decidir(solta, "aprovar");
    await processo().fila.correr();
    await processo().trustDoLote.correr();
    assert.deepEqual(await pendentes(solta), [], "um recurso aceite já as julgou");
    // Nem o sinal seguinte a limita outra vez por elas; os novos, sozinhos, limitam quando somarem o bastante.
    await sinal(solta, "confirmacao_suspeita", "media");
    await processo().trust.avaliarEscada(solta, { id: randomUUID() } as never);
    assert.equal(await processo().trust.passoEmVigor(solta), "aviso");
    for (let i = 0; i < 4; i++) await sinal(solta, "nao_entrega", "media");
    await processo().trust.avaliarEscada(solta, { id: randomUUID() } as never);
    assert.equal(await processo().trust.passoEmVigor(solta), "limitacao");
  });

  it("a pessoa que vê as vendas por marcar limita a loja, e o dono sabe que foi uma pessoa", async () => {
    const tenant = await loja("vendas-limitada");
    await vendasPorMarcar(tenant);
    await processo().fila.correr();
    assert.equal(await decidir(tenant, "rejeitar"), "limitacao_decidida");
    assert.equal((await pendentes(tenant)).length, 1, "por aplicar");
    assert.deepEqual((await processo().fila.correr()).falhas, []);
    assert.equal(await processo().trust.passoEmVigor(tenant), "limitacao");
    assert.deepEqual(await pendentes(tenant), []);
    assert.deepEqual(await eventos(tenant), ["avisada", "decidida"]);
    // O dono recorre dela também, e a decisão chega à escada.
    assert.equal(await recorrer(tenant), "pedido");
    await processo().fila.correr();
    assert.equal(await decidir(tenant, "aprovar", "rui"), "limitacao_levantada");
    assert.deepEqual((await processo().fila.correr()).falhas, []);
    assert.equal(await processo().trust.passoEmVigor(tenant), "aviso");
    assert.deepEqual(await eventos(tenant), ["avisada", "decidida", "levantada"]);
  });

  it("uma decisão das vendas por aplicar continua à vista, mesmo que a loja se limite por outra razão (KAM-542)", async () => {
    const tenant = await loja("vendas-por-aplicar");
    await vendasPorMarcar(tenant);
    await processo().fila.correr();
    const limitarPorOutraRazao = async () => {
      await sinal(tenant, "confirmacao_suspeita", "media");
      await processo().trust.avaliarEscada(tenant, { id: randomUUID() } as never);
      assert.equal(await processo().trust.passoEmVigor(tenant), "limitacao");
    };
    await decidir(tenant, "aprovar");
    await limitarPorOutraRazao();
    assert.deepEqual((await processo(naoSeUsa).fila.correr()).falhas, ["reaplicar"]);
    assert.deepEqual((await pendentes(tenant)).map((p) => [p.origem, p.caso_estado]), [["vendas_por_marcar", "decidido"]]);
    assert.deepEqual((await processo().fila.correr()).falhas, []);
    assert.deepEqual(await pendentes(tenant), []);
  });

  it("parado: por entrar na fila, por decidir e por aplicar", async () => {
    const tenant = await loja("parado");
    await limitar(tenant);
    await recorrer(tenant);
    const parado = async () => (await pendentes(tenant))[0]!.parado;
    const metrica = () => new LeitorDaFilaSql(lote as unknown as ConjuntoSql).limitacoesParadas();
    const mexer = (sql: string) => admin.query(`UPDATE platform.review_case SET ${sql} WHERE tenant_id = $1 AND tipo = 'recurso'`, [tenant]);
    await mexer("criado_at = now() - interval '61 minutes'");
    assert.equal(await parado(), true);
    assert.ok((await metrica()) >= 1);
    await processo().fila.correr();
    assert.equal(await parado(), false);
    await mexer("fila_at = now() - interval '9 days', sla_alerta_at = now() - interval '1 minute'");
    assert.equal(await parado(), true);
    await admin.query(
      `INSERT INTO platform.review_decision_log (case_id, tenant_id, revisor_id, decisao, regra, em)
       SELECT id, tenant_id, gen_random_uuid(), 'escalar', 'ensaio', now() - interval '1 day' FROM platform.review_case WHERE tenant_id = $1 AND tipo = 'recurso'`,
      [tenant],
    );
    await decidir(tenant, "aprovar");
    assert.equal(await parado(), false, "acabou de se decidir: conta a última decisão, e não a de ontem");
    await admin.query("BEGIN");
    await admin.query("SET LOCAL session_replication_role = replica");
    await admin.query("UPDATE platform.review_decision_log SET em = em - interval '61 minutes' WHERE tenant_id = $1", [tenant]);
    await admin.query("COMMIT");
    assert.equal(await parado(), true);
    // O lote tenta, falha e volta a marcar a hora: a decisão continua por aplicar, e parada (KAM-542).
    const marca = async () =>
      (await admin.query<{ m: string }>("SELECT efeito_pendente_at::text AS m FROM platform.review_case WHERE tenant_id = $1 AND tipo = 'recurso'", [tenant])).rows[0]!.m;
    const antes = await marca();
    assert.deepEqual((await processo(naoSeUsa).fila.correr()).falhas, ["reaplicar"]);
    assert.notEqual(await marca(), antes, "a tentativa que falhou reescreveu a hora");
    assert.equal(await parado(), true);
    // Aplicada, sai.
    assert.deepEqual((await processo().fila.correr()).falhas, []);
    assert.deepEqual(await pendentes(tenant), []);
  });
});
