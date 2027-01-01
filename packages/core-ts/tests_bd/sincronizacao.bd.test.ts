/**
 * A sincronização do WhatsApp de uma loja contra a base, do pedido à Meta ao `verificado` no guia (KAM-543).
 *
 * Corre o código do processo: a volta do `onboarding-lote` como `kamba_batch` e o tratamento dos avisos como
 * `kamba_resolver` e `kamba_app`. O corpo de cada aviso é o do simulador da Meta, explodido pela entrada e passado por
 * JSON, como vai na fila. Só a Graph é falsa; a fila, a assinatura e os processos separados provam-se nas jornadas.
 *
 * A Meta repete os avisos e entrega-os fora de ordem; daí metade destes casos.
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { after, before, beforeEach, describe, it } from "node:test";

import { GraphFalso, Gerador, corpo, interlocutorDe, type OpcoesDeCampo } from "@kamba/meta-sim";
import type pg from "pg";

import { avisoDeSincronizacao, tratarSincronizacao, type DesfechoDaSincronizacao } from "../src/coexistencia/index.ts";
import { explodir } from "../src/entrada/explosao.ts";
import {
  AvisosEmMemoria,
  CapacidadeEmMemoria,
  GatesEmMemoria,
  PassoGuiado,
  RevisaoEmMemoria,
  SQL_CONFIRMAR_NUMERO,
  SQL_SINCRONIZACAO_POR_ACABAR,
  SQL_SINCRONIZACAO_POR_PEDIR,
  guiaNaBase,
  sincronizarLojas,
  type VoltaDaSincronizacao,
} from "../src/guia/index.ts";
import { casosNaBase, type CifraDoCaso, type PoolDaInscricao } from "../src/inscricao/index.ts";
import { Onboarding, REF_DA_KEK, SQL_CANAL_A_RELIGAR } from "../src/onboarding/index.ts";
import { varrerProvisionamentos } from "../src/provisioning/index.ts";
import { OpenBaoFakeProvider } from "../src/secrets/index.ts";
import { comTenant } from "../src/tenant_guard/index.ts";
import { MaquinaSql, RegistoDoTesteSql, SQL_CASOS_DA_ACTIVACAO, SmokeOwnerAssisted } from "../src/activacao/index.ts";
import { lerRegisto } from "../../../services/onboarding-web/src/lote/documentos/estado.ts";
import { apagarTenant, ligar, poolDe } from "./apoio.ts";

const H = 3_600_000;
const T0 = new Date("2026-12-27T12:00:00.000Z");

interface Loja {
  readonly caso: string;
  readonly tenant: string;
  readonly numero: string;
  readonly waba: string;
}

describe("a sincronização da loja contra a base (KAM-543)", () => {
  let admin: pg.Client;
  let app: pg.Client;
  let resolvedor: pg.Client;
  let lote: pg.Client;
  let agora = T0;
  let recusar: (passo: string, numero: string) => Response | Promise<Response> | null;
  let pedidos: { readonly numero: string; readonly passo: string; readonly token: string }[] = [];
  const criadas: Loja[] = [];
  const g = new Gerador("kam-543");
  const quem = interlocutorDe(g);

  const buscar = (async (url: string | URL | Request, init?: RequestInit) => {
    const u = new URL(String(url));
    assert.match(u.pathname, /^\/v[\d.]+\/\d+\/smb_app_data$/);
    assert.equal(init?.method, "POST");
    const pedido = JSON.parse(String(init?.body)) as { messaging_product: string; sync_type: string };
    assert.equal(pedido.messaging_product, "whatsapp");
    const numero = u.pathname.split("/").at(-2)!;
    pedidos.push({ numero, passo: pedido.sync_type, token: new Headers(init?.headers).get("authorization") ?? "" });
    return (await recusar(pedido.sync_type, numero)) ?? Response.json({ messaging_product: "whatsapp", request_id: `r-${pedidos.length}` });
  }) as typeof fetch;

  const volta = (extra: Partial<Parameters<typeof sincronizarLojas>[0]> = {}): Promise<VoltaDaSincronizacao> =>
    sincronizarLojas({ lote, tokenDoWaba: async (w, t) => `${w}/${t}`, buscar, agora: () => agora, ...extra });

  /** A Meta manda um aviso do histórico ou dos contactos, em `em`. */
  async function aviso(l: Loja, campo: "history" | "smb_app_state_sync", opcoes: Partial<OpcoesDeCampo> = {}, em = agora): Promise<DesfechoDaSincronizacao> {
    const canal = { wabaId: l.waba, phoneNumberId: l.numero, telefone: "900000000" } as never;
    const c = corpo(g, { canal, mudancas: [{ campo, opcoes: { canal, quem, ...opcoes } }] });
    const [e] = explodir({ ...c, entry: c.entry.map((x) => ({ ...x, id: l.waba, time: Math.floor(em.getTime() / 1000) })) }, "a".repeat(64)).eventos;
    assert.ok(e?.sincronizacao !== undefined);
    const carga = JSON.parse(JSON.stringify({ kind: e.kind, wabaId: e.wabaId, phoneNumberId: e.phoneNumberId, sincronizacao: e.sincronizacao })) as unknown;
    return tratarSincronizacao(
      { resolvedor, naLoja: (t, trabalho) => comTenant(app, t, () => trabalho(app as never)) as never, agora: () => agora },
      avisoDeSincronizacao(carga),
    );
  }

  /** Uma loja que acabou de ligar o número que já usa, como o `gwy` e o guia a deixam. */
  async function loja(o: { readonly confirmado?: boolean; readonly modo?: string; readonly estadoDoCanal?: string; readonly porLigar?: boolean } = {}): Promise<Loja> {
    const c = await admin.query<{ id: string; tenant_id: string }>(
      `INSERT INTO platform.onboarding_case (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
       VALUES ('aguarda_es', 'convite', 'Loja de ensaio', 'mercearia', $1, $2, $1, $3) RETURNING id::text, tenant_id::text`,
      [randomBytes(40), randomBytes(32), randomBytes(32)],
    );
    const { id: caso, tenant_id: tenant } = c.rows[0]!;
    const l = { caso, tenant, numero: `10${String(Math.floor(Math.random() * 1e12)).padStart(12, "0")}`, waba: `W${randomUUID().slice(0, 18)}` };
    criadas.push(l);
    await admin.query("INSERT INTO platform.tenants (id, tipo, nome, estado) VALUES ($1, 'pme', 'Loja de ensaio', 'onboarding')", [tenant]);
    if (o.porLigar === true) return l;
    await admin.query(
      `INSERT INTO platform.tenant_channels (tenant_id, phone_number_id, waba_id, token_ref, channel_mode, estado, vertical)
       VALUES ($1, $2, $3, $4, $5, $6, 'vendedor')`,
      [tenant, l.numero, l.waba, `t-${tenant}`, o.modo ?? "coexistencia", o.estadoDoCanal ?? "ativo"],
    );
    await admin.query(
      `INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, phone_number_id, waba_id, iniciado_at, numero_ligado_at, numero_confirmado)
       VALUES ($1, $2, 'subscrito', $3, $4, $5, $5, $6)`,
      [caso, tenant, l.numero, l.waba, T0, o.confirmado ?? true],
    );
    return l;
  }

  const ver = async (l: Loja) =>
    (await admin.query(
      `SELECT g.estado AS guia, g.motivo, g.sincronizado, x.estado, x.passos_feitos AS passos, x.contactos_vistos AS contactos,
              x.mensagens_vistas AS mensagens, x.contactos_request_id AS rc, x.historico_request_id AS rh
         FROM platform.onboarding_guia g JOIN platform.tenant_channels k ON k.tenant_id = g.tenant_id
         LEFT JOIN platform.channel_coexistence x ON x.channel_id = k.id WHERE g.onboarding_id = $1`, [l.caso])).rows[0];
  const emQue = async (l: Loja): Promise<string> => {
    const v = await ver(l);
    return `${v.guia}/${v.estado}`;
  };
  const dela = (l: Loja): string[] => pedidos.filter((p) => p.numero === l.numero).map((p) => p.passo);
  const medida = async (sql: string): Promise<number> => (await lote.query<{ valor: number }>(sql)).rows[0]!.valor;
  const mais = (horas: number): Date => new Date(T0.getTime() + horas * H);
  const OS_DOIS = ["smb_app_state_sync", "history"];

  async function limpar(): Promise<void> {
    for (const l of criadas.splice(0)) {
      await admin.query("DELETE FROM platform.onboarding_guia WHERE onboarding_id = $1", [l.caso]);
      await admin.query("DELETE FROM platform.channel_coexistence WHERE tenant_id = $1", [l.tenant]);
      await admin.query("DELETE FROM platform.channel_onboarding WHERE tenant_id = $1", [l.tenant]);
      await admin.query("DELETE FROM platform.tenant_channels WHERE tenant_id = $1", [l.tenant]);
      for (const t of ["onboarding_smoke", "onboarding_gate", "onboarding_aviso"]) await admin.query(`DELETE FROM platform.${t} WHERE onboarding_id = $1`, [l.caso]);
      await admin.query("ALTER TABLE platform.review_decision_log DISABLE TRIGGER USER");
      await admin.query("DELETE FROM platform.review_decision_log WHERE tenant_id = $1", [l.tenant]);
      await admin.query("ALTER TABLE platform.review_decision_log ENABLE TRIGGER USER");
      await admin.query("DELETE FROM platform.review_case WHERE onboarding_id = $1", [l.caso]);
      await admin.query("DELETE FROM platform.onboarding_case WHERE id = $1", [l.caso]);
      await apagarTenant(admin, l.tenant);
    }
  }

  before(async () => {
    [admin, app, resolvedor, lote] = await Promise.all([ligar("admin"), ligar("app"), ligar("resolver"), ligar("batch")]);
  });
  after(async () => {
    await limpar();
    for (const c of [admin, app, resolvedor, lote]) await c.end();
  });
  beforeEach(async () => {
    await limpar();
    agora = T0;
    recusar = () => null;
    pedidos = [];
  });

  it("feliz: pede os dois, soma os lotes, e só o último acaba e fecha o passo do guia", async () => {
    const l = await loja();
    const v = await volta();
    assert.deepEqual(v, { pedidos: 2, alertadas: 0, fechadas: 0, falhadas: 0, verificados: 0, falhas: [] });
    assert.deepEqual(pedidos, OS_DOIS.map((passo) => ({ numero: l.numero, passo, token: `Bearer ${l.waba}/${l.tenant}` })));
    assert.deepEqual(await ver(l), {
      guia: "a_sincronizar", motivo: null, sincronizado: false, estado: "a_sincronizar", passos: ["contactos"],
      contactos: 0, mensagens: 0, rc: "r-1", rh: "r-2",
    });
    assert.equal(await aviso(l, "smb_app_state_sync"), "aplicado");
    assert.equal(await aviso(l, "smb_app_state_sync"), "aplicado");
    assert.equal(await aviso(l, "history", { progresso: 55 }), "aplicado");
    assert.equal((await volta()).verificados, 0, "um lote a meio não acaba");
    assert.equal(await aviso(l, "history"), "aplicado");
    assert.equal((await volta()).verificados, 1);
    const fim = await ver(l);
    assert.deepEqual([fim.guia, fim.sincronizado, fim.estado, fim.contactos, fim.mensagens], ["verificado", true, "sincronizado", 2, 2]);
    // Cada passo pediu-se uma vez, e depois do fim nada mexe.
    assert.deepEqual(dela(l), OS_DOIS);
    assert.equal(await aviso(l, "history"), "sem_efeito");
    assert.equal(await aviso(l, "smb_app_state_sync"), "sem_efeito");
    await volta();
    assert.deepEqual(await ver(l), fim);
  });

  it("sem histórico: a recusa do dono fecha com êxito, antes ou depois dos contactos", async () => {
    const l = await loja();
    await volta();
    assert.equal(await aviso(l, "history", { semHistorico: true }), "aplicado");
    assert.equal(await aviso(l, "history", { semHistorico: true }), "sem_efeito", "a reentrega não faz nada");
    await volta();
    assert.equal(await emQue(l), "verificado/sincronizado_sem_historico");
  });

  it("fora de ordem: o fim antes dos outros lotes e dos contactos", async () => {
    const l = await loja();
    // A Meta aceitou os contactos, e o processo morreu antes de o escrever.
    recusar = () => new Response("{}", { status: 500 });
    await volta();
    assert.equal(await aviso(l, "history"), "aplicado");
    assert.equal(await aviso(l, "history", { progresso: 30 }), "aplicado", "os outros lotes ainda contam");
    await volta();
    assert.equal(await emQue(l), "a_sincronizar/a_sincronizar");
    assert.equal(await aviso(l, "smb_app_state_sync"), "aplicado");
    await volta();
    assert.equal(await emQue(l), "verificado/sincronizado");
    // E um fim repetido não soma outra vez.
    assert.equal((await ver(l)).mensagens, 2);
    assert.deepEqual(dela(l), OS_DOIS, "o que já chegou não se volta a pedir");
  });

  it("uma recusa da Meta não escreve nada, não pára os outros pedidos, e repete-se dez minutos depois", async () => {
    const [ma, boa, morta] = [await loja(), await loja(), await loja()];
    recusar = (_p, numero) =>
      numero === ma.numero
        ? Response.json({ error: { code: 131000, message: `o numero ${numero}` } }, { status: 400 })
        : numero === morta.numero ? Promise.reject(new TypeError("fetch failed")) : null;
    const v = await volta();
    assert.deepEqual([v.pedidos, [...v.falhas].sort()], [2, ["131000", "131000", "TypeError", "TypeError"]]);
    assert.deepEqual([dela(ma), dela(boa)], [OS_DOIS, OS_DOIS], "recusados os contactos, o histórico pede-se na mesma");
    assert.deepEqual((await ver(ma)).passos, []);
    recusar = () => null;
    agora = new Date(T0.getTime() + 9 * 60_000);
    assert.equal((await volta()).pedidos, 0);
    agora = new Date(T0.getTime() + 10 * 60_000);
    assert.equal((await volta()).pedidos, 4);
    // Só o histórico recusado: os contactos não se pedem duas vezes.
    const meia = await loja();
    recusar = (passo) => (passo === "history" ? new Response("isto não é JSON", { status: 503 }) : null);
    assert.deepEqual((await volta()).falhas, ["recusada_503"]);
    recusar = () => null;
    agora = new Date(T0.getTime() + 20 * 60_000);
    await volta();
    assert.deepEqual(dela(meia), [...OS_DOIS, "history"]);
  });

  it("a resposta perdida: a Meta diz que já tinha aceitado, e o pedido conta como feito", async () => {
    const [l, tarde] = [await loja(), await loja()];
    recusar = (passo, numero) => {
      if (numero === tarde.numero) return Response.json({ error: { code: 2593108 } }, { status: 400 });
      return passo === "smb_app_state_sync" ? Promise.reject(new TypeError("fetch failed")) : null;
    };
    assert.deepEqual([...(await volta()).falhas].sort(), ["TypeError", "fora_das_24h", "fora_das_24h"]);
    assert.deepEqual((await ver(l)).passos, []);
    recusar = (_p, numero) => (numero === l.numero ? Response.json({ error: { code: 2593107 } }, { status: 400 }) : null);
    agora = new Date(T0.getTime() + 10 * 60_000);
    await volta();
    const v = await ver(l);
    assert.deepEqual([v.passos, v.rc, v.rh !== null], [["contactos"], null, true]);
    assert.deepEqual(dela(l), [...OS_DOIS, "smb_app_state_sync"]);
  });

  it("um contacto mudado antes do primeiro pedido não conta como pedido aceite", async () => {
    const l = await loja({ confirmado: false });
    await volta();
    assert.equal(await aviso(l, "smb_app_state_sync"), "aplicado");
    await lote.query(SQL_CONFIRMAR_NUMERO, [l.caso, l.numero, T0]);
    await volta();
    assert.deepEqual(dela(l), OS_DOIS);
  });

  it("uma loja aberta não falha por falta do histórico: o número dela funciona", async () => {
    const l = await loja();
    await admin.query("UPDATE platform.onboarding_case SET fase = 'activo' WHERE id = $1", [l.caso]);
    recusar = () => new Response("{}", { status: 400 });
    await volta();
    agora = mais(24);
    await volta();
    assert.equal(await emQue(l), "verificado/falhado");
    assert.equal(await medida(SQL_SINCRONIZACAO_POR_ACABAR), 0);
  });

  it("sem o token da loja diz-se, e nada se pede", async () => {
    const l = await loja();
    const v = await volta({ tokenDoWaba: async () => Promise.reject(Object.assign(new Error("x"), { name: "SemTokenError" })) });
    assert.deepEqual([v.pedidos, v.falhas], [0, ["SemTokenError"]]);
    assert.deepEqual(dela(l), []);
  });

  it("o número por confirmar não se pede, e o já sincronizado espera por ele", async () => {
    const l = await loja({ confirmado: false });
    await volta();
    assert.deepEqual(dela(l), []);
    assert.equal(await emQue(l), "a_sincronizar/a_sincronizar", "o prazo já corre");
    await aviso(l, "smb_app_state_sync");
    await aviso(l, "history");
    assert.equal((await volta()).verificados, 0);
    const v = await ver(l);
    assert.deepEqual([v.guia, v.sincronizado], ["a_sincronizar", true]);
    // A conferência do KAM-541, com a instrução dela, é que fecha.
    await lote.query(SQL_CONFIRMAR_NUMERO, [l.caso, l.numero, T0]);
    assert.equal((await ver(l)).guia, "verificado");
  });

  it("às 12 h alerta uma vez; às 24 h com os dois pedidos aceites fecha, com e sem mensagens", async () => {
    const [com, sem] = [await loja(), await loja()];
    await volta();
    await aviso(com, "history", { progresso: 80 });
    agora = mais(12);
    assert.equal((await volta()).alertadas, 2);
    assert.equal((await volta()).alertadas, 0);
    agora = new Date(mais(24).getTime() - 1);
    assert.equal((await volta()).fechadas, 0);
    agora = mais(24);
    const v = await volta();
    assert.deepEqual([v.fechadas, v.falhadas, v.verificados], [2, 0, 2]);
    assert.equal(await emQue(com), "verificado/sincronizado");
    assert.equal(await emQue(sem), "verificado/sincronizado_sem_historico");
  });

  it("às 24 h sem os pedidos aceites falha, diz porquê, e um aviso tardio não a ressuscita", async () => {
    const l = await loja();
    recusar = () => new Response("{}", { status: 400 });
    await volta();
    agora = mais(24);
    assert.equal((await volta()).falhadas, 1);
    const v = await ver(l);
    assert.deepEqual([v.guia, v.motivo, v.estado], ["falhado", "sincronizacao_vencida", "falhado"]);
    assert.ok((await medida(SQL_SINCRONIZACAO_POR_ACABAR)) > 0, "continua à vista até o dono ligar outra vez");
    assert.equal(await aviso(l, "history"), "sem_efeito");
    recusar = () => null;
    agora = mais(25);
    pedidos = [];
    await volta();
    assert.deepEqual([await emQue(l), dela(l)], ["falhado/falhado", []]);

    // O dono liga outra vez: é outra sincronização, e um aviso da primeira não conta para ela.
    await admin.query(
      "UPDATE platform.onboarding_guia SET estado = 'subscrito', motivo = NULL, iniciado_at = $2, numero_ligado_at = $2 WHERE onboarding_id = $1",
      [l.caso, mais(26)]);
    agora = mais(26);
    assert.equal((await volta()).pedidos, 2);
    assert.equal(await aviso(l, "history", {}, mais(3)), "atrasado");
    assert.equal(await emQue(l), "a_sincronizar/a_sincronizar");
    agora = mais(27);
    assert.equal(await aviso(l, "history"), "aplicado");
    await volta();
    assert.equal(await emQue(l), "verificado/sincronizado");
  });

  it("às 24 h um canal que caiu falha, mesmo com os dois pedidos aceites", async () => {
    const l = await loja();
    await volta();
    assert.deepEqual(dela(l), OS_DOIS);
    await admin.query("UPDATE platform.channel_coexistence SET motivo_desligamento = 'change_number', desligado_em = $2 WHERE tenant_id = $1", [l.tenant, mais(1)]);
    agora = mais(24);
    const v = await volta();
    assert.deepEqual([v.fechadas, v.falhadas], [0, 1]);
    assert.equal((await ver(l)).estado, "falhado");
  });

  it("a hora da ligação com microssegundos abre-se uma vez, e duas voltas ao mesmo tempo pedem uma", async () => {
    const l = await loja();
    await admin.query("UPDATE platform.onboarding_guia SET numero_ligado_at = $2::timestamptz + interval '456 microseconds' WHERE onboarding_id = $1", [l.caso, T0]);
    const outra = await ligar("batch");
    try {
      await Promise.all([volta(), volta({ lote: outra })]);
    } finally {
      await outra.end();
    }
    assert.deepEqual(dela(l), OS_DOIS);
    agora = mais(1);
    await volta();
    assert.deepEqual(dela(l), OS_DOIS, "a segunda volta não a abriu de novo");
  });

  it("um canal que cai leva o guia a desligado, e o que a Meta repõe trá-lo de volta", async () => {
    const [antes, aMeio, acabada, aberta, religa] = [await loja({ estadoDoCanal: "desligado" }), await loja(), await loja(), await loja(), await loja()];
    await volta();
    await aviso(acabada, "history");
    await aviso(aberta, "history");
    await volta();
    assert.deepEqual([await emQue(antes), dela(antes)], ["desligado/null", []]);
    assert.equal(await emQue(acabada), "verificado/sincronizado");
    for (const l of [aberta, religa]) await admin.query("UPDATE platform.onboarding_case SET fase = 'activo' WHERE id = $1", [l.caso]);
    const canais = (estado: string) =>
      admin.query("UPDATE platform.tenant_channels SET estado = $2 WHERE tenant_id = ANY ($1)", [[aMeio, acabada, aberta, religa].map((l) => l.tenant), estado]);
    await canais("desligado");
    await volta();
    assert.equal(await emQue(aMeio), "desligado/a_sincronizar");
    assert.equal(await emQue(acabada), "desligado/sincronizado");
    assert.equal(await emQue(aberta), "verificado/sincronizado", "uma loja aberta reabre pelo painel");
    assert.equal(await emQue(religa), "desligado/a_sincronizar", "a que estava a meio de uma religação volta ao princípio");
    await canais("pendente");
    await volta();
    assert.equal(await emQue(aMeio), "a_sincronizar/a_sincronizar");
    assert.equal(await emQue(acabada), "verificado/sincronizado");
  });

  it("uma loja a encerrar não se segue", async () => {
    const l = await loja({ estadoDoCanal: "desligado" });
    await admin.query("INSERT INTO platform.offboarding_run (tenant_id, fase, estado, prazo_at) VALUES ($1, 'canal', 'concluida', now() + interval '1 day')", [l.tenant]);
    try {
      await volta();
      assert.equal(await emQue(l), "subscrito/null");
    } finally {
      await admin.query("DELETE FROM platform.offboarding_run WHERE tenant_id = $1", [l.tenant]);
    }
  });

  it("não toca num número novo, num registo cancelado nem numa loja encerrada, e um aviso sem canal diz-se", async () => {
    const [nova, cancelada, encerrada] = [await loja({ modo: "cloud_only" }), await loja(), await loja()];
    await admin.query("UPDATE platform.onboarding_case SET fase = 'cancelado' WHERE id = $1", [cancelada.caso]);
    await admin.query("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = $1", [encerrada.tenant]);
    await volta();
    assert.deepEqual(pedidos, []);
    for (const l of [nova, cancelada, encerrada]) assert.equal(await emQue(l), "subscrito/null");
    assert.equal(await aviso(nova, "history"), "sem_efeito");
    assert.equal(await aviso({ ...nova, waba: "W-outra" }, "history"), "sem_canal");
    assert.equal(await aviso({ ...nova, numero: "109" }, "history"), "sem_canal");
  });

  it("as duas esperas medem a ligação mais antiga, e calam-se quando deixa de haver", async () => {
    assert.deepEqual([await medida(SQL_SINCRONIZACAO_POR_PEDIR), await medida(SQL_SINCRONIZACAO_POR_ACABAR)], [0, 0]);
    const l = await loja({ confirmado: false });
    await admin.query("UPDATE platform.onboarding_guia SET numero_ligado_at = now() - interval '2 hours' WHERE onboarding_id = $1", [l.caso]);
    const duasHoras = (n: number): void => assert.ok(n > 7_100 && n < 7_400, String(n));
    assert.equal(await medida(SQL_SINCRONIZACAO_POR_PEDIR), 0, "com o número por confirmar o alerta é o dele");
    duasHoras(await medida(SQL_SINCRONIZACAO_POR_ACABAR));
    await admin.query("UPDATE platform.onboarding_guia SET numero_confirmado = true WHERE onboarding_id = $1", [l.caso]);
    duasHoras(await medida(SQL_SINCRONIZACAO_POR_PEDIR));
    agora = new Date();
    recusar = (passo) => (passo === "history" ? new Response("{}", { status: 400 }) : null);
    await volta();
    duasHoras(await medida(SQL_SINCRONIZACAO_POR_PEDIR));
    recusar = () => null;
    agora = new Date(agora.getTime() + 11 * 60_000);
    await volta();
    assert.equal(await medida(SQL_SINCRONIZACAO_POR_PEDIR), 0);
    duasHoras(await medida(SQL_SINCRONIZACAO_POR_ACABAR));
    await aviso(l, "history");
    await volta();
    assert.equal(await medida(SQL_SINCRONIZACAO_POR_ACABAR), 0);
  });

  it("a resposta de um pedido antigo não se escreve na ligação nova", async () => {
    const l = await loja();
    let responder: (r: Response) => void = () => {};
    recusar = () => new Promise<Response>((r) => { responder = r; });
    const antiga = volta();
    while (dela(l).length === 0) await new Promise((r) => setTimeout(r, 5));
    // Enquanto a Meta não responde, o dono liga outra vez, e outra volta abre a ligação nova.
    await admin.query("UPDATE platform.onboarding_guia SET numero_ligado_at = $2 WHERE onboarding_id = $1", [l.caso, mais(1)]);
    recusar = () => new Response("{}", { status: 500 });
    agora = mais(1);
    const outra = await ligar("batch");
    try {
      await volta({ lote: outra });
    } finally {
      await outra.end();
    }
    responder(Response.json({ request_id: "da-antiga" }));
    await antiga;
    const v = await ver(l);
    assert.deepEqual([v.passos, v.rc], [[], null]);
  });

  describe("o dono repete a ligação que não acabou, com o guia, o serviço do gwy e o provisionamento", () => {
    const pools: pg.Pool[] = [];
    after(async () => {
      for (const p of pools) await p.end();
    });

    /** O registo do dono sobre a base. Só a Graph, o cofre e os avisos são de ensaio. */
    async function registo() {
      const [pApp, pLote] = [poolDe("app", 2), poolDe("batch", 3)];
      pools.push(pApp, pLote);
      const l = await loja({ porLigar: true });
      const falso = new GraphFalso(g);
      const subscrever = (metodo: "POST" | "DELETE", waba: string, campos?: readonly string[]) =>
        void falso.responder({ metodo, caminho: `/v21.0/${waba}/subscribed_apps`, consulta: {}, corpo: campos ? { subscribed_fields: campos.join(",") } : null, cabecalhos: {} });
      const trocados: string[] = [];
      const graph = {
        trocarCode: async (code: string) => (trocados.push(code), `token-de-${code}`),
        subscrever: async (waba: string, campos: readonly string[]) => subscrever("POST", waba, campos),
        lerSubscricoes: async (waba: string) => falso.subscricoes(waba),
        anularSubscricao: async (waba: string) => subscrever("DELETE", waba),
      };
      const cofre = new OpenBaoFakeProvider({ ambiente: "dev", dados: { [REF_DA_KEK]: [Buffer.alloc(32, 11).toString("base64")] } });
      const desfechos: string[] = [];
      const casos = casosNaBase({ pool: pApp as unknown as PoolDaInscricao, cifra: {} as unknown as CifraDoCaso, anelDoPepper: [randomBytes(32), null] });
      const guia = new PassoGuiado({
        casos: { ...casos, telefoneDaLoja: async () => ({ linha: "movel" }) as never },
        repositorio: guiaNaBase({ pool: pApp as unknown as PoolDaInscricao }),
        capacidade: new CapacidadeEmMemoria({}),
        ligador: {
          ligar: async (entrada) => {
            const c = await pLote.connect();
            try {
              await c.query("BEGIN");
              const r = await new Onboarding({ sql: c as never, graph: graph as never, cofre, vertical: "vendedor" }).ligar(entrada);
              await c.query("COMMIT");
              desfechos.push(r.novo ? "criado" : "repetido");
              return { desfecho: r.novo ? "criado" : "repetido", tentativaId: r.tentativa.id };
            } catch (erro) {
              await c.query("ROLLBACK");
              throw erro;
            } finally {
              c.release();
            }
          },
        },
        gates: new GatesEmMemoria(),
        revisao: new RevisaoEmMemoria(),
        pagamento: { verificar: async () => "desconhecido" },
        aviso: new AvisosEmMemoria(),
        anelDoPepper: [randomBytes(32), null],
        chaveDaAssinatura: randomBytes(32),
        origem: "https://onboarding.exemplo.test",
        configId: "config-de-ensaio",
      });
      await guia.abrir(l.caso);
      await guia.preflight(l.caso, { versaoDaApp: "2.24.17", appAbertaRecentemente: true, numeroEmWhatsAppPessoal: false, cartaoInternacional: true, donoPresente: true });
      const popup = async (code: string): Promise<string> => {
        assert.equal((await guia.iniciar(l.caso)).desfecho, "popup");
        const { estado } = await guia.concluir(l.caso, { code, waba_id: l.waba, phone_number_id: l.numero });
        await admin.query("UPDATE platform.onboarding_guia SET numero_confirmado = true WHERE onboarding_id = $1", [l.caso]);
        agora = new Date();
        return estado;
      };
      const canal = async () =>
        (await admin.query<{ id: string; estado: string; token_ref: string }>("SELECT id::text, estado, token_ref FROM platform.tenant_channels WHERE tenant_id = $1", [l.tenant])).rows;
      const fase = async () => (await admin.query<{ fase: string }>("SELECT fase FROM platform.onboarding_case WHERE id = $1", [l.caso])).rows[0]!.fase;
      return { l, guia, popup, canal, fase, desfechos, trocados, avancar: () => varrerProvisionamentos({ lote: pLote as never, limite: 10 }) };
    }

    for (const chegou of [true, false]) {
      it(`depois da falha, ${chegou ? "com" : "sem"} o aviso da Meta de que ele desligou a KAMBÁ`, async () => {
        const r = await registo();
        assert.equal(await r.popup("code-1"), "subscrito");
        // A volta do provisionamento tira o registo de `aguarda_es` muito antes de a sincronização acabar.
        await r.avancar();
        assert.equal(await r.fase(), "aguarda_catalogo");
        const [antes] = await r.canal();
        recusar = () => new Response("{}", { status: 400 });
        await volta();
        agora = new Date(Date.now() + 25 * H);
        await volta();
        assert.equal(await emQue(r.l), "falhado/falhado");
        assert.equal((await r.guia.abrir(r.l.caso)).motivo, "sincronizacao_vencida");
        assert.equal((await lerRegisto(lote as never, r.l.caso))?.fase, "aguarda_es", "a página de registo volta a mandá-lo ligar");
        if (chegou) {
          await admin.query("UPDATE platform.tenant_channels SET estado = 'desligado' WHERE tenant_id = $1", [r.l.tenant]);
          await volta();
        }

        recusar = () => null;
        pedidos = [];
        assert.equal(await r.popup("code-2"), "subscrito");
        const canais = await r.canal();
        assert.deepEqual([canais.length, canais[0]!.id, canais[0]!.estado], [1, antes!.id, "pendente"], "o mesmo canal, por activar");
        assert.notEqual(canais[0]!.token_ref, antes!.token_ref);
        assert.deepEqual([r.desfechos, r.trocados], [["criado", "criado"], ["code-1", "code-2"]]);
        await volta();
        assert.deepEqual(dela(r.l), OS_DOIS);
        assert.equal(await aviso(r.l, "history"), "aplicado");
        await volta();
        assert.equal(await emQue(r.l), "verificado/sincronizado");
        assert.equal((await lerRegisto(lote as never, r.l.caso))?.fase, "aguarda_catalogo");
        // Verificado, a página abre e já não deixa trocar o número.
        await assert.rejects(r.guia.iniciar(r.l.caso), { motivo: "estado_errado" });
      });
    }

    it("KAM-540: com o teste já feito, soltar o número errado deixa ligar o certo, e a loja fica à espera de outro teste", async () => {
      const r = await registo();
      assert.equal(await r.popup("code-1"), "subscrito");
      await r.avancar();
      await admin.query("UPDATE platform.onboarding_guia SET estado = 'falhado', motivo = 'numero_divergente' WHERE onboarding_id = $1", [r.l.caso]);
      await admin.query("UPDATE platform.onboarding_case SET fase = 'aguarda_teste' WHERE id = $1", [r.l.caso]);
      await admin.query(
        `INSERT INTO platform.onboarding_smoke (onboarding_id, tenant_id, iniciada_em, expira_em, resultado, fechada_em)
         VALUES ($1, $2, now(), now() + interval '5 minutes', 'ok', now())`, [r.l.caso, r.l.tenant]);
      await admin.query(
        `INSERT INTO platform.onboarding_gate (onboarding_id, tenant_id, gate, ok, evidencia_ref)
         SELECT $1::uuid, $2::uuid, x, true, 'ensaio' FROM unnest(ARRAY['meta_pagamento', 'catalogo_minimo', 'consentimento', 'dpa', 'e2e']) x`, [r.l.caso, r.l.tenant]);
      const revisao = (await admin.query<{ id: string }>(
        `INSERT INTO platform.review_case (tipo, tenant_id, onboarding_id, motivo_codigo, motivo_interno, motivo_publico, estado, fila_at, sla_alerta_at, sla_due_at)
         VALUES ('es_falhado', $1, $2, 'es_falhado:1', 'ensaio', 'nao_foi_possivel_validar', 'aberto', now(), now() + interval '2 days', now() + interval '3 days') RETURNING id::text`,
        [r.l.tenant, r.l.caso])).rows[0]!.id;
      await assert.rejects(r.guia.iniciar(r.l.caso), { motivo: "preso_em_revisao" }, "preso no número errado, o dono não consegue ligar outro");

      const versao = (await admin.query("SELECT versao FROM platform.v_casos_por_ver WHERE caso_id = $1", [revisao])).rows[0]!.versao;
      await admin.query("BEGIN");
      await admin.query("SET LOCAL ROLE kamba_breakglass");
      await admin.query("SELECT set_config('app.tenant_id', $1, true)", [r.l.tenant]);
      const dito = await admin.query("SELECT platform.revisao_caso_responder($1, 'soltar', 'falei com o dono', 'ana', $2) AS d", [revisao, versao]);
      await admin.query("COMMIT");
      assert.equal(dito.rows[0]!.d, "numero_solto");
      assert.equal((await lerRegisto(lote as never, r.l.caso))?.fase, "aguarda_es", "a página de registo manda-o ligar");

      // O errado continua na tentativa, e mesmo assim não é um canal para religar.
      const errado = r.l.numero;
      assert.deepEqual((await lote.query(SQL_CANAL_A_RELIGAR, [r.l.tenant, errado])).rows, []);

      // O canal errado fica desligado, e o certo nasce por activar.
      (r.l as { numero: string }).numero = `11${errado.slice(2)}`;
      assert.equal(await r.popup("code-2"), "subscrito");
      const canais = await admin.query("SELECT phone_number_id AS n, estado FROM platform.tenant_channels WHERE tenant_id = $1 ORDER BY estado", [r.l.tenant]);
      assert.deepEqual(canais.rows, [{ n: errado, estado: "desligado" }, { n: r.l.numero, estado: "pendente" }]);
      // Com o número certo verificado, a volta da activação não a lista: falta o teste dele.
      await admin.query("UPDATE platform.onboarding_guia SET estado = 'verificado' WHERE onboarding_id = $1", [r.l.caso]);
      await admin.query(
        "INSERT INTO platform.onboarding_gate (onboarding_id, tenant_id, gate, ok, evidencia_ref) VALUES ($1, $2, 'meta_es', true, 'ensaio')", [r.l.caso, r.l.tenant]);
      const emFalta = async () => (await admin.query("SELECT platform.onboarding_gates_em_falta($1) AS f", [r.l.caso])).rows[0]!.f;
      const listada = async () => (await lote.query<{ onboarding_id: string }>(SQL_CASOS_DA_ACTIVACAO)).rows.some((x) => x.onboarding_id === r.l.caso);
      assert.deepEqual([await emFalta(), await listada()], [[], false], "o gate do teste antigo está verde, e mesmo assim não abre");

      // O dono repete o teste, que um `ok` recusava com `teste_feito`, e a loja volta a poder abrir.
      const testar = () =>
        comTenant(app, r.l.tenant, () =>
          new SmokeOwnerAssisted({ maquina: new MaquinaSql(app as never), registo: new RegistoDoTesteSql(app as never) } as never).start(r.l.caso));
      await testar();
      assert.equal(await listada(), true);

      // Trocar de número sem ninguém o soltar dá o mesmo: as falhas do anterior também não contam para este.
      await admin.query("UPDATE platform.onboarding_smoke SET resultado = 'falhou', causa = 'sem_resposta', fechada_em = now() WHERE onboarding_id = $1 AND resultado = 'pendente'", [r.l.caso]);
      const falhas = () => new RegistoDoTesteSql(lote as never).falhasSeguidas(r.l.caso, new Date());
      const trocar = async (code: string, prefixo: string) => {
        await admin.query("UPDATE platform.onboarding_guia SET estado = 'desligado' WHERE onboarding_id = $1", [r.l.caso]);
        await admin.query("UPDATE platform.tenant_channels SET estado = 'desligado' WHERE tenant_id = $1", [r.l.tenant]);
        (r.l as { numero: string }).numero = `${prefixo}${errado.slice(2)}`;
        assert.equal(await r.popup(code), "subscrito");
      };
      assert.equal(await falhas(), 1);
      await trocar("code-3", "12");
      assert.equal(await falhas(), 0);
      await testar();
      await admin.query("UPDATE platform.onboarding_smoke SET resultado = 'ok', fechada_em = now() WHERE onboarding_id = $1 AND resultado = 'pendente'", [r.l.caso]);
      await assert.rejects(testar(), { motivo: "teste_feito" });
      assert.equal(await listada(), true);
      await trocar("code-4", "13");
      assert.equal(await listada(), false);
    });

    it("a resposta do gwy que se perdeu: repetir encontra o canal de pé e segue", async () => {
      const r = await registo();
      await r.popup("code-1");
      await r.avancar();
      await admin.query("UPDATE platform.onboarding_guia SET estado = 'falhado', motivo = 'ligacao_recusada' WHERE onboarding_id = $1", [r.l.caso]);
      assert.equal(await r.popup("code-2"), "subscrito");
      assert.deepEqual(r.desfechos, ["criado", "repetido"]);
      await volta();
      assert.deepEqual(dela(r.l), OS_DOIS);
    });
  });

  it("a aplicação não escreve os pedidos: só o lote", async () => {
    const l = await loja();
    await volta();
    for (const coluna of ["historico_pedido_em = now()", "pedido_tentado_em = now()", "contactos_request_id = 'x'"]) {
      await assert.rejects(
        comTenant(app, l.tenant, () => app.query(`UPDATE platform.channel_coexistence SET ${coluna}`)),
        (e: { code?: string }) => e.code === "42501",
      );
    }
  });
});
