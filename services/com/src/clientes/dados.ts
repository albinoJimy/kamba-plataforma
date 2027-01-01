/**
 * O que falta perguntar, guardar, apagar e ler dos dados do cliente (KAM-394).
 *
 * Duas ligações, porque são dois papéis: o `kamba_app` lê as definições da loja e que campos
 * já há, e o `kamba_identity` escreve e abre a cifra. Nenhum erro e nenhum registo daqui leva
 * um valor.
 */

import { lerDefinicoes } from "@kamba/core-ts/definicoes";
import {
  ContactoApagadoError,
  ContactoDesconhecidoError,
  DekDestruidaError,
  type ClienteDeIdentidade,
  type Identidade,
} from "@kamba/core-ts/identity";
import { comTenant } from "@kamba/core-ts/tenant_guard";

import type { Encomendas } from "../orders/index.ts";
import { mascarar } from "../orders/contacto.ts";
import type { PoolDaIdentidade } from "../orders/contacto_identidade.ts";
import { type ComTenant, eUuid, erro, exigirCtx, ok } from "../port/index.ts";
import {
  CAMPOS,
  CAMPOS_QUE_SE_SALTAM,
  CIFRA_DO_CAMPO,
  DEFINICAO_DO_CAMPO,
  MINUTOS_DAS_OBSERVACOES,
  normalizar,
  type Campo,
  type DadosDoCliente,
  type NumeroDeixado,
  type OperacoesDosClientes,
} from "./contrato.ts";

/** Os campos que já há. As observações só valem para a encomenda que vem logo a seguir. */
export const SQL_CAMPOS_DADOS = `
  SELECT campo FROM platform.contact_details
   WHERE tenant_id = $1 AND contact_id = $2::uuid AND order_id IS NULL
     AND (campo <> 'observacoes' OR mudado_at > now() - make_interval(mins => $3))
`;

export const SQL_GUARDAR = `
  INSERT INTO platform.contact_details (tenant_id, contact_id, campo, estado, valor_enc, dek_id)
  VALUES ($1, $2::uuid, $3, $4, $5, $6::uuid)
  ON CONFLICT (tenant_id, contact_id, campo) WHERE order_id IS NULL
  DO UPDATE SET estado = EXCLUDED.estado, valor_enc = EXCLUDED.valor_enc, dek_id = EXCLUDED.dek_id, mudado_at = now()
`;

export const SQL_LARGAR_OBSERVACOES = `
  DELETE FROM platform.contact_details
   WHERE tenant_id = $1 AND contact_id = $2::uuid AND campo = 'observacoes' AND order_id IS NULL
`;

export const SQL_LER = `
  SELECT campo, valor_enc, dek_id FROM platform.contact_details
   WHERE tenant_id = $1 AND contact_id = $2::uuid AND estado = 'dado'
     AND (CASE WHEN campo = 'observacoes' THEN order_id = $3::uuid ELSE order_id IS NULL END)
`;

/** A encomenda fica com as observações que o cliente acabou de escrever. O `$1` é o tenant. */
export const SQL_PRENDER_OBSERVACOES = `
  UPDATE platform.contact_details SET order_id = $3::uuid
   WHERE tenant_id = $1 AND contact_id = $2::uuid AND campo = 'observacoes' AND order_id IS NULL
     AND mudado_at > now() - make_interval(mins => $4)
     AND NOT EXISTS (SELECT 1 FROM platform.contact_details d WHERE d.tenant_id = $1 AND d.order_id = $3::uuid)
  RETURNING campo
`;

/**
 * De que encomendas há observações escritas (KAM-637). Só diz que há: o texto não se lê nem se abre
 * aqui, e por isso não fica linha no `audit_log`. Corre no `kamba_identity`, porque o `kamba_app`
 * não lê o `estado` e não distingue quem escreveu de quem saltou a pergunta.
 */
