/**
 * As devoluções e o extracto do banco (KAM-404): a leitura do CSV, e o que se decide.
 *
 * A base é um duplo que responde por instrução. O que só a base real prova (a encomenda
 * que chega a `reembolsada`, a segunda associação, a fila) corre em
 * `db/tests_entrada/test_devolucoes.py`.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  BYTES_MAXIMOS_DO_EXTRACTO,
  hojeEmLuanda,
  lerEntrada,
  lerExtracto,
  LINHAS_MAXIMAS_DO_EXTRACTO,
  MODELO_DO_EXTRACTO,
  operacoesDasDevolucoes,
  SQL_ASSOCIAR,
  SQL_ASSOCIAR_PELO_NUMERO,
  SQL_CASO,
  SQL_CASO_DO_PEDIDO,
  SQL_CASO_SEM_ENTRADA,
  SQL_CASOS_DA_LOJA,
  SQL_CONTAR_POR_ASSOCIAR,
  SQL_DECIDIR,
  SQL_ENCOMENDA_PELO_NUMERO,
  SQL_ENTRADA,
  SQL_ENTRADA_QUE_PAGOU,
  SQL_ENTRADAS_POR_ASSOCIAR,
  SQL_ENTRADAS_TRATADAS,
  SQL_GRAVAR_ENTRADAS,
  SQL_NAO_RECEBIDAS,
  SQL_ORDEM_SEGUINTE,
  SQL_PEDIDO_POR_ABRIR,
  SQL_TRANCAR_ENTRADA,
  type PedidoDeAssociacao,
  type PedidoDeResolucao,
} from "../src/devolucoes/index.ts";
import { SQL_JA_A_DEVOLVER } from "../src/gestao/consultas.ts";
import { SQL_LER } from "../src/orders/consultas.ts";
import { SQL_TENANT_EXISTE } from "../src/repo-base/index.ts";
import type { ComTenant, Ctx } from "../src/port/index.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CASO = "11111111-1111-4111-8111-111111111111";
const ENTRADA = "22222222-2222-4222-8222-222222222222";
const ENCOMENDA = "33333333-3333-4333-8333-333333333333";
const PEDIDO = "44444444-4444-4444-8444-444444444444";
const HOJE = "2026-12-24";
const AGORA = new Date("2026-12-24T09:00:00.000Z");

const ctx = (kind: Ctx["actor"]["kind"] = "dono"): Ctx => ({
  tenantId: TENANT,
  actor: { kind, id: "caso-do-dono" },
  traceId: "trace-1",
});

const csv = (...linhas: string[]) => new TextEncoder().encode(["data;valor_kz;referencia", ...linhas].join("\r\n"));

// ------------------------------------------------------------- o extracto

test("o modelo que o painel dá a descarregar entra tal como está", () => {
  assert.deepEqual(lerExtracto(new TextEncoder().encode(MODELO_DO_EXTRACTO), HOJE), {
    tipo: "lido",
    entradas: [{ data: "2026-12-24", valorMinor: 1_250_000n, referencia: "TRF000123", ordem: 1 }],
    recusadas: [],
  });
});

test("duas transferências iguais no mesmo dia são duas, e a coluna muda de lugar à vontade", () => {
  const r = lerExtracto(new TextEncoder().encode("Referencia;DATA;valor_kz\ntrf1;1/2/2026;10\ntrf1;01-02-2026;10,00\n"), HOJE);
  assert.ok(r.tipo === "lido");
  assert.deepEqual(r.entradas.map((e) => [e.data, e.valorMinor, e.referencia, e.ordem]), [
    ["2026-02-01", 1_000n, "TRF1", 1],
    ["2026-02-01", 1_000n, "TRF1", 2],
  ]);
});

test("colunas erradas recusam o ficheiro com o motivo e a coluna", () => {
  const ler = (texto: string) => {
    const r = lerExtracto(new TextEncoder().encode(texto), HOJE);
    return r.tipo === "recusado" ? [r.motivo, r.coluna] : r.tipo;
  };
  assert.deepEqual(ler("data;descricao;valor_kz\n1;2;3"), ["coluna_desconhecida", "descricao"]);
  assert.deepEqual(ler("data;data;valor_kz\n1;2;3"), ["coluna_repetida", "data"]);
  assert.deepEqual(ler("data;valor_kz\n1;2"), ["coluna_em_falta", "referencia"]);
  assert.deepEqual(ler("data;valor_kz;referencia\n"), ["sem_linhas", undefined]);
  assert.deepEqual(ler(""), ["sem_linhas", undefined]);
  assert.deepEqual(ler('data;valor_kz;referencia\n"por fechar'), ["nao_e_csv", undefined]);
  const linhas = Array(LINHAS_MAXIMAS_DO_EXTRACTO + 1).fill("24/12/2026;1;A1").join("\n");
  assert.deepEqual(ler(`data;valor_kz;referencia\n${linhas}`), ["linhas_a_mais", undefined]);
  assert.deepEqual(ler(" ".repeat(BYTES_MAXIMOS_DO_EXTRACTO + 1)), ["demasiado_grande", undefined]);
});

test("uma linha má recusa-se com o número dela, e as outras entram", () => {
  const r = lerExtracto(csv("24/12/2026;10;A1", "25/12/2026;10;A2", "24/12/2026;10;A3;Joana"), HOJE);
  assert.ok(r.tipo === "lido");
  assert.equal(r.entradas.length, 1);
  assert.deepEqual(r.recusadas, [
    { numero: 3, motivo: "data_no_futuro" },
    { numero: 4, motivo: "colunas_a_mais" },
  ]);
});

test("num ficheiro separado por vírgulas, os cêntimos sem aspas não se lêem como referência", () => {
  const ler = (...linhas: string[]) => {
    const r = lerExtracto(new TextEncoder().encode(["data,valor_kz,referencia", ...linhas].join("\n")), HOJE);
    assert.ok(r.tipo === "lido");
    return [r.entradas.map((e) => [e.valorMinor, e.referencia]), r.recusadas.map((x) => x.motivo)];
  };
  assert.deepEqual(ler("24/12/2026,12500,50", "24/12/2026,12,500"), [[], ["valor_invalido", "valor_invalido"]]);
  assert.deepEqual(ler('24/12/2026,"12500,50",50', "24/12/2026,12500,TRF1", "24/12/2026,12500,"), [
    [[1_250_050n, "50"], [1_250_000n, "TRF1"], [1_250_000n, ""]], [],
  ]);
  // Com ponto e vírgula não há dúvida nenhuma.
  const r = lerExtracto(csv("24/12/2026;12500;50"), HOJE);
  assert.ok(r.tipo === "lido" && r.entradas[0]!.referencia === "50");
});

test("o dinheiro lê-se só quando não há duas leituras", () => {
  const valor = (texto: string) => {
    const lida = lerEntrada("24/12/2026", texto, "", HOJE);
    return typeof lida === "string" ? lida : lida.valorMinor;
  };
  for (const certo of ["12500", "12500,00", "12 500", "12.500,00", "+12500", "12500 Kz", "12\u00a0500,00"]) {
    assert.equal(valor(certo), 1_250_000n, certo);
  }
  for (const ambiguo of ["12500.00", "12,500", "1,5", "", "0", "0,00", "1.25", "abc", "1e3"]) {
    assert.equal(valor(ambiguo), "valor_invalido", ambiguo);
  }
  for (const saida of ["-12500", "(12500)", "12500-", "−10,00"]) assert.equal(valor(saida), "valor_de_saida", saida);
});

test("um dia que não existe e uma referência com nome recusam-se", () => {
  const ler = (data: string, referencia = "") => {
    const lida = lerEntrada(data, "1", referencia, HOJE);
    return typeof lida === "string" ? lida : "serve";
  };
  for (const data of ["31/02/2026", "2026-13-01", "24/12/26", "hoje", ""]) assert.equal(ler(data), "data_invalida", data);
  assert.equal(ler("24/12/2026", "TRF-1/2"), "serve");
  assert.equal(ler("24/12/2026", "ABCDEFGH"), "serve", "oito letras do alfabeto dos números de encomenda");
  assert.equal(ler("24/12/2026", "TRF-ABCDEFGH"), "serve", "o número da encomenda, sem outro algarismo");
  const [telefone, nib] = ["9".padEnd(9, "1"), "1".repeat(21)];
  for (const nome of [
    "Maria Silva", "MARIA", "José1", "1".repeat(41), "MARIA-SILVA-1", "MARIA1", "TRF.JOAO.12", "TRF",
    // Um telefone, um IBAN e um NIB dizem quem é, inteiros ou partidos por sinais.
    telefone, `244${telefone}`, telefone.replace(/(...)(?=.)/g, "$1-"), `TRF1/${telefone}`,
    `AO06${nib}`, `AO06.${nib.replace(/(....)(?=.)/g, "$1.")}`, nib,
  ]) {
    assert.equal(ler("24/12/2026", nome), "referencia_invalida", nome);
  }
  // À meia-noite e meia de Luanda já é o dia seguinte, com o UTC ainda na véspera.
  assert.equal(hojeEmLuanda(new Date("2026-12-24T23:30:00Z")), "2026-12-25");
});

// --------------------------------------------------------------- as operações

type Linhas = Record<string, unknown>[];

/** Responde por instrução. Uma lista de listas dá uma resposta por chamada. */
function montar(respostas: readonly (readonly [string, Linhas | (() => Linhas)])[]) {
  const mapa = new Map(respostas);
  const vistas: { sql: string; valores: readonly unknown[] }[] = [];
  let transaccoes = 0;
  const comTenant: ComTenant = async (tenantId, trabalho) => {
    transaccoes += 1;
    assert.equal(tenantId, TENANT);
    return await trabalho({
      async query(sql: string, valores: readonly unknown[] = []) {
        vistas.push({ sql, valores });
        const r = mapa.get(sql);
        const rows = typeof r === "function" ? r() : (r ?? (/evt_emitir/.test(sql) ? [{ evento_id: PEDIDO, event_id: PEDIDO, id: PEDIDO }] : []));
        return { rows, rowCount: rows.length };
      },
    } as never);
  };
  const ops = operacoesDasDevolucoes({ comTenant, agora: () => AGORA });
  const chamadas = (sql: string) => vistas.filter((v) => v.sql === sql).map((v) => v.valores);
  const emitidos = () => vistas.filter((v) => /evt_emitir/.test(v.sql));
  return { ops, chamadas, emitidos, transaccoes: () => transaccoes };
}

