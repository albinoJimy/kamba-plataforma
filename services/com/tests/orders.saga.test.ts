/**
 * A *saga* de `createOrder`: os quatro casos do recibo e as três recusas (KAM-046).
 *
 * ## O duplo tem a chave primária e a unicidade, e isso é a diferença
 *
 * A primeira versão deste ficheiro guionava as respostas: «ao segundo
 * `SQL_LER_INTENCAO` responde um recibo `concluida`». A revisão adversarial
 * mostrou o que isso não media — **nada no caso dependia da `intent_key` ser a
 * mesma nas duas chamadas**, pelo que o caso dos dois instantes das 14:04:59 e
 * 14:05:01 continuaria verde com a chave por janela temporal que este ticket
 * existe para substituir. Um guião prova o guião.
 *
 * Agora o duplo é uma **loja**: `Map` indexados como a base indexa — a chave
 * primária `(tenant_id, intent_key)` do `order_intents` e a
 * `orders_mirror_intent_uq` sobre `(tenant_id, intent_key)` —, com o
 * `ON CONFLICT DO NOTHING` a devolver zero linhas e o `INSERT` do espelho a
 * **levantar `23505`** quando a chave já tem encomenda. Os casos passaram a
 * depender da derivação, que é o que eles dizem medir.
 *
 * O que ela continua a não ser é uma base de dados: não tem transacções, pelo
 * que a idempotência sob concorrência mede-se contra PostgreSQL
 * (`db/tests_encomendas/test_idempotencia.py`, cinquenta ligações). A divisão é
 * esta:
 *
 * ```text
 * aqui          que decisao o modulo toma, em cada estado do recibo
 *               as tres recusas do criterio 6, e que nao escrevem NADA
 *               o anel: um recibo sob a versao anterior do segredo
 *               a espera do `em_curso` com o relogio injectado
 * gate 8        a mesma chave, cinquenta ligacoes, uma encomenda
 * ```
 *
 * O despacho das respostas é **pela constante** e não pela ordem das chamadas:
 * comparar com `SQL_LER_INTENCAO`, `SQL_PEDIDO_POR_PAGAR` e as restantes diz
 * exactamente o que se está a responder, e uma ida à base a mais no meio da saga
 * não desloca tudo o que vem depois.
 */

import assert from "node:assert/strict";
import { test } from "node:test";

import { SQL_LER_DEFINICOES } from "@kamba/core-ts/definicoes";
import { SQL_CABE_POR_ENTREGAR, SQL_LIMITES_DA_CONFIANCA } from "../src/orders/tecto.ts";
import { SQL_TECTO } from "@kamba/core-ts/ten";

import {
  SQL_CONCLUIR_INTENCAO,
  SQL_CONFIRMACAO_DO_DONO,
  SQL_EMITIR,
  SQL_ENCOMENDA_DA_CHAVE,
  SQL_FALHAR_INTENCAO,
  SQL_LER,
  SQL_LER_CONFIRMACAO,
  SQL_LER_INTENCAO,
  SQL_PEDIDO_POR_PAGAR,
  SQL_RETOMAR_INTENCAO,
  TABELA_DAS_INTENCOES,
  TABELA_DO_ESPELHO,
  TECTO_DE_ESPERA_MS,
  cartId,
  chavesDoAnel,
  createOrder,
  draftHash,
  intentKey,
  situacaoDaIntencao,
  type AbrirTransaccao,
  type Encomendas,
  type MontagemDaCriacao,
  type PedidoDeCriacao,
} from "../src/orders/index.ts";
import { LigacaoIndisponivelError } from "../src/port/index.ts";
// As duas leituras de preço são as do módulo `produtos` (KAM-043), e o
// `cart.ts` importa-as de lá: reuso e não cópia. Ver a nota daquele ficheiro.
import { SQL_COTACAO_VALIDA, SQL_TERMOS } from "../src/produtos/consultas.ts";
import { FiltroEmFaltaError, repoBase } from "../src/repo-base/index.ts";
import {
  SQL_ABRIR_CRIACAO,
  SQL_DESFAZER_CRIACAO,
  SQL_FALHAR_INTENCAO_SEM_STOCK,
  SQL_FECHAR_CRIACAO,
} from "../src/orders/consultas.ts";
import { SQL_ZONAS_ACTIVAS, type MotivoDaEntrega } from "../src/entregas/index.ts";
import {
  SQL_PONTO_DA_ENCOMENDA,
  SQL_PONTOS_DO_CARRINHO,
  type MotivoDoLevantamento,
} from "../src/levantamento/index.ts";
import { SQL_CONTAS_DOS_MEIOS, type MeioDePagamento } from "../src/meios/index.ts";
import { SQL_LER_OFERTA, SQL_RESERVAR } from "../src/reservations/consultas.ts";
import { TABELA_DAS_RESERVAS } from "../src/reservations/reserve.ts";

const TENANT = "3f1c2a9e-0d4b-4e55-9a7c-1b2c3d4e5f60";
const CONTACTO = "7c1d5e3a-2b4f-4a6c-8d0e-1f2a3b4c5d6e";
const ACTUAL = `v2:${Buffer.alloc(32, 7).toString("base64")}`;
const ANTERIOR = `v1:${Buffer.alloc(32, 3).toString("base64")}`;
const ANEL: [string, string | null] = [ACTUAL, null];
const ANEL_RODADO: [string, string | null] = [ACTUAL, ANTERIOR];

/** Um preço fixo de 1 250,00 Kz em unidade menor, por unidade. */
const PRECO = 125_000;

const RASCUNHO = {
  contactId: CONTACTO,
  draftId: "d".repeat(64),
  draftVersion: 1,
  linhas: [{ sku: "arroz-5kg", qty: 2 }],
  entregaModo: "levantamento" as const,
};

const PEDIDO: PedidoDeCriacao = {
  rascunho: RASCUNHO,
  totalEsperadoMinor: BigInt(PRECO * 2),
};

/** As partes da intenção deste rascunho, para derivar as chaves à mão. */
const PARTES = {
  tenantId: TENANT,
  contactId: CONTACTO,
  draftId: RASCUNHO.draftId,
  draftVersion: RASCUNHO.draftVersion,
};

/** Uma linha de `offer_terms` publicada, com preço fixo válido. */
function termos(campos: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    sku: "arroz-5kg",
    nome: "Arroz 5 kg",
    preco_tipo: "fixo",
    preco_minor: PRECO,
    currency: "AOA",
    preco_valido_ate: null,
    stock_modo: "garantido",
    estado: "publicado",
    categoria_restrita: null,
    ...campos,
  };
}

/** Um recibo de `order_intents`, na forma que a loja guarda. */
interface ReciboNaLoja {
  intent_key: string;
  draft_hash: Buffer;
  estado: "em_curso" | "concluida" | "falhada";
  order_id: string | null;
  criado_at: Date;
}

/** O que se pode guionar. O que **não** se guiona é o recibo: a loja tem-no. */
interface Guiao {
  readonly termos?: Record<string, unknown>[];
  readonly cotacao?: Record<string, unknown>[];
  readonly porPagar?: Record<string, unknown>[];
  /** O tecto do tenant, como a `platform.ten_tecto` o devolve. */
  readonly tecto?: number | null;
  /** O que a `por_entregar_cabe` responde a ler e, com a loja trancada, a gravar (KAM-676). Sem ele, a regra está desligada. */
  /** A plataforma e a loja aceitam também pagar no balcão. */
  readonly numerario?: boolean;
  readonly cabePorEntregar?: readonly [string, string];
  /** O tecto do nível de confiança da loja (KAM-439). `null`: uma loja sem nível. */
  readonly confianca?: bigint | null;
  /** Recibos já na loja antes da chamada. */
  readonly recibos?: readonly ReciboNaLoja[];
  /** Encomendas já na loja, por `intent_key`. */
  readonly encomendas?: readonly { intentKey: string; numero: string }[];
  readonly anel?: [string, string | null];
  /**
   * O disponível por SKU (KAM-279). Ausente: cem. `null`: a oferta sem
   * quantidade declarada, que o `SQL_RESERVAR` só aceita fora do `garantido`.
   */
  readonly stock?: Readonly<Record<string, number | null>>;
  /**
   * As zonas activas em cada leitura, por ordem; a última repete-se (KAM-396). `"prazo"`
   * é a base a cortar a instrução. Presente: a montagem liga as zonas.
   */
  readonly zonas?: readonly (readonly Record<string, unknown>[] | "prazo")[];
  /** O mesmo, dos pontos de levantamento (KAM-397). */
  readonly pontos?: readonly (readonly Record<string, unknown>[] | "prazo")[];
  /** A conta manual da loja em cada leitura (KAM-400): existe ou não. A última repete-se. */
  readonly contaManual?: readonly boolean[];
  /** O prazo para pagar que a loja escolheu, em minutos (KAM-398). Presente: a montagem liga-o. */
  readonly prazo?: number;
  /** O `reservarNaCriacao` da montagem. Ausente: ligado. */
  readonly reservar?: boolean;
}

interface Observado {
  readonly consultas: string[];
  /** O que se perguntou à `por_entregar_cabe`: total, encomenda, cliente e tranca. */
  readonly conferidas: (readonly unknown[])[];
  readonly inseridas: Record<string, unknown>[];
  readonly emitidos: string[];
  readonly dormidas: number[];
  transaccoes: number;
  /** Quanto o relógio injectado já andou, em milissegundos. */
  avanco: number;
  /** A loja, para o teste inspeccionar o que ficou escrito. */
  readonly intents: Map<string, ReciboNaLoja>;
  readonly orders: Map<string, Record<string, unknown>>;
  readonly porIntent: Map<string, string>;
  /** O disponível por SKU, e as reservas escritas (KAM-279). */
  readonly stock: Map<string, number | null>;
  readonly reservas: Record<string, unknown>[];
  readonly avisos: string[];
  leiturasDeZonas: number;
  leiturasDePontos: number;
  leiturasDeContas: number;
}

const BASE_DO_RELOGIO = new Date("2026-11-04T10:00:00.000Z").getTime();

/**
 * A montagem falsa, com a loja por trás. Ver a nota do módulo.
 *
 * Cada `abrir` conta uma transacção, e é por essa contagem que se mede que a
 * *saga* é de **duas** e não de uma — a propriedade de desenho que torna o
 * `em_curso` observável.
 */
