/**
 * As cadeias SQL das reservas, confrontadas contra PostgreSQL pelo gate 8.
 *
 * Não são uma cópia de nada: a suite `db/tests_encomendas/` lê estas constantes
 * **deste ficheiro** e corre-as contra a base, pelo `ConsultaDoTypeScript` de
 * `db/tests/base.py`. A razão está escrita no `db/tests_produtos/consultas.py`:
 * uma cópia prova que a cópia funciona, e a revisão adversarial do KAM-009
 * descobriu SQL de biblioteca que nunca corria contra base nenhuma.
 *
 * O `$1` é o `tenant_id` em todas, pela razão que o `../orders/consultas.ts`
 * escreve: o repo-base do KAM-042 **exige** o filtro de tenant imediatamente
 * depois do primeiro `WHERE`, e sem ele a consulta não chega à base
 * (`com_repo_filtro_em_falta_total`). É redundante com a RLS de propósito — o
 * RR-01 de `seguranca/riscos_residuais.md` diz que ela «protege de um `WHERE`
 * esquecido, não de código que escolha o tenant errado».
 *
 * ## O `SQL_RESERVAR` é o critério 1, e **não leva `FOR UPDATE`**
 *
 * Esta é a decisão central do ticket, e é uma medição e não um gosto.
 *
 * Os *Detalhes Técnicos* do bloco dão a reserva atómica como
 * `UPDATE … SET reservada = reservada + :q WHERE quantidade - reservada >= :q`,
 * e os *Testes Requeridos* pedem `FOR UPDATE SKIP LOCKED` — mas isso é para o
 * **varrimento**, que é outra consulta (ver o `SQL_VENCIDAS`). Para a reserva,
 * um `SELECT … FOR UPDATE` seguido de `UPDATE` faz o mesmo trabalho em duas
 * viagens:
 *
 * > Sob `READ COMMITTED` a segunda transacção espera pela primeira na tranca da
 * > linha e **reavalia** o `WHERE` sobre o valor novo dela.
 *
 * É a medição que o `db/tests_encomendas/test_concorrencia.py` do KAM-044 pagou
 * e escreveu para o predicado do estado («o predicado do estado, sozinho,
 * serializa»), e vale letra por letra para a aritmética. Mil tentativas
 * paralelas sobre stock 10 escrevem dez linhas e novecentas e noventa escrevem
 * zero, sem nenhuma esperar por nada.
 *
 * **O que não serializa é ler num comando e escrever noutro com o valor lido**,
 * e é exactamente essa a mutação do canário em
 * `db/tests_encomendas/test_reservas.py`. Sem o predicado dentro do próprio
 * `UPDATE`, mil tentativas sobrevendem — e o `CHECK`
 * `offer_terms_stock_nao_sobrevende_ck` da revisão `0033` é que transforma essa
 * sobrevenda num erro ruidoso em vez de uma promessa falsa.
 *
 * ## O nulo da quantidade decide-se pelo `stock_modo`, e é o *fail-closed*
 *
 * ```sql
 * stock_quantidade - stock_reservada >= $3
 *   OR (stock_quantidade IS NULL AND stock_modo <> 'garantido')
 * ```
 *
 * Nulo é «quantidade não declarada», que é o estado de toda a Fase 0 para quem
 * nunca declarou stock, e o que ele significa **depende do modo**:
 *
 * ```text
 * indicativo / confirmar_dono + nulo   reserva e NÃO limita   (critério 8)
 * garantido                   + nulo   RECUSA                 (fail-closed)
 * ```
 *
 * O critério 8 manda o `indicativo` «reservar internamente sem promessa de
 * exclusividade» — a reserva é contada (o `stock_reservada` sobe) e não é
 * limitada, que é precisamente «sem promessa». Mas um `garantido` **promete**
 * exclusividade, e prometê-la sobre um número que ninguém declarou era a
 * promessa sem nada que a cumpra: recusa-se.
 *
 * ## Porque é que isto está aqui e não num `CHECK` da `offer_terms`
 *
 * **Esteve, e foi um defeito que a revisão adversarial mediu.** A primeira
 * versão desta revisão punha um `offer_terms_stock_garantido_exige_quantidade_ck`
 * na tabela: `stock_modo <> 'garantido' OR stock_quantidade IS NOT NULL`. Era
 * uma barreira **retroactiva sobre a tabela de outro ticket** (a `offer_terms` é
 * do KAM-043) **sem o caminho de escrita que a satisfaz** — nada no repositório
 * escreve `stock_quantidade`, e o `upsertProductDraft` não a tem.
 *
 * O custo, medido: `python db/gate_bd.py --suite tests_produtos` →
 * `Ran 63 tests / FAILED (failures=1, errors=34)`, todos `23514` naquele
 * `CHECK`, porque o `criar_oferta` daquela suite nasce `garantido`. E, pior do
 * que a suite: o `upsertProductDraft` com `stockModo: "garantido"` passava a
 * falhar **sempre**, isto é, este ticket inutilizava uma operação de outro.
 *
 * O invariante não se perdeu — **mudou de sítio, para onde o risco está**. O que
 * importa não é «a linha não pode existir»: é «não se reserva contra uma
 * promessa sem número», e isso é uma propriedade da **reserva** e não da oferta.
 * Aqui não custa escrita nenhuma a ninguém, e o efeito para o cliente é o mesmo:
 * `OUT_OF_STOCK`.
 *
 * **O que fica em aberto, com credor:** não há caminho para o dono declarar a
 * quantidade. O `upsertProductDraft` precisa de `stockQuantidade` no
 * `ProductDraft`, e isso é alargar a operação do **KAM-043/KAM-049** — fora do
 * escopo que o *handoff* deste bloco fixa. Até lá, um SKU `garantido` não é
 * reservável, que é o lado seguro.
 */

