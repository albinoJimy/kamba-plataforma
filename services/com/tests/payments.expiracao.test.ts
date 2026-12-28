/**
 * A cobrança expirada leva a encomenda a `expirada` e liberta a reserva
 * (KAM-289, 1A), e o pagamento sobre uma encomenda à espera cuja reserva já
 * saiu re-reserva ou paga com excepção (a segunda linha da tabela do pagamento
 * tardio do KAM-277).
 *
 * O duplo da base lê o predicado das instruções que importam (o CAS do
 * `SQL_TRANSITAR`, o `estado = 'ativa'` do `SQL_LIBERTAR`), como o do
 * `payments.referencia.test.ts`. A transacção real, a paragem a meio contra o
 * PostgreSQL e a fila medem-se no `db/tests_entrada/test_circuito_da_paga.py`.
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
import { CAUSA_DA_EXPIRACAO } from "../src/orders/contrato.ts";
import { ConflitoDeTransicaoError, SQL_PARTES_DA_EXPIRADA, efeitoDePagamento } from "../src/payments/efeito.ts";
import {
  SQL_CONSUMIR,
  SQL_DEVOLVER_STOCK,
  SQL_LER_OFERTA,
  SQL_LIVRES_POR_PONTO,
  SQL_LER_RESERVAS,
  SQL_LIBERTAR,
  SQL_RESERVAR,
  SQL_TRANCAR_OFERTAS_DA_ENCOMENDA,
  SQL_TRANCAR_PARA_LIBERTAR,
} from "../src/reservations/consultas.ts";
import { SQL_TENANT_EXISTE } from "../src/repo-base/index.ts";

const TENANT = "3f1c2a9e-0d4b-4e55-9a7c-1b2c3d4e5f60";
const ORDEM = "9b2f6c1a-7e3d-4c80-b5a1-2d9e8f7a6b50";
const EVENTO = "0192f1c4-7b1e-7d2a-9c3e-5a1f0b6e2d45";
const VALOR = 24_500_000;
const AGORA = new Date("2026-12-03T10:16:00.000Z");
const FIM = "2026-12-03T10:15:00.000Z";

const GRAFO = [
  { de: "criada", para: "aguarda_pagamento", flag: null },
  { de: "aguarda_pagamento", para: "paga", flag: null },
  { de: "aguarda_pagamento", para: "expirada", flag: null },
  { de: "expirada", para: "aguarda_pagamento", flag: null },
  { de: "expirada", para: "cancelada", flag: null },
  { de: "expirada", para: "paga", flag: null },
];

function envelope(tipo: string = CAUSA_DA_EXPIRACAO, payload: Partial<Record<string, unknown>> = {}): Envelope {
  const base: Record<string, unknown> =
    tipo === CAUSA_DA_EXPIRACAO
      ? { order_id: ORDEM, provider: "proxypay_rps", referencia: "102345678", expira_at: "2026-12-03T10:00:00.000Z" }
      : {
          order_id: ORDEM,
          provider: "proxypay_rps",
          referencia: "102345678",
          valor_minor: VALOR,
          currency: "AOA",
          autenticacao: { authn_method: "hmac", authn_ok: true },
        };
  return {
    id: EVENTO,
    tipo,
    versao: 1,
    tenant_id: TENANT,
    ocorrido_em: "2026-12-03T10:15:30.000Z",
    registado_em: "2026-12-03T10:15:30.100Z",
    produtor: "pay@0.1.0",
    agregado: { tipo: "order", id: ORDEM, seq: 3 },
    correlacao_id: null,
    causa_id: null,
    trace_id: null,
    classe_pii: "P0",
    finalidades: ["transacao"],
    payload: { ...base, ...payload },
  } as Envelope;
}

interface Inicial {
  estado: string;
  /** O estado das reservas; `ativa` por omissão. */
  reservas?: string;
  /** O stock disponível para uma re-reserva. */
  disponivel?: number;
  /** O CAS da transição perde, como se outra entrega tivesse chegado primeiro. */
  conflito?: boolean;
  /** O que a loja já tinha confirmado da cobrança (KAM-403). */
  partes?: readonly bigint[];
}

