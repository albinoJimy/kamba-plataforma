/**
 * Ligar, conferir e retirar o atendimento de uma loja (KAM-448).
 *
 * O Chatwoot e o cofre são os de `atendimento.apoio.ts`, com estado, e a base é
 * um duplo que só conhece as consultas deste módulo. O papel, a RLS e a tranca
 * medem-se em `tests_bd/ligacao.bd.test.ts`.
 *
 * **Canário:** «correr duas vezes nao cria segunda conta nem troca segredos».
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { gateDoAtendimento } from "../src/activacao/atendimento.ts";
import {
  ContaIncoerenteError,
  ArquivoDoChatwoot,
  LigacaoRecusadaError,
  ProvisionadorDoChatwoot,
  RespostaInesperadaError,
  apagarSegredosDoAtendimento,
  desfazerAtendimento,
  ligarAtendimento,
  retirarSegredos,
  verificarAtendimento,
  type ClienteSql,
} from "../src/hnd/index.ts";
import { SQL_CONTA, SQL_GUARDAR_CONTA } from "../src/hnd/consultas.ts";
import { SQL_APAGAR_CONTA, SQL_LOJA_DO_ATENDIMENTO, SQL_TRANCAR_ATENDIMENTO, SQL_DESTRANCAR_ATENDIMENTO } from "../src/hnd/ligacao.ts";
import { ChatwootFalso, ProjectoFalso, nomesDaLoja } from "./atendimento.apoio.ts";

const A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

/** A base em memória: as lojas e as linhas da `handoff_accounts`. */
class BaseFalsa {
  readonly lojas = new Map<string, { estado: string; apagada: boolean }>([
    [A, { estado: "onboarding", apagada: false }],
    [B, { estado: "onboarding", apagada: false }],
  ]);
  readonly linhas = new Map<string, unknown[]>();
  livre = true;
  trancas = 0;

  readonly cliente = {
    query: async (sql: string, v: unknown[] = []) => {
      if (sql === SQL_TRANCAR_ATENDIMENTO) {
        if (this.livre) this.trancas += 1;
        return { rows: [{ tomado: this.livre }], rowCount: 1 };
      }
      if (sql === SQL_DESTRANCAR_ATENDIMENTO) this.trancas -= 1;
      const tenant = String(v[0]);
      if (sql === SQL_LOJA_DO_ATENDIMENTO) {
        const l = this.lojas.get(tenant);
        return { rows: l === undefined ? [] : [l], rowCount: 1 };
      }
      if (sql === SQL_APAGAR_CONTA) this.linhas.delete(tenant);
      if (sql === SQL_GUARDAR_CONTA) this.linhas.set(tenant, v);
      if (sql === SQL_CONTA) {
        const l = this.linhas.get(tenant);
        const [, , account_id, inbox_id, bot_id, provider_user_id] = l ?? [];
        return { rows: l === undefined ? [] : [{ account_id, inbox_id, bot_id, provider_user_id }], rowCount: 1 };
      }
      return { rows: [], rowCount: 0 };
    },
  } as unknown as ClienteSql;
}

async function montar() {
  const chatwoot = new ChatwootFalso();
  const projecto = new ProjectoFalso();
  const base = new BaseFalsa();
  const cofre = await projecto.cofre();
  const provisionador = (tenantId: string) =>
    new ProvisionadorDoChatwoot({
      base: "http://chatwoot:3000",
      tokenDaPlataforma: "plataforma",
      urlDeSaida: `http://hnd/hnd/callback/${tenantId}`,
      palavraPasseDoUtilizador: async () => "palavra-de-ensaio",
      buscar: chatwoot.buscar,
    });
  return {
    chatwoot, projecto, base, cofre,
    ligar: (tenantId: string) => ligarAtendimento({ bd: base.cliente, cofre, provisionador: provisionador(tenantId), tenantId }),
    verificar: (tenantId: string) => verificarAtendimento({ bd: base.cliente, cofre, tenantId }),
    retirar: (tenantId: string) => retirarSegredos({ bd: base.cliente, cofre, tenantId }),
  };
}

