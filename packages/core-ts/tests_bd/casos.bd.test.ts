/**
 * Os casos que nenhuma outra lista mostra (KAM-540), com os serviços que os abrem e a volta do lote que aplica a resposta.
 *
 * **O que só aqui se prova:** uma pessoa suspende a loja que mudou de conta, o dono fica com um aviso e só um, outra
 * levanta-a e a loja volta a vender; e o teste que volta a falhar depois de visto abre um caso novo. Quem responde, e o
 * que a função recusa, mede-se em `db/tests_pagamentos/test_uma_pessoa_responde_aos_casos.py`.
 */

import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import { activarTenant, criarTenant, ligar, poolDe } from "./apoio.ts";
import { filaDoTeste } from "../src/activacao/fila.ts";
import { FEATURE_TYPE_DE_COEXISTENCIA } from "../src/onboarding/contrato.ts";
import { CAMPOS_DE_WEBHOOK, NumeroJaUsadoError, Onboarding, REF_DA_KEK, SESSION_INFO_VERSION, type Graph, type ResultadoDoEs } from "../src/onboarding/index.ts";
import { varrerProvisionamentos } from "../src/provisioning/index.ts";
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
import { OpenBaoFakeProvider } from "../src/secrets/index.ts";
import { EstadoDosTenantsSql, RepositorioDeTrustSql, ServicoDeTrust } from "../src/trust/index.ts";
import { AvisoDeSancaoPelaBase, SQL_AVISO_ULTRAPASSADO } from "../../../services/onboarding-web/src/lote/documentos/avisos.ts";

let admin: pg.Client;
let lote: pg.Pool;
const lojas: string[] = [];

const naoSeUsa = new Proxy({}, { get: () => () => Promise.reject(new Error("nao se usa aqui")) }) as never;

function processo() {
  const bd = lote as unknown as ConjuntoSql;
  const trust = new ServicoDeTrust({
    repositorio: new RepositorioDeTrustSql(bd, "lote"),
    tenants: new EstadoDosTenantsSql(bd),
    aviso: new AvisoDeSancaoPelaBase(bd),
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
    trust,
  });
  const fila = new CicloDaFila({ servico, leitor: new LeitorDaFilaSql(bd), efeitos: new EfeitosPorReaplicarSql(bd, { carenciaMs: 0 }) });
  return { trust, servico, fila };
}

/** Uma loja com o registo dela na fase dada, e activa se já ligou o número. */
async function loja(rotulo: string, fase = "activo"): Promise<{ tenant: string; registo: string }> {
  const tenant = await criarTenant(admin, `casos-${rotulo}`);
  lojas.push(tenant);
  // Antes de ligar o número a loja ainda está em `onboarding`, e um canal desligado não se religa.
  if (fase !== "aguarda_es") await activarTenant(admin, tenant);
  const { rows } = await admin.query<{ id: string }>(
    `INSERT INTO platform.onboarding_case
       (tenant_id, fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
     VALUES ($1, $2, 'convite', 'Loja de ensaio', 'mercearia', $3, $4, $3, $5) RETURNING id::text AS id`,
    [tenant, fase, randomBytes(40), randomBytes(32), randomBytes(32)],
  );
  return { tenant, registo: rows[0]!.id };
}

async function responder(tenant: string, caso: string, resposta: string, quem: string): Promise<string> {
  const versao = (await admin.query("SELECT versao FROM platform.v_casos_por_ver WHERE caso_id = $1", [caso])).rows[0]?.versao ?? null;
  await admin.query("BEGIN");
  try {
    await admin.query("SET LOCAL ROLE kamba_breakglass");
    await admin.query("SELECT set_config('app.tenant_id', $1, true)", [tenant]);
    const r = await admin.query<{ d: string }>("SELECT platform.revisao_caso_responder($1, $2, 'falei com o dono', $3, $4) AS d", [caso, resposta, quem, versao]);
    return r.rows[0]!.d;
  } finally {
    await admin.query("COMMIT");
  }
}

const vista = async (tenant: string) =>
  (await admin.query<{ id: string; especie: string }>("SELECT caso_id::text AS id, especie FROM platform.v_casos_por_ver WHERE tenant_id = $1 ORDER BY desde", [tenant])).rows;
const estado = async (tenant: string) =>
  (await admin.query<{ estado: string }>("SELECT estado FROM platform.tenants WHERE id = $1", [tenant])).rows[0]!.estado;
