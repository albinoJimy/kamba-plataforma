/**
 * As mensagens-modelo da KAMBÁ na conta da Meta de cada loja (KAM-550).
 *
 * Fora das 24 horas só sai uma mensagem-modelo aprovada **na conta da loja**, e ninguém a criava numa loja nova. Corre na
 * volta do guia do `onboarding-lote`, como `kamba_batch`:
 *
 * ```text
 * reclamar   as lojas com o número confirmado (KAM-541), uma linha por mensagem, e a hora da tentativa
 * perguntar  GET /{waba}/message_templates?name=…, com o token da própria loja
 * pedir      POST, só se ela não está lá e nunca lá esteve
 * guardar    o que a Meta disse dela, e se o texto é o aprovado
 * ```
 *
 * **Pede-se uma só vez**, porque se pergunta sempre antes. Uma volta que morra entre o pedido e a escrita encontra-a na
 * seguinte, e a segunda loja da mesma conta encontra a da primeira. A que a Meta recusou, ou que alguém apagou, não se
 * volta a pedir por essa loja: vai a uma pessoa, pelo alerta. Outra loja nova na mesma conta ainda a pede uma vez.
 *
 * **Só sai o texto aprovado.** Uma mensagem com o mesmo nome e outro texto, que a conta já tivesse, fica bloqueada. Uma
 * que a Meta passe a `marketing` também (critério 9 do KAM-015).
 *
 * Os avisos da Meta (KAM-441) escrevem a mesma linha. Se um chegar durante a leitura, ganha ele: a escrita daqui exige o
 * `updated_at` que se reclamou. A leitura repete-se na mesma, para o aviso que se perdeu.
 *
 * Os caminhos, os campos e o erro `2388024` estão CONFIRMADOS na documentação da Meta (2026-12-27), e NÃO VERIFICADOS na
 * conta de uma loja, que espera pela aprovação da aplicação (KAM-102).
 */

import { ESTADO_DO_TEMPLATE, motivoDaMeta } from "../avisos_meta/aplicar.ts";
import { linhas } from "../inscricao/sql.ts";
import { codigoDaBase } from "../logger/politica.ts";
import { ANFITRIAO_DA_GRAPH, ESPERA_MAXIMA_MS, VERSAO_DA_GRAPH } from "../outbound/cliente.ts";
import type { ClienteSql } from "../tenant_guard/index.ts";
import { MODELOS_DA_META, componentesDe, resumoDe, resumoDosComponentes, type ModeloDaMeta } from "./catalogo.ts";

/** Quantas mensagens uma volta trata, no máximo, ao mesmo tempo. *Proposta*. */
export const MODELOS_POR_VOLTA = 10;

/** Quanto se espera até perguntar outra vez: sem resposta, à espera da Meta, e já decidida. *Propostas*. */
export const MINUTOS_SEM_RESPOSTA = 10;
export const MINUTOS_A_ESPERA_DA_META = 60;
export const MINUTOS_DEPOIS_DE_DECIDIDA = 24 * 60;

/** Porque é que uma mensagem não pode sair. Lista fechada: é a etiqueta da métrica, e um motivo novo da Meta é `outro`. */
export const MOTIVOS_DE_PARAGEM = [
  // O `rejected_reason` da Meta, em minúsculas.
  "abusive_content", "incorrect_category", "invalid_format", "promotional", "scam", "tag_content_mismatch",
  // Os nossos.
  "apagada_na_meta", "em_pausa", "desactivada", "marketing", "texto_diferente", "sem_motivo", "outro",
] as const;
export type MotivoDeParagem = (typeof MOTIVOS_DE_PARAGEM)[number];

/**
 * As lojas com um número ligado, confirmado e vivo, e a conta dele. O canal tem de ser da loja do guia: a conta vem do
 * navegador do dono, e só a ligação feita pelo `gwy` prova que é dele.
 *
 * shortcut: uma conta por loja, a do último número ligado, porque a tabela também só guarda uma; a rever quando uma loja puder ter números em duas contas.
 */
