/**
 * As rotas da API interna do COM sobre os dados do cliente (KAM-394).
 *
 * **Nenhuma devolve um valor**: quem chama é o AGR, e o que ele não recebe não chega ao LLM.
 * O dono lê-os pelo `order-contact`, com auditoria. Ver o `comum.ts`.
 */

import { eCampo, type Resposta } from "../clientes/index.ts";
import { CORPO_INVALIDO, type Tratador } from "./comum.ts";

/** `POST /internal/customer-details`: que campos falta perguntar. */
export const dadosEmFalta: Tratador = async (ctx, corpo, deps) => {
  if (deps.clientes === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const contactId = corpo["contact_id"];
  return typeof contactId === "string" ? await deps.clientes.falta(ctx, contactId) : CORPO_INVALIDO;
};

function respostaDoCorpo(corpo: Record<string, unknown>): Resposta | null {
  const { resposta, valor } = corpo;
  if (resposta === "dado") return typeof valor === "string" ? { tipo: resposta, valor } : null;
  return resposta === "whatsapp" || resposta === "saltado" ? { tipo: resposta } : null;
}

/** `POST /internal/save-customer-detail` */
export const guardarDado: Tratador = async (ctx, corpo, deps) => {
  if (deps.clientes === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { contact_id: contactId, campo } = corpo;
  const resposta = respostaDoCorpo(corpo);
  if (typeof contactId !== "string" || !eCampo(campo) || resposta === null) return CORPO_INVALIDO;
  return await deps.clientes.guardar(ctx, contactId, campo, resposta);
};

/**
 * `POST /internal/delete-customer-details`: só as observações por prender.
 *
 * KAM-576: a ficha inteira deixou de sair por aqui. Apagava-se sem ver a retenção legal nem a encomenda por entregar;
 * agora apaga-a o `onboarding-lote`, pelo pedido.
 */
export const apagarDados: Tratador = async (ctx, corpo, deps) => {
  if (deps.clientes === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { contact_id: contactId, so_observacoes: so } = corpo;
  if (typeof contactId !== "string" || so !== true) return CORPO_INVALIDO;
  return await deps.clientes.largarObservacoes(ctx, contactId);
};
