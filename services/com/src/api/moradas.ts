/**
 * As rotas da API interna do COM sobre a morada de uma entrega (KAM-395).
 *
 * O caminho de cada uma está na tabela `TRATADORES` do `interna.ts`, que é também quem
 * autentica e responde. Ver o `comum.ts`. **Nem o pedido nem a resposta vão para o registo.**
 */

import { CORPO_INVALIDO, type Tratador } from "./comum.ts";

const texto = (valor: unknown): valor is string | null => valor === null || typeof valor === "string";

/** `POST /internal/save-delivery-address` */
export const guardarMorada: Tratador = async (ctx, corpo, deps) => {
  if (deps.moradas === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { contact_id: contactId, zona_id: zonaId, morada_id: moradaId = null, bairro = null, referencia = null } = corpo;
  if (typeof contactId !== "string" || typeof zonaId !== "string") return CORPO_INVALIDO;
  if (!texto(moradaId) || !texto(bairro) || !texto(referencia)) return CORPO_INVALIDO;
  const resultado = await deps.moradas.guardar(ctx, { contactId, zonaId, moradaId, bairro, referencia });
  if (resultado.tipo === "erro") {
    if ("morada" in resultado) deps.log?.info({ outcome: "morada_por_guardar", error_code: resultado.morada.motivo });
    return resultado;
  }
  if (resultado.tipo === "conflito") return resultado;
  const { moradaId: id, falta, temBairro, temReferencia, temPin } = resultado.valor;
  if (falta === null) deps.log?.info({ outcome: "morada_completa" });
  return {
    tipo: "ok",
    valor: { morada_id: id, falta, tem_bairro: temBairro, tem_referencia: temReferencia, tem_pin: temPin },
  };
};

/** `POST /internal/order-address` */
export const moradaDaEncomenda: Tratador = async (ctx, corpo, deps) => {
  const orderId = corpo["order_id"];
  return typeof orderId === "string" ? await deps.operacoes.moradaDaEncomenda(ctx, orderId) : CORPO_INVALIDO;
};
