/**
 * O ciclo do off-boarding no processo de lote (KAM-210, critério 1).
 *
 * ```text
 * uma volta   lê as fases deste lado que já podem correr, corre-as por tenant e
 *             pela ordem do calendário, e recalcula as métricas das sete fases
 * ```
 *
 * ## Que fases, e quando
 *
 * As quatro fases deste lado são as do `encerramento.ts`. A `verificacao` corre-a
 * o pedido, e não o ciclo. As outras três, pela base:
 *
 *   canal       logo no D0: `pendente` ou `em_curso`
 *   pendentes   logo no D0, e outra vez a cada volta enquanto houver o que fechar
 *   revogacao   a partir do D7, com a exportação e o canal concluídos
 *
 * A `exportacao`, a `purga` e o `certificado` são do lado dos dados
 * (`libs/py-core/src/kamba_core/offboarding/`), que as corre pelo `correr_volta`
 * — e esse ainda não tem processo que o chame (credor KAM-218). **As métricas são das sete**:
 * a contagem lê a tabela inteira, e o alerta de uma fase parada vê-a onde ela
 * estiver, seja qual for o processo que a corre.
 *
 * **E o resto da purga** (KAM-332): no D30, antes da purga do lado dos dados, a
 * conta do Chatwoot e os trabalhos da fila do tenant (`purga_externa.ts`), que
 * pedem o `chatwoot_platform_token` e a fila, que só este processo tem.
 *
 * ## Só o pedido vivo
 *
 * A consulta das fases por correr exige a `verificacao` concluída e sem
 * `cancelado_at`, que é a mesma pergunta do `exigirPedidoVivo` — e a fase
 * pergunta-a outra vez sob trinco, porque um cancelamento pode acabar entre as
 * duas.
 *
 * ## Uma fase que falha não pára as outras
 *
 * Como no `CicloDoTrust`: cada chamada tem o seu `try`, e o resultado diz quais
 * falharam **pelo nome da fase**, nunca pela mensagem nem pelo tenant (`OBS-I`).
 * Uma fase que falha fica onde estava — `pendente` ou `em_curso` — e a volta
 * seguinte tenta-a outra vez: cada uma é idempotente e retoma no passo seguinte
 * (KAM-098, critério 9). Se continuar a falhar, passa o prazo e a folga, e o
 * alerta `offboarding_fase_parada` dispara.
 *
 * ## Uma ligação por chamada
 *
 * As fases abrem e fecham as suas transacções (`BEGIN`/`COMMIT`) numa ligação
 * só; num conjunto, cada `query` podia ir a uma ligação diferente. Cada chamada
 * pede a sua ao conjunto do `kamba_batch` e devolve-a com o erro, para o `pg` a
 * descartar em vez de a dar ao próximo com uma transacção aberta.
 */

import { comBatch } from "../tenant_guard/index.ts";
import type { ConjuntoSql } from "../revisao/sql.ts";
import { DIAS_DE_CANCELAMENTO, ESTADOS_DA_FASE, FASES, type CanalDaMeta, type EstadoDaFase, type Fase, type PortasDaRevogacao } from "./contrato.ts";
import type { PortaDosTelefones } from "./telefones.ts";
import { desligarCanal, revogar, verificarPendentes, type ClienteSql } from "./encerramento.ts";
import { PurgaEmCursoError, purgarExternas, SQL_PURGAS_EXTERNAS_POR_CORRER, UNIDADES_DA_PURGA_EXTERNA, type PortasDaPurgaExterna } from "./purga_externa.ts";
import { FASES_DO_CICLO, type FaseDoCiclo, type MetricasDoOffboarding } from "./metricas.ts";

/** Uma volta a cada 15 minutos: o prazo mais curto que este ciclo mede é de um dia (*proposta*). */
export const INTERVALO_DO_OFFBOARDING_POR_OMISSAO_MS = 900_000;

/**
 * Quanto uma fase pode passar do prazo antes de contar como parada, em horas.
 * Cobre a volta deste ciclo e a do lado dos dados com folga larga. *Proposta*.
 */
export const FOLGA_DA_FASE_HORAS = 24;

/**
 * As fases deste lado que já podem correr, pela ordem do D0 e do calendário.
 *
 * A revogação só entra a partir do D7 (`$2` dias depois do D0) e com a exportação
 * e o canal concluídos — as condições do `revogar`, que as volta a perguntar sob
 * trinco. **Sem `LIMIT`**: uma fase que falha em todas as voltas (uma porta sem
 * adaptador) continua a ser listada, e com um limite os pedidos mais antigos
 * tapavam os novos para sempre (achado 2 da revisão adversarial). Os
 * encerramentos em curso são poucos por natureza, e uma porta sem adaptador falha
 * sem rede.
 */
