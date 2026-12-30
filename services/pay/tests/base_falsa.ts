/**
 * Uma base falsa, em memória, para os ensaios de orquestração do `pay`.
 *
 * **Não é a prova da base.** O que só o PostgreSQL diz — os papéis, a RLS, os
 * *triggers*, a porta do *ledger* e o `produtor` do envelope — mede-o o
 * `db/tests_pagamentos/test_servico_pay.py` com o mesmo SQL. Isto mede a ordem
 * das chamadas, as repetições e o que se escreve. Despacha pelo **nome** da
 * constante, e o mapa dos nomes faz-se das mesmas constantes: **uma consulta que
 * mude de texto continua a ter resposta aqui**. Quem prova o texto (o `ON
 * CONFLICT`, os predicados) é a suite de base; esta só apanha uma consulta que o
 * serviço deixe de importar das constantes.
 *
 * As regras que imita são as que os ensaios dependem, e mais nenhuma: a
 * unicidade da entrega (G7, `23505`), a única cobrança por encomenda, e as
 * arestas da máquina que o *worker* percorre (`iniciada -> emitida -> paga`,
 * `emitida -> falhada` no divergente, e desde o KAM-289 `emitida -> expirada`
 * e `expirada -> paga` no tardio). Uma escrita fora delas levanta, como a porta
 * da base levantaria. O `INSERT` da cobrança só entra sobre uma encomenda
 * `criada`, como o da base (KAM-289).
 */

import * as pagamentos from "@kamba/core-ts/pagamentos";

import { SQL_CONTAS_DO_FACILITADOR } from "../src/reconciliacao.ts";
import * as sql from "../src/sql.ts";
import type { Sql } from "../src/worker.ts";

export type Cobranca = {
  id: string;
  tenant_id: string;
  order_id: string;
  account_id: string;
  provider: string;
  /** `null` na cobrança manual (KAM-318): o *ledger* usa `<cobrança>#<tentativa>`. */
  referencia: string | null;
  amount_minor: bigint;
  valid_until: string;
  estado: string;
  tentativa?: number;
  metodo?: string;
};

export type Facto = {
  charge_id: string;
  tipo: string;
  account_id: string;
  provider: string;
  provider_event_id: string | null;
  valor: string;
  authn: string;
  decisao: string;
  motivo: string | null;
  actor_kind: string;
};

type Estado = {
  encomendas: Map<
    string,
    { tenant_id: string; total_minor: bigint; confirmacao_dono: string; numero_publico: string; estado?: string; meio_pagamento?: string | null; cobravel_desde: string; prazo_reserva_min?: number | null }
  >;
  contas: { id: string; tenant_id: string; provider: string; credenciais_ref: string; entidade: string | null; pos_id: string | null; estado: string; com_instrucoes?: boolean }[];
  tectos: Map<string, bigint | null>;
  /** O `manual_max_minor` que a `ten_tecto` devolve, por tenant (KAM-318). */
  tectosManuais: Map<string, bigint | null>;
  cobrancas: Map<string, Cobranca>;
  factos: Facto[];
};

const ACEITAM = new Set(["emitida", "aguarda_cliente", "pendente_confirmacao"]);

export class BaseFalsa {
  estado: Estado = { encomendas: new Map(), contas: [], tectos: new Map(), tectosManuais: new Map(), cobrancas: new Map(), factos: [] };
  /** Cada consulta, pelo nome da constante. */
  readonly consultas: string[] = [];
  /** As cobranças de que a loja já confirmou uma parte (KAM-403). */
  readonly comRecebido = new Set<string>();
  /** Os factos que entraram por transacção confirmada, para o `events_log` falso. */
  get eventos(): readonly string[] {
    const mapa: Readonly<Record<string, string>> = {
      pagamento_confirmado: "payment.confirmed",
      referencia_emitida: "payment.reference_issued",
      cobranca_expirada: "payment.expired",
    };
    return this.estado.factos.flatMap((f) => (mapa[f.tipo] === undefined ? [] : [mapa[f.tipo] as string]));
  }
  /**
   * Os `payment.reference_failed` emitidos (KAM-343): `<ligação> <tenant> <encomenda> <payload>`,
   * com a ligação `transaccao` (uma transacção própria) ou `consumo` (a do consumo).
   */
  readonly recusas: string[] = [];
  #emTransaccao = 0;
  /** As trancas da encomenda pedidas, pela ordem (`SQL_TRANCAR_COBRANCA_DA_ENCOMENDA`). */
  readonly trancas: string[] = [];

