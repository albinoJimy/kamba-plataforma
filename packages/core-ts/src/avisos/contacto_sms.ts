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
 *
 * ## Quando o dono troca de número
 *
 * O número de antes deixa de receber, sem ninguém ter de o fazer: é a leitura que o recusa (`SQL_CONTACTO_POR_SMS`). E
 * o novo entra no lugar dele (`passarPara`), sem outro código, porque já provou a posse na troca (KAM-552).
 */

import type { Contadores, OtpProvider, RepositorioDeOtp } from "../inscricao/contrato.ts";
import type { Telefone } from "../inscricao/identificadores.ts";
import { SQL_ESPERAR_PELA_TROCA } from "../inscricao/sql.ts";
import { Otp, type RecusaDeEnvio, type Veredicto } from "../inscricao/otp.ts";
import { TokenCifradoInvalidoError } from "../onboarding/cifra.ts";
import type { ClienteSql } from "../tenant_guard/index.ts";
import type { CifraDoContacto } from "./cifra.ts";
import { SQL_CONTACTO_POR_SMS } from "./consultas.ts";
import { linhas, naLoja, type Conjunto } from "./sms.ts";

/**
 * As escritas na linha do contacto, iguais para o número dos SMS e para o email de entrada (KAM-580). O `canal` é de uma
 * lista fechada, e nunca vem de um pedido.
 */
export function consultasDoContacto(canal: "sms" | "email") {
  return {
    /**
     * Grava o número por provar **com o código dele**, numa só instrução: em duas, dois pedidos ao
     * mesmo tempo deixavam o número de um com o código do outro. Trocar um provado volta a pedir a prova.
     */
    gravar: `
  INSERT INTO platform.owner_contacts
    (tenant_id, canal, endereco_enc, confirmacao_hash, confirmacao_expira_em, confirmacao_tentativas, criado_at, actualizado_at)
  VALUES ($1, '${canal}', $2, $3, $4, $5, $6, $6)
      ON CONFLICT (tenant_id, canal) DO UPDATE
     SET endereco_enc = EXCLUDED.endereco_enc, verificado_at = NULL, confirmacao_hash = EXCLUDED.confirmacao_hash,
         confirmacao_expira_em = EXCLUDED.confirmacao_expira_em, confirmacao_tentativas = EXCLUDED.confirmacao_tentativas,
         invalido_at = NULL, motivo_invalido = NULL, actualizado_at = EXCLUDED.actualizado_at`,
    /** O código não saiu: volta o número que lá estava, com a prova dele, se ninguém gravou outro. */
    repor: `
  UPDATE platform.owner_contacts
     SET endereco_enc = $3, verificado_at = $4, invalido_at = $5, motivo_invalido = $6,
         confirmacao_hash = NULL, confirmacao_expira_em = NULL, actualizado_at = $7
   WHERE tenant_id = $1 AND canal = '${canal}' AND endereco_enc = $2`,
    desafio: `
  SELECT encode(confirmacao_hash, 'hex') AS hash, confirmacao_expira_em, confirmacao_tentativas
    FROM platform.owner_contacts
   WHERE tenant_id = $1 AND canal = '${canal}' AND confirmacao_hash IS NOT NULL`,
    tentativa: `
  UPDATE platform.owner_contacts
     SET confirmacao_tentativas = confirmacao_tentativas + 1
   WHERE tenant_id = $1 AND canal = '${canal}' AND confirmacao_hash IS NOT NULL
   RETURNING confirmacao_tentativas AS n`,
    apagarDesafio: `
  UPDATE platform.owner_contacts
     SET confirmacao_hash = NULL, confirmacao_expira_em = NULL
   WHERE tenant_id = $1 AND canal = '${canal}'`,
    /**
     * Com o criptograma no predicado: um número trocado a meio não herda a prova do anterior. E só com a sessão ainda a valer
     * (KAM-552): se o dono trocou de número depois de ela começar, quem está a provar já não é ele.
     */
    provar: `
  UPDATE platform.owner_contacts
     SET verificado_at = $3, actualizado_at = $3
   WHERE tenant_id = $1 AND canal = '${canal}' AND endereco_enc = $2
     AND NOT EXISTS (SELECT 1 FROM platform.owner_phone_changes t
                      WHERE t.tenant_id = $1 AND t.estado = 'feita' AND t.decidido_at >= $4)
   RETURNING id`,
    /** A linha fica sem o número: a aplicação não apaga linhas (dicionário §2). */
    retirar: `
  UPDATE platform.owner_contacts
     SET endereco_enc = NULL, verificado_at = NULL, confirmacao_hash = NULL, confirmacao_expira_em = NULL,
         invalido_at = NULL, motivo_invalido = NULL, actualizado_at = $2
   WHERE tenant_id = $1 AND canal = '${canal}'`,
  } as const;
}

const SQL = consultasDoContacto("sms");

/**
 * O número novo do dono entra no lugar do que lá está, se esse é de antes da troca. Sem número, os SMS estavam
 * desligados, e assim ficam. A hora é depois da da troca, senão a leitura recusava-o como ao outro. O HMAC prende-o à
 * última troca: uma passagem atrasada não repõe o número do meio.
 */
