/**
 * O SQL do módulo `produtos`, por extenso (KAM-043).
 *
 * Num ficheiro só, pela razão do `servicos/consultas.ts` e do
 * `ten/consultas.ts`: o texto que o módulo envia é o que o *gate* 8 exercita
 * contra um PostgreSQL verdadeiro, e um SQL escrito dentro da função que o usa
 * nunca é confrontado como texto. A suite `db/tests_produtos/` **lê estas
 * constantes deste ficheiro** — não é uma cópia —, pelo que alterar uma aqui
 * muda o que o gate corre. A lição é do KAM-009: o `SQL_PERIODO` tinha um
 * defeito real que nenhum teste tocava, porque o SQL das bibliotecas nunca
 * corria contra uma base.
 *
 * ## Todas levam `tenant_id = $1`, e o `servicos` não leva. Porquê
 *
 * O `servicos/consultas.ts` escreve, por extenso, que nenhuma consulta leva
 * `tenant_id` no `WHERE` e que isso é deliberado: «a RLS é que o põe lá; um
 * `WHERE tenant_id = $1` escrito à mão ao lado da política criava uma segunda
 * fonte para a mesma regra». Aqui é o contrário, e não é incoerência — é a
 * fronteira a que cada módulo pertence.
 *
 * Estas consultas entram na base pelo **repo-base** do KAM-042
 * (`repo.noTenant`), porque o `getOfferView`, o `upsertProductDraft` e o
 * `publishProduct` são métodos da porta `CommerceRegistry` e o critério 4 daquele
 * ticket exige que nenhuma consulta saia sem o filtro. O repo-base **recusa** uma
 * consulta que não contenha `tenant_id = $1` depois do primeiro `WHERE`, com o
 * contador de recusas a disparar. Logo o predicado não é uma segunda fonte da
 * política: é o que a barreira de cima exige para deixar a consulta passar, e a
 * RLS continua a ser a segunda. O `$1` é sempre o tenant, e é o repo-base que o
 * passa — ver `repoBase().noTenant`, que faz `query(sql, [tenantId, ...resto])`.
 *
 * ## Nenhuma repete um `$n`, e isso é uma regra e não um estilo
 *
 * A suite do *gate* 8 converte `$n` em `%s` para o `pg8000`, que é **posicional
 * pela ordem de aparição**. O `ConsultaDoTypeScript` do `db/tests/base.py`
 * guarda a ordem dos marcadores e **reordena** os argumentos, pelo que uma
 * consulta cujos `$n` não apareçam por ordem crescente — como um `UPDATE`, onde
 * o `SET` vem antes do `WHERE` e o `tenant_id = $1` que o repo-base exige fica
 * no fim — é exercitada correctamente. Não é por acaso que essa classe existe:
 * nasceu de o PostgreSQL ter recusado um `'feita'` onde esperava `jsonb`.
 *
 * O que ela **não** sabe fazer é um `$n` repetido: não há equivalente
 * posicional para o mesmo argumento usado duas vezes, e o `args()` recusa-o. É
 * por isso que o `SQL_PESQUISAR` passa o termo em `$2` **e** em `$3` em vez de
 * repetir `$2` — o operador `%` e o `similarity()` querem o mesmo texto, e a
 * consulta pede-o duas vezes em vez de o reutilizar.
 *
 * ## O `ON CONFLICT` do upsert, e porque é que ele não estava aqui
 *
 * O `INSERT` em `offer_terms` leva
 * `ON CONFLICT (tenant_id, sku) DO NOTHING RETURNING …`, e o sufixo vive no
 * módulo porque é o `inserirNoTenant` do repo-base que **constrói** a
 * instrução. A primeira versão deste ticket não o tinha — e afirmava, em dois
 * comentários, que o tinha. A revisão adversarial mediu a consequência: dois
 * `upsertProductDraft` concorrentes do mesmo SKU **novo** viam os dois
 * `antes === null` (um `FOR UPDATE` não tranca uma linha que não existe), os
 * dois inseriam, e um recebia `23505` **como excepção** — fora do `Resultado`
 * que a porta promete. Com o `DO NOTHING`, o segundo recebe zero linhas e
 * relê: a outra transacção criou-a, e o caminho segue para a actualização.
 *
 * ## O `INSERT` não está aqui, e não é esquecimento
 *
 * O repo-base não **verifica** um `INSERT`: constrói-o (`inserirNoTenant`), com
 * a coluna do filtro escrita por ele e não procurada no texto de quem chama. É a
 * regra 5 daquele ficheiro, e nasceu de uma medição: o `INSERT` legítimo era
 * recusado pela verificação por texto, e a saída de menor resistência era pôr o
 * predicado num comentário. Por isso o que escreve em `offer_terms` e em
 * `price_quotes` passa pelo `inserirNoTenant`, com o `sufixo` a levar o
 * `ON CONFLICT`, e o que existe aqui são as leituras e os `UPDATE`.
 */

