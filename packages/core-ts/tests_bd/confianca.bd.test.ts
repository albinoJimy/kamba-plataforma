/**
 * O recálculo da confiança gradual a correr, contra um PostgreSQL real (KAM-203).
 *
 * **O que só aqui se prova**, pelos Testes Requeridos do bloco:
 *
 * 1. **O processo sobe e desce.** A volta diária do processo de lote, montado
 *    pelo `services/onboarding-web/src/lote/processo.ts` com o `kamba_batch` e o
 *    `kamba_app` verdadeiros, dá o nível 0 a um tenant com K1, sobe-o com cinco
 *    pedidos elegíveis de cinco compradores, e a varredura das descidas desce-o
 *    com uma disputa aceite. Reexecutar a volta não escreve outra linha
 *    `trust.tecto` — e cada volta deixa a sua `batch.run`.
 * 2. **A sanção chega à base sem esperar pelo dia seguinte.** Quatro queixas
 *    pela escada automática de T&S dão a `limitacao`, e a varredura das descidas
 *    — que corre a cada volta do processo — desce o tenant com o motivo
 *    `sancao`. E o predicado dela, cláusula a cláusula: o sinal alto desce, e
 *    nem um `aviso` só nem uma `limitacao` com recurso provido fazem candidato
 *    (a revisão adversarial mediu que quatro cláusulas sobreviviam a ser
 *    apagadas).
 * 3. **A aprovação deixa o tenant no nível 0.** O `k1_ok` aprova pela porta
 *    (`platform.advance_case`, que emite o `tenant.approved`) e o recálculo corre
 *    a seguir, como `kamba_batch`.
 * 4. **O `order.delivered` repetido** recalcula duas vezes e escreve uma.
 * 5. **Isolamento**: o recálculo de A nunca escreve o nível de B — nem o faz
 *    nascer, nem o desce.
 * 6. **O adversarial (f) do KAM-096 mede os dois lados** (KAM-219): o
 *    `kamba_app` a escrever o tecto do próprio tenant (o `UPDATE` e a escrita
 *    verdadeira do lote) leva `42501` e cada tentativa sobe no contador que a
 *    regra `confianca_tecto_escrita_recusada` lê; o recálculo com o papel errado
 *    no escritor é recusado na leitura do `motivo` e conta uma vez, e não duas;
 *    e o controlo, o mesmo recálculo como `kamba_batch`, escreve e não conta.
 *
 * As encomendas semeiam-se **pelo caminho legítimo** (CAS e registo, numa
 * transacção que confirma, com o recibo de consumo do `order.paid` pelo
 * consumidor `trust`): é esse recibo que dá a independência, e o *trigger*
 * diferido da `0030` recusava o atalho. O relógio do processo da subida está
 * vinte dias à frente, para que a janela anti-fraude (14 dias) tenha fechado
 * sobre pedidos entregues agora.
 *
 * Nada aqui é um dado real: os NIF e telefones são *bytes* aleatórios, e nenhum
 * valor em claro entra em coluna nenhuma.
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { after, before, describe, it } from "node:test";

import pg from "pg";

import { BASE_DESCARTAVEL, aceitarVigentes, activarTenant, criarCanal, criarTenant, ligar, pagamentoConfirmado } from "./apoio.ts";
import type { ConjuntoSql } from "../src/revisao/index.ts";
import { CONFIGURACAO_DA_CONFIANCA, SQL_DEFINIR_NIVEL, SQL_TENANTS_A_DESCER } from "../src/confianca/index.ts";
import { RepositorioDeTrustSql } from "../src/trust/index.ts";
// Por `../src`, e não pelo nome do pacote (KAM-312): a prova por mutação copia o
// `dist` e recusa um teste do `core-ts` que o importe por especificador. É a
// instância do `comTenant` desta importação — o caso que a chama à mão conta nela.
import { METRICAS_DA_GUARDA, comTenant } from "../src/tenant_guard/index.ts";
import {
  criarApp,
  depoisDoTrust,
  efeitosDoLote,
  montarProcesso,
} from "../../../services/onboarding-web/src/lote/processo.ts";

const DIA = 86_400_000;

function exigir(nome: string): string {
  const valor = process.env[nome] ?? "";
  if (valor === "") throw new Error(`a variável de ambiente ${nome} não está definida`);
  return valor;
}

function conjunto(papel: "batch" | "app"): pg.Pool {
  const base = exigir("KAMBA_DB_NAME");
  if (base !== BASE_DESCARTAVEL) throw new Error(`KAMBA_DB_NAME não é ${BASE_DESCARTAVEL}`);
  return new pg.Pool({
    host: process.env.KAMBA_DB_HOST ?? "127.0.0.1",
    port: Number(process.env.KAMBA_DB_PORT ?? "5432"),
    database: base,
    user: papel === "batch" ? "kamba_batch" : "kamba_app",
    password: exigir(papel === "batch" ? "KAMBA_SECRET_DB_BATCH_PASSWORD" : "KAMBA_SECRET_DB_APP_PASSWORD"),
    application_name: `kamba-confianca-teste:${papel}`,
    max: 6,
  });
}

let admin: pg.Client;
let lote: pg.Pool;
let app: pg.Pool;

const semRegisto = { warn: () => {}, info: () => {}, error: () => {} };

function processo(o: { readonly diasAFrente?: number } = {}) {
  const dias = o.diasAFrente ?? 0;
  return montarProcesso({
    lote: lote as unknown as ConjuntoSql,
    app: app as unknown as ConjuntoSql,
    efeitos: efeitosDoLote(lote as unknown as ConjuntoSql, { carenciaMs: 0 }),
    log: semRegisto,
    ...(dias === 0 ? {} : { relogio: () => new Date(Date.now() + dias * DIA) }),
  });
}

/** Um caso de onboarding do tenant, como administrador, na fase dada. */
async function caso(tenant: string, fase: string): Promise<string> {
  const id = randomUUID();
  await admin.query(
    `INSERT INTO platform.onboarding_case
       (id, tenant_id, fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac, ip_prefix_hash)
     VALUES ($1, $2, $3, 'convite', 'Loja de ensaio', 'alimentar', $4, $5, $4, $6, $7)`,
    [id, tenant, fase, randomBytes(40), randomBytes(32), randomBytes(32), randomBytes(32)],
  );
  return id;
}