const SQL_PASSAR = `
  UPDATE platform.owner_contacts c
     SET endereco_enc = $2, verificado_at = greatest($3::timestamptz, t.em + interval '1 millisecond'),
         confirmacao_hash = NULL, confirmacao_expira_em = NULL, confirmacao_tentativas = 0,
         invalido_at = NULL, motivo_invalido = NULL, actualizado_at = $3
    FROM (SELECT decidido_at AS em, telefone_hmac FROM platform.owner_phone_changes WHERE tenant_id = $1 AND estado = 'feita'
           ORDER BY decidido_at DESC, change_id DESC LIMIT 1) t
   WHERE c.tenant_id = $1 AND c.canal = 'sms' AND c.endereco_enc IS NOT NULL AND c.verificado_at <= t.em
     AND t.telefone_hmac = ANY($4::text[])
   RETURNING c.id`;

/**
 * `do_anterior`: o dono trocou de número, e este é o de antes. `por_provar`: falta o código. `recusado`: o fornecedor disse que o número não recebe. `ilegivel`:
 * a chave que o cifrou já não está no anel; o dono dá-o outra vez, ou retira-o.
 */
export type EstadoDoContacto =
  | { readonly estado: "nenhum" }
  | { readonly estado: "ilegivel" | "do_anterior" }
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
    const [c] = await this.#correr(tenantId, SQL_CONTACTO_POR_SMS, [tenantId]);
    if (c === undefined || c["endereco_enc"] === null) return { estado: "nenhum" };
    if (c["do_anterior"] === true) return { estado: "do_anterior" };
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
    const [antes] = await this.#correr(tenantId, SQL_CONTACTO_POR_SMS, [tenantId]);
    const de = (coluna: string): unknown => antes?.[coluna] ?? null;
    const r = await this.#otp(tenantId, {
      guardar: async (d) => {
        const desafio = [Buffer.from(d.codigoHmac, "hex"), d.expiraEm, d.tentativas];
        await this.#correr(tenantId, SQL.gravar, [tenantId, cifrado, ...desafio, this.#agora()]);
      },
      apagar: async () => {
        const anterior = [de("endereco_enc"), de("verificado_at"), de("invalido_at"), de("motivo_invalido")];
        await this.#correr(tenantId, SQL.repor, [tenantId, cifrado, ...anterior, this.#agora()]);
      },
    }).enviar(idDoDesafio(tenantId), telefone);
    return r.enviado ? { enviado: true } : r;
  }

  /** `sessaoDesde`: quando começou a sessão de quem confirma. */
  async confirmar(tenantId: string, codigo: string, sessaoDesde: Date): Promise<Veredicto> {
    // Lê-se o número antes do código: é a este que a prova diz respeito.
    const [c] = await this.#correr(tenantId, SQL_CONTACTO_POR_SMS, [tenantId]);
    if (c === undefined) return "sem_desafio";
    const veredicto = await this.#otp(tenantId).verificar(idDoDesafio(tenantId), codigo);
    if (veredicto !== "acertou") return veredicto;
    const provado = await naLoja(this.#o.app, tenantId, async (bd) => {
      await bd.query(SQL_ESPERAR_PELA_TROCA, [tenantId]);
      return linhas(bd, SQL.provar, [tenantId, c["endereco_enc"], this.#agora(), sessaoDesde]);
    });
    return provado.length === 1 ? "acertou" : "sem_desafio";
  }

  /** Depois de uma troca, o número novo passa a receber o que o antigo recebia. Diz se mudou alguma coisa, e repetir não estraga. */
  async passarPara(tenantId: string, telefone: Telefone): Promise<boolean> {
    const cifrado = await this.#o.cifra.cifrar(tenantId, telefone.revelar());
    return (await this.#correr(tenantId, SQL_PASSAR, [tenantId, cifrado, this.#agora(), telefone.hmacs])).length === 1;
  }

  async retirar(tenantId: string): Promise<void> {
    await this.#correr(tenantId, SQL.retirar, [tenantId, this.#agora()]);
  }

  #agora(): Date {
    return (this.#o.relogio ?? ((): Date => new Date()))();
  }

  #correr(tenantId: string, sql: string, valores: readonly unknown[]): Promise<readonly Record<string, unknown>[]> {
    return naLoja(this.#o.app, tenantId, (bd: ClienteSql) => linhas(bd, sql, valores));
  }

  /** O `Otp` com o desafio na linha desta loja. Só o `pedir` guarda, e traz como. */
  #otp(tenantId: string, doPedido: Partial<RepositorioDeOtp> = {}): Otp {
    const { contadores, provedor, pepper, alerta, relogio } = this.#o;
    return new Otp({
      repositorio: { ...desafioNaLinha((sql, ...v) => this.#correr(tenantId, sql, [tenantId, ...v]), SQL), ...doPedido },
      contadores,
      provedor,
      chave: pepper,
      ...(alerta === undefined ? {} : { alerta }),
      ...(relogio === undefined ? {} : { relogio }),
    });
  }
}

/** O desafio na linha do contacto. Quem manda um código traz o `guardar`: é ele que sabe a que endereço pertence. */
export function desafioNaLinha(
  correr: (sql: string, ...valores: readonly unknown[]) => Promise<readonly Record<string, unknown>[]>,
  sql: ReturnType<typeof consultasDoContacto>,
): RepositorioDeOtp {
  return {
    async guardar() {
      throw new Error("sem um pedido não há endereço a que o código pertença");
    },
    async actual(id) {
      const [l] = await correr(sql.desafio);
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
      const [l] = await correr(sql.tentativa);
      return l === undefined ? null : Number(l["n"]);
    },
    async apagar() {
      await correr(sql.apagarDesafio);
    },
  };
}

/** O código fica preso à loja: o de uma não serve noutra. */
const idDoDesafio = (tenantId: string): string => `sms:${tenantId}`;
