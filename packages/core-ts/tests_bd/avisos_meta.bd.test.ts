/**
 * Os avisos da Meta contra um PostgreSQL real (KAM-441): do corpo do *webhook* ao estado do canal, ao que o envio deixa
 * sair e ao evento que avisa o dono. A leitura e a regra das datas medem-se em `tests/avisos_meta.test.ts`.
 *
 * Um caso por linha das sete classes do ticket, e os dois que ele nomeia: «número restringido não envia o proibido» e
 * «desligado e religado».
 */

import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { after, before, beforeEach, describe, it } from "node:test";

import type pg from "pg";

import {
  AvisosDaMeta,
  type AvisoDaMeta,
  type CanalDaMeta,
  MetricasDosAvisosDaMeta,
  SQL_CANAIS_COM_AVISO,
  avisoDoNumero,
  avisosDaBase,
  eDeGestao,
  estadoPelosAvisos,
} from "../src/avisos_meta/index.ts";
import { explodir } from "../src/entrada/explosao.ts";
import { SQL_RELIGAR_CANAL } from "../src/onboarding/consultas.ts";
import { decidir } from "../src/outbound/decisao.ts";
import { comTenant } from "../src/tenant_guard/index.ts";
import { activarTenant, apagarTenant, criarCanal, criarTenant, ligar } from "./apoio.ts";

const H = 3_600_000;
const T0 = new Date("2026-12-27T12:00:00.000Z");
const s = (d: Date): number => Math.floor(d.getTime() / 1000);