/**
 * Os termos de uma oferta, para o `getOfferView` e para o caminho de escrita.
 *
 * `FOR UPDATE` **não** está aqui: esta consulta serve a leitura. Quem escreve
 * usa o `SQL_TERMOS_PARA_ESCRITA`, e a separação é deliberada — um `FOR UPDATE`
 * na leitura do agente punha uma tranca de linha em cada `getOfferView`, que é a
 * operação mais chamada do módulo.
 *
 * O `deleted_at IS NULL` é o soft delete do §5.6: uma oferta apagada não se lê.
 *
 * **As variantes (KAM-389).** O preço e o stock de um produto que as tem são os do resumo das combinações.
 * Uma combinação só está à venda com o produto dela: com ele fora, lê-se `pausado`, como ele sem nenhuma.
 */
export const SQL_TERMOS = `
  SELECT o.sku, o.nome, coalesce(r.preco_tipo, o.preco_tipo) AS preco_tipo,
         CASE WHEN r.preco_tipo IS NULL THEN o.preco_minor ELSE r.preco_minor END AS preco_minor, o.currency,
         o.preco_atualizado_at, CASE WHEN r.preco_tipo IS NULL THEN o.preco_valido_ate END AS preco_valido_ate,
         o.stock_modo, CASE WHEN o.eixos IS NULL THEN o.stock_quantidade ELSE r.stock_quantidade END AS stock_quantidade,
         coalesce(r.stock_reservada, o.stock_reservada) AS stock_reservada, o.stock_verificado_at,
         CASE WHEN o.eixos IS NOT NULL AND r.preco_tipo IS NULL THEN 'pausado'
              WHEN o.estado = 'publicado' AND o.variante_de IS NOT NULL AND p.sku IS NULL THEN 'pausado'
              ELSE o.estado END AS estado,
         o.categoria_restrita, o.categoria, o.atualizado_at, o.eixos IS NOT NULL AS com_variantes, o.variante_de
    FROM platform.offer_terms o
    LEFT JOIN platform.offer_terms p
      ON p.tenant_id = o.tenant_id AND p.sku = o.variante_de AND p.estado = 'publicado' AND p.deleted_at IS NULL
     AND p.categoria_restrita IS NULL
    LEFT JOIN LATERAL (
         SELECT v.* FROM platform.resumo_das_variantes(o.tenant_id, o.sku) v WHERE o.eixos IS NOT NULL) r ON true
   WHERE o.tenant_id = $1 AND o.sku = $2 AND o.deleted_at IS NULL
`;

/**
 * O mesmo, com a linha trancada, para o caminho de escrita.
 *
 * **O `FOR UPDATE` é o que a idempotência precisa, e não é o que a prova.** O
 * caminho de escrita lê o valor anterior, compara, e só escreve, audita e emite
 * se mudou; com duas transacções a fazer isso ao mesmo tempo e **sem** tranca,
 * as duas leem o mesmo «antes», as duas concluem que mudou, e saem dois eventos
 * para uma alteração.
 *
 * Duas coisas que esta nota afirmava e não eram verdade, as duas achados da
 * revisão adversarial: ela dizia que isto tornava a idempotência «verdadeira sob
 * concorrência», e a concorrência **não está medida** — a prova pede duas
 * ligações a um PostgreSQL real, e este ticket entrega a repetição em série; e
 * dizia-o do «critério 5», quando o `ajustarStock` não comparava nada. Compara
 * agora, na parte que esta tabela permite, e a parte que falta — a mesma
 * quantidade repetida, que não tem coluna onde ser comparada — deixa a caixa do
 * DoD **vazia**.
 */
export const SQL_TERMOS_PARA_ESCRITA = `
  SELECT sku, nome, preco_tipo, preco_minor, currency,
         preco_atualizado_at, preco_valido_ate,
         stock_modo, stock_quantidade, stock_reservada, stock_verificado_at, estado, categoria_restrita,
         categoria, codigo_barras, atualizado_at, eixos IS NOT NULL AS com_variantes, variante_de
    FROM platform.offer_terms
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL
     FOR UPDATE
`;

/**
 * As combinações que têm o preço do produto (KAM-389), trancadas pela ordem das reservas (KAM-501). Lê-se
 * antes de o mudar, com o produto já trancado: são as que mudam com ele.
 */
export const SQL_COMBINACOES_COM_O_PRECO = `
  SELECT f.sku
    FROM platform.offer_terms f
    JOIN platform.offer_terms p ON p.tenant_id = f.tenant_id AND p.sku = f.variante_de
   WHERE f.tenant_id = $1 AND f.variante_de = $2 AND f.deleted_at IS NULL AND f.estado <> 'arquivado'
     AND (f.preco_tipo, f.preco_minor, f.preco_valido_ate) IS NOT DISTINCT FROM (p.preco_tipo, p.preco_minor, p.preco_valido_ate)
   ORDER BY f.sku COLLATE "C"
     FOR UPDATE OF f
`;

