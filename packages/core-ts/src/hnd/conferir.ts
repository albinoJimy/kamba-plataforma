/**
 * O HND pergunta ao AGR se o texto de uma passagem recuperada ainda é verdade (KAM-476).
 *
 * O texto pode dizer que falta um artigo, e a falta pode ter-se resolvido enquanto o Chatwoot estava em
 * baixo. O HND não conhece encomendas: quem confirma é quem pediu a passagem. Ao AGR vai o resumo do texto
 * (`sha256`), e não o texto: ele volta a compô-lo pelo evento e compara.
 */

import { createHash } from "node:crypto";

import { CABECALHO_INTERNO } from "../agr/contrato.ts";

/** A rota do AGR (`api_interna.py`). */
export const CAMINHO_DA_CONFERENCIA = "/internal/handoff-message";

/** O tecto do pedido. *Proposta*: o AGR relê a encomenda no COM, com o tecto dele. */
export const ESPERA_DA_CONFERENCIA_MS = 8_000;

export interface PedidoDeConferencia {
  readonly tenantId: string;
  readonly eventId: string;
  readonly mensagem: string;
}

/** O AGR não respondeu ou não soube dizer: quem chama trata o texto como por confirmar. */
export class ConferenciaIndisponivelError extends Error {
  readonly estado: number | null;
  constructor(motivo: string, estado: number | null = null) {
    super(`o AGR nao confirmou o texto da passagem (${motivo})`);
    this.name = "ConferenciaIndisponivelError";
    this.estado = estado;
  }
}

export function clienteDaConferencia(opcoes: {
  readonly agr: string;
  /** `x-kamba-interno`, lida a cada pedido (o segredo roda). */
  readonly credencial: () => Promise<string> | string;
  readonly buscar?: typeof fetch;
}): (pedido: PedidoDeConferencia) => Promise<boolean> {
  return async (pedido) => {
    const credencial = await opcoes.credencial();
    let resposta: Response;
    try {
      resposta = await (opcoes.buscar ?? fetch)(`${opcoes.agr}${CAMINHO_DA_CONFERENCIA}`, {
        method: "POST",
        headers: { "content-type": "application/json", [CABECALHO_INTERNO]: credencial },
        body: JSON.stringify({
          tenant_id: pedido.tenantId,
          event_id: pedido.eventId,
          mensagem_sha256: createHash("sha256").update(pedido.mensagem, "utf8").digest("hex"),
        }),
        signal: AbortSignal.timeout(ESPERA_DA_CONFERENCIA_MS),
      });
    } catch (erro) {
      throw new ConferenciaIndisponivelError((erro as Error).name || "rede");
    }
    const corpo = (await resposta.json().catch(() => null)) as Record<string, unknown> | null;
    if (resposta.status !== 200 || typeof corpo?.["vale"] !== "boolean") {
      throw new ConferenciaIndisponivelError(`http_${resposta.status}`, resposta.status);
    }
    return corpo["vale"];
  };
}
