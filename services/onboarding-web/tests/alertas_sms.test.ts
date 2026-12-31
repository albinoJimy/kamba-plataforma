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
import { SemFornecedorDeSmsError, type MotivoDoFornecedor } from "@kamba/core-ts/sms";

import { criarAlertas, criarApp, type Opcoes } from "../src/alertas/processo.ts";
import { NOME, A_PISCAR_MS, ESPERAR_MS, JANELA_MS, LEMBRAR_MS, TECTO_POR_ALERTA, TECTO_TOTAL } from "../src/alertas/regras.ts";
import { FaltaNoCofreError, envioDeProducao, montarEnvio } from "../src/alertas_sms.ts";

const INICIO = Date.parse("2026-12-27T11:05:30Z");
const MINUTO = 60_000;

let relogio: number;
let ficheiro: string;
let textos: string[];
let respostas: (MotivoDoFornecedor | null)[];
let registo: { outcome: string; error_code?: string }[];

beforeEach(() => {
  relogio = INICIO;
  ficheiro = join(mkdtempSync(join(tmpdir(), "alertas-")), "volume", "envios.json");
  textos = [];
  respostas = [];
  registo = [];
});

const log = { info: (c: { outcome: string }) => void registo.push(c), error: (c: { outcome: string }) => void registo.push(c) };
const mandar = async (texto: string): Promise<MotivoDoFornecedor | null> => {
  textos.push(texto);
  return respostas.shift() ?? null;
};
const novo = (o: Partial<Opcoes> = {}) => {
  const opcoes: Opcoes = { ambiente: "staging", mandar, ficheiro, log, agora: () => relogio, ...o };
  const alertas = criarAlertas(opcoes);
  return Object.assign(criarApp(opcoes, alertas), { rever: alertas.rever });
};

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
/** O tempo a passar, com a volta de minuto a minuto. */
async function passar(app: App, ms: number): Promise<void> {
  for (const fim = relogio + ms; relogio < fim; ) {
    relogio += MINUTO;
    await app.rever();
  }
}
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

  it("resolvido, espera um quarto de hora e di-lo uma vez, com a hora a que se apagou", async () => {
    const app = novo();
    await acender(app);
    relogio += 10 * MINUTO;
    const apagou = corpo("resolved");
    // O Alertmanager junta os avisos de 5 em 5 minutos: o fim chega atrasado, e conta a hora dele.
    relogio += 5 * MINUTO;
    await chamar(app, apagou);
    await passar(app, ESPERAR_MS - 6 * MINUTO);
    assert.equal(textos.length, 1);
    await passar(app, 60 * MINUTO);
    assert.deepEqual(textos.slice(1), ["KAMBA staging: resolvido as 27/12 12:15: entrada publica em baixo."]);
  });

  it("volta depois do resolvido: é novo, meia hora depois do último aceso", async () => {
    const app = novo();
    await acender(app);
    relogio += 5 * MINUTO;
    await apagar(app);
    await passar(app, ESPERAR_MS);
    assert.equal(textos.length, 2);
    const volta = relogio;
    await chamar(app, corpo("firing", {}, volta));
    assert.equal(textos.length, 2);
    relogio = INICIO + A_PISCAR_MS;
    await chamar(app, corpo("firing", {}, volta));
    assert.equal(textos[2], "KAMBA staging P1: entrada publica em baixo, desde 27/12 12:25.");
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
      await passar(app, ESPERAR_MS);
    }
    assert.ok(textos.some((t) => t.includes("resolvido")));
    for (const t of textos) assert.match(t, /^[\x20-\x7e]{1,160}$/);
  });
});

