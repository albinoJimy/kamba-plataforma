/**
 * A referência emitida leva a encomenda a `aguarda_pagamento` (KAM-279, 1A do KAM-277).
 *
 * O duplo da base **lê o predicado** das instruções que importam, como o do
 * `payments.efeito.test.ts`: o CAS do `SQL_TRANSITAR` e o `confirmada_at IS NULL`
 * do `SQL_CONFIRMAR`. A barreira da base e a fila real medem-se no ensaio de
 * ponta a ponta do bloco; aqui mede-se o que é decisão do TypeScript: o que
 * transita, o que recusa e o que não muda nada.
 */

import assert from "node:assert/strict";
import test from "node:test";

import {
  MaquinaNaBase,
  SQL_DEFINIR_TENANT,
  SQL_MARCAR_CONSUMIDO,
  SQL_ULTIMO_SEQ,
  consumir,
} from "@kamba/core-ts/eventos";
import type { Envelope } from "@kamba/core-ts/eventos";

import {
  SQL_EMITIR,
  SQL_GRAFO,
  SQL_LER,
  SQL_TRANCAR_ENCOMENDA,
  SQL_TRANSITAR,
} from "../src/orders/consultas.ts";
import {
  CAUSA_DA_REFERENCIA,
  TIPOS_DO_CONSUMIDOR_DE_PAGAMENTOS,
} from "../src/orders/contrato.ts";
import { EfeitoRecusadoError, efeitoDePagamento } from "../src/payments/efeito.ts";
import { SQL_CONFIRMAR, SQL_ESTENDER, SQL_LER_RESERVAS } from "../src/reservations/consultas.ts";
import { FOLGA_MS } from "../src/reservations/contrato.ts";
import { SQL_MERCHANT_DO_TENANT } from "../src/repo-base/index.ts";

const TENANT = "3f1c2a9e-0d4b-4e55-9a7c-1b2c3d4e5f60";
const ORDEM = "9b2f6c1a-7e3d-4c80-b5a1-2d9e8f7a6b50";
const EVENTO = "0192f1c4-7b1e-7d2a-9c3e-5a1f0b6e2d44";
const VALOR = 24_500_000;
const AGORA = new Date("2026-12-02T10:00:05.000Z");
const PRAZO = "2026-12-03T10:00:00.000Z";

const GRAFO = [
  { de: "criada", para: "aguarda_pagamento", flag: null },
  { de: "aguarda_pagamento", para: "paga", flag: null },
  { de: "expirada", para: "aguarda_pagamento", flag: null },
  { de: "pendente_confirmacao", para: "aguarda_pagamento", flag: null },
];

function envelope(payload: Partial<Record<string, unknown>> = {}): Envelope {
  return {
    id: EVENTO,
    tipo: CAUSA_DA_REFERENCIA,
    versao: 1,
    tenant_id: TENANT,
    ocorrido_em: "2026-12-02T10:00:00.000Z",
    registado_em: "2026-12-02T10:00:00.100Z",
    produtor: "pay@0.1.0",
    agregado: { tipo: "order", id: ORDEM, seq: 2 },
    correlacao_id: null,
    causa_id: null,
    trace_id: null,
    classe_pii: "P0",
    finalidades: ["transacao"],
    payload: {
      order_id: ORDEM,
      provider: "proxypay",
      referencia: "102345678",
      valor_minor: VALOR,
      currency: "AOA",
      expira_at: PRAZO,
      ...payload,
    },
  } as Envelope;
}

interface Inicial {
  estado: string;
  confirmacaoDono?: string;
  reservas?: number;
  /** O `SQL_CONFIRMAR` casa zero linhas: o prazo passa do tecto das 72 h. */
  acimaDoTecto?: boolean;
}

