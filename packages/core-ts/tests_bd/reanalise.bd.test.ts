/**
 * A re-análise de uma política nova contra a base, com a ficha do produto (KAM-479).
 *
 * Corre o `reanalisar` pela `dependenciasDaReanalise`, com as ligações de `kamba_app` e de `kamba_batch`,
 * sobre lojas semeadas como o COM as deixa: o nome e a ficha com a decisão da versão antiga. O classificador é
 * um duplo que lê o texto. O que o COM e a pesquisa fazem com a ficha calada mede-se em
 * `db/tests_entrada/test_ficha_do_produto.py` e `db/tests_produtos/test_filtros.py`.
 */

import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { after, before, describe, it } from "node:test";

import type pg from "pg";

import {
  conteudoSha256,
  dependenciasDaReanalise,
  politicaCorrente,
  reanalisar,
  SQL_FICHA_SOB_TRANCA,
  textosDaFicha,
  type ClassificadorDeCategorias,
  type ClienteSql,
  type Decisao,
  type PoliticaCompilada,
  type PosicaoNoCatalogo,
} from "../src/screening/index.ts";
import { comALinhaTrancada, criarTenant, ligar } from "./apoio.ts";

const ANTIGA = politicaCorrente().versao;
const versao = (v: string): PoliticaCompilada => ({ ...politicaCorrente(), versao: v });
const NOVA = versao("9.0.0+ensaio");
const SEGUINTE = versao("9.1.0+ensaio");
const CATEGORIA = "moda";

interface Ficha {
  readonly descricao?: string | null;
  readonly caracteristicas?: readonly string[];
  readonly garantia?: string | null;
}
const FICHA = { descricao: "Camisola de malha, corte largo.", caracteristicas: ["Cor: azul", "Tamanho: M"], garantia: "12 meses" };
const comNome = (nome: string, f: Ficha) => ({ nome, descricao: null, caracteristicas: [], garantia: null, ...f });

