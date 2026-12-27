/**
 * Os indicadores de vendas de uma loja (KAM-412).
 *
 *     consultas.ts   o SQL, e o que cada número conta
 *     calcular.ts    as contas de uma loja, e a volta por todas
 *     varrer.ts      o ponto de entrada do *job* `indicadores`
 *     index.ts       a leitura do painel, só para o `dono` e o `ops`
 *
 * A leitura vai só às duas tabelas do `dat`, no contexto da loja. Só com a `KAMBA_INDICADORES`.
 */

import type { ClienteSql } from "../orders/contrato.ts";
import { inicioDoDiaDeLuanda } from "../dia/index.ts";
import { type ComTenant, type Ctx, erro, exigirCtx, ok, type Resultado } from "../port/index.ts";
import { SQL_LER, SQL_PROCURA, SQL_PROCURA_DESDE } from "./consultas.ts";

export { darVolta, diaDeLuanda, lerPessoas, listarLojas, type Pessoas, type Volta } from "./calcular.ts";
export { SQL_CALCULAR, SQL_LER, SQL_LIMPAR, SQL_LOJAS, SQL_PESSOAS, SQL_PROCURA, SQL_PROCURA_DESDE } from "./consultas.ts";

/** A flag, no `com`, no *job*, no `agr` e no `onboarding-web`. Só `ligada` a liga. */
export const INTERRUPTOR_DOS_INDICADORES = "KAMBA_INDICADORES";

export function indicadoresLigados(ambiente: Readonly<Record<string, string | undefined>>): boolean {
  return ambiente[INTERRUPTOR_DOS_INDICADORES]?.trim() === "ligada";
}

/** Abaixo disto uma palavra ou um produto não aparece na lista. *Proposta*. */
export const MINIMO_DE_VEZES = 3;
/** Quantas palavras e quantos produtos se mostram. *Proposta*. */
export const MAIS_PROCURADOS = 10;

/** Uma janela de `dias` dias de Luanda que acaba em `dia`, inclusive. `null` é «sem dados», e nunca zero. */
export interface Janela {
  readonly dia: string;
  readonly dias: number;
  readonly conversas: number | null;
  /** O primeiro dia de que há registo. Depois do começo da janela, a conta é só de uma parte dela. */
  readonly conversasDesde: string | null;
  readonly consultas: number | null;
  readonly clientesConsulta: number | null;
  readonly consultasDesde: string | null;
  readonly carrinhos: number | null;
  readonly carrinhosItens: number | null;
  readonly carrinhosEncomendados: number | null;
  readonly carrinhosAbandonados: number | null;
  readonly clientesCarrinho: number | null;
  readonly carrinhosDesde: string | null;
  readonly pedidosCriados: number;
  readonly clientesPedido: number;
  readonly pedidosPagos: number;
  readonly clientesPago: number;
  readonly pedidosCancelados: number;
  readonly pedidosExpirados: number;
  readonly gmvPagoMinor: bigint;
  /** O que a loja já devolveu das pagas, e quantas devolveu por inteiro (KAM-520). */
  readonly devolvidoMinor: bigint;
  readonly pedidosDevolvidos: number;
  /** Segundos entre a encomenda e o pagamento, a do meio. `null` sem nenhuma paga. */
  readonly pagoMedianaS: number | null;
}

export interface Procurado {
  readonly nome: string;
  readonly vezes: number;
}

/** O que se procurou numa janela. `null` sem registo nenhum: a contagem esteve desligada, ou nada se encontrou. */
export interface Procura {
  readonly termos: readonly Procurado[];
  readonly produtos: readonly Procurado[];
  /** Quantas vezes uma pesquisa encontrou um produto, com os que não chegam à lista. */
  readonly encontrados: number;
}

export interface Indicadores {
  /** O último dia de que há contas, e `null` antes da primeira volta. */
  readonly ate: string | null;
  readonly calculadoAt: string | null;
  /** A volta de hoje já devia ter corrido, e as contas são de antes. */
  readonly atrasado: boolean;
  /** As de 1 dia e as de 7, da mais nova para a mais antiga, e a de 30. */
  readonly janelas: readonly Janela[];
  readonly procuraDesde: string | null;
  readonly procura: Readonly<Record<"7" | "30", Procura | null>> | null;
}

export interface OperacoesDosIndicadores {
  ler(ctx: Ctx): Promise<Resultado<Indicadores>>;
}

type Linha = Readonly<Record<string, unknown>>;

