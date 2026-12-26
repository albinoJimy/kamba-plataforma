/**
 * Os adaptadores SQL do screening, sobre a `platform.screening_decision`
 * (KAM-088). As constantes são exportadas porque os ensaios contra PostgreSQL
 * as importam daqui: um ensaio que reescrevesse o SQL à mão media o SQL dele.
 *
 * **A ordem das decisoes e a do `criado_at`**, que a revisao preenche com
 * `clock_timestamp()` e nao com `now()`: o `id` e `uuid` aleatorio (dicionario §2)
 * e nao ordena nada, e o `now()` e o mesmo para toda a transaccao.
 *
 * O escritor e o leitor correm pela ligação da **aplicação**, dentro do
 * `comTenant` de quem monta o módulo: a tabela tem RLS `FORCE` e o `INSERT` só
 * passa o `WITH CHECK` com `app.tenant_id` igual ao `tenant_id` da linha. A
 * leitura do catálogo por re-analisar atravessa tenants e corre como
 * `kamba_batch`, que é o papel dos *jobs*.
 */

import {
  type ChaveDaDecisao,
  type DecisaoGravada,
  type EscritorDeDecisoes,
  type LeitorDeDecisoes,
  type LinhaDeDecisao,
} from "./motor.ts";
import type { LeitorDoCatalogo, PosicaoNoCatalogo, ProdutoPublicado } from "./reanalise.ts";

/** O cliente de SQL que este módulo precisa. */
export interface ClienteSql {
  query<T = Record<string, unknown>>(
    texto: string,
    valores?: readonly unknown[],
  ): Promise<{ readonly rows: readonly T[] }>;
}

export const SQL_GRAVAR = `
INSERT INTO platform.screening_decision
  (tenant_id, onboarding_id, sujeito_tipo, sujeito_ref, decisao, regras,
   versao_politica, origem, conteudo_sha256)
VALUES ($1, $2, $3, $4, $5, $6::text[], $7, $8, $9)`;

export const SQL_DECISOES = `
SELECT decisao, origem, regras FROM platform.screening_decision
WHERE tenant_id = $1 AND sujeito_tipo = $2 AND sujeito_ref = $3
  AND versao_politica = $4 AND conteudo_sha256 = $5
ORDER BY criado_at, id`;

/**
 * A categoria declarada do tenant: a da decisão de categoria mais recente.
 * A mesma ordem do `SQL_POR_REANALISAR`.
 *
 * Mora aqui desde o KAM-253, e não no COM (KAM-222), porque a retirada da
 * re-análise (`retirada.ts`) a lê na transacção do produto, como o `/internal/screen`
 * do COM; o COM importa-a daqui.
 */
export const SQL_CATEGORIA_DO_TENANT = `
SELECT sujeito_ref FROM platform.screening_decision
WHERE tenant_id = $1 AND sujeito_tipo = 'categoria'
ORDER BY criado_at DESC, id DESC LIMIT 1`;