export const SQL_COM_OBSERVACAO = `
  SELECT order_id FROM platform.contact_details
   WHERE tenant_id = $1 AND order_id = ANY($2::uuid[]) AND campo = 'observacoes' AND estado = 'dado'
`;

/** O cofre: o *pool* do `kamba_identity` e o módulo que cifra. */
export interface CofreDosClientes {
  readonly pool: PoolDaIdentidade;
  readonly identidade: Pick<Identidade, "comSelo" | "comAbertura">;
}

async function comLigacao<T>(cofre: CofreDosClientes, trabalho: (l: ClienteDeIdentidade) => Promise<T>): Promise<T> {
  const ligacao = await cofre.pool.connect();
  try {
    return await trabalho(ligacao);
  } finally {
    ligacao.release();
  }
}

const semContacto = (e: unknown): boolean => e instanceof ContactoApagadoError || e instanceof ContactoDesconhecidoError;

export function operacoesDosClientes(comTenant: ComTenant, cofre: CofreDosClientes | null): OperacoesDosClientes {
  return {
    async falta(ctx, contactId) {
      const { tenantId } = exigirCtx(ctx);
      if (!eUuid(contactId)) return erro("VALIDATION_ERROR");
      // Sem o cofre não se guardava a resposta: não se faz a pergunta.
      if (cofre === null) return erro("UPSTREAM_DOWN");
      return ok(
        await comTenant(tenantId, async (cliente) => {
          const definicoes = Object.values(DEFINICAO_DO_CAMPO);
          const lidas = await lerDefinicoes(cliente, tenantId, definicoes);
          const ligadas = new Set(lidas.filter((d) => d.valor === true).map((d) => d.chave));
          const { rows } = await cliente.query(SQL_CAMPOS_DADOS, [tenantId, contactId, MINUTOS_DAS_OBSERVACOES]);
          const dados = new Set(rows.map((l) => l["campo"]));
          const pede = (campo: Campo): boolean => {
            const definicao = DEFINICAO_DO_CAMPO[campo];
            return definicao === undefined || ligadas.has(definicao.chave);
          };
          return { falta: CAMPOS.filter((c) => pede(c) && !dados.has(c)) };
        }),
      );
    },

    async guardar(ctx, contactId, campo, resposta) {
      const { tenantId } = exigirCtx(ctx);
      if (
        !eUuid(contactId) ||
        (resposta.tipo === "whatsapp" && campo !== "numero") ||
        (resposta.tipo === "saltado" && !CAMPOS_QUE_SE_SALTAM.includes(campo))
      ) {
        return erro("VALIDATION_ERROR");
      }
      const valor = resposta.tipo === "dado" ? normalizar(campo, resposta.valor) : null;
      if (resposta.tipo === "dado" && valor === null) return ok({ guardado: false });
      if (cofre === null) return erro("UPSTREAM_DOWN");
      try {
        await comLigacao(cofre, (ligacao) =>
          cofre.identidade.comSelo(ligacao, tenantId, contactId, async (s) => {
            const selado = valor === null ? null : await s.selar(CIFRA_DO_CAMPO[campo], valor);
            await ligacao.query(SQL_GUARDAR, [
              tenantId, s.contactId, campo, resposta.tipo, selado?.cifra ?? null, selado?.dekId ?? null,
            ]);
          }),
        );
      } catch (e) {
        if (semContacto(e)) return erro("NOT_FOUND");
        throw e;
      }
      return ok({ guardado: true });
    },

    async largarObservacoes(ctx, contactId) {
      const { tenantId } = exigirCtx(ctx);
      if (!eUuid(contactId)) return erro("VALIDATION_ERROR");
      if (cofre === null) return erro("UPSTREAM_DOWN");
      try {
        const apagados = await comLigacao(cofre, (ligacao) =>
          cofre.identidade.comSelo(ligacao, tenantId, contactId, async (s) => {
            const { rowCount } = await ligacao.query(SQL_LARGAR_OBSERVACOES, [tenantId, s.contactId]);
            return rowCount ?? 0;
          }),
        );
        return ok({ apagados });
      } catch (e) {
        // Um contacto apagado já não tem dados: o que se pediu está feito.
        if (semContacto(e)) return ok({ apagados: 0 });
        throw e;
      }
    },
  };
}

