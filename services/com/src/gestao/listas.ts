/** O que a loja lê na gestão (KAM-411): as reservas, o que se perdeu, os carrinhos parados e a ficha. */

import type { ClienteSql } from "../orders/contrato.ts";
import { linhasDoSnapshot } from "../orders/listagem.ts";
import {
  SQL_CARRINHOS_PARADOS,
  SQL_CORRECCOES_DA_ENCOMENDA,
  SQL_ENCOMENDAS_DO_CLIENTE,
  SQL_PASSAGENS_DO_CLIENTE,
  SQL_RESERVAS_ACTIVAS,
  SQL_TOTAIS_DO_CLIENTE,
  SQL_VENDAS_PERDIDAS,
} from "./consultas.ts";
import {
  DIAS_DAS_PERDIDAS,
  HORAS_DO_CARRINHO_PARADO,
  LINHAS_DA_FICHA,
  LINHAS_DA_LISTA,
  type RecusaDeLibertar,
  type RecusaDeProlongar,
} from "./contrato.ts";
import { instante, type Linha, limiteDe, prazoDe, recusaDeProlongar, recusaPorEstado } from "./encomenda.ts";

/** Um artigo como se mostra: o nome e quantos. Por pagar, a loja não vê valores (KAM-410). */
export interface ArtigoDaLista {
  readonly nome: string;
  readonly qty: number;
}

const artigos = (snapshot: unknown): readonly ArtigoDaLista[] =>
  linhasDoSnapshot(snapshot).map(({ nome, qty }) => ({ nome, qty }));

const iso = (valor: unknown): string => (instante(valor) as Date).toISOString();
const isoOuNulo = (valor: unknown): string | null => instante(valor)?.toISOString() ?? null;
const textoOuNulo = (valor: unknown): string | null => ((valor ?? null) === null ? null : String(valor));

export interface ReservaActiva {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly criadoAt: string;
  readonly entregaModo: string;
  readonly meioPagamento: string | null;
  readonly artigos: readonly ArtigoDaLista[];
  /** Até quando se pode pagar. `null` se ainda não há dados de pagamento. */
  readonly prazoAt: string | null;
  /** O mais tarde que a loja o pode dar. */
  readonly limiteAt: string;
  /** Porque não se liberta, ou não se prolonga. `null` se se pode. */
  readonly naoLiberta: RecusaDeLibertar | null;
  readonly naoProlonga: RecusaDeProlongar | null;
  /** Há uma versão nova à espera do cliente. */
  readonly correccaoId: string | null;
}

export interface Lista<T> {
  readonly linhas: readonly T[];
  readonly haMais: boolean;
}

const cortar = <T>(rows: readonly Linha[], como: (l: Linha) => T, limite: number = LINHAS_DA_LISTA): Lista<T> => ({
  linhas: rows.slice(0, limite).map(como),
  haMais: rows.length > limite,
});

export async function reservasActivas(cliente: ClienteSql, tenantId: string): Promise<Lista<ReservaActiva>> {
  const { rows } = await cliente.query(SQL_RESERVAS_ACTIVAS, [tenantId, LINHAS_DA_LISTA + 1]);
  return cortar(rows, (l) => ({
    orderId: String(l["id"]),
    numeroPublico: String(l["numero_publico"]),
    criadoAt: iso(l["criado_at"]),
    entregaModo: String(l["entrega_modo"]),
    meioPagamento: textoOuNulo(l["meio_pagamento"]),
    artigos: artigos(l["lines_snapshot"]),
    prazoAt: prazoDe(l)?.toISOString() ?? null,
    limiteAt: (limiteDe(l) as Date).toISOString(),
    naoLiberta: recusaPorEstado(l),
    naoProlonga: recusaDeProlongar(l),
    correccaoId: textoOuNulo(l["correccao_id"]),
  }));
}

export interface VendaPerdida {
  readonly orderId: string;
  readonly numeroPublico: string;
  readonly estado: string;
  /** Porque se perdeu: a causa do registo de estados. */
  readonly causa: string;
  readonly criadoAt: string;
  readonly perdidaAt: string;
  readonly artigos: readonly ArtigoDaLista[];
}

export interface CarrinhoParado {
  readonly carrinhoId: string;
  readonly mexidoAt: string;
  /** Já passou o prazo em que o cliente o recebia de volta. */
  readonly vencido: boolean;
  readonly artigos: readonly ArtigoDaLista[];
}

export interface VendasPorFazer {
  readonly perdidas: Lista<VendaPerdida>;
  readonly carrinhos: Lista<CarrinhoParado>;
}

export async function vendasPorFazer(cliente: ClienteSql, tenantId: string): Promise<VendasPorFazer> {
  const { rows: perdidas } = await cliente.query(SQL_VENDAS_PERDIDAS, [tenantId, DIAS_DAS_PERDIDAS, LINHAS_DA_LISTA + 1]);
  const { rows: carrinhos } = await cliente.query(SQL_CARRINHOS_PARADOS, [
    tenantId,
    HORAS_DO_CARRINHO_PARADO,
    LINHAS_DA_LISTA + 1,
  ]);
  return {
    perdidas: cortar(perdidas, (l) => ({
      orderId: String(l["id"]),
      numeroPublico: String(l["numero_publico"]),
      estado: String(l["estado"]),
      causa: String(l["causa"]),
      criadoAt: iso(l["criado_at"]),
      perdidaAt: iso(l["perdida_at"]),
      artigos: artigos(l["lines_snapshot"]),
    })),
    carrinhos: cortar(carrinhos, (l) => ({
      carrinhoId: String(l["saved_cart_id"]),
      mexidoAt: iso(l["mexido_at"]),
      vencido: l["vencido"] === true,
      artigos: ((l["linhas"] ?? []) as readonly ArtigoDaLista[]).map(({ nome, qty }) => ({ nome: String(nome), qty: Number(qty) })),
    })),
  };
}

