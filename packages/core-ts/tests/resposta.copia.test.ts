/** O endereço da cópia dos dados que um cliente pediu (KAM-576). Com a base e a página: `db/tests_lote/test_copia_dos_dados.py`. */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { SQL_POR_CHAVE } from "../src/outbound/index.ts";
import { CAMINHO_DA_COPIA, comACopia, FORMA_DA_CHAVE, MARCA_DA_COPIA, origemDasPaginas, resumoDaChave, SQL_DAR_ENDERECO, TEXTO_SEM_COPIA } from "../src/resposta/index.ts";

const QUEM = { tenantId: "t1", contactId: "c1", idempotencyKey: "k1" };
const ORIGEM = "https://loja.invalid";
const TEXTO = { tipo: "texto", texto: `Aqui está: ${MARCA_DA_COPIA}\nDura cinco minutos.` } as const;

function base(dsarId: string | null = "d1", jaTemLinha = false) {
  const pedidos: (readonly unknown[])[] = [];
  return {
    pedidos,
    query: async (sql: string, valores: readonly unknown[] = []) => {
      if (sql === SQL_POR_CHAVE) {
        assert.deepEqual(valores, ["t1", "k1"]);
        return { rows: (jaTemLinha ? [{ id: "o1" }] : []) as never[] };
      }
      assert.equal(sql, SQL_DAR_ENDERECO);
      pedidos.push(valores);
      return { rows: (dsarId === null ? [] : [{ dsar_id: dsarId }]) as never[] };
    },
  };
}

describe("comACopia", () => {
  it("cunha uma chave por envio, só o resumo vai à base, e vai depois do #", async () => {
    const bd = base();
    const chaves = [];
    for (let i = 0; i < 2; i += 1) {
      const { corpo, dsarId } = await comACopia(TEXTO, bd, QUEM, ORIGEM);
      assert.equal(dsarId, "d1");
      assert.ok(corpo.tipo === "texto");
      const chave = /^Aqui está: https:\/\/loja\.invalid\/os-meus-dados#(\S+)\nDura cinco minutos\.$/u.exec(corpo.texto)?.[1] ?? "";
      assert.match(chave, FORMA_DA_CHAVE);
      assert.deepEqual(bd.pedidos[i], ["t1", "c1", resumoDaChave(chave)]);
      chaves.push(chave);
    }
    assert.notEqual(chaves[0], chaves[1]);
  });

  it("sem origem ou sem pedido, diz que não deu, e nunca deixa a marca", async () => {
    const semOrigem = base();
    for (const [bd, origem] of [[semOrigem, null], [base(null), ORIGEM]] as const) {
      const { corpo, dsarId } = await comACopia(TEXTO, bd, QUEM, origem);
      assert.deepEqual([corpo, dsarId], [{ tipo: "texto", texto: TEXTO_SEM_COPIA }, null]);
    }
    assert.deepEqual(semOrigem.pedidos, []);
  });

  it("uma repetição do mesmo envio não cunha outra chave: a de antes já está no telefone do cliente", async () => {
    const bd = base("d1", true);
    assert.equal((await comACopia(TEXTO, bd, QUEM, ORIGEM)).dsarId, null);
    assert.deepEqual(bd.pedidos, []);
  });

  it("sem a marca não toca na base, e o corpo sai como veio", async () => {
    const bd = base();
    for (const corpo of [{ tipo: "texto", texto: "Olá" }, { tipo: "template", nome: "a", idioma: "pt_PT", parametros: [MARCA_DA_COPIA] }] as const) {
      assert.deepEqual(await comACopia(corpo, bd, QUEM, ORIGEM), { corpo, dsarId: null });
    }
    assert.deepEqual(bd.pedidos, []);
  });
});

it("a origem só serve em https e sem caminho", () => {
  assert.equal(origemDasPaginas({ ONBOARDING_ORIGEM: ` ${ORIGEM} ` }), ORIGEM);
  for (const v of [undefined, "", "http://loja.invalid", `${ORIGEM}/`, `${ORIGEM}/x`, `${ORIGEM}#x`, "loja.invalid"]) {
    assert.equal(origemDasPaginas({ ONBOARDING_ORIGEM: v }), null, String(v));
  }
  assert.equal(CAMINHO_DA_COPIA, "/os-meus-dados");
});