const caso = (campos: Record<string, unknown> = {}) => ({
  id: CASO, order_id: ENCOMENDA, motivo: "pagamento_duplicado", valor_minor: "1000", pedido_evento_id: PEDIDO,
  criado_at: new Date("2026-12-23T09:00:00.000Z"), numero_publico: "ABCDEFGH", estado: "paga", currency: "AOA",
  desfecho: null, prova_ref: null, motivo_da_falha: null, falhou_at: null, ...campos,
});
const entrada = (campos: Record<string, unknown> = {}) => ({
  id: ENTRADA, data_movimento: HOJE, valor_minor: "1000", currency: "AOA", referencia: "TRF1", origem: "extracto",
  estado: "por_associar", versao: 1, caso: null, order_id: null, pedido_evento_id: null, abriu_caso: false, numero_publico: null,
  ...campos,
});
const resolver = (campos: Partial<PedidoDeResolucao> = {}): PedidoDeResolucao => ({
  casoId: CASO, desfecho: "reembolsado", motivoDaFalha: null, provaRef: null, ...campos,
});
const associar = (campos: Partial<PedidoDeAssociacao> = {}): PedidoDeAssociacao => ({
  entradaId: ENTRADA, versao: 1, destino: "pagamento", numeroPublico: "ABCDEFGH", mesmoDinheiro: null, ...campos,
});