function montar(guiao: Guiao = {}): { m: MontagemDaCriacao; o: Observado } {
  const o: Observado = {
    consultas: [],
    conferidas: [],
    inseridas: [],
    emitidos: [],
    dormidas: [],
    transaccoes: 0,
    avanco: 0,
    intents: new Map(),
    orders: new Map(),
    porIntent: new Map(),
    stock: new Map(Object.entries(guiao.stock ?? {})),
    reservas: [],
    avisos: [],
    leiturasDeZonas: 0,
    leiturasDePontos: 0,
    leiturasDeContas: 0,
  };
  let n = 0;
  /** O que o `SAVEPOINT com_criacao` guardou, para o `ROLLBACK TO` repor. */
  let marca: {
    orders: Map<string, Record<string, unknown>>;
    porIntent: Map<string, string>;
    stock: Map<string, number | null>;
    reservas: number;
    emitidos: number;
  } | null = null;

  for (const recibo of guiao.recibos ?? []) {
    o.intents.set(recibo.intent_key, { ...recibo });
  }
  for (const { intentKey: chave, numero } of guiao.encomendas ?? []) {
    const id = `11111111-0000-4000-8000-${String(++n).padStart(12, "0")}`;
    o.orders.set(id, {
      id,
      numero_publico: numero,
      estado: "criada",
      version: 1,
      total_minor: String(PRECO * 2),
      currency: "AOA",
      confirmacao_dono: "nao_aplicavel",
      contact_id: CONTACTO,
      origem: "pme",
      entrega_modo: "levantamento",
      expira_at: null,
      paga_at: null,
      paga_via: null,
      entregue_at: null,
      entrega_confirmada_por: null,
      lines_snapshot: [
        {
          sku: "arroz-5kg",
          nome: "Arroz 5 kg",
          qty: 2,
          preco_minor: PRECO,
          preco_tipo: "fixo",
          origem_preco: "offer_terms",
        },
      ],
    });
    o.porIntent.set(chave, id);
    const recibo = o.intents.get(chave);
    if (recibo !== undefined && recibo.estado === "concluida") {
      recibo.order_id = id;
    }
  }

  async function noTenant(
    sql: string,
    valores: readonly unknown[] = [],
  ): Promise<readonly Record<string, unknown>[]> {
    o.consultas.push(sql);
    if (sql === SQL_LER_INTENCAO) {
      const chaves = (valores[0] ?? []) as readonly string[];
      return chaves
        .map((c) => o.intents.get(c))
        .filter((r): r is ReciboNaLoja => r !== undefined)
        .sort((a, b) => b.criado_at.getTime() - a.criado_at.getTime())
        .map((r) => ({ tenant_id: TENANT, ...r }));
    }
    if (sql === SQL_TERMOS) return guiao.termos ?? [];
    if (sql === SQL_LIMITES_DA_CONFIANCA) {
      const tecto = guiao.confianca === undefined ? 10_000_000n : guiao.confianca;
      const limite = guiao.cabePorEntregar === undefined ? null : "25000000";
      return tecto === null ? [] : [{ tecto_pedido_minor: String(tecto), por_entregar_max_minor: limite }];
    }
    if (sql === SQL_COTACAO_VALIDA) return guiao.cotacao ?? [];
    if (sql === SQL_LER_DEFINICOES) {
      const pedidas = (valores[0] as string[]).filter((c) => c.startsWith("reserva.prazo_"));
      if (guiao.numerario === true && (valores[0] as string[]).includes("pagamento.numerario_loja")) {
        return (valores[0] as string[]).map((chave) => ({ chave, versao: 1, valor: true }));
      }
      return guiao.prazo === undefined ? [] : pedidas.map((chave) => ({ chave, versao: 1, valor: guiao.prazo }));
    }
    if (sql === SQL_CONTAS_DOS_MEIOS) {
      const leituras = guiao.contaManual ?? [];
      const ha = leituras[Math.min(o.leiturasDeContas++, leituras.length - 1)] === true;
      return ha ? [{ provider: "manual", estado: "ativo", com_instrucoes: true }] : [];
    }
    if (sql === SQL_ZONAS_ACTIVAS) {
      const leituras = guiao.zonas ?? [];
      const lida = leituras[Math.min(o.leiturasDeZonas++, leituras.length - 1)];
      if (lida === "prazo") throw Object.assign(new Error("canceling statement"), { code: "57014" });
      return lida ?? [];
    }
    if (sql === SQL_PONTOS_DO_CARRINHO || sql === SQL_PONTO_DA_ENCOMENDA) {
      const leituras = guiao.pontos ?? [];
      const lida = leituras[Math.min(o.leiturasDePontos++, leituras.length - 1)];
      if (lida === "prazo") throw Object.assign(new Error("canceling statement"), { code: "57014" });
      return (lida ?? []).filter((p) => sql === SQL_PONTOS_DO_CARRINHO || p["id"] === valores[0]);
    }
    if (sql === SQL_PEDIDO_POR_PAGAR) return guiao.porPagar ?? [];
    if (sql === SQL_LER) {
      const linha = o.orders.get(String(valores[0]));
      return linha === undefined ? [] : [linha];
    }
    if (sql === SQL_ENCOMENDA_DA_CHAVE) {
      const id = o.porIntent.get(String(valores[0]));
      const linha = id === undefined ? undefined : o.orders.get(id);
      return linha === undefined ? [] : [linha];
    }
    if (sql === SQL_CONCLUIR_INTENCAO) {
      // `WHERE … AND estado = 'em_curso'`, como a cadeia escreve.
      const recibo = o.intents.get(String(valores[0]));
      if (recibo === undefined || recibo.estado !== "em_curso") return [];
      recibo.estado = "concluida";
      recibo.order_id = String(valores[1]);
      return [{ intent_key: recibo.intent_key, estado: recibo.estado }];
    }
    if (sql === SQL_FALHAR_INTENCAO) {
      // `WHERE … AND estado = 'em_curso' AND criado_at < $3`.
      const recibo = o.intents.get(String(valores[0]));
      const limite = Date.parse(String(valores[1]));
      if (
        recibo === undefined ||
        recibo.estado !== "em_curso" ||
        recibo.criado_at.getTime() >= limite
      ) {
        return [];
      }
      recibo.estado = "falhada";
      return [{ intent_key: recibo.intent_key, criado_at: recibo.criado_at }];
    }
    if (sql === SQL_FALHAR_INTENCAO_SEM_STOCK) {
      // `WHERE … AND estado = 'em_curso'`, sem idade.
      const recibo = o.intents.get(String(valores[0]));
      if (recibo === undefined || recibo.estado !== "em_curso") return [];
      recibo.estado = "falhada";
      return [{ intent_key: recibo.intent_key }];
    }
    if (sql === SQL_RESERVAR) {
      // O predicado aritmético: `quantidade - reservada >= $3`, e o nulo só
      // fora do `garantido` (a loja só tem ofertas `garantido`).
      const sku = String(valores[0]);
      const qty = Number(valores[1]);
      // O nulo só passa fora do `garantido`, como o predicado do módulo.
      const modo = String(
        (guiao.termos ?? []).find((t) => t["sku"] === sku)?.["stock_modo"] ?? "garantido",
      );
      const disponivel = o.stock.has(sku) ? o.stock.get(sku) : 100;
      if (disponivel === null) {
        if (modo === "garantido") return [];
        return [{ sku, stock_modo: modo }];
      }
      if (disponivel === undefined || disponivel < qty) return [];
      o.stock.set(sku, disponivel - qty);
      return [{ sku, stock_modo: modo }];
    }
    if (sql === SQL_LER_OFERTA) {
      return (guiao.termos ?? []).filter((t) => t["sku"] === valores[0]);
    }
    if (sql === SQL_RETOMAR_INTENCAO) {
      // `WHERE … AND estado = 'falhada'`.
      const recibo = o.intents.get(String(valores[0]));
      if (recibo === undefined || recibo.estado !== "falhada") return [];
      recibo.estado = "em_curso";
      return [{ intent_key: recibo.intent_key, estado: recibo.estado }];
    }
    return [];
  }

  const abrir: AbrirTransaccao = async (trabalho) => {
    o.transaccoes += 1;
    const e: Encomendas = {
      ctx: {
        tenantId: TENANT,
        actor: { kind: "agente", id: "a-1" },
        traceId: "t-1",
      },
      repo: {
        tenantId: TENANT,
        noTenant,
        async inserirNoTenant(insercao) {
          o.inseridas.push({ tabela: insercao.tabela, ...insercao.valores });
          if (insercao.tabela === TABELA_DAS_RESERVAS) {
            const reserva = {
              id: `33333333-0000-4000-8000-${String(++n).padStart(12, "0")}`,
              ...insercao.valores,
              estado: "ativa",
              motivo: null,
              confirmada_at: null,
              version: 1,
            };
            o.reservas.push(reserva);
            return [reserva];
          }
          const chave = String(insercao.valores["intent_key"]);
          if (insercao.tabela === TABELA_DAS_INTENCOES) {
            // A chave primária `(tenant_id, intent_key)` mais o
            // `ON CONFLICT DO NOTHING`: zero linhas quando já existe.
            if (o.intents.has(chave)) return [];
            const recibo: ReciboNaLoja = {
              intent_key: chave,
              draft_hash: insercao.valores["draft_hash"] as Buffer,
              estado: "em_curso",
              order_id: null,
              criado_at: new Date(BASE_DO_RELOGIO + o.avanco),
            };
            o.intents.set(chave, recibo);
            return [{ tenant_id: TENANT, ...recibo }];
          }
          // O espelho: a `orders_mirror_intent_uq` levanta `23505`.
          if (o.porIntent.has(chave)) {
            throw Object.assign(
              new Error(
                "duplicate key value violates unique constraint " +
                  '"orders_mirror_intent_uq"',
              ),
              { code: "23505" },
            );
          }
          const id = `22222222-0000-4000-8000-${String(++n).padStart(12, "0")}`;
          const linha: Record<string, unknown> = {
            id,
            numero_publico: `K7H3Q${n}`,
            estado: "criada",
            version: 1,
            total_minor: String(insercao.valores["total_minor"]),
            currency: String(insercao.valores["currency"]),
            confirmacao_dono: String(insercao.valores["confirmacao_dono"]),
            contact_id: String(insercao.valores["contact_id"]),
            origem: String(insercao.valores["origem"]),
            entrega_modo: String(insercao.valores["entrega_modo"]),
            entrega_zona_id: insercao.valores["entrega_zona_id"],
            entrega_zona_nome: insercao.valores["entrega_zona_nome"],
            entrega_minor: insercao.valores["entrega_minor"],
            levantamento_ponto_id: insercao.valores["levantamento_ponto_id"],
            levantamento_ponto_nome: insercao.valores["levantamento_ponto_nome"],
            meio_pagamento: insercao.valores["meio_pagamento"],
            criado_at: new Date(BASE_DO_RELOGIO + o.avanco),
            expira_at: null,
            paga_at: null,
            paga_via: null,
            entregue_at: null,
            entrega_confirmada_por: null,
            lines_snapshot: JSON.parse(
              String(insercao.valores["lines_snapshot"]),
            ),
          };
          o.orders.set(id, linha);
          o.porIntent.set(chave, id);
          return [linha];
        },
      },
      emitir: {
        async query(sql: string, valores: readonly unknown[] = []) {
          o.consultas.push(sql);
          if (sql === SQL_TECTO) {
            return {
              rows: [
                { tecto: guiao.tecto === undefined ? 10_000_000 : guiao.tecto },
              ],
              rowCount: 1,
            };
          }
          if (sql === SQL_CABE_POR_ENTREGAR) {
            o.conferidas.push(valores);
            return { rows: [{ cabe: guiao.cabePorEntregar?.[valores[3] === true ? 1 : 0] }], rowCount: 1 };
          }
          if (sql === SQL_ABRIR_CRIACAO) {
            marca = {
              orders: new Map(o.orders),
              porIntent: new Map(o.porIntent),
              stock: new Map(o.stock),
              reservas: o.reservas.length,
              emitidos: o.emitidos.length,
            };
            return { rows: [], rowCount: 0 };
          }
          if (sql === SQL_DESFAZER_CRIACAO && marca !== null) {
            const m = marca;
            o.orders.clear();
            for (const [k, v] of m.orders) o.orders.set(k, v);
            o.porIntent.clear();
            for (const [k, v] of m.porIntent) o.porIntent.set(k, v);
            o.stock.clear();
            for (const [k, v] of m.stock) o.stock.set(k, v);
            o.reservas.length = m.reservas;
            o.emitidos.length = m.emitidos;
            return { rows: [], rowCount: 0 };
          }
          if (sql === SQL_FECHAR_CRIACAO) {
            marca = null;
            return { rows: [], rowCount: 0 };
          }
          if (sql === SQL_EMITIR) {
            o.emitidos.push(String(valores[0]));
            return {
              rows: [{ event_id: "11111111-2222-3333-4444-555555555555" }],
              rowCount: 1,
            };
          }
          return { rows: [], rowCount: 0 };
        },
      },
    };
    return await trabalho(e);
  };

  return {
    o,
    m: {
      abrir,
      anel: guiao.anel ?? ANEL,
      reservarNaCriacao: guiao.reservar ?? true,
      zonasDeEntrega: guiao.zonas !== undefined,
      avisoDaEntrega: (desfecho) => o.avisos.push(desfecho),
      pontosDeLevantamento: guiao.pontos !== undefined,
      avisoDoLevantamento: (desfecho) => o.avisos.push(desfecho),
      meiosOferecidos: guiao.contaManual === undefined ? [] : ["transferencia", "multicaixa_express", ...(guiao.numerario === true ? ["numerario_loja" as const] : [])],
      avisoDoMeio: (desfecho) => o.avisos.push(desfecho),
      prazoDaLoja: guiao.prazo !== undefined,
      // O relógio anda com o `dormir`: a saída do laço de espera compara o
      // relógio com um limite, e com um relógio **fixo** ela nunca acontece —
      // medido, pendurou a suite inteira do COM.
      agora: () => new Date(BASE_DO_RELOGIO + o.avanco),
      async dormir(ms) {
        o.avanco += ms;
        o.dormidas.push(ms);
      },
    },
  };
}

/**
 * Um resultado como texto, para a mensagem de uma asserção que falha.
 *
 * **Não é `JSON.stringify`**, e a razão é por execução: o `totalMinor` é
 * `bigint` e o `JSON.stringify` **lança** `TypeError` sobre um — e a mensagem
 * avalia-se antes da asserção, pelo que nove casos falharam com o erro do
 * serializador em vez do que mediam. É a mesma armadilha que o
 * `emInteiroSeguro` do `eventos.ts` existe para fechar no payload.
 */