/** Dá a uma combinação o preço que o produto acabou de ter. */
export const SQL_PRECO_DO_PRODUTO = `
  UPDATE platform.offer_terms f
     SET preco_tipo = p.preco_tipo, preco_minor = p.preco_minor, preco_valido_ate = p.preco_valido_ate,
         preco_atualizado_at = p.preco_atualizado_at, atualizado_at = clock_timestamp()
    FROM platform.offer_terms p
   WHERE f.tenant_id = $1 AND f.sku = $2 AND p.tenant_id = f.tenant_id AND p.sku = f.variante_de
`;

/** Dá a todas as combinações a categoria do produto. */
export const SQL_CATEGORIA_DO_PRODUTO = `
  UPDATE platform.offer_terms f SET categoria = p.categoria, atualizado_at = clock_timestamp()
    FROM platform.offer_terms p,
         (SELECT tenant_id, sku FROM platform.offer_terms
           WHERE tenant_id = $1 AND variante_de = $2 AND deleted_at IS NULL ORDER BY sku COLLATE "C" FOR UPDATE) presas
   WHERE f.tenant_id = presas.tenant_id AND f.sku = presas.sku
     AND p.tenant_id = f.tenant_id AND p.sku = f.variante_de
`;

/**
 * Actualiza os termos de uma oferta já existente. **Nunca toca no `estado`.**
 *
 * É o `upsertProductDraft` a apanhar uma linha que já existe, e a coluna
 * `estado` fica de fora da lista de propósito: o critério 4 diz que o
 * `upsertProductDraft` **nunca publica**, e a forma mais forte de o garantir não
 * é verificar o estado antes de escrever — é não ter a coluna na instrução. Um
 * produto publicado cujos termos mudam continua publicado; um rascunho continua
 * rascunho. Quem muda o estado é o `SQL_PUBLICAR`, e mais nada.
 *
 * O `atualizado_at` é escrito aqui e não por *trigger* — ver a nota da revisão
 * `0028`.
 *
 * **O `preco_atualizado_at` vem como argumento (`$8`) e não é `now()`.** Era
 * `now()`, e a revisão adversarial mostrou o que isso fazia: uma repetição
 * byte-a-byte do mesmo rascunho reescrevia-o, e a coluna que a `0028` e o §7.1
 * documentam como «quando o preço foi posto» passava a significar «quando
 * alguém reescreveu o rascunho». Quem decide é o módulo, que compara o antes
 * com o pedido e passa o instante novo **só se o preço mudou** — senão passa o
 * que já lá estava.
 *
 * **A `categoria` (`$9`, KAM-209) vem sempre**, e o módulo passa a que a linha
 * já tem quando o rascunho não traz nenhuma: a instrução não decide omissões.
 * Num `publicado`, a base recusa pô-la a nulo (`23514`, revisão `0088`).
 */
export const SQL_ACTUALIZAR_TERMOS = `
  UPDATE platform.offer_terms
     SET nome = $3,
         preco_tipo = $4,
         preco_minor = $5,
         preco_valido_ate = $6,
         stock_modo = $7,
         preco_atualizado_at = $8,
         categoria = $9,
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL
  RETURNING sku, preco_tipo, preco_minor, currency, stock_modo, atualizado_at, estado
`;

/**
 * Publica uma oferta. O predicado é a barreira, e não uma verificação anterior.
 *
 * Três condições no `WHERE`, e as três são o critério 4:
 *
 *   `categoria_restrita IS NULL`   um produto com categoria restrita **não
 *                                  publica** — e é a base que o recusa, não um
 *                                  `if` que alguém pode esquecer de escrever no
 *                                  próximo chamador;
 *   `estado <> 'arquivado'`        arquivar é terminal; republicar um arquivado
 *                                  era ressuscitar uma oferta que alguém
 *                                  retirou;
 *   `deleted_at IS NULL`           o soft delete do §5.6.
 *
 * Zero linhas afectadas é a resposta, e o módulo distingue as razões lendo a
 * linha depois — porque «não existe», «tem categoria restrita» e «está
 * arquivado» são recusas diferentes para quem opera.
 *
 * **A `OwnerConfirmation` não está no predicado**, e tem de ficar dito: ela é
 * verificada no módulo, antes desta instrução, porque não há coluna onde vive. A
 * `offer_terms` do §5.4 não tem onde guardar a confirmação do dono, e inventar-lhe
 * uma era escopo de outro ticket — o fluxo conversacional de `confirmar_dono` é
 * o KAM-046. O que fica provado por máquina é que uma publicação **sem**
 * confirmação válida falha; o que não fica é o rasto dela na tabela, e a linha de
 * `audit_log` é que o guarda.
 */