async function k1(onb: string, tenant: string): Promise<void> {
  await admin.query(
    `INSERT INTO platform.kyc_check (onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, resultado, versao_regras)
     VALUES ($1, $2, 'bi', $3, $4, 'k1_ok', '1.0.0')`,
    [onb, tenant, `t/${tenant}/kyc_documento/2026/11/${randomUUID()}`, randomBytes(32)],
  );
}

/** Um tenant `ativo`, com caso `activo` e o K1 completo. */
async function tenantComK1(rotulo: string): Promise<string> {
  const tenant = await criarTenant(admin, `confianca-${rotulo}`);
  await activarTenant(admin, tenant);
  await k1(await caso(tenant, "activo"), tenant);
  return tenant;
}

async function contacto(tenant: string): Promise<string> {
  return (
    await admin.query<{ contact_id: string }>(
      "INSERT INTO platform.contacts (tenant_id) VALUES ($1) RETURNING contact_id::text AS contact_id",
      [tenant],
    )
  ).rows[0]!.contact_id;
}

/** O `order.paid` no arquivo e consumido pelo `trust`: a marca da independência, e o evento da `paga`. */
async function paidConsumidoPeloTrust(tenant: string, pedido: string): Promise<string> {
  await pagamentoConfirmado(admin, tenant, pedido);
  const evento = randomUUID();
  await admin.query(
    `INSERT INTO platform.events_log (event_id, tipo, versao, tenant_id, agregado_tipo, agregado_id, agregado_seq,
       ocorrido_em, registado_em, classe_pii, envelope)
     VALUES ($1, 'order.paid', 1, $2, 'order', $3, 1, now(), now(), 'P0', '{}')`,
    [evento, tenant, pedido],
  );
  await admin.query(
    `INSERT INTO platform.events_consumed (consumer, event_id, tenant_id, agregado_tipo, agregado_id, agregado_seq)
     VALUES ('trust', $1, $2, 'order', $3, 1)`,
    [evento, tenant, pedido],
  );
  return evento;
}

/**
 * O actor de cada transição da semente. A entrega é do `agente`: desde a revisão
 * `0071` (KAM-204) o `cliente` só entra de um actor `agente` com a janela de 24 h
 * aberta na conversa do contacto (`abrirJanela`), e é a entrega confirmada pelo
 * cliente que conta para subir (KAM-096, critério 3). O `ops` não declara papel.
 */
const ACTOR_DA_TRANSICAO = (para: string): readonly [string, string] =>
  para === "paga" ? ["sistema", "ops-1"] : para === "entregue" ? ["agente", "grafo-vendedor"] : ["ops", "ops-1"];

/** O canal de cada tenant, onde as conversas da semente abrem a janela. */
const canais = new Map<string, string>();

/** O cliente escreveu agora: a janela de 24 h da conversa do contacto fica aberta. */
async function abrirJanela(tenant: string, comprador: string): Promise<void> {
  let canal = canais.get(tenant);
  if (canal === undefined) {
    canal = (await criarCanal(admin, tenant)).id;
    canais.set(tenant, canal);
  }
  await admin.query(
    "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, last_inbound_at, window_expires_at) " +
      "VALUES ($1, $2, $3, now(), now() + interval '24 hours') " +
      "ON CONFLICT (tenant_id, contact_id, channel_id) DO UPDATE " +
      "SET last_inbound_at = EXCLUDED.last_inbound_at, window_expires_at = EXCLUDED.window_expires_at",
    [tenant, comprador, canal],
  );
}

