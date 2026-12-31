/** A mensalidade no `pay` (KAM-534): só se liga com a flag e a ligação dela, e o registo diz números e nunca lojas. */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import type { RelatorioDaCobranca } from "@kamba/core-ts/pagamentos";

import { ConfiguracaoRecusada, VARIAVEIS, lerConfiguracao } from "../src/config.ts";
import { registarVolta } from "../src/mensalidade.ts";

const LIGACAO = "postgresql://ensaio.invalid/kamba";

describe("a mensalidade no pay", () => {
  it("desligada em qualquer ambiente, mesmo com a ligação posta", () => {
    for (const KAMBA_ENV of ["dev", "staging", "prod"]) {
      for (const KAMBA_MENSALIDADE of [undefined, "", "1", "true", "desligada"]) {
        const lida = lerConfiguracao({ KAMBA_ENV, KAMBA_MENSALIDADE, [VARIAVEIS.baseDaMensalidade]: LIGACAO });
        assert.equal(lida.baseDaMensalidade, null, `${KAMBA_ENV} ${String(KAMBA_MENSALIDADE)}`);
      }
    }
  });

  it("ligada sem a ligação do kamba_pay, recusa o arranque em vez de não cobrar em silêncio", () => {
    assert.equal(lerConfiguracao({ KAMBA_MENSALIDADE: "ligada", [VARIAVEIS.baseDaMensalidade]: LIGACAO }).baseDaMensalidade, LIGACAO);
    assert.throws(() => lerConfiguracao({ KAMBA_MENSALIDADE: "ligada" }), ConfiguracaoRecusada);
  });

  it("uma volta sem nada não escreve; cada falha tem a sua linha, e nenhuma leva o id de uma loja", () => {
    const loja = "3f2504e0-4f89-41d3-9a0c-0305e82c3301";
    const escrito: string[] = [];
    const linha = (nivel: string) => (campos: object) => void escrito.push(`${nivel} ${JSON.stringify(campos)}`);
    const log = { info: linha("info"), warn: linha("warn"), error: linha("error") } as never;
    const nada = { aprovacoes: { pagas: [], falhas: [] }, abertura: null };
    registarVolta(log, nada as unknown as RelatorioDaCobranca);
    assert.equal(escrito.length, 0);
    registarVolta(log, {
      aprovacoes: { pagas: [loja], falhas: [loja] },
      abertura: { semConta: true, abertos: [loja], semPreco: [loja], falhas: [loja] },
    } as unknown as RelatorioDaCobranca);
    assert.deepEqual(
      escrito.map((l) => `${l.split(" ")[0]} ${/"outcome":"([a-z_]+)"/.exec(l)?.[1]}`),
      [
        "info mensalidade_paga", "error mensalidade_por_dar_por_paga", "error mensalidade_sem_conta",
        "info mensalidade_meses_abertos", "error mensalidade_sem_preco", "error mensalidade_mes_por_abrir",
      ],
    );
    assert.ok(!escrito.join().includes(loja));
  });
});
