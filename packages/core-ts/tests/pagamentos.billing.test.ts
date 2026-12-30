/**
 * Billing da plataforma (KAM-059): o que se mede sem PostgreSQL.
 *
 * As barreiras — um ciclo por período, a conta da KAMBÁ, o `paga` atado ao
 * ledger, a dupla de ops, a sombra — medem-se contra a base em
 * `db/tests_pagamentos/test_billing.py`, com as cadeias SQL deste módulo. Aqui
 * mede-se o período, a validade, o cálculo da sombra, e a
 * **ordem** e a atomicidade dos *jobs* com uma ligação falsa que regista o que
 * recebe.
 */

import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { describe, it } from "node:test";

import {
  HORAS_DE_VALIDADE,
  MotivoEmFalta,
  PeriodoInvalido,
  SQL_BILLING_ABRIR_CICLO,
  SQL_BILLING_CICLO_EMITIDO,
  SQL_BILLING_COBRANCA,
  SQL_BILLING_CONFIRMAR_OPS,
  SQL_BILLING_CONTEXTO,
  SQL_BILLING_EMITIR,
  SQL_BILLING_CONCLUIR,
  SQL_BILLING_CONTA,
  SQL_BILLING_POR_CONCLUIR,
  SQL_BILLING_TRANCAR_CICLO,
  SQL_BILLING_SUBSCRICOES,
  SQL_MUDAR_PLANO,
  SQL_SOMBRA_GRAVAR,
  SQL_SOMBRA_POR_MEDIR,
  SubscricaoInexistente,
  TaxaInvalida,
  abrirCiclos,
  acumularSombra,
  aprovarPorOps,
  comissaoEmSombra,
  concluirAprovadas,
  dataEmLuanda,
  emissorManual,
  mudarPlano,
  periodoDe,
  validadeDaCobranca,
} from "../src/pagamentos/index.ts";
import type { ClienteSql } from "../src/eventos/publicador.ts";
import { capturarAsync } from "./apoio/capturar.ts";

type Resposta = { rows: Record<string, unknown>[]; rowCount: number | null };

/** Uma ligação que regista as instruções e responde por regra. */
class BaseFalsa implements ClienteSql {
  readonly chamadas: { sql: string; parametros: readonly unknown[] }[] = [];
  readonly responder: (sql: string, p: readonly unknown[]) => Resposta;
  constructor(responder: (sql: string, p: readonly unknown[]) => Resposta) {
    this.responder = responder;
  }
  async query(sql: string, parametros: readonly unknown[] = []): Promise<Resposta> {
    this.chamadas.push({ sql, parametros });
    return this.responder(sql, parametros);
  }
  get sqls(): string[] {
    return this.chamadas.map((c) => c.sql);
  }
}

const vazio: Resposta = { rows: [], rowCount: 0 };
const TENANT = "00000000-0000-4000-8000-0000000000a1";
const SUB = "00000000-0000-4000-8000-0000000000b1";
const CONTA = { id: "00000000-0000-4000-8000-0000000000c1", provider: "manual" };

describe("billing: o periodo", () => {
  it("vai de dia a dia do mes seguinte, meio-aberto", () => {
    assert.deepEqual(periodoDe("2026-03-09", 10), { inicio: "2026-02-10", fim: "2026-03-10" });
    assert.deepEqual(periodoDe("2026-03-10", 10), { inicio: "2026-03-10", fim: "2026-04-10" });
  });

  it("atravessa o ano nos dois sentidos", () => {
    assert.deepEqual(periodoDe("2027-01-03", 5), { inicio: "2026-12-05", fim: "2027-01-05" });
    assert.deepEqual(periodoDe("2026-12-20", 5), { inicio: "2026-12-05", fim: "2027-01-05" });
  });

  it("o dia 28 existe em Fevereiro, e o dia 1 e a omissao", () => {
    assert.deepEqual(periodoDe("2027-02-28", 28), { inicio: "2027-02-28", fim: "2027-03-28" });
    assert.deepEqual(periodoDe("2026-11-13", 1), { inicio: "2026-11-01", fim: "2026-12-01" });
  });

  it("recusa um dia fora de 1..28 e uma data que nao existe", () => {
    for (const dia of [0, 29, 31, 1.5]) {
      assert.throws(() => periodoDe("2026-11-13", dia), PeriodoInvalido);
    }
    assert.throws(() => periodoDe("2026-02-30", 1), PeriodoInvalido);
    assert.throws(() => periodoDe("13/11/2026", 1), PeriodoInvalido);
  });

  it("o dia conta-se em Luanda (UTC+1): 23:30 UTC ja e o dia seguinte", () => {
    assert.equal(dataEmLuanda(new Date("2026-11-30T23:30:00Z")), "2026-12-01");
    assert.equal(dataEmLuanda(new Date("2026-11-30T22:59:59Z")), "2026-11-30");
  });
});

