/**
 * O *job* da fila de revisão (KAM-196, critério 6).
 *
 * «A fila corre num *job* nomeado com credenciais de lote: `drenarTriagem` e
 * `alertarSla` agendados, `amostrar` chamado sobre cada aprovação automática (a
 * que o KAM-092 conhece), `reaplicarEfeitos` sobre as decisões cujo efeito
 * falhou, e as métricas do §3.61 servidas.»
 *
 * ```text
 * correr()              uma volta: drenar, alertar, reaplicar, medir
 * agendar(ms)           a volta a cada intervalo; devolve o que a pára
 * aprovacaoAutomatica   o gancho do KAM-092: amostra uma aprovação automática
 * efeitoFalhou(caso)    quem decidiu e viu um efeito falhar marca o caso aqui
 * ```
 *
 * ## Cada passo corre mesmo que o anterior falhe
 *
 * Um alerta que rebenta não pode deixar a triagem por drenar, nem um efeito
 * por reaplicar deixar as métricas paradas. Cada passo tem o seu `try`, e o
 * resultado da volta diz quais falharam, por **nome do passo** — nunca pela
 * mensagem do erro, que pode trazer o que não deve sair.
 *
 * ## O que é «um efeito que falhou»
 *
 * A decisão e os efeitos não são uma transacção (ver `reaplicarEfeitos` no
 * `./servico.ts`): o caso fecha, e depois a fase do onboarding, o screening e o
 * aviso podem falhar. Quem sabe disso é quem chamou `decidir` e viu o erro, e
 * marca o caso aqui. O ciclo reaplica-o; um caso que afinal não fechou (`estado_invalido`)
 * ou que não existe sai da lista, porque não há efeito a reaplicar; qualquer
 * outro erro deixa-o na lista para a volta seguinte.
 *
 * **Desde o KAM-198 o serviço marca o caso ele próprio**, antes de correr os
 * efeitos (`efeitos` nas dependências do `ServicoDeRevisao`), e a lista vive na
 * base (`EfeitosPorReaplicarSql`, coluna `review_case.efeito_pendente_at` da
 * revisão `0053`): sobrevive a um reinício, e a um processo que morra entre a
 * decisão e os efeitos. O `efeitoFalhou` fica para quem monta o serviço sem
 * essa porta.
 *
 * ## Quem o corre
 *
 * O processo de lote do onboarding (KAM-198,
 * `services/onboarding-web/src/lote.ts`): agenda-o com credenciais de lote,
 * serve as métricas em `/metrics` e dá ao KAM-092 o gancho do `amostrar`.
 */

import { AvancoComFalhasError } from "../provisioning/avanco.ts";

import type { Feriados } from "./sla.ts";
import { FERIADOS_POR_OMISSAO } from "./sla.ts";
import {
  AprovacaoEmFaltaError,
  CasoInexistenteError,
  RevisaoRecusadaError,
  type EfeitosPorReaplicar,
} from "./contrato.ts";
import { VarrimentoComFalhasError } from "./entradas.ts";
import { MetricasDaRevisao, type Contador, type LinhaDaVista } from "./metricas.ts";
import { SQL_NOMES_PARADOS } from "./nomes.ts";
import type { ResultadoDaAbertura, ServicoDeRevisao } from "./servico.ts";
import { SQL_CASOS_PARADOS, SQL_CONTADORES, SQL_CONTAS_POR_CONFIRMAR, SQL_CONTAS_POR_SUSPENDER, SQL_LIMITACOES_PARADAS, SQL_VISTA_SLA, type ClienteSql } from "./sql.ts";

/** O que as métricas lêem da fila: a `v_review_sla` e o `SQL_CONTADORES`. */
export interface LeitorDaFila {
  vista(): Promise<readonly LinhaDaVista[]>;
  contadores(): Promise<readonly Contador[]>;
  /** Os nomes de produtos à espera há tempo a mais (KAM-503). */
  nomesParados(): Promise<number>;
  /** As lojas à espera, há tempo a mais, de que uma pessoa decida se ficam limitadas (KAM-529). */
  limitacoesParadas(): Promise<number>;
  casosParados(): Promise<number>;
  contasPorConfirmar(): Promise<number>;
  contasPorSuspender(): Promise<number>;
}

