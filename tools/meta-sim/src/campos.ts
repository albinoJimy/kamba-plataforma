/**
 * Os onze campos de webhook, um construtor por campo (KAM-024, critério 2).
 *
 * A lista é a de `docs/tecnica/01` §4.4 — onze campos, todos **CONFIRMADO** — e
 * é a mesma que o critério do KAM-016 fixa como conjunto a subscrever. O
 * `KIND_POR_CAMPO` de `@kamba/core-ts/entrada` tem dez: o `messages` está à
 * parte lá porque dá **dois** `kind` (`message` e `statuses`, que chegam no
 * mesmo `value` e têm destinos opostos). Aqui são onze construtores, e um teste
 * confronta os dez do mapa mais o `messages` com estas chaves.
 *
 * ## Os de mensagens têm `metadata`, e os de gestão não (KAM-441)
 *
 * É de `metadata.phone_number_id` que o CHR tira a pergunta que resolve o tenant
 * (KAM-014). Num campo de mensagens, um `value` sem `metadata` é um caso **adversário** e vive no `adversos.ts`. Os
 * sete de gestão (`account_update`, limites, alertas e *templates*) nunca o trazem: a documentação da Meta, lida a
 * 2026-12-27, só os liga à conta, pelo `entry.id`. Um simulador que o punha escondia que o canal tem de se achar
 * por ela.
 *
 * ## O que é NÃO VERIFICADO, e fica declarado em vez de inventado
 *
 * O nome do array dentro de `smb_message_echoes` **não está confirmado**: o `E1`
 * §5 não o diz e nenhuma página primária foi lida. O `core-ts` trata-o pela
 * regra geral e reconhece `message_echoes` como *proposta* (`ARRAY_DOS_ECHOES`);
 * este módulo usa o **mesmo** nome, importado de lá, para que o dia em que o
 * KAM-017 o fixar mude um sítio e não dois.
 *
 * A forma interna de `history` e `smb_app_state_sync` é **INDÍCIO**: as páginas lidas nomeiam os campos
 * e os seus motivos, não a estrutura completa do `value`. O simulador produz a
 * forma mínima que o roteamento do KAM-013 precisa — `field` e `value` com
 * `metadata` — e **não** inventa sub-objectos ricos que nenhuma fonte descreve.
 * É a *suite* online do critério 8 que os compara com o que a Meta manda.
 */

import { ARRAY_DOS_ECHOES, CAMPO_DAS_MENSAGENS, KIND_POR_CAMPO } from "@kamba/core-ts/entrada";

import { CODIGOS_CONFIRMADOS } from "./codigos.ts";
import type { Canal, Interlocutor } from "./identificadores.ts";
import { wamid } from "./identificadores.ts";
import { estado, type Estado } from "./estados.ts";
import { contacto, mensagem, type Tipo, type VarianteInteractiva } from "./mensagens.ts";
import type { Gerador } from "./semente.ts";

/** Os onze campos, pela ordem do §4.4. */
export const CAMPOS = [
  CAMPO_DAS_MENSAGENS,
  "smb_message_echoes",
  "history",
  "smb_app_state_sync",
  "account_update",
  "phone_number_quality_update",
  "business_capability_update",
  "account_alerts",
  "message_template_status_update",
  "template_category_update",
  "message_template_quality_update",
] as const;
export type Campo = (typeof CAMPOS)[number];

/**
 * Os seis motivos de `PARTNER_REMOVED` (§4.4, CONFIRMADO).
 *
 * São o que diz **porque** é que o canal deixou de chegar, e é o `account_update`
 * que leva o estado do canal a `desligado` (KAM-021). Um `account_update` sem
 * motivo não diz nada a ninguém, e é por isso que a *fixture* os enumera.
 */
export const MOTIVOS_DE_REMOCAO = [
  "PRIMARY_INACTIVITY",
  "COMPANION_INACTIVITY",
  "BUSINESS_DOWNGRADE",
  "CHANGE_NUMBER",
  "USER_RE_REGISTERED",
  "ACCOUNT_DISCONNECTED",
] as const;
export type MotivoDeRemocao = (typeof MOTIVOS_DE_REMOCAO)[number];

/** As notas de qualidade de um *template*, e do `quality_rating` de um número (`E1` §5: GREEN/YELLOW/RED). */
export const QUALIDADES = ["GREEN", "YELLOW", "RED"] as const;

