/**
 * O dono tira um produto da venda no painel, e volta a pô-lo (KAM-643).
 *
 * Retirar é o `pausado` que o catálogo já tinha: a pesquisa, as listas e um carrinho novo deixam de o ver, e as
 * encomendas já feitas, o stock e o preço ficam como estavam. Com variantes, as combinações saem e voltam com ele.
 *
 * Voltar a pôr é uma publicação como outra: o nome lê-se outra vez se mudou entretanto, e quem decide é a base.
 */

import type { Registo } from "../adapters/registo_proprio/index.ts";
import { erro, ok, type Resultado } from "../port/index.ts";
import { auditarPreco } from "./auditoria.ts";
import { SQL_OFERTA_DO_PAINEL, SQL_RETIRAR_DA_VENDA } from "./consultas.ts";
import type { EstadoDaOferta } from "./contrato.ts";
import { emitirProdutoAlterado } from "./eventos.ts";
import { lerParaEscrita, publishProduct } from "./produtos.ts";

/** O estado em que o produto ficou. Com `falta`, continuou retirado: não tem categoria, ou o nome, o tipo de produto ou a loja não o deixam voltar. */
export interface DesfechoDaVenda {
  readonly estado: EstadoDaOferta;
  readonly falta?: "categoria" | "aprovacao";
}

export interface DependenciasDaVenda {
  readonly abrir: <T>(trabalho: (r: Registo) => Promise<T>) => Promise<T>;
  /** O screening do nome, fora de transacção: chama o classificador. */
  readonly publicavel: (sku: string, nome: string) => Promise<Resultado<boolean>>;
  readonly agora: () => Date;
}

export async function retirarDaVenda(r: Registo, sku: string): Promise<Resultado<DesfechoDaVenda>> {
  if (r.ctx.actor.kind !== "dono") return erro("VALIDATION_ERROR");
  const antes = await lerParaEscrita(r, sku);
  if (antes === null || antes.estado === "arquivado") return erro("NOT_FOUND");
  if (antes.estado === "pausado") return ok({ estado: "pausado" });
  // Um rascunho nunca esteve à venda, e uma combinação sai pela página do produto dela.
  if (antes.estado !== "publicado" || (antes.varianteDe ?? null) !== null) return erro("VALIDATION_ERROR");
  await r.repo.noTenant(SQL_RETIRAR_DA_VENDA, [sku]);
  await auditarPreco(r.emitir, r.ctx.tenantId, r.ctx.actor, sku, { estado: antes.estado }, { estado: "pausado" }, "painel_do_dono");
  await emitirProdutoAlterado(r.emitir, r.ctx.tenantId, sku, "pausado");
  return ok({ estado: "pausado" });
}

export async function voltarAPorAVenda(deps: DependenciasDaVenda, sku: string): Promise<Resultado<DesfechoDaVenda>> {
  const lida = await deps.abrir(async (r): Promise<Resultado<DesfechoDaVenda & { readonly nome: string; readonly lido: boolean }>> => {
    if (r.ctx.actor.kind !== "dono") return erro("VALIDATION_ERROR");
    const antes = await lerParaEscrita(r, sku);
    if (antes === null || antes.estado === "arquivado") return erro("NOT_FOUND");
    // Só o que o dono retirou: um rascunho pode não ter preço nem categoria conferidos.
    if (antes.estado === "rascunho") return erro("VALIDATION_ERROR");
    // Os publicados antes de a categoria ser obrigatória podem não a ter, e sem ela a base não publica.
    if (antes.estado === "pausado" && antes.categoria === null) return ok({ estado: "pausado", falta: "categoria", nome: antes.nome, lido: false });
    const nomePorAprovar = (await r.repo.noTenant(SQL_OFERTA_DO_PAINEL, [sku]))[0]?.["nome_por_aprovar"];
    return ok({ estado: antes.estado, nome: antes.nome, lido: nomePorAprovar == null });
  });
  if (lida.tipo !== "ok") return lida;
  if (lida.valor.estado === "publicado") return ok({ estado: "publicado" });
  if (lida.valor.falta !== undefined) return ok({ estado: "pausado", falta: lida.valor.falta });
  // Um nome já aprovado, talvez por uma pessoa, não volta ao classificador.
  const { nome, lido } = lida.valor;
  const visto = lido ? ok(true) : await deps.publicavel(sku, nome);
  if (visto.tipo !== "ok") return visto as Resultado<never>;
  if (!visto.valor) return ok({ estado: "pausado", falta: "aprovacao" });
  return deps.abrir(async (r): Promise<Resultado<DesfechoDaVenda>> => {
    const confirmacao = { actor: r.ctx.actor, em: deps.agora().toISOString() };
    const posto = await publishProduct(r, { sku, registoId: null }, confirmacao, { nomeEsperado: nome });
    if (posto.tipo === "ok") return ok({ estado: "publicado" });
    return posto.tipo === "erro" && posto.erro === "VALIDATION_ERROR" ? ok({ estado: "pausado", falta: "aprovacao" }) : posto as Resultado<never>;
  });
}