/**
 * A lista em memória: a dos ensaios, e a de quem não tem base. Num processo, a
 * que serve é a `EfeitosPorReaplicarSql` (`./sql.ts`), que sobrevive a um
 * reinício (KAM-198).
 */
export class EfeitosPorReaplicarEmMemoria implements EfeitosPorReaplicar {
  readonly #ids = new Set<string>();

  async marcar(casoId: string): Promise<void> {
    this.#ids.add(casoId);
  }

  async pendentes(limite: number): Promise<readonly string[]> {
    return [...this.#ids].slice(0, limite);
  }

  async resolver(casoId: string): Promise<void> {
    this.#ids.delete(casoId);
  }
}

/** Os passos de uma volta. É por estes nomes que uma falha se diz. */
export const PASSOS_DO_CICLO = ["nomes", "drenar", "alertar", "reaplicar", "aprovar", "provisionar", "medir"] as const;
export type PassoDoCiclo = (typeof PASSOS_DO_CICLO)[number];

export interface ResultadoDoCiclo {
  /** Casos abertos para nomes de produtos que esperam por uma pessoa (KAM-503). */
  readonly nomes: number;
  readonly entraram: number;
  readonly alertas: number;
  readonly reaplicados: number;
  /** Casos cujo efeito voltou a falhar e ficam para a volta seguinte. */
  readonly porReaplicar: number;
  /** Onboardings que o varrimento aprovou nesta volta (KAM-201). */
  readonly aprovados: number;
  /** Avanços do caso que o varrimento do provisionamento fez nesta volta (KAM-215). */
  readonly provisionados: number;
  readonly falhas: readonly PassoDoCiclo[];
}

/** O que o ciclo usa do serviço. */
export type ServicoDoCiclo = Pick<ServicoDeRevisao, "drenarTriagem" | "alertarSla" | "reaplicarEfeitos" | "amostrar">;

export interface OpcoesDoCiclo {
  readonly servico: ServicoDoCiclo;
  readonly leitor: LeitorDaFila;
  readonly efeitos?: EfeitosPorReaplicar;
  readonly metricas?: MetricasDaRevisao;
  readonly feriados?: Feriados;
  /** Quantos casos da triagem, e quantos efeitos, numa volta. */
  readonly limite?: number;
  /** Abre os casos dos nomes de produtos por rever (KAM-503, `abrirNomes`). Sem ele, o passo não faz nada. */
  readonly nomes?: (limite: number) => Promise<number>;
  /**
   * O varrimento das aprovações (KAM-201, `varrerAprovacoes`): corre depois da
   * reaplicação e devolve quantos aprovou. Sem ele, o passo não faz nada.
   */
  readonly aprovar?: (limite: number) => Promise<number>;
  /**
   * O varrimento do provisionamento (KAM-215, `varrerProvisionamentos`): corre
   * depois das aprovações, para que um caso aprovado nesta volta avance na
   * mesma, e devolve quantos avanços fez. Sem ele, o passo não faz nada.
   */
  readonly provisionar?: (limite: number) => Promise<number>;
}

export class CicloDaFila {
  readonly metricas: MetricasDaRevisao;
  readonly efeitos: EfeitosPorReaplicar;
  readonly #o: OpcoesDoCiclo;
  #aCorrer: Promise<ResultadoDoCiclo> | null = null;

  constructor(opcoes: OpcoesDoCiclo) {
    this.#o = opcoes;
    this.metricas = opcoes.metricas ?? new MetricasDaRevisao();
    this.efeitos = opcoes.efeitos ?? new EfeitosPorReaplicarEmMemoria();
  }

