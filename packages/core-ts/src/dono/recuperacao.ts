/**
 * O dono que perdeu o telemóvel volta à loja (KAM-556, revisão `0197`).
 *
 * Duas pessoas da KAMBÁ confirmaram quem ele é, na consola, e cada uma deu-lhe metade de um código. Aqui ele escreve as duas
 * metades e o número novo, e daí em diante é a `TrocaDeTelefone`: o código por SMS ao número novo, as 72 horas, e o aviso ao
 * número antigo.
 *
 *     avancar     sem troca: manda o código ao número novo. À espera: diz até quando. Passadas as 72 horas: faz a troca
 *     confirmar   o código do número novo: começa a espera, e sai o aviso ao número antigo
 *
 * **Sem o aviso entregue ao fornecedor, as 72 horas não contam.** Na troca do painel um SMS que falha não a pára, porque quem
 * a pede tem uma sessão da loja. Aqui não há sessão, e o aviso é o que o dono verdadeiro tem para saber.
 *
 * **Uma troca cancelada acaba o pedido.** Quem ainda entra no painel disse que não: as metades deixam de servir, e só a KAMBÁ
 * abre outro.
 *
 * O código são duas metades de 60 bits, que ninguém da KAMBÁ junta e a base não conhece. Quem não as tem recebe sempre a mesma
 * resposta, que não diz se há loja nem pedido.
 */

import { createHash } from "node:crypto";

import type { Telefone } from "../inscricao/identificadores.ts";
import type { ClienteSql } from "../tenant_guard/index.ts";
import { comTenant } from "../tenant_guard/index.ts";
import { numaLigacao, type PoolDeIdentidade } from "./sql.ts";
import { ESPERA_DA_TROCA_MS, PREFIXO_DA_RECUPERACAO, type EstadoDaTroca, type TrocaDeTelefone } from "./troca.ts";

/** Quanto tempo o dono tem para voltar depois de as 72 horas passarem. ***Proposta***. */
export const FOLGA_DA_RECUPERACAO_MS = 7 * 24 * 3_600_000;

/** As letras de uma metade: o `LETRAS_DO_CODIGO` da consola (`infra/modules/host-base/kamba_breakglass.py`). */
const METADE = /^[A-HJ-NP-Z2-9]{12}$/;

/** O SHA-256 de uma metade, escrita com ou sem traços, espaços e maiúsculas; `null` se não tem a forma de uma. */
export function resumoDaMetade(escrita: unknown): Uint8Array | null {
  if (typeof escrita !== "string" || escrita.length > 40) return null;
  const letras = escrita.replace(/[\s.\-\u2010-\u2015]/gu, "").toUpperCase();
  return METADE.test(letras) ? createHash("sha256").update(letras).digest() : null;
}

/** Como uma troca diz de que pedido é. A função `dono_recuperacao_parar` da base monta a mesma chave. */
export function pedidoDaRecuperacao(recoveryId: string): string {
  return PREFIXO_DA_RECUPERACAO + recoveryId;
}

/** De que pedido se trata, e em que loja. */
export interface Recuperacao {
  readonly tenantId: string;
  readonly recoveryId: string;
}

/** O ponto de um pedido: quando saiu o aviso ao número antigo, até quando serve, e a última troca dele. */
export interface PontoDaRecuperacao {
  readonly avisadoEm: Date | null;
  readonly expiraEm: Date;
  readonly troca: { readonly estado: EstadoDaTroca; readonly prazo: Date } | null;
}

export interface RepositorioDaRecuperacao {
  /** Das duas metades, por qualquer ordem, para o pedido que ainda serve. */
  procurar(uma: Uint8Array, outra: Uint8Array): Promise<Recuperacao | null>;
  ler(r: Recuperacao): Promise<PontoDaRecuperacao | null>;
  /** Anota que o aviso saiu, se ainda não estava anotado, e devolve a hora que ficou. */
  avisado(r: Recuperacao, em: Date): Promise<Date | null>;
  prolongar(r: Recuperacao, ate: Date): Promise<void>;
  feita(r: Recuperacao, em: Date): Promise<void>;
}

/** O que se responde a quem tem as duas metades. */
export type PassoDaRecuperacao =
  | { readonly estado: "codigo" }
  /** `prazo` é `null` enquanto o aviso ao número antigo não sair. */
  | { readonly estado: "pendente"; readonly prazo: Date | null }
  | { readonly estado: "feita" }
  | { readonly estado: "recusada"; readonly motivo: "metades" | "cancelada" | "limite" | "codigo" | "novo" };

export class RecuperacaoDoDono {
  readonly #repositorio: RepositorioDaRecuperacao;
  readonly #troca: Pick<TrocaDeTelefone, "pedir" | "verificar" | "estado" | "concluir" | "cancelar">;
  readonly #avisar: (r: Recuperacao) => Promise<boolean>;
  readonly #hmacDaLoja: (tenantId: string) => Promise<string | null>;
  readonly #relogio: () => Date;

