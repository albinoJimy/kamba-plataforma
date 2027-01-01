/**
 * As mensagens-modelo de uma loja nova na Meta (KAM-550), contra a base e com uma Graph de papel com memória.
 *
 * ```text
 * pedir       uma vez, com o token da loja, e só com o número confirmado
 * lá estava   de outra loja da mesma conta, com outro texto, ou com um nome parecido
 * recusa      o motivo guardado, pela leitura e pelo aviso da Meta, e na métrica
 * corridas    um aviso durante a leitura, duas voltas ao mesmo tempo, uma volta morta a meio
 * avisos      os três do guia ao dono, um por tentativa de ligação
 * ```
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { after, before, beforeEach, describe, it } from "node:test";

import type pg from "pg";

import { ligar, poolDe } from "./apoio.ts";
import { AvisosDaMeta } from "../src/avisos_meta/aplicar.ts";
import { MetricasDosAvisosDaMeta } from "../src/avisos_meta/metricas.ts";
import { SQL_BLOQUEAR_TEMPLATE, SQL_ESTADO_DO_TEMPLATE } from "../src/outbound/consultas.ts";
import { varrerProvisionamentos } from "../src/provisioning/avanco.ts";
import {
  MODELOS_DA_META, MOTIVOS_DE_PARAGEM, SQL_MODELO_POR_APROVAR, colunasDosModelos, resumoDe, tratarModelos, type ModeloDaMeta, type VoltaDosModelos,
} from "../src/modelos_da_meta/index.ts";
import { tokenDoWabaPeloCofre as daLoja } from "../src/offboarding/index.ts";
import { cifrarToken, kekParaCifrar } from "../src/onboarding/cifra.ts";
import type { ConjuntoSql } from "../src/revisao/index.ts";
import { MODELOS_PARADOS, MODELO_POR_APROVAR, modelosDasLojas } from "../../../services/onboarding-web/src/lote/modelos.ts";
import { SQL_AVISOS_POR_DAR, SQL_ESCREVER_AVISOS_DO_GUIA } from "../../../services/onboarding-web/src/lote/documentos/avisos.ts";

const [RETOMA] = MODELOS_DA_META as [ModeloDaMeta];
const KEK = randomBytes(32).toString("base64");
const NA_KEK = kekParaCifrar("k1", `k1:${KEK}`);

interface NaConta { id: string; name: string; language: string; status: string; category: string; rejected_reason?: string; components: unknown }

describe("as mensagens-modelo de uma loja nova", () => {
  let admin: pg.Client;
  let lote: pg.Pool;
  const casos: string[] = [];
  const tenants: string[] = [];
  const cofre = new Map<string, string>();
  const cofreDosTokens = {
    get: async (ref: string) => cofre.get(ref) ?? assert.fail("referência desconhecida"),
    getRing: async () => [`k1:${KEK}`, null],
    versions: async () => ["k1"],
  } as never;

  /** A Meta: o que cada conta tem, e como responde a um pedido. */
  const contas = new Map<string, NaConta[]>();
  const chamadas: { metodo: string; waba: string; token: string; corpo: unknown }[] = [];
  let aoPedir: (nova: NaConta) => Response | NaConta = (n) => n;
  let antesDeListar: () => Promise<Response | void> = async () => {};
  let seguinte = 1;

  const naGraph = (async (url: string | URL | Request, init?: RequestInit) => {
    const u = new URL(String(url));
    assert.equal(u.hostname, "graph.facebook.com");
    const [, versao, waba, recurso] = u.pathname.split("/");
    assert.match(versao ?? "", /^v\d+\.\d+$/);
    assert.equal(recurso, "message_templates");
    const metodo = init?.method ?? "GET";
    const corpo = init?.body === undefined ? null : JSON.parse(String(init.body));
    chamadas.push({ metodo, waba: waba!, token: new Headers(init?.headers).get("authorization") ?? "", corpo });
    const conta = contas.get(waba!) ?? contas.set(waba!, []).get(waba!)!;
    if (metodo === "GET") {
      const r = await antesDeListar();
      if (r instanceof Response) return r;
      assert.match(u.searchParams.get("fields") ?? "", /rejected_reason/);
      return Response.json({ data: conta.filter((t) => t.name.includes(u.searchParams.get("name") ?? "")) });
    }
    if (conta.some((t) => t.name === corpo.name && t.language === corpo.language)) {
      return Response.json({ error: { code: 100, error_subcode: 2388024 } }, { status: 400 });
    }
    const nova = aoPedir({ id: String(900_000 + seguinte++), status: "PENDING", ...corpo });
    if (nova instanceof Response) return nova;
    conta.push(nova);
    return Response.json({ id: nova.id, status: nova.status, category: nova.category });
  }) as typeof fetch;

  const volta = (modelos?: readonly ModeloDaMeta[]): Promise<VoltaDosModelos> =>
    tratarModelos({
      lote: lote as unknown as ConjuntoSql,
      tokenDoWaba: daLoja({ bd: lote as unknown as ConjuntoSql, cofre: cofreDosTokens }),
      buscar: naGraph,
      ...(modelos === undefined ? {} : { modelos }),
    });

  async function loja(o: { waba?: string; confirmado?: boolean; estado?: string; canal?: string; fase?: string; ha?: string } = {}) {
    const numero = `10${String(Math.floor(Math.random() * 1e12)).padStart(12, "0")}`;
    const waba = o.waba ?? `waba-${randomUUID()}`;
    const c = await admin.query<{ id: string; tenant_id: string }>(
      `INSERT INTO platform.onboarding_case (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
       VALUES ($4, 'convite', 'Loja de ensaio', 'mercearia', $1, $2, $1, $3) RETURNING id::text AS id, tenant_id::text AS tenant_id`,
      [randomBytes(40), randomBytes(32), randomBytes(32), o.fase ?? "aguarda_es"],
    );
    const { id, tenant_id: tenant } = c.rows[0]!;
    casos.push(id);
    tenants.push(tenant);
    await admin.query("INSERT INTO platform.tenants (id, tipo, nome, estado) VALUES ($1, 'pme', 'Loja de ensaio', 'onboarding')", [tenant]);
    const ref = `meta_token_${randomUUID()}`;
    cofre.set(ref, cifrarToken(NA_KEK.chave, NA_KEK.kid, tenant, `token-de-${tenant}`));
    await admin.query(
      `INSERT INTO platform.tenant_channels (tenant_id, phone_number_id, waba_id, token_ref, channel_mode, estado, vertical)
       VALUES ($1, $2, $3, $4, 'cloud_only', $5, 'vendedor')`,
      [tenant, numero, waba, ref, o.canal ?? "ativo"],
    );
    await admin.query(
      `INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, phone_number_id, waba_id, numero_confirmado, iniciado_at, numero_ligado_at)
       VALUES ($1, $2, $3, $4, $5, $6, now() - $7::interval, now() - $7::interval)`,
      [id, tenant, o.estado ?? "verificado", numero, waba, o.confirmado ?? true, o.ha ?? "1 minute"],
    );
    return { id, tenant, waba, numero };
  }

  const ler = async (tenant: string) =>
    (await admin.query(
      `SELECT status, category, motivo, waba_id, meta_template_id, body_hash, bloqueado_em IS NOT NULL AS bloqueada
         FROM platform.message_templates WHERE tenant_id = $1 AND name = $2`, [tenant, RETOMA.nome])).rows[0];
  const maisTarde = (tenant: string, quanto = "25 hours") =>
    admin.query("UPDATE platform.message_templates SET tentado_at = now() - $2::interval WHERE tenant_id = $1", [tenant, quanto]);
  const metodos = (waba: string) => chamadas.filter((c) => c.waba === waba).map((c) => c.metodo);
  const naConta = (waba: string) => contas.get(waba)![0]!;
  const paradas = async (): Promise<Record<string, number>> => {
    await MODELOS_PARADOS.ler(lote as never, { error: () => assert.fail("a leitura falhou") });
    const linhas = [...MODELOS_PARADOS.exposicao().matchAll(/^loja_templates_parados\{motivo="(\w+)"\} (\d+)$/gm)];
    assert.equal(linhas.length, MOTIVOS_DE_PARAGEM.length);
    return Object.fromEntries(linhas.filter((l) => l[2] !== "0").map((l) => [l[1], Number(l[2])]));
  };
  const espera = async (): Promise<number> => {
    await MODELO_POR_APROVAR.ler(lote as never, { error: () => assert.fail("a leitura falhou") });
    const medida = Number(/^loja_template_por_aprovar_age_seconds (\S+)$/m.exec(MODELO_POR_APROVAR.exposicao())?.[1]);
    // A série é a do pacote compilado. A consulta é a da fonte, e as duas têm de dizer o mesmo.
    const daFonte = Number((await admin.query(SQL_MODELO_POR_APROVAR, [...colunasDosModelos()])).rows[0].valor);
    assert.ok(Math.abs(medida - daFonte) < 5, `${medida} e ${daFonte}`);
    return medida;
  };
  async function limpar(): Promise<void> {
    for (const t of ["onboarding_aviso", "onboarding_guia", "onboarding_gate"]) {
      await admin.query(`DELETE FROM platform.${t} WHERE onboarding_id = ANY($1::uuid[])`, [casos]);
    }
    for (const t of ["message_templates", "channel_quality_log", "tenant_channels"]) await admin.query(`DELETE FROM platform.${t} WHERE tenant_id = ANY($1::uuid[])`, [tenants]);
    await admin.query("DELETE FROM platform.onboarding_case WHERE id = ANY($1::uuid[])", [casos]);
    await admin.query("DELETE FROM platform.tenants WHERE id = ANY($1::uuid[])", [tenants]);
    casos.length = tenants.length = chamadas.length = 0;
    contas.clear();
    aoPedir = (n) => n;
    antesDeListar = async () => {};
  }

  before(async () => {
    admin = await ligar("admin");
    lote = poolDe("batch", 4);
  });
  beforeEach(limpar);
  after(async () => {
    await limpar();
    await admin.end();
    await lote.end();
  });

  it("pede-se uma vez, com o texto aprovado e o token da loja, e a aprovação lê-se na volta certa", async () => {
    const l = await loja();
    assert.deepEqual(await volta(), { pedidos: 1, parados: 0, falhas: [] });
    assert.deepEqual(metodos(l.waba), ["GET", "POST"]);
    assert.ok(chamadas.every((c) => c.token === `Bearer token-de-${l.tenant}`));
    assert.deepEqual(chamadas[1]!.corpo, {
      name: "retomar_conversa", language: "pt_PT", category: "UTILITY",
      components: [
        { type: "BODY", text: "Recebemos a sua mensagem e ainda não lhe conseguimos responder. Toque em Continuar para retomarmos a conversa." },
        { type: "BUTTONS", buttons: [{ type: "QUICK_REPLY", text: "Continuar" }] },
      ],
    });
    const pedida = { status: "pending", category: "utility", motivo: null, waba_id: l.waba, meta_template_id: naConta(l.waba).id, body_hash: resumoDe(RETOMA), bloqueada: false };
    assert.deepEqual(await ler(l.tenant), pedida);
    // Antes da hora não se pergunta, e depois dela não se pede outra vez.
    await maisTarde(l.tenant, "59 minutes");
    await volta();
    assert.equal(chamadas.length, 2);
    naConta(l.waba).status = "APPROVED";
    await maisTarde(l.tenant, "61 minutes");
    assert.deepEqual(await volta(), { pedidos: 0, parados: 0, falhas: [] });
    assert.deepEqual(await ler(l.tenant), { ...pedida, status: "approved" });
    // Decidida, só uma vez por dia.
    await maisTarde(l.tenant, "23 hours");
    await volta();
    assert.deepEqual(metodos(l.waba), ["GET", "POST", "GET"]);
    assert.deepEqual([await espera(), await paradas()], [0, {}]);
  });

  it("só uma loja com o número confirmado e vivo", async () => {
    await loja({ confirmado: false });
    await loja({ estado: "falhado" });
    await loja({ estado: "desligado" });
    await loja({ canal: "desligado" });
    await loja({ canal: "suspenso" });
    await loja({ fase: "cancelado" });
    const encerrada = await loja();
    await admin.query("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = $1", [encerrada.tenant]);
    // O guia aponta para a conta de outra loja, sem canal seu nela.
    const intrusa = await loja();
    await admin.query("UPDATE platform.onboarding_guia SET waba_id = 'waba-de-outra' WHERE onboarding_id = $1", [intrusa.id]);
    assert.deepEqual(await volta(), { pedidos: 0, parados: 0, falhas: [] });
    assert.equal(chamadas.length, 0);
    assert.equal(await espera(), 0, "o que não se pede também não conta");
  });

  it("duas lojas na mesma conta: pede-se uma vez, e as duas ficam com ela", async () => {
    const a = await loja();
    await volta();
    const b = await loja({ waba: a.waba });
    naConta(a.waba).status = "APPROVED";
    assert.equal((await volta()).pedidos, 0);
    assert.equal(chamadas.at(-1)!.token, `Bearer token-de-${b.tenant}`);
    assert.equal((await ler(b.tenant)).status, "approved");
    assert.equal((await ler(b.tenant)).meta_template_id, (await ler(a.tenant)).meta_template_id);
  });

  it("duas lojas novas da mesma conta na mesma volta: a que perde a corrida acaba com ela na seguinte", async () => {
    const a = await loja();
    const b = await loja({ waba: a.waba });
    // As duas perguntam antes de qualquer uma pedir.
    let chegaram = 0;
    let soltar = (): void => {};
    const juntas = new Promise<void>((r) => (soltar = r));
    antesDeListar = async () => {
      if ((chegaram += 1) === 2) soltar();
      await juntas;
    };
    const r = await volta();
    antesDeListar = async () => {};
    assert.deepEqual([r.pedidos, r.falhas], [1, ["ja_existe"]]);
    for (const l of [a, b]) await maisTarde(l.tenant, "11 minutes");
    assert.deepEqual((await volta()).falhas, []);
    assert.equal(contas.get(a.waba)!.length, 1);
    for (const l of [a, b]) assert.equal((await ler(l.tenant)).meta_template_id, naConta(a.waba).id);
  });

  it("uma que já lá estava com outro texto não sai, e solta-se quando o texto for o aprovado", async () => {
    const l = await loja();
    const componentes = [{ type: "BUTTONS", buttons: [{ type: "QUICK_REPLY", text: "Continuar" }] }, { type: "BODY", text: RETOMA.corpo }];
    const alheia = { id: "77", name: RETOMA.nome, language: "pt_PT", status: "APPROVED", category: "UTILITY" };
    for (const components of [
      [{ type: "BODY", text: "Compre já!" }, componentes[0]],
      [{ type: "BODY", text: RETOMA.corpo }],
      [...componentes, { type: "FOOTER", text: "Promoção" }],
    ]) {
      contas.set(l.waba, [{ ...alheia, components }]);
      assert.deepEqual(await volta(), { pedidos: 0, parados: 1, falhas: [] });
      assert.equal((await ler(l.tenant)).bloqueada, true);
      assert.deepEqual(await paradas(), { texto_diferente: 1 });
      await maisTarde(l.tenant);
    }
    contas.set(l.waba, [{ ...alheia, components: componentes }]);
    assert.equal((await volta()).parados, 0);
    const boa = await ler(l.tenant);
    assert.deepEqual([boa.status, boa.bloqueada], ["approved", false]);
  });

  it("um nome parecido ou noutro idioma não é a mesma mensagem", async () => {
    const l = await loja();
    const outra = { id: "78", status: "APPROVED", category: "UTILITY", components: [{ type: "BODY", text: "x" }] };
    contas.set(l.waba, [{ ...outra, name: `${RETOMA.nome}_v2`, language: "pt_PT" }, { ...outra, name: RETOMA.nome, language: "pt_BR" }]);
    assert.equal((await volta()).pedidos, 1);
  });

  it("a recusa fica com o motivo, conta-se por ele, e não se volta a pedir", async () => {
    const l = await loja();
    await volta();
    Object.assign(naConta(l.waba), { status: "REJECTED", rejected_reason: "TAG_CONTENT_MISMATCH" });
    await maisTarde(l.tenant);
    assert.deepEqual(await volta(), { pedidos: 0, parados: 1, falhas: [] });
    assert.deepEqual([(await ler(l.tenant)).status, (await ler(l.tenant)).motivo], ["rejected", "tag_content_mismatch"]);
    assert.deepEqual(await paradas(), { tag_content_mismatch: 1 });
    // Um motivo que a Meta invente amanhã conta-se na mesma, sem etiqueta nova.
    Object.assign(naConta(l.waba), { rejected_reason: "MOTIVO_NOVO" });
    await maisTarde(l.tenant);
    await volta();
    assert.deepEqual(await paradas(), { outro: 1 });
    Object.assign(naConta(l.waba), { rejected_reason: "NONE" });
    await maisTarde(l.tenant);
    await volta();
    assert.deepEqual(await paradas(), { sem_motivo: 1 });
    assert.deepEqual(metodos(l.waba).filter((m) => m === "POST"), ["POST"]);
    // A que volta a ser aprovada perde o motivo.
    Object.assign(naConta(l.waba), { status: "APPROVED", rejected_reason: "NONE" });
    await maisTarde(l.tenant);
    await volta();
    assert.deepEqual([(await ler(l.tenant)).motivo, await paradas()], [null, {}]);
  });

  it("em pausa, desactivada, em marketing e apagada: cada uma conta-se, e nenhuma se pede outra vez", async () => {
    const l = await loja();
    await volta();
    for (const [mudar, motivo] of [
      [{ status: "PAUSED" }, "em_pausa"],
      [{ status: "DISABLED" }, "desactivada"],
      [{ status: "APPROVED", category: "MARKETING" }, "marketing"],
    ] as const) {
      Object.assign(naConta(l.waba), mudar);
      await maisTarde(l.tenant);
      assert.equal((await volta()).parados, 1);
      assert.deepEqual(await paradas(), { [motivo]: 1 });
    }
    // Voltar a `utility` não levanta sozinho o bloqueio (critério 9 do KAM-015), nem à segunda leitura.
    Object.assign(naConta(l.waba), { category: "UTILITY" });
    for (let i = 0; i < 2; i += 1) {
      await maisTarde(l.tenant);
      await volta();
      assert.equal((await ler(l.tenant)).bloqueada, true);
    }
    await admin.query("UPDATE platform.message_templates SET bloqueado_em = NULL WHERE tenant_id = $1", [l.tenant]);
    contas.set(l.waba, []);
    await maisTarde(l.tenant);
    assert.deepEqual(await volta(), { pedidos: 0, parados: 1, falhas: [] });
    assert.deepEqual([(await ler(l.tenant)).status, await paradas()], ["disabled", { apagada_na_meta: 1 }]);
    assert.deepEqual(metodos(l.waba).filter((m) => m === "POST"), ["POST"]);
  });

  it("a pausa que é nossa, por qualidade a vermelho, não se levanta por a Meta a dizer aprovada", async () => {
    const l = await loja();
    await volta();
    naConta(l.waba).status = "APPROVED";
    await admin.query("UPDATE platform.message_templates SET status = 'paused', quality = 'red', tentado_at = NULL WHERE tenant_id = $1", [l.tenant]);
    await volta();
    assert.equal((await ler(l.tenant)).status, "paused");
  });

  it("uma leitura ou um pedido que falha não muda nada, não pára as outras lojas, e repete-se dez minutos depois", async () => {
    const respostas: readonly [() => Response, string][] = [
      [() => new Response("{}", { status: 500 }), "recusada_500"],
      [() => Response.json({ error: { code: 190 } }, { status: 401 }), "recusada_401_190"],
      [() => new Response("isto não é JSON"), "sem_json"],
      [() => Response.json({}), "sem_lista"],
      [() => Response.json({ data: [{ name: RETOMA.nome, language: "pt_PT", id: "1", status: "NOVO", category: "UTILITY", components: [{}] }] }), "estado_desconhecido"],
      [() => Response.json({ data: [{ name: RETOMA.nome, language: "pt_PT", id: "1", status: "APPROVED", category: "UTILITY" }] }), "sem_texto"],
      [() => Response.json({ data: [{ name: RETOMA.nome, language: "pt_PT", id: "1", status: "APPROVED", category: "NOVA", components: [{}] }] }), "categoria_desconhecida"],
      [() => Response.json({ data: [{ name: RETOMA.nome, language: "pt_PT", status: "APPROVED", category: "UTILITY", components: [{}] }] }), "sem_id"],
    ];
    for (const [resposta, codigo] of respostas) {
      const l = await loja();
      antesDeListar = async () => resposta();
      assert.deepEqual(await volta(), { pedidos: 0, parados: 0, falhas: [codigo] });
      assert.deepEqual([(await ler(l.tenant)).status, (await ler(l.tenant)).meta_template_id], ["pending", null], codigo);
      const antes = chamadas.length;
      await volta();
      assert.equal(chamadas.length, antes, "antes dos dez minutos não se repete");
    }
    antesDeListar = async () => {};
    const semToken = await loja();
    const { rows } = await admin.query("SELECT token_ref FROM platform.tenant_channels WHERE tenant_id = $1", [semToken.tenant]);
    const bom = cofre.get(rows[0].token_ref)!;
    cofre.set(rows[0].token_ref, cifrarToken(NA_KEK.chave, NA_KEK.kid, randomUUID(), "de outra loja"));
    aoPedir = () => Response.json({ error: { code: 100 } }, { status: 400 });
    for (const t of tenants) if (t !== semToken.tenant) await maisTarde(t, "11 minutes");
    const r = await volta();
    assert.deepEqual([r.pedidos, [...new Set(r.falhas)].sort()], [0, ["nao_abre", "recusada_400_100"]]);
    aoPedir = (n) => n;
    cofre.set(rows[0].token_ref, bom);
    for (const t of tenants) await maisTarde(t, "11 minutes");
    assert.deepEqual([(await volta()).pedidos], [respostas.length + 1]);
  });

  it("uma volta que morre entre o pedido e a escrita não pede duas vezes", async () => {
    const l = await loja();
    aoPedir = (n) => {
      contas.get(l.waba)!.push(n);
      throw new TypeError("a ligação caiu");
    };
    assert.deepEqual((await volta()).falhas, ["TypeError"]);
    aoPedir = (n) => n;
    await maisTarde(l.tenant, "11 minutes");
    assert.deepEqual(await volta(), { pedidos: 0, parados: 0, falhas: [] });
    assert.equal(contas.get(l.waba)!.length, 1);
    assert.equal((await ler(l.tenant)).meta_template_id, naConta(l.waba).id);
  });

  it("um aviso da Meta que chega durante a leitura ganha, e duas voltas ao mesmo tempo pedem uma vez", async () => {
    const l = await loja();
    await volta();
    await maisTarde(l.tenant);
    antesDeListar = async () => {
      await admin.query(SQL_ESTADO_DO_TEMPLATE, [l.tenant, RETOMA.nome, "pt_PT", "rejected", "scam"]);
    };
    await volta();
    assert.deepEqual([(await ler(l.tenant)).status, await paradas()], ["rejected", { scam: 1 }]);
    antesDeListar = async () => new Promise((r) => setTimeout(r, 50));
    const nova = await loja();
    await Promise.all([volta(), volta(), volta()]);
    assert.deepEqual(metodos(nova.waba), ["GET", "POST"]);
  });

  it("um aviso da conta que a loja deixou não toca na mensagem da conta nova", async () => {
    const l = await loja();
    await volta();
    const aplicar = new AvisosDaMeta({
      resolvedor: admin as never,
      naLoja: async (_t, trabalho) => trabalho(admin as never),
      metricas: new MetricasDosAvisosDaMeta(),
    });
    const aviso = (wabaId: string) => aplicar.tratar({
      kind: "message_template_status_update", eventKey: randomUUID(), recebidoEm: new Date().toISOString(),
      gestao: { wabaId, ocorridoEm: null, conteudo: { de: "template", nome: RETOMA.nome, idioma: "pt_PT", mudanca: { que: "estado", valor: "REJECTED", motivo: "SCAM" } } },
    } as never);
    await admin.query(
      `INSERT INTO platform.tenant_channels (tenant_id, phone_number_id, waba_id, token_ref, channel_mode, estado, vertical)
       VALUES ($1, $2, $3, $2, 'cloud_only', 'desligado', 'vendedor')`, [l.tenant, `antigo-${l.numero}`, `antiga-${l.waba}`]);
    assert.deepEqual(await aviso(`antiga-${l.waba}`), ["sem_canal"]);
    assert.equal((await ler(l.tenant)).status, "pending");
    assert.deepEqual(await aviso(l.waba), ["aplicado"]);
    assert.deepEqual([(await ler(l.tenant)).status, (await ler(l.tenant)).motivo], ["rejected", "scam"]);
  });

  it("um bloqueio por marketing não se levanta por o texto mudar, venha qual vier primeiro", async () => {
    const l = await loja();
    await volta();
    const certo = naConta(l.waba).components;
    const passo = async (mudar: Partial<NaConta>) => {
      Object.assign(naConta(l.waba), mudar);
      await maisTarde(l.tenant);
      await volta();
      return [(await ler(l.tenant)).category, (await ler(l.tenant)).bloqueada];
    };
    const outro = [{ type: "BODY", text: "Outro" }];
    assert.deepEqual(await passo({ status: "APPROVED", category: "MARKETING" }), ["marketing", true]);
    assert.deepEqual(await passo({ category: "UTILITY", components: outro }), ["marketing", true]);
    assert.deepEqual(await passo({ components: certo }), ["marketing", true]);

    const m = await loja();
    await volta();
    Object.assign(naConta(m.waba), { status: "APPROVED", components: outro });
    await maisTarde(m.tenant);
    await volta();
    for (const linhas of [1, 0]) assert.equal((await admin.query(SQL_BLOQUEAR_TEMPLATE, [m.tenant, RETOMA.nome, "pt_PT", "marketing"])).rows.length, linhas);
    naConta(m.waba).components = certo;
    await maisTarde(m.tenant);
    await volta();
    assert.deepEqual([(await ler(m.tenant)).category, (await ler(m.tenant)).bloqueada], ["marketing", true]);
  });

  it("a que volta a análise espera desde aí, e a escrita à mão conta", async () => {
    const l = await loja({ ha: "30 days" });
    await volta();
    naConta(l.waba).status = "APPROVED";
    await maisTarde(l.tenant);
    await volta();
    naConta(l.waba).status = "IN_APPEAL";
    await maisTarde(l.tenant);
    await volta();
    assert.ok((await espera()) < 60);
    await admin.query("UPDATE platform.message_templates SET pendente_at = now() - interval '3 days' WHERE tenant_id = $1", [l.tenant]);
    await maisTarde(l.tenant);
    await volta();
    assert.ok((await espera()) > 2 * 86_400, "outra leitura ainda pendente não recomeça a conta");
    await admin.query("UPDATE platform.message_templates SET waba_id = NULL, status = 'approved', meta_template_id = NULL WHERE tenant_id = $1", [l.tenant]);
    assert.equal(await espera(), 0);
  });

  it("os avisos do guia saem depois de o registo avançar sozinho", async () => {
    const l = await loja({ estado: "a_sincronizar", ha: "13 hours" });
    await varrerProvisionamentos({ lote: lote as never, limite: 50 });
    assert.equal((await admin.query("SELECT fase FROM platform.onboarding_case WHERE id = $1", [l.id])).rows[0].fase, "aguarda_catalogo");
    await lote.query(SQL_ESCREVER_AVISOS_DO_GUIA);
    assert.ok((await lote.query(SQL_AVISOS_POR_DAR, [100])).rows.some((a) => a["onboarding_id"] === l.id && a["aviso"] === "sincronizacao_lembrete"));
  });

  it("outra conta da Meta começa do princípio, e uma linha escrita à mão não perde o estado", async () => {
    const l = await loja();
    await volta();
    Object.assign(naConta(l.waba), { status: "REJECTED", rejected_reason: "SCAM" });
    await maisTarde(l.tenant);
    await volta();
    const nova = `waba-${randomUUID()}`;
    for (const t of ["onboarding_guia", "tenant_channels"]) await admin.query(`UPDATE platform.${t} SET waba_id = $2 WHERE tenant_id = $1`, [l.tenant, nova]);
    assert.deepEqual(await paradas(), {}, "a recusa era da conta antiga");
    assert.equal((await volta()).pedidos, 1);
    const linha = await ler(l.tenant);
    assert.deepEqual([linha.status, linha.motivo, linha.waba_id, linha.meta_template_id], ["pending", null, nova, naConta(nova).id]);

    const antiga = await loja();
    await admin.query(
      "INSERT INTO platform.message_templates (tenant_id, name, lang, category, status, body_hash) VALUES ($1, $2, 'pt_PT', 'utility', 'approved', 'à mão')",
      [antiga.tenant, RETOMA.nome],
    );
    antesDeListar = async () => new Response("{}", { status: 500 });
    await volta();
    assert.equal((await ler(antiga.tenant)).status, "approved", "a Meta em baixo não tira o que se sabia");
  });

  it("a espera conta também a que ninguém pediu, com o interruptor desligado", async () => {
    await loja({ ha: "50 hours" });
    const montar = (valor?: string) =>
      modelosDasLojas({ lote: lote as unknown as ConjuntoSql, cofreDosTokens, env: valor === undefined ? {} : { KAMBA_TEMPLATES_DA_LOJA: valor }, log: { info: () => {} }, buscar: naGraph });
    for (const v of [undefined, "", "desligada", "1"]) assert.equal(montar(v), null);
    const antes = await espera();
    assert.ok(antes >= 180_000 && antes < 180_100, String(antes));
    assert.deepEqual(await montar("ligada")!(), { pedidos: 1, parados: 0, falhas: [] });
    assert.ok((await espera()) < 100, "pedida, conta desde o pedido");
    await admin.query("UPDATE platform.message_templates SET pendente_at = now() - interval '49 hours' WHERE tenant_id = $1", [tenants[0]!]);
    assert.ok((await espera()) >= 176_400, "e por decidir ainda espera");
    naConta([...contas.keys()][0]!).status = "APPROVED";
    await maisTarde(tenants[0]!);
    await montar("ligada")!();
    assert.equal(await espera(), 0);
  });

  it("a aplicação continua sem poder criar uma mensagem", async () => {
    const app = await ligar("app");
    try {
      await assert.rejects(
        app.query("INSERT INTO platform.message_templates (tenant_id, name, lang, category, body_hash) VALUES ($1, 'x', 'pt_PT', 'utility', 'x')", [randomUUID()]),
        /permission denied/,
      );
      await assert.rejects(app.query("UPDATE platform.message_templates SET waba_id = 'x'"), /permission denied/);
    } finally {
      await app.end();
    }
    assert.equal(colunasDosModelos().length, 3);
  });

  it("os três avisos do guia escrevem-se do estado dele, um por tentativa, e o que já não vale não sai", async () => {
    const avisos = async (id: string) =>
      (await admin.query("SELECT aviso FROM platform.onboarding_aviso WHERE onboarding_id = $1 ORDER BY criado_at", [id])).rows.map((r) => r.aviso);
    const porDar = async (id: string) => (await lote.query(SQL_AVISOS_POR_DAR, [100])).rows.filter((r) => r.onboarding_id === id).map((r) => r.aviso);
    const mudar = (id: string, estado: string, motivo: string | null = null) =>
      admin.query("UPDATE platform.onboarding_guia SET estado = $2, motivo = $3, actualizado_at = now() WHERE onboarding_id = $1", [id, estado, motivo]);
    const cedo = await loja({ estado: "a_sincronizar", ha: "11 hours" });
    const l = await loja({ estado: "a_sincronizar", ha: "13 hours" });
    const aberta = await loja({ estado: "desligado", fase: "activo" });
    const preso = await loja({ estado: "falhado" });
    await admin.query("UPDATE platform.onboarding_guia SET motivo = 'numero_divergente' WHERE onboarding_id = $1", [preso.id]);
    for (let i = 0; i < 2; i += 1) await lote.query(SQL_ESCREVER_AVISOS_DO_GUIA);
    for (const x of [cedo, aberta, preso]) assert.deepEqual(await avisos(x.id), []);
    assert.deepEqual([await avisos(l.id), await porDar(l.id)], [["sincronizacao_lembrete"], ["sincronizacao_lembrete"]]);
    // Passou do prazo antes de o SMS sair: sai só o que é verdade agora.
    await mudar(l.id, "falhado", "sincronizacao_vencida");
    await lote.query(SQL_ESCREVER_AVISOS_DO_GUIA);
    assert.deepEqual(await porDar(l.id), ["sincronizacao_falhou"]);
    // O dono recomeça: nada há a dizer, e a tentativa nova pode falhar outra vez.
    await admin.query("UPDATE platform.onboarding_guia SET iniciado_at = clock_timestamp() WHERE onboarding_id = $1", [l.id]);
    await mudar(l.id, "iniciado");
    assert.deepEqual(await porDar(l.id), []);
    await mudar(l.id, "falhado", "sincronizacao_vencida");
    for (let i = 0; i < 2; i += 1) await lote.query(SQL_ESCREVER_AVISOS_DO_GUIA);
    assert.deepEqual(await porDar(l.id), ["sincronizacao_falhou"]);
    await mudar(l.id, "desligado");
    await lote.query(SQL_ESCREVER_AVISOS_DO_GUIA);
    assert.deepEqual(await porDar(l.id), ["reconectar"]);
    assert.deepEqual(await avisos(l.id), ["sincronizacao_lembrete", "sincronizacao_falhou", "sincronizacao_falhou", "reconectar"]);
    // Um SMS que falhou volta a tentar-se, e deixa de sair quando o registo já tem outro mais novo para dizer.
    const falhou = await loja({ estado: "a_sincronizar", ha: "11 hours" });
    await admin.query(
      `INSERT INTO platform.onboarding_aviso (onboarding_id, tenant_id, aviso, criado_at, tentativas, tentado_at)
       SELECT id, tenant_id, 'recurso_decidido', now() - interval '3 hours', 1, now() - interval '2 hours' FROM platform.onboarding_case WHERE id = $1`, [falhou.id]);
    assert.deepEqual(await porDar(falhou.id), ["recurso_decidido"]);
    await mudar(falhou.id, "desligado");
    await lote.query(SQL_ESCREVER_AVISOS_DO_GUIA);
    assert.deepEqual(await porDar(falhou.id), ["reconectar"]);
  });
});
