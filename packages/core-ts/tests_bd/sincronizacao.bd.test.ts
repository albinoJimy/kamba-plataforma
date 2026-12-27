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

import { Gerador, corpo, interlocutorDe, type OpcoesDeCampo } from "@kamba/meta-sim";
import type pg from "pg";

import { avisoDeSincronizacao, tratarSincronizacao, type DesfechoDaSincronizacao } from "../src/coexistencia/index.ts";
import { explodir } from "../src/entrada/explosao.ts";
import {
  SQL_CONFIRMAR_NUMERO,
  SQL_SINCRONIZACAO_POR_ACABAR,
  SQL_SINCRONIZACAO_POR_PEDIR,
  sincronizarLojas,
  type VoltaDaSincronizacao,
} from "../src/guia/index.ts";
import { comTenant } from "../src/tenant_guard/index.ts";
import { apagarTenant, ligar } from "./apoio.ts";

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
  async function loja(o: { readonly confirmado?: boolean; readonly modo?: string; readonly estadoDoCanal?: string } = {}): Promise<Loja> {
    const c = await admin.query<{ id: string; tenant_id: string }>(
      `INSERT INTO platform.onboarding_case (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
       VALUES ('aguarda_es', 'convite', 'Loja de ensaio', 'mercearia', $1, $2, $1, $3) RETURNING id::text, tenant_id::text`,
      [randomBytes(40), randomBytes(32), randomBytes(32)],
    );
    const { id: caso, tenant_id: tenant } = c.rows[0]!;
    const l = { caso, tenant, numero: `10${String(Math.floor(Math.random() * 1e12)).padStart(12, "0")}`, waba: `W${randomUUID().slice(0, 18)}` };
    criadas.push(l);
    await admin.query("INSERT INTO platform.tenants (id, tipo, nome, estado) VALUES ($1, 'pme', 'Loja de ensaio', 'onboarding')", [tenant]);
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
      await admin.query("DELETE FROM platform.tenant_channels WHERE tenant_id = $1", [l.tenant]);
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
    recusar = (passo) => (passo === "smb_app_state_sync" ? new Response("{}", { status: 500 }) : null);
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
    assert.deepEqual(dela(l), ["smb_app_state_sync"], "o histórico já chegou: não se pede");
  });

  it("uma recusa da Meta não escreve nada, não pára as outras, e repete-se dez minutos depois", async () => {
    const [ma, boa, morta] = [await loja(), await loja(), await loja()];
    recusar = (_p, numero) =>
      numero === ma.numero
        ? Response.json({ error: { code: 131000, message: `o numero ${numero}` } }, { status: 400 })
        : numero === morta.numero ? Promise.reject(new TypeError("fetch failed")) : null;
    const v = await volta();
    assert.deepEqual([v.pedidos, [...v.falhas].sort()], [2, ["131000", "TypeError"]]);
    assert.deepEqual([dela(ma), dela(boa)], [["smb_app_state_sync"], OS_DOIS], "recusados os contactos, o histórico não se pede");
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

  it("um canal que caiu não acaba nem se pede, e falha no prazo", async () => {
    const [antes, depois, acabada] = [await loja({ estadoDoCanal: "desligado" }), await loja(), await loja()];
    await volta();
    await aviso(acabada, "history");
    await admin.query("UPDATE platform.tenant_channels SET estado = 'desligado' WHERE tenant_id = $1", [acabada.tenant]);
    assert.equal((await volta()).verificados, 0);
    assert.equal(await emQue(acabada), "a_sincronizar/sincronizado", "a Meta ainda o pode repor");
    assert.deepEqual(dela(antes), []);
    await admin.query("UPDATE platform.tenant_channels SET estado = 'desligado' WHERE tenant_id = $1", [depois.tenant]);
    await admin.query("UPDATE platform.channel_coexistence SET desligado_em = $2, motivo_desligamento = 'account_disconnected' WHERE tenant_id = $1", [depois.tenant, T0]);
    assert.equal(await aviso(depois, "history"), "sem_efeito");
    agora = mais(24);
    await volta();
    for (const l of [antes, depois]) assert.equal(await emQue(l), "falhado/falhado");
    assert.equal(await emQue(acabada), "falhado/sincronizado");
    assert.equal((await ver(acabada)).sincronizado, false);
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