/** Das encomendas pedidas, as que têm uma observação do cliente (KAM-637). */
export type EncomendasComObservacao = (tenantId: string, orderIds: readonly string[]) => Promise<ReadonlySet<string>>;

export function encomendasComObservacao(cofre: Pick<CofreDosClientes, "pool">): EncomendasComObservacao {
  return async (tenantId, orderIds) => {
    if (orderIds.length === 0) return new Set();
    const ligacao = await cofre.pool.connect();
    try {
      const { rows } = await comTenant(ligacao, tenantId, () => ligacao.query(SQL_COM_OBSERVACAO, [tenantId, orderIds]));
      return new Set(rows.map((l) => String(l["order_id"])));
    } finally {
      ligacao.release();
    }
  };
}

/** Quem abre os dados de um cliente para o dono da encomenda os ver. */
export interface LeitorDosDados {
  /**
   * O `auditar` corre antes da decifra, na mesma transacção, com os campos que se vão mostrar e o
   * número que vai sair inteiro. Sem `ver`, ou se o cliente não o deixou, sai tudo mascarado.
   */
  dados(
    tenantId: string,
    contactId: string,
    orderId: string,
    auditar: (cliente: ClienteDeIdentidade, campos: readonly string[], inteiro: NumeroDeixado | null) => Promise<void>,
    ver?: NumeroDeixado | null,
  ): Promise<DadosDoCliente | null>;
}

export function leitorDosDados(cofre: CofreDosClientes): LeitorDosDados {
  return {
    async dados(tenantId, contactId, orderId, auditar, ver = null) {
      try {
        return await comLigacao(cofre, (ligacao) =>
          cofre.identidade.comAbertura(ligacao, tenantId, contactId, async (a) => {
            const { rows } = await ligacao.query(SQL_LER, [tenantId, a.contactId, orderId]);
            if (rows.length === 0) return null;
            const campos = rows.map((l) => String(l["campo"]) as Campo);
            const inteiro = ver !== null && campos.includes(ver) ? ver : null;
            await auditar(ligacao, CAMPOS.filter((c) => campos.includes(c)), inteiro);
            const lidos = new Map<Campo, string>();
            for (const l of rows) {
              const campo = String(l["campo"]) as Campo;
              lidos.set(campo, await a.abrir(CIFRA_DO_CAMPO[campo], { cifra: l["valor_enc"], dekId: l["dek_id"] }));
            }
            const mascarado = (campo: Campo): string | null => {
              const numero = lidos.get(campo);
              return numero === undefined ? null : mascarar(numero);
            };
            const numero = inteiro === null ? undefined : lidos.get(inteiro);
            return {
              nome: lidos.get("nome") ?? null,
              outroNumeroMascarado: mascarado("numero"),
              segundoContactoMascarado: mascarado("segundo_contacto"),
              nif: lidos.get("nif") ?? null,
              email: lidos.get("email") ?? null,
              observacoes: lidos.get("observacoes") ?? null,
              ...(inteiro === null || numero === undefined ? {} : { numeroInteiro: { campo: inteiro, numero } }),
            };
          }),
        );
      } catch (e) {
        if (semContacto(e) || e instanceof DekDestruidaError) return null;
        throw e;
      }
    },
  };
}

/** As observações ficam da encomenda que nasceu, **na transacção que a escreveu**. */
export async function prenderObservacoes(
  e: Encomendas,
  rascunho: { readonly contactId: string },
  orderId: string,
): Promise<void> {
  await e.repo.noTenant(SQL_PRENDER_OBSERVACOES, [rascunho.contactId, orderId, MINUTOS_DAS_OBSERVACOES]);
}
