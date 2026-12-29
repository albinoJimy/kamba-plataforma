/**
 * A troca de telefone do dono pelo painel (KAM-211, critério «Troca de
 * telefone»), com a prova de posse do KAM-223 (decisão 3 do fundador, opção C),
 * pela superfície HTTP.
 *
 * O `Otp` é o **real** do KAM-086 (com o repositório em memória e o SMS falso do
 * KAM-116) e a `TrocaDeTelefone` é a **real** do KAM-118; o repositório da troca
 * é o `TrocasEmMemoria`, com as mesmas transições condicionais da base. Falsas
 * são só as portas de base — o contacto do número, a `definir_dono` e os avisos
 * —, que registam o que lhes pedem. O estado e o papel na base medem-se contra o
 * PostgreSQL em `packages/core-ts/tests_bd/dono.bd.test.ts`.
 *
 * Os números são fictícios, com 999, e escritos com espaços.
 */

import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";
import vm from "node:vm";

import {
  ESPERA_DA_TROCA_MS,
  TrocaDeTelefone,
  TrocasEmMemoria,
  otpDaTrocaPorChave,
  type DestinoDoAviso,
  type MomentoDoAviso,
} from "@kamba/core-ts/dono";
import {
  ContadoresEmMemoria,
  Otp,
  OtpEmMemoria,
  OtpPorSmsLocal,
  Telefone,
} from "@kamba/core-ts/inscricao";
import { FakeSmsProvider } from "@kamba/core-ts/sms";

import type { LeitorDoDia } from "../src/painel/dia.ts";
import { moldura } from "../src/painel/pagina.ts";
import { GUIAO_DO_TELEFONE, paginaDoTelefone } from "../src/painel/telefone.ts";
import { CanalEmMemoria, SEM_CANAL } from "../src/painel/canal.ts";
import { ComercioEmMemoria } from "../src/painel/comercio.ts";
import { MetricasDoPainel } from "../src/painel/metricas.ts";
import { FASE_DA_TROCA, LIMITE_POR_REDE, pedidoDaTroca, rotasDoPainel } from "../src/painel/rotas.ts";
import { RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const TENANT_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const CASO_A = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const CASO_B = "0b0b0b0b-0b0b-4b0b-8b0b-0b0b0b0b0b0b";
const CHAVE = new Uint8Array(32).fill(7);
const PEPPER = Buffer.alloc(32, 0x5a);
const PEPPER_DO_DESTINO = Buffer.alloc(32, 0x71);
const INICIO = new Date("2026-11-18T09:00:00.000Z");

/** Números fictícios, com 999. O antigo é o do dono de cada tenant. */
const NUMERO_NOVO = "+244 999 000 411";
const NUMERO_ANTIGO = "+244 999 000 400";
const NUMERO_DE_B = "+244 999 000 422";
const NUMERO_ALHEIO = "+244 999 000 433";
/** Os números das lojas, que são os telefones dos casos (KAM-093). */
const LOJA_A = "+244 999 000 401";
const LOJA_B = "+244 999 000 402";

interface Montagem {
  app: ReturnType<typeof rotasDoPainel>;
  contadores: ContadoresEmMemoria;
  troca: TrocaDeTelefone;
  casos: Map<string, { tenantId: string; fase: string; telefoneHmac?: string }>;
  canal: CanalEmMemoria;
  /** O canal do dono que a porta recebeu, troca a troca (KAM-216). */
  canais: boolean[];
  /** Os tenants que o `GET /painel/canal` pediu ao COM. */
  lidos: string[];
  /** Se o guia confirmou o número da loja, por caso (KAM-216). Omissão: sim. */
  naoConfirmados: Set<string>;
  /** Os casos que a troca perguntou ao guia. */
  perguntadosAoGuia: string[];
  sms: FakeSmsProvider;
  metricas: MetricasDoPainel;
  /** O que a `definir_dono` recebeu: `(tenant, contacto)`. */
  trocas: { tenantId: string; contactId: string }[];
  /** O dono de cada tenant, como a porta o deixa. */
  donos: Map<string, string>;
  avisos: { tenantId: string; destino: DestinoDoAviso; momento: MomentoDoAviso }[];
  agora: Date;
}

/** O contacto de um número: o «antigo» é o dono, o resto é pelo HMAC. */
function contactoDe(tenantId: string, telefone: Telefone, antigoHmac: string): string {
  const quem = telefone.hmac === antigoHmac ? "dono-antigo" : `contacto-${telefone.hmac.slice(0, 8)}`;
  return `${quem}-de-${tenantId.slice(0, 8)}`;
}

function montar(opcoes: { readonly avisoFalha?: boolean } = {}): Montagem {
  const m = {
    agora: INICIO,
    trocas: [],
    avisos: [],
    donos: new Map([
      [TENANT_A, "dono-antigo-de-aaaaaaaa"],
      [TENANT_B, "dono-antigo-de-bbbbbbbb"],
    ]),
    canais: [],
    lidos: [],
    naoConfirmados: new Set(),
    perguntadosAoGuia: [],
  } as unknown as Montagem;
  const relogio = (): Date => m.agora;
  m.contadores = new ContadoresEmMemoria();
  m.sms = new FakeSmsProvider({ relogio });
  m.metricas = new MetricasDoPainel();
  const otp = new Otp({
    repositorio: new OtpEmMemoria(),
    contadores: new ContadoresEmMemoria(),
    provedor: new OtpPorSmsLocal({ sms: m.sms, pepperDoDestino: PEPPER_DO_DESTINO }),
    chave: PEPPER,
    relogio,
  });
  m.troca = new TrocaDeTelefone({
    relogio,
    otp: otpDaTrocaPorChave(otp),
    repositorio: new TrocasEmMemoria(async ({ tenantId, contactId, ownerChannelWa }) => {
      m.trocas.push({ tenantId, contactId });
      m.canais.push(ownerChannelWa);
      // A porta escreve o `tenants.owner_channel_wa`, e o COM devolve-o na vista.
      const vista = (await m.canal.ler(tenantId)) ?? SEM_CANAL;
      m.canal.vistas.set(tenantId, { ...vista, ownerChannelWa });
      const anterior = m.donos.get(tenantId) ?? null;
      m.donos.set(tenantId, contactId);
      return { anterior };
    }),
    contacto: async ({ tenantId, telefone }) => ({ contactId: contactoDe(tenantId, telefone, HMAC_ANTIGO) }),
    avisar: async (aviso) => {
      m.avisos.push(aviso);
      if (opcoes.avisoFalha === true) throw new Error("aviso_em_baixo");
    },
  });
  const casos = new Map<string, { tenantId: string; fase: string; telefoneHmac?: string }>([
    [CASO_A, { tenantId: TENANT_A, fase: "activo", telefoneHmac: new Telefone(LOJA_A, PEPPER).hmac }],
    [CASO_B, { tenantId: TENANT_B, fase: "activo", telefoneHmac: new Telefone(LOJA_B, PEPPER).hmac }],
  ]);
  m.casos = casos;
  m.canal = new CanalEmMemoria();
  const canalEspiao = {
    ler: async (tenantId: string) => {
      m.lidos.push(tenantId);
      return m.canal.ler(tenantId);
    },
  };
  m.app = rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    canal: canalEspiao,
    revogacoes: new RevogacoesEmMemoria(),
    metricas: m.metricas,
    casos: { porId: async (id) => casos.get(id) ?? null },
    anelDaAssinatura: [CHAVE, null],
    relogio,
    troca: {
      troca: m.troca,
      anelDoPepper: [PEPPER, null],
      contadores: m.contadores,
      numeroDaLojaConfirmado: async (casoId) => {
        m.perguntadosAoGuia.push(casoId);
        return !m.naoConfirmados.has(casoId);
      },
    },
  });
  return m;
}

