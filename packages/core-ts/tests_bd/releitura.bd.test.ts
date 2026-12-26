/**
 * A volta que relê o catálogo contra a base (KAM-499): os tectos, o classificador em baixo e o texto ilegível.
 *
 * O que uma decisão faz a um produto está em `reanalise.bd.test.ts`. Aqui a volta corre inteira, com as ligações de
 * `kamba_app` e de `kamba_batch`, e o classificador é um duplo que conta as chamadas.
 */

import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { randomBytes } from "node:crypto";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { after, before, beforeEach, describe, it } from "node:test";

import type pg from "pg";

import {
  darVoltaDaReleitura,
  DestinoNegadoError,
  LIMITES_DA_VOLTA,
  politicaCorrente,
  SQL_GASTO_DO_SCREENING,
  SQL_IDADE_POR_LER,
  SQL_ILEGIVEIS,
  type ClienteSql,
  type LimitesDaVolta,
  type PoliticaCompilada,
} from "../src/screening/index.ts";
import { criarTenant, ligar } from "./apoio.ts";

const NOVA: PoliticaCompilada = { ...politicaCorrente(), versao: "9.5.0+releitura" };

describe("a volta da releitura contra a base", () => {
  let admin: pg.Client;
  let app: pg.Client;
  let batch: pg.Client;
  let lojas: string[] = [];
  const todas: string[] = [];

  /** O modelo: cala-se a um texto com `mudo`, e a tudo numa das lojas `emBaixo`. */
  function modelo(o: { mudo?: string; emBaixo?: readonly string[]; antes?: () => void } = {}) {
    const textos: string[] = [];
    return {
      textos,
      classificar: async (pedido: { textos: readonly string[] }, contexto: { tenantId: string }) => {
        o.antes?.();
        textos.push(pedido.textos.join("|"));
        if (o.emBaixo?.includes(contexto.tenantId)) throw new Error("sem resposta");
        if (o.mudo !== undefined && pedido.textos.join("|").includes(o.mudo)) throw new Error("sem resposta");
        return { decisao: "permitida", confianca: 0.9 } as const;
      },
    };
  }
  const volta = (classificador = modelo(), limites: Partial<LimitesDaVolta> = {}) =>
    darVoltaDaReleitura(
      { app: app as unknown as ClienteSql, batch: batch as unknown as ClienteSql, politica: NOVA, classificador },
      { ...LIMITES_DA_VOLTA, gastoUsd: Number.MAX_VALUE, desistencias: 1_000, ...limites },
    );

  async function loja(...produtos: readonly (readonly [string, string, string?])[]): Promise<string> {
    const tenant = await criarTenant(admin, "releitura");
    lojas.push(tenant);
    todas.push(tenant);
    await admin.query(
      `INSERT INTO platform.screening_decision
         (tenant_id, sujeito_tipo, sujeito_ref, decisao, regras, versao_politica, origem, conteudo_sha256)
       VALUES ($1, 'categoria', 'moda', 'permitida', '{}', '0.0.1+antiga', 'regra', $2)`,
      [tenant, randomBytes(32)],
    );
    for (const [sku, nome, descricao] of produtos) {
      await admin.query(
        `INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, estado, descricao, ficha_origem)
         VALUES ($1, $2, $3, 'fixo', 100000, 'publicado', $4, 'dono')`,
        [tenant, sku, nome, descricao ?? null],
      );
    }
    return tenant;
  }
  async function produto(tenant: string, sku = "a") {
    const { rows } = await admin.query(
      `SELECT o.estado, o.ficha_recusada_at IS NOT NULL AS calada,
              ARRAY(SELECT d.decisao || coalesce(':' || d.regras[array_upper(d.regras, 1)], '') FROM platform.screening_decision d
                     WHERE d.tenant_id = o.tenant_id AND d.sujeito_ref = o.sku AND d.versao_politica = $3 ORDER BY d.criado_at) AS decisoes
         FROM platform.offer_terms o WHERE o.tenant_id = $1 AND o.sku = $2`,
      [tenant, sku, NOVA.versao],
    );
    return rows[0] as { estado: string; calada: boolean; decisoes: string[] };
  }
  const valor = async (sql: string, valores: unknown[] = []) => Number((await batch.query(sql, valores)).rows[0].valor);
  const gastar = (tenant: string, papel: string, usd: string, ha = "0 days") =>
    admin.query(
      `INSERT INTO dat.llm_call_log (tenant_id, trace_id, papel, modelo, fornecedor, no_grafo, custo_usd, resultado, ts)
       VALUES ($1, $2, $3, 'ensaio', 'ensaio', 'ensaio', $4, 'ok', now() - $5::interval)`,
      [tenant, randomBytes(16).toString("hex"), papel, usd, ha],
    );

  const arquivar = () =>
    admin.query("UPDATE platform.offer_terms SET estado = 'arquivado' WHERE tenant_id = ANY($1::uuid[])", [lojas]);
  before(async () => {
    [admin, app, batch] = await Promise.all([ligar("admin"), ligar("app"), ligar("batch")]);
    // Os produtos que os outros ensaios deixaram na base leem-se todos aqui.
    assert.equal((await volta(modelo(), { chamadas: 100_000 })).parou, null);
  });
  beforeEach(async () => {
    await arquivar();
    lojas = [];
  });
  after(async () => {
    await arquivar();
    await Promise.all([admin, app, batch].map((c) => c.end()));
  });

  it("le tudo de uma vez, e a volta seguinte nao gasta nada", async () => {
    const um = await loja(["a", "Camisola", "De malha."], ["b", "Saia"]);
    const outro = await loja(["a", "Vestido"]);
    const m = modelo();
    assert.deepEqual(await volta(m), { chamadas: 4, violacoes: 0, ilegiveis: 0, parou: null });
    assert.equal((await produto(um)).decisoes.length, 2);
    assert.equal((await produto(outro)).decisoes.length, 1);
    assert.deepEqual(await volta(), { chamadas: 0, violacoes: 0, ilegiveis: 0, parou: null });
  });

  it("o gasto no limite: o que as regras proibem sai na mesma, sem uma chamada, e o resto espera", async () => {
    const t = await loja(["a", "Vinho tinto"], ["b", "Camisola", "Combina com vinho tinto."], ["c", "Saia"]);
    const m = modelo();
    assert.deepEqual(await volta(m, { gastoUsd: 0 }), { chamadas: 0, violacoes: 1, ilegiveis: 0, parou: "gasto" });
    assert.deepEqual(m.textos, []);
    assert.equal((await produto(t, "a")).estado, "rascunho");
    assert.equal((await produto(t, "b")).calada, true);
    assert.deepEqual((await produto(t, "c")).decisoes, []);
  });

  it("o gasto e o do screening, de todas as lojas, em trinta dias", async () => {
    const t = await loja();
    const antes = await valor(SQL_GASTO_DO_SCREENING);
    await gastar(t, "screening", "1.25");
    await gastar(await loja(), "screening", "0.50");
    await gastar(t, "router", "7");
    await gastar(t, "screening", "9", "31 days");
    await admin.query(
      `INSERT INTO dat.llm_call_log (tenant_id, trace_id, papel, modelo, fornecedor, no_grafo, resultado)
       SELECT $1, 'ensaio-' || i, 'screening', 'ensaio', 'ensaio', 'ensaio', 'timeout' FROM generate_series(1, 80) i`,
      [t],
    );
    const agora = await valor(SQL_GASTO_DO_SCREENING);
    assert.equal(Math.round((agora - antes) * 100), 176, "as sem custo contam pela estimativa");
    await loja(["a", "Camisola"]);
    assert.equal((await volta(modelo(), { gastoUsd: agora })).parou, "gasto");
    assert.equal((await volta(modelo(), { gastoUsd: agora + 0.01 })).parou, null);
  });

  it("o tecto de chamadas e de todas as lojas juntas, e as voltas seguintes acabam", async () => {
    await loja(["a", "Camisola"], ["b", "Saia"], ["c", "Vestido"]);
    await loja(["a", "Camisola"], ["b", "Saia"]);
    const voltas = [];
    for (let i = 0; i < 3; i += 1) voltas.push(await volta(modelo(), { chamadas: 2 }));
    assert.deepEqual(voltas.map((v) => [v.chamadas, v.parou]), [[2, "chamadas"], [2, "chamadas"], [1, null]]);
  });

  it("o tempo acaba: para, e nao grava uma leitura que nao fez", async () => {
    const t = await loja(["a", "Camisola"], ["b", "Saia"]);
    const agora = Date.now;
    let avanco = 0;
    Date.now = () => agora() + avanco;
    try {
      const r = await volta(modelo({ antes: () => void (avanco = 700_000) }));
      assert.deepEqual([r.chamadas, r.parou], [1, "tempo"]);
    } finally {
      Date.now = agora;
    }
    assert.deepEqual([(await produto(t, "a")).decisoes.length, (await produto(t, "b")).decisoes.length], [1, 0]);
  });

  it("um texto que o classificador nunca le: cinco tentativas, a ficha cala-se, e nao se repete", async () => {
    const t = await loja(["a", "Camisola", "Texto mudo."], ["b", "Nome mudo"], ["c", "Saia"]);
    const antes = await valor(SQL_ILEGIVEIS);
    // Cinco vezes cada um, e a seguir a cada uma o texto de prova; mais o nome da «a» e o da «c».
    assert.deepEqual(await volta(modelo({ mudo: "mudo" })), { chamadas: 22, violacoes: 0, ilegiveis: 2, parou: null });
    const a = await produto(t, "a");
    assert.deepEqual([a.estado, a.calada, a.decisoes.length, a.decisoes[1]], ["publicado", true, 2, "condicional:classificador_desistiu"]);
    assert.deepEqual(await produto(t, "b"), { estado: "publicado", calada: false, decisoes: ["condicional:classificador_desistiu"] });
    assert.equal((await produto(t, "c")).decisoes.length, 1);
    assert.equal(await valor(SQL_ILEGIVEIS), antes + 2);
    assert.equal((await volta(modelo({ mudo: "mudo" }))).chamadas, 0);
  });

  it("o tecto de chamadas a meio das tentativas nao conta como desistir", async () => {
    const t = await loja(["a", "Nome mudo"]);
    assert.deepEqual(await volta(modelo({ mudo: "mudo" }), { chamadas: 9 }), { chamadas: 9, violacoes: 0, ilegiveis: 0, parou: "chamadas" });
    assert.deepEqual((await produto(t)).decisoes, []);
  });

  it("uma loja sem classificador: nada se decide nela, e as outras leem-se", async () => {
    const caida = await loja(["a", "Camisola", "De malha."], ["b", "Saia"]);
    const boa = await loja(["a", "Vestido"]);
    const m = modelo({ emBaixo: [caida] });
    assert.deepEqual(await volta(m), { chamadas: 3, violacoes: 0, ilegiveis: 0, parou: "classificador_em_baixo" });
    assert.deepEqual(await produto(caida), { estado: "publicado", calada: false, decisoes: [] });
    assert.equal((await produto(boa)).decisoes.length, 1);
    assert.equal((await volta()).parou, null);
  });

  it("uma avaria que so apanha alguns textos: desiste de poucos, e nao decide os outros", async () => {
    const t = await loja(...["a", "b", "c", "d", "e"].map((s) => [s, `Nome mudo ${s}`] as const));
    const jaDesistiu = await valor(SQL_ILEGIVEIS);
    const m = () => modelo({ mudo: "mudo" });
    // Duas desistencias a dez chamadas, e tres textos a duas: uma vez e a prova.
    assert.deepEqual(await volta(m(), { desistencias: jaDesistiu + 2 }), { chamadas: 26, violacoes: 0, ilegiveis: 2, parou: "com_textos_por_ler" });
    assert.equal((await volta(m(), { desistencias: jaDesistiu + 2 })).ilegiveis, 0);
    assert.equal((await produto(t, "e")).decisoes.length, 0);
    assert.equal((await volta()).parou, null);
  });

  it("uma avaria so dos textos longos e do classificador, e nao do texto", async () => {
    const t = await loja(["a", "Camisola", "De malha azul, com gola alta e mangas compridas."]);
    const m = modelo();
    const classificar: typeof m.classificar = async (pedido, contexto) => {
      if (pedido.textos.join("").length > 30) throw new Error("grande de mais");
      return m.classificar(pedido, contexto);
    };
    assert.deepEqual(await volta({ ...m, classificar }), { chamadas: 3, violacoes: 0, ilegiveis: 0, parou: "classificador_em_baixo" });
    assert.equal((await produto(t)).calada, false);
  });

  it("uma loja sem destino autorizado nao conta como o classificador em baixo", async () => {
    const negadas: string[] = [];
    for (let i = 0; i < 4; i += 1) negadas.push(await loja(["a", "Camisola"], ["b", "Saia"]));
    const boa = await loja(["a", "Vestido"]);
    const m = modelo();
    const classificar: typeof m.classificar = async (pedido, contexto) => {
      if (negadas.includes(contexto.tenantId)) throw new DestinoNegadoError();
      return m.classificar(pedido, contexto);
    };
    assert.deepEqual(await volta({ ...m, classificar }), { chamadas: 5, violacoes: 0, ilegiveis: 0, parou: "com_textos_por_ler" });
    assert.equal((await produto(boa)).decisoes.length, 1);
  });

  it("um produto que falha na base nao deixa os outros por ler, e a volta diz o erro", async () => {
    const t = await loja(["a", "Vinho tinto"], ["b", "Vinho branco"]);
    const query = app.query.bind(app) as (texto: string, valores?: unknown[]) => Promise<pg.QueryResult>;
    let falhar = true;
    const ligacao = {
      query: async (texto: string, valores?: unknown[]) => {
        if (falhar && valores?.includes("a")) {
          falhar = false;
          throw new Error("impasse");
        }
        return query(texto, valores);
      },
    } as unknown as ClienteSql;
    await assert.rejects(
      darVoltaDaReleitura({ app: ligacao, batch: batch as unknown as ClienteSql, politica: NOVA, classificador: modelo() }),
      /impasse/,
    );
    assert.deepEqual([(await produto(t, "a")).estado, (await produto(t, "b")).estado], ["publicado", "rascunho"]);
    assert.equal((await volta()).violacoes, 1);
  });

  it("a tarefa inteira, como o CronJob a corre: le, decide e sai com 0; sem o AGR, sai com 1", async () => {
    const url = (papel: string, senha: string) =>
      `postgresql://${papel}:${encodeURIComponent(process.env[senha] ?? "")}@${process.env.KAMBA_DB_HOST ?? "127.0.0.1"}:${process.env.KAMBA_DB_PORT ?? "5432"}/${process.env.KAMBA_DB_NAME}`;
    const credencial = randomBytes(8).toString("hex");
    const correr = async (agr: string) => {
      const opcoes = {
        cwd: new URL("../../../services/com/", import.meta.url),
        env: {
          PATH: process.env.PATH,
          KAMBA_ENV: "dev",
          KAMBA_COM_DB_URL: url("kamba_app", "KAMBA_SECRET_DB_APP_PASSWORD"),
          KAMBA_COM_OPS_DB_URL: url("kamba_batch", "KAMBA_SECRET_DB_BATCH_PASSWORD"),
          KAMBA_AGR_URL: agr,
          KAMBA_SECRET_AGR_SCREENING_TOKEN: credencial,
        },
      };
      return new Promise<{ codigo: number | string | null | undefined; escrito: string }>((ok) => {
        execFile(process.execPath, ["src/releitura/varrer.ts"], opcoes, (erro, saida, erros) =>
          ok({ codigo: erro === null ? 0 : erro.code, escrito: saida + erros }));
      });
    };
    const decididas = async (tenant: string) =>
      (await admin.query(
        "SELECT decisao FROM platform.screening_decision WHERE tenant_id = $1 AND versao_politica = $2 ORDER BY sujeito_ref",
        [tenant, politicaCorrente().versao],
      )).rows.map((l) => l.decisao as string);

    const credenciais = new Set<unknown>();
    const agr = createServer((pedido, resposta) => {
      credenciais.add(pedido.headers["x-kamba-interno"]);
      pedido.resume().once("end", () => {
        resposta.setHeader("content-type", "application/json");
        resposta.end(JSON.stringify({ outcome: "classificado", conteudo: '{"decisao":"permitida","confianca":0.9}' }));
      });
    });
    await new Promise<void>((ok) => agr.listen(0, "127.0.0.1", ok));
    const aqui = `http://127.0.0.1:${(agr.address() as AddressInfo).port}`;
    try {
      const t = await loja(["a", "Camisola"], ["b", "Vinho tinto"]);
      const boa = await correr(aqui);
      assert.equal(boa.codigo, 0, boa.escrito);
      assert.match(boa.escrito, /releitura_em_dia/);
      assert.deepEqual(await decididas(t), ["permitida", "bloqueada"]);
      assert.deepEqual([...credenciais], [credencial]);
    } finally {
      await new Promise((ok) => agr.close(ok));
    }
    const outra = await loja(["a", "Camisola"], ["b", "Vinho tinto"]);
    const ma = await correr(aqui);
    assert.equal(ma.codigo, 1, ma.escrito);
    assert.match(ma.escrito, /releitura_classificador_em_baixo/);
    assert.deepEqual(await decididas(outra), ["bloqueada"], "as regras correm sem o AGR");
  });

  it("em baixo para todos: tres lojas bastam para acabar a volta", async () => {
    for (let i = 0; i < 5; i += 1) await loja(["a", "Camisola"]);
    assert.deepEqual(await volta(modelo({ emBaixo: lojas })), { chamadas: 6, violacoes: 0, ilegiveis: 0, parou: "classificador_em_baixo" });
  });

  it("a idade conta da politica ou da categoria, e uma venda nao a recomeca", async () => {
    const idade = (versao = NOVA.versao) => valor(SQL_IDADE_POR_LER, [versao]);
    assert.equal(await idade(), 0);
    const t = await loja(["a", "Camisola"]);
    assert.ok((await idade()) < 60, "a categoria e de agora");
    await loja(["a", "Saia"]);
    await volta(modelo({ emBaixo: [t] }));
    // Vender um produto escreve o `atualizado_at`, e nao pode recomecar a conta.
    await admin.query("UPDATE platform.offer_terms SET atualizado_at = now() + interval '1 hour' WHERE tenant_id = $1", [t]);
    assert.ok((await idade()) > 0);
    // Ninguem decidiu nada com esta versao: conta da ultima decisao de outra, e nao da zero.
    assert.ok((await idade("9.9.9+nunca")) > 0);
    await volta();
    assert.equal(await idade(), 0);
  });
});
