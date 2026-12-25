/**
 * As moradas cifradas, sobre a identidade do KAM-008 (KAM-395).
 *
 * Só o `kamba_identity` lê e escreve as cifras. Uma ligação do conjunto por operação,
 * tomada e devolvida aqui, como no `../orders/contacto_identidade.ts`.
 */

import {
  ContactoApagadoError,
  ContactoDesconhecidoError,
  DekDestruidaError,
  iniciarMorada,
  juntarAMorada,
  lerMorada,
  type EstadoDaMorada,
  type Identidade,
  type MoradaEmClaro,
  type TextoDaMorada,
} from "@kamba/core-ts/identity";

import type { ClienteDoContacto } from "../orders/contacto.ts";
import type { LigacaoDaIdentidade, PoolDaIdentidade } from "../orders/contacto_identidade.ts";

export interface CofreDasMoradas {
  /** Abre uma morada, ou junta à que `moradaId` diz. `null`: ela já não serve, ou o contacto apagou-se. */
  guardar(
    pedido: {
      readonly tenantId: string;
      readonly contactId: string;
      readonly zonaId: string;
      readonly moradaId: string | null;
    } & TextoDaMorada,
  ): Promise<EstadoDaMorada | null>;
  /** A de uma encomenda, em claro. O `antes` corre na mesma transacção, e só se houver o que mostrar. */
  ler(
    pedido: { readonly tenantId: string; readonly contactId: string; readonly orderId: string },
    antes: (cliente: ClienteDoContacto) => Promise<void>,
  ): Promise<MoradaEmClaro | null>;
}

export function cofrePelaIdentidade(opcoes: {
  readonly pool: PoolDaIdentidade;
  readonly identidade: Pick<Identidade, "comSelo" | "comAbertura">;
}): CofreDasMoradas {
  const { pool, identidade } = opcoes;
  const comLigacao = async <T>(trabalho: (ligacao: LigacaoDaIdentidade) => Promise<T>): Promise<T | null> => {
    const ligacao = await pool.connect();
    try {
      return await trabalho(ligacao);
    } catch (erro) {
      if (
        erro instanceof ContactoApagadoError ||
        erro instanceof ContactoDesconhecidoError ||
        erro instanceof DekDestruidaError
      ) {
        return null;
      }
      throw erro;
    } finally {
      ligacao.release();
    }
  };
  return {
    guardar: ({ moradaId, ...pedido }) =>
      comLigacao((ligacao) =>
        moradaId === null
          ? iniciarMorada(identidade, ligacao, pedido)
          : juntarAMorada(identidade, ligacao, { ...pedido, moradaId }),
      ),
    ler: (pedido, antes) => comLigacao((ligacao) => lerMorada(identidade, ligacao, pedido, antes)),
  };
}