describe("uma instalação que tira as séries por uns minutos (KAM-578)", () => {
  const TRES_HORAS = 180 * MINUTO;

  it("apaga-se e volta em 19 segundos: nenhum SMS, e o tecto fica como estava", async () => {
    const app = novo();
    await acender(app);
    relogio += TRES_HORAS;
    await apagar(app);
    relogio += 19_000;
    await chamar(app, corpo("firing", {}, relogio));
    await passar(app, 60 * MINUTO);
    assert.equal(textos.length, 1);
    // O lembrete conta do SMS que saiu, e não da volta.
    relogio = INICIO + LEMBRAR_MS;
    await chamar(app, corpo("firing", {}, INICIO + TRES_HORAS + 19_000));
    assert.match(textos[1]!, /^KAMBA staging P1 CONTINUA: /);
  });

  it("um reinício que só muda o início também não dá nenhum", async () => {
    const app = novo();
    for (; relogio < INICIO + TRES_HORAS; relogio += 15 * MINUTO) await acender(app);
    await chamar(app, corpo("firing", {}, relogio));
    assert.equal(textos.length, 1);
  });

  it("volta passado o prazo: é novo, mesmo que o resolvido não tenha saído", async () => {
    const app = novo();
    await acender(app);
    relogio += TRES_HORAS;
    await apagar(app);
    relogio += ESPERAR_MS;
    await chamar(app, corpo("firing", {}, relogio));
    await passar(app, 60 * MINUTO);
    assert.equal(textos.length, 2);
    assert.match(textos[1]!, /^KAMBA staging P1: .* 15:20\.$/);
  });

  it("o novo que a Kassala recusou sai na chamada seguinte, e não passa por repetido", async () => {
    const app = novo();
    await acender(app);
    relogio += TRES_HORAS;
    await apagar(app);
    relogio += ESPERAR_MS;
    const volta = corpo("firing", {}, relogio);
    respostas = ["sms_sem_ligacao"];
    assert.equal(await chamar(app, volta), 503);
    relogio += MINUTO;
    assert.equal(await chamar(app, volta), 200);
    assert.equal(textos.length, 3);
  });

  it("o alertas-sms também reinicia a meio, e o resolvido sai na mesma", async () => {
    await acender(novo());
    relogio += TRES_HORAS;
    await apagar(novo());
    await passar(novo(), ESPERAR_MS);
    assert.match(textos[1]!, /: resolvido as /);
  });

  it("lê a conta que o KAM-527 escreveu: o que estava aceso continua, e os envios contam", async () => {
    await acender(novo());
    const velho = JSON.parse(readFileSync(ficheiro, "utf8")) as { grupos: Record<string, Record<string, unknown>> };
    for (const g of Object.values(velho.grupos)) for (const campo of ["visto", "porDizer"]) delete g[campo];
    writeFileSync(ficheiro, JSON.stringify(velho));
    relogio += TRES_HORAS;
    // A instalação que o troca também reinicia o Prometheus: o início já vem novo.
    await chamar(novo(), corpo("firing", {}, relogio));
    assert.equal(textos.length, 1);
    assert.deepEqual(registo.map((r) => r.outcome), ["alerta_enviado"]);
  });

  it("um fim que o KAM-527 já disse não cala o aceso seguinte", async () => {
    await acender(novo());
    const velho = JSON.parse(readFileSync(ficheiro, "utf8")) as { grupos: Record<string, unknown> };
    for (const c of Object.keys(velho.grupos)) velho.grupos[c] = { aceso: false, ultimo: INICIO };
    writeFileSync(ficheiro, JSON.stringify(velho));
    relogio += 10 * MINUTO;
    const volta = corpo("firing", {}, relogio);
    const app = novo();
    await chamar(app, volta);
    relogio = INICIO + A_PISCAR_MS;
    await chamar(app, volta);
    assert.equal(textos.length, 2);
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
    await passar(app, ESPERAR_MS);
    await chamar(app, grupo(["com", INICIO], ["pay", relogio]));
    assert.equal(textos[0], "KAMBA staging P1: alvo em baixo (com e mais 1), desde 27/12 12:05.");
    assert.equal(textos[1], "KAMBA staging P1: alvo em baixo (pay), desde 27/12 13:00.");
  });

  it("o resolvido espera pelo último alvo, e fala da hora dele", async () => {
    const app = novo();
    await chamar(app, grupo(["com", INICIO], ["pay", INICIO]));
    relogio += 10 * MINUTO;
    await chamar(app, grupo(["com", INICIO], ["pay", INICIO, "resolved"]));
    await passar(app, 20 * MINUTO);
    assert.equal(textos.length, 1);
    await chamar(app, corpo("resolved", { alertname: "alvo_em_baixo", job: "com" }));
    await passar(app, 60 * MINUTO);
    assert.deepEqual(textos.slice(1), ["KAMBA staging: resolvido as 27/12 12:35: alvo em baixo."]);
  });

  it("o prazo de um conta da hora a que se apagou, e não da hora a que se soube", async () => {
    const app = novo();
    await chamar(app, grupo(["com", INICIO], ["pay", INICIO]));
    relogio += 60 * MINUTO;
    const fim = grupo(["com", INICIO], ["pay", INICIO, "resolved"]);
    relogio += 5 * MINUTO;
    await chamar(app, fim);
    relogio += 11 * MINUTO;
    await chamar(app, grupo(["com", INICIO], ["pay", relogio]));
    assert.match(textos[1]!, /P1: alvo em baixo \(pay\)/);
  });

  it("um ainda aceso há mais de um dia, com os lembretes recusados, não deixa dizer que acabou", async () => {
    const app = novo();
    await chamar(app, grupo(["com", INICIO]));
    relogio += 30 * MINUTO;
    await chamar(app, grupo(["com", INICIO], ["pay", relogio]));
    relogio += 10 * MINUTO;
    await chamar(app, grupo(["com", INICIO], ["pay", INICIO, "resolved"]));
    respostas = Array<MotivoDoFornecedor>(500).fill("sms_sem_saldo");
    for (const fim = relogio + JANELA_MS + 60 * MINUTO; relogio < fim; ) {
      await passar(app, 15 * MINUTO);
      await chamar(app, grupo(["com", INICIO]));
    }
    assert.deepEqual(textos.filter((t) => t.includes("resolvido")), []);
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
      await chamar(app, corpo("firing", {}, relogio));
      await apagar(app);
      await passar(app, 20 * MINUTO);
      relogio -= 20 * MINUTO;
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

  it("muitos a resolver-se juntos não passam o total, e o último lugar fica para um aceso", async () => {
    const app = novo();
    const nomes = Array.from({ length: 7 }, (_, n) => `alerta_${"abcdefg"[n]}`);
    for (const n of nomes) await acender(app, n);
    for (const alertname of nomes) await chamar(app, corpo("resolved", { alertname }));
    await passar(app, 60 * MINUTO);
    assert.equal(textos.length, TECTO_TOTAL - 1);
    await acender(app, "alerta_z");
    assert.match(textos.at(-1)!, /alerta z, .* ULTIMO SMS/);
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
    respostas = Array<MotivoDoFornecedor>(10).fill("sms_incerto");
    for (let n = 0; n < 10; n += 1) assert.equal(await acender(app), 200);
    assert.equal(textos.length, TECTO_POR_ALERTA);
  });

  it("um resolvido que não saiu não cala o aceso seguinte", async () => {
    for (const motivo of ["sms_recusado", "sms_incerto"] as const) {
      const app = novo({ ficheiro: `${ficheiro}.${motivo}` });
      await acender(app);
      relogio += 40 * MINUTO;
      respostas = [motivo];
      await apagar(app);
      const antes = textos.length + 1;
      await passar(app, 60 * MINUTO);
      assert.equal(textos.length, antes);
      await chamar(app, corpo("firing", {}, relogio));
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
  const KASSALA = { KAMBA_SMS_PROVIDER: "kassala" };

  it("sem a chave, sem a lista ou com um número que não é um telemóvel, não há com que mandar", async () => {
    for (const env of [{}, CHAVE, { KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "900000001" }, { ...CHAVE, KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "12345" }]) {
      assert.equal(await montarEnvio(cofre(env), KASSALA), null);
    }
    assert.equal(typeof (await montarEnvio(cofre({ ...CHAVE, KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "900000001, 900000002" }), KASSALA)), "function");
    // A chave de outro fornecedor não serve, e sem fornecedor escolhido não se adivinha um.
    const deOutro = { KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL: "outro::chave-de-ensaio", KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "900000001" };
    assert.equal(await montarEnvio(cofre(deOutro), KASSALA), null);
    await assert.rejects(montarEnvio(cofre({ ...deOutro, ...CHAVE }), {}), SemFornecedorDeSmsError);
  });

  it("em `prod` desligado arranca sem mandar; ligado e completo manda; sem escolha ou incompleto recusa", async () => {
    const completo = { ...CHAVE, KAMBA_SECRET_SMS_ALERTAS_DESTINO: "900000001", KAMBA_SMS_ENVIO: "ligado", KAMBA_SMS_PROVIDER: "kassala", KAMBA_SMS_SUBPROCESSADOR_ESTADO: "autorizado", KAMBA_SMS_APD_REF: "ENSAIO-0001" };
    assert.equal(await envioDeProducao({ KAMBA_SMS_ENVIO: "desligado" }), null);
    assert.equal(typeof (await envioDeProducao(completo)), "function");
    for (const falta of ["KAMBA_SMS_ENVIO", "KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL", "KAMBA_SECRET_SMS_ALERTAS_DESTINO", "KAMBA_SMS_PROVIDER", "KAMBA_SMS_SUBPROCESSADOR_ESTADO", "KAMBA_SMS_APD_REF"]) {
      await assert.rejects(envioDeProducao({ ...completo, [falta]: "" }), Error, falta);
    }
    await assert.rejects(envioDeProducao({ ...completo, KAMBA_SMS_PROVIDER: "outro" }), SemFornecedorDeSmsError);
    const entrada = fileURLToPath(new URL("../src/alertas_sms.ts", import.meta.url));
    const r = spawnSync(process.execPath, [entrada], { env: { PATH: process.env["PATH"] ?? "", KAMBA_AMBIENTE: "prod" }, encoding: "utf8", timeout: 20_000 });
    assert.equal(r.status, 1);
    assert.match(r.stdout + r.stderr, /alertas_por_sms_recusado/);
    // KAM-592: a lista de ensaio não serve em `prod`, e o registo diz o nome do que falta.
    const comALista = { ...completo, KAMBA_SECRET_SMS_ALERTAS_DESTINO: "", KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS: "900000001" };
    await assert.rejects(envioDeProducao(comALista), FaltaNoCofreError);
    const semNumero = spawnSync(process.execPath, [entrada], { env: { PATH: process.env["PATH"] ?? "", KAMBA_AMBIENTE: "prod", ...comALista }, encoding: "utf8", timeout: 20_000 });
    assert.equal(semNumero.status, 1);
    assert.match(semNumero.stdout + semNumero.stderr, /"error_code":"sms_alertas_destino"/);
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
