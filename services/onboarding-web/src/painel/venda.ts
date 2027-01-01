/**
 * Retirar um produto da venda, e voltar a pô-lo (KAM-643).
 *
 *     POST  /painel/produtos/:id/venda   `{a_venda: bool}`, com `Idempotency-Key`
 *
 * Só num produto à venda ou que o dono retirou. Um que nunca esteve à venda publica-se pelo ficheiro, como sempre.
 */

import type { Actor, Oferta, Resposta } from "./comercio.ts";
import type { Guardada } from "./idempotencia.ts";
import { escapar } from "./pagina.ts";
import { guiaoDaSeccao } from "./seccao.ts";

export interface VendaDoPainel {
  /** Com `falta`, o produto ficou retirado: não tem categoria, ou o nome, o tipo de produto ou a loja não o deixam voltar. */
  mudarAVenda(tenantId: string, a: Actor, sku: string, aVenda: boolean): Promise<Resposta<{ readonly estado: string; readonly falta?: "categoria" | "aprovacao" }>>;
}

/** *Proposta*, todos. */
const TEXTOS: Readonly<Record<string, string>> = {
  corpo: "Não foi possível ler o pedido. Recarregue a página.",
  nao_encontrado: "Este produto já não existe.",
  sessao: "A sessão terminou. Entre outra vez.",
  indisponivel: "Não foi possível mudar o produto. Tente outra vez daqui a pouco.",
  recusado: "Não se pode fazer isto com este produto. Recarregue a página para ver como está.",
  categoria: "O produto continua retirado, porque não tem categoria. Escreva-a num ficheiro CSV, com o código do produto, carregue-o em «Importar produtos por CSV» e volte a esta página.",
  aprovacao: "O produto continua retirado: ainda falta aprovar alguma coisa para voltar à venda. Recarregue a página para ver o que falta.",
};

export const recusaDaVenda = (estado: number, erro: string): Guardada => ({
  estado, corpo: { erro, texto: TEXTOS[erro] }, guardar: false,
});

export const lerMudancaDaVenda = (corpo: Readonly<Record<string, unknown>> | null): { readonly aVenda: boolean } | string =>
  typeof corpo?.["a_venda"] === "boolean" ? { aVenda: corpo["a_venda"] } : "corpo";

export function respostaDaVenda(r: Resposta<{ readonly estado: string; readonly falta?: "categoria" | "aprovacao" }>): Guardada {
  if (r.tipo === "ok") return r.valor.falta !== undefined ? recusaDaVenda(422, r.valor.falta) : { estado: 200, corpo: {} };
  if (r.tipo !== "erro") return recusaDaVenda(503, "indisponivel");
  if (r.erro === "NOT_FOUND") return recusaDaVenda(404, "nao_encontrado");
  return r.erro === "VALIDATION_ERROR" ? recusaDaVenda(422, "recusado") : recusaDaVenda(503, "indisponivel");
}

/** O que o dono lê na página. Vazia num produto que nunca esteve à venda. */
export function seccaoDaVenda(o: Oferta): string {
  if (o.estado !== "publicado" && o.estado !== "pausado") return "";
  const fora = o.estado === "pausado";
  const combinacoes = o.comVariantes === true ? " As cores e os tamanhos dele vão juntos." : "";
  return `<form class="venda cartao" data-sku="${escapar(o.sku)}" data-por="${fora ? "sim" : "nao"}"><h2>${fora ? "Voltar a pôr à venda" : "Retirar da venda"}</h2>
<p>${fora
    ? "Os clientes voltam a encontrar este produto, com o preço e o stock que estão nesta página."
    : "Os clientes deixam de encontrar este produto e de o poder encomendar. As encomendas já feitas continuam, e o preço e o stock ficam guardados. Pode voltar a pô-lo à venda quando quiser."}${combinacoes}</p>
<button type="submit">${fora ? "Voltar a pôr à venda" : "Retirar da venda"}</button> <span class="saida" role="status"></span></form>`;
}

export const GUIAO_DA_VENDA = guiaoDaSeccao("venda", ["a_venda: f.dataset.por === 'sim'"]);
