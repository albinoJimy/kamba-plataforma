/**
 * A importação por CSV e o stock escrito pelo dono (KAM-390).
 *
 * A base daqui é em memória e **desfaz a transacção que lança**, que é a
 * propriedade de que a importação depende. O que é do motor (a tranca, o índice
 * parcial, os privilégios, o `CHECK` do reservado) mede-se com o servidor real em
 * `db/tests_entrada/test_importacao.py`.
 *
 * Um caso por classe de falha do ticket: feliz, validação, timeout (em fundo),
 * transitória, permanente, parcial e concorrente.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import type { ClienteSql, Ctx } from "../src/port/index.ts";
import { comRegisto, type Dependencias } from "../src/adapters/registo_proprio/index.ts";
import {
  SQL_AJUSTAR_STOCK,
  SQL_AVANCAR_IMPORTACAO,
  SQL_CODIGO_EM_USO,
  SQL_CONCLUIR_IMPORTACAO,
  SQL_ARTIGO_REPARTIDO,
  SQL_DECLARAR_STOCK,
  SQL_GRAVAR_CODIGO_DE_BARRAS,
  SQL_LINHAS_DA_IMPORTACAO,
  SQL_RECUSAR_LINHA_DA_IMPORTACAO,
  SQL_TRANCAR_IMPORTACAO,
  SQL_MUDOU_DEPOIS_DA_IMPORTACAO,
  SQL_ULTIMA_IMPORTACAO,
  SQL_SKUS_EM_RASCUNHO,
  SQL_ULTIMA_IMPORTACAO_DO_FICHEIRO,
} from "../src/produtos/consultas.ts";
import {
  ESPERAS_MS,
  SEM_STOCK,
  ajustarStock,
  alterarOferta,
  getOfferView,
  importacoes,
  type ConferenciaDoTipo,
  type DependenciasDaImportacao,
  type EstadoDaImportacao,
  type PedidoDeImportacao,
  type RespostaDaImportacao,
} from "../src/produtos/index.ts";

const TENANT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const CTX: Ctx = { tenantId: TENANT, actor: { kind: "dono", id: "dono-1" }, traceId: "t-390" };

type Linha = Record<string, unknown>;
interface Base {
  ofertas: Map<string, Linha>;
  importacoes: Linha[];
  auditorias: unknown[][];
  eventos: string[];
}

interface Opcoes {
  /** Chamada antes de cada consulta. Lançar é a base a falhar. */
  readonly antes?: (sql: string, parametros: readonly unknown[]) => void;
  readonly publicavel?: boolean;
  readonly stockDoDono?: boolean;
  readonly codigoDeBarras?: boolean;
  /** KAM-668: o que a conferência da ficha responde a cada tipo. Sem ela, a coluna não existe. */
  readonly tipo?: (tipo: string) => ConferenciaDoTipo;
  readonly gravarTipo?: () => boolean;
}

function oferta(sku: string, extra: Linha = {}): Linha {
  return {
    sku, nome: `Produto ${sku}`, preco_tipo: "fixo", preco_minor: "100000", currency: "AOA",
    preco_atualizado_at: null, preco_valido_ate: null, stock_modo: "indicativo", stock_quantidade: null,
    stock_reservada: "0", stock_verificado_at: null, estado: "publicado", categoria_restrita: null,
    categoria: "mercearia", atualizado_at: "2026-12-22T10:00:00.000Z", versao: "2026-12-22T10:00:00.000001Z",
    ...extra,
  };
}

