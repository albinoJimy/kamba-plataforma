/**
 * A montagem dos ensaios do `pay`: a base falsa, o servidor ProxyPay falso do
 * KAM-056 e uma loja com conta, tecto e encomenda.
 *
 * O servidor é o do `core-ts` (`pagamentos.proxypay.servidor.ts`) e não uma
 * cópia: as formas que ele imita são as hipóteses que o `verify.ts` lista, e duas
 * cópias divergiam. Escuta em `127.0.0.1`; as chaves são literais de ensaio.
 */

import * as pagamentos from "@kamba/core-ts/pagamentos";

import { ServidorProxyPay } from "../../../packages/core-ts/tests/pagamentos.proxypay.servidor.ts";
import type { DependenciasDaEmissao } from "../src/emissao.ts";
import { BaseFalsa } from "./base_falsa.ts";

const { proxypay } = pagamentos;

export const TENANT = "11111111-1111-4111-8111-111111111111";
export const CONTA = "22222222-2222-4222-8222-222222222222";
export const ENCOMENDA = "33333333-3333-4333-8333-333333333333";
/** A conta `manual` da loja (KAM-318). */
export const CONTA_MANUAL = "44444444-4444-4444-8444-444444444444";
export const REF_DA_CHAVE = "proxypay_api_key";
export const CHAVE = "chave-de-ensaio-kam-278";
/** O *token* do caminho: so a forma, sem entropia de segredo. */
export const TOKEN = "t".repeat(43);
/** O instante fixo dos ensaios. */
export const AGORA = Date.UTC(2026, 11, 2, 10, 0, 0);

export type Montagem = {
  readonly base: BaseFalsa;
  readonly servidor: ServidorProxyPay;
  readonly rps: pagamentos.proxypay.ProxyPayRps;
  readonly emissao: DependenciasDaEmissao;
  fechar(): Promise<void>;
};

export async function montar(
  opcoes: {
    tecto?: bigint | null;
    estadoDaConta?: string;
    confirmacaoDono?: string;
    /** O meio que o cliente escolheu (KAM-400). */
    meio?: string;
    /** Sem a conta do facilitador (KAM-318). */
    semProxyPay?: boolean;
    /** Com a conta `manual`, e o `manual_max_minor` que a `ten_tecto` devolve. */
    manual?: { estado?: string; max?: bigint | null; vazia?: boolean };
    /** O `prazo_reserva_min` da encomenda (KAM-398), e quando ela nasceu. */
    prazo?: number;
    criadaEm?: number;
  } = {},
): Promise<Montagem> {
  const servidor = new ServidorProxyPay();
  await servidor.iniciar();
  servidor.conta(CHAVE);
  const base = new BaseFalsa();
  base.estado.encomendas.set(ENCOMENDA, {
    tenant_id: TENANT,
    total_minor: 150_000n,
    confirmacao_dono: opcoes.confirmacaoDono ?? "nao_aplicavel",
    numero_publico: "K-0001",
    meio_pagamento: opcoes.meio ?? null,
    cobravel_desde: new Date(opcoes.criadaEm ?? AGORA).toISOString(),
    prazo_reserva_min: opcoes.prazo ?? null,
  });
  if (!opcoes.semProxyPay) base.estado.contas.push({
    id: CONTA,
    tenant_id: TENANT,
    provider: proxypay.ID_PROXYPAY_RPS,
    credenciais_ref: REF_DA_CHAVE,
    entidade: "00123",
    pos_id: null,
    estado: opcoes.estadoDaConta ?? "teste_sandbox_ok",
  });
  if (opcoes.manual !== undefined) {
    base.estado.contas.push({
      id: CONTA_MANUAL,
      tenant_id: TENANT,
      provider: pagamentos.PROVIDER_MANUAL,
      credenciais_ref: "",
      entidade: null,
      pos_id: null,
      estado: opcoes.manual.estado ?? "ativo",
      com_instrucoes: !opcoes.manual.vazia,
    });
    base.estado.tectosManuais.set(TENANT, opcoes.manual.max === undefined ? 5_000_000n : opcoes.manual.max);
  }
  if (opcoes.tecto !== undefined) base.estado.tectos.set(TENANT, opcoes.tecto);
  else base.estado.tectos.set(TENANT, 10_000_000n);

  const chaves = async (ref: string): Promise<string> => {
    if (ref !== REF_DA_CHAVE) throw new Error("referencia de chave desconhecida");
    return CHAVE;
  };
  const transporte = proxypay.transporteFetch(5_000);
  const rps = new proxypay.ProxyPayRps({
    base: servidor.base,
    transporte,
    contas: { conta: async () => undefined },
    chaves,
    referencias: new proxypay.ReferenciasEmMemoria(),
    agora: () => AGORA,
  });
  const emissao: DependenciasDaEmissao = {
    transaccao: base.transaccao,
    adaptador: (conta, referencias) =>
      new proxypay.ProxyPayRps({
        base: servidor.base,
        transporte,
        contas: { conta: async (id) => (id === conta.segredos.accountId ? conta : undefined) },
        chaves,
        referencias,
        agora: () => AGORA,
      }),
    agora: () => AGORA,
  };
  return { base, servidor, rps, emissao, fechar: () => servidor.fechar() };
}
