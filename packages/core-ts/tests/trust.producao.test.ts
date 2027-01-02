/**
 * Trust & Safety em produção (KAM-200): as métricas, a contagem no serviço, a
 * transição do tenant pela porta do KAM-092 e o ciclo das varreduras.
 *
 * O que só a base prova — a porta verdadeira, o `tenant_state_log`, o evento no
 * *outbox*, os *triggers* da `0067` — está em `../tests_bd/trust.bd.test.ts`
 * (suite `tests_lote` do *gate* 8). Aqui mede-se a forma: que instruções saem,
 * por que ordem, com que argumentos, e o que se recusa antes de chegar à base.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import type { ConjuntoSql } from "../src/revisao/sql.ts";
import {
  ACTOR_DAS_VARREDURAS,
  CicloDoTrust,
  EstadoDosTenantsEmMemoria,
  EstadoDosTenantsSql,
  JUSTIFICACAO_DA_MUDANCA_DE_CONTA,
  MOTIVO_DO_RECURSO_PROVIDO,
  MOTIVO_DO_TRUST,
  MetricasDoTrust,
  PASSOS,
  RepositorioDeTrustEmMemoria,
  SQL_AUDITAR_VARREDURA,
  SQL_COMPRADORES_NOUTRA_LOJA_DO_DONO,
  SQL_ENCERRAMENTOS_POR_FECHAR,
  SQL_ESTADO_DO_TENANT,
  SQL_FOTOS_REPETIDAS,
  SQL_GRAVAR_SANCAO,
  SQL_GRAVAR_SINAL,
  SQL_SINAL_POR_CHAVE,
  SQL_MUDANCAS_DE_CONTA_SEM_CASO,
  motivoDaContaConfirmada,
  SQL_NAO_ENTREGUES,
  SQL_PURGAR_PSEUDONIMOS,
  SQL_TRUST_DE_ONDE_VEIO,
  SQL_TRUST_EMITIR,
  SQL_TRUST_SUSPENSAO_E_DO_TRUST,
  SQL_TRUST_TRANSITAR,
  ServicoDeTrust,
  POLITICA_DE_RISCO,
  SEVERIDADE_DO_TIPO,
  TIPOS_DE_SINAL,
  TransicaoDeOutroEstadoError,
  VARREDURAS,
  type FilaDoTrust,
} from "../src/trust/index.ts";

type Resposta = { rows: Record<string, unknown>[] };
type Tratador = (texto: string, valores: readonly unknown[]) => Resposta | undefined;

/** Um `pg.Pool` que regista cada consulta, com a ligação que a correu. */
class ConjuntoFalso implements ConjuntoSql {
  readonly consultas: { ligacao: string; texto: string; valores: readonly unknown[] }[] = [];
  readonly devolvidas: (Error | boolean | undefined)[] = [];
  #n = 0;
  readonly tratar: Tratador;
  constructor(tratar: Tratador = () => undefined) {
    this.tratar = tratar;
  }

  async query<T = Record<string, unknown>>(texto: string, valores: readonly unknown[] = []) {
    this.consultas.push({ ligacao: "conjunto", texto, valores });
    return (this.tratar(texto, valores) ?? { rows: [] }) as unknown as { readonly rows: readonly T[] };
  }

  async connect() {
    const nome = `ligacao-${++this.#n}`;
    const self = this;
    return {
      async query<T = Record<string, unknown>>(texto: string, valores: readonly unknown[] = []) {
        self.consultas.push({ ligacao: nome, texto, valores });
        return (self.tratar(texto, valores) ?? { rows: [] }) as unknown as { readonly rows: readonly T[] };
      },
      release(erro?: Error | boolean) {
        self.devolvidas.push(erro);
      },
    };
  }

  com(texto: string) {
    return this.consultas.filter((c) => c.texto === texto);
  }
}

const T = "11111111-1111-4111-8111-111111111111";

// ------------------------------------------------------------------ métricas