const avisos = async (tenant: string) =>
  (await admin.query<{ aviso: string }>("SELECT aviso FROM platform.onboarding_aviso WHERE tenant_id = $1 ORDER BY criado_at", [tenant])).rows.map((x) => x.aviso);

/** Muda o estado da loja pela porta da base, por quem não é T&S. */
async function passar(tenant: string, para: string): Promise<void> {
  await admin.query("BEGIN");
  await admin.query("SELECT set_config('app.tenant_id', $1, true)", [tenant]);
  await admin.query("SELECT platform.transition_tenant($1::uuid, $2, 'ensaio', 'ensaio')", [tenant, para]);
  await admin.query("COMMIT");
}

/** Os avisos que ainda saíam, pelo predicado que a volta dos avisos usa. */
const porMandar = async (tenant: string) =>
  (await admin.query<{ aviso: string }>(
    `SELECT a.aviso FROM platform.onboarding_aviso a WHERE a.tenant_id = $1 AND NOT ${SQL_AVISO_ULTRAPASSADO} ORDER BY a.criado_at`, [tenant],
  )).rows.map((x) => x.aviso);

/** Uma suspensão proposta, vista por uma pessoa e aplicada pelo lote. Devolve o caso. */
async function suspensa(tenant: string, chave: string): Promise<string> {
  await processo().trust.proporSancao({
    tenantId: tenant, passo: "suspensao", motivoInterno: "mudanca de conta", sinais: [], justificacaoDoSalto: "a conta mudou", chave: `conta.${chave}`,
  });
  await processo().fila.correr();
  const caso = (await vista(tenant)).find((x) => x.especie === "conta_por_confirmar")!.id;
  assert.equal(await responder(tenant, caso, "suspender", "ana"), "loja_a_suspender");
  assert.deepEqual((await processo().fila.correr()).falhas, []);
  return caso;
}

/** O serviço que liga um número, com uma Meta que aceita tudo, ou que falha ao subscrever. */
function ligacao(meta: { falha: boolean }) {
  const cofre = new OpenBaoFakeProvider({ ambiente: "dev", dados: { [REF_DA_KEK]: [Buffer.alloc(32, 11).toString("base64")] } });
  const graph: Graph = {
    trocarCode: async () => "ensaio-token",
    subscrever: async () => {
      if (meta.falha) throw new Error("a Meta falhou");
    },
    lerSubscricoes: async () => CAMPOS_DE_WEBHOOK,
    registarNumero: async () => {}, anularSubscricao: async () => {},
  };
  return async (tenant: string, waba: string, numero: string): Promise<"ligado" | "repetido" | "falhou"> => {
    const l = await lote.connect();
    const servico = new Onboarding({ sql: l, graph, cofre: cofre as never, vertical: "vendedor" });
    const entrada: ResultadoDoEs = {
      tenant_id: tenant, code: `AQB-${randomBytes(8).toString("hex")}`, waba_id: waba, phone_number_id: numero,
      session_info: { sessionInfoVersion: SESSION_INFO_VERSION, extras: { featureType: FEATURE_TYPE_DE_COEXISTENCIA } },
    };
    try {
      await l.query("BEGIN");
      const r = await servico.ligar(entrada);
      await l.query("COMMIT");
      return r.novo ? "ligado" : "repetido";
    } catch (erro) {
      await l.query("ROLLBACK");
      if (erro instanceof NumeroJaUsadoError) await servico.registarRecusa(entrada, "phone_number_id de outro tenant");
      else await servico.registarFalha(entrada, erro, []);
      return "falhou";
    } finally {
      l.release();
    }
  };
}

