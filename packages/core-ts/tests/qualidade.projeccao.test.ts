/**
 * A projecção do `restrito` no tenant, sobre uma base falsa (KAM-325).
 *
 * Prova a **ordem** — o contexto, a tranca do caso antes do tenant, a decisão e
 * só então a porta — e que a falha de um tenant não pára os outros. A aresta, a
 * tranca e o registo provam-se contra a base, em `tests_bd/restricao.bd.test.ts`.
 * O despacho é por identidade da constante, como no `qualidade.test.ts`.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  ACTOR_DA_PROJECCAO,
  MOTIVO_CANAIS_RESTRITOS,
  MOTIVO_CANAIS_SEM_RESTRICAO,
  SQL_PROJECCAO_DO_TENANT,
  SQL_PROJECCAO_POR_FAZER,
  SQL_PROJECCAO_TRANCAR_CASO,
  SQL_PROJECCAO_TRANSITAR,
  projectarRestricao,
  type ConjuntoDoLote,
} from "../src/qualidade/index.ts";
import { SQL_DEFINIR_CONTEXTO } from "../src/tenant_guard/index.ts";

const A = "00000000-0000-4000-8000-00000000000a";
const B = "00000000-0000-4000-8000-00000000000b";

type Chamada = { sql: string; params: readonly unknown[] };

/** `destinos[tenant]`: o que a consulta trancada devolve; `"falha"` levanta na porta. */
function base(destinos: Record<string, string | null | "falha">, mudou = true) {
  const chamadas: Chamada[] = [];
  const libertadas: unknown[] = [];
  const query = async (sql: string, params: readonly unknown[] = []) => {
    chamadas.push({ sql, params });
    if (sql === SQL_PROJECCAO_POR_FAZER) return { rows: Object.keys(destinos).map((t) => ({ tenant_id: t })) };
    if (sql === SQL_PROJECCAO_DO_TENANT) {
      const d = destinos[String(params[0])];
      return { rows: d === null ? [] : [{ para: d === "falha" ? "restrito" : d }] };
    }
    if (sql === SQL_PROJECCAO_TRANSITAR) {
      if (destinos[String(params[0])] === "falha") throw new Error("23514");
      return { rows: [{ mudou }] };
    }
    return { rows: [] };
  };
  const lote: ConjuntoDoLote = {
    query,
    connect: async () => ({ query, release: (e?: Error | boolean) => void libertadas.push(e) }),
  };
  return { lote, chamadas, libertadas };
}

describe("projectarRestricao (KAM-325)", () => {
  it("restringe e repõe pela porta, com o motivo e o actor, depois do contexto e da tranca do caso", async () => {
    const { lote, chamadas } = base({ [A]: "restrito", [B]: "ativo" });
    const r = await projectarRestricao(lote);
    assert.deepEqual(r, { restritos: [A], repostos: [B], falhas: [] });
    const deA = chamadas.filter((c) => c.params[0] === A).map((c) => c.sql);
    assert.deepEqual(deA, [SQL_DEFINIR_CONTEXTO, SQL_PROJECCAO_TRANCAR_CASO, SQL_PROJECCAO_DO_TENANT, SQL_PROJECCAO_TRANSITAR]);
    const portas = chamadas.filter((c) => c.sql === SQL_PROJECCAO_TRANSITAR).map((c) => c.params);
    assert.deepEqual(portas, [
      [A, "restrito", MOTIVO_CANAIS_RESTRITOS, ACTOR_DA_PROJECCAO],
      [B, "ativo", MOTIVO_CANAIS_SEM_RESTRICAO, ACTOR_DA_PROJECCAO],
    ]);
  });

  it("sem linha na consulta trancada não chama a porta, e uma porta que devolve false não conta", async () => {
    const { lote, chamadas } = base({ [A]: null, [B]: "restrito" }, false);
    assert.deepEqual(await projectarRestricao(lote), { restritos: [], repostos: [], falhas: [] });
    assert.deepEqual(
      chamadas.filter((c) => c.sql === SQL_PROJECCAO_TRANSITAR).map((c) => c.params[0]),
      [B],
    );
  });

  it("a falha de um tenant fica no relatório, devolve a ligação estragada e não pára o seguinte", async () => {
    const { lote, chamadas, libertadas } = base({ [A]: "falha", [B]: "restrito" });
    const r = await projectarRestricao(lote);
    assert.deepEqual(r.restritos, [B]);
    assert.deepEqual(r.falhas, [{ tenantId: A, erro: "23514" }]);
    assert.ok(libertadas[0] instanceof Error);
    assert.equal(libertadas[1], undefined);
    assert.ok(chamadas.some((c) => c.sql === "ROLLBACK"));
  });

  it("uma ligação que não se obtém é a falha desse tenant, e o seguinte corre", async () => {
    const { lote } = base({ [A]: "restrito", [B]: "restrito" });
    const connect = lote.connect.bind(lote);
    let primeira = true;
    const r = await projectarRestricao({
      ...lote,
      connect: async () => {
        if (primeira) {
          primeira = false;
          throw new Error("sem ligacao");
        }
        return connect();
      },
    });
    assert.deepEqual(r, { restritos: [B], repostos: [], falhas: [{ tenantId: A, erro: "sem ligacao" }] });
  });
});
