/**
 * O lembrete do carrinho deixado a meio (KAM-393), na fila do KAM-438.
 *
 * ## Só com a janela de 24 h aberta
 *
 * O ticket deixa sair fora dela por *template* aprovado e com consentimento. **Não sai**:
 * é uma mensagem de *marketing*, o Piloto não as envia (o tecto por contacto é zero), e se
 * o Regulamento as permite sem novo consentimento está *a confirmar por parecer* (KAM-104).
 * Com a janela fechada o lembrete espera por ela e, na validade, fecha-se com o motivo.
 *
 * ## Horas de silêncio
 *
 * Sai entre as 08:00 e as 20:00 de Luanda, *proposta*. Quem deixou o carrinho à noite é
 * lembrado de manhã, ainda dentro da janela. O que se escreveu e não se entregou até às 20:00
 * deixa de valer.
 *
 * ## Nunca a quem escreveu PARAR
 *
 * Também depois de «Continuar»: a conversa volta, e o consentimento que o PARAR retirou não.
 * Se dentro da janela se pode lembrar quem nunca o retirou está *a confirmar por parecer*.
 */

import {
  CARRINHO_GUARDAR_DIAS,
  CARRINHO_LEMBRAR,
  CARRINHO_LEMBRAR_APOS,
  definicoesLigadas,
  lerDefinicoes,
} from "@kamba/core-ts/definicoes";

import { paragemLigada } from "@kamba/core-ts/pagamentos";

import { CONTACTO_PAROU, LOJA_DESLIGOU, type Ambiente, type ClienteSql, type Tratador } from "../lembretes/contrato.ts";
import { desmarcar, marcar } from "../lembretes/fila.ts";
import { pelaResposta } from "../lembretes/saida.ts";
import { SQL_DESTINO } from "../servicos/reminders/consultas.ts";
import { portaoDoConsentimento } from "../servicos/reminders/deliver.ts";
import { SQL_POR_LEMBRAR, SQL_TRANCAR_CARRINHO } from "./consultas.ts";

const HORA_MS = 60 * 60_000;
const DIA_MS = 24 * HORA_MS;

/** Luanda está uma hora à frente do UTC todo o ano. */
const LUANDA_MS = HORA_MS;
const ABRE_H = 8;
const FECHA_H = 20;

/** O texto e os dois botões, aprovados pelo fundador a 2026-12-24. */
export const TEXTO_DO_LEMBRETE =
  "Ficou com artigos no carrinho desta loja. Se ainda os quiser, toque em «Ver o carrinho». Se não, toque em «Esvaziar carrinho». " +
  "Se responder PARAR, deixa de receber todas as mensagens do assistente, incluindo as dos seus pedidos.";
export const TITULO_DE_VER = "Ver o carrinho";
export const TITULO_DE_LARGAR = "Esvaziar carrinho";
/** Os prefixos dos dois ids. Iguais aos do `kamba_agr/saida.py`, que os lê no toque. */
export const PREFIXO_DE_RETOMAR_O_CARRINHO = "cart:retomar:";
export const PREFIXO_DE_LARGAR = "cart:largar:";

export const CARRINHO_FECHADO = "CARRINHO_FECHADO";
export const SEM_ARTIGOS_A_VENDA = "SEM_ARTIGOS_A_VENDA";
export const CLIENTE_ACTIVO = "CLIENTE_ACTIVO";
/** O assistente desta loja está parado (KAM-534): o lembrete convidava a uma conversa sem resposta. */
export const ASSISTENTE_PARADO = "ASSISTENTE_PARADO";
export const HORAS_DE_SILENCIO = "HORAS_DE_SILENCIO";

export interface EscolhasDoCarrinho {
  readonly guardarDias: number;
  readonly lembrar: boolean;
  readonly aposMs: number;
}

/** O que a loja escolheu, ou as omissões com as definições da loja desligadas. */
export async function escolhas(cliente: ClienteSql, tenantId: string, ambiente: Ambiente): Promise<EscolhasDoCarrinho> {
  const catalogo = [CARRINHO_GUARDAR_DIAS, CARRINHO_LEMBRAR, CARRINHO_LEMBRAR_APOS] as const;
  const [dias, lembrar, apos] = definicoesLigadas(ambiente)
    ? (await lerDefinicoes(cliente, tenantId, catalogo)).map((d) => d.valor)
    : catalogo.map((d) => d.omissao);
  return { guardarDias: Number(dias), lembrar: lembrar === true, aposMs: Number(apos) * 60_000 };
}

/** O próprio instante, ou as oito da manhã seguintes se cair nas horas de silêncio. */
export function foraDoSilencio(quando: Date): Date {
  const luanda = quando.getTime() + LUANDA_MS;
  const meiaNoite = Math.floor(luanda / DIA_MS) * DIA_MS;
  const abre = meiaNoite + ABRE_H * HORA_MS;
  if (luanda < abre) return new Date(abre - LUANDA_MS);
  if (luanda >= meiaNoite + FECHA_H * HORA_MS) return new Date(abre + DIA_MS - LUANDA_MS);
  return quando;
}