/** O HMAC do número antigo, com o *pepper* das rotas, para o contacto falso o reconhecer. */
const HMAC_ANTIGO = new Telefone(NUMERO_ANTIGO, [PEPPER, null]).hmac;

/** Uma sessao nova do painel: cada chamada da um `sid` novo. */
function cookie(tenant: string, caso: string, m: Montagem): string {
  return `kamba_painel=${cunharSessao(novaSessao(tenant, caso, m.agora), CHAVE)}`;
}

function post(m: Montagem, caminho: string, corpo: unknown, cabecalhoDoCookie?: string, extra: Record<string, string> = {}) {
  return m.app.request(caminho, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      ...(cabecalhoDoCookie === undefined ? {} : { cookie: cabecalhoDoCookie }),
      ...extra,
    },
    body: JSON.stringify(corpo),
  });
}

function get(m: Montagem, caminho: string, cabecalhoDoCookie?: string) {
  return m.app.request(caminho, { headers: cabecalhoDoCookie === undefined ? {} : { cookie: cabecalhoDoCookie } });
}

function ultimoCodigo(m: Montagem): string {
  const codigo = /([0-9]{6})/.exec(m.sms.enviados.at(-1)?.corpo ?? "")?.[1] ?? "";
  assert.match(codigo, /^[0-9]{6}$/);
  return codigo;
}

/** O número novo pedido e provado: a troca fica pendente. */
async function pendente(m: Montagem, sessao: string, numero = NUMERO_NOVO): Promise<Response> {
  assert.equal((await post(m, "/painel/telefone", { telefone: numero }, sessao)).status, 200);
  return post(m, "/painel/telefone/verificar", { telefone: numero, codigo: ultimoCodigo(m) }, sessao);
}

/** O estado da troca viva, pelo `GET /painel/telefone`. */
async function estadoDaTroca(m: Montagem, sessao: string): Promise<string | null> {
  const corpo = (await (await get(m, "/painel/telefone", sessao)).json()) as { troca: { estado: string } | null };
  return corpo.troca?.estado ?? null;
}

const avancar = (m: Montagem, ms: number): void => {
  m.agora = new Date(m.agora.getTime() + ms);
};

