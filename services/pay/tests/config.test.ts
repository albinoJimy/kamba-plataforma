/**
 * As *flags* nascem desligadas, e só `staging` as liga (KAM-278); e a sonda
 * responde no contrato do `/healthz`.
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";

import { HEALTHZ_RESPONSE_V1_PATH } from "@kamba/contracts";

import { criarApp } from "../src/app.ts";
import { ConfiguracaoRecusada, lerConfiguracao } from "../src/config.ts";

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

  it("a suite de conformidade e as lojas leem-se em lista; a omissao e vazia", () => {
    const c = lerConfiguracao({
      KAMBA_ENV: "staging",
      KAMBA_PAY_CONFORMIDADE: " proxypay_rps ,",
      KAMBA_PAY_TENANTS: "11111111-1111-4111-8111-111111111111",
    });
    assert.deepEqual(c.conformidade, ["proxypay_rps"]);
    assert.deepEqual(c.lojas, ["11111111-1111-4111-8111-111111111111"]);
    assert.deepEqual(lerConfiguracao({}).conformidade, []);
    assert.throws(() => lerConfiguracao({ KAMBA_PAY_TENANTS: "loja-1" }), ConfiguracaoRecusada);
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
});