function montar(ofertas: Linha[] = [], opcoes: Opcoes = {}) {
  let base: Base = {
    ofertas: new Map(ofertas.map((o) => [String(o["sku"]), { ...o }])),
    importacoes: [], auditorias: [], eventos: [],
  };
  const esperas: number[] = [];
  const nomesConferidos: string[] = [];
  const publicaveis = new Set<string>();
  let fila: Promise<unknown> = Promise.resolve();

  const cliente: ClienteSql = {
    async query(sql: string, p: readonly unknown[] = []) {
      opcoes.antes?.(sql, p);
      const rows = responder(sql, p);
      return { rows };
    },
  };

  function responder(sql: string, p: readonly unknown[]): Linha[] {
    if (sql.includes("platform.tenants")) return [{ existe: 1 }];
    if (sql.includes("audit_append")) { base.auditorias.push([...p]); return [{}]; }
    if (sql.includes("evt_emitir")) { base.eventos.push(String(p[0])); return [{ event_id: "e" }]; }
    assert.equal(p[0], TENANT, "uma consulta saiu sem o tenant");
    const actual = base.importacoes.at(-1);
    const emCurso = actual?.["id"] === p[1] && actual?.["estado"] === "em_curso" ? actual : undefined;
    if (sql === SQL_ULTIMA_IMPORTACAO) return actual === undefined ? [] : [{ ...actual }];
    if (sql === SQL_ULTIMA_IMPORTACAO_DO_FICHEIRO) {
      const igual = base.importacoes.findLast((i) => i["ficheiro_sha256"] === p[1]);
      return igual === undefined ? [] : [{ ...igual }];
    }
    if (sql === SQL_SKUS_EM_RASCUNHO) return [...base.ofertas.values()].filter((o) => o["estado"] === "rascunho").map((o) => ({ sku: o["sku"] }));
    if (sql === SQL_MUDOU_DEPOIS_DA_IMPORTACAO) {
      const o = base.ofertas.get(String(p[1]));
      return o !== undefined && String(o["atualizado_at"]) > String(actual!["criado_at"]) ? [{ sku: p[1] }] : [];
    }
    if (sql === SQL_LINHAS_DA_IMPORTACAO || sql === SQL_TRANCAR_IMPORTACAO) return emCurso === undefined ? [] : [{ ...emCurso }];
    if (sql === SQL_AVANCAR_IMPORTACAO) {
      ["criadas", "actualizadas", "iguais", "por_publicar"].forEach((c, i) => {
        emCurso![c] = Number(emCurso![c]) + Number(p[i + 2]);
      });
      emCurso!["proxima"] = Number(emCurso!["proxima"]) + 1;
      return [{ proxima: emCurso!["proxima"] }];
    }
    if (sql === SQL_RECUSAR_LINHA_DA_IMPORTACAO) {
      emCurso!["proxima"] = Number(emCurso!["proxima"]) + 1;
      emCurso!["relatorio"] = [...(emCurso!["relatorio"] as unknown[]), ...JSON.parse(String(p[2]))];
      return [{ proxima: emCurso!["proxima"] }];
    }
    if (sql === SQL_CONCLUIR_IMPORTACAO) {
      if (emCurso === undefined || emCurso["proxima"] !== emCurso["total"]) return [];
      Object.assign(emCurso, { estado: "concluida", linhas: null, concluida_at: "2026-12-22T12:00:00.000Z" });
      return [{ id: emCurso["id"] }];
    }
    if (/^\s*INSERT INTO platform\.catalog_imports/i.test(sql)) {
      if (actual?.["estado"] === "em_curso") return [];
      const v = valores(sql, p);
      base.importacoes.push({
        ...v, id: `imp-${base.importacoes.length + 1}`, linhas: JSON.parse(String(v["linhas"])),
        relatorio: JSON.parse(String(v["relatorio"])), proxima: 0, criadas: 0, actualizadas: 0, iguais: 0,
        por_publicar: 0, estado: "em_curso", criado_at: "2026-12-22T11:00:00.000Z", concluida_at: null, parada: false,
      });
      return [{ id: base.importacoes.at(-1)!["id"] }];
    }
    if (/^\s*INSERT INTO platform\.offer_terms/i.test(sql)) {
      const v = valores(sql, p);
      if (base.ofertas.has(String(v["sku"]))) return [];
      base.ofertas.set(String(v["sku"]), oferta(String(v["sku"]), { ...v, estado: "rascunho" }));
      return [{ sku: v["sku"] }];
    }
    if (sql === SQL_CODIGO_EM_USO) {
      return [...base.ofertas.values()].filter((o) => o["sku"] !== p[1] && o["codigo_barras"] === p[2]);
    }
    const alvo = base.ofertas.get(String(p[1]));
    if (alvo === undefined || alvo["apagada"] === true) return [];
    if (sql === SQL_ARTIGO_REPARTIDO) return alvo["repartido"] === true ? [{}] : [];
    if (sql === SQL_DECLARAR_STOCK) { alvo["stock_quantidade"] = String(p[2]); return [{ ...alvo }]; }
    if (sql === SQL_GRAVAR_CODIGO_DE_BARRAS) { alvo["codigo_barras"] = p[2]; return [{ ...alvo }]; }
    if (sql === SQL_AJUSTAR_STOCK) { alvo["stock_modo"] = p[2]; alvo["stock_verificado_at"] = "2026-12-22T12:00:00.000Z"; return [{ ...alvo }]; }
    if (/SET estado = 'publicado'/.test(sql)) {
      if (!publicaveis.has(String(alvo["nome"]))) return [];
      alvo["estado"] = "publicado";
      return [{ ...alvo }];
    }
    if (/SET preco_tipo = \$3/.test(sql)) { Object.assign(alvo, { preco_tipo: p[2], preco_minor: p[3] }); return [{ ...alvo }]; }
    if (/SET nome = \$3/.test(sql)) {
      Object.assign(alvo, { nome: p[2], preco_tipo: p[3], preco_minor: p[4], preco_valido_ate: p[5], stock_modo: p[6], categoria: p[8] });
      return [{ ...alvo }];
    }
    if (/^\s*SELECT/i.test(sql)) return [{ ...alvo }];
    throw new Error(`consulta inesperada: ${sql}`);
  }

  const deps: Dependencias = {
    anel: ["v1:x", null],
    stockDoDono: opcoes.stockDoDono ?? true,
    codigoDeBarras: opcoes.codigoDeBarras ?? true,
    // Lançar desfaz: é o `ROLLBACK` do `comTenant`.
    // Uma de cada vez: a tranca da importação serializa-as na base verdadeira.
    async comTenant(_tenant, trabalho) {
      const vez = fila.then(async () => {
        const antes = structuredClone(base);
        try {
          return await trabalho(cliente);
        } catch (excepcao) {
          base = antes;
          throw excepcao;
        }
      });
      fila = vez.catch(() => undefined);
      return vez;
    },
  };
  const daImportacao: DependenciasDaImportacao = {
    codigoDeBarras: opcoes.codigoDeBarras ?? true,
    abrir: (ctx, trabalho) => comRegisto(deps, ctx, trabalho),
    async publicavel(_ctx, _sku, nome) {
      nomesConferidos.push(nome);
      if (opcoes.publicavel === false) return false;
      publicaveis.add(nome);
      return true;
    },
    async esperar(ms) { esperas.push(ms); },
    ...(opcoes.tipo === undefined ? {} : {
      tipo: {
        conferir: async (_ctx: Ctx, _sku: string, _nome: string, tipo: string) => opcoes.tipo!(tipo),
        async gravar(_r: unknown, sku: string, conferido: { readonly tipo: string }) {
          if (opcoes.gravarTipo?.() === false) return false;
          base.ofertas.get(sku)!["tipo"] = conferido.tipo;
          return true;
        },
      },
    }),
  };
  return {
    deps, esperas, nomesConferidos, publicaveis, daImportacao,
    get base() { return base; },
    motor: importacoes(daImportacao),
  };
}