describe("KAM-223 — a troca com prova de posse pelo painel", () => {
  let m: Montagem;
  let deA: string;

  beforeEach(() => {
    m = montar();
    deA = cookie(TENANT_A, CASO_A, m);
  });

  it("o codigo vai ao numero novo, e ate ele acertar nada muda", async () => {
    const r = await post(m, "/painel/telefone", { telefone: NUMERO_NOVO }, deA);
    assert.equal(r.status, 200);
    assert.equal(m.sms.enviados.length, 1);
    assert.deepEqual([m.trocas, m.avisos], [[], []]);
  });

  it("o codigo certo do numero novo poe a troca pendente 72 h, avisa, e o papel nao muda", async () => {
    const r = await pendente(m, deA);
    assert.equal(r.status, 200);
    assert.deepEqual(await r.json(), {
      estado: "pendente",
      prazo: new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS).toISOString(),
    });
    assert.deepEqual(m.trocas, []);
    assert.deepEqual(
      m.avisos.map((a) => `${a.destino}:${a.momento}`),
      ["numero_antigo:pendente", "email:pendente"],
    );
    const estado = await get(m, "/painel/telefone", deA);
    assert.equal(estado.status, 200);
    const corpo = await estado.text();
    assert.deepEqual(JSON.parse(corpo), {
      troca: { estado: "pendente", prazo: new Date(INICIO.getTime() + ESPERA_DA_TROCA_MS).toISOString() },
    });
    // Sem numero nenhum na resposta: nem o novo, nem os digitos dele.
    assert.ok(!corpo.includes("411") && !corpo.includes("999"));
  });

  it("um cookie roubado sem o OTP do antigo nao troca antes das 72 h", async () => {
    await pendente(m, deA);
    avancar(m, ESPERA_DA_TROCA_MS - 1);
    const cedo = await post(m, "/painel/telefone/concluir", { telefone: NUMERO_NOVO }, deA);
    assert.equal(cedo.status, 409);
    assert.deepEqual(await cedo.json(), { erro: "cedo" });
    assert.equal(m.trocas.length, 0);
    avancar(m, 1);
    const feita = await post(m, "/painel/telefone/concluir", { telefone: NUMERO_NOVO }, deA);
    assert.equal(feita.status, 200);
    assert.deepEqual(await feita.json(), { estado: "feita" });
    assert.deepEqual(m.trocas.map((t) => t.tenantId), [TENANT_A]);
  });

  it("com o OTP do numero antigo, a troca e imediata", async () => {
    await pendente(m, deA);
    assert.equal(
      (await post(m, "/painel/telefone", { telefone: NUMERO_ANTIGO, numero: "antigo" }, deA)).status,
      200,
    );
    const r = await post(
      m,
      "/painel/telefone/verificar",
      { telefone: NUMERO_ANTIGO, codigo: ultimoCodigo(m), numero: "antigo", novo: NUMERO_NOVO },
      deA,
    );
    assert.equal(r.status, 200);
    assert.deepEqual(await r.json(), { estado: "feita" });
    assert.equal(m.donos.get(TENANT_A), contactoDe(TENANT_A, new Telefone(NUMERO_NOVO, [PEPPER, null]), HMAC_ANTIGO));
    assert.deepEqual(await (await get(m, "/painel/telefone", deA)).json(), { troca: null });
  });

  it("o codigo certo de um numero que nao e o do dono da 401 e nao troca", async () => {
    await pendente(m, deA);
    await post(m, "/painel/telefone", { telefone: NUMERO_ALHEIO, numero: "antigo" }, deA);
    const r = await post(
      m,
      "/painel/telefone/verificar",
      { telefone: NUMERO_ALHEIO, codigo: ultimoCodigo(m), numero: "antigo", novo: NUMERO_NOVO },
      deA,
    );
    assert.equal(r.status, 401);
    assert.deepEqual(await r.json(), { erro: "codigo" });
    assert.equal(m.donos.get(TENANT_A), "dono-antigo-de-aaaaaaaa");
    assert.equal(await estadoDaTroca(m, deA), "pendente");
  });

  it("achado 1: o cookie roubado nao passa o codigo do seu segundo numero pelo numero do dono", async () => {
    // Com o `Otp` real: o «antigo» pedido ao numero do dono (o codigo vai ao
    // dono), depois ao segundo numero do atacante (o codigo chega-lhe), e outra
    // vez ao do dono, que o intervalo de 60 s recusa — o HMAC do antigo fica o do
    // dono, e o desafio o do segundo numero. O codigo do segundo nao verifica o dono.
    await pendente(m, deA);
    assert.equal((await post(m, "/painel/telefone", { telefone: NUMERO_ANTIGO, numero: "antigo" }, deA)).status, 200);
    assert.equal((await post(m, "/painel/telefone", { telefone: NUMERO_ALHEIO, numero: "antigo" }, deA)).status, 200);
    const doAtacante = ultimoCodigo(m);
    assert.equal((await post(m, "/painel/telefone", { telefone: NUMERO_ANTIGO, numero: "antigo" }, deA)).status, 429);
    const r = await post(
      m,
      "/painel/telefone/verificar",
      { telefone: NUMERO_ANTIGO, codigo: doAtacante, numero: "antigo", novo: NUMERO_NOVO },
      deA,
    );
    assert.equal(r.status, 401);
    assert.equal(m.donos.get(TENANT_A), "dono-antigo-de-aaaaaaaa");
    assert.equal(await estadoDaTroca(m, deA), "pendente");
  });

  it("o dono legitimo, noutra sessao, ve a troca pendente e cancela-a; depois das 72 h ja nao se faz", async () => {
    await pendente(m, deA);
    const doDono = cookie(TENANT_A, CASO_A, m);
    assert.equal(await estadoDaTroca(m, doDono), "pendente");
    assert.equal((await post(m, "/painel/telefone/cancelar", {}, doDono)).status, 200);
    avancar(m, ESPERA_DA_TROCA_MS + 1);
    const r = await post(m, "/painel/telefone/concluir", { telefone: NUMERO_NOVO }, deA);
    assert.equal(r.status, 409);
    assert.deepEqual(await r.json(), { erro: "sem_troca" });
    assert.deepEqual(m.trocas, []);
    assert.deepEqual(m.avisos.slice(2).map((a) => a.momento), ["cancelada", "cancelada"]);
  });

  it("o numero vem com o codigo: outro numero com o codigo certo da 401", async () => {
    await post(m, "/painel/telefone", { telefone: NUMERO_NOVO }, deA);
    const r = await post(m, "/painel/telefone/verificar", { telefone: NUMERO_ALHEIO, codigo: ultimoCodigo(m) }, deA);
    assert.equal(r.status, 401);
    assert.deepEqual(m.avisos, []);
  });

  it("um codigo errado da 401 e nao abre a espera; o pedido continua vivo", async () => {
    await post(m, "/painel/telefone", { telefone: NUMERO_NOVO }, deA);
    const certo = ultimoCodigo(m);
    const errado = certo === "000000" ? "111111" : "000000";
    const r = await post(m, "/painel/telefone/verificar", { telefone: NUMERO_NOVO, codigo: errado }, deA);
    assert.equal(r.status, 401);
    assert.deepEqual(await r.json(), { erro: "codigo" });
    assert.deepEqual(m.avisos, []);
    assert.equal((await post(m, "/painel/telefone/verificar", { telefone: NUMERO_NOVO, codigo: certo }, deA)).status, 200);
  });

  it("o pedido gasta-se: o mesmo codigo outra vez da 401", async () => {
    await post(m, "/painel/telefone", { telefone: NUMERO_NOVO }, deA);
    const codigo = ultimoCodigo(m);
    assert.equal((await post(m, "/painel/telefone/verificar", { telefone: NUMERO_NOVO, codigo }, deA)).status, 200);
    assert.equal((await post(m, "/painel/telefone/verificar", { telefone: NUMERO_NOVO, codigo }, deA)).status, 401);
  });

  it("uma troca viva por tenant: outra sessao recebe 409; a mesma sessao pede outra vez e o primeiro codigo deixa de valer", async () => {
    await post(m, "/painel/telefone", { telefone: NUMERO_NOVO }, deA);
    const primeiro = ultimoCodigo(m);
    const outra = await post(m, "/painel/telefone", { telefone: NUMERO_ALHEIO }, cookie(TENANT_A, CASO_A, m));
    assert.equal(outra.status, 409);
    assert.deepEqual(await outra.json(), { erro: "ocupado" });
    avancar(m, 61_000);
    assert.equal((await post(m, "/painel/telefone", { telefone: NUMERO_ALHEIO }, deA)).status, 200);
    assert.equal(
      (await post(m, "/painel/telefone/verificar", { telefone: NUMERO_NOVO, codigo: primeiro }, deA)).status,
      401,
    );
    assert.equal(
      (await post(m, "/painel/telefone/verificar", { telefone: NUMERO_ALHEIO, codigo: ultimoCodigo(m) }, deA)).status,
      200,
    );
  });

  it("o numero antigo sem troca pendente da 409, e o mesmo numero do novo da 400", async () => {
    const sem = await post(m, "/painel/telefone", { telefone: NUMERO_ANTIGO, numero: "antigo" }, deA);
    assert.equal(sem.status, 409);
    assert.deepEqual(await sem.json(), { erro: "sem_troca" });
    await pendente(m, deA);
    assert.equal((await post(m, "/painel/telefone", { telefone: NUMERO_NOVO, numero: "antigo" }, deA)).status, 400);
  });

  it("um `numero` fora dos dois, um telefone ilegivel e um corpo que nao e JSON dao 400", async () => {
    assert.equal((await post(m, "/painel/telefone", { telefone: NUMERO_NOVO, numero: "outro" }, deA)).status, 400);
    for (const telefone of ["", "nao e telefone", 999, null]) {
      assert.equal((await post(m, "/painel/telefone", { telefone }, deA)).status, 400);
    }
    const r = await m.app.request("/painel/telefone", {
      method: "POST",
      headers: { "content-type": "text/plain", cookie: deA },
      body: NUMERO_NOVO,
    });
    assert.equal(r.status, 400);
    assert.equal((await post(m, "/painel/telefone/verificar", { telefone: NUMERO_NOVO, codigo: 123456 }, deA)).status, 400);
    assert.equal((await post(m, "/painel/telefone/verificar", { codigo: "123456" }, deA)).status, 400);
    assert.equal(m.sms.enviados.length, 0);
  });

  it("sem sessao e 401, e sem a troca configurada e 503, nas cinco rotas", async () => {
    for (const [metodo, caminho] of [
      ["POST", "/painel/telefone"],
      ["POST", "/painel/telefone/verificar"],
      ["GET", "/painel/telefone"],
      ["POST", "/painel/telefone/concluir"],
      ["POST", "/painel/telefone/cancelar"],
    ] as const) {
      const r = metodo === "GET" ? await get(m, caminho) : await post(m, caminho, {});
      assert.equal(r.status, 401, caminho);
    }
    assert.equal(m.sms.enviados.length, 0);
    const sem = rotasDoPainel({
      comercio: new ComercioEmMemoria(),
      canal: new CanalEmMemoria(),
      revogacoes: new RevogacoesEmMemoria(),
      casos: { porId: async () => ({ tenantId: TENANT_A, fase: "activo" }) },
      anelDaAssinatura: [CHAVE, null],
      relogio: () => m.agora,
    });
    for (const caminho of ["/painel/telefone/concluir", "/painel/telefone/cancelar"]) {
      const r = await sem.request(caminho, { method: "POST", headers: { "content-type": "application/json", cookie: deA }, body: "{}" });
      assert.equal(r.status, 503, caminho);
    }
    assert.equal((await sem.request("/painel/telefone", { headers: { cookie: deA } })).status, 503);
  });

  it("um aviso que falha sobe depois de gravar, e a troca fica pendente", async () => {
    const falhado = montar({ avisoFalha: true });
    const sessao = cookie(TENANT_A, CASO_A, falhado);
    const r = await pendente(falhado, sessao);
    assert.equal(r.status, 500);
    assert.equal((await falhado.troca.estado(TENANT_A))?.estado, "pendente");
  });

  it("antes de `activo` as rotas da troca recusam com 409 e nao mandam codigo (achado 4 do KAM-211)", async () => {
    for (const fase of ["aguarda_es", "lista_espera", "aguarda_catalogo", "aguarda_teste"]) {
      m.casos.set(CASO_A, { tenantId: TENANT_A, fase });
      assert.equal((await post(m, "/painel/telefone", { telefone: NUMERO_NOVO }, deA)).status, 409, fase);
      assert.equal((await post(m, "/painel/telefone/verificar", { telefone: NUMERO_NOVO, codigo: "123456" }, deA)).status, 409, fase);
      assert.equal((await get(m, "/painel/telefone", deA)).status, 409, fase);
      assert.equal((await post(m, "/painel/telefone/concluir", { telefone: NUMERO_NOVO }, deA)).status, 409, fase);
      assert.equal((await post(m, "/painel/telefone/cancelar", {}, deA)).status, 409, fase);
    }
    assert.equal(m.sms.enviados.length, 0);
    assert.equal(FASE_DA_TROCA, "activo");
  });

  it("ha limite por rede: o seguinte ao limite da 429 e nao envia (achado 3 do KAM-211)", async () => {
    for (let n = 0; n < LIMITE_POR_REDE; n += 1) {
      const numero = `+244 999 000 ${String(500 + n)}`;
      // Uma sessao nova de cada vez, e a anterior cancela: uma troca viva por tenant.
      const sessao = cookie(TENANT_A, CASO_A, m);
      assert.equal((await post(m, "/painel/telefone", { telefone: numero }, sessao)).status, 200, numero);
      await m.troca.cancelar(TENANT_A);
    }
    const r = await post(m, "/painel/telefone", { telefone: "+244 999 000 599" }, cookie(TENANT_A, CASO_A, m));
    assert.equal(r.status, 429);
    assert.equal(m.sms.enviados.length, LIMITE_POR_REDE);
  });

  it("a chave do pedido e a sessao, com o prefixo da troca", () => {
    const s = novaSessao(TENANT_A, CASO_A, INICIO);
    assert.equal(pedidoDaTroca(s), `troca:${s.sid}`);
    assert.notEqual(pedidoDaTroca(s), CASO_A);
  });

  it("as rotas contam-se nas metricas do painel", async () => {
    await post(m, "/painel/telefone", { telefone: NUMERO_NOVO });
    await post(m, "/painel/telefone/verificar", { codigo: "x" }, deA);
    await post(m, "/painel/telefone/concluir", { telefone: NUMERO_NOVO }, deA);
    await post(m, "/painel/telefone/cancelar", {}, deA);
    await get(m, "/painel/telefone", deA);
    assert.equal(m.metricas.valor("troca"), 1);
    assert.equal(m.metricas.valor("troca", "sem_sessao"), 1);
    assert.equal(m.metricas.valor("troca_verificar", "invalido"), 1);
    assert.equal(m.metricas.valor("troca_concluir", "conflito"), 1);
    assert.equal(m.metricas.valor("troca_cancelar", "conflito"), 1);
    assert.equal(m.metricas.valor("troca_estado"), 1);
  });
});