function baseFalsa(inicial: Inicial) {
  const vistas: { sql: string; valores: readonly unknown[] }[] = [];
  let estado = inicial.estado;
  let version = 3;
  let expiraAt: unknown = FIM;
  let reservada = inicial.reservas === "libertada" ? 0 : 2;
  let disponivel = inicial.disponivel ?? 10;
  const reservas = [
    {
      id: "r-0",
      order_id: ORDEM,
      line_no: 0,
      sku: "arroz-5kg",
      qty: 2,
      estado: inicial.reservas ?? "ativa",
      motivo: null as string | null,
      expira_at: FIM,
      confirmada_at: "2026-12-02T10:00:05.000Z",
      version: 2,
    },
  ];
  const registos: Record<string, unknown>[] = [];
  const emitidos: string[] = [];
  const payloads: unknown[] = [];
  const excepcoes: unknown[] = [];
  let consumos = 0;

  const cliente = {
    async query(sql: string, valores: readonly unknown[] = []) {
      vistas.push({ sql, valores });
      if (sql === SQL_TENANT_EXISTE) {
        return { rows: [{ existe: 1 }], rowCount: 1 };
      }
      if (sql === SQL_GRAFO) return { rows: GRAFO, rowCount: GRAFO.length };
      if (/^\s*SELECT estado AS estado FROM platform\.orders_mirror\b/.test(sql)) {
        return { rows: [{ estado }], rowCount: 1 };
      }
      const linha = () => ({
        id: ORDEM,
        numero_publico: "ABCD1234",
        estado,
        version,
        total_minor: String(VALOR),
        currency: "AOA",
        expira_at: expiraAt,
        paga_via: estado === "paga" ? "provider_autenticado" : null,
        entrega_confirmada_por: null,
        confirmacao_dono: "nao_aplicavel",
        lines_snapshot: [{ sku: "arroz-5kg", qty: 2 }],
      });
      if (sql === SQL_TRANCAR_ENCOMENDA) return { rows: [{ id: ORDEM }], rowCount: 1 };
      if (sql === SQL_LER) return { rows: [linha()], rowCount: 1 };
      if (sql === SQL_LER_RESERVAS) return { rows: reservas.map((r) => ({ ...r })), rowCount: reservas.length };
      if (sql === SQL_TRANCAR_PARA_LIBERTAR || sql === SQL_TRANCAR_OFERTAS_DA_ENCOMENDA) return { rows: [], rowCount: 0 };
      if (sql === SQL_LIBERTAR) {
        assert.ok(sql.includes("estado = 'ativa'"), "o SQL_LIBERTAR perdeu o predicado");
        const mudadas = reservas.filter((r) => r.estado === "ativa");
        for (const r of mudadas) {
          r.estado = "libertada";
          r.motivo = String(valores[2]);
          r.version += 1;
        }
        return { rows: mudadas.map((r) => ({ ...r })), rowCount: mudadas.length };
      }
      if (sql === SQL_DEVOLVER_STOCK) {
        const qty = Number(valores[2]);
        if (reservada < qty) return { rows: [], rowCount: 0 };
        reservada -= qty;
        disponivel += qty;
        return { rows: [{ sku: valores[1], stock_quantidade: 12, stock_reservada: reservada }], rowCount: 1 };
      }
      if (sql === SQL_RESERVAR) {
        const qty = Number(valores[2]);
        if (disponivel < qty) return { rows: [], rowCount: 0 };
        disponivel -= qty;
        reservada += qty;
        return { rows: [{ sku: valores[1] }], rowCount: 1 };
      }
      // KAM-391: um artigo por repartir.
      if (sql === SQL_LIVRES_POR_PONTO) return { rows: [], rowCount: 0 };
      if (sql === SQL_LER_OFERTA) {
        // A oferta existe: zero linhas no `SQL_RESERVAR` e falta de stock.
        return { rows: [{ sku: valores[1], stock_modo: "garantido" }], rowCount: 1 };
      }
      if (/INSERT INTO platform\.stock_reservations\b/.test(sql)) {
        const nova = { ...reservas[0]!, id: `r-${reservas.length}`, estado: "ativa", motivo: null, version: 1 };
        reservas.push(nova);
        return { rows: [{ ...nova }], rowCount: 1 };
      }
      if (sql === SQL_CONSUMIR) {
        const mudadas = reservas.filter((r) => r.estado === "ativa");
        for (const r of mudadas) r.estado = "consumida";
        return { rows: mudadas.map((r) => ({ ...r })), rowCount: mudadas.length };
      }
      if (sql === SQL_TRANSITAR) {
        const [, , v, de, para, , , , fim] = valores;
        if (inicial.conflito || v !== version || de !== estado) return { rows: [], rowCount: 0 };
        estado = String(para);
        version += 1;
        if (fim !== null && fim !== undefined) expiraAt = fim;
        return { rows: [linha()], rowCount: 1 };
      }
      if (/^\s*INSERT INTO platform\.order_state_log\b/.test(sql)) {
        registos.push({ sql, valores });
        return { rows: [], rowCount: 1 };
      }
      if (/excepcao/.test(sql) && /UPDATE platform\.orders_mirror/.test(sql)) {
        excepcoes.push(valores);
        return { rows: [{ id: ORDEM }], rowCount: 1 };
      }
      if (sql === SQL_PARTES_DA_EXPIRADA) {
        return { rows: (inicial.partes ?? []).map((p) => ({ recebido_minor: String(p), currency: "AOA" })), rowCount: 0 };
      }
      if (sql === SQL_EMITIR) {
        payloads.push(JSON.parse(String(valores[5])));
        const tipo = valores.find((v) => typeof v === "string" && /^(order|payment)\./.test(v));
        emitidos.push(String(tipo));
        return { rows: [{ event_id: "e" }], rowCount: 1 };
      }
      if (/^\s*(BEGIN|COMMIT|ROLLBACK|SAVEPOINT|RELEASE|ROLLBACK TO)\b/i.test(sql)) return { rows: [], rowCount: 0 };
      if (sql === SQL_DEFINIR_TENANT) return { rows: [{ set_config: TENANT }], rowCount: 1 };
      if (sql === SQL_MARCAR_CONSUMIDO) {
        consumos += 1;
        return { rows: [], rowCount: consumos === 1 ? 1 : 0 };
      }
      if (sql === SQL_ULTIMO_SEQ) return { rows: [{ ultimo: 2 }], rowCount: 1 };
      throw new Error(`o duplo nao conhece esta instrucao: ${sql.slice(0, 120)}`);
    },
  };
  return {
    cliente,
    vistas,
    reservas,
    registos,
    emitidos,
    payloads,
    excepcoes,
    get estado() {
      return estado;
    },
    get reservada() {
      return reservada;
    },
  };
}