describe("billing: validade e sombra", () => {
  it("a cobranca vale 72 h", () => {
    assert.equal(HORAS_DE_VALIDADE, 72);
    const agora = new Date("2026-11-13T10:00:00Z");
    assert.equal(validadeDaCobranca(agora).toISOString(), "2026-11-16T10:00:00.000Z");
  });

  it("a sombra e o floor em bigint, e a taxa nao tem omissao", () => {
    assert.equal(comissaoEmSombra(1_250_000n, 250n), 31_250n);
    assert.equal(comissaoEmSombra(999n, 1n), 0n);
    assert.equal(comissaoEmSombra(0n, 10_000n), 0n);
    for (const taxa of [-1n, 10_001n]) {
      assert.throws(() => comissaoEmSombra(100n, taxa), TaxaInvalida);
    }
    assert.throws(() => comissaoEmSombra(-1n, 10n), TaxaInvalida);
  });

  it("o emissor do Piloto e transferencia, sem referencia", async () => {
    const emissao = await emissorManual({
      chargeId: "x",
      tenantId: TENANT,
      valorMinor: 1n,
      conta: CONTA,
    });
    assert.deepEqual(emissao, { metodo: "manual", referencia: null });
  });
});

const DA_KAMBA = { ...CONTA, pagar_para: "Banco X · KAMBA · AO06" };
const SUBSCRICAO = { id: SUB, tenant_id: TENANT, periodo_dia: 1, cobrar_desde: "2026-11-01" };

/** `ciclo` e o que a instrucao que abre o mes devolve; o valor e a RLS medem-se contra a base (`regua.bd.test.ts`). */
function baseDoJob(opcoes: {
  ciclo?: { total: string | null; id: string | null };
  subscricoes?: Record<string, unknown>[];
  falhaNa?: string;
  semConta?: boolean;
  contaInactiva?: boolean;
}): BaseFalsa {
  const linhas = (rows: Record<string, unknown>[]): Resposta => ({ rows, rowCount: rows.length });
  return new BaseFalsa((sql) => {
    if (sql === opcoes.falhaNa) throw new Error("falha forcada");
    if (sql === SQL_BILLING_CONTA) return linhas(opcoes.semConta === true ? [] : [DA_KAMBA]);
    if (sql === SQL_BILLING_SUBSCRICOES) return linhas(opcoes.subscricoes ?? [SUBSCRICAO]);
    if (sql === SQL_BILLING_ABRIR_CICLO) return linhas([opcoes.ciclo ?? { total: "1000000", id: "ciclo-1" }]);
    if (sql === SQL_BILLING_COBRANCA) return linhas(opcoes.contaInactiva === true ? [] : [{ id: "cobranca-1" }]);
    return vazio;
  });
}

const AGORA = new Date("2026-11-13T10:00:00Z");
const OPCOES = { agora: AGORA, gerarId: () => "cobranca-1" };

