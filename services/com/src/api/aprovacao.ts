/**
 * As rotas da API interna do COM sobre as encomendas que esperam pela loja (KAM-432).
 *
 * O caminho de cada uma está na tabela `TRATADORES` do `interna.ts`.
 */

import { eMotivoDaRecusa } from "../aprovacao/index.ts";
import { CORPO_INVALIDO, type Tratador } from "./comum.ts";

const DESLIGADA = { tipo: "erro", erro: "NOT_IMPLEMENTED" } as const;

/** O contacto por quem o assistente fala. O painel não o manda: quem entrou já é o dono. */
function contactoDe(corpo: Record<string, unknown>): { readonly contacto?: string } | null {
  const valor = corpo["contact_id"] ?? null;
  if (valor === null) return {};
  return typeof valor === "string" ? { contacto: valor } : null;
}

/** `POST /internal/pending-approvals`: `{ itens }`, as que esperam pela loja, da que acaba primeiro. */
export const porAprovar: Tratador = async (ctx, corpo, deps) => {
  if (deps.aprovacao === undefined) return DESLIGADA;
  const quem = contactoDe(corpo);
  if (quem === null) return CORPO_INVALIDO;
  const lidas = await deps.aprovacao.porAprovar(ctx, quem.contacto);
  return lidas.tipo === "ok" ? { tipo: "ok", valor: { itens: lidas.valor } } : lidas;
};

/** `POST /internal/decide-order`: a loja aceita, ou recusa com um `motivo`. Repetir responde o que ficou. */
export const decidir: Tratador = async (ctx, corpo, deps) => {
  if (deps.aprovacao === undefined) return DESLIGADA;
  const { order_id: orderId, aceite } = corpo;
  const [quem, motivo] = [contactoDe(corpo), corpo["motivo"] ?? "outro"];
  if (typeof orderId !== "string" || typeof aceite !== "boolean" || quem === null || !eMotivoDaRecusa(motivo)) {
    return CORPO_INVALIDO;
  }
  return await deps.aprovacao.decidir(ctx, orderId, aceite ? null : motivo, quem.contacto);
};