function comoTexto(r: unknown): string {
  return JSON.stringify(r, (_chave, valor) =>
    typeof valor === "bigint" ? `${valor}n` : valor,
  );
}

/** Os números públicos das encomendas da loja. É a asserção mais repetida. */
function encomendas(o: Observado): string[] {
  return [...o.orders.values()].map((l) => String(l["numero_publico"])).sort();
}

/** Um recibo na loja, pronto a pôr no guião. */
function recibo(
  chave: string,
  estado: ReciboNaLoja["estado"],
  minutosAtras = 0,
  hash: Buffer = draftHash(RASCUNHO),
): ReciboNaLoja {
  return {
    intent_key: chave,
    draft_hash: hash,
    estado,
    order_id: null,
    criado_at: new Date(BASE_DO_RELOGIO - minutosAtras * 60_000),
  };
}

// --------------------------------------------------- o caminho que cria

test("a saga corre em duas transacções e escreve o recibo antes do espelho", async () => {
  // **A propriedade de desenho do critério 5.** Com uma transacção só, o
  // `order_intents` nunca ficava `em_curso` e a retoma dos dois minutos
  // guardava um estado inalcançável.
  const { m, o } = montar({ termos: [termos()] });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok");
  if (r.tipo !== "ok") return;
  assert.equal(r.valor.repeticao, false);
  assert.equal(r.valor.totalMinor, BigInt(PRECO * 2));
  assert.equal(r.valor.confirmacaoDono, "nao_aplicavel");
  assert.ok(o.transaccoes >= 2, `transacções: ${o.transaccoes}`);
  assert.deepEqual(
    o.inseridas.map((i) => i["tabela"]),
    [TABELA_DAS_INTENCOES, TABELA_DO_ESPELHO, TABELA_DAS_RESERVAS],
  );
  const guardado = o.intents.get(intentKey(ACTUAL, PARTES));
  assert.equal(guardado?.estado, "concluida");
  assert.equal(guardado?.order_id, r.valor.orderId);
});

test("o recibo entra na tabela qualificada pelo esquema", async () => {
  // Nada neste repositório põe o `search_path`, e o `inserir` do repo-base
  // **constrói** o `INSERT` com o nome que a constante dá: sem o `platform.`, a
  // instrução morria em `42P01` no primeiro chamador real. Achado da revisão
  // adversarial.
  assert.equal(TABELA_DAS_INTENCOES, "platform.order_intents");
  const vistas: string[] = [];
  const r = repoBase(
    {
      async query(sql: string) {
        vistas.push(sql);
        return { rows: [] as Record<string, unknown>[] };
      },
    },
    TENANT,
  );
  await r.inserirNoTenant({
    tabela: TABELA_DAS_INTENCOES,
    valores: { intent_key: "X", draft_hash: Buffer.alloc(32) },
  });
  assert.match(String(vistas[0]), /INSERT INTO platform\.order_intents/);
});

test("o draft_hash do recibo é o do rascunho que se encomendou", async () => {
  // **O achado que bloqueava.** A primeira versão passava as linhas duas vezes —
  // o `rascunho.linhas`, de onde saía o *hash*, e um `itens[]` separado, de onde
  // saíam os preços — e nada confrontava os dois: uma encomenda de 5 unidades
  // ficava com o *hash* de 2, e o toque seguinte recebia-a como repetição.
  // Agora há uma fonte, e este caso afirma-o.
  const { m, o } = montar({ termos: [termos()] });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok");
  if (r.tipo !== "ok") return;
  assert.equal(
    o.intents.get(intentKey(ACTUAL, PARTES))?.draft_hash.toString("hex"),
    draftHash(RASCUNHO).toString("hex"),
  );
  assert.deepEqual(
    r.valor.linhas.map((l) => `${l.sku}x${l.qty}`),
    ["arroz-5kgx2"],
  );
});

test("uma linha confirmar_dono nasce `criada` com `pendente`, no próprio INSERT", async () => {
  // Critério 7: num `UPDATE` a seguir havia um instante em que a encomenda
  // estava `criada` com `nao_aplicavel`, e quem a lesse nesse instante
  // concluía que podia emitir referência.
  const { m, o } = montar({ termos: [termos({ stock_modo: "confirmar_dono" })] });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok");
  if (r.tipo !== "ok") return;
  assert.equal(r.valor.confirmacaoDono, "pendente");
  assert.equal(r.valor.estado, "criada");
  const mirror = o.inseridas.find((i) => i["tabela"] === TABELA_DO_ESPELHO);
  assert.equal(String(mirror?.["confirmacao_dono"]), "pendente");
});

test("o createOrder emite `order.created` e nada de pagamento", async () => {
  // A caixa de DoD «pagamento só por evento»: nenhuma via desta função escreve
  // estado de pagamento, e o único evento que sai é o do nascimento.
  const { m, o } = montar({ termos: [termos()] });
  await createOrder(m, PEDIDO);
  assert.deepEqual(o.emitidos, ["order.created"]);
  const mirror = o.inseridas.find((i) => i["tabela"] === TABELA_DO_ESPELHO);
  assert.equal("estado" in (mirror ?? {}), false, "o INSERT não passa estado");
  assert.equal("paga_via" in (mirror ?? {}), false);
});

// ----------------------------------------- as três recusas do critério 6

/**
 * O que **toda** a recusa tem de cumprir: não cria, não emite, e **não deixa
 * recibo**.
 *
 * A terceira é a que a revisão adversarial apanhou. O `comTenant` confirma
 * quando o trabalho devolve um valor e só desfaz num `throw`, pelo que uma
 * recusa depois do `INSERT` **confirmava** um recibo `em_curso` — e o cliente
 * que aceitasse o preço novo voltava com a mesma chave, encontrava o recibo
 * recente, esperava três segundos e recebia `UPSTREAM_TIMEOUT`. O caminho do
 * critério 6 ficava fechado dois minutos depois de uma recusa legítima.
 */
function recusouSemRasto(o: Observado, onde: string): void {
  assert.deepEqual(encomendas(o), [], `${onde}: criou encomenda`);
  assert.deepEqual(o.emitidos, [], `${onde}: emitiu evento`);
  assert.equal(o.intents.size, 0, `${onde}: deixou recibo`);
  assert.deepEqual(o.inseridas, [], `${onde}: escreveu`);
}

test("o preço que mudou devolve PRICE_CHANGED e não deixa rasto nenhum", async () => {
  const { m, o } = montar({ termos: [termos({ preco_minor: PRECO + 1 })] });
  assert.deepEqual(await createOrder(m, PEDIDO), {
    tipo: "erro",
    erro: "PRICE_CHANGED",
  });
  recusouSemRasto(o, "PRICE_CHANGED");
});

test("depois de um PRICE_CHANGED, aceitar o preço novo cria à primeira", async () => {
  // **A consequência que a ordem errada tinha**, medida do lado de quem compra:
  // o cliente vê o preço novo, aceita, e volta com a **mesma** `intent_key` e o
  // **mesmo** `draft_hash` — porque nem a chave nem as linhas do rascunho
  // mudaram. Com o recibo confirmado pela recusa anterior, isto dava
  // `UPSTREAM_TIMEOUT` durante dois minutos.
  const { m, o } = montar({ termos: [termos({ preco_minor: PRECO + 1 })] });
  assert.deepEqual(await createOrder(m, PEDIDO), {
    tipo: "erro",
    erro: "PRICE_CHANGED",
  });
  const r = await createOrder(m, {
    ...PEDIDO,
    totalEsperadoMinor: BigInt((PRECO + 1) * 2),
  });
  assert.equal(r.tipo, "ok", comoTexto(r));
  if (r.tipo !== "ok") return;
  assert.equal(r.valor.repeticao, false);
  assert.equal(encomendas(o).length, 1);
});

test("a autoridade de stock a recusar devolve OUT_OF_STOCK sem rasto", async () => {
  // **A passagem do código está medida; a fonte falta** — ver a
  // `AutoridadeDeStock`. A `offer_terms` não tem coluna de quantidade e o
  // Registo não existe em `infra/compose/`: o credor é o KAM-045.
  const { m, o } = montar({ termos: [termos()] });
  assert.deepEqual(
    await createOrder({ ...m, stockDisponivel: async () => false }, PEDIDO),
    { tipo: "erro", erro: "OUT_OF_STOCK" },
  );
  recusouSemRasto(o, "OUT_OF_STOCK");
});

test("sem autoridade de stock não se recusa, e isso é consciente", async () => {
  // Recusar tudo por não haver autoridade fechava o caminho da encomenda em
  // toda a Fase 0. O que protege o cliente entretanto é o `stock_modo`.
  const { m } = montar({ termos: [termos()] });
  assert.equal((await createOrder(m, PEDIDO)).tipo, "ok");
});

// ------------------------------- KAM-279: a reserva nasce com a encomenda

test("a encomenda nasce com a reserva das suas linhas, provisória, na mesma transacção", async () => {
  // 2A do KAM-277: o COM reserva na transacção que cria a encomenda. A reserva
  // é a da linha pedida, com o `line_no` do `lines_snapshot` e sem prazo fixado
  // (o `payment.reference_issued` é que o fixa).
  const { m, o } = montar({ termos: [termos()], stock: { "arroz-5kg": 5 } });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok", comoTexto(r));
  if (r.tipo !== "ok") return;
  assert.equal(o.reservas.length, 1);
  assert.equal(o.reservas[0]?.["order_id"], r.valor.orderId);
  assert.equal(o.reservas[0]?.["line_no"], 0);
  assert.equal(o.reservas[0]?.["qty"], 2);
  assert.equal(o.reservas[0]?.["confirmada_at"], null);
  assert.equal(o.stock.get("arroz-5kg"), 3);
  // O *savepoint* abre antes do espelho e fecha depois da reserva, e o recibo
  // só fecha depois disso.
  const abre = o.consultas.indexOf(SQL_ABRIR_CRIACAO);
  const fecha = o.consultas.indexOf(SQL_FECHAR_CRIACAO);
  const conclui = o.consultas.indexOf(SQL_CONCLUIR_INTENCAO);
  assert.ok(abre >= 0 && abre < fecha && fecha < conclui, "ordem do savepoint");
  assert.equal(o.consultas.includes(SQL_DESFAZER_CRIACAO), false);
});

test("sem stock suficiente não há encomenda: OUT_OF_STOCK, nada emitido e o recibo falhada", async () => {
  // 3A do KAM-277. O recibo fecha `falhada` na mesma transacção, e não fica
  // `em_curso`: senão o cliente que repete esperava dois minutos.
  const { m, o } = montar({ termos: [termos()], stock: { "arroz-5kg": 1 } });
  assert.deepEqual(await createOrder(m, PEDIDO), {
    tipo: "erro",
    erro: "OUT_OF_STOCK",
  });
  assert.deepEqual(encomendas(o), []);
  assert.deepEqual(o.emitidos, [], "o order.created desfez-se com o savepoint");
  assert.equal(o.reservas.length, 0);
  assert.equal(o.stock.get("arroz-5kg"), 1);
  assert.equal(o.intents.get(intentKey(ACTUAL, PARTES))?.estado, "falhada");
});

test("depois de um OUT_OF_STOCK, com stock reposto, a mesma intenção cria à primeira", async () => {
  // O recibo `falhada` retoma-se pelo `UPDATE` condicional, sem espera.
  const { m, o } = montar({ termos: [termos()], stock: { "arroz-5kg": 1 } });
  assert.equal((await createOrder(m, PEDIDO)).tipo, "erro");
  o.stock.set("arroz-5kg", 2);
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok", comoTexto(r));
  assert.deepEqual(o.dormidas, [], "não esperou pelo em_curso");
  assert.equal(encomendas(o).length, 1);
  assert.equal(o.stock.get("arroz-5kg"), 0);
});

test("uma oferta garantido sem quantidade declarada não se encomenda: OUT_OF_STOCK", async () => {
  // A 3A inclui-a: o `SQL_RESERVAR` recusa o nulo no `garantido`, e a encomenda
  // que antes nascia sem reserva já não nasce.
  const { m, o } = montar({ termos: [termos()], stock: { "arroz-5kg": null } });
  assert.deepEqual(await createOrder(m, PEDIDO), {
    tipo: "erro",
    erro: "OUT_OF_STOCK",
  });
  assert.deepEqual(encomendas(o), []);
  assert.deepEqual(o.emitidos, []);
});

