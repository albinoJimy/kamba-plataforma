/**
 * O número para SMS no painel (KAM-483), pela superfície HTTP, e quem manda os SMS no lote. O que
 * vai à base mede-se em `packages/core-ts/tests_bd/avisos_sms.bd.test.ts`.
 */

import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { test } from "node:test";
import vm from "node:vm";

import { MetricasDoSms, type EstadoDoContacto } from "@kamba/core-ts/avisos";
import { ContadoresEmMemoria, type Telefone } from "@kamba/core-ts/inscricao";

import { smsAoDono, voltaDoSms } from "../src/lote/processo.ts";
import { GUIAO_DOS_AVISOS, paginaDosAvisos, type OpcoesDosAvisosPorSms } from "../src/painel/avisos_sms.ts";
import { CanalEmMemoria } from "../src/painel/canal.ts";
import { ComercioEmMemoria } from "../src/painel/comercio.ts";
import { moldura } from "../src/painel/pagina.ts";
import { LIMITE_POR_REDE, rotasDoPainel } from "../src/painel/rotas.ts";
import { NOME_DO_COOKIE_DO_PAINEL, RevogacoesEmMemoria, cunharSessao, novaSessao } from "../src/painel/sessao.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const DONO = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";
const SEGREDO = new Uint8Array(32).fill(7);
const INICIO = new Date("2026-12-24T09:00:00.000Z");
const COOKIE = `${NOME_DO_COOKIE_DO_PAINEL}=${cunharSessao(novaSessao(TENANT, DONO, INICIO), SEGREDO)}`;
const POR_PROVAR: EstadoDoContacto = { estado: "por_provar", numeroMascarado: "••• ••• 789" };

class Duplo {
  readonly pedidos: unknown[][] = [];
  vista: EstadoDoContacto = { estado: "nenhum" };
  recusa: "intervalo" | "frequencia" | "orcamento" | null = null;
  async estado(tenant: string): Promise<EstadoDoContacto> {
    this.pedidos.push(["estado", tenant]);
    return this.vista;
  }
  async pedir(tenant: string, telefone: Telefone) {
    this.pedidos.push(["pedir", tenant, telefone.revelar()]);
    return this.recusa === null ? ({ enviado: true } as const) : ({ enviado: false, recusa: this.recusa } as const);
  }
  async confirmar(tenant: string, codigo: string, sessaoDesde: Date) {
    // A hora da sessão, e não a de agora: é ela que diz se ainda é o dono (KAM-552).
    assert.equal(sessaoDesde.getTime(), INICIO.getTime());
    this.pedidos.push(["confirmar", tenant, codigo]);
    return codigo === "123456" ? ("acertou" as const) : ("errou" as const);
  }
  async retirar(tenant: string): Promise<void> {
    this.pedidos.push(["retirar", tenant]);
  }
}

function montar(contacto: Duplo | null = new Duplo()) {
  const avisosPorSms: OpcoesDosAvisosPorSms | undefined =
    contacto === null ? undefined : { contacto, anelDoPepper: [SEGREDO, null], contadores: new ContadoresEmMemoria() };
  const app = rotasDoPainel({
    comercio: new ComercioEmMemoria(),
    avisosPorSms,
    canal: new CanalEmMemoria(),
    revogacoes: new RevogacoesEmMemoria(),
    casos: { porId: async (id) => (id === DONO ? { tenantId: TENANT, fase: "activo" } : null) },
    anelDaAssinatura: [SEGREDO, null],
    relogio: () => INICIO,
  });
  const pedir = (caminho: string, corpo?: unknown, cabecalhos: Record<string, string> = { cookie: COOKIE }) =>
    app.fetch(
      new Request(`http://127.0.0.1/painel/avisos${caminho}`, {
        method: corpo === undefined ? "GET" : "POST",
        headers: corpo === undefined ? cabecalhos : { "content-type": "application/json", ...cabecalhos },
        ...(corpo === undefined ? {} : { body: JSON.stringify(corpo) }),
      }),
    );
  return { pedir, contacto: contacto as Duplo };
}

