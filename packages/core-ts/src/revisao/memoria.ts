/**
 * Duplos em memória da fila de revisão (KAM-089), para os ensaios e para o
 * `onboarding-web` fora de produção.
 *
 * O `FilaDeRevisaoEmMemoria` imita o que a base impõe: a chave de idempotência, a
 * transição só a partir do estado esperado, a tabela de transições do *trigger*
 * e o registo de decisões *append-only*. O que ele **não** imita é a RLS e os
 * privilégios — isso mede-se no `db/tests/test_revisao_schema.py`.
 */

import { randomUUID } from "node:crypto";

import {
  TRANSICOES,
  type CasoDeRevisao,
  type CasoNovo,
  type DecisaoNova,
  type DecisaoRegistada,
  type EstadoDoCaso,
  type Evidencia,
  type FiltroDaFila,
  type OnboardingDaRevisao,
  type OnboardingsDaRevisao,
  type Recomendacao,
  type RegistoDeAuditoria,
  type EventoDeAprovacao,
  type RepositorioDeRevisao,
  type ResultadoDaAprovacao,
  type Sla,
} from "./contrato.ts";
import { ESTADOS_PENDENTES } from "./contrato.ts";

export class FilaDeRevisaoEmMemoria implements RepositorioDeRevisao {
  readonly casos = new Map<string, CasoDeRevisao>();
  readonly registo: DecisaoRegistada[] = [];
  /** A origem de cada onboarding, para a quota. Quem monta o duplo dá-a. */
  readonly #origem: (onboardingId: string) => string | null;
  readonly #agora: () => Date;

  constructor(origem: (onboardingId: string) => string | null = () => null, agora: () => Date = () => new Date()) {
    this.#origem = origem;
    this.#agora = agora;
  }

  async abrir(novo: CasoNovo): Promise<{ caso: CasoDeRevisao; repetido: boolean }> {
    for (const c of this.casos.values()) {
      if (
        c.tipo === novo.tipo &&
        c.tenantId === novo.tenantId &&
        c.onboardingId === novo.onboardingId &&
        c.motivoCodigo === novo.motivoCodigo
      ) {
        return { caso: c, repetido: true };
      }
    }
    const caso: CasoDeRevisao = {
      ...novo,
      evidencias: [...novo.evidencias],
      id: randomUUID(),
      slaAlertadoEm: null,
      criadoEm: this.#agora(),
    };
    this.casos.set(caso.id, caso);
    return { caso, repetido: false };
  }

  async porId(id: string): Promise<CasoDeRevisao | null> {
    return this.casos.get(id) ?? null;
  }

  async transitar(id: string, de: EstadoDoCaso, para: EstadoDoCaso, sla?: Sla & { filaEm?: Date }): Promise<boolean> {
    const c = this.casos.get(id);
    if (c === undefined || c.estado !== de) return false;
    if (!TRANSICOES[de].includes(para)) throw new Error(`transicao recusada: ${de} -> ${para}`);
    this.casos.set(id, {
      ...c,
      estado: para,
      ...(sla === undefined
        ? {}
        : { slaDueAt: sla.slaDueAt, slaAlertaAt: sla.slaAlertaAt, slaAlertadoEm: null, filaEm: sla.filaEm ?? c.filaEm }),
    });
    return true;
  }

  async reforcar(
    id: string,
    r: { prioridade: number; motivoInterno: string; evidencias: readonly Evidencia[]; recomendacao: Recomendacao | null },
  ): Promise<boolean> {
    const c = this.casos.get(id);
    if (c === undefined || !(ESTADOS_PENDENTES.includes(c.estado) || c.estado === "em_triagem_automatica")) return false;
    // A base recusa uma prioridade menos urgente por *trigger*; o duplo também.
    if (r.prioridade > c.prioridade) throw new Error("prioridade menos urgente recusada");
    this.casos.set(id, { ...c, prioridade: r.prioridade, motivoInterno: r.motivoInterno, evidencias: [...r.evidencias], recomendacao: r.recomendacao });
    return true;
  }

  async reforcarPorLer(id: string, r: Parameters<RepositorioDeRevisao["reforcar"]>[1]): Promise<boolean> {
    const estado = this.casos.get(id)?.estado;
    return (estado === "aberto" || estado === "em_triagem_automatica") && this.reforcar(id, r);
  }