/**
 * Lê os termos de stock de um SKU, para decidir a reserva. **Sem tranca.**
 *
 * O `deleted_at IS NULL` está no predicado e não na aplicação: um SKU sob
 * *soft delete* (§5.6) não se reserva, e deixar isso ao chamador era deixá-lo
 * esquecer-se — a mesma escolha do `SQL_LER` do `../orders/consultas.ts`.
 */
export const SQL_LER_OFERTA = `
  SELECT sku, nome, stock_modo, stock_quantidade, stock_reservada, estado
    FROM platform.offer_terms
   WHERE tenant_id = $1 AND sku = $2 AND deleted_at IS NULL
`;

/**
 * **O critério 1.** Promete `$3` unidades do SKU `$2`, ou não casa linha nenhuma.
 *
 * Ver a nota do módulo para a razão de não levar `FOR UPDATE` e para o que o
 * `IS NULL` significa. O `RETURNING` traz o estado de depois porque quem chama
 * precisa dele para a linha da reserva e para o evento, e uma segunda leitura
 * via a linha de outra transacção. Um produto com variantes (KAM-389) não se reserva: reserva-se a combinação,
 * e só à venda. O dono pode tirá-la enquanto a encomenda espera pela linha dela, e o estado lido antes já não vale.
 */
export const SQL_RESERVAR = `
  UPDATE platform.offer_terms
     SET stock_reservada = stock_reservada + $3,
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2
     AND deleted_at IS NULL AND eixos IS NULL
     AND (variante_de IS NULL OR estado = 'publicado')
     AND (stock_quantidade - stock_reservada >= $3
          OR (stock_quantidade IS NULL AND stock_modo <> 'garantido'))
  RETURNING sku, stock_modo, stock_quantidade, stock_reservada
`;

/**
 * O que está livre de um artigo em cada ponto de stock (KAM-391), e onde a encomenda se levanta.
 *
 * Lê-se **depois** do `SQL_RESERVAR`, com a oferta já trancada: quem mexe num ponto tranca-a
 * primeiro, pelo que estes números não mudam até ao fim da transacção. Sem linhas, o artigo não
 * está repartido.
 */
