/**
 * As *flags* nascem desligadas, e só `staging` as liga (KAM-278); e a sonda
 * responde no contrato do `/healthz`.
 */

import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import { HEALTHZ_RESPONSE_V1_PATH } from "@kamba/contracts";
import { METRICAS } from "@kamba/core-ts/eventos";
import { ArranqueRecusado } from "@kamba/core-ts/pagamentos";

import { criarApp } from "../src/app.ts";
import { ConfiguracaoRecusada, VARIAVEIS, lerConfiguracao } from "../src/config.ts";

const BASE = "https://facilitador.invalid";

describe("config: as flags", () => {
  it("por omissao, desligadas, em qualquer ambiente", () => {
    for (const KAMBA_ENV of [undefined, "dev", "staging", "prod"]) {
      assert.equal(lerConfiguracao({ KAMBA_ENV }).proxypayEnabled, false, String(KAMBA_ENV));
    }
  });

  it("so staging as liga; dev e prod recusam o arranque", () => {
    const ligada = { KAMBA_PAY_PROXYPAY_ENABLED: "true", KAMBA_PAY_PROXYPAY_BASE: BASE };
    assert.equal(lerConfiguracao({ ...ligada, KAMBA_ENV: "staging" }).proxypayEnabled, true);
    for (const KAMBA_ENV of [undefined, "dev", "prod"]) {
      assert.throws(() => lerConfiguracao({ ...ligada, KAMBA_ENV }), ConfiguracaoRecusada, String(KAMBA_ENV));
    }
  });

  it("um valor que parece ligar e nao e 'true' recusa, em vez de ficar desligado em silencio", () => {
    for (const valor of ["1", "sim", "TRUE", "yes"]) {
      assert.throws(() => lerConfiguracao({ KAMBA_ENV: "staging", KAMBA_PAY_PROXYPAY_ENABLED: valor }), ConfiguracaoRecusada, valor);
    }
  });

  it("ligada sem a base do facilitador recusa", () => {
    assert.throws(() => lerConfiguracao({ KAMBA_ENV: "staging", KAMBA_PAY_PROXYPAY_ENABLED: "true" }), ConfiguracaoRecusada);
  });

  it("o numerario (KAM-401) so se liga com «ligada», e em qualquer ambiente", () => {
    for (const KAMBA_ENV of ["dev", "staging", "prod"]) {
      assert.equal(lerConfiguracao({ KAMBA_ENV, KAMBA_NUMERARIO: "ligada" }).numerario, true);
      for (const valor of [undefined, "", "1", "true", "desligada"]) {
        assert.equal(lerConfiguracao({ KAMBA_ENV, KAMBA_NUMERARIO: valor }).numerario, false, String(valor));
      }
    }
  });

  it("os pagamentos incompletos (KAM-403) so com «ligada», e nunca sem o numerario", () => {
    const env = { KAMBA_ENV: "prod", KAMBA_NUMERARIO: "ligada" };
    assert.equal(lerConfiguracao({ ...env, KAMBA_PAGAMENTOS_INCOMPLETOS: "ligada" }).incompletos, true);
    for (const valor of [undefined, "", "1", "true"]) {
      assert.equal(lerConfiguracao({ ...env, KAMBA_PAGAMENTOS_INCOMPLETOS: valor }).incompletos, false, String(valor));
    }
    assert.throws(() => lerConfiguracao({ KAMBA_PAGAMENTOS_INCOMPLETOS: "ligada" }), ConfiguracaoRecusada);
  });

  it("a suite de conformidade le-se em lista; a omissao e vazia", () => {
    const c = lerConfiguracao({ KAMBA_ENV: "staging", KAMBA_PAY_CONFORMIDADE: " proxypay_rps ," });
    assert.deepEqual(c.conformidade, ["proxypay_rps"]);
    assert.deepEqual(lerConfiguracao({}).conformidade, []);
  });

  it("KAM-059: a comissao, global ou de uma loja, sem a referencia do parecer nao arranca", () => {
    const loja = "00000000-0000-4000-8000-000000000059";
    for (const env of [{}, { KAMBA_COMMISSION_ENABLED: "false", KAMBA_COMMISSION_TENANTS: " " }]) lerConfiguracao(env);
    for (const ligada of [{ KAMBA_COMMISSION_ENABLED: "true" }, { KAMBA_COMMISSION_TENANTS: loja }]) {
      for (const KAMBA_ENV of ["dev", "staging", "prod"]) {
        for (const ref of [undefined, "", "  "]) {
          assert.throws(() => lerConfiguracao({ KAMBA_ENV, ...ligada, KAMBA_COMMISSION_PARECER_REF: ref }), ArranqueRecusado);
        }
      }
      lerConfiguracao({ ...ligada, KAMBA_COMMISSION_PARECER_REF: "parecer de ensaio" });
    }
    for (const errada of [{ KAMBA_COMMISSION_ENABLED: "ligada" }, { KAMBA_COMMISSION_TENANTS: "todas" }]) {
      assert.throws(() => lerConfiguracao({ ...errada, KAMBA_COMMISSION_PARECER_REF: "parecer de ensaio" }), ConfiguracaoRecusada);
    }
  });

  it("KAM-059: o processo verdadeiro sai com 2 e diz porque", () => {
    const r = spawnSync(process.execPath, ["src/server.ts"], {
      cwd: new URL("..", import.meta.url), encoding: "utf8", timeout: 30_000,
      env: { PATH: process.env["PATH"], KAMBA_ENV: "prod", KAMBA_COMMISSION_ENABLED: "true" },
    });
    assert.equal(r.status, 2, r.stderr);
    assert.match(r.stdout + r.stderr, /comissao_sem_parecer/);
  });

  it("as lojas a reconciliar ja nao vem do ambiente (KAM-288: vem da porta da base)", () => {
    assert.equal("lojas" in VARIAVEIS, false);
    assert.equal("lojas" in lerConfiguracao({ KAMBA_PAY_TENANTS: "loja-1" }), false);
  });
});