/** Os escalões do `max_daily_conversations_per_business`. O escalão 1.000 **já não existe** (`E1` §5). */
export const ESCALOES = ["TIER_250", "TIER_2K", "TIER_10K", "TIER_100K", "TIER_UNLIMITED"] as const;

/** Os estados do ciclo de vida de um template. */
export const ESTADOS_DE_TEMPLATE = ["APPROVED", "REJECTED", "PAUSED", "PENDING", "DISABLED"] as const;

/** As categorias de template. O Piloto só usa as duas primeiras (KAM-015). */
export const CATEGORIAS_DE_TEMPLATE = ["UTILITY", "AUTHENTICATION", "MARKETING"] as const;

/** O `metadata` que todo o `value` leva. */
function metadata(canal: Canal): Record<string, unknown> {
  return {
    display_phone_number: canal.displayPhoneNumber,
    phone_number_id: canal.phoneNumberId,
  };
}

/** Opções comuns a um construtor de campo. */
export interface Opcoes {
  readonly canal: Canal;
  readonly quem: Interlocutor;
  /** Para `messages`: os tipos a incluir. Por omissão, um `text`. */
  readonly tipos?: readonly Tipo[];
  /** Para `messages`: os estados a incluir, do mesmo `wamid`. */
  readonly estados?: readonly Estado[];
  /** `false` omite o `wa_id`/`from` (o caso do *username*, `E1` §3). */
  readonly comWaId?: boolean;
  /** Para `account_update`: o motivo da remoção. */
  readonly motivo?: MotivoDeRemocao;
  /** Para `history`: o dono recusou partilhá-lo (2593109). Por omissão, partilhou. */
  readonly semHistorico?: boolean;
  /** Para `history`: o `progress` do aviso. Por omissão, 100, que é o fim. */
  readonly progresso?: number;
  /** Para os campos de template: o nome do template. */
  readonly template?: string;
  /** Para `messages` com `interactive`: a variante. Por omissão, `button_reply`. */
  readonly variante?: VarianteInteractiva;
  /** Para `messages`: o texto dos itens que o levam. */
  readonly texto?: string;
}

/**
 * O `value` de um campo.
 *
 * Um `switch` exaustivo sobre `CAMPOS`: um campo novo sem construtor é erro de
 * compilação, e não um `value` vazio que passava pelo roteamento sem ninguém
 * notar. É o mesmo desenho do `DESTINO_POR_KIND` do KAM-013.
 */