describe("os avisos da Meta contra a base", () => {
  let admin: pg.Client;
  let app: pg.Client;
  let app2: pg.Client;
  let resolvedor: pg.Client;
  let loja = "";
  let outra = "";
  let canal: CanalDaMeta & { waba: string };
  let vizinho: CanalDaMeta & { waba: string };
  let agora = T0;
  let metricas: MetricasDosAvisosDaMeta;
  let invalidados: string[];

  const montar = (bd = app, falhar?: RegExp): AvisosDaMeta =>
    new AvisosDaMeta({
      resolvedor,
      naLoja: (t, trabalho) =>
        comTenant(bd, t, () =>
          trabalho({
            query: async (sql: string, v?: readonly unknown[]) => {
              if (falhar?.test(sql) === true) throw new Error("a base caiu");
              return bd.query(sql, v as unknown[]);
            },
          } as never),
        ),
      invalidar: (id) => void invalidados.push(id),
      metricas,
      agora: () => agora,
    });

  /** O aviso como a entrada o explode do corpo da Meta. */
  function aviso(field: string, value: unknown, em = agora, waba = canal.waba): AvisoDaMeta {
    const corpo = { object: "whatsapp_business_account", entry: [{ id: waba, time: s(em), changes: [{ field, value }] }] };
    const [e] = explodir(corpo, "a".repeat(64)).eventos;
    assert.ok(e?.gestao !== undefined && eDeGestao(e.kind));
    return JSON.parse(JSON.stringify({ kind: e.kind, eventKey: e.eventKey, recebidoEm: new Date(Math.max(agora.getTime(), em.getTime())).toISOString(), gestao: e.gestao })) as AvisoDaMeta;
  }
  const conta = (value: object, em?: Date): AvisoDaMeta => aviso("account_update", value, em);
  const restricao = (tipo: string, ate: Date | null, em?: Date): AvisoDaMeta =>
    conta({ event: "ACCOUNT_RESTRICTION", restriction_info: [{ restriction_type: tipo, ...(ate === null ? {} : { expiration: s(ate) }) }] }, em);
  const INICIAR = "RESTRICTED_BIZ_INITIATED_MESSAGING";
  const RESPONDER = "RESTRICTED_CUSTOMER_INITIATED_MESSAGING";
  const banir = (estado: string, em?: Date): AvisoDaMeta => conta({ event: "DISABLED_UPDATE", ban_info: { waba_ban_state: estado } }, em);

  const linha = async (id = canal.channelId) =>
    (await admin.query("SELECT estado, motivo_restricao, quality_rating, messaging_limit, avisos_meta FROM platform.tenant_channels WHERE id = $1", [id])).rows[0];
  const estado = async (id?: string): Promise<string> => {
    const l = await linha(id);
    return l.motivo_restricao === null ? l.estado : `${l.estado}/${l.motivo_restricao}`;
  };
  const eventos = async (tenant = loja): Promise<string[]> =>
    (await admin.query("SELECT envelope -> 'payload' ->> 'motivo' AS m FROM platform.events_outbox WHERE tenant_id = $1 AND tipo = 'channel.updated' ORDER BY id", [tenant])).rows.map((r) => r.m);
  const registos = async (tenant = loja): Promise<number> =>
    Number((await admin.query("SELECT count(*) AS n FROM platform.channel_quality_log WHERE tenant_id = $1", [tenant])).rows[0].n);

  /** O que o envio deixa sair agora, pela porta que o `Saida` lê. */
  async function sai(): Promise<{ resposta: boolean; template: boolean }> {
    const lido = await comTenant(app, loja, () => estadoPelosAvisos(app, () => agora)(loja, canal.phoneNumberId));
    assert.ok(lido !== null);
    const aberta = { expiraEm: new Date(agora.getTime() + H) };
    const template = { name: "aviso", lang: "pt_PT", category: "utility", status: "approved", quality: null, bloqueadoEm: null } as const;
    return {
      resposta: decidir({ tipo: "texto", texto: "x" }, aberta, agora, null, lido).enviar,
      template: decidir({ tipo: "template", nome: "aviso", idioma: "pt_PT", parametros: [] }, aberta, agora, template, lido).enviar,
    };
  }

  before(async () => {
    [admin, app, app2, resolvedor] = await Promise.all([ligar("admin"), ligar("app"), ligar("app"), ligar("resolver")]);
  });
  after(async () => {
    for (const c of [admin, app, app2, resolvedor]) await c.end();
  });

  beforeEach(async () => {
    if (loja !== "") for (const t of [loja, outra]) await apagarTenant(admin, t);
    agora = T0;
    metricas = new MetricasDosAvisosDaMeta();
    invalidados = [];
    loja = await criarTenant(admin, `meta-a ${randomUUID()}`);
    outra = await criarTenant(admin, `meta-b ${randomUUID()}`);
    // Uma loja que já vende: numa por abrir, religar deixa o canal `pendente` até à activação (KAM-543).
    await activarTenant(admin, loja);
    const novo = async (tenantId: string) => {
      const c = await criarCanal(admin, tenantId);
      const waba = `W${randomUUID().slice(0, 18)}`;
      await admin.query("UPDATE platform.tenant_channels SET waba_id = $2, estado = 'ativo' WHERE id = $1", [c.id, waba]);
      return { tenantId, channelId: c.id, phoneNumberId: c.phoneNumberId, waba };
    };
    canal = await novo(loja);
    vizinho = await novo(outra);
  });

  it("feliz: a qualidade desce para vermelho, o canal fica restrito, o dono é avisado; ao subir, volta", async () => {
    const a = montar();
    await a.volta(async (c) => (c.channelId === canal.channelId ? "RED" : "GREEN"));
    assert.equal(await estado(), "restrito/quality");
    assert.deepEqual(await sai(), { resposta: true, template: false });
    assert.deepEqual(await eventos(), ["quality"]);
    assert.ok(invalidados.includes(canal.channelId));
    // A mesma leitura outra vez não regista nem avisa.
    const n = await registos();
    await a.volta(async () => "RED");
    assert.equal(await registos(), n);
    // «Ainda não há» não é uma subida.
    for (const v of ["NA", "UNKNOWN", null]) await a.volta(async () => v);
    assert.equal(await estado(), "restrito/quality");
    agora = new Date(T0.getTime() + H);
    await a.volta(async () => "GREEN");
    assert.equal(await estado(), "ativo");
    assert.deepEqual(await eventos(), ["quality", "quality"]);
  });

  it("validação: um aviso de uma conta que não é nossa ignora-se e conta-se", async () => {
    assert.deepEqual(await montar().tratar(aviso("account_update", { event: "PARTNER_REMOVED" }, T0, "W-de-outros")), ["sem_canal"]);
    assert.equal(metricas.avisos("account_update", "sem_canal"), 1);
    assert.equal(await estado(), "ativo");
    assert.equal(await registos(), 0);
  });

  it("o aviso de uma loja não toca na outra", async () => {
    assert.deepEqual(await montar().tratar(banir("DISABLE")), ["aplicado"]);
    assert.equal(await estado(), "desligado");
    assert.equal(await estado(vizinho.channelId), "ativo");
    assert.equal(await registos(outra), 0);
    assert.deepEqual(await eventos(outra), []);
  });

  for (const [classe, onde] of [["timeout", /FOR UPDATE/], ["transitória", /channel_quality_log/], ["parcial, antes do aviso", /evt_emitir/]] as const) {
    it(`${classe}: uma falha a meio não deixa nada, e a repetição faz tudo uma vez`, async () => {
      const r = restricao(INICIAR, new Date(T0.getTime() + 24 * H));
      await assert.rejects(montar(app, onde).tratar(r), /a base caiu/);
      assert.equal(await estado(), "ativo");
      assert.equal(await registos(), 0);
      assert.deepEqual(await eventos(), []);
      assert.deepEqual(await montar().tratar(r), ["aplicado"]);
      assert.equal(await estado(), "restrito/policy");
      assert.deepEqual(await eventos(), ["policy"]);
    });
  }

  it("parcial: com o estado gravado, a repetição não repete nada, e o evento está à espera de sair", async () => {
    const r = restricao(INICIAR, null);
    await montar().tratar(r);
    assert.deepEqual(await montar().tratar(r), ["repetido"]);
    assert.equal(await registos(), 1);
    assert.deepEqual(await eventos(), ["policy"]);
  });

  it("permanente: um evento que não se conhece fica registado e não muda nada", async () => {
    assert.deepEqual(await montar().tratar(conta({ event: "ALGO_QUE_A_META_INVENTOU" })), ["registado"]);
    assert.deepEqual(await montar().tratar(conta({ sem: "forma" })), ["registado"]);
    assert.equal(await estado(), "ativo");
    assert.equal(await registos(), 2);
    assert.deepEqual(await eventos(), []);
  });

  it("concorrente: desactivada e reposta trocadas, vale a data do evento", async () => {
    const a = montar();
    await a.tratar(banir("REINSTATE", new Date(T0.getTime() + H)));
    assert.deepEqual(await a.tratar(banir("DISABLE", T0)), ["atrasado"]);
    assert.equal(await estado(), "ativo");
  });

  it("concorrente: os dois ao mesmo tempo, em ligações diferentes, acabam no mais recente", async () => {
    for (let i = 0; i < 6; i += 1) {
      const base = T0.getTime() + i * 10 * H;
      const dois = [montar(app).tratar(banir("DISABLE", new Date(base))), montar(app2).tratar(banir("REINSTATE", new Date(base + H)))];
      await Promise.all(dois);
      assert.equal(await estado(), "ativo", `volta ${i}`);
    }
  });

  it("**número restringido não envia o proibido**, e volta sozinho à hora que a Meta disse", async () => {
    const a = montar();
    await a.tratar(restricao(INICIAR, new Date(T0.getTime() + 24 * H)));
    assert.deepEqual(await sai(), { resposta: true, template: false });
    agora = new Date(T0.getTime() + 24 * H);
    // Sem esperar pela volta da hora.
    assert.deepEqual(await sai(), { resposta: true, template: true });
    assert.equal(await estado(), "restrito/policy");
    await a.volta(async () => null);
    assert.equal(await estado(), "ativo");
    assert.deepEqual(await eventos(), ["policy", "policy"]);
    assert.deepEqual(await montar().tratar(restricao(INICIAR, null, new Date(T0.getTime() - H))), ["atrasado"]);
  });

  it("impedido de responder: nada sai, nem a resposta", async () => {
    await montar().tratar(restricao(RESPONDER, new Date(T0.getTime() + H)));
    assert.deepEqual(await sai(), { resposta: false, template: false });
    agora = new Date(T0.getTime() + H);
    assert.deepEqual(await sai(), { resposta: true, template: true });
  });

  it("**desligado e religado**: pela Meta, e pelo dono", async () => {
    const a = montar();
    await a.tratar(conta({ event: "ACCOUNT_OFFBOARDED" }));
    assert.equal(await estado(), "desligado");
    assert.deepEqual(await sai(), { resposta: false, template: false });
    await a.tratar(conta({ event: "ACCOUNT_RECONNECTED" }, new Date(T0.getTime() + H)));
    assert.equal(await estado(), "ativo");
    assert.deepEqual(await sai(), { resposta: true, template: true });

    await a.tratar(conta({ event: "PARTNER_REMOVED", waba_info: { waba_id: canal.waba }, disconnection_info: { reason: "CHANGE_NUMBER" } }, new Date(T0.getTime() + 2 * H)));
    assert.equal(await estado(), "desligado");
    // A Meta a repor a ligação não desfaz o que o dono tirou.
    await a.tratar(conta({ event: "ACCOUNT_RECONNECTED" }, new Date(T0.getTime() + 3 * H)));
    assert.equal(await estado(), "desligado");
    const religar = (waba: string) =>
      comTenant(app, loja, () => app.query(SQL_RELIGAR_CANAL, [waba, "cloud_only", "ref", canal.channelId, loja]));
    assert.equal((await religar(canal.waba)).rows.length, 1);
    assert.equal(await estado(), "ativo");
    assert.deepEqual(await sai(), { resposta: true, template: true });
    // Um aviso atrasado, de antes de o dono o religar, já não o pára.
    assert.deepEqual(await a.tratar(conta({ event: "PARTNER_REMOVED" }, new Date(Date.now() - H))), ["atrasado"]);
    assert.equal(await estado(), "ativo");
    assert.deepEqual(await eventos(), ["account_offboarded", "account_reconnected", "change_number"]);
  });

  it("religado noutra conta, a restrição da antiga não o segue", async () => {
    const a = montar();
    await a.tratar(restricao(INICIAR, null));
    await a.tratar(conta({ event: "PARTNER_REMOVED" }, new Date(T0.getTime() + H)));
    await comTenant(app, loja, () => app.query(SQL_RELIGAR_CANAL, ["W-nova", "cloud_only", "ref", canal.channelId, loja]));
    assert.equal(await estado(), "restrito/policy");
    assert.deepEqual(await sai(), { resposta: true, template: true });
    await a.volta(async () => null);
    assert.equal(await estado(), "ativo");
  });

  it("um canal que nunca se activou não se activa por a Meta o repor", async () => {
    await admin.query("UPDATE platform.tenant_channels SET estado = 'pendente' WHERE id = $1", [canal.channelId]);
    const a = montar();
    await a.tratar(conta({ event: "ACCOUNT_OFFBOARDED" }));
    await a.tratar(banir("DISABLE", new Date(T0.getTime() + H)));
    await a.tratar(conta({ event: "ACCOUNT_RECONNECTED" }, new Date(T0.getTime() + 2 * H)));
    assert.equal(await estado(), "desligado");
    await a.tratar(banir("REINSTATE", new Date(T0.getTime() + 3 * H)));
    assert.equal(await estado(), "pendente");
  });

  it("uma suspensão nossa não se mexe por um aviso da Meta, e o que ele disse fica guardado", async () => {
    await admin.query("UPDATE platform.tenant_channels SET estado = 'suspenso' WHERE id = $1", [canal.channelId]);
    const a = montar();
    await a.tratar(banir("DISABLE"));
    assert.equal(await estado(), "suspenso");
    // Levantada a suspensão, a conta continua desactivada.
    await admin.query("UPDATE platform.tenant_channels SET estado = 'ativo' WHERE id = $1", [canal.channelId]);
    assert.deepEqual(await sai(), { resposta: false, template: false });
  });

  it("uma restrição da conta e a qualidade não se levantam uma à outra", async () => {
    const a = montar();
    await a.tratar(restricao(INICIAR, new Date(T0.getTime() + 24 * H)));
    await a.volta(async () => "RED");
    await a.volta(async () => "GREEN");
    assert.equal(await estado(), "restrito/policy");
    await a.volta(async () => "RED");
    agora = new Date(T0.getTime() + 25 * H);
    await a.volta(async () => null);
    // A da conta caducou, e a qualidade continua vermelha.
    assert.equal(await estado(), "restrito/quality");
    assert.deepEqual(await sai(), { resposta: true, template: false });
    await a.volta(async () => "GREEN");
    assert.equal(await estado(), "ativo");
  });

  it("a conta em risco avisa o dono e não muda o envio", async () => {
    await montar().tratar(conta({ event: "ACCOUNT_VIOLATION", violation_info: { violation_type: "SCAM" } }));
    assert.equal(await estado(), "ativo");
    assert.deepEqual(await sai(), { resposta: true, template: true });
    assert.deepEqual(await eventos(), ["account_violation"]);
  });

  it("o limite de conversas guarda-se, e um atrasado não o repõe", async () => {
    const a = montar();
    await a.tratar(aviso("phone_number_quality_update", { event: "ONBOARDING", max_daily_conversations_per_business: "TIER_10K" }, new Date(T0.getTime() + H)));
    assert.deepEqual(await a.tratar(aviso("business_capability_update", { max_daily_conversations_per_business: "TIER_250", max_phone_numbers_per_business: 2 }, T0)), ["atrasado"]);
    assert.equal((await linha()).messaging_limit, "TIER_10K");
    assert.deepEqual(await eventos(), []);
  });

  it("um alerta de um número regista-se só nele, e um da conta em todos", async () => {
    const alerta = (value: object) => aviso("account_alerts", { alert_info: { alert_type: "X", alert_severity: "CRITICAL", alert_status: "ACTIVE", alert_description: "d" }, ...value });
    assert.deepEqual(await montar().tratar(alerta({ entity_type: "PHONE_NUMBER", entity_id: canal.phoneNumberId })), ["registado"]);
    assert.deepEqual(await montar().tratar(alerta({ entity_type: "PHONE_NUMBER", entity_id: "999" })), ["sem_canal"]);
    assert.deepEqual(await montar().tratar(alerta({ entity_type: "BUSINESS", entity_id: "1" })), ["registado"]);
    assert.equal(await registos(), 2);
  });

  it("os templates seguem a Meta, pela data de cada aviso", async () => {
    await admin.query(
      "INSERT INTO platform.message_templates (tenant_id, name, lang, category, status, body_hash) VALUES ($1, 'aviso', 'pt_PT', 'utility', 'approved', 'x')",
      [loja],
    );
    const t = { message_template_name: "aviso", message_template_language: "pt_PT" };
    const ler = async () => (await admin.query("SELECT status, quality, bloqueado_em IS NOT NULL AS b FROM platform.message_templates WHERE tenant_id = $1", [loja])).rows[0];
    const a = montar();
    const passo = (field: string, value: object, h: number) => a.tratar(aviso(field, { ...t, ...value }, new Date(T0.getTime() + h * H)));
    await passo("message_template_status_update", { event: "PAUSED" }, 2);
    assert.equal((await ler()).status, "paused");
    assert.deepEqual(await passo("message_template_status_update", { event: "APPROVED" }, 1), ["atrasado"]);
    assert.equal((await ler()).status, "paused");
    await passo("message_template_status_update", { event: "APPROVED" }, 3);
    await passo("message_template_quality_update", { new_quality_score: "RED" }, 3);
    assert.deepEqual(await ler(), { status: "paused", quality: "red", b: false });
    // A pausa foi nossa, e a subida da qualidade tira-a.
    await passo("message_template_quality_update", { new_quality_score: "GREEN" }, 4);
    assert.deepEqual(await ler(), { status: "approved", quality: "green", b: false });
    // A que a Meta fez, não.
    await passo("message_template_status_update", { event: "PAUSED" }, 5);
    await passo("message_template_quality_update", { new_quality_score: "YELLOW" }, 6);
    assert.equal((await ler()).status, "paused");
    await passo("template_category_update", { new_category: "UTILITY", correct_category: "MARKETING" }, 6);
    assert.equal((await ler()).b, false);
    await passo("template_category_update", { previous_category: "UTILITY", new_category: "MARKETING" }, 7);
    assert.equal((await ler()).b, true);
  });

  it("as contagens da métrica, e quem as pode pedir", async () => {
    const contar = async () => Object.fromEntries((await resolvedor.query(SQL_CANAIS_COM_AVISO)).rows.map((r) => [r.tipo, r.canais]));
    const antes = await contar();
    agora = new Date();
    const a = montar();
    await a.tratar(restricao(INICIAR, new Date(agora.getTime() - H)));
    await a.tratar(restricao(RESPONDER, null));
    await a.tratar(conta({ event: "ACCOUNT_VIOLATION" }));
    assert.deepEqual(await contar(), { ...antes, respostas_bloqueadas: antes.respostas_bloqueadas + 1, conta_em_risco: antes.conta_em_risco + 1 });
    // Um número que já não funciona conta-se por isso, e não também pelo que lhe estava proibido.
    await a.tratar(banir("DISABLE"));
    assert.deepEqual(await contar(), { ...antes, conta_desactivada: antes.conta_desactivada + 1 });
    // Sete dias depois, um aviso sem prazo deixa de contar: o alerta apaga-se.
    await admin.query("UPDATE platform.tenant_channels SET avisos_meta = jsonb_set(avisos_meta, '{conta,em}', to_jsonb(now() - interval '7 days 1 minute')) WHERE id = $1", [canal.channelId]);
    assert.deepEqual(await contar(), antes);
    await admin.query("UPDATE platform.tenant_channels SET avisos_meta = jsonb_set(avisos_meta, '{conta,em}', to_jsonb(now())) WHERE id = $1", [canal.channelId]);
    await a.medir();
    assert.match(metricas.exposicao(), /canal_com_aviso_da_meta\{tipo="conta_desactivada"\} [1-9]/);
    for (const f of ["platform.canais_com_aviso()", "platform.canais_do_waba('x')"]) {
      await assert.rejects(app.query(`SELECT * FROM ${f}`), { code: "42501" });
    }
    // Fora da função, o `kamba_resolver` continua a não ler a conta da Meta.
    await assert.rejects(resolvedor.query("SELECT waba_id FROM platform.tenant_channels"), { code: "42501" });
  });

  it("uma loja que falha na volta não pára as outras", async () => {
    await montar().volta(async (c) => {
      if (c.channelId === canal.channelId) throw new Error("a Graph recusou");
      return "YELLOW";
    });
    assert.equal((await linha(vizinho.channelId)).quality_rating, "yellow");
    assert.match(metricas.exposicao(), /meta_leitura_da_qualidade_total\{desfecho="falhou"\} 1/);
  });

  it("o que fica na base lê-se de volta inteiro", async () => {
    await montar().tratar(restricao(INICIAR, new Date(T0.getTime() + H)));
    assert.deepEqual(avisosDaBase((await linha()).avisos_meta), {
      iniciar_conversas: { activo: true, em: T0.toISOString(), ate: new Date(T0.getTime() + H).toISOString(), motivo: "account_restriction" },
    });
  });

  // ---------------------------------------------------------------- os achados da revisão adversarial

  it("um vermelho lido enquanto o número se desligava ou se encerrava não o tira de lá", async () => {
    for (const e of ["desligado", "suspenso", "encerrado", "pendente"]) {
      await admin.query("UPDATE platform.tenant_channels SET estado = 'ativo', motivo_restricao = NULL, quality_rating = NULL WHERE id = $1", [canal.channelId]);
      await montar().volta(async (c) => {
        if (c.channelId !== canal.channelId) return null;
        await admin.query("UPDATE platform.tenant_channels SET estado = $2 WHERE id = $1", [canal.channelId, e]);
        return "RED";
      });
      assert.equal(await estado(), e);
      const { rows } = await admin.query("SELECT quality_rating AS q FROM platform.tenant_channels WHERE id = $1", [canal.channelId]);
      assert.deepEqual(rows, [{ q: null }], `${e}: a leitura nem se guarda`);
    }
  });

  it("numa loja a encerrar, a Meta repor a conta não volta a ligar o número", async () => {
    const a = montar();
    await a.tratar(conta({ event: "ACCOUNT_OFFBOARDED" }));
    await admin.query("INSERT INTO platform.offboarding_run (tenant_id, fase, estado, prazo_at) VALUES ($1, 'canal', 'concluida', now())", [loja]);
    try {
      await a.tratar(conta({ event: "ACCOUNT_RECONNECTED" }, new Date(T0.getTime() + H)));
      assert.equal(await estado(), "desligado");
      assert.deepEqual(await eventos(), ["account_offboarded"]);
    } finally {
      await admin.query("DELETE FROM platform.offboarding_run WHERE tenant_id = $1", [loja]);
    }
  });

  it("um encerramento cancelado não põe a andar um número que a Meta entretanto desligou", async () => {
    const a = montar();
    await admin.query("UPDATE platform.tenant_channels SET estado = 'desligado' WHERE id = $1", [canal.channelId]);
    await a.tratar(conta({ event: "PARTNER_REMOVED" }));
    await admin.query("UPDATE platform.tenant_channels SET estado = 'ativo' WHERE id = $1", [canal.channelId]);
    await a.volta(async () => "GREEN");
    assert.equal(await estado(), "desligado");
    assert.deepEqual(await eventos(), ["partner_removed"]);
  });

  it("o que a Meta não aprovou num template não volta a `approved` por a qualidade subir", async () => {
    const a = montar();
    const t = { message_template_name: "aviso", message_template_language: "pt_PT" };
    const passo = (field: string, value: object, h: number) => a.tratar(aviso(field, { ...t, ...value }, new Date(T0.getTime() - 100 * H + h * H)));
    const qualidade = (v: string, h: number) => passo("message_template_quality_update", { new_quality_score: v }, h);
    const dizer = (event: string, h: number) => passo("message_template_status_update", { event }, h);
    const ler = async () => (await admin.query("SELECT status FROM platform.message_templates WHERE tenant_id = $1", [loja])).rows[0].status;
    await admin.query("INSERT INTO platform.message_templates (tenant_id, name, lang, category, status, body_hash) VALUES ($1, 'aviso', 'pt_PT', 'utility', 'approved', 'x')", [loja]);
    await qualidade("RED", 1);
    assert.equal(await ler(), "paused");
    await dizer("PAUSED", 2);
    await qualidade("YELLOW", 3);
    assert.equal(await ler(), "paused");
    await dizer("APPROVED", 4);
    assert.equal(await ler(), "approved");
    await qualidade("RED", 5);
    await qualidade("GREEN", 6);
    assert.equal(await ler(), "approved");
    // KAM-550: uma recusa guarda o motivo, e uma aprovação depois dela tira-o.
    const motivo = async () => (await admin.query("SELECT motivo FROM platform.message_templates WHERE tenant_id = $1", [loja])).rows[0].motivo;
    await passo("message_template_status_update", { event: "REJECTED", reason: "INCORRECT_CATEGORY" }, 6.2);
    assert.deepEqual([await ler(), await motivo()], ["rejected", "incorrect_category"]);
    await passo("message_template_status_update", { event: "APPROVED", reason: "NONE" }, 6.4);
    assert.equal(await motivo(), null);
    await passo("message_template_status_update", { event: "PAUSED", reason: "NONE" }, 6.6);
    assert.equal(await motivo(), null);
    await dizer("DISABLED", 7);
    await qualidade("RED", 8);
    await qualidade("GREEN", 9);
    assert.equal(await ler(), "disabled");
  });

  it("dois avisos do mesmo template ao mesmo tempo: fica o mais recente", async () => {
    const t = { message_template_name: "aviso", message_template_language: "pt_PT" };
    await admin.query("INSERT INTO platform.message_templates (tenant_id, name, lang, category, status, body_hash) VALUES ($1, 'aviso', 'pt_PT', 'utility', 'pending', 'x')", [loja]);
    for (let i = 0; i < 20; i += 1) {
      const em = (m: number): Date => new Date(T0.getTime() - (1000 - i * 10 - m) * 60_000);
      await Promise.all([
        montar(app).tratar(aviso("message_template_status_update", { ...t, event: "APPROVED" }, em(1))),
        montar(app2).tratar(aviso("message_template_status_update", { ...t, event: "PAUSED" }, em(0))),
      ]);
      const { rows } = await admin.query("SELECT status FROM platform.message_templates WHERE tenant_id = $1", [loja]);
      assert.equal(rows[0].status, "approved", `volta ${i}`);
    }
  });

  it("uma proibição sem prazo e um risco valem sete dias; o painel, o envio e o alerta esquecem-nos juntos", async () => {
    const a = montar();
    await a.tratar(restricao(RESPONDER, null));
    await a.tratar(conta({ event: "ACCOUNT_VIOLATION" }));
    agora = new Date(T0.getTime() + 6 * 24 * H);
    assert.deepEqual(await sai(), { resposta: false, template: false });
    agora = new Date(T0.getTime() + 7 * 24 * H + 1000);
    assert.deepEqual(await sai(), { resposta: true, template: true });
    await a.volta(async () => "GREEN");
    assert.equal(await estado(), "ativo");
    assert.equal(avisoDoNumero("ativo", null, avisosDaBase((await linha()).avisos_meta), agora), null);
  });

  it("um aviso que chega já caducado não diz nada ao dono, e uma data adiantada não cega os seguintes", async () => {
    const a = montar();
    await a.tratar(restricao(INICIAR, new Date(T0.getTime() - H), new Date(T0.getTime() - 24 * H)));
    assert.deepEqual(await eventos(), []);
    await a.tratar({ ...restricao(INICIAR, new Date(T0.getTime() + H), new Date("2099-01-01T00:00:00Z")), recebidoEm: T0.toISOString() });
    agora = new Date(T0.getTime() + H / 2);
    assert.deepEqual(await a.tratar(restricao(INICIAR, new Date(T0.getTime() + 48 * H))), ["aplicado"]);
    assert.equal((await linha()).avisos_meta.iniciar_conversas.ate, new Date(T0.getTime() + 48 * H).toISOString());
  });

  it("I1 e I3: a resposta que o número parado não deixou sair volta à fila quando ele volta, uma vez", async () => {
    const a = montar();
    const contacto = (await admin.query("INSERT INTO platform.contacts (tenant_id) VALUES ($1) RETURNING contact_id::text AS id", [loja])).rows[0].id;
    const conversa = randomUUID();
    await admin.query(
      "INSERT INTO platform.conversations (id, tenant_id, contact_id, channel_id, last_inbound_at, window_expires_at) VALUES ($1, $2, $3, $4, now(), now() + interval '5 hours')",
      [conversa, loja, contacto, canal.channelId],
    );
    const escrever = async (chave: string, minutos: number, entregue = false): Promise<string> =>
      (await admin.query(
        `INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, criado_at, entregue_at)
         VALUES ($1, $2, $3, $4, 'whatsapp', 'x', now() - make_interval(mins => $5), CASE WHEN $6 THEN now() END) RETURNING reply_id::text AS id`,
        [loja, chave, contacto, conversa, minutos, entregue],
      )).rows[0].id;
    const naFila = async (): Promise<string[]> =>
      (await admin.query("SELECT envelope -> 'payload' ->> 'reply_id' AS r FROM platform.events_outbox WHERE tenant_id = $1 AND tipo = 'agent.replied' ORDER BY id", [loja])).rows.map((r) => r.r);

    await a.tratar(restricao(RESPONDER, new Date(T0.getTime() + H)));
    await escrever("turno-1", 30);
    const ultima = await escrever("turno-2", 20);
    await escrever(`agr_pagamentos:${randomUUID()}:notificar_cliente`, 10);
    await a.volta(async () => null);
    assert.deepEqual(await naFila(), []);
    agora = new Date(T0.getTime() + H + 1000);
    await a.volta(async () => null);
    await a.volta(async () => null);
    assert.deepEqual(await naFila(), [ultima]);

    // Desligado e reposto pela Meta: o mesmo. Se entretanto já saiu outra, não há nada a repor.
    await a.tratar(conta({ event: "ACCOUNT_OFFBOARDED" }));
    await a.tratar(conta({ event: "ACCOUNT_RECONNECTED" }, new Date(agora.getTime() + H)));
    assert.deepEqual(await naFila(), [ultima, ultima]);
    await escrever("turno-3", 1, true);
    await a.tratar(conta({ event: "ACCOUNT_OFFBOARDED" }, new Date(agora.getTime() + 2 * H)));
    await a.tratar(conta({ event: "ACCOUNT_RECONNECTED" }, new Date(agora.getTime() + 3 * H)));
    assert.deepEqual(await naFila(), [ultima, ultima]);
  });

  it("religado pelo dono, a volta seguinte di-lo uma vez, e os avisos guardados saem", async () => {
    const a = montar();
    await a.tratar(conta({ event: "PARTNER_REMOVED" }));
    await comTenant(app, loja, () => app.query(SQL_RELIGAR_CANAL, [canal.waba, "cloud_only", "ref", canal.channelId, loja]));
    await a.volta(async () => "GREEN");
    await a.volta(async () => "GREEN");
    assert.equal(await estado(), "ativo");
    assert.deepEqual(await eventos(), ["partner_removed", "religado"]);
  });
});
