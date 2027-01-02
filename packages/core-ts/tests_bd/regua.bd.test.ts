/**
 * A mensalidade contra um PostgreSQL real, com os papéis verdadeiros (KAM-058, KAM-059 e KAM-534).
 *
 * Da loja activa ao mês pago, pelas duas voltas que os serviços correm: a do `pay` (`kamba_pay`) e a da régua
 * (`kamba_batch`), com os SMS pelo carteiro verdadeiro (`kamba_app`) e um fornecedor falso, e as pessoas pela consola
 * (`kamba_breakglass`). O relógio é injectado: não se espera um mês.
 *
 * As datas são de um mês **por vir**, porque a base compara algumas com o relógio dela. Nada aqui é um dado real.
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { performance } from "node:perf_hooks";
import { after, before, beforeEach, describe, it } from "node:test";

import type pg from "pg";

import { carteiroDaMensalidade, cifraDoContacto } from "../src/avisos/index.ts";
import {
  type EntitlementDoPlano,
  INTERVALO_DA_REGUA_MS,
  MetricasDaRegua,
  VoltaDaCobranca,
  correrRegua,
  declararTransferencia,
  mensalidadeDaLoja,
  mudarPlano,
  somarDias,
} from "../src/pagamentos/index.ts";
import { DIREITOS_DO_PLANO } from "../src/provisioning/planos.ts";
import { FakeSmsProvider, SmsError } from "../src/sms/index.ts";
import { activarTenant, criarCanal, criarTenant, ligar, poolDe } from "./apoio.ts";

const BASE = 4_500_000;
const NUMERO = `+244${"923456789"}`;
const PEPPER = randomBytes(32);
const cifra = cifraDoContacto({ versions: async () => ["k1"], getRing: async () => [CHAVE, null] });
const CHAVE = randomBytes(32).toString("base64");
/** O dia 10 do mês que vem: o primeiro dia pago das lojas de ensaio. */
const HOJE = new Date();
const DIA_10 = new Date(Date.UTC(HOJE.getUTCFullYear(), HOJE.getUTCMonth() + 1, 10)).toISOString().slice(0, 10);

/** Uma hora de Luanda do dia `d`, a contar do dia 10. */
const no = (d: number, hora = 10): Date => new Date(Date.parse(`${somarDias(DIA_10, d)}T00:00:00Z`) + (hora - 1) * 3_600_000);