  /**
   * Uma volta. **Duas voltas não se sobrepõem**: uma chamada durante outra
   * devolve a que já corre, em vez de drenar a mesma triagem duas vezes.
   */
  correr(): Promise<ResultadoDoCiclo> {
    if (this.#aCorrer !== null) return this.#aCorrer;
    this.#aCorrer = this.#volta().finally(() => {
      this.#aCorrer = null;
    });
    return this.#aCorrer;
  }

  async #volta(): Promise<ResultadoDoCiclo> {
    const limite = this.#o.limite ?? 500;
    const falhas: PassoDoCiclo[] = [];
    let entraram = 0;
    let alertas = 0;
    let reaplicados = 0;
    let porReaplicar = 0;
    let aprovados = 0;
    let provisionados = 0;
    let nomes = 0;
    try {
      if (this.#o.nomes !== undefined) nomes = await this.#o.nomes(limite);
    } catch {
      falhas.push("nomes");
    }
    try {
      entraram = await this.#o.servico.drenarTriagem(limite);
    } catch {
      falhas.push("drenar");
    }
    try {
      alertas = await this.#o.servico.alertarSla();
    } catch {
      falhas.push("alertar");
    }
    try {
      for (const id of await this.efeitos.pendentes(limite)) {
        try {
          await this.#o.servico.reaplicarEfeitos(id);
          await this.efeitos.resolver(id);
          reaplicados++;
        } catch (erro) {
          if (
            erro instanceof CasoInexistenteError ||
            // Esperar pelo aceite não é efeito a repetir: o varrimento aprova
            // quando ele chegar (KAM-201, achado 4).
            erro instanceof AprovacaoEmFaltaError ||
            (erro instanceof RevisaoRecusadaError && erro.motivo === "estado_invalido")
          ) {
            await this.efeitos.resolver(id);
          } else {
            porReaplicar++;
            // **Para o fim da fila** (KAM-198, achado 1 da revisão adversarial):
            // a marca renova-se, e um efeito que nunca sai — o aviso sem via —
            // deixa de ficar à cabeça dos pendentes para sempre, à frente de
            // todos os que vieram depois. Sobre a base, a marca nova também só
            // volta depois da carência.
            await this.efeitos.marcar(id);
          }
        }
      }
      if (porReaplicar > 0) falhas.push("reaplicar");
    } catch {
      falhas.push("reaplicar");
    }
    try {
      if (this.#o.aprovar !== undefined) aprovados = await this.#o.aprovar(limite);
    } catch (erro) {
      if (erro instanceof VarrimentoComFalhasError) aprovados = erro.aprovados;
      falhas.push("aprovar");
    }
    try {
      if (this.#o.provisionar !== undefined) provisionados = await this.#o.provisionar(limite);
    } catch (erro) {
      if (erro instanceof AvancoComFalhasError) provisionados = erro.avancados;
      falhas.push("provisionar");
    }
    try {
      const { leitor } = this.#o;
      const [vista, contadores, nomesParados, limitacoesParadas, casosParados, contasPorConfirmar, contasPorSuspender] = await Promise.all([
        leitor.vista(),
        leitor.contadores(),
        leitor.nomesParados(),
        leitor.limitacoesParadas(),
        leitor.casosParados(),
        leitor.contasPorConfirmar(),
        leitor.contasPorSuspender(),
      ]);
      this.metricas.actualizar(vista, contadores, this.#o.feriados ?? FERIADOS_POR_OMISSAO);
      this.metricas.nomesParados = nomesParados;
      this.metricas.limitacoesParadas = limitacoesParadas;
      this.metricas.casosParados = casosParados;
      this.metricas.contasPorConfirmar = contasPorConfirmar;
      this.metricas.contasPorSuspender = contasPorSuspender;
    } catch {
      // Sem leitura as séries saem, e os alertas dão pela falta delas.
      this.metricas.nomesParados = null;
      this.metricas.limitacoesParadas = null;
      this.metricas.casosParados = null;
      this.metricas.contasPorConfirmar = null;
      this.metricas.contasPorSuspender = null;
      falhas.push("medir");
    }
    return { nomes, entraram, alertas, reaplicados, porReaplicar, aprovados, provisionados, falhas };
  }

  /** Marca um caso cujo efeito falhou depois de ele fechar. */
  efeitoFalhou(casoId: string): Promise<void> {
    return this.efeitos.marcar(casoId);
  }

  /**
   * O gancho da aprovação automática. Quem a conhece é o KAM-092, e é ele que o
   * chama; aqui só se passa ao `amostrar`, que decide se a aprovação entra na
   * amostra.
   */
  aprovacaoAutomatica(onboardingId: string, tenantId: string): Promise<ResultadoDaAbertura | null> {
    return this.#o.servico.amostrar(onboardingId, tenantId);
  }

  /**
   * Corre uma volta a cada `intervaloMs`, e devolve a função que pára. O
   * temporizador não segura o processo (`unref`), e o resultado de cada volta
   * vai para `aoTerminar` — um passo que falhou diz-se lá, não se engole.
   */
  agendar(intervaloMs: number, aoTerminar: (r: ResultadoDoCiclo) => void): () => void {
    if (!Number.isInteger(intervaloMs) || intervaloMs < 1_000) throw new RangeError("intervalo do ciclo abaixo de 1 s");
    const t = setInterval(() => {
      void this.correr().then(aoTerminar);
    }, intervaloMs);
    t.unref();
    return () => clearInterval(t);
  }
}

interface LinhaSqlDaVista {
  tipo: LinhaDaVista["tipo"];
  estado: LinhaDaVista["estado"];
  fila_at: Date | string;
  primeira_decisao_at: Date | string | null;
}

interface LinhaSqlDoContador {
  tipo: Contador["tipo"];
  motivo: string;
  decisao: Contador["decisao"];
  n: number;
}

const data = (v: Date | string): Date => (v instanceof Date ? v : new Date(v));

/**
 * O leitor das métricas sobre a base, pelas duas consultas que a `0048` já
 * serve (`SQL_VISTA_SLA`, `SQL_CONTADORES`). Corre com as credenciais de lote,
 * como a `RevisaoSql`: só o lote e a auditoria lêem a vista.
 */
export class LeitorDaFilaSql implements LeitorDaFila {
  readonly #cliente: ClienteSql;

  constructor(cliente: ClienteSql) {
    this.#cliente = cliente;
  }

  async vista(): Promise<readonly LinhaDaVista[]> {
    const r = await this.#cliente.query<LinhaSqlDaVista>(SQL_VISTA_SLA);
    return r.rows.map((l) => ({
      tipo: l.tipo,
      estado: l.estado,
      filaEm: data(l.fila_at),
      primeiraDecisaoEm: l.primeira_decisao_at === null ? null : data(l.primeira_decisao_at),
    }));
  }

  async nomesParados(): Promise<number> {
    return Number((await this.#cliente.query<{ n: number }>(SQL_NOMES_PARADOS)).rows[0]!.n);
  }

  async limitacoesParadas(): Promise<number> {
    return Number((await this.#cliente.query<{ n: number }>(SQL_LIMITACOES_PARADAS)).rows[0]!.n);
  }

  async casosParados(): Promise<number> {
    return Number((await this.#cliente.query<{ n: number }>(SQL_CASOS_PARADOS)).rows[0]!.n);
  }

  async contasPorConfirmar(): Promise<number> {
    return Number((await this.#cliente.query<{ n: number }>(SQL_CONTAS_POR_CONFIRMAR)).rows[0]!.n);
  }

  async contasPorSuspender(): Promise<number> {
    return Number((await this.#cliente.query<{ n: number }>(SQL_CONTAS_POR_SUSPENDER)).rows[0]!.n);
  }

  async contadores(): Promise<readonly Contador[]> {
    const r = await this.#cliente.query<LinhaSqlDoContador>(SQL_CONTADORES);
    return r.rows.map((l) => ({ tipo: l.tipo, motivo: l.motivo, decisao: l.decisao, n: Number(l.n) }));
  }
}
