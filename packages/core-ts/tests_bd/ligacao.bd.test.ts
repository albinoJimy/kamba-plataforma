/**
 * Ligar e retirar o atendimento de uma loja contra a base verdadeira (KAM-448).
 *
 * O que só aqui se mede: que o `kamba_app` consegue ler a loja e gravar a linha
 * com os `GRANT` que tem, que a RLS separa duas lojas, que a tranca é uma só
 * entre duas ligações, e que o gate lê pela mesma ligação que a activação usa.
 * O Chatwoot e o cofre são os duplos de `../tests/atendimento.apoio.ts`.
 */

import assert from "node:assert/strict";
import { randomInt } from "node:crypto";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import { gateDoAtendimento } from "../src/activacao/atendimento.ts";
import {
  LigacaoRecusadaError,
  ProvisionadorDoChatwoot,
  ligarAtendimento,
  retirarSegredos,
  verificarAtendimento,
  type ClienteSql,
} from "../src/hnd/index.ts";
import { ChatwootFalso, ProjectoFalso, nomesDaLoja } from "../tests/atendimento.apoio.ts";
import { aceitarVigentes, apagarTenant, criarTenant, ligar } from "./apoio.ts";

let admin: pg.Client;
let uma: pg.Client;
let outra: pg.Client;
const lojas: string[] = [];

const sql = (c: pg.Client) => c as unknown as ClienteSql;

async function loja(estado = "onboarding"): Promise<string> {
  const id = await criarTenant(admin, "atendimento");
  lojas.push(id);
  await admin.query("UPDATE platform.tenants SET estado = $2 WHERE id = $1", [id, estado]);
  return id;
}

const linhas = async (tenant: string) =>
  (await admin.query("SELECT account_id, token_ref, user_token_ref FROM platform.handoff_accounts WHERE tenant_id = $1", [tenant])).rows;

before(async () => {
  admin = await ligar("admin");
  uma = await ligar("app");
  outra = await ligar("app");
});

after(async () => {
  for (const id of lojas) await apagarTenant(admin, id);
  await Promise.all([admin, uma, outra].map((c) => c?.end()));
});

async function montar() {
  // A conta do Chatwoot é única na base inteira: cada ensaio começa num número seu.
  const chatwoot = new ChatwootFalso(randomInt(1, 1_000_000) * 1_000);
  const projecto = new ProjectoFalso();
  const cofre = await projecto.cofre();
  const ligarCom = (bd: pg.Client, tenantId: string) =>
    ligarAtendimento({
      bd: sql(bd),
      cofre,
      tenantId,
      provisionador: new ProvisionadorDoChatwoot({
        base: "http://chatwoot:3000",
        tokenDaPlataforma: "plataforma",
        urlDeSaida: `http://hnd/${tenantId}`,
        palavraPasseDoUtilizador: async () => "palavra-de-ensaio",
        buscar: chatwoot.buscar,
      }),
    });
  return { chatwoot, projecto, cofre, ligarCom };
}

describe("o atendimento de uma loja contra a base (KAM-448)", () => {
  it("KAM-448: o kamba_app liga a loja uma vez, a linha leva so os nomes, e repetir nao escreve nada", async () => {
    const m = await montar();
    const a = await loja();
    const r = await m.ligarCom(uma, a);
    assert.equal(r.conta, "criada");
    assert.deepEqual(await linhas(a), [
      { account_id: String(r.accountId), token_ref: `chatwoot_bot_token/${a}`, user_token_ref: `chatwoot_user_token/${a}` },
    ]);
    assert.deepEqual(await m.ligarCom(uma, a), { accountId: r.accountId, conta: "existia", gravados: [] });
    assert.equal((await linhas(a)).length, 1);
  });

  it("KAM-448: duas corridas ao mesmo tempo na mesma loja dao uma conta, e a outra recusa-se", async () => {
    const m = await montar();
    const a = await loja();
    const r = await Promise.allSettled([m.ligarCom(uma, a), m.ligarCom(outra, a)]);
    assert.deepEqual(r.map((x) => x.status).sort(), ["fulfilled", "rejected"]);
    const recusa = r.find((x) => x.status === "rejected") as PromiseRejectedResult;
    assert.ok(recusa.reason instanceof LigacaoRecusadaError && recusa.reason.motivo === "outra_corrida");
    assert.equal(m.chatwoot.contas.length, 1);
    // A tranca soltou-se: a que perdeu liga à segunda.
    assert.equal((await m.ligarCom(outra, a)).conta, "existia");
  });

  it("KAM-448: duas lojas; ligar, conferir e retirar uma nao toca na outra", async () => {
    const m = await montar();
    const [a, b, encerrada] = [await loja(), await loja(), await loja("encerrado")];
    await m.ligarCom(uma, a);
    assert.deepEqual(await verificarAtendimento({ bd: sql(uma), cofre: m.cofre, tenantId: b }), [
      "conta", "chatwoot_bot_token", "chatwoot_user_token", "chatwoot_bot_secret",
    ]);
    await m.ligarCom(uma, b);
    await assert.rejects(m.ligarCom(uma, encerrada), /loja_encerrada/);
    await retirarSegredos({ bd: sql(uma), cofre: m.cofre, tenantId: a });
    assert.deepEqual(m.projecto.nomes(), nomesDaLoja(b));
    assert.equal((await linhas(a)).length, 1, "a conta fica");
    await aceitarVigentes(admin, b);
    await admin.query("UPDATE platform.tenants SET estado = 'ativo' WHERE id = $1", [b]);
    await assert.rejects(retirarSegredos({ bd: sql(uma), cofre: m.cofre, tenantId: b }), /loja_em_uso/);
    assert.deepEqual(m.projecto.nomes(), nomesDaLoja(b));
  });

  it("KAM-448: em prod o gate recusa a loja ate estar completa", async () => {
    const m = await montar();
    const a = await loja();
    const gate = gateDoAtendimento({ naApp: (t) => t(sql(uma)), cofre: m.cofre, ambiente: "prod" });
    assert.equal((await gate.avaliar(a)).recusa, true);
    await m.ligarCom(uma, a);
    assert.deepEqual(await gate.avaliar(a), { faltas: [], recusa: false });
  });
});
