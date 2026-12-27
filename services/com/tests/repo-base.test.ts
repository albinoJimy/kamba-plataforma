/**
 * O repo-base: a injecção de `tenant_id` (KAM-042, critério 4).
 *
 * **Esta é a primeira barreira**, e a RLS é a segunda: a RLS protege de um
 * `WHERE` esquecido, e não de código que escolha o tenant errado.
 *
 * **Quatro destes testes são canários de uma revisão adversarial**, e nenhum
 * deles existiria sem ela: a primeira versão da barreira tinha uma regra só —
 * «o SQL contém o predicado» — e ela partiu-a por execução em quatro sítios. Os
 * quatro estão marcados, e cada um cobre um defeito **medido**, não imaginado: o
 * predicado no `SET`, o `INSERT` legítimo recusado (e o contorno por comentário),
 * a perna de fora de um `UNION`, e o predicado dentro de um literal. Foram medidos
 * com a coluna `merchant_id`, do Medusa, que saiu no KAM-417.
 *
 * O cliente de ensaio regista as consultas por ordem e os parâmetros que lhe
 * chegaram, o que torna «o valor injectado é o `$1`» uma asserção e não uma
 * leitura do código — e torna «a consulta recusada não foi executada» uma
 * asserção também, que é a propriedade que faz disto uma barreira.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import type { ClienteSql } from "../src/port/index.ts";
import {
  CONTADORES,
  COLUNA_DO_FILTRO,
  FiltroEmFaltaError,
  IdentificadorInvalidoError,
  SQL_TENANT_EXISTE,
  TenantDesconhecidoError,
  TenantInvalidoError,
  exigirTenant,
  repoBase,
} from "../src/repo-base/index.ts";

const TENANT_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
const TENANT_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

interface Registada {
  readonly sql: string;
  readonly parametros: readonly unknown[];
}

function clienteDeEnsaio(
  respostas: readonly Readonly<Record<string, unknown>>[][] = [],
): { cliente: ClienteSql; vistas: Registada[] } {
  const vistas: Registada[] = [];
  let i = 0;
  return {
    vistas,
    cliente: {
      async query(sql, parametros = []) {
        vistas.push({ sql, parametros });
        return { rows: respostas[i++] ?? [] };
      },
    },
  };
}

function repo(respostas?: readonly Readonly<Record<string, unknown>>[][]) {
  const { cliente, vistas } = clienteDeEnsaio(respostas);
  return { repo: repoBase(cliente, TENANT_A), vistas };
}

// ------------------------------------------------------- o caminho legítimo

test("uma consulta com o predicado no WHERE passa, com alias e aspas", async () => {
  const aceitos = [
    "SELECT 1 FROM product WHERE tenant_id = $1",
    "SELECT 1 FROM product p WHERE p.tenant_id=$1",
    'SELECT 1 FROM product WHERE "tenant_id"   =    $1',
    "SELECT 1 FROM product WHERE deleted_at IS NULL AND tenant_id = $1",
    "UPDATE product SET nome = $2 WHERE tenant_id = $1 RETURNING id",
    "DELETE FROM product WHERE tenant_id = $1 AND sku = $2",
  ];
  for (const sql of aceitos) {
    const { repo: r, vistas } = repo();
    await r.noTenant(sql, ["x"]);
    assert.equal(vistas.length, 1, sql);
    assert.equal(vistas[0]?.parametros[0], TENANT_A, sql);
  }
});

test("o valor injectado e o $1 e os parametros de quem chama comecam no $2", async () => {
  const { repo: r, vistas } = repo();
  await r.noTenant(
    "SELECT 1 FROM product WHERE tenant_id = $1 AND sku = $2",
    ["sku-1"],
  );
  assert.deepEqual(vistas[0]?.parametros, [TENANT_A, "sku-1"]);
});

// ---------------------------------------------------------- as recusas base

test("uma consulta sem o predicado nao chega a base", async () => {
  const { repo: r, vistas } = repo();
  await assert.rejects(
    () => r.noTenant("SELECT id, sku FROM product"),
    FiltroEmFaltaError,
  );
  // **A asserção que importa**: a consulta recusada não foi executada. Uma
  // barreira que recusa *depois* de a base responder não é uma barreira.
  assert.equal(vistas.length, 0);
});

test("sem WHERE nenhum, recusa — e di-lo", async () => {
  const { repo: r } = repo();
  await assert.rejects(
    () => r.noTenant("SELECT * FROM product"),
    (e: unknown) => e instanceof FiltroEmFaltaError && /WHERE nenhum/.test(String(e)),
  );
});

test("o predicado com outro placeholder nao conta como filtro", async () => {
  // `$11` começa por `$1` e **não** é o `$1`. Sem a guarda de dígito, este
  // caso passava e a consulta corria com o `tenant_id` no lugar errado.
  const { repo: r } = repo();
  await assert.rejects(
    () => r.noTenant("SELECT 1 FROM product WHERE tenant_id = $11"),
    FiltroEmFaltaError,
  );
  await assert.rejects(
    () => r.noTenant("SELECT 1 FROM product WHERE tenant_id = $2", ["x"]),
    FiltroEmFaltaError,
  );
});

test("uma coluna que acaba em tenant_id nao satisfaz o filtro", async () => {
  // `outro_tenant_id` contém `tenant_id`. Sem a fronteira de palavra, uma
  // consulta filtrada pela coluna errada passava por filtrada.
  const { repo: r } = repo();
  await assert.rejects(
    () => r.noTenant("SELECT 1 FROM product WHERE outro_tenant_id = $1"),
    FiltroEmFaltaError,
  );
});

test("a coluna do filtro e o tenant_id", () => {
  assert.equal(COLUNA_DO_FILTRO.tenant, "tenant_id");
});

// --------------------------------- canários da revisão adversarial (medidos)

test("CANARIO: o predicado num SET nao e um filtro, e o UPDATE nao corre", async () => {
  // **Medido na primeira versão:** `UPDATE product SET tenant_id = $1 WHERE
  // sku = $2` executou. A regex encontrava o predicado — na cláusula `SET` — e
  // dava a consulta por filtrada: todas as linhas com aquele SKU, de qualquer
  // loja, passavam a ser do tenant que chamou. **Escrita cruzada**.
  const { repo: r, vistas } = repo();
  for (const sql of [
    "UPDATE product SET tenant_id = $1 WHERE sku = $2",
    "UPDATE product SET tenant_id = $1",
    "UPDATE product SET nome = $2, tenant_id = $1 WHERE tenant_id = $1",
  ]) {
    await assert.rejects(
      () => r.noTenant(sql, ["x"]),
      (e: unknown) => e instanceof FiltroEmFaltaError && /SET/.test(String(e)),
      sql,
    );
  }
  assert.equal(vistas.length, 0);
});

test("CANARIO: um INSERT nao se verifica, constroi-se", async () => {
  // **Medido:** o `INSERT` legítimo era recusado **e** a saída de menor
  // resistência era acrescentar `-- tenant_id = $1` ao fim, o que esvaziava a
  // barreira e ensinava o contorno. Agora um `INSERT` é recusado com a
  // instrução de usar o construtor — e o comentário já não o salva.
  const { repo: r, vistas } = repo();
  await assert.rejects(
    () =>
      r.noTenant(
        "INSERT INTO platform.offer_terms (tenant_id, sku) VALUES ($1, $2)",
        ["sku"],
      ),
    (e: unknown) =>
      e instanceof FiltroEmFaltaError && /inserirNoTenant/.test(String(e)),
  );
  await assert.rejects(
    () =>
      r.noTenant(
        "INSERT INTO platform.offer_terms (tenant_id, sku) VALUES ($1, $2) " +
          "-- tenant_id = $1",
        ["sku"],
      ),
    FiltroEmFaltaError,
  );
  assert.equal(vistas.length, 0);
});

test("CANARIO: a perna de fora de um UNION levava o catalogo inteiro", async () => {
  // **Medido:** `SELECT * FROM product WHERE tenant_id = $1 UNION ALL SELECT
  // * FROM product` executou — a segunda perna sem filtro, com a primeira
  // certa, que é o pior caso porque o resultado parece plausível. Recusam-se as
  // três operações de conjunto: o filtro tem de estar em cada perna e nenhuma
  // verificação por texto o consegue afirmar.
  const { repo: r, vistas } = repo();
  for (const sql of [
    "SELECT * FROM product WHERE tenant_id = $1 UNION ALL SELECT * FROM product",
    "SELECT a FROM product WHERE tenant_id = $1 INTERSECT SELECT a FROM product",
    "SELECT a FROM product WHERE tenant_id = $1 EXCEPT SELECT a FROM product",
  ]) {
    await assert.rejects(
      () => r.noTenant(sql),
      (e: unknown) => e instanceof FiltroEmFaltaError && /conjunto/.test(String(e)),
      sql,
    );
  }
  assert.equal(vistas.length, 0);
});

test("CANARIO: o predicado dentro de um literal ou comentario nao conta", async () => {
  // **Medido:** `SELECT * FROM product WHERE nome = 'tenant_id = $1'`
  // passava. Era caso construído e não de esquecimento, mas uma barreira que
  // conta texto dentro de literais conta a coisa errada.
  const { repo: r, vistas } = repo();
  for (const sql of [
    "SELECT * FROM product WHERE nome = 'tenant_id = $1'",
    "SELECT * FROM product WHERE nome = $2 /* tenant_id = $1 */",
    "SELECT * FROM product WHERE nome = $2 -- tenant_id = $1",
  ]) {
    await assert.rejects(() => r.noTenant(sql, ["x"]), FiltroEmFaltaError, sql);
  }
  assert.equal(vistas.length, 0);
});

