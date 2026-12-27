/**
 * Os meios por onde o cliente pode pagar (KAM-400): quais estão activos, e a mudança de
 * um para outro enquanto a encomenda não está paga (`./mudanca.ts`).
 *
 * ```text
 * activo = a plataforma oferece-o (COM_MEIOS_DE_PAGAMENTO)
 *          E a loja não o desligou (definições pagamento.*)
 *          E a conta dele existe e pode cobrar
 * ```
 *
 * | Meio | A conta que pede |
 * |---|---|
 * | `transferencia` | a manual, com as instruções preenchidas |
 * | `multicaixa_express` | a do facilitador |
 * | `numerario_loja`, `numerario_entrega` | a manual |
 *
 * shortcut: o numerário pede a conta manual porque a cobrança do *ledger* tem de ter uma
 * (`account_id` é obrigatório); uma loja só com numerário declara-a na mesma. Revê-se no
 * KAM-401, que trata a encomenda em numerário.
 *
 * O numerário na entrega só se oferece a quem pediu entrega. Uma conta do facilitador
 * `suspenso` tira também os da manual: a suspensão não se contorna, que é a regra do
 * serviço de pagamentos (`services/pay/src/emissao.ts`).
 */

import {
  type Definicao,
  lerDefinicoes,
  PAGAMENTO_MULTICAIXA_EXPRESS,
  PAGAMENTO_NUMERARIO_ENTREGA,
  PAGAMENTO_NUMERARIO_LOJA,
  PAGAMENTO_TRANSFERENCIA,
} from "@kamba/core-ts/definicoes";
import { ESTADOS_QUE_OCUPAM, PROVIDER_MANUAL, proxypay } from "@kamba/core-ts/pagamentos";

import type { ClienteSql, Erro } from "../port/index.ts";
import type { Encomendas } from "../orders/transition.ts";
import { faltaSegundaPessoa, semPessoas } from "./segunda_pessoa.ts";

/** Os quatro, pela ordem em que o cliente os vê (dicionário, KAM-400). */
export const MEIOS_DE_PAGAMENTO = [
  "transferencia",
  "multicaixa_express",
  "numerario_loja",
  "numerario_entrega",
] as const;
export type MeioDePagamento = (typeof MEIOS_DE_PAGAMENTO)[number];

/** Porque é que um meio não serve. Lista **fechada**. */
export const MOTIVOS_DO_MEIO = ["meio_inactivo", "loja_sem_meios", "pagamento_em_curso", "por_aceitar"] as const;
export type MotivoDoMeio = (typeof MOTIVOS_DO_MEIO)[number];

/** O que falta, com os meios que o cliente pode escolher agora. */
export interface FaltaDoMeio {
  readonly motivo: MotivoDoMeio;
  readonly meios: readonly MeioDePagamento[];
}

export interface ErroDoMeio {
  readonly tipo: "erro";
  readonly erro: Extract<Erro, "VALIDATION_ERROR">;
  readonly meio: FaltaDoMeio;
}

export function recusaDoMeio(motivo: MotivoDoMeio, meios: readonly MeioDePagamento[] = []): ErroDoMeio {
  return { tipo: "erro", erro: "VALIDATION_ERROR", meio: { motivo, meios } };
}

export function eMeio(valor: unknown): valor is MeioDePagamento {
  return (MEIOS_DE_PAGAMENTO as readonly unknown[]).includes(valor);
}

/** A definição da loja que liga cada um. */
const DEFINICAO_DO_MEIO: Readonly<Record<MeioDePagamento, Definicao>> = {
  transferencia: PAGAMENTO_TRANSFERENCIA,
  multicaixa_express: PAGAMENTO_MULTICAIXA_EXPRESS,
  numerario_loja: PAGAMENTO_NUMERARIO_LOJA,
  numerario_entrega: PAGAMENTO_NUMERARIO_ENTREGA,
};

/** O meio que uma definição liga, ou `undefined` se ela é de outra coisa. */
export function meioDaDefinicao(chave: string): MeioDePagamento | undefined {
  return MEIOS_DE_PAGAMENTO.find((m) => DEFINICAO_DO_MEIO[m].chave === chave);
}

/**
 * Os meios que a plataforma oferece, da `COM_MEIOS_DE_PAGAMENTO`: uma lista separada por
 * vírgulas. **Vazia, a escolha não existe**, e a encomenda cobra-se como antes. É uma
 * lista e não um interruptor para que se possa ligar um meio sem os outros: o numerário
 * espera pelo KAM-401. Um nome que não existe pára o arranque.
 */
export const VARIAVEL_DOS_MEIOS = "COM_MEIOS_DE_PAGAMENTO";

export function meiosOferecidos(ambiente: Readonly<Record<string, string | undefined>>): readonly MeioDePagamento[] {
  const pedidos = (ambiente[VARIAVEL_DOS_MEIOS] ?? "").split(",").map((m) => m.trim()).filter((m) => m !== "");
  const estranho = pedidos.find((m) => !eMeio(m));
  if (estranho !== undefined) throw new Error(`${VARIAVEL_DOS_MEIOS}: meio de pagamento desconhecido`);
  return MEIOS_DE_PAGAMENTO.filter((m) => pedidos.includes(m));
}