/** Quanto depois da meia-noite de Luanda a volta já devia ter acabado: o cron é 00:20 UTC, com folga. *Proposta*. */
const FOLGA_DA_VOLTA_MS = 3 * 3_600_000;

const numero = (v: unknown): number | null => (v === null || v === undefined ? null : Number(v));
const texto = (v: unknown): string | null => (v === null || v === undefined ? null : String(v));

function comoJanela(l: Linha): Janela {
  return {
    dia: String(l["dia"]),
    dias: Number(l["dias"]),
    conversas: numero(l["conversas"]),
    conversasDesde: texto(l["conversas_desde"]),
    consultas: numero(l["consultas"]),
    clientesConsulta: numero(l["clientes_consulta"]),
    consultasDesde: texto(l["consultas_desde"]),
    carrinhos: numero(l["carrinhos"]),
    carrinhosItens: numero(l["carrinhos_itens"]),
    carrinhosEncomendados: numero(l["carrinhos_encomendados"]),
    carrinhosAbandonados: numero(l["carrinhos_abandonados"]),
    clientesCarrinho: numero(l["clientes_carrinho"]),
    carrinhosDesde: texto(l["carrinhos_desde"]),
    pedidosCriados: Number(l["pedidos_criados"]),
    clientesPedido: Number(l["clientes_pedido"]),
    pedidosPagos: Number(l["pedidos_pagos"]),
    clientesPago: Number(l["clientes_pago"]),
    pedidosCancelados: Number(l["pedidos_cancelados"]),
    pedidosExpirados: Number(l["pedidos_expirados"]),
    gmvPagoMinor: BigInt(String(l["gmv_pago_minor"])),
    devolvidoMinor: BigInt(String(l["devolvido_minor"])),
    pedidosDevolvidos: Number(l["pedidos_devolvidos"]),
    pagoMedianaS: numero(l["pago_mediana_s"]),
  };
}

function comoProcura(linhas: readonly Linha[]): Procura | null {
  const encontrados = numero(linhas.find((l) => l["tipo"] === "total")?.["encontrados"]);
  if (encontrados === null) return null;
  const de = (tipo: string): Procurado[] =>
    linhas.filter((l) => l["tipo"] === tipo).map((l) => ({ nome: String(l["nome"]), vezes: Number(l["vezes"]) }));
  return { termos: de("termo"), produtos: de("produto"), encontrados };
}

/** O dia que devia ser o último das contas: ontem, ou anteontem enquanto a volta de hoje não teve tempo. */
export function ultimoDiaEsperado(agora: Date): string {
  const inicio = inicioDoDiaDeLuanda(new Date(agora.getTime() - FOLGA_DA_VOLTA_MS));
  // O começo do dia é às 23:00 UTC da véspera, que é já a data do dia anterior.
  return inicio.toISOString().slice(0, 10);
}

export function operacoesDosIndicadores(comTenant: ComTenant, agora: () => Date = () => new Date()): OperacoesDosIndicadores {
  return {
    async ler(ctx) {
      const { tenantId, actor } = exigirCtx(ctx);
      if (actor.kind !== "dono" && actor.kind !== "ops") return erro("VALIDATION_ERROR");
      return ok(
        await comTenant(tenantId, async (c) => {
          const cliente = c as unknown as ClienteSql;
          const { rows } = await cliente.query(SQL_LER, [tenantId]);
          const ultima = rows[0];
          if (ultima === undefined) {
            return { ate: null, calculadoAt: null, atrasado: false, janelas: [], procuraDesde: null, procura: null };
          }
          const ate = String(ultima["dia"]);
          const { rows: primeiro } = await cliente.query(SQL_PROCURA_DESDE, [tenantId]);
          const desde = texto(primeiro[0]?.["desde"]);
          const procura = async (dias: number): Promise<Procura | null> =>
            comoProcura((await cliente.query(SQL_PROCURA, [tenantId, ate, dias, MINIMO_DE_VEZES, MAIS_PROCURADOS])).rows);
          return {
            ate,
            calculadoAt: (ultima["calculado_at"] as Date).toISOString(),
            atrasado: ate < ultimoDiaEsperado(agora()),
            janelas: rows.map(comoJanela),
            procuraDesde: desde !== null && desde <= ate ? desde : null,
            // Uma de cada vez: é uma só ligação.
            procura: desde !== null && desde <= ate ? { "7": await procura(7), "30": await procura(30) } : null,
          };
        }),
      );
    },
  };
}