const LOJAS = `SELECT DISTINCT ON (g.tenant_id) g.tenant_id, g.waba_id, coalesce(g.numero_ligado_at, g.iniciado_at, g.actualizado_at) AS ligada_at
      FROM platform.onboarding_guia g JOIN platform.onboarding_case c ON c.id = g.onboarding_id
     WHERE g.numero_confirmado AND g.estado IN ('es_concluido', 'subscrito', 'a_sincronizar', 'verificado', 'pronto')
       AND c.fase NOT IN ('rejeitado', 'abandonado', 'cancelado')
       AND NOT EXISTS (SELECT 1 FROM platform.tenants t WHERE t.id = g.tenant_id AND t.estado = 'encerrado')
       AND EXISTS (SELECT 1 FROM platform.tenant_channels k
                    WHERE k.tenant_id = g.tenant_id AND k.phone_number_id = g.phone_number_id
                      AND k.waba_id = g.waba_id AND k.estado IN ('pendente', 'ativo', 'restrito'))
     ORDER BY g.tenant_id, g.numero_ligado_at DESC NULLS LAST, g.onboarding_id`;

/** A loja mudou de conta: o que se sabia era da conta antiga. */
const OUTRA_CONTA = "t.waba_id IS DISTINCT FROM EXCLUDED.waba_id AND t.waba_id IS NOT NULL";
const DE_NOVO = (coluna: string, valor: string): string => `${coluna} = CASE WHEN ${OUTRA_CONTA} THEN ${valor} ELSE t.${coluna} END`;

/**
 * Reclama e escreve a hora **antes** de falar com a Meta. A linha nasce aqui, `pending` e sem o identificador da Meta, para
 * que um aviso que chegue logo a seguir ao pedido a encontre.
 *
 * A última condição é para dois processos ao mesmo tempo, numa instalação: o segundo espera pela linha do primeiro e não a leva.
 */
export const SQL_RECLAMAR_MODELOS = `
WITH loja AS (${LOJAS}),
por_tratar AS (
  SELECT l.tenant_id, l.waba_id, m.nome, m.idioma, m.resumo
    FROM loja l CROSS JOIN unnest($1::text[], $2::text[], $3::text[]) AS m(nome, idioma, resumo)
    LEFT JOIN platform.message_templates t ON t.tenant_id = l.tenant_id AND t.name = m.nome AND t.lang = m.idioma
   WHERE ($5::uuid[] IS NULL OR l.tenant_id = ANY($5::uuid[]))
     AND (t.tentado_at IS NULL OR t.waba_id IS DISTINCT FROM l.waba_id
          OR t.tentado_at <= now() - make_interval(mins => CASE WHEN t.meta_template_id IS NULL THEN ${MINUTOS_SEM_RESPOSTA}
               WHEN t.status = 'pending' OR t.motivo = 'apagada_na_meta' THEN ${MINUTOS_A_ESPERA_DA_META} ELSE ${MINUTOS_DEPOIS_DE_DECIDIDA} END))
   ORDER BY t.tentado_at NULLS FIRST, l.tenant_id, m.nome
   LIMIT $4)
INSERT INTO platform.message_templates AS t (tenant_id, name, lang, category, status, body_hash, waba_id, tentado_at, pendente_at)
SELECT p.tenant_id, p.nome, p.idioma, 'utility', 'pending', p.resumo, p.waba_id, now(), now() FROM por_tratar p
ON CONFLICT (tenant_id, name, lang) DO UPDATE SET
  tentado_at = now(), waba_id = EXCLUDED.waba_id,
  ${DE_NOVO("status", "'pending'")}, ${DE_NOVO("category", "'utility'")}, ${DE_NOVO("quality", "NULL")},
  ${DE_NOVO("motivo", "NULL")}, ${DE_NOVO("meta_template_id", "NULL")}, ${DE_NOVO("bloqueado_em", "NULL")},
  ${DE_NOVO("body_hash", "EXCLUDED.body_hash")}, ${DE_NOVO("pendente_at", "now()")}, ${DE_NOVO("updated_at", "now()")}
WHERE t.tentado_at IS NULL OR t.waba_id IS DISTINCT FROM EXCLUDED.waba_id OR t.tentado_at < now() - interval '1 minute'
RETURNING t.tenant_id::text AS tenant_id, t.name, t.lang, t.waba_id, t.meta_template_id, t.updated_at::text AS updated_at`;