export const SQL_FASES_POR_CORRER = `
  SELECT o.tenant_id::text AS tenant_id, o.fase
    FROM platform.offboarding_run o
    JOIN platform.offboarding_run v
      ON v.tenant_id = o.tenant_id AND v.fase = 'verificacao'
   WHERE v.estado = 'concluida'
     AND NOT (v.resultado ? 'cancelado_at')
     AND o.fase IN ('canal', 'pendentes', 'revogacao')
     AND o.estado IN ('pendente', 'em_curso')
     AND (o.fase <> 'revogacao' OR (
           v.prazo_at + make_interval(days => $2) <= $1
           AND EXISTS (SELECT 1 FROM platform.offboarding_run x
                        WHERE x.tenant_id = o.tenant_id AND x.fase = 'exportacao' AND x.estado = 'concluida')
           AND EXISTS (SELECT 1 FROM platform.offboarding_run c
                        WHERE c.tenant_id = o.tenant_id AND c.fase = 'canal' AND c.estado = 'concluida')))
   ORDER BY v.prazo_at, o.tenant_id, array_position(ARRAY['canal', 'pendentes', 'revogacao'], o.fase)
`;

/**
 * A contagem das sete fases, por estado, e quantas estão **paradas**:
 *
 *   falhada                       sempre
 *   em_curso                      com o prazo passado há mais do que a folga (a letra do critério)
 *   pendente                      idem, **e só se as anteriores concluíram** — a fase podia
 *                                 correr e não correu (uma porta sem adaptador falha antes
 *                                 de a pôr `em_curso`, e sem esta linha o caso mais comum
 *                                 não dava alerta). A fase que espera outra não conta: conta
 *                                 a que está à frente dela, e não a cascata inteira.
 *
 * A `suspensa_disputa` não está parada: espera uma disputa, e é o que deve fazer — e
 * o certificado atrás dela também não (achado 3 da revisão adversarial). As
 * anteriores de cada fase são as do calendário: o canal e os pendentes depois da
 * verificação, a exportação depois dos pendentes, a revogação depois da exportação
 * e do canal, a purga depois da revogação, o certificado depois da purga.
 */
export const SQL_CONTAGEM_DAS_FASES = `
  SELECT o.fase, o.estado, count(*)::int AS n,
         count(*) FILTER (
           WHERE o.estado = 'falhada'
              OR (o.estado = 'em_curso' AND o.prazo_at + make_interval(hours => $2) < $1)
              OR (o.estado = 'pendente' AND o.prazo_at + make_interval(hours => $2) < $1
                  AND NOT EXISTS (
                    SELECT 1 FROM platform.offboarding_run a
                     WHERE a.tenant_id = o.tenant_id AND a.estado <> 'concluida'
                       AND a.fase = ANY (CASE o.fase
                             WHEN 'canal' THEN ARRAY['verificacao']
                             WHEN 'pendentes' THEN ARRAY['verificacao']
                             WHEN 'exportacao' THEN ARRAY['pendentes']
                             WHEN 'revogacao' THEN ARRAY['exportacao', 'canal']
                             WHEN 'purga' THEN ARRAY['revogacao']
                             WHEN 'certificado' THEN ARRAY['purga']
                             ELSE ARRAY[]::text[] END)))
         )::int AS paradas
    FROM platform.offboarding_run o
   GROUP BY o.fase, o.estado
`;

/**
 * Uma porta sem adaptador neste ambiente. A fase que precisa dela **falha**, e
 * fica onde estava: um encerramento «feito» sem a Meta ter recebido nada era o
 * defeito que este ticket fecha. O alerta da fase parada di-lo à equipa.
 */
export class PortaSemAdaptadorError extends Error {
  override readonly name = "PortaSemAdaptadorError";

  constructor(porta: string) {
    super(`a porta ${porta} do off-boarding nao tem adaptador neste processo`);
  }
}

function semAdaptador(porta: string): () => Promise<never> {
  return async () => {
    throw new PortaSemAdaptadorError(porta);
  };
}

/**
 * O canal da Meta sem adaptador: o que o processo de lote monta enquanto não
 * houver leitor do cofre para o *token* de cada WABA (ver `meta.ts`).
 */
export const CANAL_SEM_ADAPTADOR: CanalDaMeta = {
  numeroDoTenant: semAdaptador("meta"),
  subscreverWebhooks: semAdaptador("meta"),
  cancelarSubscricao: semAdaptador("meta"),
  removerRota: semAdaptador("meta"),
  apagarWaba: semAdaptador("meta"),
  apagarNumero: semAdaptador("meta"),
};

