/**
 * A montagem das mensagens-modelo das lojas (KAM-550): o interruptor, o *token* de cada loja e as duas medidas.
 *
 * ```text
 * loja_template_por_aprovar_age_seconds   gauge   há quanto tempo espera a loja ligada há mais tempo sem resposta da Meta
 * loja_templates_parados{motivo}          gauge   quantas mensagens recusadas, em pausa, bloqueadas ou apagadas
 * ```
 *
 * **As medidas lêem-se com o interruptor desligado**: uma loja verdadeira sem mensagens-modelo tem de se ver, e é assim que
 * se vê. Uma leitura que falha tira a série, como no `./retidos.ts`.
 *
 * **Ligar é pedir à Meta que analise textos em nome de uma loja.** É contacto com fora, e só o fundador o decide.
 */

import type { Logger } from "@kamba/core-ts/logger";
import {
  MOTIVOS_DE_PARAGEM,
  SQL_MODELOS_PARADOS,
  SQL_MODELO_POR_APROVAR,
  colunasDosModelos,
  tratarModelos,
  type MotivoDeParagem,
  type VoltaDosModelos,
} from "@kamba/core-ts/modelos_da_meta";
import { tokenDoWabaPeloCofre, type CofreDoToken } from "@kamba/core-ts/offboarding";
import { versaoDaGraph } from "@kamba/core-ts/onboarding";
import type { ConjuntoDoLote } from "@kamba/core-ts/qualidade";
import type { ConjuntoSql } from "@kamba/core-ts/revisao";

import { MetricaDaEspera } from "./retidos.ts";

/** O interruptor. Só `ligada` o liga. */
export const VARIAVEL_DOS_TEMPLATES = "KAMBA_TEMPLATES_DA_LOJA";

export function modelosDasLojas(o: {
  readonly lote: ConjuntoSql;
  readonly cofreDosTokens: CofreDoToken;
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly log: Pick<Logger, "info">;
  /** O `fetch` da Graph. Porta para os ensaios. */
  readonly buscar?: typeof fetch;
}): (() => Promise<VoltaDosModelos>) | null {
  if ((o.env[VARIAVEL_DOS_TEMPLATES] ?? "").trim() !== "ligada") {
    o.log.info({ outcome: "templates_da_loja_desligados" });
    return null;
  }
  const versao = versaoDaGraph(o.env);
  const daLoja = tokenDoWabaPeloCofre({ bd: o.lote, cofre: o.cofreDosTokens });
  return () => tratarModelos({ lote: o.lote, tokenDoWaba: daLoja, versao, ...(o.buscar === undefined ? {} : { buscar: o.buscar }) });
}

export const MODELO_POR_APROVAR = new MetricaDaEspera(
  "loja_template_por_aprovar_age_seconds",
  "Idade da loja ligada ha mais tempo a espera da resposta da Meta a uma mensagem-modelo, em segundos.",
  SQL_MODELO_POR_APROVAR,
  "templates_por_ler",
  colunasDosModelos(),
);

const NOME_DOS_PARADOS = "loja_templates_parados";

/** Um valor por motivo, com zero nos que não têm: a falta da série quer dizer que ninguém mediu. */
export const MODELOS_PARADOS = {
  quantas: null as ReadonlyMap<MotivoDeParagem, number> | null,

  async ler(lote: Pick<ConjuntoDoLote, "query">, log: Pick<Logger, "error">): Promise<void> {
    try {
      const quantas = new Map<MotivoDeParagem, number>(MOTIVOS_DE_PARAGEM.map((m) => [m, 0]));
      for (const l of (await lote.query(SQL_MODELOS_PARADOS, [...colunasDosModelos()])).rows) {
        const motivo = MOTIVOS_DE_PARAGEM.find((m) => m === l["motivo"]) ?? "outro";
        quantas.set(motivo, (quantas.get(motivo) ?? 0) + Number(l["quantas"]));
      }
      this.quantas = quantas;
    } catch (erro) {
      this.quantas = null;
      log.error({ outcome: "templates_por_ler", error_code: (erro as { code?: string }).code ?? "leitura_falhou" });
    }
  },

  exposicao(): string {
    const cabeca = `# HELP ${NOME_DOS_PARADOS} Mensagens-modelo de lojas que nao podem sair, por motivo.\n# TYPE ${NOME_DOS_PARADOS} gauge\n`;
    return cabeca + [...(this.quantas ?? [])].map(([m, n]) => `${NOME_DOS_PARADOS}{motivo="${m}"} ${n}\n`).join("");
  },
};