describe("as métricas de T&S", () => {
  it("nascem a zero em todo o domínio, e um valor fora dele não abre série", () => {
    const m = new MetricasDoTrust();
    const corpo = m.exposicao();
    for (const t of TIPOS_DE_SINAL) assert.match(corpo, new RegExp(`^ts_sinais_total\\{tipo="${t}"\\} 0$`, "m"));
    for (const p of PASSOS) {
      for (const o of ["automatica", "humana"]) {
        assert.match(corpo, new RegExp(`^ts_sancoes_total\\{passo="${p}",origem="${o}"\\} 0$`, "m"));
      }
    }
    for (const v of VARREDURAS) assert.match(corpo, new RegExp(`^ts_varreduras_total\\{varredura="${v}",desfecho="falhou"\\} 0$`, "m"));
    m.sinal("auto_compra");
    m.sancao("suspensao", "humana");
    m.varredura("fotos", "concluida");
    m.sinal("inventado" as never);
    const depois = m.exposicao();
    assert.match(depois, /^ts_sinais_total\{tipo="auto_compra"\} 1$/m);
    assert.match(depois, /^ts_sancoes_total\{passo="suspensao",origem="humana"\} 1$/m);
    assert.match(depois, /^ts_varreduras_total\{varredura="fotos",desfecho="concluida"\} 1$/m);
    assert.doesNotMatch(depois, /inventado/);
    // OBS-I: nenhuma etiqueta é um identificador.
    assert.doesNotMatch(depois, /tenant|[0-9a-f]{8}-[0-9a-f]{4}/);
  });

  it("o serviço conta o que é novo: o sinal repetido e a escada repetida não contam", async () => {
    const m = new MetricasDoTrust();
    const agora = new Date("2026-11-17T10:00:00Z");
    const s = new ServicoDeTrust({ repositorio: new RepositorioDeTrustEmMemoria(() => agora), relogio: () => agora, contadores: m });
    const sinal = { tenantId: T, tipo: "auto_compra" as const, refEvento: "22222222-2222-4222-8222-222222222222", detalhe: {}, ocorridoEm: agora };
    await s.sinalizar(sinal);
    await s.sinalizar(sinal);
    await s.sinalizar({ ...sinal, tipo: "burla_provavel", refEvento: T });
    const corpo = m.exposicao();
    assert.match(corpo, /^ts_sinais_total\{tipo="auto_compra"\} 1$/m);
    assert.match(corpo, /^ts_sinais_total\{tipo="burla_provavel"\} 1$/m);
    // 35 + 35 = 70: o aviso com o primeiro sinal, e a limitação com o segundo.
    assert.match(corpo, /^ts_sancoes_total\{passo="aviso",origem="automatica"\} 1$/m);
    assert.match(corpo, /^ts_sancoes_total\{passo="limitacao",origem="automatica"\} 1$/m);
  });
});

// ------------------------------------------------- a transição pela porta

function porta(o: { estado: string; doTrust?: boolean; mudou?: boolean; veio?: string }) {
  return new ConjuntoFalso((texto) => {
    if (texto === SQL_ESTADO_DO_TENANT) return { rows: [{ estado: o.estado }] };
    if (texto === SQL_TRUST_SUSPENSAO_E_DO_TRUST) return { rows: [{ do_trust: o.doTrust ?? true }] };
    if (texto === SQL_TRUST_TRANSITAR) return { rows: [{ mudou: o.mudou ?? true }] };
    if (texto === SQL_TRUST_DE_ONDE_VEIO) return { rows: [{ de: o.veio ?? o.estado }] };
    if (texto === SQL_TRUST_EMITIR) return { rows: [{ event_id: "e" }] };
    return undefined;
  });
}