export const SQL_PUBLICAR = `
  UPDATE platform.offer_terms
     SET estado = 'publicado',
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2
     AND categoria_restrita IS NULL
     AND estado <> 'arquivado'
     AND deleted_at IS NULL
  RETURNING sku, estado, atualizado_at
`;

/** O dono tira da venda um produto publicado (KAM-643). Voltar a pô-lo é o `SQL_PUBLICAR`. */
export const SQL_RETIRAR_DA_VENDA = `
  UPDATE platform.offer_terms
     SET estado = 'pausado',
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2 AND estado = 'publicado' AND deleted_at IS NULL
`;

/**
 * A fotografia que o cliente vê (KAM-362), só num produto à venda. Não há evento: o índice não a guarda, e quem pesquisa lê-a na `v_oferta_viva`.
 *
 * Uma que o dono já tirou não volta (KAM-606), e a do dia da publicação não toma o lugar da que ele pôs depois no painel
 * (KAM-614). Nos dois casos fica o que lá está, e a cópia acabada de gravar marca-se para apagar.
 */
export const SQL_GRAVAR_FOTO = `
  WITH nova AS (SELECT $3::text AS chave)
  UPDATE platform.offer_terms
     SET foto_ref = CASE WHEN foto_ref IS NULL AND chave <> ALL (fotos_retiradas) THEN chave ELSE foto_ref END,
         fotos_retiradas = CASE WHEN foto_ref <> chave AND chave <> ALL (fotos_retiradas) THEN fotos_retiradas || chave
                                ELSE fotos_retiradas END,
         foto_por_apagar_at = CASE WHEN foto_ref <> chave OR chave = ANY (fotos_retiradas) THEN clock_timestamp()
                                   ELSE foto_por_apagar_at END,
         atualizado_at = clock_timestamp()
    FROM nova
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL AND estado = 'publicado'
  RETURNING sku
`;

/**
 * Renova o `stock_verificado_at` de um SKU. É o ajuste de stock do critério 5.
 *
 * **Não escreve a `stock_quantidade`**: o `kamba_app` não tem `UPDATE` nessa
 * coluna, de propósito (6C do KAM-277). Quem a escreve pelo dono é a
 * `SQL_DECLARAR_STOCK`, que corre antes desta e só com a `COM_STOCK_DO_DONO`
 * ligada (KAM-390). Este `UPDATE` escreve o modo e o instante da conferência.
 */
export const SQL_AJUSTAR_STOCK = `
  UPDATE platform.offer_terms
     SET stock_modo = $3,
         stock_verificado_at = now(),
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL
  RETURNING sku, stock_modo, stock_verificado_at, atualizado_at
`;

/**
 * O dono declara a quantidade de um SKU (KAM-390, a 5B do KAM-277).
 *
 * Pela função `platform.stock_declarar` da `0108`, que é quem tem o privilégio da
 * coluna. O tenant dela é o do contexto da transacção; o `tenant_id = $1` é o que
 * o repo-base exige, e aqui filtra o que a função devolve. Abaixo do reservado a
 * base recusa com `23514` (`offer_terms_stock_nao_sobrevende_ck`).
 */
export const SQL_DECLARAR_STOCK = `
  SELECT sku, stock_quantidade, stock_reservada
    FROM platform.stock_declarar($2::text, $3::bigint)
   WHERE tenant_id = $1
`;

/**
 * O dono escreve ou tira o código de barras (KAM-385). Corre depois de a linha estar trancada
 * e de o `SQL_CODIGO_EM_USO` não achar outro produto com ele.
 */
export const SQL_GRAVAR_CODIGO_DE_BARRAS = `
  UPDATE platform.offer_terms
     SET codigo_barras = $3,
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL
  RETURNING sku
`;

/**
 * O outro produto da loja que já tem este código. É o predicado do índice único da `0149`,
 * que decide se dois pedidos chegarem ao mesmo tempo.
 */
export const SQL_CODIGO_EM_USO = `
  SELECT sku
    FROM platform.offer_terms
   WHERE tenant_id = $1 AND sku <> $2
     AND lpad(codigo_barras, 14, '0') = lpad($3::text, 14, '0')
     AND deleted_at IS NULL AND estado <> 'arquivado'
`;

/** O artigo está repartido por pontos de stock (KAM-391)? O total dele só muda com os pontos. */
export const SQL_ARTIGO_REPARTIDO = `
  SELECT 1 FROM platform.stock_levels WHERE tenant_id = $1 AND sku = $2 LIMIT 1
`;

// ------------------------------------------------- KAM-099: o painel do dono

