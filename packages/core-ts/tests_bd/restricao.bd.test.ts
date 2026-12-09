/**
 * O `restrito` dos canais projectado no tenant, contra um PostgreSQL real (KAM-325).
 *
 * Corre a `projectarRestricao` verdadeira, com o `kamba_batch` verdadeiro,
 * sobre o `transition_tenant` da `0058`: a aresta, a tranca e a linha do
 * `tenant_state_log` são da base, e uma base falsa não as tem.
 *
 * **Os controlos negativos.** Antes da volta, um canal restrito não chega ao
 * tenant — era o buraco do critério 3 do KAM-021. Um tenant com um canal ainda
 * `ativo`, um `suspenso` e um em `onboarding` com todos os canais restritos não
 * transitam. E o `kamba_app` continua sem poder escrever o `estado` (a `0007`):
 * o caminho que o fundador recusou reabrir.
 *
 * A volta atravessa todos os tenants da base; as asserções olham só para os
 * deste ficheiro. Nada aqui é um dado real.
 */

import assert from "node:assert/strict";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import {
  ACTOR_DA_PROJECCAO,
  MOTIVO_CANAIS_RESTRITOS,
  MOTIVO_CANAIS_SEM_RESTRICAO,
  projectarRestricao,
} from "../src/qualidade/index.ts";
import { activarTenant, criarCanal, criarTenant, ligar, poolDe } from "./apoio.ts";

let admin: pg.Client;
let app: pg.Client;
let lote: pg.Pool;

async function estadoDo(tenant: string): Promise<string> {
  return String((await admin.query("SELECT estado FROM platform.tenants WHERE id = $1", [tenant])).rows[0]?.estado);
}

async function registoDo(tenant: string): Promise<string[][]> {
  const { rows } = await admin.query(
    "SELECT de, para, motivo, actor FROM platform.tenant_state_log WHERE tenant_id = $1 ORDER BY em",
    [tenant],
  );
  return rows.map((r) => [String(r.de), String(r.para), String(r.motivo), String(r.actor)]);
}

async function canal(id: string, estado: "ativo" | "restrito" | "desligado"): Promise<void> {
  await admin.query(
    "UPDATE platform.tenant_channels SET estado = $2, motivo_restricao = CASE WHEN $2 = 'restrito' THEN 'quality' END WHERE id = $1",
    [id, estado],
  );
}

/** Uma volta; as falhas de **outros** tenants não são deste ensaio. */
async function volta(meus: readonly string[]) {
  const r = await projectarRestricao(lote);
  assert.deepEqual(
    r.falhas.filter((f) => meus.includes(f.tenantId)),
    [],
  );
  return r;
}

before(async () => {
  admin = await ligar("admin");
  app = await ligar("app");
  lote = poolDe("batch", 2);
});

after(async () => {
  await lote?.end();
  await app?.end();
  await admin?.end();
});

describe("a projecção do restrito contra a base (KAM-325)", () => {
  it("KAM-325: com todos os canais restritos o tenant passa a restrito, uma vez, e volta a ativo com um canal reposto", async () => {
    const tenant = await criarTenant(admin, "projeccao");
    await activarTenant(admin, tenant);
    const a = await criarCanal(admin, tenant);
    const b = await criarCanal(admin, tenant);

    // Controlo: um canal restrito e outro ativo não restringem o tenant.
    await canal(a.id, "restrito");
    await volta([tenant]);
    assert.equal(await estadoDo(tenant), "ativo");

    await canal(b.id, "restrito");
    // Controlo: sem a volta, o canal não chega ao tenant (o buraco do KAM-021).
    assert.equal(await estadoDo(tenant), "ativo");
    const r = await volta([tenant]);
    assert.ok(r.restritos.includes(tenant));
    assert.equal(await estadoDo(tenant), "restrito");

    // Idempotente: a segunda volta não transita nem regista.
    await volta([tenant]);
    assert.deepEqual(await registoDo(tenant), [["ativo", "restrito", MOTIVO_CANAIS_RESTRITOS, ACTOR_DA_PROJECCAO]]);

    await canal(a.id, "ativo");
    const s = await volta([tenant]);
    assert.ok(s.repostos.includes(tenant));
    assert.equal(await estadoDo(tenant), "ativo");
    assert.deepEqual(await registoDo(tenant), [
      ["ativo", "restrito", MOTIVO_CANAIS_RESTRITOS, ACTOR_DA_PROJECCAO],
      ["restrito", "ativo", MOTIVO_CANAIS_SEM_RESTRICAO, ACTOR_DA_PROJECCAO],
    ]);
  });

  it("KAM-325: o último canal restrito desligado levanta a restrição; um pendente não conta como vivo", async () => {
    const tenant = await criarTenant(admin, "projeccao-desligado");
    await activarTenant(admin, tenant);
    const a = await criarCanal(admin, tenant);
    await criarCanal(admin, tenant, { estado: "pendente" });
    await canal(a.id, "restrito");
    await volta([tenant]);
    assert.equal(await estadoDo(tenant), "restrito");
    await canal(a.id, "desligado");
    await volta([tenant]);
    assert.equal(await estadoDo(tenant), "ativo");
    assert.deepEqual(
      (await registoDo(tenant)).map((l) => l[2]),
      [MOTIVO_CANAIS_RESTRITOS, MOTIVO_CANAIS_SEM_RESTRICAO],
    );
  });

  it("KAM-325: suspenso, onboarding e um tenant sem canais não transitam", async () => {
    const suspenso = await criarTenant(admin, "projeccao-suspenso");
    await activarTenant(admin, suspenso);
    await admin.query("UPDATE platform.tenants SET estado = 'suspenso' WHERE id = $1", [suspenso]);
    await canal((await criarCanal(admin, suspenso)).id, "restrito");
    const emOnboarding = await criarTenant(admin, "projeccao-onboarding");
    await canal((await criarCanal(admin, emOnboarding)).id, "restrito");
    const semCanais = await criarTenant(admin, "projeccao-sem-canais");
    await activarTenant(admin, semCanais);

    await volta([suspenso, emOnboarding, semCanais]);
    assert.equal(await estadoDo(suspenso), "suspenso");
    assert.equal(await estadoDo(emOnboarding), "onboarding");
    assert.equal(await estadoDo(semCanais), "ativo");
    for (const t of [suspenso, emOnboarding, semCanais]) assert.deepEqual(await registoDo(t), []);
  });

  it("KAM-325: o kamba_app continua sem escrever o estado do próprio tenant (0007)", async () => {
    const tenant = await criarTenant(admin, "projeccao-app");
    await activarTenant(admin, tenant);
    await app.query("BEGIN");
    try {
      await app.query("SELECT set_config('app.tenant_id', $1, true)", [tenant]);
      await assert.rejects(
        app.query("UPDATE platform.tenants SET estado = 'restrito' WHERE id = $1", [tenant]),
        (e: { code?: string }) => e.code === "42501",
      );
    } finally {
      await app.query("ROLLBACK");
    }
    assert.equal(await estadoDo(tenant), "ativo");
  });
});