const TRES = ["chatwoot_bot_token", "chatwoot_user_token", "chatwoot_bot_secret"];
const recusada = (motivo: string) => (e: unknown) => e instanceof LigacaoRecusadaError && e.motivo === motivo;
const nome = (familia: string, tenant: string) => `KAMBA_SECRET_${familia.toUpperCase()}__${tenant.replaceAll("-", "_").toUpperCase()}`;

describe("KAM-448 — ligar o atendimento de uma loja", () => {
  it("uma loja nova fica com a conta, os tres segredos do Chatwoot e a linha, e nenhum valor no resultado", async () => {
    const m = await montar();
    assert.deepEqual(await m.verificar(A), ["conta", ...TRES]);
    const r = await m.ligar(A);
    assert.equal(r.conta, "criada");
    assert.deepEqual(r.gravados, TRES);
    assert.deepEqual(await m.verificar(A), []);

    const [conta] = m.chatwoot.contas;
    const [bot] = m.chatwoot.bots;
    assert.equal(r.accountId, conta?.id);
    assert.equal(bot?.account_id, conta?.id, "um bot sem conta lia as conversas de todas");
    assert.equal(m.chatwoot.caixas[0]?.bot, bot?.id);
    assert.equal(bot?.saida, `http://hnd/hnd/callback/${A}`);
    // Cada valor na sua gaveta: trocados, liam-se bem e nenhum autenticava.
    assert.equal(m.projecto.segredos[nome("chatwoot_bot_token", A)], bot?.token);
    assert.equal(m.projecto.segredos[nome("chatwoot_bot_secret", A)], bot?.segredo);
    assert.equal(m.projecto.segredos[nome("chatwoot_user_token", A)], m.chatwoot.utilizadores[0]?.token);
    assert.deepEqual(m.base.linhas.get(A)?.slice(-2), [`chatwoot_bot_token/${A}`, `chatwoot_user_token/${A}`]);
    for (const valor of m.chatwoot.segredos()) {
      assert.ok(!JSON.stringify(r).includes(valor));
      assert.ok(!JSON.stringify([...m.base.linhas]).includes(valor), "na base só vai o nome");
    }
    assert.equal(m.base.trancas, 0);
  });

  it("correr duas vezes nao cria segunda conta nem troca segredos", async () => {
    const m = await montar();
    const antes = await m.ligar(A);
    const segredos = { ...m.projecto.segredos };
    m.projecto.escritas.length = 0;
    m.chatwoot.pedidos.length = 0;
    assert.deepEqual(await m.ligar(A), { accountId: antes.accountId, conta: "existia", gravados: [] });
    assert.deepEqual(m.projecto.segredos, segredos);
    assert.deepEqual(m.projecto.escritas, []);
    assert.ok(m.chatwoot.pedidos.every((p) => p.startsWith("GET ")), m.chatwoot.pedidos.join());
    assert.equal(m.chatwoot.contas.length, 1);
  });

  it("so repoe o segredo que falta ou que ja nao e o do Chatwoot", async () => {
    const m = await montar();
    await m.ligar(A);
    delete m.projecto.segredos[nome("chatwoot_bot_secret", A)];
    assert.deepEqual(await m.verificar(A), ["chatwoot_bot_secret"]);
    assert.deepEqual((await m.ligar(A)).gravados, ["chatwoot_bot_secret"]);
    m.projecto.segredos[nome("chatwoot_user_token", A)] = "valor-velho";
    assert.deepEqual((await m.ligar(A)).gravados, ["chatwoot_user_token"]);
    assert.equal(m.projecto.segredos[nome("chatwoot_user_token", A)], m.chatwoot.utilizadores[0]?.token);
  });

  for (const passo of ["POST /accounts", "POST /accounts/account_users", "POST /accounts/inboxes", "POST /agent_bots", "POST /accounts/inboxes/set_agent_bot", "GET /accounts/agent_bots"]) {
    it(`parada em «${passo}», a corrida seguinte acaba-a sem uma segunda conta`, async () => {
      const m = await montar();
      m.chatwoot.falhaEm = passo;
      await assert.rejects(m.ligar(A), RespostaInesperadaError);
      assert.equal(m.base.linhas.size, 0, "sem segredos não há linha");
      assert.equal(m.base.trancas, 0, "a tranca solta-se na falha");
      m.chatwoot.falhaEm = null;
      const r = await m.ligar(A);
      assert.equal(r.conta, passo === "POST /accounts" ? "criada" : "retomada");
      assert.deepEqual([m.chatwoot.contas, m.chatwoot.utilizadores, m.chatwoot.caixas, m.chatwoot.bots].map((l) => l.length), [1, 1, 1, 1]);
      assert.deepEqual(await m.verificar(A), []);
    });
  }

  it("com o cofre em baixo nao grava a linha, e diz que falhou", async () => {
    const m = await montar();
    m.projecto.emBaixo = true;
    await assert.rejects(m.ligar(A), { name: "CofreInacessivelError" });
    assert.equal(m.base.linhas.size, 0);
  });

  it("duas lojas: cada uma le os seus, e uma linha que aponta para a conta da outra recusa-se", async () => {
    const m = await montar();
    await m.ligar(A);
    const deA = { ...m.projecto.segredos };
    await m.ligar(B);
    assert.deepEqual(m.projecto.nomes(), [...nomesDaLoja(A), ...nomesDaLoja(B)].sort());
    for (const [n, v] of Object.entries(deA)) assert.equal(m.projecto.segredos[n], v, "ligar B não toca em A");
    assert.equal(new Set(Object.values(m.projecto.segredos)).size, 6, "nenhum valor repetido entre lojas");

    const [linhaA, linhaB] = [m.base.linhas.get(A)!, m.base.linhas.get(B)!];
    const com = (posicao: number) => linhaB.map((v, i) => (i === posicao ? linhaA[i] : v));
    m.projecto.escritas.length = 0;
    for (const [posicao, motivo] of [[4, "bot"], [5, "utilizador"]] as const) {
      m.base.linhas.set(B, com(posicao));
      await assert.rejects(m.ligar(B), (e: unknown) => e instanceof ContaIncoerenteError && e.motivo === motivo);
    }
    assert.deepEqual(m.projecto.escritas, [], "nada se grava com a conta de outra loja");
  });

  it("duas contas com o nome da loja nao se escolhe nenhuma", async () => {
    const m = await montar();
    await m.ligar(A);
    m.base.linhas.clear();
    m.chatwoot.contas.push({ id: 900, name: `kamba-${A}`, utilizadores: [m.chatwoot.utilizadores[0]!.id] });
    const duas = (e: unknown) => e instanceof ContaIncoerenteError && e.motivo === "duas_contas";
    await assert.rejects(m.ligar(A), duas);
    // Nem quando estão as duas sem ninguém.
    for (const id of [901, 902]) m.chatwoot.contas.push({ id, name: `kamba-${B}`, utilizadores: [] });
    await assert.rejects(m.ligar(B), duas);
  });

  it("uma loja que nao existe, encerrada ou apagada, ou com outra corrida, para antes do Chatwoot", async () => {
    const m = await montar();
    await assert.rejects(m.ligar("cccccccc-cccc-4ccc-8ccc-cccccccccccc"), recusada("loja_desconhecida"));
    m.base.lojas.set(A, { estado: "encerrado", apagada: false });
    m.base.lojas.set(B, { estado: "ativo", apagada: true });
    for (const t of [A, B]) await assert.rejects(m.ligar(t), recusada("loja_encerrada"));
    m.base.livre = false;
    await assert.rejects(m.ligar(A), recusada("outra_corrida"));
    assert.deepEqual(m.chatwoot.pedidos, []);
    assert.equal(m.base.trancas, 0);
  });
});