/*
 * A versão optimista de uma oferta, como texto **com os microssegundos**.
 *
 * O `atualizado_at` é a versão (KAM-099): a `offer_terms` não tem coluna
 * `version`, e criá-la era uma revisão de base de dados. Sai como texto porque o
 * `pg` de Node devolve um `timestamptz` como `Date`, e um `Date` tem
 * milissegundos — com o `clock_timestamp()` a escrever microssegundos, a versão
 * que voltasse do navegador nunca casava a da linha, e todas as escritas davam
 * conflito. Em UTC e com o `Z` escrito à mão, para não depender do `TimeZone`
 * da sessão.
 *
 * **Escrita por extenso nas duas leituras, e não interpolada**: a suite do
 * *gate* 8 lê o texto entre as crases (`ConsultaDoTypeScript`), e um `${...}`
 * chegava ao PostgreSQL tal e qual.
 */

/**
 * As ofertas de um tenant, para a lista do painel (KAM-099, critério 2).
 *
 * **Com a quantidade e a reserva da `0033`**, que a `offer_terms` tem e que
 * nenhuma outra leitura do módulo devolve. As arquivadas não entram: arquivar é
 * terminal, e uma linha que não se pode editar não pertence a uma lista de
 * edição. As combinações de um produto (KAM-389) estão na página dele. O `LIMIT $2` com uma linha a mais distingue «acabou» de «há mais».
 */
export const SQL_LISTAR_OFERTAS = `
  SELECT sku, nome, preco_tipo, preco_minor, currency, preco_valido_ate,
         stock_modo, stock_quantidade, stock_reservada, stock_verificado_at, codigo_barras,
         ficha_recusada_at IS NOT NULL AS ficha_por_corrigir,
         CASE WHEN estado IN ('rascunho', 'pausado') THEN platform.oferta_publicavel(tenant_id, sku, nome) END AS nome_por_aprovar,
         eixos IS NOT NULL AS com_variantes,
         categoria, categoria_restrita,
         estado, to_char(atualizado_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS versao
    FROM platform.offer_terms
   WHERE tenant_id = $1 AND deleted_at IS NULL AND estado <> 'arquivado' AND variante_de IS NULL
   ORDER BY nome, sku
   LIMIT $2
`;

/** Uma oferta, na mesma forma da lista. Para a releitura de um conflito. */
export const SQL_OFERTA_DO_PAINEL = `
  SELECT sku, nome, preco_tipo, preco_minor, currency, preco_valido_ate,
         stock_modo, stock_quantidade, stock_reservada, stock_verificado_at, codigo_barras,
         CASE WHEN estado IN ('rascunho', 'pausado') THEN platform.oferta_publicavel(tenant_id, sku, nome) END AS nome_por_aprovar,
         eixos IS NOT NULL AS com_variantes,
         foto_ref IS NOT NULL AS com_fotografia,
         categoria, categoria_restrita,
         estado, to_char(atualizado_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS versao
    FROM platform.offer_terms
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL
`;

/**
 * Muda o preço de uma oferta **com compare-and-set** sobre o `atualizado_at`.
 *
 * O predicado `atualizado_at = $5::timestamptz` **é** o CAS: com a versão velha,
 * a instrução casa zero linhas, e o módulo responde `conflito` com a releitura.
 * Corre sempre depois do `SQL_TERMOS_PARA_ESCRITA`, que tranca a linha — o
 * `FOR UPDATE` serializa as escritas e o predicado diz se a do chamador ainda é
 * sobre a linha que ele viu.
 *
 * ## Porque é que os cinco escritores da `offer_terms` passaram a `clock_timestamp()`
 *
 * O `now()` é o instante de **início da transacção**. Duas transacções que
 * comecem no mesmo microssegundo escrevem o mesmo `atualizado_at`, e então uma
 * escrita que chegou entre a leitura do dono e a gravação dele deixava a versão
 * igual — e o CAS deixava passar a escrita perdida. O `FOR UPDATE` **não** chega
 * para o impedir: serializa as duas transacções, mas a segunda escreve o seu
 * `now()`, que é anterior ao fim da primeira. O `clock_timestamp()` é avaliado
 * quando a linha é escrita, já com a tranca na mão, pelo que é posterior à
 * confirmação de quem escreveu antes. Medido pela leitura das cinco instruções
 * (`SQL_ACTUALIZAR_TERMOS`, `SQL_PUBLICAR`, `SQL_AJUSTAR_STOCK` e o
 * `SQL_RESERVAR` e o `SQL_DEVOLVER_STOCK` das reservas): todas escrevem o
 * `atualizado_at` na mesma instrução, e não há *trigger* que o escreva.
 *
 * O `preco_atualizado_at` só avança se o preço mudou, e quem o decide é o módulo
 * (`$6`), pela razão do `SQL_ACTUALIZAR_TERMOS`. Um `CASE` sobre `$3` e `$4` era
 * repetir marcadores, que a suite do *gate* 8 recusa. Quando o preço muda, o
 * `preco_valido_ate` limpa-se: o dono confirmou o preço agora, e uma validade
 * antiga fazia o `getOfferView` lê-lo como vencido.
 */