describe("KAM-223 — a troca isola o tenant e a sessao", () => {
  it("o tenant de B no corpo, na consulta ou num cabecalho nao muda nada: a troca e de A", async () => {
    for (const [caminho, extra, corpoExtra] of [
      ["/painel/telefone", {}, { tenant_id: TENANT_B }],
      [`/painel/telefone?tenant_id=${TENANT_B}`, {}, {}],
      ["/painel/telefone", { "x-kamba-tenant": TENANT_B }, {}],
    ] as const) {
      const m = montar();
      const sessao = cookie(TENANT_A, CASO_A, m);
      await post(m, caminho, { telefone: NUMERO_NOVO, ...corpoExtra }, sessao, extra);
      const codigo = ultimoCodigo(m);
      const r = await post(
        m,
        `/painel/telefone/verificar?tenant_id=${TENANT_B}`,
        { telefone: NUMERO_NOVO, codigo, tenant_id: TENANT_B },
        sessao,
        extra,
      );
      assert.equal(r.status, 200);
      assert.equal((await m.troca.estado(TENANT_A))?.estado, "pendente");
      assert.equal(await m.troca.estado(TENANT_B), null);
      avancar(m, ESPERA_DA_TROCA_MS);
      await post(m, `/painel/telefone/concluir?tenant_id=${TENANT_B}`, { tenant_id: TENANT_B, telefone: NUMERO_NOVO }, sessao, extra);
      assert.ok(m.trocas.length === 1 && m.trocas.every((t) => t.tenantId === TENANT_A));
    }
  });

  it("a sessao de A nao verifica o pedido de B, nem com o numero e o codigo certos de B", async () => {
    const m = montar();
    const deB = cookie(TENANT_B, CASO_B, m);
    await post(m, "/painel/telefone", { telefone: NUMERO_DE_B }, deB);
    const codigoDeB = ultimoCodigo(m);
    const deA = cookie(TENANT_A, CASO_A, m);
    const r = await post(m, "/painel/telefone/verificar", { telefone: NUMERO_DE_B, codigo: codigoDeB, tenant_id: TENANT_B }, deA);
    assert.equal(r.status, 401);
    assert.equal(await m.troca.estado(TENANT_A), null);
    // E o de B continua vivo para B.
    assert.equal((await post(m, "/painel/telefone/verificar", { telefone: NUMERO_DE_B, codigo: codigoDeB }, deB)).status, 200);
  });

  it("a sessao de A nao ve, nao conclui e nao cancela a troca pendente de B", async () => {
    const m = montar();
    const deB = cookie(TENANT_B, CASO_B, m);
    await pendente(m, deB, NUMERO_DE_B);
    const deA = cookie(TENANT_A, CASO_A, m);
    assert.deepEqual(await (await get(m, `/painel/telefone?tenant_id=${TENANT_B}`, deA)).json(), { troca: null });
    assert.equal((await post(m, "/painel/telefone/cancelar", { tenant_id: TENANT_B }, deA)).status, 409);
    avancar(m, ESPERA_DA_TROCA_MS);
    assert.equal((await post(m, "/painel/telefone/concluir", { tenant_id: TENANT_B, telefone: NUMERO_DE_B }, deA)).status, 409);
    assert.equal((await m.troca.estado(TENANT_B))?.estado, "pendente");
    assert.deepEqual(m.trocas, []);
  });

  it("critério 3 do KAM-217 (reescrito a 2026-11-20): com o tenant de B, a sessão de A responde pela troca de A, uniforme, e nada de B aparece", async () => {
    // As duas trocas pendentes, com prazos diferentes: a de B uma hora depois.
    const m = montar();
    const deA = cookie(TENANT_A, CASO_A, m);
    await pendente(m, deA, NUMERO_NOVO);
    const prazoDeA = (await m.troca.estado(TENANT_A))?.prazo;
    avancar(m, 3_600_000);
    const deB = cookie(TENANT_B, CASO_B, m);
    await pendente(m, deB, NUMERO_DE_B);
    const prazoDeB = (await m.troca.estado(TENANT_B))?.prazo;
    assert.ok(prazoDeA instanceof Date && prazoDeB instanceof Date && prazoDeA.getTime() !== prazoDeB.getTime());
    const deBNoPedido = { "x-kamba-tenant": TENANT_B, "x-tenant-id": TENANT_B };
    const respostas: Response[] = [
      await m.app.request(`/painel/telefone?tenant_id=${TENANT_B}`, { headers: { cookie: deA, ...deBNoPedido } }),
      await post(m, `/painel/telefone/verificar?tenant_id=${TENANT_B}`, { telefone: NUMERO_DE_B, codigo: "000000", tenant_id: TENANT_B }, deA, deBNoPedido),
      await post(m, `/painel/telefone/concluir?tenant_id=${TENANT_B}`, { tenant_id: TENANT_B, telefone: NUMERO_NOVO }, deA, deBNoPedido),
      await post(m, `/painel/telefone/cancelar?tenant_id=${TENANT_B}`, { tenant_id: TENANT_B }, deA, deBNoPedido),
    ];
    const [estado] = respostas;
    const corpos: string[] = [];
    for (const r of respostas) {
      assert.ok([200, 401, 409].includes(r.status), String(r.status));
      corpos.push(await r.text());
    }
    // O estado é o de A: o prazo de A, e não o de B.
    assert.equal(estado?.status, 200);
    assert.ok(corpos[0]?.includes(prazoDeA.toISOString()));
    for (const corpo of corpos) {
      assert.ok(!corpo.includes(prazoDeB.toISOString()), corpo);
      assert.ok(!corpo.includes(TENANT_B), corpo);
      assert.doesNotMatch(corpo, /999\s*000\s*422/);
    }
    // E a troca de B ficou como estava; a de A foi a única tocada (cancelada).
    assert.equal((await m.troca.estado(TENANT_B))?.estado, "pendente");
    assert.equal(await m.troca.estado(TENANT_A), null);
    assert.deepEqual(m.trocas, []);
  });

  it("outra sessao do mesmo tenant nao verifica o numero novo pedido pela primeira", async () => {
    const m = montar();
    const primeira = cookie(TENANT_A, CASO_A, m);
    await post(m, "/painel/telefone", { telefone: NUMERO_NOVO }, primeira);
    const codigo = ultimoCodigo(m);
    const segunda = cookie(TENANT_A, CASO_A, m);
    assert.equal((await post(m, "/painel/telefone/verificar", { telefone: NUMERO_NOVO, codigo }, segunda)).status, 401);
    assert.equal((await m.troca.estado(TENANT_A))?.estado, "pedida");
  });

  it("uma sessao forjada com o sid de B nao passa a assinatura", async () => {
    const m = montar();
    const forjada = `kamba_painel=${cunharSessao(novaSessao(TENANT_B, CASO_B, INICIO), new Uint8Array(32).fill(9))}`;
    assert.equal((await post(m, "/painel/telefone", { telefone: NUMERO_NOVO }, forjada)).status, 401);
    assert.equal(m.sms.enviados.length, 0);
  });
});

