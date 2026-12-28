/**
 * O guia do ES na base e pelo lote (KAM-239), sobre a revisão do guia na base.
 *
 * ```text
 * reinicio    o estado do guia escrito por um processo lê-se igual noutro, sobre
 *             outro pool: o pré-voo, o popup aberto, o número ligado
 * isolamento  o kamba_app de outro tenant não lê o guia pela tabela; a busca pelo
 *             número só devolve o caso e o tenant
 * lote        a reserva da lista, o meta_pagamento, o meta_es e o es_falhado
 *             chegam à base pela rota interna do processo de lote **real**
 *             (`arrancar`), como kamba_batch
 * abandono    a volta dos 30 minutos corre no lote, em todos os tenants, e o
 *             adaptador da aplicação recusa-a pelo nome
 * em baixo    (KAM-254) uma transição feita com o lote em baixo perde o gate e
 *             a fila no instante, e a volta seguinte do lote reconcilia-os a
 *             partir do estado do guia; uma transição concorrente espera pela
 *             tranca e escreve por último
 * número      (KAM-541) o número ligado confere-se com o do dono na volta do lote
 *             **real**, com o token da loja decifrado, até ao gate e à fila
 * sem via     (KAM-254) com o aviso sem via do lote real, um convite que vence
 *             duas vezes não abandona o caso nem gasta tentativa
 * ```
 *
 * Os casos semeiam-se pelo administrador, com o telefone em octetos aleatórios: o
 * guia não decifra o telefone, e o pré-voo lê só a linha (o `telefoneDe` dos
 * ensaios diz `movel`). Os números do KAM-541 são inventados, da gama `900 000`.
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { after, before, describe, it } from "node:test";

import pg from "pg";

import { BASE_DESCARTAVEL } from "./apoio.ts";
import {
  PassoGuiado,
  AvisosEmMemoria,
  SQL_RECONCILIAR_META_ES,
  VarreduraNoLoteError,
  conferirNumeros,
  guiaNaBase,
  type Atestados,
} from "../src/guia/index.ts";
import { DOMINIOS, hmacDe, normalizarTelefone } from "../src/inscricao/identificadores.ts";
import { casosNaBase, type CifraDoCaso, type PoolDaInscricao } from "../src/inscricao/index.ts";
import { tokenDoWabaPeloCofre } from "../src/offboarding/index.ts";
import { cifrarToken, kekParaCifrar } from "../src/onboarding/cifra.ts";
import type { RepositorioDeCasos } from "../src/inscricao/contrato.ts";
import type { ConjuntoSql } from "../src/revisao/index.ts";
import { comTenant } from "../src/tenant_guard/index.ts";
import { ClienteDoLote, LoteIndisponivelError, portasDoGuia } from "../../../services/onboarding-web/src/guia_pelo_lote.ts";
import { CicloDoGuia } from "../../../services/onboarding-web/src/lote/interno.ts";
import { conferenciaDosNumeros } from "../../../services/onboarding-web/src/lote/numeros.ts";
import { arrancar } from "../../../services/onboarding-web/src/lote/processo.ts";
import { NUMERO_POR_CONFIRMAR } from "../../../services/onboarding-web/src/lote/retidos.ts";

/** Obviamente falsa e de baixa entropia: a do X-01, com outro nome. */
const CREDENCIAL = "ensaio-kam-239-credencial-do-lote";
const ORIGEM = "https://onboarding.exemplo.test";

const ATESTADOS: Atestados = {
  versaoDaApp: "2.24.17",
  appAbertaRecentemente: true,
  numeroEmWhatsAppPessoal: false,
  cartaoInternacional: true,
  donoPresente: true,
};

function exigir(nome: string): string {
  const valor = process.env[nome] ?? "";
  if (valor === "") throw new Error(`a variável de ambiente ${nome} não está definida`);
  return valor;
}

function configuracao(papel: "app" | "batch" | "admin"): pg.ClientConfig {
  const base = exigir("KAMBA_DB_NAME");
  if (base !== BASE_DESCARTAVEL) throw new Error(`KAMBA_DB_NAME não é ${BASE_DESCARTAVEL}`);
  const utilizador = { app: "kamba_app", batch: "kamba_batch", admin: exigir("POSTGRES_USER") }[papel];
  const senha = {
    app: "KAMBA_SECRET_DB_APP_PASSWORD",
    batch: "KAMBA_SECRET_DB_BATCH_PASSWORD",
    admin: "POSTGRES_PASSWORD",
  }[papel];
  return {
    host: process.env.KAMBA_DB_HOST ?? "127.0.0.1",
    port: Number(process.env.KAMBA_DB_PORT ?? "5432"),
    database: base,
    user: utilizador,
    password: exigir(senha),
    application_name: `kamba-guia-teste:${papel}`,
  };
}

let admin: pg.Client;
const pools: pg.Pool[] = [];
const casosCriados: string[] = [];
/** Os tenants que o ensaio do encerramento cria (KAM-254). */
const tenantsCriados: string[] = [];
/** A capacidade da lista antes deste ficheiro: repõe-se no fim, para os que correm depois. */
let capacidadeAntes: number | null = null;

function novoPool(papel: "app" | "batch"): pg.Pool {
  const pool = new pg.Pool({ ...configuracao(papel), max: 6 });
  pools.push(pool);
  return pool;
}

/** Um caso em `fase` (por omissão `aguarda_es`), semeado pelo administrador. */
async function caso(fase = "aguarda_es"): Promise<{ readonly id: string; readonly tenant: string }> {
  const r = await admin.query<{ id: string; tenant_id: string }>(
    `INSERT INTO platform.onboarding_case
       (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
     VALUES ($4, 'convite', 'Loja de ensaio', 'mercearia', $1, $2, $1, $3)
     RETURNING id::text AS id, tenant_id::text AS tenant_id`,
    [randomBytes(40), randomBytes(32), randomBytes(32), fase],
  );
  const l = r.rows[0]!;
  casosCriados.push(l.id);
  return { id: l.id, tenant: l.tenant_id };
}

/** Um `phone_number_id` de ensaio: algarismos, como os da Meta, sem forma de telefone. */
function numeroDaMeta(): string {
  return `10${String(Math.floor(Math.random() * 1e12)).padStart(12, "0")}`;
}

/** A cifra não é deste ensaio: o guia não a usa, e o `telefoneDe` é o dos ensaios. */
const SEM_CIFRA = {} as unknown as CifraDoCaso;