export const SQL_ALTERAR_OFERTA = `
  UPDATE platform.offer_terms
     SET preco_tipo = $3,
         preco_minor = $4,
         preco_atualizado_at = CASE WHEN $6::boolean THEN clock_timestamp()
                                    ELSE preco_atualizado_at END,
         preco_valido_ate = CASE WHEN $6::boolean THEN NULL
                                 ELSE preco_valido_ate END,
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2
     AND atualizado_at = $5::timestamptz
     AND estado <> 'arquivado'
     AND deleted_at IS NULL
  RETURNING sku
`;

/**
 * A pesquisa lexical mínima do critério 8. **Descartável**, e dito onde está.
 *
 * `similarity()` do `pg_trgm` e não `LIKE`: o critério pede pesquisa lexical, e
 * um `LIKE 'x%'` não encontra «sabão» a partir de «sabao» nem «arroz 5 kg» a
 * partir de «5kg arroz». O `%` é o operador de semelhança de trigramas, que usa
 * o índice `offer_terms_nome_trgm_idx` da revisão `0028`; o `similarity()` no
 * `ORDER BY` ordena, e o `LIMIT` é o tecto de cinco do critério.
 *
 * Só o que está **publicado**, porque um rascunho não se oferece a um cliente, e
 * só do tenant — pelo `tenant_id = $1` que o repo-base exige e pela RLS atrás.
 *
 * **Não devolve preço**, e é a parte que importa: o §6.2 do `docs/tecnica/02`
 * diz que o `search_catalog` «devolve candidatos (sku, nome) **sem preço no
 * ranking**», e quem quer o preço chama o `getOfferView`, que o formata com o
 * modo. Uma pesquisa que devolvesse `preco_minor` dava ao agente um número sem
 * modo ao lado — que é precisamente o que o validador de citação (KAM-032) existe
 * para apanhar.
 *
 * Isto sai no KAM-061 (`idx.candidatos`), e o contrato da porta não a expõe.
 */
export const SQL_PESQUISAR = `
  SELECT sku, nome
    FROM platform.offer_terms
   WHERE tenant_id = $1
     AND estado = 'publicado'
     AND deleted_at IS NULL AND variante_de IS NULL
     AND nome % $2
   ORDER BY similarity(nome, $3) DESC, nome
   LIMIT $4
`;

/**
 * A cotação válida de um `(contacto, sku, qty)`, ou nada (critério 6).
 *
 * **O `contact_id = $2` é o KAM-179, e faltava.** A cotação é **por contacto**,
 * por decisão do fundador de 2026-11-04: o `emitida_por` já é a coluna de quem a
 * emitiu, pelo que o `contact_id` ao lado dele é o cliente **para quem** o preço
 * foi dado, e não registo de quem o pediu. Sem este predicado, dentro do mesmo
 * tenant o contacto X que pedisse o mesmo `(sku, qty)` recebia o total negociado
 * para Y — e recebia-o no caminho que cobra, porque o `resolverLinha` do
 * `orders/cart.ts` faz a cotação **ganhar** ao `offer_terms`. A RLS não o
 * apanhava: os dois contactos são do mesmo tenant e a `tenant_iso` deixa passar
 * os dois. É o RR-01 outra vez — «a RLS protege de um `WHERE` esquecido, não de
 * código que escolha o contacto errado».
 *
 * **A expiração é por `valida_ate` e não pelo `estado`**: uma cotação vencida
 * não espera por varrimento para deixar de valer, e um estado só muda quando
 * alguém o muda. Por isso o predicado compara o instante — e compara-o com um
 * argumento (`$5`) e não com `now()`, para que o teste do critério 6 possa pôr a
 * fronteira numa igualdade exacta em vez de dormir.
 *
 * `qty` exacto e não `>=`: uma cotação é para uma quantidade, porque o
 * `preco_total_minor` é o total da linha e o desconto de quantidade é a razão de
 * existir a cotação. Dez unidades cotadas não dizem nada sobre três.
 *
 * A mais recente primeiro: se o dono cotou duas vezes, vale a última.
 *
 * **O índice não muda, e é deliberado.** O `price_quotes_vivas_idx` da revisão
 * `0028` é `(tenant_id, sku, valida_ate DESC) WHERE estado = 'emitida'`, e o
 * `contact_id` entra como filtro sobre o prefixo `(tenant_id, sku)` em vez de
 * entrar na chave: acrescentá-lo pedia uma revisão nova sobre uma migração já
 * fundida, e o número de cotações vivas por `(tenant, sku)` no Piloto não o
 * justifica. O custo disto é **NÃO VERIFICADO** — ver o KAM-179.
 */
export const SQL_COTACAO_VALIDA = `
  SELECT id, sku, qty, preco_total_minor, currency, valida_ate, estado
    FROM platform.price_quotes
   WHERE tenant_id = $1
     AND contact_id = $2
     AND sku = $3
     AND qty = $4
     AND estado = 'emitida'
     AND valida_ate > $5
   ORDER BY criado_at DESC
   LIMIT 1
`;