  /** Uma transacção: o estado copia-se à entrada e repõe-se se o trabalho levantar. */
  readonly transaccao = async <T>(tenantId: string, trabalho: (bd: Sql) => Promise<T>): Promise<T> => {
    const antes = _copia(this.estado);
    this.#emTransaccao += 1;
    try {
      return await trabalho(this.ligacao(tenantId));
    } catch (erro) {
      this.estado = antes;
      throw erro;
    } finally {
      this.#emTransaccao -= 1;
    }
  };

  /** A ligação de um tenant (a do consumo, por exemplo). Sem transacção própria. */
  ligacao(tenantId: string): Sql {
    return { query: async (texto, valores = []) => ({ rows: this.#responder(tenantId, texto, valores) }) };
  }

  #responder(tenant: string, texto: string, v: readonly unknown[]): Record<string, unknown>[] {
    const e = this.estado;
    const nome = _nome(texto);
    this.consultas.push(nome);
    const doTenant = (c: Cobranca): boolean => c.tenant_id === tenant;
    switch (nome) {
      case "SQL_ENCOMENDA_A_COBRAR": {
        const o = e.encomendas.get(String(v[0]));
        return o === undefined || o.tenant_id !== tenant ? [] : [{ id: v[0], ...o, estado: o.estado ?? "criada", currency: "AOA" }];
      }
      case "SQL_CONTA_DA_LOJA":
        return e.contas
          .filter((c) => c.tenant_id === v[0] && c.provider === v[1] && (v[2] as string[]).includes(c.estado));
      case "SQL_CONTAS_DO_FACILITADOR":
        return e.contas.filter((c) => c.tenant_id === v[0] && c.provider === v[1]);
      case "SQL_TECTO_DA_LOJA":
        return e.tectos.has(String(v[0])) ? [{ tecto_pedido_minor: e.tectos.get(String(v[0])), currency: "AOA" }] : [];
      case "SQL_TECTO_MANUAL_DA_LOJA":
        return [{ manual_max_minor: e.tectosManuais.get(String(v[0])) ?? null }];
      case "SQL_COBRANCA_DA_ENCOMENDA":
        return [...e.cobrancas.values()]
          .filter((c) => doTenant(c) && c.order_id === v[0])
          .map((c, _i, todas) => ({
            ...c,
            tentativa: c.tentativa ?? 1,
            prazo_da_primeira: todas.find((p) => (p.tentativa ?? 1) === 1)?.valid_until,
          }))
          .sort((a, b) => b.tentativa - a.tentativa)
          .slice(0, 1);
      case "SQL_COBRANCA_POR_ID":
        return [...e.cobrancas.values()].filter((c) => doTenant(c) && c.id === v[0]);
      case "SQL_COBRANCA_POR_REFERENCIA":
        return [...e.cobrancas.values()]
          .filter((c) => doTenant(c) && c.account_id === v[0] && c.referencia === v[1])
          .map((c) => ({ ...c, currency: "AOA", encomenda_cancelada: e.encomendas.get(c.order_id)?.estado === "cancelada" }));
      case "SQL_SEGREDOS_DA_CONTA":
        return e.contas.filter((c) => c.id === v[0] && c.tenant_id === tenant);
      case "SQL_INSERIR_COBRANCA": {
        const nova: Cobranca = {
          id: String(v[0]),
          tenant_id: String(v[1]),
          order_id: String(v[2]),
          account_id: String(v[3]),
          provider: String(v[4]),
          referencia: v[5] === null ? null : String(v[5]),
          amount_minor: BigInt(String(v[6])),
          valid_until: String(v[7]),
          estado: "iniciada",
          metodo: String(v[8]),
          tentativa: Number(v[9]),
        };
        const tentativa = nova.tentativa ?? 1;
        const tecto = e.tectos.get(nova.tenant_id);
        if (tecto === undefined || tecto === null || nova.amount_minor > tecto) {
          throw Object.assign(new Error("tecto"), { code: "23514" });
        }
        // A condição do `INSERT … SELECT … WHERE EXISTS` (KAM-289).
        const encomenda = e.encomendas.get(nova.order_id);
        const estado = encomenda?.estado ?? "criada";
        if (encomenda === undefined || !(estado === "criada" || (tentativa > 1 && estado === "aguarda_pagamento"))) return [];
        const colide = [...e.cobrancas.values()].some(
          (c) =>
            // O `UNIQUE (order_id, tentativa)` e o `payment_charges_activa_uq`.
            (c.order_id === nova.order_id && ((c.tentativa ?? 1) === tentativa || c.estado === "iniciada" || ACEITAM.has(c.estado))) ||
            (nova.referencia !== null && c.account_id === nova.account_id && c.referencia === nova.referencia),
        );
        if (!colide) e.cobrancas.set(nova.id, nova);
        return [];
      }
      case "SQL_JA_REGISTADO":
        return [
          {
            registado: e.factos.some(
              (f) => f.tipo === "pagamento_recebido" && f.provider === v[0] && f.account_id === v[1] && f.provider_event_id === v[2],
            ),
          },
        ];
      case "SQL_APPEND_PAYMENT_EVENT":
        return this.#append(tenant, v);
      case "SQL_TRANCAR_COBRANCA_DA_ENCOMENDA":
        this.trancas.push(String(v[0]));
        return [{}];
      case "SQL_COBRANCAS_MANUAIS_VENCIDAS": // As 24 h da resposta da loja provam-se na base.
      case "SQL_COBRANCAS_VENCIDAS":
        return [...e.cobrancas.values()]
          .filter(
            (c) =>
              doTenant(c) && c.provider === v[1] && c.estado === "emitida" && Date.parse(c.valid_until) < Date.parse(String(v[2])),
          )
          .sort((a, b) => Date.parse(a.valid_until) - Date.parse(b.valid_until))
          .slice(0, Number(v[3]));
      // Quando a loja respondeu, e quanto recebeu, sabe-o a base: aqui diz-se de fora (KAM-403).
      case "SQL_DECLARACOES_POR_RESPONDER":
        return [...e.cobrancas.values()].filter((c) => doTenant(c) && c.estado === "pendente_confirmacao").slice(0, Number(v[2]));
      case "SQL_CONFIRMACAO_SEM_RESPOSTA": {
        const c = e.cobrancas.get(String(v[0]));
        const voltou = c?.estado === "pendente_confirmacao";
        if (voltou) c.estado = "emitida";
        return [{ voltou }];
      }
      case "SQL_COBRANCA_COM_RECEBIDO":
        return [{ ha: this.comRecebido.has(String(v[0])) }];
      case "SQL_COBRANCAS_PAGAVEIS":
        return [...e.cobrancas.values()]
          .filter(
            (c) =>
              doTenant(c) &&
              c.tenant_id === v[0] &&
              c.provider === v[1] &&
              c.estado === "emitida" &&
              c.order_id !== null &&
              c.referencia !== null &&
              Date.parse(c.valid_until) > Date.parse(String(v[2])),
          )
          .sort((a, b) => Date.parse(a.valid_until) - Date.parse(b.valid_until));
      case "SQL_EMITIR_RECUSA":
        this.recusas.push(`${this.#emTransaccao > 0 ? "transaccao" : "consumo"} ${String(v[0])} ${String(v[1])} ${String(v[2])}`);
        return [{ event_id: "evento" }];
      case "SQL_ESTADO_DA_COBRANCA":
        return [...e.cobrancas.values()].filter((c) => doTenant(c) && c.id === v[0]);
      default:
        throw new Error(`a base falsa nao conhece esta consulta: ${texto.slice(0, 80)}`);
    }
  }

  #append(tenant: string, v: readonly unknown[]): Record<string, unknown>[] {
    const c = this.estado.cobrancas.get(String(v[0]));
    if (c === undefined || c.tenant_id !== tenant) throw Object.assign(new Error("cobranca invisivel"), { code: "23514" });
    if (c.account_id !== v[2]) throw Object.assign(new Error("G2 da porta"), { code: "23514" });
    const facto: Facto = {
      charge_id: c.id,
      tipo: String(v[1]),
      account_id: String(v[2]),
      provider: c.provider,
      provider_event_id: v[10] === null ? null : String(v[10]),
      valor: String(v[3]),
      authn: String(v[4]),
      decisao: String(v[6]),
      motivo: v[7] === null ? null : String(v[7]),
      actor_kind: String(v[8]),
    };
    const seguinte = (de: (e: string) => boolean, para: string): void => {
      if (!de(c.estado)) throw Object.assign(new Error(`aresta inexistente: ${c.estado} + ${facto.tipo}`), { code: "23514" });
      c.estado = para;
    };
    switch (facto.tipo) {
      case "referencia_emitida":
        seguinte((e) => e === "iniciada", "emitida");
        break;
      case "pagamento_recebido":
        if (this.estado.factos.some((f) => f.tipo === "pagamento_recebido" && f.provider === c.provider && f.account_id === facto.account_id && f.provider_event_id === facto.provider_event_id)) {
          throw Object.assign(new Error("payment_events_entrega_uq"), { code: "23505" });
        }
        break;
      case "pagamento_confirmado":
        if (facto.authn === "sistema") throw Object.assign(new Error("confirmar_exige_autenticacao"), { code: "23514" });
        // `expirada -> paga` é o tardio (`0032`), a aresta que a 3A usa; `cancelada -> paga` é a referência antiga (`0196`).
        seguinte((e) => ACEITAM.has(e) || e === "expirada" || e === "cancelada", "paga");
        break;
      case "cobranca_expirada":
        if (facto.authn !== "sistema") throw Object.assign(new Error("a expiracao e do sistema"), { code: "23514" });
        seguinte((e) => e === "emitida" || e === "aguarda_cliente", "expirada");
        break;
      case "cobranca_cancelada":
        if (facto.authn !== "sistema") throw Object.assign(new Error("a anulacao e do sistema"), { code: "23514" });
        seguinte((e) => e === "emitida", "cancelada");
        break;
      case "pagamento_divergente":
        seguinte((e) => e === "emitida", "falhada");
        break;
      case "pagamento_duplicado":
        break;
      default:
        throw new Error(`tipo que a base falsa nao imita: ${facto.tipo}`);
    }
    this.estado.factos.push(facto);
    return [{ estado_novo: c.estado }];
  }
}

const NOMES = new Map<string, string>([
  ...sql.CADEIAS_DO_PAY.map((n) => [(sql as unknown as Record<string, string>)[n] ?? "", n] as [string, string]),
  [SQL_CONTAS_DO_FACILITADOR, "SQL_CONTAS_DO_FACILITADOR"],
  [pagamentos.SQL_APPEND_PAYMENT_EVENT, "SQL_APPEND_PAYMENT_EVENT"],
  [pagamentos.SQL_TRANCAR_COBRANCA_DA_ENCOMENDA, "SQL_TRANCAR_COBRANCA_DA_ENCOMENDA"],
]);

function _nome(texto: string): string {
  return NOMES.get(texto) ?? texto;
}

function _copia(e: Estado): Estado {
  return {
    encomendas: new Map([...e.encomendas].map(([k, o]) => [k, { ...o }])),
    contas: e.contas.map((c) => ({ ...c })),
    tectos: new Map(e.tectos),
    tectosManuais: new Map(e.tectosManuais),
    cobrancas: new Map([...e.cobrancas].map(([k, c]) => [k, { ...c }])),
    factos: e.factos.map((f) => ({ ...f })),
  };
}
