/**
 * O SMS pela Kassala, da SudoMakes (KAM-483): o fornecedor contratado pelo fundador a 2026-12-25.
 *
 * A API, como a documentação pública a descreve (`https://smsapi.sudomakes.com/doc`, lida a 2026-12-25;
 * **INDÍCIO** até ao primeiro envio medido): `POST /api/enviar-sms`, em JSON, com `api_key`,
 * `destinatario` e `mensagem`. Aceite é HTTP 200 **e** `status: 1`; uma recusa pode vir com 200 e
 * `status` negativo. Não dá id, relatório de entrega, idempotência nem ambiente de teste: cada envio
 * é um SMS a sério e gasta saldo.
 *
 * ## O que saiu, o que não saiu, e o que não se sabe
 *
 *     aceite          saiu
 *     recusa (4xx, ou 200 com `status` negativo), ou sem ligação
 *                     não saiu: `RATE_LIMITED`, e quem chama pode tentar mais tarde
 *     o resto         (sem resposta a tempo, 5xx, resposta que não se lê) **pode ter saído**:
 *                     `PROVIDER_DOWN`, e não se repete, porque o fornecedor não reconhece uma repetição
 *
 * Uma recusa do fornecedor nunca é `INVALID_DESTINATION`: ele só distingue o número errado por uma
 * frase, e esse código condena o número do dono. Só o é o que se vê aqui, antes de mandar.
 *
 * **A chave vai no corpo do pedido**, com o número e o texto. Por isso nenhum erro deste ficheiro leva
 * o pedido, a resposta ou a causa: leva uma palavra de uma lista fechada.
 */

import http from "node:http";
import https from "node:https";

import type { SecretRingTuple } from "../secrets/port.ts";
import type { Desligar, Estado, OuvinteDeRecibo, ResultadoDeEnvio, SmsProvider } from "./contrato.ts";
import { SmsError } from "./contrato.ts";
import { INDICATIVO, type Destino } from "./destino.ts";
import { Envios, type Entrega } from "./envio.ts";
import type { NomeDeModelo, Parametros } from "./modelos.ts";

/** O nome na `KAMBA_SMS_PROVIDER` e nas métricas. */
export const KASSALA = "kassala";

export const URL_DO_ENVIO = "https://smsapi.sudomakes.com/api/enviar-sms";

/** *Proposta*: o fornecedor não publica latências. */
export const PRAZO_MS = 15_000;

/** Uma resposta maior do que isto não é a da API. */
const RESPOSTA_MAXIMA = 64 * 1024;

export interface Resposta {
  readonly estado: number;
  readonly corpo: string;
}

/** Manda o corpo, em JSON se não se disser outro tipo. Levanta `SemRespostaError` se não houve resposta. */
export type Transporte = (corpo: string, tipo?: string) => Promise<Resposta>;

/** Não houve resposta. `podeTerSaido` é `false` só quando nem ligação houve. */
export class SemRespostaError extends Error {
  override readonly name = "SemRespostaError";
  readonly podeTerSaido: boolean;

  constructor(podeTerSaido: boolean) {
    super(podeTerSaido ? "sem resposta: o pedido pode ter chegado" : "sem ligacao: o pedido nao saiu");
    this.podeTerSaido = podeTerSaido;
  }
}

/** Erros em que a ligação não chegou a existir. */
const SEM_LIGACAO = new Set(["ECONNREFUSED", "ENOTFOUND", "EAI_AGAIN", "EHOSTUNREACH", "ENETUNREACH"]);

/**
 * O transporte, pelo `node:https` e não pelo `fetch`: o *proxy* de saída é só deste agente. O `fetch`
 * só o usa com a `NODE_USE_ENV_PROXY`, que no `onboarding-web` mandava também ao *proxy* as chamadas
 * internas ao `com`, que o `NO_PROXY` não pode nomear (o sufixo apanhava todo o `*.com`).
 *
 * Não segue redireccionamentos: a chave ia atrás.
 */
export function transporteDaKassala(o: {
  readonly env: Readonly<Record<string, string | undefined>>;
  /** Portas para os ensaios. */
  readonly url?: string;
  readonly prazoMs?: number;
}): Transporte {
  const url = new URL(o.url ?? URL_DO_ENVIO);
  const modulo = url.protocol === "http:" ? http : https;
  // Só o que é do *proxy*: o resto do ambiente tem segredos.
  const { HTTP_PROXY, HTTPS_PROXY, NO_PROXY } = o.env;
  const agent = new modulo.Agent({ proxyEnv: { HTTP_PROXY, HTTPS_PROXY, NO_PROXY } });
  return (corpo, tipo = "application/json") =>
    new Promise((aceitar, recusar) => {
      let ligado = false;
      const falhou = (erro?: { readonly code?: unknown }): void => {
        clearTimeout(prazo);
        recusar(new SemRespostaError(ligado && !SEM_LIGACAO.has(String(erro?.code))));
      };
      // À mão, e não com um `signal`: esse só corta depois de haver `socket`, e um *proxy* calado prendia
      // a volta de todas as lojas.
      const prazo = setTimeout(() => {
        falhou();
        pedido.destroy();
      }, o.prazoMs ?? PRAZO_MS);
      const pedido = modulo.request(
        url,
        {
          method: "POST",
          agent,
          headers: {
            "content-type": tipo,
            accept: "application/json",
            "content-length": Buffer.byteLength(corpo),
          },
        },
        (resposta) => {
          const pedacos: Buffer[] = [];
          let tamanho = 0;
          resposta.on("data", (pedaco: Buffer) => {
            tamanho += pedaco.length;
            if (tamanho > RESPOSTA_MAXIMA) resposta.destroy(new Error("resposta grande de mais"));
            else pedacos.push(pedaco);
          });
          resposta.on("error", falhou);
          resposta.on("end", () => {
            clearTimeout(prazo);
            aceitar({ estado: resposta.statusCode ?? 0, corpo: Buffer.concat(pedacos).toString("utf8") });
          });
        },
      );
      // Pelo *proxy*, o `socket` só chega depois de o túnel abrir: sem ele, nada saiu.
      pedido.on("socket", () => (ligado = true));
      pedido.on("error", falhou);
      pedido.end(corpo);
    });
}