test("um indicativo sem quantidade reserva sem limite e a encomenda nasce", async () => {
  // O par do caso acima: o nulo recusa só no `garantido`. Com o duplo a recusar
  // qualquer nulo, o ensaio do `garantido` passava com o predicado errado.
  const { m, o } = montar({
    termos: [termos({ stock_modo: "indicativo" })],
    stock: { "arroz-5kg": null },
  });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok", comoTexto(r));
  assert.equal(o.reservas.length, 1);
});

test("a encomenda que espera pelo dono não reserva (critério 7 do KAM-046, 8A do KAM-277)", async () => {
  const { m, o } = montar({
    termos: [termos({ stock_modo: "confirmar_dono" })],
    stock: { "arroz-5kg": 0 },
  });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok", comoTexto(r));
  assert.equal(o.reservas.length, 0);
  assert.equal(o.consultas.includes(SQL_RESERVAR), false);
});

test("com a bandeira desligada (prod) não se reserva: a encomenda nasce como antes do KAM-279", async () => {
  const { m, o } = montar({ termos: [termos()], stock: { "arroz-5kg": 0 }, reservar: false });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok", comoTexto(r));
  assert.equal(o.reservas.length, 0);
  assert.equal(o.consultas.includes(SQL_RESERVAR), false);
});

test("repetir a mesma intenção devolve a encomenda e não reserva outra vez", async () => {
  // O disponível desce uma vez por encomenda: a repetição é o recibo
  // `concluida`, que não passa pela T2.
  const { m, o } = montar({ termos: [termos()], stock: { "arroz-5kg": 5 } });
  const a = await createOrder(m, PEDIDO);
  const b = await createOrder(m, PEDIDO);
  assert.equal(a.tipo, "ok");
  assert.equal(b.tipo === "ok" && b.valor.repeticao, true);
  assert.equal(o.reservas.length, 1);
  assert.equal(o.stock.get("arroz-5kg"), 3);
});

test("duas encomendas pela última unidade: uma nasce, a outra é OUT_OF_STOCK", async () => {
  // A concorrência real (o `UPDATE` com o predicado aritmético a serializar)
  // mede-se contra PostgreSQL; aqui mede-se o que a saga faz com a resposta.
  const { m, o } = montar({ termos: [termos()], stock: { "arroz-5kg": 2 } });
  const outro = { ...RASCUNHO, draftId: "e".repeat(64) };
  const a = await createOrder(m, PEDIDO);
  const b = await createOrder(m, { ...PEDIDO, rascunho: outro });
  assert.equal(a.tipo, "ok");
  assert.deepEqual(b, { tipo: "erro", erro: "OUT_OF_STOCK" });
  assert.equal(encomendas(o).length, 1);
  assert.deepEqual(o.emitidos, ["order.created"]);
});

test("o total acima do tecto do tenant devolve LIMIT_EXCEEDED sem rasto", async () => {
  const { m, o } = montar({ termos: [termos()], tecto: PRECO });
  assert.deepEqual(await createOrder(m, PEDIDO), {
    tipo: "erro",
    erro: "LIMIT_EXCEEDED",
  });
  recusouSemRasto(o, "LIMIT_EXCEEDED");
});

test("sem tecto declarado recusa-se: «sem tecto» não quer dizer «sem limite»", async () => {
  // O critério 2 do KAM-009. A `ten_tecto` devolve `NULL` quando nenhum módulo
  // activo declara a chave, e `null` nega.
  const { m, o } = montar({ termos: [termos()], tecto: null });
  assert.deepEqual(await createOrder(m, PEDIDO), {
    tipo: "erro",
    erro: "LIMIT_EXCEEDED",
  });
  recusouSemRasto(o, "sem tecto");
});

test("KAM-439: a criação mede também o nível de confiança, e vale o menor dos dois", async () => {
  const limite = PRECO * 2;
  for (const [tecto, confianca, cabe] of [
    [limite, BigInt(limite), true],
    [limite, BigInt(limite) - 1n, false],
    [limite - 1, BigInt(limite), false],
    [limite, null, false],
  ] as const) {
    const { m, o } = montar({ termos: [termos()], tecto, confianca });
    const r = await createOrder(m, PEDIDO);
    if (cabe) assert.equal(r.tipo, "ok");
    else {
      assert.deepEqual(r, { tipo: "erro", erro: "LIMIT_EXCEEDED" });
      recusouSemRasto(o, "LIMIT_EXCEEDED");
    }
  }
});

test("um item sob_consulta sem cotação recusa sem rasto", async () => {
  const { m, o } = montar({
    termos: [termos({ preco_tipo: "sob_consulta", preco_minor: null })],
  });
  assert.deepEqual(await createOrder(m, PEDIDO), {
    tipo: "erro",
    erro: "VALIDATION_ERROR",
  });
  recusouSemRasto(o, "sob_consulta");
});

// ------------------------------------------------------------- o cart_id

test("o cart_id correcto passa, e é o caso positivo que faltava", async () => {
  // A revisão adversarial notou que só havia o caso negativo: nenhum provava
  // que o `cart_id` **certo** passa. É o tipo de caso que o `repo-base` desta
  // casa registra como o que encontra os defeitos.
  const { m, o } = montar({ termos: [termos()] });
  const r = await createOrder(m, { ...PEDIDO, cartId: cartId(ACTUAL, PARTES) });
  assert.equal(r.tipo, "ok", comoTexto(r));
  assert.equal(encomendas(o).length, 1);
});

test("um cart_id da versão anterior do segredo continua a valer", async () => {
  // O `cartIdValido` conhece as **duas** versões do anel. A primeira versão
  // comparava com `!==` contra `anel[0]` e recusava um `cart_id` emitido antes
  // de uma rotação — e a caixa 5 do DoD afirmava o contrário do que o código
  // fazia.
  const { m, o } = montar({ termos: [termos()], anel: ANEL_RODADO });
  const r = await createOrder(m, {
    ...PEDIDO,
    cartId: cartId(ANTERIOR, PARTES),
  });
  assert.equal(r.tipo, "ok", comoTexto(r));
  assert.equal(encomendas(o).length, 1);
});

test("um cart_id que não se re-deriva é VALIDATION_ERROR sem rasto (ISO-57..60)", async () => {
  const { m, o } = montar({ termos: [termos()] });
  assert.deepEqual(
    await createOrder(m, { ...PEDIDO, cartId: "ZZZZZZZZZZZZZZZZZZZZZZZZZZ" }),
    { tipo: "erro", erro: "VALIDATION_ERROR" },
  );
  recusouSemRasto(o, "cart_id forjado");
});

test("o cart_id de outro contacto não serve a este", async () => {
  const outro = "8d2e6f4b-3c50-4b7d-9e1f-2a3b4c5d6e7f";
  const { m, o } = montar({ termos: [termos()] });
  assert.deepEqual(
    await createOrder(m, {
      ...PEDIDO,
      cartId: cartId(ACTUAL, { ...PARTES, contactId: outro }),
    }),
    { tipo: "erro", erro: "VALIDATION_ERROR" },
  );
  recusouSemRasto(o, "cart_id de outro contacto");
});

// -------------------------------------- os quatro casos de um recibo que existe

test("o mesmo draft_hash com recibo `concluida` devolve a mesma encomenda", async () => {
  // Critério 3, «e a mesma resposta». O `repeticao: true` é o que distingue a
  // repetição de uma criação, e é ele que a tool traduz em `idempotent_replay`.
  const chave = intentKey(ACTUAL, PARTES);
  const { m, o } = montar({
    termos: [termos()],
    recibos: [recibo(chave, "concluida")],
    encomendas: [{ intentKey: chave, numero: "ANTIGA" }],
  });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok", comoTexto(r));
  if (r.tipo !== "ok") return;
  assert.equal(r.valor.repeticao, true);
  assert.equal(r.valor.numeroPublico, "ANTIGA");
  assert.deepEqual(encomendas(o), ["ANTIGA"], "uma repetição não cria");
  assert.deepEqual(o.emitidos, []);
});

test("o mesmo intent_key com draft_hash diferente dá INTENT_REUSED_WITH_DIFFERENT_CONTENT", async () => {
  const { m, o } = montar({
    termos: [termos()],
    recibos: [
      recibo(intentKey(ACTUAL, PARTES), "em_curso", 0, Buffer.alloc(32, 9)),
    ],
  });
  assert.deepEqual(await createOrder(m, PEDIDO), {
    tipo: "erro",
    erro: "INTENT_REUSED_WITH_DIFFERENT_CONTENT",
  });
  assert.deepEqual(encomendas(o), []);
});

test("um `em_curso` recente espera e devolve a encomenda quando o recibo fecha", async () => {
  // Critério 5, terceira metade: «`em_curso` concorrente aguarda ≤ 3 s e
  // devolve a mesma resposta». O recibo fecha a meio da espera, como fecharia
  // se a saga vencedora confirmasse a fase 2.
  const chave = intentKey(ACTUAL, PARTES);
  const { m, o } = montar({
    termos: [termos()],
    recibos: [recibo(chave, "em_curso")],
    encomendas: [{ intentKey: chave, numero: "DOUTRA" }],
  });
  const dormirOriginal = m.dormir as (ms: number) => Promise<void>;
  let voltas = 0;
  const comFecho: MontagemDaCriacao = {
    ...m,
    async dormir(ms) {
      await dormirOriginal(ms);
      if (++voltas === 2) {
        const guardado = o.intents.get(chave) as ReciboNaLoja;
        guardado.estado = "concluida";
        guardado.order_id = o.porIntent.get(chave) as string;
      }
    },
  };
  const r = await createOrder(comFecho, PEDIDO);
  assert.equal(r.tipo, "ok", comoTexto(r));
  if (r.tipo !== "ok") return;
  assert.equal(r.valor.numeroPublico, "DOUTRA");
  assert.equal(r.valor.repeticao, true);
  assert.ok(o.dormidas.length >= 2, `dormidas: ${o.dormidas.length}`);
  assert.deepEqual(encomendas(o), ["DOUTRA"], "esperou, e não criou");
});

test("a espera esgotada devolve UPSTREAM_TIMEOUT sem criar nada", async () => {
  // Criar uma segunda encomenda porque a primeira demora era duplicar
  // exactamente o que esta chave existe para impedir.
  const { m, o } = montar({
    termos: [termos()],
    recibos: [recibo(intentKey(ACTUAL, PARTES), "em_curso")],
  });
  assert.deepEqual(await createOrder(m, PEDIDO), {
    tipo: "erro",
    erro: "UPSTREAM_TIMEOUT",
  });
  assert.ok(
    o.avanco >= TECTO_DE_ESPERA_MS,
    `o tecto é ${TECTO_DE_ESPERA_MS} ms e esperou ${o.avanco}`,
  );
  assert.deepEqual(encomendas(o), []);
});

test("um `em_curso` de mais de dois minutos falha-se e retoma-se, e a saga segue", async () => {
  const { m, o } = montar({
    termos: [termos()],
    recibos: [recibo(intentKey(ACTUAL, PARTES), "em_curso", 3)],
  });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok", comoTexto(r));
  if (r.tipo !== "ok") return;
  assert.equal(r.valor.repeticao, false);
  // **As duas instruções, por esta ordem:** `em_curso` → `falhada` → `em_curso`.
  assert.deepEqual(
    o.consultas.filter(
      (s) => s === SQL_FALHAR_INTENCAO || s === SQL_RETOMAR_INTENCAO,
    ),
    [SQL_FALHAR_INTENCAO, SQL_RETOMAR_INTENCAO],
  );
  assert.equal(encomendas(o).length, 1);
});

test("um recibo `falhada` retoma-se sem passar pelo SQL_FALHAR", async () => {
  const { m, o } = montar({
    termos: [termos()],
    recibos: [recibo(intentKey(ACTUAL, PARTES), "falhada")],
  });
  assert.equal((await createOrder(m, PEDIDO)).tipo, "ok");
  assert.equal(o.consultas.includes(SQL_FALHAR_INTENCAO), false);
  assert.ok(o.consultas.includes(SQL_RETOMAR_INTENCAO));
  assert.equal(encomendas(o).length, 1);
});