describe("a transição do tenant pela porta do KAM-092 (critério 8)", () => {
  it("a suspensão passa pelo transition_tenant e emite tenant.suspended na mesma transacção", async () => {
    const c = porta({ estado: "ativo" });
    assert.equal(await new EstadoDosTenantsSql(c).transitar(T, ["ativo", "restrito"], "suspenso", "rev-1"), true);
    assert.deepEqual(c.com(SQL_TRUST_TRANSITAR)[0]?.valores, [T, "suspenso", MOTIVO_DO_TRUST, "rev-1"]);
    assert.deepEqual(c.com(SQL_TRUST_EMITIR)[0]?.valores, ["tenant.suspended", T, JSON.stringify({ motivo: MOTIVO_DO_TRUST })]);
    const textos = c.consultas.map((x) => x.texto);
    assert.equal(textos[0], "BEGIN");
    assert.equal(textos.at(-1), "COMMIT");
    assert.ok(new Set(c.consultas.map((x) => x.ligacao)).size === 1, "tudo numa ligação dedicada");
    assert.deepEqual(c.devolvidas, [undefined]);
  });

  it("o encerramento emite tenant.closed, e o regresso a ativo emite tenant.reactivated sem motivo", async () => {
    const e = porta({ estado: "suspenso" });
    await new EstadoDosTenantsSql(e).transitar(T, ["suspenso"], "encerrado", "sistema:1.0.0");
    assert.equal(e.com(SQL_TRUST_EMITIR)[0]?.valores[0], "tenant.closed");
    const a = porta({ estado: "suspenso" });
    await new EstadoDosTenantsSql(a).transitar(T, ["suspenso"], "ativo", "rev-2");
    assert.deepEqual(a.com(SQL_TRUST_TRANSITAR)[0]?.valores, [T, "ativo", MOTIVO_DO_RECURSO_PROVIDO, "rev-2"]);
    assert.deepEqual(a.com(SQL_TRUST_EMITIR)[0]?.valores, ["tenant.reactivated", T, "{}"]);
  });

  it("fora dos estados de partida não transita nem emite", async () => {
    const c = porta({ estado: "onboarding" });
    assert.equal(await new EstadoDosTenantsSql(c).transitar(T, ["ativo", "restrito"], "suspenso", "rev"), false);
    assert.equal(c.com(SQL_TRUST_TRANSITAR).length, 0);
    assert.equal(c.com(SQL_TRUST_EMITIR).length, 0);
  });

  it("um recurso de T&S não levanta a suspensão da régua de cobrança", async () => {
    const c = porta({ estado: "suspenso", doTrust: false });
    assert.equal(await new EstadoDosTenantsSql(c).transitar(T, ["suspenso"], "ativo", "rev"), false);
    assert.deepEqual(c.com(SQL_TRUST_SUSPENSAO_E_DO_TRUST)[0]?.valores, [T, MOTIVO_DO_TRUST]);
    assert.equal(c.com(SQL_TRUST_TRANSITAR).length, 0);
  });

  it("a porta repetida (já no destino) não emite", async () => {
    const c = porta({ estado: "ativo", mudou: false });
    assert.equal(await new EstadoDosTenantsSql(c).transitar(T, ["ativo"], "suspenso", "rev"), false);
    assert.equal(c.com(SQL_TRUST_EMITIR).length, 0);
  });

  it("vinda de um estado que não se pediu, desfaz-se e devolve a ligação com o erro", async () => {
    const c = porta({ estado: "ativo", veio: "restrito" });
    await assert.rejects(new EstadoDosTenantsSql(c).transitar(T, ["ativo"], "suspenso", "rev"), TransicaoDeOutroEstadoError);
    assert.equal(c.consultas.at(-1)?.texto, "ROLLBACK");
    assert.equal(c.com(SQL_TRUST_EMITIR).length, 0);
    assert.ok(c.devolvidas[0] instanceof Error);
  });

  it("um destino que não é desta escada recusa-se antes da base", async () => {
    const c = porta({ estado: "ativo" });
    await assert.rejects(new EstadoDosTenantsSql(c).transitar(T, ["ativo"], "restrito", "rev"), RangeError);
    assert.equal(c.consultas.length, 0);
  });
});

// ------------------------------------------------------------ as varreduras

const SINAL = "33333333-3333-4333-8333-333333333333";