/**
 * Os produtos publicados sem decisão para a versão `$1` **e para o conteúdo
 * publicado**, até `$2`.
 *
 * A categoria declarada do tenant é a `sujeito_ref` da sua decisão de
 * categoria mais recente; sem ela, vai vazia e o produto cai em
 * `condicional` — um tenant sem categoria avaliada não tem nada `permitida`.
 *
 * ## A decisão conta só se for sobre este conteúdo (KAM-119)
 *
 * Um produto publicado salta-se só se houver uma decisão `produto` do mesmo
 * `sku` e da mesma versão **cujo `conteudo_sha256` é o da entrada que esta
 * re-análise lhe daria** — `{categoria_declarada, textos: [nome]}`, a do
 * `CatalogoSql.porReanalisar`. Até ao KAM-119 bastava o `sku` e a versão, e
 * uma decisão gravada com outro texto (pela rota `/internal/screen` do COM,
 * antes de o dono mudar o nome, ou com outra categoria) fazia a re-análise
 * saltar o produto, e o `screening.violation_detected` nunca saía (achado 1
 * da revisão adversarial do KAM-222).
 *
 * O resumo calcula-se aqui, em SQL, e tem de ser **octeto a octeto** o do
 * `conteudoSha256` do `motor.ts`: `sha256` do UTF-8 de
 * `JSON.stringify([categoria, [nome]])`. O `to_json(text)::text` do
 * PostgreSQL escreve a cadeia como o `JSON.stringify`: escapa `"` e `\`, usa
 * `\b \f \n \r \t` e `\u00xx` em minúsculas para os outros de controlo, e deixa
 * tudo o resto cru — acentos, astrais, U+2028, `<` e `/`. O separador é a
 * vírgula sem espaço, e por isso o vector monta-se à mão e não com o
 * `json_build_array`, que escreve `", "`. O `NUL` e os substitutos soltos não
 * chegam: uma coluna `text` não os guarda. A igualdade prova-se contra a base
 * no `db/tests/test_screening_schema.py`, com os vectores fixados pelo
 * `packages/core-ts/tests/screening.test.ts`.
 *
 * Mudou a categoria do tenant, ou o nome de um publicado? O resumo muda, e o
 * produto volta a ser analisado nesta versão — que é o que se quer: a decisão
 * antiga é sobre um conteúdo que já não é o publicado.
 *
 * ## A ficha é outra linha (KAM-479)
 *
 * Um produto com ficha dá **duas** linhas: a do nome, e depois a dos textos que
 * a gravação da ficha mandou ao `screen` (`textosDaFicha`). São duas decisões
 * porque têm dois efeitos: a do nome tira o produto da venda, a da ficha só a
 * cala. Um produto sem ficha dá a do nome, e nada mais. O `array_to_string`
 * salta os textos em falta, como o `textosDaFicha`.
 *
 * A ficha lê-se também num rascunho e num pausado, e a do que o nome acabou de
 * tirar da venda: publicar confere só o nome, e o dono punha outra vez à venda o
 * texto que a política nova recusa.
 *
 * Uma ficha já decidida volta se a marca dela não disser o mesmo que as
 * decisões, lidas como no `assertPublishable`: a decisão e a marca escrevem-se
 * às vezes em transacções diferentes, e uma versão anterior do COM não conhece a
 * marca. Essa só se acerta, sem voltar ao classificador (`decidida`).
 *
 * ## O nome que se tentou publicar e ninguém leu (KAM-500)
 *
 * Uma linha com `classificador_indisponivel` não é uma decisão: não conta como tal, nem
 * aqui nem no `assertPublishable`. O nome de um produto fora da venda lê-se se alguma vez
 * ficou por ler, em qualquer versão, e esta ainda não o decidiu: aprovado pela política
 * antiga e por publicar, tem de passar também pela nova. Um rascunho que nunca ninguém
 * tentou publicar não se lê: gastava por nada. `tentada_at` é a primeira dessas falhas.
 *
 * `$3` a `$5` são a última linha já tratada nesta execução, ou nulos.
 */
export const SQL_POR_REANALISAR = `
SELECT p.tenant_id::text AS tenant_id, p.sku, p.nome, p.categoria_declarada,
       x.ficha, p.descricao, p.caracteristicas, p.garantia, d.recusada IS NOT NULL AS decidida,
       p.estado <> 'publicado' AS fora_da_venda, d.tentada_at
FROM (
  SELECT o.tenant_id, o.sku, o.nome, o.descricao, o.caracteristicas, o.garantia, o.estado,
    o.ficha_recusada_at IS NOT NULL AS calada,
    coalesce((SELECT c.sujeito_ref FROM platform.screening_decision c
              WHERE c.tenant_id = o.tenant_id AND c.sujeito_tipo = 'categoria'
              ORDER BY c.criado_at DESC, c.id DESC LIMIT 1), '') AS categoria_declarada
  FROM platform.offer_terms o
  WHERE o.estado <> 'arquivado' AND o.deleted_at IS NULL
) p
CROSS JOIN LATERAL (VALUES
  (false, to_json(p.nome)::text),
  (true, array_to_string(ARRAY[to_json(p.nome)::text, to_json(p.descricao)::text,
     to_json(nullif(array_to_string(p.caracteristicas, '; '), ''))::text, to_json(p.garantia)::text], ','))
) x(ficha, textos)
CROSS JOIN LATERAL (
  SELECT CASE WHEN bool_or(l.origem = 'humano') FILTER (WHERE l.versao_politica = $1)
              THEN (array_agg(l.decisao ORDER BY l.criado_at DESC, l.id DESC)
                      FILTER (WHERE l.origem = 'humano' AND l.versao_politica = $1))[1] <> 'permitida'
              ELSE bool_or(l.decisao <> 'permitida') FILTER (WHERE l.versao_politica = $1 AND NOT l.sem_leitura) END AS recusada,
         bool_or(l.sem_leitura) AS por_ler,
         (array_agg(l.decisao ORDER BY l.criado_at DESC, l.id DESC))[1] = 'condicional' AS por_rever,
         min(l.criado_at) FILTER (WHERE l.sem_leitura) AS tentada_at
  FROM (SELECT s.*, s.origem <> 'humano' AND 'classificador_indisponivel' = ANY (s.regras) AS sem_leitura
          FROM platform.screening_decision s) l
  WHERE l.tenant_id = p.tenant_id AND l.sujeito_tipo = 'produto' AND l.sujeito_ref = p.sku
    AND l.conteudo_sha256 = sha256(convert_to('[' || to_json(p.categoria_declarada)::text || ',[' || x.textos || ']]', 'UTF8'))
) d
WHERE CASE WHEN x.ficha THEN x.textos <> to_json(p.nome)::text ELSE p.estado = 'publicado' OR d.por_ler OR d.por_rever END
  AND ($3::uuid IS NULL OR (p.tenant_id, p.sku, x.ficha) > ($3::uuid, $4::text, $5::boolean))
  AND (d.recusada IS NULL OR (x.ficha AND d.recusada <> p.calada))
ORDER BY p.tenant_id, p.sku, x.ficha LIMIT $2`;