describe("app: a sonda", () => {
  it("o /healthz responde no contrato, com service = pay", async () => {
    const r = await criarApp().request("/healthz");
    assert.equal(r.status, 200);
    const corpo = (await r.json()) as Record<string, unknown>;
    const esquema = JSON.parse(readFileSync(HEALTHZ_RESPONSE_V1_PATH, "utf8")) as { properties: { service: { enum: string[] } } };
    assert.equal(corpo.service, "pay");
    assert.ok(esquema.properties.service.enum.includes("pay"));
  });

  it("sem dependencias, o callback responde 503 e nao finge ter gravado", async () => {
    const r = await criarApp().request("/hooks/pay/proxypay_rps/x", { method: "POST", body: "{}" });
    assert.equal(r.status, 503);
  });

  it("KAM-539: a base ocupada responde 503, para o facilitador repetir o aviso; outro erro continua 500", async () => {
    for (const [erro, estado] of [
      [Object.assign(new Error("tranca"), { code: "55P03" }), 503],
      [new Error("timeout exceeded when trying to connect"), 503],
      [new Error("outra coisa"), 500],
    ] as const) {
      const hooks = { resolverToken: () => Promise.reject(erro), sha256: () => new Uint8Array(32) } as never;
      assert.equal((await criarApp(hooks).request("/hooks/pay/proxypay_rps/x", { method: "POST", body: "{}" })).status, estado);
    }
  });
});

describe("metrics: o que o Prometheus le (KAM-449)", () => {
  it("formato de exposição, com o que o consumo contou e sem identificadores", async () => {
    METRICAS.repor();
    METRICAS.contar("evt_consumed_total", "aplicado");
    const r = await criarApp().request("/metrics");
    const texto = await r.text();
    METRICAS.repor();
    assert.equal(r.status, 200);
    assert.match(r.headers.get("content-type") ?? "", /^text\/plain; version=0\.0\.4/);
    assert.match(texto, /^# TYPE evt_consumed_total counter$/m);
    assert.match(texto, /^evt_consumed_total\{desfecho="aplicado"\} 1$/m);
    // Os do KAM-463 nascem a zero, e sem etiqueta nenhuma.
    for (const nome of ["pay_callback_rejeitado_total", "pay_reconciliacao_falhada_total", "pay_reconciliacao_recuperado_total"]) {
      assert.match(texto, new RegExp(`^# TYPE ${nome} counter$`, "m"));
      assert.match(texto, new RegExp(`^${nome} 0$`, "m"));
    }
    assert.ok(texto.endsWith("\n"));
    for (const linha of texto.trimEnd().split("\n")) {
      if (linha.startsWith("# HELP ") || linha.startsWith("# TYPE ")) continue;
      // Cada série: um nome, no máximo uma etiqueta de lista fechada, e um número.
      assert.match(linha, /^(?:evt|pay)_[a-z_]+(\{(desfecho|motivo|tipo)="[a-z_.]+"\})? -?[0-9.]+$/);
    }
  });
});

describe("servidor: os contadores estao ligados (KAM-463)", () => {
  // O `server.ts` abre a base e a porta ao importar-se, e com o adaptador desligado
  // nenhum ambiente mostra a falta de uma destas ligacoes: ficava tudo a zero, calado.
  it("a recusa, o aviso tratado e a reconciliacao chegam ao registo do processo", () => {
    const fonte = readFileSync(new URL("../src/server.ts", import.meta.url), "utf8");
    assert.match(fonte, /const alertar = METRICAS_DO_PAY\.contarRecusas\(/);
    assert.match(fonte, /aoTratarAviso: \(accountId, id\) => METRICAS_DO_PAY\.avisoTratado\(accountId, id\)/);
    assert.match(fonte, /reconciliadorNaBase\(\{[^}]*metricas: METRICAS_DO_PAY[^}]*\}\)/);
  });
});