test("o 23505 da unicidade do espelho devolve a encomenda que já existe", async () => {
  // **A segunda barreira a chegar como resposta e não como avaria.** Duas sagas
  // podem correr para a mesma chave — o `criado_at` não se reescreve, pelo que um
  // recibo retomado continua a parecer velho —, e quem as separa é a
  // `orders_mirror_intent_uq`. Sem o `catch`, ela chegava como excepção: numa
  // operação de classe `money`, um 500 em vez da encomenda que existe. Achado da
  // revisão adversarial.
  const chave = intentKey(ACTUAL, PARTES);
  const { m, o } = montar({
    termos: [termos()],
    // O recibo está `falhada` (logo esta saga retoma-o e segue) **e** a chave já
    // tem encomenda: é o estado que uma corrida perdida vê.
    recibos: [recibo(chave, "falhada")],
    encomendas: [{ intentKey: chave, numero: "DOVENCEDOR" }],
  });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok", comoTexto(r));
  if (r.tipo !== "ok") return;
  assert.equal(r.valor.numeroPublico, "DOVENCEDOR");
  assert.equal(r.valor.repeticao, true);
  assert.deepEqual(encomendas(o), ["DOVENCEDOR"], "uma, e não duas");
});

// -------------------------------------------------------- o anel, na saga

test("com o anel rodado, um recibo sob a versão anterior não cria segunda encomenda", async () => {
  // **O segundo achado que bloqueava.** O `ON CONFLICT` desempata pela chave
  // **actual**: um recibo derivado com a versão anterior não gerava conflito
  // nenhum, a saga ganhava, e nascia uma segunda encomenda para o mesmo
  // rascunho — a unicidade da revisão `0030` não junta o que a derivação
  // separou. Medido: duas linhas em `orders_mirror`, com a propriedade contrária
  // escrita no §3.44 e no inventário de segredos.
  const antiga = intentKey(ANTERIOR, PARTES);
  const { m, o } = montar({
    termos: [termos()],
    anel: ANEL_RODADO,
    recibos: [recibo(antiga, "concluida")],
    encomendas: [{ intentKey: antiga, numero: "ANTESDAROTACAO" }],
  });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok", comoTexto(r));
  if (r.tipo !== "ok") return;
  assert.equal(r.valor.repeticao, true);
  assert.equal(r.valor.numeroPublico, "ANTESDAROTACAO");
  assert.deepEqual(encomendas(o), ["ANTESDAROTACAO"], "uma, e não duas");
  assert.equal(chavesDoAnel(ANEL_RODADO, PARTES).length, 2);
  assert.notEqual(antiga, intentKey(ACTUAL, PARTES));
});

test("com o anel rodado e um recibo antigo abandonado, a encomenda nasce com a chave dele", async () => {
  // A chave operativa é a **do recibo** e não a actual: senão o espelho nascia
  // com uma `intent_key` que o recibo não conhece, e as duas barreiras do
  // Contexto deixavam de falar da mesma intenção.
  const antiga = intentKey(ANTERIOR, PARTES);
  const { m, o } = montar({
    termos: [termos()],
    anel: ANEL_RODADO,
    recibos: [recibo(antiga, "em_curso", 3)],
  });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok", comoTexto(r));
  const mirror = o.inseridas.find((i) => i["tabela"] === TABELA_DO_ESPELHO);
  assert.equal(String(mirror?.["intent_key"]), antiga);
  assert.equal(o.intents.get(antiga)?.estado, "concluida");
  // E nenhum recibo novo nasceu sob a chave actual.
  assert.equal(o.intents.has(intentKey(ACTUAL, PARTES)), false);
});

test("com uma versão só, uma criação nova paga uma leitura do recibo e não duas", async () => {
  // A do KAM-451, antes de revalidar. A do anel continua a ser só de quem tem anel, e a
  // que segue uma recusa só de quem é recusado.
  const { m, o } = montar({ termos: [termos()] });
  assert.equal((await createOrder(m, PEDIDO)).tipo, "ok");
  assert.equal(o.consultas.filter((s) => s === SQL_LER_INTENCAO).length, 1);
});

// ----------------------------------- a repetição de uma encomenda criada (KAM-451)

test("a primeira volta confirma enquanto a repetição mede o stock: devolve-se a encomenda", async () => {
  // A repetição leu «sem recibo», e a reserva que encontra é a da primeira volta. Só a
  // segunda leitura, depois da recusa, o apanha.
  const { m, o } = montar({ termos: [termos()], stock: { "arroz-5kg": 2 } });
  let primeira: Awaited<ReturnType<typeof createOrder>> | undefined;
  const r = await createOrder(
    {
      ...m,
      stockDisponivel: async () => {
        primeira = await createOrder(m, PEDIDO);
        return false;
      },
    },
    PEDIDO,
  );
  assert.ok(primeira?.tipo === "ok" && r.tipo === "ok", comoTexto([primeira, r]));
  assert.equal(r.valor.repeticao, true);
  assert.equal(r.valor.numeroPublico, primeira.valor.numeroPublico);
  assert.equal(encomendas(o).length, 1);
});

test("com a primeira volta a meio e o preço mudado espera-se, e não se diz PRICE_CHANGED", async () => {
  // Uma recusa aqui dava ao cliente um carrinho novo com a encomenda a nascer.
  const { m, o } = montar({
    termos: [termos({ preco_minor: PRECO + 1 })],
    recibos: [recibo(intentKey(ACTUAL, PARTES), "em_curso")],
  });
  assert.deepEqual(await createOrder(m, PEDIDO), {
    tipo: "erro",
    erro: "UPSTREAM_TIMEOUT",
  });
  assert.ok(o.avanco >= TECTO_DE_ESPERA_MS, `esperou ${o.avanco}`);
});

test("a repetição de uma encomenda criada não mede o stock nem relê o preço", async () => {
  const { m, o } = montar({ termos: [termos()] });
  assert.equal((await createOrder(m, PEDIDO)).tipo, "ok");
  o.consultas.length = 0;
  let medidas = 0;
  const r = await createOrder(
    { ...m, stockDisponivel: async () => (medidas += 1) > 0 },
    PEDIDO,
  );
  assert.equal(r.tipo === "ok" && r.valor.repeticao, true, comoTexto(r));
  assert.equal(medidas, 0);
  assert.equal(o.consultas.includes(SQL_TERMOS), false);
  assert.equal(o.consultas.includes(SQL_TECTO), false);
});

test("a primeira volta acaba sem stock durante a espera: a recusa é OUT_OF_STOCK, e já", async () => {
  // Outro cliente levou a última unidade. Esperar os três segundos dava «não sei», e o AGR
  // passava a conversa a uma pessoa por uma encomenda que não existe.
  const chave = intentKey(ACTUAL, PARTES);
  const { m, o } = montar({
    termos: [termos()],
    recibos: [recibo(chave, "em_curso")],
  });
  const dormir = m.dormir as (ms: number) => Promise<void>;
  const r = await createOrder(
    {
      ...m,
      stockDisponivel: async () => false,
      async dormir(ms) {
        await dormir(ms);
        (o.intents.get(chave) as ReciboNaLoja).estado = "falhada";
      },
    },
    PEDIDO,
  );
  assert.deepEqual(r, { tipo: "erro", erro: "OUT_OF_STOCK" });
  assert.equal(o.dormidas.length, 1);
});

test("um recibo abandonado com o preço mudado recusa-se, e não se retoma", async () => {
  const chave = intentKey(ACTUAL, PARTES);
  const { m, o } = montar({
    termos: [termos({ preco_minor: PRECO + 1 })],
    recibos: [recibo(chave, "em_curso", 3)],
  });
  assert.deepEqual(await createOrder(m, PEDIDO), {
    tipo: "erro",
    erro: "PRICE_CHANGED",
  });
  assert.equal(o.intents.get(chave)?.estado, "em_curso");
  assert.deepEqual(encomendas(o), []);
});

for (const estado of ["falhada", "em_curso"] as const) {
  test(`com o anel rodado, um recibo ${estado} recente não esconde a encomenda do antigo`, async () => {
    const antiga = intentKey(ANTERIOR, PARTES);
    const { m, o } = montar({
      termos: [termos()],
      anel: ANEL_RODADO,
      recibos: [
        recibo(intentKey(ACTUAL, PARTES), estado),
        recibo(antiga, "concluida", 5),
      ],
      encomendas: [{ intentKey: antiga, numero: "ANTESDAROTACAO" }],
    });
    const r = await createOrder(m, PEDIDO);
    assert.equal(r.tipo === "ok" && r.valor.numeroPublico, "ANTESDAROTACAO", comoTexto(r));
    assert.deepEqual(o.dormidas, []);
    assert.equal(encomendas(o).length, 1);
  });
}

// ------------------------------------------------ o facto do critério 8

test("a resposta inclui o pedido por pagar, e cria de qualquer forma", async () => {
  // **Nunca bloqueia em silêncio**, que é a segunda metade do critério: a
  // encomenda nasce **e** a resposta leva o facto para o agente perguntar.
  const { m, o } = montar({
    termos: [termos()],
    porPagar: [
      {
        id: "11111111-aaaa-4000-8000-000000000001",
        numero_publico: "K7H3Q9",
        estado: "aguarda_pagamento",
        total_minor: "250000",
        currency: "AOA",
        criado_at: new Date("2026-11-04T09:55:00.000Z"),
      },
    ],
  });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok");
  if (r.tipo !== "ok") return;
  assert.equal(r.valor.repeticao, false);
  assert.equal(encomendas(o).length, 1, "criou");
  assert.equal(r.valor.pedidoPorPagar?.numeroPublico, "K7H3Q9");
  assert.equal(r.valor.pedidoPorPagar?.estado, "aguarda_pagamento");
  assert.equal(r.valor.pedidoPorPagar?.totalMinor, 250_000n);
});

test("sem pedido anterior o facto é null, e não um objecto vazio", async () => {
  const { m } = montar({ termos: [termos()] });
  const r = await createOrder(m, PEDIDO);
  assert.equal(r.tipo, "ok");
  if (r.tipo !== "ok") return;
  assert.equal(r.valor.pedidoPorPagar, null);
});

test("o facto lê-se antes de o recibo fechar", async () => {
  const { m, o } = montar({ termos: [termos()] });
  await createOrder(m, PEDIDO);
  const doFacto = o.consultas.indexOf(SQL_PEDIDO_POR_PAGAR);
  const doConcluir = o.consultas.indexOf(SQL_CONCLUIR_INTENCAO);
  assert.ok(doFacto >= 0, "a consulta do facto não correu");
  assert.ok(
    doFacto < doConcluir,
    "o facto tem de ser lido antes de o recibo fechar, senão aponta para a " +
      "encomenda que acabámos de criar",
  );
});

// ------------------------------------------- a fronteira da janela, à letra

test("as 14:04:59 e as 14:05:01 produzem uma encomenda, e a segunda repete", async () => {
  // **O critério 3 à letra**, e agora a depender da derivação: as duas chamadas
  // correm sobre a **mesma loja**, e o que faz a segunda encontrar o recibo da
  // primeira é a `intent_key` ser a mesma — a chave não tem tempo. Com a chave do
  // documento exploratório (`hash(msisdn + sku + janela_5min)`), que dá **duas**
  // chaves nesses dois instantes, este caso ficaria vermelho: duas encomendas.
  //
  // A primeira versão deste caso montava **dois** duplos independentes e
  // guionava a resposta da segunda; a revisão adversarial mostrou que ela
  // passaria igual com a chave antiga.
  const { m, o } = montar({ termos: [termos()] });
  const as0459 = new Date("2026-11-04T14:04:59.000Z").getTime();
  const as0501 = new Date("2026-11-04T14:05:01.000Z").getTime();

  const r1 = await createOrder({ ...m, agora: () => new Date(as0459) }, PEDIDO);
  assert.equal(r1.tipo, "ok");
  if (r1.tipo !== "ok") return;
  assert.equal(r1.valor.repeticao, false);

  const r2 = await createOrder({ ...m, agora: () => new Date(as0501) }, PEDIDO);
  assert.equal(r2.tipo, "ok");
  if (r2.tipo !== "ok") return;
  assert.equal(r2.valor.repeticao, true);
  assert.equal(r2.valor.orderId, r1.valor.orderId);
  assert.equal(encomendas(o).length, 1, "uma encomenda e não duas");
});

