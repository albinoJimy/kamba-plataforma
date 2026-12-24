/**
 * As marcas de envio que a base recusou, à espera de serem gravadas (KAM-462).
 *
 * O `Saida` grava o desfecho depois de a Meta responder. Se a base não o deixar (uma tranca
 * que passou o limite, uma ligação que caiu), a linha fica `queued` sem `wamid`, que é o que o
 * `decidirEnvio` lê como «não saiu». Uma reentrega reenviava, e o cliente recebia a mensagem
 * duas vezes.
 *
 * Aqui guarda-se a marca, e há duas maneiras de a gravar:
 *
 * - **antes de voltar a usar a chave** (`gravar`): o `envioPeloSaida` chama-o à entrada, e se
 *   a base continuar a recusar o erro sobe e **nada se envia**;
 * - **por trás** (o relógio): no caso normal o consumo confirma-se e a chave não volta. Sem
 *   isto a linha ficava `queued` para sempre, sem custo e sem os `statuses` da Meta que
 *   chegam depois (os que chegam antes de a marca se gravar perdem-se).
 *
 * shortcut: vive na memória do processo, e chega com uma réplica (`replicas: 1`,
 * `Recreate`); com duas, a reentrega pode cair na que não tem a marca, e revê-se antes de
 * escalar o consumidor. Um processo que morra antes de gravar deixa a janela que o
 * `efeito.ts` já declara, e uma base que reinicia mata-o (`sairQuandoCair`, na ligação de
 * operação).
 */

import type { Logger } from "../logger/index.ts";
import type { MarcaPorGravar } from "../outbound/adapter.ts";
import type { ClienteSql } from "../outbound/contrato.ts";
import { comTenantPorInstrucao, type LigacaoDoEnvio } from "./envio.ts";

/** As esperas entre tentativas, em ms: as da escada do consumidor (KAM-006). A última repete-se. */
export const ESPERAS_DA_MARCA_MS: readonly number[] = [1_000, 5_000, 30_000, 120_000, 600_000];

export interface OpcoesDasMarcas {
  readonly tomar: () => Promise<LigacaoDoEnvio>;
  readonly devolver: (ligacao: LigacaoDoEnvio, erro?: unknown) => Promise<void> | void;
  /** Chamado por cada marca que ficou por gravar, para a métrica de quem monta. */
  readonly aoGuardar?: () => void;
  readonly log?: Logger;
  readonly esperasMs?: readonly number[];
}

export class MarcasPorGravar {
  readonly #o: OpcoesDasMarcas;
  readonly #marcas = new Map<string, MarcaPorGravar>();
  readonly #relogios = new Set<NodeJS.Timeout>();
  #fechada = false;

  constructor(opcoes: OpcoesDasMarcas) {
    this.#o = opcoes;
  }

  /** Quantas estão por gravar. */
  get total(): number {
    return this.#marcas.size;
  }

  guardar(marca: MarcaPorGravar): void {
    this.#marcas.set(this.#nome(marca.tenantId, marca.chave), marca);
    this.#o.aoGuardar?.();
    this.#agendar(marca, 0);
  }

  /**
   * Grava a marca desta chave, se houver uma. **Lança se a base a recusar**, e quem chama
   * não pode enviar: a marca é a prova do que já aconteceu com a chave.
   */
  async gravar(bd: ClienteSql, tenantId: string, chave: string): Promise<void> {
    const marca = this.#marcas.get(this.#nome(tenantId, chave));
    if (marca === undefined) return;
    // Repetir é seguro: as duas instruções só casam com a linha por marcar.
    await bd.query(marca.sql, marca.valores);
    this.#marcas.delete(this.#nome(tenantId, chave));
  }

  /** Pára os relógios e tenta já cada marca. Pode chamar-se outra vez, para as que vierem depois. */
  async fechar(): Promise<void> {
    this.#fechada = true;
    for (const relogio of this.#relogios) clearTimeout(relogio);
    this.#relogios.clear();
    await Promise.all([...this.#marcas.values()].map((marca) => this.#tentar(marca)));
  }

  #nome(tenantId: string, chave: string): string {
    return `${tenantId}:${chave}`;
  }

  #agendar(marca: MarcaPorGravar, vez: number): void {
    const esperas = this.#o.esperasMs ?? ESPERAS_DA_MARCA_MS;
    const espera = esperas[Math.min(vez, esperas.length - 1)];
    if (this.#fechada || espera === undefined) return;
    // Não desiste: só gravada é que a marca sai da memória, e a linha deixa de mentir.
    if (vez >= esperas.length) this.#o.log?.error({ outcome: "marca_presa", tenant_id: marca.tenantId });
    const relogio = setTimeout(() => {
      this.#relogios.delete(relogio);
      void this.#tentar(marca).then((gravada) => {
        if (!gravada) this.#agendar(marca, vez + 1);
      });
    }, espera);
    relogio.unref();
    this.#relogios.add(relogio);
  }

  async #tentar(marca: MarcaPorGravar): Promise<boolean> {
    let ligacao: LigacaoDoEnvio | undefined;
    let falha: unknown;
    try {
      ligacao = await this.#o.tomar();
      await this.gravar(comTenantPorInstrucao(ligacao, marca.tenantId), marca.tenantId, marca.chave);
      return true;
    } catch (erro) {
      falha = erro;
      return false;
    } finally {
      if (ligacao !== undefined) await this.#o.devolver(ligacao, falha);
    }
  }
}
