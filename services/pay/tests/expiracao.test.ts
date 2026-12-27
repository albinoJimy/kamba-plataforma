/**
 * A expiração das cobranças vencidas (KAM-289, 1A, 3A e 4A), contra o servidor
 * ProxyPay falso e a base falsa. O SQL contra o PostgreSQL está no
 * `db/tests_pagamentos/test_servico_pay.py`.
 *
 * ```text
 * a fronteira        antes da folga não se toca; depois, reconcilia e expira
 * duas voltas        uma escrita
 * o pagamento ganha  na fila do facilitador: entra no ledger e não expira
 * sem resposta       adia, nunca expira, e alerta uma vez depois de 1 h
 * o tardio           depois de expirar, o pagamento confirma (3A), e a fila
 *                    só se limpa depois de o desfecho estar escrito
 * a suspensa         (KAM-298) a loja só com conta `suspenso`: com a fila limpa
 *                    expira, sem resposta adia, e a volta de 5 min continua a
 *                    saltá-la. São ensaios de não-regressão: as lojas aqui são
 *                    uma lista fixa, e a correcção (a porta que passa a
 *                    devolvê-la) mede-se no PostgreSQL, em
 *                    `db/tests_pagamentos/test_servico_pay.py`. O pagamento da
 *                    fila numa conta suspensa é o ensaio da 4A, acima
 * ```
 */

import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";

import * as pagamentos from "@kamba/core-ts/pagamentos";

import { emitirReferencia } from "../src/emissao.ts";
import { agendarVoltas, expirarManuais, expirarVencidas, voltarSemResposta } from "../src/expiracao.ts";
import { reconciliadorNaBase } from "../src/reconciliacao.ts";
import { AGORA, CHAVE, ENCOMENDA, TENANT, type Montagem, montar } from "./montagem.ts";

const DIA = 24 * 60 * 60_000;
const MINUTO = 60_000;
/** O instante em que a cobrança emitida em `AGORA` (24 h) pode expirar. */
const DEPOIS_DA_FOLGA = AGORA + DIA + pagamentos.FOLGA_DA_EXPIRACAO_MS + 1;

let m: Montagem | undefined;
afterEach(async () => {
  await m?.fechar();
  m = undefined;
});

type Cena = {
  readonly m: Montagem;
  readonly alertas: [string, Readonly<Record<string, unknown>>][];
  readonly referencia: string;
  readonly reconciliador: ReturnType<typeof reconciliadorNaBase>;
  cobranca(): pagamentos.proxypay.ReferenciaEmitida & { estado: string };
  expirar(agora: number, alertadas?: Set<string>): ReturnType<typeof expirarVencidas>;
};