test("um draft_id novo, no mesmo instante, cria encomenda nova", async () => {
  // A recíproca, e o critério 4: o que separa duas encomendas é o rascunho, não
  // o relógio. Sem este caso ao lado do anterior, «a chave não tem tempo» ficava
  // indistinguível de «a chave é sempre a mesma».
  const { m, o } = montar({ termos: [termos()] });
  assert.equal((await createOrder(m, PEDIDO)).tipo, "ok");
  const segundo = await createOrder(m, {
    ...PEDIDO,
    rascunho: { ...RASCUNHO, draftId: "e".repeat(64) },
  });
  assert.equal(segundo.tipo, "ok");
  if (segundo.tipo !== "ok") return;
  assert.equal(segundo.valor.repeticao, false);
  assert.equal(encomendas(o).length, 2);
});

test("uma draft_version nova cria encomenda distinta", async () => {
  const { m, o } = montar({ termos: [termos()] });
  assert.equal((await createOrder(m, PEDIDO)).tipo, "ok");
  const editado = await createOrder(m, {
    ...PEDIDO,
    rascunho: { ...RASCUNHO, draftVersion: 2 },
  });
  assert.equal(editado.tipo, "ok");
  if (editado.tipo !== "ok") return;
  assert.equal(editado.valor.repeticao, false);
  assert.equal(encomendas(o).length, 2);
});

// --------------------------------------------------------- recusas de forma

test("um rascunho sem forma recusa-se sem escrever nada", async () => {
  // O número é do intervalo fictício (`999`), pela razão que o
  // `orders.intents.test.ts` escreve: um de forma real num ficheiro sem entrada
  // no inventário de `tools/meta-sim` **falha o gate 7**.
  const { m, o } = montar({ termos: [termos()] });
  assert.deepEqual(
    await createOrder(m, {
      ...PEDIDO,
      rascunho: { ...RASCUNHO, contactId: "+999100000001" },
    }),
    { tipo: "erro", erro: "VALIDATION_ERROR" },
  );
  recusouSemRasto(o, "contactId com telefone");
});

// ------------------------------------------- a barreira do repo-base, a sério

test("as oito cadeias novas passam pelo repo-base a sério, e não por um duplo", async () => {
  // **O que este caso fecha.** Em produção estas cadeias entram na base por
  // `repo.noTenant`, que é o repo-base do KAM-042 — e ele **recusa por
  // execução** uma consulta sem `tenant_id = $1` depois do primeiro `WHERE`, com
  // `UNION`, ou com a coluna do filtro num `SET`. Os duplos deste ficheiro não
  // correm essa verificação, e a suite do *gate* 8 fala com o `pg8000`
  // directamente: uma cadeia que o repo-base recusasse só rebentava em execução,
  // no primeiro chamador real.
  //
  // O `SQL_PEDIDO_POR_PAGAR` é o que mais vale medir: tem um `JOIN` cujo `ON`
  // contém `tenant_id =` **antes** do `WHERE`, e é precisamente o padrão que a
  // regra 2 daquele ficheiro existe para apanhar.
  const vistas: string[] = [];
  const r = repoBase(
    {
      async query(sql: string) {
        vistas.push(sql);
        return { rows: [] as Record<string, unknown>[] };
      },
    },
    TENANT,
  );
  const cadeias: readonly [string, string][] = [
    ["SQL_LER_INTENCAO", SQL_LER_INTENCAO],
    ["SQL_CONCLUIR_INTENCAO", SQL_CONCLUIR_INTENCAO],
    ["SQL_FALHAR_INTENCAO", SQL_FALHAR_INTENCAO],
    ["SQL_RETOMAR_INTENCAO", SQL_RETOMAR_INTENCAO],
    ["SQL_PEDIDO_POR_PAGAR", SQL_PEDIDO_POR_PAGAR],
    ["SQL_CONFIRMACAO_DO_DONO", SQL_CONFIRMACAO_DO_DONO],
    ["SQL_LER_CONFIRMACAO", SQL_LER_CONFIRMACAO],
    ["SQL_ENCOMENDA_DA_CHAVE", SQL_ENCOMENDA_DA_CHAVE],
  ];
  for (const [nome, sql] of cadeias) {
    await r.noTenant(sql, []);
    assert.ok(
      vistas.includes(sql),
      `o repo-base recusou a ${nome}: ela não chegou à base`,
    );
  }
  assert.equal(vistas.length, cadeias.length);
});

test("o canário: a mesma consulta sem o filtro de tenant é recusada", async () => {
  // Sem isto, o caso acima ficava verde com um repo-base que aceitasse tudo.
  const r = repoBase(
    {
      async query() {
        return { rows: [] as Record<string, unknown>[] };
      },
    },
    TENANT,
  );
  await assert.rejects(
    () =>
      r.noTenant(
        SQL_PEDIDO_POR_PAGAR.replace("WHERE i.tenant_id = $1", "WHERE true"),
        [],
      ),
    FiltroEmFaltaError,
  );
});

test("cada marcador aparece uma só vez: o pg8000 da suite não repete um $n", async () => {
  // O `ConsultaDoTypeScript` de `db/tests/base.py` **recusa** um marcador
  // repetido — não há equivalente posicional para o mesmo argumento usado duas
  // vezes no `pg8000`. Uma cadeia com `$2` duas vezes passava pelo `tsc` e
  // rebentava no gate 8, longe de quem a escreveu.
  for (const [nome, sql] of [
    ["SQL_LER_INTENCAO", SQL_LER_INTENCAO],
    ["SQL_CONCLUIR_INTENCAO", SQL_CONCLUIR_INTENCAO],
    ["SQL_FALHAR_INTENCAO", SQL_FALHAR_INTENCAO],
    ["SQL_RETOMAR_INTENCAO", SQL_RETOMAR_INTENCAO],
    ["SQL_PEDIDO_POR_PAGAR", SQL_PEDIDO_POR_PAGAR],
    ["SQL_CONFIRMACAO_DO_DONO", SQL_CONFIRMACAO_DO_DONO],
    ["SQL_LER_CONFIRMACAO", SQL_LER_CONFIRMACAO],
    ["SQL_ENCOMENDA_DA_CHAVE", SQL_ENCOMENDA_DA_CHAVE],
  ] as const) {
    const marcadores = [...sql.matchAll(/\$(\d+)/g)].map((m) => m[1]);
    assert.equal(
      new Set(marcadores).size,
      marcadores.length,
      `${nome} repete um marcador: ${marcadores.join(", ")}`,
    );
    const numeros = [...new Set(marcadores)].map(Number).sort((a, b) => a - b);
    assert.deepEqual(
      numeros,
      Array.from({ length: numeros.length }, (_, i) => i + 1),
      `${nome} tem buracos na numeração: ${numeros.join(", ")}`,
    );
  }
});

// ------------------------------------------- uma ligação de cada vez (KAM-452)

test("a autoridade do stock recebe a transacção aberta, e nenhuma se abre por dentro de outra", async () => {
  const { m } = montar({ termos: [termos()] });
  const abertas: Encomendas[] = [];
  let recebida: Encomendas | undefined;
  const r = await createOrder(
    {
      ...m,
      abrir: (trabalho) =>
        m.abrir(async (e) => {
          assert.equal(abertas.length, 0, "uma transacção abriu-se por dentro de outra");
          abertas.push(e);
          try {
            return await trabalho(e);
          } finally {
            abertas.pop();
          }
        }),
      stockDisponivel: async (_linhas, e) => {
        recebida = e;
        assert.equal(e, abertas[0]);
        return true;
      },
    },
    PEDIDO,
  );
  assert.equal(r.tipo, "ok", comoTexto(r));
  assert.ok(recebida !== undefined);
});

test("sem ligação à base a criação lança, e não diz que o pedido não serve", async () => {
  const { m } = montar({ termos: [termos()] });
  await assert.rejects(
    createOrder({ ...m, abrir: () => Promise.reject(new LigacaoIndisponivelError()) }, PEDIDO),
    LigacaoIndisponivelError,
  );
  // KAM-539: uma tranca ou uma instrução que passou do prazo também não é recusa do pedido.
  for (const code of ["55P03", "57014"]) {
    await assert.rejects(createOrder({ ...m, abrir: () => Promise.reject(Object.assign(new Error("prazo"), { code })) }, PEDIDO), { code });
  }
});

test("a conclusão que fica sem ligação tenta mais uma vez, e o recibo não fica em_curso", async () => {
  // A terceira abertura é a da conclusão, com o recibo já confirmado.
  const semLigacaoEm = (falham: readonly number[]) => {
    const { m, o } = montar({ termos: [termos()] });
    let aberturas = 0;
    const abrir: typeof m.abrir = (trabalho) =>
      falham.includes((aberturas += 1)) ? Promise.reject(new LigacaoIndisponivelError()) : m.abrir(trabalho);
    return { o, m: { ...m, abrir }, aberturas: () => aberturas };
  };
  const uma = semLigacaoEm([3]);
  const r = await createOrder(uma.m, PEDIDO);
  assert.equal(r.tipo, "ok", comoTexto(r));
  assert.equal(encomendas(uma.o).length, 1);
  assert.deepEqual([...uma.o.intents.values()].map((i) => i.estado), ["concluida"]);
  // Duas falhas seguidas já não se repetem: quem chama recebe o erro.
  const duas = semLigacaoEm([3, 4]);
  await assert.rejects(createOrder(duas.m, PEDIDO), LigacaoIndisponivelError);
  assert.equal(duas.aberturas(), 4);
  assert.equal(encomendas(duas.o).length, 0);
});

test("KAM-539: passados 4,5 s já não se repete a conclusão, porque o assistente desistiu", async (t) => {
  const { m } = montar({ termos: [termos()] });
  let [aberturas, agora] = [0, 0];
  t.mock.method(performance, "now", () => agora);
  const abrir: typeof m.abrir = (trabalho) => {
    if ((aberturas += 1) !== 3) return m.abrir(trabalho);
    agora = 8_000;
    return Promise.reject(Object.assign(new Error("instrução"), { code: "57014" }));
  };
  await assert.rejects(createOrder({ ...m, abrir }, PEDIDO), { code: "57014" });
  assert.equal(aberturas, 3);
});

test("a leitura do stock que falha a meio desfaz a criação: nem recibo nem encomenda", async () => {
  const { m, o } = montar({ termos: [termos()] });
  const queda = new Error("a leitura caiu");
  await assert.rejects(createOrder({ ...m, stockDisponivel: () => Promise.reject(queda) }, PEDIDO), queda);
  assert.equal(o.intents.size, 0);
  assert.equal(encomendas(o).length, 0);
});

// ------------------------------------------- a zona e a taxa de entrega (KAM-396)

const ZONA = "5a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d";
const OUTRA_ZONA = "6a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d";
const TAXA = 150_000;

function zona(campos: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: ZONA,
    nome: "Kilamba",
    provincia: "Luanda",
    municipio: "Belas",
    bairros: [],
    preco_minor: String(TAXA),
    currency: "AOA",
    activa: true,
    versao: 1,
    ...campos,
  };
}

/** O rascunho para entregar, com a taxa e o total que o cliente viu. */
function paraEntregar(zonaId: string | null = ZONA, campos: Partial<PedidoDeCriacao> = {}): PedidoDeCriacao {
  return {
    rascunho: { ...RASCUNHO, entregaModo: "entrega", entregaZonaId: zonaId ?? undefined },
    totalEsperadoMinor: BigInt(PRECO * 2 + TAXA),
    ...(zonaId === null ? {} : { entregaEsperadaMinor: BigInt(TAXA) }),
    ...campos,
  };
}

/** Nada nasceu: nem encomenda, nem evento, nem um recibo que prenda o carrinho. */
function nadaCriado(o: Observado): void {
  assert.equal(o.orders.size, 0);
  assert.deepEqual(o.emitidos, []);
  assert.equal([...o.intents.values()].some((r) => r.estado === "em_curso"), false);
}

