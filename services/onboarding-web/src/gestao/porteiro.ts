/**
 * O porteiro das decisões (KAM-654): confere a assinatura de uma pessoa, e só então chama a base.
 *
 * É outro processo, com outro papel da base, e **não confia na página**: lê a lista de pessoas ele próprio, e faz só o que o
 * texto assinado diz. Uma página tomada por alguém lê casos, e sem a chave de uma pessoa não decide nenhum. O que ela pode é
 * mostrar um caso e dar outro a assinar: isso não se resolve aqui, e está escrito no `docs/gestao.md` §6.
 */

import { lerJsonAte } from "@kamba/core-ts";
import { Hono } from "hono";

import { SERVICE } from "../meta.ts";
import { type Pessoas, type Recusa, type Sitio, codigoDoErro, conferir } from "./chaves.ts";
import { desafioDo, lerPedido } from "./decisoes.ts";
import type { Consultavel } from "./leituras.ts";
import { Contadores, Selo } from "./selo.ts";
import { LISTAS_DO_PERFIL } from "./textos.ts";

/** *Proposta*. Do «Continuar» até à chave: ler o resumo e escrever o PIN. */
export const PRAZO_DO_NUMERO_MS = 5 * 60_000;
const CORPO_MAXIMO = 32_768;
export const SQL_DECIDIR = "SELECT platform.gestao_decidir($1, $2, $3, $4, $5, $6) AS desfecho";

/** O que a página manda: o texto assinado e o que a chave respondeu, tudo em base64url menos o texto. */
export interface Assinado {
  readonly pedido: string;
  readonly credencial: string;
  readonly cliente: string;
  readonly autenticador: string;
  readonly assinatura: string;
}
export type RecusaDoPorteiro = Recusa | "pedido" | "outra_pessoa" | "perfil" | "prazo";
export type RespostaDoPorteiro = { readonly desfecho: string } | { readonly recusa: RecusaDoPorteiro };

export interface OpcoesDoPorteiro {
  readonly sitio: Sitio;
  readonly pessoas: () => Promise<Pessoas>;
  readonly base: Consultavel;
  /** O que aconteceu, para o registo do serviço. Sem o texto do pedido, que leva o motivo. */
  readonly dizer?: (que: "decidiu" | "recusou" | "falhou", codigo: string) => void;
  readonly agora?: () => number;
}

const CAMPOS = ["pedido", "credencial", "cliente", "autenticador", "assinatura"] as const;
const octetos = (texto: string): Buffer => Buffer.from(texto, "base64url");

/** Sem opções, o processo está desligado: responde à sonda e recusa o resto. */
export function criarPorteiro(o: OpcoesDoPorteiro | null): Hono {
  const app = new Hono();
  const selo = new Selo(o?.agora);
  const contadores = new Contadores();
  app.get("/healthz", (c) => c.json({ status: "ok", service: SERVICE }));
  if (o === null) return app;

  app.get("/numero", (c) => c.json({ numero: selo.dar("decidir") }));

  const decidir = async (a: Assinado): Promise<RespostaDoPorteiro> => {
    const pedido = lerPedido(a.pedido);
    if (pedido === null) return { recusa: "pedido" };
    const lido = conferir(a, await o.pessoas(), o.sitio, (d) => d === desafioDo(a.pedido));
    if ("recusa" in lido) return { recusa: lido.recusa };
    const { pessoa, perfil, credencial, publica } = lido.pessoa;
    if (pedido.pessoa !== pessoa) return { recusa: "outra_pessoa" };
    if (!(LISTAS_DO_PERFIL[perfil] as readonly string[]).includes(pedido.lista)) return { recusa: "perfil" };
    if (!selo.serve("decidir", pedido.numero, PRAZO_DO_NUMERO_MS)) return { recusa: "prazo" };
    if (!contadores.andou(credencial, lido.contador)) return { recusa: "contador" };
    try {
      const { rows } = await o.base.query(SQL_DECIDIR, [a.pedido, credencial, publica, octetos(a.cliente), octetos(a.autenticador), octetos(a.assinatura)]);
      return { desfecho: String(rows[0]?.["desfecho"]) };
    } catch (erro) {
      // Duas entregas ao mesmo tempo: a segunda espera pela primeira, e a base recusa-lhe o número.
      if ((erro as { code?: string }).code === "23505") return { desfecho: "assinatura_repetida" };
      throw erro;
    }
  };

  app.post("/decidir", async (c) => {
    try {
      const corpo = (await lerJsonAte(c.req.raw, CORPO_MAXIMO)) as Partial<Assinado> | null | undefined;
      const inteiro = typeof corpo === "object" && corpo !== null && CAMPOS.every((n) => typeof corpo[n] === "string");
      const r = inteiro ? await decidir(corpo as Assinado) : ({ recusa: "pedido" } as const);
      o.dizer?.("recusa" in r ? "recusou" : "decidiu", "recusa" in r ? r.recusa : r.desfecho);
      return c.json(r, "recusa" in r ? 403 : 200);
    } catch (erro) {
      o.dizer?.("falhou", (erro as { code?: string }).code ?? codigoDoErro(erro));
      return c.json({}, 503);
    }
  });
  return app;
}

/** O porteiro visto da página. */
export interface Porteiro {
  numero(): Promise<string>;
  decidir(assinado: Assinado): Promise<RespostaDoPorteiro>;
}

/** Mais do que a base leva a desistir: uma resposta que se perde deixa a pessoa sem saber se decidiu. */
const ESPERA_MS = 30_000;

export function porteiroEm(endereco: string): Porteiro {
  const pedir = async (caminho: string, opcoes: RequestInit = {}): Promise<Record<string, unknown>> => {
    const r = await fetch(new URL(caminho, endereco), { ...opcoes, redirect: "error", signal: AbortSignal.timeout(ESPERA_MS) });
    if (r.status !== 200 && r.status !== 403) throw new Error(`porteiro_${r.status}`);
    return (await r.json()) as Record<string, unknown>;
  };
  return {
    numero: async () => {
      const { numero } = await pedir("/numero");
      if (typeof numero !== "string") throw new Error("porteiro_sem_numero");
      // Um número com outra hora deixava guardar a assinatura para mais tarde, e o `db/assinaturas.py` confere-a por ela.
      const dele = Buffer.from(numero, "base64url");
      if (dele.length !== 56 || Math.abs(Date.now() - Number(dele.readBigUInt64BE(0))) > 60_000) throw new Error("porteiro_com_outra_hora");
      return numero;
    },
    decidir: async (assinado) => {
      const r = await pedir("/decidir", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(assinado) });
      if (typeof r["desfecho"] !== "string" && typeof r["recusa"] !== "string") throw new Error("porteiro_sem_resposta");
      return r as RespostaDoPorteiro;
    },
  };
}
