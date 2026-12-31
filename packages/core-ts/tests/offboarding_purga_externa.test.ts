/**
 * O resto da purga, sem base (KAM-332, critério 6): a conta do Chatwoot e os
 * trabalhos da fila, antes da purga do lado dos dados.
 *
 * O passo corre sobre uma ligação falsa que responde pelo **texto** de cada
 * instrução, e não pela constante (a lição do KAM-070); o adaptador do Chatwoot
 * sobre um `fetch` falso que lê o método, o caminho e o *token* do pedido. O que
 * só a base prova — a listagem, a RLS e o `purge_log` real — está em
 * `tests_bd/offboarding_purga.bd.test.ts`.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { ArquivoDoChatwoot } from "../src/hnd/chatwoot.ts";
import type { ConjuntoSql } from "../src/revisao/sql.ts";
import {
  CANAL_SEM_ADAPTADOR,
  CicloDoOffboarding,
  MetricasDoOffboarding,
  PURGA_SEM_ADAPTADOR,
  PurgaEmCursoError,
  REVOGACAO_SEM_ADAPTADOR,
  TELEFONES_SEM_ADAPTADOR,
  UNIDADE_DA_FILA,
  UNIDADE_DO_CHATWOOT,
  VERSAO_DA_POLITICA_DA_PURGA,
  eDoTenant,
  purgarExternas,
  type PortasDaPurgaExterna,
} from "../src/offboarding/index.ts";

const T = "11111111-1111-4111-8111-111111111111";
const B = "22222222-2222-4222-8222-222222222222";
const AGORA = new Date("2026-12-10T10:00:00Z");

// ------------------------------------------------------- o adaptador do Chatwoot

function chatwootFalso(respostas: Record<string, number>) {
  const pedidos: { metodo: string; caminho: string; token: string | null }[] = [];
  const buscar = (async (url: string, o: RequestInit) => {
    const caminho = new URL(url).pathname;
    const metodo = o.method ?? "GET";
    pedidos.push({ metodo, caminho, token: new Headers(o.headers).get("api_access_token") });
    const estado = respostas[`${metodo} ${caminho}`] ?? 599;
    return new Response(estado === 204 ? null : "{}", { status: estado });
  }) as unknown as typeof fetch;
  return {
    pedidos,
    arquivo: new ArquivoDoChatwoot({ base: "http://chatwoot.invalid", tokenDaPlataforma: "p-ensaio", buscar }),
  };
}

describe("o DELETE da conta no Chatwoot (a forma medida na v4.18.0)", () => {
  it("é um DELETE à conta pela Platform API, com o token da plataforma, e apaga", async () => {
    const f = chatwootFalso({ "DELETE /platform/api/v1/accounts/42": 204 });
    assert.equal(await f.arquivo.apagarConta(42), "apagada");
    assert.deepEqual(f.pedidos, [{ metodo: "DELETE", caminho: "/platform/api/v1/accounts/42", token: "p-ensaio" }]);
  });

  it("um 404 só conta como já ausente com a sonda e a leitura da conta a confirmar", async () => {
    // A rota do DELETE não encaminhada: 404 a ele e a conta ainda lá. Sobe.
    await assert.rejects(
      chatwootFalso({ "DELETE /platform/api/v1/accounts/42": 404, "GET /api": 200, "GET /platform/api/v1/accounts/42": 200 })
        .arquivo.apagarConta(42),
    );
    const f = chatwootFalso({ "DELETE /platform/api/v1/accounts/42": 404, "GET /api": 200, "GET /platform/api/v1/accounts/42": 404 });
    assert.equal(await f.arquivo.apagarConta(42), "inexistente");
    assert.deepEqual(f.pedidos.map((p) => `${p.metodo} ${p.caminho}`), [
      "DELETE /platform/api/v1/accounts/42",
      "GET /api",
      "GET /platform/api/v1/accounts/42",
    ]);
    // Um proxy mal encaminhado dá 404 em tudo: sobe, e a unidade falha.
    await assert.rejects(chatwootFalso({ "DELETE /platform/api/v1/accounts/42": 404, "GET /api": 404 }).arquivo.apagarConta(42));
  });

  it("outro erro sobe", async () => {
    await assert.rejects(chatwootFalso({ "DELETE /platform/api/v1/accounts/42": 500 }).arquivo.apagarConta(42));
    await assert.rejects(chatwootFalso({ "DELETE /platform/api/v1/accounts/42": 401 }).arquivo.apagarConta(42));
  });
});

// ------------------------------------------------------------ o predicado da fila

describe("de quem é um trabalho da fila", () => {
  it("pelo tenant_id dos dados, pelo do envelope e pelo tenantId do COM, e só por igualdade", () => {
    assert.equal(eDoTenant({ tenant_id: T }, T), true);
    assert.equal(eDoTenant({ envelope: { tenant_id: T } }, T), true);
    assert.equal(eDoTenant({ reservationId: "r", tenantId: T }, T), true);
    assert.equal(eDoTenant({ tenant_id: B, envelope: { tenant_id: B } }, T), false);
    assert.equal(eDoTenant({ texto: T }, T), false, "o tenant noutro campo não conta");
    assert.equal(eDoTenant(null, T), false);
    const minusculo = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
    assert.equal(eDoTenant({ tenant_id: minusculo.toUpperCase() }, minusculo), false);
  });
});

// ------------------------------------------------------------------- o passo

interface Estado {
  livre: boolean;
  disputa: boolean;
  conta: boolean;
  ultimas: Map<string, string>;
  escritas: unknown[][];
  instrucoes: string[];
}

/** A ligação do `kamba_batch`, falsa: responde pelo texto. Uma instrução que não conhece levanta. */
function ligacaoFalsa(o: Partial<Omit<Estado, "ultimas" | "escritas" | "instrucoes">> & { ultimas?: Record<string, string> } = {}) {
  const e: Estado = {
    livre: o.livre ?? true,
    disputa: o.disputa ?? false,
    conta: o.conta ?? true,
    ultimas: new Map(Object.entries(o.ultimas ?? {})),
    escritas: [],
    instrucoes: [],
  };
  const query = async (sql: string, p: readonly unknown[] = []) => {
    e.instrucoes.push(sql);
    if (/^\s*(BEGIN|COMMIT|ROLLBACK)/.test(sql)) return { rows: [] };
    if (/pg_try_advisory_lock\(hashtextextended\('offboarding_purga:' \|\| \$1/.test(sql)) {
      assert.deepEqual(p, [T]);
      return { rows: [{ tomado: e.livre }] };
    }
    if (/pg_advisory_unlock/.test(sql)) return { rows: [{}] };
    if (/retention\.hold_aplicado/.test(sql) && /estado = 'em_disputa'/.test(sql)) {
      assert.match(sql, /audit_log\s+WHERE tenant_id = \$1/);
      assert.match(sql, /orders_mirror WHERE tenant_id = \$1/);
      return { rows: [{ disputa: e.disputa }] };
    }
    if (/DISTINCT ON \(tabela\)/.test(sql) && /FROM platform\.purge_log/.test(sql)) {
      assert.match(sql, /WHERE tenant_id = \$1 AND tabela = ANY\(\$2::text\[\]\)/);
      assert.match(sql, /ORDER BY tabela, iniciado_at DESC/);
      const pedidas = p[1] as string[];
      return { rows: pedidas.filter((u) => e.ultimas.has(u)).map((u) => ({ tabela: u, resultado: e.ultimas.get(u) })) };
    }
    if (/FROM platform\.handoff_accounts/.test(sql)) {
      assert.match(sql, /tenant_id = \$1 AND provedor = 'chatwoot'/);
      return { rows: e.conta && p[0] === T ? [{ account_id: "42" }] : [] };
    }
    if (/INSERT INTO platform\.purge_log/.test(sql)) {
      e.escritas.push([...p]);
      e.ultimas.set(String(p[2]), String(p[4]));
      return { rows: [] };
    }
    throw new Error("instrucao nao esperada pelo ensaio");
  };
  return { e, bd: { query } };
}

function portasEspias(o: { chatwootFalha?: boolean; jaAusente?: boolean; contaFica?: () => boolean; filaFalha?: boolean } = {}) {
  const chamadas: string[] = [];
  const portas: PortasDaPurgaExterna = {
    chatwoot: {
      apagarConta: async (id) => {
        chamadas.push(`chatwoot:${id}`);
        if (o.chatwootFalha) throw new Error("chatwoot em baixo");
        return o.jaAusente ? "inexistente" : "apagada";
      },
      esperarQueDesapareca: async (id) => {
        chamadas.push(`desapareceu:${id}`);
        if (o.contaFica?.()) throw new Error("a conta ainda nao desapareceu");
      },
    },
    fila: {
      removerDoTenant: async (t) => {
        chamadas.push(`fila:${t}`);
        if (o.filaFalha) throw new Error("fila em baixo");
        return 3;
      },
    },
    segredos: { apagarDoTenant: async (t, temConta) => void chamadas.push(`segredos:${t}:${temConta}`) },
  };
  return { portas, chamadas };
}

describe("o resto da purga deste lado (purgarExternas)", () => {
  it("apaga a conta lida da handoff_accounts e os trabalhos do tenant, uma linha ok por unidade numa execução", async () => {
    const l = ligacaoFalsa();
    const p = portasEspias();
    assert.equal(await purgarExternas(l.bd, { tenantId: T, portas: p.portas, agora: AGORA }), "concluida");
    assert.deepEqual(p.chamadas, ["chatwoot:42", "desapareceu:42", `segredos:${T}:true`, `fila:${T}`]);
    assert.equal(l.e.escritas.length, 2);
    const [chatwoot, fila] = l.e.escritas as unknown[][];
    assert.equal(chatwoot?.[0], fila?.[0], "uma execução");
    assert.deepEqual(chatwoot?.slice(1), ["relacao", UNIDADE_DO_CHATWOOT, T, "ok", null, 1, VERSAO_DA_POLITICA_DA_PURGA, AGORA]);
    assert.deepEqual(fila?.slice(1), ["relacao", UNIDADE_DA_FILA, T, "ok", null, 3, VERSAO_DA_POLITICA_DA_PURGA, AGORA]);
    assert.match(l.e.instrucoes.at(-1) ?? "", /pg_advisory_unlock/, "o trinco solta-se no fim");
  });

  it("uma segunda volta não chama nada nem escreve outra linha", async () => {
    const l = ligacaoFalsa({ ultimas: { [UNIDADE_DO_CHATWOOT]: "ok", [UNIDADE_DA_FILA]: "ok" } });
    const p = portasEspias();
    assert.equal(await purgarExternas(l.bd, { tenantId: T, portas: p.portas, agora: AGORA }), "concluida");
    assert.deepEqual(p.chamadas, []);
    assert.deepEqual(l.e.escritas, []);
  });

  it("a conta que o Chatwoot aceitou apagar e ainda lá está não conta como apagada, e a volta seguinte repete", async () => {
    let fica = true;
    const l = ligacaoFalsa();
    const p = portasEspias({ contaFica: () => fica });
    assert.equal(await purgarExternas(l.bd, { tenantId: T, portas: p.portas, agora: AGORA }), "falhou");
    assert.equal(l.e.ultimas.get(UNIDADE_DO_CHATWOOT), "falhou");
    assert.ok(!p.chamadas.some((c) => c.startsWith("segredos:")), "os segredos ficam até a conta sair");
    fica = false;
    p.chamadas.length = 0;
    assert.equal(await purgarExternas(l.bd, { tenantId: T, portas: p.portas, agora: AGORA }), "concluida");
    assert.deepEqual(p.chamadas, ["chatwoot:42", "desapareceu:42", `segredos:${T}:true`]);
    assert.equal(l.e.ultimas.get(UNIDADE_DO_CHATWOOT), "ok");
  });

  it("uma conta que saiu entre as duas voltas fecha a unidade sem esperar", async () => {
    const l = ligacaoFalsa({ ultimas: { [UNIDADE_DO_CHATWOOT]: "falhou", [UNIDADE_DA_FILA]: "ok" } });
    const p = portasEspias({ jaAusente: true });
    assert.equal(await purgarExternas(l.bd, { tenantId: T, portas: p.portas, agora: AGORA }), "concluida");
    assert.deepEqual(p.chamadas, ["chatwoot:42", `segredos:${T}:true`]);
    assert.equal(l.e.ultimas.get(UNIDADE_DO_CHATWOOT), "ok");
  });

  it("com disputa aberta nada se chama nem se escreve", async () => {
    const l = ligacaoFalsa({ disputa: true });
    const p = portasEspias();
    assert.equal(await purgarExternas(l.bd, { tenantId: T, portas: p.portas, agora: AGORA }), "suspensa");
    assert.deepEqual(p.chamadas, []);
    assert.deepEqual(l.e.escritas, []);
  });

  it("sem conta no Chatwoot, ok a zero e o Chatwoot não é chamado", async () => {
    const l = ligacaoFalsa({ conta: false });
    const p = portasEspias();
    await purgarExternas(l.bd, { tenantId: T, portas: p.portas, agora: AGORA });
    assert.deepEqual(p.chamadas, [`segredos:${T}:false`, `fila:${T}`]);
    assert.deepEqual((l.e.escritas[0] as unknown[]).slice(2, 7), [UNIDADE_DO_CHATWOOT, T, "ok", null, 0]);
  });

  it("uma unidade que falha fica falhou uma vez, a outra corre, e a volta seguinte só repete a que falhou", async () => {
    const l = ligacaoFalsa();
    const falha = portasEspias({ chatwootFalha: true });
    assert.equal(await purgarExternas(l.bd, { tenantId: T, portas: falha.portas, agora: AGORA }), "falhou");
    assert.deepEqual(l.e.escritas.map((r) => [r[2], r[4], r[5], r[6]]), [
      [UNIDADE_DO_CHATWOOT, "falhou", "erro", 0],
      [UNIDADE_DA_FILA, "ok", null, 3],
    ]);
    // A falha persiste: nenhuma linha nova (o purge_log é append-only).
    await purgarExternas(l.bd, { tenantId: T, portas: falha.portas, agora: AGORA });
    assert.equal(l.e.escritas.length, 2);
    // Corrigida, só o Chatwoot corre.
    const boa = portasEspias();
    assert.equal(await purgarExternas(l.bd, { tenantId: T, portas: boa.portas, agora: AGORA }), "concluida");
    assert.deepEqual(boa.chamadas, ["chatwoot:42", "desapareceu:42", `segredos:${T}:true`]);
    assert.deepEqual(l.e.escritas.at(-1)?.slice(2, 5), [UNIDADE_DO_CHATWOOT, T, "ok"]);
  });

  it("sem o trinco (outra corrida, ou a purga Python) não corre", async () => {
    const l = ligacaoFalsa({ livre: false });
    const p = portasEspias();
    await assert.rejects(purgarExternas(l.bd, { tenantId: T, portas: p.portas, agora: AGORA }), PurgaEmCursoError);
    assert.deepEqual(p.chamadas, []);
  });

  it("as portas sem adaptador falham, e nunca dão a unidade por feita", async () => {
    const l = ligacaoFalsa();
    assert.equal(await purgarExternas(l.bd, { tenantId: T, portas: PURGA_SEM_ADAPTADOR, agora: AGORA }), "falhou");
    assert.deepEqual(l.e.escritas.map((r) => r[4]), ["falhou", "falhou"]);
  });
});

describe("o passo no ciclo do off-boarding", () => {
  function conjunto(l: ReturnType<typeof ligacaoFalsa>, tenants: string[]) {
    const parametros: unknown[][] = [];
    const query = async (sql: string, p: readonly unknown[] = []) => {
      if (/o\.fase = 'purga'/.test(sql) && /cardinality\(\$2::text\[\]\)/.test(sql)) {
        parametros.push([...p]);
        return { rows: tenants.map((tenant_id) => ({ tenant_id })) };
      }
      if (/array_position\(ARRAY\['canal', 'pendentes', 'revogacao'\]/.test(sql)) return { rows: [] };
      if (/GROUP BY o\.fase, o\.estado/.test(sql)) return { rows: [] };
      return l.bd.query(sql, p);
    };
    return {
      parametros,
      conjunto: { query, connect: async () => ({ query, release: () => {} }) } as unknown as ConjuntoSql,
    };
  }

  it("lista com o instante e as duas unidades, corre por tenant, e uma falha diz-se pelo nome purga", async () => {
    const l = ligacaoFalsa();
    const c = conjunto(l, [T]);
    const ciclo = (purga: PortasDaPurgaExterna) =>
      new CicloDoOffboarding({
        lote: c.conjunto,
        portas: { canal: CANAL_SEM_ADAPTADOR, revogacao: REVOGACAO_SEM_ADAPTADOR, telefones: TELEFONES_SEM_ADAPTADOR, purga },
        metricas: new MetricasDoOffboarding(),
        relogio: () => AGORA,
      }).correr();
    const r = await ciclo(PURGA_SEM_ADAPTADOR);
    assert.deepEqual(r.falhas, ["purga"]);
    assert.deepEqual(c.parametros[0], [AGORA, [UNIDADE_DO_CHATWOOT, UNIDADE_DA_FILA]]);
    const p = portasEspias();
    const s = await ciclo(p.portas);
    assert.deepEqual(s, { feitas: { purga: 1 }, falhas: [] });
  });

  it("sem a porta, o passo não corre: a purga do lado dos dados fica à espera", async () => {
    const l = ligacaoFalsa();
    const c = conjunto(l, [T]);
    await new CicloDoOffboarding({
      lote: c.conjunto,
      portas: { canal: CANAL_SEM_ADAPTADOR, revogacao: REVOGACAO_SEM_ADAPTADOR, telefones: TELEFONES_SEM_ADAPTADOR },
      metricas: new MetricasDoOffboarding(),
      relogio: () => AGORA,
    }).correr();
    assert.deepEqual(c.parametros, []);
    assert.deepEqual(l.e.escritas, []);
  });
});