function ciclo(
  o: { falhaNas?: string; mudanca?: boolean; correlacao?: "ligada" | "desligada" | "trancada"; anel?: number } = {},
) {
  const agora = new Date("2026-11-17T10:00:00Z");
  /** As chaves `(tenant, tipo, ref)` já gravadas: a segunda escrita não devolve linha. */
  const gravados = new Set<string>();
  const lote = new ConjuntoFalso((texto, valores) => {
    if (o.falhaNas !== undefined && texto === o.falhaNas) throw new Error("base em baixo");
    if (texto === SQL_GRAVAR_SINAL) {
      const chave = `${valores[0]}|${valores[1]}|${valores[3]}`;
      if (gravados.has(chave)) return { rows: [] };
      gravados.add(chave);
      return { rows: [{ id: SINAL }] };
    }
    if (texto === SQL_SINAL_POR_CHAVE) return { rows: [{ id: SINAL, ocorrido_em: agora }] };
    if (texto === SQL_COMPRADORES_NOUTRA_LOJA_DO_DONO && o.anel !== undefined) {
      return { rows: [{ tenant_id: T, contagem: o.anel }] };
    }
    if (texto === SQL_PURGAR_PSEUDONIMOS) return { rows: [{ apagados: 0 }] };
    if (texto === SQL_MUDANCAS_DE_CONTA_SEM_CASO && o.mudanca === true) {
      return { rows: [{ id: SINAL, tenant_id: T, ref_evento: SINAL, ocorrido_em: agora }] };
    }
    return undefined;
  });
  const propostas: Parameters<FilaDoTrust["abrir"]>[0][] = [];
  const fila: FilaDoTrust = {
    abrir: async (p) => {
      propostas.push(p);
      return { estado: "aberto", caso: { id: "c" } as never, repetido: false };
    },
    abrirRecurso: async () => {
      throw new Error("nao usado");
    },
  };
  const metricas = new MetricasDoTrust();
  const repositorio = new RepositorioDeTrustEmMemoria(() => agora);
  const servico = new ServicoDeTrust({
    repositorio,
    tenants: new EstadoDosTenantsEmMemoria(),
    fila,
    relogio: () => agora,
    contadores: metricas,
  });
  const correlacao = o.correlacao === undefined ? {} : { correlacao: o.correlacao };
  return {
    lote,
    propostas,
    metricas,
    repositorio,
    agora,
    c: new CicloDoTrust({ lote, servico, metricas, relogio: () => agora, ...correlacao }),
  };
}

/** As varreduras que correm com o interruptor do KAM-208 desligado: todas menos a da correlação. */
const SEM_CORRELACAO = VARREDURAS.filter((v) => v !== "compradores_do_dono");