/** Os casos sobre a base, com a linha do telefone fixa em `movel`. */
function casosDoEnsaio(pool: pg.Pool): RepositorioDeCasos {
  const base = casosNaBase({ pool: pool as unknown as PoolDaInscricao, cifra: SEM_CIFRA, anelDoPepper: [randomBytes(32), null] });
  const movel = async () => ({ linha: "movel" }) as never;
  // O guia pergunta pelo `telefoneDaLoja` (KAM-545), e a cifra deste ensaio não abre nada.
  return { ...base, telefoneDe: movel, telefoneDaLoja: movel };
}

before(async () => {
  admin = new pg.Client(configuracao("admin"));
  await admin.connect();
  const r = await admin.query<{ n: number }>("SELECT es_max_por_7d AS n FROM platform.onboarding_capacity");
  capacidadeAntes = r.rows[0]?.n ?? null;
});

after(async () => {
  // O administrador é o dono das tabelas: o `kamba_app` não apaga o guia.
  if (casosCriados.length > 0) {
    await admin.query("DELETE FROM platform.onboarding_guia WHERE onboarding_id = ANY ($1::uuid[])", [casosCriados]);
    await admin.query("DELETE FROM platform.onboarding_gate WHERE onboarding_id = ANY ($1::uuid[])", [casosCriados]);
    await admin.query("DELETE FROM platform.waitlist_entry WHERE onboarding_id = ANY ($1::uuid[])", [casosCriados]);
    // As respostas de uma pessoa (KAM-540) são só de juntar, e referenciam os casos.
    await admin.query("ALTER TABLE platform.review_decision_log DISABLE TRIGGER USER");
    await admin.query("DELETE FROM platform.review_decision_log WHERE case_id IN (SELECT id FROM platform.review_case WHERE onboarding_id = ANY ($1::uuid[]))", [casosCriados]);
    await admin.query("ALTER TABLE platform.review_decision_log ENABLE TRIGGER USER");
    await admin.query("DELETE FROM platform.onboarding_aviso WHERE onboarding_id = ANY ($1::uuid[])", [casosCriados]);
    await admin.query("DELETE FROM platform.review_case WHERE onboarding_id = ANY ($1::uuid[])", [casosCriados]);
    await admin.query("DELETE FROM platform.onboarding_case WHERE id = ANY ($1::uuid[])", [casosCriados]);
  }
  if (tenantsCriados.length > 0) {
    await admin.query("DELETE FROM platform.tenant_channels WHERE tenant_id = ANY ($1::uuid[])", [tenantsCriados]);
    await admin.query("DELETE FROM platform.tenants WHERE id = ANY ($1::uuid[])", [tenantsCriados]);
  }
  // A capacidade que este ficheiro pôs a uma vaga volta ao que estava (achado 7 da revisão adversarial).
  if (capacidadeAntes !== null) {
    await admin.query("UPDATE platform.onboarding_capacity SET es_max_por_7d = $1", [capacidadeAntes]);
  }
  for (const pool of pools) await pool.end().catch(() => undefined);
  await admin.end();
});