/** As colunas e os valores de um `INSERT` construído pelo repo-base. */
function valores(sql: string, p: readonly unknown[]): Linha {
  const colunas = /\(([^)]+)\)\s*VALUES/i.exec(sql)![1]!.split(",").map((c) => c.trim());
  return Object.fromEntries(colunas.map((c, i) => [c, p[i]]));
}

function pedido(csv: string, extra: Partial<PedidoDeImportacao> = {}): PedidoDeImportacao {
  return {
    conteudo: Buffer.from(csv, "utf8"), precoMaximoMinor: 10_000_000_000n,
    publicar: false, confirmarVariacao: false, repetir: false, ...extra,
  };
}

async function carregar(m: ReturnType<typeof montar>, p: PedidoDeImportacao): Promise<RespostaDaImportacao> {
  const r = await m.motor.iniciar(CTX, p);
  assert.equal(r.tipo, "ok");
  return (r as { valor: RespostaDaImportacao }).valor;
}

/** Espera pelo fim da aplicação em fundo. */
async function acabada(m: ReturnType<typeof montar>): Promise<EstadoDaImportacao> {
  for (let i = 0; i < 200; i += 1) {
    const r = await m.motor.estado(CTX);
    assert.equal(r.tipo, "ok");
    const valor = (r as { valor: EstadoDaImportacao | null }).valor;
    if (valor?.estado === "concluida") return valor;
    await new Promise((f) => setImmediate(f));
  }
  throw new Error("a importacao nao acabou");
}

const CSV = "sku;nome;categoria;preco_tipo;preco_kz;stock\nA-1;Arroz;mercearia;fixo;1000;5\nB-2;Óleo;mercearia;fixo;2 500;0\n";

// ------------------------------------------------------------------- feliz

test("KAM-390 feliz: cria e actualiza, com precos em minor, stock gravado, auditoria e contagem", async () => {
  const m = montar([oferta("A-1", { nome: "Arroz", preco_minor: "90000", stock_quantidade: "2" })]);
  assert.equal((await carregar(m, pedido(CSV))).resultado, "aceite");
  const fim = await acabada(m);
  assert.deepEqual([fim.linhas, fim.tratadas, fim.criadas, fim.actualizadas, fim.iguais], [2, 2, 1, 1, 0]);
  assert.equal(fim.porPublicar, 1, "o produto novo fica em rascunho, e o relatorio di-lo");
  assert.deepEqual(fim.recusadas, []);
  assert.equal(String(m.base.ofertas.get("A-1")!["preco_minor"]), "100000");
  assert.equal(m.base.ofertas.get("A-1")!["stock_quantidade"], "5");
  assert.equal(m.base.ofertas.get("B-2")!["stock_quantidade"], "0");
  assert.equal(m.base.ofertas.get("B-2")!["estado"], "rascunho");
  assert.equal(m.base.auditorias.length, 4, "preco e stock de cada linha");
  assert.ok(m.base.auditorias.every((a) => a[2] === "dono-1"));
  assert.equal(m.base.importacoes[0]!["linhas"], null, "o ficheiro nao fica guardado");
});

test("KAM-390: publicar poe a venda o produto com categoria e nome permitido", async () => {
  const m = montar();
  await carregar(m, pedido(CSV, { publicar: true }));
  const fim = await acabada(m);
  assert.equal(fim.porPublicar, 0);
  assert.equal(m.base.ofertas.get("A-1")!["estado"], "publicado");
});

test("KAM-390: publicar poe a venda o rascunho de uma importacao anterior", async () => {
  const m = montar();
  await carregar(m, pedido(CSV));
  assert.equal((await acabada(m)).porPublicar, 2);
  await carregar(m, pedido(CSV, { publicar: true }));
  const fim = await acabada(m);
  assert.deepEqual([fim.criadas, fim.actualizadas, fim.porPublicar], [0, 2, 0]);
  assert.equal(m.base.ofertas.get("A-1")!["estado"], "publicado");
});

test("KAM-390: um nome que o screening nao permite entra em rascunho, e nao se perde", async () => {
  const m = montar([], { publicavel: false });
  await carregar(m, pedido(CSV, { publicar: true }));
  const fim = await acabada(m);
  assert.deepEqual([fim.criadas, fim.porPublicar, fim.recusadas.length], [2, 2, 0]);
  assert.equal(m.base.ofertas.get("A-1")!["estado"], "rascunho");
});

test("KAM-390: a publicacao recusada pela base repete a linha sem publicar", async () => {
  const m = montar();
  // O screening diz que sim, e o trigger da base diz que nao.
  const motor = importacoes({ ...m.daImportacao, publicavel: async () => true });
  await motor.iniciar(CTX, pedido(CSV, { publicar: true }));
  const fim = await acabada(m);
  assert.deepEqual([fim.criadas, fim.porPublicar], [2, 2]);
  assert.equal(m.base.auditorias.length, 4, "a tentativa desfeita nao deixa auditoria");
});

test("KAM-390: o ficheiro so com sku e stock nao mexe em mais nada", async () => {
  const antes = oferta("A-1", { stock_quantidade: "2", preco_valido_ate: "2027-01-01T00:00:00.000Z" });
  const m = montar([antes]);
  await carregar(m, pedido("sku;stock\nA-1;9\n"));
  await acabada(m);
  const depois = m.base.ofertas.get("A-1")!;
  assert.deepEqual({ ...depois, stock_quantidade: "2", stock_verificado_at: null }, antes);
  assert.equal(depois["stock_quantidade"], "9");
});