export const SQL_LIVRES_POR_PONTO = `
  SELECT n.ponto_id, n.quantidade - n.reservada AS livres,
         o.levantamento_ponto_id IS NULL
           OR p.levantamento_ponto_id IS NOT DISTINCT FROM o.levantamento_ponto_id AS serve
    FROM platform.stock_levels n
    JOIN platform.stock_points p ON p.tenant_id = n.tenant_id AND p.id = n.ponto_id
    JOIN platform.orders_mirror o ON o.tenant_id = n.tenant_id AND o.id = $3
   WHERE n.tenant_id = $1 AND n.sku = $2
   ORDER BY livres DESC, n.ponto_id
`;

/**
 * Devolve `$3` unidades ao SKU `$2`. O inverso exacto do `SQL_RESERVAR`.
 *
 * O predicado `stock_reservada >= $3` não é defensivo a mais: é o que impede o
 * `stock_reservada` de descer abaixo de zero se dois *workers* varrerem a mesma
 * reserva. A barreira a sério é o `stock_reservations_estado_terminal` da
 * `0033` — que faz da segunda libertação um não-evento —, e este predicado é a
 * segunda, para o caso de alguém devolver stock sem passar pela reserva.
 *
 * O `offer_terms_stock_reservada_ck` da `0033` é a terceira, e essa não se
 * contorna: a transacção falha.
 */
export const SQL_DEVOLVER_STOCK = `
  UPDATE platform.offer_terms
     SET stock_reservada = stock_reservada - $3,
         atualizado_at = clock_timestamp()
   WHERE tenant_id = $1 AND sku = $2
     AND stock_reservada >= $3
  RETURNING sku, stock_quantidade, stock_reservada
`;

/** As reservas de uma encomenda, pela ordem das linhas. */
export const SQL_LER_RESERVAS = `
  SELECT id, order_id, line_no, sku, qty, estado, motivo, expira_at,
         confirmada_at, version
    FROM platform.stock_reservations
   WHERE tenant_id = $1 AND order_id = $2
   ORDER BY line_no, parte
`;

/**
 * **O critério 5 e o 6, lado `consumida`**, e desde o KAM-279 **pela função da
 * base** `platform.stock_consumir_reservas` (revisão `0094`, 6B do KAM-277).
 *
 * A função passa a `consumida` as reservas `ativa` da encomenda e desce a
 * `stock_quantidade` e a `stock_reservada` delas do mesmo número, na transacção
 * de quem chama. A aplicação não tem `UPDATE` na `stock_quantidade`; tem só
 * `EXECUTE` aqui. O `estado = 'ativa'` dentro dela é a idempotência do critério
 * 4: a segunda chamada consome zero e desce zero.
 *
 * O `WHERE tenant_id = $1` é o filtro do repo-base sobre as linhas devolvidas,
 * que são `stock_reservations`: a função já só vê o tenant do contexto.
 */
export const SQL_CONSUMIR = `
  SELECT id, line_no, sku, qty, estado, expira_at, confirmada_at, version
    FROM platform.stock_consumir_reservas($2)
   WHERE tenant_id = $1
`;

/**
 * Tranca o que uma libertação vai mexer (KAM-391): as reservas activas da encomenda, e depois as
 * ofertas delas pela ordem com que a criação as tranca (`COLLATE "C"`, a do `sort` do JavaScript).
 *
 * O `SQL_LIBERTAR` não tem ordem, e o gatilho do ponto tranca a oferta reserva a reserva. Repartir um
 * artigo muda-lhe as reservas de sítio na tabela, e a ordem deixava de ser a da criação: uma
 * encomenda nova de dois artigos cruzava-se com a libertação de outra, e a base matava uma delas.
 */
