/** Guardar, ler e largar o carrinho de um contacto, e fechá-lo com a encomenda (KAM-393). */

import { type Ambiente, type ClienteSql } from "../lembretes/contrato.ts";
import { desmarcar } from "../lembretes/fila.ts";
import type { Encomendas } from "../orders/index.ts";
import { type ComTenant, eUuid, erro, exigirCtx, ok } from "../port/index.ts";
import {
  SQL_ABRIR,
  SQL_CONTINUAR,
  SQL_ENCOMENDAR,
  SQL_FECHAR,
  SQL_JA_ENCOMENDADO,
  SQL_JA_LARGADO,
  SQL_LER_CARRINHO,
  SQL_TRANCAR_ABERTO,
} from "./consultas.ts";
import {
  lembreteDoCarrinhoLigado,
  LINHAS_DO_CARRINHO,
  type CarrinhoAGuardar,
  type CarrinhoGuardado,
  type LinhaGuardada,
  type OperacoesDosCarrinhos,
} from "./contrato.ts";
import { escolhas, lembrarCarrinho } from "./lembrete.ts";

const instante = (v: unknown): Date => (v instanceof Date ? v : new Date(String(v)));

function aceite(c: CarrinhoAGuardar): boolean {
  return (
    eUuid(c.contactId) &&
    (c.guardadoId === null || eUuid(c.guardadoId)) &&
    c.draftId.length >= 1 &&
    c.draftId.length <= 128 &&
    c.linhas.length >= 1 &&
    c.linhas.length <= LINHAS_DO_CARRINHO &&
    new Set(c.linhas.map((l) => l.sku)).size === c.linhas.length &&
    c.linhas.every((l) => l.sku.length >= 1 && Number.isInteger(l.qty) && l.qty >= 1) &&
    c.totalMinor >= 0n
  );
}

async function fechar(cliente: ClienteSql, tenantId: string, guardadoId: string, estado: string): Promise<void> {
  await cliente.query(SQL_FECHAR, [tenantId, guardadoId, estado]);
  await desmarcar(cliente, tenantId, "carrinho", guardadoId);
}

async function guardarUm(
  cliente: ClienteSql,
  tenantId: string,
  c: CarrinhoAGuardar,
  ambiente: Ambiente,
): Promise<string | null> {
  const aberto = (await cliente.query(SQL_TRANCAR_ABERTO, [tenantId, c.contactId])).rows[0];
  // Depois da tranca: a encomenda que o fechou já confirmou.
  if ((await cliente.query(SQL_JA_ENCOMENDADO, [tenantId, c.contactId, c.draftId])).rows.length > 0) return null;
  const e = await escolhas(cliente, tenantId, ambiente);
  const linhas = JSON.stringify(
    c.linhas.map((l) => ({ sku: l.sku, qty: l.qty, preco_minor: l.precoMinor?.toString() ?? null })),
  );
  const campos = [c.draftId, linhas, c.totalMinor.toString(), e.guardarDias];

  let gravado: Readonly<Record<string, unknown>> | undefined;
  if (aberto !== undefined) {
    const id = String(aberto["saved_cart_id"]);
    if (aberto["vencido"] !== true && (aberto["draft_id"] === c.draftId || id === c.guardadoId?.toLowerCase())) {
      gravado = (await cliente.query(SQL_CONTINUAR, [tenantId, id, ...campos])).rows[0];
    } else {
      await fechar(cliente, tenantId, id, aberto["vencido"] === true ? "expirado" : "substituido");
    }
  }
  gravado ??= (await cliente.query(SQL_ABRIR, [tenantId, c.contactId, ...campos])).rows[0];
  if (gravado === undefined) throw new Error("outro pedido abriu um carrinho para este contacto ao mesmo tempo");

  const guardadoId = String(gravado["saved_cart_id"]);
  if (lembreteDoCarrinhoLigado(ambiente)) {
    const { mexido_at: mexido, expira_at: expira } = gravado;
    await lembrarCarrinho(
      cliente,
      tenantId,
      { guardadoId, contactId: c.contactId, mexidoAt: instante(mexido), expiraAt: instante(expira) },
      e,
    );
  }
  return guardadoId;
}