/** Uma transição pelo caminho do módulo: CAS e registo, numa transacção que confirma. */
async function transitar(
  tenant: string,
  pedido: string,
  de: string,
  para: string,
  versao: number,
  causa: string,
  eventoId: string | null = null,
  quemEntrega: "cliente" | "dono" = "cliente",
): Promise<number> {
  await admin.query("BEGIN");
  try {
    const r = await admin.query<{ version: number }>(
      `UPDATE platform.orders_mirror
          SET estado = $1, version = version + 1, atualizado_at = now(),
              paga_at = CASE WHEN $1 = 'paga' THEN now() ELSE paga_at END,
              paga_via = CASE WHEN $1 = 'paga' THEN 'provider_autenticado' ELSE paga_via END,
              entregue_at = CASE WHEN $1 = 'entregue' THEN now() ELSE entregue_at END,
              entrega_confirmada_por = CASE WHEN $1 = 'entregue' THEN $6 ELSE entrega_confirmada_por END,
              expira_at = COALESCE(expira_at, now() + interval '48 hours')
        WHERE tenant_id = $2 AND id = $3 AND version = $4 AND estado = $5
       RETURNING version`,
      [para, tenant, pedido, versao, de, quemEntrega],
    );
    const nova = r.rows[0]?.version;
    if (nova === undefined) throw new Error(`a semente nao transitou ${de} -> ${para}`);
    await admin.query(
      `INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, evento_id, actor_kind, actor_id)
       VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)`,
      [tenant, pedido, de, para, nova, causa, eventoId, ...(para === "entregue" && quemEntrega === "dono" ? ["dono", "painel-1"] : ACTOR_DA_TRANSICAO(para))],
    );
    await admin.query("COMMIT");
    return Number(nova);
  } catch (erro) {
    await admin.query("ROLLBACK");
    throw erro;
  }
}

/** Uma encomenda de 12 000 Kz entregue, com a palavra do cliente ou a do dono. Devolve `[id, versão]`. */
async function entregue(tenant: string, comprador: string, por: "cliente" | "dono" = "cliente", antes?: (id: string) => Promise<void>): Promise<[string, number]> {
  const pedido = (
    await admin.query<{ id: string }>(
      "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot) " +
        "VALUES ($1, $2, $3, 1200000, '[]'::jsonb) RETURNING id::text AS id",
      [tenant, comprador, `ik-${randomUUID().slice(0, 16)}`],
    )
  ).rows[0]!.id;
  let v = await transitar(tenant, pedido, "criada", "aguarda_pagamento", 1, "charge.issued");
  v = await transitar(tenant, pedido, "aguarda_pagamento", "paga", v, "payment.confirmed", await paidConsumidoPeloTrust(tenant, pedido));
  await abrirJanela(tenant, comprador);
  await antes?.(pedido);
  v = await transitar(tenant, pedido, "paga", "entregue", v, "levantamento", null, por);
  return [pedido, v];
}

/**
 * Uma encomenda que **a loja** deu por levantada, com o que o cliente respondeu ao «Recebeu?» (KAM-675).
 * As respostas passam pela guarda da base: só numa entrega feita, com a janela dele aberta.
 */
async function levantadaPelaLoja(tenant: string, comprador: string, ...respostas: boolean[]): Promise<void> {
  const [pedido] = await entregue(tenant, comprador, "dono", async (id) => {
    await admin.query("UPDATE platform.orders_mirror SET entrega_modo = 'levantamento' WHERE id = $1", [id]);
    await admin.query(
      "INSERT INTO platform.order_preparations (tenant_id, order_id, prazo_at, causa, actor_kind, actor_id) VALUES ($1, $2, now(), 'loja', 'dono', 'painel-1')",
      [tenant, id],
    );
    await admin.query("UPDATE platform.order_preparations SET estado = 'pronta', version = 2 WHERE order_id = $1", [id]);
    await admin.query(
      "INSERT INTO platform.order_deliveries (tenant_id, order_id, estado, recebido_por, actor_kind, actor_id) VALUES ($1, $2, 'entregue', 'cliente', 'dono', 'painel-1')",
      [tenant, id],
    );
  });
  // Um «não» abre um caso na KAMBÁ, e o gatilho escreve-o sob a RLS da loja (KAM-676).
  await admin.query("SELECT set_config('app.tenant_id', $1, false)", [tenant]);
  for (const r of respostas) await admin.query("UPDATE platform.order_deliveries SET recebeu = $1 WHERE order_id = $2", [r, pedido]);
  await admin.query("SELECT set_config('app.tenant_id', '', false)");
}

async function nivel(tenant: string): Promise<{ nivel: number; motivo: string } | null> {
  const l = (await admin.query<{ nivel: number; motivo: string }>(
    "SELECT nivel, motivo FROM platform.trust_level WHERE tenant_id = $1",
    [tenant],
  )).rows[0];
  return l === undefined ? null : { nivel: Number(l.nivel), motivo: l.motivo };
}

