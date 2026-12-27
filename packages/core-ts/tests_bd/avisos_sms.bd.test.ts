/**
 * O SMS ao dono contra um PostgreSQL real (KAM-483): as consultas, os privilégios de cada papel e o
 * código que prova o número. A regra de quando sai mede-se em `tests/avisos_sms.test.ts`.
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { after, before, beforeEach, describe, it } from "node:test";

import type pg from "pg";

import { activarTenant, apagarTenant, criarCanal, criarTenant, ligar, poolDe } from "./apoio.ts";
import {
  cifraDoContacto,
  ContactoPorSms,
  FOLGA_MS,
  INTERVALO_MS,
  MetricasDoSms,
  SQL_EPISODIOS_PARA_LEMBRETE,
  SQL_HISTORICO,
  SQL_LOJAS_COM_SMS,
  SQL_NUMERO_PARADO,
  SQL_SITUACAO,
  SQL_TENANTS_SEM_CONTACTO,
  voltaDoSmsAoDono,
} from "../src/avisos/index.ts";
import { ContadoresEmMemoria, Telefone, type OtpProvider } from "../src/inscricao/index.ts";
import { FakeSmsProvider, SmsError } from "../src/sms/index.ts";
import { comTenant } from "../src/tenant_guard/index.ts";

const PEPPER = randomBytes(32);
const KEK = randomBytes(32).toString("base64");
const NUMERO = "+244923456789";
/** Meio-dia de Luanda, amanhã: longe das horas de silêncio, e depois do `now()` das sementes. */
const MEIO_DIA = new Date(`${new Date(Date.now() + 86_400_000).toISOString().slice(0, 10)}T11:00:00.000Z`);

const DIA = 86_400_000;
/** Quando começou a sessão de quem confirma. */
const SESSAO = new Date(MEIO_DIA.getTime() - 3_600_000);

const cifra = cifraDoContacto({ versions: async () => ["k1"], getRing: async () => [KEK, null] });