describe("KAM-448 — retirar os segredos de uma loja", () => {
  it("apaga os tres desta loja e so os dela, e o ligar repoe-nos", async () => {
    const m = await montar();
    await m.ligar(A);
    await m.ligar(B);
    await m.retirar(A);
    assert.deepEqual(m.projecto.nomes(), nomesDaLoja(B));
    await m.retirar(A);
    assert.deepEqual(await m.verificar(A), TRES, "a conta fica");
    assert.deepEqual(await m.ligar(A), { accountId: m.base.linhas.get(A)![2], conta: "existia", gravados: TRES });
    await apagarSegredosDoAtendimento(m.cofre, B);
    assert.deepEqual(m.projecto.nomes(), nomesDaLoja(A));
  });

  it("recusa uma loja a funcionar, e nada se apaga", async () => {
    const m = await montar();
    await m.ligar(A);
    for (const estado of ["ativo", "restrito", "suspenso"]) {
      m.base.lojas.set(A, { estado, apagada: false });
      await assert.rejects(m.retirar(A), recusada("loja_em_uso"));
    }
    assert.deepEqual(m.projecto.nomes(), nomesDaLoja(A));
    m.base.lojas.set(A, { estado: "encerrado", apagada: true });
    await m.retirar(A);
    assert.deepEqual(m.projecto.nomes(), []);
  });
});

