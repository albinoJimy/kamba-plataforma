/**
 * O email com o código de entrada (KAM-580), do nosso serviço para o servidor da nossa caixa de correio, por SMTP com TLS.
 *
 * **Não vai pela Kassala**, que também manda email: ela pede a palavra-passe da caixa em cada pedido, e quem a tem lê os códigos
 * enviados e entra em qualquer painel. Assim a palavra-passe só está no cofre e neste processo.
 *
 * A caixa é só para isto e para as duas mensagens de quem encerra a loja (KAM-098, `saida.ts`). Nenhum erro deste ficheiro leva o que se mandou nem o que se recebeu: leva uma palavra de uma lista
 * fechada.
 *
 * shortcut: só o Gmail, e uma ligação por email; uma conta pessoal manda até 500 por dia (INDÍCIO, ajuda do Google). Revê-se
 * antes de produção, com a caixa do domínio da KAMBÁ.
 *
 * Em `prod` recusa, como o SMS: ligá-lo lá é ordem do fundador.
 */

import { randomUUID } from "node:crypto";
import http from "node:http";
import type net from "node:net";
import type { Duplex } from "node:stream";
import tls from "node:tls";

import type { Email } from "../inscricao/identificadores.ts";
import type { Ambiente, SecretProvider } from "../secrets/port.ts";
import { SecretAusenteError } from "../secrets/port.ts";
import type { CodigoOtp } from "../sms/codigo.ts";
import { AMBIENTE_BLOQUEANTE } from "../sms/fornecedor.ts";

/** O endereço da caixa que envia os códigos, e a palavra-passe dela. */
export const REF_CAIXA = "email_codigo_caixa";
export const REF_ACESSO_A_CAIXA = "email_codigo_senha";

/** A flag, só no `onboarding-web`. Só `ligada` a liga. */
export const VARIAVEL_DO_EMAIL = "KAMBA_CODIGO_POR_EMAIL";

export function codigoPorEmailLigado(env: Readonly<Record<string, string | undefined>>): boolean {
  return env[VARIAVEL_DO_EMAIL]?.trim() === "ligada";
}

/** Uma mensagem já escrita. O anexo é JSON nosso: o nome dele não vem de ninguém. */
export interface Mensagem {
  readonly assunto: string;
  readonly texto: string;
  readonly anexo?: { readonly nome: string; readonly corpo: string };
}

/** Manda um código. Levanta `EmailNaoSaiuError` se não há certeza de que saiu: o código deixa de valer, e o dono pede outro. */
export interface CorreioDoCodigo {
  enviar(para: Email, codigo: CodigoOtp, validadeMin: number): Promise<void>;
  /** Uma mensagem à saída da loja (KAM-098). As mesmas falhas do `enviar`. */
  mandar(para: Email, mensagem: Mensagem): Promise<void>;
}

export const MOTIVOS_DO_EMAIL = ["email_senha_recusada", "email_recusado", "email_sem_ligacao", "email_incerto"] as const;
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

/** O servidor de correio da caixa. TLS desde o primeiro octeto (RFC 8314), e nunca em claro. */
export const SERVIDOR = { nome: "smtp.gmail.com", porta: 465 } as const;

/** *Proposta*. O prazo do envio inteiro, da ligação à última resposta. */
const PRAZO_MS = 15_000;

/** Uma resposta maior do que isto não é a de um servidor de correio. */
const RESPOSTA_MAXIMA = 16 * 1024;

