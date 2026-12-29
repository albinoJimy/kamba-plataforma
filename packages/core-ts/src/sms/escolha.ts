/**
 * Que fornecedor manda o SMS neste processo (KAM-483).
 *
 *     KAMBA_SMS_PROVIDER por escolher       o falso
 *     `kassala`, sem a chave ou sem a lista  o falso, e o registo di-lo
 *     `kassala`, com as duas                 a Kassala **só para os números da lista**; o falso para o resto
 *
 * Em `prod` não há omissão nem falso (KAM-574): escolhe-se na `KAMBA_SMS_ENVIO`.
 *
 *     por escolher                           recusa
 *     `desligado`                            ninguém recebe, e quem pede um código lê que agora não é possível
 *     `ligado`                               a Kassala, para todos; sem a chave ou sem a autorização da APD, recusa
 *
 * A lista existe porque o fornecedor não tem ambiente de teste, e as lojas e os clientes de `staging` são
 * inventados: um número inventado pode ser de alguém, e o registo está numa página pública. É o critério 8
 * do KAM-116 («o *fake* ou números autorizados»).
 */

import type { Ambiente, SecretProvider } from "../secrets/port.ts";
import { SecretAusenteError } from "../secrets/port.ts";
import { SmsError, type Desligar, type Estado, type OuvinteDeRecibo, type ResultadoDeEnvio, type SmsProvider } from "./contrato.ts";
import { INDICATIVO, cunharDestino, type Destino } from "./destino.ts";
import { FakeSmsProvider } from "./fake.ts";
import { AMBIENTE_BLOQUEANTE, FORNECEDOR_PENDENTE, VARIAVEIS, agregadorDeSms, type ProcessEnv } from "./fornecedor.ts";
import { KASSALA, KassalaSms, transporteDaKassala, type Transporte } from "./kassala.ts";
import type { NomeDeModelo, Parametros } from "./modelos.ts";
import { REF_DESTINOS } from "./refs.ts";
import { anelDaCredencial } from "./segredos.ts";

/** A escolha de `prod`. **Não é segredo**, e ligá-la é ordem do fundador. */
export const VARIAVEL_DO_ENVIO = "KAMBA_SMS_ENVIO";

export type EnvioDeSms = "ligado" | "desligado";

/** Em `prod`, sem escolha, ou com `ligado` e sem o que ele pede. */
export class EnvioDeSmsPorEscolherError extends Error {
  override readonly name = "EnvioDeSmsPorEscolherError";
}

/** O que está escolhido em `prod`. Fora de lá quem decide é o `fornecedorDeSms`, e aqui levanta. */
export function envioEmProducao(env: ProcessEnv): EnvioDeSms {
  const valor = (env[VARIAVEL_DO_ENVIO] ?? "").trim();
  if (valor !== "ligado" && valor !== "desligado") {
    throw new EnvioDeSmsPorEscolherError(
      `em prod, a ${VARIAVEL_DO_ENVIO} diz \`ligado\` ou \`desligado\`: sem escolha nao se arranca, e o fornecedor falso nunca entra`,
    );
  }
  return valor;
}

/** O envio desligado: recusa sempre, e nunca dá um SMS por enviado. */
export class SmsDesligado implements SmsProvider {
  readonly nome = "desligado";

  send(): Promise<ResultadoDeEnvio> {
    return Promise.reject(new SmsError("PROVIDER_DOWN", "desligado"));
  }

  status(): Promise<Estado> {
    return Promise.reject(new SmsError("PROVIDER_DOWN", "desligado"));
  }

  onDeliveryReceipt(): Desligar {
    return () => undefined;
  }
}

/** Um nome que não é de nenhum fornecedor não cai no falso em silêncio. */
export class SemFornecedorDeSmsError extends Error {
  override readonly name = "SemFornecedorDeSmsError";
}

/**
 * Os números da lista, pela ordem em que lá estão, separados por vírgulas ou espaços, com ou sem o indicativo.
 *
 * São telefones de pessoas, em claro: quem os lê não os escreve em saída nem em registo nenhum. Exportada para o
 * `db/loja_staging.py` (KAM-498), que grava um deles no registo da loja de teste.
 */
export function numerosAutorizados(lista: string): string[] {
  const numeros = lista.split(/[\s,;]+/).filter((n) => n !== "");
  return [...new Set(numeros.map((n) => (/^9\d{8}$/.test(n) ? INDICATIVO + n : n)))];
}