function comoCarrinho(linhas: readonly Readonly<Record<string, unknown>>[]): CarrinhoGuardado | null {
  const primeira = linhas[0];
  if (primeira === undefined) return null;
  return {
    guardadoId: String(primeira["saved_cart_id"]),
    totalMinor: BigInt(String(primeira["total_minor"])),
    mexidoAt: instante(primeira["mexido_at"]).toISOString(),
    expiraAt: instante(primeira["expira_at"]).toISOString(),
    linhas: linhas.map(
      (l): LinhaGuardada => ({
        sku: String(l["sku"]),
        nome: String(l["nome"]),
        precoTipo: String(l["preco_tipo"]),
        qty: Number(l["qty"]),
        precoMinor: l["preco_minor"] === null ? null : BigInt(String(l["preco_minor"])),
      }),
    ),
  };
}

export function operacoesDosCarrinhos(comTenant: ComTenant, ambiente: Ambiente): OperacoesDosCarrinhos {
  return {
    async guardar(ctx, carrinho) {
      const { tenantId } = exigirCtx(ctx);
      if (!aceite(carrinho)) return erro("VALIDATION_ERROR");
      return ok({ guardadoId: await comTenant(tenantId, (cliente) => guardarUm(cliente, tenantId, carrinho, ambiente)) });
    },

    async ler(ctx, contactId) {
      const { tenantId } = exigirCtx(ctx);
      if (!eUuid(contactId)) return erro("VALIDATION_ERROR");
      const { rows } = await comTenant(tenantId, (cliente) => cliente.query(SQL_LER_CARRINHO, [tenantId, contactId]));
      return ok({ carrinho: comoCarrinho(rows) });
    },

    async largar(ctx, contactId, guardadoId) {
      const { tenantId } = exigirCtx(ctx);
      if (!eUuid(contactId) || (guardadoId !== null && !eUuid(guardadoId))) return erro("VALIDATION_ERROR");
      const largado = await comTenant(tenantId, async (cliente) => {
        const aberto = (await cliente.query(SQL_TRANCAR_ABERTO, [tenantId, contactId])).rows[0];
        const id = aberto === undefined ? null : String(aberto["saved_cart_id"]);
        if (id === null || (guardadoId !== null && id !== guardadoId.toLowerCase())) {
          if (guardadoId === null) return false;
          return (await cliente.query(SQL_JA_LARGADO, [tenantId, contactId, guardadoId])).rows.length > 0;
        }
        await fechar(cliente, tenantId, id, "largado");
        return true;
      });
      return ok({ largado });
    },
  };
}

/**
 * A encomenda nasceu deste rascunho: o carrinho fecha-se e o lembrete cala-se, **na
 * transacção que a escreveu**. Se isto falhar, a encomenda também não fica: um lembrete de
 * um carrinho já comprado é o que não pode acontecer.
 */
export async function fecharComAEncomenda(
  e: Encomendas,
  rascunho: { readonly contactId: string; readonly draftId: string },
  orderId: string,
): Promise<void> {
  const { tenantId } = e.ctx;
  const [fechado] = await e.repo.noTenant(SQL_ENCOMENDAR, [rascunho.contactId, rascunho.draftId, orderId]);
  if (fechado === undefined) return;
  // A fila recebe um cliente com o tenant em `$1`; o `noTenant` é quem o põe aqui.
  const cliente: ClienteSql = {
    query: async (sql, [, ...resto] = []) => ({ rows: await e.repo.noTenant(sql, resto) }),
  };
  await desmarcar(cliente, tenantId, "carrinho", String(fechado["saved_cart_id"]));
}