describe("o guia na base (KAM-239)", () => {
  it("KAM-239: o estado do guia escrito por um processo lê-se igual noutro processo, depois do reinício", async () => {
    const { id, tenant } = await caso();
    const numero = numeroDaMeta();
    const primeiro = novoPool("app");
    const guia = guiaNaBase({ pool: primeiro as unknown as PoolDaInscricao });
    assert.equal((await guia.abrir(id)).estado, "pre_voo");
    await guia.gravarPreflight(id, {
      itens: [
        { id: "app_versao", tipo: "atestado", ok: true, detalhe: "ok" },
        { id: "numero_movel", tipo: "auto", ok: false, detalhe: "fixo_rota_cloud_only" },
      ],
      podeAbrir: true,
      rota: "cloud_only",
      avaliadoEm: new Date("2026-11-22T10:00:00.000Z"),
    });
    const aberto = new Date("2026-11-22T10:01:00.000Z");
    assert.equal(await guia.transitar(id, "pre_voo", "iniciado", { iniciadoEm: aberto, motivo: null }), true);
    assert.equal(await guia.transitar(id, "pre_voo", "iniciado", {}), false, "compare-and-set");
    assert.equal(await guia.transitar(id, "iniciado", "es_concluido", { phoneNumberId: numero, wabaId: "waba-ensaio" }), true);
    await guia.marcar(id, "numeroConfirmado");

    // **O reinício**: o primeiro processo morre, e o segundo nasce sobre outro pool.
    await primeiro.end();
    pools.splice(pools.indexOf(primeiro), 1);
    const segundo = guiaNaBase({ pool: novoPool("app") as unknown as PoolDaInscricao });
    const lido = await segundo.ler(id);
    assert.ok(lido, "o guia sobrevive");
    assert.equal(lido.estado, "es_concluido");
    assert.equal(lido.iniciadoEm?.toISOString(), aberto.toISOString());
    assert.equal(lido.phoneNumberId, numero);
    assert.equal(lido.wabaId, "waba-ensaio");
    assert.equal(lido.numeroConfirmado, true);
    assert.equal(lido.sincronizado, false);
    assert.equal(lido.preflight?.rota, "cloud_only", "a rota deriva dos itens");
    assert.equal(lido.preflight?.podeAbrir, true);
    assert.equal(lido.preflight?.avaliadoEm.toISOString(), "2026-11-22T10:00:00.000Z");
    assert.equal(await segundo.porPhoneNumberId(numero), id, "os sinais da Meta encontram-no pelo número");

    // O pré-voo vive na coluna do caso, na forma do bloco.
    const coluna = await admin.query<{ preflight: unknown }>("SELECT preflight FROM platform.onboarding_case WHERE id = $1", [id]);
    assert.deepEqual(coluna.rows[0]?.preflight, [
      { id: "app_versao", tipo: "atestado", ok: true, detalhe: "ok" },
      { id: "numero_movel", tipo: "auto", ok: false, detalhe: "fixo_rota_cloud_only" },
    ]);

    // E o kamba_app de outro tenant não o lê pela tabela.
    const ligacao = await pools.at(-1)!.connect();
    try {
      const n = await comTenant(ligacao, randomUUID(), async (tx) =>
        (await tx.query("SELECT count(*)::int AS n FROM platform.onboarding_guia WHERE onboarding_id = $1", [id])) as {
          rows: { n: number }[];
        },
      );
      assert.equal(n.rows[0]?.n, 0);
      const meu = await comTenant(ligacao, tenant, async (tx) =>
        (await tx.query("SELECT count(*)::int AS n FROM platform.onboarding_guia WHERE onboarding_id = $1", [id])) as {
          rows: { n: number }[];
        },
      );
      assert.equal(meu.rows[0]?.n, 1);
    } finally {
      ligacao.release();
    }
  });

  it("KAM-239: a reserva, o meta_pagamento, o meta_es e o es_falhado chegam à base pela rota interna do lote", async () => {
    // A capacidade da lista a uma vaga, e a fila vazia: a forma do `limpar` do
    // `capacidade.bd.test.ts`, que corre antes deste.
    await admin.query("DELETE FROM platform.waitlist_entry");
    await admin.query("UPDATE platform.onboarding_capacity SET es_max_por_7d = 1");
    const lote = novoPool("batch");
    const app = novoPool("app");
    const { interna } = await arrancar({
      lote: lote as unknown as ConjuntoSql,
      app: app as unknown as ConjuntoSql,
      log: { warn: () => {}, info: () => {}, error: () => {} },
      inicioDaAmostragem: null,
      guia: { origem: ORIGEM, credencial: CREDENCIAL },
    });
    assert.ok(interna, "o lote serve a rota interna com o guia configurado");
    const cliente = new ClienteDoLote({
      base: "http://lote.invalid",
      credencial: async () => CREDENCIAL,
      buscar: (async (url: string | URL | Request, init?: RequestInit) =>
        interna.request(new URL(String(url)).pathname, init)) as typeof fetch,
    });
    const portas = portasDoGuia<never>({ ambiente: "prod", lote: cliente, emMemoria: () => assert.fail("nada em memória em prod") });
    const casos = casosDoEnsaio(app);
    const guia = new PassoGuiado({
      casos,
      repositorio: guiaNaBase({ pool: app as unknown as PoolDaInscricao }),
      capacidade: portas.lista,
      ligador: { ligar: async () => ({ desfecho: "criado", tentativaId: "tentativa-ensaio" }) },
      gates: portas.gates,
      revisao: portas.revisao,
      pagamento: { verificar: async () => "desconhecido" },
      aviso: new AvisosEmMemoria(),
      anelDoPepper: [randomBytes(32), null],
      chaveDaAssinatura: randomBytes(32),
      origem: ORIGEM,
      configId: "config-de-ensaio",
    });
    const primeiro = await caso();
    const segundo = await caso();
    await guia.preflight(primeiro.id, ATESTADOS);
    await guia.preflight(segundo.id, ATESTADOS);

    assert.equal((await guia.iniciar(primeiro.id)).desfecho, "popup", "a vaga, dada pelo lote");
    assert.equal((await guia.iniciar(segundo.id)).desfecho, "lista_espera", "a segunda vai para a lista");
    const entradas = await admin.query<{ onboarding_id: string; estado: string }>(
      "SELECT onboarding_id::text AS onboarding_id, estado FROM platform.waitlist_entry WHERE onboarding_id = ANY ($1::uuid[]) ORDER BY estado",
      [[primeiro.id, segundo.id]],
    );
    // Pela ordem do `estado`: «aguardando» < «concluido».
    assert.deepEqual(entradas.rows, [
      { onboarding_id: segundo.id, estado: "aguardando" },
      { onboarding_id: primeiro.id, estado: "concluido" },
    ]);
    assert.equal((await portas.lista.posicao(segundo.id))?.estado, "aguardando");

    // O FINISH do popup e o meta_pagamento: o gate na base, pelo lote.
    const numero = numeroDaMeta();
    assert.equal((await guia.concluir(primeiro.id, { code: "code-ensaio", waba_id: "waba-ensaio", phone_number_id: numero })).estado, "subscrito");
    await guia.verificarPagamento(primeiro.id);
    // Um número que não é o do OTP: o meta_es vermelho e o es_falhado na fila.
    assert.equal(await guia.confirmarNumero(numero, "+0 000"), false);
    const gates = await admin.query<{ gate: string; ok: boolean; evidencia_ref: string }>(
      "SELECT gate, ok, evidencia_ref FROM platform.onboarding_gate WHERE onboarding_id = $1 ORDER BY gate",
      [primeiro.id],
    );
    assert.deepEqual(gates.rows, [
      { gate: "meta_es", ok: false, evidencia_ref: "numero_divergente" },
      { gate: "meta_pagamento", ok: false, evidencia_ref: "desconhecido" },
    ]);
    const revisao = await admin.query<{ tipo: string; n: number }>(
      "SELECT tipo, count(*)::int AS n FROM platform.review_case WHERE onboarding_id = $1 GROUP BY tipo",
      [primeiro.id],
    );
    assert.deepEqual(revisao.rows, [{ tipo: "es_falhado", n: 1 }]);
    assert.equal((await guiaNaBase({ pool: app as unknown as PoolDaInscricao }).ler(primeiro.id))?.estado, "falhado");
  });

  it("KAM-239: o abandono dos 30 minutos corre no lote em todos os tenants, e a aplicação recusa-o pelo nome", async () => {
    const app = guiaNaBase({ pool: novoPool("app") as unknown as PoolDaInscricao });
    const vencidos = [await caso(), await caso()];
    const recente = await caso();
    const agora = new Date();
    for (const c of vencidos) {
      await app.abrir(c.id);
      await app.transitar(c.id, "pre_voo", "iniciado", { iniciadoEm: new Date(agora.getTime() - 31 * 60_000) });
    }
    await app.abrir(recente.id);
    await app.transitar(recente.id, "pre_voo", "iniciado", { iniciadoEm: new Date(agora.getTime() - 5 * 60_000) });
    await assert.rejects(app.iniciadosAntesDe(agora), VarreduraNoLoteError);

    const parados: string[] = [];
    const ciclo = new CicloDoGuia({
      lote: novoPool("batch"),
      revisao: { abrir: async () => {} },
      lista: {
        expirarVencidos: async () => 0,
        promover: async () => 0,
        medir: async () => {
          parados.push("medir");
        },
      },
      relogio: () => agora,
    });
    const r = await ciclo.correr();
    assert.deepEqual(r.falhou, []);
    assert.ok(r.abandonados >= 2, "os dois vencidos, de dois tenants");
    for (const c of vencidos) assert.equal((await app.ler(c.id))?.estado, "abandonado");
    assert.equal((await app.ler(recente.id))?.estado, "iniciado", "o de cinco minutos fica");
    assert.deepEqual(parados, ["medir"]);
  });

  it("KAM-254: uma transição feita com o lote em baixo chega ao onboarding_gate e ao review_case quando o lote volta", async () => {
    const lote = novoPool("batch");
    const app = novoPool("app");
    const { processo, interna } = await arrancar({
      lote: lote as unknown as ConjuntoSql,
      app: app as unknown as ConjuntoSql,
      log: { warn: () => {}, info: () => {}, error: () => {} },
      inicioDaAmostragem: null,
      guia: { origem: ORIGEM, credencial: CREDENCIAL },
    });
    assert.ok(interna && processo.guia, "o lote serve a rota interna com o guia configurado");
    const voltaDoLote = processo.guia.ciclo;
    // **O lote em baixo** é o `fetch` a falhar como falha com a porta fechada.
    let emBaixo = false;
    const cliente = new ClienteDoLote({
      base: "http://lote.invalid",
      credencial: async () => CREDENCIAL,
      buscar: (async (url: string | URL | Request, init?: RequestInit) => {
        if (emBaixo) throw new TypeError("fetch failed");
        return interna.request(new URL(String(url)).pathname, init);
      }) as typeof fetch,
    });
    const portas = portasDoGuia<never>({ ambiente: "prod", lote: cliente, emMemoria: () => assert.fail("nada em memória em prod") });
    const repositorio = guiaNaBase({ pool: app as unknown as PoolDaInscricao });
    const guia = new PassoGuiado({
      casos: casosDoEnsaio(app),
      repositorio,
      capacidade: portas.lista,
      ligador: { ligar: async () => assert.fail("o ensaio não liga") },
      gates: portas.gates,
      revisao: portas.revisao,
      pagamento: { verificar: async () => "desconhecido" },
      aviso: new AvisosEmMemoria(),
      anelDoPepper: [randomBytes(32), null],
      chaveDaAssinatura: randomBytes(32),
      origem: ORIGEM,
      configId: "config-de-ensaio",
    });
    /** Um guia em `subscrito` com um número ligado, pela aplicação. */
    const subscrito = async (): Promise<{ readonly id: string; readonly numero: string }> => {
      const { id } = await caso();
      const numero = numeroDaMeta();
      await repositorio.abrir(id);
      assert.equal(await repositorio.transitar(id, "pre_voo", "iniciado", { iniciadoEm: new Date() }), true);
      assert.equal(await repositorio.transitar(id, "iniciado", "es_concluido", { phoneNumberId: numero, wabaId: "waba-ensaio" }), true);
      assert.equal(await repositorio.transitar(id, "es_concluido", "subscrito", {}), true);
      return { id, numero };
    };
    const gateDe = async (id: string): Promise<readonly { ok: boolean; evidencia_ref: string }[]> =>
      (
        await admin.query<{ ok: boolean; evidencia_ref: string }>(
          "SELECT ok, evidencia_ref FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate = 'meta_es'",
          [id],
        )
      ).rows;
    const revisoesDe = async (id: string): Promise<number> =>
      (
        await admin.query<{ n: number }>(
          "SELECT count(*)::int AS n FROM platform.review_case WHERE onboarding_id = $1 AND tipo = 'es_falhado'",
          [id],
        )
      ).rows[0]?.n ?? -1;

    const divergente = await subscrito();
    const desligado = await subscrito();
    const verificado = await subscrito();
    emBaixo = true;
    // O número que não é o do OTP: o guia prende-se na base, e o gate e a fila perdem-se.
    await assert.rejects(guia.confirmarNumero(divergente.numero, "+0 000"), LoteIndisponivelError);
    // O canal desligado: o mesmo.
    await assert.rejects(guia.desligado(desligado.numero), LoteIndisponivelError);
    // O verificado sem o gate verde: a forma do `#talvezVerificar` com o lote em baixo.
    assert.equal(await repositorio.transitar(verificado.id, "subscrito", "verificado", {}), true);
    assert.equal((await repositorio.ler(divergente.id))?.estado, "falhado");
    assert.equal((await repositorio.ler(desligado.id))?.estado, "desligado");
    for (const c of [divergente, desligado, verificado]) assert.deepEqual(await gateDe(c.id), [], "nada chegou ao gate");
    assert.equal(await revisoesDe(divergente.id), 0, "nada chegou à fila");

    // **O lote volta**, e a volta seguinte reconcilia.
    emBaixo = false;
    const r = await voltaDoLote.correr();
    assert.deepEqual(r.falhou, []);
    assert.ok(r.gatesReconciliados >= 3, "os três gates");
    assert.ok(r.revisoesAbertas >= 1, "o es_falhado do preso");
    assert.deepEqual(await gateDe(divergente.id), [{ ok: false, evidencia_ref: "numero_divergente" }]);
    assert.deepEqual(await gateDe(desligado.id), [{ ok: false, evidencia_ref: "desligado" }]);
    assert.deepEqual(await gateDe(verificado.id), [{ ok: true, evidencia_ref: "sincronizado_e_verificado" }]);
    assert.equal(await revisoesDe(divergente.id), 1);

    // **Idempotente**: a volta seguinte não abre outro caso.
    const segunda = await voltaDoLote.correr();
    assert.deepEqual(segunda.falhou, []);
    assert.equal(segunda.revisoesAbertas, 0, "a segunda volta não pede abertura nenhuma");
    assert.equal(await revisoesDe(divergente.id), 1);

    // **E o caso aberto pelo próprio guia conta**: um preso que a rota já levou à
    // fila não ganha segundo caso.
    const comFila = await subscrito();
    assert.equal(await guia.confirmarNumero(comFila.numero, "+0 000"), false);
    assert.equal(await revisoesDe(comFila.id), 1);
    await voltaDoLote.correr();
    assert.equal(await revisoesDe(comFila.id), 1);

    // **KAM-540: uma pessoa solta o dono.** O número errado esquece-se: o aviso seguinte da Meta já não o prende.
    const responder = async (id: string, resposta: string): Promise<string> => {
      const c = (await admin.query("SELECT r.id, r.tenant_id, v.versao FROM platform.review_case r JOIN platform.v_casos_por_ver v ON v.caso_id = r.id WHERE r.onboarding_id = $1 ORDER BY r.criado_at DESC LIMIT 1", [id])).rows[0]!;
      await admin.query("BEGIN");
      await admin.query("SET LOCAL ROLE kamba_breakglass");
      await admin.query("SELECT set_config('app.tenant_id', $1, true)", [c.tenant_id]);
      const r = await admin.query("SELECT platform.revisao_caso_responder($1, $2, 'falei com o dono', 'ana', $3) AS d", [c.id, resposta, c.versao]);
      await admin.query("COMMIT");
      return r.rows[0]!.d as string;
    };
    assert.equal(await responder(comFila.id, "soltar"), "numero_solto");
    assert.equal(await guia.confirmarNumero(comFila.numero, "+0 000"), null);
    assert.equal((await repositorio.ler(comFila.id))?.motivo, "ligacao_recusada");
    await voltaDoLote.correr();
    assert.equal(await revisoesDe(comFila.id), 1, "a volta não o prende outra vez");
    // Liga outra vez o número errado, e é um caso novo, que se vê.
    assert.equal(await repositorio.transitar(comFila.id, "falhado", "iniciado", { iniciadoEm: new Date(), motivo: null }), true);
    assert.equal(await repositorio.transitar(comFila.id, "iniciado", "es_concluido", { phoneNumberId: comFila.numero, wabaId: "waba-ensaio" }), true);
    assert.equal(await repositorio.transitar(comFila.id, "es_concluido", "subscrito", {}), true);
    assert.equal(await guia.confirmarNumero(comFila.numero, "+0 000"), false);
    assert.equal(await revisoesDe(comFila.id), 2);
    assert.equal(await responder(comFila.id, "manter"), "numero_mantido_preso");
    await voltaDoLote.correr();
    assert.equal(await revisoesDe(comFila.id), 2, "um que se manteve preso não abre outro caso");
  });

  it("KAM-254: a reconciliação espera por uma transição por confirmar, e escreve o gate do estado que ganhou", async () => {
    const repositorio = guiaNaBase({ pool: novoPool("app") as unknown as PoolDaInscricao });
    const { id } = await caso();
    await repositorio.abrir(id);
    await repositorio.transitar(id, "pre_voo", "iniciado", { iniciadoEm: new Date() });
    await repositorio.transitar(id, "iniciado", "es_concluido", { phoneNumberId: numeroDaMeta(), wabaId: "waba-ensaio" });
    await repositorio.transitar(id, "es_concluido", "subscrito", {});
    await repositorio.transitar(id, "subscrito", "verificado", {});

    // A transição do `onboarding-web` a meio: o guia passa a `desligado` numa
    // transacção que ainda não confirmou.
    const web = new pg.Client(configuracao("admin"));
    await web.connect();
    try {
      await web.query("BEGIN");
      await web.query("UPDATE platform.onboarding_guia SET estado = 'desligado' WHERE onboarding_id = $1", [id]);
      let acabou = false;
      const reconciliacao = novoPool("batch")
        .query(SQL_RECONCILIAR_META_ES, [1000])
        .then((r) => {
          acabou = true;
          return r;
        });
      await new Promise((feito) => setTimeout(feito, 300));
      assert.equal(acabou, false, "a reconciliação espera pela transição");
      await web.query("COMMIT");
      await reconciliacao;
    } finally {
      await web.end();
    }
    const gate = await admin.query<{ ok: boolean; evidencia_ref: string }>(
      "SELECT ok, evidencia_ref FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate = 'meta_es'",
      [id],
    );
    // Sem a tranca, a leitura de antes escrevia verde por cima do `desligado`.
    assert.deepEqual(gate.rows, [{ ok: false, evidencia_ref: "desligado" }]);
  });

  it("KAM-254: sem via, um convite que vence duas vezes no lote real não abandona o caso nem gasta tentativa", async () => {
    await admin.query("DELETE FROM platform.waitlist_entry");
    await admin.query("UPDATE platform.onboarding_capacity SET es_max_por_7d = 1");
    const { processo } = await arrancar({
      lote: novoPool("batch") as unknown as ConjuntoSql,
      app: novoPool("app") as unknown as ConjuntoSql,
      log: { warn: () => {}, info: () => {}, error: () => {} },
      inicioDaAmostragem: null,
      guia: { origem: ORIGEM, credencial: CREDENCIAL },
    });
    assert.ok(processo.guia, "o lote monta a lista com o aviso sem via");
    const { lista, ciclo } = processo.guia;
    const primeiro = await caso();
    const segundo = await caso();
    assert.equal(await lista.reserve(primeiro.id), "granted");
    assert.equal(await lista.reserve(segundo.id), "lista_espera");
    // A vaga do primeiro sai da janela: a volta do lote convida o segundo, sem via.
    await admin.query(
      "UPDATE platform.waitlist_entry SET concluido_em = now() - interval '8 days' WHERE onboarding_id = $1",
      [primeiro.id],
    );
    const ler = async () =>
      (
        await admin.query<{ estado: string; tentativas: number; fase: string }>(
          `SELECT w.estado, w.tentativas, c.fase FROM platform.waitlist_entry w
             JOIN platform.onboarding_case c ON c.id = w.onboarding_id WHERE w.onboarding_id = $1`,
          [segundo.id],
        )
      ).rows[0];
    assert.deepEqual((await ciclo.correr()).falhou, []);
    assert.equal((await ler())?.estado, "convidado");
    // Vence duas vezes, que era o que abandonava o caso (critério 5 do KAM-095).
    for (let vez = 0; vez < 2; vez += 1) {
      await admin.query(
        `UPDATE platform.waitlist_entry SET convidado_em = now() - interval '3 days',
           convite_expira_em = now() - interval '1 hour' WHERE onboarding_id = $1`,
        [segundo.id],
      );
      assert.deepEqual((await ciclo.correr()).falhou, []);
    }
    assert.deepEqual(await ler(), { estado: "convidado", tentativas: 0, fase: "aguarda_es" });
  });

  it("KAM-254: a reconciliação não reabre um caso decidido, não se deixa tapar pelo teste, apaga o verde velho e não toca nos mortos", async () => {
    const lote = novoPool("batch");
    const app = novoPool("app");
    const { processo } = await arrancar({
      lote: lote as unknown as ConjuntoSql,
      app: app as unknown as ConjuntoSql,
      log: { warn: () => {}, info: () => {}, error: () => {} },
      inicioDaAmostragem: null,
      guia: { origem: ORIGEM, credencial: CREDENCIAL },
    });
    assert.ok(processo.guia);
    const volta = processo.guia.ciclo;
    const repositorio = guiaNaBase({ pool: app as unknown as PoolDaInscricao });
    /** Um guia levado até `estado` pela aplicação, **sem** gate nem fila: o efeito perdido. */
    const guiaEm = async (
      estado: "iniciado" | "subscrito" | "pronto" | "falhado",
      o: { readonly fase?: string; readonly motivo?: "numero_divergente" | "sincronizacao_vencida" } = {},
    ): Promise<{ readonly id: string; readonly tenant: string }> => {
      const c = await caso(o.fase);
      await repositorio.abrir(c.id);
      await repositorio.transitar(c.id, "pre_voo", "iniciado", { iniciadoEm: new Date() });
      if (estado === "iniciado") return c;
      await repositorio.transitar(c.id, "iniciado", "es_concluido", { phoneNumberId: numeroDaMeta(), wabaId: "waba-ensaio" });
      await repositorio.transitar(c.id, "es_concluido", "subscrito", {});
      if (estado === "subscrito") return c;
      if (estado === "falhado") {
        assert.equal(await repositorio.transitar(c.id, "subscrito", "falhado", { motivo: o.motivo ?? "numero_divergente" }), true);
        return c;
      }
      await repositorio.transitar(c.id, "subscrito", "verificado", {});
      assert.equal(await repositorio.transitar(c.id, "verificado", "pronto", {}), true);
      return c;
    };
    const gateDe = async (id: string) =>
      (
        await admin.query<{ ok: boolean; evidencia_ref: string }>(
          "SELECT ok, evidencia_ref FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate = 'meta_es'",
          [id],
        )
      ).rows;
    const casosDe = async (id: string) =>
      (
        await admin.query<{ motivo_codigo: string; estado: string }>(
          "SELECT motivo_codigo, estado FROM platform.review_case WHERE onboarding_id = $1 AND tipo = 'es_falhado' ORDER BY criado_at",
          [id],
        )
      ).rows;

    // (a) O decidido não se reabre: sem o filtro, a fila do guia encadeava um `es_falhado:<8>`.
    const decidido = await guiaEm("falhado");
    // (b) O `es_falhado` do teste ponta a ponta não conta como o do guia.
    const doTeste = await guiaEm("falhado");
    await admin.query(
      `INSERT INTO platform.review_case (tipo, onboarding_id, tenant_id, motivo_codigo, motivo_interno, motivo_publico,
         sla_alerta_at, sla_due_at)
       VALUES ('es_falhado', $1, $2, 'smoke:sem_inbound', 'ensaio KAM-254', 'nao_foi_possivel_validar',
         now() + interval '1 hour', now() + interval '2 hours')`,
      [doTeste.id, doTeste.tenant],
    );
    // (c) Falhado por outro motivo não vai à fila.
    const vencido = await guiaEm("falhado", { motivo: "sincronizacao_vencida" });
    // (d) O verde velho fora de verificado/pronto passa a vermelho; sem gate, fica sem gate.
    const verdeVelho = await guiaEm("subscrito");
    await admin.query(
      `INSERT INTO platform.onboarding_gate (onboarding_id, tenant_id, gate, ok, evidencia_ref)
       VALUES ($1, $2, 'meta_es', true, 'sincronizado_e_verificado')`,
      [verdeVelho.id, verdeVelho.tenant],
    );
    const semGate = await guiaEm("iniciado");
    // (e) Os mortos: um caso cancelado e um tenant encerrado (a purga apagou o gate).
    const cancelado = await guiaEm("pronto", { fase: "cancelado" });
    const encerrado = await guiaEm("pronto");
    await admin.query("INSERT INTO platform.tenants (id, tipo, nome, estado) VALUES ($1, 'pme', 'Loja encerrada', 'encerrado')", [
      encerrado.tenant,
    ]);
    tenantsCriados.push(encerrado.tenant);
    // (f) Um preso cujo caso a fila recusa (rejeitado) não se tenta: falhava em todas as voltas.
    const rejeitado = await guiaEm("falhado", { fase: "rejeitado" });

    const primeira = await volta.correr();
    assert.deepEqual(primeira.falhou, [], "nenhum passo falha: o rejeitado não se tenta");
    assert.deepEqual(
      (await casosDe(decidido.id)).map((r) => r.motivo_codigo),
      ["es_falhado"],
    );
    await admin.query("UPDATE platform.review_case SET estado = 'decidido' WHERE onboarding_id = $1", [decidido.id]);
    assert.deepEqual(
      (await casosDe(doTeste.id)).map((r) => r.motivo_codigo),
      ["smoke:sem_inbound", "es_falhado"],
      "o caso do teste não tapa a prisão",
    );
    assert.deepEqual(await casosDe(vencido.id), []);
    assert.deepEqual(await casosDe(rejeitado.id), []);
    assert.deepEqual(await gateDe(vencido.id), [{ ok: false, evidencia_ref: "sincronizacao_vencida" }]);
    assert.deepEqual(await gateDe(verdeVelho.id), [{ ok: false, evidencia_ref: "guia_nao_verificado" }]);
    assert.deepEqual(await gateDe(semGate.id), []);
    assert.deepEqual(await gateDe(cancelado.id), [], "o caso cancelado não ganha gate");
    assert.deepEqual(await gateDe(encerrado.id), [], "a purga do encerramento não se desfaz");

    const segunda = await volta.correr();
    assert.deepEqual(segunda.falhou, []);
    assert.equal(segunda.revisoesAbertas, 0, "nenhum caso aberto na segunda volta");
    assert.equal(segunda.gatesReconciliados, 0, "nenhum gate mudado na segunda volta");
    assert.deepEqual(
      (await casosDe(decidido.id)).map((r) => [r.motivo_codigo, r.estado]),
      [["es_falhado", "decidido"]],
      "o decidido não se reabre",
    );
  });
});

