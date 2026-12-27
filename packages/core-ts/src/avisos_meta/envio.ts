/** O estado do canal que o envio lê (KAM-441): a porta `estado` do `Saida`, que nenhum serviço ligava. */

import type { ClienteSql, ObterEstado } from "../outbound/contrato.ts";
import { SQL_ESTADO_PARA_ENVIO } from "./consultas.ts";
import { avisosDaBase, estadoParaEnvio } from "./estado.ts";

/** `null` se o canal não existe na loja: o `Saida` recusa, porque não se envia por um canal que não se encontra. */
export function estadoPelosAvisos(bd: ClienteSql, agora: () => Date = () => new Date()): ObterEstado {
  return async (tenantId, phoneNumberId) => {
    const { rows } = await bd.query<{ estado: string; motivo_restricao: string | null; avisos_meta: unknown }>(
      SQL_ESTADO_PARA_ENVIO,
      [tenantId, phoneNumberId],
    );
    const l = rows[0];
    return l === undefined ? null : estadoParaEnvio(l.estado, l.motivo_restricao, avisosDaBase(l.avisos_meta), agora());
  };
}