describe("a régua de cobrança contra a base", () => {
  let admin: pg.Client;
  let lote: pg.Client;
  let pay: pg.Client;
  let consola: pg.Client;
  let app: pg.Pool;
  let sms: FakeSmsProvider;
  let falhaDoSms: SmsError | null = null;
  let metricas: MetricasDaRegua;
  let meses: VoltaDaCobranca;

  /** Uma loja que ficou activa no dia `activa`, com o número do dono provado. */
  async function loja(activa = somarDias(DIA_10, -30), comNumero = true): Promise<string> {
    const t = await criarTenant(admin, "mensalidade");
    await activarTenant(admin, t);
    await admin.query(
      "INSERT INTO platform.tenant_state_log (tenant_id, de, para, motivo, actor, em) VALUES ($1, 'onboarding', 'ativo', 'ensaio', 'ensaio', $2)",
      [t, `${activa}T09:00:00Z`],
    );
    if (comNumero) {
      await admin.query(
        "INSERT INTO platform.owner_contacts (tenant_id, canal, endereco_enc, verificado_at) VALUES ($1, 'sms', $2, now())",
        [t, await cifra.cifrar(t, NUMERO)],
      );
    }
    return t;
  }

  const volta = async (agora: Date, paragem = true) => {
    const r = await correrRegua(lote, { agora, carteiro: carteiroDaMensalidade({ app, sms, cifra, pepper: PEPPER }), paragem, metricas });
    assert.deepEqual(r.falhas, []);
    return r;
  };
  const cobrar = async (agora: Date) => {
    const r = await meses.correr(pay, { agora, gerarId: randomUUID });
    assert.deepEqual([...r.aprovacoes.falhas, ...(r.abertura?.falhas ?? [])], []);
    return r;
  };
  /** Um dia: as duas voltas, pela ordem em que os serviços as podem correr. */
  const dia = async (d: number) => {
    await volta(no(d));
    await cobrar(no(d));
    return volta(no(d));
  };
  const uma = async (sql: string, valores: unknown[]) => (await admin.query(sql, valores)).rows[0] ?? {};
  const assinatura = (t: string) =>
    uma(
      "SELECT estado, periodo_dia, teste_ate::text, cobrar_desde::text, assistente_parado_em IS NOT NULL AS parado FROM platform.subscriptions WHERE tenant_id = $1",
      [t],
    );
  const ciclos = async (t: string) =>
    (
      await admin.query(
        "SELECT c.id::text, lower(c.periodo)::text AS inicio, c.estado, c.valor_minor::int AS valor, c.pagar_para, p.id::text AS cobranca, " +
          "(SELECT jsonb_agg(jsonb_build_array(i.tipo, i.modulo, i.valor_minor) ORDER BY i.tipo) FROM platform.billing_cycle_items i WHERE i.billing_cycle_id = c.id) AS parcelas " +
          "FROM platform.billing_cycles c LEFT JOIN platform.payment_charges p ON p.billing_cycle_id = c.id WHERE c.tenant_id = $1 ORDER BY lower(c.periodo)",
        [t],
      )
    ).rows;
  const passos = async (t: string) =>
    (
      await admin.query(
        "SELECT passo, canal, entregue_at IS NOT NULL AS chegou FROM platform.billing_dunning_steps WHERE tenant_id = $1 ORDER BY executado_at, passo",
        [t],
      )
    ).rows.map((r) => `${r.passo}:${r.canal}:${r.chegou ? "chegou" : "por entregar"}`);
  const enviados = async (t: string) =>
    (await admin.query("SELECT episodio FROM platform.owner_notices WHERE tenant_id = $1 AND gatilho = 'mensalidade' AND estado = 'entregue' ORDER BY criado_at", [t])).rows.map(
      // Sem o mês à cabeça, nem o dia do passo ou o número de decisões no fim.
      (r) => String(r.episodio).replace(/^[0-9a-f-]{36}:/, "").replace(/:[^:]*$/, ""),
    );
  const aprovar = async (t: string, cobranca: string, pessoa: string, valor = BASE) =>
    String((await consola.query("SELECT platform.mensalidade_aprovar($1, $2, $3, 'visto no extracto', $4) AS r", [t, cobranca, valor, pessoa])).rows[0]?.r);
  const acrescentar = async (t: string, modulo: string | null, valor: number | null, total: number, ate: string | null = null, motivo = "combinado com o dono") =>
    String(
      (await consola.query("SELECT platform.mensalidade_acrescentar($1, $2, $3, $4, $5, $6, 'armando') AS r", [t, modulo, valor, ate, total, motivo])).rows[0]?.r,
    );
  const ler = async (t: string) =>
    ((await consola.query("SELECT platform.mensalidades_ler() AS r")).rows[0]?.r as { lojas: Record<string, any>[] }).lojas.find((l) => l["loja"] === t);

  /** O que a loja lê no painel, como `kamba_app` e no contexto dela. */
  const pagina = async (t: string, agora: Date) => {
    const c = await app.connect();
    try {
      await c.query("BEGIN");
      await c.query("SELECT set_config('app.tenant_id', $1, true)", [t]);
      return await mensalidadeDaLoja(c, t, agora);
    } finally {
      await c.query("ROLLBACK");
      c.release();
    }
  };

  /** O dono diz que transferiu, como `kamba_app` e no contexto da loja. */
  const transferi = async (t: string, cobranca: string) => {
    const c = await app.connect();
    try {
      await c.query("BEGIN");
      await c.query("SELECT set_config('app.tenant_id', $1, true)", [t]);
      const r = await declararTransferencia(c, cobranca, "FT-2027/001");
      await c.query("COMMIT");
      return r;
    } finally {
      c.release();
    }
  };
  /** Uma pessoa procurou e não encontrou. A hora é a do ensaio, e não a da base. */
  const naoEncontrada = async (t: string, cobranca: string, agora: Date) => {
    const r = await consola.query("SELECT platform.mensalidade_nao_encontrada($1, $2, 'nada no extracto', 'armando') AS r", [t, cobranca]);
    assert.equal(r.rows[0]?.r, "mensalidade_nao_encontrada");
    await admin.query("UPDATE platform.billing_payment_claims SET recusado_at = $2 WHERE tenant_id = $1", [t, agora]);
  };

  /** Só as lojas de cada ensaio: a régua olha para todas as da base. */
  async function limpar(): Promise<void> {
    await admin.query("UPDATE platform.tenants SET estado = 'onboarding' WHERE estado IN ('ativo', 'restrito', 'suspenso')").catch(() => undefined);
    await admin.query("UPDATE platform.subscriptions SET estado = 'cancelada'");
  }

  before(async () => {
    admin = await ligar("admin");
    lote = await ligar("batch");
    pay = await ligar("pay");
    consola = await ligar("breakglass");
    app = poolDe("app", 4);
    // A conta da KAMBÁ, pela consola: uma pessoa propõe, outra confirma escrevendo o IBAN.
    const iban = "AO06004400006729503010102";
    assert.equal(
      (await consola.query("SELECT platform.mensalidade_conta_propor('BFA', 'KAMBA Lda', $1, 'armando') AS r", [iban])).rows[0]?.r,
      "conta_proposta",
    );
    const proposta = (await uma("SELECT id FROM platform.billing_account_changes WHERE estado = 'proposta'", []))["id"];
    const confirmar = async (quem: string, escrito: string) =>
      (await consola.query("SELECT platform.mensalidade_conta_confirmar($1, $2, $3) AS r", [proposta, escrito, quem])).rows[0]?.r;
    assert.equal(await confirmar("armando", iban), "conta_mesma_pessoa");
    assert.equal(await confirmar("beatriz", "AO06004000003462951810168"), "conta_nao_bate");
    assert.equal(await confirmar("beatriz", iban), "conta_confirmada");
  });

  beforeEach(async () => {
    await limpar();
    sms = new FakeSmsProvider({ pepper: PEPPER } as never);
    falhaDoSms = null;
    const mandar = sms.send.bind(sms);
    sms.send = async (...a: Parameters<typeof mandar>) => {
      if (falhaDoSms !== null) throw falhaDoSms;
      return mandar(...a);
    };
    metricas = new MetricasDaRegua();
    meses = new VoltaDaCobranca();
  });

  after(async () => {
    if (admin !== undefined) await limpar();
    await Promise.allSettled([admin?.end(), lote?.end(), pay?.end(), consola?.end(), app?.end()]);
  });

  it("da loja activa ao mês pago: 30 dias grátis, um mês com as parcelas, dois avisos, e quem paga a tempo não pára", async () => {
    const t = await loja();
    await dia(-1);
    assert.deepEqual(await assinatura(t), { estado: "ativa", periodo_dia: 10, teste_ate: DIA_10, cobrar_desde: DIA_10, parado: false });
    assert.deepEqual(await ciclos(t), [], "antes do fim do teste nao se abre mes nenhum");
    assert.deepEqual(await enviados(t), [`valor:${DIA_10}:${BASE}`], "o primeiro mes diz-se antes de comecar");
    const base = [{ tipo: "base", modulo: null, valorMinor: BigInt(BASE) }];
    assert.deepEqual(await pagina(t, no(-1)), {
      estado: "ativa", paradoEm: null, testeAte: DIA_10, emTeste: true, semTelemovel: false, proximo: { inicio: DIA_10, parcelas: base }, meses: [],
    });
    const vizinha = await loja();

    for (let i = 0; i < 3; i += 1) await dia(0);
    const [mes, ...mais] = await ciclos(t);
    assert.deepEqual(mais, []);
    assert.deepEqual([mes?.inicio, mes?.estado, mes?.valor], [DIA_10, "cobranca_emitida", BASE]);
    assert.deepEqual(mes?.parcelas, [["base", null, BASE]]);
    assert.match(String(mes?.pagar_para), /^BFA · KAMBA Lda · AO06/);
    for (let d = 1; d <= 8; d += 1) await dia(d);
    assert.deepEqual(await passos(t), ["pedido:dono:chegou", "lembrete:dono:chegou", "aviso:dono:chegou"]);
    assert.equal((await assinatura(t)).estado, "em_atraso");

    // A loja lê o dela: o que deve, para onde, e até quando, que é o que o último SMS prometeu.
    const lida = await pagina(t, no(8));
    assert.deepEqual([lida?.estado, lida?.emTeste, lida?.meses.length], ["em_atraso", false, 1]);
    const devido = lida?.meses[0];
    assert.deepEqual(
      { ...devido },
      {
        id: String(mes?.cobranca), declarada: null, referencia: String(mes?.cobranca).slice(0, 8), inicio: DIA_10, fim: somarDias(String(lida?.proximo.inicio), -1), valorMinor: BigInt(BASE), paga: false,
        pagarPara: mes?.pagar_para, parcelas: base, vista: false, ate: somarDias(DIA_10, 9), avisadoDaParagem: true,
      },
    );
    assert.notEqual((await pagina(vizinha, no(8)))?.meses[0]?.referencia, devido?.referencia);

    // Uma pessoa não chega, a mesma outra vez também não, e um valor diferente não conta.
    const c = String(mes?.cobranca);
    assert.equal(await aprovar(t, c, "armando"), "mensalidade_falta_outra");
    assert.equal(await aprovar(t, c, "armando"), "mensalidade_mesma_pessoa");
    assert.equal(await aprovar(t, c, "beatriz", BASE + 1), "mensalidade_valor_nao_bate");
    await cobrar(no(9));
    assert.equal((await ciclos(t))[0]?.estado, "cobranca_emitida");
    assert.equal((await pagina(t, no(9)))?.meses[0]?.vista, true);
    assert.equal(await aprovar(t, c, "beatriz"), "mensalidade_paga");
    // Dois processos ao mesmo tempo escrevem um pagamento.
    const outroPay = await ligar("pay");
    await Promise.all([cobrar(no(9)), new VoltaDaCobranca().correr(outroPay, { agora: no(9), gerarId: randomUUID })]);
    await outroPay.end();
    assert.equal((await ciclos(t))[0]?.estado, "paga");
    assert.deepEqual((await pagina(t, no(9)))?.meses.map((m) => [m.paga, m.inicio]), [[true, DIA_10]]);
    assert.equal((await uma("SELECT count(*)::int AS n FROM platform.payment_events WHERE charge_id = $1 AND tipo_evento = 'pagamento_confirmado'", [c])).n, 1);
    assert.equal(await aprovar(t, c, "carla"), "mensalidade_ja_paga");

    for (let d = 9; d <= 12; d += 1) await dia(d);
    assert.deepEqual(await assinatura(t), { estado: "ativa", periodo_dia: 10, teste_ate: DIA_10, cobrar_desde: DIA_10, parado: false });
    assert.equal((await passos(t)).length, 3, "quem pagou nao recebe mais nada");
    assert.equal((await uma("SELECT estado FROM platform.tenants WHERE id = $1", [t])).estado, "ativo");
  });

  it("quem não paga: o assistente pára no D+10, a loja fica como estava, e o pagamento liga-o na volta seguinte sem cobrar os dias parados", async (ctx) => {
    const t = await loja();
    const t0 = performance.now();
    for (let d = 0; d <= 10; d += 1) await dia(d);
    ctx.diagnostic(`[KAM-058] onze dias, cinco voltas por dia, contra a base: ${Math.round(performance.now() - t0)} ms`);
    assert.deepEqual(await passos(t), ["pedido:dono:chegou", "lembrete:dono:chegou", "aviso:dono:chegou", "paragem:dono:chegou"]);
    assert.equal((await assinatura(t)).parado, true);
    assert.equal((await uma("SELECT estado FROM platform.tenants WHERE id = $1", [t])).estado, "ativo", "a loja nao fica suspensa");
    assert.match(metricas.exposicao(), /dunning_step_total\{passo="paragem"\} 1/);
    assert.deepEqual(
      (await admin.query("SELECT actor_id, action, entity FROM platform.audit_log WHERE tenant_id = $1 AND action = 'batch.run'", [t])).rows,
      [{ actor_id: "kamba_batch:regua_de_cobranca", action: "batch.run", entity: "subscription" }],
    );

    // Passa o mês, e não se abre outro: a loja não está a usar o assistente.
    for (const d of [11, 30, 32, 40]) await dia(d);
    const [mes, ...mais] = await ciclos(t);
    assert.deepEqual(mais, []);
    await aprovar(t, String(mes?.cobranca), "armando");
    await aprovar(t, String(mes?.cobranca), "beatriz");
    // Às 23 h: a retoma não espera pela manhã.
    await cobrar(no(40, 23));
    const r = await volta(no(40, 23));
    assert.deepEqual(r.retomados, [t]);
    const depois = await assinatura(t);
    assert.deepEqual([depois.estado, depois.parado, depois.cobrar_desde], ["ativa", false, somarDias(DIA_10, 40)]);
    await dia(41);
    assert.equal((await ciclos(t)).length, 1, "o mes em que voltou nao se cobra");
    assert.ok(2 * INTERVALO_DA_REGUA_MS < 60_000);
  });

  it("um processo parado três dias, ou um SMS que não chega, atrasa a paragem: nunca saem dois avisos seguidos", async () => {
    const t = await loja();
    await dia(0);
    await dia(6); // parado do dia 1 ao 5
    assert.deepEqual(await passos(t), ["pedido:dono:chegou", "lembrete:dono:chegou"]);
    await dia(7);
    assert.equal((await passos(t)).length, 2, "o aviso conta quatro dias do lembrete, e nao do pedido");
    falhaDoSms = new SmsError("RATE_LIMITED", "ensaio");
    await dia(10);
    await dia(14);
    assert.deepEqual((await passos(t)).at(-1), "aviso:ops:por entregar", "sem chegar ao dono, fica para uma pessoa e a paragem espera");
    const visto = await ler(t);
    assert.equal(visto?.["cobrancas"][0].avisos[0].passo, "aviso");
    falhaDoSms = null;
    await dia(15);
    assert.deepEqual((await passos(t)).at(-1), "aviso:dono:chegou");
    await dia(17);
    assert.equal((await assinatura(t)).parado, false);
    await dia(18);
    assert.equal((await assinatura(t)).parado, true);
  });

  it("um envio de que não se sabe o fim não se repete, e sem número fica para uma pessoa, que o dá por dito", async () => {
    const incerta = await loja();
    const semNumero = await loja(undefined, false);
    falhaDoSms = new SmsError("PROVIDER_DOWN", "caiu a meio");
    await dia(0);
    falhaDoSms = null;
    for (let i = 0; i < 3; i += 1) await dia(1);
    assert.deepEqual(await enviados(incerta), []);
    for (const t of [incerta, semNumero]) {
      const passo = (await ler(t))?.["cobrancas"][0].avisos[0];
      assert.equal(passo.passo, "pedido");
      assert.equal(
        (await consola.query("SELECT platform.mensalidade_avisado($1, $2, 'disse-lhe por telefone', 'armando') AS r", [t, passo.id])).rows[0]?.r,
        "mensalidade_avisado",
      );
      assert.deepEqual(await passos(t), ["pedido:ops:chegou"]);
    }
  });

  it("ninguém pára por falha nossa: com o pay parado, com uma aprovação a meio, ou com a flag da paragem desligada", async () => {
    const t = await loja();
    for (let d = 0; d <= 9; d += 1) await dia(d);
    const adiada = async (agora: Date) => (await volta(agora)).adiadas.length;
    assert.equal(await adiada(no(10)), 1, "o pay nao corre desde ontem");
    await cobrar(no(10));
    assert.deepEqual((await volta(no(10), false)).passos, []);
    const c = String((await ciclos(t))[0]?.cobranca);
    await aprovar(t, c, "armando");
    await cobrar(no(10));
    assert.equal(await adiada(no(10)), 1, "ha uma aprovacao a meio");
    assert.match(metricas.exposicao(), /mensalidade_paragens_adiadas 1/);
    assert.equal((await assinatura(t)).parado, false);
  });

  it("quem diz que já transferiu não pára nem recebe avisos enquanto ninguém lhe responde (KAM-605)", async () => {
    const t = await loja();
    for (const d of [0, 3, 7, 8]) await dia(d);
    const c = String((await ciclos(t))[0]?.cobranca);
    assert.equal(await transferi(t, c), "declarada");
    const antes = sms.enviados.length;
    for (const d of [10, 14, 25]) await dia(d);
    assert.deepEqual([(await assinatura(t)).parado, sms.enviados.length], [false, antes]);
    const lida = (await pagina(t, no(25)))?.meses[0]?.declarada;
    assert.deepEqual([lida?.referencia, lida?.recusada, lida?.segura], ["FT-2027/001", false, true]);

    // Não se encontrou: o dono lê o último aviso outra vez, com dias para pagar, e só depois pára.
    await naoEncontrada(t, c, no(26));
    assert.deepEqual([(await pagina(t, no(26)))?.meses[0]?.declarada?.recusada, (await pagina(t, no(26)))?.meses[0]?.ate], [true, null]);
    await dia(27);
    assert.deepEqual([(await assinatura(t)).parado, sms.enviados.length - antes], [false, 1]);
    assert.equal((await pagina(t, no(27)))?.meses[0]?.ate, somarDias(DIA_10, 29));
    await dia(29);
    assert.equal((await assinatura(t)).parado, false);
    await dia(30);
    assert.equal((await assinatura(t)).parado, true);
    assert.equal(sms.enviados.length - antes, 2, "o aviso repetido, e o que diz que parou");
  });

  it("não encontrada um dia depois do último aviso: também se avisa outra vez antes de parar (KAM-605)", async () => {
    const t = await loja();
    for (const d of [0, 3, 7]) await dia(d);
    const c = String((await ciclos(t))[0]?.cobranca);
    await transferi(t, c);
    await naoEncontrada(t, c, no(8));
    for (const d of [8, 9, 10, 12]) await dia(d);
    assert.equal((await assinatura(t)).parado, false, "o aviso repetido saiu no dia 10");
    await dia(13);
    assert.equal((await assinatura(t)).parado, true);
  });

  it("uma declaração feita a meio da volta segura a paragem das lojas que faltam (KAM-605)", async () => {
    const [primeira, segunda] = [await loja(), await loja()].sort() as [string, string];
    for (const d of [0, 3, 7]) await dia(d);
    await cobrar(no(10));
    const c = String((await ciclos(segunda))[0]?.cobranca);
    const mandar = sms.send.bind(sms);
    let disse = false;
    sms.send = async (...a: Parameters<typeof mandar>) => {
      if (!disse) {
        disse = true;
        await transferi(segunda, c);
      }
      return mandar(...a);
    };
    await volta(no(10));
    assert.deepEqual([(await assinatura(primeira)).parado, (await assinatura(segunda)).parado], [true, false]);
  });

  it("uma declaração a meio da volta também cala o último aviso (KAM-605)", async () => {
    const [primeira, segunda] = [await loja(), await loja()].sort() as [string, string];
    for (const d of [0, 3]) await dia(d);
    await cobrar(no(7));
    const c = String((await ciclos(segunda))[0]?.cobranca);
    const mandar = sms.send.bind(sms);
    let disse = false;
    sms.send = async (...a: Parameters<typeof mandar>) => {
      if (!disse) {
        disse = true;
        await transferi(segunda, c);
      }
      return mandar(...a);
    };
    await volta(no(7));
    assert.deepEqual([(await passos(primeira)).length, (await passos(segunda)).length], [3, 2]);
  });

  it("sem a flag da paragem nenhum aviso a promete; ligada semanas depois, avisa-se primeiro", async () => {
    const t = await loja();
    const diaSemParagem = async (d: number) => {
      await volta(no(d), false);
      await cobrar(no(d));
      await volta(no(d), false);
    };
    for (const d of [0, 3, 7, 10, 20]) await diaSemParagem(d);
    assert.deepEqual(await passos(t), ["pedido:dono:chegou", "lembrete:dono:chegou"]);
    assert.doesNotMatch(JSON.stringify(sms.enviados), /deixa de responder|ninguem responde/);
    assert.equal((await pagina(t, no(20)))?.meses[0]?.avisadoDaParagem, false);
    for (const d of [21, 22, 23]) await dia(d);
    assert.deepEqual([(await passos(t)).at(-1), (await assinatura(t)).parado], ["aviso:dono:chegou", false]);
    await dia(24);
    assert.equal((await assinatura(t)).parado, true);
  });

  it("um aviso cujo dia passou com a loja suspensa já não vale: quando ela volta, avisa-se outra vez", async () => {
    const t = await loja();
    for (const d of [0, 3, 7]) await dia(d);
    await admin.query("UPDATE platform.tenants SET estado = 'suspenso' WHERE id = $1", [t]);
    await dia(8);
    await admin.query("UPDATE platform.tenants SET estado = 'ativo' WHERE id = $1", [t]);
    const antes = sms.enviados.length;
    await dia(25);
    assert.deepEqual([(await assinatura(t)).parado, sms.enviados.length - antes], [false, 1]);
    assert.deepEqual((await passos(t)).filter((x) => x.startsWith("aviso")), ["aviso:dono:chegou"]);
    await dia(27);
    assert.equal((await assinatura(t)).parado, false);
    await dia(28);
    assert.equal((await assinatura(t)).parado, true);
  });

  it("uma aprovação feita a meio da volta segura a paragem das lojas que faltam", async () => {
    const lojas = [await loja(), await loja()].sort();
    for (const d of [0, 3, 7]) await dia(d);
    await cobrar(no(10));
    const [primeira, segunda] = lojas as [string, string];
    const c = String((await ciclos(segunda))[0]?.cobranca);
    const mandar = sms.send.bind(sms);
    let aprovou = false;
    sms.send = async (...a: Parameters<typeof mandar>) => {
      if (!aprovou) {
        aprovou = true;
        await aprovar(segunda, c, "armando");
        await aprovar(segunda, c, "beatriz");
      }
      return mandar(...a);
    };
    await volta(no(10));
    assert.deepEqual([(await assinatura(primeira)).parado, (await assinatura(segunda)).parado], [true, false]);
  });

  it("o prazo dito é a véspera: quem paga no dia que o SMS dá ainda não parou", async () => {
    const t = await loja();
    for (const d of [0, 3]) await dia(d);
    const [ano, mes, ultimo] = somarDias(DIA_10, 9).split("-");
    assert.match(JSON.stringify(sms.enviados.at(-1)), new RegExp(`Pague ate ${ultimo}/${mes}`), ano);
    await dia(7);
    await dia(9);
    assert.equal((await assinatura(t)).parado, false);
  });

  it("uma loja que já passou do teste quando a cobrança se liga só paga do mês seguinte", async () => {
    const t = await loja(somarDias(DIA_10, -100));
    await dia(5);
    assert.equal((await assinatura(t)).cobrar_desde, somarDias(DIA_10, 5));
    assert.deepEqual(await ciclos(t), []);
  });

  it("nas horas de silêncio nada sai e ninguém pára", async () => {
    const t = await loja();
    await cobrar(no(0, 21));
    await volta(no(0, 21));
    await volta(no(1, 7));
    assert.deepEqual(await passos(t), []);
    await volta(no(1, 8));
    assert.deepEqual(await passos(t), []);
    await cobrar(no(1, 8));
    // A assinatura nasceu na volta das 21 h, e o mes abre na abertura seguinte.
    await cobrar(no(1, 9));
    await volta(no(1, 9));
    assert.deepEqual(await passos(t), ["pedido:dono:chegou"]);
  });

  it("o teste que acaba a 28, 29, 30 ou 31, e em Fevereiro: ninguém paga dias dele, nem um dia a mais", async () => {
    const casos: [string, string, number, string][] = [
      ["2027-02-26", "2027-03-28", 28, "2027-03-28"],
      ["2027-02-27", "2027-03-29", 28, "2027-04-28"],
      ["2027-02-28", "2027-03-30", 28, "2027-04-28"],
      ["2027-03-01", "2027-03-31", 28, "2027-04-28"],
      ["2027-01-15", "2027-02-14", 14, "2027-02-14"],
      ["2027-01-30", "2027-03-01", 1, "2027-03-01"],
    ];
    for (const [activa, fim, diaDoMes, primeiro] of casos) {
      await limpar();
      const t = await loja(activa);
      const as = (data: string) => new Date(`${data}T09:00:00Z`);
      await volta(as(activa));
      const s = await assinatura(t);
      assert.deepEqual([s.teste_ate, s.periodo_dia], [fim, diaDoMes], activa);
      for (const [data, n] of [[somarDias(primeiro, -1), 0], [primeiro, 1], [somarDias(primeiro, 1), 1]] as const) {
        await new VoltaDaCobranca().correr(pay, { agora: as(data), gerarId: randomUUID });
        assert.equal((await ciclos(t)).length, n, `${activa} a ${data}`);
      }
      assert.equal((await ciclos(t))[0]?.inicio, primeiro);
    }
  });

  it("um acordo soma-se à base, conta do mês seguinte e avisa-se antes; o de outra loja não se mistura", async () => {
    const t = await loja();
    const outra = await loja();
    await dia(0);
    // O relógio da consola é o da base, e o mês seguinte dela é o primeiro: as decisões entram antes de ele abrir.
    assert.equal(await acrescentar(t, null, 500_000, BASE + 50_000), "mensalidade_total_nao_bate");
    assert.equal((await uma("SELECT count(*)::int AS n FROM platform.subscription_items WHERE tenant_id = $1", [t])).n, 0);
    assert.equal(await acrescentar(t, null, 0, BASE), "mensalidade_so_para_cima");
    assert.equal(await acrescentar(t, null, -100, BASE - 100), "mensalidade_so_para_cima");
    await assert.rejects(() => acrescentar(t, null, 500_000, BASE + 500_000, null, "eh"), /o motivo leva 5 a 300/);
    await assert.rejects(
      () => consola.query("SELECT platform.mensalidade_acrescentar($1, NULL, 500000, NULL, 5000000, 'sem ninguem a assinar', NULL)", [t]),
      /tem de ter identidade/,
    );
    assert.equal(await acrescentar(t, null, 500_000, BASE + 500_000), "mensalidade_acordo");
    assert.deepEqual((await ciclos(t))[0]?.valor, BASE, "o mes aberto nao muda");
    await dia(1);
    assert.ok((await enviados(t)).includes(`valor:${somarMes(DIA_10)}:${BASE + 500_000}`));
    // Tirado e reposto igual, o dono lê os três valores: o último SMS é sempre o que vai pagar.
    const item = (await ler(t))?.["itens"][0].id;
    await consola.query("SELECT platform.mensalidade_acabar($1, $2, 'engano da nossa parte', 'armando')", [t, item]);
    await dia(1);
    assert.equal(await acrescentar(t, null, 500_000, BASE + 500_000), "mensalidade_acordo");
    await dia(1);
    assert.deepEqual((await enviados(t)).filter((x) => x.startsWith("valor:")).map((x) => x.split(":")[2]).slice(-3), [
      String(BASE + 500_000), String(BASE), String(BASE + 500_000),
    ]);
    // Um segundo acordo substitui o primeiro.
    assert.equal(await acrescentar(t, null, 700_000, BASE + 700_000, somarMes(somarMes(DIA_10))), "mensalidade_acordo");
    await dia(2);
    for (const quem of ["armando", "beatriz"]) for (const x of [t, outra]) await aprovar(x, String((await ciclos(x))[0]?.cobranca), quem);
    await cobrar(no(3));
    const seguinte = new Date(`${somarMes(DIA_10)}T09:00:00Z`);
    await new VoltaDaCobranca().correr(pay, { agora: seguinte, gerarId: randomUUID });
    assert.deepEqual((await ciclos(t))[1]?.parcelas, [["acordo", null, 700_000], ["base", null, BASE]]);
    assert.equal((await ciclos(t))[1]?.valor, BASE + 700_000);
    assert.equal((await ciclos(outra))[1]?.valor, BASE);
    // O acordo acaba na data combinada.
    await new VoltaDaCobranca().correr(pay, { agora: new Date(`${somarMes(somarMes(DIA_10))}T09:00:00Z`), gerarId: randomUUID });
    assert.equal((await ciclos(t))[2]?.valor, BASE);

    // A loja lê o que é seu, e não escreve nada.
    const ligacao = await app.connect();
    try {
      await ligacao.query("BEGIN");
      await ligacao.query("SELECT set_config('app.tenant_id', $1, true)", [outra]);
      assert.equal((await ligacao.query("SELECT 1 FROM platform.subscription_items")).rows.length, 0);
      assert.equal((await ligacao.query("SELECT 1 FROM platform.billing_cycle_items WHERE tenant_id = $1", [t])).rows.length, 0);
      await assert.rejects(
        () => ligacao.query("INSERT INTO platform.subscription_items (tenant_id, tipo, valor_minor, valido_de, motivo, criado_por) VALUES ($1, 'acordo', 1, now(), 'porque sim', 'dono')", [outra]),
        /permission denied/,
      );
    } finally {
      await ligacao.query("ROLLBACK");
      ligacao.release();
    }
  });

  it("KAM-439: quem passa a ter assinatura fica com os limites do plano pago, uma vez, e o que é da loja fica", async () => {
    const limites = async (t: string) =>
      uma("SELECT t.plano, e.limites, (SELECT count(*)::int FROM platform.audit_log a WHERE a.tenant_id = t.id AND a.action = 'price.update' AND a.entity = 'tenants') AS rasto FROM platform.tenants t JOIN platform.entitlements e ON e.tenant_id = t.id AND e.modulo = 'vendedor' WHERE t.id = $1", [t]);
    const com = async (plano: string, ativo = true) => {
      const t = await loja();
      await admin.query("UPDATE platform.tenants SET plano = $2 WHERE id = $1", [t, plano]);
      await admin.query("INSERT INTO platform.entitlements (tenant_id, modulo, ativo, limites) VALUES ($1, 'vendedor', $2, $3)", [t, ativo, { manual_max_minor: 5_000_000, prazo_reclamacao_dias: 7 }]);
      return t;
    };
    const [paga, deOutroPlano, semVenda] = [await com("free"), await com("catalogo"), await com("free", false)];
    await volta(no(-1));
    await volta(no(0));
    assert.deepEqual(await limites(paga), { plano: "vendedor", limites: { ...DIREITOS_DO_PLANO["vendedor"]!["vendedor"], prazo_reclamacao_dias: 7 }, rasto: 1 });
    for (const [t, plano] of [[deOutroPlano, "catalogo"], [semVenda, "free"]] as const) {
      assert.deepEqual(await limites(t), { plano, limites: { manual_max_minor: 5_000_000, prazo_reclamacao_dias: 7 }, rasto: 0 });
    }
  });

  it("um módulo só se liga com preço decidido, paga-se do mês seguinte, aguenta uma mudança de plano e desliga-se quando acaba", async () => {
    const t = await loja();
    await dia(0);
    const modulo = `ensaio${randomBytes(4).toString("hex")}`;
    assert.equal(await acrescentar(t, "servicos", null, BASE), "mensalidade_modulo_fechado");
    assert.equal(await acrescentar(t, modulo, null, BASE), "mensalidade_modulo_sem_preco");
    await admin.query("SELECT set_config('app.actor_id', 'ensaio', false)");
    await admin.query("INSERT INTO platform.price_book (plano, valor_minor, valido_de) VALUES ($1, 1000000, '2026-01-01')", [`modulo_${modulo}`]);
    assert.equal(await acrescentar(t, modulo, null, BASE + 1_000_000), "mensalidade_modulo");
    assert.equal(await acrescentar(t, modulo, null, BASE + 1_000_000), "mensalidade_modulo_ja_ligado");
    const ligado = async () => (await uma("SELECT ativo FROM platform.entitlements WHERE tenant_id = $1 AND modulo = $2", [t, modulo])).ativo;
    assert.equal(await ligado(), true);
    const plano: EntitlementDoPlano[] = [{ modulo: "vendedor", ativo: true, limites: {} }];
    await mudarPlano(lote, t, "vendedor", plano);
    assert.equal(await ligado(), true, "a mudanca de plano nao desliga o que se paga a parte");
    const seguinte = new Date(`${somarMes(DIA_10)}T09:00:00Z`);
    await new VoltaDaCobranca().correr(pay, { agora: seguinte, gerarId: randomUUID });
    assert.deepEqual((await ciclos(t))[1]?.parcelas, [["base", null, BASE], ["modulo", modulo, 1_000_000]]);
    const item = (await ler(t))?.["itens"][0].id;
    assert.equal(
      (await consola.query("SELECT platform.mensalidade_acabar($1, $2, 'o dono ja nao quer', 'armando') AS r", [t, item])).rows[0]?.r,
      "mensalidade_acabada",
    );
    const fim = (await uma("SELECT valido_ate::text AS ate FROM platform.subscription_items WHERE id = $1", [item])).ate as string;
    await volta(new Date(`${somarDias(fim, -1)}T09:00:00Z`));
    assert.equal(await ligado(), true);
    await volta(new Date(`${fim}T09:00:00Z`));
    assert.equal(await ligado(), false);
  });

  it("a base sobe para todas no mês seguinte, e sem preço não se abre mês nenhum", async () => {
    const t = await loja();
    await admin.query("SELECT set_config('app.actor_id', 'ensaio', false)");
    const novo = await uma("INSERT INTO platform.price_book (plano, valor_minor, valido_de) VALUES ('vendedor', 5000000, $1) RETURNING id", [somarDias(DIA_10, 5)]);
    try {
      await dia(0);
      assert.equal((await ciclos(t))[0]?.valor, BASE);
      await dia(1);
      assert.ok((await enviados(t)).includes(`valor:${somarMes(DIA_10)}:5000000`));
      await admin.query("UPDATE platform.subscriptions SET plano = 'nao_existe' WHERE tenant_id = $1", [t]);
      const r = await new VoltaDaCobranca().correr(pay, { agora: new Date(`${somarMes(DIA_10)}T09:00:00Z`), gerarId: randomUUID });
      assert.equal(r.abertura?.semPreco.length, 1);
      assert.equal((await ciclos(t)).length, 1);
    } finally {
      await admin.query("DELETE FROM platform.price_book WHERE id = $1", [novo["id"]]);
    }
  });

  it("a suspensão do Trust & Safety manda: não se cobra nem se avisa, e pagar não a levanta", async () => {
    const t = await loja();
    await dia(0);
    const c = String((await ciclos(t))[0]?.cobranca);
    await admin.query("UPDATE platform.tenants SET estado = 'suspenso' WHERE id = $1", [t]);
    for (const d of [3, 7, 10]) await dia(d);
    assert.deepEqual(await passos(t), ["pedido:dono:chegou"]);
    assert.equal((await assinatura(t)).estado, "suspensa");
    await aprovar(t, c, "armando");
    await aprovar(t, c, "beatriz");
    await dia(11);
    assert.equal((await ciclos(t))[0]?.estado, "paga");
    assert.equal((await uma("SELECT estado FROM platform.tenants WHERE id = $1", [t])).estado, "suspenso");
    await admin.query("UPDATE platform.tenants SET estado = 'ativo' WHERE id = $1", [t]);
    await dia(40);
    const s = await assinatura(t);
    assert.deepEqual([s.estado, s.cobrar_desde], ["ativa", somarDias(DIA_10, 40)]);
    assert.equal((await ciclos(t)).length, 1, "nao se cobra o mes em que esteve suspensa");
  });

  it("dois processos ao mesmo tempo dão um mês, uma cobrança e um aviso", async () => {
    const t = await loja();
    await volta(no(-1));
    const outroLote = await ligar("batch");
    const outroPay = await ligar("pay");
    const carteiro = carteiroDaMensalidade({ app, sms, cifra, pepper: PEPPER });
    try {
      await Promise.all([
        cobrar(no(0)),
        new VoltaDaCobranca().correr(outroPay, { agora: no(0), gerarId: randomUUID }),
      ]);
      const antes = sms.enviados.length;
      await Promise.all([volta(no(0)), correrRegua(outroLote, { agora: no(0), carteiro, paragem: true })]);
      assert.equal((await ciclos(t)).length, 1);
      assert.equal((await passos(t)).length, 1);
      assert.equal(sms.enviados.length - antes, 1);
    } finally {
      await outroLote.end();
      await outroPay.end();
    }
  });

  it("a loja cujo número só vive na plataforma lê que ninguém vai responder", async () => {
    const t = await loja();
    const canal = await criarCanal(admin, t);
    await admin.query("UPDATE platform.tenant_channels SET channel_mode = 'cloud_only' WHERE id = $1", [canal.id]);
    for (let d = 0; d <= 7; d += 1) await dia(d);
    assert.match(JSON.stringify(sms.enviados.at(-1)), /ninguem responde/);
  });

  it("vinte lojas pagas voltam numa volta, e as duas voltas cabem no minuto", async (ctx) => {
    const lojas: string[] = [];
    for (let i = 0; i < 20; i += 1) lojas.push(await loja());
    for (const d of [0, 3, 7, 10]) await dia(d);
    for (const t of lojas) {
      assert.equal((await assinatura(t)).parado, true);
      const c = String((await ciclos(t))[0]?.cobranca);
      await aprovar(t, c, "armando");
      await aprovar(t, c, "beatriz");
    }
    const t0 = performance.now();
    await cobrar(no(11));
    const r = await volta(no(11));
    const ms = performance.now() - t0;
    ctx.diagnostic(`[KAM-058] reposicao: vinte tenants numa volta de ${Math.round(ms)} ms (intervalo ${INTERVALO_DA_REGUA_MS} ms)`);
    assert.equal(r.retomados.length, 20);
    assert.ok(ms + 2 * INTERVALO_DA_REGUA_MS <= 60_000, `${ms} ms`);
  });
});

function somarMes(data: string): string {
  const d = new Date(`${data}T00:00:00Z`);
  d.setUTCMonth(d.getUTCMonth() + 1);
  return d.toISOString().slice(0, 10);
}
