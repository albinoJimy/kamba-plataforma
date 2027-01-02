/**
 * Os produtos que, sozinhos, custam mais do que a loja pode receber por encomenda (KAM-683).
 *
 * O cliente encontra-os e não os compra por aqui: o carrinho diz-lhe o valor máximo (KAM-682). Quem o pode resolver é o dono, e
 * sem isto não o sabia. Só se lê para o painel: a criação da encomenda continua a ser quem recusa.
 *
 * O valor é o do **melhor** meio que a loja tem activo: um produto que se paga por um deles vende-se. A taxa de entrega não
 * entra, porque depende da morada: um produto perto do valor ainda pode não caber com ela.
 */

import { leitor, meiosComConta, type MeioDePagamento } from "../meios/index.ts";
import { lojaSemDuasPessoas, maximoDeUmaPessoa, semPessoas } from "../meios/segunda_pessoa.ts";
import type { ListaDoPainel } from "../produtos/contrato.ts";
import { limitesPorPedido, pagaAoReceber } from "./tecto.ts";
import type { Encomendas } from "./transition.ts";

type Base = Pick<Encomendas, "ctx" | "repo" | "emitir">;

/** O que o dono tem de mudar para subir o valor. Uma loja nova tem o nível e o plano iguais: subir só um não muda nada. */
export type PorqueDoLimite = "confianca" | "plano" | "confianca_e_plano" | "segunda_pessoa";

export interface LimiteDaLoja {
  readonly maximoMinor: bigint;
  readonly porque: PorqueDoLimite;
}

/**
 * Até quanto vai a encomenda de um cliente desta loja. `null` se nenhum valor serve ou se não se sabe: uma loja com as
 * confirmações paradas não tem um problema de preços.
 *
 * `activos` são os meios que a loja oferece, ou `null` com a escolha desligada: aí cobra-se pelo facilitador, se a loja o tem.
 */
export async function limiteDaLoja(e: Base, activos: readonly MeioDePagamento[] | null, duasPessoas: boolean): Promise<LimiteDaLoja | null> {
  const limites = await limitesPorPedido(e);
  if (limites === null) return null;
  const lidos = activos ?? semPessoas(await meiosComConta(leitor(e), e.ctx.tenantId));
  // Sem meio nenhum, a loja ainda não recebe: o valor que se lhe diz é o de quem paga pela conta dela.
  const meios = lidos.length === 0 ? (["transferencia"] as const) : lidos;
  const { plano, confianca } = limites;
  const melhor = (deUma: bigint | null): LimiteDaLoja =>
    meios
      .map((meio): LimiteDaLoja => {
        const soOPlano = limites.aoReceberSoOPlano && pagaAoReceber(meio);
        const porque = soOPlano || plano < confianca ? "plano" : plano === confianca ? "confianca_e_plano" : "confianca";
        const maximoMinor = soOPlano || plano < confianca ? plano : confianca;
        return deUma !== null && deUma < maximoMinor && semPessoas([meio]).length === 0 ? { maximoMinor: deUma, porque } : { maximoMinor, porque };
      })
      .reduce((a, b) => (b.maximoMinor > a.maximoMinor ? b : a));
  const comDuas = melhor(null);
  if (!duasPessoas || !(await lojaSemDuasPessoas(e))) return comDuas.maximoMinor <= 0n ? null : comDuas;
  const comUma = melhor((await maximoDeUmaPessoa(e)) ?? 0n);
  if (comUma.maximoMinor <= 0n) return null;
  return comUma.maximoMinor < comDuas.maximoMinor ? { ...comUma, porque: "segunda_pessoa" } : comUma;
}

/**
 * Os produtos da loja com um preço acima de `$2`. `todo` diz que nenhuma opção dele cabe.
 *
 * Um produto com combinações (KAM-389) conta uma vez, pelas dele, que são o que se compra. Um que o dono retirou da venda não
 * conta; um rascunho conta, porque é antes de o pôr à venda que o dono precisa de o saber.
 */
export const SQL_PRODUTOS_ACIMA = `
  SELECT coalesce(p.sku, o.sku) AS sku, min(o.preco_minor) > $2::bigint AS todo
    FROM platform.offer_terms o
    LEFT JOIN platform.offer_terms p
      ON p.tenant_id = o.tenant_id AND p.sku = o.variante_de AND p.deleted_at IS NULL
   WHERE o.tenant_id = $1 AND o.deleted_at IS NULL AND o.eixos IS NULL AND o.preco_minor IS NOT NULL
     AND o.estado IN ('rascunho', 'publicado')
     AND (o.variante_de IS NULL OR p.estado IN ('rascunho', 'publicado'))
   GROUP BY 1
  HAVING max(o.preco_minor) > $2::bigint
`;

/** O `sku` de cada produto acima do valor, e se é todo ou só em parte das opções. */
export async function produtosAcima(e: Pick<Encomendas, "repo">, maximoMinor: bigint): Promise<ReadonlyMap<string, "todo" | "parte">> {
  const linhas = await e.repo.noTenant(SQL_PRODUTOS_ACIMA, [maximoMinor.toString()]);
  return new Map(linhas.map((l) => [String(l["sku"]), l["todo"] === true ? "todo" : "parte"]));
}

/** A lista do painel com a marca em cada produto que passa o valor, e as contagens. Sem nenhum, a lista como veio. */
export function comOsQuePassam(lista: ListaDoPainel, limite: LimiteDaLoja, acima: ReadonlyMap<string, "todo" | "parte">): ListaDoPainel {
  if (acima.size === 0) return lista;
  const emParte = [...acima.values()].filter((x) => x === "parte").length;
  const itens = lista.itens.map((o) => {
    const acimaDoLimite = acima.get(o.sku);
    return acimaDoLimite === undefined ? o : { ...o, acimaDoLimite };
  });
  return { ...lista, itens, limite: { ...limite, produtos: acima.size - emParte, emParte } };
}