/**
 * Marca uma cotação como aceite. O único `UPDATE` que o `kamba_app` pode.
 *
 * **O `valida_ate > $4` é o critério 6 e faltava.** «Cotação expirada não é
 * aceite», diz o critério; a primeira versão desta instrução filtrava só por
 * `estado = 'emitida'`, e isso não bastava **pela razão que este módulo escreve
 * em todo o lado**: a expiração é por `valida_ate` e não pelo estado, e um
 * estado só muda quando alguém o muda. Uma cotação de Janeiro com
 * `estado='emitida'` passava a `aceite` em Novembro — o `getValidQuote` já não
 * a oferecia, e a transição que o critério proíbe acontecia pelo lado. Apanhado
 * pela revisão adversarial, que usou contra a instrução o argumento que o
 * comentário ao lado dela já fazia.
 *
 * **O `contact_id = $2` é o KAM-179, e aqui fecha uma escalada de leitura para
 * escrita.** O `getValidQuote` devolve o `id` da cotação; sem este predicado, o
 * contacto X que lesse a cotação de Y ficava com o `id` dela e punha-a a
 * `aceite` — não é só fuga de leitura dentro do tenant, é transição de estado
 * cruzada. Corrigir a leitura sozinha deixava a escrita a depender de o `id`
 * nunca chegar a X por outra via (um registo, uma sessão anterior), e uma
 * barreira que depende disso não é uma barreira.
 *
 * O instante vai como argumento e não é `now()`, pela razão do
 * `SQL_COTACAO_VALIDA`: para que o teste possa pôr a fronteira numa igualdade
 * exacta em vez de dormir.
 */
export const SQL_ACEITAR_COTACAO = `
  UPDATE platform.price_quotes
     SET estado = 'aceite'
   WHERE tenant_id = $1 AND contact_id = $2 AND id = $3
     AND estado = 'emitida'
     AND valida_ate > $4
  RETURNING id, estado
`;

/**
 * Escreve uma linha de auditoria pela porta documentada do KAM-012.
 *
 * `platform.audit_append`, e não um `INSERT` directo: a função é «a porta
 * documentada» daquele ticket, e o `criado_at`, o `prev_hash` e o `row_hash` são
 * escritos pelo *trigger* `audit_encadear` e **não** por quem insere — sem isso,
 * quem tem `INSERT` forja uma linha correctamente encadeada com a data que
 * quiser.
 *
 * Não devolve nada, de propósito: um `RETURNING` lê, e dar `SELECT` no
 * `row_hash` a quem escreve abria uma excepção ao critério 9 do KAM-012.
 *
 * **Este módulo é o primeiro chamador em produção.** O KAM-012 registou, em
 * `specs/tickets/KAM-012.md` e em `docs/auditoria.md`, que «nada chama
 * `audit_append` em produção»; passa a chamar. O `kamba_app` tem `EXECUTE` nela
 * e **não** tem `SELECT` em `audit_log`, que é a assimetria desenhada.
 *
 * **Corre em `READ COMMITTED`**, que é a omissão do PostgreSQL. O
 * `audit_append` serializa a cadeia por tenant, e sob `REPEATABLE READ` duas
 * escritas concorrentes dão `40001` e a segunda perde-se. Nenhuma operação deste
 * módulo muda o nível de isolamento.
 *
 * O `sha256()` é da base e não do Node: o `payload_hash` tem de ter 32 bytes
 * (`audit_log_hashes_sha256`), e calcular o SHA em JavaScript obrigava a passar
 * um `bytea` pela fronteira do driver para obter exactamente o mesmo valor que a
 * base calcula sozinha a partir do texto.
 *
 * `convert_to` e não `::bytea` (KAM-454): a conversão directa lê a `\` como escape. Um nome com aspas, que no texto
 * leva uma `\"`, era recusado pela base e desfazia a escrita.
 */
export const SQL_AUDITAR = `
  SELECT platform.audit_append(
    $1::uuid, $2, $3, $4, $5, $6, $7, sha256(convert_to($8, 'UTF8'))
  )
`;

/**
 * Emite um evento pelo outbox. O envelope **constrói-se em SQL**.
 *
 * `platform.evt_emitir`, como em todos os produtores deste repositório: não há
 * construtor de envelope em TypeScript, de propósito, para não haver duas fontes
 * para a mesma forma (KAM-005, ADR-009). A emissão corre **na transacção de quem
 * chama** — a escrita e o evento entram ou não entram juntos, que é o que faz do
 * outbox um outbox e não um segundo sistema a precisar de reconciliação.
 *
 * É a mesma cadeia que o `servicos/consultas.ts` usa, com os mesmos oito
 * argumentos e os mesmos *casts*.
 */
