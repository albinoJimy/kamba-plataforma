/**
 * A encomenda desta intenção existe? (KAM-440)
 *
 * Quem pediu a criação e ficou sem resposta pergunta aqui, pelas mesmas partes com que a pediu. **Só
 * lê**: não cria, não retoma nem fecha recibo nenhum. A `intent_key` deriva-se como no `createOrder`,
 * e o `contactId` é uma das partes: com o de outro contacto a chave é outra, e não se encontra nada.
 *
 * | Situação | Quando |
 * |---|---|
 * | `criada` | há encomenda com esta chave |
 * | `a_decorrer` | não há, e um recibo `em_curso` recente diz que pode estar a nascer |
 * | `inexistente` | não há encomenda, e pedir outra vez já não espera por ninguém |
 *
 * **O `inexistente` é deste instante**: o pedido pode ainda vir a caminho. Quem o diz ao cliente deixa
 * passar mais do que o prazo da chamada que falhou.
 *
 * shortcut: um recibo retomado guarda o `criado_at` da primeira volta, porque o `kamba_app` não o pode
 * escrever, e lê-se como abandonado enquanto a segunda corre. Nunca duplica, porque a chave é a mesma.
 * Revê-se se o recibo passar a guardar quando foi retomado.
 */

import type { OrderState } from "../port/contrato.ts";
import { SQL_ENCOMENDA_DA_CHAVE } from "./consultas.ts";
import { lerRecibos, MINUTOS_PARA_RETOMAR } from "./create_order.ts";
import type { AnelDoSegredo } from "./intents.ts";
import { chavesDoAnel } from "./intents.ts";
import type { Encomendas } from "./transition.ts";

export const SITUACOES_DA_INTENCAO = ["criada", "a_decorrer", "inexistente"] as const;

export interface PedidoDeSituacao {
  readonly contactId: string;
  readonly draftId: string;
  readonly draftVersion: number;
}

export interface SituacaoDaIntencao {
  /** A chave da encomenda, ou a que ela teria. É para o colega que atende, e nunca para o cliente. */
  readonly intentKey: string;
  readonly situacao: (typeof SITUACOES_DA_INTENCAO)[number];
  readonly encomenda: {
    readonly orderId: string;
    readonly numeroPublico: string;
    readonly estado: OrderState;
  } | null;
}

export async function situacaoDaIntencao(
  e: Encomendas,
  anel: AnelDoSegredo,
  pedido: PedidoDeSituacao,
  agora: Date,
): Promise<SituacaoDaIntencao> {
  const chaves = chavesDoAnel(anel, { tenantId: e.ctx.tenantId, ...pedido });
  // Os recibos primeiro: a encomenda que nascer entre as duas leituras ainda se vê na segunda.
  const recibos = await lerRecibos(e, chaves);
  for (const chave of chaves) {
    const linha = (await e.repo.noTenant(SQL_ENCOMENDA_DA_CHAVE, [chave]))[0];
    if (linha === undefined) continue;
    return {
      intentKey: chave,
      situacao: "criada",
      encomenda: {
        orderId: String(linha["id"]),
        numeroPublico: String(linha["numero_publico"]),
        estado: String(linha["estado"]) as OrderState,
      },
    };
  }
  const viva = recibos.find(
    (r) => r.estado === "em_curso" && agora.getTime() - r.criadoAt.getTime() <= MINUTOS_PARA_RETOMAR * 60_000,
  );
  return {
    intentKey: viva?.intentKey ?? recibos[0]?.intentKey ?? (chaves[0] as string),
    situacao: viva === undefined ? "inexistente" : "a_decorrer",
    encomenda: null,
  };
}
