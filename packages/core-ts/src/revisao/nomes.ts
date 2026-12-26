/**
 * Os nomes de produtos que esperam por uma pessoa (KAM-503): abrir o caso de cada um, contar os parados e dizer o que
 * se decidiu.
 *
 * O COM grava a decisão `condicional` e não abre o caso, porque corre como `kamba_app`, que não toca na fila. Quem os
 * abre é o processo de lote, pela `v_nomes_por_rever` da revisão `0151`: apanha os do WhatsApp, os de um ficheiro, os
 * da releitura e os que já lá estavam. A mesma vista dá a lista a quem decide e o número do alerta.
 */

import { validarPayload } from "../eventos/contratos.ts";
import { padraoDeTelefoneEm } from "../eventos/pii.ts";
import { PRIORIDADES, type ChaveDeScreening } from "./contrato.ts";
import type { ServicoDeRevisao } from "./servico.ts";
import type { ClienteSql } from "./sql.ts";

/** Quantos casos abre uma loja numa volta: os que cabem na quota de um dia. */
export const NOMES_POR_LOJA_E_VOLTA = 20;

/**
 * Só os lidos com a política em vigor: a publicação não olha para uma decisão de outra versão, e a releitura volta a
 * ler os outros. E uma loja com casos na triagem espera por eles: um ficheiro com centenas de dúvidas não enche a fila
 * que as outras lojas partilham, que se lê por ordem de chegada.
 */
export const SQL_NOMES_SEM_CASO = `
SELECT tenant_id::text AS tenant_id, sku, versao_politica, encode(sha, 'hex') AS sha, regras, chave
  FROM (SELECT n.*, row_number() OVER (PARTITION BY n.tenant_id ORDER BY n.desde, n.sku) AS na_loja
          FROM platform.v_nomes_por_rever n
         WHERE n.caso_id IS NULL AND n.versao_politica = $2
           AND NOT EXISTS (SELECT 1 FROM platform.review_case t
                            WHERE t.tenant_id = n.tenant_id AND t.tipo = 'catalogo'
                              AND t.estado = 'em_triagem_automatica' AND t.motivo_codigo LIKE 'nome:%')) n
 WHERE na_loja <= ${NOMES_POR_LOJA_E_VOLTA} ORDER BY desde, tenant_id, sku LIMIT $1`;

export const SQL_NOMES_PARADOS = `SELECT count(*)::int AS n FROM platform.v_nomes_por_rever WHERE parado`;

/** Uma volta acabou com casos por abrir. A seguinte tenta-os outra vez. */
export class NomesComFalhasError extends Error {
  override readonly name = "NomesComFalhasError";

  constructor(abertos: number, falhados: number) {
    super(`casos de nomes: ${abertos} aberto(s), ${falhados} por abrir com erro`);
  }
}

/** Abre os casos em falta. Um erro num não pára os outros. */
export async function abrirNomes(o: {
  readonly cliente: ClienteSql;
  readonly servico: Pick<ServicoDeRevisao, "abrir">;
  readonly limite: number;
  /** A versão da política em vigor. */
  readonly versaoPolitica: string;
}): Promise<number> {
  const { rows } = await o.cliente.query<{
    tenant_id: string;
    sku: string;
    versao_politica: string;
    sha: string;
    regras: readonly string[];
    chave: string;
  }>(SQL_NOMES_SEM_CASO, [o.limite, o.versaoPolitica]);
  let abertos = 0;
  let falhados = 0;
  for (const n of rows) {
    const chave: ChaveDeScreening = {
      sujeitoTipo: "produto",
      sujeitoRef: n.sku,
      versaoPolitica: n.versao_politica,
      conteudoSha256: n.sha,
    };
    try {
      await o.servico.abrir({
        tipo: "catalogo",
        tenantId: n.tenant_id,
        onboardingId: null,
        motivoCodigo: n.chave,
        motivoInterno: `regras=${[...n.regras].sort().join(",")}`,
        motivoPublico: "categoria_nao_permitida",
        evidencias: [{ tipo: "screening_decision", ref: JSON.stringify(chave) }],
        recomendacao: null,
        prioridade: PRIORIDADES.normal,
      });
      abertos++;
    } catch {
      falhados++;
    }
  }
  if (falhados > 0) throw new NomesComFalhasError(abertos, falhados);
  return abertos;
}

export const TIPO_NOME_REVISTO = "catalog.name_reviewed";

export const SQL_EMITIR_NOME_REVISTO = `
SELECT platform.evt_emitir($1, 1::smallint, $2::uuid, 'sku', $3, $4::jsonb, 'P0', ARRAY['atendimento']) AS event_id`;

/**
 * Diz que uma pessoa decidiu o nome. Corre na transacção que grava a decisão.
 *
 * shortcut: um `sku` com a forma de um telefone não dá evento, porque a base recusa-o e desfazia a decisão com ele, em
 * todas as voltas; o dono fica sem aviso. Rever quando a importação recusar esses códigos: nem à venda se põem.
 */
export async function emitirNomeRevisto(
  cliente: ClienteSql,
  p: { readonly tenantId: string; readonly sku: string; readonly decisao: string },
): Promise<void> {
  const payload = { sku: p.sku, decisao: p.decisao };
  if (padraoDeTelefoneEm(JSON.stringify(payload)) !== null) return;
  validarPayload(TIPO_NOME_REVISTO, 1, payload);
  const { rows } = await cliente.query<{ event_id: unknown }>(SQL_EMITIR_NOME_REVISTO, [
    TIPO_NOME_REVISTO,
    p.tenantId,
    p.sku,
    JSON.stringify(payload),
  ]);
  if (typeof rows[0]?.event_id !== "string") throw new Error("a platform.evt_emitir nao devolveu um event_id");
}