test("só o dono, e só com a forma certa: nada chega à base", async () => {
  const m = montar([]);
  const recusa = { tipo: "erro", erro: "VALIDATION_ERROR" };
  const agente = ctx("agente");
  assert.deepEqual(await m.ops.listarCasos(agente), recusa);
  assert.deepEqual(await m.ops.listarEntradas(agente), recusa);
  assert.deepEqual(await m.ops.carregar(agente, { conteudo: csv() }), recusa);
  assert.deepEqual(await m.ops.resolver(agente, resolver()), recusa);
  assert.deepEqual(await m.ops.associar(agente, associar()), recusa);
  for (const mau of [
    { casoId: "x" },
    { desfecho: "falhou" as const },
    { motivoDaFalha: "outro" as const },
    { provaRef: "Maria Silva" },
    { provaRef: "9".padEnd(9, "1") },
    { desfecho: "engano" as const, provaRef: "TRF1" },
    { desfecho: "credito" as const, provaRef: "TRF1" },
  ]) {
    assert.deepEqual(await m.ops.resolver(ctx(), resolver(mau)), recusa, JSON.stringify(mau));
  }
  for (const mau of [
    { entradaId: "x" },
    { versao: 0 },
    { versao: 1.5 },
    { numeroPublico: null },
    { numeroPublico: "curto" },
    { destino: "fora" as const },
    { destino: "fora" as const, numeroPublico: null, mesmoDinheiro: true },
  ]) {
    assert.deepEqual(await m.ops.associar(ctx(), associar(mau)), recusa, JSON.stringify(mau));
  }
  assert.equal(m.transaccoes(), 0);
});