test("KAM-390: um publicado que muda de nome passa pelo screening antes de se escrever", async () => {
  const m = montar([oferta("A-1", { nome: "Antigo" })]);
  await carregar(m, pedido("sku;nome\nA-1;Novo\n"));
  await acabada(m);
  assert.deepEqual(m.nomesConferidos, ["Novo"]);
});

// --------------------------------------------------------------- validacao

test("KAM-390 validacao: as linhas mas recusam-se com o motivo e as outras seguem", async () => {
  const m = montar([
    oferta("RES", { stock_quantidade: "9", stock_reservada: "4" }),
    oferta("ARQ", { estado: "arquivado" }), oferta("CARO"), oferta("APAGADA", { apagada: true }),
  ]);
  const csv = [
    "sku;nome;preco_tipo;preco_kz;stock",
    "BOA;Boa;fixo;100;1", "VIR;Virgula;fixo;12,50;1", "REP;Um;fixo;100;1", "REP;Dois;fixo;100;1",
    "SO;;;;3", "RES;;;;3", "ARQ;;;;3", "CARO;;fixo;1501;", "APAGADA;Volta;fixo;100;1", "",
  ].join("\n");
  await carregar(m, pedido(csv));
  const fim = await acabada(m);
  assert.deepEqual(fim.recusadas, [
    { numero: 3, sku: "VIR", motivo: "preco_invalido" },
    { numero: 4, sku: "REP", motivo: "sku_repetido" },
    { numero: 5, sku: "REP", motivo: "sku_repetido" },
    { numero: 6, sku: "SO", motivo: "produto_novo_incompleto" },
    { numero: 7, sku: "RES", motivo: "abaixo_do_reservado", minimo: 4 },
    { numero: 8, sku: "ARQ", motivo: "produto_arquivado" },
    { numero: 9, sku: "CARO", motivo: "variacao_por_confirmar" },
    { numero: 10, sku: "APAGADA", motivo: "produto_arquivado" },
  ]);
  assert.deepEqual([fim.linhas, fim.tratadas, fim.criadas], [9, 9, 1]);
  assert.equal(m.base.ofertas.get("RES")!["stock_quantidade"], "9", "a reserva nao se atropela");
});

test("KAM-630: um produto que ja estava a 0 Kz pede um preco, e com ele grava-se", async () => {
  const m = montar([oferta("A", { preco_minor: "0" }), oferta("B", { preco_minor: "0" })]);
  await carregar(m, pedido("sku;stock\nA;5\n"));
  assert.deepEqual((await acabada(m)).recusadas, [{ numero: 2, sku: "A", motivo: "preco_invalido" }]);
  await carregar(m, pedido("sku;preco_tipo;preco_kz;stock\nB;fixo;100;5\n", { confirmarVariacao: true }));
  assert.deepEqual((await acabada(m)).recusadas, []);
});

test("KAM-391: um artigo repartido por pontos recusa outro total, e o mesmo passa", async () => {
  const m = montar([
    oferta("REP", { stock_quantidade: "9", repartido: true }), oferta("IGUAL", { stock_quantidade: "9", repartido: true }),
  ]);
  await carregar(m, pedido("sku;preco_tipo;preco_kz;stock\nREP;fixo;1100;5\nIGUAL;fixo;1100;9\n"));
  const fim = await acabada(m);
  assert.deepEqual(fim.recusadas.map((l) => [l.sku, l.motivo]), [["REP", "stock_repartido"]]);
  assert.deepEqual(["REP", "IGUAL"].map((sku) => String(m.base.ofertas.get(sku)!["preco_minor"])), ["100000", "110000"]);
});

test("KAM-390 validacao: uma linha recusada no stock nao deixa o preco escrito", async () => {
  const m = montar([oferta("RES", { stock_quantidade: "9", stock_reservada: "4" })], {
    // O reservado sobe entre a leitura e a escrita: quem recusa e o CHECK da base.
    antes: (sql) => { if (sql === SQL_DECLARAR_STOCK) throw Object.assign(new Error("check"), { code: "23514" }); },
  });
  await carregar(m, pedido("sku;preco_tipo;preco_kz;stock\nRES;fixo;1100;5\n"));
  const fim = await acabada(m);
  assert.deepEqual(fim.recusadas.map((l) => l.motivo), ["recusada_pela_base"]);
  assert.equal(m.base.ofertas.get("RES")!["preco_minor"], "100000");
  assert.deepEqual([m.base.auditorias, m.base.eventos], [[], []]);
});

test("KAM-390: a variacao confirmada passa", async () => {
  const m = montar([oferta("CARO")]);
  await carregar(m, pedido("sku;preco_tipo;preco_kz\nCARO;fixo;9000\n", { confirmarVariacao: true }));
  assert.equal((await acabada(m)).actualizadas, 1);
});

// ------------------------------------------------- permanente e timeout

test("KAM-390 permanente: um ficheiro que nao e CSV recusa-se inteiro, e nada fica", async () => {
  const m = montar();
  const r = await carregar(m, { ...pedido(""), conteudo: Buffer.from([0x50, 0x4b, 0x03, 0x04, 0x00]) });
  assert.deepEqual(r, { resultado: "recusada", motivo: "nao_e_csv", coluna: null });
  assert.deepEqual(m.base.importacoes, []);
});

test("KAM-390 timeout: o pedido responde sem esperar pelas linhas, e o estado ve-se", async () => {
  const m = montar();
  const linhas = Array.from({ length: 300 }, (_, i) => `P-${i};Produto ${i};fixo;100;1`);
  const r = await carregar(m, pedido(["sku;nome;preco_tipo;preco_kz;stock", ...linhas].join("\n")));
  assert.equal(r.resultado, "aceite");
  assert.ok(r.resultado === "aceite" && r.importacao.estado === "em_curso" && r.importacao.tratadas < 300);
  for (let i = 0; m.base.importacoes[0]!["estado"] === "em_curso" && i < 5_000; i += 1) await new Promise((f) => setImmediate(f));
  assert.equal((await acabada(m)).criadas, 300);
});

