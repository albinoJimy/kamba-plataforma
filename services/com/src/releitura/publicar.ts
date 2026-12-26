/**
 * Põe à venda o que o dono já mandou pôr e que só faltava ler (KAM-500). Corre no fim de cada volta da releitura.
 *
 * Numa importação por ficheiro o dono confirma tudo de uma vez, e o classificador pode falhar a meio: o produto fica em
 * rascunho, ou sai da venda se mudou de nome. O painel não tem outro sítio onde o publicar. Quando a releitura o aprova,
 * publica-se com **a confirmação dessa importação**, a mesma que ela usaria.
 *
 * ## Qual é a importação
 *
 * A que estava a correr quando a leitura falhou: há uma de cada vez por loja, e fora dela só o WhatsApp passa por aqui.
 * Um produto do WhatsApp por publicar fica para o botão do dono, porque a quantidade que ele deu vai com esse toque; um
 * que já lá foi publicado, e que o ficheiro mudou de nome, volta por aqui. Não se publica o que esse ficheiro ou um mais
 * novo recusou nessa linha, nem o que foi proibido depois. Uma importação por acabar ainda pode mudar o preço: espera-se.
 *
 * Quem decide é a mesma operação do `/internal/publish-product`, com a política em vigor: a base aceita também uma
 * aprovação da política anterior.
 */

import { randomUUID } from "node:crypto";

import type { ClienteSql as ClienteDoLote, PoliticaCompilada } from "@kamba/core-ts/screening";

import { comRegisto } from "../adapters/registo_proprio/index.ts";
import type { ComTenant } from "../port/index.ts";
import { publishProduct } from "../produtos/index.ts";
import { operacaoDePublicar } from "../screening/index.ts";

/** As lojas onde pode haver alguma coisa. Atravessa lojas, e por isso corre pelo lote. */
export const SQL_LOJAS_COM_PEDIDOS = `
SELECT DISTINCT o.tenant_id::text AS tenant_id FROM platform.offer_terms o
WHERE o.estado = 'rascunho' AND o.deleted_at IS NULL
  AND EXISTS (SELECT 1 FROM platform.screening_decision d
               WHERE d.tenant_id = o.tenant_id AND d.sujeito_tipo = 'produto' AND d.sujeito_ref = o.sku AND 'classificador_indisponivel' = ANY (d.regras))`;

/** Os produtos desta loja já aprovados que uma importação mandou pôr à venda, com quem a carregou. */
export const SQL_PEDIDOS_JA_LIDOS = `
SELECT o.sku, i.criado_por, i.criado_at
FROM platform.offer_terms o
CROSS JOIN LATERAL (
  SELECT m.criado_por, m.criado_at, d.criado_at AS falhou_at
  FROM platform.screening_decision d
  JOIN platform.catalog_imports m
    ON m.tenant_id = d.tenant_id AND d.criado_at BETWEEN m.criado_at AND m.concluida_at
  WHERE d.tenant_id = o.tenant_id AND d.sujeito_tipo = 'produto' AND d.sujeito_ref = o.sku AND 'classificador_indisponivel' = ANY (d.regras)
    AND d.conteudo_sha256 = platform.conteudo_sha256_do_produto(
          coalesce((SELECT c.sujeito_ref FROM platform.screening_decision c
                     WHERE c.tenant_id = o.tenant_id AND c.sujeito_tipo = 'categoria'
                     ORDER BY c.criado_at DESC, c.id DESC LIMIT 1), ''), o.nome)
  ORDER BY d.criado_at DESC LIMIT 1
) i
WHERE o.tenant_id = $1 AND o.estado = 'rascunho' AND o.deleted_at IS NULL
  AND platform.oferta_publicavel(o.tenant_id, o.sku, o.nome) IS NULL
  AND NOT EXISTS (SELECT 1 FROM platform.catalog_imports n
                   WHERE n.tenant_id = o.tenant_id AND n.criado_at >= i.criado_at
                     AND n.relatorio @> jsonb_build_array(jsonb_build_object('sku', o.sku)))
  AND NOT EXISTS (SELECT 1 FROM platform.screening_decision b
                   WHERE b.tenant_id = o.tenant_id AND b.sujeito_tipo = 'produto' AND b.sujeito_ref = o.sku
                     AND b.decisao = 'bloqueada' AND b.criado_at > i.falhou_at)
  AND NOT EXISTS (SELECT 1 FROM platform.catalog_ingestions g
                   WHERE g.tenant_id = o.tenant_id AND g.sku = o.sku AND g.estado <> 'publicada')
ORDER BY o.sku`;

/** Devolve quantos publicou, e a primeira avaria. Um produto que falha não pára os outros. */
export async function publicarOsPedidos(
  batch: ClienteDoLote,
  comTenant: ComTenant,
  politica: PoliticaCompilada,
): Promise<{ readonly publicados: number; readonly falha: unknown }> {
  let publicados = 0;
  let falha: unknown = null;
  const publicar = operacaoDePublicar({
    comTenant,
    politica,
    publicar: (ctx, ref, confirmacao, nomeEsperado) =>
      comRegisto({ comTenant }, ctx, (registo) => publishProduct(registo, ref, confirmacao, { nomeEsperado })),
  });
  const { rows: lojas } = await batch.query<{ tenant_id: string }>(SQL_LOJAS_COM_PEDIDOS);
  for (const { tenant_id: tenantId } of lojas) {
    try {
      const pedidos = await comTenant(tenantId, async (cliente) => (await cliente.query(SQL_PEDIDOS_JA_LIDOS, [tenantId])).rows);
      for (const p of pedidos) {
        const actor = { kind: "dono", id: String(p["criado_por"]) } as const;
        const sku = String(p["sku"]);
        const em = new Date(p["criado_at"] as string | Date).toISOString();
        const r = await publicar({ tenantId, actor, traceId: randomUUID() }, { sku, confirmacao: { actor, em } });
        // Uma recusa (sem categoria, a loja limitada, o nome que mudou entretanto) não é uma avaria: fica como está.
        if (r.tipo === "ok") publicados += 1;
        else if (r.tipo === "erro" && r.erro === "UPSTREAM_DOWN") falha ??= new Error("publicar_o_pedido");
      }
    } catch (erro) {
      falha ??= erro;
    }
  }
  return { publicados, falha };
}
