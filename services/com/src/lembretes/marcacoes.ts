/**
 * O lembrete de uma marcação, na fila do KAM-438.
 *
 * `lembretesDasMarcacoes` é a porta do `ServicosModule`: marca na confirmação,
 * desmarca no cancelamento, e diz se a promessa «vai receber um aviso» se pode fazer.
 * `tratadorDasMarcacoes` é o outro lado: a volta do *job* chama-o, e ele corre os
 * portões do KAM-048 (`entregarLembrete`) sem os reescrever.
 */

import {
  ANTECEDENCIA_DO_LEMBRETE,
  definicoesLigadas,
  LEMBRAR_MARCACOES,
  lerDefinicoes,
} from "@kamba/core-ts/definicoes";

import type { Marcacao, PortaDosLembretes } from "../servicos/contrato.ts";
import { IDIOMA_DO_LEMBRETE, TEMPLATE_DO_LEMBRETE } from "../servicos/reminders/contrato.ts";
import { chaveDoLembrete, entregarLembrete, portaoDoConsentimento } from "../servicos/reminders/deliver.ts";
import { agendamentoDaMarcacao } from "../servicos/reminders/schedule.ts";
import { corpoComParametros } from "../servicos/reminders/template.ts";
import { SQL_PROMETIDO, SQL_TRANCAR_MARCACAO } from "./consultas.ts";
import { LOJA_DESLIGOU, type Ambiente, type ClienteSql, type Tratador } from "./contrato.ts";
import { desmarcar, marcar } from "./fila.ts";
import { MARGEM_DA_JANELA_MS, pelaResposta } from "./saida.ts";

const HORA_MS = 60 * 60_000;

/**
 * Quanto antes da marcação o lembrete deixa de sair. **Um quarto de hora, *proposta*.**
 * Mais tarde já não serve para remarcar; e é a folga que impede um envio que ficou à
 * espera da conversa, ou de um reenvio, de chegar depois da hora.
 */
export const MARGEM_DA_HORA_MS = 15 * 60_000;

/** O *job* corre de cinco em cinco minutos: a janela tem de chegar à volta que o apanha. */
const ENTRE_VOLTAS_MS = 5 * 60_000;

/** O que a loja escolheu, ou as omissões com as definições da loja desligadas. */
async function escolhas(
  cliente: ClienteSql,
  tenantId: string,
  ambiente: Ambiente,
): Promise<{ readonly ligados: boolean; readonly antecedenciaMs: number }> {
  if (!definicoesLigadas(ambiente)) {
    return { ligados: LEMBRAR_MARCACOES.omissao, antecedenciaMs: ANTECEDENCIA_DO_LEMBRETE.omissao * HORA_MS };
  }
  const [ligados, horas] = await lerDefinicoes(cliente, tenantId, [LEMBRAR_MARCACOES, ANTECEDENCIA_DO_LEMBRETE]);
  return { ligados: ligados?.valor === true, antecedenciaMs: Number(horas?.valor) * HORA_MS };
}

/** Os motivos que fecham o lembrete: a marcação já não é a que se ia lembrar. */
const DEFINITIVOS: readonly string[] = [
  "MARCACAO_INEXISTENTE",
  "MARCACAO_NAO_CONFIRMADA",
  "MARCACAO_REMARCADA",
  "CHAVE_GASTA",
];

export function lembretesDasMarcacoes(ambiente: Ambiente): PortaDosLembretes {
  return {
    async marcar(cliente: ClienteSql, tenantId: string, marcacao: Marcacao, agora: Date): Promise<void> {
      const { ligados, antecedenciaMs } = await escolhas(cliente, tenantId, ambiente);
      if (!ligados) return;
      const decisao = agendamentoDaMarcacao(agora, marcacao, antecedenciaMs);
      if (!decisao.agenda) return;
      await marcar(cliente, tenantId, {
        contactId: marcacao.contactId,
        tipo: "marcacao",
        referenciaId: marcacao.bookingId,
        enviarAt: decisao.enviarAt,
        validadeAte: new Date(new Date(marcacao.inicioAt).getTime() - MARGEM_DA_HORA_MS),
      });
    },
    desmarcar: (cliente, tenantId, bookingId) => desmarcar(cliente, tenantId, "marcacao", bookingId),
    async prometido(cliente: ClienteSql, tenantId: string, marcacao: Marcacao): Promise<boolean> {
      if (!(await escolhas(cliente, tenantId, ambiente)).ligados) return false;
      if ((await portaoDoConsentimento(cliente, tenantId, marcacao.contactId)) !== null) return false;
      const { rows } = await cliente.query(SQL_PROMETIDO, [
        tenantId,
        marcacao.bookingId,
        TEMPLATE_DO_LEMBRETE,
        IDIOMA_DO_LEMBRETE,
        (MARGEM_DA_JANELA_MS + ENTRE_VOLTAS_MS) / 1_000,
      ]);
      return rows[0]?.["prometido"] === true;
    },
  };
}

export function tratadorDasMarcacoes(ambiente: Ambiente): Tratador {
  return {
    async trancar(cliente, tenantId, bookingId) {
      await cliente.query(SQL_TRANCAR_MARCACAO, [tenantId, bookingId]);
    },
    async tratar(cliente, lembrete, agora) {
      if (!(await escolhas(cliente, lembrete.tenantId, ambiente)).ligados) {
        return { tipo: "adiado", motivo: LOJA_DESLIGOU };
      }
      const r = await entregarLembrete(
        {
          // Já se está dentro da transacção do tenant: os portões e a escrita são uma só.
          comTenant: (_tenant, trabalho) => trabalho(cliente),
          saida: pelaResposta(cliente, {
            agora,
            validadeAte: lembrete.validadeAte,
            textoDoTemplate: corpoComParametros,
          }),
          // O motivo fica no lembrete. O aviso ao dono na conversa dele é o KAM-434.
          avisarDono: null,
          agora: () => agora,
        },
        lembrete.tenantId,
        { booking_id: lembrete.referenciaId, inicio_at: new Date(lembrete.validadeAte.getTime() + MARGEM_DA_HORA_MS).toISOString() },
      );
      if (r.enviado) return { tipo: "emitido", chave: chaveDoLembrete(lembrete.referenciaId) };
      return { tipo: DEFINITIVOS.includes(r.motivo) ? "saltado" : "adiado", motivo: r.motivo };
    },
  };
}