test("CANARIO: o predicado antes do WHERE nao e um filtro", async () => {
  // O ramo que a cobertura mostrou a descoberto, e é alcançável por duas vias
  // que nada têm de artificial:
  //
  //   * na lista do `SELECT`, onde `tenant_id = $1` é uma **coluna booleana**
  //     e não um filtro: a consulta devolve as linhas de todas as lojas com
  //     uma coluna a dizer quais são deste;
  //   * num `JOIN … ON`, que filtra o lado juntado e não o de fora.
  //
  // O `ON` **filtra alguma coisa**, e recusá-lo é a escolha fechada: quem o
  // precisa move o predicado para o `WHERE`, que custa nada e fica legível em
  // revisão.
  const { repo: r, vistas } = repo();
  for (const sql of [
    "SELECT (tenant_id = $1) AS meu FROM product WHERE sku = $2",
    "SELECT * FROM product p JOIN linha l ON l.tenant_id = $1 WHERE p.sku = $2",
  ]) {
    await assert.rejects(
      () => r.noTenant(sql, ["x"]),
      (e: unknown) =>
        e instanceof FiltroEmFaltaError && /antes do WHERE/.test(String(e)),
      sql,
    );
  }
  assert.equal(vistas.length, 0);
});

// ---------------------------------------------------------------- o inserir