describe("a re-analise da ficha contra a base", () => {
  let admin: pg.Client;
  let app: pg.Client;
  let batch: pg.Client;
  let tenant = "";

  before(async () => {
    [admin, app, batch] = await Promise.all([ligar("admin"), ligar("app"), ligar("batch")]);
  });
  after(async () => {
    await admin.query("UPDATE platform.offer_terms SET estado = 'arquivado' WHERE tenant_id = ANY($1::uuid[])", [lojas]);
    await Promise.all([admin, app, batch].map((c) => c.end()));
  });

  const lojas: string[] = [];
  async function loja(): Promise<void> {
    tenant = await criarTenant(admin, "reanalise");
    lojas.push(tenant);
    await decidir("categoria", CATEGORIA, "permitida", randomBytes(32));
  }

  async function decidir(tipo: string, ref: string, decisao: Decisao, sha: Uint8Array, v = ANTIGA, origem = "regra") {
    await admin.query(
      `INSERT INTO platform.screening_decision
         (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, versao_politica, origem, conteudo_sha256)
       VALUES ($1, $2, $3, $4, '{}', $5, $6, $7)`,
      [tenant, tipo, ref, decisao, v, origem, Buffer.from(sha)],
    );
  }
  const sha = (textos: readonly string[]) => conteudoSha256({ categoria_declarada: CATEGORIA, textos });

  /** Um publicado como o COM o deixa: aprovado na versão antiga, o nome e a ficha. */
  async function publicado(sku: string, nome: string, f: Ficha = {}): Promise<void> {
    const ficha = comNome(nome, f);
    await admin.query(
      `INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, estado,
         descricao, caracteristicas, garantia, ficha_origem)
       VALUES ($1, $2, $3, 'fixo', 100000, 'publicado', $4, $5, $6, 'dono')`,
      [tenant, sku, nome, ficha.descricao, ficha.caracteristicas, ficha.garantia],
    );
    await decidir("produto", sku, "permitida", sha([nome]));
    if (textosDaFicha(ficha).length > 1) await decidir("produto", sku, "permitida", sha(textosDaFicha(ficha)));
  }

  /** O que o modelo decide: `condicional` a um texto com a palavra, e nada se `mudo`. */
  const modelo = (o: { recusa?: string; mudo?: string } = {}): ClassificadorDeCategorias => ({
    classificar: async (pedido) => {
      const lido = JSON.stringify(pedido);
      if (o.mudo !== undefined && lido.includes(o.mudo)) throw new Error("sem resposta");
      const recusa = o.recusa !== undefined && lido.includes(o.recusa);
      return { decisao: recusa ? "condicional" : "permitida", confianca: 0.9 } as never;
    },
  });

  async function reler(o: {
    politica?: PoliticaCompilada;
    classificador?: ClassificadorDeCategorias;
    lote?: number;
    maximo?: number;
    continuaDe?: PosicaoNoCatalogo | null;
    /** Corre com o lote já lido, antes de qualquer transacção. */
    depoisDeLer?: () => Promise<void>;
  } = {}) {
    const deps = dependenciasDaReanalise({
      app: app as unknown as ClienteSql,
      batch: batch as unknown as ClienteSql,
      politica: o.politica ?? NOVA,
      classificador: o.classificador ?? modelo(),
    });
    // A base tem publicados de outros ensaios: só se tratam os desta loja.
    const catalogo = {
      async porReanalisar(...[v, limite, depoisDe]: Parameters<typeof deps.catalogo.porReanalisar>) {
        const linhas = await deps.catalogo.porReanalisar(v, 10_000, depoisDe);
        await o.depoisDeLer?.();
        return linhas.filter((l) => l.tenantId === tenant).slice(0, limite);
      },
    };
    return reanalisar({ ...deps, catalogo }, {
      tamanhoDoLote: o.lote ?? 50, maximoPorExecucao: o.maximo ?? 50, depoisDe: o.continuaDe ?? null,
    });
  }

  async function estado(sku: string): Promise<{ estado: string; calada: boolean }> {
    const { rows } = await admin.query(
      "SELECT estado, ficha_recusada_at IS NOT NULL AS calada FROM platform.offer_terms WHERE tenant_id = $1 AND sku = $2",
      [tenant, sku],
    );
    return rows[0] as { estado: string; calada: boolean };
  }
  async function eventos(): Promise<string[]> {
    const { rows } = await admin.query(
      `SELECT tipo, envelope->'payload'->>'estado' AS estado FROM platform.events_outbox
        WHERE tenant_id = $1 ORDER BY agregado_seq`,
      [tenant],
    );
    return rows.map((l) => (l.estado === null ? l.tipo : `${l.tipo}:${l.estado}`));
  }
  async function decisoes(sku: string, v = NOVA.versao): Promise<string[]> {
    const { rows } = await admin.query(
      `SELECT decisao, conteudo_sha256 FROM platform.screening_decision
        WHERE tenant_id = $1 AND sujeito_ref = $2 AND versao_politica = $3 ORDER BY criado_at`,
      [tenant, sku, v],
    );
    return rows.map((l) => l.decisao);
  }

  it("a politica aceita: duas decisoes novas, e nada muda", async () => {
    await loja();
    await publicado("a", "Camisola", FICHA);
    assert.deepEqual(await reler(), { analisados: 2, violacoes: 0, semVeredicto: 0, terminou: true, ultima: null });
    assert.deepEqual(await decisoes("a"), ["permitida", "permitida"]);
    assert.deepEqual(await estado("a"), { estado: "publicado", calada: false });
    assert.deepEqual(await eventos(), []);
    // O resumo do SQL e o do codigo: a execucao seguinte nao os volta a ver.
    assert.equal((await reler()).analisados, 0);
  });

  it("um produto sem ficha le-se uma vez, e so pelo nome", async () => {
    await loja();
    await publicado("a", "Camisola");
    assert.equal((await reler({ politica: versao(ANTIGA) })).analisados, 0, "a decisao que tinha continua a valer");
    assert.equal((await reler()).analisados, 1);
    assert.equal((await reler()).analisados, 0);
  });

  for (const [caso, ficha, classificador] of [
    ["as regras bloqueiam a descricao", { ...FICHA, descricao: "Combina com vinho tinto." }, modelo()],
    ["as regras bloqueiam uma caracteristica", { caracteristicas: ["Cor: azul", "Oferta: cerveja"] }, modelo()],
    ["as regras bloqueiam a garantia", { garantia: "12 meses e uma cerveja" }, modelo()],
    ["o modelo nao aprova", FICHA, modelo({ recusa: "corte largo" })],
  ] as const) {
    it(`${caso}: a ficha cala-se, o produto vende-se, e a loja nao leva violacao`, async () => {
      await loja();
      await publicado("a", "Camisola", ficha);
      assert.deepEqual(await reler({ classificador }), { analisados: 2, violacoes: 0, semVeredicto: 0, terminou: true, ultima: null });
      assert.deepEqual(await estado("a"), { estado: "publicado", calada: true });
      // A pesquisa volta a escrever o produto, sem a ficha.
      assert.deepEqual(await eventos(), ["catalog.product_changed:publicado"]);
      assert.equal((await reler({ classificador })).analisados, 0);
    });
  }

  it("a politica seguinte aceita-a: a ficha volta, e a pesquisa sabe", async () => {
    await loja();
    await publicado("a", "Camisola", FICHA);
    await reler({ classificador: modelo({ recusa: "corte largo" }) });
    await reler({ politica: SEGUINTE });
    assert.deepEqual(await estado("a"), { estado: "publicado", calada: false });
    assert.equal((await eventos()).length, 2);
  });

  it("um pausado: a ficha le-se, para nao voltar a venda com o texto recusado, e o nome nao", async () => {
    await loja();
    await publicado("a", "Camisola", { descricao: "Combina com vinho tinto." });
    await admin.query("UPDATE platform.offer_terms SET estado = 'pausado' WHERE tenant_id = $1", [tenant]);
    assert.equal((await reler()).analisados, 1);
    assert.deepEqual(await estado("a"), { estado: "pausado", calada: true });
    assert.deepEqual(await eventos(), []);
  });

  it("o nome bloqueado tira o produto da venda como antes, e a ficha cala-se ate ser gravada com outro nome", async () => {
    await loja();
    await publicado("a", "Vinho tinto", FICHA);
    await publicado("b", "Camisola", FICHA);
    assert.deepEqual(await reler(), { analisados: 4, violacoes: 1, semVeredicto: 0, terminou: true, ultima: null });
    assert.deepEqual(await estado("a"), { estado: "rascunho", calada: true });
    assert.deepEqual(await decisoes("a"), ["bloqueada", "bloqueada"]);
    assert.deepEqual(await eventos(), ["catalog.product_changed:rascunho", "screening.violation_detected"]);
  });

  it("o classificador nao responde: nada se grava, as outras seguem, e a volta seguinte repete", async () => {
    await loja();
    await publicado("a", "Camisola", { descricao: "Texto mudo." });
    await publicado("b", "Saia", FICHA);
    // Um de cada vez: sem a posicao, a primeira ficha gastava o orcamento todo.
    const r = await reler({ classificador: modelo({ mudo: "Texto mudo" }), lote: 1, maximo: 20 });
    assert.deepEqual(r, { analisados: 4, violacoes: 0, semVeredicto: 1, terminou: true, ultima: null });
    assert.deepEqual(await decisoes("a"), ["permitida"]);
    assert.deepEqual(await decisoes("b"), ["permitida", "permitida"]);
    assert.deepEqual(await estado("a"), { estado: "publicado", calada: false });
    assert.deepEqual(await reler(), { analisados: 1, violacoes: 0, semVeredicto: 0, terminou: true, ultima: null });
  });

  it("o dono corrige a ficha a meio: vale o texto dele, e a volta seguinte le-o", async () => {
    await loja();
    await publicado("a", "Camisola", { descricao: "Combina com vinho tinto." });
    // Duas ligacoes: a re-analise grava a decisao e fica a espera da linha que o dono esta a gravar.
    await comALinhaTrancada(
      admin,
      { sql: "UPDATE platform.offer_terms SET descricao = 'Combina com tudo.' WHERE tenant_id = $1", valores: [tenant] },
      [{ cliente: app, correr: () => reler() }],
    );
    assert.deepEqual(await decisoes("a"), ["permitida", "bloqueada"]);
    assert.deepEqual(await estado("a"), { estado: "publicado", calada: false });
    assert.deepEqual(await eventos(), []);
    assert.equal((await reler()).analisados, 1);
    assert.deepEqual(await estado("a"), { estado: "publicado", calada: false });
  });

  it("fichas que o classificador nunca le nao travam as outras: a execucao seguinte continua dali", async () => {
    await loja();
    for (const sku of ["a", "b"]) await publicado(sku, `Camisola ${sku}`, { descricao: "Texto mudo." });
    await publicado("c", "Saia", { descricao: "Combina com vinho tinto." });
    const o = { classificador: modelo({ mudo: "Texto mudo" }), lote: 1, maximo: 1 };
    let continuaDe: PosicaoNoCatalogo | null = null;
    let voltas = 0;
    do {
      const r: Awaited<ReturnType<typeof reler>> = await reler({ ...o, continuaDe });
      continuaDe = r.ultima;
      voltas += 1;
    } while (continuaDe !== null && voltas < 20);
    assert.equal(voltas, 7);
    assert.equal((await estado("c")).calada, true);
  });

  it("a marca que nao bate com a decisao acerta-se, nos dois sentidos e sem o classificador", async () => {
    await loja();
    await publicado("a", "Camisola", { descricao: "Combina com vinho tinto." });
    await publicado("b", "Saia", FICHA);
    await reler();
    // Um COM anterior a marca, um processo que morreu entre a decisao e a marca, ou uma pessoa que decidiu depois.
    await admin.query(
      "UPDATE platform.offer_terms SET ficha_recusada_at = CASE WHEN sku = 'b' THEN now() END WHERE tenant_id = $1",
      [tenant],
    );
    const nunca = { classificar: () => assert.fail("ja ha decisao") } as unknown as ClassificadorDeCategorias;
    assert.equal((await reler({ classificador: nunca })).analisados, 2);
    assert.deepEqual([(await estado("a")).calada, (await estado("b")).calada], [true, false]);
    assert.equal((await decisoes("a")).length, 2);
    assert.equal((await reler({ classificador: nunca })).analisados, 0);
  });

  it("uma pessoa aprovou o texto nesta versao: a recusa do motor nao a cala", async () => {
    await loja();
    await publicado("a", "Camisola", FICHA);
    await reler({
      classificador: modelo({ recusa: "corte largo" }),
      depoisDeLer: () => decidir("produto", "a", "permitida", sha(textosDaFicha(comNome("Camisola", FICHA))), NOVA.versao, "humano"),
    });
    assert.equal((await estado("a")).calada, false);
  });

  it("se o evento falha, a decisao e a ficha calada desfazem-se com ele", async () => {
    await loja();
    await publicado("a", "Camisola", { descricao: "Combina com vinho tinto." });
    const query = app.query.bind(app);
    app.query = ((sql: string, valores: unknown[]) =>
      sql.includes("evt_emitir") ? Promise.reject(new Error("outbox")) : query(sql, valores)) as never;
    try {
      await assert.rejects(reler(), /outbox/);
    } finally {
      app.query = query as never;
    }
    assert.equal((await estado("a")).calada, false);
    assert.deepEqual(await decisoes("a"), ["permitida"], "so a do nome, que e outra transaccao");
    await reler();
    assert.equal((await estado("a")).calada, true);
  });

  it("a tranca so ve a ficha da propria loja", async () => {
    await loja();
    await publicado("a", "Camisola", FICHA);
    const minha = tenant;
    await loja();
    await app.query("BEGIN");
    await app.query("SELECT set_config('app.tenant_id', $1, true)", [tenant]);
    assert.equal((await app.query(SQL_FICHA_SOB_TRANCA, [minha, "a"])).rows.length, 0);
    await app.query("ROLLBACK");
  });
});
