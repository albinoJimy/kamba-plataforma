"""Base comum dos testes do gate 8.

Estes testes sao **destrutivos**: fazem `downgrade base`, que apaga o schema
`platform`. Por isso ha um trinco, e ele nao e opcional:

    a base tem de se chamar exactamente `kamba_gate8`.

`db/gate_bd.py` cria uma base com esse nome num PostgreSQL descartavel. Apontar
estes testes a `kamba_platform` — por engano num `.env`, por uma variavel
herdada da shell — faz a suite recusar-se a correr em vez de apagar a base de
desenvolvimento.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

import bootstrap
import ligacao

DB = Path(__file__).resolve().parents[1]
BASE_DESCARTAVEL = "kamba_gate8"

#: O que a revisao 0001 cria em `platform`.
TABELAS_0001 = ("entitlements", "tenant_channels", "tenants")

#: O que a revisao 0003 (KAM-008) acrescenta: identidade de contacto.
TABELAS_0003 = ("contact_deks", "contact_endpoints", "contacts", "hmac_key_versions")

#: O que a revisao 0004 (KAM-005) acrescenta: outbox, sequencia por agregado,
#: subscricoes e o arquivo de eventos. O `events_log_default` esta aqui porque
#: o `pg_tables` lista a particao (`relkind` 'r') ao lado da particionada
#: ('p'): sao duas linhas do catalogo, e a lista e do catalogo.
TABELAS_0004 = (
    "events_log",
    "events_log_default",
    "events_outbox",
    "evt_agregado_seq",
    "evt_subscricoes",
)

#: As quatro tabelas do consumo idempotente (KAM-006, revisao 0005).
TABELAS_0005 = (
    "events_consumed",
    "events_dlq",
    "evt_acoes",
    "evt_dlq_aprovacoes",
)

#: Tudo o que existe em `platform` em `head`, por ordem alfabetica. Lista
#: fechada: uma tabela a mais (encomendas, pagamentos, consumidores) e escopo de
#: outro ticket, e entra aqui pela mao de quem a criar.
#: O que a revisao 0006 (KAM-012) acrescenta: o registo de auditoria e a
#: cabeca da cadeia de hash de cada tenant.
TABELAS_0006 = ("audit_heads", "audit_log")

#: O que a revisao 0007 (KAM-009) acrescenta: o contador de uso por periodo e
#: o livro que torna o consumo idempotente.
TABELAS_0007 = ("tenant_usage", "usage_ledger")

#: O que a revisao 0008 (KAM-013) acrescenta: o registo dos webhooks da Meta
#: que chegaram, e a quarentena dos que nao se conseguiu encaminhar.
#:
#: Sao as duas unicas tabelas de `platform` **sem `tenant_id`** fora das de
#: referencia: o GWY e o endpoint unico da Meta e o tenant so nasce no CHR
#: (KAM-014). A revisao `0008` escreve a razao, e por isso tambem nao ha
#: entrada em `ci/rls_exceptions.yaml` — o teste X-05 descobre as tabelas a
#: isolar **pela coluna `tenant_id`**, que estas nao tem.
TABELAS_0008 = ("inbound_events", "unrouted_events")

#: O que a revisao 0009 (KAM-014) acrescenta: a conversa entre um contacto e um
#: canal.
#:
#: E a **primeira** tabela do caminho do webhook com `tenant_id` — o tenant
#: nasce no CHR, que corre depois da escrita das duas de cima —, e por isso a
#: primeira que o teste X-05 do gate 6 descobre pela coluna e a primeira com
#: politica `tenant_iso`.
TABELAS_0009 = ("conversations",)

#: O que a revisao 0010 (KAM-015) acrescenta: a saida de canal.
#:
#: Duas, e a ordem de criacao importa — a `outbound_messages` referencia a
#: `conversations` da `0009` e a `message_templates` nao referencia nenhuma das
#: duas. No `downgrade` cai a de envios primeiro, por isso.
TABELAS_0010 = ("message_templates", "outbound_messages")

#: O que a revisao 0011 (KAM-019) acrescenta: a passagem a humano.
#:
#: Duas, e a ordem de criacao importa — a `handoffs` referencia a
#: `conversations` da `0009` por FK composta, e a `handoff_accounts` nao
#: referencia nenhuma das duas. No `downgrade` caem pela ordem inversa da
#: criacao.
TABELAS_0011 = ("handoff_accounts", "handoffs")

#: O que a revisao 0012 (KAM-020) acrescenta: a midia recebida.
#:
#: Uma so, e referencia **tres** tabelas por FK: a `tenants` da `0001`, e a
#: `contacts` da `0003` e a `conversations` da `0009`, as duas por FK composta
#: com o `tenant_id`. **Nao e a tabela com mais FK do esquema** — a
#: `outbound_messages` da `0010` tem quatro —, e a primeira versao desta nota
#: dizia que era. A razao de serem tres e que uma linha dela so faz sentido
#: dentro de uma conversa de um contacto de uma PME.
TABELAS_0012 = ("media_assets",)

#: A `0013` nao criou tabela nenhuma: acrescentou duas colunas a
#: `tenant_channels`. Fica declarada vazia e nao omitida, para que quem contar
#: as revisoes aqui nao conclua que uma se perdeu.
TABELAS_0013: tuple[str, ...] = ()

#: KAM-021: o registo das transicoes de qualidade do canal.
TABELAS_0014 = ("channel_quality_log",)

#: KAM-022: a prova de consentimento e o texto do aviso.
#:
#: **Duas tabelas e uma vista**, e a vista **nao** entra aqui: a descoberta do
#: catalogo le `pg_class` com `relkind IN ('r', 'p')` e uma vista e `'v'`. Fica
#: dito porque e a primeira vista do esquema e porque quem conte as relacoes de
#: `platform` passa a encontrar uma a mais do que as tabelas desta tupla.
#:
#: A `consent_texts` nao tem `tenant_id` — e um texto juridico de plataforma e
#: nao dado de tenant —, pelo que **nao** entra no X-05 nem no
#: `ci/rls_exceptions.yaml`: o gate 6 pergunta por RLS as tabelas que tem a
#: coluna. Entra nesta tupla porque existe em `platform`.
TABELAS_0015 = ("consent_event", "consent_texts")

#: KAM-016: a tentativa de onboarding de canal pelo Embedded Signup v4.
#:
#: **E a `0017` e nao a `0016`**: o KAM-018 reclamou aquele numero e a
#: revisao dele chegou primeiro ao remoto. A razao esta no docstring da
#: propria revisao.
#:
#: Uma so, e **nao acrescenta coluna nenhuma a `tenant_channels`** — os tres
#: identificadores que o criterio 8 manda guardar (`waba_id`, `waac_id`,
#: `phone_number_id`) existem desde a `0001`, com o `token_ref`. Referencia duas
#: tabelas por FK: a `tenants` da `0001` e a propria `tenant_channels`, esta por
#: FK composta com o `tenant_id` — que assenta na `tenant_channels_tenant_id_uq`
#: que a `0009` acrescentou precisamente para isto.
TABELAS_0017 = ("channel_onboarding",)

#: KAM-017: o estado de coexistencia de um canal (revisao `0018`).
#:
#: Uma so, e **nao acrescenta coluna nenhuma a `tenant_channels`** — o
#: `coexistence_synced_at` e o `last_account_update_at` existem desde a `0001` e
#: nunca tiveram escritor; este ticket e o primeiro, e isso custa codigo e nao
#: DDL. Referencia duas tabelas por FK: a `tenants` da `0001` e a propria
#: `tenant_channels`, esta por FK composta com o `tenant_id` — que assenta na
#: `tenant_channels_tenant_id_uq` que a `0009` acrescentou para isto.
TABELAS_0018 = ("channel_coexistence",)

#: KAM-115: o contacto alternativo do dono e o registo dos avisos (revisao `0019`).
#:
#: **Duas, e e a primeira revisao do epic a criar duas tabelas de negocio.** Sao
#: duas e nao uma porque o criterio 7 manda marcar o **contacto** como invalido
#: quando uma entrega falha: com uma tabela so, a invalidacao vivia na ultima
#: linha de aviso e a pergunta «este dono tem contacto valido?» passava a ser uma
#: consulta sobre o historico de envios em vez de um facto.
#:
#: As duas referenciam **so** a `tenants` da `0001`, e nenhuma aponta para a
#: outra — e por isso que a ordem entre elas e arbitraria. Nenhuma toca em
#: `tenant_channels`: o aviso e do **dono** e nao do canal, e o canal identifica-se
#: no `episodio`, que e texto opaco.
TABELAS_0019 = ("owner_contacts", "owner_notices")

#: KAM-026: as duas tabelas do checkpointer (revisao `0020`).
#:
#: **Noutro esquema, e por isso numa constante propria.** Todas as tuplas acima
#: sao nomes de tabela do `platform` e o `TABELAS` junta-as sem qualificar; estas
#: vivem no `lg` e um nome solto misturado la dentro fazia o catalogo procura-las
#: no sitio errado. Quem as consome diz o esquema.
TABELAS_LG = ("checkpoint_writes", "checkpoints")

#: KAM-030: as do esquema `dat` (revisao `0023`). Constante propria pela mesma
#: razao do `TABELAS_LG`, acima — vivem noutro esquema e quem as consome diz
#: qual.
#:
#: **Sao duas e a segunda e uma particao.** A `llm_call_log_default` e a unica
#: que a revisao cria, e aparece no catalogo como tabela: o
#: `test_o_migrator_nao_e_dono_de_nada_fora_do_que_criou` conta-a, e o X-05 do
#: *gate* 6 exige-lhe RLS `FORCE` por si. As mensais nascem do *job* da
#: retencao (KAM-071) e **nao** entram aqui: esta lista e o que a cadeia de
#: revisoes cria.
#:
#: KAM-412 (revisao dos indicadores de vendas): as contas por loja e o que se procurou.
TABELAS_DAT = ("agg_tenant_dia", "llm_call_log", "llm_call_log_default", "procura_dia")

#: As do `dat` que a **matriz de privilegios** cobre. A particao fica de fora, e
#: por uma razao e nao por esquecimento: os `GRANT` da revisao `0023` sao todos
#: no **pai**, pelo que a particao nao tem privilegio proprio nenhum — e e isso
#: que o `verificar_particoes` do *gate* 6 exige dela. Uma linha de matriz para
#: uma relacao sem privilegios era uma matriz de zeros a afirmar o que o *gate* 6
#: ja afirma.
TABELAS_DAT_COM_MATRIZ = ("agg_tenant_dia", "llm_call_log", "procura_dia")

#: KAM-047: as do esquema `servicos` (revisao `0025`). Constante propria pela
#: mesma razao do `TABELAS_LG` e do `TABELAS_DAT` — vivem noutro esquema e quem
#: as consome diz qual.
#:
#: **Sao quatro, e nenhuma e particao.** Por ordem alfabetica, que e a que o
#: `ORDER BY 1, 2` do `test_o_migrator_nao_e_dono_de_nada_fora_do_que_criou`
#: espera dentro de um esquema. O esquema vem **depois** do `platform` nessa
#: consulta: `dat` < `lg` < `platform` < `public` < `servicos`.
TABELAS_SERVICOS = ("availability_rules", "bookings", "resources", "services")

#: As do `servicos` que a **matriz de privilegios** cobre: as quatro.
#:
#: Ao contrario do `dat`, aqui nao fica nenhuma de fora — e a razao e a
#: diferenca entre os dois esquemas. No `dat` a particao nao tem privilegio
#: proprio nenhum (os `GRANT` da `0023` sao todos no pai), e uma linha de matriz
#: de zeros afirmava o que o *gate* 6 ja afirma. No `servicos` as quatro tem
#: privilegios concedidos **por tabela**, e tres delas tem conjuntos
#: **diferentes**: o catalogo e so de leitura para a aplicacao, a `bookings` e
#: de leitura e escrita, e o `UPDATE` dela e por coluna.
TABELAS_SERVICOS_COM_MATRIZ = TABELAS_SERVICOS

#: KAM-061: as do esquema `idx` (revisao `0045`). Constante propria pela mesma
#: razao do `TABELAS_LG`, do `TABELAS_DAT` e do `TABELAS_SERVICOS`: vivem noutro
#: esquema e quem as consome diz qual. Por ordem alfabetica, que e a do
#: `ORDER BY 1, 2` do `test_o_migrator_nao_e_dono_de_nada_fora_do_que_criou`; o
#: esquema vem **entre** o `dat` e o `lg`.
#:
#: KAM-062 (revisao `0049`) acrescenta a `norm_versao`, que vem primeiro pela
#: ordem alfabetica. KAM-199 (a revisao da activacao do lexico de *dataset*)
#: acrescenta a `eval_relatorio`, que passa a ser a primeira.
TABELAS_IDX = ("eval_relatorio", "norm_versao", "search_doc", "termo_canonico")
#: As vistas do esquema. Separadas das tabelas porque a descoberta do catalogo
#: tambem as separa, e porque o `verificar_vistas` do
#: `db/tests_isolamento/catalogo.py` — que existe desde o KAM-004 — tem aqui o
#: que ver: `security_invoker = true` em **todas**.
#:
#: A `consent_actual` e do KAM-022 e foi a primeira. A `v_draft_metrics` e do
#: KAM-114 (revisao `0024`) e e a segunda: ela existe porque nem o `tenant_id`
#: nem o `graph_version` podem ser etiqueta de metrica (a gramatica do
#: `kamba_core.ten.metricas` recusa os dois pela forma) **e** porque esta
#: biblioteca nao tem histogramas — um p50 nao e exprimivel nela. A
#: desagregacao faz-se nas colunas e le-se aqui.
#:
#: A `v_transfer_audit` e do KAM-069 (revisao `0036`) e e a quinta: junta
#: `dat.llm_call_log` a `platform.tenant_destinations` e enumera **violacoes** —
#: as chamadas que sairam sem destino autorizado com `apd_ref` no instante em
#: que sairam. O alvo do criterio 7 e zero linhas, e e por isso que lista o que
#: esta mal e nao o que esta bem: uma vista que listasse conformidades nunca se
#: lia. **E a primeira que atravessa esquemas**, o que com `security_invoker`
#: tem uma consequencia: quem a le precisa de privilegio nas duas tabelas, e o
#: `kamba_audit` — que nao tem `BYPASSRLS` — ve o tenant do seu contexto e nao
#: a plataforma toda.
#:
#: As duas do KAM-053 (revisao `0029`) sao a terceira e a quarta, e nascem com
#: `security_invoker = true` como as outras — para vistas nao ha lista de
#: excepcoes. A `v_payment_events_audit` expoe o predicado de HMAC do
#: `docs/tecnica/08` secao 14 como expressao derivada; a
#: `v_payment_ledger_heads` e a cabeca da cadeia de *hashes* por cobranca, que
#: o *job* diario exporta para STO como ancora externa.
#:
#: A `v_oferta_viva` e do KAM-051 (revisao `0037`) e e a sexta: e o contrato de
#: leitura da oferta viva que a tool `search_products` junta aos candidatos do
#: indice (`docs/tecnica/05` secao 6.3). Sao **dez** colunas: seis projectadas
#: da `offer_terms` e quatro que sao decisao — o `product_ref` (que **e** o `sku`,
#: com o *join* a cair no `offer_terms_pkey`), o `publicado` (predicado exposto e
#: nao aplicado), o `lido_em` e o `stock_nivel` (KAM-390: o nivel, e nunca o
#: numero). A conta das dezesseis colunas da tabela de origem
#: esta no comentario do `INVENTARIO["v_oferta_viva"]`.
#:
#: A `v_tenant_cost_daily` e do KAM-081 e e a setima: o custo por tenant, dia e
#: rubrica, que o `h6-export` e os paineis de custo leem. Atravessa esquemas como
#: a `v_transfer_audit` (le a `dat.llm_call_log` e a `outbound_messages`), e so o
#: `kamba_batch` a le. O SQL vive em `db/custo.py`, e o ensaio importa-o de la.
#:
#: A `v_module_cost_month` e a `v_h12` sao do KAM-124: o custo por modulo de
#: entrada e mes, e a H12 (custo contra o preco de teste). As duas leem o
#: `module_cost_ledger`; a segunda junta o plano do tenant e os precos de teste,
#: e so o `kamba_batch` a le. O SQL vive em `db/modulos_custo.py`.
#:
#: A `v_churn_signals`, a `v_tenant_dormente` e a `v_onboarding_kpis_semanal`
#: sao do KAM-117: os episodios de churn e de dormente abertos, e os KPIs de
#: onboarding por semana e acumulados, sobre a `v_onboarding_kpis` e a
#: `v_review_sla`. A aplicacao nao le nenhuma.
#:
#: A `v_h10`, a `v_h11` e a `v_h12_pagantes` sao do KAM-127: a H10 e a H11 por
#: tenant (as funcoes `experimento_h10`/`experimento_h11` com `now()` e as
#: janelas pre-registadas) e os tenants que pagam por um modulo isolado. So o
#: `kamba_batch` as le, e nenhuma leva pessoa nem conteudo.
#:
#: **Por ordem alfabetica**, que e a que o `_vistas` devolve.
VISTAS = (
    "consent_actual",
    # KAM-540: os casos que nenhuma outra lista mostra, so do `kamba_batch`.
    "v_casos_por_ver",
    "v_churn_signals",
    "v_draft_metrics",
    "v_h10",
    "v_h11",
    "v_h12",
    "v_h12_pagantes",
    # KAM-529: as lojas que uma pessoa tem de ver, so do `kamba_batch`.
    "v_limitacoes_por_decidir",
    # KAM-530: as lojas aprovadas cuja criacao parou, so do `kamba_batch`.
    "v_lojas_por_nascer",
    "v_module_cost_month",
    # KAM-503: os nomes de produtos a espera de uma pessoa, so do `kamba_batch`.
    "v_nomes_por_rever",
    "v_oferta_viva",
    "v_onboarding_kpis",
    "v_onboarding_kpis_agregado",
    "v_onboarding_kpis_semanal",
    "v_payment_events_audit",
    "v_payment_ledger_heads",
    "v_review_sla",
    "v_tenant_cost_daily",
    "v_tenant_dormente",
    "v_transfer_audit",
)

#: KAM-028: o registo de invocacoes da ToolLayer (revisao `0021`).
#:
#: **Uma tabela, no `platform` e nao no `lg`.** O `docs/tecnica/02` §6.4 poe-a
#: ao lado da `audit_log` e nao junto do *checkpointer*: e um registo de
#: auditoria da plataforma, lido por quem audita, e o papel que escreve o `lg`
#: nao tem `USAGE` no `platform` (KAM-026).
TABELAS_0021 = ("tool_audit",)

#: KAM-029: a barreira de idempotencia das tools de escrita (revisao `0022`).
#:
#: **Uma tabela, no `platform`, e ao contrario da `0021` nao e *append-only*.**
#: O protocolo do `docs/tecnica/02` §6.3 e `INSERT` com estado `em_curso` ->
#: executar -> `UPDATE` com o resultado, e um *trigger* de imutabilidade recusava
#: o segundo passo; o que a protege e o `UPDATE` concedido **por coluna**. E a
#: razao pela qual ela, ao contrario da `tool_audit`, tem receita de sementes no
#: `db/tests_isolamento/sementes.py`: apaga-se com `DELETE`.
TABELAS_0022 = ("tool_idempotency",)

#: O que a revisao 0024 (KAM-114) acrescenta: as decisoes do modo concierge.
#:
#: **A `v_draft_metrics` nao entra aqui**: e uma **vista**, e o `pg_tables` que
#: alimenta esta lista nao lista vistas (`relkind` 'v'). Quem a verifica e o
#: `verificar_vistas` do *gate* 6, que exige `security_invoker` em todas.
TABELAS_0024 = ("draft_decisions",)

#: KAM-052: a conta de pagamento com beneficiario explicito (revisao `0027`).
#:
#: **Uma tabela, no `platform`, e a primeira do esquema com `tenant_id`
#: anulavel que guarda dados de tenant.** Nula se e so se
#: `beneficiary_kind = 'plataforma_receita_propria'` — a conta com que a
#: KAMBA cobra a propria assinatura (`docs/tecnica/04` secao 11.2), que
#: existe para nao activar o tenant `platform`, vedado por D2. A
#: equivalencia esta no `CHECK`, pelo que uma conta de PME **nunca** tem
#: `tenant_id` nulo. Entra no `ANULAVEIS` de `test_catalogo.py` com a razao;
#: decisao do fundador, 2026-10-29.
#:
#: A `payment_charges` e a `payment_events` **nao** estao aqui: a ordem do
#: `docs/tecnica/04` secao 6 e `orders_mirror -> payment_accounts ->
#: payment_charges -> payment_events`, e a `0027` entrega a segunda. As duas
#: nascem na `0029` (KAM-053) — ver `TABELAS_0029` —, e a `orders_mirror`
#: continua a faltar: e do KAM-044.
TABELAS_0027 = ("payment_accounts",)

#: O que a revisao 0028 (KAM-043) acrescenta: os termos comerciais de um SKU e
#: a cotacao do dono — o preco opaco e o stock nao-garantido.
#:
#: Duas, e nenhuma referencia a outra: a `offer_terms` referencia so a
#: `tenants` da `0001`, e a `price_quotes` referencia a `tenants` e a
#: `contacts` da `0003`, esta por FK **composta** com o `tenant_id` (a
#: correccao de 2026-10-27 do `docs/tecnica/03` secao 5.4). E por isso que a
#: revisao pode vir antes da `orders_mirror`, que e do **KAM-044**.
#:
#: A `offer_terms` e a primeira tabela do esquema com **chave primaria
#: composta** — `(tenant_id, sku)` —, e nao e estilo: e o que faz da colisao de
#: SKU entre tenants (ISO-33..38) um nao-problema por construcao.
TABELAS_0028 = ("offer_terms", "price_quotes")

#: O que a revisao 0029 (KAM-053) acrescenta: o ledger de pagamentos.
#:
#: **Quatro — tantas como as da `0005`, e so a `0004` trouxe mais** (cinco, e
#: uma delas e particao). A primeira versao desta nota escrevia «a revisao que
#: traz mais tabelas de uma vez», e era falso: conta-se nas tuplas acima.
#: Por ordem alfabetica, que e a do `pg_tables ORDER BY 1` desta lista — e nao
#: a de criacao, que e `payment_charges -> payment_callbacks_inbox ->
#: payment_events -> payment_outbox_map` (a ordem das FK: o ledger referencia a
#: cobranca).
#:
#: **Duas delas nao tem `tenant_id`, e isso e desenho e nao lapso.** A
#: `payment_callbacks_inbox` guarda a entrega HTTP **antes** de se saber de quem
#: ela e (`docs/tecnica/04` secao 5.1): uma coluna de isolamento preenchida
#: depois era uma chave que o atacante controla no instante em que e escrita, e
#: o que a isola e o papel estreito `kamba_pay_hooks`. A `payment_outbox_map` e
#: configuracao **global**, como a `evt_subscricoes` da `0004`. Nenhuma das duas
#: entra no X-05 do *gate* 6 nem em `ci/rls_exceptions.yaml`: a descoberta
#: pergunta pela coluna, e elas nao a tem.
#:
#: As outras duas — `payment_charges` e `payment_events` — tem `tenant_id
#: NOT NULL`, RLS `FORCE` e politica `tenant_iso`, e entram no X-05 sozinhas.
TABELAS_0029 = (
    "payment_callbacks_inbox",
    "payment_charges",
    "payment_events",
    "payment_outbox_map",
)

#: O que a revisao 0030 (KAM-044) acrescenta: as encomendas.
#:
#: **Cinco — e a revisao que traz mais tabelas de uma vez.** As quatro de
#: `docs/tecnica/03` secao 5.4 que faltavam (`orders_mirror`, `order_intents`,
#: `order_state_log` e, fora daquele bloco, o `order_reconciliation_issues` dos
#: Detalhes Tecnicos do bloco) mais o `order_state_graph`, que o secao 6.2 manda
#: existir como **dados**. Por ordem alfabetica, que e a do `pg_tables ORDER BY
#: 1` desta lista — e nao a de criacao, que e `orders_mirror ->
#: order_intents -> order_state_log -> order_state_graph ->
#: order_reconciliation_issues` (a ordem das FK: as tres ultimas referenciam a
#: primeira).
#:
#: A `stock_reservations` do mesmo bloco SQL **nao** esta aqui: e do KAM-045, e
#: entra no `TABELAS_0033` abaixo.
#:
#: **Uma delas nao tem `tenant_id`, e isso e desenho e nao lapso.** O
#: `order_state_graph` e tabela de **referencia**, como a `evt_subscricoes` da
#: `0004` e a `payment_outbox_map` da `0029`: as transicoes validas de um
#: sistema nao sao configuracao de tenant, e quem lhe escreve e uma revisao. Nao
#: entra no X-05 do *gate* 6 nem em `ci/rls_exceptions.yaml` — a descoberta
#: pergunta pela coluna, e ela nao a tem.
TABELAS_0030 = (
    "order_intents",
    "order_reconciliation_issues",
    "order_state_graph",
    "order_state_log",
    "orders_mirror",
)

#: O que a revisao 0032 (KAM-054) acrescenta: a confirmacao humana auditada.
#:
#: **Quatro, as do `docs/tecnica/04` secao 6.2-6.3 que faltavam.** Por ordem
#: alfabetica, que e a do `pg_tables ORDER BY 1` desta lista — e nao a de
#: criacao, que e `payment_confirmers -> manual_confirmations -> refund_cases
#: -> fraud_signals` (a ordem das FK: as tres ultimas referenciam a
#: `payment_charges` da `0029` e as duas primeiras a `contacts` da `0003`).
#:
#: **As quatro tem `tenant_id NOT NULL`**, RLS `FORCE` e politica `tenant_iso`,
#: e entram no X-05 do *gate* 6 sem ninguem as declarar — ao contrario das duas
#: da `0029` e da `order_state_graph` da `0030`, que nao tem a coluna. Nenhuma
#: entra em `ci/rls_exceptions.yaml`, que esta vazio e deve continuar vazio.
TABELAS_0032 = (
    "fraud_signals",
    "manual_confirmations",
    "payment_confirmers",
    "refund_cases",
)

#: O que a revisao 0033 (KAM-045) acrescenta: a reserva de stock.
#:
#: **Uma**, a `platform.stock_reservations` do mesmo bloco SQL do
#: `docs/tecnica/03` secao 5.4 que a `0030` deixou com o credor escrito. As duas
#: colunas de quantidade que a mesma revisao acrescenta vivem na `offer_terms`,
#: que e da `0028` e ja esta na lista dela — o inventario coluna a coluna de
#: `test_inventario.py` e que as conta.
TABELAS_0033 = ("stock_reservations",)

#: O que a revisao 0034 (KAM-091) acrescenta: o estado da saga de provisioning.
#:
#: **Uma**, a `platform.provisioning_step`. Chega depois do codigo dela, que
#: fundiu sem a tabela porque a cadeia e linear e a `0033` ainda nao estava em
#: `main`; a caixa da DoD do KAM-091 ficou vazia com o credor escrito.
#:
#: **Tem `tenant_id NOT NULL`** — pre-alocado, e **sem FK** para `tenants`,
#: porque e o passo 1 da saga que escreve essa linha —, RLS `FORCE` e politica
#: `tenant_iso`, e entra no X-05 do *gate* 6 sem ninguem a declarar. Nao entra
#: em `ci/rls_exceptions.yaml`, que tem **uma** excepcao (a `audit_heads`, pelo
#: ADR-015) e deve continuar a ter so essa.
TABELAS_0034 = ("provisioning_step",)

#: O que a revisao 0036 (KAM-069) acrescenta: os destinos de transferencia.
#:
#: **Uma tabela, a `platform.tenant_destinations`**, e a vista
#: `v_transfer_audit` entra no `VISTAS` e nao aqui — o `pg_tables` nao lista
#: vistas.
#:
#: **Tem `tenant_id` ANULAVEL**, e e a primeira tabela deste repositorio com
#: `tenant_id` anulavel a entrar no X-05 — o nulo e o destino global de
#: infra-estrutura (criterio 1 do KAM-069). Leva RLS `FORCE` e **duas**
#: politicas permissivas: a `tenant_iso` do `db/rls.py`, intacta, e a
#: `destinos_globais`, `FOR SELECT`, que acrescenta as linhas globais sem tocar
#: na primeira. Nao entra em `ci/rls_exceptions.yaml`, que continua com **uma**
#: excepcao (a `audit_heads`, pelo ADR-015).
TABELAS_0036 = ("tenant_destinations",)

#: O que a revisao 0038 (KAM-070) acrescenta: os direitos do titular.
#:
#: **Duas tabelas**, e sao a primeira vez que uma revisao deste repositorio
#: acrescenta duas de uma vez ao topo da cadeia. As duas tem `tenant_id NOT
#: NULL`, pelo que **nenhuma** entra no `ANULAVEIS` do `test_catalogo.py` — ao
#: contrario da `tenant_destinations` ao lado — e as duas levam RLS `FORCE` com
#: a `tenant_iso` do `db/rls.py` e **nada mais**: uma politica permissiva so se
#: acrescenta quando ha linhas que nao sao de tenant nenhum, e um pedido do
#: titular e sempre de um tenant.
#:
#: A `erasure_ledger` e **append-only por privilegio** e nao por *trigger*:
#: nenhum papel leva `UPDATE` nem `DELETE`, o que a poe no grupo da
#: `tool_audit` e **fora** do grupo da `tool_idempotency` — e por isso nao tem
#: receita de `DELETE` nas sementes do X-05.
TABELAS_0038 = ("dsar_requests", "erasure_ledger")

#: O que a revisao 0040 (KAM-090) acrescenta: o aceite contratual versionado.
#:
#: **Duas tabelas, e so uma tem `tenant_id`.** A `contract_document` e texto de
#: plataforma — uma versao de ToS, DPA, aviso de privacidade ou lista de
#: subprocessadores — e nao tem tenant, como a `consent_texts` da `0015`: fica
#: fora do X-05 e do `ci/rls_exceptions.yaml`. A `contract_acceptance` tem
#: `tenant_id NOT NULL` **sem FK** (pre-alocado no registo, como o
#: `provisioning_step` da `0034`) e leva RLS `FORCE` com a `tenant_iso` e mais
#: nada.
#:
#: As duas sao **append-only por privilegio**: ninguem tem `UPDATE` nem
#: `DELETE`. A `contract_document` tem, alem disso, um *trigger* que recusa o
#: `UPDATE` ao dono — a imutabilidade do texto publicado e criterio do bloco.
TABELAS_0040 = ("contract_acceptance", "contract_document")

#: KAM-546 (`0187`): o texto de cada contrato que a versao instalada traz, por publicar. Texto de plataforma, sem `tenant_id`.
TABELAS_CONTRATOS_POR_PUBLICAR = ("contract_proposal",)

#: KAM-651 (`0224`): o que a pagina dos gestores abriu para ler. De plataforma, sem `tenant_id`.
TABELAS_DA_GESTAO = ("gestao_leituras",)

#: KAM-652 (`0225`): quem entrou, falhou e saiu da pagina dos gestores. De plataforma, sem `tenant_id`.
TABELAS_ENTRADAS_DA_GESTAO = ("gestao_entradas",)

#: KAM-654: o que cada pessoa assinou na pagina dos gestores. De plataforma, sem `tenant_id`.
TABELAS_ASSINATURAS_DA_GESTAO = ("gestao_assinaturas",)

#: O que a revisao 0042 (KAM-071) acrescenta: o registo da purga.
#:
#: **Uma tabela, com `tenant_id` anulavel e sem FK.** Anulavel porque um `DROP`
#: de particao e entre tenants; sem FK porque a linha tem de sobreviver ao
#: encerramento do tenant, que e o que ela prova. Leva a `tenant_iso` e mais
#: nada: as linhas sem tenant so as ve o `kamba_batch`, que tem `BYPASSRLS`.
#: **Append-only por privilegio**, como o `erasure_ledger`: ninguem tem
#: `UPDATE` nem `DELETE`. A revisao nao cria funcao nenhuma.
TABELAS_0042 = ("purge_log",)

#: O que a revisao 0043 (KAM-087) acrescenta: o caso de onboarding e o KYC K1.
#:
#: **Duas tabelas, ambas com RLS `FORCE` pela `tenant_iso`** sobre o `tenant_id`
#: pre-alocado do caso. A `kyc_check` tem FK composta `(onboarding_id,
#: tenant_id)` para a `onboarding_case`, e por isso a semente do X-05 cria o caso
#: antes. A revisao cria uma funcao de *trigger* (`onboarding_case_fase_at`).
TABELAS_0043 = ("kyc_check", "onboarding_case")

#: O que a revisao 0044 (KAM-088) acrescenta: as decisoes de screening.
#:
#: **Uma tabela, com RLS `FORCE` pela `tenant_iso`**, *append-only* por
#: privilegio **e** por *trigger* (`screening_decision_imutavel`, a forma da
#: `contract_acceptance`). FK composta `(onboarding_id, tenant_id)` para a
#: `onboarding_case`, com o `onboarding_id` anulavel.
TABELAS_0044 = ("screening_decision",)

#: O que a revisao 0048 (KAM-089) acrescenta: a fila de revisao por excepcao.
#:
#: **Duas tabelas, ambas com RLS `FORCE` pela `tenant_iso`**, e uma vista
#: (`v_review_sla`, no `VISTAS`). O caso tem FK composta `(onboarding_id,
#: tenant_id)` para a `onboarding_case`, com o `onboarding_id` anulavel; a
#: decisao tem FK composta `(case_id, tenant_id)` para o caso e e *append-only*
#: por privilegio e por *trigger*. Duas funcoes de *trigger*
#: (`review_case_transicao`, `review_decision_log_imutavel`). A `0045` (KAM-061)
#: cria tabelas no `idx` e nenhuma no `platform`; a `0046` e a `0047` tambem
#: nao criam nenhuma no `platform`.
TABELAS_0048 = ("review_case", "review_decision_log")

#: O que a revisao do Catalogo AI (KAM-049) acrescenta: as ingestoes de fotos.
#:
#: **O nome leva a tabela e nao o numero da revisao, de proposito**: o numero e
#: provisorio e da-o a integracao pela ordem de quem funde, e um literal aqui
#: ficava a apontar para outro passo da cadeia (os ensaios descobrem a revisao
#: pelo *glob* `*_catalogo_ai.py`).
#:
#: **Uma tabela, com RLS `FORCE` pela `tenant_iso`**, FK simples
#: `catalog_ingestions_tenant_fk` para `tenants(id)` e uma funcao de *trigger*
#: (`catalog_ingestions_transicao`) que impoe as transicoes de `estado`, recusa
#: que as perguntas descam e congela as linhas `publicada` e `descartada`. O
#: `kamba_app` le, insere e actualiza por coluna, e nao apaga. A `0049`
#: (KAM-062) nao cria tabelas no `platform`.
TABELAS_CATALOGO_AI = ("catalog_ingestions",)

#: O que a revisao de Trust & Safety (KAM-097) acrescenta: sinais e sancoes.
#:
#: **O nome leva o assunto e nao o numero da revisao**, pela razao do
#: `TABELAS_CATALOGO_AI`: a revisao e a `0056`, e os ensaios descobrem-na pelo
#: *glob* `*_trust_e_sancoes.py`.
#:
#: **Duas tabelas, ambas com RLS `FORCE` pela `tenant_iso`**, *append-only* por
#: privilegio **e** por *trigger* (`ts_imutavel`), com FK simples para
#: `tenants(id)`. A `ts_sanction` tem FK composta `(case_id, tenant_id)` para a
#: `review_case` e `(recurso_de, tenant_id)` para si propria, e um *trigger* de
#: insercao (`ts_sanction_regras`) que recusa ao `kamba_app` as linhas humanas e
#: um passo que salta degraus sem justificacao.
TABELAS_TRUST = ("ts_sanction", "ts_signal")

#: O que a revisao do billing da plataforma (KAM-059) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`: a
#: revisao e a `0055`, e um numero que a fila pode mudar outra vez (os ensaios
#: descobrem-na pelo *glob* `*_billing_da_plataforma.py`).
#:
#: Quatro tabelas de tenant com RLS `FORCE` pela `tenant_iso` e uma global, o
#: `price_book`, sem `tenant_id` e sem RLS (o preco de um plano e o mesmo para
#: todos), como a `payment_outbox_map`.
TABELAS_BILLING = (
    "billing_cycles",
    "billing_ops_approvals",
    "commission_accruals",
    "price_book",
    "subscriptions",
)
#: O que a revisao da Foto de produtos (KAM-120) acrescenta: os trabalhos de
#: melhoramento de uma foto do dono.
#:
#: **O nome leva a tabela e nao o numero da revisao**, pela razao escrita no
#: `TABELAS_CATALOGO_AI`: o numero e provisorio, e os ensaios descobrem a
#: revisao pelo *glob* `*_foto_de_produtos.py`.
#:
#: **Uma tabela, com RLS `FORCE` pela `tenant_iso`**, FK simples
#: `image_jobs_tenant_fk` para `tenants(id)` e uma funcao de *trigger*
#: (`image_jobs_transicao`) que impoe as transicoes de `estado`, congela o
#: `falhado`, so deixa mudar a `escolhida` num `concluido` e recusa que o
#: `custo_usd` desca. O `kamba_app` le, insere e actualiza por coluna, e nao
#: apaga. A revisao alarga tambem o dominio da `tenant_destinations.purpose`
#: (a `imagem`), sem tabela nova. A `0051` (KAM-197) nao cria tabelas no
#: `platform`.
TABELAS_FOTO = ("image_jobs",)
#: O que a revisao dos eventos do tenant (KAM-092) acrescenta: os seis gates de
#: activacao de um caso e o registo de estados do tenant.
#:
#: **O nome leva o assunto e nao o numero da revisao**, pela razao escrita no
#: `TABELAS_CATALOGO_AI`: o numero e o `0058`, e o ensaio descobre a
#: revisao pelo *glob* `*_eventos_do_tenant.py`. As duas com RLS `FORCE` pela
#: `tenant_iso`; o registo e *append-only* por *trigger*.
TABELAS_EVENTOS_DO_TENANT = ("onboarding_gate", "tenant_state_log")

#: O que a revisao do custo por modulo de entrada (KAM-124) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`: a
#: revisao e provisoria, e os ensaios descobrem-na pelo *glob*
#: `*_custo_dos_modulos.py`.
#:
#: O *ledger* de custo, com RLS `FORCE` pela `tenant_iso`, so de acrescentar
#: (dois gatilhos `ENABLE ALWAYS`) e escrito so pelo `kamba_batch`; e os precos
#: de teste, globais, sem `tenant_id` e sem RLS, como o `price_book`.
TABELAS_CUSTO_DOS_MODULOS = ("module_cost_ledger", "module_test_prices")

#: O que a revisao da lista de espera do limite de onboarding (KAM-095)
#: acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`: o
#: numero (`0059`) e provisorio e da-o a integracao pela ordem de quem funde.
#:
#: Uma tabela de tenant, a `waitlist_entry`, com RLS `FORCE` pela `tenant_iso`,
#: FK composta `(onboarding_id, tenant_id)` para a `onboarding_case` e uma
#: funcao de *trigger* (`waitlist_entry_do_caso`) que so admite casos em
#: `aprovado` ou `aguarda_es` e escreve a chave FIFO a partir do `fase_at` do
#: caso. E uma global, a `onboarding_capacity`, sem `tenant_id` e sem RLS: o
#: limite de clientes novos por 7 dias e da plataforma, numa linha so. Ninguem
#: apaga nenhuma das duas; o `kamba_app` nao tem nada em nenhuma.
TABELAS_LISTA_DE_ESPERA = ("onboarding_capacity", "waitlist_entry")

#: O que a revisao da regua de cobranca (KAM-058) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`: o
#: numero e provisorio e da-o a integracao pela ordem de quem funde.
#:
#: Uma tabela de tenant, a `billing_dunning_steps`, com RLS `FORCE` pela
#: `tenant_iso`, `UNIQUE (billing_cycle_id, passo)` e FK composta
#: `(tenant_id, billing_cycle_id)` para a `billing_cycles`. So o `kamba_batch`
#: escreve, e so `INSERT`; o `kamba_app` nao tem nada.
TABELAS_REGUA_DE_COBRANCA = ("billing_dunning_steps",)

#: O que a revisao dos KPIs de churn (KAM-117) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`: o
#: numero (`0063`) e provisorio e da-o a integracao pela ordem de quem funde.
#:
#: Os episodios de sinal de churn e de dormente, com RLS `FORCE` pela
#: `tenant_iso` e um indice unico parcial (um aberto por tenant e sinal). So o
#: `kamba_batch` escreve, e so as tres colunas do fecho e do orcamento; ninguem
#: apaga; o `kamba_app` nao tem nada.
TABELAS_KPIS_DE_CHURN = ("churn_signal_episode",)

#: O que a revisao do catalogo minimo e do teste ponta a ponta (KAM-094)
#: acrescenta: as tentativas do teste assistido pelo dono.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`: o
#: numero e provisorio e os ensaios descobrem a revisao pelo *glob*
#: `*_catalogo_minimo_e_teste.py`.
#:
#: Uma tabela de tenant com RLS `FORCE` pela `tenant_iso`, FK composta
#: `(onboarding_id, tenant_id)` para a `onboarding_case` e uma funcao de
#: *trigger* (`onboarding_smoke_transicao`) que congela a tentativa fechada. A
#: revisao acrescenta tambem a coluna `conversations.is_test`.
TABELAS_CATALOGO_MINIMO = ("onboarding_smoke",)

#: O que a revisao da confianca gradual (KAM-096) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`: o
#: numero (`0065`) e da integracao, pela ordem de quem funde.
#:
#: Uma tabela de tenant, a `trust_level`: o nivel e o tecto por pedido, uma
#: linha por tenant, com RLS `FORCE` pela `tenant_iso` e FK para `tenants`. So o
#: `kamba_batch` escreve; o `kamba_app` le as colunas do tecto do seu tenant,
#: que e o que o *trigger* da cobranca precisa. Ninguem apaga.
TABELAS_CONFIANCA = ("trust_level",)

#: O que a revisao do off-boarding (KAM-098) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`: o
#: numero e provisorio e da-o a integracao pela ordem de quem funde.
#:
#: Uma tabela de tenant, a `offboarding_run`: uma linha por tenant e por fase do
#: encerramento, com chave `(tenant_id, fase)`, RLS `FORCE` pela `tenant_iso` e
#: FK para `tenants`. So o `kamba_batch` escreve (`INSERT`, e `UPDATE` so do
#: `estado` e do `resultado`); o `kamba_app` nao tem nada. Ninguem apaga.
TABELAS_OFFBOARDING = ("offboarding_run",)

#: O que a revisao do canal do dono (KAM-118) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`: o
#: numero (`0070`, sobre a `0069` do KAM-195) fixou-o a integracao.
#:
#: Uma tabela de tenant, a `owner_actions`: as accoes sensiveis do dono a espera
#: do botao `confirm:{action_id}`, com RLS `FORCE` pela `tenant_iso`, `UNIQUE
#: (tenant_id, tipo, ref)` e FK composta para a `contacts`. O `kamba_app` cria,
#: le e fecha (`UPDATE` por coluna, so o desfecho); ninguem apaga. A revisao
#: acrescenta tambem `contacts.papel`, `contacts.papel_mudou_at`, o indice
#: `contacts_um_dono` e a porta `definir_dono`.
TABELAS_CANAL_DO_DONO = ("owner_actions",)

#: O que a revisao do Orcamento expresso (KAM-123) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`: o
#: numero (`0072`, sobre a `0071` do KAM-204) e provisorio.
#:
#: Uma tabela de tenant, a `quote_requests`: os pedidos de orcamento de
#: produtos `sob_consulta`, com RLS `FORCE` pela `tenant_iso`, FK para
#: `tenants` e compostas para a `contacts` e a `conversations`, e um gatilho
#: de transicoes. O `kamba_app` insere e actualiza por coluna; ninguem apaga.
TABELAS_ORCAMENTO = ("quote_requests",)

#: O que a revisao da resposta do AGR (KAM-224) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`: o
#: numero (`0073`, sobre a `0072` do KAM-123) e provisorio.
#:
#: Uma tabela de tenant, a `agent_replies`: a resposta de um turno do AGR, com
#: RLS `FORCE` pela `tenant_iso`, FK para `tenants` e compostas para a
#: `contacts` e a `conversations`, e unica por `(tenant_id, chave)`. O
#: `kamba_app` insere e muda so o `entregue_at`; ninguem apaga.
TABELAS_RESPOSTA_DO_AGR = ("agent_replies",)

#: O que a revisao do canal do dono pelo painel (KAM-223) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`.
#:
#: Duas tabelas de tenant, as duas com RLS `FORCE` pela `tenant_iso` e FK
#: para `tenants`: a `agent_messages`, a mensagem que entra no AGR (o
#: `kamba_app` le e insere por coluna; ninguem muda nem apaga), e a
#: `owner_phone_changes`, a troca de telefone do dono com prova de posse (so
#: o `kamba_identity`, que le, insere e muda por coluna; ninguem apaga).
TABELAS_CANAL_DO_DONO_PELO_PAINEL = ("agent_messages", "owner_phone_changes")

#: O que a revisao do social do dono (KAM-121) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`.
#:
#: Tres tabelas de tenant, com RLS `FORCE` pela `tenant_iso` e FK para
#: `tenants`: o perfil de marca, o calendario semanal e os itens dele. O
#: `kamba_app` le, insere e muda por coluna; ninguem apaga.
TABELAS_SOCIAL_DO_DONO = ("brand_profile", "content_calendar", "content_items")

#: O que a revisao da inscricao na base (KAM-236) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`.
#:
#: Tres tabelas: o desafio do OTP de um caso (`onboarding_otp`, de tenant, RLS
#: `FORCE` pela `tenant_iso`, FK composta ao caso; o `kamba_app` le, insere e
#: muda por coluna, e **nao apaga**: marca o `usado_at`), os contadores do
#: registo (`onboarding_contador`, **sem** `tenant_id` e sem RLS; o `kamba_app`
#: le, insere e muda por coluna, e so o `kamba_batch` apaga, pela retencao) e
#: as revogacoes do painel
#: (`painel_revogacao`, de tenant, RLS `FORCE`, sem FK: o tenant de uma sessao
#: do painel pode ainda nao ter linha em `tenants`; ninguem apaga).
TABELAS_INSCRICAO_NA_BASE = ("onboarding_contador", "onboarding_otp", "painel_revogacao")
#: O que a revisao da correlacao entre tenants (KAM-208) acrescenta: o
#: pseudonimo do telefone sem tenant, com RLS `FORCE` pela `tenant_iso`, que so o
#: `kamba_identity` escreve e le. **Pelo nome e nao pelo numero**, pela razao do
#: `TABELAS_CATALOGO_AI`.
TABELAS_CORRELACAO = ("contact_xtenant_pseudonym",)

#: O que a revisao da idempotencia do painel (KAM-240) acrescenta: a chave do
#: `PATCH /painel/produtos/:id` (`painel_idempotencia`, de tenant, RLS `FORCE`,
#: sem FK, pela razao da `painel_revogacao`; o `kamba_app` le, insere e muda por
#: coluna, e so o `kamba_batch` apaga, pela retencao).
TABELAS_IDEMPOTENCIA_DO_PAINEL = ("painel_idempotencia",)

#: O que a revisao do guia na base (KAM-239) acrescenta, pelo nome.
#:
#: Uma tabela: o estado do passo guiado do ES de um caso (`onboarding_guia`, de
#: tenant, RLS `FORCE` pela `tenant_iso`, FK composta ao caso; o `kamba_app` le,
#: insere e muda por coluna, o `kamba_batch` le e muda so o `estado` e o
#: `actualizado_at`, para o abandono dos 30 minutos; ninguem apaga).
TABELAS_GUIA_NA_BASE = ("onboarding_guia",)

#: O que a revisao do experimento dos modulos de entrada (KAM-127) acrescenta.
#:
#: **Pelo nome e nao pelo numero**, pela razao do `TABELAS_CATALOGO_AI`: o
#: numero e provisorio, e os ensaios descobrem a revisao pelo *glob*
#: `*_experimento_dos_modulos.py`.
#:
#: A decisao de cada modulo (`module_decisions`, global, sem `tenant_id` e sem
#: RLS, como a `module_test_prices`) e as exclusoes da coorte
#: (`module_experiment_exclusions`, de tenant, RLS `FORCE` pela `tenant_iso`,
#: chave `tenant_id` e FK para `tenants`). As duas so de acrescentar por
#: gatilho `ENABLE ALWAYS`, e so o `kamba_batch` lhes escreve.
TABELAS_EXPERIMENTO_DOS_MODULOS = ("module_decisions", "module_experiment_exclusions")

#: O que a revisao das provas do encerramento (KAM-248) acrescenta, pelo nome.
#:
#: Uma tabela: os desafios das duas provas do titular no pedido de encerramento
#: (`offboarding_prova`, de tenant, RLS `FORCE` pela `tenant_iso`, chave
#: `(tenant_id, prova)` e FK para `tenants`; o `kamba_app` le, insere e muda por
#: coluna, e so o `kamba_batch` apaga, pela purga do encerramento).
TABELAS_PROVAS_DO_ENCERRAMENTO = ("offboarding_prova",)

#: O que a revisao das definicoes da loja (KAM-425) acrescenta, pelo nome.
#:
#: Uma tabela: o que cada loja escolheu, so de acrescentar (`tenant_settings`,
#: de tenant, RLS `FORCE` pela `tenant_iso`, chave `(tenant_id, chave, versao)`
#: e FK para `tenants`; o `kamba_app` le e insere por coluna, e so o
#: `kamba_batch` apaga, pela purga do encerramento).
TABELAS_DEFINICOES_DA_LOJA = ("tenant_settings",)

#: O que a revisao do stock do dono (KAM-390) acrescenta, pelo nome.
#:
#: Uma tabela: as importacoes de produtos por CSV (`catalog_imports`, de tenant,
#: RLS `FORCE` pela `tenant_iso`, FK para `tenants`; o `kamba_app` le, insere e
#: muda por coluna, e so o `kamba_batch` apaga, pela purga do encerramento).
TABELAS_IMPORTACAO_DO_CATALOGO = ("catalog_imports",)

#: O que a revisao das zonas de entrega (KAM-396) acrescenta, pelo nome.
#:
#: Uma tabela: as zonas onde a loja entrega e o preco de cada uma
#: (`delivery_zones`, de tenant, RLS `FORCE` pela `tenant_iso`, FK para
#: `tenants`; o `kamba_app` le, insere e muda por coluna, e **ninguem apaga**,
#: porque a `orders_mirror` aponta-lhe).
TABELAS_ZONAS_DE_ENTREGA = ("delivery_zones",)

#: O que a revisao dos pontos de levantamento (KAM-397) acrescenta, pelo nome.
#:
#: Uma tabela: os sitios onde o cliente levanta (`pickup_points`), com a forma
#: e os privilegios da de cima.
TABELAS_PONTOS_DE_LEVANTAMENTO = ("pickup_points",)

#: O que a revisao das devolucoes e do extracto (KAM-404) acrescenta, pelo nome.
#:
#: Duas tabelas de tenant, com RLS `FORCE` pela `tenant_iso`: o que o dono decidiu
#: sobre cada caso (`refund_decisions`, so de acrescentar) e as entradas do extracto
#: do banco (`bank_entries`, que o `kamba_app` associa por coluna e **ninguem apaga**).
TABELAS_DEVOLUCOES_E_EXTRACTO = ("bank_entries", "refund_decisions")

#: O que a revisao da fila de lembretes (KAM-438) acrescenta, pelo nome.
#:
#: Uma tabela: a fila (`reminders`, de tenant, RLS `FORCE` pela `tenant_iso`, FK
#: para `tenants` e, pelo par, para `contacts`; o `kamba_app` le, insere e muda por
#: coluna, e o `kamba_batch` le os vencidos e apaga na purga do encerramento).
TABELAS_FILA_DE_LEMBRETES = ("reminders",)

#: O que a revisao dos carrinhos guardados (KAM-393) acrescenta, pelo nome.
#:
#: Uma tabela: o carrinho que o cliente deixou (`saved_carts`, de tenant, RLS `FORCE`
#: pela `tenant_iso`, FK para `tenants` e, pelo par, para `contacts` e `orders_mirror`;
#: o `kamba_app` le, insere e muda por coluna, e o `kamba_batch` apaga na purga).
TABELAS_CARRINHOS_GUARDADOS = ("saved_carts",)

#: O que a revisao dos dados do cliente (KAM-394) acrescenta, pelo nome.
#:
#: Uma tabela: o que o cliente disse de si (`contact_details`, de tenant, RLS `FORCE`
#: pela `tenant_iso`, FK para `tenants` e, pelo par, para `contacts`, `contact_deks` e
#: `orders_mirror`; so o `kamba_identity` ve a cifra, e o `kamba_app` prende as
#: observacoes a encomenda).
TABELAS_DADOS_DO_CLIENTE = ("contact_details",)
#: O que a revisao das moradas de entrega (KAM-395) acrescenta, pelo nome.
#:
#: Uma tabela: para onde vai a encomenda, cifrada (`delivery_addresses`, de tenant, RLS
#: `FORCE` pela `tenant_iso`, FK para `tenants` e, pelo par, para `contacts`,
#: `contact_deks`, `delivery_zones` e `orders_mirror`; escreve-a o `kamba_identity`, o
#: `kamba_app` le o que nao e cifra e liga-a a encomenda, e o `kamba_batch` apaga).
TABELAS_MORADAS_DE_ENTREGA = ("delivery_addresses",)

#: O que a revisao da preparacao da encomenda (KAM-406) acrescenta, pelo nome.
#:
#: Tres tabelas de tenant, RLS `FORCE` pela `tenant_iso`, com FK para `tenants`: a preparacao
#: e o registo dos passos apontam pelo par para a `orders_mirror`, e o artigo em falta para a
#: preparacao. O `kamba_app` escreve-as por coluna e **ninguem apaga**.
TABELAS_PREPARACAO_DA_ENCOMENDA = ("order_missing_items", "order_preparation_log", "order_preparations")
#: O que a revisao da segunda pessoa da loja (KAM-433) acrescenta, pelo nome.
#:
#: Uma tabela: os pedidos para alguem dar a segunda confirmacao
#: (`payment_confirmer_requests`, de tenant, RLS `FORCE` pela `tenant_iso`, FK para
#: `tenants` e, pelo par, para `contacts`; o `kamba_identity` abre e cancela, o
#: `kamba_app` so lhe chega por funcoes, e o `kamba_batch` apaga na purga).
TABELAS_SEGUNDA_PESSOA = ("payment_confirmer_requests",)
#: O que a revisao dos pagamentos retidos (KAM-433) acrescenta, pelo nome.
#:
#: Uma tabela: o que a operacao da KAMBA decidiu de cada um (`retained_payment_reviews`,
#: de tenant, RLS `FORCE` pela `tenant_iso`, FK para `tenants` e para a confirmacao retida;
#: so a `retido_decidir` a escreve, e ninguem muda nem apaga).
TABELAS_PAGAMENTOS_RETIDOS = ("retained_payment_reviews",)

#: O que a revisao dos avisos guardados (KAM-475) acrescenta, pelo nome.
#:
#: Uma tabela: os avisos que nao sairam (`held_notices`, de tenant, RLS `FORCE` pela
#: `tenant_iso`, FK para `tenants` e, pelo par, para `contacts` e `conversations`; o
#: `kamba_app` le, insere e muda por coluna, e o `kamba_batch` apaga na purga).
TABELAS_AVISOS_GUARDADOS = ("held_notices",)

#: O que a revisao do cancelamento da encomenda (KAM-399) acrescenta, pelo nome.
#:
#: Uma tabela: os pedidos de cancelar uma encomenda paga (`order_cancel_requests`, de tenant,
#: RLS `FORCE` pela `tenant_iso`, FK para `tenants` e, pelo par, para a `orders_mirror`; o
#: `kamba_app` insere e decide por coluna, e **ninguem apaga**).
TABELAS_CANCELAMENTO_DA_ENCOMENDA = ("order_cancel_requests",)

#: O que a revisao da saida e da entrega (KAM-408) acrescenta, pelo nome.
#:
#: Duas tabelas: onde esta a entrega (`order_deliveries`) e cada passo dela
#: (`order_delivery_log`), de tenant, com RLS `FORCE` pela `tenant_iso`; o `kamba_app`
#: escreve por coluna, e **ninguem apaga**.
TABELAS_SAIDA_E_ENTREGA = ("order_deliveries", "order_delivery_log")

#: O que a revisao das confirmacoes paradas (KAM-495) acrescenta, pelo nome.
#:
#: Uma tabela: as lojas e as pessoas cujas confirmacoes a KAMBA parou
#: (`payment_confirmation_suspensions`, de tenant, RLS `FORCE` pela `tenant_iso`, FK para
#: `tenants` e, pelo par, para `contacts`; so duas funcoes a escrevem, e **ninguem apaga**).
TABELAS_CONFIRMACOES_PARADAS = ("payment_confirmation_suspensions",)

#: O que a revisao do comprovativo de transferencia (KAM-402) acrescenta, pelo nome.
#:
#: Uma tabela: os dados bancarios a espera do codigo do dono e as mudancas feitas
#: (`payment_account_changes`, de tenant, RLS `FORCE` pela `tenant_iso`, FK para `tenants` e, pelo
#: par, para `contacts`; so tres funcoes a escrevem, e o `kamba_batch` apaga na purga).
TABELAS_COMPROVATIVO_DE_TRANSFERENCIA = ("payment_account_changes",)

#: O que a revisao dos pontos de stock (KAM-391) acrescenta, pelo nome.
#:
#: Duas tabelas de tenant, com RLS `FORCE` pela `tenant_iso`: os pontos onde a loja tem stock
#: (`stock_points`, que o `kamba_app` escreve por coluna) e quanto ha em cada um (`stock_levels`, cuja
#: quantidade so as funcoes escrevem). **Ninguem apaga** um ponto: a reserva aponta-lhe.
TABELAS_PONTOS_DE_STOCK = ("stock_levels", "stock_points")

#: O que a revisao do painel de gestao (KAM-411) acrescenta, pelo nome.
#:
#: Uma tabela: o que a loja quer mudar numa encomenda (`order_corrections`, de tenant, RLS `FORCE`
#: pela `tenant_iso`, FK para `tenants` e, pelo par, duas para a `orders_mirror`; o `kamba_app`
#: insere e resolve por coluna, e **ninguem apaga**).
TABELAS_PAINEL_DE_GESTAO = ("order_corrections",)

#: O que a revisao das credenciais sem dono (KAM-514) acrescenta, pelo nome.
#:
#: Uma tabela, **sem `tenant_id`**: os segredos do cofre que nada na base aponta, e por isso sem loja a quem os atribuir.
#: Guarda nomes e nunca valores, e so o `kamba_batch` lhe chega.
TABELAS_CREDENCIAIS_SEM_DONO = ("cofre_sem_dono",)

#: O que a revisao da verificacao dos pagamentos (KAM-533) acrescenta, pelo nome.
#:
#: Tres tabelas: quando correu cada verificacao (`payment_checks`, sem tenant, duas linhas postas pela
#: revisao), o ultimo elo do registo de cada cobranca (`payment_ledger_proofs`) e o que se encontrou
#: (`payment_anomalies`), as duas de tenant com RLS `FORCE` pela `tenant_iso`. Escreve-as o
#: `kamba_batch`; a visao de uma pessoa entra so pela `anomalia_marcar_vista`, e **ninguem apaga**.
TABELAS_VERIFICACAO_DOS_PAGAMENTOS = ("payment_anomalies", "payment_checks", "payment_ledger_proofs")

#: O que a revisao da mensalidade da loja (KAM-534, `0208`) acrescenta, pelo nome.
#:
#: Quatro. As duas de tenant, com RLS `FORCE` pela `tenant_iso`: o que a loja paga por cima da base (`subscription_items`),
#: que so as funcoes da consola escrevem, e as parcelas de um mes (`billing_cycle_items`), que so o `kamba_pay` escreve. As
#: duas sem tenant: as propostas da conta da KAMBA (`billing_account_changes`) e a hora de cada tarefa (`billing_checks`).
TABELAS_MENSALIDADE = ("billing_account_changes", "billing_checks", "billing_cycle_items", "subscription_items")

#: O que a revisao do «ja transferi» (KAM-605, `0211`) acrescenta, pelo nome.
#:
#: Uma, de tenant e com RLS `FORCE` pela `tenant_iso`: o dono diz que transferiu um mes. So as duas funcoes a escrevem.
TABELAS_JA_TRANSFERI = ("billing_payment_claims",)

#: O que a revisao dos documentos da loja (KAM-531) acrescenta, pelo nome.
#:
#: Duas, com RLS `FORCE` pela `tenant_iso` e so do `kamba_batch`: o aviso por dar ao dono de um registo
#: (`onboarding_aviso`, FK pelo par para o caso) e a chave de uma vez com que uma pessoa da KAMBA abre um
#: documento (`kyc_acesso`, FK para o `kyc_check`), que so a funcao do portao escreve.
TABELAS_DOCUMENTOS_DA_LOJA = ("kyc_acesso", "onboarding_aviso")

#: O que a revisao do dono sem o telemovel (KAM-556) acrescenta, pelo nome.
#:
#: Uma, com RLS `FORCE` pela `tenant_iso`: o pedido para devolver a loja ao dono. Escrevem-na as funcoes do portao, e o
#: `kamba_identity` so le o prazo e so marca o que fez dele.
TABELAS_DONO_SEM_TELEMOVEL = ("owner_recovery",)

#: KAM-558 (`0198`): as autorizacoes da APD, para todas as lojas. Sem `tenant_id`.
TABELAS_AUTORIZACAO_DA_APD = ("destination_authorization",)

#: KAM-677 (`0235`): a visita de duas pessoas da KAMBA a uma loja, com RLS `FORCE` pela `tenant_iso`.
TABELAS_VISITA_A_LOJA = ("store_visit",)

TABELAS = tuple(
    sorted(
        TABELAS_0001 + TABELAS_0003 + TABELAS_0004 + TABELAS_0005
        + TABELAS_0006 + TABELAS_0007 + TABELAS_0008 + TABELAS_0009
        + TABELAS_0010 + TABELAS_0011 + TABELAS_0012 + TABELAS_0013
        + TABELAS_0014 + TABELAS_0015 + TABELAS_0017 + TABELAS_0018
        + TABELAS_0019 + TABELAS_0021 + TABELAS_0022 + TABELAS_0024
        + TABELAS_0027 + TABELAS_0028 + TABELAS_0029 + TABELAS_0030
        + TABELAS_0032 + TABELAS_0033 + TABELAS_0034 + TABELAS_0036
        + TABELAS_0038 + TABELAS_0040 + TABELAS_0042 + TABELAS_0043
        + TABELAS_0044 + TABELAS_0048 + TABELAS_CATALOGO_AI + TABELAS_FOTO
        + TABELAS_BILLING + TABELAS_TRUST + TABELAS_CUSTO_DOS_MODULOS
        + TABELAS_EVENTOS_DO_TENANT + TABELAS_LISTA_DE_ESPERA
        + TABELAS_REGUA_DE_COBRANCA + TABELAS_KPIS_DE_CHURN
        + TABELAS_CATALOGO_MINIMO + TABELAS_CONFIANCA + TABELAS_OFFBOARDING
        + TABELAS_CANAL_DO_DONO
        + TABELAS_ORCAMENTO
        + TABELAS_RESPOSTA_DO_AGR
        + TABELAS_CANAL_DO_DONO_PELO_PAINEL
        + TABELAS_SOCIAL_DO_DONO
        + TABELAS_INSCRICAO_NA_BASE
        + TABELAS_CORRELACAO
        + TABELAS_IDEMPOTENCIA_DO_PAINEL
        + TABELAS_GUIA_NA_BASE
        + TABELAS_EXPERIMENTO_DOS_MODULOS
        + TABELAS_PROVAS_DO_ENCERRAMENTO
        + TABELAS_DEFINICOES_DA_LOJA
        + TABELAS_IMPORTACAO_DO_CATALOGO
        + TABELAS_ZONAS_DE_ENTREGA
        + TABELAS_PONTOS_DE_LEVANTAMENTO
        + TABELAS_DEVOLUCOES_E_EXTRACTO
        + TABELAS_FILA_DE_LEMBRETES
        + TABELAS_CARRINHOS_GUARDADOS
        + TABELAS_DADOS_DO_CLIENTE
        + TABELAS_PREPARACAO_DA_ENCOMENDA
        + TABELAS_MORADAS_DE_ENTREGA
        + TABELAS_AVISOS_GUARDADOS
        + TABELAS_SEGUNDA_PESSOA
        + TABELAS_PAGAMENTOS_RETIDOS
        + TABELAS_CANCELAMENTO_DA_ENCOMENDA
        + TABELAS_SAIDA_E_ENTREGA
        + TABELAS_CONFIRMACOES_PARADAS
        + TABELAS_COMPROVATIVO_DE_TRANSFERENCIA
        + TABELAS_PONTOS_DE_STOCK
        + TABELAS_PAINEL_DE_GESTAO
        + TABELAS_CREDENCIAIS_SEM_DONO
        + TABELAS_VERIFICACAO_DOS_PAGAMENTOS
        + TABELAS_DOCUMENTOS_DA_LOJA
        + TABELAS_CONTRATOS_POR_PUBLICAR
        + TABELAS_DA_GESTAO
        + TABELAS_ENTRADAS_DA_GESTAO
        + TABELAS_ASSINATURAS_DA_GESTAO
        + TABELAS_DONO_SEM_TELEMOVEL
        + TABELAS_AUTORIZACAO_DA_APD
        + TABELAS_MENSALIDADE
        + TABELAS_JA_TRANSFERI
        + TABELAS_VISITA_A_LOJA
    )
)

#: O que existe em `platform` antes da revisao das entradas dos gestores (KAM-652), que era o topo da cadeia ate a visita
#: a loja (KAM-677).
TABELAS_ANTES_DAS_ENTRADAS_DA_GESTAO = tuple(sorted(set(TABELAS) - set(TABELAS_VISITA_A_LOJA) - set(TABELAS_ENTRADAS_DA_GESTAO) - set(TABELAS_ASSINATURAS_DA_GESTAO)))

#: O que existe em `platform` antes da revisao das leituras dos gestores (KAM-651). Deriva do de cima desde o KAM-652.
TABELAS_ANTES_DA_GESTAO = tuple(sorted(set(TABELAS_ANTES_DAS_ENTRADAS_DA_GESTAO) - set(TABELAS_DA_GESTAO)))

#: O que existe em `platform` antes da revisao do «ja transferi» (KAM-605). Deriva do de cima desde o KAM-651.
TABELAS_ANTES_DO_JA_TRANSFERI = tuple(sorted(set(TABELAS_ANTES_DA_GESTAO) - set(TABELAS_JA_TRANSFERI)))

#: O que existe em `platform` antes da revisao da mensalidade da loja (KAM-534). Deriva do de cima desde o KAM-605.
TABELAS_ANTES_DA_MENSALIDADE = tuple(sorted(set(TABELAS_ANTES_DO_JA_TRANSFERI) - set(TABELAS_MENSALIDADE)))

#: O que existe em `platform` antes da revisao da autorizacao da APD (KAM-558). Deriva do de cima desde o KAM-534.
TABELAS_ANTES_DA_AUTORIZACAO_DA_APD = tuple(sorted(set(TABELAS_ANTES_DA_MENSALIDADE) - set(TABELAS_AUTORIZACAO_DA_APD)))

#: O que existe em `platform` antes da revisao do dono sem o telemovel (KAM-556). Deriva do de cima desde o KAM-558.
TABELAS_ANTES_DO_DONO_SEM_TELEMOVEL = tuple(sorted(set(TABELAS_ANTES_DA_AUTORIZACAO_DA_APD) - set(TABELAS_DONO_SEM_TELEMOVEL)))

#: O que existe em `platform` antes da revisao dos contratos por publicar (KAM-546).
#: Deriva do de cima desde o KAM-556.
TABELAS_ANTES_DOS_CONTRATOS_POR_PUBLICAR = tuple(
    sorted(set(TABELAS_ANTES_DO_DONO_SEM_TELEMOVEL) - set(TABELAS_CONTRATOS_POR_PUBLICAR))
)

#: O que existe em `platform` antes da revisao dos documentos da loja (KAM-531).
#: Deriva do de cima desde o KAM-546.
TABELAS_ANTES_DOS_DOCUMENTOS = tuple(sorted(set(TABELAS_ANTES_DOS_CONTRATOS_POR_PUBLICAR) - set(TABELAS_DOCUMENTOS_DA_LOJA)))

#: O que existe em `platform` antes da revisao da verificacao dos pagamentos (KAM-533).
#: Deriva do de cima desde o KAM-531.
TABELAS_ANTES_DA_VERIFICACAO = tuple(
    sorted(set(TABELAS_ANTES_DOS_DOCUMENTOS) - set(TABELAS_VERIFICACAO_DOS_PAGAMENTOS))
)

#: O que existe em `platform` antes da revisao das credenciais sem dono (KAM-514).
#: Deriva do de cima desde o KAM-533.
TABELAS_ANTES_DAS_CREDENCIAIS_SEM_DONO = tuple(
    sorted(set(TABELAS_ANTES_DA_VERIFICACAO) - set(TABELAS_CREDENCIAIS_SEM_DONO))
)

#: O que existe em `platform` antes da revisao do painel de gestao (KAM-411).
#: Deriva do de cima desde o KAM-514.
TABELAS_ANTES_DO_PAINEL_DE_GESTAO = tuple(
    sorted(set(TABELAS_ANTES_DAS_CREDENCIAIS_SEM_DONO) - set(TABELAS_PAINEL_DE_GESTAO))
)

#: O que existe em `platform` antes da revisao dos pontos de stock (KAM-391).
#: Deriva do de cima desde o KAM-411.
TABELAS_ANTES_DOS_PONTOS_DE_STOCK = tuple(
    sorted(set(TABELAS_ANTES_DO_PAINEL_DE_GESTAO) - set(TABELAS_PONTOS_DE_STOCK))
)
TABELAS_ANTES_DO_COMPROVATIVO = tuple(
    sorted(set(TABELAS_ANTES_DOS_PONTOS_DE_STOCK) - set(TABELAS_COMPROVATIVO_DE_TRANSFERENCIA))
)
TABELAS_ANTES_DAS_CONFIRMACOES_PARADAS = tuple(
    sorted(set(TABELAS_ANTES_DO_COMPROVATIVO) - set(TABELAS_CONFIRMACOES_PARADAS))
)

#: O que existe em `platform` antes da revisao da saida e da entrega (KAM-408).
#: Deriva do de cima desde o KAM-495.
TABELAS_ANTES_DA_SAIDA = tuple(
    sorted(set(TABELAS_ANTES_DAS_CONFIRMACOES_PARADAS) - set(TABELAS_SAIDA_E_ENTREGA))
)

#: O que existe em `platform` antes da revisao do cancelamento da encomenda (KAM-399).
#: Deriva do de cima desde o KAM-408.
TABELAS_ANTES_DO_CANCELAMENTO = tuple(sorted(set(TABELAS_ANTES_DA_SAIDA) - set(TABELAS_CANCELAMENTO_DA_ENCOMENDA)))

#: O que existe em `platform` antes da revisao dos pagamentos retidos (KAM-433).
#: Deriva do de cima desde o KAM-399.
TABELAS_ANTES_DOS_PAGAMENTOS_RETIDOS = tuple(
    sorted(set(TABELAS_ANTES_DO_CANCELAMENTO) - set(TABELAS_PAGAMENTOS_RETIDOS))
)

#: O que existe em `platform` antes da revisao da segunda pessoa da loja (KAM-433).
#: Deriva do de cima desde os pagamentos retidos.
TABELAS_ANTES_DA_SEGUNDA_PESSOA = tuple(
    sorted(set(TABELAS_ANTES_DOS_PAGAMENTOS_RETIDOS) - set(TABELAS_SEGUNDA_PESSOA))
)

#: O que existe em `platform` antes da revisao dos avisos guardados (KAM-475).
#: Deriva do de cima desde o KAM-433.
TABELAS_ANTES_DOS_AVISOS_GUARDADOS = tuple(sorted(set(TABELAS_ANTES_DA_SEGUNDA_PESSOA) - set(TABELAS_AVISOS_GUARDADOS)))

#: O que existe em `platform` antes da revisao das moradas de entrega (KAM-395).
#: Deriva do de cima desde o KAM-475.
TABELAS_ANTES_DAS_MORADAS = tuple(
    sorted(set(TABELAS_ANTES_DOS_AVISOS_GUARDADOS) - set(TABELAS_MORADAS_DE_ENTREGA))
)

#: O que existe em `platform` antes da revisao da preparacao da encomenda (KAM-406).
#: Deriva do de cima desde o KAM-395.
TABELAS_ANTES_DA_PREPARACAO = tuple(sorted(set(TABELAS_ANTES_DAS_MORADAS) - set(TABELAS_PREPARACAO_DA_ENCOMENDA)))

#: O que existe em `platform` antes da revisao dos dados do cliente (KAM-394).
#: Deriva do de cima desde o KAM-406.
TABELAS_ANTES_DOS_DADOS_DO_CLIENTE = tuple(
    sorted(set(TABELAS_ANTES_DA_PREPARACAO) - set(TABELAS_DADOS_DO_CLIENTE))
)

#: O que existe em `platform` antes da revisao dos carrinhos guardados (KAM-393).
#: Deriva do de cima desde o KAM-394.
TABELAS_ANTES_DOS_CARRINHOS_GUARDADOS = tuple(
    sorted(set(TABELAS_ANTES_DOS_DADOS_DO_CLIENTE) - set(TABELAS_CARRINHOS_GUARDADOS))
)

#: O que existe em `platform` antes da revisao da fila de lembretes (KAM-438).
#: Deriva do de cima desde o KAM-393.
TABELAS_ANTES_DA_FILA_DE_LEMBRETES = tuple(
    sorted(set(TABELAS_ANTES_DOS_CARRINHOS_GUARDADOS) - set(TABELAS_FILA_DE_LEMBRETES))
)

#: O que existe em `platform` antes da revisao das devolucoes e do extracto
#: (KAM-404). Deriva do de cima desde o KAM-438.
TABELAS_ANTES_DAS_DEVOLUCOES_E_EXTRACTO = tuple(
    sorted(set(TABELAS_ANTES_DA_FILA_DE_LEMBRETES) - set(TABELAS_DEVOLUCOES_E_EXTRACTO))
)

#: O que existe em `platform` antes da revisao dos pontos de levantamento
#: (KAM-397). Deriva do de cima desde o KAM-404.
TABELAS_ANTES_DOS_PONTOS_DE_LEVANTAMENTO = tuple(sorted(set(TABELAS_ANTES_DAS_DEVOLUCOES_E_EXTRACTO) - set(TABELAS_PONTOS_DE_LEVANTAMENTO)))

#: O que existe em `platform` antes da revisao das zonas de entrega (KAM-396).
#: Deriva do de cima desde o KAM-397.
TABELAS_ANTES_DAS_ZONAS_DE_ENTREGA = tuple(
    sorted(set(TABELAS_ANTES_DOS_PONTOS_DE_LEVANTAMENTO) - set(TABELAS_ZONAS_DE_ENTREGA))
)

#: O que existe em `platform` antes da revisao do stock do dono (KAM-390).
#: Deriva do de cima desde o KAM-396.
TABELAS_ANTES_DA_IMPORTACAO_DO_CATALOGO = tuple(
    sorted(set(TABELAS_ANTES_DAS_ZONAS_DE_ENTREGA) - set(TABELAS_IMPORTACAO_DO_CATALOGO))
)

#: O que existe em `platform` antes da revisao das definicoes da loja
#: (KAM-425). Deriva do de cima desde o KAM-390. As `0102` a `0106`, entre ela e
#: as provas do encerramento, nao criam tabela nenhuma.
TABELAS_ANTES_DAS_DEFINICOES_DA_LOJA = tuple(
    sorted(set(TABELAS_ANTES_DA_IMPORTACAO_DO_CATALOGO) - set(TABELAS_DEFINICOES_DA_LOJA))
)

#: O que existe em `platform` antes da revisao das provas do encerramento
#: (KAM-248). Deriva do de cima desde o KAM-425. As `0092` a `0100`, entre ela
#: e o experimento dos modulos, nao criam tabela nenhuma.
TABELAS_ANTES_DAS_PROVAS_DO_ENCERRAMENTO = tuple(
    sorted(set(TABELAS_ANTES_DAS_DEFINICOES_DA_LOJA) - set(TABELAS_PROVAS_DO_ENCERRAMENTO))
)

#: O que existe em `platform` antes da revisao do experimento dos modulos
#: (KAM-127). Deriva do de cima desde o KAM-248.
TABELAS_ANTES_DO_EXPERIMENTO_DOS_MODULOS = tuple(
    sorted(set(TABELAS_ANTES_DAS_PROVAS_DO_ENCERRAMENTO) - set(TABELAS_EXPERIMENTO_DOS_MODULOS))
)

#: O que existe em `platform` quando a base esta na revisao anterior a do canal
#: do dono (KAM-118).
#:
#: O `downgrade` da revisao do canal do dono leva a base para aqui. **Deriva do
#: `TABELAS`**, por ser o topo da cadeia: quem acrescentar uma revisao a seguir
#: poe a sua aqui e faz **esta** derivar da dela. Chama-se pela tabela e nao
#: pelo numero, pela razao escrita no `TABELAS_CATALOGO_AI`. A anterior e a
#: da finalidade do screening (KAM-195), que nao cria tabela nenhuma.
#: O que existe em `platform` antes da revisao da resposta do AGR (KAM-224),
#: que e o topo da cadeia desde ela.
#: O que existe em `platform` antes da revisao do social do dono (KAM-121),
#: que e o topo da cadeia desde ela. A `0078` do KAM-230, entre as duas, nao
#: cria tabela nenhuma.
#: O que existe em `platform` antes da revisao do guia na base (KAM-239).
#: Deriva do de cima desde o KAM-127.
TABELAS_ANTES_DO_GUIA_NA_BASE = tuple(
    sorted(set(TABELAS_ANTES_DO_EXPERIMENTO_DOS_MODULOS) - set(TABELAS_GUIA_NA_BASE))
)

#: O que existe em `platform` antes da revisao da idempotencia do painel
#: (KAM-240). Deriva do de cima desde o KAM-239.
TABELAS_ANTES_DA_IDEMPOTENCIA_DO_PAINEL = tuple(
    sorted(set(TABELAS_ANTES_DO_GUIA_NA_BASE) - set(TABELAS_IDEMPOTENCIA_DO_PAINEL))
)

#: O que existe em `platform` antes da revisao da correlacao entre tenants
#: (KAM-208). Deriva do de cima desde o KAM-240; a `0088`, entre as duas, nao
#: cria tabela nenhuma.
TABELAS_ANTES_DA_CORRELACAO = tuple(
    sorted(set(TABELAS_ANTES_DA_IDEMPOTENCIA_DO_PAINEL) - set(TABELAS_CORRELACAO))
)

#: O que existe em `platform` antes da revisao da inscricao na base (KAM-236).
#: Deriva do de cima desde o KAM-208; a `0085` e a `0086`, entre ela e a
#: correlacao, nao criam tabela nenhuma.
TABELAS_ANTES_DA_INSCRICAO_NA_BASE = tuple(
    sorted(set(TABELAS_ANTES_DA_CORRELACAO) - set(TABELAS_INSCRICAO_NA_BASE))
)

#: Deriva do de cima desde o KAM-236. As `0080` a `0083`, entre o social e a
#: inscricao, nao criam tabela nenhuma.
TABELAS_ANTES_DO_SOCIAL_DO_DONO = tuple(
    sorted(set(TABELAS_ANTES_DA_INSCRICAO_NA_BASE) - set(TABELAS_SOCIAL_DO_DONO))
)

#: O que existe em `platform` antes da revisao do canal do dono pelo painel
#: (KAM-223). Deriva do de cima desde o KAM-121.
TABELAS_ANTES_DO_CANAL_DO_DONO_PELO_PAINEL = tuple(
    sorted(set(TABELAS_ANTES_DO_SOCIAL_DO_DONO) - set(TABELAS_CANAL_DO_DONO_PELO_PAINEL))
)

#: Deriva do de cima desde o KAM-223.
TABELAS_ANTES_DA_RESPOSTA_DO_AGR = tuple(
    sorted(set(TABELAS_ANTES_DO_CANAL_DO_DONO_PELO_PAINEL) - set(TABELAS_RESPOSTA_DO_AGR))
)

#: O que existe antes do Orcamento expresso (KAM-123). Deriva do de cima desde
#: o KAM-224.
TABELAS_ANTES_DO_ORCAMENTO = tuple(
    sorted(set(TABELAS_ANTES_DA_RESPOSTA_DO_AGR) - set(TABELAS_ORCAMENTO))
)

#: (Desde o KAM-123 a cadeia comeca no `TABELAS_ANTES_DO_ORCAMENTO`, acima: a
#: revisao do Orcamento expresso e o topo, e a `0071` do KAM-204, entre as
#: duas, nao cria tabela.)
TABELAS_ANTES_DO_CANAL_DO_DONO = tuple(
    sorted(set(TABELAS_ANTES_DO_ORCAMENTO) - set(TABELAS_CANAL_DO_DONO))
)

#: O que existe em `platform` quando a base esta na revisao anterior a do
#: off-boarding (KAM-098).
#:
#: O `downgrade` da revisao do off-boarding leva a base para aqui. Deriva do
#: `TABELAS_ANTES_DO_CANAL_DO_DONO` desde o KAM-118, que pos a sua revisao no
#: topo (a `0069` do KAM-195, entre as duas, nao cria tabela). Chama-se pela
#: tabela e nao pelo numero, pela razao escrita no `TABELAS_CATALOGO_AI`. A
#: `0066` do KAM-072 (a anterior) nao cria tabela, pelo que isto descreve
#: tambem a base dela.
TABELAS_ANTES_DO_OFFBOARDING = tuple(
    sorted(set(TABELAS_ANTES_DO_CANAL_DO_DONO) - set(TABELAS_OFFBOARDING))
)

#: O que existe em `platform` quando a base esta na revisao anterior a da
#: confianca gradual (KAM-096).
#:
#: O `downgrade` da revisao da confianca leva a base para aqui. Deriva do
#: `TABELAS_ANTES_DO_OFFBOARDING` desde o KAM-098, que pos a sua revisao no
#: topo. Chama-se pela tabela e nao pelo numero, pela razao escrita no
#: `TABELAS_CATALOGO_AI`. Hoje a anterior e a do catalogo minimo (KAM-094).
TABELAS_ANTES_DA_CONFIANCA = tuple(
    sorted(set(TABELAS_ANTES_DO_OFFBOARDING) - set(TABELAS_CONFIANCA))
)

#: O que existe em `platform` quando a base esta na revisao anterior a do
#: catalogo minimo (KAM-094).
#:
#: O `downgrade` dessa revisao leva a base para aqui. Deriva do
#: `TABELAS_ANTES_DA_CONFIANCA` desde o KAM-096, que pos a sua revisao no topo.
#: Chama-se pela tabela e nao pelo numero, pela razao escrita no
#: `TABELAS_CATALOGO_AI`. Hoje a anterior e a dos KPIs de churn (KAM-117).
TABELAS_ANTES_DO_CATALOGO_MINIMO = tuple(
    sorted(set(TABELAS_ANTES_DA_CONFIANCA) - set(TABELAS_CATALOGO_MINIMO))
)

#: O que existe em `platform` quando a base esta na revisao anterior a dos
#: KPIs de churn (KAM-117).
#:
#: O `downgrade` da revisao dos KPIs leva a base para aqui. Deriva do
#: `TABELAS_ANTES_DO_CATALOGO_MINIMO` desde o KAM-094, que pos a sua revisao no
#: topo. Hoje a anterior e a da regua de cobranca (KAM-058).
TABELAS_ANTES_DOS_KPIS_DE_CHURN = tuple(
    sorted(set(TABELAS_ANTES_DO_CATALOGO_MINIMO) - set(TABELAS_KPIS_DE_CHURN))
)

#: O que existe em `platform` quando a base esta na revisao anterior a da regua
#: de cobranca (KAM-058).
#:
#: O `downgrade` da revisao da regua leva a base para aqui. Deriva do
#: `TABELAS_ANTES_DOS_KPIS_DE_CHURN` desde o KAM-117, que pos a sua revisao no
#: topo. Chama-se pela tabela e nao pelo numero, pela razao escrita no
#: `TABELAS_CATALOGO_AI`.
TABELAS_ANTES_DA_REGUA_DE_COBRANCA = tuple(
    sorted(set(TABELAS_ANTES_DOS_KPIS_DE_CHURN) - set(TABELAS_REGUA_DE_COBRANCA))
)

#: O que existe em `platform` quando a base esta na revisao anterior a da lista
#: de espera (KAM-095).
#:
#: O `downgrade` da revisao da lista de espera leva a base para aqui. Deriva do
#: `TABELAS_ANTES_DA_REGUA_DE_COBRANCA` desde o KAM-058, que pos a sua revisao
#: no topo. Chama-se pela tabela e nao pelo numero, pela razao escrita no
#: `TABELAS_CATALOGO_AI`. Hoje a anterior e a `0058`, a dos eventos do tenant
#: (KAM-092).
TABELAS_ANTES_DA_LISTA_DE_ESPERA = tuple(
    sorted(set(TABELAS_ANTES_DA_REGUA_DE_COBRANCA) - set(TABELAS_LISTA_DE_ESPERA))
)

#: O que existe em `platform` quando a base esta na revisao anterior a dos
#: eventos do tenant (KAM-092). O `downgrade` dela leva a base para aqui. Deriva
#: do `TABELAS_ANTES_DA_LISTA_DE_ESPERA` desde o KAM-095, que pos a sua revisao
#: no topo. Hoje a anterior e a `0057`, a do custo dos modulos (KAM-124).
TABELAS_ANTES_DOS_EVENTOS_DO_TENANT = tuple(
    sorted(set(TABELAS_ANTES_DA_LISTA_DE_ESPERA) - set(TABELAS_EVENTOS_DO_TENANT))
)

#: O que existe em `platform` quando a base esta na revisao anterior a do
#: custo por modulo de entrada (KAM-124).
#:
#: O `downgrade` da revisao do custo dos modulos leva a base para aqui. Deriva
#: do `TABELAS_ANTES_DOS_EVENTOS_DO_TENANT` desde o KAM-092, que pos a sua
#: revisao no topo. Hoje a anterior e a `0056`, a de Trust & Safety (KAM-097).
TABELAS_ANTES_DO_CUSTO_DOS_MODULOS = tuple(
    sorted(set(TABELAS_ANTES_DOS_EVENTOS_DO_TENANT) - set(TABELAS_CUSTO_DOS_MODULOS))
)

#: O que existe em `platform` quando a base esta na revisao anterior a de
#: Trust & Safety (KAM-097).
#:
#: O `downgrade` dessa revisao leva a base para aqui. Deriva do
#: `TABELAS_ANTES_DO_CUSTO_DOS_MODULOS` desde o KAM-124, que pos a sua revisao
#: no topo. Hoje a anterior e a `0055`, a do billing da plataforma (KAM-059).
TABELAS_ANTES_DO_TRUST = tuple(
    sorted(set(TABELAS_ANTES_DO_CUSTO_DOS_MODULOS) - set(TABELAS_TRUST))
)

#: O que existe em `platform` quando a base esta na revisao anterior a do
#: billing da plataforma (KAM-059).
#:
#: O `downgrade` da revisao do billing leva a base para aqui. Deriva do
#: `TABELAS_ANTES_DO_TRUST` desde o KAM-097, que pos a sua revisao no topo. Hoje
#: a anterior e a `0054`, a da Foto de produtos (KAM-120).
TABELAS_ANTES_DO_BILLING = tuple(
    sorted(set(TABELAS_ANTES_DO_TRUST) - set(TABELAS_BILLING))
)

#: O que existe em `platform` quando a base esta na revisao anterior a da Foto
#: de produtos (KAM-120).
#:
#: O `downgrade` da revisao da Foto de produtos leva a base para aqui. Deriva do
#: `TABELAS_ANTES_DO_BILLING` desde o KAM-059, que pos a sua revisao no topo.
#: Chama-se pela tabela e nao pelo numero, pela razao escrita no
#: `TABELAS_CATALOGO_AI`. Hoje a anterior e a `0053`, e isto **descreve tambem
#: a revisao do Catalogo AI**: nem a `0051` (KAM-197) nem as duas seguintes
#: criam tabelas no `platform`.
TABELAS_ANTES_DA_FOTO = tuple(
    sorted(set(TABELAS_ANTES_DO_BILLING) - set(TABELAS_FOTO))
)

#: O que existe em `platform` quando a base esta na revisao anterior a do
#: Catalogo AI (KAM-049).
#:
#: O `downgrade` da revisao do Catalogo AI leva a base para aqui. Deriva do
#: `TABELAS_ANTES_DA_FOTO` desde o KAM-120, que pos a sua revisao no topo.
#: Hoje a anterior e a `0049`, e isto **descreve tambem a `0048`**: a `0049`
#: (KAM-062) nao cria tabelas no `platform`.
TABELAS_ANTES_DO_CATALOGO_AI = tuple(
    sorted(set(TABELAS_ANTES_DA_FOTO) - set(TABELAS_CATALOGO_AI))
)

#: O que existe em `platform` quando a base esta na revisao `0047`.
#:
#: O `downgrade` da `0048` leva a base para aqui. Deriva do
#: `TABELAS_ANTES_DO_CATALOGO_AI` desde o KAM-049, que pos a sua revisao no
#: topo. **E descreve tambem a `0044`, a `0045` e a `0046`**: nenhuma das tres
#: cria tabelas no `platform` (ver `TABELAS_0048`).
TABELAS_ATE_0047 = tuple(sorted(set(TABELAS_ANTES_DO_CATALOGO_AI) - set(TABELAS_0048)))

#: O que existe em `platform` quando a base esta na revisao `0043`.
#:
#: O `downgrade` da `0044` leva a base para aqui. Deriva do `TABELAS_ATE_0047`
#: desde o KAM-089, que pos a sua revisao no topo.
TABELAS_ATE_0043 = tuple(sorted(set(TABELAS_ATE_0047) - set(TABELAS_0044)))

#: O que existe em `platform` quando a base esta na revisao `0042`.
#:
#: O `downgrade` da `0043` leva a base para aqui. Deriva do `TABELAS_ATE_0043`
#: desde o KAM-088, que pos a sua revisao no topo.
TABELAS_ATE_0042 = tuple(sorted(set(TABELAS_ATE_0043) - set(TABELAS_0043)))

#: O que existe em `platform` quando a base esta na revisao `0041`.
#:
#: O `downgrade` da `0042` leva a base para aqui. Deriva do `TABELAS_ATE_0042`
#: desde o KAM-087, que pos a sua revisao no topo. **E descreve tambem a
#: `0040`**: a `0041` (KAM-081) cria uma vista e nenhuma tabela.
TABELAS_ATE_0041 = tuple(sorted(set(TABELAS_ATE_0042) - set(TABELAS_0042)))

#: O que existe em `platform` quando a base esta na revisao `0039`.
#:
#: O `downgrade` da `0040` leva a base para aqui. Deriva do `TABELAS_ATE_0041`
#: desde o KAM-071, que pos a sua revisao no topo. **E descreve tambem a
#: `0038`**: a `0039` (KAM-060) cria uma funcao e um indice, e nenhuma tabela.
TABELAS_ATE_0039 = tuple(sorted(set(TABELAS_ATE_0041) - set(TABELAS_0040)))

#: O que existe em `platform` quando a base esta na revisao `0037`.
#:
#: O `downgrade` da `0038` leva a base para aqui. Deriva do `TABELAS_ATE_0039`
#: desde o KAM-090, que pos a sua revisao no topo — a nota do
#: `TABELAS_ATE_0032` explica por extenso o que custa esquecer-se disso.
#:
#: **E descreve tambem o que existe na `0036`**, pela mesma razao que o
#: `TABELAS_ATE_0035` descreve a `0034`: a `0037` (KAM-051) **nao cria tabela
#: nenhuma** — cria a vista `v_oferta_viva`, e o `pg_tables` nao lista vistas.
#: Medido no diff do PR #159 antes de se escrever esta linha, e nao assumido.
TABELAS_ATE_0037 = tuple(sorted(set(TABELAS_ATE_0039) - set(TABELAS_0038)))

#: O que existe em `platform` quando a base esta na revisao `0035`.
#:
#: O `downgrade` da `0036` leva a base para aqui. A `0035` (KAM-055) nao
#: cria tabela nenhuma — so FK —, pelo que esta lista descreve tambem o que
#: existe na `0034`.
TABELAS_ATE_0035 = tuple(sorted(set(TABELAS_ATE_0037) - set(TABELAS_0036)))

#: O que existe em `platform` quando a base esta na revisao `0033`.
#:
#: O `downgrade` da `0034` leva a base para aqui.
#:
#: **Deriva do `TABELAS_ATE_0035` e nao do `TABELAS`**, e e a setima vez que
#: esta nota se escreve: derivar do `TABELAS` deixava a tabela da revisao mais
#: nova dentro de uma lista que descreve uma base **anterior** a ela, e o
#: sintoma aparecia na suite de outro ticket.
TABELAS_ATE_0033 = tuple(sorted(set(TABELAS_ATE_0035) - set(TABELAS_0034)))

#: O que existe em `platform` quando a base esta na revisao `0032`.
#:
#: O `downgrade` da `0033` leva a base para aqui.
#:
#: **Deriva do `TABELAS_ATE_0033` e nao do `TABELAS`**, e com o KAM-069 passou a
#: derivar: esta tupla e a `ATE_0031` eram **as duas unicas** que derivavam de
#: `TABELAS` e subtraiam a mao cada revisao do topo, e a nota que aqui estava
#: avisava que «uma tabela nova no topo da cadeia entra nelas sozinha e avermelha
#: os ensaios de `downgrade` de **outras** revisoes — o sintoma aparece a
#: revisoes de distancia da causa».
#:
#: **O aviso estava escrito e falhou-se mesmo assim**, e isso mediu-se: a
#: `0036` entrou e o *gate* 8 deu **17** vermelhos, todos em ensaios de
#: `downgrade` das revisoes `0009` a `0019` — nenhum nesta linha nem na tabela
#: nova. Ler o aviso nao bastou; o que basta e nao haver excepcao para ler.
#:
#: Agora encadeia como as outras treze, e a propriedade e a mesma por
#: construcao: `ATE_0033` ja subtraiu tudo o que esta acima da `0033`, pelo que
#: aqui so falta a `0033`. Quem acrescentar uma tabela mexe **uma** linha — o
#: `TABELAS_ATE_<anterior>` da sua revisao — e mais nada.
TABELAS_ATE_0032 = tuple(sorted(set(TABELAS_ATE_0033) - set(TABELAS_0033)))

#: O que existe em `platform` quando a base esta na revisao `0031`.
#:
#: A `0031` (KAM-176) alarga um *trigger* e nao cria tabela, pelo que o conjunto
#: na `0031` e o da `0030`. O `downgrade` da `0032` leva a base para aqui.
#:
#: **Deriva do `TABELAS_ATE_0032`** pela razao que a nota dele escreve: era a
#: segunda e ultima que derivava de `TABELAS`, e deixou de o fazer com o KAM-069.
TABELAS_ATE_0031 = tuple(sorted(set(TABELAS_ATE_0032) - set(TABELAS_0032)))

#: O que existe em `platform` quando a base esta na revisao `0029`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0030` leva a base para aqui, e
#: o teste do ciclo compara o conjunto com esta tupla.
#:
#: **Deriva do `TABELAS_ATE_0031` e nao do `TABELAS`**, e e a sexta vez que esta
#: nota se escreve: derivar do conjunto inteiro punha as **quatro** tabelas da
#: `0032` em todas as tuplas de revisoes anteriores, e os ensaios de
#: `downgrade` de outros modulos ficavam vermelhos a espera delas na revisao a
#: que descem.
TABELAS_ATE_0029 = tuple(sorted(set(TABELAS_ATE_0031) - set(TABELAS_0030)))

#: O que existe em `platform` quando a base esta na revisao `0028`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0029` leva a base para aqui, e
#: o teste do ciclo compara o conjunto com esta tupla.
#: **Deriva do `TABELAS_ATE_0029` e nao do `TABELAS`**, e e a quinta vez que
#: esta nota se escreve: derivar do conjunto inteiro punha as **cinco** tabelas
#: da `0030` em todas as tuplas de revisoes anteriores, e os ensaios de
#: `downgrade` de outros modulos ficavam vermelhos a espera delas na revisao a
#: que descem. Mediu-se: trinta e um ensaios do *gate* 8 a falhar de uma vez.
TABELAS_ATE_0028 = tuple(sorted(set(TABELAS_ATE_0029) - set(TABELAS_0029)))

#: O que existe em `platform` quando a base esta na revisao `0027`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0028` leva a base para aqui, e
#: o teste do ciclo compara o conjunto com esta tupla.
#:
#: **Deriva do `TABELAS_ATE_0028` e nao do `TABELAS`**, pela razao que a nota do
#: `TABELAS_ATE_0023` escreve e que a `0029` voltou a pagar o aviso: derivar do
#: conjunto inteiro punha as **quatro** tabelas da `0029` em todas as tuplas de
#: revisoes anteriores, e os ensaios de `downgrade` de outros modulos ficavam
#: vermelhos a espera delas na revisao a que descem. E a quarta vez que esta
#: armadilha morde — a `0027` custou quinze ensaios e a `0028` tres.
TABELAS_ATE_0027 = tuple(sorted(set(TABELAS_ATE_0028) - set(TABELAS_0028)))

#: O que existe em `platform` quando a base esta na revisao `0026`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0027` leva a base para
#: aqui, e o teste do ciclo compara o conjunto com esta tupla. A `0025`
#: (KAM-047) cria o esquema `servicos` e a `0026` (KAM-035) alarga um
#: `CHECK`; nenhuma das duas cria tabela no `platform`, pelo que o conjunto
#: do `platform` na `0026` e o da `0024`.
#:
#: **Deriva do `TABELAS_ATE_0027` e nao do `TABELAS`**, pela razao que a nota do
#: `TABELAS_ATE_0023` ja escreve e que este ticket voltou a medir: derivar do
#: conjunto inteiro punha as duas tabelas da `0028` nas tuplas de todas as
#: revisoes anteriores, e **tres** ensaios de `downgrade` de outros modulos
#: ficaram vermelhos a espera delas na revisao a que desciam. E a terceira vez
#: que esta armadilha morde — a `0027` custou-lhe quinze ensaios.
TABELAS_ATE_0026 = tuple(sorted(set(TABELAS_ATE_0027) - set(TABELAS_0027)))

#: O que existe em `platform` quando a base esta na revisao `0023`.
#:
#: A `0023` (KAM-030) cria o esquema `dat` e nao toca no `platform`, pelo que o
#: conjunto do `platform` na `0023` e o da `0022`.
#:
#: **Deriva do `TABELAS_ATE_0026` e nao do `TABELAS`**, e a diferenca nao e
#: estilo: derivar do conjunto inteiro punha toda a tabela de uma revisao
#: **posterior** nas tuplas de revisoes anteriores. Medido pelo *gate* 8 ao
#: acrescentar a `payment_accounts` (`0027`): **quinze** ensaios de
#: `downgrade` de outros modulos passaram a esperar, na `0018`, uma tabela
#: que so existe na `0027`. E a forma que o `TABELAS_ATE_0020` ja usava.
TABELAS_ATE_0023 = tuple(sorted(set(TABELAS_ATE_0026) - set(TABELAS_0024)))

#: O que existe em `platform` quando a base esta na revisao `0021`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0022` leva a base para aqui, e
#: o teste do ciclo compara o conjunto com esta tupla.
TABELAS_ATE_0021 = tuple(
    sorted(set(TABELAS_ATE_0026) - set(TABELAS_0022) - set(TABELAS_0024))
)

#: O que existe em `platform` quando a base esta na revisao `0020`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0021` leva a base para aqui, e
#: o teste do ciclo compara o conjunto com esta tupla. **A `0020` e do KAM-026 e
#: nao cria tabela no `platform`** — cria o esquema `lg` e as duas de
#: `TABELAS_LG` —, pelo que o conjunto do `platform` na `0020` e o da `0019`.
TABELAS_ATE_0020 = tuple(sorted(set(TABELAS_ATE_0021) - set(TABELAS_0021)))

#: O que existe em `platform` quando a base esta na revisao `0018`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0019` leva a base para aqui, e
#: o teste do ciclo compara o conjunto com esta tupla.
TABELAS_ATE_0018 = tuple(sorted(set(TABELAS_ATE_0020) - set(TABELAS_0019)))

#: O que existe em `platform` quando a base esta na revisao `0017`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0018` leva a base para aqui, e
#: o teste do ciclo compara o conjunto com esta tupla.
TABELAS_ATE_0017 = tuple(sorted(set(TABELAS_ATE_0018) - set(TABELAS_0018)))

#: O que existe em `platform` quando a base esta na revisao `0016`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0017` leva a base para aqui, e
#: o teste do ciclo compara o conjunto com esta tupla. **A `0016` e do KAM-018 e
#: nao cria tabela nenhuma** — sao dois `GRANT UPDATE` por coluna —, pelo que o
#: conjunto de tabelas da `0016` e o da `0015`.
TABELAS_ATE_0016 = tuple(sorted(set(TABELAS_ATE_0017) - set(TABELAS_0017)))

#: O que existe em `platform` quando a base esta na revisao `0014`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0015` leva a base para aqui, e
#: o teste do ciclo compara o conjunto com esta tupla.
TABELAS_ATE_0014 = tuple(sorted(set(TABELAS_ATE_0016) - set(TABELAS_0015)))

#: O que existe em `platform` quando a base esta na revisao `0013`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0014` leva a base para aqui, e
#: o teste do ciclo compara o conjunto com esta tupla.
TABELAS_ATE_0013 = tuple(sorted(set(TABELAS_ATE_0014) - set(TABELAS_0014)))

#: O que existe em `platform` quando a base esta na revisao `0011`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0012` pode recusar (ha
#: objectos de midia e nao ha copia), e nesse caso a base fica aqui.
TABELAS_ATE_0011 = tuple(sorted(set(TABELAS_ATE_0013) - set(TABELAS_0012)))

#: O que existe em `platform` quando a base esta na revisao `0010`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0011` pode recusar (ha
#: passagens ou contas de atendimento e nao ha copia), e nesse caso a base fica
#: aqui. **Desde a `0012`, chegar aqui passa primeiro pela `0012`**, que desce e
#: **compromete** antes de a `0011` levantar — uma transaccao por revisao.
TABELAS_ATE_0010 = tuple(sorted(set(TABELAS_ATE_0011) - set(TABELAS_0011)))

#: O que existe em `platform` quando a base esta na revisao `0009`.
#:
#: Pela mesma razao das outras: o `downgrade` da `0010` pode recusar (ha envios
#: ou templates e nao ha copia), e nesse caso a base fica aqui. **Desde a
#: `0011`, chegar aqui passa primeiro pela `0011`**, que desce e **compromete**
#: antes de a `0010` levantar — uma transaccao por revisao.
TABELAS_ATE_0009 = tuple(sorted(set(TABELAS_ATE_0010) - set(TABELAS_0010)))

#: O que existe em `platform` quando a base esta na revisao `0008`.
#:
#: Pela mesma razao do `TABELAS_ATE_0003` e do `TABELAS_ATE_0004`: o
#: `downgrade` da `0009` pode recusar (ha conversas e nao ha copia), e nesse
#: caso a base fica aqui.
TABELAS_ATE_0008 = tuple(sorted(set(TABELAS_ATE_0009) - set(TABELAS_0009)))

#: O que existe em `platform` quando a base esta na revisao `0004`.
#:
#: Pela mesma razao do `TABELAS_ATE_0003`, uma revisao a frente: um
#: `downgrade 0003` desce primeiro a 0004 (que confirma) e so depois tenta a
#: 0003. Se a 0003 recusar, a base fica em **0004** — e os testes que provam
#: essa recusa comparam com isto, nao com a cabeca.
TABELAS_ATE_0004 = tuple(sorted(TABELAS_0001 + TABELAS_0003 + TABELAS_0004))

#: O que existe em `platform` quando a base esta na revisao `0003`.
#:
#: Faz falta porque o Alembic corre **uma transaccao por revisao**
#: (`transaction_per_migration=True` em `migrations/env.py`): um `downgrade 0002`
#: a partir da cabeca desce a `0004` — que confirma — e so depois tenta a
#: `0003`. Se a `0003` recusar (tem linhas de identidade e nao ha copia), a base
#: fica em `0003`, nao em `head`. Os testes que provam essa recusa comparam com
#: esta lista, e nao com `TABELAS`.
TABELAS_ATE_0003 = tuple(sorted(TABELAS_0001 + TABELAS_0003))


def exigir_base_descartavel() -> None:
    base = os.environ.get("KAMBA_DB_NAME", "")
    # Igualdade e nao sufixo: com `endswith("_gate8")`, uma base chamada
    # `producao_gate8` passava o trinco.
    if base != BASE_DESCARTAVEL:
        raise unittest.SkipTest(
            f"KAMBA_DB_NAME={base!r} nao e {BASE_DESCARTAVEL!r}. Os testes do "
            "gate 8 apagam o schema `platform` e so correm contra a base "
            "descartavel que `python db/gate_bd.py` cria."
        )


def alembic_cli(*argumentos: str) -> subprocess.CompletedProcess:
    """Corre o Alembic pela linha de comandos, como o criterio de aceitacao diz.

    Um processo novo por chamada. E o que `test_migracao.TestCiclo` usa para o
    ciclo `upgrade -> downgrade -> upgrade` do criterio 1 do KAM-003; o resto
    da suite usa `alembic`, que faz o mesmo sem pagar o arranque do processo.
    """
    return subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "migrations/alembic.ini", *argumentos],
        cwd=DB,
        capture_output=True,
        text=True,
    )


def alembic(*argumentos: str) -> subprocess.CompletedProcess:
    """Corre o Alembic **neste processo**, pela entrada da linha de comandos.

    `CommandLine` e a classe que o executavel `alembic` usa: o mesmo analisador
    de argumentos, a mesma leitura do `alembic.ini`, o mesmo `env.py`, as mesmas
    revisoes. O que nao se paga e o arranque de um interpretador e a importacao
    do SQLAlchemy em cada chamada — medido em Windows, oito a nove segundos por
    chamada, numa suite que faz dezenas. Devolve o mesmo que `alembic_cli`:
    codigo de saida, saida e erros, com o *traceback* de uma revisao que falhe
    nos erros. `TestCiclo` confere que os dois dizem o mesmo.

    A `Config` constroi-se aqui, e nao por `CommandLine.main`, so para lhe dar
    onde escrever: a omissao do seu `stdout` e o `sys.stdout` do momento em que
    o modulo foi importado, que um `redirect_stdout` ja nao apanha.
    """
    import contextlib
    import io
    import traceback

    from alembic.config import CommandLine, Config

    saida, erros = io.StringIO(), io.StringIO()
    codigo = 0
    comando = ["-c", "migrations/alembic.ini", *argumentos]
    with (
        contextlib.chdir(DB),
        contextlib.redirect_stdout(saida),
        contextlib.redirect_stderr(erros),
    ):
        try:
            linha = CommandLine(prog="alembic")
            opcoes = linha.parser.parse_args(comando)
            linha.run_cmd(
                Config(file_="migrations/alembic.ini", stdout=saida, cmd_opts=opcoes),
                opcoes,
            )
        except SystemExit as saiu:
            codigo = saiu.code if isinstance(saiu.code, int) else int(saiu.code is not None)
        except Exception:  # noqa: BLE001 — uma revisao que falha e um resultado, nao um erro do teste
            traceback.print_exc(file=erros)
            codigo = 1
    return subprocess.CompletedProcess(comando, codigo, saida.getvalue(), erros.getvalue())


def _exigir_sucesso(resultado: subprocess.CompletedProcess, argumentos: tuple) -> None:
    if resultado.returncode != 0:
        raise AssertionError(
            f"alembic {' '.join(argumentos)} falhou ({resultado.returncode}):\n"
            f"{resultado.stdout}\n{resultado.stderr}"
        )


def alembic_ok(*argumentos: str) -> None:
    _exigir_sucesso(alembic(*argumentos), argumentos)


def alembic_cli_ok(*argumentos: str) -> None:
    _exigir_sucesso(alembic_cli(*argumentos), argumentos)


def sqlstate(excepcao: BaseException) -> str:
    """O SQLSTATE de um erro do pg8000 (campo `C` da mensagem do servidor)."""
    for argumento in excepcao.args:
        if isinstance(argumento, dict) and "C" in argumento:
            return str(argumento["C"])
    return ""


#: SQLSTATE por nome, para os testes dizerem o que esperam e nao um numero.
VIOLACAO_DE_CHECK = "23514"
VIOLACAO_DE_UNICIDADE = "23505"
VIOLACAO_DE_FK = "23503"
VIOLACAO_DE_NOT_NULL = "23502"
PRIVILEGIO_INSUFICIENTE = "42501"


def revisao_de_cabeca() -> str:
    """A revisao de que nenhuma outra desce.

    Le-se da cadeia e nao do nome dos ficheiros: um lote pode por a `0172` por cima da `0175`, e com o numero
    mais alto a base nunca parecia estar na cabeca, e as provas de descida saltavam (KAM-531).
    """
    desce_de = {
        ficheiro.name[:4]: re.search(r'^down_revision[^=]*= *"?(\w+)', ficheiro.read_text(encoding="utf-8"), re.MULTILINE)[1]
        for ficheiro in (DB / "migrations" / "versions").glob("[0-9][0-9][0-9][0-9]_*.py")
    }
    [cabeca] = set(desce_de) - set(desce_de.values())
    return cabeca


def em_head() -> bool:
    """A base ja esta na revisao de cabeca? Sem lancar um processo do Alembic.

    Cada `alembic upgrade head` e um processo novo, e sao segundos — mesmo
    quando nao ha nada para fazer, que e o caso de quase todas as classes de
    teste. Pergunta-se a base em que revisao esta e so se chama o Alembic
    quando a resposta nao e a cabeca. Quem prova as migracoes em si
    (`test_migracao.TestCiclo`, `test_identidade_schema.TestDowngradeDa0003`)
    chama o Alembic sempre, e nao passa por aqui.
    """
    import pg8000.dbapi

    conexao = ligacao.ligar("admin")
    try:
        cursor = conexao.cursor()
        cursor.execute("SELECT version_num FROM public.alembic_version")
        return [tuple(linha) for linha in cursor.fetchall()] == [(revisao_de_cabeca(),)]
    except pg8000.dbapi.DatabaseError:
        return False  # a tabela de versao ainda nao existe: base por migrar
    finally:
        conexao.close()


class ComBase(unittest.TestCase):
    """Garante papeis criados e o schema em `head` antes de cada classe."""

    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        bootstrap.aplicar()
        if not em_head():
            alembic_ok("upgrade", "head")

    def setUp(self) -> None:
        self._conexoes = []

    def tearDown(self) -> None:
        self._fechar_conexoes()

    def _fechar_conexoes(self) -> None:
        while self._conexoes:
            conexao = self._conexoes.pop()
            try:
                conexao.rollback()
            finally:
                conexao.close()

    def ligar(self, identidade: str):
        """Ligacao que nunca faz `commit`: cada teste desfaz o que escreveu."""
        conexao = ligacao.ligar(identidade)
        self._conexoes.append(conexao)
        # O `tearDown` nao corre quando o `setUp` de uma subclasse falha, e as
        # ligacoes ficavam abertas ate ao fim da bateria. Uma mutacao que parte
        # um `setUp` esgotava-as assim («too many clients») e saia como `PROVA
        # INVALIDA`, com o teste que a mata a morder.
        self.addCleanup(self._fechar_conexoes)
        return conexao

    def consultar(self, sql: str, parametros: tuple = (), identidade: str = "admin"):
        cursor = self.ligar(identidade).cursor()
        cursor.execute(sql, parametros)
        # O pg8000 devolve listas; normaliza-se para tuplos, que se comparam
        # e entram em conjuntos.
        return [tuple(linha) for linha in cursor.fetchall()]

    def assertErroSql(self, esperado: str, cursor, sql: str, parametros: tuple = ()):
        """A instrucao tem de falhar, e com o SQLSTATE esperado.

        Corre dentro de um `SAVEPOINT`: um erro aborta a transaccao inteira no
        PostgreSQL, e sem ele o teste perdia o que ja tinha inserido (o tenant
        de que o caso negativo precisa) e nao podia continuar na mesma ligacao.
        """
        import pg8000.dbapi

        cursor.execute("SAVEPOINT caso_negativo")
        try:
            with self.assertRaises(pg8000.dbapi.DatabaseError) as capturado:
                cursor.execute(sql, parametros)
        finally:
            cursor.execute("ROLLBACK TO SAVEPOINT caso_negativo")
        self.assertEqual(
            sqlstate(capturado.exception),
            esperado,
            f"falhou, mas nao pela razao esperada: {capturado.exception}",
        )


#: Onde vivem as constantes de SQL do consumidor (KAM-006).
CONSULTAS_DO_CONSUMIDOR = (
    Path(__file__).resolve().parents[2]
    / "packages" / "core-ts" / "src" / "eventos" / "consultas_consumo.ts"
)


def _com_os_moldes(sql: str, texto: str) -> str:
    """O `sql` com os `${…}` resolvidos pelo que **o proprio ficheiro** declara.

    Duas formas, as que os modulos usam: `${molde("alias")}`, de um
    `export const molde = (o: string): string => `…`;`, e `${CONSTANTE}`, de um
    numero (KAM-475), de um texto simples (KAM-547) ou de um trecho de SQL (KAM-540). Qualquer outra falha aqui com o nome: chegava ao motor
    como `syntax error at or near "$"`, que nao diz qual e.
    """
    def resolver(achado: re.Match[str]) -> str:
        nome, alias = achado.group(1), achado.group(2)
        if alias is None:
            valor = re.search(rf"export const {nome} = ([\d_]+);", texto)
            if valor:
                return valor.group(1).replace("_", "")
            # Um texto simples (KAM-547): sem plica nem barra, que mudavam de sentido dentro do SQL.
            cadeia = re.search(rf"""export const {nome} = "([^"'\\\n]*)";""", texto)
            if cadeia:
                return cadeia.group(1)
            # Uma condicao partilhada por varias consultas (KAM-540), que pode ter outras dentro.
            trecho = re.search(rf"export const {nome} = `([^`]*)`;", texto)
            if trecho:
                return _com_os_moldes(trecho.group(1), texto)
        else:
            molde = re.search(rf"(?:export )?const {nome} = \((\w+): string\): string => `(.*?)`;", texto, re.S)
            if molde:
                # Um molde pode chamar outro com o seu parametro: `${outro(o)}` (KAM-411).
                corpo = molde.group(2).replace(f"${{{molde.group(1)}}}", alias)
                return _com_os_moldes(corpo.replace(f"({molde.group(1)})}}", f'("{alias}")}}'), texto)
        raise AssertionError(f"nao se sabe ler {achado.group(0)}")

    return re.sub(r"\$\{(\w+)(?:\(\"(\w+)\"\))?\}", resolver, sql)