// ------------------------------------------------ transitoria e parcial

test("KAM-390 transitoria: a base cai a meio, a linha repete-se e nenhuma se perde nem duplica", async () => {
  let falhas = 2;
  const m = montar([], {
    antes: (sql, p) => {
      if (sql === SQL_DECLARAR_STOCK && p[1] === "B-2" && falhas-- > 0) throw Object.assign(new Error("caiu"), { code: "57P01" });
    },
  });
  await carregar(m, pedido(CSV));
  const fim = await acabada(m);
  assert.deepEqual([fim.criadas, fim.recusadas.length], [2, 0]);
  assert.deepEqual(m.esperas, ESPERAS_MS.slice(0, 2));
  assert.equal(m.base.auditorias.length, 4);
});

test("KAM-390 parcial: o processo cai a meio de uma linha, nada fica meio escrito e a retoma comeca nela", async () => {
  let morto = false;
  const m = montar([], {
    antes: (sql, p) => {
      if (sql === SQL_DECLARAR_STOCK && p[1] === "B-2") morto = true;
      if (morto) throw new Error("processo morto");
    },
  });
  await carregar(m, pedido(CSV)).catch(() => undefined);
  for (let i = 0; m.esperas.length < ESPERAS_MS.length && i < 1_000; i += 1) await new Promise((f) => setImmediate(f));
  await new Promise((f) => setTimeout(f, 5));
  assert.equal(m.base.importacoes[0]!["proxima"], 1, "a primeira linha ficou confirmada");
  assert.equal(m.base.ofertas.has("B-2"), false, "a segunda nao ficou meia escrita");

  // Outro processo le o estado, ve-a parada e retoma-a.
  const auditorias = m.base.auditorias.length;
  const novo = montar();
  Object.assign(novo.base, structuredClone(m.base));
  novo.base.importacoes[0]!["parada"] = true;
  await novo.motor.estado({ ...CTX, actor: { kind: "dono", id: "outro-da-equipa" } });
  const fim = await acabada(novo);
  assert.deepEqual([fim.criadas, fim.tratadas], [2, 2]);
  assert.equal(novo.base.auditorias.length, auditorias + 2);
  assert.ok(novo.base.auditorias.every((a) => a[2] === "dono-1"), "a auditoria e de quem carregou o ficheiro");
});

test("KAM-390: quem chega atrasado a uma linha ja aplicada para sem a repetir", async () => {
  const m = montar();
  await carregar(m, pedido(CSV));
  const [um, outro] = await Promise.all([m.motor.aplicar(CTX, "imp-1"), m.motor.aplicar(CTX, "imp-1")]);
  assert.ok(!(um && outro));
  const fim = await acabada(m);
  assert.equal(fim.criadas, 2);
  assert.equal(m.base.auditorias.length, 4);
});

// ------------------------------------- a mesma folha, e duas ao mesmo tempo

test("KAM-390 idempotencia: o mesmo ficheiro devolve o relatorio e nao repoe o que se vendeu", async () => {
  const m = montar();
  await carregar(m, pedido(CSV));
  await acabada(m);
  m.base.ofertas.get("A-1")!["stock_quantidade"] = "3";
  const r = await carregar(m, pedido(CSV));
  assert.equal(r.resultado, "repetida");
  assert.equal(m.base.ofertas.get("A-1")!["stock_quantidade"], "3");
  assert.equal(m.base.importacoes.length, 1);
});

test("KAM-390 idempotencia: reaplicado a pedido, o catalogo e o mesmo e nada se audita", async () => {
  const m = montar();
  await carregar(m, pedido(CSV));
  await acabada(m);
  const catalogo = structuredClone(m.base.ofertas);
  const [auditorias, eventos] = [m.base.auditorias.length, m.base.eventos.length];
  assert.equal((await carregar(m, pedido(CSV, { repetir: true }))).resultado, "aceite");
  const fim = await acabada(m);
  assert.equal(fim.iguais, 2);
  assert.deepEqual(m.base.ofertas, catalogo);
  assert.deepEqual([m.base.auditorias.length, m.base.eventos.length], [auditorias, eventos]);
});

test("KAM-390: com outras opcoes o ficheiro aplica-se, e so repoe o stock das linhas que nao tinham entrado", async () => {
  const m = montar([oferta("CARO")]);
  const csv = "sku;nome;categoria;preco_tipo;preco_kz;stock\nA-1;Arroz;mercearia;fixo;1000;5\nCARO;;;fixo;9000;8\n";
  await carregar(m, pedido(csv));
  assert.deepEqual((await acabada(m)).recusadas.map((l) => l.motivo), ["variacao_por_confirmar"]);
  m.base.ofertas.get("A-1")!["stock_quantidade"] = "2";
  assert.equal((await carregar(m, pedido(csv, { publicar: true, confirmarVariacao: true }))).resultado, "aceite");
  await acabada(m);
  const [arroz, caro] = [m.base.ofertas.get("A-1")!, m.base.ofertas.get("CARO")!];
  assert.deepEqual([arroz["estado"], arroz["stock_quantidade"]], ["publicado", "2"], "o que se vendeu fica vendido");
  assert.deepEqual([String(caro["preco_minor"]), caro["stock_quantidade"]], ["900000", "8"]);
});