describe("billing: o job de abertura (criterio 2)", () => {
  it("abre o ciclo, a cobranca de 72 h, emite no ledger e marca o ciclo, numa transaccao", async () => {
    const bd = baseDoJob({});
    assert.deepEqual(await abrirCiclos(bd, OPCOES), {
      semConta: false, abertos: ["ciclo-1"], jaAbertos: 0, porComecar: 0, semPreco: [], falhas: [],
    });
    assert.deepEqual(bd.sqls.slice(2), [
      "BEGIN",
      SQL_BILLING_CONTEXTO,
      SQL_BILLING_ABRIR_CICLO,
      SQL_BILLING_COBRANCA,
      SQL_BILLING_EMITIR,
      SQL_BILLING_CICLO_EMITIDO,
      "COMMIT",
    ]);
    assert.deepEqual(bd.chamadas.find((c) => c.sql === SQL_BILLING_ABRIR_CICLO)?.parametros, [
      SUB, TENANT, "2026-11-01", "2026-12-01", DA_KAMBA.pagar_para,
    ]);
    assert.deepEqual(bd.chamadas.find((c) => c.sql === SQL_BILLING_COBRANCA)?.parametros, [
      "cobranca-1", TENANT, "ciclo-1", CONTA.id, "manual", null, "1000000", "2026-11-16T10:00:00.000Z",
    ]);
    assert.deepEqual(bd.chamadas.find((c) => c.sql === SQL_BILLING_CONTEXTO)?.parametros, [TENANT]);
  });

  it("um ciclo que ja existe, ou um mes sem preco, nao abre cobranca nenhuma, e distinguem-se", async () => {
    const aberto = baseDoJob({ ciclo: { total: "1000000", id: null } });
    const a = await abrirCiclos(aberto, OPCOES);
    assert.deepEqual([a.jaAbertos, a.abertos, a.semPreco], [1, [], []]);
    const semPreco = baseDoJob({ ciclo: { total: null, id: null } });
    const b = await abrirCiclos(semPreco, OPCOES);
    assert.deepEqual([b.jaAbertos, b.abertos, b.semPreco], [0, [], [SUB]]);
    for (const bd of [aberto, semPreco]) {
      assert.ok(!bd.sqls.includes(SQL_BILLING_COBRANCA));
      assert.equal(bd.sqls.at(-1), "COMMIT");
    }
  });

  it("um mes que comeca antes do fim do teste nao se abre: ninguem paga dias gratis", async () => {
    const bd = baseDoJob({ subscricoes: [{ ...SUBSCRICAO, cobrar_desde: "2026-11-02" }] });
    const relatorio = await abrirCiclos(bd, OPCOES);
    assert.equal(relatorio.porComecar, 1);
    assert.ok(!bd.sqls.includes("BEGIN"));
  });

  it("sem conta da KAMBA com IBAN nao se le loja nenhuma, e diz-se", async () => {
    const bd = baseDoJob({ semConta: true });
    assert.equal((await abrirCiclos(bd, OPCOES)).semConta, true);
    assert.deepEqual(bd.sqls, [SQL_BILLING_CONTA]);
  });

  it("uma falha a meio reverte a transaccao e nao para as outras subscricoes", async () => {
    const bd = baseDoJob({ subscricoes: [SUBSCRICAO, { ...SUBSCRICAO, id: "s2" }], falhaNa: SQL_BILLING_EMITIR });
    const relatorio = await abrirCiclos(bd, OPCOES);
    assert.deepEqual(relatorio.falhas, [
      { subscricao: SUB, erro: "falha forcada" }, { subscricao: "s2", erro: "falha forcada" },
    ]);
    assert.equal(bd.sqls.at(-1), "ROLLBACK");
    assert.ok(!bd.sqls.includes("COMMIT"));
  });

  it("uma conta da KAMBA inactiva nao cobra: reverte o ciclo e diz porque", async () => {
    const bd = baseDoJob({ contaInactiva: true });
    const relatorio = await abrirCiclos(bd, OPCOES);
    assert.deepEqual(relatorio.abertos, []);
    assert.match(relatorio.falhas[0]?.erro ?? "", /receita propria activa/);
    assert.ok(!bd.sqls.includes(SQL_BILLING_EMITIR));
    assert.equal(bd.sqls.at(-1), "ROLLBACK");
  });

  it("um periodo_dia que nao vem inteiro da base e uma falha dita, e nao um NaN", async () => {
    const bd = baseDoJob({ subscricoes: [{ ...SUBSCRICAO, periodo_dia: "1" }] });
    assert.match((await abrirCiclos(bd, OPCOES)).falhas[0]?.erro ?? "", /periodo_dia/);
  });
});

