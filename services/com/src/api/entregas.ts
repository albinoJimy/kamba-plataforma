/**
 * As rotas da API interna do COM sobre as zonas de entrega da loja (KAM-396).
 *
 * O caminho de cada uma está na tabela `TRATADORES` do `interna.ts`, que é também quem
 * autentica e responde. Ver o `comum.ts`. **O destino escrito não vai para o registo**:
 * pode ser a morada do cliente.
 */

import { DESTINO_MAXIMO, type GravacaoDeZona } from "../entregas/index.ts";
import { CORPO_INVALIDO, emMinor, type Tratador } from "./comum.ts";

/** A zona que o corpo descreve, ou `null`. Só a forma: os limites são da operação. */
function zonaDoCorpo(corpo: Record<string, unknown>): GravacaoDeZona | null {
  const { id = null, versao, nome, provincia, municipio, bairros, activa } = corpo;
  const precoMinor = emMinor(corpo["preco_minor"]);
  if (id !== null && typeof id !== "string") return null;
  if (typeof versao !== "number" || !Number.isInteger(versao)) return null;
  if (typeof nome !== "string" || typeof provincia !== "string" || typeof municipio !== "string") return null;
  if (!Array.isArray(bairros) || !bairros.every((b) => typeof b === "string")) return null;
  if (precoMinor === null || typeof activa !== "boolean") return null;
  return { id, versao, nome, provincia, municipio, bairros, precoMinor, activa };
}

/** `POST /internal/delivery-zones` */
export const listarZonas: Tratador = async (ctx, corpo, deps) => {
  if (deps.zonas === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  const { todas = false, destino = null } = corpo;
  if (typeof todas !== "boolean") return CORPO_INVALIDO;
  if (destino !== null && (typeof destino !== "string" || destino.length > DESTINO_MAXIMO)) return CORPO_INVALIDO;
  return await deps.zonas.listar(ctx, { todas, destino });
};

/** `POST /internal/save-delivery-zone` */
export const gravarZona: Tratador = async (ctx, corpo, deps) => {
  if (deps.zonas === undefined) return { tipo: "erro", erro: "NOT_IMPLEMENTED" };
  // Preços noutra moeda não se convertem nem se ignoram: a loja tem uma.
  if (corpo["currency"] !== "AOA") return CORPO_INVALIDO;
  const zona = zonaDoCorpo(corpo);
  return zona === null ? CORPO_INVALIDO : await deps.zonas.gravar(ctx, zona);
};