test("KAM-396: a taxa da zona entra no total e no mesmo INSERT, e as três parcelas voltam separadas", async () => {
  const { m, o } = montar({ termos: [termos()], zonas: [[zona()]] });
  const r = await createOrder(m, paraEntregar());
  assert.ok(r.tipo === "ok");
  assert.deepEqual(
    [r.valor.subtotalMinor, r.valor.entregaMinor, r.valor.totalMinor, r.valor.entregaZona],
    [BigInt(PRECO * 2), BigInt(TAXA), BigInt(PRECO * 2 + TAXA), { id: ZONA, nome: "Kilamba" }],
  );
  const [espelho] = o.inseridas.filter((i) => i["tabela"] === TABELA_DO_ESPELHO);
  assert.deepEqual(
    [espelho?.["total_minor"], espelho?.["entrega_minor"], espelho?.["entrega_zona_id"], espelho?.["entrega_zona_nome"]],
    [String(PRECO * 2 + TAXA), String(TAXA), ZONA, "Kilamba"],
  );
  assert.deepEqual(o.avisos, ["zona_aceite"]);
  // A repetição conta a mesma história, e não se regista outra vez.
  const repetida = await createOrder(m, paraEntregar());
  assert.ok(repetida.tipo === "ok" && repetida.valor.repeticao);
  assert.deepEqual({ ...repetida.valor, repeticao: false }, r.valor);
  assert.deepEqual(o.avisos, ["zona_aceite"]);
});

for (const [nome, guiao, pedido, erroEsperado, motivo, quantas] of [
  ["zona desligada ou de outra loja", { zonas: [[zona()]] }, paraEntregar(OUTRA_ZONA), "VALIDATION_ERROR", "zona_indisponivel", 1],
  ["entrega sem zona", { zonas: [[zona()]] }, paraEntregar(null), "VALIDATION_ERROR", "zona_em_falta", 1],
  ["loja sem zonas", { zonas: [[]] }, paraEntregar(), "VALIDATION_ERROR", "loja_sem_zonas", 0],
  ["a taxa subiu desde o resumo", { zonas: [[zona({ preco_minor: "200000" })]] }, paraEntregar(), "PRICE_CHANGED", "taxa_mudada", 1],
  ["a leitura das zonas passou o prazo", { zonas: ["prazo"] }, paraEntregar(), "UPSTREAM_TIMEOUT", "prazo", 0],
] as readonly [string, Guiao, PedidoDeCriacao, string, MotivoDaEntrega, number][]) {
  test(`KAM-396: ${nome} recusa com o motivo, e nada se escreve`, async () => {
    const { m, o } = montar({ termos: [termos()], ...guiao });
    const r = await createOrder(m, pedido);
    assert.ok(r.tipo === "erro");
    assert.deepEqual([r.erro, r.entrega?.motivo, r.entrega?.zonas.length], [erroEsperado, motivo, quantas]);
    assert.deepEqual(o.inseridas, []);
    assert.deepEqual(o.avisos, [motivo]);
    assert.deepEqual(o.dormidas, [], "nenhuma destas recusas espera por outra saga");
    nadaCriado(o);
  });
}

test("KAM-396: uma taxa mudada recusa mesmo que o total fique igual", async () => {
  const { m, o } = montar({
    termos: [termos({ preco_minor: PRECO - 25_000 })],
    zonas: [[zona({ preco_minor: String(TAXA + 50_000) })]],
  });
  const r = await createOrder(m, paraEntregar());
  assert.ok(r.tipo === "erro");
  assert.equal(r.entrega?.motivo, "taxa_mudada");
  nadaCriado(o);
});

for (const [nome, segunda, motivo] of [
  ["o dono muda a taxa", [zona({ preco_minor: "200000" })], "taxa_mudada"],
  ["o dono desliga a zona", [zona({ id: OUTRA_ZONA })], "zona_indisponivel"],
  ["a segunda leitura passa o prazo", "prazo", "prazo"],
] as readonly [string, readonly Record<string, unknown>[] | "prazo", MotivoDaEntrega][]) {
  test(`KAM-396: ${nome} entre as duas transacções, e a encomenda não nasce`, async () => {
    const { m, o } = montar({ termos: [termos()], zonas: [[zona()], segunda] });
    const r = await createOrder(m, paraEntregar());
    assert.ok(r.tipo === "erro");
    assert.equal(r.entrega?.motivo, motivo);
    assert.equal(o.leiturasDeZonas, 2);
    assert.deepEqual([...o.intents.values()].map((i) => i.estado), ["falhada"]);
    nadaCriado(o);
  });
}

test("KAM-396: depois de aceitar a taxa nova, o mesmo carrinho cria", async () => {
  const nova = [zona({ preco_minor: "200000" })];
  const { m, o } = montar({ termos: [termos()], zonas: [[zona()], nova] });
  assert.equal((await createOrder(m, paraEntregar())).tipo, "erro");
  const r = await createOrder(
    m,
    paraEntregar(ZONA, { totalEsperadoMinor: BigInt(PRECO * 2 + 200_000), entregaEsperadaMinor: 200_000n }),
  );
  assert.ok(r.tipo === "ok");
  assert.equal(r.valor.entregaMinor, 200_000n);
  assert.equal(o.orders.size, 1);
});

test("KAM-396: sem ligação à base, repete-se uma vez e regista-se a tentativa", async () => {
  const { m, o } = montar({ termos: [termos()], zonas: [[zona()]] });
  let aberturas = 0;
  const r = await createOrder(
    {
      ...m,
      abrir: (trabalho) => {
        aberturas += 1;
        if (aberturas === 3) throw new LigacaoIndisponivelError();
        return m.abrir(trabalho);
      },
    },
    paraEntregar(),
  );
  assert.equal(r.tipo, "ok");
  assert.deepEqual(o.avisos, ["tentativa", "zona_aceite"]);
  assert.equal(o.orders.size, 1);
});

test("KAM-396: com as zonas desligadas vale o de antes, e uma zona no rascunho é recusada", async () => {
  const antes = montar({ termos: [termos()] });
  const r = await createOrder(antes.m, paraEntregar(null, { totalEsperadoMinor: BigInt(PRECO * 2) }));
  assert.ok(r.tipo === "ok");
  assert.deepEqual([r.valor.entregaMinor, r.valor.entregaZona], [0n, null]);
  const comZona = montar({ termos: [termos()] });
  assert.deepEqual(await createOrder(comZona.m, paraEntregar()), { tipo: "erro", erro: "VALIDATION_ERROR" });
  assert.equal(comZona.o.leiturasDeZonas, 0);
  nadaCriado(comZona.o);
});

test("KAM-396: a zona entra no draft_hash, e sem ela o hash é o de antes", () => {
  const { linhas } = RASCUNHO;
  const sem = draftHash({ linhas, entregaModo: "entrega" });
  assert.deepEqual(draftHash({ linhas, entregaModo: "entrega", entregaZonaId: undefined }), sem);
  const com = draftHash({ linhas, entregaModo: "entrega", entregaZonaId: ZONA });
  assert.notDeepEqual(com, sem);
  assert.deepEqual(draftHash({ linhas, entregaModo: "entrega", entregaZonaId: ZONA.toUpperCase() }), com);
  assert.notDeepEqual(draftHash({ linhas, entregaModo: "entrega", entregaZonaId: OUTRA_ZONA }), com);
  assert.throws(() => draftHash({ linhas, entregaModo: "levantamento", entregaZonaId: ZONA }));
  assert.throws(() => draftHash({ linhas, entregaModo: "entrega", entregaZonaId: "kilamba" }));
});

// ------------------------------------------- o ponto de levantamento (KAM-397)

const PONTO = "7a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d";
const OUTRO_PONTO = "8a1b2c3d-4e5f-4a6b-8c7d-8e9f0a1b2c3d";
/** Todos os dias, das 8 às 18. */
const ABERTO = Array.from({ length: 7 }, () => "08:00-18:00");

function ponto(campos: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    id: PONTO,
    nome: "Loja da Maianga",
    endereco: "Rua da Samba, 12, Maianga",
    contacto_publico: "+244999000397",
    horario: ABERTO,
    dias_marcados: [],
    preparacao_min: 30,
    activo: true,
    versao: 1,
    ...campos,
  };
}

const paraLevantar = (pontoId = PONTO): PedidoDeCriacao => ({
  rascunho: { ...RASCUNHO, levantamentoPontoId: pontoId },
  totalEsperadoMinor: BigInt(PRECO * 2),
});

test("KAM-397: o ponto fica na encomenda, e a resposta diz onde e a partir de quando", async () => {
  const { m, o } = montar({ termos: [termos()], pontos: [[ponto()]] });
  const r = await createOrder(m, paraLevantar());
  assert.ok(r.tipo === "ok");
  assert.deepEqual(r.valor.levantamento, {
    id: PONTO,
    nome: "Loja da Maianga",
    endereco: "Rua da Samba, 12, Maianga",
    contactoPublico: "+244999000397",
    horario: ABERTO,
    diasMarcados: [],
    prontoDesde: "2026-11-04T10:30:00.000Z",
  });
  const [espelho] = o.inseridas.filter((i) => i["tabela"] === TABELA_DO_ESPELHO);
  assert.deepEqual(
    [espelho?.["levantamento_ponto_id"], espelho?.["levantamento_ponto_nome"]],
    [PONTO, "Loja da Maianga"],
  );
  assert.deepEqual(o.avisos, ["ponto_aceite"]);
  // Uma repetição tardia conta a mesma história: a preparação começou com a encomenda.
  o.avanco += 5 * 60 * 60_000;
  const repetida = await createOrder(m, paraLevantar());
  assert.ok(repetida.tipo === "ok" && repetida.valor.repeticao);
  assert.deepEqual({ ...repetida.valor, repeticao: false }, r.valor);
  assert.deepEqual(o.avisos, ["ponto_aceite"]);
});

for (const [nome, pontos, pedido, erroEsperado, motivo, quantos] of [
  ["ponto desligado ou de outra loja", [[ponto()]], paraLevantar(OUTRO_PONTO), "VALIDATION_ERROR", "ponto_indisponivel", 1],
  ["loja que ficou sem pontos", [[]], paraLevantar(), "VALIDATION_ERROR", "loja_sem_pontos", 0],
  ["a leitura dos pontos passou o prazo", ["prazo"], paraLevantar(), "UPSTREAM_TIMEOUT", "prazo", 0],
] as readonly [string, NonNullable<Guiao["pontos"]>, PedidoDeCriacao, string, MotivoDoLevantamento, number][]) {
  test(`KAM-397: ${nome} recusa com o motivo, e nada se escreve`, async () => {
    const { m, o } = montar({ termos: [termos()], pontos });
    const r = await createOrder(m, pedido);
    assert.ok(r.tipo === "erro");
    assert.deepEqual([r.erro, r.levantamento?.motivo, r.levantamento?.pontos.length], [erroEsperado, motivo, quantos]);
    assert.deepEqual(o.inseridas, []);
    assert.deepEqual(o.avisos, [motivo]);
    assert.deepEqual(o.dormidas, [], "nenhuma destas recusas espera por outra saga");
    nadaCriado(o);
  });
}

for (const [nome, segunda, motivo] of [
  ["o dono desliga o ponto", [ponto({ id: OUTRO_PONTO })], "ponto_indisponivel"],
  ["a segunda leitura passa o prazo", "prazo", "prazo"],
] as readonly [string, readonly Record<string, unknown>[] | "prazo", MotivoDoLevantamento][]) {
  test(`KAM-397: ${nome} entre as duas transacções, e a encomenda não nasce`, async () => {
    const { m, o } = montar({ termos: [termos()], pontos: [[ponto()], segunda] });
    const r = await createOrder(m, paraLevantar());
    assert.ok(r.tipo === "erro");
    assert.equal(r.levantamento?.motivo, motivo);
    assert.deepEqual([...o.intents.values()].map((i) => i.estado), ["falhada"]);
    nadaCriado(o);
  });
}

test("KAM-397: a confirmação leva o horário lido ao criar, e não o do resumo", async () => {
  const novo = ABERTO.map(() => "14:00-18:00");
  const { m } = montar({ termos: [termos()], pontos: [[ponto()], [ponto({ horario: novo, versao: 2 })]] });
  const r = await createOrder(m, paraLevantar());
  assert.ok(r.tipo === "ok");
  assert.deepEqual([r.valor.levantamento?.horario, r.valor.levantamento?.prontoDesde], [novo, "2026-11-04T13:30:00.000Z"]);
});

test("KAM-474: o dono fecha o dia entre o resumo e o «Confirmar», e a confirmação diz a data nova", async () => {
  const fechado = ["2026-11-04/2026-11-04="];
  const { m } = montar({ termos: [termos()], pontos: [[ponto()], [ponto({ dias_marcados: fechado, versao: 2 })]] });
  const r = await createOrder(m, paraLevantar());
  assert.ok(r.tipo === "ok");
  assert.deepEqual(
    [r.valor.levantamento?.diasMarcados, r.valor.levantamento?.prontoDesde],
    [fechado, "2026-11-05T07:30:00.000Z"],
  );
});

