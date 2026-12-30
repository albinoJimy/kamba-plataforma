/**
 * O SMS por HTTP, para qualquer fornecedor que caiba num perfil (KAM-483, KAM-609).
 *
 * O que é de cada fornecedor (o endereço, os campos, como se lê a resposta) está no `fornecedores.json`, e o
 * `perfil.ts` confere-o. Aqui fica o que é igual em todos, e que um perfil não pode mudar:
 *
 * ## O que saiu, o que não saiu, e o que não se sabe
 *
 *     aceite          saiu
 *     recusa (4xx, ou o valor de recusa do perfil), ou sem ligação
 *                     não saiu: `RATE_LIMITED`, e quem chama pode tentar mais tarde
 *     o resto         (sem resposta a tempo, 408, 409, 5xx, resposta que não se lê) **pode ter saído**:
 *                     `PROVIDER_DOWN`, e não se repete, porque não se conta com o fornecedor reconhecer uma repetição.
 *                     Os alertas da operação são a excepção: tentam outra vez, até ao tecto deles
 *
 * Uma recusa do fornecedor nunca é `INVALID_DESTINATION`: o que se conhece só distingue o número errado por uma
 * frase, e esse código condena o número do dono. Só o é o que se vê aqui, antes de mandar.
 *
 * **O pedido leva a chave**, com o número e o texto. Por isso nenhum erro deste ficheiro leva o pedido, a resposta ou
 * a causa: leva uma palavra de uma lista fechada.
 */

import http from "node:http";
import https from "node:https";

import type { Desligar, Estado, OuvinteDeRecibo, ResultadoDeEnvio, SmsProvider } from "./contrato.ts";
import { SmsError } from "./contrato.ts";
import { INDICATIVO, type Destino } from "./destino.ts";
import { Envios, type Entrega } from "./envio.ts";
import type { NomeDeModelo, Parametros } from "./modelos.ts";
import type { Marca, Molde, PerfilDeSms } from "./perfil.ts";

/** *Proposta*: a Kassala não publica latências. */
export const PRAZO_MS = 15_000;

/** Uma resposta maior do que isto não é a da API. */
const RESPOSTA_MAXIMA = 64 * 1024;

export interface Resposta {
  readonly estado: number;
  readonly corpo: string;
}

/** O que se manda, já com a chave, o número e o texto. Nunca se regista. */
export interface Pedido {
  readonly cabecalhos: Readonly<Record<string, string>>;
  readonly corpo: string;
}

