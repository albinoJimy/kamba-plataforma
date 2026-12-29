/**
 * Os alertas graves por SMS (KAM-527), com um relógio e uma Kassala de ensaio. Nenhum SMS sai daqui.
 */

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { beforeEach, describe, it } from "node:test";
import { fileURLToPath } from "node:url";

import { EnvSecretProvider } from "@kamba/core-ts/secrets";
import { EnvioDeSmsPorEscolherError, type MotivoDaKassala } from "@kamba/core-ts/sms";

import { criarApp } from "../src/alertas/processo.ts";
import { NOME, A_PISCAR_MS, JANELA_MS, LEMBRAR_MS, TECTO_POR_ALERTA, TECTO_TOTAL } from "../src/alertas/regras.ts";
import { envioDeProducao, montarEnvio } from "../src/alertas_sms.ts";

const INICIO = Date.parse("2026-12-27T11:05:30Z");
const MINUTO = 60_000;

let relogio: number;
let ficheiro: string;
let textos: string[];
let respostas: (MotivoDaKassala | null)[];
let registo: { outcome: string; error_code?: string }[];

beforeEach(() => {
  relogio = INICIO;
  ficheiro = join(mkdtempSync(join(tmpdir(), "alertas-")), "volume", "envios.json");
  textos = [];
  respostas = [];
  registo = [];
});

const log = { info: (c: { outcome: string }) => void registo.push(c), error: (c: { outcome: string }) => void registo.push(c) };
const mandar = async (texto: string): Promise<MotivoDaKassala | null> => {
  textos.push(texto);
  return respostas.shift() ?? null;
};
const novo = (o: Partial<Parameters<typeof criarApp>[0]> = {}) =>
  criarApp({ ambiente: "staging", mandar, ficheiro, log, agora: () => relogio, ...o });

type App = ReturnType<typeof novo>;
const corpo = (status: string, etiquetas: Record<string, string> = {}, desde = INICIO) => ({
  version: "4",
  status,
  alerts: [
    {
      status,
      labels: { alertname: "entrada_publica_em_baixo", severity: "P1", componente: "ingress", ...etiquetas },
      annotations: { resumo: "Texto que nunca vai no SMS, com 923 000 000" },
      startsAt: new Date(desde).toISOString(),
      endsAt: status === "resolved" ? new Date(relogio).toISOString() : "0001-01-01T00:00:00Z",
    },
  ],
});
async function chamar(app: App, dado: unknown): Promise<number> {
  const body = JSON.stringify(dado);
  return (await app.request("/alerta", { method: "POST", body, headers: { "content-length": String(Buffer.byteLength(body)) } })).status;
}
const acender = (app: App, nome?: string) => chamar(app, corpo("firing", nome === undefined ? {} : { alertname: nome }));
const apagar = (app: App) => chamar(app, corpo("resolved"));
const metrica = async (app: App, nome: string) =>
  Number((await (await app.request("/metrics")).text()).split("\n").find((l) => l.startsWith(`${nome} `))?.split(" ")[1]);