/**
 * Guarda o que a Meta disse. `$5` o estado, `$6` a categoria, `$7` o identificador, `$8` o motivo, `$9` o resumo do texto
 * que lá está e `$10` o do aprovado.
 *
 * Um texto diferente bloqueia, e o certo desbloqueia o que foi bloqueado **por isso**. O bloqueio por `marketing` não se
 * levanta sozinho, e por isso a categoria que bloqueou fica escrita até uma pessoa o levantar. A pausa que é nossa, por qualidade a vermelho (KAM-021), também fica.
 */
export const SQL_GUARDAR_MODELO = `
UPDATE platform.message_templates t
   SET status = CASE WHEN $5 = 'approved' AND t.status = 'paused' AND t.quality = 'red' THEN t.status ELSE $5 END,
       category = CASE WHEN t.category = 'marketing' AND t.bloqueado_em IS NOT NULL THEN t.category ELSE $6 END,
       pendente_at = CASE WHEN $5 = 'pending' THEN coalesce(t.pendente_at, now()) END,
       meta_template_id = $7, motivo = $8, body_hash = $9, updated_at = now(),
       bloqueado_em = CASE WHEN $6 = 'marketing' OR $9 <> $10 THEN coalesce(t.bloqueado_em, now())
                           WHEN t.category <> 'marketing' AND t.body_hash <> $10 THEN NULL
                           ELSE t.bloqueado_em END
 WHERE t.tenant_id = $1 AND t.name = $2 AND t.lang = $3 AND t.waba_id = $4 AND t.updated_at = $11::timestamptz
RETURNING t.status, t.bloqueado_em IS NOT NULL AS bloqueada`;

/** A mensagem que lá estava e já não está. Não se volta a pedir. */
export const SQL_MODELO_APAGADO = `
UPDATE platform.message_templates t SET status = 'disabled', motivo = 'apagada_na_meta', pendente_at = NULL, updated_at = now()
 WHERE t.tenant_id = $1 AND t.name = $2 AND t.lang = $3 AND t.waba_id = $4 AND t.updated_at = $5::timestamptz
RETURNING t.status`;

/** Uma linha sem conta foi escrita à mão, e vale para a loja: o envio também a usa. */
const ESPERADAS = `loja l CROSS JOIN unnest($1::text[], $2::text[], $3::text[]) AS m(nome, idioma, resumo)
    LEFT JOIN platform.message_templates t
      ON t.tenant_id = l.tenant_id AND t.name = m.nome AND t.lang = m.idioma AND (t.waba_id IS NULL OR t.waba_id = l.waba_id)`;

/**
 * Há quanto tempo espera a loja ligada há mais tempo que ainda não tem resposta da Meta para uma mensagem; 0 sem nenhuma.
 * Conta também a que ninguém pediu, desde que o número se ligou: com o interruptor desligado, é o que se vê. Uma que
 * volte a análise conta desde aí, e não desde a ligação.
 */
export const SQL_MODELO_POR_APROVAR = `
WITH loja AS (${LOJAS})
SELECT coalesce(max(extract(epoch FROM now() - CASE WHEN t.name IS NULL THEN l.ligada_at ELSE coalesce(t.pendente_at, t.updated_at) END)), 0)::float8 AS valor
  FROM ${ESPERADAS} WHERE t.name IS NULL OR (t.status = 'pending' AND t.bloqueado_em IS NULL)`;