export const SQL_TRANCAR_PARA_LIBERTAR = `
  WITH activas AS MATERIALIZED (
    SELECT sku FROM platform.stock_reservations
     WHERE tenant_id = $1 AND order_id = $2 AND estado = 'ativa'
     ORDER BY id FOR UPDATE
  )
  SELECT 1 FROM platform.offer_terms
   WHERE tenant_id = $1 AND sku IN (SELECT sku FROM activas)
   ORDER BY sku COLLATE "C" FOR UPDATE
`;

/**
 * Tranca as ofertas de toda a encomenda, pela mesma ordem (KAM-501), incluindo as das reservas já
 * libertadas. É para quem lhe mexe em duas vezes na mesma transacção: o pagamento tardio volta a
 * reservar umas linhas e depois consome todas, e ficava com a segunda na mão à espera da primeira.
 */
export const SQL_TRANCAR_OFERTAS_DA_ENCOMENDA = `
  SELECT 1 FROM platform.offer_terms
   WHERE tenant_id = $1
     AND sku IN (SELECT sku FROM platform.stock_reservations WHERE tenant_id = $1 AND order_id = $2)
   ORDER BY sku COLLATE "C" FOR UPDATE
`;

/**
 * **O critério 6, lado `libertada`.** Liberta as reservas activas com motivo.
 *
 * O motivo entra por `$3` e o domínio dele é o
 * `stock_reservations_motivo_ck` da `0033`, que são os três do critério. O
 * `RETURNING` traz `(sku, qty)` porque é o que quem chama precisa para devolver
 * o stock — e traz **só as que mudaram**, que é o que faz da segunda execução
 * um não-evento.
 */
export const SQL_LIBERTAR = `
  UPDATE platform.stock_reservations
     SET estado = 'libertada',
         motivo = $3,
         libertada_at = now(),
         version = version + 1,
         atualizado_at = now()
   WHERE tenant_id = $1 AND order_id = $2 AND estado = 'ativa'
  RETURNING id, line_no, sku, qty, estado, expira_at, confirmada_at, version
`;

/**
 * Liberta **uma** reserva pelo seu `id`, com CAS por `version`.
 *
 * É a forma que o varrimento usa, e a diferença face ao `SQL_LIBERTAR` é o CAS:
 * o *job* repetível e o *delayed job* da mesma reserva podem correr ao mesmo
 * tempo (critério 4), e o `version = $4` faz com que **um** deles escreva. O
 * `estado = 'ativa'` sozinho já serializava por reavaliação do `WHERE`, pela
 * medição do KAM-044; o que o `version` acrescenta é apanhar o ciclo, e aqui
 * não há ciclo possível — uma reserva terminal não volta a `ativa`. Fica
 * **mesmo assim**, porque o custo é zero e porque a propriedade «uma reserva
 * muda uma vez por versão» é o que o `stock_reserva_exige_version` impõe.
 */
export const SQL_LIBERTAR_UMA = `
  UPDATE platform.stock_reservations
     SET estado = 'libertada',
         motivo = $3,
         libertada_at = now(),
         version = version + 1,
         atualizado_at = now()
   WHERE tenant_id = $1 AND id = $2 AND estado = 'ativa' AND version = $4
  RETURNING id, order_id, line_no, sku, qty, estado, version
`;

