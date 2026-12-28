/**
 * Duplos em memória das portas do KYC (KAM-087), para ensaios e para correr
 * o módulo sem base.
 *
 * O repositório reafirma as duas restrições que o SQL tem — a unicidade de
 * `(onboarding_id, sha256)` e a comparação de `phash` só contra **outros**
 * casos — pela razão escrita na `../inscricao/contrato.ts`: uma restrição que
 * só existe no SQL é uma que o duplo não tem, e os ensaios passavam contra o
 * duplo e falhavam contra a base.
 */

import { randomUUID } from "node:crypto";

import { hamming } from "./forense.ts";
import type {
  AprovacaoDoK1,
  AprovacaoDoKyc,
  CasoDoKyc,
  CasosDoKyc,
  FilaDeRevisao,
  Marca,
  Recomendacao,
  RepositorioDeVerificacoes,
  Resultado,
  Verificacao,
  VerificacaoNova,
} from "./contrato.ts";
import { FASES_PURGAVEIS, type CasosMortos } from "./servico.ts";

export class VerificacoesEmMemoria implements RepositorioDeVerificacoes {
  readonly linhas: Verificacao[] = [];
  readonly #relogio: () => Date;

  constructor(relogio: () => Date = () => new Date()) {
    this.#relogio = relogio;
  }

  async porSha(onboardingId: string, sha256: string): Promise<Verificacao | null> {
    return this.linhas.find((v) => v.onboardingId === onboardingId && v.sha256 === sha256) ?? null;
  }

  async inserir(nova: VerificacaoNova): Promise<{ verificacao: Verificacao; repetida: boolean }> {
    const ja = await this.porSha(nova.onboardingId, nova.sha256);
    if (ja !== null) return { verificacao: ja, repetida: true };
    const v: Verificacao = { ...nova, id: randomUUID(), score: null, criadoEm: this.#relogio() };
    this.linhas.push(v);
    return { verificacao: v, repetida: false };
  }

  async reler(id: string, lido: Pick<VerificacaoNova, "tipo" | "extraidoCifrado" | "flags" | "resultado">): Promise<Verificacao> {
    const i = this.linhas.findIndex((v) => v.id === id);
    const v: Verificacao = { ...this.linhas[i]!, ...lido, criadoEm: this.#relogio() };
    this.linhas.splice(i, 1);
    this.linhas.push(v);
    return v;
  }

  async doCaso(onboardingId: string): Promise<readonly Verificacao[]> {
    return this.linhas.filter((v) => v.onboardingId === onboardingId);
  }

  // O registo que o mesmo dono recomeça não se conhece aqui: ensaia-se contra a base (`SQL_PHASH_NOUTRO_CASO`).
  async phashVistoNoutroCaso(onboardingId: string, phash: string, maximo: number): Promise<boolean> {
    return this.linhas.some(
      (v) => v.onboardingId !== onboardingId && v.phash !== null && hamming(v.phash, phash) <= maximo,
    );
  }

  async ficheiroVistoNoutroCaso(onboardingId: string, sha256: string): Promise<boolean> {
    return this.linhas.some((v) => v.onboardingId !== onboardingId && v.sha256 === sha256);
  }

  async decidir(ids: readonly string[], resultado: Resultado, score: number): Promise<void> {
    for (let i = 0; i < this.linhas.length; i++) {
      const v = this.linhas[i]!;
      if (ids.includes(v.id)) this.linhas[i] = { ...v, resultado, score };
    }
  }

  async custoDoCaso(onboardingId: string): Promise<number> {
    return this.linhas.filter((v) => v.onboardingId === onboardingId).reduce((s, v) => s + v.custoMicroUsd, 0);
  }

  /** O `esquecer` da purga, para o duplo de `CasosMortos`. */
  esquecer(ids: readonly string[]): void {
    for (let i = 0; i < this.linhas.length; i++) {
      const v = this.linhas[i]!;
      if (ids.includes(v.id)) this.linhas[i] = { ...v, extraidoCifrado: null };
    }
  }
}

/** Um caso com a data em que entrou na fase actual (`fase_at`). */
export interface CasoEmMemoria extends CasoDoKyc {
  readonly faseEm: Date;
}

export class CasosEmMemoria implements CasosDoKyc, CasosMortos {
  readonly casos = new Map<string, CasoEmMemoria>();
  readonly #verificacoes: VerificacoesEmMemoria;
  readonly #relogio: () => Date;

  constructor(verificacoes: VerificacoesEmMemoria, relogio: () => Date = () => new Date()) {
    this.#verificacoes = verificacoes;
    this.#relogio = relogio;
  }

  juntar(caso: Omit<CasoEmMemoria, "faseEm"> & { readonly faseEm?: Date }): void {
    this.casos.set(caso.id, { ...caso, faseEm: caso.faseEm ?? this.#relogio() });
  }

  async porId(id: string): Promise<CasoDoKyc | null> {
    return this.casos.get(id) ?? null;
  }

  async marcarFase(id: string, fase: "rejeitado" | "em_revisao"): Promise<boolean> {
    const c = this.casos.get(id);
    if (c === undefined) return false;
    this.casos.set(id, { ...c, fase, faseEm: this.#relogio() });
    return true;
  }

  async mortosAte(limite: Date): Promise<readonly { onboardingId: string; tenantId: string }[]> {
    return [...this.casos.values()]
      .filter((c) => FASES_PURGAVEIS.includes(c.fase) && c.faseEm <= limite)
      .map((c) => ({ onboardingId: c.id, tenantId: c.tenantId }));
  }

  async esquecer(ids: readonly string[]): Promise<void> {
    this.#verificacoes.esquecer(ids);
  }
}

/**
 * A porta da aprovação, sem base: escreve `aprovado` no caso em memória, ou
 * devolve o que os ensaios puserem em `emFalta`. O agregador verdadeiro — e a
 * emissão do `tenant.approved` — só existem na porta da base, e medem-se no
 * `tests_bd/lote.bd.test.ts`.
 */
export class AprovacaoEmMemoria implements AprovacaoDoKyc {
  readonly pedidos: { readonly onboardingId: string; readonly tenantId: string }[] = [];
  readonly emFalta = new Map<string, readonly string[]>();
  readonly #casos: CasosEmMemoria;

  constructor(casos: CasosEmMemoria) {
    this.#casos = casos;
  }

  async aprovar(onboardingId: string, tenantId: string): Promise<AprovacaoDoK1> {
    this.pedidos.push({ onboardingId, tenantId });
    const falta = this.emFalta.get(onboardingId) ?? [];
    if (falta.length > 0) return { estado: "em_falta", falta };
    const c = this.#casos.casos.get(onboardingId);
    if (c === undefined) throw new Error("caso inexistente");
    if (c.fase !== "aprovado") this.#casos.casos.set(onboardingId, { ...c, fase: "aprovado" });
    return { estado: "aprovado", amostrado: false };
  }
}

export class FilaEmMemoria implements FilaDeRevisao {
  readonly pedidos: {
    onboardingId: string;
    score: number;
    marcas: readonly Marca[];
    recomendacao: Recomendacao;
  }[] = [];

  async enviar(p: {
    onboardingId: string;
    score: number;
    marcas: readonly Marca[];
    recomendacao: Recomendacao;
  }): Promise<void> {
    this.pedidos.push({ ...p });
  }
}
