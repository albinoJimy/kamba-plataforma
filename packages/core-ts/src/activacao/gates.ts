/**
 * Os gates `catalogo_minimo` e `e2e`, e a activação (KAM-094, critério 6).
 *
 *     fecharCatalogo   conta, grava o gate `catalogo_minimo` (verde ou
 *                      vermelho, conforme a contagem de agora) e, verde e com o
 *                      caso em `aguarda_catalogo`, avança para `aguarda_teste`
 *                      Escreve também o `dpa` e o `consentimento` (KAM-547,
 *                      `./sinais.ts`), aqui e no `activar`
 *     activar          com os seis gates verdes, chama o `advance_case`
 *                      `activar` do KAM-092 — que muda o tenant e emite o
 *                      `tenant.activated` sob o `FOR UPDATE` do caso. Antes,
 *                      consulta o gate de go-live (KAM-442, `./golive.ts`) e
 *                      o do atendimento (KAM-448, `./atendimento.ts`)
 *
 * O gate `e2e` grava-o o `./smoke.ts`, no `verify`.
 *
 * ## Uma vez, e por quem
 *
 * A unicidade não vem daqui: vem do `advance_case`, que vê o caso já em
 * `activo` e devolve sem escrever nem emitir. O que este serviço acrescenta é
 * recusar **antes** — com o motivo para o painel do dono — o que a base também
 * recusaria. Uma chamada directa ao `advance_case` sem o teste (o caso
 * adversarial (d)) bate no `transition_tenant`, que pergunta pelos seis gates.
 *
 * ## O `tenant.provisioned`
 *
 * O bloco diz «saga + ES + teste», e o KAM-092 decidiu-o de outra maneira: o
 * `advance_case` emite-o no `es_concluido`, com o canal ligado. Este ticket não
 * o volta a emitir — dois produtores do mesmo evento eram dois sítios a decidir
 * quando ele sai. O `transition_tenant` exige-o antes de activar.
 */

import type { CatalogoMinimo, Contagem } from "./catalogo_minimo.ts";
import {
  ActivacaoRecusadaError,
  type FaseDoCaso,
  type GatesDaActivacao,
  type MaquinaDoCaso,
} from "./contrato.ts";
import type { CanaisDaLoja, SinaisDosGates } from "./sinais.ts";
import type { AvaliacaoDoAtendimento, GateDoAtendimento } from "./atendimento.ts";
import { codigoDaFalta, type AvaliacaoDeGoLive, type GateDeGoLive } from "./golive.ts";

/** O `actor` que fica no `tenant_state_log`. */
export const ACTOR_DA_ACTIVACAO = "kamba_batch:activacao";

export interface DependenciasDaActivacao {
  readonly catalogo: CatalogoMinimo;
  readonly gates: GatesDaActivacao;
  readonly maquina: MaquinaDoCaso;
  /** O `dpa` e o `consentimento`. **Obrigatório**: sem quem os escreva nenhuma loja se activa. */
  readonly sinais: SinaisDosGates;
  /** Liga o canal da loja na transacção da activação. **Obrigatório**: activa e com ele por ligar, ficava muda. */
  readonly canais: CanaisDaLoja;
  /** O gate de go-live. **Obrigatório**: uma activação montada sem ele não compila. */
  readonly goLive: GateDeGoLive;
  /** O que o gate respondeu, com faltas: a recusa em `prod`, o aviso fora dele. */
  readonly aoFaltarGoLive?: (a: AvaliacaoDeGoLive) => void;
  /** A conta e os segredos do atendimento (KAM-448). **Obrigatório**, pela mesma razão. */
  readonly atendimento: GateDoAtendimento;
  readonly aoFaltarAtendimento?: (a: AvaliacaoDoAtendimento) => void;
}

export class Activacao {
  readonly #d: DependenciasDaActivacao;

  constructor(dependencias: DependenciasDaActivacao) {
    this.#d = dependencias;
  }

  /** Grava o `catalogo_minimo`, o `dpa` e o `consentimento` com o valor de agora, nos dois sentidos. */
  async #medir(onboardingId: string, tenantId: string): Promise<Contagem> {
    const contagem = await this.#d.catalogo.contar(tenantId);
    await this.#d.gates.marcar(
      onboardingId,
      "catalogo_minimo",
      contagem.cumprido,
      `elegiveis:${contagem.elegiveis}/${contagem.minimo}`,
    );
    for (const s of await this.#d.sinais.avaliar(tenantId)) {
      await this.#d.gates.marcar(onboardingId, s.gate, s.ok, s.evidencia);
    }
    return contagem;
  }

  async fecharCatalogo(onboardingId: string): Promise<{ contagem: Contagem; fase: FaseDoCaso }> {
    const caso = await this.#d.maquina.ler(onboardingId);
    if (caso === null) throw new ActivacaoRecusadaError("sem_caso");
    const contagem = await this.#medir(onboardingId, caso.tenantId);
    if (!contagem.cumprido || caso.fase !== "aguarda_catalogo") return { contagem, fase: caso.fase };
    const fase = await this.#d.maquina.avancar(onboardingId, "catalogo_minimo", ACTOR_DA_ACTIVACAO);
    return { contagem, fase };
  }

  async activar(onboardingId: string): Promise<FaseDoCaso> {
    const caso = await this.#d.maquina.ler(onboardingId);
    if (caso === null) throw new ActivacaoRecusadaError("sem_caso");
    if (caso.fase === "activo") return "activo";
    if (caso.fase !== "aguarda_teste") throw new ActivacaoRecusadaError("fase_errada");
    // **Reconta antes de activar.** O gate gravado é o de quando o caso saiu de
    // `aguarda_catalogo`; um produto retirado depois (a re-análise, um nome novo)
    // deixava activar uma loja com quatro. A contagem de agora volta a escrevê-lo.
    await this.#medir(onboardingId, caso.tenantId);
    const emFalta = await this.#d.gates.emFalta(onboardingId);
    if (emFalta.includes("e2e")) throw new ActivacaoRecusadaError("teste_por_fazer", emFalta);
    if (emFalta.length > 0) throw new ActivacaoRecusadaError("gates_em_falta", emFalta);
    const goLive = await this.#d.goLive.avaliar(caso.tenantId);
    if (goLive.faltas.length > 0) this.#d.aoFaltarGoLive?.(goLive);
    // Pergunta-se antes de recusar pelo go-live: a operação lê de uma vez tudo o que falta.
    const atendimento = await this.#d.atendimento.avaliar(caso.tenantId);
    if (atendimento.faltas.length > 0) this.#d.aoFaltarAtendimento?.(atendimento);
    if (goLive.recusa) throw new ActivacaoRecusadaError("golive_em_falta", goLive.faltas.map(codigoDaFalta));
    if (atendimento.recusa) throw new ActivacaoRecusadaError("atendimento_em_falta", atendimento.faltas);
    const fase = await this.#d.maquina.avancar(onboardingId, "activar", ACTOR_DA_ACTIVACAO);
    if (fase === "activo") await this.#d.canais.ligar(caso.tenantId);
    return fase;
  }
}
