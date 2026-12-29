/** O arranque do `onboarding-web` e do lote em `prod`, pela escolha do SMS (KAM-574). */

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { describe, it } from "node:test";
import { fileURLToPath } from "node:url";

const chave = (): string => randomBytes(32).toString("base64");

/** O que um arranque completo pede, com valores a fingir e uma base que não existe: só se abre quando alguém a pede. */
const WEB: Readonly<Record<string, string>> = {
  KAMBA_AMBIENTE: "prod",
  HOST: "127.0.0.1",
  // Só um destes ensaios lá chega.
  PORT: "38741",
  ONBOARDING_ORIGEM: "https://onboarding.exemplo.test",
  ONBOARDING_APP_DB_URL: "postgresql://kamba_app@base.invalid/kamba",
  KAMBA_SECRET_PEPPER_ONBOARDING_IDENT: chave(),
  KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA: chave(),
  KAMBA_SECRET_PEPPER_SMS_DESTINO: chave(),
  KAMBA_SECRET_KEK_TELEFONE_DO_CASO: `ensaio:${chave()}`,
  KAMBA_SECRET_KEK_DADOS_DO_CASO: `ensaio:${chave()}`,
  KAMBA_SECRET_STORAGE_PAINEL_ACCESS_KEY_ID: "ensaio",
  KAMBA_SECRET_STORAGE_PAINEL_SECRET_ACCESS_KEY: "ensaio",
  KAMBA_STORAGE_ENDPOINT: "https://sto.exemplo.test",
  KAMBA_STORAGE_REGION: "ao",
  KAMBA_STORAGE_BUCKET: "ensaio",
  KAMBA_STORAGE_DESTINO_COUNTRY: "AO",
  KAMBA_STORAGE_DESTINO_PROVIDER: "ensaio",
};

const LOTE: Readonly<Record<string, string>> = {
  KAMBA_AMBIENTE: "prod",
  KAMBA_LOTE_DB_URL: "postgresql://lote@base.invalid/kamba",
  KAMBA_LOTE_APP_DB_URL: "postgresql://app@base.invalid/kamba",
  KAMBA_QUEUE_URL: "redis://fila.invalid:6379",
  KAMBA_SECRET_PEPPER_SMS_DESTINO: chave(),
};

const LIGADO = { KAMBA_SMS_ENVIO: "ligado", KAMBA_SMS_PROVIDER: "kassala", KAMBA_SMS_SUBPROCESSADOR_ESTADO: "autorizado" };

/** Corre o processo até sair ou até dizer `service_started`, e devolve o que disse. */
function arrancar(ficheiro: string, env: Readonly<Record<string, string>>): Promise<{ readonly arrancou: boolean; readonly saida: string }> {
  return new Promise((resolver, rejeitar) => {
    const p = spawn(process.execPath, [fileURLToPath(new URL(`../src/${ficheiro}`, import.meta.url))], {
      env: { PATH: process.env["PATH"] ?? "", ...env },
    });
    let saida = "";
    let arrancou = false;
    const prazo = setTimeout(() => p.kill("SIGKILL"), 120_000);
    const ler = (b: Buffer): void => {
      saida += b.toString("utf8");
      if (!arrancou && saida.includes("service_started")) {
        arrancou = true;
        p.kill("SIGKILL");
      }
    };
    p.stdout.on("data", ler);
    p.stderr.on("data", ler);
    p.on("error", rejeitar);
    p.on("close", () => (clearTimeout(prazo), resolver({ arrancou, saida })));
  });
}

describe("o arranque em `prod` pela escolha do SMS", { concurrency: true }, () => {
  it("o onboarding-web sem escolha recusa", async () => {
    const r = await arrancar("server.ts", WEB);
    assert.equal(r.arrancou, false, r.saida);
    assert.match(r.saida, /EnvioDeSmsPorEscolherError/);
  });

  it("o onboarding-web com `desligado` passa a escolha e só pára por esta base não existir", async () => {
    // Com a base a sério arranca: medido no cluster descartável (docs/evidencia/KAM-574.md).
    const r = await arrancar("server.ts", { ...WEB, KAMBA_SMS_ENVIO: "desligado" });
    assert.match(r.saida, /arranque_sem_base/);
    assert.doesNotMatch(r.saida, /EnvioDeSms|sms_so_o_falso/);
  });

  it("o onboarding-web com `ligado` e sem chave recusa, e não cai no falso", async () => {
    const r = await arrancar("server.ts", { ...WEB, ...LIGADO });
    assert.equal(r.arrancou, false, r.saida);
    assert.match(r.saida, /EnvioDeSmsPorEscolherError/);
    assert.doesNotMatch(r.saida, /sms_so_o_falso/);
  });

  it("a página de ligar o número só se monta com o interruptor, mesmo com tudo o resto (KAM-592)", async () => {
    const guia = {
      ...WEB,
      KAMBA_SMS_ENVIO: "desligado",
      ONBOARDING_GWY_INTERNO_URL: "http://gwy-canais.invalid:3016",
      KAMBA_META_APP_ID: "123456",
      KAMBA_META_ES_CONFIG_ID: "654321",
    };
    const [desligada, ligada, incompleta] = await Promise.all([
      arrancar("server.ts", { ...guia, KAMBA_LIGAR_NUMERO: "desligada" }),
      arrancar("server.ts", { ...guia, KAMBA_LIGAR_NUMERO: "ligada" }),
      arrancar("server.ts", { ...guia, KAMBA_META_ES_CONFIG_ID: "", KAMBA_LIGAR_NUMERO: "ligada" }),
    ]);
    assert.match(desligada.saida, /es_guia_desligado/);
    // Ligada, passa a exigir a credencial do `gwy-canais`, que aqui falta de propósito.
    assert.equal(ligada.arrancou, false, ligada.saida);
    assert.doesNotMatch(ligada.saida, /es_guia_desligado/);
    assert.match(ligada.saida, /ArranqueAbortadoError/);
    assert.equal(incompleta.arrancou, false, incompleta.saida);
    assert.match(incompleta.saida, /KAMBA_META_ES_CONFIG_ID/);
  });

  it("o lote recusa sem escolha e com `ligado` sem chave, antes de falar com a base", async () => {
    const [sem, incompleto] = await Promise.all([arrancar("lote.ts", LOTE), arrancar("lote.ts", { ...LOTE, ...LIGADO })]);
    for (const r of [sem, incompleto]) {
      assert.equal(r.arrancou, false, r.saida);
      assert.match(r.saida, /EnvioDeSmsPorEscolherError/);
    }
  });
});