describe("billing: o que duas pessoas aprovaram fica pago (KAM-534)", () => {
  const base = (falhaNa?: string): BaseFalsa =>
    new BaseFalsa((sql) => {
      if (sql === falhaNa) throw new Error("G-8");
      if (sql === SQL_BILLING_POR_CONCLUIR) {
        return { rows: ["c1", "c2"].map((id) => ({ id, tenant_id: TENANT, actor_id: "a2", motivo: "extracto" })), rowCount: 2 };
      }
      return sql === SQL_BILLING_CONCLUIR ? { rows: [{ estado_novo: "paga" }], rowCount: 1 } : vazio;
    });

  it("cada cobranca na sua transaccao, com o contexto da loja e o ciclo trancado", async () => {
    const bd = base();
    assert.deepEqual(await concluirAprovadas(bd), { pagas: ["c1", "c2"], falhas: [] });
    assert.deepEqual(bd.sqls.slice(1, 6), [
      "BEGIN", SQL_BILLING_CONTEXTO, SQL_BILLING_TRANCAR_CICLO, SQL_BILLING_CONCLUIR, "COMMIT",
    ]);
  });

  it("uma recusa da base reverte, diz-se, e a seguinte corre na mesma", async () => {
    const bd = base(SQL_BILLING_CONCLUIR);
    const r = await concluirAprovadas(bd);
    assert.deepEqual(r.falhas.map((f) => f.cobranca), ["c1", "c2"]);
    assert.ok(!bd.sqls.includes("COMMIT"));
  });
});

describe("billing: mudar o plano (criterio 8)", () => {
  const modulos = [{ modulo: "vendedor", ativo: true, limites: { msgs_ai_mes: 1000 } }];

  it("uma instrucao, numa transaccao, com o mapa do plano em JSON", async () => {
    const bd = new BaseFalsa((sql) =>
      sql === SQL_MUDAR_PLANO
        ? { rows: [{ subscricoes: 1, tenants: 1, garantidos: 1, desactivados: 2 }], rowCount: 1 }
        : vazio,
    );
    const r = await mudarPlano(bd, TENANT, "base", modulos);
    assert.deepEqual(r, { garantidos: 1, desligados: 2 });
    assert.deepEqual(bd.sqls, ["BEGIN", SQL_MUDAR_PLANO, "COMMIT"]);
    assert.deepEqual(bd.chamadas[1]?.parametros, [TENANT, "base", JSON.stringify(modulos)]);
  });

  it("um tenant sem subscricao reverte, e os entitlements nao mudam", async () => {
    const bd = new BaseFalsa((sql) =>
      sql === SQL_MUDAR_PLANO
        ? { rows: [{ subscricoes: 0, tenants: 1, garantidos: 1, desactivados: 0 }], rowCount: 1 }
        : vazio,
    );
    await assert.rejects(mudarPlano(bd, TENANT, "base", modulos), SubscricaoInexistente);
    assert.deepEqual(bd.sqls, ["BEGIN", SQL_MUDAR_PLANO, "ROLLBACK"]);
  });

  it("sem linha devolvida tambem reverte", async () => {
    const bd = new BaseFalsa(() => vazio);
    await assert.rejects(mudarPlano(bd, TENANT, "base", modulos), SubscricaoInexistente);
  });
});

