/**
 * O registo de um número novo na Meta contra a base, da ligação ao `registado_em` (KAM-548).
 *
 * Corre o código do `gwy-canais`: o `Onboarding` numa transacção e a volta do registo a seguir, as duas como
 * `kamba_batch`, com o cliente da Graph verdadeiro. A Meta é o simulador, que guarda o PIN de cada número e recusa outro.
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { after, afterEach, before, beforeEach, describe, it } from "node:test";

import { GraphFalso, Gerador } from "@kamba/meta-sim";
import type pg from "pg";

import { AvisosEmMemoria, CapacidadeEmMemoria, GatesEmMemoria, GuiaRecusadoError, PassoGuiado, RevisaoEmMemoria, guiaNaBase } from "../src/guia/index.ts";
import type { PoolDaInscricao } from "../src/inscricao/index.ts";
import { Logger } from "../src/logger/index.ts";
import {
  ESPERAS_DO_REGISTO_MIN,
  GraphHttp,
  Onboarding,
  REF_DA_KEK,
  SQL_NUMERO_POR_REGISTAR,
  apagarPinsDeEncerradas,
  registarNumeros,
  type Buscar,
  type ClienteSql,
  type OpcoesDoRegisto,
  type VoltaDoRegisto,
} from "../src/onboarding/index.ts";
import { SQL_RECLAMAR_POR_REGISTAR } from "../src/onboarding/registo.ts";
import { OpenBaoFakeProvider } from "../src/secrets/index.ts";
import { apagarTenant, ligar, poolDe } from "./apoio.ts";

const T0 = new Date("2026-12-27T12:00:00.000Z");

interface Loja {
  readonly caso: string;
  readonly tenant: string;
  readonly numero: string;
  readonly waba: string;
}

describe("o registo de um número novo contra a base (KAM-548)", () => {
  let admin: pg.Client;
  let app: pg.Pool;
  let lote: pg.Client;
  let agora = T0;
  let meta: GraphFalso;
  let cofre: OpenBaoFakeProvider;
  let caida = false;
  let pedidos: { readonly caminho: string; readonly corpo: unknown; readonly autorizacao: string }[] = [];
  let registo = "";
  const criadas: Loja[] = [];
  const log = new Logger("gwy", { destino: { write: (t: string) => ((registo += t), true) } });

  const buscar: Buscar = async (url, o) => {
    const u = new URL(url);
    if (u.pathname.endsWith("/register")) {
      pedidos.push({ caminho: u.pathname, corpo: JSON.parse(o.body ?? "null"), autorizacao: o.headers["authorization"] ?? "" });
      if (caida) throw new TypeError("fetch failed");
    }
    const r = meta.responder({
      metodo: o.method, caminho: u.pathname, consulta: Object.fromEntries(u.searchParams), corpo: JSON.parse(o.body ?? "null"), cabecalhos: {},
    } as never);
    return { status: r.estado, json: async () => r.corpo };
  };
  const graph = (): GraphHttp => new GraphHttp({ base: "https://graph.facebook.com", versao: "v21.0", appId: "1", appSecret: "x", buscar });

  const volta = (extra: Partial<OpcoesDoRegisto> = {}): Promise<VoltaDoRegisto> =>
    registarNumeros({ sql: lote as never, graph: graph(), cofre, log, agora: () => agora, ...extra });

  /** Liga como a rota: numa transacção, e com `morrer` o processo acaba antes do `COMMIT`. */
  async function ligarNumero(l: Loja, modo: "cloud_only" | "coexistencia", o: { readonly morrer?: boolean; readonly waba?: string } = {}): Promise<void> {
    const featureType = modo === "coexistencia" ? "whatsapp_business_app_onboarding" : "whatsapp_business_onboarding";
    await lote.query("BEGIN");
    try {
      await new Onboarding({ sql: lote as never, graph: graph(), cofre, vertical: "vendedor", log }).ligar({
        tenant_id: l.tenant, code: `code-${randomUUID()}`, waba_id: o.waba ?? l.waba, phone_number_id: l.numero,
        session_info: { sessionInfoVersion: "3", extras: { featureType } },
      });
      await lote.query(o.morrer === true ? "ROLLBACK" : "COMMIT");
    } catch (erro) {
      await lote.query("ROLLBACK");
      throw erro;
    }
  }

  async function loja(modo: "cloud_only" | "coexistencia" = "cloud_only", o: { readonly confirmado?: boolean; readonly morrer?: boolean } = {}): Promise<Loja> {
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
      `INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, phone_number_id, waba_id, iniciado_at, numero_ligado_at, numero_confirmado)
       VALUES ($1, $2, 'subscrito', $3, $4, now(), now() - interval '2 hours', $5)`,
      [caso, tenant, l.numero, l.waba, o.confirmado ?? true],
    );
    await ligarNumero(l, modo, { morrer: o.morrer ?? false });
    return l;
  }

  interface Linha {
    readonly pin_ref: string | null;
    readonly registado_em: Date | null;
    readonly registo_tentativas: number;
    readonly registo_proxima_em: Date | null;
    readonly registo_motivo: string | null;
    readonly registo_pedidos: readonly Date[];
  }
  const ver = async (l: Loja, waba = l.waba): Promise<Linha> =>
    (await admin.query<Linha>(
      `SELECT pin_ref, registado_em, registo_tentativas, registo_proxima_em, registo_motivo, registo_pedidos
         FROM platform.channel_onboarding WHERE tenant_id = $1 AND waba_id = $2`, [l.tenant, waba])).rows[0]!;
  const doNumero = (l: Loja) => pedidos.filter((p) => p.caminho === `/v21.0/${l.numero}/register`);
  const espera = async (): Promise<number> => (await lote.query<{ valor: number }>(SQL_NUMERO_POR_REGISTAR)).rows[0]!.valor;
  const minutos = (n: number): Date => new Date(agora.getTime() + n * 60_000);
  const cair = (l: Loja) => admin.query("UPDATE platform.tenant_channels SET estado = 'desligado' WHERE tenant_id = $1", [l.tenant]);
  const pinDe = async (l: Loja): Promise<string> => cofre.get((await ver(l)).pin_ref!); // kamba:secrets-inventory dinamico o ensaio le o pin_ref que o onboarding guardou; alcanca meta_pin_2fa

  before(async () => {
    app = poolDe("app", 2);
    [admin, lote] = await Promise.all([ligar("admin"), ligar("batch")]);
  });
  after(async () => {
    await Promise.all([admin.end(), app.end(), lote.end()]);
  });
  beforeEach(() => {
    agora = T0;
    caida = false;
    pedidos = [];
    registo = "";
    meta = new GraphFalso(new Gerador("kam-548"));
    cofre = new OpenBaoFakeProvider({ ambiente: "dev", dados: { [REF_DA_KEK]: [Buffer.alloc(32, 11).toString("base64")] } });
  });
  afterEach(async () => {
    for (const l of criadas.splice(0)) {
      await admin.query("DELETE FROM platform.onboarding_guia WHERE onboarding_id = $1", [l.caso]);
      await admin.query("DELETE FROM platform.offboarding_run WHERE tenant_id = $1", [l.tenant]);
      await admin.query("DELETE FROM platform.channel_onboarding WHERE tenant_id = $1", [l.tenant]);
      await admin.query("DELETE FROM platform.tenant_channels WHERE tenant_id = $1", [l.tenant]);
      await admin.query("DELETE FROM platform.onboarding_case WHERE id = $1", [l.caso]);
      await apagarTenant(admin, l.tenant);
    }
  });

  it("1. um número novo regista-se uma vez, com o PIN do cofre e o token da loja; em coexistência não", async () => {
    const [novo, antigo] = [await loja(), await loja("coexistencia")];
    assert.ok((await espera()) >= 7200);
    assert.deepEqual(await volta(), { registados: 1, motivos: [] });
    const [pedido, ...mais] = doNumero(novo);
    assert.deepEqual([pedido?.corpo, mais.length], [{ messaging_product: "whatsapp", pin: await pinDe(novo) }, 0]);
    assert.match(pedido!.autorizacao, /^Bearer ensaio-token-/);
    const linha = await ver(novo);
    assert.deepEqual([linha.registado_em, linha.registo_tentativas, linha.registo_proxima_em, linha.registo_motivo], [T0, 1, null, null]);
    assert.equal(await espera(), 0);

    agora = minutos(10_000);
    assert.deepEqual(await volta(), { registados: 0, motivos: [] });
    assert.equal(doNumero(novo).length, 1);
    assert.deepEqual([doNumero(antigo).length, (await ver(antigo)).pin_ref], [0, null]);

    // O mesmo número, agora ligado com a app do telemóvel: guarda o PIN que já tinha, e não se regista.
    await cair(novo);
    await ligarNumero(novo, "coexistencia");
    assert.deepEqual([await volta(), (await ver(novo)).registado_em], [{ registados: 0, motivos: [] }, null]);
  });

  it("2. o número por confirmar, o canal caído e a loja a encerrar não se registam", async () => {
    const [porConfirmar, caido, aEncerrar] = [await loja("cloud_only", { confirmado: false }), await loja(), await loja()];
    await cair(caido);
    await admin.query("INSERT INTO platform.offboarding_run (tenant_id, fase, estado, prazo_at) VALUES ($1, 'verificacao', 'em_curso', now())", [aEncerrar.tenant]);
    assert.deepEqual([await volta(), await espera()], [{ registados: 0, motivos: [] }, 0]);
    // Um encerramento cancelado deixa a loja seguir; uma encerrada não volta.
    await admin.query("UPDATE platform.offboarding_run SET estado = 'cancelada' WHERE tenant_id = $1", [aEncerrar.tenant]);
    await admin.query("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = $1", [aEncerrar.tenant]);
    assert.equal((await volta()).registados, 0);
    await admin.query("UPDATE platform.tenants SET estado = 'onboarding' WHERE id = $1", [aEncerrar.tenant]);
    assert.equal((await volta()).registados, 1);
    await admin.query("UPDATE platform.onboarding_guia SET numero_confirmado = true WHERE onboarding_id = $1", [porConfirmar.caso]);
    assert.equal((await volta()).registados, 1);
    assert.equal(pedidos.length, 2);
  });

  it("3. morto antes de guardar a referência: o PIN perdido nunca foi à Meta", async () => {
    const l = await loja("cloud_only", { morrer: true });
    assert.deepEqual([await volta(), pedidos.length], [{ registados: 0, motivos: [] }, 0]);
    await ligarNumero(l, "cloud_only");
    assert.equal((await volta()).registados, 1);
    assert.equal(meta.pinDoNumero(l.numero), await pinDe(l));
  });

  it("4. morto entre reclamar e pedir, ou depois de a Meta aceitar: repete com o mesmo PIN", async () => {
    const l = await loja();
    let deixar = 1;
    const aMorrer: ClienteSql = {
      query: (async (texto: string, valores?: unknown[]) => {
        if (deixar-- <= 0) throw new Error("o processo morreu");
        return lote.query(texto, valores);
      }) as never,
    };
    // Morto logo a seguir a reclamar: a tentativa conta, e nada foi à Meta.
    await assert.rejects(volta({ sql: aMorrer }), /morreu/);
    assert.deepEqual([(await ver(l)).registo_tentativas, pedidos.length], [1, 0]);
    // Morto depois de a Meta aceitar: a instrução que falha é a que escrevia o `registado_em`.
    agora = minutos(5);
    deixar = 2;
    await assert.rejects(volta({ sql: aMorrer }), /morreu/);
    assert.equal(pedidos.length, 1);
    assert.equal((await ver(l)).registado_em, null);
    assert.equal(meta.pinDoNumero(l.numero), await pinDe(l));
    agora = minutos(30);
    assert.deepEqual(await volta(), { registados: 1, motivos: [] });
    assert.deepEqual(pedidos[0]?.corpo, pedidos[1]?.corpo);
  });

  it("5. o número já tem outro PIN: a causa é própria, o dono vê-a, e depois de a desligar regista-se sozinho", async () => {
    const l = await loja();
    meta.porPin(l.numero, "000000");
    const guia = guiaNaBase({ pool: app as unknown as PoolDaInscricao });
    assert.equal((await guia.ler(l.caso))?.registoMotivo, null);
    assert.deepEqual(await volta(), { registados: 0, motivos: ["pin_recusado"] });
    assert.equal((await guia.ler(l.caso))?.registoMotivo, "pin_recusado");
    assert.deepEqual(await volta(), { registados: 0, motivos: [] }, "não insiste antes da hora");
    // Numa loja já aberta a página continua a abrir, e só para ler.
    const passo = new PassoGuiado({
      casos: { porId: async () => ({ fase: "activo", nomeNegocio: "x" }) } as never, repositorio: guia, ligador: {} as never,
      gates: new GatesEmMemoria(), capacidade: new CapacidadeEmMemoria(), revisao: new RevisaoEmMemoria(), avisos: new AvisosEmMemoria(),
    } as never);
    await admin.query("UPDATE platform.onboarding_guia SET estado = 'verificado' WHERE onboarding_id = $1", [l.caso]);
    assert.equal((await passo.abrir(l.caso)).registoMotivo, "pin_recusado");
    await assert.rejects(passo.iniciar(l.caso), /preflight/);
    const canal = await admin.query("SELECT estado FROM platform.tenant_channels WHERE tenant_id = $1", [l.tenant]);
    assert.equal(canal.rows[0].estado, "pendente", "a ligação não se perde");
    // A Meta em baixo a seguir não apaga o que o dono tem de fazer.
    agora = minutos(ESPERAS_DO_REGISTO_MIN[0]!);
    caida = true;
    assert.deepEqual((await volta()).motivos, ["meta_sem_resposta"]);
    assert.equal((await ver(l)).registo_motivo, "pin_recusado");
    caida = false;
    meta.porPin(l.numero, null);
    agora = minutos(ESPERAS_DO_REGISTO_MIN[1]!);
    assert.equal((await volta()).registados, 1);
    assert.equal((await guia.ler(l.caso))?.registoMotivo, null);
    await assert.rejects(passo.abrir(l.caso), GuiaRecusadoError);
  });

  it("6. a Meta em baixo repete-se cada vez mais tarde, e nunca passa de dez pedidos em 72 horas", async () => {
    const l = await loja();
    caida = true;
    const horas: number[] = [];
    while (horas.length < 9) {
      horas.push((agora.getTime() - T0.getTime()) / 60_000);
      assert.deepEqual(await volta(), { registados: 0, motivos: ["meta_sem_resposta"] });
      agora = (await ver(l)).registo_proxima_em!;
    }
    assert.deepEqual(horas.slice(0, 7), [0, 5, 35, 155, 515, 1235, 2675]);
    for (const de of horas) assert.ok(horas.filter((h) => h >= de && h < de + 72 * 60).length <= 8);
    caida = false;
    assert.equal((await volta()).registados, 1);
  });

  it("7. bloqueado pela Meta espera as 72 horas, e outro código dela fica escrito", async () => {
    const l = await loja();
    meta = new GraphFalso(new Gerador("kam-548"), { registo: { codigo: 133016, vezes: 1 } });
    assert.deepEqual((await volta()).motivos, ["limite_da_meta"]);
    // Ligar outra vez, na mesma conta ou noutra, não desbloqueia o número.
    const outra = `W${randomUUID().slice(0, 18)}`;
    for (const waba of [l.waba, outra]) {
      await cair(l);
      await ligarNumero(l, "cloud_only", { waba });
      await admin.query("UPDATE platform.onboarding_guia SET waba_id = $2 WHERE onboarding_id = $1", [l.caso, waba]);
      agora = minutos(24 * 60);
      assert.deepEqual(await volta(), { registados: 0, motivos: [] });
    }
    agora = minutos(24 * 60);
    meta = new GraphFalso(new Gerador("kam-548"), { registo: { codigo: 133006, vezes: 1 } });
    assert.deepEqual((await volta()).motivos, ["meta_133006"]);
    assert.equal((await ver(l, outra)).registo_motivo, "meta_133006");
    assert.equal(pedidos.length, 2);
  });

  it("7b. com muitas ligações seguidas, nunca mais de oito pedidos em 72 horas, e cada uma recomeça a espera", async () => {
    const l = await loja();
    caida = true;
    const horas: number[] = [];
    for (let i = 0; i < 400; i += 1) {
      const antes = pedidos.length;
      await volta();
      if (pedidos.length > antes) horas.push(agora.getTime());
      if (i % 10 === 9) {
        await cair(l);
        await ligarNumero(l, "cloud_only");
        assert.equal((await ver(l)).registo_tentativas, 0);
      }
      agora = minutos(30);
    }
    for (const de of horas) assert.ok(horas.filter((h) => h >= de && h < de + 72 * 3_600_000).length <= 8);
    assert.ok(horas.length > 16, String(horas.length));
  });

  it("7c. os códigos da Meta dão motivos que a base aceita, e um 200 sem sucesso não conta", async () => {
    const codigos: readonly (readonly [number, string])[] = [[133008, "pin_recusado"], [-1, "meta_http_400"], [131000, "meta_131000"]];
    for (const [codigo, motivo] of codigos) {
      const l = await loja();
      meta = new GraphFalso(new Gerador("kam-548"), { registo: { codigo } });
      assert.deepEqual((await volta()).motivos, [motivo]);
      assert.equal((await ver(l)).registo_motivo, motivo);
    }
    const l = await loja();
    await assert.rejects(new GraphHttp({ base: "https://x", versao: "v21.0", appId: "1", appSecret: "x", buscar: async () => ({ status: 200, json: async () => ({}) }) })
      .registarNumero(l.numero, "123456", "t"));
  });

  it("7d. duas voltas ao mesmo tempo pedem uma vez, e uma resposta velha não regista a ligação nova", async () => {
    const l = await loja();
    const outroLote = await ligar("batch");
    try {
      // A outra réplica reclamou e ainda não confirmou: esta passa à frente, sem esperar por ela.
      await outroLote.query("BEGIN");
      assert.equal((await outroLote.query(SQL_RECLAMAR_POR_REGISTAR, [agora, 10, ESPERAS_DO_REGISTO_MIN])).rows.length, 1);
      const aoMesmoTempo = volta();
      await new Promise((resolver) => setTimeout(resolver, 300));
      await outroLote.query("COMMIT");
      assert.deepEqual(await aoMesmoTempo, { registados: 0, motivos: [] });
      assert.equal(pedidos.length, 0);
      // A meio do pedido, o canal cai e o dono liga outra vez: o PIN é o mesmo.
      await cair(l);
      await ligarNumero(l, "cloud_only");
      agora = minutos(ESPERAS_DO_REGISTO_MIN[0]!);
      const g = graph();
      const aMeio = {
        registarNumero: async (numero: string, pin: string, token: string) => {
          await g.registarNumero(numero, pin, token);
          await cair(l);
          await ligarNumero(l, "cloud_only");
        },
      };
      await volta({ sql: outroLote as never, graph: aMeio });
      assert.equal((await ver(l)).registado_em, null);
      assert.equal((await volta()).registados, 1);
    } finally {
      await outroLote.end();
    }
  });

  it("7e. duas lojas na mesma conta da Meta registam-se cada uma com o seu token", async () => {
    const [a, b] = [await loja(), await loja()];
    await admin.query("UPDATE platform.tenant_channels SET waba_id = $2 WHERE tenant_id = $1", [b.tenant, a.waba]);
    await admin.query("UPDATE platform.channel_onboarding SET waba_id = $2 WHERE tenant_id = $1", [b.tenant, a.waba]);
    await admin.query("UPDATE platform.onboarding_guia SET waba_id = $2 WHERE tenant_id = $1", [b.tenant, a.waba]);
    assert.equal((await volta()).registados, 2);
  });

  it("8. sem o PIN ou sem o token no cofre não se fala com a Meta, e a tentativa não conta", async () => {
    const l = await loja();
    const vazio = new OpenBaoFakeProvider({ ambiente: "dev", dados: {} });
    assert.deepEqual(await volta({ cofre: vazio }), { registados: 0, motivos: ["pin_perdido"] });
    const linha = await ver(l);
    assert.deepEqual([linha.registo_tentativas, linha.registo_pedidos, linha.registo_proxima_em, pedidos.length], [0, [], minutos(5), 0]);
    agora = minutos(5);
    const canal = await admin.query("SELECT token_ref FROM platform.tenant_channels WHERE tenant_id = $1", [l.tenant]);
    const semToken = { get: async (r: string) => (r === canal.rows[0].token_ref ? vazio.get(r) : cofre.get(r)), getRing: cofre.getRing.bind(cofre), versions: cofre.versions.bind(cofre), revogar: cofre.revogar.bind(cofre) }; // kamba:secrets-inventory dinamico um duplo de ensaio a delegar no OpenBaoFakeProvider; alcanca o que o ensaio semeia
    assert.deepEqual((await volta({ cofre: semToken })).motivos, ["token_sem_segredo"]);
    agora = minutos(5);
    assert.equal((await volta()).registados, 1);
    // Um PIN que o cofre perdeu não prende a loja: a ligação seguinte cunha outro.
    const perdido = (await ver(l)).pin_ref!;
    await cofre.revogar(perdido);
    await cair(l);
    await ligarNumero(l, "cloud_only");
    assert.notEqual((await ver(l)).pin_ref, perdido);
  });

  it("9. ligar outra vez regista com o mesmo PIN, também noutra conta da Meta, e uma falha a meio não o apaga", async () => {
    const l = await loja();
    await volta();
    const antes = await ver(l);
    await cair(l);
    const outra = `W${randomUUID().slice(0, 18)}`;
    // Uma religação que falha a seguir ao token.
    const boa = meta;
    meta = Object.assign(new GraphFalso(new Gerador("x")), { subscricoes: () => [] });
    const responder = meta.responder.bind(meta);
    meta.responder = (p) => (p.caminho.endsWith("/subscribed_apps") ? { estado: 500, corpo: {} } : responder(p));
    await assert.rejects(ligarNumero(l, "cloud_only", { waba: outra }));
    meta = boa;
    assert.match(await cofre.get(antes.pin_ref!), /^\d{6}$/); // kamba:secrets-inventory dinamico o ensaio le o pin_ref que o onboarding guardou; alcanca meta_pin_2fa

    await ligarNumero(l, "cloud_only");
    const depois = await ver(l);
    assert.deepEqual([depois.pin_ref, depois.registado_em], [antes.pin_ref, null]);
    assert.equal((await volta()).registados, 1);

    await cair(l);
    await ligarNumero(l, "cloud_only", { waba: outra });
    await admin.query("UPDATE platform.onboarding_guia SET waba_id = $2 WHERE onboarding_id = $1", [l.caso, outra]);
    assert.equal((await ver(l, outra)).pin_ref, antes.pin_ref);
    assert.equal((await volta()).registados, 1);
    assert.equal(new Set(doNumero(l).map((p) => JSON.stringify(p.corpo))).size, 1);
  });

  it("9b. encerrada a loja, o PIN apaga-se do cofre, e uma morte a meio repete-se; a que ainda pode cancelar guarda-o", async () => {
    const [encerrada, viva] = [await loja(), await loja()];
    const ref = (await ver(encerrada)).pin_ref!;
    await admin.query("INSERT INTO platform.offboarding_run (tenant_id, fase, estado, prazo_at) VALUES ($1, 'verificacao', 'em_curso', now())", [viva.tenant]);
    assert.equal(await apagarPinsDeEncerradas({ sql: lote as never, cofre }), 0);
    await admin.query("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = $1", [encerrada.tenant]);
    const semCofre = { ...cofre, revogar: () => Promise.reject(new Error("o cofre nao respondeu")) } as never;
    await assert.rejects(apagarPinsDeEncerradas({ sql: lote as never, cofre: semCofre }));
    assert.equal((await ver(encerrada)).pin_ref, ref);
    await cofre.revogar(ref);
    assert.equal(await apagarPinsDeEncerradas({ sql: lote as never, cofre }), 1);
    assert.equal((await ver(encerrada)).pin_ref, null);
    assert.match(await pinDe(viva), /^\d{6}$/);
  });

  it("10. o PIN não sai no registo, nos erros nem na base", async () => {
    const lojas = [await loja(), await loja(), await loja()];
    const pins = await Promise.all(lojas.map(pinDe));
    meta.porPin(lojas[0]!.numero, "000000");
    await volta();
    caida = true;
    await ver(lojas[1]!);
    await admin.query("UPDATE platform.channel_onboarding SET registado_em = NULL WHERE tenant_id = $1", [lojas[1]!.tenant]);
    await volta();
    let erro = "";
    await graph().registarNumero(lojas[2]!.numero, pins[2]!, "token").catch((e: Error) => (erro = `${e.name} ${e.message} ${e.stack} ${JSON.stringify(e)}`));
    assert.notEqual(erro, "");
    const { rows } = await admin.query(
      `SELECT row_to_json(o)::text AS o, row_to_json(k)::text AS k, row_to_json(g)::text AS g
         FROM platform.channel_onboarding o JOIN platform.tenant_channels k ON k.id = o.channel_id
         JOIN platform.onboarding_guia g ON g.tenant_id = o.tenant_id WHERE o.tenant_id = ANY ($1)`, [lojas.map((l) => l.tenant)]);
    assert.equal(rows.length, 3);
    assert.match(registo, /numero_por_registar/);
    const tudo = registo + erro + JSON.stringify(rows);
    // Sozinho: seis algarismos dentro de um identificador maior não são o PIN.
    for (const pin of pins) assert.doesNotMatch(tudo, new RegExp(`(?<![0-9a-f])${pin}(?![0-9a-f])`));
  });
});