describe("o número ligado é o do dono (KAM-541)", () => {
  const PEPPER = randomBytes(32);
  const DO_DONO = "+244900000001";
  const KEK = randomBytes(32).toString("base64");
  const NA_KEK = kekParaCifrar("k1", `k1:${KEK}`);
  /** O que a Graph falsa responde por cada `phone_number_id`. */
  const naMeta = new Map<string, () => Response | Promise<Response>>();
  /** Os tokens com que se perguntou cada número. */
  const pedidos: { readonly numero: string; readonly token: string }[] = [];
  const cofre = new Map<string, string>();
  const cofreDosTokens = {
    get: async (ref: string) => cofre.get(ref) ?? assert.fail("referência desconhecida"),
    getRing: async () => [`k1:${KEK}`, null],
    versions: async () => ["k1"],
  } as never;
  const naGraph = (async (url: string | URL | Request, init?: RequestInit) => {
    const u = new URL(String(url));
    assert.equal(u.hostname, "graph.facebook.com");
    assert.equal(u.search, "?fields=display_phone_number");
    const numero = u.pathname.split("/").at(-1)!;
    pedidos.push({ numero, token: new Headers(init?.headers).get("authorization") ?? "" });
    return (naMeta.get(numero) ?? (() => assert.fail("número por preparar")))();
  }) as typeof fetch;
  let volta: CicloDoGuia;
  let repositorio: ReturnType<typeof guiaNaBase>;
  let lote: pg.Pool;

  before(async () => {
    // Os guias dos ensaios de cima não têm canal, e por isso não se lêem.
    lote = novoPool("batch");
    const app = novoPool("app");
    repositorio = guiaNaBase({ pool: app as unknown as PoolDaInscricao });
    const lerDaLoja = tokenDoWabaPeloCofre({ bd: lote as unknown as ConjuntoSql, cofre: cofreDosTokens });
    const { processo } = await arrancar({
      lote: lote as unknown as ConjuntoSql,
      app: app as unknown as ConjuntoSql,
      log: { warn: () => {}, info: () => {}, error: () => {} },
      inicioDaAmostragem: null,
      guia: { origem: ORIGEM, credencial: CREDENCIAL },
      // Do código, e não da cópia compilada que o serviço importa: é este o ficheiro que se prova. A montagem tem o ensaio dela.
      conferirNumeros: () =>
        conferirNumeros({
          lote: lote as unknown as ConjuntoSql,
          tokenDoWaba: lerDaLoja,
          anelDoPepper: [PEPPER, null],
          buscar: naGraph,
        }),
    });
    volta = processo.guia!.ciclo;
  });

  const diz = (display: unknown) => () => Response.json({ display_phone_number: display, id: undefined });

  /** Uma loja com o número ligado, pela aplicação, e o canal que o `gwy` cria, com o token dela no cofre. */
  async function loja(o: { readonly resposta: () => Response | Promise<Response>; readonly sincronizado?: boolean; readonly canal?: boolean; readonly waba?: string }) {
    const { id, tenant } = await caso();
    await admin.query("UPDATE platform.onboarding_case SET phone_hmac = $2 WHERE id = $1", [
      id,
      hmacDe(PEPPER, DOMINIOS.telefone, normalizarTelefone(DO_DONO)),
    ]);
    await admin.query("INSERT INTO platform.tenants (id, tipo, nome, estado) VALUES ($1, 'pme', 'Loja de ensaio', 'onboarding')", [tenant]);
    tenantsCriados.push(tenant);
    const numero = numeroDaMeta();
    const waba = o.waba ?? `waba-${randomUUID()}`;
    if (o.canal !== false) {
      const ref = `meta_token_${randomUUID()}`;
      cofre.set(ref, cifrarToken(NA_KEK.chave, NA_KEK.kid, tenant, `token-de-${tenant}`));
      await admin.query(
        `INSERT INTO platform.tenant_channels (tenant_id, phone_number_id, waba_id, token_ref, channel_mode, estado, vertical)
         VALUES ($1, $2, $3, $4, 'cloud_only', 'ativo', 'vendedor')`,
        [tenant, numero, waba, ref],
      );
    }
    naMeta.set(numero, o.resposta);
    await repositorio.abrir(id);
    await repositorio.transitar(id, "pre_voo", "iniciado", { iniciadoEm: new Date() });
    await repositorio.transitar(id, "iniciado", "es_concluido", { phoneNumberId: numero, wabaId: waba });
    await repositorio.transitar(id, "es_concluido", "subscrito", o.sincronizado === true ? { sincronizado: true } : {});
    return { id, tenant, numero, waba };
  }

  const efeitos = async (id: string) => {
    const g = await repositorio.ler(id);
    const gate = await admin.query<{ ok: boolean }>(
      "SELECT ok FROM platform.onboarding_gate WHERE onboarding_id = $1 AND gate = 'meta_es'", [id]);
    const casos = await admin.query<{ n: number }>(
      "SELECT count(*)::int AS n FROM platform.review_case WHERE onboarding_id = $1 AND tipo = 'es_falhado'", [id]);
    return { estado: g?.estado, motivo: g?.motivo, confirmado: g?.numeroConfirmado, gate: gate.rows[0]?.ok ?? null, casos: casos.rows[0]?.n };
  };
  const POR_CONFERIR = { estado: "subscrito", motivo: null, confirmado: false, gate: null, casos: 0 };
  const outraVez = (id: string) =>
    admin.query("UPDATE platform.onboarding_guia SET numero_tentado_at = now() - interval '11 minutes' WHERE onboarding_id = $1", [id]);

  it("o certo confirma-se e o errado pára, com o gate e a fila, na mesma volta e com o token da própria loja", async () => {
    const certa = await loja({ resposta: diz("+244 900 000 001"), sincronizado: true });
    const semMais = await loja({ resposta: diz("244900000001"), sincronizado: true });
    const porSincronizar = await loja({ resposta: diz("+244 900-000-001") });
    const errada = await loja({ resposta: diz("+244 900 000 002"), sincronizado: true });
    const deOutroPais = await loja({ resposta: diz("+1 631-555-5555") });
    const r = await volta.correr();
    assert.deepEqual([r.falhou, r.numerosPorLer], [[], []]);
    assert.deepEqual([r.numerosConfirmados, r.numerosDivergentes], [3, 2]);
    const certo = { estado: "verificado", motivo: null, confirmado: true, gate: true, casos: 0 };
    assert.deepEqual(await efeitos(certa.id), certo);
    assert.deepEqual(await efeitos(semMais.id), certo);
    assert.deepEqual(await efeitos(porSincronizar.id), { ...POR_CONFERIR, confirmado: true });
    const preso = { estado: "falhado", motivo: "numero_divergente", confirmado: false, gate: false, casos: 1 };
    assert.deepEqual(await efeitos(errada.id), preso);
    assert.deepEqual(await efeitos(deOutroPais.id), preso);
    assert.equal(pedidos.find((p) => p.numero === certa.numero)?.token, `Bearer token-de-${certa.tenant}`);
    // Decidido, não se volta a perguntar.
    const antes = pedidos.length;
    for (const l of [certa, errada, porSincronizar]) await outraVez(l.id);
    await volta.correr();
    assert.equal(pedidos.length, antes);
  });

  it("a montagem do processo lê a chave e o token do cofre", async () => {
    const l = await loja({ resposta: diz(DO_DONO) });
    const conferir = await conferenciaDosNumeros({
      lote: lote as unknown as ConjuntoSql,
      cofre: { getRing: async () => [PEPPER.toString("base64"), null] },
      cofreDosTokens,
      env: {},
      log: { warn: () => assert.fail("a chave está lá") },
      buscar: naGraph,
    });
    assert.deepEqual(await conferir?.(), { confirmados: 1, divergentes: 0, falhas: [] });
    assert.equal((await efeitos(l.id)).confirmado, true);
  });

  it("uma leitura que falha não confirma nem prende, não pára as outras, e repete-se dez minutos depois", async () => {
    const respostas: readonly (() => Response | Promise<Response>)[] = [
      () => new Response("{}", { status: 500 }),
      () => Promise.reject(new TypeError("fetch failed")),
      () => new Response("isto não é JSON"),
      () => Response.json({}),
      diz(""),
      diz(null),
      diz("indisponível"),
      diz("\u2068+244 900 000 002\u2069"),
      () => Response.json({ id: "outro", display_phone_number: "+244 900 000 002" }),
    ];
    const falhadas = [];
    for (const resposta of respostas) falhadas.push(await loja({ resposta }));
    const boa = await loja({ resposta: diz(DO_DONO) });
    const r = await volta.correr();
    assert.deepEqual(r.falhou, ["numero"]);
    assert.deepEqual([...r.numerosPorLer].sort(), ["SyntaxError", "TypeError", "outro_numero", "recusada_500", "sem_numero"]);
    assert.equal(r.numerosConfirmados, 1);
    assert.equal((await efeitos(boa.id)).confirmado, true);
    for (const l of falhadas) assert.deepEqual(await efeitos(l.id), POR_CONFERIR);
    const antes = pedidos.length;
    assert.deepEqual((await volta.correr()).falhou, [], "antes dos dez minutos não se repete");
    assert.equal(pedidos.length, antes);
    for (const l of falhadas) {
      naMeta.set(l.numero, diz(DO_DONO));
      await outraVez(l.id);
    }
    assert.equal((await volta.correr()).numerosConfirmados, falhadas.length);
  });

  it("não lê com o token de outra loja, nem um guia sem canal, preso, cancelado ou de uma loja encerrada", async () => {
    const alheia = await loja({ resposta: diz(DO_DONO) });
    await volta.correr();
    // O guia aponta para o número e a conta da outra, sem canal seu.
    const intrusa = await loja({ resposta: diz(DO_DONO), canal: false });
    await admin.query("UPDATE platform.onboarding_guia SET phone_number_id = $2, waba_id = $3 WHERE onboarding_id = $1", [
      intrusa.id, alheia.numero, alheia.waba,
    ]);
    const morta = await loja({ resposta: diz(DO_DONO) });
    await admin.query("UPDATE platform.onboarding_case SET fase = 'cancelado' WHERE id = $1", [morta.id]);
    const encerrada = await loja({ resposta: diz(DO_DONO) });
    await admin.query("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = $1", [encerrada.tenant]);
    const presa = await loja({ resposta: diz(DO_DONO) });
    await admin.query("UPDATE platform.onboarding_guia SET estado = 'falhado', motivo = 'numero_divergente' WHERE onboarding_id = $1", [presa.id]);
    const antes = pedidos.length;
    assert.deepEqual((await volta.correr()).falhou, []);
    assert.equal(pedidos.length, antes, "nada se perguntou");
    for (const l of [intrusa, morta, encerrada]) assert.equal((await efeitos(l.id)).confirmado, false);
  });

  it("a mesma conta da Meta em duas lojas lê-se em cada uma com o token dela", async () => {
    const primeira = await loja({ resposta: diz(DO_DONO) });
    const segunda = await loja({ resposta: diz(DO_DONO), waba: primeira.waba });
    assert.equal((await volta.correr()).numerosConfirmados, 2);
    for (const l of [primeira, segunda]) {
      assert.equal(pedidos.find((p) => p.numero === l.numero)?.token, `Bearer token-de-${l.tenant}`);
    }
  });

  it("vários números diferentes e nenhum certo não prendem ninguém: a chave é que pode estar errada", async () => {
    const lojas = [await loja({ resposta: diz("+244 900 000 002") }), await loja({ resposta: diz("+244 900 000 003") })];
    const r = await volta.correr();
    assert.deepEqual([r.numerosConfirmados, r.numerosDivergentes, r.numerosPorLer], [0, 0, ["chave_suspeita"]]);
    for (const l of lojas) assert.deepEqual(await efeitos(l.id), POR_CONFERIR);
    // Com um certo ao lado, a chave está provada e os outros prendem-se.
    await loja({ resposta: diz(DO_DONO) });
    for (const l of lojas) await outraVez(l.id);
    assert.equal((await volta.correr()).numerosDivergentes, 2);
  });

  it("uma resposta que chega depois de o dono recomeçar não escreve sobre a ligação nova, e a nova lê-se logo", async () => {
    let l: Awaited<ReturnType<typeof loja>>;
    const recomecar = async () => {
      // O dono desliga e volta a ligar o mesmo número, enquanto a Meta responde.
      await repositorio.transitar(l.id, "subscrito", "desligado", {});
      await repositorio.transitar(l.id, "desligado", "iniciado", { iniciadoEm: new Date(), numeroConfirmado: false });
      await repositorio.transitar(l.id, "iniciado", "es_concluido", { phoneNumberId: l.numero, wabaId: l.waba });
      await repositorio.transitar(l.id, "es_concluido", "subscrito", {});
      return diz("+244 900 000 002")();
    };
    l = await loja({ resposta: recomecar });
    const r = await volta.correr();
    assert.deepEqual([r.numerosConfirmados, r.numerosDivergentes], [0, 0]);
    assert.deepEqual(await efeitos(l.id), POR_CONFERIR);
    naMeta.set(l.numero, diz(DO_DONO));
    assert.equal((await volta.correr()).numerosConfirmados, 1, "uma ligação nova não espera pelos dez minutos da antiga");
  });

  it("a métrica conta o que espera, e o registo da base recusa ao lote o resto do guia", async () => {
    const l = await loja({ resposta: () => new Response("{}", { status: 500 }) });
    await admin.query(
      "UPDATE platform.onboarding_guia SET numero_ligado_at = now() - interval '2 hours', iniciado_at = now() - interval '2 hours' WHERE onboarding_id = $1",
      [l.id],
    );
    const valor = async () => {
      await NUMERO_POR_CONFIRMAR.ler(lote as never, { error: () => assert.fail("a leitura falhou") });
      return Number(/^guia_numero_por_confirmar_age_seconds (\S+)$/m.exec(NUMERO_POR_CONFIRMAR.exposicao())?.[1]);
    };
    const espera = await valor();
    assert.ok(espera >= 7200 && espera < 7300, String(espera));
    await admin.query("UPDATE platform.onboarding_guia SET numero_confirmado = true WHERE onboarding_id = $1", [l.id]);
    assert.ok((await valor()) < 7200);
    await assert.rejects(lote.query("UPDATE platform.onboarding_guia SET sincronizado = true WHERE onboarding_id = $1", [l.id]), /permission denied/);
  });
});
