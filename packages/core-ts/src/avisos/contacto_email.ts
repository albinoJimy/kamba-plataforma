/**
 * O email por onde o dono recebe o código de entrada quando o SMS não aparece (KAM-580).
 *
 * É a linha com `canal = 'email'` da `owner_contacts` (KAM-115), com as escritas do número dos SMS (KAM-483).
 *
 * ## O que segura a porta
 *
 *     pôr ou mudar o email   quem chama já conferiu um código mandado por SMS ao número do dono. Um *cookie* roubado não chega
 *     confirmar              o código que foi para o email novo
 *     entrar                 só por um email confirmado, e confirmado **depois** da última troca de número
 *
 * Por isso trocar o email não é caminho mais fácil do que trocar o número: pede a mesma prova que faz a troca do número na
 * hora, e sem ela não há espera de 72 horas nem outra maneira. Quando o dono muda de número, o email de antes deixa de abrir
 * a porta até ser confirmado outra vez: não se sabe se quem o pôs ainda é o dono.
 *
 * O código de confirmar e o de entrar guardam-se na mesma linha, mas o HMAC leva a finalidade: um não serve de outro.
 *
 * Os limites são os do `Otp`, por telefone, numa conta à parte da dos SMS. Com a mesma conta, quem gastasse os três SMS da hora
 * ficava também sem o email, que é quando precisa dele. O código de entrar, que qualquer pessoa com o telefone do dono pode
 * pedir, conta-se ainda à parte do de confirmar, que só o dono pede.
 */

import type { Contadores, OtpProvider, RepositorioDeOtp } from "../inscricao/contrato.ts";
import { Email, type Telefone } from "../inscricao/identificadores.ts";
import { Otp, type RecusaDeEnvio, type Veredicto } from "../inscricao/otp.ts";
import { SQL_ESPERAR_PELA_TROCA } from "../inscricao/sql.ts";
import { TokenCifradoInvalidoError } from "../onboarding/cifra.ts";
import type { CifraDoContacto } from "./cifra.ts";
import { sqlDoContacto } from "./consultas.ts";
import { consultasDoContacto, desafioNaLinha, type RespostaAoPedido } from "./contacto_sms.ts";
import type { CorreioDoCodigo, Mensagem } from "./email.ts";
import { linhas, naLoja, type Conjunto } from "./sms.ts";

const SQL = consultasDoContacto("email");
const SQL_CONTACTO = sqlDoContacto("email");

/** O código de entrar. Só na linha que se leu, e só se ela ainda está confirmada. */
const SQL_GUARDAR_ENTRADA = `
  UPDATE platform.owner_contacts
     SET confirmacao_hash = $3, confirmacao_expira_em = $4, confirmacao_tentativas = $5
   WHERE tenant_id = $1 AND canal = 'email' AND endereco_enc = $2 AND verificado_at IS NOT NULL AND invalido_at IS NULL
   RETURNING id`;

/** `do_anterior`: confirmado antes de o dono mudar de número. `ilegivel`: a chave que o cifrou já não está no anel. */
export type EstadoDoEmail =
  | { readonly estado: "nenhum" | "ilegivel" | "do_anterior" }
  | { readonly estado: "por_provar" | "provado"; readonly emailMascarado: string };

export interface OpcoesDoEmailDoDono {
  readonly app: Conjunto;
  readonly cifra: CifraDoContacto;
  readonly contadores: Contadores;
  readonly correio: CorreioDoCodigo;
  /** O *pepper* da inscrição, com que o código se guarda. */
  readonly pepper: Uint8Array;
  readonly alerta?: (motivo: string) => void;
  readonly relogio?: () => Date;
}

/** A primeira letra e o domínio: chega para o dono o reconhecer. */
export const mascararEmail = (email: string): string => `${email.slice(0, 1)}•••${email.slice(email.lastIndexOf("@"))}`;

type Finalidade = "prova" | "entrada";

