/**
 * O que um *webhook* de gestão traz, lido para um objecto pequeno (KAM-441). Função pura.
 *
 * As formas são as da documentação da Meta (`developers.facebook.com`, referência dos *webhooks* do WhatsApp,
 * lida a 2026-12-27; **CONFIRMADO** na página, **NÃO VERIFICADO** num corpo recebido de verdade). Quatro diferenças
 * do que este repositório supunha:
 *
 * - nenhum destes corpos traz `metadata.phone_number_id`. O canal acha-se pelo `waba_id`;
 * - o motivo do `PARTNER_REMOVED` vem em `disconnection_info.reason`, e pode faltar;
 * - nos eventos `PARTNER_*` a conta da loja é a `waba_info.waba_id`, e o `entry.id` pode ser outro;
 * - o `phone_number_quality_update` traz o **limite** de conversas. A qualidade do número não tem *webhook*:
 *   pergunta-se à Graph (`./qualidade_graph.ts`).
 *
 * O que sai daqui vai a uma fila e à base: só os campos que alguém usa, com tecto, e nenhum é de um cliente.
 */

import type { KindDeEntrada } from "../entrada/contrato.ts";

/** Os `kind` que a gestão de canal trata. São os que o `DESTINO_POR_KIND` manda para `gestao_de_canal`. */
export const KINDS_DE_GESTAO = [
  "account_update",
  "phone_number_quality_update",
  "business_capability_update",
  "account_alerts",
  "message_template_status_update",
  "template_category_update",
  "message_template_quality_update",
] as const satisfies readonly KindDeEntrada[];
export type KindDeGestao = (typeof KINDS_DE_GESTAO)[number];

export function eDeGestao(kind: string): kind is KindDeGestao {
  return (KINDS_DE_GESTAO as readonly string[]).includes(kind);
}

/** Uma restrição do `restriction_info`. O `ate` é a `expiration`, em ISO-8601, ou `null` se não vier. */
export interface Restricao {
  readonly tipo: string;
  readonly ate: string | null;
}

export type ConteudoDeGestao =
  | {
      readonly de: "conta";
      /** O `event` do `account_update`, tal e qual. */
      readonly evento: string;
      readonly motivo: string | null;
      readonly banimento: string | null;
      readonly restricoes: readonly Restricao[];
    }
  | { readonly de: "limites"; readonly escalao: string | null; readonly maxNumeros: number | null }
  | { readonly de: "alerta"; readonly phoneNumberId: string | null; readonly texto: string }
  | { readonly de: "template"; readonly nome: string; readonly idioma: string; readonly mudanca: MudancaDeTemplate }
  /** Um corpo que não tem a forma documentada: regista-se, e não muda nada. */
  | { readonly de: "ilegivel" };

export type MudancaDeTemplate =
  /** `motivo` é o `reason`, tal e qual: só uma recusa o traz (KAM-550). */
  | { readonly que: "estado"; readonly valor: string; readonly motivo: string | null }
  | { readonly que: "qualidade"; readonly valor: string }
  /** `feita` é `false` no aviso prévio, que chega antes da mudança e traz a `correct_category`. */
  | { readonly que: "categoria"; readonly valor: string; readonly feita: boolean };

/** O que a explosão junta a um evento de gestão. */
export interface Gestao {
  /** A conta da loja: a `waba_info.waba_id`, ou a `entry.id`. */
  readonly wabaId: string;
  /** O `entry.time`, em ISO-8601, ou `null` se não vier. */
  readonly ocorridoEm: string | null;
  readonly conteudo: ConteudoDeGestao;
}

const ID_MAXIMO = 64;
const NOME_MAXIMO = 512;
const TEXTO_DO_ALERTA_MAXIMO = 500;
const RESTRICOES_MAXIMO = 20;
/** Acima disto um carimbo da Meta está em milissegundos. */
const LIMIAR_DOS_MS = 100_000_000_000;

type Mapa = Readonly<Record<string, unknown>>;

function mapa(v: unknown): Mapa {
  return typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Mapa) : {};
}

function curto(v: unknown, maximo = ID_MAXIMO): string | null {
  // Um `U+0000` fazia o PostgreSQL recusar a linha, e o trabalho repetia-se até se esgotar.
  return typeof v === "string" && v !== "" && v.length <= maximo && !v.includes("\u0000") ? v : null;
}