describe("KAM-216 — o canal do dono: a troca guarda-o e o painel mostra-o", () => {
  let m: Montagem;
  let deA: string;

  beforeEach(() => {
    m = montar();
    deA = cookie(TENANT_A, CASO_A, m);
    for (const tenant of [TENANT_A, TENANT_B]) m.canal.vistas.set(tenant, { ...SEM_CANAL, estado: "ativo" });
  });

  /**
   * Revisto no KAM-223: o número novo provado deixa a troca pendente, e ela
   * faz-se ao fim das 72 h pelo `concluir` — é aí que a porta recebe o canal.
   */
  async function trocarPara(numero: string, sessao = deA): Promise<void> {
    // Um quarto de hora entre trocas: o `Otp` tem intervalo entre envios.
    m.agora = new Date(m.agora.getTime() + 15 * 60_000);
    assert.equal((await pendente(m, sessao, numero)).status, 200);
    m.agora = new Date(m.agora.getTime() + ESPERA_DA_TROCA_MS);
    assert.equal((await post(m, "/painel/telefone/concluir", { telefone: numero }, sessao)).status, 200);
  }

  async function canalNaPagina(sessao = deA): Promise<string | undefined> {
    const r = await m.app.request("/painel/canal", { headers: { cookie: sessao } });
    assert.equal(r.status, 200);
    return /data-canal-do-dono="([a-z]+)"/.exec(await r.text())?.[1];
  }

  it("antes de qualquer troca, o dono e o telefone do caso, que e o da loja: painel", async () => {
    assert.equal(await canalNaPagina(), "painel");
    assert.deepEqual(m.lidos, [TENANT_A]);
  });

  it("telefone diferente: a troca guarda WhatsApp, e o painel mostra-o", async () => {
    await trocarPara(NUMERO_NOVO);
    assert.deepEqual(m.canais, [true]);
    assert.equal(await canalNaPagina(), "whatsapp");
  });

  it("telefone igual ao da loja (o dono volta ao numero do registo): painel", async () => {
    await trocarPara(NUMERO_NOVO);
    await trocarPara(LOJA_A.replace("+244 ", ""));
    assert.deepEqual(m.canais, [true, false]);
    assert.equal(await canalNaPagina(), "painel");
  });

  it("o numero da loja de outro tenant nao conta: o HMAC e o do caso da sessao", async () => {
    // O dono de A troca para o numero da loja de B: e diferente do da loja de A.
    await trocarPara(LOJA_B);
    assert.deepEqual(m.canais, [true]);
  });

  it("isolamento: o canal de B nao aparece na sessao de A, nem com o tenant de B no pedido", async () => {
    m.canal.vistas.set(TENANT_B, { ...SEM_CANAL, estado: "ativo", ownerChannelWa: true });
    const r = await m.app.request(`/painel/canal?tenant_id=${TENANT_B}`, {
      headers: { cookie: deA, "x-kamba-tenant": TENANT_B, "x-tenant-id": TENANT_B },
    });
    assert.equal(r.status, 200);
    assert.match(await r.text(), /data-canal-do-dono="painel"/);
    assert.deepEqual(m.lidos, [TENANT_A]);
  });

  it("sem o guia a confirmar o numero da loja, a troca guarda painel, e o guia pergunta-se pelo caso da sessao", async () => {
    m.naoConfirmados.add(CASO_A);
    await trocarPara(NUMERO_NOVO);
    assert.deepEqual(m.canais, [false]);
    assert.deepEqual(m.perguntadosAoGuia, [CASO_A]);
    assert.equal(await canalNaPagina(), "painel");
  });

  it("sem a porta do guia montada, a troca guarda painel", async () => {
    const semGuia = rotasDoPainel({
      comercio: new ComercioEmMemoria(),
      canal: m.canal,
      revogacoes: new RevogacoesEmMemoria(),
      casos: { porId: async (id) => m.casos.get(id) ?? null },
      anelDaAssinatura: [CHAVE, null],
      relogio: () => m.agora,
      troca: { troca: m.troca, anelDoPepper: [PEPPER, null], contadores: m.contadores },
    });
    m.agora = new Date(m.agora.getTime() + 15 * 60_000);
    const sessao = cookie(TENANT_A, CASO_A, m);
    const pedir = await semGuia.request("/painel/telefone", {
      method: "POST",
      headers: { "content-type": "application/json", cookie: sessao },
      body: JSON.stringify({ telefone: NUMERO_NOVO }),
    });
    assert.equal(pedir.status, 200);
    const verificar = await semGuia.request("/painel/telefone/verificar", {
      method: "POST",
      headers: { "content-type": "application/json", cookie: sessao },
      body: JSON.stringify({ telefone: NUMERO_NOVO, codigo: ultimoCodigo(m) }),
    });
    assert.equal(verificar.status, 200);
    m.agora = new Date(m.agora.getTime() + ESPERA_DA_TROCA_MS);
    const concluir = await semGuia.request("/painel/telefone/concluir", {
      method: "POST",
      headers: { "content-type": "application/json", cookie: sessao },
      body: JSON.stringify({ telefone: NUMERO_NOVO }),
    });
    assert.equal(concluir.status, 200);
    assert.deepEqual(m.canais, [false]);
  });

  it("um caso sem HMAC de telefone guarda painel", async () => {
    m.casos.set(CASO_A, { tenantId: TENANT_A, fase: "activo" });
    await trocarPara(NUMERO_NOVO);
    assert.deepEqual(m.canais, [false]);
  });

  it("um valor guardado ausente da painel, e o estado do canal continua a sair", async () => {
    m.canal.vistas.set(TENANT_A, { ...SEM_CANAL, estado: "ativo", ownerChannelWa: null });
    const r = await m.app.request("/painel/canal", { headers: { cookie: deA } });
    assert.equal(r.status, 200);
    const corpo = await r.text();
    assert.match(corpo, /data-canal-do-dono="painel"/);
    assert.match(corpo, /Activo/);
  });

  it("com o canal da loja por ligar ou desligado, o WhatsApp guardado nao abre", async () => {
    for (const estado of ["sem_canal", "desligado", "a_sincronizar"] as const) {
      m.canal.vistas.set(TENANT_A, { ...SEM_CANAL, estado, ownerChannelWa: true });
      assert.equal(await canalNaPagina(), "painel", estado);
    }
  });

  it("a pagina diz o canal e nao mostra numero nenhum", async () => {
    await trocarPara(NUMERO_NOVO);
    const corpo = await (await m.app.request("/painel/canal", { headers: { cookie: deA } })).text();
    assert.doesNotMatch(corpo, /999\s*000\s*4\d\d/);
  });
});