/**
 * **O critério 3.** O `charge.issued` fixa o `expira_at` e marca a confirmação.
 *
 * O `confirmada_at IS NULL` no predicado é a idempotência: um `charge.issued`
 * entregue duas vezes (o que o EVT permite — entrega é «pelo menos uma vez»)
 * fixa o prazo uma vez. Sem ele, a segunda entrega estendia o prazo outra vez,
 * e uma reserva de 48 h entregue três vezes durava 144 h — acima do tecto de
 * 72 h do critério 7, por um caminho que não passa pelo `extendReservation`.
 *
 * ## E o tecto está aqui também, porque o módulo não o pode medir
 *
 * **Achado da revisão adversarial, e era um buraco real.** O `confirmada_at IS
 * NULL` fecha a entrega **repetida** e não fecha a **primeira entrega tardia**:
 * sem agendador (KAM-071) uma reserva provisória fica `ativa` indefinidamente,
 * e um `charge.issued` que chegue `T` horas depois dava-lhe 72 h **a contar de
 * então** — vida total `T + 72 h + 15 min`.
 *
 * O `prazoDoEvento` do `./consumers.ts` não podia fechá-lo: ele ancora o tecto
 * em `agora`, porque é o único instante que tem — **o `criado_at` da reserva
 * está na base e não no evento**. Por isso o tecto é do predicado, como no
 * `SQL_ESTENDER`: é aqui que `criado_at` existe. Um prazo acima dele casa zero
 * linhas, e o módulo lê isso como recusa.
 *
 * O `$4` é o tecto como intervalo, e é o **mesmo** nos dois: `72 h + 15 min`.
 * A folga entra no tecto porque o critério 2 a põe **por cima** do
 * `fim_validade_cobranca` (`expira_at = min(now+ttl, now+72h) + 15 min`), pelo
 * que uma reserva criada com TTL de 72 h nasce com `criado_at + 72 h 15 min`.
 * Com o tecto em `72 h` secas — como a primeira versão escrevia — essa reserva
 * tinha `expira_at` **acima** do próprio tecto, e o `SQL_ESTENDER` nunca podia
 * suceder sobre ela: os dois predicados eram incompatíveis.
 */
export const SQL_CONFIRMAR = `
  UPDATE platform.stock_reservations
     SET expira_at = $3::timestamptz,
         confirmada_at = now(),
         version = version + 1,
         atualizado_at = now()
   WHERE tenant_id = $1 AND order_id = $2 AND estado = 'ativa'
     AND confirmada_at IS NULL
     AND $3::timestamptz <= criado_at + $4::interval
  RETURNING id, line_no, sku, qty, expira_at, confirmada_at, version
`;

/**
 * **O critério 7.** Prolonga o prazo, e só dentro do tecto.
 *
 * O tecto de 72 h é imposto **duas vezes**, e as duas são necessárias: aqui,
 * contra o `criado_at` da própria reserva, para que a recusa chegue como erro
 * de domínio; e no módulo, que valida o pedido antes de o enviar. O que esta
 * consulta acrescenta ao módulo é que o tecto é medido contra a base e não
 * contra o relógio de quem chama — dois `extendReservation` sucessivos de 36 h
 * cada passavam a validação do módulo um a um e somavam 72 h sobre uma reserva
 * que já tinha 48.
 *
 * O `confirmada_at IS NOT NULL` é a outra metade do critério: «só em
 * `aguarda_pagamento` … e exige cobrança com validade correspondente». Uma
 * reserva provisória não tem cobrança, pelo que não se estende — espera pelo
 * `charge.issued`.
 */
export const SQL_ESTENDER = `
  UPDATE platform.stock_reservations
     SET expira_at = $3::timestamptz,
         version = version + 1,
         atualizado_at = now()
   WHERE tenant_id = $1 AND order_id = $2 AND estado = 'ativa'
     AND confirmada_at IS NOT NULL
     AND $3::timestamptz > expira_at
     AND $3::timestamptz <= criado_at + $4::interval
  RETURNING id, line_no, sku, qty, expira_at, confirmada_at, version
`;