describe("KAM-448 — o gate do atendimento na activacao", () => {
  const gate = (m: Awaited<ReturnType<typeof montar>>, ambiente: string, semCofre = false) =>
    gateDoAtendimento({ naApp: (t) => t(m.base.cliente), cofre: semCofre ? null : m.cofre, ambiente });

  it("em prod recusa enquanto falta alguma coisa, diz o que, e deixa passar a loja completa", async () => {
    const m = await montar();
    assert.deepEqual(await gate(m, "prod").avaliar(A), { faltas: ["conta", ...TRES], recusa: true });
    await m.ligar(A);
    assert.deepEqual(await gate(m, "prod").avaliar(A), { faltas: [], recusa: false });
    delete m.projecto.segredos[nome("chatwoot_bot_token", A)];
    assert.deepEqual(await gate(m, "prod").avaliar(A), { faltas: ["chatwoot_bot_token"], recusa: true });
    assert.deepEqual(await gate(m, "outro").avaliar(A), { faltas: ["chatwoot_bot_token"], recusa: true });
    for (const a of ["dev", "staging"]) assert.equal((await gate(m, a).avaliar(A)).recusa, false);
  });

  it("sem cofre, ou com ele em baixo, recusa em prod e nunca levanta", async () => {
    const m = await montar();
    await m.ligar(A);
    assert.deepEqual(await gate(m, "prod", true).avaliar(A), { faltas: ["sem_token_de_leitura"], recusa: true });
    m.projecto.emBaixo = true;
    assert.deepEqual(await gate(m, "prod").avaliar(A), { faltas: ["ilegivel"], recusa: true });
    assert.deepEqual(await gate(m, "staging").avaliar(A), { faltas: ["ilegivel"], recusa: false });
  });
});

describe("KAM-530 — desfazer o atendimento de uma loja que não abriu", () => {
  async function duas() {
    const m = await montar();
    await m.ligar(A);
    await m.ligar(B);
    const arquivo = new ArquivoDoChatwoot({ base: "http://chatwoot:3000", tokenDaPlataforma: "plataforma", buscar: m.chatwoot.buscar });
    return { ...m, desfazer: (tenantId: string) => desfazerAtendimento({ bd: m.base.cliente, cofre: m.cofre, arquivo, tenantId }) };
  }

  it("apaga a conta, os segredos e a linha dela, não toca na outra, e repete-se sem efeito", async () => {
    const m = await duas();
    await m.desfazer(A);
    await m.desfazer(A);
    assert.deepEqual(m.chatwoot.contas.map((c) => c.name), [`kamba-${B}`]);
    assert.deepEqual(m.projecto.nomes(), nomesDaLoja(B));
    assert.deepEqual([...m.base.linhas.keys()], [B]);
  });

  it("acha pelo nome a conta de uma ligação que parou antes de a guardar", async () => {
    const m = await duas();
    m.base.linhas.delete(A);
    await m.desfazer(A);
    assert.deepEqual(m.chatwoot.contas.map((c) => c.name), [`kamba-${B}`]);
  });

  it("com a linha a apontar para a conta de outra loja, recusa e não apaga nada", async () => {
    const m = await duas();
    m.base.linhas.set(A, m.base.linhas.get(B)!);
    await assert.rejects(m.desfazer(A), /conta_de_outra/);
    assert.equal(m.chatwoot.contas.length, 2);
    assert.equal(m.projecto.nomes().length, 6);
  });

  it("uma loja já aberta não se desfaz", async () => {
    const m = await duas();
    m.base.lojas.set(A, { estado: "ativo", apagada: false });
    await assert.rejects(m.desfazer(A), /loja_em_uso/);
    assert.equal(m.chatwoot.contas.length, 2);
  });
});