/** Os HMAC dos números da lista. */
function lerDestinos(lista: string, pepper: Uint8Array): ReadonlySet<string> {
  return new Set(numerosAutorizados(lista).map((n) => cunharDestino(n, pepper).hmac));
}

/** O verdadeiro para quem está na lista, e o falso para os outros. */
class SoParaAutorizados implements SmsProvider {
  readonly nome: string;
  readonly #verdadeiro: SmsProvider;
  readonly #falso: SmsProvider;
  readonly #autorizados: ReadonlySet<string>;

  constructor(verdadeiro: SmsProvider, falso: SmsProvider, autorizados: ReadonlySet<string>) {
    this.nome = verdadeiro.nome;
    this.#verdadeiro = verdadeiro;
    this.#falso = falso;
    this.#autorizados = autorizados;
  }

  send(destino: Destino, modelo: NomeDeModelo, parametros: Parametros, chave: string): Promise<ResultadoDeEnvio> {
    const quem = this.#autorizados.has(destino.hmac) ? this.#verdadeiro : this.#falso;
    return quem.send(destino, modelo, parametros, chave);
  }

  async status(id: string): Promise<Estado> {
    return (id.startsWith(`${this.nome}-`) ? this.#verdadeiro : this.#falso).status(id);
  }

  onDeliveryReceipt(handler: OuvinteDeRecibo): Desligar {
    const desligar = [this.#verdadeiro.onDeliveryReceipt(handler), this.#falso.onDeliveryReceipt(handler)];
    return () => desligar.forEach((d) => d());
  }
}

/** O valor de um segredo opcional, ou `null` se não está no cofre. */
async function seHouver<T>(leitura: Promise<T>): Promise<T | null> {
  try {
    return await leitura;
  } catch (erro) {
    if (erro instanceof SecretAusenteError) return null;
    throw erro;
  }
}

export async function fornecedorDeSms(o: {
  readonly ambiente: Ambiente;
  readonly env: ProcessEnv;
  readonly cofre: SecretProvider;
  /** O *pepper* do destino: a lista compara-se pelo HMAC. */
  readonly pepper: Uint8Array;
  /** Uma palavra de uma lista fechada, para o registo. */
  readonly alerta: (motivo: string) => void;
  /** Porta para os ensaios. */
  readonly transporte?: Transporte;
}): Promise<SmsProvider> {
  const emProducao = o.ambiente === AMBIENTE_BLOQUEANTE;
  if (emProducao && envioEmProducao(o.env) === "desligado") return new SmsDesligado();
  // Em `prod`, levanta sem o estado `autorizado` e a referência da APD.
  const { provider } = agregadorDeSms({ ...o.env, [VARIAVEIS.ambiente]: o.ambiente }).subprocessador;
  if (provider !== KASSALA && (emProducao || provider !== FORNECEDOR_PENDENTE)) throw new SemFornecedorDeSmsError(`a ${VARIAVEIS.provider} nao e de nenhum fornecedor ligado`);
  if (emProducao) {
    // Sem lista: em `prod` os números são de quem os deu. E sem falso: uma parte dos SMS por mandar não se via.
    const doCofre = await seHouver(anelDaCredencial(o.cofre));
    if (doCofre === null) throw new EnvioDeSmsPorEscolherError(`${VARIAVEL_DO_ENVIO} ligado, e falta a chave do fornecedor`);
    return new KassalaSms({ chaves: doCofre, transporte: o.transporte ?? transporteDaKassala({ env: o.env }), alerta: o.alerta });
  }
  const falso = new FakeSmsProvider();
  if (provider === FORNECEDOR_PENDENTE) return falso;
  const chaves = await seHouver(anelDaCredencial(o.cofre));
  const lista = await seHouver(o.cofre.get(REF_DESTINOS)); // kamba:secrets-inventory dinamico a constante REF_DESTINOS do refs.ts e a dona do nome; alcanca sms_destinos_autorizados
  if (chaves === null || lista === null) {
    o.alerta("sms_so_o_falso");
    return falso;
  }
  let autorizados: ReadonlySet<string>;
  try {
    autorizados = lerDestinos(lista, o.pepper);
    if (autorizados.size === 0) throw new RangeError("lista vazia");
  } catch {
    // Sem dizer qual: é um número de telefone.
    o.alerta("sms_lista_invalida");
    return falso;
  }
  const transporte = o.transporte ?? transporteDaKassala({ env: o.env });
  return new SoParaAutorizados(new KassalaSms({ chaves, transporte, alerta: o.alerta }), falso, autorizados);
}