describe("o SMS ao dono contra a base", () => {
  let admin: pg.Client;
  let batch: pg.Client;
  let app: pg.Pool;
  let loja = "";
  let outra = "";
  let conversa = "";
  let cliente = "";
  let dono = "";
  let agora = MEIO_DIA;
  let sms: FakeSmsProvider;
  let metricas: MetricasDoSms;
  let codigos: string[] = [];
  const dosNumeros = new Map<string, string>();
  let contacto: ContactoPorSms;

  let aoMandar: (t: Telefone) => Promise<void> = async () => {};
  const provedor: OtpProvider = {
    enviar: async (t: Telefone, codigo: { revelar(): string }) => {
      await aoMandar(t);
      codigos.push(codigo.revelar());
      dosNumeros.set(t.revelar(), codigo.revelar());
    },
  } as unknown as OtpProvider;
  const telefone = (n = NUMERO): Telefone => new Telefone(n, [PEPPER, null]);
  const volta = () => voltaDoSmsAoDono({ lote: batch, app, sms, cifra, pepper: PEPPER, metricas, agora: () => agora });
  const mais = (ms: number): void => void (agora = new Date(agora.getTime() + ms));
  const avisos = async (tenant = loja) =>
    (
      await admin.query(
        "SELECT estado, falha_motivo, gatilho FROM platform.owner_notices WHERE tenant_id = $1 AND canal = 'sms' ORDER BY criado_at",
        [tenant],
      )
    ).rows;

  async function encomenda(cancelada = false): Promise<string> {
    const { rows } = await admin.query(
      "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot) " +
        "VALUES ($1, $2, $3, 100, '[]'::jsonb) RETURNING id::text",
      [loja, cliente, randomUUID()],
    );
    const id = rows[0].id as string;
    // Numa instrução só, porque a base exige a transição e o registo dela na mesma transacção.
    if (cancelada) {
      await admin.query(
        "WITH o AS (UPDATE platform.orders_mirror SET estado = 'cancelada', version = version + 1 WHERE id = $1 RETURNING *) " +
          "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, actor_kind) " +
          "SELECT tenant_id, id, 'criada', 'cancelada', version, 'cliente_cancela', 'sistema' FROM o",
        [id],
      );
    }
    return id;
  }

  /** Um aviso guardado, há `ms` do relógio do ensaio. */
  async function guardado(order: string | null, tipo = "order.created", ms = FOLGA_MS, estado = "guardado"): Promise<void> {
    await admin.query(
      "INSERT INTO platform.held_notices (tenant_id, consumer, event_id, destinatario, tipo, order_id, estado, motivo, criado_at) " +
        "VALUES ($1, 'agr', $2, 'dono', $3, $4, $5, 'janela_fechada', $6)",
      [loja, randomUUID(), tipo, order, estado, new Date(agora.getTime() - ms)],
    );
  }

  let conta = "";

  /** O cliente disse que pagou: uma cobrança à espera do dono, com a declaração há `ms`. */
  async function declarado(order: string, ms = FOLGA_MS): Promise<string> {
    if (conta === "") {
      const nova = await admin.query(
        "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, liquidacao_destino, estado) " +
          "VALUES ('pme', $1, 'manual', $2, 'conta_pme_fora_plataforma', 'ativo') RETURNING id",
        [loja, randomUUID()],
      );
      conta = nova.rows[0].id as string;
    }
    const { rows } = await admin.query(
      "INSERT INTO platform.payment_charges (tenant_id, order_id, account_id, provider, metodo, amount_minor, valid_until) " +
        "VALUES ($1, $2, $3, 'manual', 'manual', 100, now() + interval '1 day') RETURNING id::text",
      [loja, order, conta],
    );
    const id = rows[0].id as string;
    for (const tipo of ["referencia_emitida", "confirmacao_manual_pedida"]) {
      await comTenant(admin, loja, () => admin.query(
        "SELECT platform.append_payment_event(p_charge_id => $1, p_tipo_evento => $2, p_account_id => $3, p_valor_minor => 100, " +
          "p_authn_method => 'sistema', p_authn_ok => true, p_decisao => 'aceite', p_motivo => null, p_actor_kind => 'sistema', " +
          "p_payload => '{}'::jsonb)",
        [id, tipo, conta],
      ));
    }
    await admin.query(
      "INSERT INTO platform.owner_actions (tenant_id, contact_id, tipo, ref, expira_at, criado_at) " +
        "VALUES ($1, $2, 'confirmar_pagamento', $3, now() + interval '9 days', $4)",
      [loja, dono, id, new Date(agora.getTime() - ms)],
    );
    await fase(id, cliente, "declaracao_cliente", null, ms);
    return id;
  }

  /** Uma linha da confirmação manual, há `ms`. */
  async function fase(charge: string, quem: string, qual: string, decisao: string | null, ms = 0): Promise<void> {
    await admin.query(
      "INSERT INTO platform.manual_confirmations (tenant_id, charge_id, fase, actor_contact_id, canal_msg_id, valor_bate, decisao, criado_at) " +
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
      [loja, charge, qual, quem, randomUUID(), qual === "confirmacao" ? true : null, decisao, new Date(agora.getTime() - ms)],
    );
  }

  async function provar(): Promise<void> {
    assert.deepEqual(await contacto.pedir(loja, telefone()), { enviado: true });
    assert.equal(await contacto.confirmar(loja, codigos.at(-1) ?? "", new Date(agora.getTime() - 1_000)), "acertou");
  }

  before(async () => {
    admin = await ligar("admin");
    batch = await ligar("batch");
    app = poolDe("app", 4);
    loja = await criarTenant(admin, "sms-a");
    outra = await criarTenant(admin, "sms-b");
    for (const t of [loja, outra]) await activarTenant(admin, t);
    const pessoa = async (papel: string): Promise<string> => {
      const { rows } = await admin.query(
        "INSERT INTO platform.contacts (tenant_id, papel) VALUES ($1, $2) RETURNING contact_id::text AS id",
        [loja, papel],
      );
      return rows[0].id as string;
    };
    dono = await pessoa("dono");
    cliente = await pessoa("cliente");
    const canal = await criarCanal(admin, loja);
    const { rows } = await admin.query(
      "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id, mode) VALUES ($1, $2, $3, 'bot') RETURNING id::text",
      [loja, dono, canal.id],
    );
    conversa = rows[0].id as string;
    // Uma cobrança pede o nível de confiança, e ele pede o K1 (KAM-096).
    const resumo = (): Buffer => randomBytes(32);
    const caso = await admin.query(
      "INSERT INTO platform.onboarding_case (tenant_id, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, " +
        "phone_enc, phone_hmac, fase) VALUES ($1, 'convite', 'negocio de ensaio', 'moda', $2, $3, $2, $4, 'activo') RETURNING id",
      [loja, Buffer.from([1]), resumo(), resumo()],
    );
    await admin.query(
      "INSERT INTO platform.kyc_check (onboarding_id, tenant_id, doc_tipo, doc_ref, sha256, resultado, versao_regras) " +
        "VALUES ($1, $2, 'bi', $3, $4, 'k1_ok', '1.0.0')",
      [caso.rows[0].id, loja, `t/${loja}/kyc_documento/2026/11/${randomUUID()}`, resumo()],
    );
    await admin.query(
      "INSERT INTO platform.trust_level (tenant_id, nivel, tecto_pedido_minor, motivo, actor, versao_config) " +
        "VALUES ($1, 0, 5000000, 'k1_completo', 'sistema:ensaio', '2026-11-16.1')",
      [loja],
    );
  });

  beforeEach(async () => {
    for (const t of ["held_notices", "owner_notices", "owner_contacts", "owner_actions"]) {
      await admin.query(`DELETE FROM platform.${t} WHERE tenant_id = ANY($1::uuid[])`, [[loja, outra]]);
    }
    await admin.query("UPDATE platform.conversations SET last_inbound_at = NULL, window_expires_at = NULL WHERE id = $1", [conversa]);
    await admin.query("UPDATE platform.contacts SET papel_mudou_at = NULL WHERE contact_id = $1", [dono]);
    agora = MEIO_DIA;
    sms = new FakeSmsProvider({ relogio: () => agora });
    metricas = new MetricasDoSms();
    codigos = [];
    aoMandar = async () => {};
    contacto = new ContactoPorSms({
      app, cifra, contadores: new ContadoresEmMemoria(), provedor, pepper: PEPPER, relogio: () => agora,
    });
  });

  after(async () => {
    // A `loja` fica: o registo dos estados das encomendas dela não se apaga, e a base é descartável.
    await admin.query("DELETE FROM platform.owner_contacts WHERE tenant_id = $1", [loja]);
    await apagarTenant(admin, outra);
    await app.end();
    await batch.end();
    await admin.end();
  });

  it("o número grava-se cifrado, prova-se com o código e retira-se sem o deixar gravado", async () => {
    assert.deepEqual(await contacto.estado(loja), { estado: "nenhum" });
    assert.deepEqual(await contacto.pedir(loja, telefone()), { enviado: true });
    assert.deepEqual(await contacto.estado(loja), { estado: "por_provar", numeroMascarado: "••• ••• 789" });
    const { rows } = await admin.query("SELECT * FROM platform.owner_contacts WHERE tenant_id = $1", [loja]);
    const gravado = JSON.stringify(rows.map((r) => ({ ...r, endereco_enc: r.endereco_enc.toString("latin1") })));
    assert.ok(!gravado.includes("923456789") && !gravado.includes(codigos[0] ?? "x"), "o número ou o código em claro");
    assert.equal(await contacto.confirmar(loja, codigos[0] === "000000" ? "111111" : "000000", SESSAO), "errou");
    assert.equal(await contacto.confirmar(loja, codigos[0] ?? "", SESSAO), "acertou");
    assert.equal((await contacto.estado(loja)).estado, "provado");
    // Gasto o código, não prova outra vez.
    assert.equal(await contacto.confirmar(loja, codigos[0] ?? "", SESSAO), "sem_desafio");
    await contacto.retirar(loja);
    assert.deepEqual(await contacto.estado(loja), { estado: "nenhum" });
    const resto = await admin.query("SELECT endereco_enc, verificado_at FROM platform.owner_contacts WHERE tenant_id = $1", [loja]);
    assert.deepEqual(resto.rows, [{ endereco_enc: null, verificado_at: null }]);
    assert.equal((await volta()).lojas, 0);
    // E pode voltar a dá-lo.
    mais(61_000);
    await provar();
  });

  it("o código passa do prazo, esgota-se à quinta, e não serve a outra loja nem a outro número", async () => {
    await contacto.pedir(loja, telefone());
    assert.equal(await contacto.confirmar(outra, codigos[0] ?? "", SESSAO), "sem_desafio");
    mais(5 * 60_000);
    assert.equal(await contacto.confirmar(loja, codigos[0] ?? "", SESSAO), "expirado");
    await contacto.pedir(loja, telefone());
    const certo = codigos[1] ?? "";
    const errado = certo === "000000" ? "111111" : "000000";
    const vistos = [];
    for (let i = 0; i < 5; i += 1) vistos.push(await contacto.confirmar(loja, errado, SESSAO));
    assert.deepEqual(vistos, ["errou", "errou", "errou", "errou", "tentativas"]);
    assert.equal(await contacto.confirmar(loja, certo, SESSAO), "sem_desafio");
    mais(61_000);
    await contacto.pedir(loja, telefone());
    await contacto.pedir(loja, telefone("+244911111111"));
    assert.equal(await contacto.confirmar(loja, codigos[2] ?? "", SESSAO), "errou");
    assert.equal((await contacto.estado(loja)).estado, "por_provar");
  });

  it("trocar um número provado volta a pedir a prova, e até lá não sai nada", async () => {
    await provar();
    mais(61_000);
    await contacto.pedir(loja, telefone("+244911111111"));
    assert.deepEqual(await contacto.estado(loja), { estado: "por_provar", numeroMascarado: "••• ••• 111" });
    assert.equal((await volta()).lojas, 0);
  });

  it("um pedido recusado pelos limites não estraga o número que lá está", async () => {
    await provar();
    assert.deepEqual(await contacto.pedir(loja, telefone()), { enviado: false, recusa: "intervalo" });
    assert.equal((await contacto.estado(loja)).estado, "provado");
  });

  it("um código que não sai deixa o número provado como estava", async () => {
    await provar();
    aoMandar = async () => Promise.reject(new Error("fornecedor em baixo"));
    await assert.rejects(contacto.pedir(loja, telefone("+244911111111")));
    assert.deepEqual(await contacto.estado(loja), { estado: "provado", numeroMascarado: "••• ••• 789" });
    assert.equal((await volta()).lojas, 1);
  });

  it("dois pedidos ao mesmo tempo nunca deixam o número de um com o código do outro", async () => {
    const [a, b] = [NUMERO, "+244911111111"];
    // O segundo entra inteiro enquanto o código do primeiro está a sair.
    aoMandar = async (t) => {
      if (t.revelar() === a) await contacto.pedir(loja, telefone(b));
    };
    await contacto.pedir(loja, telefone(a));
    assert.deepEqual(await contacto.estado(loja), { estado: "por_provar", numeroMascarado: "••• ••• 111" });
    assert.equal(await contacto.confirmar(loja, dosNumeros.get(a) ?? "", SESSAO), "errou");
    assert.equal(await contacto.confirmar(loja, dosNumeros.get(b) ?? "", SESSAO), "acertou");
  });

  it("um número que a chave já não abre diz-se ilegível, e pode trocar-se", async () => {
    await provar();
    await admin.query("UPDATE platform.owner_contacts SET endereco_enc = $2 WHERE tenant_id = $1", [loja, randomBytes(44)]);
    assert.deepEqual(await contacto.estado(loja), { estado: "ilegivel" });
    mais(61_000);
    await provar();
    assert.equal((await contacto.estado(loja)).estado, "provado");
  });

  it("um pagamento confirmado por outra pessoa conta; o que o dono confirmou, não", async () => {
    await provar();
    for (const [quem, enviados] of [[dono, 0], [cliente, 1]] as const) {
      const pedido = await encomenda(true);
      const cobranca = await declarado(pedido, 2 * DIA);
      await fase(cobranca, dono, "confirmacao", "exige_segunda", DIA);
      await fase(cobranca, quem, "confirmacao", "confirma");
      await guardado(pedido, "payment.manual_confirmed");
      assert.equal((await volta()).enviados, enviados);
    }
    assert.match(sms.enviados[0]?.corpo ?? "", /tem 1 pedido por ver\./);
  });

  it("o que espera pela segunda pessoa não se pede ao dono; uma declaração nova volta a pedir", async () => {
    await provar();
    const cobranca = await declarado(await encomenda());
    assert.equal((await volta()).enviados, 1);
    mais(2 * INTERVALO_MS);
    await fase(cobranca, dono, "confirmacao", "exige_segunda");
    mais(FOLGA_MS);
    const { rows } = await comTenant(admin, loja, () => admin.query(SQL_SITUACAO, [loja, agora, FOLGA_MS / 1000]));
    assert.equal(rows[0].pagamentos, 0);
    // KAM-497: a de quem já não é o dono não conta, e o que espera é do dono novo.
    const papel = (qual: string) =>
      comTenant(admin, loja, () => admin.query("UPDATE platform.contacts SET papel = $2 WHERE contact_id = $1", [dono, qual]));
    await papel("cliente");
    const depois = await comTenant(admin, loja, () => admin.query(SQL_SITUACAO, [loja, agora, FOLGA_MS / 1000]));
    assert.equal(depois.rows[0].pagamentos, 1);
    await papel("dono");
    // A mesma acção, com a data de antes: conta a da declaração.
    await fase(cobranca, cliente, "declaracao_cliente", null, -1_000);
    mais(FOLGA_MS + 1_000);
    assert.equal((await volta()).enviados, 1);
  });

  it("um dono que mudou de número não é chamado antes de poder confirmar, e é-o uma vez depois", async () => {
    await provar();
    await declarado(await encomenda());
    assert.equal((await volta()).enviados, 1);
    // KAM-497: a troca foi agora, e o SMS de antes chegou ao número antigo.
    const troca = agora;
    await comTenant(admin, loja, () =>
      admin.query("UPDATE platform.contacts SET papel_mudou_at = $2 WHERE contact_id = $1", [dono, troca]));
    mais(23 * INTERVALO_MS);
    assert.equal((await volta()).enviados, 0);
    mais(INTERVALO_MS + FOLGA_MS + 1_000);
    assert.equal((await volta()).enviados, 1);
    mais(2 * INTERVALO_MS);
    assert.equal((await volta()).enviados, 0);
  });

  it("uma loja restrita pela Meta continua a ter SMS; uma suspensa, não", async () => {
    await provar();
    await guardado(await encomenda());
    const estados = async () => (await batch.query(SQL_LOJAS_COM_SMS)).rows.length;
    try {
      for (const [estado, quantas] of [["restrito", 1], ["suspenso", 0]] as const) {
        await admin.query("UPDATE platform.tenants SET estado = $2 WHERE id = $1", [loja, estado]);
        assert.equal(await estados(), quantas);
      }
    } finally {
      await admin.query("UPDATE platform.tenants SET estado = 'ativo' WHERE id = $1", [loja]);
    }
  });

  it("manda um SMS com os pedidos e os pagamentos à espera, e não o repete", async () => {
    await provar();
    const um = await encomenda();
    await guardado(um);
    // O mesmo pedido, já pago: conta uma vez. O stock baixo e o cancelado não contam, nem o que já saiu.
    await guardado(um, "payment.confirmed");
    await guardado(null, "stock.low");
    await guardado(await encomenda(true));
    await guardado(await encomenda(true), "payment.confirmed");
    await guardado(await encomenda(), "order.created", FOLGA_MS, "enviado");
    await declarado(await encomenda());
    assert.deepEqual(await volta(), { lojas: 1, enviados: 1, falhas: 0 });
    assert.deepEqual(sms.enviados.map((e) => e.corpo), [
      "KAMBA: a sua loja tem 2 pedidos por ver e 1 pagamento por confirmar. Escreva ola ao assistente no WhatsApp, ou veja no painel.",
    ]);
    assert.deepEqual(await avisos(), [{ estado: "entregue", falha_motivo: null, gatilho: "avisos_por_dar" }]);
    mais(2 * INTERVALO_MS);
    assert.deepEqual(await volta(), { lojas: 1, enviados: 0, falhas: 0 });
    // Chega outro: sai um segundo SMS, com o total.
    await guardado(await encomenda());
    assert.equal((await volta()).enviados, 1);
    assert.match(sms.enviados[1]?.corpo ?? "", /tem 3 pedidos por ver/);
  });

  it("com a janela do dono aberta, ou um pedido dentro da folga, não sai nada", async () => {
    await provar();
    await guardado(await encomenda(), "order.created", FOLGA_MS - 1_000);
    assert.equal((await volta()).enviados, 0);
    await guardado(await encomenda());
    await admin.query(
      "UPDATE platform.conversations SET last_inbound_at = $2::timestamptz - interval '23 hours', window_expires_at = $2::timestamptz + interval '1 hour' WHERE id = $1",
      [conversa, agora],
    );
    assert.equal((await volta()).enviados, 0);
    assert.deepEqual(await avisos(), []);
    mais(INTERVALO_MS);
    assert.equal((await volta()).enviados, 1);
  });

  it("sem o número provado, ou com a loja parada, a volta nem a vê", async () => {
    await guardado(await encomenda());
    await contacto.pedir(loja, telefone());
    assert.deepEqual(await volta(), { lojas: 0, enviados: 0, falhas: 0 });
    await contacto.confirmar(loja, codigos[0] ?? "", SESSAO);
    assert.equal((await batch.query(SQL_LOJAS_COM_SMS)).rows.length, 1);
    const daApp = await app.query(SQL_LOJAS_COM_SMS);
    assert.equal(daApp.rows.length, 0);
  });

  it("um número recusado pára os avisos, e di-lo no painel", async () => {
    await provar();
    await guardado(await encomenda());
    sms.enfileirarErro("INVALID_DESTINATION");
    assert.deepEqual(await volta(), { lojas: 1, enviados: 0, falhas: 1 });
    assert.deepEqual(await avisos(), [{ estado: "falhado", falha_motivo: "rejeitado", gatilho: "avisos_por_dar" }]);
    assert.equal((await contacto.estado(loja)).estado, "recusado");
    assert.equal((await volta()).lojas, 0);
  });

  it("a recusa do número antigo não condena o que o dono pôs entretanto", async () => {
    await provar();
    await guardado(await encomenda());
    mais(61_000);
    const lento = {
      send: async () => {
        await contacto.pedir(loja, telefone("+244911111111"));
        throw new SmsError("INVALID_DESTINATION");
      },
    } as unknown as FakeSmsProvider;
    const r = await voltaDoSmsAoDono({ lote: batch, app, sms: lento, cifra, pepper: PEPPER, metricas, agora: () => agora });
    assert.equal(r.falhas, 1);
    assert.equal((await contacto.estado(loja)).estado, "por_provar");
  });

  it("os SMS que o fornecedor não aceitou não gastam o tecto do dia", async () => {
    await provar();
    await guardado(await encomenda());
    for (let i = 0; i < 3; i += 1) {
      sms.enfileirarErro("RATE_LIMITED");
      assert.equal((await volta()).falhas, 1);
      mais(INTERVALO_MS);
    }
    assert.equal((await volta()).enviados, 1);
  });

  it("um fornecedor cheio tenta-se na hora seguinte; um envio incerto nunca se repete", async () => {
    await provar();
    await guardado(await encomenda());
    sms.enfileirarErro("RATE_LIMITED");
    assert.equal((await volta()).falhas, 1);
    assert.equal((await volta()).falhas, 0);
    mais(INTERVALO_MS);
    sms.enfileirarErro("PROVIDER_DOWN");
    assert.equal((await volta()).falhas, 1);
    mais(3 * INTERVALO_MS);
    assert.deepEqual(await volta(), { lojas: 1, enviados: 0, falhas: 0 });
    assert.deepEqual((await avisos()).map((a) => a.estado), ["falhado", "pendente"]);
    assert.match(metricas.exposicao(), /desfecho="indisponivel"} 1\n.*desfecho="incerto"} 1/);
  });

  it("duas voltas ao mesmo tempo mandam um SMS", async () => {
    await provar();
    await guardado(await encomenda());
    const voltas = await Promise.all([volta(), volta(), volta()]);
    assert.equal(voltas.reduce((n, r) => n + r.enviados, 0), 1);
    assert.equal(sms.enviados.length, 1);
  });

  it("KAM-441: o número parado avisa por SMS uma vez, mesmo com a janela aberta, e os pedidos vêm a seguir", async () => {
    await provar();
    const canal = (await criarCanal(admin, loja)).id;
    const comAviso = (assunto: string, em: Date, extra: object = {}) =>
      admin.query("UPDATE platform.tenant_channels SET estado = 'desligado', avisos_meta = $2::jsonb WHERE id = $1", [
        canal, JSON.stringify({ [assunto]: { activo: true, em: em.toISOString(), ate: null, motivo: "x", ...extra } }),
      ]);
    try {
      await guardado(await encomenda());
      await admin.query(
        "UPDATE platform.conversations SET last_inbound_at = $2::timestamptz, window_expires_at = $2::timestamptz + interval '20 hours' WHERE id = $1",
        [conversa, agora],
      );
      // Uma restrição que já caducou, ou que só impede de começar conversas, não pára o número.
      await comAviso("responder", new Date(agora.getTime() - DIA), { ate: agora.toISOString() });
      assert.equal((await volta()).enviados, 0);
      await comAviso("iniciar_conversas", new Date(agora.getTime() - DIA));
      assert.equal((await volta()).enviados, 0);
      // Dentro da folga ainda não: a Meta pode repor.
      await comAviso("conta", agora);
      assert.equal((await volta()).enviados, 0);
      mais(FOLGA_MS);
      assert.equal((await volta()).enviados, 1);
      assert.match(sms.enviados[0]?.corpo ?? "", /WhatsApp da sua loja/);
      assert.equal((await avisos())[0]?.gatilho, "canal_desligado");
      // O mesmo aviso não volta a sair, e os pedidos saem mesmo com a janela aberta: pelo WhatsApp não chegavam.
      mais(INTERVALO_MS);
      assert.equal((await volta()).enviados, 1);
      assert.equal(sms.enviados[1]?.corpo, "KAMBA: a sua loja tem 1 pedido por ver. Veja no painel da loja.");
      mais(INTERVALO_MS);
      assert.equal((await volta()).enviados, 0);
      // Outra paragem, outro SMS.
      await comAviso("parceria", new Date(agora.getTime() - FOLGA_MS));
      assert.equal((await volta()).enviados, 1);
      assert.deepEqual((await avisos()).map((a) => a.gatilho), ["canal_desligado", "avisos_por_dar", "canal_desligado"]);
    } finally {
      await admin.query("DELETE FROM platform.tenant_channels WHERE id = $1", [canal]);
    }
  });

  describe("KAM-552: o dono troca de número", () => {
    const NOVO = "+244933333333";
    const trocar = (tenant: string, estado: "pendente" | "feita" | "cancelada", em = agora, numero = NOVO, guardado = true) =>
      admin.query(
        "INSERT INTO platform.owner_phone_changes (tenant_id, pedido, telefone_hmac, owner_channel_wa, prazo, estado, contact_id, decidido_at, telefone_enc) " +
          "SELECT $1, $2, $5, true, $4, $3, contact_id, CASE WHEN $3 = 'pendente' THEN NULL ELSE $4::timestamptz END, $6 " +
          "FROM platform.contacts WHERE tenant_id = $1 LIMIT 1",
        [tenant, `troca:${randomUUID()}`, estado, em, telefone(numero).hmac, guardado ? Buffer.from([1]) : null],
      );
    const limpar = () => admin.query("DELETE FROM platform.owner_phone_changes WHERE tenant_id = ANY($1::uuid[])", [[loja, outra]]);
    const pedidoPorVer = async () => guardado(await encomenda());
    beforeEach(limpar);
    after(limpar);

    it("à espera ou cancelada nada muda; feita, o de antes não recebe mais nada, e a página di-lo", async () => {
      await provar();
      mais(1_000);
      await trocar(loja, "cancelada");
      await trocar(loja, "pendente");
      await pedidoPorVer();
      assert.equal((await contacto.estado(loja)).estado, "provado");
      assert.equal((await volta()).enviados, 1);
      await limpar();
      await trocar(loja, "feita");
      mais(INTERVALO_MS);
      await pedidoPorVer();
      assert.equal((await volta()).enviados, 0);
      assert.equal((await avisos()).length, 1);
      assert.deepEqual(await contacto.estado(loja), { estado: "do_anterior" });
    });

    it("o novo entra no lugar do de antes sem outro código, mesmo que o fornecedor tenha recusado o de antes", async () => {
      for (const recusado of [false, true]) {
        await limpar();
        mais(INTERVALO_MS);
        await provar();
        if (recusado) {
          await admin.query("UPDATE platform.owner_contacts SET invalido_at = $2, motivo_invalido = 'rejeitado' WHERE tenant_id = $1", [loja, agora]);
        }
        mais(1_000);
        await trocar(loja, "feita");
        assert.equal(await contacto.passarPara(loja, telefone(NOVO)), true, "no mesmo instante da troca");
        assert.deepEqual(await contacto.estado(loja), { estado: "provado", numeroMascarado: "••• ••• 333" });
        // Outra vez não muda nada.
        assert.equal(await contacto.passarPara(loja, telefone("+244944444444")), false);
        assert.equal((await contacto.estado(loja) as { numeroMascarado: string }).numeroMascarado, "••• ••• 333");
        await pedidoPorVer();
        mais(1_000);
        assert.equal((await volta()).enviados, 1);
      }
    });

    it("quem não tinha SMS continua sem eles, e um número confirmado depois da troca fica", async () => {
      await trocar(loja, "feita");
      assert.equal(await contacto.passarPara(loja, telefone(NOVO)), false);
      assert.deepEqual(await contacto.estado(loja), { estado: "nenhum" });
      mais(61_000);
      await provar();
      assert.equal(await contacto.passarPara(loja, telefone(NOVO)), false);
      assert.deepEqual(await contacto.estado(loja), { estado: "provado", numeroMascarado: "••• ••• 789" });
      await contacto.retirar(loja);
      await trocar(loja, "feita", new Date(agora.getTime() + 1_000));
      assert.equal(await contacto.passarPara(loja, telefone(NOVO)), false, "retirado não volta");
    });

    it("o novo ouve falar do que já se tinha dito ao de antes, um pedido ou o número da loja parado", async () => {
      await provar();
      await pedidoPorVer();
      assert.equal((await volta()).enviados, 1);
      mais(INTERVALO_MS);
      assert.equal((await volta()).enviados, 0, "ao mesmo dono não se repete");
      await trocar(loja, "feita");
      await contacto.passarPara(loja, telefone(NOVO));
      mais(1_000);
      assert.equal((await volta()).enviados, 1);
      mais(INTERVALO_MS);
      assert.equal((await volta()).enviados, 0);
      const parado = async () => {
        const c = await app.connect();
        try {
          return (await comTenant(c, loja, () => c.query(SQL_NUMERO_PARADO, [loja, agora]))).rows[0]?.avisado;
        } finally {
          c.release();
        }
      };
      const canal = (await admin.query("SELECT id, avisos_meta FROM platform.tenant_channels WHERE tenant_id = $1 LIMIT 1", [loja])).rows[0];
      await admin.query("UPDATE platform.tenant_channels SET avisos_meta = jsonb_build_object('conta', jsonb_build_object('activo', true, 'em', $2::text)) WHERE id = $1", [canal.id, agora.toISOString()]);
      try {
        await admin.query("INSERT INTO platform.owner_notices (tenant_id, gatilho, episodio, chave, lembrete, canal, criado_at, actualizado_at) VALUES ($1, 'canal_desligado', 'e', $2, 0, 'sms', $3, $3)", [loja, randomBytes(32).toString("hex"), agora]);
        assert.equal(await parado(), true);
        mais(1_000);
        await trocar(loja, "feita");
        assert.equal(await parado(), false);
      } finally {
        await admin.query("UPDATE platform.tenant_channels SET avisos_meta = $2 WHERE id = $1", [canal.id, canal.avisos_meta]);
      }
    });

    it("quem confirma com uma sessão de antes da troca não prova nada, mesmo que ela se faça a meio", async () => {
      await contacto.pedir(loja, telefone());
      mais(1_000);
      await trocar(loja, "feita");
      mais(1_000);
      assert.equal(await contacto.confirmar(loja, codigos.at(-1) ?? "", SESSAO), "sem_desafio");
      assert.equal((await contacto.estado(loja)).estado, "por_provar");
      await pedidoPorVer();
      assert.equal((await volta()).lojas, 0);
    });

    it("enquanto uma troca do código anterior não tiver o número guardado, nenhum número recebe", async () => {
      await trocar(loja, "feita", new Date(SESSAO.getTime() - 1_000), NOVO, false);
      await provar();
      await pedidoPorVer();
      assert.equal((await volta()).enviados, 0);
      assert.deepEqual(await contacto.estado(loja), { estado: "do_anterior" });
    });

    it("uma passagem atrasada não repõe o número do meio de duas trocas", async () => {
      await provar();
      mais(1_000);
      await trocar(loja, "feita");
      mais(1_000);
      await trocar(loja, "feita", agora, "+244944444444");
      assert.equal(await contacto.passarPara(loja, telefone(NOVO)), false);
      assert.deepEqual(await contacto.estado(loja), { estado: "do_anterior" });
      assert.equal(await contacto.passarPara(loja, telefone("+244944444444")), true);
    });

    it("a troca de uma loja não mexe nos avisos de outra", async () => {
      await provar();
      mais(1_000);
      await admin.query("INSERT INTO platform.contacts (tenant_id, papel) VALUES ($1, 'cliente')", [outra]);
      await trocar(outra, "feita");
      assert.equal((await contacto.estado(loja)).estado, "provado");
      assert.equal(await contacto.passarPara(outra, telefone(NOVO)), false);
      assert.equal(await contacto.passarPara(loja, telefone(NOVO)), false);
    });
  });

  it("uma loja que falha não pára as outras", async () => {
    await admin.query(
      "INSERT INTO platform.owner_contacts (tenant_id, canal, endereco_enc, verificado_at) SELECT t, 'sms', $2, now() FROM unnest($1::uuid[]) t",
      [[loja, outra], Buffer.alloc(40, 1)],
    );
    await guardado(await encomenda());
    assert.deepEqual(await volta(), { lojas: 2, enviados: 0, falhas: 1 });
    // Sem conseguir ler o número, não fica um aviso que ninguém tentou mandar.
    assert.deepEqual(await avisos(), []);
  });

  it("os avisos de avaria do KAM-115 não contam o SMS, nem o número como contacto deles", async () => {
    await provar();
    await guardado(await encomenda());
    await volta();
    const desde = new Date(agora.getTime() - 86_400_000);
    const ligacao = await app.connect();
    try {
      const historico = await comTenant(ligacao, loja, () => ligacao.query(SQL_HISTORICO, [loja, desde]));
      assert.equal(historico.rows.length, 0);
    } finally {
      ligacao.release();
    }
    const lembretes = await batch.query(SQL_EPISODIOS_PARA_LEMBRETE, [desde, 2]);
    assert.ok(!lembretes.rows.some((l) => l.tenant_id === loja));
    const sem = await batch.query(SQL_TENANTS_SEM_CONTACTO);
    assert.ok(sem.rows.some((l) => l.id === loja));
  });
});