/** A mesma conta do `Otp`, com outro nome. */
const contaDoEmail = (c: Contadores, f: Finalidade): Contadores => ({
  anotar: (chave, ...r) => c.anotar(`email:${f}:${chave}`, ...r),
  contar: (chave, ...r) => c.contar(`email:${f}:${chave}`, ...r),
  ultimo: (chave) => c.ultimo(`email:${f}:${chave}`),
  trocarUltimo: (chave, em) => c.trocarUltimo(`email:${f}:${chave}`, em),
  reservar: (chave, ...r) => c.reservar(`email:${f}:${chave}`, ...r),
});

export class EmailDoDono {
  readonly #o: OpcoesDoEmailDoDono;

  constructor(o: OpcoesDoEmailDoDono) {
    this.#o = o;
  }

  async estado(tenantId: string): Promise<EstadoDoEmail> {
    const l = await this.#ler(tenantId);
    if (l === null) return { estado: "nenhum" };
    if (l.doAnterior) return { estado: "do_anterior" };
    if (l.email === null) return { estado: "ilegivel" };
    return { estado: l.provado ? "provado" : "por_provar", emailMascarado: mascararEmail(l.email.revelar()) };
  }

  /** Há vaga para mandar um email de confirmação? Pergunta-se antes de gastar o código do SMS. */
  async podePedir(tenantId: string, telefone: Telefone): Promise<boolean> {
    return (await this.#otp(tenantId, "prova").podeEnviar(telefone)) === null;
  }

  /**
   * Grava o email por confirmar e manda-lhe o código. **Quem chama já conferiu o código do SMS**: o `telefone` é o do dono, e
   * aqui só conta os envios. Se o código não sai, fica o email que lá estava.
   */
  async pedir(tenantId: string, telefone: Telefone, email: Email): Promise<RespostaAoPedido> {
    const cifrado = await this.#o.cifra.cifrar(tenantId, email.revelar());
    const [antes] = await this.#correr(tenantId, SQL_CONTACTO, [tenantId]);
    const de = (coluna: string): unknown => antes?.[coluna] ?? null;
    const r = await this.#otp(tenantId, "prova", email, {
      guardar: async (d) => {
        const desafio = [Buffer.from(d.codigoHmac, "hex"), d.expiraEm, d.tentativas];
        await this.#correr(tenantId, SQL.gravar, [tenantId, cifrado, ...desafio, this.#agora()]);
      },
      apagar: async () => {
        const anterior = [de("endereco_enc"), de("verificado_at"), de("invalido_at"), de("motivo_invalido")];
        await this.#correr(tenantId, SQL.repor, [tenantId, cifrado, ...anterior, this.#agora()]);
      },
    }).enviar(idDoDesafio(tenantId, "prova"), telefone);
    return r.enviado ? { enviado: true } : r;
  }

  /** `sessaoDesde`: quando começou a sessão de quem confirma. */
  async confirmar(tenantId: string, codigo: string, sessaoDesde: Date): Promise<Veredicto> {
    // Lê-se o email antes do código: é a este que a prova diz respeito.
    const l = await this.#ler(tenantId);
    if (l === null || l.provado) return "sem_desafio";
    const veredicto = await this.#otp(tenantId, "prova").verificar(idDoDesafio(tenantId, "prova"), codigo);
    if (veredicto !== "acertou") return veredicto;
    const provado = await naLoja(this.#o.app, tenantId, async (bd) => {
      await bd.query(SQL_ESPERAR_PELA_TROCA, [tenantId]);
      return linhas(bd, SQL.provar, [tenantId, l.cifrado, this.#agora(), sessaoDesde]);
    });
    return provado.length === 1 ? "acertou" : "sem_desafio";
  }

  async retirar(tenantId: string): Promise<void> {
    await this.#correr(tenantId, SQL.retirar, [tenantId, this.#agora()]);
  }

  /** Manda o código de entrar, se a loja tem um email que serve. O que devolve é só para o registo: quem pediu não o sabe. */
  async mandarEntrada(tenantId: string, telefone: Telefone): Promise<"enviado" | "sem_email" | RecusaDeEnvio> {
    const l = await this.#ler(tenantId);
    if (l === null || !l.provado || l.doAnterior || l.email === null) return "sem_email";
    const r = await this.#otp(tenantId, "entrada", l.email, {
      guardar: async (d) => {
        const guardado = await this.#correr(tenantId, SQL_GUARDAR_ENTRADA, [
          tenantId, l.cifrado, Buffer.from(d.codigoHmac, "hex"), d.expiraEm, d.tentativas,
        ]);
        // Mudou-se ou retirou-se entre a leitura e aqui: o código não sai.
        if (guardado.length !== 1) throw new Error("o email mudou a meio");
      },
    }).enviar(idDoDesafio(tenantId, "entrada"), telefone);
    return r.enviado ? "enviado" : r.recusa;
  }

  /**
   * Manda uma mensagem ao email do dono (KAM-098). Só ao que serve para entrar: provado, e provado depois da última troca de
   * número. O endereço não volta a quem chama. Sem limite aqui: conta-os quem chama.
   */
  async mandar(tenantId: string, mensagem: Mensagem): Promise<"enviado" | "sem_email"> {
    const l = await this.#ler(tenantId);
    if (l?.email == null || !l.provado || l.doAnterior) return "sem_email";
    await this.#o.correio.mandar(l.email, mensagem);
    return "enviado";
  }

  /** O código de entrar acertou, e o email ainda serve? */
  async verificarEntrada(tenantId: string, codigo: unknown): Promise<boolean> {
    // Antes de contar a tentativa: sem isto, quem só sabe o telefone gastava as do código de confirmar.
    const antes = await this.#ler(tenantId);
    if (antes === null || !antes.provado || antes.doAnterior) return false;
    if ((await this.#otp(tenantId, "entrada").verificar(idDoDesafio(tenantId, "entrada"), codigo)) !== "acertou") return false;
    const agora = await this.#ler(tenantId);
    return agora !== null && agora.provado && !agora.doAnterior && Buffer.compare(agora.cifrado, antes.cifrado) === 0;
  }

  async #ler(tenantId: string) {
    const [c] = await this.#correr(tenantId, SQL_CONTACTO, [tenantId]);
    if (c === undefined || c["endereco_enc"] === null) return null;
    const cifrado = c["endereco_enc"] as Uint8Array;
    let email: Email | null = null;
    try {
      email = new Email(await this.#o.cifra.decifrar(tenantId, cifrado));
    } catch (erro) {
      if (!(erro instanceof TokenCifradoInvalidoError)) throw erro;
    }
    return { cifrado, email, provado: c["verificado_at"] !== null && c["invalido_at"] === null, doAnterior: c["do_anterior"] === true };
  }

  #agora(): Date {
    return (this.#o.relogio ?? ((): Date => new Date()))();
  }

  #correr(tenantId: string, sql: string, valores: readonly unknown[]): Promise<readonly Record<string, unknown>[]> {
    return naLoja(this.#o.app, tenantId, (bd) => linhas(bd, sql, valores));
  }

  /** O `Otp` com o desafio na linha desta loja. Só quem manda traz o endereço e o `guardar`. */
  #otp(tenantId: string, finalidade: Finalidade, para?: Email, doPedido: Partial<RepositorioDeOtp> = {}): Otp {
    const { contadores, correio, pepper, alerta, relogio } = this.#o;
    const provedor: Pick<OtpProvider, "enviar"> = {
      async enviar(_telefone, codigo, validadeMin) {
        if (para === undefined) throw new Error("sem um pedido não há email a que mandar");
        await correio.enviar(para, codigo, validadeMin);
      },
    };
    return new Otp({
      repositorio: { ...desafioNaLinha((sql, ...v) => this.#correr(tenantId, sql, [tenantId, ...v]), SQL), ...doPedido },
      contadores: contaDoEmail(contadores, finalidade),
      provedor,
      chave: pepper,
      ...(alerta === undefined ? {} : { alerta }),
      ...(relogio === undefined ? {} : { relogio }),
    });
  }
}

/** O código fica preso à loja e à finalidade: o de confirmar não abre o painel. */
const idDoDesafio = (tenantId: string, f: Finalidade): string => `email:${f}:${tenantId}`;