/** O que correu mal, para o registo. Lista fechada: a frase do fornecedor não sai daqui. */
export const MOTIVOS_DA_KASSALA = [
  "sms_chave_recusada",
  "sms_sem_saldo",
  "sms_recusado",
  "sms_sem_ligacao",
  "sms_incerto",
] as const;
export type MotivoDaKassala = (typeof MOTIVOS_DA_KASSALA)[number];

/** `null` se foi aceite. */
export function lerResposta({ estado, corpo }: Resposta): MotivoDaKassala | null {
  let lido: Readonly<Record<string, unknown>> = {};
  try {
    lido = Object(JSON.parse(corpo)) as Readonly<Record<string, unknown>>;
  } catch {
    // Fica vazio: sem `status`, um 200 é incerto.
  }
  const status = lido["status"];
  if (estado === 200 && status === 1) return null;
  const recusado = (estado >= 400 && estado < 500 && estado !== 408) || (estado === 200 && typeof status === "number" && status < 0);
  if (!recusado) return "sms_incerto";
  if (estado === 401) return "sms_chave_recusada";
  // A frase vem no `otp`. Só dá nome ao alerta, e não decide nada.
  return /cr[eé]dito|saldo/i.test(String(lido["otp"])) ? "sms_sem_saldo" : "sms_recusado";
}

async function pedir(transporte: Transporte, corpo: string): Promise<MotivoDaKassala | null> {
  try {
    return lerResposta(await transporte(corpo));
  } catch (erro) {
    return erro instanceof SemRespostaError && !erro.podeTerSaido ? "sms_sem_ligacao" : "sms_incerto";
  }
}

/**
 * Um SMS, e o que se soube dele: `null` se foi aceite. Só `sms_incerto` pode ter saído.
 *
 * O `destinatario` são os nove algarismos. Fora do `KassalaSms`, só os alertas da operação o usam (KAM-527): o
 * texto deles não é a um dono, e quem o escreve responde por não levar dados de ninguém.
 */
export async function pedirNaKassala(
  o: { readonly chaves: readonly string[]; readonly transporte: Transporte },
  destinatario: string,
  mensagem: string,
): Promise<MotivoDaKassala | null> {
  let motivo: MotivoDaKassala | null = "sms_chave_recusada";
  for (const api_key of o.chaves) {
    motivo = await pedir(o.transporte, JSON.stringify({ api_key, destinatario, mensagem }));
    // Só uma chave recusada passa à anterior: aí é certo que nada saiu.
    if (motivo !== "sms_chave_recusada") break;
  }
  return motivo;
}

export interface OpcoesDaKassala {
  /** A chave «sem restrição», a dos servidores, e a anterior enquanto se roda. */
  readonly chaves: SecretRingTuple;
  readonly transporte: Transporte;
  readonly alerta?: (motivo: MotivoDaKassala) => void;
}

export class KassalaSms implements SmsProvider {
  readonly nome = KASSALA;
  readonly #envios = new Envios({ fornecedor: KASSALA });
  readonly #chaves: readonly string[];
  readonly #transporte: Transporte;
  readonly #alerta: (motivo: MotivoDaKassala) => void;

  constructor(o: OpcoesDaKassala) {
    this.#chaves = o.chaves.filter((c): c is string => c !== null);
    this.#transporte = o.transporte;
    this.#alerta = o.alerta ?? ((): void => undefined);
  }

  send(destino: Destino, modelo: NomeDeModelo, parametros: Parametros, idempotencyKey: string): Promise<ResultadoDeEnvio> {
    return this.#envios.enviar(destino, modelo, parametros, idempotencyKey, this.#entregar);
  }

  /** Nunca passa de `em_curso`: a Kassala não diz se o SMS chegou. */
  async status(id: string): Promise<Estado> {
    return this.#envios.estado(id);
  }

  /** Não há recibos: o ouvinte nunca corre. */
  onDeliveryReceipt(handler: OuvinteDeRecibo): Desligar {
    return this.#envios.onDeliveryReceipt(handler);
  }

  readonly #entregar = async (destino: Destino, mensagem: string, chave: string): Promise<Entrega> => {
    const destinatario = destino.revelar().slice(INDICATIVO.length);
    if (!destinatario.startsWith("9")) throw new SmsError("INVALID_DESTINATION", "nao e um telemovel");
    const motivo = await pedirNaKassala({ chaves: this.#chaves, transporte: this.#transporte }, destinatario, mensagem);
    // Não há id do fornecedor: fica o nosso.
    if (motivo === null) return { id: `${KASSALA}-${chave}` };
    this.#alerta(motivo);
    throw new SmsError(motivo === "sms_incerto" ? "PROVIDER_DOWN" : "RATE_LIMITED", motivo);
  };
}