test("a lista diz o prazo, o atraso, a última falha e o caso repetido", async () => {
  const m = montar([
    [SQL_CASOS_DA_LOJA, [
      caso({ criado_at: new Date("2026-12-20T09:00:00.000Z"), motivo_da_falha: "conta_errada", falhou_at: AGORA, repetido: "por_resolver" }),
      caso({ id: ENTRADA, repetido: "tratado" }),
      caso({ id: PEDIDO, desfecho: "credito", repetido: "por_resolver", motivo_da_falha: "outro", falhou_at: AGORA }),
      caso({ id: ENCOMENDA, order_id: PEDIDO, motivo: "disputa" }),
    ]],
  ]);
  const r = await m.ops.listarCasos(ctx());
  assert.ok(r.tipo === "ok");
  assert.equal(r.valor.prazoDias, 3);
  assert.deepEqual(
    r.valor.casos.map((c) => [c.prazoAt.slice(0, 10), c.atrasado, c.falha?.motivo ?? null, c.repetido, c.podeCredito]),
    [
      ["2026-12-23", true, "conta_errada", "por_resolver", true],
      ["2026-12-26", false, null, "tratado", true],
      ["2026-12-26", false, null, null, true],
      ["2026-12-26", false, null, null, false],
    ],
  );
});

test("devolver um excedente grava a decisão e avisa o PAY uma vez, sem tocar na encomenda", async () => {
  let lidas = 0;
  const m = montar([
    [SQL_CASO, () => [caso(lidas++ === 0 ? {} : { desfecho: "reembolsado", prova_ref: "TRF9" })]],
    [SQL_DECIDIR, [{ id: "d" }]],
  ]);
  const r = await m.ops.resolver(ctx(), resolver({ provaRef: "TRF9" }));
  assert.ok(r.tipo === "ok" && r.valor.feito);
  assert.deepEqual(m.chamadas(SQL_DECIDIR), [[TENANT, CASO, "reembolsado", null, "TRF9", "caso-do-dono"]]);
  assert.equal(m.emitidos().length, 1);
  assert.match(JSON.stringify(m.emitidos()[0]!.valores), /order\.refund_resolved/);
  // A resposta perdeu-se: a mesma decisão outra vez não é um erro, e não emite outra vez.
  const outra = await m.ops.resolver(ctx(), resolver({ provaRef: "TRF9" }));
  assert.ok(outra.tipo === "ok" && outra.valor.feito);
  assert.equal(m.emitidos().length, 1);
  assert.deepEqual(await m.ops.resolver(ctx(), resolver({ desfecho: "credito" })), {
    tipo: "ok", valor: { feito: false, motivo: "caso_ja_resolvido" },
  });
});

test("o que falhou fica por resolver, com o motivo, e não avisa ninguém", async () => {
  const m = montar([[SQL_CASO, [caso()]]]);
  const r = await m.ops.resolver(ctx(), resolver({ desfecho: "falhou", motivoDaFalha: "recusado_pelo_banco" }));
  assert.ok(r.tipo === "ok" && r.valor.feito && r.valor.caso.desfecho === null);
  assert.deepEqual(m.chamadas(SQL_DECIDIR), [[TENANT, CASO, "falhou", "recusado_pelo_banco", null, "caso-do-dono"]]);
  assert.equal(m.emitidos().length, 0);
});

test("cada resolução que não pode ser diz porquê", async () => {
  const motivo = async (linhas: Linhas, campos: Partial<PedidoDeResolucao> = {}) => {
    const r = await montar([[SQL_CASO, linhas]]).ops.resolver(ctx(), resolver(campos));
    return r.tipo === "ok" && !r.valor.feito ? r.valor.motivo : r;
  };
  assert.equal(await motivo([]), "caso_desconhecido");
  assert.equal(await motivo([caso({ motivo: "disputa" })], { desfecho: "credito" }), "sem_credito");
  assert.equal(await motivo([caso({ motivo: "disputa" })], { desfecho: "engano" }), "sem_credito");
  // Outra decisão chegou entre a leitura e a escrita.
  assert.equal(await motivo([caso()]), "caso_ja_resolvido");
});