/** As próximas 20:00 de Luanda: um lembrete por entregar até lá já não se entrega. */
export function fimDoDia(agora: Date): Date {
  const luanda = agora.getTime() + LUANDA_MS;
  const fecha = Math.floor(luanda / DIA_MS) * DIA_MS + FECHA_H * HORA_MS;
  return new Date((luanda < fecha ? fecha : fecha + DIA_MS) - LUANDA_MS);
}

/** Marca o lembrete de um carrinho acabado de guardar, ou muda-lhe a hora se ainda não saiu. */
export async function lembrarCarrinho(
  cliente: ClienteSql,
  tenantId: string,
  carrinho: { readonly guardadoId: string; readonly contactId: string; readonly mexidoAt: Date; readonly expiraAt: Date },
  e: EscolhasDoCarrinho,
): Promise<void> {
  const enviarAt = foraDoSilencio(new Date(carrinho.mexidoAt.getTime() + e.aposMs));
  // A janela da Meta não vai além das 24 h da última mensagem, e o carrinho pode vencer antes.
  const validadeAte = new Date(Math.min(carrinho.mexidoAt.getTime() + DIA_MS, carrinho.expiraAt.getTime()));
  const marcado =
    e.lembrar &&
    enviarAt < validadeAte &&
    (await marcar(cliente, tenantId, {
      contactId: carrinho.contactId,
      tipo: "carrinho",
      referenciaId: carrinho.guardadoId,
      enviarAt,
      validadeAte,
    }));
  // Já saiu, ou não é para sair. O que estiver escrito e por entregar deixa de valer: o
  // cliente está aqui, a mexer no carrinho.
  if (!marcado) await desmarcar(cliente, tenantId, "carrinho", carrinho.guardadoId);
}

/** A chave da resposta: uma por carrinho, e por isso um só lembrete. */
export const SUFIXO_DA_CHAVE = ":reminder:carrinho";
export const chaveDoLembreteDoCarrinho = (guardadoId: string): string => `${guardadoId}${SUFIXO_DA_CHAVE}`;

/** `emSilencio` só se troca nos ensaios com base, que correm a qualquer hora. */
export function tratadorDosCarrinhos(
  ambiente: Ambiente,
  emSilencio: (agora: Date) => boolean = (agora) => foraDoSilencio(agora) !== agora,
): Tratador {
  return {
    async trancar(cliente, tenantId, guardadoId) {
      await cliente.query(SQL_TRANCAR_CARRINHO, [tenantId, guardadoId]);
    },
    async tratar(cliente, l, agora) {
      const { rows } = await cliente.query(SQL_POR_LEMBRAR, [l.tenantId, l.referenciaId]);
      const carrinho = rows[0];
      if (carrinho?.["aberto"] !== true) return { tipo: "saltado", motivo: CARRINHO_FECHADO };
      const e = await escolhas(cliente, l.tenantId, ambiente);
      if (!e.lembrar) return { tipo: "adiado", motivo: LOJA_DESLIGOU };
      if (carrinho["parado"] === true && paragemLigada(ambiente)) return { tipo: "adiado", motivo: ASSISTENTE_PARADO };
      if (carrinho["vende_se"] !== true) return { tipo: "saltado", motivo: SEM_ARTIGOS_A_VENDA };
      if (carrinho["parou"] === true) return { tipo: "saltado", motivo: CONTACTO_PAROU };
      const semConsentimento = await portaoDoConsentimento(cliente, l.tenantId, l.contactId);
      if (semConsentimento !== null) return { tipo: "saltado", motivo: semConsentimento };
      const escreveu = carrinho["escreveu_at"];
      if (escreveu !== null && new Date(escreveu as string | Date).getTime() > agora.getTime() - e.aposMs) {
        return { tipo: "adiado", motivo: CLIENTE_ACTIVO };
      }
      if (emSilencio(agora)) return { tipo: "adiado", motivo: HORAS_DE_SILENCIO };

      const destino = (await cliente.query(SQL_DESTINO, [l.tenantId, l.contactId])).rows[0];
      if (destino === undefined) return { tipo: "saltado", motivo: "SEM_CONVERSA" };
      const chave = chaveDoLembreteDoCarrinho(l.referenciaId);
      const validadeAte = new Date(Math.min(l.validadeAte.getTime(), fimDoDia(agora).getTime()));
      const saida = pelaResposta(cliente, { agora, validadeAte, textoDoTemplate: () => "" });
      const r = await saida.enviar({
        tenantId: l.tenantId,
        channelId: String(destino["channel_id"]),
        contactId: l.contactId,
        conversationId: String(destino["conversation_id"]),
        phoneNumberId: String(destino["phone_number_id"]),
        idempotencyKey: chave,
        corpo: {
          tipo: "botoes",
          texto: TEXTO_DO_LEMBRETE,
          botoes: [
            { id: `${PREFIXO_DE_RETOMAR_O_CARRINHO}${l.referenciaId}`, titulo: TITULO_DE_VER },
            { id: `${PREFIXO_DE_LARGAR}${l.referenciaId}`, titulo: TITULO_DE_LARGAR },
          ],
        },
        doBot: true,
        turnoIniciadoEm: agora,
      });
      return r.ok ? { tipo: "emitido", chave } : { tipo: "adiado", motivo: r.motivo };
    },
  };
}