export const SQL_EMITIR = `
  SELECT platform.evt_emitir(
    $1, $2::smallint, $3::uuid, $4, $5, $6::jsonb, $7, $8::text[]
  ) AS event_id
`;

// ------------------------------------------- KAM-390: a importação por CSV

/**
 * A importação mais recente do tenant, sem as linhas do ficheiro.
 *
 * A `parada` diz que está em curso e que ninguém lhe mexe há 30 s: o processo que
 * a aplicava caiu, e quem a lê retoma-a. O relógio é o da base, que é quem
 * escreveu o `atualizado_at`.
 */
export const SQL_ULTIMA_IMPORTACAO = `
  SELECT id, ficheiro_sha256, publicar, confirmar_variacao, total, proxima,
         criadas, actualizadas, iguais, por_publicar, relatorio, estado,
         criado_por, criado_at, concluida_at,
         (estado = 'em_curso'
          AND atualizado_at < clock_timestamp() - interval '30 seconds') AS parada
    FROM platform.catalog_imports
   WHERE tenant_id = $1
   ORDER BY criado_at DESC
   LIMIT 1
`;

/** A importação mais recente deste ficheiro (`$2`), nas colunas da `SQL_ULTIMA_IMPORTACAO`. */
export const SQL_ULTIMA_IMPORTACAO_DO_FICHEIRO = SQL_ULTIMA_IMPORTACAO.replace(
  "WHERE tenant_id = $1",
  "WHERE tenant_id = $1 AND ficheiro_sha256 = $2",
);

/** Os produtos que não estão à venda, para o mesmo ficheiro só tratar desses (KAM-500). */
export const SQL_SKUS_EM_RASCUNHO = `
  SELECT sku FROM platform.offer_terms WHERE tenant_id = $1 AND estado = 'rascunho' AND deleted_at IS NULL`;

/**
 * O que falta aplicar de uma importação em curso. Lê-se uma vez por retoma.
 *
 * `antiga` é uma importação carregada há mais de 15 minutos (***proposta***): o que
 * o ficheiro diz de um produto que mudou depois disso já não se aplica.
 */
export const SQL_LINHAS_DA_IMPORTACAO = `
  SELECT linhas, total, proxima, publicar, confirmar_variacao, criado_por, criado_at,
         criado_at < clock_timestamp() - interval '15 minutes' AS antiga
    FROM platform.catalog_imports
   WHERE tenant_id = $1 AND id = $2 AND estado = 'em_curso'
`;

/** Se a oferta `$2` mudou depois de a importação `$3` ter sido carregada. */
export const SQL_MUDOU_DEPOIS_DA_IMPORTACAO = `
  SELECT o.sku
    FROM platform.offer_terms o
    JOIN platform.catalog_imports i ON i.tenant_id = o.tenant_id AND i.id = $3
   WHERE o.tenant_id = $1 AND o.sku = $2 AND o.atualizado_at > i.criado_at
`;

/**
 * Tranca a importação para aplicar uma linha. **Sem as `linhas`**: é uma leitura
 * por linha do ficheiro, e trazer o ficheiro inteiro em cada uma era quadrático.
 */
export const SQL_TRANCAR_IMPORTACAO = `
  SELECT proxima
    FROM platform.catalog_imports
   WHERE tenant_id = $1 AND id = $2 AND estado = 'em_curso'
     FOR UPDATE
`;

/** Avança a marca de progresso, na transacção que aplicou a linha. */
export const SQL_AVANCAR_IMPORTACAO = `
  UPDATE platform.catalog_imports
     SET proxima = proxima + 1,
         criadas = criadas + $3::int,
         actualizadas = actualizadas + $4::int,
         iguais = iguais + $5::int,
         por_publicar = por_publicar + $6::int,
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND id = $2
  RETURNING proxima
`;

/** Regista uma linha recusada e avança. `$3` é uma lista `jsonb` com uma entrada. */
export const SQL_RECUSAR_LINHA_DA_IMPORTACAO = `
  UPDATE platform.catalog_imports
     SET proxima = proxima + 1,
         relatorio = relatorio || $3::jsonb,
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND id = $2
  RETURNING proxima
`;

/** Fecha a importação e larga o ficheiro. Só com todas as linhas passadas. */
export const SQL_CONCLUIR_IMPORTACAO = `
  UPDATE platform.catalog_imports
     SET estado = 'concluida',
         linhas = NULL,
         concluida_at = clock_timestamp(),
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND id = $2 AND estado = 'em_curso' AND proxima = total
  RETURNING id
`;

/** `23514`: violação de `CHECK`. É o `offer_terms_preco_ck` do critério 1. */
export const SQLSTATE_CHECK = "23514";

/** `23503`: violação de chave estrangeira. É a FK composta do contacto. */
export const SQLSTATE_FK = "23503";

/** `23505`: violação de unicidade. É a chave `(tenant_id, sku)`. */
export const SQLSTATE_UNICIDADE = "23505";