describe("KAM-551 — a página da troca", () => {
  let m: Montagem;
  let deA: string;
  beforeEach(() => {
    m = montar();
    deA = cookie(TENANT_A, CASO_A, m);
  });

  const pagina = async (sessao: string | undefined, caminho = "/painel/telefone"): Promise<[number, string]> => {
    const r = await m.app.request(caminho, { headers: { accept: "text/html,*/*;q=0.8", ...(sessao === undefined ? {} : { cookie: sessao }) } });
    assert.match(r.headers.get("content-type") ?? "", /^text\/html/);
    return [r.status, await r.text()];
  };
  const semNumeros = (corpo: string): void => assert.doesNotMatch(corpo, /999\s*000|\b4[0-9]{2}\b/);

  it("diz o que muda antes de pedir, e não mostra número nenhum", async () => {
    const [estado, corpo] = await pagina(deA);
    assert.equal(estado, 200);
    for (const frase of [/só com o número novo/, /avisos da loja por SMS/, /Durante um dia, não pode confirmar pagamentos/, /O número da loja no WhatsApp não muda/, /Entra outra vez/, /espera 72 horas/]) {
      assert.match(corpo, frase);
    }
    assert.match(corpo, /<form id="pedir"[^>]* class="cartao">/);
    assert.match(corpo, /<form id="confirmar"[^>]* class="cartao" hidden>/);
    assert.doesNotMatch(corpo, /id="(cancelar|concluir|pedir-antigo)"/);
    semNumeros(corpo);
    // Enviado antes de o guião chegar, um formulário sem `post` punha o número e o código no endereço.
    for (const forma of corpo.match(/<form [^>]*>/g) ?? []) assert.match(forma, /method="post" action="\/painel\/(telefone|sair)/);
  });

  it("à espera do código, que vale 5 minutos: quem pediu escreve-o, e a outra sessão só pode cancelar", async () => {
    await post(m, "/painel/telefone", { telefone: NUMERO_NOVO }, deA);
    const [, minha] = await pagina(deA);
    assert.match(minha, /O código vale 5 minutos/);
    assert.match(minha, /<form id="confirmar"[^>]* class="cartao">/);
    assert.match(minha, /<form id="pedir"[^>]* class="cartao" hidden>/);
    const [, outra] = await pagina(cookie(TENANT_A, CASO_A, m));
    assert.match(outra, /noutra sessão/);
    assert.match(outra, /id="cancelar"/);
    assert.doesNotMatch(outra, /id="(pedir|confirmar)"/);
    for (const corpo of [minha, outra]) semNumeros(corpo);
  });

  it("à espera das 72 horas, e depois pronta a concluir", async () => {
    await pendente(m, deA);
    const [, espera] = await pagina(deA);
    assert.match(espera, /a partir de 21\/11\/2026 às 10:00, hora de Luanda/);
    assert.match(espera, /não se faz sozinha/);
    assert.match(espera, /Se já não tem o número de agora, não carregue em «Sair»/);
    assert.match(espera, /id="pedir-antigo"/);
    // Recarregada a meio, quem já tem o código do número antigo ainda o pode escrever.
    assert.match(espera, /data-ir="confirmar-antigo">Já tenho o código/);
    assert.match(espera, /id="cancelar"/);
    assert.doesNotMatch(espera, /id="concluir"/);
    avancar(m, ESPERA_DA_TROCA_MS);
    const [, pronta] = await pagina(deA);
    assert.match(pronta, /Já pode mudar para o número novo/);
    assert.match(pronta, /<form id="concluir"[^>]*><p>Escreva o número novo[^<]*A sua sessão acaba nesse momento/);
    assert.match(pronta, /id="cancelar"/);
    for (const corpo of [espera, pronta]) semNumeros(corpo);
  });

  it("um dono que não a pediu vê a troca nas páginas por onde entra, e a de outra loja não aparece", async () => {
    const deB = cookie(TENANT_B, CASO_B, m);
    for (const caminho of ["/painel/produtos", "/painel/encomendas"]) {
      assert.doesNotMatch((await pagina(deA, caminho))[1], /data-troca/, caminho);
    }
    await pendente(m, deA);
    const outra = cookie(TENANT_A, CASO_A, m);
    for (const caminho of ["/painel/produtos", "/painel/encomendas"]) {
      const [estado, corpo] = await pagina(outra, caminho);
      assert.equal(estado, 200);
      assert.match(corpo, /data-troca="pendente">.*a partir de 21\/11\/2026 às 10:00.*href="\/painel\/telefone"/, caminho);
      semNumeros(corpo);
      assert.doesNotMatch((await pagina(deB, caminho))[1], /data-troca/, caminho);
    }
    assert.match((await pagina(deB))[1], /<form id="pedir"[^>]* class="cartao">/);
    avancar(m, ESPERA_DA_TROCA_MS);
    assert.match((await pagina(outra, "/painel/produtos"))[1], /Já pode concluir-se/);
  });

  it("uma troca que a KAMBÁ abriu só se cancela no painel, e não diz uma data", async () => {
    const corpo = paginaDoTelefone("n", { estado: "pendente", prazo: m.agora, daqui: false, daKamba: true }, m.agora);
    assert.match(corpo, /Duas pessoas da KAMBÁ confirmaram/);
    assert.deepEqual([...corpo.matchAll(/<form id="([a-z-]+)"/g)].map((x) => x[1]), ["cancelar"]);
    assert.doesNotMatch(corpo, /hora de Luanda|Já pode mudar/);
  });

  it("a página do dia também a mostra, e uma falha a ler não tira a página ao dono", async () => {
    const dia = { lerODia: async () => ({ tipo: "ok", valor: { dia: "2026-11-18", contagens: { encomendas: 0, pagas: 0, porPagar: 0, emPreparacao: null }, fila: [], haMais: false } }) } as unknown as LeitorDoDia;
    const com = (estado: () => Promise<never>) =>
      rotasDoPainel({
        comercio: new ComercioEmMemoria(),
        canal: m.canal,
        dia,
        revogacoes: new RevogacoesEmMemoria(),
        casos: { porId: async (id) => m.casos.get(id) ?? null },
        anelDaAssinatura: [CHAVE, null],
        relogio: () => m.agora,
        troca: { troca: { estado } as never, anelDoPepper: [PEPPER, null], contadores: m.contadores },
      });
    const pendenteAgora = async () => ({ estado: "pendente", prazo: m.agora, daqui: false, daKamba: false }) as never;
    const r = await com(pendenteAgora).request("/painel/dia", { headers: { cookie: deA } });
    assert.match(await r.text(), /data-troca="pendente"/);
    const falha = com(async () => {
      throw new Error("base em baixo");
    });
    for (const caminho of ["/painel/dia", "/painel/produtos", "/painel/encomendas"]) {
      const f = await falha.request(caminho, { headers: { cookie: deA } });
      assert.deepEqual([f.status, (await f.text()).includes("Não foi possível ver se há uma troca")], [200, true], caminho);
    }
  });

  it("sem sessão pede para entrar, e com a loja por abrir diz porquê", async () => {
    const [estado, corpo] = await pagina(undefined);
    assert.equal(estado, 401);
    assert.match(corpo, /Entrar no painel/);
    m.casos.set(CASO_A, { tenantId: TENANT_A, fase: "aguarda_teste" });
    const [cedo, porque] = await pagina(deA);
    assert.equal(cedo, 409);
    assert.match(porque, /depois de a loja abrir/);
    assert.doesNotMatch(porque, /<form id=/);
  });

  it("concluir pede o número novo, e um que não é o da troca não a faz", async () => {
    await pendente(m, deA);
    await post(m, "/painel/telefone", { telefone: NUMERO_ANTIGO, numero: "antigo" }, deA);
    const codigo = ultimoCodigo(m);
    const outro = "+244 999 000 455";
    for (const novo of [outro, "", undefined]) {
      const r = await post(m, "/painel/telefone/verificar", { telefone: NUMERO_ANTIGO, codigo, numero: "antigo", novo }, deA);
      assert.deepEqual([r.status, await r.json()], [409, { erro: "novo" }]);
    }
    avancar(m, ESPERA_DA_TROCA_MS);
    for (const corpo of [{ telefone: outro }, {}]) {
      const r = await post(m, "/painel/telefone/concluir", corpo, deA);
      assert.deepEqual([r.status, await r.json()], [409, { erro: "novo" }]);
    }
    assert.equal(m.trocas.length, 0);
    assert.equal((await post(m, "/painel/telefone/concluir", { telefone: NUMERO_NOVO }, deA)).status, 200);
  });

  it("outra loja na mesma rede não gasta o limite do cancelar", async () => {
    await pendente(m, deA);
    const deB = cookie(TENANT_B, CASO_B, m);
    for (let i = 0; i < 12; i += 1) await post(m, "/painel/telefone/cancelar", {}, deB);
    assert.equal((await post(m, "/painel/telefone/cancelar", {}, deB)).status, 429);
    assert.equal((await post(m, "/painel/telefone/cancelar", {}, deA)).status, 200);
  });

  it("cada erro das rotas tem um texto que diz o que fazer a seguir", () => {
    const oErro = vm.runInNewContext(`${GUIAO_DO_TELEFONE}\noErro`, {
      document: { getElementById: () => null, querySelectorAll: () => [] },
    }) as (id: string, erro?: string) => string;
    const generico = oErro("pedir", "desconhecido");
    assert.match(generico, /Recarregue a página/);
    for (const [id, erro, texto] of [
      ["pedir", "campo", /telemóvel de Angola/],
      ["pedir", "limite", /Espere um minuto/],
      ["pedir", "indisponivel", /não conseguimos enviar códigos/],
      ["pedir", "ocupado", /já tem uma troca à espera/],
      ["pedir-antigo", "campo", /e não o novo/],
      ["pedir-antigo", "sem_troca", /já não está à espera/],
      ["confirmar", "codigo", /peça outro código/],
      ["confirmar", "limite", /Espere uma hora/],
      ["confirmar-antigo", "codigo", /com que entra hoje no painel/],
      ["confirmar-antigo", "novo", /cancele-a já/],
      ["concluir", "novo", /cancele-a já/],
      ["concluir", "cedo", /72 horas/],
      ["concluir", "sessao", /entre com o novo/],
      ["cancelar", "sessao", /entre outra vez\.$/],
      ["cancelar", "fase", /Fale com a KAMBÁ/],
      ["cancelar", "indisponivel", /Recarregue a página/],
    ] as const) {
      assert.match(oErro(id, erro), texto, `${id}/${erro}`);
    }
  });

  it("o guião compila, e o menu só a mostra onde a troca está montada", () => {
    assert.doesNotThrow(() => new vm.Script(GUIAO_DO_TELEFONE));
    const antes = process.env["ONBOARDING_IDENTITY_DB_URL"];
    try {
      delete process.env["ONBOARDING_IDENTITY_DB_URL"];
      assert.doesNotMatch(moldura("n", "x", ""), /painel\/telefone/);
      process.env["ONBOARDING_IDENTITY_DB_URL"] = "postgresql://x";
      assert.match(moldura("n", "x", ""), /<a href="\/painel\/telefone">Número do dono<\/a>/);
    } finally {
      if (antes === undefined) delete process.env["ONBOARDING_IDENTITY_DB_URL"];
      else process.env["ONBOARDING_IDENTITY_DB_URL"] = antes;
    }
  });
});
