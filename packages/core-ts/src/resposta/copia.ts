/**
 * O endereço da cópia dos dados que um cliente pediu (KAM-576), pelo caminho do nome (`./nome.ts`).
 *
 * O AGR regista o pedido e escreve na resposta a `MARCA_DA_COPIA`. É o envio que, à saída para a Meta, cunha a chave e
 * põe o endereço no lugar da marca: os cinco minutos contam de quando a mensagem sai, e a chave não fica na
 * `agent_replies`, na memória do assistente, no painel nem no Chatwoot. Na base fica só o SHA-256 dela.
 *
 * A chave vai **depois do `#`**: o navegador não a manda no pedido da página, e por isso não chega a registo nenhum.
 *
 * Sem endereço para dar (nada configurado, ou nenhum pedido) sai a `TEXTO_SEM_COPIA`, e nunca uma promessa sem endereço.
 */

import { createHash, randomBytes } from "node:crypto";

import { SQL_POR_CHAVE } from "../outbound/consultas.ts";
import type { ClienteSql, Corpo } from "../outbound/contrato.ts";

/** A mesma do `saida.py` do AGR; um ensaio dele confronta as duas. */
export const MARCA_DA_COPIA = "[endereço da cópia]";
export const CAMINHO_DA_COPIA = "/os-meus-dados";
export const MINUTOS_DA_COPIA = 5;
/** Texto *proposta*. */
export const TEXTO_SEM_COPIA =
  "Não consegui preparar a cópia dos seus dados agora. Peça-a outra vez daqui a pouco, ou fale com um colega da loja.";

/** Uma chave de 32 octetos em base64url. */
export const FORMA_DA_CHAVE = /^[A-Za-z0-9_-]{43}$/;
export const resumoDaChave = (chave: string): Buffer => createHash("sha256").update(chave, "utf8").digest();

/**
 * O pedido mais recente ainda sem resposta, ou o de há menos de uma hora: um envio repetido dá um endereço novo, e o de
 * antes deixa de abrir. `$1` a loja, `$2` o contacto, `$3` o resumo.
 */
export const SQL_DAR_ENDERECO = `
  UPDATE platform.dsar_requests SET copia_hash = $3, copia_em = now()
   WHERE tenant_id = $1 AND dsar_id = (
         SELECT dsar_id FROM platform.dsar_requests
          WHERE tenant_id = $1 AND contact_id = $2::uuid AND tipo = 'exportacao'
            AND (estado <> 'concluido' OR recebido_at > now() - interval '1 hour')
          ORDER BY recebido_at DESC LIMIT 1)
  RETURNING dsar_id::text
`;
/** Só depois de a Meta aceitar a mensagem. */
export const SQL_COPIA_ENTREGUE = `
  UPDATE platform.dsar_requests SET estado = 'concluido', concluido_at = greatest(now(), recebido_at)
   WHERE tenant_id = $1 AND dsar_id = $2::uuid AND estado <> 'concluido'
`;

/**
 * O corpo com o endereço, e o pedido que ele responde. Sem a marca, o corpo sai como veio.
 *
 * Uma chave de envio que já tem linha não volta a sair (`Saida`, passo 4): cunhar outra matava o endereço que o cliente já
 * tem. Aí o texto que daqui sai não vai a lado nenhum.
 */
export async function comACopia(
  corpo: Corpo,
  bd: ClienteSql,
  quem: { readonly tenantId: string; readonly contactId: string; readonly idempotencyKey: string },
  origem: string | null,
): Promise<{ readonly corpo: Corpo; readonly dsarId: string | null }> {
  if (corpo.tipo === "template" || corpo.tipo === "imagem" || !corpo.texto.includes(MARCA_DA_COPIA)) return { corpo, dsarId: null };
  if (origem !== null && (await bd.query(SQL_POR_CHAVE, [quem.tenantId, quem.idempotencyKey])).rows.length === 0) {
    const chave = randomBytes(32).toString("base64url");
    const { rows } = await bd.query(SQL_DAR_ENDERECO, [quem.tenantId, quem.contactId, resumoDaChave(chave)]);
    const dsarId = rows[0]?.["dsar_id"];
    if (typeof dsarId === "string") {
      const endereco = `${origem}${CAMINHO_DA_COPIA}#${chave}`;
      return { corpo: { ...corpo, texto: corpo.texto.replaceAll(MARCA_DA_COPIA, endereco) }, dsarId };
    }
  }
  return { corpo: { ...corpo, texto: TEXTO_SEM_COPIA }, dsarId: null };
}

/** A origem pública das páginas, sem caminho. `null` sem ela, ou com uma que não sirva: diz-se ao cliente que não deu. */
export function origemDasPaginas(env: Readonly<Record<string, string | undefined>>): string | null {
  const origem = env["ONBOARDING_ORIGEM"]?.trim() ?? "";
  return /^https:\/\/[^\s/?#]+$/.test(origem) ? origem : null;
}