/**
 * **O critério 4.** As reservas vencidas, com `FOR UPDATE SKIP LOCKED`.
 *
 * Aqui o `FOR UPDATE` **é** a escolha certa, ao contrário do `SQL_RESERVAR`, e
 * a razão é que a pergunta é outra: o varrimento não compete pela mesma linha,
 * **reparte** linhas entre *workers*. O `SKIP LOCKED` é o que faz dos «dois
 * *workers* a varrer em simultâneo» dos *Testes Requeridos* dois conjuntos
 * disjuntos em vez de um a esperar pelo outro.
 *
 * **Sem filtro de tenant, e é a única consulta deste módulo assim.** O
 * varrimento corre por toda a base como *job*, com o `kamba_batch`, que tem
 * `BYPASSRLS` por atributo — e por isso **não** passa pelo repo-base, que
 * recusaria a consulta por não ter `tenant_id = $1`. O `tenant_id` sai no
 * `SELECT` porque quem liberta precisa dele para devolver o stock ao SKU certo.
 *
 * O índice que a serve é o `stock_reservations_expira_idx` da `0033`, parcial
 * no `estado = 'ativa'`.
 */
export const SQL_VENCIDAS = `
  SELECT id, tenant_id, order_id, line_no, sku, qty, expira_at, confirmada_at,
         version
    FROM platform.stock_reservations
   WHERE estado = 'ativa' AND expira_at <= $1::timestamptz
   ORDER BY expira_at
   LIMIT $2
     FOR UPDATE SKIP LOCKED
`;

/**
 * A contagem de reservas activas por tenant: a caixa 5 da Definition of Done.
 *
 * Sem filtro de tenant, pela razão do `SQL_VENCIDAS`: é uma medida de
 * plataforma, lida pelo `kamba_batch`. O que ela **não** é é uma consulta de
 * aplicação — um papel sujeito a RLS que a corresse via só o seu tenant, e a
 * métrica saía com o valor de quem a pediu.
 */
export const SQL_ACTIVAS_POR_TENANT = `
  SELECT tenant_id, count(*) AS activas
    FROM platform.stock_reservations
   WHERE estado = 'ativa'
   GROUP BY tenant_id
   ORDER BY tenant_id
`;

/**
 * O `reservation_release_lag` do critério 4: o atraso de cada libertação.
 *
 * Mede-se **sobre a base e não no processo**, e a diferença é o que o critério
 * pede: «p99 ≤ 60 s» é sobre o intervalo entre o instante em que a reserva
 * venceu e o instante em que foi libertada, e o processo que a libertou só sabe
 * do segundo. Um *job* que arrancasse atrasado media zero e dizia que estava
 * dentro do prazo.
 *
 * Em segundos, e não em milissegundos: o critério está em segundos, e o
 * `EXTRACT(EPOCH …)` devolve segundos com fracção.
 */
export const SQL_ATRASO_DA_LIBERTACAO = `
  SELECT EXTRACT(EPOCH FROM (libertada_at - expira_at)) AS atraso_s
    FROM platform.stock_reservations
   WHERE estado = 'libertada' AND motivo = 'expirada'
     AND libertada_at >= $1::timestamptz
   ORDER BY atraso_s
`;

/**
 * As que a suite exercita contra a base, para o ensaio de cobertura do contrato.
 *
 * **Nos dois sentidos**, como o `EXERCITADAS` do `db/tests_encomendas/`: uma
 * consulta do módulo que ninguém exercite entra sem ser provada, e um nome
 * nesta lista que o módulo não tenha é uma declaração morta. Foi assim que o
 * `SQL_GRELHA` do KAM-047 chegou com um defeito que nenhuma bateria tocava.
 */
export const CONSULTAS_DAS_RESERVAS = [
  "SQL_LER_OFERTA",
  "SQL_RESERVAR",
  "SQL_LIVRES_POR_PONTO",
  "SQL_DEVOLVER_STOCK",
  "SQL_LER_RESERVAS",
  "SQL_CONSUMIR",
  "SQL_TRANCAR_PARA_LIBERTAR",
  "SQL_TRANCAR_OFERTAS_DA_ENCOMENDA",
  "SQL_LIBERTAR",
  "SQL_LIBERTAR_UMA",
  "SQL_CONFIRMAR",
  "SQL_ESTENDER",
  "SQL_VENCIDAS",
  "SQL_ACTIVAS_POR_TENANT",
  "SQL_ATRASO_DA_LIBERTACAO",
] as const;