/** As colunas da ficha na `offer_terms`, como a base as dá. */
export interface FichaGuardada {
  readonly nome: string;
  readonly descricao: string | null;
  /** Cada uma `Nome: valor`. */
  readonly caracteristicas: readonly string[];
  readonly garantia: string | null;
}

/**
 * Os textos de uma ficha pela ordem em que o `screen` os lê. **Um só sítio**
 * para a gravação da ficha, a re-análise e o `acertarFicha`: outra ordem era
 * outro resumo, e a decisão de um não valia para os outros. O `SQL_POR_REANALISAR`
 * escreve o mesmo em SQL.
 */
export function textosDaFicha(f: FichaGuardada): string[] {
  return [f.nome, f.descricao, f.caracteristicas.join("; "), f.garantia].filter((t): t is string => !!t);
}

export class EscritorSql implements EscritorDeDecisoes {
  readonly #cliente: ClienteSql;

  constructor(cliente: ClienteSql) {
    this.#cliente = cliente;
  }

  async gravar(linha: LinhaDeDecisao): Promise<void> {
    await this.#cliente.query(SQL_GRAVAR, [
      linha.tenantId,
      linha.onboardingId,
      linha.sujeitoTipo,
      linha.sujeitoRef,
      linha.decisao,
      linha.regras,
      linha.versaoPolitica,
      linha.origem,
      Buffer.from(linha.conteudoSha256),
    ]);
  }
}

export class LeitorSql implements LeitorDeDecisoes {
  readonly #cliente: ClienteSql;

  constructor(cliente: ClienteSql) {
    this.#cliente = cliente;
  }

  async decisoes(chave: ChaveDaDecisao) {
    const { rows } = await this.#cliente.query<DecisaoGravada>(SQL_DECISOES, [
      chave.tenantId,
      chave.sujeitoTipo,
      chave.sujeitoRef,
      chave.versaoPolitica,
      Buffer.from(chave.conteudoSha256),
    ]);
    return rows.map((l) => ({ decisao: l.decisao, origem: l.origem, regras: l.regras }));
  }
}

export class CatalogoSql implements LeitorDoCatalogo {
  readonly #cliente: ClienteSql;

  constructor(cliente: ClienteSql) {
    this.#cliente = cliente;
  }

  async porReanalisar(
    versao: string,
    limite: number,
    depoisDe: PosicaoNoCatalogo | null = null,
  ): Promise<readonly ProdutoPublicado[]> {
    const { rows } = await this.#cliente.query<
      FichaGuardada & {
        tenant_id: string;
        sku: string;
        categoria_declarada: string;
        ficha: boolean;
        decidida: boolean;
        fora_da_venda: boolean;
      }
    >(SQL_POR_REANALISAR, [
      versao,
      limite,
      depoisDe?.tenantId ?? null,
      depoisDe?.sku ?? null,
      depoisDe === null ? null : depoisDe.ficha === true,
    ]);
    return rows.map((l) => ({
      tenantId: l.tenant_id,
      sku: l.sku,
      categoriaDeclarada: l.categoria_declarada,
      ficha: l.ficha,
      decidida: l.decidida,
      foraDaVenda: l.fora_da_venda,
      textos: l.ficha ? textosDaFicha(l) : [l.nome],
    }));
  }
}
