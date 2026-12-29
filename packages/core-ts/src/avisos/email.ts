/**
 * O email com o código de entrada (KAM-580), pela Kassala, que é o fornecedor já contratado para os SMS.
 *
 * A API, como a documentação pública a descreve (`https://smsapi.sudomakes.com/doc`, lida a 2026-12-29; **INDÍCIO** até ao
 * primeiro envio medido): `POST /api/enviar-email`, em `multipart/form-data`. Pede o endereço **e a palavra-passe** da caixa que
 * envia, e aceita com HTTP 200 e `status: true`. Se a caixa recusar a entrada, manda na mesma, pelo remetente deles
 * (`metodo: "fallback"`): o dono recebe um código de quem não conhece, e por isso há alerta.
 *
 * **A caixa tem de ser só para isto.** A palavra-passe dela vai em cada pedido, e quem a tiver lê os códigos enviados.
 * Nenhum erro deste ficheiro leva o pedido nem a resposta: leva uma palavra de uma lista fechada.
 *
 * Em `prod` recusa, como o SMS: ligá-lo lá é ordem do fundador.
 */

import { randomBytes } from "node:crypto";

import type { Email } from "../inscricao/identificadores.ts";
import type { Ambiente, SecretProvider } from "../secrets/port.ts";
import { SecretAusenteError } from "../secrets/port.ts";
import type { CodigoOtp } from "../sms/codigo.ts";
import { AMBIENTE_BLOQUEANTE } from "../sms/fornecedor.ts";
import { SemRespostaError, transporteDaKassala, type Resposta, type Transporte } from "../sms/kassala.ts";
import { anelDaCredencial } from "../sms/segredos.ts";

export const URL_DO_EMAIL = "https://smsapi.sudomakes.com/api/enviar-email";

/** O endereço da caixa que envia os códigos, e a palavra-passe dela. */
export const REF_CAIXA = "email_codigo_caixa";
export const REF_ACESSO_A_CAIXA = "email_codigo_senha";

/** A flag, só no `onboarding-web`. Só `ligada` a liga. */
export const VARIAVEL_DO_EMAIL = "KAMBA_CODIGO_POR_EMAIL";

export function codigoPorEmailLigado(env: Readonly<Record<string, string | undefined>>): boolean {
  return env[VARIAVEL_DO_EMAIL]?.trim() === "ligada";
}

/** Manda um código. Levanta `EmailNaoSaiuError` se não há certeza de que saiu: o código deixa de valer, e o dono pede outro. */
export interface CorreioDoCodigo {
  enviar(para: Email, codigo: CodigoOtp, validadeMin: number): Promise<void>;
}

export const MOTIVOS_DO_EMAIL = ["email_chave_recusada", "email_recusado", "email_sem_ligacao", "email_incerto"] as const;
export type MotivoDoEmail = (typeof MOTIVOS_DO_EMAIL)[number];

export class EmailNaoSaiuError extends Error {
  override readonly name = "EmailNaoSaiuError";
  readonly motivo: MotivoDoEmail;

  constructor(motivo: MotivoDoEmail) {
    super(motivo);
    this.motivo = motivo;
  }
}

/** Em `prod` não há envio. */
export class SemFornecedorDeEmailError extends Error {
  override readonly name = "SemFornecedorDeEmailError";
}

export const ASSUNTO = "O seu código da KAMBÁ";

export function textoDoCodigo(codigo: string, validadeMin: number): string {
  return `O seu código da KAMBÁ é ${codigo}. É válido durante ${validadeMin} minutos.\n\nNão o partilhe com ninguém, nem com a KAMBÁ. Se não pediu este código, não faça nada.`;
}

/** `aceite` pela nossa caixa, `outro_remetente` se saiu pela deles, ou o motivo de não ter saído. */
export function lerRespostaDoEmail({ estado, corpo }: Resposta): "aceite" | "outro_remetente" | MotivoDoEmail {
  let lido: Readonly<Record<string, unknown>> = {};
  try {
    lido = Object(JSON.parse(corpo)) as Readonly<Record<string, unknown>>;
  } catch {
    // Fica vazio: sem `status`, um 200 é incerto.
  }
  if (estado === 200 && lido["status"] === true) return lido["metodo"] === "proprio" ? "aceite" : "outro_remetente";
  if (estado === 401) return "email_chave_recusada";
  if ((estado >= 400 && estado < 500 && estado !== 408) || lido["status"] === false) return "email_recusado";
  return "email_incerto";
}