/**
 * As portas da revogação sem adaptador. As da saga (o `revogar` da chave, o
 * canal da Medusa e a *inbox*) **só se chamam quando a saga deixou o recurso**
 * (`external_id` no `provisioning_step`); sem ele, o passo é `sem_recurso`. As
 * três do KAM-233 chamam-se **sempre**: a chave pelo alias, a conta de
 * atendimento e as sessões do painel não dependem da saga. Um processo montado
 * com estas portas pára a fase `revogacao` no primeiro desses passos, com alerta,
 * em vez de encerrar o tenant com a chave viva.
 */
export const REVOGACAO_SEM_ADAPTADOR: PortasDaRevogacao = {
  chaveDeLlm: { revogarDoTenant: semAdaptador("litellm") },
  canalDeComercio: { arquivar: semAdaptador("medusa") },
  inbox: { desligar: semAdaptador("chatwoot") },
  contaDeAtendimento: { archiveAccount: semAdaptador("chatwoot") },
  sessoesDoPainel: { revogarDoTenant: semAdaptador("painel") },
};

/**
 * Os telefones sem adaptador: o fecho dos `pendentes` pára nele, com alerta, em
 * vez de deixar a exportação correr sem a colecção que ela exige (KAM-233).
 */
export const TELEFONES_SEM_ADAPTADOR: PortaDosTelefones = {
  entregar: semAdaptador("telefones"),
};

/**
 * O resto da purga sem adaptador: o passo falha em cada unidade, e a purga do
 * lado dos dados espera por ele sem apagar a `handoff_accounts` (KAM-332).
 */
export const PURGA_SEM_ADAPTADOR: PortasDaPurgaExterna = {
  chatwoot: { apagarConta: semAdaptador("chatwoot") },
  fila: { removerDoTenant: semAdaptador("fila") },
  segredos: { apagarDoTenant: semAdaptador("segredos") },
};

/** As portas que as fases deste lado usam. As da revogação são as da saga. */
export interface PortasDoCiclo {
  readonly canal: CanalDaMeta;
  readonly revogacao: PortasDaRevogacao;
  /** Os telefones dos clientes para a exportação, no fecho dos `pendentes` (KAM-233). */
  readonly telefones: PortaDosTelefones;
  /**
   * O resto da purga deste lado, no D30 (KAM-332): a conta do Chatwoot e os
   * trabalhos da fila (`purga_externa.ts`). Sem ela o passo não corre, e a purga
   * do lado dos dados fica à espera dele, sem concluir: o alerta da fase parada
   * di-lo. O processo de lote monta-a sempre (`portasDoOffboarding`).
   */
  readonly purga?: PortasDaPurgaExterna;
}

export interface OpcoesDoCicloDoOffboarding {
  /** O conjunto de ligações do `kamba_batch`. */
  readonly lote: ConjuntoSql;
  readonly portas: PortasDoCiclo;
  readonly metricas: MetricasDoOffboarding;
  readonly relogio?: () => Date;
}

export interface ResultadoDoCicloDoOffboarding {
  /** Quantas chamadas de fase correram, por fase. `purga` é o passo do KAM-332, e não a fase inteira. */
  readonly feitas: Readonly<Partial<Record<FaseDoCiclo | "purga", number>>>;
  /** As fases que falharam nesta volta, pelo nome, sem repetição. `contagem` se a leitura das métricas falhou. */
  readonly falhas: readonly (FaseDoCiclo | "purga" | "listagem" | "contagem")[];
}

function eDoCiclo(fase: string): fase is FaseDoCiclo {
  return (FASES_DO_CICLO as readonly string[]).includes(fase);
}

export class CicloDoOffboarding {
  readonly #o: OpcoesDoCicloDoOffboarding;
  #aCorrer: Promise<ResultadoDoCicloDoOffboarding> | null = null;

  constructor(o: OpcoesDoCicloDoOffboarding) {
    this.#o = o;
  }