test("o inserir escreve a coluna do filtro, e e o $1", async () => {
  const { repo: r, vistas } = repo();
  await r.inserirNoTenant({
    tabela: "platform.offer_terms",
    valores: { sku: "sku-1", preco_minor: 5000 },
  });
  assert.equal(
    vistas[0]?.sql,
    "INSERT INTO platform.offer_terms (tenant_id, sku, preco_minor) " +
      "VALUES ($1, $2, $3)",
  );
  assert.deepEqual(vistas[0]?.parametros, [TENANT_A, "sku-1", 5000]);
});

test("o inserir aceita o sufixo do ON CONFLICT do §6.3", async () => {
  const { repo: r, vistas } = repo();
  await r.inserirNoTenant({
    tabela: "platform.order_intents",
    valores: { intent_key: "k", draft_hash: "h" },
    sufixo: "ON CONFLICT (tenant_id, intent_key) DO NOTHING RETURNING *",
  });
  assert.match(String(vistas[0]?.sql), /ON CONFLICT \(tenant_id, intent_key\)/);
});

test("o inserir recusa dar o filtro nos valores", async () => {
  // Dar o `tenant_id` nos valores era aceitar o do chamador: a coluna continua a ser escrita por esta casa.
  const { repo: r } = repo();
  await assert.rejects(
    () =>
      r.inserirNoTenant({
        tabela: "product",
        valores: { tenant_id: TENANT_B, sku: "x" },
      }),
    IdentificadorInvalidoError,
  );
});

test("o inserir recusa um identificador que nao e um identificador", async () => {
  const { repo: r } = repo();
  for (const tabela of ["product; DROP TABLE x", 'pro"duct', "product WHERE 1=1"]) {
    await assert.rejects(
      () => r.inserirNoTenant({ tabela, valores: { sku: "x" } }),
      IdentificadorInvalidoError,
      tabela,
    );
  }
  await assert.rejects(
    () =>
      r.inserirNoTenant({ tabela: "product", valores: { "sku; x": "y" } }),
    IdentificadorInvalidoError,
  );
});

// -------------------------------------------------- contador e construção

test("uma recusa conta no contador: a barreira e observavel", async () => {
  const antes = CONTADORES.filtroEmFalta.get("tenant") ?? 0;
  const { repo: r } = repo();
  await assert.rejects(() => r.noTenant("SELECT 1"), FiltroEmFaltaError);
  assert.equal(CONTADORES.filtroEmFalta.get("tenant"), antes + 1);
});

test("o repo-base recusa nascer sem tenant canonico", () => {
  const { cliente } = clienteDeEnsaio();
  assert.throws(() => repoBase(cliente, "nao-e-uuid"), TenantInvalidoError);
});

// ----------------------------------------------------- o tenant existe

test("um tenant que existe passa, e a consulta e so essa", async () => {
  // Uma loja verdadeira nunca teve `medusa_merchant_id`, e era recusada em todas
  // as operacoes (KAM-417). A consulta pergunta se o tenant existe, e mais nada.
  const { cliente, vistas } = clienteDeEnsaio([[{ "?column?": 1 }]]);
  await exigirTenant(cliente, TENANT_A);
  assert.deepEqual(vistas, [{ sql: SQL_TENANT_EXISTE, parametros: [TENANT_A] }]);
  assert.doesNotMatch(SQL_TENANT_EXISTE, /medusa/);
});

test("um tenant inexistente ou apagado falha fechado", async () => {
  const { cliente } = clienteDeEnsaio([[]]);
  await assert.rejects(() => exigirTenant(cliente, TENANT_B), TenantDesconhecidoError);
  assert.match(SQL_TENANT_EXISTE, /deleted_at IS NULL/);
});

test("um tenant que nao e UUID nao chega a base", async () => {
  const { cliente, vistas } = clienteDeEnsaio();
  await assert.rejects(() => exigirTenant(cliente, "nao-e-uuid"), TenantInvalidoError);
  assert.equal(vistas.length, 0);
});