async function contar(sql: string, valores: readonly unknown[] = []): Promise<number> {
  return Number((await admin.query<{ n: string }>(sql, [...valores])).rows[0]!.n);
}

const linhasDoTecto = (tenant: string) =>
  contar("SELECT count(*) AS n FROM platform.audit_log WHERE tenant_id = $1 AND action = 'trust.tecto'", [tenant]);

const corridas = (entidade: string) =>
  contar(
    "SELECT count(*) AS n FROM platform.audit_log WHERE tenant_id IS NULL AND action = 'batch.run' " +
      "AND entity = 'trust_level' AND entity_id = $1",
    [entidade],
  );

/** Uma função das visitas, como a consola a chama: devolve a palavra da resposta (KAM-677). */
const daConsola = async (chamada: string, valor: string): Promise<string> =>
  (await admin.query<{ r: string }>(`SELECT platform.${chamada} AS r`, [valor])).rows[0]!.r;

/** O tenant no nível 1, escrito pelo lote como o recálculo o escreve. */
async function noNivel1(tenant: string): Promise<void> {
  await lote.query(
    `INSERT INTO platform.trust_level (tenant_id, nivel, tecto_pedido_minor, motivo, actor, versao_config)
     VALUES ($1, 1, 15000000, 'historico_independente', 'sistema:2026-11-16.1', '2026-11-16.1')`,
    [tenant],
  );
}

/** O tenant é candidato da varredura das descidas? A consulta do módulo, como `kamba_batch`. */
async function candidato(tenant: string): Promise<boolean> {
  return (await lote.query<{ tenant_id: string }>(SQL_TENANTS_A_DESCER)).rows.some((l) => l.tenant_id === tenant);
}

/**
 * Os casos `recurso` que este ficheiro abriu. O Node corre os ficheiros pela
 * ordem do nome, e este corre antes do `lote.bd.test.ts`: o `limpar` dele apaga
 * a `review_case` inteira, e a `ts_sanction` que referencia um destes casos
 * recusa-o pela `ts_sanction_caso_fk`. O `after` apaga-os, e às sanções deles.
 */
const casosDeRecurso: string[] = [];

/**
 * O recurso da sanção em vigor no passo dado, provido por um revisor: o caso
 * `recurso` e a linha nova da `ts_sanction`, pelo repositório do lote — a forma
 * do desfecho do `ServicoDeTrust`, sem a fila.
 */
async function recursoProvido(tenant: string, passo: string): Promise<void> {
  const sancao = (
    await admin.query<{ id: string }>(
      "SELECT id::text AS id FROM platform.ts_sanction WHERE tenant_id = $1 AND passo = $2 AND recurso_de IS NULL",
      [tenant, passo],
    )
  ).rows[0]!.id;
  const casoId = (
    await admin.query<{ id: string }>(
      "INSERT INTO platform.review_case (tipo, tenant_id, motivo_codigo, motivo_interno, motivo_publico, " +
        "recomendacao, sla_alerta_at, sla_due_at) VALUES ('recurso', $1, $2, 'ensaio do recurso', " +
        "'nao_foi_possivel_validar', 'aprovar', now() + interval '19 hours', now() + interval '24 hours') " +
        "RETURNING id::text AS id",
      [tenant, `sancao:${sancao}`],
    )
  ).rows[0]!.id;
  casosDeRecurso.push(casoId);
  await new RepositorioDeTrustSql(lote, "lote").gravarSancao({
    tenantId: tenant,
    chave: `recurso:${sancao}`,
    passo: passo as "limitacao",
    origem: "humana",
    motivoInterno: `recurso provido sobre ${passo}`,
    motivoPublico: "recurso_aceite",
    autor: randomUUID(),
    regra: "TS-1",
    sinais: [],
    casoId,
    justificacaoDoSalto: null,
    recursoDe: sancao,
    recursoEstado: "provido",
  });
}

before(async () => {
  admin = await ligar("admin");
  lote = conjunto("batch");
  app = conjunto("app");
});

after(async () => {
  try {
    if (casosDeRecurso.length > 0) {
      // A `ts_sanction` é *append-only* (o trigger recusa também ao dono): o
      // administrador desliga-o só para limpar a base de ensaio, como o `limpar`
      // do `lote.bd.test.ts` faz à `review_decision_log`.
      await admin.query("ALTER TABLE platform.ts_sanction DISABLE TRIGGER USER");
      try {
        await admin.query("DELETE FROM platform.ts_sanction WHERE case_id = ANY($1::uuid[])", [casosDeRecurso]);
      } finally {
        await admin.query("ALTER TABLE platform.ts_sanction ENABLE TRIGGER USER");
      }
      await admin.query("DELETE FROM platform.review_case WHERE id = ANY($1::uuid[])", [casosDeRecurso]);
    }
  } finally {
    await Promise.allSettled([lote?.end(), app?.end()]);
    await admin?.end();
  }
});

