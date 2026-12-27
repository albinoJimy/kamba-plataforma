/**
 * O gate do atendimento na activação (KAM-448): uma loja não abre em produção sem
 * a conta e os três segredos com que uma pessoa responde ao cliente.
 *
 * **Não é uma quarta condição do go-live.** As três do KAM-069 são do fundador,
 * partilhadas com o Python, e ficam como estão; este é outro gate, ao lado.
 *
 * Em `prod` recusa, em `dev` e `staging` avisa, e um ambiente desconhecido é
 * `prod`, como no `./golive.ts`. Lá a leitura que falha recusa em todos; aqui não:
 * fora de `prod` o projecto dos segredos pode nem existir.
 */

import { verificarAtendimento } from "../hnd/ligacao.ts";
import type { ClienteSql } from "../hnd/contrato.ts";
import type { CofreDaLigacao } from "../secrets/atendimento.ts";

export interface AvaliacaoDoAtendimento {
  /** O que falta, pelo nome. `ilegivel`: não se conseguiu ler; `sem_token_de_leitura`: falta com que o ler. */
  readonly faltas: readonly string[];
  readonly recusa: boolean;
}

export interface GateDoAtendimento {
  /** **Nunca levanta.** */
  avaliar(tenantId: string): Promise<AvaliacaoDoAtendimento>;
}

export function gateDoAtendimento(o: {
  /** **Uma** ligação da aplicação por leitura, fora da transacção do caso. */
  readonly naApp: <T>(trabalho: (bd: ClienteSql) => Promise<T>) => Promise<T>;
  readonly cofre: Pick<CofreDaLigacao, "ler"> | null;
  readonly ambiente: string;
}): GateDoAtendimento {
  const { cofre } = o;
  const ler = async (tenantId: string): Promise<readonly string[]> => {
    if (cofre === null) return ["sem_token_de_leitura"];
    try {
      return await o.naApp((bd) => verificarAtendimento({ bd, cofre, tenantId }));
    } catch {
      return ["ilegivel"];
    }
  };
  return {
    avaliar: async (tenantId) => {
      const faltas = await ler(tenantId);
      return { faltas, recusa: faltas.length > 0 && o.ambiente !== "dev" && o.ambiente !== "staging" };
    },
  };
}