/** Quantas mensagens não podem sair, por motivo. O que não é da lista fechada sai como a Meta o disse, e quem lê troca-o. */
export const SQL_MODELOS_PARADOS = `
WITH loja AS (${LOJAS})
SELECT CASE WHEN t.bloqueado_em IS NOT NULL AND t.body_hash <> m.resumo THEN 'texto_diferente'
            WHEN t.bloqueado_em IS NOT NULL THEN 'marketing'
            WHEN t.motivo IS NOT NULL THEN t.motivo
            WHEN t.status = 'paused' THEN 'em_pausa'
            WHEN t.status = 'disabled' THEN 'desactivada'
            ELSE 'sem_motivo' END AS motivo, count(*)::int AS quantas
  FROM ${ESPERADAS} WHERE t.bloqueado_em IS NOT NULL OR t.status IN ('rejected', 'paused', 'disabled')
 GROUP BY 1`;

/** Os três primeiros parâmetros das consultas de cima. */
export function colunasDosModelos(modelos: readonly ModeloDaMeta[] = MODELOS_DA_META): readonly (readonly string[])[] {
  return [modelos.map((m) => m.nome), modelos.map((m) => m.idioma), modelos.map(resumoDe)];
}

/** Porque é que uma mensagem ficou por tratar nesta volta: um código, nunca o corpo nem o endereço. */
export class ModeloDaMetaError extends Error {
  override readonly name = "ModeloDaMetaError";
  readonly motivo: string;

  constructor(motivo: string) {
    super(`a mensagem-modelo ficou por tratar: ${motivo}`);
    this.motivo = motivo;
  }
}

function codigoDe(erro: unknown): string {
  const e = erro as { motivo?: unknown; code?: unknown; name?: unknown } | null;
  for (const v of [e?.motivo, e?.code, e?.name]) if (typeof v === "string" && /^[\w-]{1,64}$/.test(v)) return codigoDaBase(v);
  return "desconhecido";
}

/** O erro da Meta quando o nome já existe nesse idioma. */
const JA_EXISTE = 2388024;

interface NaMeta {
  readonly id: string;
  readonly estado: string;
  readonly categoria: string;
  readonly motivo: string | null;
  readonly resumo: string;
}

export interface OpcoesDosModelos {
  readonly lote: ClienteSql;
  /** O *token* que **aquela loja** tem para o WABA, pelo cofre (`tokenDoWabaPeloCofre`). Levanta sem ele. */
  readonly tokenDoWaba: (wabaId: string, tenantId: string) => Promise<string>;
  readonly versao?: string;
  readonly buscar?: typeof fetch;
  readonly limite?: number;
  /** Só estas lojas. Para medir em `staging` sem tocar nas outras. */
  readonly lojas?: readonly string[];
  readonly modelos?: readonly ModeloDaMeta[];
}

export interface VoltaDosModelos {
  readonly pedidos: number;
  /** As que esta volta deixou recusadas, bloqueadas ou apagadas. */
  readonly parados: number;
  readonly falhas: readonly string[];
}

/** Traduz o que a Meta diz de uma mensagem. Levanta com um valor que não se conhece: a linha fica como estava. */
function traduzir(v: Readonly<Record<string, unknown>>, resumo: string | null): NaMeta {
  const estado = ESTADO_DO_TEMPLATE[String(v["status"])];
  const categoria = String(v["category"]).toLowerCase();
  if (typeof v["id"] !== "string" || !/^\d{1,64}$/.test(v["id"])) throw new ModeloDaMetaError("sem_id");
  if (estado === undefined) throw new ModeloDaMetaError("estado_desconhecido");
  if (!["utility", "marketing", "authentication"].includes(categoria)) throw new ModeloDaMetaError("categoria_desconhecida");
  if (resumo === null) throw new ModeloDaMetaError("sem_texto");
  return { id: v["id"], estado, categoria, resumo, motivo: estado === "rejected" ? motivoDaMeta(v["rejected_reason"]) : null };
}