describe("a confiança gradual a correr contra a base", () => {
  it("a volta diária dá o nível 0, sobe com cinco pedidos elegíveis, a disputa aceite desce, e reexecutar não escreve", async () => {
    const tenant = await tenantComK1("sobe");
    const outro = await tenantComK1("outro");
    // O relógio vinte dias à frente: os pedidos entregues agora passaram a
    // janela anti-fraude de 14 dias e estão dentro da móvel de 30.
    const p = processo({ diasAFrente: 20 });
    const metricas = p.metricasDaConfianca;
    const antes = await corridas("recalculo_diario");

    await p.cicloDaConfianca.correr();
    assert.deepEqual(await nivel(tenant), { nivel: 0, motivo: "k1_completo" });
    assert.equal(await corridas("recalculo_diario"), antes + 1, "cada volta deixa uma batch.run");

    const pedidos: [string, number][] = [];
    for (let i = 0; i < 5; i++) pedidos.push(await entregue(tenant, await contacto(tenant)));
    await p.cicloDaConfianca.correr();
    assert.deepEqual(await nivel(tenant), { nivel: 1, motivo: "historico_independente" });
    assert.equal(await linhasDoTecto(tenant), 2, "o nascimento e a subida");
    assert.match(metricas.exposicao(), /^confianca_mudancas_total\{motivo="historico_independente"\} [1-9]/m);

    // Reexecutar: a corrida fica, e o nível não se reescreve.
    await p.cicloDaConfianca.correr();
    assert.equal(await linhasDoTecto(tenant), 2);
    assert.equal(await corridas("recalculo_diario"), antes + 3);

    // A disputa aceite contra o dono, pelo grafo: entregue → em_disputa → reembolso_pendente.
    const [pedido, v] = pedidos[0]!;
    const v2 = await transitar(tenant, pedido, "entregue", "em_disputa", v, "reclamacao");
    await transitar(tenant, pedido, "em_disputa", "reembolso_pendente", v2, "disputa_aceite");
    const descidas = await corridas("recalculo_descida");
    const r = await p.cicloDaConfianca.descer();
    assert.ok(r.mudaram >= 1, JSON.stringify(r));
    assert.deepEqual(await nivel(tenant), { nivel: 0, motivo: "disputa_aceite" });
    assert.equal(await linhasDoTecto(tenant), 3);
    assert.equal(await corridas("recalculo_descida"), descidas + 1, "a varredura com candidatos audita");
    // Uma descida não se reverte sem nova elegibilidade: os quatro pedidos que
    // restam são anteriores ao facto negativo.
    await p.cicloDaConfianca.correr();
    assert.deepEqual(await nivel(tenant), { nivel: 0, motivo: "disputa_aceite" });
    assert.equal(await linhasDoTecto(tenant), 3);
    // E o tenant já não é candidato da varredura: no 0 não há o que descer.
    assert.equal(await candidato(tenant), false);
    // O outro tenant nasceu na volta e nunca subiu.
    assert.deepEqual(await nivel(outro), { nivel: 0, motivo: "k1_completo" });
  });

  it("KAM-675: cinco entregas marcadas pela loja não sobem ninguém", async () => {
    const tenant = await tenantComK1("so-a-loja");
    const p = processo({ diasAFrente: 20 });
    // A primeira volta só dá o nível 0: sem ela, o ensaio passava com qualquer regra.
    await p.cicloDaConfianca.correr();
    for (let i = 0; i < 5; i++) await entregue(tenant, await contacto(tenant), "dono");
    await p.cicloDaConfianca.correr();
    assert.deepEqual(await nivel(tenant), { nivel: 0, motivo: "k1_completo" });
  });

  it("KAM-675: sobe quem tem cinco clientes a dizer que receberam; um «não» e o silêncio não contam", async () => {
    const [sim, umNao, umCalado, emendado] = [
      await tenantComK1("cinco-sim"), await tenantComK1("um-nao"), await tenantComK1("um-calado"), await tenantComK1("emendado"),
    ];
    const p = processo({ diasAFrente: 20 });
    await p.cicloDaConfianca.correr();
    for (const [tenant, quinta] of [[sim, [true]], [umNao, [true, false]], [umCalado, []], [emendado, [false, true]]] as const) {
      for (let i = 0; i < 4; i++) await levantadaPelaLoja(tenant, await contacto(tenant), true);
      await levantadaPelaLoja(tenant, await contacto(tenant), ...quinta);
    }
    await p.cicloDaConfianca.correr();
    const nivel1 = { nivel: 1, motivo: "historico_independente" };
    const nivel0 = { nivel: 0, motivo: "k1_completo" };
    assert.deepEqual([await nivel(sim), await nivel(umNao), await nivel(umCalado), await nivel(emendado)], [nivel1, nivel0, nivel0, nivel1]);
  });

  it("KAM-677: ao nível 2 só chega quem tem as 20 vendas e a visita confirmada, e a visita anulada baixa-o ao 1", async () => {
    const [ambas, semVisita, porConfirmar, dezanove] = [
      await tenantComK1("dois-ambas"), await tenantComK1("dois-sem-visita"), await tenantComK1("dois-por-confirmar"), await tenantComK1("dois-dezanove"),
    ];
    const visitas = new Map<string, string>();
    for (const t of [ambas, porConfirmar, dezanove]) {
      assert.equal(await daConsola("visita_registar($1, CURRENT_DATE - 1, 'Rua do Ensaio, 12', 'loja aberta, com stock', 'ana-k')", t), "visita_registada");
      visitas.set(t, (await admin.query<{ id: string }>("SELECT visit_id::text AS id FROM platform.store_visit WHERE tenant_id = $1", [t])).rows[0]!.id);
    }
    for (const t of [ambas, dezanove]) {
      assert.equal(await daConsola("visita_confirmar($1, 'vi as fotografias', 'rui-k')", visitas.get(t)!), "visita_confirmada");
    }
    for (const [tenant, vendas] of [[ambas, 20], [semVisita, 20], [porConfirmar, 20], [dezanove, 19]] as const) {
      await noNivel1(tenant);
      // Um cliente por venda: duas do mesmo no mesmo dia contam uma.
      for (let i = 0; i < vendas; i++) await entregue(tenant, await contacto(tenant));
    }
    const p = processo({ diasAFrente: 20 });
    await p.cicloDaConfianca.correr();
    const nivel1 = { nivel: 1, motivo: "historico_independente" };
    assert.deepEqual(
      [await nivel(ambas), await nivel(semVisita), await nivel(porConfirmar), await nivel(dezanove)],
      [{ nivel: 2, motivo: "historico_independente" }, nivel1, nivel1, nivel1],
    );
    assert.equal(await candidato(ambas), false, "com a visita a valer não há o que descer");

    // Uma pessoa só não a tira; a segunda tira, e a varredura do minuto seguinte baixa a loja.
    assert.equal(await daConsola("visita_anular($1, 'a loja mudou', 'ana-k')", visitas.get(ambas)!), "visita_falta_outra");
    assert.equal(await candidato(ambas), false);
    assert.equal(await daConsola("visita_anular($1, 'confirmei que mudou', 'rui-k')", visitas.get(ambas)!), "visita_anulada");
    assert.equal(await candidato(ambas), true);
    await p.cicloDaConfianca.descer();
    assert.deepEqual(await nivel(ambas), { nivel: 1, motivo: "recalibracao" });
    assert.equal(await candidato(ambas), false);
  });

  it("uma limitacao da escada automática desce o tenant na varredura seguinte, sem esperar pelo dia", async () => {
    const tenant = await tenantComK1("sancao");
    const p = processo();
    const metricas = p.metricasDaConfianca;
    await noNivel1(tenant);
    // Quatro queixas (peso 20, severidade média): o aviso aos ~40 e a limitação
    // aos ~80. Nenhuma é um sinal alto, pelo que a descida é pela sanção.
    for (let i = 0; i < 4; i++) {
      await p.trust.sinalizar({ tenantId: tenant, tipo: "queixa_recorrente", refEvento: randomUUID(), detalhe: {}, ocorridoEm: new Date() });
    }
    assert.equal((await p.trust.restricoes(tenant)).tectoNoNivelZero, true, "a escada não chegou à limitacao");
    assert.deepEqual(await nivel(tenant), { nivel: 1, motivo: "historico_independente" }, "a sanção ainda não chegou à base");
    await p.cicloDaConfianca.descer();
    assert.deepEqual(await nivel(tenant), { nivel: 0, motivo: "sancao" });
    // Os contadores são da base partilhada: outro candidato da varredura também
    // conta, e por isso «pelo menos um» e não «exactamente um».
    assert.match(metricas.exposicao(), /^confianca_recalculos_total\{origem="descida",desfecho="mudou"\} [1-9]/m);
    assert.match(metricas.exposicao(), /^confianca_mudancas_total\{motivo="sancao"\} [1-9]/m);
  });

  it("a varredura desce por sinal alto, e nem um aviso só nem uma limitacao com recurso provido fazem candidato", async () => {
    const alto = await tenantComK1("descida-sinal");
    const avisado = await tenantComK1("descida-aviso");
    const provido = await tenantComK1("descida-provido");
    const p = processo();
    for (const t of [alto, avisado, provido]) await noNivel1(t);

    // Um sinal alto depois do nível: é candidato, e desce pelo sinal.
    await p.trust.sinalizar({ tenantId: alto, tipo: "mudanca_de_conta", refEvento: randomUUID(), detalhe: {}, ocorridoEm: new Date() });
    // Duas queixas: um aviso, e nenhum sinal alto.
    for (let i = 0; i < 2; i++) {
      await p.trust.sinalizar({ tenantId: avisado, tipo: "queixa_recorrente", refEvento: randomUUID(), detalhe: {}, ocorridoEm: new Date() });
    }
    assert.equal((await p.trust.restricoes(avisado)).passo, "aviso");
    // Quatro queixas, a limitação, e o recurso dela provido por um revisor.
    for (let i = 0; i < 4; i++) {
      await p.trust.sinalizar({ tenantId: provido, tipo: "queixa_recorrente", refEvento: randomUUID(), detalhe: {}, ocorridoEm: new Date() });
    }
    await recursoProvido(provido, "limitacao");
    assert.equal((await p.trust.restricoes(provido)).passo, "aviso", "o recurso provido tira a limitacao de vigor");

    assert.equal(await candidato(alto), true);
    assert.equal(await candidato(avisado), false, "um aviso nao desce ninguem");
    assert.equal(await candidato(provido), false, "uma limitacao com recurso provido nao esta em vigor");
    await p.cicloDaConfianca.descer();
    assert.deepEqual(await nivel(alto), { nivel: 0, motivo: "sinal_alto" });
    assert.deepEqual(await nivel(avisado), { nivel: 1, motivo: "historico_independente" });
    assert.deepEqual(await nivel(provido), { nivel: 1, motivo: "historico_independente" });
  });

  it("um k1_ok aprova pela porta e o tenant fica no nível 0, como kamba_batch", async () => {
    const tenant = await criarTenant(admin, "confianca-aprova");
    const onb = await caso(tenant, "kyc_pendente");
    await k1(onb, tenant);
    await admin.query(
      `INSERT INTO platform.screening_decision (tenant_id, onboarding_id, sujeito_tipo, sujeito_ref, decisao,
         regras, versao_politica, origem, conteudo_sha256)
       VALUES ($1, $2, 'categoria', 'alimentar', 'permitida', ARRAY['alimentar'], '1.0.0+ensaio', 'regra', $3)`,
      [tenant, onb, randomBytes(32)],
    );
    await aceitarVigentes(admin, tenant);
    assert.equal(await nivel(tenant), null);
    const p = processo();
    assert.equal((await p.aprovacaoDoKyc.aprovar(onb, tenant)).estado, "aprovado");
    assert.equal(
      await contar("SELECT count(*) AS n FROM platform.events_outbox WHERE tenant_id = $1 AND tipo = 'tenant.approved'", [tenant]),
      1,
    );
    assert.deepEqual(await nivel(tenant), { nivel: 0, motivo: "k1_completo" });
    const actor = (
      await admin.query<{ actor_id: string }>(
        "SELECT actor_id FROM platform.audit_log WHERE tenant_id = $1 AND action = 'trust.tecto'",
        [tenant],
      )
    ).rows.map((l) => l.actor_id);
    assert.deepEqual(actor, [`sistema:${CONFIGURACAO_DA_CONFIANCA.versao}`]);
  });

  it("o order.delivered repetido recalcula duas vezes e escreve uma", async () => {
    const tenant = await tenantComK1("entrega");
    const p = processo();
    const metricas = p.metricasDaConfianca;
    const depois = depoisDoTrust(p.recalculo);
    const evento = { tipo: "order.delivered", tenant_id: tenant } as Parameters<typeof depois>[0];
    await depois(evento);
    await depois(evento);
    assert.deepEqual(await nivel(tenant), { nivel: 0, motivo: "k1_completo" });
    assert.equal(await linhasDoTecto(tenant), 1);
    assert.match(metricas.exposicao(), /^confianca_recalculos_total\{origem="entrega",desfecho="mudou"\} 1$/m);
    assert.match(metricas.exposicao(), /^confianca_recalculos_total\{origem="entrega",desfecho="sem_mudanca"\} 1$/m);
  });

  it("o recálculo de A nunca escreve o nível de B: nem o faz nascer, nem o desce", async () => {
    const a = await tenantComK1("isolamento-a");
    const b = await tenantComK1("isolamento-b");
    // C tem o K1 e nenhum nível: o recálculo dele fazia-o nascer.
    const c = await tenantComK1("isolamento-c");
    const p = processo();
    await noNivel1(b);
    // Um sinal alto em B, que o desceria no seu próprio recálculo.
    await p.trust.sinalizar({ tenantId: b, tipo: "mudanca_de_conta", refEvento: randomUUID(), detalhe: {}, ocorridoEm: new Date() });
    const r = await p.recalculo.recalcular(a, "entrega");
    assert.equal(r.tenantId, a);
    assert.deepEqual(await nivel(a), { nivel: 0, motivo: "k1_completo" });
    assert.deepEqual(await nivel(b), { nivel: 1, motivo: "historico_independente" });
    assert.equal(await linhasDoTecto(b), 1, "só o nascimento de B pelo ensaio");
    assert.equal(await nivel(c), null, "o recalculo de A fez nascer C");
    assert.equal(await linhasDoTecto(c), 0);
  });
});