  /** Uma volta. Duas pedidas ao mesmo tempo são uma. */
  correr(): Promise<ResultadoDoCicloDoOffboarding> {
    if (this.#aCorrer !== null) return this.#aCorrer;
    this.#aCorrer = this.#volta().finally(() => {
      this.#aCorrer = null;
    });
    return this.#aCorrer;
  }

  agendar(intervaloMs: number, aoTerminar: (r: ResultadoDoCicloDoOffboarding) => void): () => void {
    if (!Number.isInteger(intervaloMs) || intervaloMs < 1_000) throw new RangeError("intervalo do ciclo abaixo de 1 s");
    const t = setInterval(() => {
      void this.correr().then(aoTerminar);
    }, intervaloMs);
    t.unref();
    return () => clearInterval(t);
  }

  #agora(): Date {
    return this.#o.relogio?.() ?? new Date();
  }

  async #volta(): Promise<ResultadoDoCicloDoOffboarding> {
    const feitas: Partial<Record<FaseDoCiclo | "purga", number>> = {};
    const falhas = new Set<FaseDoCiclo | "purga" | "listagem" | "contagem">();
    const agora = this.#agora();
    let porCorrer: { tenant: string; fase: FaseDoCiclo }[] = [];
    try {
      const { rows } = await this.#o.lote.query(SQL_FASES_POR_CORRER, [agora, DIAS_DE_CANCELAMENTO]);
      porCorrer = rows.flatMap((r) => {
        const fase = String(r.fase);
        return eDoCiclo(fase) ? [{ tenant: String(r.tenant_id), fase }] : [];
      });
    } catch {
      falhas.add("listagem");
    }
    for (const { tenant, fase } of porCorrer) {
      try {
        const desfecho = await this.#comLigacao((bd) => this.#fase(bd, tenant, fase, agora));
        this.#o.metricas.execucao(fase, desfecho);
        feitas[fase] = (feitas[fase] ?? 0) + 1;
      } catch {
        this.#o.metricas.execucao(fase, "falhou");
        falhas.add(fase);
      }
    }
    const purga = this.#o.portas.purga;
    if (purga !== undefined) {
      // KAM-332: sem métricas próprias — a fase `purga` que espera por este passo
      // é a que o alerta da fase parada vê.
      let tenants: string[] = [];
      try {
        const { rows } = await this.#o.lote.query(SQL_PURGAS_EXTERNAS_POR_CORRER, [agora, [...UNIDADES_DA_PURGA_EXTERNA]]);
        tenants = rows.map((r) => String(r.tenant_id));
      } catch {
        falhas.add("purga");
      }
      for (const tenantId of tenants) {
        try {
          const desfecho = await this.#comLigacao((bd) => purgarExternas(bd, { tenantId, portas: purga, agora }));
          if (desfecho === "falhou") falhas.add("purga");
          else feitas.purga = (feitas.purga ?? 0) + 1;
        } catch (erro) {
          // A purga Python a correr no mesmo tenant: a volta seguinte retoma.
          if (!(erro instanceof PurgaEmCursoError)) falhas.add("purga");
        }
      }
    }
    try {
      await this.#contar(agora);
    } catch {
      falhas.add("contagem");
    }
    return { feitas, falhas: [...falhas] };
  }

  async #fase(bd: ClienteSql, tenantId: string, fase: FaseDoCiclo, agora: Date): Promise<"concluida" | "em_curso"> {
    const { portas } = this.#o;
    if (fase === "canal") {
      await desligarCanal(bd, { tenantId, canal: portas.canal, agora });
      return "concluida";
    }
    if (fase === "pendentes") {
      const r = await verificarPendentes(bd, { tenantId, agora, telefones: portas.telefones });
      return r.concluida ? "concluida" : "em_curso";
    }
    await revogar(bd, { tenantId, portas: portas.revogacao, agora });
    return "concluida";
  }

  async #comLigacao<T>(trabalho: (bd: ClienteSql) => Promise<T>): Promise<T> {
    const ligacao = await this.#o.lote.connect();
    let estragada: Error | undefined;
    try {
      // O `ClienteSql` da revisão não declara o `rowCount` que as fases leem; a
      // ligação do `pg` tem-no. São dois tipos para o mesmo objecto (a armadilha
      // dos três `ClienteSql` do `core-ts`, registada no KAM-200).
      return await trabalho(ligacao as unknown as ClienteSql);
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("fase do off-boarding falhou");
      throw erro;
    } finally {
      ligacao.release(estragada);
    }
  }

  async #contar(agora: Date): Promise<void> {
    const ligacao = await this.#o.lote.connect();
    let estragada: Error | undefined;
    try {
      const rows = await comBatch(ligacao, "offboarding_metricas", async () =>
        (await ligacao.query(SQL_CONTAGEM_DAS_FASES, [agora, FOLGA_DA_FASE_HORAS])).rows,
      );
      this.#o.metricas.fixar(
        rows.flatMap((r) => {
          const fase = String(r.fase);
          const estado = String(r.estado);
          if (!(FASES as readonly string[]).includes(fase)) return [];
          if (!(ESTADOS_DA_FASE as readonly string[]).includes(estado)) return [];
          return [{ fase: fase as Fase, estado: estado as EstadoDaFase, n: Number(r.n ?? 0), paradas: Number(r.paradas ?? 0) }];
        }),
      );
    } catch (erro) {
      estragada = erro instanceof Error ? erro : new Error("contagem do off-boarding falhou");
      throw erro;
    } finally {
      ligacao.release(estragada);
    }
  }
}
