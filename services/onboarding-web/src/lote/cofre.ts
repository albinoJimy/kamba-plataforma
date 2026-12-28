/**
 * A volta das credenciais do cofre que nada na base aponta (KAM-514), no `onboarding-lote`.
 *
 * ```text
 * cofre_sem_dono          gauge   as que passaram a margem e continuam no cofre
 * cofre_sem_dono_ligado   gauge   1 se há o que procurar; sem o token de leitura e sem nenhuma ligação tentada, 0
 * ```
 *
 * **Só conta.** Revogar pede três coisas juntas: `KAMBA_COFRE_SEM_DONO=revogar`, o *token* de escrita do
 * projecto neste processo, que nenhum ambiente lhe dá, e não ser `prod`. Lá é ordem do fundador, e chega por
 * uma alteração a este ficheiro.
 *
 * Uma volta que falha tira a primeira série, e a regra `cofre_sem_dono_por_medir` vê a falta. Nem o registo
 * nem as métricas levam um nome: quais são lê-se na `platform.cofre_sem_dono`.
 *
 * Sem o *token* de leitura não há volta. Enquanto nenhuma loja tentou ligar o número, o projecto está vazio e
 * isso é o normal; a partir da primeira tentativa é uma contagem que falta, e a mesma regra avisa.
 */

import type { Logger } from "@kamba/core-ts/logger";
import { LeituraIncompletaError, voltaDoSemDono, type PortasDoSemDono } from "@kamba/core-ts/onboarding";
import {
  DopplerGravador,
  EnvSecretProvider,
  EscritorPeloGravador,
  FAMILIAS_DOS_TOKENS_DO_WABA,
  leitorDoProjectoDoWaba,
  REF_DA_ESCRITA_DO_WABA,
  SecretAusenteError,
  transporteDeEscritaPorFetch,
  type Ambiente,
  type Transporte,
  type TransporteDeEscrita,
} from "@kamba/core-ts/secrets";

/** Quatro voltas por dia: a margem é de 24 h, e uma volta falhada não a atrasa um dia. ***Proposta***. */
export const INTERVALO_DO_SEM_DONO_MS = 6 * 3_600_000;

export const VARIAVEL_DO_SEM_DONO = "KAMBA_COFRE_SEM_DONO";

type Registo = Pick<Logger, "info" | "warn" | "error">;

/** Alguma loja já tentou ligar o número pelo Embedded Signup, e pode ter deixado um segredo no projecto. */
export const SQL_HOUVE_LIGACAO = "SELECT EXISTS (SELECT 1 FROM platform.channel_onboarding) AS houve";

/** As portas da volta, ou `null` sem o *token* de leitura do projecto. */
export async function semDonoDoCofre(o: {
  readonly lote: PortasDoSemDono["sql"];
  readonly ambiente: Ambiente;
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly log: Registo;
  readonly transporte?: Transporte;
  readonly transporteDeEscrita?: TransporteDeEscrita;
}): Promise<PortasDoSemDono | null> {
  const base = new EnvSecretProvider({ ambiente: o.ambiente, env: { ...o.env } });
  const leitor = await leitorDoProjectoDoWaba({ base, env: o.env, ...(o.transporte === undefined ? {} : { transporte: o.transporte }) });
  if (leitor === null) {
    o.log.info({ outcome: "cofre_sem_dono_desligado" });
    return null;
  }
  const soContar = { sql: o.lote, nomes: () => leitor.nomes() };
  if (o.env[VARIAVEL_DO_SEM_DONO]?.trim() !== "revogar") return soContar;
  const recusar = (motivo: string) => {
    o.log.error({ outcome: "cofre_sem_dono_so_conta", error_code: motivo });
    return soContar;
  };
  if (o.ambiente === "prod") return recusar("revogar_por_ordenar");
  let token: string;
  try {
    token = await base.get(REF_DA_ESCRITA_DO_WABA); // kamba:secrets-inventory dinamico a constante REF_DA_ESCRITA_DO_WABA do tokens_do_waba.ts e a dona do nome; alcanca doppler_meta_tokens_escrita
  } catch (erro) {
    if (erro instanceof SecretAusenteError) return recusar("sem_token_de_escrita");
    throw erro;
  }
  const escritor = new EscritorPeloGravador(
    new DopplerGravador({
      ambiente: o.ambiente,
      projecto: leitor.projecto,
      config: leitor.config,
      tokenServico: token,
      transporte: o.transporteDeEscrita ?? transporteDeEscritaPorFetch,
      familias: FAMILIAS_DOS_TOKENS_DO_WABA,
    }),
  );
  return { ...soContar, revogar: (ref) => escritor.revogar(ref) };
}

export class MetricaDoSemDono {
  #ligado = false;
  #maduros: number | null = null;

  /** Uma volta e a sua linha de registo; os números estão na métrica. Nunca levanta. */
  async volta(portas: PortasDoSemDono, log: Registo): Promise<void> {
    this.#ligado = true;
    try {
      const r = await voltaDoSemDono(portas);
      this.#maduros = r.maduros;
      if (r.acimaDoTecto) log.error({ outcome: "cofre_sem_dono_acima_do_tecto", error_code: "cofre_sem_dono_acima_do_tecto" });
      else if (r.semDono > 0) log.warn({ outcome: r.revogados > 0 ? "cofre_sem_dono_revogado" : "cofre_sem_dono_visto" });
      else log.info({ outcome: "cofre_sem_dono_em_dia" });
    } catch (erro) {
      this.#maduros = null;
      log.error({
        outcome: "cofre_sem_dono_falhou",
        error_code: erro instanceof LeituraIncompletaError ? erro.motivo : erro instanceof Error ? erro.name : "desconhecido",
      });
    }
  }

  /** A volta de quem não tem o *token* de leitura: diz se já faz falta. Nunca levanta. */
  async semLeitura(sql: PortasDoSemDono["sql"], log: Registo): Promise<void> {
    try {
      const { rows } = await sql.query<{ houve: boolean }>(SQL_HOUVE_LIGACAO);
      this.#ligado = rows[0]?.houve === true;
      if (this.#ligado) log.error({ outcome: "cofre_sem_dono_falhou", error_code: "sem_token_de_leitura" });
    } catch (erro) {
      log.error({ outcome: "cofre_sem_dono_falhou", error_code: erro instanceof Error ? erro.name : "desconhecido" });
    }
  }

  exposicao(): string {
    const contagem = this.#maduros === null ? "" : `cofre_sem_dono ${this.#maduros}\n`;
    return (
      "# HELP cofre_sem_dono Credenciais do cofre que nada na base aponta ha pelo menos 24 horas.\n# TYPE cofre_sem_dono gauge\n" +
      contagem +
      "# HELP cofre_sem_dono_ligado 1 se ha credenciais sem dono a procurar neste ambiente.\n# TYPE cofre_sem_dono_ligado gauge\n" +
      `cofre_sem_dono_ligado ${this.#ligado ? 1 : 0}\n`
    );
  }
}

/** A do processo: a volta escreve-a e o `/metrics` serve-a. */
export const SEM_DONO = new MetricaDoSemDono();
