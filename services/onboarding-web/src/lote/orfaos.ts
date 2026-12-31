/**
 * A comparação nocturna do que existe lá fora com as lojas da base (KAM-537), no `onboarding-lote`.
 *
 * ```text
 * recursos_orfaos{recurso}                          gauge   os que não são de loja nenhuma; sem leitura não há série
 * recursos_orfaos_lido_timestamp_seconds{recurso}   gauge   a hora da última leitura inteira, ou 0
 * recursos_orfaos_ligado                            gauge   1 se este processo os procura (com a criação de lojas ligada)
 * ```
 *
 * **Só conta: nada se apaga aqui.** O registo diz de que loja era cada um, pelo `tenant_id`, e mais nada: nem o nome do
 * segredo, nem o valor, nem o nome do negócio. O que fazer com cada um está em `docs/runbooks/recurso-orfao.md`.
 *
 * O relógio anda de hora a hora. A comparação corre no arranque e uma vez por noite, e só repete na mesma noite se
 * alguma lista falhou.
 */

import type { Logger } from "@kamba/core-ts/logger";
import {
  RECURSOS_DE_UMA_LOJA,
  procurarOrfaos,
  type ClienteSql,
  type FontesDosOrfaos,
  type RecursoDeUmaLoja,
} from "@kamba/core-ts/provisioning";

export const INTERVALO_DOS_ORFAOS_MS = 3_600_000;

/** A noite começa às 03:00 UTC, depois das limpezas da base (*proposta*). */
export const HORA_DA_NOITE_UTC = 3;

/** Quantos se dizem no registo, por recurso. O número certo está na métrica. */
export const LINHAS_POR_RECURSO = 20;

const noiteDe = (agora: number): number => Math.floor((agora / 3_600_000 - HORA_DA_NOITE_UTC) / 24);

export class MetricaDosOrfaos {
  readonly #contagens = new Map<RecursoDeUmaLoja, number>();
  readonly #lidos = new Map<RecursoDeUmaLoja, number>(RECURSOS_DE_UMA_LOJA.map((r) => [r, 0]));
  #ligado = false;
  #noite: number | null = null;

  /** Uma volta do relógio. Nunca levanta. Sem `fontes`, a criação está ligada e por configurar: ninguém lê, e o alerta tem de o ver. */
  async volta(sql: ClienteSql, fontes: FontesDosOrfaos | null, log: Pick<Logger, "info" | "warn" | "error">, agora: () => number = Date.now): Promise<void> {
    this.#ligado = true;
    if (fontes === null) return log.error({ outcome: "orfaos_por_ler", error_code: "sem_configuracao" });
    const noite = noiteDe(agora());
    if (this.#noite === noite) return;
    try {
      const lidos = await procurarOrfaos({ sql, fontes });
      let inteira = true;
      for (const recurso of RECURSOS_DE_UMA_LOJA) {
        const r = lidos[recurso];
        if ("falha" in r) {
          inteira = false;
          this.#contagens.delete(recurso);
          log.error({ outcome: `orfaos_por_ler_${recurso}`, error_code: r.falha });
          continue;
        }
        this.#contagens.set(recurso, r.orfaos.length);
        this.#lidos.set(recurso, Math.floor(agora() / 1000));
        for (const o of r.orfaos.slice(0, LINHAS_POR_RECURSO)) {
          log.warn({
            outcome: `orfao_${recurso}`,
            ...(o.tenantId === null ? {} : { tenant_id: o.tenantId }),
            ...(o.conta === undefined ? {} : { error_code: `conta_${o.conta}` }),
          });
        }
      }
      if (inteira) {
        this.#noite = noite;
        log.info({ outcome: "orfaos_comparados" });
      }
    } catch (erro) {
      this.#contagens.clear();
      const motivo = (erro as { motivo?: unknown } | null)?.motivo;
      log.error({ outcome: "orfaos_por_ler", error_code: typeof motivo === "string" ? motivo : erro instanceof Error ? erro.name : "desconhecido" });
    }
  }

  exposicao(): string {
    const serie = (nome: string, ajuda: string, valores: ReadonlyMap<RecursoDeUmaLoja, number>): string =>
      `# HELP ${nome} ${ajuda}\n# TYPE ${nome} gauge\n` + [...valores].map(([r, v]) => `${nome}{recurso="${r}"} ${v}\n`).join("");
    return (
      serie("recursos_orfaos", "Chaves, contas e segredos que nao sao de loja nenhuma, por recurso.", this.#contagens) +
      serie("recursos_orfaos_lido_timestamp_seconds", "Hora da ultima leitura inteira de cada recurso, ou 0.", this.#lidos) +
      "# HELP recursos_orfaos_ligado 1 se este ambiente procura os recursos sem loja.\n# TYPE recursos_orfaos_ligado gauge\n" +
      `recursos_orfaos_ligado ${this.#ligado ? 1 : 0}\n`
    );
  }
}

/** A do processo: a volta escreve-a e o `/metrics` serve-a. */
export const ORFAOS = new MetricaDosOrfaos();