async function pedirAGraph(url: string, token: string, buscar: typeof fetch, corpo?: unknown): Promise<Readonly<Record<string, unknown>>> {
  const resposta = await buscar(url, {
    method: corpo === undefined ? "GET" : "POST",
    headers: { authorization: `Bearer ${token}`, ...(corpo === undefined ? {} : { "content-type": "application/json" }) },
    ...(corpo === undefined ? {} : { body: JSON.stringify(corpo) }),
    signal: AbortSignal.timeout(ESPERA_MAXIMA_MS),
  });
  const lido = (await resposta.json().catch(() => null)) as Readonly<Record<string, unknown>> | null;
  if (!resposta.ok) {
    const erro = (lido?.["error"] ?? {}) as { code?: unknown; error_subcode?: unknown };
    if (erro.error_subcode === JA_EXISTE) throw new ModeloDaMetaError("ja_existe");
    throw new ModeloDaMetaError(`recusada_${resposta.status}${Number.isInteger(erro.code) ? `_${String(erro.code)}` : ""}`);
  }
  if (lido === null) throw new ModeloDaMetaError("sem_json");
  return lido;
}

/** Uma volta. Só levanta se a base recusar a reclamação; o resto diz-se em `falhas`. */
export async function tratarModelos(o: OpcoesDosModelos): Promise<VoltaDosModelos> {
  const modelos = o.modelos ?? MODELOS_DA_META;
  const buscar = o.buscar ?? fetch;
  const reclamadas = await linhas(o.lote, SQL_RECLAMAR_MODELOS, [
    ...colunasDosModelos(modelos), o.limite ?? MODELOS_POR_VOLTA, o.lojas === undefined ? null : [...o.lojas],
  ]);
  let pedidos = 0;
  const feitos = await Promise.allSettled(
    reclamadas.map(async (l): Promise<boolean> => {
      const modelo = modelos.find((m) => m.nome === l["name"] && m.idioma === l["lang"]) as ModeloDaMeta;
      const waba = String(l["waba_id"]);
      const alvo = [l["tenant_id"], modelo.nome, modelo.idioma, waba];
      const token = await o.tokenDoWaba(waba, String(l["tenant_id"]));
      const url = `${ANFITRIAO_DA_GRAPH}/${o.versao ?? VERSAO_DA_GRAPH}/${encodeURIComponent(waba)}/message_templates`;
      const filtro = new URLSearchParams({ name: modelo.nome, fields: "id,name,language,status,category,rejected_reason,components", limit: "100" });
      const lista = (await pedirAGraph(`${url}?${filtro}`, token, buscar))["data"];
      // Sem lista não se sabe se ela lá está, e pedir às cegas era pedir duas vezes.
      if (!Array.isArray(lista)) throw new ModeloDaMetaError("sem_lista");
      // O filtro da Meta também devolve nomes parecidos.
      const laEsta = lista.find((t) => t?.name === modelo.nome && t?.language === modelo.idioma) as Record<string, unknown> | undefined;
      let visto: NaMeta;
      if (laEsta !== undefined) {
        visto = traduzir(laEsta, resumoDosComponentes(laEsta["components"]));
      } else if (l["meta_template_id"] !== null) {
        return (await linhas(o.lote, SQL_MODELO_APAGADO, [...alvo, l["updated_at"]])).length > 0;
      } else {
        const criada = await pedirAGraph(url, token, buscar, {
          name: modelo.nome, language: modelo.idioma, category: "UTILITY", components: componentesDe(modelo),
        });
        pedidos += 1;
        visto = traduzir(criada, resumoDe(modelo));
      }
      const [escrita] = await linhas(o.lote, SQL_GUARDAR_MODELO, [
        ...alvo, visto.estado, visto.categoria, visto.id, visto.motivo, visto.resumo, resumoDe(modelo), l["updated_at"],
      ]);
      // Zero linhas: um aviso da Meta chegou entretanto, e é mais novo do que esta leitura.
      return escrita !== undefined && (escrita["bloqueada"] === true || !["pending", "approved"].includes(String(escrita["status"])));
    }),
  );
  return {
    pedidos,
    parados: feitos.filter((r) => r.status === "fulfilled" && r.value).length,
    falhas: feitos.flatMap((r) => (r.status === "rejected" ? [codigoDe(r.reason)] : [])),
  };
}
