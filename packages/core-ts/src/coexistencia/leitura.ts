/**
 * O que um aviso `history` ou `smb_app_state_sync` diz da sincronização (KAM-543). Função pura.
 *
 * **Só contagens.** Os avisos trazem mensagens e contactos de pessoas que nunca escreveram à loja no assistente, e
 * daqui não sai um texto, um nome nem um telefone: o que sai vai a uma fila e à base.
 *
 * As formas são as da documentação da Meta (`developers.facebook.com`, referência dos *webhooks* `history` e
 * `smb_app_state_sync`, lida a 2026-12-27; **CONFIRMADO** na página, **NÃO VERIFICADO** num corpo de verdade):
 *
 * - o histórico vem em vários avisos, que podem chegar fora de ordem. Acabou quando um deles traz `progress` a 100;
 * - quem recusa partilhar o histórico dá um aviso com `errors`, e nenhuma mensagem;
 * - os contactos não têm fim: continuam a chegar sempre que o dono muda um.
 */

import { instanteDaMeta } from "../avisos_meta/leitura.ts";

export const KINDS_DE_SINCRONIZACAO = ["history", "smb_app_state_sync"] as const;
export type KindDeSincronizacao = (typeof KINDS_DE_SINCRONIZACAO)[number];

export function eDeSincronizacao(kind: string): kind is KindDeSincronizacao {
  return (KINDS_DE_SINCRONIZACAO as readonly string[]).includes(kind);
}

export interface Sincronizacao {
  /** O `entry.time`, em ISO-8601, ou `null` se não vier. */
  readonly ocorridoEm: string | null;
  readonly contactos: number;
  readonly mensagens: number;
  /** O histórico acabou: um `progress` a 100. Sempre `false` nos contactos. */
  readonly completo: boolean;
  /** Os códigos de erro da Meta, sem repetir. */
  readonly erros: readonly number[];
}

/** O fim do histórico, na escala da Meta. */
const COMPLETO = 100;

type Mapa = Readonly<Record<string, unknown>>;

function mapa(v: unknown): Mapa {
  return typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Mapa) : {};
}

function lista(v: unknown): readonly unknown[] {
  return Array.isArray(v) ? v : [];
}

/** Lê o `value` de um `change`. Nunca levanta: um corpo estranho dá zeros, e não faz acabar nada. */
export function lerSincronizacao(kind: KindDeSincronizacao, entryTime: unknown, valor: unknown): Sincronizacao {
  const v = mapa(valor);
  const ocorridoEm = instanteDaMeta(entryTime);
  if (kind === "smb_app_state_sync") {
    const contactos = lista(v["state_sync"]).filter((c) => mapa(c)["type"] === "contact").length;
    return { ocorridoEm, contactos, mensagens: 0, completo: false, erros: [] };
  }
  const lotes = lista(v["history"]).map(mapa);
  const erros = lotes.flatMap((l) => lista(l["errors"])).map((e) => Number(mapa(e)["code"]));
  return {
    ocorridoEm,
    contactos: 0,
    mensagens: lotes.flatMap((l) => lista(l["threads"])).reduce<number>((n, t) => n + lista(mapa(t)["messages"]).length, 0),
    completo: lotes.some((l) => Number(mapa(l["metadata"])["progress"]) === COMPLETO),
    erros: [...new Set(erros.filter((c) => Number.isSafeInteger(c) && c > 0))],
  };
}
