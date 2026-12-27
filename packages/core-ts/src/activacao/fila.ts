/**
 * A `FilaDoTeste` sobre o serviço da fila de revisão (KAM-094, critério 5; o
 * serviço é o do KAM-089).
 *
 * A forma é a do `filaDoGuia` de `../revisao/entradas.ts`: **um** caso pendente
 * por onboarding e motivo; depois de a revisão o decidir, uma ida nova à fila é
 * um caso novo, com a chave `smoke:<causa>.<oito primeiros do anterior>` — senão
 * a terceira falha seguinte caía no caso já decidido e ninguém a via.
 *
 * O `aguarda_teste` é uma das fases elegíveis do serviço (`FASES_ELEGIVEIS`), e
 * o tenant sai do caso e não de quem chama.
 *
 * O encadeamento (`abrirEncadeado`) serve também a saga (KAM-530). **O separador é
 * um ponto**: o `CHECK` do `motivo_codigo` (revisão `0048`) só aceita um `:`, e com
 * dois a quarta falha dava erro em vez de um caso.
 */

import { CasoJaDecididoError, CasoNaoElegivelError } from "../revisao/entradas.ts";
import { PRIORIDADES } from "../revisao/contrato.ts";
import type { PedidoDeAbertura, ServicoDeRevisao } from "../revisao/servico.ts";
import { type CausaDoTeste, FALHAS_ATE_A_FILA, type FilaDoTeste, type MaquinaDoCaso } from "./contrato.ts";

/** Quantos casos decididos se encadeiam antes de desistir. O do guia. */
const CASOS_MAXIMOS = 20;

/** Abre o caso com este motivo ou, se já foi decidido, outro encadeado nele. Devolve o motivo com que ficou. */
export async function abrirEncadeado(servico: Pick<ServicoDeRevisao, "abrir">, pedido: PedidoDeAbertura): Promise<string> {
  let motivoCodigo = pedido.motivoCodigo;
  for (let i = 0; i < CASOS_MAXIMOS; i++) {
    const r = await servico.abrir({ ...pedido, motivoCodigo });
    if (r.estado === "nao_elegivel") throw new CasoNaoElegivelError(r.fase);
    if (r.estado !== "ja_decidido") return motivoCodigo;
    motivoCodigo = `${pedido.motivoCodigo}.${r.caso.id.slice(0, 8)}`;
  }
  throw new CasoJaDecididoError();
}

export function filaDoTeste(servico: Pick<ServicoDeRevisao, "abrir">, maquina: MaquinaDoCaso): FilaDoTeste {
  return {
    async abrir(onboardingId: string, tipo: "es_falhado" | "saga", causa: CausaDoTeste) {
      const caso = await maquina.ler(onboardingId);
      if (caso === null) throw new CasoNaoElegivelError(null);
      await abrirEncadeado(servico, {
        tipo,
        tenantId: caso.tenantId,
        onboardingId,
        motivoCodigo: `smoke:${causa}`,
        motivoInterno: `teste ponta a ponta falhado ${FALHAS_ATE_A_FILA} vezes seguidas; causa=${causa}`,
        motivoPublico: "nao_foi_possivel_validar",
        evidencias: [{ tipo: "onboarding_case", ref: onboardingId }],
        recomendacao: "investigar",
        prioridade: PRIORIDADES.normal,
      });
    },
  };
}