export function valorDe(g: Gerador, campo: Campo, opcoes: Opcoes): Record<string, unknown> {
  const { canal, quem } = opcoes;
  const comWaId = opcoes.comWaId ?? true;
  const base = { messaging_product: "whatsapp", metadata: metadata(canal) };

  switch (campo) {
    case "messages": {
      const tipos = opcoes.tipos ?? (["text"] as const);
      const itens = tipos.map((tipo) =>
        mensagem(g, quem, tipo, {
          comWaId,
          ...(opcoes.variante === undefined ? {} : { variante: opcoes.variante }),
          ...(opcoes.texto === undefined ? {} : { texto: opcoes.texto }),
        }),
      );
      const valor: Record<string, unknown> = { ...base };
      if (itens.length > 0) {
        valor.contacts = [contacto(quem, comWaId)];
        valor.messages = itens;
      }
      if (opcoes.estados !== undefined && opcoes.estados.length > 0) {
        const alvo = wamid(g, quem.waId);
        valor.statuses = opcoes.estados.map((e) =>
          estado(g, {
            wamid: alvo,
            estado: e,
            recipienteId: quem.waId,
            recipienteUserId: quem.userId,
          }),
        );
      }
      return valor;
    }

    case "smb_message_echoes": {
      // O **eco** é a mensagem que o **dono** mandou pela app, em coexistência:
      // vai do negócio para o cliente, pelo que não tem `from` do cliente. O
      // nome do array é *proposta* — ver a nota do módulo.
      const numero = quem.waId;
      return {
        ...base,
        [ARRAY_DOS_ECHOES]: [
          {
            id: wamid(g, numero),
            to: numero,
            timestamp: String(1_790_812_800 + g.inteiro(30 * 24 * 60 * 60)),
            type: "text",
            text: { body: "Temos sim, passe por aqui" },
          },
        ],
      };
    }

    case "history":
      // Só ingestão; **jamais** dispara resposta do bot (`01` §9.4). O erro
      // 2593109 é «o cliente não partilhou histórico» (§4.4, CONFIRMADO), e
      // vem **em vez** das mensagens: por omissão, a *fixture* é o histórico
      // inteiro num aviso; com `semHistorico`, é a recusa (KAM-543).
      return {
        ...base,
        history: [
          opcoes.semHistorico === true
            ? {
                errors: [
                  {
                    code: CODIGOS_CONFIRMADOS.semHistorico,
                    title: "History not shared",
                    message: "The customer did not share chat history.",
                  },
                ],
              }
            : {
                metadata: { phase: 2, chunk_order: 1, progress: opcoes.progresso ?? 100 },
                threads: [
                  {
                    id: quem.waId,
                    messages: [mensagem(g, quem, "text", { comWaId, texto: "Mensagem antiga" })],
                  },
                ],
              },
        ],
      };

    case "smb_app_state_sync":
      return {
        ...base,
        state_sync: [
          {
            type: "contact",
            action: "add",
            metadata: { timestamp: String(1_790_812_800 + g.inteiro(30 * 24 * 60 * 60)) },
            contact: { full_name: quem.nome, phone_number: quem.waId },
          },
        ],
      };

    case "account_update":
      return {
        event: "PARTNER_REMOVED",
        waba_info: { waba_id: canal.wabaId, owner_business_id: g.texto(15, "0123456789") },
        disconnection_info: { reason: opcoes.motivo ?? g.escolher(MOTIVOS_DE_REMOCAO) },
      };

    case "phone_number_quality_update": {
      // Apesar do nome, traz o **limite** e não a qualidade: essa pergunta-se à Graph (KAM-441).
      const escalao = g.escolher(ESCALOES);
      return {
        display_phone_number: canal.displayPhoneNumber,
        event: g.escolher(["ONBOARDING", "THROUGHPUT_UPGRADE"] as const),
        current_limit: escalao,
        max_daily_conversations_per_business: escalao,
      };
    }

    case "business_capability_update":
      return {
        max_daily_conversations_per_business: g.escolher(ESCALOES),
        max_phone_numbers_per_business: g.escolher([2, 20] as const),
      };

    case "account_alerts":
      return {
        entity_type: "PHONE_NUMBER",
        entity_id: canal.phoneNumberId,
        alert_info: {
          alert_severity: g.escolher(["INFORMATIONAL", "WARNING", "CRITICAL"] as const),
          alert_status: g.escolher(["ACTIVE", "NONE"] as const),
          alert_type: "OBA_APPROVED",
          alert_description: "Alerta sintetico do simulador.",
        },
      };

    case "message_template_status_update":
      return {
        event: g.escolher(ESTADOS_DE_TEMPLATE),
        message_template_id: g.texto(15, "0123456789"),
        message_template_name: opcoes.template ?? "confirmacao_de_pedido",
        message_template_language: "pt_PT",
        reason: "NONE",
      };

    case "template_category_update":
      // **A recategorização para `marketing` bloqueia o uso do template** e
      // alerta (critério 9 do KAM-015). A *fixture* produz exactamente esse
      // caso, que é o que lá tem de ser testado.
      return {
        message_template_id: g.texto(15, "0123456789"),
        message_template_name: opcoes.template ?? "confirmacao_de_pedido",
        message_template_language: "pt_PT",
        previous_category: "UTILITY",
        new_category: "MARKETING",
      };

    case "message_template_quality_update":
      return {
        previous_quality_score: "GREEN",
        new_quality_score: g.escolher(["YELLOW", "RED"] as const),
        message_template_id: g.texto(15, "0123456789"),
        message_template_name: opcoes.template ?? "confirmacao_de_pedido",
        message_template_language: "pt_PT",
      };
  }
}

/** O `kind` que o KAM-013 dá a um campo. Para o relatório de cobertura. */
export function kindsDe(campo: Campo): readonly string[] {
  if (campo === CAMPO_DAS_MENSAGENS) return ["message", "statuses"];
  const kind = KIND_POR_CAMPO[campo];
  return kind === undefined ? [] : [kind];
}
