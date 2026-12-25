/**
 * O número por onde o dono aceita receber SMS (KAM-483).
 *
 * O dono escreve-o no painel e prova que é dele com um código. É a prova e é o consentimento: sem
 * o código, nada sai para lá. Retirar o número apaga-o da linha, e é assim que os SMS se desligam.
 *
 * Não se usa o telefone do registo: ele está cifrado com uma chave que o processo que manda os SMS
 * não tem, por decisão do fundador (KAM-233), e fica velho quando o dono troca de número.
 *
 * O código, os limites por telefone e o orçamento diário são os do `Otp` do registo. O desafio
 * guarda-se na própria linha do contacto, e por isso trocar o número anula o código do anterior.
 */

import type { Contadores, OtpProvider, RepositorioDeOtp } from "../inscricao/contrato.ts";
import type { Telefone } from "../inscricao/identificadores.ts";
import { Otp, type RecusaDeEnvio, type Veredicto } from "../inscricao/otp.ts";
import { TokenCifradoInvalidoError } from "../onboarding/cifra.ts";
import type { ClienteSql } from "../tenant_guard/index.ts";
import type { CifraDoContacto } from "./cifra.ts";
import { SQL_CONTACTO } from "./consultas.ts";
import { CANAL_SMS, linhas, naLoja, type Conjunto } from "./sms.ts";

/**
 * Grava o número por provar **com o código dele**, numa só instrução: em duas, dois pedidos ao
 * mesmo tempo deixavam o número de um com o código do outro. Trocar um provado volta a pedir a prova.
 */
const SQL_GRAVAR = `
  INSERT INTO platform.owner_contacts
    (tenant_id, canal, endereco_enc, confirmacao_hash, confirmacao_expira_em, confirmacao_tentativas, criado_at, actualizado_at)
  VALUES ($1, 'sms', $2, $3, $4, $5, $6, $6)
      ON CONFLICT (tenant_id, canal) DO UPDATE
     SET endereco_enc = EXCLUDED.endereco_enc, verificado_at = NULL, confirmacao_hash = EXCLUDED.confirmacao_hash,
         confirmacao_expira_em = EXCLUDED.confirmacao_expira_em, confirmacao_tentativas = EXCLUDED.confirmacao_tentativas,
         invalido_at = NULL, motivo_invalido = NULL, actualizado_at = EXCLUDED.actualizado_at`;

/** O código não saiu: volta o número que lá estava, com a prova dele, se ninguém gravou outro. */
const SQL_REPOR = `
  UPDATE platform.owner_contacts
     SET endereco_enc = $3, verificado_at = $4, invalido_at = $5, motivo_invalido = $6,
         confirmacao_hash = NULL, confirmacao_expira_em = NULL, actualizado_at = $7
   WHERE tenant_id = $1 AND canal = 'sms' AND endereco_enc = $2`;

const SQL_DESAFIO = `
  SELECT encode(confirmacao_hash, 'hex') AS hash, confirmacao_expira_em, confirmacao_tentativas
    FROM platform.owner_contacts
   WHERE tenant_id = $1 AND canal = 'sms' AND confirmacao_hash IS NOT NULL`;

const SQL_TENTATIVA = `
  UPDATE platform.owner_contacts
     SET confirmacao_tentativas = confirmacao_tentativas + 1
   WHERE tenant_id = $1 AND canal = 'sms' AND confirmacao_hash IS NOT NULL
   RETURNING confirmacao_tentativas AS n`;

const SQL_APAGAR_DESAFIO = `
  UPDATE platform.owner_contacts
     SET confirmacao_hash = NULL, confirmacao_expira_em = NULL
   WHERE tenant_id = $1 AND canal = 'sms'`;

/** Com o criptograma no predicado: um número trocado a meio não herda a prova do anterior. */
const SQL_PROVAR = `
  UPDATE platform.owner_contacts
     SET verificado_at = $3, actualizado_at = $3
   WHERE tenant_id = $1 AND canal = 'sms' AND endereco_enc = $2
   RETURNING id`;

/** A linha fica sem o número: a aplicação não apaga linhas (dicionário §2). */
const SQL_RETIRAR = `
  UPDATE platform.owner_contacts
     SET endereco_enc = NULL, verificado_at = NULL, confirmacao_hash = NULL, confirmacao_expira_em = NULL,
         invalido_at = NULL, motivo_invalido = NULL, actualizado_at = $2
   WHERE tenant_id = $1 AND canal = 'sms'`;

/**
 * `por_provar`: falta o código. `recusado`: o fornecedor disse que o número não recebe. `ilegivel`:
 * a chave que o cifrou já não está no anel; o dono dá-o outra vez, ou retira-o.
 */
export type EstadoDoContacto =
  | { readonly estado: "nenhum" }
  | { readonly estado: "ilegivel" }
  | { readonly estado: "por_provar" | "provado" | "recusado"; readonly numeroMascarado: string };

export type RespostaAoPedido = { readonly enviado: true } | { readonly enviado: false; readonly recusa: RecusaDeEnvio };