describe("billing: a aprovacao de ops (criterio 5)", () => {
  const pedido = {
    tenantId: TENANT,
    chargeId: "cobranca-1",
    actorId: "00000000-0000-4000-8000-0000000000d1",
    motivo: "extracto de 13/11",
    valorMinor: 1_000_000n,
  };

  it("poe o contexto do tenant e chama a porta", async () => {
    const bd = new BaseFalsa((sql) =>
      sql === SQL_BILLING_CONFIRMAR_OPS
        ? { rows: [{ aprovacoes: 1, concluida: false, repetida: false }], rowCount: 1 }
        : vazio,
    );
    const r = await aprovarPorOps(bd, pedido);
    assert.deepEqual(r, { aprovacoes: 1, concluida: false, repetida: false });
    assert.deepEqual(bd.sqls, ["BEGIN", SQL_BILLING_CONTEXTO, SQL_BILLING_CONFIRMAR_OPS, "COMMIT"]);
    assert.deepEqual(bd.chamadas[2]?.parametros, [
      "cobranca-1",
      pedido.actorId,
      pedido.motivo,
      "1000000",
    ]);
  });

  it("sem motivo nem chega a base", async () => {
    const bd = new BaseFalsa(() => vazio);
    const erro = await capturarAsync(() => aprovarPorOps(bd, { ...pedido, motivo: "  " }));
    assert.ok(erro instanceof MotivoEmFalta);
    assert.deepEqual(bd.sqls, []);
  });

  it("uma recusa da base reverte", async () => {
    const bd = new BaseFalsa((sql) => {
      if (sql === SQL_BILLING_CONFIRMAR_OPS) throw new Error("23514");
      return vazio;
    });
    await assert.rejects(aprovarPorOps(bd, pedido), /23514/);
    assert.equal(bd.sqls.at(-1), "ROLLBACK");
  });

  it("uma resposta sem linha nao conclui", async () => {
    const bd = new BaseFalsa(() => vazio);
    const r = await aprovarPorOps(bd, pedido);
    assert.equal(r.concluida, false);
    assert.equal(r.repetida, false);
  });
});

describe("billing: a sombra da comissao (criterio 7)", () => {
  it("grava uma linha por pagamento autenticado, com a taxa e o calculo", async () => {
    const bd = new BaseFalsa((sql) => {
      if (sql === SQL_SOMBRA_POR_MEDIR) {
        return { rows: [{ id: "71", order_id: "enc-1", valor_minor: "1250000" }], rowCount: 1 };
      }
      if (sql === SQL_SOMBRA_GRAVAR) return { rows: [], rowCount: 1 };
      return vazio;
    });
    const n = await acumularSombra(bd, { tenants: [TENANT], taxaBps: 250n, lote: 100 });
    assert.equal(n, 1);
    const gravar = bd.chamadas.find((c) => c.sql === SQL_SOMBRA_GRAVAR);
    assert.deepEqual(gravar?.parametros, [TENANT, "enc-1", "71", "1250000", "250", "31250"]);
    assert.deepEqual(bd.chamadas.find((c) => c.sql === SQL_SOMBRA_POR_MEDIR)?.parametros, [100]);
  });

  it("uma taxa invalida recusa antes de abrir transaccao", async () => {
    const bd = new BaseFalsa(() => vazio);
    await assert.rejects(acumularSombra(bd, { tenants: [TENANT], taxaBps: -5n, lote: 1 }), TaxaInvalida);
    assert.deepEqual(bd.sqls, []);
  });

  it("uma repeticao que o UNIQUE absorve nao conta, e uma falha reverte", async () => {
    const repetida = new BaseFalsa((sql) =>
      sql === SQL_SOMBRA_POR_MEDIR
        ? { rows: [{ id: "71", order_id: "enc-1", valor_minor: "10" }], rowCount: 1 }
        : { rows: [], rowCount: null },
    );
    assert.equal(await acumularSombra(repetida, { tenants: [TENANT], taxaBps: 1n, lote: 1 }), 0);

    const falha = new BaseFalsa((sql) => {
      if (sql === SQL_SOMBRA_POR_MEDIR) throw new Error("rls");
      return vazio;
    });
    await assert.rejects(acumularSombra(falha, { tenants: [TENANT], taxaBps: 1n, lote: 1 }), /rls/);
    assert.equal(falha.sqls.at(-1), "ROLLBACK");
  });
});

// --------------------------------------------------------------------------
// Criterio 9 (C-04): nenhum documento fiscal sai deste repositorio.
// --------------------------------------------------------------------------