test("sem a flag as quatro rotas dão 404, e sem sessão 401, sem tocar em nada", async () => {
  const desligada = montar(null);
  const ligada = montar();
  for (const [caminho, corpo] of [["", undefined], ["", {}], ["/confirmar", {}], ["/retirar", {}]] as const) {
    assert.equal((await desligada.pedir(caminho, corpo)).status, 404);
    assert.equal((await ligada.pedir(caminho, corpo, {})).status, 401);
  }
  assert.deepEqual(ligada.contacto.pedidos, []);
});

test("gravar normaliza o número e usa o tenant da sessão; um número que não é de Angola não passa", async () => {
  const { pedir, contacto } = montar();
  assert.equal((await pedir("", { telefone: "923 456 789", tenant_id: "outro" })).status, 200);
  assert.deepEqual(contacto.pedidos, [["pedir", TENANT, "+244923456789"]]);
  for (const telefone of ["+351912345678", "12", null]) {
    const r = await pedir("", { telefone });
    assert.deepEqual([r.status, await r.json()], [400, { erro: "campo" }]);
  }
  contacto.recusa = "frequencia";
  assert.equal((await pedir("", { telefone: "923456789" })).status, 429);
});

test("o código certo liga, o errado diz que não, e retirar não gasta do limite", async () => {
  const { pedir, contacto } = montar();
  assert.equal((await pedir("/confirmar", { codigo: "123456" })).status, 200);
  const errado = await pedir("/confirmar", { codigo: "000000" });
  assert.deepEqual([errado.status, await errado.json()], [422, { erro: "codigo" }]);
  assert.equal((await pedir("/confirmar", { codigo: 123456 })).status, 400);
  for (let i = 0; i < LIMITE_POR_REDE; i += 1) await pedir("/confirmar", { codigo: "000000" });
  assert.equal((await pedir("/confirmar", { codigo: "123456" })).status, 429);
  for (let i = 0; i <= LIMITE_POR_REDE; i += 1) assert.equal((await pedir("/retirar", {})).status, 200);
  assert.deepEqual(contacto.pedidos.at(-1), ["retirar", TENANT]);
});

test("só JSON: um formulário de outra página não muda o número", async () => {
  const { pedir, contacto } = montar();
  const r = await pedir("", { telefone: "923456789" }, { cookie: COOKIE, "content-type": "text/plain" });
  assert.equal(r.status, 400);
  assert.deepEqual(contacto.pedidos, []);
});

test("a página diz em que ponto está, com o número mascarado e o formulário que cabe", async () => {
  const { pedir, contacto } = montar();
  const vazia = await (await pedir("")).text();
  assert.match(vazia, /Ainda não há nenhum número/);
  assert.doesNotMatch(vazia, /id="codigo"|id="retirar"/);
  contacto.vista = POR_PROVAR;
  const falta = await (await pedir("")).text();
  assert.match(falta, /••• ••• 789/);
  assert.match(falta, /id="codigo"/);
  const provado = paginaDosAvisos("n", { ...POR_PROVAR, estado: "provado" });
  assert.match(provado, /estão ligados/);
  assert.doesNotMatch(provado, /id="codigo"/);
  assert.match(paginaDosAvisos("n", { ...POR_PROVAR, estado: "recusado" }), /foi recusado/);
  const deAntes = paginaDosAvisos("n", { estado: "do_anterior" });
  assert.match(deAntes, /mudou de número/);
  assert.match(deAntes, /id="numero"/);
  assert.doesNotMatch(deAntes, /••• |id="codigo"/);
  const ilegivel = paginaDosAvisos("n", { estado: "ilegivel" });
  assert.match(ilegivel, /não conseguimos ler/);
  assert.match(ilegivel, /id="numero"/);
  assert.match(ilegivel, /id="retirar"/);
  assert.doesNotThrow(() => new vm.Script(GUIAO_DOS_AVISOS));
});