  constructor(portas: {
    readonly repositorio: RepositorioDaRecuperacao;
    /** Uma `TrocaDeTelefone` cujo `avisar` **não** manda o aviso da troca pendente: manda-o este módulo, que sabe se saiu. */
    readonly troca: Pick<TrocaDeTelefone, "pedir" | "verificar" | "estado" | "concluir" | "cancelar">;
    /** Manda o aviso ao número antigo. `true` se o fornecedor o aceitou. */
    readonly avisar: (r: Recuperacao) => Promise<boolean>;
    /** O HMAC do número da loja, só se o guia o confirmou (KAM-216). */
    readonly hmacDaLoja: (tenantId: string) => Promise<string | null>;
    readonly relogio?: () => Date;
  }) {
    this.#repositorio = portas.repositorio;
    this.#troca = portas.troca;
    this.#avisar = portas.avisar;
    this.#hmacDaLoja = portas.hmacDaLoja;
    this.#relogio = portas.relogio ?? ((): Date => new Date());
  }

  async avancar(uma: unknown, outra: unknown, telefone: Telefone): Promise<PassoDaRecuperacao> {
    const achada = await this.#achar(uma, outra);
    if (achada === null) return { estado: "recusada", motivo: "metades" };
    const { r, ponto } = achada;
    if (ponto.troca?.estado === "feita") return this.#ficouFeita(r);
    if (ponto.troca?.estado === "cancelada") return { estado: "recusada", motivo: "cancelada" };
    if (ponto.troca?.estado === "pendente") {
      const prazo = await this.#espera(r, ponto, ponto.troca.prazo);
      if (prazo === null || prazo.getTime() > this.#relogio().getTime()) return { estado: "pendente", prazo };
      const feita = await this.#troca.concluir(r.tenantId, telefone);
      if (feita.estado === "feita") return this.#ficouFeita(r);
      if (feita.estado === "recusada" && feita.veredicto === "novo_diferente") return { estado: "recusada", motivo: "novo" };
      // Entre a leitura e aqui, outra página fê-la, ou alguém a cancelou.
      return (await this.#repositorio.ler(r))?.troca?.estado === "feita" ? this.#ficouFeita(r) : { estado: "recusada", motivo: "cancelada" };
    }
    // Uma troca pedida no painel, por quem quer que fosse, não segura a que duas pessoas da KAMBÁ confirmaram.
    const pedido = pedidoDaRecuperacao(r.recoveryId);
    const viva = await this.#troca.estado(r.tenantId, pedido);
    if (viva !== null && !viva.daqui) await this.#troca.cancelar(r.tenantId);
    const envio = await this.#troca.pedir(pedido, r.tenantId, telefone, await this.#hmacDaLoja(r.tenantId));
    return envio.enviado ? { estado: "codigo" } : { estado: "recusada", motivo: "limite" };
  }

  async confirmar(uma: unknown, outra: unknown, telefone: Telefone, codigo: string): Promise<PassoDaRecuperacao> {
    const achada = await this.#achar(uma, outra);
    if (achada === null) return { estado: "recusada", motivo: "metades" };
    const { r, ponto } = achada;
    // Repetir um código que já serviu, por a resposta se ter perdido, diz em que ponto está.
    if (ponto.troca !== null && ponto.troca.estado !== "pedida" && ponto.troca.estado !== "expirada") return this.avancar(uma, outra, telefone);
    const desfecho = await this.#troca.verificar(pedidoDaRecuperacao(r.recoveryId), r.tenantId, telefone, codigo);
    if (desfecho.estado !== "pendente") return { estado: "recusada", motivo: "codigo" };
    return { estado: "pendente", prazo: await this.#espera(r, ponto, desfecho.prazo) };
  }

  async #achar(uma: unknown, outra: unknown): Promise<{ readonly r: Recuperacao; readonly ponto: PontoDaRecuperacao } | null> {
    const [a, b] = [resumoDaMetade(uma), resumoDaMetade(outra)];
    const r = a === null || b === null ? null : await this.#repositorio.procurar(a, b);
    const ponto = r === null ? null : await this.#repositorio.ler(r);
    return r === null || ponto === null ? null : { r, ponto };
  }

  async #ficouFeita(r: Recuperacao): Promise<PassoDaRecuperacao> {
    await this.#repositorio.feita(r, this.#relogio());
    return { estado: "feita" };
  }

  /** Quando a troca se pode fazer, ou `null` se o aviso ainda não saiu. Tenta mandá-lo, e guarda o pedido até lá. */
  async #espera(r: Recuperacao, ponto: PontoDaRecuperacao, prazoDaTroca: Date): Promise<Date | null> {
    let avisadoEm = ponto.avisadoEm;
    // Primeiro o prazo do pedido: se o aviso falhar, ou o processo cair, as metades continuam a servir para o tentar outra vez.
    await this.#prolongar(r, ponto, prazoDaTroca);
    if (avisadoEm === null && (await this.#avisar(r))) avisadoEm = await this.#repositorio.avisado(r, this.#relogio());
    if (avisadoEm === null) return null;
    const prazo = new Date(Math.max(prazoDaTroca.getTime(), avisadoEm.getTime() + ESPERA_DA_TROCA_MS));
    await this.#prolongar(r, ponto, prazo);
    return prazo;
  }

  async #prolongar(r: Recuperacao, ponto: PontoDaRecuperacao, prazo: Date): Promise<void> {
    const ate = new Date(prazo.getTime() + FOLGA_DA_RECUPERACAO_MS);
    if (ate.getTime() > ponto.expiraEm.getTime()) await this.#repositorio.prolongar(r, ate);
  }
}

// ------------------------------------------------------------------ na base

const PEDIDOS = "platform.owner_recovery";

export const SQL_PROCURAR_RECUPERACAO = `
  SELECT recovery_id::text AS recovery_id, tenant_id::text AS tenant_id FROM platform.dono_recuperacao_procurar($1, $2)`;

export const SQL_LER_RECUPERACAO = `
  SELECT p.avisado_em, p.expira_em, t.estado, t.prazo
    FROM ${PEDIDOS} p
    LEFT JOIN LATERAL (SELECT c.estado, c.prazo FROM platform.owner_phone_changes c
                        WHERE c.tenant_id = p.tenant_id AND c.pedido = $3
                        ORDER BY c.criado_at DESC, c.change_id LIMIT 1) t ON true
   WHERE p.tenant_id = $1 AND p.recovery_id = $2`;

export const SQL_AVISADO = `
  UPDATE ${PEDIDOS} SET avisado_em = coalesce(avisado_em, $3)
   WHERE tenant_id = $1 AND recovery_id = $2 AND estado = 'confirmada' RETURNING avisado_em`;

export const SQL_PROLONGAR_RECUPERACAO = `
  UPDATE ${PEDIDOS} SET expira_em = greatest(expira_em, $3) WHERE tenant_id = $1 AND recovery_id = $2 AND estado = 'confirmada'`;

export const SQL_RECUPERACAO_FEITA = `
  UPDATE ${PEDIDOS} SET estado = 'feita', decidido_at = $3 WHERE tenant_id = $1 AND recovery_id = $2 AND estado = 'confirmada'`;

type Linha = Readonly<Record<string, unknown>>;

async function primeira(bd: { query(sql: string, parametros: readonly unknown[]): Promise<unknown> }, sql: string, p: readonly unknown[]): Promise<Linha | undefined> {
  return ((await bd.query(sql, p)) as { readonly rows?: readonly Linha[] }).rows?.[0];
}

const instante = (v: unknown): Date => (v instanceof Date ? v : new Date(String(v)));

/** O `RepositorioDaRecuperacao` como `kamba_identity`. A procura não tem loja no contexto; tudo o resto tem. */
export function recuperacoesNaBase(pool: PoolDeIdentidade): RepositorioDaRecuperacao {
  const naLoja = <T>(r: Recuperacao, trabalho: (tx: ClienteSql) => Promise<T>): Promise<T> =>
    numaLigacao(pool, (ligacao) => comTenant(ligacao, r.tenantId, trabalho));
  return {
    procurar: (uma, outra) =>
      numaLigacao(pool, async (ligacao) => {
        const l = await primeira(ligacao, SQL_PROCURAR_RECUPERACAO, [uma, outra]);
        return l === undefined ? null : { recoveryId: String(l["recovery_id"]), tenantId: String(l["tenant_id"]) };
      }),
    ler: (r) =>
      naLoja(r, async (tx) => {
        const l = await primeira(tx, SQL_LER_RECUPERACAO, [r.tenantId, r.recoveryId, pedidoDaRecuperacao(r.recoveryId)]);
        if (l === undefined) return null;
        return {
          avisadoEm: l["avisado_em"] === null ? null : instante(l["avisado_em"]),
          expiraEm: instante(l["expira_em"]),
          troca: l["estado"] === null ? null : { estado: String(l["estado"]) as EstadoDaTroca, prazo: instante(l["prazo"]) },
        };
      }),
    avisado: (r, em) =>
      naLoja(r, async (tx) => {
        const l = await primeira(tx, SQL_AVISADO, [r.tenantId, r.recoveryId, em]);
        return l === undefined ? null : instante(l["avisado_em"]);
      }),
    prolongar: (r, ate) => naLoja(r, async (tx) => void (await tx.query(SQL_PROLONGAR_RECUPERACAO, [r.tenantId, r.recoveryId, ate]))),
    feita: (r, em) => naLoja(r, async (tx) => void (await tx.query(SQL_RECUPERACAO_FEITA, [r.tenantId, r.recoveryId, em]))),
  };
}