describe("o ciclo das varreduras no lote (critério 2)", () => {
  it("corre todas (ligada), e cada corrida deixa uma linha batch.run com o nome dela", async () => {
    const { lote, c, metricas } = ciclo({ correlacao: "ligada" });
    const r = await c.correr();
    assert.deepEqual(r.falhas, []);
    assert.deepEqual(Object.keys(r.feitas).sort(), [...VARREDURAS].sort());
    const auditorias = lote.com(SQL_AUDITAR_VARREDURA);
    assert.deepEqual(
      auditorias.map((a) => a.valores),
      // A dos preços (KAM-209) leva também as ofertas publicadas sem categoria.
      VARREDURAS.map((v) => [ACTOR_DAS_VARREDURAS, v, v === "precos" ? "precos:0:sem_categoria:0:poucas_lojas:0" : `${v}:0`]),
    );
    for (const v of VARREDURAS) assert.match(metricas.exposicao(), new RegExp(`varredura="${v}",desfecho="concluida"\\} 1$`, "m"));
  });

  it("a varredura e a sua auditoria correm na mesma transacção, numa ligação dedicada", async () => {
    const { lote, c } = ciclo();
    await c.correr();
    const varrer = lote.com(SQL_NAO_ENTREGUES)[0];
    assert.ok(varrer !== undefined && varrer.ligacao !== "conjunto");
    const naLigacao = lote.consultas.filter((x) => x.ligacao === varrer.ligacao).map((x) => x.texto);
    assert.deepEqual(naLigacao, ["BEGIN", SQL_NAO_ENTREGUES, SQL_AUDITAR_VARREDURA, "COMMIT"]);
  });

  it("uma que falha não pára as outras, e diz-se pelo nome", async () => {
    const { lote, c, metricas } = ciclo({ falhaNas: SQL_FOTOS_REPETIDAS });
    const r = await c.correr();
    assert.deepEqual(r.falhas, ["fotos"]);
    assert.ok(lote.com(SQL_ENCERRAMENTOS_POR_FECHAR).length === 1, "as encerradas correram depois");
    assert.match(metricas.exposicao(), /varredura="fotos",desfecho="falhou"\} 1$/m);
    assert.ok(!lote.com(SQL_AUDITAR_VARREDURA).some((a) => a.valores[1] === "fotos"), "a corrida que falhou não fica auditada");
  });

  it("uma mudança de conta sem caso abre uma proposta de suspensão, com o sinal e a justificação", async () => {
    const { c, propostas } = ciclo({ mudanca: true });
    const r = await c.correr();
    assert.equal(r.feitas.mudancas_de_conta, 1);
    assert.equal(propostas.length, 1);
    const p = propostas[0]!;
    assert.equal(p.tipo, "trust");
    assert.equal(p.tenantId, T);
    assert.equal(p.motivoCodigo, `sancao_suspensao:conta.${SINAL}`);
    assert.deepEqual(p.evidencias[0], { tipo: "ts_signal", ref: SINAL });
    assert.match(String(p.evidencias[1]?.ref), new RegExp(JUSTIFICACAO_DA_MUDANCA_DE_CONTA.slice(0, 20)));
  });

  it("só as contas, entre duas voltas grandes: abre o caso, e uma volta vazia não escreve na auditoria (KAM-661)", async () => {
    const { lote, c, propostas, metricas } = ciclo({ mudanca: true });
    assert.deepEqual(await c.verContas(), { feitas: { mudancas_de_conta: 1 }, falhas: [] });
    assert.equal(propostas.length, 1);
    assert.equal(lote.com(SQL_NAO_ENTREGUES).length, 0, "as outras varreduras ficam para a volta grande");
    assert.deepEqual(lote.com(SQL_AUDITAR_VARREDURA).map((a) => a.valores[1]), ["mudancas_de_conta"]);
    assert.match(metricas.exposicao(), /varredura="mudancas_de_conta",desfecho="concluida"\} 1$/m);
    const vazio = ciclo();
    assert.equal(await vazio.c.verContas(), null);
    assert.equal(vazio.lote.com(SQL_AUDITAR_VARREDURA).length, 0);
  });

  it("uma volta das contas que falha diz-se pelo nome, e não rebenta", async () => {
    const { c, metricas } = ciclo({ falhaNas: SQL_MUDANCAS_DE_CONTA_SEM_CASO });
    assert.deepEqual(await c.verContas(), { feitas: {}, falhas: ["mudancas_de_conta"] });
    assert.match(metricas.exposicao(), /varredura="mudancas_de_conta",desfecho="falhou"\} 1$/m);
  });

  it("as contas vêem-se uma volta de cada vez, também com a volta grande a correr", async () => {
    const { lote, c } = ciclo({ mudanca: true });
    let aCorrer = 0;
    let maximo = 0;
    const query = lote.query.bind(lote);
    lote.query = (async (texto: string, valores?: readonly unknown[]) => {
      if (texto !== SQL_MUDANCAS_DE_CONTA_SEM_CASO) return query(texto, valores as never);
      maximo = Math.max(maximo, ++aCorrer);
      await new Promise((r) => setTimeout(r, 5));
      aCorrer--;
      return query(texto, valores as never);
    }) as never;
    await Promise.all([c.correr(), c.verContas(), c.verContas()]);
    assert.equal(maximo, 1);
  });

  it("o motivo de uma conta confirmada diz quantas foram e as vinte últimas, dentro do tecto da base (KAM-504)", () => {
    const em = (dia: number) => new Date(Date.UTC(2026, 10, dia, 9, 5));
    assert.equal(
      motivoDaContaConfirmada([{ em: em(1), primeira: true }, { em: em(2), primeira: false }]),
      "mudancas de conta confirmadas pelo dono no WhatsApp: 2 (UTC): 2026-11-01 09:05 (sem conta antes); 2026-11-02 09:05",
    );
    const muitas = motivoDaContaConfirmada(Array.from({ length: 500 }, (_, i) => ({ em: em(i + 1), primeira: true })));
    assert.match(muitas, /WhatsApp: 500, as ultimas \(UTC\)/);
    assert.equal(muitas.split("; ").length, 20);
    assert.ok(muitas.length <= 2000);
  });

  it("duas voltas pedidas ao mesmo tempo são uma", async () => {
    const { lote, c } = ciclo();
    await Promise.all([c.correr(), c.correr()]);
    assert.equal(lote.com(SQL_NAO_ENTREGUES).length, 1);
  });
});

// ------------------------------------- a correlação entre tenants (KAM-208)