function baseFalsa(inicial: Inicial) {
  const vistas: { sql: string; valores: readonly unknown[] }[] = [];
  let estado = inicial.estado;
  let version = 1;
  let expiraAt: unknown = null;
  const reservas = Array.from({ length: inicial.reservas ?? 1 }, (_, i) => ({
    id: `r-${i}`,
    order_id: ORDEM,
    line_no: i,
    sku: "arroz-5kg",
    qty: 2,
    estado: "ativa",
    motivo: null,
    expira_at: "2026-12-02T10:02:05.000Z",
    confirmada_at: null as string | null,
    version: 1,
  }));
  const registos: Record<string, unknown>[] = [];
  let consumos = 0;

  const cliente = {
    async query(sql: string, valores: readonly unknown[] = []) {
      vistas.push({ sql, valores });
      if (sql === SQL_MERCHANT_DO_TENANT) {
        return { rows: [{ medusa_merchant_id: "m", medusa_sales_channel_id: null }], rowCount: 1 };
      }
      if (sql === SQL_GRAFO) return { rows: GRAFO, rowCount: GRAFO.length };
      if (/^\s*SELECT estado AS estado FROM platform\.orders_mirror\b/.test(sql)) {
        return { rows: [{ estado }], rowCount: 1 };
      }
      if (sql === SQL_TRANCAR_ENCOMENDA) return { rows: [{ id: ORDEM }], rowCount: 1 };
      if (sql === SQL_LER) {
        return {
          rows: [
            {
              id: ORDEM,
              numero_publico: "ABCD1234",
              estado,
              version,
              total_minor: String(VALOR),
              currency: "AOA",
              expira_at: expiraAt,
              paga_via: null,
              entrega_confirmada_por: null,
              confirmacao_dono: inicial.confirmacaoDono ?? "nao_aplicavel",
            },
          ],
          rowCount: 1,
        };
      }
      if (sql === SQL_ESTENDER) return { rows: [], rowCount: 0 };
      if (sql === SQL_CONFIRMAR) {
        assert.ok(sql.includes("confirmada_at IS NULL"), "o SQL_CONFIRMAR perdeu a idempotência");
        const mudadas = inicial.acimaDoTecto
          ? []
          : reservas.filter((r) => r.estado === "ativa" && r.confirmada_at === null);
        for (const r of mudadas) {
          r.confirmada_at = AGORA.toISOString();
          r.expira_at = String(valores[2]);
          r.version += 1;
        }
        return { rows: mudadas.map((r) => ({ ...r })), rowCount: mudadas.length };
      }
      if (sql === SQL_LER_RESERVAS) {
        return { rows: reservas.map((r) => ({ ...r })), rowCount: reservas.length };
      }
      if (sql === SQL_TRANSITAR) {
        for (const pedaco of ["AND version = $3", "AND estado = $4"]) {
          assert.ok(sql.includes(pedaco), `o SQL_TRANSITAR perdeu "${pedaco}"`);
        }
        const [, , v, de, para, , , , fim] = valores;
        if (v !== version || de !== estado) return { rows: [], rowCount: 0 };
        estado = String(para);
        version += 1;
        expiraAt = fim;
        return {
          rows: [
            {
              id: ORDEM,
              numero_publico: "ABCD1234",
              estado,
              version,
              total_minor: String(VALOR),
              currency: "AOA",
              expira_at: expiraAt,
              paga_via: null,
              entrega_confirmada_por: null,
            },
          ],
          rowCount: 1,
        };
      }
      if (/^\s*INSERT INTO platform\.order_state_log\b/.test(sql)) {
        registos.push({ sql, valores });
        return { rows: [], rowCount: 1 };
      }
      if (sql === SQL_EMITIR) return { rows: [{ event_id: "e" }], rowCount: 1 };
      if (/^\s*(BEGIN|COMMIT|ROLLBACK)\b/i.test(sql)) return { rows: [], rowCount: 0 };
      if (sql === SQL_DEFINIR_TENANT) return { rows: [{ set_config: TENANT }], rowCount: 1 };
      if (sql === SQL_MARCAR_CONSUMIDO) {
        consumos += 1;
        return { rows: [], rowCount: consumos === 1 ? 1 : 0 };
      }
      if (sql === SQL_ULTIMO_SEQ) return { rows: [{ ultimo: null }], rowCount: 1 };
      throw new Error(`o duplo nao conhece esta instrucao: ${sql}`);
    },
  };
  return {
    cliente,
    vistas,
    reservas,
    registos,
    get estado() {
      return estado;
    },
    get expiraAt() {
      return expiraAt;
    },
  };
}

const efeito = efeitoDePagamento({ consumer: "com_pagamentos", agora: () => AGORA });

test("o consumidor lê quatro tipos: os dois que pagam, a referência e a expiração (KAM-289)", () => {
  assert.deepEqual([...TIPOS_DO_CONSUMIDOR_DE_PAGAMENTOS].sort(), [
    "payment.confirmed",
    "payment.expired",
    "payment.manual_confirmed",
    "payment.reference_issued",
  ]);
});