describe("que alertas dão SMS", () => {
  it("um P1 novo dá um, com o ambiente, o nome e a hora de Luanda", async () => {
    assert.equal(await acender(novo()), 200);
    assert.deepEqual(textos, ["KAMBA staging P1: entrada publica em baixo, desde 27/12 12:05."]);
  });

  it("diz que processo está em baixo", async () => {
    await chamar(novo(), corpo("firing", { alertname: "alvo_em_baixo", job: "com_pagamentos" }));
    assert.deepEqual(textos, ["KAMBA staging P1: alvo em baixo (com_pagamentos), desde 27/12 12:05."]);
  });

  it("um P2, um P3 e um sem gravidade não dão nenhum", async () => {
    const app = novo();
    for (const severity of ["P2", "P3", ""]) assert.equal(await chamar(app, corpo("firing", { severity })), 200);
    assert.deepEqual(textos, []);
  });

  it("aceso, só volta a lembrar ao fim de doze horas", async () => {
    const app = novo();
    for (; relogio < INICIO + LEMBRAR_MS; relogio += 15 * MINUTO) await acender(app);
    assert.equal(textos.length, 1);
    await acender(app);
    assert.equal(textos[1], "KAMBA staging P1 CONTINUA: entrada publica em baixo, desde 27/12 12:05.");
  });

  it("resolvido, di-lo; a piscar, espera meia hora", async () => {
    const app = novo();
    await acender(app);
    relogio += 10 * MINUTO;
    await apagar(app);
    assert.equal(textos[1], "KAMBA staging: resolvido as 27/12 12:15: entrada publica em baixo.");
    relogio += MINUTO;
    await acender(app);
    assert.equal(textos.length, 2);
    relogio = INICIO + A_PISCAR_MS;
    await acender(app);
    assert.equal(textos.length, 3);
    assert.match(textos[2]!, /^KAMBA staging P1: /);
  });

  it("não diz que resolveu o que nunca disse que acendeu", async () => {
    await apagar(novo());
    assert.deepEqual(textos, []);
  });

  it("nada do que chega entra no texto, fora os nomes das regras", async () => {
    const app = novo();
    await chamar(app, corpo("firing", { alertname: "Ligue 923000000", job: "http://x", componente: "a b" }));
    assert.deepEqual(textos, ["KAMBA staging P1: alerta sem nome conhecido, desde 27/12 12:05."]);
  });

  it("o SMS mais comprido cabe em 160 caracteres, sem acentos", async () => {
    const app = novo();
    const nome = "a".repeat(40);
    const job = "b".repeat(30);
    for (let n = 0; n < TECTO_POR_ALERTA; n += 1, relogio += LEMBRAR_MS / 2) {
      const cheio = corpo("firing", { alertname: nome, job });
      for (let m = 0; m < 26 ** 2; m += 1) cheio.alerts.push(corpo("firing", { alertname: nome, job: `c${String.fromCharCode(97 + (m % 26), 97 + Math.floor(m / 26))}` }).alerts[0]!);
      await chamar(app, cheio);
      await chamar(app, corpo("resolved", { alertname: nome, job }));
    }
    for (const t of textos) assert.match(t, /^[\x20-\x7e]{1,160}$/);
  });
});

it("o nome de cada P1 das nossas regras é um que o SMS sabe dizer", () => {
  const regras = readFileSync(new URL("../../../infra/compose/prometheus/regras/kamba.yml", import.meta.url), "utf8");
  const p1 = regras.split(/^ {6}- alert: /m).slice(1).filter((r) => /^ +severity: P1$/m.test(r)).map((r) => r.split("\n")[0]!.trim());
  assert.ok(p1.length >= 5, p1.join());
  for (const nome of p1) assert.match(nome, NOME);
});

describe("um alerta com vários alvos", () => {
  const grupo = (...alvos: (readonly [job: string, desde: number, status?: string])[]) => ({
    status: "firing",
    alerts: alvos.map(([job, desde, status = "firing"]) => corpo(status, { alertname: "alvo_em_baixo", job }, desde).alerts[0]),
  });

  it("um segundo alvo em baixo dá outro SMS, com o nome dele, e uma vez só", async () => {
    const app = novo();
    await chamar(app, grupo(["com", INICIO]));
    relogio += 60 * MINUTO;
    for (let n = 0; n < 3; n += 1) await chamar(app, grupo(["com", INICIO], ["pay", relogio - MINUTO]));
    assert.deepEqual(textos, [
      "KAMBA staging P1: alvo em baixo (com), desde 27/12 12:05.",
      "KAMBA staging P1: alvo em baixo (pay), desde 27/12 13:04.",
    ]);
  });

  it("um que se levanta e volta a cair com o outro ainda em baixo é novo", async () => {
    const app = novo();
    await chamar(app, grupo(["com", INICIO], ["pay", INICIO]));
    relogio += 40 * MINUTO;
    await chamar(app, grupo(["com", INICIO], ["pay", INICIO, "resolved"]));
    await chamar(app, grupo(["com", INICIO], ["pay", relogio]));
    assert.equal(textos[0], "KAMBA staging P1: alvo em baixo (com e mais 1), desde 27/12 12:05.");
    assert.equal(textos[1], "KAMBA staging P1: alvo em baixo (pay), desde 27/12 12:45.");
  });

  it("o lembrete fala de todos, e só sai um", async () => {
    const app = novo();
    await chamar(app, grupo(["com", INICIO]));
    relogio += MINUTO;
    await chamar(app, grupo(["com", INICIO], ["pay", INICIO]));
    for (relogio = INICIO + LEMBRAR_MS; relogio < INICIO + LEMBRAR_MS + 60 * MINUTO; relogio += 5 * MINUTO) {
      await chamar(app, grupo(["com", INICIO], ["pay", INICIO]));
    }
    assert.deepEqual(textos.slice(2), ["KAMBA staging P1 CONTINUA: alvo em baixo (com e mais 1), desde 27/12 12:05."]);
  });

  it("o tipo de um evento também é alvo, sem pontos no texto", async () => {
    await chamar(novo(), corpo("firing", { alertname: "pagamento_na_fila_de_mortos", componente: "worker-canal", tipo: "payment.reference_issued" }));
    assert.deepEqual(textos, ["KAMBA staging P1: pagamento na fila de mortos (payment reference_issued), desde 27/12 12:05."]);
  });
});