test("KAM-397: sem conseguir reler o ponto, a repetição responde com o nome dele", async () => {
  const { m } = montar({ termos: [termos()], pontos: [[ponto()], [ponto()], "prazo"] });
  assert.equal((await createOrder(m, paraLevantar())).tipo, "ok");
  const r = await createOrder(m, paraLevantar());
  assert.ok(r.tipo === "ok");
  assert.deepEqual(r.valor.levantamento, {
    id: PONTO, nome: "Loja da Maianga", endereco: null, contactoPublico: null, horario: null, diasMarcados: null,
    prontoDesde: null,
  });
});

test("KAM-397: um carrinho sem ponto continua a criar, e um ponto com a flag desligada é recusado com o motivo", async () => {
  const semEle = montar({ termos: [termos()], pontos: [[ponto()]] });
  const r = await createOrder(semEle.m, { rascunho: RASCUNHO, totalEsperadoMinor: BigInt(PRECO * 2) });
  assert.ok(r.tipo === "ok");
  assert.equal(r.valor.levantamento, null);
  const desligada = montar({ termos: [termos()] });
  // O motivo é o que faz o Vendedor propor outra vez, já sem o ponto, em vez de prender o carrinho.
  assert.deepEqual(await createOrder(desligada.m, paraLevantar()), {
    tipo: "erro", erro: "VALIDATION_ERROR", levantamento: { motivo: "ponto_indisponivel", pontos: [] },
  });
  assert.equal(desligada.o.leiturasDePontos, 0);
  nadaCriado(desligada.o);
});

test("KAM-397: o ponto entra no draft_hash, e sem ele o hash é o de antes", () => {
  const { linhas } = RASCUNHO;
  const base = { linhas, entregaModo: "levantamento" } as const;
  const com = draftHash({ ...base, levantamentoPontoId: PONTO });
  assert.deepEqual(draftHash({ ...base, levantamentoPontoId: undefined }), draftHash(base));
  assert.notDeepEqual(com, draftHash(base));
  assert.deepEqual(draftHash({ ...base, levantamentoPontoId: PONTO.toUpperCase() }), com);
  assert.notDeepEqual(draftHash({ ...base, levantamentoPontoId: OUTRO_PONTO }), com);
  assert.throws(() => draftHash({ ...base, entregaModo: "entrega", levantamentoPontoId: PONTO }));
  assert.throws(() => draftHash({ ...base, levantamentoPontoId: "maianga" }));
});

// ------------------------------------------- o meio de pagamento (KAM-400)

const porMeio = (meioPagamento: MeioDePagamento): PedidoDeCriacao => ({ ...PEDIDO, meioPagamento });

test("KAM-400: o meio fica na encomenda, e um segundo toque noutro meio devolve a mesma com o primeiro", async () => {
  const { m, o } = montar({ termos: [termos()], contaManual: [true] });
  const r = await createOrder(m, porMeio("transferencia"));
  assert.ok(r.tipo === "ok");
  assert.equal(r.valor.meioPagamento, "transferencia");
  assert.equal(o.inseridas.find((i) => i["tabela"] === TABELA_DO_ESPELHO)?.["meio_pagamento"], "transferencia");
  const outra = await createOrder(m, porMeio("multicaixa_express"));
  assert.ok(outra.tipo === "ok" && outra.valor.repeticao);
  assert.equal(outra.valor.meioPagamento, "transferencia");
  assert.equal(o.orders.size, 1);
  assert.deepEqual(o.avisos, ["meio_aceite"]);
});

for (const [nome, contaManual, meio, motivo, meios] of [
  ["um meio sem conta", [true], "multicaixa_express", "meio_inactivo", ["transferencia"]],
  ["um meio que a plataforma nao oferece", [true], "numerario_loja", "meio_inactivo", ["transferencia"]],
  ["loja que ficou sem nenhum", [false], "transferencia", "loja_sem_meios", []],
] as readonly [string, readonly boolean[], MeioDePagamento, string, readonly string[]][]) {
  test(`KAM-400: ${nome} recusa com o motivo e os activos, e nada se escreve`, async () => {
    const { m, o } = montar({ termos: [termos()], contaManual });
    assert.deepEqual(await createOrder(m, porMeio(meio)), {
      tipo: "erro", erro: "VALIDATION_ERROR", meio: { motivo, meios },
    });
    assert.deepEqual([o.inseridas, o.avisos, o.dormidas], [[], [motivo], []]);
    nadaCriado(o);
  });
}

test("KAM-400: o dono desliga o meio entre as duas transacções, e a encomenda não nasce", async () => {
  const { m, o } = montar({ termos: [termos()], contaManual: [true, false] });
  const r = await createOrder(m, porMeio("transferencia"));
  assert.ok(r.tipo === "erro");
  assert.equal(r.meio?.motivo, "loja_sem_meios");
  assert.deepEqual([...o.intents.values()].map((i) => i.estado), ["falhada"]);
  nadaCriado(o);
});

test("KAM-400: sem meio cria como antes, e não lê as contas", async () => {
  const { m, o } = montar({ termos: [termos()], contaManual: [true] });
  const r = await createOrder(m, PEDIDO);
  assert.ok(r.tipo === "ok");
  assert.equal(r.valor.meioPagamento, null);
  assert.equal(o.leiturasDeContas, 0);
});

// --------------------------------- o pago e por entregar (KAM-676)

const COM_BALCAO: Guiao = { termos: [termos()], contaManual: [true], numerario: true };

test("KAM-676: confere-se antes de gravar e outra vez com a loja trancada", async () => {
  const { m, o } = montar({ ...COM_BALCAO, cabePorEntregar: ["cabe", "cabe"] });
  const r = await createOrder(m, porMeio("transferencia"));
  assert.ok(r.tipo === "ok");
  assert.deepEqual(o.conferidas.map((v) => v.slice(1)), [[null, CONTACTO, false], [null, CONTACTO, true]]);
});

for (const [quando, respostas] of [
  ["logo ao pedir", ["acima_do_limite", "acima_do_limite"]],
  ["com outra compra pelo meio", ["cabe", "acima_do_limite"]],
  ["com a loja parada", ["parado", "parado"]],
] as const) {
  test(`KAM-676: não cabe ${quando}: diz-se o meio que serve, ou o limite se não há nenhum`, async () => {
    const com = montar({ ...COM_BALCAO, cabePorEntregar: respostas });
    assert.deepEqual(await createOrder(com.m, porMeio("transferencia")), {
      tipo: "erro", erro: "VALIDATION_ERROR", meio: { motivo: "meio_inactivo", meios: ["numerario_loja"] },
    });
    nadaCriado(com.o);
    const sem = montar({ termos: [termos()], contaManual: [true], cabePorEntregar: respostas });
    assert.deepEqual(await createOrder(sem.m, porMeio("transferencia")), { tipo: "erro", erro: "LIMIT_EXCEEDED" });
    nadaCriado(sem.o);
  });
}

test("KAM-676: pagar ao receber só leva o limite do plano, mesmo acima da confiança e com a loja parada", async () => {
  const guiao: Guiao = { ...COM_BALCAO, confianca: 1n, cabePorEntregar: ["parado", "parado"] };
  const { m, o } = montar(guiao);
  assert.equal((await createOrder(m, porMeio("numerario_loja"))).tipo, "ok");
  assert.deepEqual(o.conferidas, []);
  const acimaDoPlano = montar({ ...guiao, tecto: PRECO });
  assert.deepEqual(await createOrder(acimaDoPlano.m, porMeio("numerario_loja")), { tipo: "erro", erro: "LIMIT_EXCEEDED" });
});

// ------------------------------------------------- o prazo para pagar (KAM-398)

for (const [nome, prazo, gravado, minutos] of [
  ["o que a loja escolheu", 90, 90, 90],
  ["as 24 h de omissão, que se gravam nulas", 1440, null, 1440],
  ["sem a flag, as 24 h de sempre", undefined, null, 1440],
] as const) {
  test(`KAM-398: a encomenda e a reserva levam ${nome}`, async () => {
    const { m, o } = montar({ termos: [termos()], contaManual: [true], ...(prazo === undefined ? {} : { prazo }) });
    assert.equal((await createOrder(m, porMeio("transferencia"))).tipo, "ok");
    assert.equal(o.inseridas.find((i) => i["tabela"] === TABELA_DO_ESPELHO)?.["prazo_reserva_min"], gravado);
    // A reserva conta do relógio de verdade: a montagem não injecta o da encomenda.
    assert.deepEqual(
      o.reservas.map((r) => Math.round((Date.parse(String(r["expira_at"])) - Date.now()) / 60_000)),
      [minutos + 15],
    );
  });
}

// ------------------------------------------------- a encomenda incerta (KAM-440)

const PERGUNTA = { contactId: CONTACTO, draftId: RASCUNHO.draftId, draftVersion: RASCUNHO.draftVersion };

function perguntar(m: MontagemDaCriacao, pergunta: Partial<typeof PERGUNTA> = {}) {
  return m.abrir((e) => situacaoDaIntencao(e, m.anel, { ...PERGUNTA, ...pergunta }, m.agora?.() ?? new Date()));
}

/** Perguntar não pode escrever, reabrir nem fechar nada. */
const SO_LE: readonly string[] = [SQL_LER_INTENCAO, SQL_ENCOMENDA_DA_CHAVE];

test("KAM-440: falhou depois de escrever — a encomenda existe, com o número e o estado, e só se leu", async () => {
  const { m, o } = montar({ termos: [termos()] });
  const criada = await createOrder(m, PEDIDO);
  assert.ok(criada.tipo === "ok");
  o.consultas.length = 0;
  assert.deepEqual(await perguntar(m), {
    intentKey: intentKey(ACTUAL, PARTES),
    situacao: "criada",
    encomenda: { orderId: criada.valor.orderId, numeroPublico: criada.valor.numeroPublico, estado: "criada" },
  });
  assert.deepEqual(o.consultas.filter((sql) => !SO_LE.includes(sql)), []);
  assert.equal(o.orders.size, 1);
});

test("KAM-440: falhou antes de escrever — não existe, e perguntar não a cria nem deixa recibo", async () => {
  const { m, o } = montar({ termos: [termos()] });
  assert.deepEqual(await perguntar(m), {
    intentKey: intentKey(ACTUAL, PARTES), situacao: "inexistente", encomenda: null,
  });
  assert.deepEqual([o.intents.size, o.orders.size, o.inseridas.length, o.emitidos.length], [0, 0, 0, 0]);
});

for (const [nome, pergunta] of [
  ["outro contacto", { contactId: "0b6a1c2d-3e4f-4a5b-8c7d-9e0f1a2b3c4d" }],
  ["outra versão do rascunho", { draftVersion: 2 }],
] as const) {
  test(`KAM-440: com ${nome} a chave é outra, e não se encontra a encomenda`, async () => {
    const { m } = montar({ termos: [termos()] });
    assert.equal((await createOrder(m, PEDIDO)).tipo, "ok");
    const lida = await perguntar(m, pergunta);
    assert.deepEqual([lida.situacao, lida.encomenda], ["inexistente", null]);
    assert.notEqual(lida.intentKey, intentKey(ACTUAL, PARTES));
  });
}

for (const [estado, minutos, situacao] of [
  ["em_curso", 0, "a_decorrer"],
  ["em_curso", 2, "a_decorrer"],
  ["em_curso", 3, "inexistente"],
  ["falhada", 0, "inexistente"],
] as const) {
  test(`KAM-440: um recibo ${estado} de há ${minutos} min lê-se ${situacao}, e fica como estava`, async () => {
    const chave = intentKey(ACTUAL, PARTES);
    const { m, o } = montar({ recibos: [recibo(chave, estado, minutos)] });
    assert.equal((await perguntar(m)).situacao, situacao);
    assert.equal(o.intents.get(chave)?.estado, estado);
  });
}

test("KAM-440: com o segredo rodado encontra a encomenda pela chave anterior, e é essa que diz", async () => {
  const antiga = intentKey(ANTERIOR, PARTES);
  const { m } = montar({ anel: ANEL_RODADO, encomendas: [{ intentKey: antiga, numero: "K7Q2M9XA" }] });
  const lida = await perguntar(m);
  assert.deepEqual([lida.situacao, lida.intentKey, lida.encomenda?.numeroPublico], ["criada", antiga, "K7Q2M9XA"]);
});