/** O que pode ir entre `<` e `>` num comando. O que não couber recusa-se antes de abrir a ligação. */
const ENDERECO = /^[!#$%&'*+/=?^_`{|}~\w.-]+@[A-Za-z0-9.-]+$/;

const base64 = (texto: string): string => Buffer.from(texto, "utf8").toString("base64");

/** Um texto de cabeçalho em UTF-8 (RFC 2047). Os nossos são fixos e curtos: cabem numa só palavra. */
const deCabecalho = (texto: string): string => `=?UTF-8?B?${base64(texto)}?=`;

/** Em base64 nenhuma linha começa por um ponto, que no SMTP fecha a mensagem. */
const corpoDe = (texto: string): string[] => base64(texto).match(/.{1,76}/g) ?? [];

export function mensagemDeEmail(caixa: string, para: string, m: Mensagem, agora: Date): string {
  const texto = ["Content-Type: text/plain; charset=utf-8", "Content-Transfer-Encoding: base64", "", ...corpoDe(m.texto)];
  const separador = `kamba-${randomUUID()}`;
  return [
    `From: ${deCabecalho("KAMBÁ")} <${caixa}>`,
    `To: <${para}>`,
    `Subject: ${deCabecalho(m.assunto)}`,
    `Date: ${agora.toUTCString().replace("GMT", "+0000")}`,
    `Message-ID: <${randomUUID()}@${caixa.slice(caixa.lastIndexOf("@") + 1)}>`,
    "Auto-Submitted: auto-generated",
    "MIME-Version: 1.0",
    ...(m.anexo === undefined
      ? texto
      : [
          `Content-Type: multipart/mixed; boundary="${separador}"`,
          "",
          `--${separador}`,
          ...texto,
          `--${separador}`,
          "Content-Type: application/json; charset=utf-8",
          `Content-Disposition: attachment; filename="${m.anexo.nome}"`,
          "Content-Transfer-Encoding: base64",
          "",
          ...corpoDe(m.anexo.corpo),
          `--${separador}--`,
        ]),
    "",
  ].join("\r\n");
}

/** Abre a ligação cifrada ao servidor. */
export type Ligar = (sinal: AbortSignal) => Promise<Duplex>;

/** Pelo *proxy* de saída, se o houver: o Pod não chega lá fora de outra maneira. O certificado confere-se sempre. */
export function ligarAoCorreio(
  env: Readonly<Record<string, string | undefined>>,
  /** Portas para os ensaios. */
  o: { readonly servidor?: { readonly nome: string; readonly porta: number }; readonly ca?: string } = {},
): Ligar {
  const { nome, porta } = o.servidor ?? SERVIDOR;
  const proxy = env["HTTPS_PROXY"] === undefined || env["HTTPS_PROXY"] === "" ? null : new URL(env["HTTPS_PROXY"]);
  const cifrar = (sinal: AbortSignal, socket?: net.Socket): Promise<Duplex> =>
    new Promise((aceitar, recusar) => {
      const alvo = socket === undefined ? { host: nome, port: porta } : { socket };
      const s = tls.connect({ ...alvo, servername: nome, ...(o.ca === undefined ? {} : { ca: o.ca }) });
      const desistir = (): void => void s.destroy(new Error("prazo"));
      sinal.addEventListener("abort", desistir, { once: true });
      s.once("error", recusar);
      s.once("secureConnect", () => {
        sinal.removeEventListener("abort", desistir);
        s.off("error", recusar);
        aceitar(s);
      });
    });
  return (sinal) => {
    if (proxy === null) return cifrar(sinal);
    return new Promise((aceitar, recusar) => {
      const destino = `${nome}:${porta}`;
      const pedido = http.request({
        host: proxy.hostname, port: proxy.port, method: "CONNECT", path: destino, headers: { host: destino }, agent: false, signal: sinal,
      });
      pedido.once("connect", (resposta, socket) => {
        if (resposta.statusCode === 200) return cifrar(sinal, socket).then(aceitar, recusar);
        socket.destroy();
        recusar(new Error("tunel recusado"));
      });
      pedido.once("response", (r) => {
        r.destroy();
        recusar(new Error("tunel recusado"));
      });
      pedido.once("error", recusar);
      pedido.end();
    });
  };
}

/** Lê uma resposta de cada vez e devolve o código dela: as linhas `250-` continuam, e a `250 ` acaba. */
function leitorDe(ligacao: Duplex): () => Promise<number> {
  let guardado = "";
  let acabou = false;
  let avisar = (): void => {};
  ligacao.on("data", (pedaco: Buffer) => {
    guardado += pedaco.toString("latin1");
    avisar();
  });
  for (const fim of ["error", "end", "close"] as const) {
    ligacao.on(fim, () => {
      acabou = true;
      avisar();
    });
  }
  return async () => {
    for (;;) {
      const inteira = /^(?:\d{3}-[^\n]*\n)*(\d{3})(?: [^\n]*)?\r?\n/.exec(guardado);
      if (inteira !== null) {
        guardado = guardado.slice(inteira[0].length);
        return Number(inteira[1]);
      }
      if (acabou || guardado.length > RESPOSTA_MAXIMA) throw new Error("a conversa acabou a meio");
      await new Promise<void>((seguir) => (avisar = seguir));
    }
  };
}

/** Directamente ao servidor da nossa caixa: a senha não passa por mais ninguém. */
export function emailPelaCaixa(o: {
  readonly caixa: string;
  readonly senha: string;
  readonly ligar: Ligar;
  readonly alerta: (motivo: string) => void;
  readonly prazoMs?: number;
}): CorreioDoCodigo {
  /** `null` se o servidor aceitou a mensagem. */
  async function mandar(para: string, mensagem: Mensagem): Promise<MotivoDoEmail | null> {
    if (!ENDERECO.test(para)) return "email_recusado";
    const corte = new AbortController();
    let ligacao: Duplex | null = null;
    let entregue = false;
    const prazo = setTimeout(() => {
      corte.abort();
      ligacao?.destroy();
    }, o.prazoMs ?? PRAZO_MS);
    try {
      const aberta = (ligacao = await o.ligar(corte.signal));
      const ler = leitorDe(aberta);
      const dizer = (linha: string): Promise<number> => {
        aberta.write(`${linha}\r\n`);
        return ler();
      };
      if ((await ler()) !== 220 || (await dizer("EHLO kamba")) !== 250) return "email_recusado";
      if ((await dizer(`AUTH PLAIN ${base64(`\0${o.caixa}\0${o.senha}`)}`)) !== 235) return "email_senha_recusada";
      if ((await dizer(`MAIL FROM:<${o.caixa}>`)) !== 250 || (await dizer(`RCPT TO:<${para}>`)) !== 250) return "email_recusado";
      if ((await dizer("DATA")) !== 354) return "email_recusado";
      // Daqui em diante, sem resposta, não se sabe se o servidor ficou com ela.
      entregue = true;
      if ((await dizer(`${mensagemDeEmail(o.caixa, para, mensagem, new Date())}.`)) !== 250) return "email_recusado";
      aberta.end("QUIT\r\n", () => void aberta.destroy());
      return null;
    } catch {
      return entregue ? "email_incerto" : "email_sem_ligacao";
    } finally {
      clearTimeout(prazo);
      if (ligacao?.writableEnded !== true) ligacao?.destroy();
    }
  }
  async function ouFalhar(para: Email, mensagem: Mensagem): Promise<void> {
    const motivo = await mandar(para.revelar(), mensagem);
    if (motivo === null) return;
    o.alerta(motivo);
    throw new EmailNaoSaiuError(motivo);
  }
  return {
    enviar: (para, codigo, validadeMin) =>
      ouFalhar(para, { assunto: ASSUNTO, texto: textoDoCodigo(codigo.revelar(), validadeMin) }),
    mandar: ouFalhar,
  };
}

/** O falso: guarda em memória. Serve `dev`, os ensaios, e `staging` enquanto não há caixa. */
export class CorreioFalso implements CorreioDoCodigo {
  readonly enviados: { readonly para: Email; readonly codigo: CodigoOtp }[] = [];

  async enviar(para: Email, codigo: CodigoOtp): Promise<void> {
    this.enviados.push({ para, codigo });
    if (this.enviados.length > 100) this.enviados.shift();
  }

  readonly mensagens: { readonly para: Email; readonly mensagem: Mensagem }[] = [];

  async mandar(para: Email, mensagem: Mensagem): Promise<void> {
    this.mensagens.push({ para, mensagem });
    if (this.mensagens.length > 100) this.mensagens.shift();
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
  readonly ligar?: Ligar;
}): Promise<CorreioDoCodigo> {
  if (o.ambiente === AMBIENTE_BLOQUEANTE) {
    throw new SemFornecedorDeEmailError("o código por email em prod esta desligado: liga-lo e ordem do fundador");
  }
  const falso = new CorreioFalso();
  let caixa: string;
  let senha: string;
  try {
    caixa = (await o.cofre.get(REF_CAIXA)).trim(); // kamba:secrets-inventory dinamico a constante REF_CAIXA deste ficheiro e a dona do nome; alcanca email_codigo_caixa
    senha = await o.cofre.get(REF_ACESSO_A_CAIXA); // kamba:secrets-inventory dinamico a constante REF_ACESSO_A_CAIXA deste ficheiro e a dona do nome; alcanca email_codigo_senha
  } catch (erro) {
    if (!(erro instanceof SecretAusenteError)) throw erro;
    o.alerta("email_so_o_falso");
    return falso;
  }
  const verdadeiro = emailPelaCaixa({ caixa, senha, ligar: o.ligar ?? ligarAoCorreio(o.env), alerta: o.alerta });
  const de = (para: Email): CorreioDoCodigo => (RESERVADO.test(para.revelar()) ? falso : verdadeiro);
  return {
    enviar: (para, codigo, validadeMin) => de(para).enviar(para, codigo, validadeMin),
    mandar: (para, mensagem) => de(para).mandar(para, mensagem),
  };
}