test("o menu só mostra a página com a flag ligada", () => {
  const antes = process.env["KAMBA_AVISOS_POR_SMS"];
  try {
    delete process.env["KAMBA_AVISOS_POR_SMS"];
    assert.doesNotMatch(moldura("n", "t", ""), /\/painel\/avisos/);
    process.env["KAMBA_AVISOS_POR_SMS"] = "ligada";
    assert.match(moldura("n", "t", ""), /href="\/painel\/avisos"/);
  } finally {
    if (antes === undefined) delete process.env["KAMBA_AVISOS_POR_SMS"];
    else process.env["KAMBA_AVISOS_POR_SMS"] = antes;
  }
});

const nenhum = { query: async () => ({ rows: [] }), connect: async () => assert.fail("ligou-se à base") } as never;
const CHAVES = {
  KAMBA_AVISOS_POR_SMS: "ligada",
  KAMBA_SECRET_KEK_CONTACTO_DONO: `k1:${randomBytes(32).toString("base64")}`,
  KAMBA_SECRET_PEPPER_SMS_DESTINO: randomBytes(32).toString("base64"),
};

test("no lote: sem a flag cala-se; em produção, ou sem uma chave, fica desligado e diz porquê", async () => {
  const montarSms = async (ambiente: "staging" | "prod", env: Record<string, string>) => {
    const ditos: unknown[] = [];
    const log = { error: (c?: object) => void ditos.push((c as { outcome: string }).outcome) } as never;
    const r = await smsAoDono({ lote: nenhum, app: nenhum, ambiente, env, metricas: new MetricasDoSms(), log });
    return { ligado: r !== null, ditos };
  };
  assert.deepEqual(await montarSms("staging", CHAVES), { ligado: true, ditos: [] });
  assert.deepEqual(await montarSms("prod", { ...CHAVES, KAMBA_AVISOS_POR_SMS: "" }), { ligado: false, ditos: [] });
  assert.deepEqual(await montarSms("prod", { ...CHAVES, KAMBA_SMS_ENVIO: "desligado" }), { ligado: false, ditos: ["sms_ao_dono_desligado"] });
  const LIGADO = { ...CHAVES, KAMBA_SMS_ENVIO: "ligado", KAMBA_SMS_PROVIDER: "kassala", KAMBA_SMS_SUBPROCESSADOR_ESTADO: "autorizado" };
  assert.deepEqual(await montarSms("prod", LIGADO), { ligado: false, ditos: ["sms_ao_dono_sem_fornecedor"] });
  assert.deepEqual(await montarSms("prod", { ...LIGADO, KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL: "chave-de-ensaio" }), { ligado: true, ditos: [] });
  for (const falta of ["KAMBA_SECRET_KEK_CONTACTO_DONO", "KAMBA_SECRET_PEPPER_SMS_DESTINO"]) {
    assert.deepEqual(await montarSms("staging", { ...CHAVES, [falta]: "" }), { ligado: false, ditos: ["sms_ao_dono_sem_chave"] });
  }
  // A Kassala escolhida sem a chave dela corre com o falso; um nome desconhecido desliga.
  assert.deepEqual(await montarSms("staging", { ...CHAVES, KAMBA_SMS_PROVIDER: "kassala" }), { ligado: true, ditos: ["sms_so_o_falso"] });
  assert.deepEqual(await montarSms("staging", { ...CHAVES, KAMBA_SMS_PROVIDER: "outro" }), { ligado: false, ditos: ["sms_ao_dono_sem_fornecedor"] });
});

test("a base em baixo diz-se no registo, e não derruba o lote", async () => {
  const ditos: unknown[] = [];
  const log = { info: () => {}, error: (c?: object) => void ditos.push(c) } as never;
  const lote = { query: async () => Promise.reject(new Error("em baixo")) } as never;
  await voltaDoSms({ lote, app: nenhum, sms: null as never, cifra: null as never, pepper: SEGREDO, metricas: new MetricasDoSms() }, log);
  assert.deepEqual(ditos, [{ outcome: "sms_ao_dono_falhou", error_code: "sms_ao_dono_falhou" }]);
});