async function preparar(): Promise<Cena> {
  m = await montar();
  const emitida = await emitirReferencia(m.base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
  if (emitida.tipo !== "emitida") throw new Error("a montagem nao emitiu");
  const alertas: [string, Readonly<Record<string, unknown>>][] = [];
  const alertar = (a: string, d: Readonly<Record<string, unknown>>): void => {
    alertas.push([a, d]);
  };
  const base = m.base;
  const rps = m.rps;
  const reconciliador = reconciliadorNaBase({ lojas: async () => [TENANT], transaccao: base.transaccao, fila: rps, alertar });
  return {
    m,
    alertas,
    referencia: emitida.referencia,
    reconciliador,
    cobranca() {
      const c = [...base.estado.cobrancas.values()][0];
      if (c === undefined || c.referencia === null) throw new Error("sem cobranca com referencia");
      return {
        chargeId: c.id,
        accountId: c.account_id,
        referencia: c.referencia,
        validoAte: c.valid_until,
        valor: c.amount_minor,
        estado: c.estado,
      };
    },
    expirar: (agora, alertadas) =>
      expirarVencidas({ lojas: async () => [TENANT], transaccao: base.transaccao, reconciliador, alertar, agora: () => agora }, alertadas),
  };
}

/** Um pagamento na fila, com a entidade da conta da loja (o servidor falso poe outra por omissao). */
function pagar(
  c: Cena,
  p: { id: string; referencia: string; amount: string; datetime: string },
): Record<string, unknown> {
  const pagamento = c.m.servidor.pagar(CHAVE, p);
  pagamento["entity_id"] = "00123";
  return pagamento;
}

function factos(c: Cena): string[] {
  return c.m.base.estado.factos.map((f) => `${f.tipo}:${f.authn}`);
}

describe("expiracao: a fronteira e as duas voltas", () => {
  it("antes do fim da validade mais a folga, nao se toca", async () => {
    const c = await preparar();
    const volta = await c.expirar(AGORA + DIA + pagamentos.FOLGA_DA_EXPIRACAO_MS - MINUTO);
    assert.deepEqual(volta, { vistas: 0, expiradas: 0, pagas: 0, adiadas: 0 });
    assert.equal(c.cobranca().estado, "emitida");
    assert.deepEqual(c.m.servidor.registo.filter((p) => p.startsWith("GET")), [], "nem a fila se le");
  });

  it("vencida e sem pagamento: reconcilia primeiro, escreve cobranca_expirada e publica payment.expired", async () => {
    const c = await preparar();
    const volta = await c.expirar(DEPOIS_DA_FOLGA);
    assert.deepEqual(volta, { vistas: 1, expiradas: 1, pagas: 0, adiadas: 0 });
    assert.equal(c.cobranca().estado, "expirada");
    assert.deepEqual(c.m.base.eventos, ["payment.reference_issued", "payment.expired"]);
    assert.deepEqual(factos(c).at(-1), "cobranca_expirada:sistema");
    // A fila leu-se antes da escrita: e o «reconciliar primeiro».
    const leitura = c.m.servidor.registo.findIndex((p) => p.startsWith("GET"));
    assert.ok(leitura >= 0, "a fila do facilitador foi lida");
  });

  it("duas voltas seguidas expiram uma vez", async () => {
    const c = await preparar();
    await c.expirar(DEPOIS_DA_FOLGA);
    const segunda = await c.expirar(DEPOIS_DA_FOLGA + MINUTO);
    assert.deepEqual(segunda, { vistas: 0, expiradas: 0, pagas: 0, adiadas: 0 });
    assert.equal(factos(c).filter((f) => f.startsWith("cobranca_expirada")).length, 1);
    assert.equal(c.m.base.eventos.filter((e) => e === "payment.expired").length, 1);
  });
});

describe("expiracao: uma volta fresca por conta", () => {
  it("duas vencidas da mesma conta: a fila le-se uma vez, e as duas expiram", async () => {
    const c = await preparar();
    const base = c.m.base;
    const [primeira] = [...base.estado.cobrancas.values()];
    assert.ok(primeira !== undefined);
    // Uma segunda encomenda da mesma loja, com a cobranca ja emitida pela porta.
    base.estado.cobrancas.set("segunda", { ...primeira, id: "segunda", order_id: "outra", referencia: "100000099" });
    const antes = c.m.servidor.registo.filter((p) => p.startsWith("GET")).length;
    const volta = await c.expirar(DEPOIS_DA_FOLGA);
    assert.deepEqual(volta, { vistas: 2, expiradas: 2, pagas: 0, adiadas: 0 });
    assert.equal(c.m.servidor.registo.filter((p) => p.startsWith("GET")).length - antes, 1, "uma leitura da fila");
  });
});

describe("expiracao: o pagamento que existe ganha sempre", () => {
  it("na fila do facilitador (callback perdido): entra no ledger, confirma, e nao expira", async () => {
    const c = await preparar();
    pagar(c, { id: "700000101", referencia: c.referencia, amount: "1500.00", datetime: "2026-12-03T09:00:00.000Z" });
    const volta = await c.expirar(DEPOIS_DA_FOLGA);
    assert.deepEqual(volta, { vistas: 1, expiradas: 0, pagas: 1, adiadas: 0 });
    assert.equal(c.cobranca().estado, "paga");
    assert.ok(!c.m.base.eventos.includes("payment.expired"));
    assert.deepEqual(c.m.servidor.fila(CHAVE), [], "reconhecido depois do commit");
  });

  it("ja no ledger: a cobranca paga nao e vencida, e nada se escreve", async () => {
    const c = await preparar();
    const cobranca = [...c.m.base.estado.cobrancas.values()][0];
    assert.ok(cobranca !== undefined);
    cobranca.estado = "paga";
    const volta = await c.expirar(DEPOIS_DA_FOLGA);
    assert.deepEqual(volta, { vistas: 0, expiradas: 0, pagas: 0, adiadas: 0 });
  });

  it("um pagamento que entra entre a reconciliacao e a escrita: a escrita nao acontece", async () => {
    const c = await preparar();
    const base = c.m.base;
    // A releitura da escrita encontra a cobranca ja paga pela outra via.
    let leituras = 0;
    const original = base.transaccao;
    const transaccao = (async (tenant: string, trabalho: Parameters<typeof original>[1]) =>
      original(tenant, async (bd) => {
        const ligacao = {
          query: async (texto: string, valores?: readonly unknown[]) => {
            const r = await bd.query(texto, valores);
            if (/SELECT estado, amount_minor/.test(texto)) {
              leituras += 1;
              if (leituras === 1) {
                const cobranca = [...base.estado.cobrancas.values()][0];
                if (cobranca !== undefined) cobranca.estado = "paga";
                return { rows: r.rows.map((l) => ({ ...l, estado: "paga" })) };
              }
            }
            return r;
          },
        };
        return trabalho(ligacao);
      })) as typeof original;
    const reconciliador = reconciliadorNaBase({ lojas: async () => [TENANT], transaccao, fila: c.m.rps, alertar: () => undefined });
    const volta = await expirarVencidas({
      lojas: async () => [TENANT],
      transaccao,
      reconciliador,
      alertar: () => undefined,
      agora: () => DEPOIS_DA_FOLGA,
    });
    assert.equal(volta.expiradas, 0);
    assert.ok(!base.eventos.includes("payment.expired"));
  });
});

describe("expiracao: sem resposta do facilitador", () => {
  it("adia, nao expira, e so alerta depois de 1 h; o alerta sai uma vez", async () => {
    const c = await preparar();
    await c.m.servidor.fechar();
    const alertadas = new Set<string>();
    const cedo = await c.expirar(DEPOIS_DA_FOLGA, alertadas);
    assert.deepEqual(cedo, { vistas: 1, expiradas: 0, pagas: 0, adiadas: 1 });
    assert.equal(c.cobranca().estado, "emitida");
    assert.equal(c.alertas.length, 0, "antes de 1 h nao alerta");

    const tarde = DEPOIS_DA_FOLGA + pagamentos.ALERTA_DA_EXPIRACAO_ADIADA_MS;
    await c.expirar(tarde, alertadas);
    await c.expirar(tarde + MINUTO, alertadas);
    assert.equal(c.cobranca().estado, "emitida", "nunca expira por falta de resposta");
    // Uma vez, com os campos que a *allowlist* do *logger* admite.
    assert.equal(c.alertas.length, 1);
    assert.equal(c.alertas[0]?.[0], "pay_expiracao_adiada");
    assert.deepEqual(Object.keys(c.alertas[0]?.[1] ?? {}).sort(), ["error_code", "tenant_id"]);
    assert.equal(c.alertas[0]?.[1]["tenant_id"], TENANT);
  });

  it("a fila com um pagamento que o adaptador nao le: adia, e o alerta diz porque", async () => {
    const c = await preparar();
    const ilegivel = pagar(c, { id: "700000102", referencia: c.referencia, amount: "1500.00", datetime: "2026-12-03T09:00:00.000Z" });
    delete ilegivel["amount"];
    const volta = await c.expirar(DEPOIS_DA_FOLGA + pagamentos.ALERTA_DA_EXPIRACAO_ADIADA_MS);
    assert.equal(volta.adiadas, 1);
    assert.equal(c.cobranca().estado, "emitida");
    assert.deepEqual(
      c.alertas.filter(([a]) => a === "pay_expiracao_adiada").map(([, d]) => d["error_code"]),
      ["pagamento_ilegivel"],
    );
  });

  it("uma conta suspensa tambem se reconcilia antes de expirar (4A)", async () => {
    const c = await preparar();
    const conta = c.m.base.estado.contas[0];
    assert.ok(conta !== undefined);
    conta.estado = "suspenso";
    pagar(c, { id: "700000103", referencia: c.referencia, amount: "1500.00", datetime: "2026-12-03T09:00:00.000Z" });
    const volta = await c.expirar(DEPOIS_DA_FOLGA);
    assert.equal(volta.pagas, 1);
    assert.equal(c.cobranca().estado, "paga");
  });
});

describe("expiracao: a loja so com conta suspensa (KAM-298)", () => {
  function suspender(c: Cena): void {
    const conta = c.m.base.estado.contas[0];
    assert.ok(conta !== undefined);
    assert.equal(c.m.base.estado.contas.length, 1, "a unica conta da loja");
    conta.estado = "suspenso";
  }

  it("sem resposta do facilitador, adia e nao expira", async () => {
    const c = await preparar();
    suspender(c);
    await c.m.servidor.fechar();
    const volta = await c.expirar(DEPOIS_DA_FOLGA);
    assert.deepEqual(volta, { vistas: 1, expiradas: 0, pagas: 0, adiadas: 1 });
    assert.equal(c.cobranca().estado, "emitida");
  });

  it("com a fila limpa, expira", async () => {
    const c = await preparar();
    suspender(c);
    const volta = await c.expirar(DEPOIS_DA_FOLGA);
    assert.deepEqual(volta, { vistas: 1, expiradas: 1, pagas: 0, adiadas: 0 });
    assert.equal(c.cobranca().estado, "expirada");
    assert.deepEqual(factos(c).slice(-1), ["cobranca_expirada:sistema"]);
  });

  it("a volta de 5 min continua a salta-la: nao le a fila, e o pagamento la fica", async () => {
    const c = await preparar();
    suspender(c);
    pagar(c, { id: "700000104", referencia: c.referencia, amount: "1500.00", datetime: "2026-12-03T09:00:00.000Z" });
    const antes = c.m.servidor.registo.filter((p) => p.startsWith("GET")).length;
    const { resultados, falhas } = await c.reconciliador.volta();
    assert.equal(resultados.size, 0, "a conta suspensa nao se reconcilia na volta de 5 min");
    assert.equal(falhas.size, 0);
    assert.equal(c.m.servidor.registo.filter((p) => p.startsWith("GET")).length - antes, 0, "a fila nao se le");
    assert.equal(c.cobranca().estado, "emitida");
  });
});

describe("expiracao: o pagamento tardio (3A)", () => {
  it("depois de expirar, a fila traz o pagamento: confirma, sai payment.confirmed, e so depois se reconhece", async () => {
    const c = await preparar();
    await c.expirar(DEPOIS_DA_FOLGA);
    assert.equal(c.cobranca().estado, "expirada");
    pagar(c, { id: "700000104", referencia: c.referencia, amount: "1500.00", datetime: "2026-12-03T10:14:00.000Z" });

    // A escrita do desfecho falha uma vez: a fila fica com o pagamento. A volta
    // abre tres transaccoes: as contas da loja, o G3 e o *worker*.
    const base = c.m.base;
    let n = 0;
    const transaccao: typeof base.transaccao = async (tenant, trabalho) => {
      n += 1;
      if (n === 3) throw new Error("a base caiu a meio");
      return base.transaccao(tenant, trabalho);
    };
    const rec = (t: typeof base.transaccao) =>
      reconciliadorNaBase({ lojas: async () => [TENANT], transaccao: t, fila: c.m.rps, alertar: () => undefined });
    const falhada = await rec(transaccao).volta();
    assert.equal(falhada.resultados.get(c.cobranca().accountId)?.falhasDeProcessamento, 1);
    assert.deepEqual(c.m.servidor.fila(CHAVE), ["700000104"], "sem desfecho escrito, a fila fica");
    assert.equal(c.cobranca().estado, "expirada");

    const volta = await rec(base.transaccao).volta();
    assert.equal(volta.resultados.get(c.cobranca().accountId)?.reconhecidos, 1);
    assert.equal(c.cobranca().estado, "paga");
    assert.deepEqual(factos(c).slice(-2), ["pagamento_recebido:consulta", "pagamento_confirmado:consulta"]);
    assert.deepEqual(base.eventos.at(-1), "payment.confirmed");
    assert.deepEqual(c.m.servidor.fila(CHAVE), [], "reconhecido depois do commit");
  });
});

describe("expiracao: a conta manual (KAM-401)", () => {
  async function porPagar(estado = "emitida") {
    m = await montar({ semProxyPay: true, manual: {} });
    const base = m.base;
    const r = await emitirReferencia(base.ligacao(TENANT), TENANT, ENCOMENDA, m.emissao);
    assert.equal(r.tipo, "emitida_manual");
    const [cobranca] = [...base.estado.cobrancas.values()];
    assert.ok(cobranca !== undefined);
    cobranca.estado = estado;
    const alertas: string[] = [];
    const expirar = (agora: number, lojas: readonly string[] = [TENANT]) =>
      expirarManuais({ lojas: async () => lojas, transaccao: base.transaccao, alertar: (a) => void alertas.push(a), agora: () => agora });
    return { base, cobranca, alertas, expirar };
  }

  it("pelo valid_until da cobranca e com a folga: antes nao, depois uma vez, e sem facilitador", async () => {
    const c = await porPagar();
    // O prazo e o da cobranca, e nao uma constante: a loja escolhe-o no KAM-398.
    c.cobranca.valid_until = new Date(AGORA + 2 * DIA).toISOString();
    const fim = AGORA + 2 * DIA + pagamentos.FOLGA_DA_EXPIRACAO_MS;
    assert.deepEqual(await c.expirar(fim), { vistas: 0, expiradas: 0 });
    assert.deepEqual(await c.expirar(fim + 1), { vistas: 1, expiradas: 1 });
    assert.equal(c.cobranca.estado, "expirada");
    assert.equal(c.base.eventos.at(-1), "payment.expired");
    assert.deepEqual(await c.expirar(fim + MINUTO), { vistas: 0, expiradas: 0 });
  });

  it("a loja parada a meio da volta: a releitura ve-o, e a cobranca nao expira (KAM-495)", async () => {
    const c = await porPagar();
    (c.cobranca as unknown as Record<string, unknown>)["em_conversa"] = true;
    assert.deepEqual(await c.expirar(AGORA + 30 * DIA), { vistas: 1, expiradas: 0 });
    assert.equal(c.cobranca.estado, "emitida");
  });

  it("a loja da mais tempo enquanto se expira: rele-se depois da tranca dela, e nao expira (KAM-411)", async () => {
    const c = await porPagar();
    const { transaccao } = c.base;
    // O prazo novo entra entre a primeira leitura e a tranca, que e quando a loja a larga.
    const comEspera = (async (tenant: string, trabalho: Parameters<typeof transaccao>[1]) =>
      transaccao(tenant, async (bd) =>
        trabalho({
          query: async (texto: string, valores?: readonly unknown[]) => {
            if (texto === pagamentos.SQL_TRANCAR_COBRANCA_DA_ENCOMENDA) {
              (c.cobranca as unknown as Record<string, unknown>)["em_conversa"] = true;
            }
            return bd.query(texto, valores);
          },
        }),
      )) as typeof transaccao;
    assert.deepEqual(await expirarManuais({
      lojas: async () => [TENANT], transaccao: comEspera, alertar: () => undefined, agora: () => AGORA + 30 * DIA,
    }), { vistas: 1, expiradas: 0 });
    assert.equal(c.cobranca.estado, "emitida");
  });

  it("em numerario tambem; a que espera pela confirmacao da loja nunca expira", async () => {
    const c = await porPagar("pendente_confirmacao");
    c.cobranca.metodo = "cod";
    assert.deepEqual(await c.expirar(AGORA + 30 * DIA), { vistas: 0, expiradas: 0 });
    c.cobranca.estado = "emitida";
    assert.deepEqual(await c.expirar(AGORA + 30 * DIA), { vistas: 1, expiradas: 1 });
  });

  it("a declaracao sem resposta da loja volta a por pagar uma vez, e uma loja que falha nao para as outras (KAM-403)", async () => {
    const c = await porPagar("pendente_confirmacao");
    const alertas: string[] = [];
    const volta = () =>
      voltarSemResposta({
        lojas: async () => ["partida", TENANT],
        transaccao: async (tenant, trabalho) => {
          if (tenant === "partida") throw new TypeError("sem base");
          return c.base.transaccao(tenant, trabalho);
        },
        alertar: (alerta) => void alertas.push(alerta),
      });
    assert.deepEqual(await volta(), { voltaram: 1 });
    assert.equal(c.cobranca.estado, "emitida");
    assert.deepEqual(await volta(), { voltaram: 0 });
    assert.equal(alertas.length, 2);
  });

  it("nao toca nas do facilitador, que se expiram so depois de lhe perguntar", async () => {
    const c = await preparar();
    const alertar = (): void => undefined;
    const volta = await expirarManuais({
      lojas: async () => [TENANT], transaccao: c.m.base.transaccao, alertar, agora: () => DEPOIS_DA_FOLGA,
    });
    assert.deepEqual(volta, { vistas: 0, expiradas: 0 });
    assert.equal(c.cobranca().estado, "emitida");
  });

  it("uma loja que falha alerta e nao para as outras", async () => {
    const c = await porPagar();
    const alertas: string[] = [];
    const volta = await expirarManuais({
      lojas: async () => ["partida", TENANT],
      transaccao: async (tenant, trabalho) => {
        if (tenant === "partida") throw new TypeError("sem base");
        return c.base.transaccao(tenant, trabalho);
      },
      alertar: (alerta, detalhe) => void alertas.push(`${alerta} ${String(detalhe["tenant_id"])} ${String(detalhe["error_code"])}`),
      agora: () => DEPOIS_DA_FOLGA,
    });
    assert.deepEqual(volta, { vistas: 1, expiradas: 1 });
    assert.deepEqual(alertas, [`${pagamentos.ALERTA_DA_EXPIRACAO_ADIADA} partida TypeError`]);
  });

  it("uma volta so comeca quando a anterior acabou, e uma que falha nao prende a seguinte", async () => {
    let tique = (): void => undefined;
    let correram = 0;
    const falhas: unknown[] = [];
    let acabar = (_e?: Error): void => undefined;
    agendarVoltas(
      () => new Promise<void>((ok, ko) => { correram += 1; acabar = (e) => (e === undefined ? ok() : ko(e)); }),
      (e) => falhas.push(e),
      (fn) => { tique = fn; return () => undefined; },
    );
    tique();
    tique();
    assert.equal(correram, 1);
    acabar(new Error("base em baixo"));
    await new Promise((r) => setImmediate(r));
    assert.equal(falhas.length, 1);
    tique();
    assert.equal(correram, 2);
    acabar();
  });
});