test("KAM-676: devolver tudo a quem nao recebeu passa pela disputa e pede so o que falta", async () => {
  const linha = (campos: Record<string, unknown> = {}) => ({
    id: ENCOMENDA, numero_publico: "ABCDEFGH", estado: "entregue", version: 7, total_minor: "1000000", currency: "AOA", ...campos });
  const nova = (estado: string, queixas: Linhas, ja = "0") => montar([
    [SQL_TENANT_EXISTE, [{ "?column?": 1 }]],
    [SQL_LER, [linha({ estado })]], [SQL_NAO_RECEBIDAS, queixas], [SQL_JA_A_DEVOLVER, [{ a_devolver: ja }]], [SQL_CASOS_DA_LOJA, []],
  ]);
  const lista = await nova("entregue", [linha()], "250000").ops.listarCasos(ctx());
  assert.ok(lista.tipo === "ok");
  assert.deepEqual(lista.valor.naoRecebidas, [{ orderId: ENCOMENDA, numeroPublico: "ABCDEFGH", valorMinor: 750_000n, currency: "AOA" }]);
  // Ja devolvida por partes: nao ha o que mostrar nem o que pedir.
  const vazia = await nova("entregue", [linha()], "1000000").ops.listarCasos(ctx());
  assert.ok(vazia.tipo === "ok" && vazia.valor.naoRecebidas.length === 0);
  for (const [estado, queixas, ja, motivo] of [
    ["reembolso_pendente", [], "0", "ja_a_devolver"],
    ["reembolsada", [], "0", "ja_a_devolver"],
    ["entregue", [linha()], "1000000", "ja_a_devolver"],
    ["entregue", [], "0", "nao_se_queixou"],
    ["paga", [], "0", "nao_se_queixou"],
  ] as const) {
    const m = nova(estado, [...queixas], ja);
    assert.deepEqual(await m.ops.devolverTudo(ctx(), ENCOMENDA), { tipo: "ok", valor: { feito: false, motivo } }, estado);
    assert.equal(m.emitidos().length, 0);
  }
  const sem = montar([]);
  assert.deepEqual(await sem.ops.devolverTudo(ctx("agente"), ENCOMENDA), { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.deepEqual(await sem.ops.devolverTudo(ctx(), "x"), { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.equal(sem.transaccoes(), 0);
});

test("carregar grava as linhas boas, conta as repetidas, e só tenta associar as novas", async () => {
  const m = montar([[SQL_GRAVAR_ENTRADAS, [{ id: ENTRADA }]], [SQL_ASSOCIAR_PELO_NUMERO, [{ id: ENTRADA }]]]);
  assert.deepEqual(await m.ops.carregar(ctx(), { conteudo: csv("24/12/2026;10;A1", "24/12/2026;20;A2", "x;1;A3") }), {
    tipo: "ok",
    valor: { aceite: true, novas: 1, repetidas: 1, associadas: 1, recusadas: [{ numero: 4, motivo: "data_invalida" }] },
  });
  assert.deepEqual(m.chamadas(SQL_GRAVAR_ENTRADAS)[0]!.slice(1, 6), [
    [HOJE, HOJE], ["1000", "2000"], ["A1", "A2"], [1, 1], "extracto",
  ]);
  const nada = montar([]);
  const r = await nada.ops.carregar(ctx(), { conteudo: csv("24/12/2026;10;A1") });
  assert.ok(r.tipo === "ok" && r.valor.aceite && r.valor.repetidas === 1);
  assert.equal(nada.chamadas(SQL_ASSOCIAR_PELO_NUMERO).length, 0);
});

test("um ficheiro recusado e uma linha escrita à mão que não serve não gravam nada", async () => {
  const m = montar([]);
  assert.deepEqual(await m.ops.carregar(ctx(), { conteudo: new TextEncoder().encode("nome\nx") }), {
    tipo: "ok", valor: { aceite: false, motivo: "coluna_desconhecida", coluna: "nome" },
  });
  const escrita = await m.ops.carregar(ctx(), { data: "ontem", valorKz: "1", referencia: "", outra: false });
  assert.ok(escrita.tipo === "ok" && escrita.valor.aceite);
  assert.deepEqual(escrita.valor.recusadas, [{ numero: 1, motivo: "data_invalida" }]);
  assert.equal(m.transaccoes(), 0);
  await m.ops.carregar(ctx(), { data: " 24/12/2026 ", valorKz: "1", referencia: " a1 ", outra: false });
  assert.deepEqual(m.chamadas(SQL_GRAVAR_ENTRADAS)[0]!.slice(3, 6), [["A1"], [1], "escrita"]);
  assert.equal(m.chamadas(SQL_ORDEM_SEGUINTE).length, 0);
});

test("outra transferência igual escrita à mão entra a seguir às que já lá estão", async () => {
  const m = montar([[SQL_ORDEM_SEGUINTE, [{ ordem: 3 }]], [SQL_GRAVAR_ENTRADAS, [{ id: ENTRADA }]]]);
  const r = await m.ops.carregar(ctx(), { data: "24/12/2026", valorKz: "1", referencia: "a1", outra: true });
  assert.ok(r.tipo === "ok" && r.valor.aceite && r.valor.novas === 1);
  assert.deepEqual(m.chamadas(SQL_ORDEM_SEGUINTE), [[TENANT, HOJE, "100", "A1"]]);
  assert.deepEqual(m.chamadas(SQL_GRAVAR_ENTRADAS)[0]!.slice(3, 6), [["A1"], [3], "escrita"]);
});

test("a lista das entradas diz quantas estão por associar, mesmo as que não mostra", async () => {
  const m = montar([
    [SQL_ENTRADAS_POR_ASSOCIAR, [entrada()]],
    [SQL_ENTRADAS_TRATADAS, [entrada({ estado: "pagamento", numero_publico: "ABCDEFGH" })]],
    [SQL_CONTAR_POR_ASSOCIAR, [{ total: 900 }]],
  ]);
  const r = await m.ops.listarEntradas(ctx());
  assert.ok(r.tipo === "ok");
  assert.equal(r.valor.porAssociar, 900);
  assert.deepEqual(r.valor.entradas.map((e) => [e.estado, e.numeroPublico]), [["por_associar", null], ["pagamento", "ABCDEFGH"]]);
});

const PAGA: readonly [string, Linhas] = [
  SQL_ENCOMENDA_PELO_NUMERO, [{ id: ENCOMENDA, estado: "paga", total_minor: "1000", currency: "AOA" }],
];

test("associar ao pagamento tranca a entrada e grava pela versão que o dono viu", async () => {
  const m = montar([[SQL_ENTRADA, [entrada()]], PAGA, [SQL_ASSOCIAR, [{ id: ENTRADA }]]]);
  const r = await m.ops.associar(ctx(), associar({ numeroPublico: "abcdefgh" }));
  assert.ok(r.tipo === "ok" && r.valor.feito);
  assert.deepEqual(m.chamadas(SQL_TRANCAR_ENTRADA), [[TENANT, ENTRADA]]);
  assert.deepEqual(m.chamadas(SQL_ENCOMENDA_PELO_NUMERO), [[TENANT, "ABCDEFGH"]]);
  assert.deepEqual(m.chamadas(SQL_ASSOCIAR), [[TENANT, ENTRADA, 1, "pagamento", ENCOMENDA, null, false, "caso-do-dono"]]);
  assert.equal(m.emitidos().length, 0);
});

test("o excedente abre um caso, ou junta-se ao que já conta esse dinheiro", async () => {
  const novo = montar([[SQL_ENTRADA, [entrada()]], PAGA, [SQL_ASSOCIAR, [{ id: ENTRADA }]]]);
  await novo.ops.associar(ctx(), associar({ destino: "excedente" }));
  assert.equal(novo.emitidos().length, 1);
  assert.match(JSON.stringify(novo.emitidos()[0]!.valores), /pagamento_duplicado/);
  assert.deepEqual(novo.chamadas(SQL_ASSOCIAR)[0]!.slice(3, 7), ["excedente", ENCOMENDA, PEDIDO, true]);

  const existente = montar([
    [SQL_ENTRADA, [entrada()]], PAGA, [SQL_CASO_SEM_ENTRADA, [{ pedido_evento_id: PEDIDO }]], [SQL_ASSOCIAR, [{ id: ENTRADA }]],
  ]);
  await existente.ops.associar(ctx(), associar({ destino: "excedente" }));
  assert.equal(existente.emitidos().length, 0);
  assert.deepEqual(existente.chamadas(SQL_ASSOCIAR)[0]!.slice(3, 7), ["excedente", ENCOMENDA, PEDIDO, false]);

  for (const estado of ["cancelada", "expirada"]) {
    const m = montar([
      [SQL_ENTRADA, [entrada()]],
      [SQL_ENCOMENDA_PELO_NUMERO, [{ id: ENCOMENDA, estado, total_minor: "1000", currency: "AOA" }]],
      [SQL_ASSOCIAR, [{ id: ENTRADA }]],
    ]);
    await m.ops.associar(ctx(), associar({ destino: "excedente" }));
    assert.match(JSON.stringify(m.emitidos()[0]!.valores), /pagamento_apos_cancelamento/, estado);
  }
});

test("uma transferência maior do que o total paga a encomenda, e só a diferença vai a devolução", async () => {
  const m = montar([[SQL_ENTRADA, [entrada({ valor_minor: "1500" })]], PAGA, [SQL_ASSOCIAR, [{ id: ENTRADA }]]]);
  await m.ops.associar(ctx(), associar());
  assert.deepEqual(m.chamadas(SQL_CASO_SEM_ENTRADA)[0]!.slice(0, 3), [TENANT, ENCOMENDA, "500"]);
  assert.equal(m.emitidos().length, 1);
  assert.match(JSON.stringify(m.emitidos()[0]!.valores), /valor_minor\W+500\b/);
  assert.deepEqual(m.chamadas(SQL_ASSOCIAR)[0]!.slice(3, 7), ["pagamento", ENCOMENDA, PEDIDO, true]);
});

test("uma devolução já decidida do mesmo valor pergunta ao dono se é o mesmo dinheiro", async () => {
  const correr = async (mesmoDinheiro: boolean | null, decidido = true) => {
    const m = montar([
      [SQL_ENTRADA, [entrada()]], PAGA, [SQL_CASO_SEM_ENTRADA, [{ pedido_evento_id: CASO, decidido }]],
      [SQL_ASSOCIAR, [{ id: ENTRADA }]],
    ]);
    const r = await m.ops.associar(ctx(), associar({ destino: "excedente", mesmoDinheiro }));
    assert.ok(r.tipo === "ok");
    return [r.valor.feito ? "feito" : r.valor.motivo, m.chamadas(SQL_ASSOCIAR)[0]?.slice(5, 7), m.emitidos().length];
  };
  assert.deepEqual(await correr(null), ["caso_ja_decidido", undefined, 0]);
  assert.deepEqual(await correr(true), ["feito", [CASO, false], 0]);
  assert.deepEqual(await correr(false), ["feito", [PEDIDO, true], 1]);
  assert.deepEqual(await correr(null, false), ["feito", [CASO, false], 0]);
});

test("cada associação que não pode ser diz porquê, e não grava", async () => {
  const encomenda = (campos: Record<string, unknown>): readonly [string, Linhas] => [
    SQL_ENCOMENDA_PELO_NUMERO, [{ id: ENCOMENDA, estado: "paga", total_minor: "1000", currency: "AOA", ...campos }],
  ];
  const casos: readonly (readonly [string, Partial<PedidoDeAssociacao>, readonly (readonly [string, Linhas])[]])[] = [
    ["entrada_desconhecida", {}, []],
    ["entrada_mudou", {}, [[SQL_ENTRADA, [entrada({ versao: 2 })]]]],
    ["entrada_mudou", {}, [[SQL_ENTRADA, [entrada({ estado: "fora" })]]]],
    ["entrada_mudou", { destino: "por_associar", numeroPublico: null }, [[SQL_ENTRADA, [entrada()]]]],
    ["encomenda_desconhecida", {}, [[SQL_ENTRADA, [entrada()]]]],
    // O extracto nunca confirma um pagamento.
    ["encomenda_por_pagar", {}, [[SQL_ENTRADA, [entrada()]], encomenda({ estado: "aguarda_pagamento" })]],
    ["encomenda_por_pagar", { destino: "excedente" }, [[SQL_ENTRADA, [entrada()]], encomenda({ estado: "aguarda_pagamento" })]],
    ["encomenda_por_pagar", {}, [[SQL_ENTRADA, [entrada()]], encomenda({ estado: "cancelada" })]],
    ["valor_diferente", {}, [[SQL_ENTRADA, [entrada()]], encomenda({ total_minor: "1001" })]],
    ["valor_diferente", { destino: "excedente" }, [[SQL_ENTRADA, [entrada()]], encomenda({ currency: "USD" })]],
    // O PAY ainda não leu o pedido que o pagamento repetido abriu.
    ["caso_por_abrir", { destino: "excedente" }, [[SQL_ENTRADA, [entrada()]], PAGA, [SQL_PEDIDO_POR_ABRIR, [{ id: PEDIDO }]]]],
    ["encomenda_ja_tem_entrada", {}, [[SQL_ENTRADA, [entrada()]], PAGA, [SQL_ENTRADA_QUE_PAGOU, [{ id: PEDIDO }]]]],
  ];
  for (const [i, [motivo, campos, respostas]] of casos.entries()) {
    const m = montar(respostas);
    assert.deepEqual(await m.ops.associar(ctx(), associar(campos)), { tipo: "ok", valor: { feito: false, motivo } }, `caso ${i}`);
    assert.equal(m.chamadas(SQL_ASSOCIAR).length + m.emitidos().length, 0, `caso ${i}`);
  }
});

test("a mesma associação outra vez, com a resposta perdida, é a primeira", async () => {
  const m = montar([[SQL_ENTRADA, [entrada({ estado: "pagamento", versao: 2, numero_publico: "ABCDEFGH" })]]]);
  const r = await m.ops.associar(ctx(), associar());
  assert.ok(r.tipo === "ok" && r.valor.feito);
  assert.equal(m.chamadas(SQL_ASSOCIAR).length, 0);
});

test("desfazer um excedente anula o caso que ele abriu, e só esse", async () => {
  const desfazer = associar({ destino: "por_associar", numeroPublico: null, versao: 2 });
  const tratada = entrada({ estado: "excedente", versao: 2, order_id: ENCOMENDA, pedido_evento_id: PEDIDO, abriu_caso: true });
  const base: readonly (readonly [string, Linhas])[] = [[SQL_ENTRADA, [tratada]], [SQL_ASSOCIAR, [{ id: ENTRADA }]]];
  const doCaso: readonly [string, Linhas] = [SQL_CASO_DO_PEDIDO, [{ id: CASO, order_id: ENCOMENDA }]];

  const cedo = await montar(base).ops.associar(ctx(), desfazer);
  assert.deepEqual(cedo, { tipo: "ok", valor: { feito: false, motivo: "caso_por_abrir" } });
  const tarde = await montar([...base, doCaso]).ops.associar(ctx(), desfazer);
  assert.deepEqual(tarde, { tipo: "ok", valor: { feito: false, motivo: "caso_ja_resolvido" } });

  const m = montar([...base, doCaso, [SQL_DECIDIR, [{ id: "d" }]]]);
  const r = await m.ops.associar(ctx(), desfazer);
  assert.ok(r.tipo === "ok" && r.valor.feito);
  assert.equal(m.chamadas(SQL_DECIDIR)[0]![2], "engano");
  assert.deepEqual(m.chamadas(SQL_ASSOCIAR)[0]!.slice(3, 7), ["por_associar", null, null, false]);

  // O dono disse que não havia nada a devolver: a entrada solta-se, e não se decide outra vez.
  const engano = montar([...base, [SQL_CASO_DO_PEDIDO, [{ id: CASO, order_id: ENCOMENDA, desfecho: "engano" }]]]);
  const solta = await engano.ops.associar(ctx(), desfazer);
  assert.ok(solta.tipo === "ok" && solta.valor.feito);
  assert.equal(engano.chamadas(SQL_DECIDIR).length, 0);

  const alheio = montar([[SQL_ENTRADA, [{ ...tratada, abriu_caso: false }]], [SQL_ASSOCIAR, [{ id: ENTRADA }]]]);
  await alheio.ops.associar(ctx(), desfazer);
  assert.equal(alheio.chamadas(SQL_DECIDIR).length, 0);
});

test("duas associações ao mesmo tempo: a segunda volta a ler, e outra falha sobe", async () => {
  for (const [constraint, voltas] of [["bank_entries_pagamento_uq", 2], ["outra", 1]] as const) {
    let vezes = 0;
    const m = montar([
      [SQL_ENTRADA, [entrada()]],
      PAGA,
      [SQL_ENTRADA_QUE_PAGOU, () => (vezes === 0 ? [] : [{ id: PEDIDO }])],
      [SQL_ASSOCIAR, () => {
        vezes += 1;
        throw Object.assign(new Error("unicidade"), { constraint });
      }],
    ]);
    if (voltas === 1) await assert.rejects(m.ops.associar(ctx(), associar()), /unicidade/);
    else {
      assert.deepEqual(await m.ops.associar(ctx(), associar()), {
        tipo: "ok", valor: { feito: false, motivo: "encomenda_ja_tem_entrada" },
      });
    }
    assert.equal(m.transaccoes(), voltas);
  }
});