describe("a correlação entre tenants no ciclo (KAM-208)", () => {
  for (const estado of [undefined, "desligada", "trancada"] as const) {
    it(`com o interruptor ${estado ?? "por omissão"}, a comparação não corre nem se audita, e a purga corre`, async () => {
      const { lote, c } = ciclo(estado === undefined ? {} : { correlacao: estado });
      const r = await c.correr();
      assert.deepEqual(Object.keys(r.feitas).sort(), [...SEM_CORRELACAO].sort());
      assert.equal(lote.com(SQL_COMPRADORES_NOUTRA_LOJA_DO_DONO).length, 0, "a comparação correu desligada");
      assert.ok(!lote.com(SQL_AUDITAR_VARREDURA).some((a) => a.valores[1] === "compradores_do_dono"));
      assert.equal(lote.com(SQL_PURGAR_PSEUDONIMOS).length, 1, "a purga não corre só ligada: apaga");
    });
  }

  it("ligada, a comparação e a sua auditoria correm na mesma transacção, depois da purga", async () => {
    const { lote, c } = ciclo({ correlacao: "ligada" });
    await c.correr();
    const varrer = lote.com(SQL_COMPRADORES_NOUTRA_LOJA_DO_DONO)[0];
    assert.ok(varrer !== undefined && varrer.ligacao !== "conjunto");
    const naLigacao = lote.consultas.filter((x) => x.ligacao === varrer.ligacao).map((x) => x.texto);
    assert.deepEqual(naLigacao, ["BEGIN", SQL_COMPRADORES_NOUTRA_LOJA_DO_DONO, SQL_AUDITAR_VARREDURA, "COMMIT"]);
    const textos = lote.consultas.map((x) => x.texto);
    assert.ok(textos.indexOf(SQL_PURGAR_PSEUDONIMOS) < textos.indexOf(SQL_COMPRADORES_NOUTRA_LOJA_DO_DONO));
  });

  it("a comparação não leva instantes (as janelas são da base) e a purga corta aos 90 dias do relógio", async () => {
    const { lote, c, agora } = ciclo({ correlacao: "ligada" });
    await c.correr();
    const [comparacao] = lote.com(SQL_COMPRADORES_NOUTRA_LOJA_DO_DONO);
    const [purga] = lote.com(SQL_PURGAR_PSEUDONIMOS);
    assert.deepEqual(comparacao?.valores, [], "com instantes, o lote bissectava uma encomenda");
    const dias = (d: unknown) => (agora.getTime() - (d as Date).getTime()) / 86_400_000;
    assert.deepEqual(purga?.valores.map(dias), [90]);
  });

  it("um tenant do anel dá um sinal informativo com a contagem, uma vez por janela, e a escada não se move", async () => {
    const { c, lote, agora } = ciclo({ correlacao: "ligada", anel: 2 });
    const r = await c.correr();
    assert.deepEqual(r.falhas, []);
    assert.equal(r.feitas.compradores_do_dono, 1);
    const [gravado, ...mais] = lote.com(SQL_GRAVAR_SINAL);
    assert.equal(mais.length, 0);
    const [tenant, tipo, severidade, ref, detalhe, ocorrido] = gravado?.valores ?? [];
    assert.deepEqual([tenant, tipo, severidade, detalhe, ocorrido], [T, "comprador_noutra_loja_do_dono", "baixa", '{"contagem":2}', agora]);
    assert.match(String(ref), /^[0-9a-f]{8}-[0-9a-f]{4}-8[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    assert.equal(lote.com(SQL_GRAVAR_SANCAO).length, 0, "peso 0: nenhum passo da escada");
    const outra = await c.correr();
    assert.equal(outra.feitas.compradores_do_dono, 0, "a mesma janela não dá um segundo sinal");
    assert.equal(lote.com(SQL_GRAVAR_SINAL)[1]?.valores[3], ref, "a mesma chave na segunda volta");
  });

  it("o tipo novo é baixo e pesa zero na política de risco (D6)", () => {
    assert.ok((TIPOS_DE_SINAL as readonly string[]).includes("comprador_noutra_loja_do_dono"));
    assert.equal(SEVERIDADE_DO_TIPO.comprador_noutra_loja_do_dono, "baixa");
    assert.equal(POLITICA_DE_RISCO.pesos.comprador_noutra_loja_do_dono, 0);
  });
});
