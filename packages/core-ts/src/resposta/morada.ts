/**
 * A morada de entrega no resumo do pedido (KAM-398), pelo caminho do nome (`./nome.ts`).
 *
 * A morada fica cifrada no cofre e **nunca chega ao AGR** (KAM-395), que escreve no resumo a
 * `MARCA_DA_MORADA_NO_RESUMO`. O envio troca-a, à saída para a Meta, pela que está em recolha: a que
 * segue na encomenda se o cliente confirmar. Sem ela (já deu encomenda, passou o prazo) a linha sai.
 */

import { lerMoradaPorUsar, type MoradaEmClaro } from "../identity/index.ts";
import type { Corpo } from "../outbound/contrato.ts";
import { abrirPelaIdentidade, comOValor, type OpcoesDoNome } from "./nome.ts";

/** A mesma do `saida.py` do AGR; um ensaio dele confronta as duas, e o tecto. */
export const MARCA_DA_MORADA_NO_RESUMO = "[morada de entrega]";

/** A maior morada que se escreve no resumo; o AGR conta com ela no tecto dos botões. *Proposta*. */
export const MAXIMO_DA_MORADA_ENVIADA = 200;

/** O pin não se escreve em graus, que ninguém confere a olho. Texto *proposta*. */
const COM_O_PIN = "localização enviada";

/** A morada de um contacto numa só linha, ou `null`. */
export type LerMoradaDoResumo = (tenantId: string, contactId: string) => Promise<string | null>;

/** Bairro, referência e pin numa linha: uma quebra escrita pelo cliente partia o resumo. */
export function moradaNumaLinha(morada: MoradaEmClaro): string | null {
  const partes = [morada.bairro, morada.referencia, morada.pin === null ? null : COM_O_PIN]
    .map((parte) => parte?.replace(/\s+/gu, " ").trim() ?? "")
    .filter((parte) => parte !== "");
  return partes.length === 0 ? null : curta(partes.join(", "));
}

/** Corta-se pelo meio: a rua está no princípio, e o que o cliente corrigiu está no fim. */
function curta(morada: string): string {
  const letras = [...morada];
  if (letras.length <= MAXIMO_DA_MORADA_ENVIADA) return morada;
  const metade = (MAXIMO_DA_MORADA_ENVIADA - 3) / 2;
  const [inicio, fim] = [letras.slice(0, Math.ceil(metade)), letras.slice(-Math.floor(metade))];
  return `${inicio.join("").trimEnd()} … ${fim.join("").trimStart()}`;
}

export function moradaPelaIdentidade(o: OpcoesDoNome): LerMoradaDoResumo {
  return async (tenantId, contactId) =>
    await abrirPelaIdentidade(o, tenantId, "morada_nao_abre", async (ligacao) => {
      const morada = await lerMoradaPorUsar(o.identidade, ligacao, { tenantId, contactId });
      return morada === null ? null : moradaNumaLinha(morada);
    });
}

/** O corpo que vai à Meta, com a morada. */
export async function comAMorada(corpo: Corpo, ler: () => Promise<string | null>): Promise<Corpo> {
  return await comOValor(corpo, MARCA_DA_MORADA_NO_RESUMO, ler);
}
