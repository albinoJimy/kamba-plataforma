/** O comando de operação do atendimento (KAM-448): o que diz, e o que nunca diz. */

import assert from "node:assert/strict";
import { test } from "node:test";

import { ProvisionadorDoChatwoot, type ClienteSql } from "@kamba/core-ts/hnd";
import { Logger } from "@kamba/core-ts/logger";

import { ChatwootFalso, ProjectoFalso } from "../../../packages/core-ts/tests/atendimento.apoio.ts";
import { correr, type PortasDoComando } from "../src/atendimento.ts";
import { segredosNaPurga } from "../src/lote/processo.ts";

const A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
const DA_PLATAFORMA = "da-plataforma";

async function montar(portas: Partial<PortasDoComando> = {}) {
  const chatwoot = new ChatwootFalso();
  const projecto = new ProjectoFalso();
  const linhas = new Map<string, unknown[]>();
  const texto: string[] = [];
  const bd = {
    query: async (sql: string, v: unknown[] = []) => {
      const tenant = String(v[0]);
      if (/pg_try_advisory_lock/.test(sql)) return { rows: [{ tomado: true }] };
      if (/FROM platform\.tenants/.test(sql)) return { rows: [{ estado: "ativo", apagada: false }] };
      if (/INSERT INTO platform\.handoff_accounts/.test(sql)) linhas.set(tenant, v);
      if (/FROM platform\.handoff_accounts/.test(sql)) {
        const l = linhas.get(tenant);
        return { rows: l === undefined ? [] : [{ account_id: l[2], inbox_id: l[3], bot_id: l[4], provider_user_id: l[5] }] };
      }
      return { rows: [] };
    },
  } as unknown as ClienteSql;
  const p: PortasDoComando = {
    cofre: await projecto.cofre(),
    naApp: (trabalho) => trabalho(bd),
    lojas: async () => [A, B],
    provisionador: async (tenantId) =>
      new ProvisionadorDoChatwoot({
        base: "http://chatwoot:3000",
        tokenDaPlataforma: DA_PLATAFORMA,
        urlDeSaida: `http://hnd/${tenantId}`,
        palavraPasseDoUtilizador: async () => "palavra-de-ensaio",
        buscar: chatwoot.buscar,
      }),
    // O *logger* verdadeiro e estrito: um campo que ele recusasse levantava aqui.
    log: new Logger("onboarding-lote", { destino: { write: (l: string) => texto.push(l) }, estrito: true }),
    ...portas,
  };
  /** Cada linha como «loja desfecho código». */
  const ditas = () =>
    texto.map((l) => {
      const { tenant_id, outcome, error_code } = JSON.parse(l) as Record<string, string | undefined>;
      return [tenant_id, outcome, error_code].filter((x) => x !== undefined).join(" ");
    });
  return { chatwoot, projecto, texto, ditas, correr: (...a: string[]) => correr(a, p) };
}

test("ligar, repetir e verificar dizem o que ha pelo nome, e nenhum valor sai no ecra", async () => {
  const m = await montar();
  assert.equal(await m.correr("ligar", "--tenant", A), 0);
  assert.equal(await m.correr("ligar", "--tenant", A.toUpperCase()), 0);
  assert.equal(await m.correr("verificar"), 1, "a outra loja não está completa");
  assert.equal(await m.correr("verificar", "--tenant", A), 0);
  assert.deepEqual(m.ditas(), [
    `${A} atendimento_conta_criada`,
    `${A} chatwoot_bot_token_gravado`,
    `${A} chatwoot_user_token_gravado`,
    `${A} chatwoot_bot_secret_gravado`,
    `${A} atendimento_completo`,
    `${A} atendimento_conta_existia`,
    `${A} atendimento_completo`,
    `${A} atendimento_completo`,
    ...["conta", "chatwoot_bot_token", "chatwoot_user_token", "chatwoot_bot_secret"].map((f) => `${B} atendimento_em_falta ${f}`),
    `${A} atendimento_completo`,
  ]);
  const valores = [...m.chatwoot.segredos(), DA_PLATAFORMA, "palavra-de-ensaio", "chave-de-ensaio"];
  assert.ok(m.chatwoot.segredos().length === 3);
  for (const v of valores) assert.ok(!m.texto.join("\n").includes(v));
});

test("uma falha diz so a classe: a mensagem do terceiro pode citar um segredo", async () => {
  const m = await montar({
    provisionador: async () => ({
      recolherConta: async () => {
        throw new Error("recusado o pedido com valor-secreto-de-ensaio");
      },
    }),
  });
  assert.equal(await m.correr("ligar", "--tenant", A), 1);
  assert.deepEqual(m.ditas(), [`${A} atendimento_falhou Error`]);
});

test("argumentos errados recusam-se, sem os repetir, e sem tocar em nada", async () => {
  const m = await montar();
  for (const args of [[], ["ligar"], ["apagar", "--tenant", A], ["ligar", "--tenant", "valor-colado"], ["ligar", A, "--tenant", A],
    ["ligar", "--token", "valor-colado", "--tenant", A], ["retirar"], ["verificar", "--tenant", "valor-colado"]]) {
    assert.equal(await m.correr(...args), 2, args.join(" "));
  }
  assert.deepEqual([...new Set(m.ditas())], ["atendimento_recusado argumentos"]);
  assert.ok(!m.texto.join().includes("valor-colado"));
  assert.deepEqual(m.chatwoot.pedidos, []);
});

test("retirar uma loja a funcionar recusa-se, e sem o token de escrita recusa-se tudo", async () => {
  const m = await montar();
  await m.correr("ligar", "--tenant", A);
  assert.equal(await m.correr("retirar", "--tenant", A), 2);
  assert.equal(m.ditas().at(-1), `${A} atendimento_recusado loja_em_uso`);
  assert.equal(m.projecto.nomes().length, 3);
  const sem = await montar({ cofre: null });
  assert.equal(await sem.correr("verificar"), 2);
  assert.deepEqual(sem.ditas(), ["atendimento_recusado sem_token_de_escrita"]);
});

test("a purga apaga os segredos da loja e so os dela; sem cofre, em prod uma loja com conta nao se da por purgada", async () => {
  const m = await montar();
  await m.correr("ligar", "--tenant", A);
  await m.correr("ligar", "--tenant", B);
  await segredosNaPurga(await m.projecto.cofre(), "prod").apagarDoTenant(A, true);
  assert.equal(m.projecto.nomes().length, 3);
  assert.ok(m.projecto.nomes().every((n) => n.endsWith(B.replaceAll("-", "_").toUpperCase())));
  await assert.rejects(segredosNaPurga(null, "prod").apagarDoTenant(A, true));
  await segredosNaPurga(null, "prod").apagarDoTenant(A, false);
  await segredosNaPurga(null, "staging").apagarDoTenant(A, true);
});
