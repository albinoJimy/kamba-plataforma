/**
 * O prazo para pagar, por loja e por meio (KAM-398): a leitura, a gravação na encomenda, a
 * mudança de meio, o que o dono pode gravar, e a proposta.
 *
 * O SQL corre contra PostgreSQL em `db/tests_entrada/test_prazo_da_reserva.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { CATALOGO, SQL_LER_DEFINICOES } from "@kamba/core-ts/definicoes";
import { PRAZO_DE_OMISSAO_MIN } from "@kamba/core-ts/pagamentos";

import { operacoesDasDefinicoes } from "../src/definicoes/index.ts";
import { MEIOS_DE_PAGAMENTO, type MeioDePagamento, SQL_CONTAS_DOS_MEIOS } from "../src/meios/index.ts";
import { prazoAGravar, prazoProvisorioMs, prazosDosMeios, revisaoLigada } from "../src/meios/prazos.ts";
import { SQL_MUDAR_MEIO } from "../src/meios/mudanca.ts";
import { SQL_ENCOMENDAS_SEM_REFERENCIA } from "../src/orders/consultas.ts";
import type { Encomendas } from "../src/orders/index.ts";
import type { ClienteSql, Ctx } from "../src/port/index.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const MANUAL = { provider: "manual", estado: "ativo", com_instrucoes: true };
const EXPRESS = { provider: "proxypay_rps", estado: "teste_sandbox_ok", com_instrucoes: false };

function loja(escolhas: Readonly<Record<string, unknown>>, contas: readonly Record<string, unknown>[] = [MANUAL]) {
  const consultas: string[] = [];
  const e = {
    ctx: { tenantId: TENANT },
    repo: {
      async noTenant(sql: string, v: readonly unknown[] = []) {
        consultas.push(sql);
        if (sql === SQL_CONTAS_DOS_MEIOS) return contas;
        assert.equal(sql, SQL_LER_DEFINICOES);
        return (v[0] as string[]).filter((c) => c in escolhas).map((chave) => ({ chave, versao: 1, valor: escolhas[chave] }));
      },
    },
  } as unknown as Encomendas;
  return { e, consultas };
}

test("cada meio tem o prazo que a loja lhe deu, e sem escolha valem as 24 h", async () => {
  const { e, consultas } = loja({ "reserva.prazo_multicaixa_express_min": 30, "reserva.prazo_numerario_loja_min": 4320 });
  assert.deepEqual(await prazosDosMeios(e, MEIOS_DE_PAGAMENTO), [
    { meio: "transferencia", minutos: 1440 },
    { meio: "multicaixa_express", minutos: 30 },
    { meio: "numerario_loja", minutos: 4320 },
    { meio: "numerario_entrega", minutos: 1440 },
  ]);
  assert.equal(consultas.includes(SQL_CONTAS_DOS_MEIOS), false, "com meio nao se leem as contas");
});

test("um valor fora dos limites nao vale: fica a omissao", async () => {
  for (const valor of [29, 4321, "60", null]) {
    const { e } = loja({ "reserva.prazo_transferencia_min": valor });
    assert.deepEqual(await prazosDosMeios(e, ["transferencia"]), [{ meio: "transferencia", minutos: 1440 }], String(valor));
  }
});

test("sem ninguem perguntar, o prazo e o da conta por onde se vai cobrar", async () => {
  const escolhas = { "reserva.prazo_transferencia_min": 600, "reserva.prazo_multicaixa_express_min": 60 };
  for (const [contas, minutos] of [[[MANUAL], 600], [[MANUAL, EXPRESS], 60], [[], 600]] as const) {
    assert.deepEqual(await prazosDosMeios(loja(escolhas, contas).e, [null]), [{ meio: null, minutos }]);
  }
});

test("as 24 h gravam-se nulas, e a reserva vive o prazo mais a folga", () => {
  assert.deepEqual([prazoAGravar(1440), prazoAGravar(30), prazoAGravar(4320)], [null, 30, 4320]);
  assert.equal(prazoProvisorioMs(30), 45 * 60_000);
});

test("o 1440 escrito nas consultas e a omissao das 24 h", () => {
  assert.equal(PRAZO_DE_OMISSAO_MIN, 1440);
  for (const sql of [SQL_MUDAR_MEIO, SQL_ENCOMENDAS_SEM_REFERENCIA]) assert.match(sql, /coalesce\((o\.)?prazo_reserva_min, 1440\)/);
});

test("a flag so liga com «ligada»", () => {
  for (const [valor, ligada] of [[undefined, false], ["", false], ["1", false], ["desligada", false], [" ligada ", true]] as const) {
    assert.equal(revisaoLigada({ KAMBA_REVISAO_DA_ENCOMENDA: valor }), ligada, String(valor));
  }
});

const DONO: Ctx = { tenantId: TENANT, actor: { kind: "dono", id: "d" }, traceId: "t" };
const chaves = async (oferecidos: readonly MeioDePagamento[], prazoDaLoja: boolean): Promise<readonly string[]> => {
  const vazia: ClienteSql = { query: async () => ({ rows: [] }) };
  const r = await operacoesDasDefinicoes(async (_t, trabalho) => trabalho(vazia), oferecidos, prazoDaLoja).listar(DONO);
  assert.ok(r.tipo === "ok");
  return r.valor.itens.map((i) => i.chave).filter((c) => c.startsWith("reserva."));
};

test("o dono so ve o prazo com a flag, e o do numerario so se a plataforma o oferece", async () => {
  assert.deepEqual(await chaves(MEIOS_DE_PAGAMENTO, false), []);
  assert.deepEqual(await chaves([], true), ["reserva.prazo_transferencia_min", "reserva.prazo_multicaixa_express_min"]);
  assert.deepEqual(await chaves(MEIOS_DE_PAGAMENTO, true), CATALOGO.map((d) => d.chave).filter((c) => c.startsWith("reserva.")));
});

test("sem a flag nao se grava prazo nenhum, e com ela so dentro dos limites", async () => {
  const cliente: ClienteSql = { query: async (sql) => ({ rows: /INSERT/.test(sql) ? [{ versao: 1 }] : [] }) };
  const chave = "reserva.prazo_transferencia_min";
  const alterar = async (valor: number, ligada: boolean) =>
    (await operacoesDasDefinicoes(async (_t, t) => t(cliente), [], ligada).alterar(DONO, { chave, valor, versao: 0 })).tipo;
  assert.equal(await alterar(60, false), "erro");
  for (const [valor, tipo] of [[29, "erro"], [30, "ok"], [4320, "ok"], [4321, "erro"]] as const) {
    assert.equal(await alterar(valor, true), tipo, String(valor));
  }
});