  async registarDecisao(nova: DecisaoNova): Promise<DecisaoRegistada> {
    if (!this.casos.has(nova.casoId)) throw new Error("caso inexistente");
    const d: DecisaoRegistada = Object.freeze({ ...nova, id: randomUUID(), em: this.#agora() });
    this.registo.push(d);
    return d;
  }

  async decisoes(casoId: string): Promise<readonly DecisaoRegistada[]> {
    return this.registo.filter((d) => d.casoId === casoId);
  }

  async casosDoOnboarding(onboardingId: string): Promise<readonly CasoDeRevisao[]> {
    return [...this.casos.values()].filter((c) => c.onboardingId === onboardingId);
  }

  async contarNaFilaDesde(origem: string | null, desde: Date): Promise<number> {
    return [...this.casos.values()].filter(
      (c) =>
        c.onboardingId !== null &&
        c.estado !== "em_triagem_automatica" &&
        c.filaEm.getTime() >= desde.getTime() &&
        this.#origem(c.onboardingId) === origem,
    ).length;
  }

  async contarNaFilaDoTenantDesde(tenantId: string, desde: Date): Promise<number> {
    return [...this.casos.values()].filter(
      (c) =>
        c.onboardingId === null &&
        c.tenantId === tenantId &&
        c.tipo !== "auditoria" &&
        c.estado !== "em_triagem_automatica" &&
        c.filaEm.getTime() >= desde.getTime(),
    ).length;
  }

  async emTriagem(limite: number): Promise<readonly CasoDeRevisao[]> {
    return [...this.casos.values()]
      .filter((c) => c.estado === "em_triagem_automatica")
      .sort((a, b) => a.criadoEm.getTime() - b.criadoEm.getTime())
      .slice(0, limite);
  }

  async alertasDevidos(agora: Date): Promise<readonly CasoDeRevisao[]> {
    return [...this.casos.values()].filter(
      (c) => ESTADOS_PENDENTES.includes(c.estado) && c.slaAlertadoEm === null && c.slaAlertaAt.getTime() <= agora.getTime(),
    );
  }

  async marcarAlertado(id: string, em: Date): Promise<void> {
    const c = this.casos.get(id);
    if (c !== undefined) this.casos.set(id, { ...c, slaAlertadoEm: em });
  }

  async pagina(filtro: FiltroDaFila, limite: number, depoisDe: number): Promise<readonly CasoDeRevisao[]> {
    return [...this.casos.values()]
      .filter((c) => c.estado !== "em_triagem_automatica")
      .filter((c) => filtro.tipo === undefined || c.tipo === filtro.tipo)
      .filter((c) => filtro.estado === undefined || c.estado === filtro.estado)
      .sort((a, b) => a.prioridade - b.prioridade || a.slaDueAt.getTime() - b.slaDueAt.getTime() || a.id.localeCompare(b.id))
      .slice(depoisDe, depoisDe + limite);
  }
}

/** Onboardings em memória, com o que a fila lê e as fases que ela marca. */
export class OnboardingsEmMemoria implements OnboardingsDaRevisao {
  readonly casos = new Map<string, OnboardingDaRevisao>();
  readonly fases: { readonly id: string; readonly fase: string }[] = [];

  async porId(id: string): Promise<OnboardingDaRevisao | null> {
    return this.casos.get(id) ?? null;
  }

  async porTenant(tenantId: string): Promise<OnboardingDaRevisao | null> {
    return [...this.casos.values()].find((c) => c.tenantId === tenantId) ?? null;
  }

  /**
   * O que o agregador da base diria, por onboarding: os ensaios põem aqui o que
   * falta. Sem entrada, nada falta — o duplo não conhece o KYC, o screening nem
   * o aceite, que são da porta da base (`OnboardingsSql.aprovar`).
   */
  readonly emFalta = new Map<string, readonly string[]>();
  /** As aprovações pedidas, com o actor, pela ordem. */
  readonly aprovacoes: { readonly id: string; readonly evento: EventoDeAprovacao; readonly actor: string }[] = [];

  async marcarFase(id: string, fase: "rejeitado" | "kyc_pendente" | "em_revisao"): Promise<boolean> {
    const c = this.casos.get(id);
    if (c === undefined) return false;
    this.casos.set(id, { ...c, fase });
    this.fases.push({ id, fase });
    return true;
  }

  async aprovar(id: string, evento: EventoDeAprovacao, actor: string): Promise<ResultadoDaAprovacao> {
    const c = this.casos.get(id);
    if (c === undefined) throw new Error("caso de onboarding inexistente");
    this.aprovacoes.push({ id, evento, actor });
    const falta = this.emFalta.get(id) ?? [];
    if (c.fase !== "aprovado" && falta.length > 0) return { estado: "em_falta", falta };
    if (c.fase !== "aprovado") {
      this.casos.set(id, { ...c, fase: "aprovado" });
      this.fases.push({ id, fase: "aprovado" });
    }
    return { estado: "aprovado", intervencaoHumana: false };
  }
}

/** O `audit_log` em memória. */
export class AuditoriaEmMemoria {
  readonly linhas: RegistoDeAuditoria[] = [];

  async gravar(r: RegistoDeAuditoria): Promise<void> {
    this.linhas.push(r);
  }
}