it("resolvido debaixo de um silêncio, o incidente seguinte é novo e não um repetido", async () => {
  const app = novo();
  await acender(app);
  relogio += 60 * MINUTO;
  await chamar(app, corpo("firing", {}, relogio - MINUTO));
  assert.equal(textos[1], "KAMBA staging P1: entrada publica em baixo, desde 27/12 13:04.");
});

describe("os tectos", () => {
  it("um alerta a piscar pára no tecto dele, o último é de aceso e di-lo", async () => {
    const app = novo();
    for (let n = 0; n < 6; n += 1, relogio += 40 * MINUTO) {
      await acender(app);
      await apagar(app);
    }
    assert.equal(textos.length, TECTO_POR_ALERTA);
    assert.match(textos.at(-1)!, /^KAMBA staging P1: .* ULTIMO SMS: tecto atingido\.$/);
    assert.equal(textos.filter((t) => t.includes("ULTIMO")).length, 1);
    assert.equal(await metrica(app, "alertas_sms_no_tecto"), 1);
    // Outro alerta continua a sair.
    await acender(app, "reversao_falhou");
    assert.match(textos.at(-1)!, /reversao falhou/);
  });

  it("todos juntos param no total, e voltam 24 horas depois", async () => {
    const app = novo();
    for (let n = 0; n < 20; n += 1) await acender(app, `alerta_${"abcdefghijklmnopqrstuvwxyz"[n]}`);
    assert.equal(textos.length, TECTO_TOTAL);
    assert.match(textos.at(-1)!, /ULTIMO SMS/);
    assert.equal(await metrica(app, 'alertas_sms_total{resultado="tecto"}'), 20 - TECTO_TOTAL);
    assert.ok(registo.some((r) => r.outcome === "alerta_calado_pelo_tecto"));
    relogio += JANELA_MS;
    assert.equal(await metrica(app, "alertas_sms_no_tecto"), 0);
    await acender(app, "alerta_z");
    assert.equal(textos.length, TECTO_TOTAL + 1);
  });

  it("dois ao mesmo tempo não passam os dois pelo último lugar", async () => {
    const app = novo();
    await Promise.all(Array.from({ length: 20 }, (_, n) => acender(app, `alerta_${"abcdefghijklmnopqrstuvwxyz"[n]}`)));
    assert.equal(textos.length, TECTO_TOTAL);
  });
});

describe("um reinício, e o disco", () => {
  it("a conta e o que já se disse sobrevivem", async () => {
    await acender(novo());
    await acender(novo());
    assert.equal(textos.length, 1);
  });

  it("um processo que morre a mandar conta esse envio", async () => {
    void acender(novo({ mandar: () => new Promise(() => undefined) }));
    await new Promise((r) => setTimeout(r, 20));
    assert.equal((JSON.parse(readFileSync(ficheiro, "utf8")) as { envios: unknown[] }).envios.length, 1);
  });

  it("uma conta estragada, ou um disco onde não se escreve, não calam o alerta", async () => {
    await acender(novo());
    writeFileSync(ficheiro, '{"envios":[{"chave":1}],"grupos":{}}');
    await acender(novo());
    const app = novo({ ficheiro: join(ficheiro, "ha.json") });
    await acender(app);
    await acender(app);
    assert.equal(textos.length, 3);
    assert.deepEqual(new Set(registo.map((r) => r.outcome)), new Set(["alerta_enviado", "alertas_conta_ilegivel", "alertas_conta_por_guardar"]));
  });
});

