/**
 * O pagamento da loja à Meta contra a base (KAM-544): a declaração do dono como `kamba_app`, e a volta do `onboarding-lote`
 * como `kamba_batch`. Só a Graph é falsa.
 */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { after, before, beforeEach, describe, it } from "node:test";

import type pg from "pg";

import {
  AvisosEmMemoria,
  CapacidadeEmMemoria,
  GatesEmMemoria,
  PassoGuiado,
  RevisaoEmMemoria,
  SQL_PAGAMENTO_POR_FECHAR,
  guiaNaBase,
  quemConfirmaOCartao,
  vigiarPagamentos,
  type OpcoesDoPagamento,
  type VoltaDoPagamento,
} from "../src/guia/index.ts";
import { casosNaBase, type CifraDoCaso, type PoolDaInscricao } from "../src/inscricao/index.ts";
import { lerRegisto } from "../../../services/onboarding-web/src/lote/documentos/estado.ts";
import { apagarTenant, ligar, poolDe } from "./apoio.ts";

interface Loja {
  readonly caso: string;
  readonly tenant: string;
  readonly numero: string;
  readonly waba: string;
}

const entidade = (tipo: string, pode = "AVAILABLE", ...codigos: number[]) => ({
  entity_type: tipo, id: "1", can_send_message: pode,
  ...(codigos.length === 0 ? {} : { errors: codigos.map((error_code) => ({ error_code, error_description: "x", possible_solution: "y" })) }),
});
const estado = (...entities: unknown[]) => ({ health_status: { can_send_message: "AVAILABLE", entities } });
const LIMPA = estado(entidade("WABA"), entidade("BUSINESS"), entidade("APP"));
const COM_ERRO = estado(entidade("WABA", "BLOCKED", 141006), entidade("BUSINESS"), entidade("APP"));