test("KAM-500: o mesmo pedido outra vez poe a venda o que ficou por ler, e nao toca no resto", async () => {
  const opcoes = { publicavel: false };
  const m = montar([oferta("A-1", { nome: "Arroz", preco_minor: "100000" })], opcoes);
  const mesmo = pedido(CSV, { publicar: true });
  await carregar(m, mesmo);
  assert.equal((await acabada(m)).porPublicar, 1);
  // Entretanto vendeu-se dos dois, e o preco do que esta a venda mudou no painel.
  Object.assign(m.base.ofertas.get("A-1")!, { stock_quantidade: "1", preco_minor: "110000" });
  m.base.ofertas.get("B-2")!["stock_quantidade"] = "7";
  opcoes.publicavel = true;
  assert.equal((await carregar(m, mesmo)).resultado, "aceite");
  const fim = await acabada(m);
  assert.deepEqual([fim.linhas, fim.porPublicar], [1, 0]);
  const [a, b] = [m.base.ofertas.get("A-1")!, m.base.ofertas.get("B-2")!];
  assert.deepEqual([a["stock_quantidade"], a["preco_minor"]], ["1", "110000"]);
  assert.deepEqual([b["estado"], b["stock_quantidade"]], ["publicado", "7"]);
  assert.equal((await carregar(m, mesmo)).resultado, "repetida", "sem nada por publicar nao se repete");
});

test("KAM-390: um ficheiro antigo carregado depois de outro tambem pede confirmacao", async () => {
  const m = montar();
  await carregar(m, pedido(CSV));
  await acabada(m);
  await carregar(m, pedido("sku;stock\nA-1;1\n"));
  await acabada(m);
  assert.equal((await carregar(m, pedido(CSV, { publicar: true }))).resultado, "repetida");
  assert.equal(m.base.ofertas.get("A-1")!["stock_quantidade"], "1");
});

test("KAM-390: uma retoma tardia recusa o produto que mudou depois de o ficheiro ser carregado", async () => {
  for (const [antiga, esperado] of [[true, "2"], [false, "5"]] as const) {
    const m = montar([oferta("A-1", { nome: "Arroz", stock_quantidade: "2", atualizado_at: "2026-12-23T08:00:00.000Z" })], {
      antes: (sql) => { if (sql === SQL_LINHAS_DA_IMPORTACAO) m.base.importacoes[0]!["antiga"] = antiga; },
    });
    await carregar(m, pedido("sku;stock\nA-1;5\n"));
    const fim = await acabada(m);
    assert.deepEqual(fim.recusadas.map((l) => l.motivo), antiga ? ["mudou_entretanto"] : []);
    assert.equal(m.base.ofertas.get("A-1")!["stock_quantidade"], esperado);
  }
});

test("KAM-390: o COMMIT que entra e perde a resposta nao para a importacao nem repete a linha", async () => {
  const m = montar();
  let perdida = false;
  const motor = importacoes({
    ...m.daImportacao,
    async abrir(ctx, trabalho) {
      const r = await m.daImportacao.abrir(ctx, trabalho);
      if (!perdida && m.base.importacoes[0]?.["proxima"] === 1) { perdida = true; throw new Error("ligacao caiu"); }
      return r;
    },
  });
  await motor.iniciar(CTX, pedido(CSV));
  assert.deepEqual([(await acabada(m)).criadas, perdida], [2, true]);
  assert.equal(m.base.auditorias.length, 4);
});

test("KAM-602: uma importacao interrompida pela base diz o codigo na forma que o registo aceita", async () => {
  const m = montar();
  let avisado: (codigo: string | undefined) => void = () => undefined;
  const aviso = new Promise<string | undefined>((feito) => { avisado = feito; });
  const motor = importacoes({
    ...m.daImportacao,
    async abrir(ctx, trabalho) {
      if (m.base.importacoes.length > 0) throw Object.assign(new Error("encravou"), { code: "40P01" });
      return m.daImportacao.abrir(ctx, trabalho);
    },
    aviso: (desfecho, codigo) => { if (desfecho === "importacao_interrompida") avisado(codigo); },
  });
  // O estado que se le a seguir falha tambem: so o aviso interessa.
  await motor.iniciar(CTX, pedido(CSV)).catch(() => undefined);
  assert.equal(await aviso, "40_P01");
});

test("KAM-390 concorrente: a segunda importacao da loja e recusada enquanto a primeira corre", async () => {
  const m = montar();
  const [a, b] = await Promise.all([carregar(m, pedido(CSV)), carregar(m, pedido("sku;stock\nA-1;1\n"))]);
  assert.deepEqual([a.resultado, b.resultado].sort(), ["aceite", "em_curso"]);
  await acabada(m);
  assert.equal(m.base.importacoes.length, 1);
});

test("KAM-390: so o dono importa", async () => {
  const m = montar();
  for (const kind of ["agente", "sistema", "ops"] as const) {
    const r = await m.motor.iniciar({ ...CTX, actor: { kind, id: "x" } }, pedido(CSV));
    assert.deepEqual(r, { tipo: "erro", erro: "VALIDATION_ERROR" });
    assert.deepEqual(await m.motor.estado({ ...CTX, actor: { kind, id: "x" } }), r);
  }
});

// ------------------------------------------------------------ ajustarStock

const ajustar = (m: ReturnType<typeof montar>, qty: number) =>
  comRegisto(m.deps, CTX, (r) => ajustarStock(r, { sku: "A-1", qty, motivo: "ajuste_do_dono" }));

test("KAM-390: o ajustarStock grava a quantidade e audita, e repetido nao duplica", async () => {
  const m = montar([oferta("A-1")]);
  assert.equal((await ajustar(m, 7)).tipo, "ok");
  assert.equal(m.base.ofertas.get("A-1")!["stock_quantidade"], "7");
  assert.equal(m.base.auditorias.length, 1);
  assert.deepEqual(m.base.eventos, ["stock.adjusted"]);
  assert.equal((await ajustar(m, 7)).tipo, "ok");
  assert.deepEqual([m.base.auditorias.length, m.base.eventos.length], [1, 1]);
});