describe("o que a Kassala responde", () => {
  it("recusado: 503, para o Alertmanager tentar outra vez, e não conta", async () => {
    const app = novo();
    respostas = ["sms_sem_saldo", "sms_sem_ligacao"];
    assert.equal(await acender(app), 503);
    assert.equal(await acender(app), 503);
    assert.equal(await acender(app), 200);
    assert.equal(await metrica(app, 'alertas_sms_total{resultado="falhado"}'), 2);
    assert.equal((JSON.parse(readFileSync(ficheiro, "utf8")) as { envios: unknown[] }).envios.length, 1);
  });

  it("incerto: conta, e a chamada seguinte tenta outra vez até ao tecto", async () => {
    const app = novo();
    respostas = Array<MotivoDaKassala>(10).fill("sms_incerto");
    for (let n = 0; n < 10; n += 1) assert.equal(await acender(app), 200);
    assert.equal(textos.length, TECTO_POR_ALERTA);
  });

  it("um resolvido que não saiu não cala o aceso seguinte", async () => {
    for (const motivo of ["sms_recusado", "sms_incerto"] as const) {
      const app = novo({ ficheiro: `${ficheiro}.${motivo}` });
      await acender(app);
      relogio += 40 * MINUTO;
      respostas = [motivo];
      assert.equal(await apagar(app), 200);
      const antes = textos.length;
      await acender(app);
      assert.equal(textos.length, antes + 1);
    }
  });

  it("sem chave ou sem número: 503, e a métrica di-lo", async () => {
    const app = novo({ mandar: null });
    assert.equal(await acender(app), 503);
    assert.equal(await metrica(app, "alertas_sms_pronto"), 0);
    assert.equal(await metrica(novo(), "alertas_sms_pronto"), 1);
  });
});

it("um corpo que não é do Alertmanager não manda nada nem parte", async () => {
  const app = novo();
  for (const lixo of [null, 3, {}, { status: "firing" }, { status: "firing", alerts: [null] }, { status: "firing", alerts: [] }]) {
    assert.equal(await chamar(app, lixo), 200);
  }
  assert.equal((await app.request("/alerta", { method: "POST", body: "{", headers: { "content-length": "1" } })).status, 400);
  assert.equal((await app.request("/alerta", { method: "POST", body: "{}" })).status, 413);
  assert.deepEqual(textos, []);
});

describe("o arranque", () => {
  const cofre = (env: Record<string, string>) => new EnvSecretProvider({ ambiente: "staging", env });
  const CHAVE = { KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL: "chave-de-ensaio" };

  it("sem a chave, sem a lista ou com um número que não é um telemóvel, não há com que mandar", async () => {
    for (const env of [{}, CHAVE, { KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "900000001" }, { ...CHAVE, KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "12345" }]) {
      assert.equal(await montarEnvio(cofre(env), {}), null);
    }
    assert.equal(typeof (await montarEnvio(cofre({ ...CHAVE, KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "900000001, 900000002" }), {})), "function");
  });

  it("em `prod` desligado arranca sem mandar; ligado e completo manda; sem escolha ou incompleto recusa", async () => {
    const completo = { ...CHAVE, KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "900000001", KAMBA_SMS_ENVIO: "ligado", KAMBA_SMS_PROVIDER: "kassala", KAMBA_SMS_SUBPROCESSADOR_ESTADO: "autorizado" };
    assert.equal(await envioDeProducao({ KAMBA_SMS_ENVIO: "desligado" }), null);
    assert.equal(typeof (await envioDeProducao(completo)), "function");
    for (const falta of ["KAMBA_SMS_ENVIO", "KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL", "KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS", "KAMBA_SMS_PROVIDER", "KAMBA_SMS_SUBPROCESSADOR_ESTADO"]) {
      await assert.rejects(envioDeProducao({ ...completo, [falta]: "" }), Error, falta);
    }
    await assert.rejects(envioDeProducao({ ...completo, KAMBA_SMS_PROVIDER: "outro" }), EnvioDeSmsPorEscolherError);
    const entrada = fileURLToPath(new URL("../src/alertas_sms.ts", import.meta.url));
    const r = spawnSync(process.execPath, [entrada], { env: { PATH: process.env["PATH"] ?? "", KAMBA_AMBIENTE: "prod" }, encoding: "utf8", timeout: 20_000 });
    assert.equal(r.status, 1);
    assert.match(r.stdout + r.stderr, /alertas_por_sms_recusado/);
  });

  it("fora de `staging` e de `prod` sai com 1", () => {
    const entrada = fileURLToPath(new URL("../src/alertas_sms.ts", import.meta.url));
    for (const KAMBA_AMBIENTE of ["dev", ""]) {
      const r = spawnSync(process.execPath, [entrada], { env: { ...process.env, KAMBA_AMBIENTE }, encoding: "utf8", timeout: 20_000 });
      assert.equal(r.status, 1);
      assert.match(r.stdout + r.stderr, /alertas_por_sms_so_em_staging_e_prod/);
    }
  });
});
