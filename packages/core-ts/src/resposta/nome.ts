/**
 * O nome do cliente no resumo do pedido (KAM-398).
 *
 * O nome fica cifrado no cofre e **nunca chega ao AGR** (KAM-394), que escreve no resumo a
 * `MARCA_DO_NOME`. Quem a troca é o envio, à saída para a Meta: nem a `agent_replies`, nem a
 * `outbound_messages`, nem um registo levam o valor. No painel do dono fica a marca.
 *
 * Sem nome (por perguntar, apagado, ou uma cifra que não abre) a linha inteira sai: o resumo
 * continua certo sem ela. Uma base de identidade em baixo sobe, como no `./destinatario.ts`, e a
 * escada do consumo repete o envio.
 *
 * Não leva linha de auditoria: quem lê o nome é a pessoa que o escreveu.
 */

import {
  CifraInvalidaError,
  ContactoApagadoError,
  DekDestruidaError,
  type ClienteDeIdentidade,
  type Identidade,
} from "../identity/index.ts";
import type { Logger } from "../logger/index.ts";
import type { Corpo } from "../outbound/contrato.ts";

/** A mesma do `saida.py` do AGR; um ensaio dele confronta as duas, e o tecto. */
export const MARCA_DO_NOME = "[nome do cliente]";

/** O maior nome que se escreve no resumo; o AGR conta com ele no tecto dos botões. *Proposta*. */
export const MAXIMO_DO_NOME_ENVIADO = 60;

/** Os tectos da Meta para o texto, com botões e sem eles (os do `saida.py`). */
const MAXIMO_COM_BOTOES = 1_024;
const MAXIMO_DO_TEXTO = 4_096;

export const SQL_NOME = `
  SELECT valor_enc, dek_id FROM platform.contact_details
   WHERE tenant_id = $1 AND contact_id = $2::uuid AND campo = 'nome' AND estado = 'dado' AND order_id IS NULL
`;

/** O nome de um contacto, ou `null`. */
export type LerNome = (tenantId: string, contactId: string) => Promise<string | null>;

export interface OpcoesDoNome {
  readonly identidade: Pick<Identidade, "comAbertura">;
  /** Toma uma ligação `kamba_identity`: o `kamba_app` não vê a cifra. */
  readonly tomar: () => Promise<ClienteDeIdentidade>;
  readonly devolver: (ligacao: ClienteDeIdentidade, erro?: unknown) => Promise<void> | void;
  readonly log?: Logger;
}

/** O valor de um campo do cliente, ou `null` se ele não o deu, se apagou ou se a cifra não abre. */
export async function abrirPelaIdentidade(
  o: OpcoesDoNome,
  tenantId: string,
  naoAbre: string,
  trabalho: (ligacao: ClienteDeIdentidade) => Promise<string | null>,
): Promise<string | null> {
  const ligacao = await o.tomar();
  let falha: unknown;
  try {
    return await trabalho(ligacao);
  } catch (erro) {
    if (erro instanceof ContactoApagadoError || erro instanceof DekDestruidaError) return null;
    if (erro instanceof CifraInvalidaError) {
      o.log?.error({ outcome: naoAbre, tenant_id: tenantId });
      return null;
    }
    falha = erro;
    throw erro;
  } finally {
    await o.devolver(ligacao, falha);
  }
}

export function nomePelaIdentidade(o: OpcoesDoNome): LerNome {
  return async (tenantId, contactId) =>
    await abrirPelaIdentidade(o, tenantId, "nome_nao_abre", (ligacao) =>
      o.identidade.comAbertura(ligacao, tenantId, contactId, async (a) => {
        const { rows } = await ligacao.query(SQL_NOME, [tenantId, a.contactId]);
        const linha = rows[0];
        if (linha === undefined) return null;
        return await a.abrir("detalhe_nome", { cifra: linha["valor_enc"], dekId: linha["dek_id"] });
      }),
    );
}

/** Cortado por caracteres inteiros: um corte a meio de um par dava um símbolo partido. */
function curto(nome: string): string {
  const letras = [...nome];
  return letras.length <= MAXIMO_DO_NOME_ENVIADO
    ? nome
    : `${letras.slice(0, MAXIMO_DO_NOME_ENVIADO - 1).join("").trimEnd()}…`;
}

/** O texto com o valor no lugar da marca, ou sem as linhas dela. */
function trocar(texto: string, marca: string, valor: string | null, maximo: number): string {
  if (valor !== null) {
    const completo = texto.replaceAll(marca, () => valor);
    if ([...completo].length <= maximo) return completo;
  }
  return texto
    .split("\n")
    .filter((linha) => !linha.includes(marca))
    .join("\n");
}

/** O corpo com o valor no lugar da marca. Só o lê quando o texto a leva. */
export async function comOValor(corpo: Corpo, marca: string, ler: () => Promise<string | null>): Promise<Corpo> {
  if (corpo.tipo === "template" || corpo.tipo === "imagem" || !corpo.texto.includes(marca)) return corpo;
  const maximo = corpo.tipo === "botoes" ? MAXIMO_COM_BOTOES : MAXIMO_DO_TEXTO;
  return { ...corpo, texto: trocar(corpo.texto, marca, await ler(), maximo) };
}

/** O corpo que vai à Meta, com o nome. */
export async function comONome(corpo: Corpo, ler: () => Promise<string | null>): Promise<Corpo> {
  return await comOValor(corpo, MARCA_DO_NOME, async () => {
    const nome = await ler();
    return nome === null ? null : curto(nome);
  });
}