export interface OpcoesDoContactoPorSms {
  readonly app: Conjunto;
  readonly cifra: CifraDoContacto;
  readonly contadores: Contadores;
  readonly provedor: OtpProvider;
  /** O *pepper* da inscrição, com que o código se guarda. */
  readonly pepper: Uint8Array;
  readonly alerta?: (motivo: string) => void;
  readonly relogio?: () => Date;
}

export class ContactoPorSms {
  readonly #o: OpcoesDoContactoPorSms;

  constructor(o: OpcoesDoContactoPorSms) {
    this.#o = o;
  }

  async estado(tenantId: string): Promise<EstadoDoContacto> {
    const [c] = await this.#correr(tenantId, SQL_CONTACTO, [tenantId, CANAL_SMS]);
    if (c === undefined || c["endereco_enc"] === null) return { estado: "nenhum" };
    let numero: string;
    try {
      numero = await this.#o.cifra.decifrar(tenantId, c["endereco_enc"] as Uint8Array);
    } catch (erro) {
      if (!(erro instanceof TokenCifradoInvalidoError)) throw erro;
      return { estado: "ilegivel" };
    }
    return {
      estado: c["invalido_at"] !== null ? "recusado" : c["verificado_at"] === null ? "por_provar" : "provado",
      numeroMascarado: `••• ••• ${numero.slice(-3)}`,
    };
  }

  /** Grava o número e manda-lhe o código. Uma recusa, ou um código que não sai, deixa o número que lá estava. */
  async pedir(tenantId: string, telefone: Telefone): Promise<RespostaAoPedido> {
    const cifrado = await this.#o.cifra.cifrar(tenantId, telefone.revelar());
    const [antes] = await this.#correr(tenantId, SQL_CONTACTO, [tenantId, CANAL_SMS]);
    const de = (coluna: string): unknown => antes?.[coluna] ?? null;
    const r = await this.#otp(tenantId, {
      guardar: async (d) => {
        const desafio = [Buffer.from(d.codigoHmac, "hex"), d.expiraEm, d.tentativas];
        await this.#correr(tenantId, SQL_GRAVAR, [tenantId, cifrado, ...desafio, this.#agora()]);
      },
      apagar: async () => {
        const anterior = [de("endereco_enc"), de("verificado_at"), de("invalido_at"), de("motivo_invalido")];
        await this.#correr(tenantId, SQL_REPOR, [tenantId, cifrado, ...anterior, this.#agora()]);
      },
    }).enviar(idDoDesafio(tenantId), telefone);
    return r.enviado ? { enviado: true } : r;
  }

  async confirmar(tenantId: string, codigo: string): Promise<Veredicto> {
    // Lê-se o número antes do código: é a este que a prova diz respeito.
    const [c] = await this.#correr(tenantId, SQL_CONTACTO, [tenantId, CANAL_SMS]);
    if (c === undefined) return "sem_desafio";
    const veredicto = await this.#otp(tenantId).verificar(idDoDesafio(tenantId), codigo);
    if (veredicto !== "acertou") return veredicto;
    const provado = await this.#correr(tenantId, SQL_PROVAR, [tenantId, c["endereco_enc"], this.#agora()]);
    return provado.length === 1 ? "acertou" : "sem_desafio";
  }

  async retirar(tenantId: string): Promise<void> {
    await this.#correr(tenantId, SQL_RETIRAR, [tenantId, this.#agora()]);
  }

  #agora(): Date {
    return (this.#o.relogio ?? ((): Date => new Date()))();
  }

  #correr(tenantId: string, sql: string, valores: readonly unknown[]): Promise<readonly Record<string, unknown>[]> {
    return naLoja(this.#o.app, tenantId, (bd: ClienteSql) => linhas(bd, sql, valores));
  }

  /** O `Otp` com o desafio na linha desta loja. Só o `pedir` guarda, e traz como. */
  #otp(tenantId: string, doPedido: Partial<RepositorioDeOtp> = {}): Otp {
    const correr = (sql: string, ...valores: readonly unknown[]) => this.#correr(tenantId, sql, [tenantId, ...valores]);
    const repositorio: RepositorioDeOtp = {
      async guardar() {
        throw new Error("sem um pedido não há número a que o código pertença");
      },
      async actual(id) {
        const [l] = await correr(SQL_DESAFIO);
        return l === undefined
          ? null
          : {
              onboardingId: id,
              codigoHmac: String(l["hash"]),
              expiraEm: new Date(l["confirmacao_expira_em"] as Date),
              tentativas: Number(l["confirmacao_tentativas"]),
            };
      },
      async somarTentativa() {
        const [l] = await correr(SQL_TENTATIVA);
        return l === undefined ? null : Number(l["n"]);
      },
      async apagar() {
        await correr(SQL_APAGAR_DESAFIO);
      },
      ...doPedido,
    };
    const { contadores, provedor, pepper, alerta, relogio } = this.#o;
    return new Otp({
      repositorio,
      contadores,
      provedor,
      chave: pepper,
      ...(alerta === undefined ? {} : { alerta }),
      ...(relogio === undefined ? {} : { relogio }),
    });
  }
}

/** O código fica preso à loja: o de uma não serve noutra. */
const idDoDesafio = (tenantId: string): string => `sms:${tenantId}`;