test("a referência passa a criada a aguarda_pagamento, fixa o prazo e grava o registo", async () => {
  const base = baseFalsa({ estado: "criada" });
  await efeito(base.cliente, envelope());
  assert.equal(base.estado, "aguarda_pagamento");
  // O prazo da reserva vem da referência (+ 15 min de folga) e é o da encomenda.
  assert.equal(base.reservas[0]?.confirmada_at, AGORA.toISOString());
  assert.equal(base.reservas[0]?.expira_at, "2026-12-03T10:15:00.000Z");
  assert.equal(base.expiraAt, "2026-12-03T10:15:00.000Z");
  assert.equal(base.registos.length, 1, "uma linha no order_state_log");
  const valores = (base.registos[0]?.["valores"] ?? []) as readonly unknown[];
  assert.ok(valores.includes(CAUSA_DA_REFERENCIA), "a causa é o evento");
  assert.ok(valores.includes(EVENTO), "o evento_id é o do envelope");
  // Nada se emite: o `aguarda_pagamento` não tem evento.
  assert.equal(base.vistas.some((v) => v.sql === SQL_EMITIR), false);
});

test("fora de criada a referência não muda nada", async () => {
  for (const estado of ["paga", "expirada", "pendente_confirmacao", "cancelada"]) {
    const base = baseFalsa({ estado });
    await efeito(base.cliente, envelope());
    assert.equal(base.estado, estado, estado);
    assert.equal(base.vistas.some((v) => v.sql === SQL_TRANSITAR), false, estado);
    assert.equal(base.vistas.some((v) => v.sql === SQL_CONFIRMAR), false, estado);
  }
});

test("em aguarda_pagamento, a cobrança de quem mudou de meio estica a reserva e não transita (KAM-398)", async () => {
  const base = baseFalsa({ estado: "aguarda_pagamento" });
  await efeito(base.cliente, envelope());
  const [esticar, ...mais] = base.vistas.filter((v) => v.sql === SQL_ESTENDER);
  assert.deepEqual(mais, []);
  const ate = Date.parse(String(envelope().payload["expira_at"])) + FOLGA_MS;
  assert.equal(Date.parse(String(esticar?.valores[2])), ate);
  assert.equal(base.vistas.some((v) => v.sql === SQL_TRANSITAR || v.sql === SQL_CONFIRMAR), false);
  assert.equal(base.estado, "aguarda_pagamento");
});

test("a encomenda à espera do dono não aceita referência (8A)", async () => {
  const base = baseFalsa({ estado: "criada", confirmacaoDono: "pendente" });
  await assert.rejects(efeito(base.cliente, envelope()), EfeitoRecusadoError);
  assert.equal(base.estado, "criada");
});

test("uma referência com outro valor ou outra moeda vai à DLQ e não transita", async () => {
  for (const payload of [{ valor_minor: VALOR + 1 }, { currency: "USD" }]) {
    const base = baseFalsa({ estado: "criada" });
    await assert.rejects(efeito(base.cliente, envelope(payload)), EfeitoRecusadoError);
    assert.equal(base.estado, "criada");
  }
});

test("sem reserva activa não se passa a aguarda_pagamento: pagava-se sem stock", async () => {
  const base = baseFalsa({ estado: "criada", reservas: 0 });
  await assert.rejects(efeito(base.cliente, envelope()), /sem reserva activa/);
  assert.equal(base.estado, "criada");
});

test("uma referência com prazo acima do tecto não transita com o prazo provisório", async () => {
  const base = baseFalsa({ estado: "criada", acimaDoTecto: true });
  await assert.rejects(efeito(base.cliente, envelope()), /fora do tecto/);
  assert.equal(base.estado, "criada");
});

test("pelo consumir: a primeira entrega transita, a repetição é duplicado e não muda nada", async () => {
  const base = baseFalsa({ estado: "criada" });
  const opcoes = {
    bd: base.cliente,
    consumer: "com_pagamentos",
    envelope: envelope(),
    exigeOrdem: true,
    maquina: new MaquinaNaBase("orders_mirror"),
  };
  assert.equal((await consumir(opcoes, efeito)).desfecho, "aplicado");
  const transicoes = base.vistas.filter((v) => v.sql === SQL_TRANSITAR).length;
  assert.equal((await consumir(opcoes, efeito)).desfecho, "duplicado");
  assert.equal(base.vistas.filter((v) => v.sql === SQL_TRANSITAR).length, transicoes);
  assert.equal(base.registos.length, 1);
});

test("pelo consumir: uma segunda referência sobre aguarda_pagamento aplica sem transitar, sem adiar", async () => {
  // Sem a `ESTADOS_DE_EXCEPCAO`, `aguarda_pagamento -> aguarda_pagamento` não é
  // aresta e o consumo adiava seis vezes até à DLQ.
  const base = baseFalsa({ estado: "aguarda_pagamento" });
  const r = await consumir(
    {
      bd: base.cliente,
      consumer: "com_pagamentos",
      envelope: envelope(),
      exigeOrdem: true,
      maquina: new MaquinaNaBase("orders_mirror"),
    },
    efeito,
  );
  assert.equal(r.desfecho, "aplicado");
  assert.equal(base.estado, "aguarda_pagamento");
});