test("KAM-390: abaixo do reservado recusa, e no reservado aceita", async () => {
  const m = montar([oferta("A-1", { stock_quantidade: "9", stock_reservada: "4" })]);
  assert.deepEqual(await ajustar(m, 3), { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.deepEqual([m.base.auditorias, m.base.eventos], [[], []]);
  assert.equal((await ajustar(m, 4)).tipo, "ok");
});

test("KAM-390: com a bandeira desligada a quantidade nao se grava", async () => {
  const m = montar([oferta("A-1")], { stockDoDono: false });
  assert.equal((await ajustar(m, 7)).tipo, "ok");
  assert.equal(m.base.ofertas.get("A-1")!["stock_quantidade"], null);
});

test("KAM-390: o painel abaixo do reservado recusa sem gravar o preco que vinha com ele", async () => {
  const m = montar([oferta("A-1", { stock_quantidade: "9", stock_reservada: "4" })]);
  const alterar = (stock: number, versao: string) =>
    comRegisto(m.deps, CTX, (r) =>
      alterarOferta(r, { sku: "A-1", preco: { tipo: "fixo", minor: 110_000n }, stock, versao }));
  const versao = "2026-12-22T10:00:00.000001Z";
  assert.deepEqual(await alterar(3, versao), { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.equal((await alterar(3, "2026-12-22T09:00:00.000001Z")).tipo, "conflito");
  assert.equal(m.base.ofertas.get("A-1")!["preco_minor"], "100000");
  assert.equal((await alterar(4, versao)).tipo, "ok");
  assert.equal(m.base.ofertas.get("A-1")!["stock_quantidade"], "4");
});

// ----------------------------------------------------- o que o cliente ouve

test("KAM-390: esgotado, a vista diz sem stock em qualquer modo, e so com a bandeira", async () => {
  for (const modo of ["garantido", "indicativo", "confirmar_dono"]) {
    const o = oferta("A-1", { stock_modo: modo, stock_quantidade: "2", stock_reservada: "2" });
    const vista = async (stockDoDono: boolean) => {
      const m = montar([o], { stockDoDono });
      const r = await comRegisto(m.deps, CTX, (reg) => getOfferView(reg, "A-1", new Date("2026-12-22T12:00:00Z")));
      assert.equal(r.tipo, "ok");
      return (r as { valor: { disponibilidade: string; stockQuantidade: bigint | null } }).valor;
    };
    const ligada = await vista(true);
    assert.equal(ligada.disponibilidade, SEM_STOCK);
    assert.equal(ligada.stockQuantidade, 2n);
    assert.notEqual((await vista(false)).disponibilidade, SEM_STOCK);
  }
});

test("KAM-390: com unidades livres, um indicativo continua a nao dizer o numero", async () => {
  const m = montar([oferta("A-1", { stock_quantidade: "3", stock_reservada: "2" })]);
  const r = await comRegisto(m.deps, CTX, (reg) => getOfferView(reg, "A-1", new Date("2026-12-22T12:00:00Z")));
  assert.equal((r as { valor: { stockQuantidade: bigint | null } }).valor.stockQuantidade, null);
});

// ------------------------------------------------ KAM-385: o codigo de barras

const EAN = "4006381333931";
const VERSAO = "2026-12-22T10:00:00.000001Z";

test("KAM-385: a folha grava o codigo, audita-o, e a segunda vez nao muda nada", async () => {
  const m = montar([oferta("A-1", { stock_quantidade: "5" })]);
  const csv = `sku;codigo_barras\nA-1;${EAN}\n`;
  await carregar(m, pedido(csv));
  assert.deepEqual([(await acabada(m)).actualizadas, m.base.ofertas.get("A-1")!["codigo_barras"]], [1, EAN]);
  assert.equal(m.base.auditorias.length, 1);
  assert.deepEqual([m.base.auditorias[0]![3], String(m.base.auditorias[0]![7]).includes(EAN)], ["settings.update", true]);
  await carregar(m, pedido(csv, { repetir: true }));
  assert.equal((await acabada(m)).iguais, 1);
  assert.equal(m.base.auditorias.length, 1);
});

test("KAM-385: o codigo de outro produto recusa a linha inteira, e uma celula vazia nao o tira", async () => {
  const m = montar([oferta("A-1", { codigo_barras: EAN }), oferta("B-2", { stock_quantidade: "1" })]);
  await carregar(m, pedido(`sku;codigo_barras;stock\nA-1;;4\nB-2;${EAN};9\n`));
  const fim = await acabada(m);
  assert.deepEqual(fim.recusadas, [{ numero: 3, sku: "B-2", motivo: "codigo_barras_de_outro_produto" }]);
  assert.equal(m.base.ofertas.get("B-2")!["stock_quantidade"], "1");
  assert.equal(m.base.ofertas.get("A-1")!["codigo_barras"], EAN);
});

async function noPainel(m: ReturnType<typeof montar>, sku: string, codigoBarras: string | null) {
  return comRegisto(m.deps, CTX, (r) => alterarOferta(r, { sku, preco: null, codigoBarras, versao: VERSAO }));
}

test("KAM-385: o dono escreve e tira o codigo no painel, e o preco fica como esta", async () => {
  const m = montar([oferta("A-1")]);
  const escrito = await noPainel(m, "A-1", "4 006381 333931");
  assert.ok(escrito.tipo === "ok");
  assert.deepEqual([escrito.valor.codigoBarras, escrito.valor.precoMinor], [EAN, 100_000n]);
  assert.deepEqual(m.base.eventos, [], "o indice nao guarda o codigo");
  const tirado = await noPainel(m, "A-1", null);
  assert.ok(tirado.tipo === "ok");
  assert.equal(tirado.valor.codigoBarras, null);
  assert.equal(m.base.auditorias.length, 2);
  await noPainel(m, "A-1", null);
  assert.equal(m.base.auditorias.length, 2, "tirar o que nao esta la nao e uma mudanca");
});

test("KAM-385: um codigo errado ou de outro produto recusa-se, e nada se grava", async () => {
  const m = montar([oferta("A-1", { codigo_barras: EAN }), oferta("B-2")]);
  for (const codigo of [EAN, "4006381333930", "abc"]) {
    assert.deepEqual(await noPainel(m, "B-2", codigo), { tipo: "erro", erro: "VALIDATION_ERROR" }, codigo);
  }
  assert.equal(m.base.ofertas.get("B-2")!["codigo_barras"], undefined);
  assert.equal(m.base.auditorias.length, 0);
});

test("KAM-385: com a bandeira desligada o codigo nao se grava, e a resposta traz o que la esta", async () => {
  const m = montar([oferta("A-1")], { codigoDeBarras: false });
  const r = await noPainel(m, "A-1", EAN);
  assert.ok(r.tipo === "ok");
  assert.equal(r.valor.codigoBarras, null);
  assert.equal(m.base.auditorias.length, 0);
});

test("KAM-385: um ficheiro aceite ja nao grava o codigo se a bandeira se desligou entretanto", async () => {
  const m = montar([oferta("A-1")]);
  Object.assign(m.deps, { codigoDeBarras: false });
  await carregar(m, pedido(`sku;codigo_barras;stock\nA-1;${EAN};4\n`));
  await acabada(m);
  assert.deepEqual([m.base.ofertas.get("A-1")!["codigo_barras"], String(m.base.ofertas.get("A-1")!["stock_quantidade"])], [undefined, "4"]);
});

test("KAM-385: a vista que o Vendedor cita nao traz o codigo", async () => {
  const m = montar([oferta("A-1", { codigo_barras: EAN })]);
  const r = await comRegisto(m.deps, CTX, (reg) => getOfferView(reg, "A-1", new Date("2026-12-22T12:00:00Z")));
  assert.ok(r.tipo === "ok");
  assert.ok(!Object.values(r.valor).includes(EAN));
});

// ------------------------------------------------ KAM-668: o tipo de produto

const serve = (tipo: string): ConferenciaDoTipo => ({
  desfecho: "serve", conferido: { tipo, nome: "x", textos: { descricao: null, caracteristicas: [], garantia: null } },
});

test("KAM-668: o tipo entra num produto que existe e num novo, e o igual nao conta como mudanca", async () => {
  const m = montar([oferta("A-1"), oferta("B-2")], { tipo: (t) => (t === "Rato" ? { desfecho: "igual" } : serve(t)) });
  await carregar(m, pedido("sku;nome;preco_kz;tipo\nA-1;;;Impressora\nB-2;;;Rato\nC-3;HP 107w;9000;Impressora\n"));
  const fim = await acabada(m);
  assert.deepEqual([fim.criadas, fim.actualizadas, fim.iguais, fim.recusadas], [1, 1, 1, []]);
  assert.deepEqual(["A-1", "B-2", "C-3"].map((s) => m.base.ofertas.get(s)!["tipo"]), ["Impressora", undefined, "Impressora"]);
});

test("KAM-668: um tipo que nao passa recusa a linha inteira, com a razao", async () => {
  for (const [desfecho, motivo] of [
    ["recusado", "tipo_recusado"], ["por_verificar", "tipo_por_verificar"], ["ficha_cheia", "ficha_cheia"],
  ] as const) {
    const m = montar([oferta("A-1", { stock_quantidade: "1" })], { tipo: () => ({ desfecho }) });
    await carregar(m, pedido("sku;stock;tipo\nA-1;9;Impressora\n"));
    assert.deepEqual((await acabada(m)).recusadas, [{ numero: 2, sku: "A-1", motivo }]);
    assert.equal(m.base.ofertas.get("A-1")!["stock_quantidade"], "1");
  }
  const tarde = montar([oferta("A-1", { stock_quantidade: "1" })], { tipo: serve, gravarTipo: () => false });
  await carregar(tarde, pedido("sku;stock;tipo\nA-1;9;Impressora\n"));
  assert.deepEqual((await acabada(tarde)).recusadas, [{ numero: 2, sku: "A-1", motivo: "tipo_recusado" }]);
  assert.equal(tarde.base.ofertas.get("A-1")!["stock_quantidade"], "1", "recusado sob a tranca, o stock volta ao que estava");
});

test("KAM-668: uma combinacao nao leva tipo, e o produto dela leva", async () => {
  const m = montar([oferta("A", { com_variantes: true }), oferta("A-P", { variante_de: "A" })], { tipo: serve });
  await carregar(m, pedido("sku;tipo\nA;Camisola\nA-P;Camisola\n"));
  assert.deepEqual((await acabada(m)).recusadas, [{ numero: 3, sku: "A-P", motivo: "produto_com_variantes" }]);
  assert.equal(m.base.ofertas.get("A")!["tipo"], "Camisola");
});

test("KAM-668: a ficha que mudou a meio repete a linha, e confere-se de novo", async () => {
  let conferidas = 0;
  let gravacoes = 0;
  const m = montar([oferta("A-1")], {
    tipo: (t) => { conferidas += 1; return serve(t); },
    gravarTipo: () => { gravacoes += 1; if (gravacoes === 1) throw new Error("a ficha mudou"); return true; },
  });
  await carregar(m, pedido("sku;tipo\nA-1;Impressora\n"));
  assert.equal((await acabada(m)).actualizadas, 1);
  assert.deepEqual([conferidas, gravacoes], [2, 2]);
});