const efeito = efeitoDePagamento({ consumer: "com_pagamentos", agora: () => AGORA });

function pelaConsumir(base: ReturnType<typeof baseFalsa>, env: Envelope = envelope()) {
  return consumir(
    {
      bd: base.cliente,
      consumer: "com_pagamentos",
      envelope: env,
      exigeOrdem: true,
      maquina: new MaquinaNaBase("orders_mirror"),
    },
    efeito,
  );
}

test("a cobranca expirada liberta a reserva, passa a expirada e emite order.expired", async () => {
  const base = baseFalsa({ estado: "aguarda_pagamento" });
  await efeito(base.cliente, envelope());
  assert.equal(base.estado, "expirada");
  assert.equal(base.reservas[0]?.estado, "libertada");
  assert.equal(base.reservas[0]?.motivo, "expirada");
  assert.equal(base.reservada, 0, "o stock voltou");
  assert.deepEqual(base.emitidos, ["order.expired"]);
  const valores = (base.registos[0]?.["valores"] ?? []) as readonly unknown[];
  assert.ok(valores.includes(CAUSA_DA_EXPIRACAO), "a causa e o evento");
  assert.ok(valores.includes(EVENTO), "o evento_id e o do envelope");
  // A ordem dentro da transacção: libertar, depois transitar.
  const libertar = base.vistas.findIndex((v) => v.sql === SQL_LIBERTAR);
  const transitar = base.vistas.findIndex((v) => v.sql === SQL_TRANSITAR);
  assert.ok(libertar >= 0 && transitar > libertar);
});

test("KAM-403: com uma parte recebida, expira na mesma e pede uma devolucao por cada parte", async () => {
  const base = baseFalsa({ estado: "aguarda_pagamento", partes: [25_000n, 15_000n] });
  await efeito(base.cliente, envelope());
  assert.equal(base.estado, "expirada");
  assert.deepEqual(base.emitidos, ["order.expired", "order.refund_requested", "order.refund_requested"]);
  // Uma por transferencia: o extracto do banco (KAM-404) casa cada entrada com a do mesmo valor.
  assert.deepEqual(base.payloads.slice(1), [25_000, 15_000].map((valor) => ({
    order_id: ORDEM, motivo: "pagamento_apos_cancelamento", valor_minor: valor, currency: "AOA",
  })));
});

test("KAM-555: paga pela referencia antiga, a parte que a loja recebeu da nova devolve-se", async () => {
  for (const estado of ["paga", "em_entrega", "entregue"]) {
    const base = baseFalsa({ estado, partes: [25_000n, 15_000n] });
    await efeito(base.cliente, envelope());
    assert.equal(base.estado, estado);
    // Com o aviso a mais (KAM-554): e por ele que o cliente sabe deste dinheiro.
    assert.deepEqual(base.emitidos, ["order.refund_requested", "order.refund_requested", "order.exception"], estado);
    assert.deepEqual(base.payloads[0], { order_id: ORDEM, motivo: "pagamento_duplicado", valor_minor: 25_000, currency: "AOA" });
    assert.equal((base.payloads[2] as { excepcao: string }).excepcao, "pagamento_duplicado");
  }
  // Ja expirada: as partes pediram-se quando expirou, e nao se pedem outra vez.
  const semPartes = baseFalsa({ estado: "paga" });
  await efeito(semPartes.cliente, envelope());
  assert.deepEqual(semPartes.emitidos, []);
  const expirada = baseFalsa({ estado: "expirada", partes: [25_000n] });
  await efeito(expirada.cliente, envelope());
  assert.deepEqual(expirada.emitidos, []);
});