class ConsultaDoTypeScript:
    """Uma constante de SQL do TypeScript, pronta para o `pg8000`.

    Existe para que uma suite de base de dados exercite **o SQL do modulo** e
    nao uma copia dele: uma copia prova que a copia funciona.

    **O `pg8000` nao tem `$n`: tem `%s`, e liga-os pela ordem em que aparecem
    no texto.** O `SQL_FECHAR_ACCAO` escreve `SET estado = $2, resultado = $3
    ... WHERE idempotency_key = $1`, pelo que a troca ingenua de `$n` por `%s`
    muda o significado dos argumentos — e o PostgreSQL recusou, a primeira
    execucao desta classe, um `'feita'` onde esperava `jsonb`. Por isso guarda
    a **ordem** dos marcadores e reordena o que se lhe passa: quem chama
    escreve os argumentos pela numeracao do documento.
    """

    def __init__(self, nome: str, ficheiro: Path | None = None) -> None:
        caminho = CONSULTAS_DO_CONSUMIDOR if ficheiro is None else ficheiro
        texto = caminho.read_text(encoding="utf-8")
        achado = re.search(rf"export const {nome} = `(.*?)`;", texto, re.S)
        # Um molde pode vir de outro `consultas.ts` (KAM-482): junta-se o texto dele.
        for vizinho in re.findall(r'^import \{[^}]*\} from "(\.[^"]*consultas\.ts)";', texto, re.M):
            texto += (caminho.parent / vizinho).read_text(encoding="utf-8")
        # E uma constante que o SQL usa pode vir de outro modulo (KAM-547): junta-se o de onde se importa.
        usadas = set(re.findall(r"\$\{(\w+)\}", achado.group(1))) if achado else set()
        for nomes, vizinho in re.findall(r'^import \{([^}]*)\} from "(\.[^"]*\.ts)";', texto, re.M):
            if usadas & set(re.findall(r"\w+", nomes)) and (caminho.parent / vizinho).is_file():
                texto += (caminho.parent / vizinho).read_text(encoding="utf-8")
        if achado is None:
            raise AssertionError(f"nao se encontrou {nome} em {caminho.name}")
        self.nome = nome
        self.fonte = _com_os_moldes(achado.group(1), texto)
        self.ordem = [int(n) for n in re.findall(r"\$(\d+)", self.fonte)]
        # **O `%` literal duplica-se, e isto nao e cosmetica.** O `paramstyle`
        # do pg8000 e `format`: um `%` que nao seja `%s` ou `%%` levanta
        # `InterfaceError: Only %s and %% are supported in the query`. O
        # `SQL_PESQUISAR` do KAM-043 e o primeiro a trazer um — `nome % $2`, o
        # operador de semelhanca de trigramas do `pg_trgm`, que e o unico que
        # usa o indice GIN (o `similarity()` na clausula nao o usa). O SQL do
        # modulo esta correcto; o que precisa de escape e o driver desta suite,
        # e o escape e aqui para que o modulo nao tenha de saber que ela existe.
        #
        # **Antes** do `$n -> %s`, senao duplicava os `%s` que acabou de criar.
        self.sql = re.sub(r"\$\d+", "%s", self.fonte.replace("%", "%%"))

    def args(self, *valores: object) -> tuple[object, ...]:
        """Os `valores` — na numeracao do documento — pela ordem do texto.

        **Um marcador pode repetir-se, e desde o KAM-045 repete-se.** A
        comparacao e sobre o conjunto dos marcadores e nao sobre a lista: o
        `SQL_RESERVAR` das reservas de stock escreve o `$3` duas vezes — uma no
        `SET stock_reservada = stock_reservada + $3` e outra no predicado
        `stock_quantidade - stock_reservada >= $3` —, e as duas tem de ser o
        mesmo numero, senao a reserva promete uma quantidade e verifica outra.

        O `return` desta funcao **ja** tratava o caso: mapeia por posicao, pelo
        que um marcador repetido recebe o mesmo valor nas duas posicoes. Era so
        a asercao que o proibia, e proibia SQL legitimo — passar a quantidade
        como `$3` e `$4` para satisfazer o verificador era criar dois parametros
        que tem de ser iguais, que e a forma de os deixar divergir.

        O que a asercao continua a garantir e o que importa: os marcadores sao
        **exactamente** `$1` a `$n`, sem buracos e sem numeros a mais.
        """
        if sorted(set(self.ordem)) != list(range(1, len(valores) + 1)):
            raise AssertionError(
                f"{self.nome} tem os marcadores {self.ordem} e deram-se "
                f"{len(valores)} argumentos"
            )
        return tuple(valores[n - 1] for n in self.ordem)