/** Manda o pedido. Levanta `SemRespostaError` se não houve resposta. */
export type Transporte = (pedido: Pedido) => Promise<Resposta>;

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
export function transporteDeSms(o: {
  readonly env: Readonly<Record<string, string | undefined>>;
  /** A do perfil. */
  readonly url: string;
  /** Porta para os ensaios. */
  readonly prazoMs?: number;
}): Transporte {
  const url = new URL(o.url);
  const modulo = url.protocol === "http:" ? http : https;
  // Só o que é do *proxy*: o resto do ambiente tem segredos.
  const { HTTP_PROXY, HTTPS_PROXY, NO_PROXY } = o.env;
  const agent = new modulo.Agent({ proxyEnv: { HTTP_PROXY, HTTPS_PROXY, NO_PROXY } });
  return ({ cabecalhos, corpo }) =>
    new Promise((aceitar, recusar) => {
      // Uma chave com um carácter que um cabeçalho não aceita levantava depois do prazo armado. Aqui nada saiu ainda.
      try {
        for (const [nome, valor] of Object.entries(cabecalhos)) http.validateHeaderValue(nome, valor);
      } catch {
        recusar(new SemRespostaError(false));
        return;
      }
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
            accept: "application/json",
            ...cabecalhos,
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
export const MOTIVOS_DO_FORNECEDOR = [
  "sms_chave_recusada",
  "sms_sem_saldo",
  "sms_recusado",
  "sms_sem_ligacao",
  "sms_incerto",
] as const;
export type MotivoDoFornecedor = (typeof MOTIVOS_DO_FORNECEDOR)[number];

/** O pedido deste perfil. O `destinatario` são os nove algarismos. */
export function comporPedido(perfil: PerfilDeSms, chave: string, destinatario: string, texto: string): Pedido {
  const internacional = `${INDICATIVO.slice(1)}${destinatario}`;
  const valores: Readonly<Record<Marca, string>> = {
    "{chave}": chave,
    "{nacional}": destinatario,
    "{internacional}": internacional,
    "{e164}": `+${internacional}`,
    "{texto}": texto,
  };
  // De uma só vez: uma marca que venha dentro do texto ou da chave fica como está.
  const trocar = (molde: string): string => molde.replace(/\{[a-z0-9]+\}/g, (m) => (Object.hasOwn(valores, m) ? valores[m as Marca] : m));
  const encher = (molde: Molde): unknown => {
    if (typeof molde === "string") return trocar(molde);
    if (Array.isArray(molde)) return molde.map(encher);
    return typeof molde === "object" ? Object.fromEntries(Object.entries(molde).map(([c, v]) => [c, encher(v as Molde)])) : molde;
  };
  const json = perfil.formato === "json";
  return {
    cabecalhos: {
      ...Object.fromEntries(Object.entries(perfil.cabecalhos).map(([c, v]) => [c, trocar(v)])),
      "content-type": json ? "application/json" : "application/x-www-form-urlencoded",
    },
    corpo: json
      ? JSON.stringify(encher(perfil.corpo))
      : new URLSearchParams(Object.entries(perfil.corpo).map(([c, v]): [string, string] => [c, String(encher(v))])).toString(),
  };
}

/** O valor em `a.0.b`, ou `undefined`. */
function valorEm(lido: unknown, caminho: string): unknown {
  let aqui = lido;
  for (const passo of caminho.split(".")) {
    if (typeof aqui !== "object" || aqui === null || !Object.hasOwn(aqui, passo)) return undefined;
    aqui = (aqui as Readonly<Record<string, unknown>>)[passo];
  }
  return aqui;
}

/** Dos 4xx, os que não provam que nada saiu: o prazo do lado deles, e um conflito, que pode ser com o mesmo pedido já aceite. */
const PODE_TER_SAIDO = new Set([408, 409]);

/** `null` se foi aceite. */
export function lerResposta({ resposta: regra }: PerfilDeSms, { estado, corpo }: Resposta): MotivoDoFornecedor | null {
  let lido: unknown;
  try {
    lido = JSON.parse(corpo);
  } catch {
    // Fica por ler: sem o campo, um 200 é incerto.
  }
  const comAceite = regra.aceite_http.includes(estado);
  const valor = regra.campo === undefined ? undefined : valorEm(lido, regra.campo);
  if (comAceite && (regra.campo === undefined || (regra.aceite as readonly unknown[]).includes(valor))) return null;
  const valorDeRecusa =
    regra.recusado === "negativo" ? typeof valor === "number" && valor < 0 : (regra.recusado as readonly unknown[] | undefined)?.includes(valor) === true;
  const recusado = (estado >= 400 && estado < 500 && !PODE_TER_SAIDO.has(estado)) || (comAceite && valorDeRecusa);
  if (!recusado) return "sms_incerto";
  const frase = regra.sem_saldo === undefined ? "" : String(valorEm(lido, regra.sem_saldo.campo)).toLowerCase();
  // Só dá nome ao alerta, e não decide nada.
  const semSaldo = regra.sem_saldo?.palavras.some((p) => frase.includes(p.toLowerCase())) === true;
  if (regra.chave_recusada_http.includes(estado)) return "sms_chave_recusada";
  return semSaldo ? "sms_sem_saldo" : "sms_recusado";
}

async function pedir(o: { readonly perfil: PerfilDeSms; readonly transporte: Transporte }, pedido: Pedido): Promise<MotivoDoFornecedor | null> {
  try {
    return lerResposta(o.perfil, await o.transporte(pedido));
  } catch (erro) {
    return erro instanceof SemRespostaError && !erro.podeTerSaido ? "sms_sem_ligacao" : "sms_incerto";
  }
}

export interface OpcoesDoEnvio {
  readonly perfil: PerfilDeSms;
  /** As deste fornecedor (`chavesDoFornecedor`): a actual, e a anterior enquanto se roda. */
  readonly chaves: readonly string[];
  readonly transporte: Transporte;
}

/**
 * Um SMS, e o que se soube dele: `null` se foi aceite. Só `sms_incerto` pode ter saído.
 *
 * O `destinatario` são os nove algarismos. Fora do `SmsPorHttp`, só os alertas da operação o usam (KAM-527): o
 * texto deles não é a um dono, e quem o escreve responde por não levar dados de ninguém.
 */
export async function pedirSms(o: OpcoesDoEnvio, destinatario: string, mensagem: string): Promise<MotivoDoFornecedor | null> {
  let motivo: MotivoDoFornecedor | null = "sms_chave_recusada";
  for (const chave of o.chaves) {
    motivo = await pedir(o, comporPedido(o.perfil, chave, destinatario, mensagem));
    // Só uma chave recusada passa à anterior: aí é certo que nada saiu.
    if (motivo !== "sms_chave_recusada") break;
  }
  return motivo;
}

export class SmsPorHttp implements SmsProvider {
  readonly nome: string;
  readonly #envios: Envios;
  readonly #envio: OpcoesDoEnvio;
  readonly #alerta: (motivo: MotivoDoFornecedor) => void;

  constructor(o: OpcoesDoEnvio & { readonly alerta?: (motivo: MotivoDoFornecedor) => void }) {
    this.nome = o.perfil.nome;
    this.#envios = new Envios({ fornecedor: this.nome });
    this.#envio = { perfil: o.perfil, chaves: o.chaves, transporte: o.transporte };
    this.#alerta = o.alerta ?? ((): void => undefined);
  }

  send(destino: Destino, modelo: NomeDeModelo, parametros: Parametros, idempotencyKey: string): Promise<ResultadoDeEnvio> {
    return this.#envios.enviar(destino, modelo, parametros, idempotencyKey, this.#entregar);
  }

  /** Nunca passa de `em_curso`: não se lê de nenhum fornecedor se o SMS chegou. */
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
    const motivo = await pedirSms(this.#envio, destinatario, mensagem);
    // O id do fornecedor, se o der, não se lê: fica o nosso.
    if (motivo === null) return { id: `${this.nome}-${chave}` };
    this.#alerta(motivo);
    throw new SmsError(motivo === "sms_incerto" ? "PROVIDER_DOWN" : "RATE_LIMITED", motivo);
  };
}
