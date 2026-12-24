/**
 * A mensagem de um lembrete, escrita como uma resposta do Assistente (KAM-438).
 *
 * O *job* **não fala com a Meta**. Escreve a linha da `agent_replies` e o evento
 * `agent.replied` na transacção que marca o lembrete como emitido, e quem envia é o
 * consumidor `outbound` (`@kamba/core-ts/resposta`). Ganha-se o que ele já garante:
 *
 * - a marca e a mensagem gravam-se juntas, ou nenhuma: não há «enviado e por marcar»;
 * - uma falha ambígua da Meta não se reenvia, e fica com o código na `outbound_messages`;
 * - a guarda dos modos volta a correr no instante do envio, com a conversa trancada;
 * - o *job* não precisa do *token* da Meta nem do telefone do cliente.
 *
 * As recusas decidem-se aqui, antes de escrever, com o `decidir` do Outbound: uma
 * recusa depois da linha gastava a chave, e o lembrete perdia-se.
 */

import { validarPayload } from "@kamba/core-ts/eventos";
import { decidir, SQL_TEMPLATE, type Template } from "@kamba/core-ts/outbound";
import { TIPO_DA_RESPOSTA } from "@kamba/core-ts/resposta";

import { SQL_EMITIR_BOOKING_CREATED as SQL_EMITIR } from "../servicos/consultas.ts";
import type { PortaDeSaida } from "../servicos/reminders/contrato.ts";
import { SQL_CONVERSA, SQL_ESCREVER_RESPOSTA } from "./consultas.ts";
import { CONTACTO_PAROU, CONVERSA_COM_PESSOA, CONVERSA_PAUSADA, type ClienteSql } from "./contrato.ts";

/**
 * Quanto a janela da Meta tem de durar ainda para se escrever texto livre. Dez
 * minutos, *proposta*: entre a escrita e o envio há a fila e a espera pela conversa,
 * e um texto que chegue com a janela fechada perde-se.
 */
export const MARGEM_DA_JANELA_MS = 10 * 60_000;

/** A versão do `agent.replied`: a que o AGR emite. */
const VERSAO_DA_RESPOSTA = 1;

export interface OpcoesDaSaida {
  readonly agora: Date;
  readonly validadeAte: Date;
  /** O texto por extenso de um corpo de *template*, para a linha da resposta. */
  readonly textoDoTemplate: (parametros: readonly string[]) => string;
}

type Pedido = Parameters<PortaDeSaida["enviar"]>[0];
type Resultado = Awaited<ReturnType<PortaDeSaida["enviar"]>>;

const recusa = (motivo: string): Resultado => ({ ok: false, motivo, codigo: null });

async function lerTemplate(cliente: ClienteSql, pedido: Pedido): Promise<Template | null> {
  if (pedido.corpo.tipo !== "template") return null;
  const { rows } = await cliente.query(SQL_TEMPLATE, [pedido.tenantId, pedido.corpo.nome, pedido.corpo.idioma]);
  const l = rows[0];
  if (l === undefined) return null;
  return {
    name: String(l["name"]),
    lang: String(l["lang"]),
    category: l["category"] as Template["category"],
    status: l["status"] as Template["status"],
    quality: l["quality"] as Template["quality"],
    bloqueadoEm: l["bloqueado_em"] === null ? null : new Date(String(l["bloqueado_em"])),
  };
}

/** A porta de saída do KAM-048, ligada à `agent_replies` na transacção de `cliente`. */
export function pelaResposta(cliente: ClienteSql, o: OpcoesDaSaida): PortaDeSaida {
  return {
    async enviar(pedido) {
      const { rows } = await cliente.query(SQL_CONVERSA, [pedido.tenantId, pedido.conversationId]);
      const conversa = rows[0];
      if (conversa === undefined) return recusa("SEM_CONVERSA");
      if (conversa["mode"] !== "bot") {
        if (conversa["mode"] !== "pausada") return recusa(CONVERSA_COM_PESSOA);
        return recusa(conversa["parou"] === true ? CONTACTO_PAROU : CONVERSA_PAUSADA);
      }

      const fim = conversa["window_expires_at"];
      const decisao = decidir(
        pedido.corpo,
        { expiraEm: fim === null ? null : new Date(new Date(fim as string | Date).getTime() - MARGEM_DA_JANELA_MS) },
        o.agora,
        await lerTemplate(cliente, pedido),
        { estadoTenant: String(conversa["estado_tenant"]), estadoCanal: String(conversa["estado_canal"]) },
      );
      if (!decisao.enviar) return recusa(decisao.motivo);

      const template = pedido.corpo.tipo === "template" ? pedido.corpo : null;
      const texto = pedido.corpo.tipo === "template" ? o.textoDoTemplate(pedido.corpo.parametros) : pedido.corpo.texto;
      const escrita = await cliente.query(SQL_ESCREVER_RESPOSTA, [
        pedido.tenantId,
        pedido.idempotencyKey,
        pedido.contactId,
        pedido.conversationId,
        texto,
        o.agora.toISOString(),
        template?.nome ?? null,
        template === null ? [] : [...template.parametros],
        o.validadeAte.toISOString(),
        JSON.stringify(pedido.corpo.tipo === "botoes" ? pedido.corpo.botoes : []),
      ]);
      const replyId = escrita.rows[0]?.["reply_id"];
      if (replyId === undefined) return { ok: true, id: "", wamid: null, kind: decisao.kind, repetido: true };

      const payload = {
        reply_id: String(replyId),
        thread_id: `${pedido.tenantId}:${pedido.contactId}`,
        conversation_id: pedido.conversationId,
        contact_id: pedido.contactId,
        canal: "whatsapp",
      };
      validarPayload(TIPO_DA_RESPOSTA, VERSAO_DA_RESPOSTA, payload);
      await cliente.query(SQL_EMITIR, [
        TIPO_DA_RESPOSTA,
        VERSAO_DA_RESPOSTA,
        pedido.tenantId,
        "conversation",
        pedido.conversationId,
        JSON.stringify(payload),
        "P0",
        ["atendimento"],
      ]);
      return { ok: true, id: String(replyId), wamid: null, kind: decisao.kind, repetido: false };
    },
  };
}