/** O corpo `multipart`, só com campos de texto. O separador é aleatório: nenhum valor o pode adivinhar. */
export function corpoMultipart(campos: Readonly<Record<string, string>>): { readonly corpo: string; readonly tipo: string } {
  const separador = `kamba-${randomBytes(18).toString("hex")}`;
  const partes = Object.entries(campos).map(
    ([nome, valor]) => `--${separador}\r\nContent-Disposition: form-data; name="${nome}"\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n${valor}\r\n`,
  );
  return { corpo: `${partes.join("")}--${separador}--\r\n`, tipo: `multipart/form-data; boundary=${separador}` };
}

export function emailPelaKassala(o: {
  readonly chaves: readonly string[];
  readonly caixa: string;
  readonly senha: string;
  readonly transporte: Transporte;
  readonly alerta: (motivo: string) => void;
}): CorreioDoCodigo {
  return {
    async enviar(para, codigo, validadeMin) {
      let r: ReturnType<typeof lerRespostaDoEmail> = "email_chave_recusada";
      for (const api_key of o.chaves) {
        const { corpo, tipo } = corpoMultipart({
          api_key,
          email: o.caixa,
          password: o.senha,
          remetente: "KAMBÁ",
          destinatario: para.revelar(),
          assunto: ASSUNTO,
          mensagem: textoDoCodigo(codigo.revelar(), validadeMin),
        });
        try {
          r = lerRespostaDoEmail(await o.transporte(corpo, tipo));
        } catch (erro) {
          r = erro instanceof SemRespostaError && !erro.podeTerSaido ? "email_sem_ligacao" : "email_incerto";
        }
        // Só uma chave recusada passa à anterior: aí é certo que nada saiu.
        if (r !== "email_chave_recusada") break;
      }
      if (r === "aceite") return;
      if (r === "outro_remetente") return o.alerta("email_outro_remetente");
      o.alerta(r);
      throw new EmailNaoSaiuError(r);
    },
  };
}

/** O falso: guarda em memória. Serve `dev`, os ensaios, e `staging` enquanto não há caixa. */
export class CorreioFalso implements CorreioDoCodigo {
  readonly enviados: { readonly para: Email; readonly codigo: CodigoOtp }[] = [];

  async enviar(para: Email, codigo: CodigoOtp): Promise<void> {
    this.enviados.push({ para, codigo });
    if (this.enviados.length > 100) this.enviados.shift();
  }
}

/** Domínios que não são de ninguém (RFC 2606 e 6761): os das medições. Um código para lá nunca sai. */
const RESERVADO = /(^|[@.])(example\.(com|net|org)|example|test|invalid|localhost)$/i;

/**
 * Quem manda neste processo. Fora de `prod` não há lista de endereços autorizados, ao contrário do SMS: só se guarda um email
 * depois de provar o telefone da loja, e em `staging` só os telefones da lista recebem um código a sério.
 */
export async function correioDoCodigo(o: {
  readonly ambiente: Ambiente;
  readonly env: Readonly<Record<string, string | undefined>>;
  readonly cofre: SecretProvider;
  readonly alerta: (motivo: string) => void;
  /** Porta para os ensaios. */
  readonly transporte?: Transporte;
}): Promise<CorreioDoCodigo> {
  if (o.ambiente === AMBIENTE_BLOQUEANTE) {
    throw new SemFornecedorDeEmailError("o código por email em prod esta desligado: liga-lo e ordem do fundador");
  }
  const falso = new CorreioFalso();
  let chaves: readonly string[];
  let caixa: string;
  let senha: string;
  try {
    chaves = (await anelDaCredencial(o.cofre)).filter((c): c is string => c !== null);
    caixa = (await o.cofre.get(REF_CAIXA)).trim(); // kamba:secrets-inventory dinamico a constante REF_CAIXA deste ficheiro e a dona do nome; alcanca email_codigo_caixa
    senha = await o.cofre.get(REF_ACESSO_A_CAIXA); // kamba:secrets-inventory dinamico a constante REF_ACESSO_A_CAIXA deste ficheiro e a dona do nome; alcanca email_codigo_senha
  } catch (erro) {
    if (!(erro instanceof SecretAusenteError)) throw erro;
    o.alerta("email_so_o_falso");
    return falso;
  }
  const transporte = o.transporte ?? transporteDaKassala({ env: o.env, url: URL_DO_EMAIL });
  const verdadeiro = emailPelaKassala({ chaves, caixa, senha, transporte, alerta: o.alerta });
  return {
    enviar: (para, codigo, validadeMin) => (RESERVADO.test(para.revelar()) ? falso : verdadeiro).enviar(para, codigo, validadeMin),
  };
}
