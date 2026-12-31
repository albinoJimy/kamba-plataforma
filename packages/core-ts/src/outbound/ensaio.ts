/**
 * O destino fictício da verificação, e a quem conta uma recusa da Graph (KAM-622).
 *
 * A verificação de cada instalação de `staging` (o G2, `tools/k3s_staging/jornada.py`) e as medições
 * falam com a Graph verdadeira por um BSUID que a Meta nunca atribui, e ela recusa-o com o código 100.
 * Essas recusas são o desfecho esperado: não dizem nada sobre um cliente, e não acendem o alerta
 * `envio_desistido_pela_graph`.
 *
 * ## Em dúvida, é um cliente
 *
 * - **O destino inteiro**, do princípio ao fim, com maiúsculas e minúsculas: `ZZ` é código de país de
 *   ninguém, e o resto só o `bsuid_sintetico` do guião o escreve. O BSUID vem do *webhook* assinado
 *   pela Meta: um cliente não escolhe o seu. Um ensaio prende esta forma à do guião.
 * - **Só o código 100.** Um *token* caducado, uma permissão ou a rede em baixo contam sempre, mesmo a
 *   caminho de um destino fictício: são avarias nossas, e um cliente a seguir sofria-as.
 * - **O G2 também aceita 131026 e 131030** como recusa do destino. Aqui não: se a Meta passar a responder
 *   um deles, o alerta volta a acender em cada verificação, e vê-se.
 * - **Um telefone nunca é fictício aqui**, nem com o indicativo 999: um cliente pode escrevê-lo.
 */

import type { Destinatario } from "./contrato.ts";

/** A forma exacta do `bsuid_sintetico` de `tools/k3s_staging/jornada.py`. */
export const BSUID_DE_ENSAIO = /^ZZ\.KAMBA-JORNADA-[0-9a-f]{16}$/;

/** O que a Graph responde a esse destino (medido a 2026-12-31: 12 recusas em 12). */
export const RECUSA_DO_DESTINO_DE_ENSAIO = 100;

export const DESTINOS_DA_RECUSA = ["cliente", "ensaio"] as const;
export type DestinoDaRecusa = (typeof DESTINOS_DA_RECUSA)[number];

export function destinoDaRecusa(para: Destinatario, codigo: number): DestinoDaRecusa {
  return codigo === RECUSA_DO_DESTINO_DE_ENSAIO && para.bsuid !== null && BSUID_DE_ENSAIO.test(para.bsuid)
    ? "ensaio"
    : "cliente";
}