/** As contas da loja que interessam aos meios. `$2` são os estados que podem cobrar. */
export const SQL_CONTAS_DOS_MEIOS = `
  SELECT provider, estado,
         (coalesce(btrim(manual_instrucoes), '') <> '' OR iban IS NOT NULL) AS com_instrucoes
    FROM platform.payment_accounts
   WHERE tenant_id = $1 AND (estado = ANY($2::text[]) OR estado = 'suspenso')
`;

/** Os meios cuja conta existe e pode cobrar. Só as contas: nem a plataforma nem as definições. */
export async function meiosComConta(cliente: ClienteSql, tenantId: string): Promise<readonly MeioDePagamento[]> {
  const { rows } = await cliente.query(SQL_CONTAS_DOS_MEIOS, [tenantId, [...ESTADOS_QUE_OCUPAM]]);
  const doFacilitador = rows.filter((c) => c["provider"] === proxypay.ID_PROXYPAY_RPS);
  const express = doFacilitador.some((c) => c["estado"] !== "suspenso");
  if (!express && doFacilitador.length > 0) return [];
  const manual = rows.find((c) => c["provider"] === PROVIDER_MANUAL && c["estado"] !== "suspenso");
  return MEIOS_DE_PAGAMENTO.filter((m) => {
    if (m === "multicaixa_express") return express;
    if (m === "transferencia") return manual?.["com_instrucoes"] === true;
    return manual !== undefined;
  });
}

/**
 * O repo-base como o cliente que as duas leituras pedem. O `emitir` não serve: só deixa
 * passar chamadas de função, e estas são leituras de tabela, com o filtro de tenant no `$1`.
 */
export function leitor(e: Pick<Encomendas, "repo">): ClienteSql {
  return { query: async (sql, valores = []) => ({ rows: [...(await e.repo.noTenant(sql, valores.slice(1)))] }) };
}

/** Os meios que este cliente pode escolher agora, pela ordem do `MEIOS_DE_PAGAMENTO`. */
export async function meiosActivos(
  e: Pick<Encomendas, "ctx" | "repo">,
  oferecidos: readonly MeioDePagamento[],
  entregaModo: string,
): Promise<readonly MeioDePagamento[]> {
  const possiveis = oferecidos.filter((m) => m !== "numerario_entrega" || entregaModo === "entrega");
  if (possiveis.length === 0) return [];
  const { tenantId } = e.ctx;
  const cliente = leitor(e);
  const comConta = await meiosComConta(cliente, tenantId);
  const candidatos = possiveis.filter((m) => comConta.includes(m));
  if (candidatos.length === 0) return [];
  const lidas = await lerDefinicoes(cliente, tenantId, candidatos.map((m) => DEFINICAO_DO_MEIO[m]));
  return candidatos.filter((_, i) => lidas[i]?.valor === true);
}

/**
 * O meio que o cliente escolheu ainda serve? `null` se serve; senão, a recusa com os que
 * servem. Com a escolha desligada a meio de uma compra (`oferecidos` vazio) recusa sem
 * nenhum, e quem fala com o cliente propõe outra vez, já sem a pergunta.
 */
export async function conferirMeio(
  e: Pick<Encomendas, "ctx" | "repo">,
  oferecidos: readonly MeioDePagamento[],
  entregaModo: string,
  meio: MeioDePagamento,
): Promise<ErroDoMeio | null> {
  const activos = await meiosActivos(e, oferecidos, entregaModo);
  if (activos.includes(meio)) return null;
  return recusaDoMeio(activos.length === 0 ? "loja_sem_meios" : "meio_inactivo", activos);
}

/** Sem quem confirme (KAM-433): os meios que sobram, ou a recusa se não sobra nenhum. */
export type SemQuemConfirme = readonly MeioDePagamento[] | "sem_quem_confirme";

/**
 * Os meios que uma compra pode usar, quando a regra das duas pessoas conta (`./segunda_pessoa.ts`).
 *
 * `escolha` são os que se ofereciam ao cliente, ou `null` se ninguém pergunta: aí a cobrança vai
 * pela conta do facilitador quando a loja a tem, e só sem ela pela manual. Uma loja sem meio
 * nenhum não é este caso, e segue como antes.
 */
export async function meiosComQuemConfirme(
  e: Pick<Encomendas, "ctx" | "repo" | "emitir">,
  contactId: string,
  totalMinor: bigint,
  escolha: readonly MeioDePagamento[] | null,
): Promise<SemQuemConfirme> {
  if (escolha?.length === 0 || !(await faltaSegundaPessoa(e, contactId, totalMinor))) return escolha ?? [];
  const havia = escolha ?? (await meiosComConta(leitor(e), e.ctx.tenantId));
  const restam = semPessoas(havia);
  if (havia.length > 0 && restam.length === 0) return "sem_quem_confirme";
  return escolha === null ? [] : restam;
}

export { BANDEIRA_DA_SEGUNDA_PESSOA } from "./segunda_pessoa.ts";
export { mudarMeio, type MeioDaEncomenda, type PedidoDeMudanca } from "./mudanca.ts";