test("o CAS da transicao perde: o efeito levanta, e o consumir reverte a libertacao", async () => {
  const base = baseFalsa({ estado: "aguarda_pagamento", conflito: true });
  await assert.rejects(efeito(base.cliente, envelope()), ConflitoDeTransicaoError);
  // O `consumir` reverte e devolve o erro a quem o chama, que repete pela escada.
  const pelo = baseFalsa({ estado: "aguarda_pagamento", conflito: true });
  await assert.rejects(pelaConsumir(pelo), ConflitoDeTransicaoError);
  const libertar = pelo.vistas.findIndex((v) => v.sql === SQL_LIBERTAR);
  const reverter = pelo.vistas.findIndex((v, i) => i > libertar && /^\s*ROLLBACK\b/i.test(v.sql));
  assert.ok(libertar >= 0 && reverter > libertar, "a libertacao estava dentro da transaccao que reverteu");
});

test("fora de aguarda_pagamento a expiracao nao muda nada", async () => {
  for (const estado of ["paga", "expirada", "cancelada", "pendente_confirmacao", "entregue"]) {
    const base = baseFalsa({ estado });
    await efeito(base.cliente, envelope());
    assert.equal(base.estado, estado, estado);
    assert.equal(base.vistas.some((v) => v.sql === SQL_LIBERTAR), false, estado);
    assert.equal(base.vistas.some((v) => v.sql === SQL_TRANSITAR), false, estado);
  }
});

test("pelo consumir: duas entregas expiram uma vez", async () => {
  const base = baseFalsa({ estado: "aguarda_pagamento" });
  assert.equal((await pelaConsumir(base)).desfecho, "aplicado");
  assert.equal((await pelaConsumir(base)).desfecho, "duplicado");
  assert.equal(base.vistas.filter((v) => v.sql === SQL_LIBERTAR).length, 1);
  assert.equal(base.registos.length, 1);
});

test("pelo consumir: sobre uma criada (a referencia na DLQ) adia, e nao liberta", async () => {
  const base = baseFalsa({ estado: "criada" });
  await assert.rejects(pelaConsumir(base), (erro: unknown) => (erro as Error).name === "Adiar");
  assert.equal(base.estado, "criada");
  assert.equal(base.vistas.some((v) => v.sql === SQL_LIBERTAR), false);
});

test("pelo consumir: sobre uma paga (o pagamento ganhou) aplica sem mexer", async () => {
  const base = baseFalsa({ estado: "paga" });
  assert.equal((await pelaConsumir(base)).desfecho, "aplicado");
  assert.equal(base.estado, "paga");
});

test("o pagamento tardio depois da expiracao: re-reserva e paga (regra 1)", async () => {
  const base = baseFalsa({ estado: "aguarda_pagamento" });
  await efeito(base.cliente, envelope());
  await efeito(base.cliente, { ...envelope("payment.confirmed"), id: "0192f1c4-7b1e-7d2a-9c3e-5a1f0b6e2d46" });
  assert.equal(base.estado, "paga");
  assert.equal(base.reservas.at(-1)?.estado, "consumida");
  assert.deepEqual(base.excepcoes, []);
});

test("KAM-289: aguarda_pagamento com a reserva ja libertada re-reserva e paga, sem excepcao", async () => {
  const base = baseFalsa({ estado: "aguarda_pagamento", reservas: "libertada" });
  await efeito(base.cliente, envelope("payment.confirmed"));
  assert.equal(base.estado, "paga");
  assert.ok(base.vistas.some((v) => v.sql === SQL_RESERVAR), "re-reservou");
  assert.equal(base.reservas.at(-1)?.estado, "consumida");
  assert.deepEqual(base.excepcoes, []);
});

test("KAM-289: aguarda_pagamento com a reserva libertada e sem stock paga com a excepcao", async () => {
  const base = baseFalsa({ estado: "aguarda_pagamento", reservas: "libertada", disponivel: 0 });
  await efeito(base.cliente, envelope("payment.confirmed"));
  assert.equal(base.estado, "paga");
  assert.equal(base.excepcoes.length, 1);
  assert.ok(JSON.stringify(base.excepcoes[0]).includes("pagamento_tardio_sem_stock"));
  assert.ok(base.emitidos.includes("order.exception"));
});