describe("os casos que nenhuma outra lista mostra, contra a base (KAM-540)", () => {
  before(async () => {
    admin = await ligar("admin");
    lote = poolDe("batch", 5);
  });
  after(async () => {
    try {
      for (const tabela of ["ts_sanction", "review_decision_log", "review_case", "onboarding_aviso", "channel_onboarding", "tenant_channels", "onboarding_guia", "onboarding_case"]) {
        await admin.query(`ALTER TABLE platform.${tabela} DISABLE TRIGGER USER`);
        try {
          await admin.query(`DELETE FROM platform.${tabela} WHERE tenant_id = ANY($1::uuid[])`, [lojas]);
        } finally {
          await admin.query(`ALTER TABLE platform.${tabela} ENABLE TRIGGER USER`);
        }
      }
    } finally {
      await lote?.end();
      await admin?.end();
    }
  });

  it("uma pessoa suspende, o dono tem um aviso e só um, e outra levanta", async () => {
    const { tenant } = await loja("conta");
    const { trust } = processo();
    await trust.proporSancao({
      tenantId: tenant, passo: "suspensao", motivoInterno: "mudanca de conta", sinais: [], justificacaoDoSalto: "a conta mudou", chave: "conta.x",
    });
    await processo().fila.correr();
    const [caso] = await vista(tenant);
    assert.equal(caso!.especie, "conta_por_confirmar");

    assert.equal(await responder(tenant, caso!.id, "suspender", "ana"), "loja_a_suspender");
    assert.equal(await estado(tenant), "ativo", "quem suspende é o lote");
    for (let i = 0; i < 2; i++) assert.deepEqual((await processo().fila.correr()).falhas, []);
    assert.equal(await estado(tenant), "suspenso");
    assert.deepEqual(await avisos(tenant), ["loja_suspensa"]);
    assert.deepEqual((await vista(tenant)).map((x) => x.especie), ["loja_suspensa"]);
    // O lote que reaplica a mesma decisão não escreve outro aviso.
    await new AvisoDeSancaoPelaBase(lote as unknown as ConjuntoSql).avisar({ tenantId: tenant, motivo: "loja_suspensa" });
    assert.deepEqual(await avisos(tenant), ["loja_suspensa"]);

    assert.equal(await responder(tenant, caso!.id, "levantar", "ana"), "caso_da_mesma_pessoa");
    assert.equal(await responder(tenant, caso!.id, "levantar", "rui"), "suspensao_a_levantar");
    for (let i = 0; i < 2; i++) assert.deepEqual((await processo().fila.correr()).falhas, []);
    assert.equal(await estado(tenant), "ativo");
    assert.deepEqual(await avisos(tenant), ["loja_suspensa", "loja_reposta"]);
    assert.deepEqual(await vista(tenant), []);
  });

  it("uma suspensão desfeita e refeita diz ao dono só a última, e só enquanto é notícia", async () => {
    const { tenant } = await loja("ultima");
    const primeiro = await suspensa(tenant, "p");
    assert.deepEqual(await porMandar(tenant), ["loja_suspensa"]);
    await responder(tenant, primeiro, "levantar", "rui");
    await processo().fila.correr();
    assert.deepEqual(await porMandar(tenant), ["loja_reposta"]);
    await suspensa(tenant, "q");
    assert.deepEqual(await avisos(tenant), ["loja_suspensa", "loja_reposta", "loja_suspensa"]);
    assert.deepEqual(await porMandar(tenant), ["loja_suspensa"]);
    await admin.query("UPDATE platform.onboarding_aviso SET criado_at = criado_at - interval '8 days' WHERE tenant_id = $1", [tenant]);
    assert.deepEqual(await porMandar(tenant), []);
  });

  it("uma loja que já estava restrita fica parada depois de levantada: vê-se, e o dono não lê que voltou", async () => {
    const { tenant } = await loja("restrita");
    await passar(tenant, "restrito");
    const caso = await suspensa(tenant, "r");
    assert.equal(await estado(tenant), "suspenso");
    await responder(tenant, caso, "levantar", "rui");
    await processo().fila.correr();
    assert.equal(await estado(tenant), "suspenso");
    assert.deepEqual(await vista(tenant), [{ id: caso, especie: "continua_parada" }]);
    assert.deepEqual(await avisos(tenant), ["loja_suspensa"]);
    assert.deepEqual(await porMandar(tenant), [], "já não há suspensão de uma pessoa");
    assert.equal(await responder(tenant, caso, "levantar", "eva"), "caso_de_outra_especie");
    await passar(tenant, "ativo");
    assert.deepEqual(await vista(tenant), []);
  });

  it("o recurso aceite de uma loja que nunca foi suspensa não diz que ela voltou", async () => {
    const { tenant } = await loja("limitada");
    await new AvisoDeSancaoPelaBase(lote as unknown as ConjuntoSql).avisar({ tenantId: tenant, motivo: "recurso_aceite" });
    assert.deepEqual(await avisos(tenant), []);
  });

  it("solto do número errado, o dono liga o certo na mesma conta da Meta, e o registo segue", async () => {
    const { tenant, registo } = await loja("numero", "aguarda_es");
    // O tecto da Meta conta sete dias de todas as lojas, e as outras baterias deixam cá as delas.
    await admin.query("UPDATE platform.channel_onboarding SET criado_at = criado_at - interval '8 days'");
    const meta = { falha: false };
    const ligarNumero = ligacao(meta);
    const [waba, errado, certo] = [`w-${registo}`, `e-${registo}`, `c-${registo}`] as const;
    const fase = async () => (await admin.query("SELECT fase FROM platform.onboarding_case WHERE id = $1", [registo])).rows[0]!.fase;
    const varrer = () => varrerProvisionamentos({ lote: lote as never, limite: 100 });
    const canais = async () =>
      (await admin.query("SELECT phone_number_id AS n, estado FROM platform.tenant_channels WHERE tenant_id = $1 ORDER BY 1 DESC", [tenant])).rows;

    assert.equal(await ligarNumero(tenant, waba, errado), "ligado");
    await admin.query(
      `INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, motivo, phone_number_id, waba_id, numero_ligado_at)
       VALUES ($1, $2, 'falhado', 'numero_divergente', $3, $4, now() - interval '1 minute')`,
      [registo, tenant, errado, waba],
    );
    await admin.query(
      `INSERT INTO platform.review_case (tipo, tenant_id, onboarding_id, motivo_codigo, motivo_interno, motivo_publico, estado, fila_at, sla_alerta_at, sla_due_at)
       VALUES ('es_falhado', $1, $2, 'es_falhado', 'ensaio', 'nao_foi_possivel_validar', 'aberto', now(), now() + interval '1 day', now() + interval '2 days')`,
      [tenant, registo],
    );
    await varrer();
    assert.equal(await fase(), "aguarda_es", "com o dono preso, o canal do número errado não conta");
    assert.equal(await ligarNumero(tenant, waba, certo), "repetido", "antes de solto, a mesma conta da Meta não traz outro número");

    const [caso] = await vista(tenant);
    assert.equal(await responder(tenant, caso!.id, "soltar", "ana"), "numero_solto");
    assert.deepEqual(await canais(), [{ n: errado, estado: "desligado" }]);
    await varrer();
    assert.equal(await fase(), "aguarda_es", "sem o número certo, não segue");

    assert.equal(await ligarNumero(tenant, waba, errado), "falhou", "o número errado não volta a entrar");
    meta.falha = true;
    assert.equal(await ligarNumero(tenant, waba, certo), "falhou");
    meta.falha = false;
    assert.equal(await ligarNumero(tenant, waba, certo), "ligado", "as que falharam não a trancam outra vez");
    assert.deepEqual(await canais(), [{ n: errado, estado: "desligado" }, { n: certo, estado: "pendente" }]);
    await varrer();
    assert.equal(await fase(), "aguarda_catalogo");
  });

  it("não suspender não muda a loja nem avisa o dono", async () => {
    const { tenant } = await loja("aceite");
    await processo().trust.proporSancao({
      tenantId: tenant, passo: "suspensao", motivoInterno: "mudanca de conta", sinais: [], justificacaoDoSalto: "a conta mudou", chave: "conta_confirmada.x",
    });
    await processo().fila.correr();
    const [caso] = await vista(tenant);
    assert.equal(caso!.especie, "conta_confirmada");
    assert.equal(await responder(tenant, caso!.id, "nao_suspender", "ana"), "conta_aceite");
    await processo().fila.correr();
    assert.deepEqual([await estado(tenant), await avisos(tenant), await vista(tenant)], ["ativo", [], []]);
  });

  it("o teste que volta a falhar depois de visto abre um caso novo", async () => {
    const { tenant, registo } = await loja("teste", "aguarda_teste");
    const fila = filaDoTeste(processo().servico, { ler: async () => ({ id: registo, tenantId: tenant, fase: "aguarda_teste" }) } as never);
    await fila.abrir(registo, "saga", "sem_resposta");
    await processo().fila.correr();
    const [primeiro] = await vista(tenant);
    assert.equal(await responder(tenant, primeiro!.id, "visto", "ana"), "caso_visto");
    await fila.abrir(registo, "saga", "sem_resposta");
    await processo().fila.correr();
    const { rows } = await admin.query("SELECT especie, causa FROM platform.v_casos_por_ver WHERE tenant_id = $1", [tenant]);
    assert.deepEqual(rows, [{ especie: "teste_falhado", causa: "sem_resposta" }]);
  });

  it("a métrica conta os parados", async () => {
    const { tenant } = await loja("parado");
    const contar = () => new LeitorDaFilaSql(lote as unknown as ConjuntoSql).casosParados();
    const antes = await contar();
    await admin.query(
      `INSERT INTO platform.review_case (tipo, tenant_id, motivo_codigo, motivo_interno, motivo_publico, estado, fila_at, sla_alerta_at, sla_due_at)
       VALUES ('trust', $1, 'sancao_suspensao:conta.y', 'ensaio', 'nao_foi_possivel_validar', 'aberto', now() - interval '9 days',
               now() - interval '1 day', now() + interval '1 day')`,
      [tenant],
    );
    assert.equal(await contar(), antes + 1);
  });

  it("uma conta que mudou sem prova conta logo, uma vez por loja, e deixa de contar com a loja suspensa ou com a resposta", async () => {
    const contar = () => new LeitorDaFilaSql(lote as unknown as ConjuntoSql).contasPorConfirmar();
    const antes = await contar();
    const mudar = async (tenant: string, chave: string) => {
      await processo().trust.proporSancao({
        tenantId: tenant, passo: "suspensao", motivoInterno: "mudanca de conta", sinais: [], justificacaoDoSalto: "a conta mudou", chave,
      });
      await processo().fila.correr();
    };
    const { tenant: uma } = await loja("conta-uma");
    const { tenant: outra } = await loja("conta-outra");
    await mudar(uma, "conta_confirmada.x");
    assert.equal(await contar(), antes, "a que o dono confirmou com o código não toca");
    await mudar(uma, "conta.y");
    await mudar(outra, "conta.x");
    assert.equal(await contar(), antes + 2);
    const caso = await suspensa(uma, "z");
    const ainda = (await vista(uma)).filter((x) => x.especie === "conta_por_confirmar" && x.id !== caso);
    assert.equal(ainda.length, 1, "a outra mudança continua por responder");
    assert.equal(await contar(), antes + 1, "a loja suspensa já não recebe");
    assert.equal(await responder(outra, (await vista(outra))[0]!.id, "nao_suspender", "ana"), "conta_aceite");
    assert.equal(await contar(), antes);
  });

  it("ao fim de uma hora a mudança sem prova por responder conta para suspender, e deixa de contar com a resposta", async () => {
    const contar = () => new LeitorDaFilaSql(lote as unknown as ConjuntoSql).contasPorSuspender();
    const antes = await contar();
    const mudar = async (tenant: string, chave: string, minutos: number) => {
      await processo().trust.proporSancao({
        tenantId: tenant, passo: "suspensao", motivoInterno: "mudanca de conta", sinais: [], justificacaoDoSalto: "a conta mudou", chave,
      });
      await processo().fila.correr();
      await admin.query("UPDATE platform.review_case SET criado_at = now() - make_interval(mins => $2) WHERE tenant_id = $1", [tenant, minutos]);
    };
    const { tenant: nova } = await loja("hora-nova");
    const { tenant: provada } = await loja("hora-provada");
    const { tenant: velha } = await loja("hora-velha");
    await mudar(nova, "conta.x", 55);
    await mudar(provada, "conta_confirmada.x", 90);
    assert.equal(await contar(), antes, "antes de uma hora, e com a prova do dono, não toca");
    await mudar(velha, "conta.x", 65);
    assert.equal(await contar(), antes + 1);
    assert.equal(await responder(velha, (await vista(velha))[0]!.id, "nao_suspender", "ana"), "conta_aceite");
    assert.equal(await contar(), antes);
    // O caso acabou de nascer, e a mudança tem mais de uma hora: o lote esteve parado.
    const { tenant: atrasada } = await loja("hora-atrasada");
    const sinal = (await admin.query<{ id: string }>(
      `INSERT INTO platform.ts_signal (tenant_id, tipo, severidade, ref_evento, detalhe, ocorrido_em)
       VALUES ($1, 'mudanca_de_conta', 'alta', gen_random_uuid(), '{}'::jsonb, now() - interval '65 minutes') RETURNING id::text AS id`, [atrasada])).rows[0]!.id;
    await mudar(atrasada, `conta.${sinal}`, 0);
    assert.equal(await contar(), antes + 1, "a hora conta-se da mudança, e não do caso");
  });
});