describe("o pagamento da loja à Meta contra a base (KAM-544)", () => {
  let admin: pg.Client;
  let app: pg.Pool;
  let lote: pg.Client;
  let resposta: (waba: string) => unknown;
  let lidas: { readonly waba: string; readonly token: string }[] = [];
  const criadas: Loja[] = [];

  const buscar = (async (url: string | URL | Request, init?: RequestInit) => {
    const u = new URL(String(url));
    assert.equal(u.searchParams.get("fields"), "health_status");
    const waba = u.pathname.split("/").at(-1)!;
    lidas.push({ waba, token: new Headers(init?.headers).get("authorization") ?? "" });
    const r = await resposta(waba);
    return r instanceof Response ? r : Response.json({ id: waba, ...(r as object) });
  }) as typeof fetch;

  const volta = (extra: Partial<OpcoesDoPagamento> = {}): Promise<VoltaDoPagamento> =>
    vigiarPagamentos({ lote, quem: "dono", tokenDoWaba: async (w, t) => `${w}/${t}`, buscar, ...extra });

  const guia = (cartaoPeloDono = true): PassoGuiado =>
    new PassoGuiado({
      casos: casosNaBase({ pool: app as unknown as PoolDaInscricao, cifra: { decifrar: async () => "x", cifrar: async () => randomBytes(40) } as unknown as CifraDoCaso, anelDoPepper: [randomBytes(32)] }),
      repositorio: guiaNaBase({ pool: app as unknown as PoolDaInscricao }),
      capacidade: new CapacidadeEmMemoria(),
      ligador: { ligar: async () => ({ desfecho: "recusado", tentativaId: null }) },
      gates: new GatesEmMemoria(),
      revisao: new RevisaoEmMemoria(),
      pagamento: { verificar: async () => "desconhecido" },
      cartaoPeloDono,
      aviso: new AvisosEmMemoria(),
      anelDoPepper: [randomBytes(32)],
      chaveDaAssinatura: randomBytes(32),
      origem: "https://onb.exemplo",
      configId: "1",
    });

  async function loja(o: { readonly fase?: string; readonly guia?: string; readonly canal?: string } = {}): Promise<Loja> {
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
       VALUES ($1, $2, $3, $4, 'cloud_only', $5, 'vendedor')`,
      [tenant, l.numero, l.waba, `t-${tenant}`, o.canal ?? "ativo"],
    );
    await admin.query(
      `INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, phone_number_id, waba_id, iniciado_at, numero_ligado_at, numero_confirmado, sincronizado, actualizado_at)
       VALUES ($1, $2, $3, $4, $5, now() - interval '3 hours', now() - interval '3 hours', true, true, now() - interval '3 hours')`,
      [caso, tenant, o.guia ?? "verificado", l.numero, l.waba],
    );
    if (o.fase !== undefined) await fase(l, o.fase);
    return l;
  }

  /** A fase escreve-se por cima da matriz dos casos: aqui só interessa o que a volta faz com ela. */
  async function fase(l: Loja, para: string): Promise<void> {
    await admin.query("BEGIN");
    await admin.query("SET LOCAL session_replication_role = replica");
    await admin.query("UPDATE platform.onboarding_case SET fase = $2 WHERE id = $1", [l.caso, para]);
    await admin.query("COMMIT");
  }

  const ver = async (l: Loja) => {
    const r = await admin.query(
      `SELECT g.estado AS guia, x.ok, x.evidencia_ref AS porque, k.estado AS canal, k.motivo_restricao AS motivo
         FROM platform.onboarding_guia g JOIN platform.tenant_channels k ON k.tenant_id = g.tenant_id
         LEFT JOIN platform.onboarding_gate x ON x.onboarding_id = g.onboarding_id AND x.gate = 'meta_pagamento'
        WHERE g.onboarding_id = $1`, [l.caso]);
    const v = r.rows[0];
    return { passo: `${v.guia}/${v.ok}/${v.porque}`, canal: `${v.canal}/${v.motivo}` };
  };
  const passo = async (l: Loja): Promise<string> => (await ver(l)).passo;
  const canal = async (l: Loja): Promise<string> => (await ver(l)).canal;
  const avisos = async (l: Loja): Promise<unknown[]> =>
    (await admin.query("SELECT envelope->'payload' AS p FROM platform.events_outbox WHERE tenant_id = $1 AND tipo = 'channel.updated' ORDER BY ctid", [l.tenant])).rows.map((r) => r.p);
  /** Faz de conta que a declaração e as leituras foram há mais tempo. */
  const envelhecer = (l: Loja, quanto: string) =>
    admin.query(
      `UPDATE platform.onboarding_guia SET pagamento_declarado_em = pagamento_declarado_em - $2::interval,
              pagamento_lido_em = pagamento_lido_em - $2::interval, pagamento_tentado_em = pagamento_tentado_em - $2::interval WHERE onboarding_id = $1`, [l.caso, quanto]);
  const declarar = async (l: Loja) => guia().verificarPagamento(l.caso);
  const espera = async (): Promise<number> => (await lote.query<{ valor: number }>(SQL_PAGAMENTO_POR_FECHAR)).rows[0]!.valor;

  async function limpar(): Promise<void> {
    for (const l of criadas.splice(0)) {
      for (const t of ["onboarding_gate", "onboarding_guia"]) await admin.query(`DELETE FROM platform.${t} WHERE onboarding_id = $1`, [l.caso]);
      await admin.query("DELETE FROM platform.events_outbox WHERE tenant_id = $1", [l.tenant]);
      await admin.query("DELETE FROM platform.tenant_channels WHERE tenant_id = $1", [l.tenant]);
      await admin.query("DELETE FROM platform.onboarding_case WHERE id = $1", [l.caso]);
      await apagarTenant(admin, l.tenant);
    }
  }

  before(async () => {
    app = poolDe("app", 2);
    [admin, lote] = await Promise.all([ligar("admin"), ligar("batch")]);
  });
  after(async () => {
    await limpar();
    await Promise.all([admin.end(), app.end(), lote.end()]);
  });
  beforeEach(async () => {
    await limpar();
    resposta = () => LIMPA;
    lidas = [];
  });

  it("o dono diz, a Meta não mostra erro, e o passo fecha sem ele repetir nada", async () => {
    const l = await loja();
    assert.deepEqual(await volta(), { verdes: 0, vermelhos: 0, limitadas: 0, soltas: 0, falhas: [] });
    assert.deepEqual(lidas, [], "sem declaração não se lê nem se escreve nada");
    assert.equal(await passo(l), "verificado/null/null");
    assert.deepEqual(await declarar(l), { estado: "declarado", verde: false, alternativa: null });
    assert.equal(await passo(l), "verificado/null/null", "a palavra do dono, sozinha, não dá verde");
    assert.deepEqual(await volta(), { verdes: 1, vermelhos: 0, limitadas: 0, soltas: 0, falhas: [] });
    assert.deepEqual(lidas, [{ waba: l.waba, token: `Bearer ${l.waba}/${l.tenant}` }]);
    assert.equal(await passo(l), "pronto/true/declarado_sem_erro");
    // Repetir o toque não reabre um passo fechado, e a volta seguinte não lê nem mexe.
    assert.deepEqual(await declarar(l), { estado: "declarado", verde: true, alternativa: null });
    assert.deepEqual(await volta(), { verdes: 0, vermelhos: 0, limitadas: 0, soltas: 0, falhas: [] });
    assert.equal(lidas.length, 1);
    assert.equal(await passo(l), "pronto/true/declarado_sem_erro");
  });

  it("com o erro de pagamento fica vermelho, lê-se outra vez dez minutos depois, e fecha quando ele desaparece", async () => {
    const l = await loja();
    resposta = () => COM_ERRO;
    await declarar(l);
    assert.equal((await volta()).vermelhos, 1);
    assert.equal(await passo(l), "verificado/false/erro_de_pagamento");
    assert.equal((await guia().abrir(l.caso)).pagamento, "com_erro");
    resposta = () => LIMPA;
    await volta();
    assert.equal(lidas.length, 1, "ainda não passaram dez minutos");
    await envelhecer(l, "11 minutes");
    assert.equal((await volta()).verdes, 1);
    assert.equal(await passo(l), "pronto/true/declarado_sem_erro");
    assert.equal((await guia().abrir(l.caso)).pagamento, "limpo");
  });

  it("com erro, o dono que toca outra vez é lido já", async () => {
    const l = await loja();
    resposta = () => COM_ERRO;
    await declarar(l);
    await volta();
    resposta = () => LIMPA;
    await declarar(l);
    assert.equal((await guia().abrir(l.caso)).pagamento, "por_ler");
    assert.equal((await volta()).verdes, 1);
  });

  it("o erro que aparece antes de a loja abrir volta a pôr o passo vermelho", async () => {
    const l = await loja();
    await declarar(l);
    await volta();
    resposta = () => COM_ERRO;
    await envelhecer(l, "23 hours");
    await volta();
    assert.equal(lidas.length, 1, "uma leitura sem erro vale 24 horas");
    await envelhecer(l, "2 hours");
    await volta();
    assert.equal(await passo(l), "verificado/false/erro_de_pagamento");
  });

  const naoDecidem: readonly (readonly [string, () => unknown, string])[] = [
    ["uma recusa", () => new Response("{}", { status: 400 }), "recusada_400"],
    ["uma resposta sem o campo", () => ({}), "sem_a_conta"],
    ["uma resposta sem a conta", () => estado(entidade("APP")), "sem_a_conta"],
    ["a resposta de outra conta", () => ({ ...LIMPA, id: "outra" }), "outra_conta"],
    ["uma conta bloqueada por outra razão", () => estado(entidade("WABA", "BLOCKED", 131031)), "conta_bloqueada"],
    ["uma conta limitada sem dizer porquê", () => estado(entidade("WABA", "LIMITED")), "conta_por_perceber"],
    ["o tempo esgotado", () => Promise.reject(new DOMException("x", "TimeoutError")), "TimeoutError"],
  ];
  for (const [nome, fazer, codigo] of naoDecidem) {
    it(`${nome} não dá verde, diz-se, e repete-se`, async () => {
      const l = await loja();
      resposta = fazer;
      await declarar(l);
      assert.deepEqual((await volta()).falhas, [codigo]);
      assert.equal(await passo(l), "verificado/false/por_ler");
      await volta();
      assert.equal(lidas.length, 1);
      resposta = () => LIMPA;
      await envelhecer(l, "11 minutes");
      await volta();
      assert.equal(await passo(l), "pronto/true/declarado_sem_erro");
    });
  }

  it("uma leitura que falha não apaga a que respondeu", async () => {
    const l = await loja();
    await declarar(l);
    await volta();
    resposta = () => new Response("{}", { status: 500 });
    await envelhecer(l, "25 hours");
    assert.deepEqual((await volta()).falhas, ["recusada_500"]);
    assert.equal(await passo(l), "pronto/true/declarado_sem_erro");
    // Mas não vale para sempre: três dias sem resposta, e já não se sabe.
    await envelhecer(l, "48 hours");
    await volta();
    assert.equal(await passo(l), "verificado/false/por_ler");
    assert.equal((await guia().abrir(l.caso)).pagamento, "sem_resposta");
  });

  it("uma hora sem resposta deixa de dizer ao dono que não tem de fazer nada", async () => {
    const l = await loja();
    resposta = () => new Response("{}", { status: 400 });
    await declarar(l);
    await volta();
    assert.equal((await guia().abrir(l.caso)).pagamento, "por_ler");
    await envelhecer(l, "61 minutes");
    assert.equal((await guia().abrir(l.caso)).pagamento, "sem_resposta");
  });

  it("com o número caído o dono não declara, porque a conta não se lia", async () => {
    const l = await loja({ guia: "desligado" });
    assert.deepEqual(await declarar(l), { estado: "desconhecido", verde: false, alternativa: null });
    assert.equal((await guia().abrir(l.caso)).pagamento, "por_declarar");
  });

  it("uma loja aberta que liga outra conta não fica presa pelo erro da antiga, e a nova também se vigia", async () => {
    const l = await loja({ fase: "activo" });
    resposta = () => COM_ERRO;
    assert.equal((await volta()).limitadas, 1, "uma loja aberta vigia-se sem ninguém ter declarado nada");
    const nova = `W${randomUUID().slice(0, 18)}`;
    await admin.query("UPDATE platform.onboarding_guia SET waba_id = $2, pagamento_tentado_em = now() WHERE onboarding_id = $1", [l.caso, nova]);
    await admin.query("UPDATE platform.tenant_channels SET waba_id = $2 WHERE tenant_id = $1", [l.tenant, nova]);
    assert.equal((await volta()).soltas, 1, "o erro lido é da conta antiga");
    assert.equal(await canal(l), "ativo/null");
    await envelhecer(l, "11 minutes");
    assert.equal((await volta()).limitadas, 1);
    assert.equal(lidas.at(-1)!.waba, nova);
  });

  it("desligar desfaz: o verde volta a vermelho, o canal solta-se, e nada se lê", async () => {
    const [a, b] = [await loja(), await loja()];
    await declarar(a);
    resposta = (w) => (w === b.waba ? COM_ERRO : LIMPA);
    await fase(b, "activo");
    await volta();
    assert.deepEqual([await passo(a), await canal(b)], ["pronto/true/declarado_sem_erro", "restrito/payment_method"]);
    lidas = [];
    assert.deepEqual(await volta({ quem: null }), { verdes: 0, vermelhos: 1, limitadas: 0, soltas: 1, falhas: [] });
    assert.deepEqual([await passo(a), await canal(b)], ["verificado/false/por_declarar", "ativo/null"]);
    await envelhecer(a, "11 minutes");
    assert.deepEqual(await volta({ quem: null }), { verdes: 0, vermelhos: 0, limitadas: 0, soltas: 0, falhas: [] });
    assert.deepEqual(lidas, []);
  });

  it("a página de registo manda juntar o cartão até o dono o dizer, e outra vez se houver erro", async () => {
    const l = await loja({ fase: "aguarda_teste" });
    const etapa = async (ligada = true) => (await lerRegisto(lote as never, l.caso, ligada))?.fase;
    assert.deepEqual([await etapa(), await etapa(false)], ["cartao", "aguarda_teste"]);
    resposta = () => COM_ERRO;
    await declarar(l);
    assert.equal(await etapa(), "aguarda_teste");
    await volta();
    assert.equal(await etapa(), "cartao");
    resposta = () => LIMPA;
    await declarar(l);
    await volta();
    assert.equal(await etapa(), "aguarda_teste");
  });

  it("limitada por razões que não são o pagamento não prende, e o erro conta venha de que entidade vier", async () => {
    const [a, b] = [await loja(), await loja()];
    resposta = (w) => (w === a.waba ? estado(entidade("WABA", "LIMITED", 141010)) : estado(entidade("WABA"), entidade("BUSINESS", "BLOCKED", 141006)));
    await declarar(a);
    await declarar(b);
    await volta();
    assert.deepEqual([await passo(a), await passo(b)], ["pronto/true/declarado_sem_erro", "verificado/false/erro_de_pagamento"]);
  });

  it("sem o token da loja diz-se, e as outras lojas correm na mesma", async () => {
    const [a, b] = [await loja(), await loja()];
    await declarar(a);
    await declarar(b);
    const v = await volta({ tokenDoWaba: async (w) => {
      if (w === a.waba) throw Object.assign(new Error("x"), { motivo: "sem_token" });
      return "t";
    } });
    assert.deepEqual([v.verdes, v.vermelhos, v.falhas], [1, 1, ["sem_token"]]);
    assert.equal(await passo(a), "verificado/false/por_ler");
  });

  it("outra conta ligada depois pede outra declaração, e a leitura da antiga não vale", async () => {
    const l = await loja();
    await declarar(l);
    await volta();
    const nova = `W${randomUUID().slice(0, 18)}`;
    await admin.query("UPDATE platform.onboarding_guia SET waba_id = $2 WHERE onboarding_id = $1", [l.caso, nova]);
    await admin.query("UPDATE platform.tenant_channels SET waba_id = $2 WHERE tenant_id = $1", [l.tenant, nova]);
    await volta();
    assert.equal(await passo(l), "verificado/false/por_declarar");
    assert.equal((await guia().abrir(l.caso)).pagamento, "por_declarar");
    resposta = () => COM_ERRO;
    await declarar(l);
    assert.equal((await guia().abrir(l.caso)).pagamento, "por_ler");
    await volta();
    assert.equal(await passo(l), "verificado/false/erro_de_pagamento");
  });

  it("uma resposta que chega depois de outra declaração não se escreve", async () => {
    const l = await loja();
    await declarar(l);
    resposta = async () => {
      await declarar(l);
      return LIMPA;
    };
    await volta();
    assert.equal(await passo(l), "verificado/false/por_ler");
  });

  it("uma loja aberta com o erro fica limitada e o dono avisado uma vez; sem ele volta, e avisa-se outra", async () => {
    const l = await loja();
    await declarar(l);
    await volta();
    await fase(l, "activo");
    resposta = () => COM_ERRO;
    await envelhecer(l, "25 hours");
    assert.equal((await volta()).limitadas, 1);
    assert.equal(await canal(l), "restrito/payment_method");
    assert.equal(await passo(l), "pronto/true/declarado_sem_erro", "o passo de uma loja aberta não se reescreve");
    const aviso = { phone_number_id: l.numero, motivo: "payment_method" };
    assert.deepEqual(await avisos(l), [aviso]);
    await envelhecer(l, "11 minutes");
    assert.equal((await volta()).limitadas, 0);
    assert.deepEqual(await avisos(l), [aviso]);
    resposta = () => LIMPA;
    await envelhecer(l, "11 minutes");
    assert.equal((await volta()).soltas, 1);
    assert.equal(await canal(l), "ativo/null");
    assert.deepEqual(await avisos(l), [aviso, aviso]);
  });

  it("não solta o que outra regra prendeu, e com a qualidade vermelha continua restrito e di-lo", async () => {
    const [a, b] = [await loja(), await loja()];
    for (const l of [a, b]) {
      await declarar(l);
      await fase(l, "activo");
    }
    await admin.query("UPDATE platform.tenant_channels SET estado = 'restrito', motivo_restricao = 'policy' WHERE tenant_id = $1", [a.tenant]);
    await admin.query("UPDATE platform.tenant_channels SET estado = 'restrito', motivo_restricao = 'payment_method', quality_rating = 'red' WHERE tenant_id = $1", [b.tenant]);
    await volta();
    assert.deepEqual([await canal(a), await canal(b)], ["restrito/policy", "restrito/quality"]);
  });

  it("não lê um canal desligado, um caso rejeitado nem uma loja encerrada", async () => {
    const [a, b, c] = [await loja({ canal: "desligado" }), await loja(), await loja()];
    for (const l of [a, b, c]) await declarar(l);
    await fase(b, "rejeitado");
    await admin.query("UPDATE platform.tenants SET estado = 'encerrado' WHERE id = $1", [c.tenant]);
    await volta();
    assert.deepEqual(lidas, []);
    assert.deepEqual([await passo(b), await passo(c)], ["verificado/null/null", "verificado/null/null"]);
    assert.equal(await passo(a), "verificado/false/por_ler");
  });

  it("o que a equipa disse não vale quando quem confirma é o dono", async () => {
    const l = await loja();
    await declarar(l);
    await admin.query("UPDATE platform.onboarding_guia SET pagamento_declarado_por = 'equipa' WHERE onboarding_id = $1", [l.caso]);
    await volta();
    assert.deepEqual(lidas, []);
    assert.equal(await passo(l), "verificado/false/por_declarar");
  });

  it("a espera conta as lojas a que só falta o pagamento, também com tudo desligado", async () => {
    assert.equal(await espera(), 0);
    const l = await loja();
    const antes = await espera();
    assert.ok(antes >= 3 * 3600 && antes < 3 * 3600 + 120, String(antes));
    resposta = () => COM_ERRO;
    await declarar(l);
    await volta();
    await admin.query("UPDATE platform.onboarding_guia SET actualizado_at = now() WHERE onboarding_id = $1", [l.caso]);
    assert.ok((await espera()) >= antes, "tentar, ou repetir o pré-voo, não recomeça a conta");
    resposta = () => LIMPA;
    await declarar(l);
    await volta();
    assert.equal(await espera(), 0);
  });

  it("a espera conta também a loja aberta que deixou de responder, desde a última resposta", async () => {
    const l = await loja({ fase: "activo" });
    await volta();
    assert.equal(await espera(), 0);
    resposta = () => new Response("{}", { status: 400 });
    await envelhecer(l, "80 hours");
    await volta();
    const valor = await espera();
    assert.ok(valor > 79 * 3600 && valor < 81 * 3600, String(valor));
    await admin.query("UPDATE platform.tenant_channels SET estado = 'desligado' WHERE tenant_id = $1", [l.tenant]);
    assert.equal(await espera(), 0);
  });

  it("desligado, o toque faz o que fazia: vermelho, e nada fica declarado", async () => {
    const l = await loja();
    assert.deepEqual(await guia(false).verificarPagamento(l.caso), { estado: "desconhecido", verde: false, alternativa: "mps" });
    assert.equal((await guia().abrir(l.caso)).pagamento, "por_declarar");
  });

  it("sem número ligado, o dono não declara nada", async () => {
    const l = await loja({ guia: "pre_voo" });
    await admin.query("UPDATE platform.onboarding_guia SET waba_id = NULL WHERE onboarding_id = $1", [l.caso]);
    assert.deepEqual(await declarar(l), { estado: "desconhecido", verde: false, alternativa: null });
  });

  it("a aplicação não escreve o que a Meta mostrou, e o lote não declara", async () => {
    await assert.rejects(app.query("UPDATE platform.onboarding_guia SET pagamento_lido = 'limpo'"), /permission denied/);
    await assert.rejects(app.query("UPDATE platform.onboarding_guia SET pagamento_lido_em = now()"), /permission denied/);
    await assert.rejects(lote.query("UPDATE platform.onboarding_guia SET pagamento_declarado_em = now()"), /permission denied/);
  });

  it("o que a Meta mostrou antes de o dono dizer não conta para a palavra dele", async () => {
    const l = await loja();
    await admin.query(
      "UPDATE platform.onboarding_guia SET pagamento_lido = 'limpo', pagamento_lido_em = now() - interval '1 hour', pagamento_lido_waba_id = waba_id WHERE onboarding_id = $1", [l.caso]);
    await declarar(l);
    resposta = () => new Response("{}", { status: 500 });
    await volta();
    assert.equal(await passo(l), "verificado/false/por_ler");
  });

  it("uma loja a encerrar não se lê, e com o encerramento cancelado volta a ler-se", async () => {
    const l = await loja();
    await declarar(l);
    await admin.query("INSERT INTO platform.offboarding_run (tenant_id, fase, estado, prazo_at) VALUES ($1, 'canal', 'pendente', now())", [l.tenant]);
    try {
      await volta();
      assert.deepEqual(lidas, []);
      await admin.query("UPDATE platform.offboarding_run SET estado = 'cancelada' WHERE tenant_id = $1", [l.tenant]);
      await volta();
      assert.equal(lidas.length, 1);
    } finally {
      await admin.query("DELETE FROM platform.offboarding_run WHERE tenant_id = $1", [l.tenant]);
    }
  });

  it("o erro numa loja por abrir prende o passo, e não mexe no canal nem avisa o dono", async () => {
    const l = await loja();
    await declarar(l);
    resposta = () => COM_ERRO;
    assert.equal((await volta()).limitadas, 0);
    assert.equal(await canal(l), "ativo/null");
    assert.deepEqual(await avisos(l), []);
  });

  it("a variável vazia desliga, e um valor que não se conhece pára o arranque", () => {
    assert.equal(quemConfirmaOCartao({}), null);
    assert.equal(quemConfirmaOCartao({ KAMBA_CARTAO_DA_META: " " }), null);
    assert.equal(quemConfirmaOCartao({ KAMBA_CARTAO_DA_META: "dono" }), "dono");
    assert.throws(() => quemConfirmaOCartao({ KAMBA_CARTAO_DA_META: "equipa" }), /so aceita: dono/);
  });
});