/** Um carimbo Unix da Meta, em número ou em texto, para ISO-8601. */
export function instanteDaMeta(v: unknown): string | null {
  const n = typeof v === "string" && /^\d{1,16}$/.test(v) ? Number(v) : v;
  if (typeof n !== "number" || !Number.isFinite(n) || n <= 0) return null;
  const data = new Date(n >= LIMIAR_DOS_MS ? n : n * 1000);
  return Number.isNaN(data.getTime()) ? null : data.toISOString();
}

function daConta(v: Mapa): ConteudoDeGestao {
  const evento = curto(v["event"]);
  if (evento === null) return { de: "ilegivel" };
  const lista = Array.isArray(v["restriction_info"]) ? (v["restriction_info"] as unknown[]) : [];
  const restricoes: Restricao[] = [];
  for (const bruta of lista.slice(0, RESTRICOES_MAXIMO)) {
    const tipo = curto(mapa(bruta)["restriction_type"]);
    if (tipo !== null) restricoes.push({ tipo, ate: instanteDaMeta(mapa(bruta)["expiration"]) });
  }
  return {
    de: "conta",
    evento,
    motivo: curto(mapa(v["disconnection_info"])["reason"]),
    banimento: curto(mapa(v["ban_info"])["waba_ban_state"]),
    restricoes,
  };
}

/**
 * O limite de conversas. `max_daily_conversations_per_business` é o do portfólio, e é o que vale; o
 * `current_limit` é o nome antigo, e só serve quando o outro falta.
 */
function dosLimites(v: Mapa): ConteudoDeGestao {
  const escalao = curto(v["max_daily_conversations_per_business"]) ?? curto(v["current_limit"]);
  const max = v["max_phone_numbers_per_business"];
  const maxNumeros = typeof max === "number" && Number.isInteger(max) && max > 0 && max < 2 ** 31 ? max : null;
  return escalao === null && maxNumeros === null ? { de: "ilegivel" } : { de: "limites", escalao, maxNumeros };
}

function doAlerta(v: Mapa): ConteudoDeGestao {
  const info = mapa(v["alert_info"]);
  const tipo = curto(info["alert_type"]);
  if (tipo === null) return { de: "ilegivel" };
  const partes = [curto(info["alert_severity"]), curto(info["alert_status"]), tipo];
  const descricao = typeof info["alert_description"] === "string" ? info["alert_description"].replaceAll("\u0000", "") : "";
  return {
    de: "alerta",
    phoneNumberId: v["entity_type"] === "PHONE_NUMBER" ? curto(String(v["entity_id"] ?? "")) : null,
    texto: `${partes.filter((p) => p !== null).join(" ")}: ${descricao}`.slice(0, TEXTO_DO_ALERTA_MAXIMO),
  };
}

function doTemplate(kind: KindDeGestao, v: Mapa): ConteudoDeGestao {
  const nome = curto(v["message_template_name"], NOME_MAXIMO);
  // A documentação mostra `en-US`; o nosso catálogo guarda `pt_PT`.
  const idioma = curto(v["message_template_language"])?.replace("-", "_") ?? null;
  const antecipada = curto(v["correct_category"]);
  const mudanca: MudancaDeTemplate | null =
    kind === "message_template_status_update"
      ? comValor(v["event"], (valor) => ({ que: "estado", valor, motivo: curto(v["reason"]) }))
      : kind === "message_template_quality_update"
        ? comValor(v["new_quality_score"], (valor) => ({ que: "qualidade", valor }))
        : // No aviso prévio a `new_category` é a de agora, e a que aí vem é a `correct_category`.
          comValor(antecipada ?? v["new_category"], (valor) => ({ que: "categoria", valor, feita: antecipada === null }));
  return nome === null || idioma === null || mudanca === null ? { de: "ilegivel" } : { de: "template", nome, idioma, mudanca };
}

function comValor(v: unknown, fazer: (valor: string) => MudancaDeTemplate): MudancaDeTemplate | null {
  const valor = curto(v);
  return valor === null ? null : fazer(valor);
}

/** Lê o `value` de um `change` de gestão. Nunca levanta: um corpo estranho sai `ilegivel`. */
export function lerGestao(kind: KindDeGestao, entryId: string, entryTime: unknown, valor: unknown): Gestao {
  const v = mapa(valor);
  const conteudo =
    kind === "account_update"
      ? daConta(v)
      : kind === "phone_number_quality_update" || kind === "business_capability_update"
        ? dosLimites(v)
        : kind === "account_alerts"
          ? doAlerta(v)
          : doTemplate(kind, v);
  return {
    wabaId: curto(mapa(v["waba_info"])["waba_id"]) ?? entryId,
    ocorridoEm: instanteDaMeta(entryTime),
    conteudo,
  };
}