export interface CorreccaoDaEncomenda {
  readonly id: string;
  readonly tipo: "versao_nova" | "reembolso_parcial";
  readonly motivo: string;
  readonly estado: string;
  /** Quem a fez: a loja, ou a equipa da KAMBÁ. */
  readonly por: string;
  readonly criadoAt: string;
  readonly resolvidaAt: string | null;
  /** Na versão nova. */
  readonly artigos: readonly ArtigoDaLista[];
  readonly entregaModo: string | null;
  readonly zona: string | null;
  readonly ponto: string | null;
  readonly nova: { readonly orderId: string; readonly numeroPublico: string } | null;
  /** No reembolso, e o que se decidiu dele. */
  readonly valorMinor: bigint | null;
  readonly currency: string;
  readonly desfecho: string | null;
}

export async function correccoesDaEncomenda(
  cliente: ClienteSql,
  tenantId: string,
  orderId: string,
): Promise<readonly CorreccaoDaEncomenda[]> {
  const { rows } = await cliente.query(SQL_CORRECCOES_DA_ENCOMENDA, [tenantId, orderId]);
  return rows.map((l) => ({
    id: String(l["id"]),
    tipo: String(l["tipo"]) as CorreccaoDaEncomenda["tipo"],
    motivo: String(l["motivo"]),
    estado: String(l["estado"]),
    por: String(l["actor_kind"]),
    criadoAt: iso(l["criado_at"]),
    resolvidaAt: isoOuNulo(l["resolvida_at"]),
    artigos: artigos(l["linhas"]),
    entregaModo: textoOuNulo(l["entrega_modo"]),
    zona: textoOuNulo(l["entrega_zona_nome"]),
    ponto: textoOuNulo(l["levantamento_ponto_nome"]),
    nova: (l["nova_id"] ?? null) === null ? null : { orderId: String(l["nova_id"]), numeroPublico: String(l["novo_numero"]) },
    valorMinor: (l["valor_minor"] ?? null) === null ? null : BigInt(String(l["valor_minor"])),
    currency: String(l["currency"]),
    desfecho: textoOuNulo(l["desfecho"]),
  }));
}

/**
 * Os motivos de uma passagem que a loja lê na ficha. Os outros saem como `outro`: um deles é a saúde de
 * quem escreveu, e a ficha não a guarda.
 */
export const MOTIVOS_DA_FICHA: readonly string[] = [
  "pedido_humano",
  "falar_com_a_loja",
  "sem_escolha_no_aviso",
  "reclamacao_grave",
  "orcamento_aceite",
  "artigo_em_falta",
  "entrega_falhada",
];

/** A ficha de um cliente: o que comprou, e quando uma pessoa pegou na conversa. Nada do que se disse. */
export interface FichaDoCliente {
  /** O nome que o cliente deu para as encomendas (KAM-394). `null` se não deu, ou se não se leu. */
  readonly nome: string | null;
  readonly encomendas: Lista<{
    readonly orderId: string;
    readonly numeroPublico: string;
    readonly estado: string;
    readonly criadoAt: string;
    readonly totalMinor: bigint;
    readonly currency: string;
    readonly pagou: boolean;
  }>;
  readonly totais: { readonly encomendas: number; readonly pagas: number; readonly pagoMinor: bigint };
  readonly passagens: Lista<{ readonly motivo: string; readonly abertaAt: string; readonly retomadaAt: string | null }>;
}

export async function fichaDoCliente(
  cliente: ClienteSql,
  tenantId: string,
  contactId: string,
): Promise<Omit<FichaDoCliente, "nome">> {
  const { rows: encomendas } = await cliente.query(SQL_ENCOMENDAS_DO_CLIENTE, [tenantId, contactId, LINHAS_DA_FICHA + 1]);
  const { rows: totais } = await cliente.query(SQL_TOTAIS_DO_CLIENTE, [tenantId, contactId]);
  const { rows: passagens } = await cliente.query(SQL_PASSAGENS_DO_CLIENTE, [tenantId, contactId, LINHAS_DA_FICHA + 1]);
  const t = totais[0] ?? {};
  return {
    encomendas: cortar(
      encomendas,
      (l) => ({
        orderId: String(l["id"]),
        numeroPublico: String(l["numero_publico"]),
        estado: String(l["estado"]),
        criadoAt: iso(l["criado_at"]),
        totalMinor: BigInt(String(l["total_minor"])),
        currency: String(l["currency"]),
        pagou: l["pagou"] === true,
      }),
      LINHAS_DA_FICHA,
    ),
    totais: { encomendas: Number(t["encomendas"]), pagas: Number(t["pagas"]), pagoMinor: BigInt(String(t["pago_minor"] ?? 0)) },
    passagens: cortar(
      passagens,
      (l) => ({
        motivo: MOTIVOS_DA_FICHA.find((m) => m === l["motivo"]) ?? "outro",
        abertaAt: iso(l["opened_at"]),
        retomadaAt: isoOuNulo(l["resumed_at"]),
      }),
      LINHAS_DA_FICHA,
    ),
  };
}