const RAIZ = resolve(import.meta.dirname, "..", "..", "..");
const ARVORES = ["packages", "services", "libs"];
const FORA = new Set(["node_modules", "dist", ".venv", "coverage", "__pycache__"]);

function ficheirosDeCodigo(dir: string, saida: string[] = []): string[] {
  for (const nome of readdirSync(dir)) {
    if (FORA.has(nome)) continue;
    const caminho = join(dir, nome);
    if (statSync(caminho).isDirectory()) {
      ficheirosDeCodigo(caminho, saida);
    } else if (/\.(ts|py)$/.test(nome) && /[\\/]src[\\/]/.test(caminho)) {
      saida.push(caminho);
    }
  }
  return saida;
}

//: Os nomes de quem emitiria um documento fiscal, em TS e em Python.
const NOME_DE_EMISSAO = String.raw`(?:issue_?invoice\w*|emitir_?factura\w*|emitirFactura\w*|issueInvoice\w*)`;
//: Uma funcao declarada (`function`, `def`) **ou** uma em seta atribuida a um
//: nome: a primeira versao so via as duas primeiras, e um
//: `export const emitirFactura = async () => ...` passava (revisao adversarial).
const FUNCAO_DE_EMISSAO = new RegExp(
  String.raw`\b(?:(?:async\s+)?function|def)\s+${NOME_DE_EMISSAO}|\b(?:const|let|var)\s+${NOME_DE_EMISSAO}\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\(|function|[A-Za-z_$][\w$]*\s*=>)`,
  "i",
);
const METODO_DE_EMISSAO = /^\s*(?:async\s+)?issueInvoiceReceipt\s*\([^)]*\)\s*(?::[^;{]*)?\{/m;
const ROTA_DE_EMISSAO = /\.(?:get|post|put|patch|delete|route)\s*\(\s*["'`][^"'`]*(?:factura|invoice)/i;

describe("billing: criterio 9 — nao ha emissao de factura (C-04)", () => {
  const ficheiros = ARVORES.flatMap((arvore) => ficheirosDeCodigo(join(RAIZ, arvore)));

  it("o varrimento ve o codigo de producao (um zero aqui nao diria nada)", () => {
    assert.ok(ficheiros.length > 100, `so ${ficheiros.length} ficheiros`);
    assert.ok(ficheiros.some((f) => f.endsWith(join("pagamentos", "billing.ts"))));
  });

  it("nenhuma classe implementa a InvoiceProvider", () => {
    const achados = ficheiros.filter((f) =>
      /implements\s+[^{]*\bInvoiceProvider\b/.test(readFileSync(f, "utf-8")),
    );
    assert.deepEqual(achados.map((f) => relative(RAIZ, f)), []);
  });

  it("nenhuma funcao emite factura, e nenhuma rota a serve", () => {
    const achados = ficheiros.filter((f) => {
      const texto = readFileSync(f, "utf-8");
      return (
        FUNCAO_DE_EMISSAO.test(texto) ||
        METODO_DE_EMISSAO.test(texto) ||
        ROTA_DE_EMISSAO.test(texto)
      );
    });
    assert.deepEqual(achados.map((f) => relative(RAIZ, f)), []);
  });

  it("e os detectores mordem num texto que emite — os mesmos, e nao copias", () => {
    for (const texto of [
      "export async function emitirFactura(x) {}",
      "def issue_invoice(pedido):",
      "export const emitirFactura = async (pedido) => pedido;",
      "const issueInvoiceReceipt2: Emissor = async () => null;",
      "let emitir_factura = function () {};",
    ]) {
      assert.ok(FUNCAO_DE_EMISSAO.test(texto), texto);
    }
    assert.ok(!FUNCAO_DE_EMISSAO.test("issueInvoiceReceipt(org: OrgRef): Promise<InvoiceRef>;"));
    assert.ok(METODO_DE_EMISSAO.test("  async issueInvoiceReceipt(org, req) {\n  }"));
    assert.ok(ROTA_DE_EMISSAO.test('app.post("/billing/factura", h)'));
  });
});