describe("adversarial (f) do KAM-096, os dois lados: a recusa da base e o alerta (KAM-219)", () => {
  /** O processo com o `kamba_app` no lugar do `kamba_batch`: a credencial errada no escritor do tecto. */
  function processoComAAplicacaoNoLote() {
    return montarProcesso({
      lote: app as unknown as ConjuntoSql,
      app: app as unknown as ConjuntoSql,
      efeitos: efeitosDoLote(app as unknown as ConjuntoSql, { carenciaMs: 0 }),
      log: semRegisto,
    });
  }

  /**
   * As recusas que o processo conta, lidas do `/metrics` dele — o que a regra
   * `confianca_tecto_escrita_recusada` lê. O recálculo do processo corre pelo
   * `@kamba/core-ts/confianca`, e a guarda dele é outra instância que não a do
   * `../src`: lida de lá, ficava sempre a zero.
   */
  async function recusasDoProcesso(): Promise<number> {
    const texto = await (await criarApp().request("/metrics")).text();
    const linha = /^tenant_guard_tecto_recusado_total (\d+)$/m.exec(texto);
    assert.ok(linha, "o /metrics do processo não expõe tenant_guard_tecto_recusado_total");
    return Number(linha[1]);
  }

  // O papel errado no escritor é um estado que o `arrancar` recusa (verifica os
  // papéis); aqui monta-se à mão para medir o caminho aninhado do recálculo. A
  // base recusa-o logo na leitura da linha (`SQL_NIVEL_DO_TENANT` lê o `motivo`,
  // que o `kamba_app` não lê): é uma leitura recusada, e não a escrita — essa é
  // o caso seguinte.
  it("o recalculo com o kamba_app no lugar do lote e recusado na leitura do motivo, e a recusa conta uma vez", async () => {
    const tenant = await tenantComK1("tecto-recusado");
    const antes = await recusasDoProcesso();
    await assert.rejects(
      processoComAAplicacaoNoLote().recalculo.recalcular(tenant, "entrega"),
      (e: { code?: string; message?: string }) => e.code === "42501" && /\btrust_level\b/.test(e.message ?? ""),
    );
    assert.equal(await nivel(tenant), null, "a base deixou o kamba_app escrever o tecto");
    assert.equal(await linhasDoTecto(tenant), 0);
    // Uma, e não duas: o erro atravessa o `comTenant` e o `comBatch` do recálculo.
    assert.equal(await recusasDoProcesso(), antes + 1);
  });

  it("o kamba_app a escrever o tecto do proprio tenant, com o contexto dele, leva 42501 e cada tentativa conta", async () => {
    const tenant = await tenantComK1("tecto-proprio");
    await processo().recalculo.recalcular(tenant, "aprovacao");
    assert.deepEqual(await nivel(tenant), { nivel: 0, motivo: "k1_completo" });
    const antes = METRICAS_DA_GUARDA.recusas();
    const c = await app.connect();
    try {
      await assert.rejects(
        comTenant(c, tenant, (t) =>
          t.query("UPDATE platform.trust_level SET tecto_pedido_minor = 999999999 WHERE tenant_id = $1", [tenant]),
        ),
        (e: { code?: string }) => e.code === "42501",
      );
    } finally {
      c.release();
    }
    // A escrita verdadeira do lote (`SQL_DEFINIR_NIVEL`, o INSERT ... ON CONFLICT
    // DO UPDATE), pela aplicação: a mesma recusa, e conta outra vez.
    const d = await app.connect();
    try {
      await assert.rejects(
        comTenant(d, tenant, (t) =>
          t.query(SQL_DEFINIR_NIVEL, [tenant, 1, "999999999", "historico_independente", "sistema:ensaio", "1.0.0", null]),
        ),
        (e: { code?: string; message?: string }) => e.code === "42501" && /\btrust_level\b/.test(e.message ?? ""),
      );
    } finally {
      d.release();
    }
    assert.equal(METRICAS_DA_GUARDA.recusas(), antes + 2);
    assert.deepEqual(await nivel(tenant), { nivel: 0, motivo: "k1_completo" }, "o tecto mudou");
  });

  it("o controlo: o mesmo recalculo como kamba_batch escreve o tecto e nao conta", async () => {
    const tenant = await tenantComK1("tecto-controlo");
    const antes = await recusasDoProcesso();
    await processo().recalculo.recalcular(tenant, "entrega");
    assert.deepEqual(await nivel(tenant), { nivel: 0, motivo: "k1_completo" });
    assert.equal(await linhasDoTecto(tenant), 1);
    assert.equal(await recusasDoProcesso(), antes);
  });
});
