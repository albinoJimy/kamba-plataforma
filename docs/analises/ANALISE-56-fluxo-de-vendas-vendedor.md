# Fluxo de vendas pelo WhatsApp contra o Vendedor: matriz requisito a requisito e tickets de todas as lacunas (ANALISE-56)

| Campo | Valor |
|---|---|
| Objecto | O documento do fundador «Fluxo completo de vendas pelo WhatsApp — Loja com grande volume de stock (Angola)», guardado em [`../produto/fluxo-de-vendas-whatsapp.md`](../produto/fluxo-de-vendas-whatsapp.md), comparado com o sistema na perspectiva da vertical Vendedor (`services/agr/src/kamba_agr/verticais/vendedor/`), com o COM, o PAY, o IDX, o canal e o painel |
| Método | Requisitos atómicos numerados (R-001 a R-323), auditados por um revisor adversarial de omissões; uma linha de matriz por requisito, verificada por nove subagentes em paralelo contra a `publico/main` (`1b32cdf0`); destino para cada lacuna |
| Data | 2026-12-22 |
| Fase | **P** (Piloto) em todos os tickets abertos, por decisão do fundador de 2026-12-22 |
| Ticket | KAM-382 (`../../specs/tickets/KAM-382.md`), que abre o KAM-383 a KAM-416 |
| Classificação | Interno — análise e proposta ao fundador |
| Estado | Proposta. Nada aqui está ratificado; as decisões do §8 são do fundador |

---

## 1. Porque esta análise existe

É a terceira comparação deste documento com o sistema. As duas primeiras (2026-12-18 e
2026-12-21) trabalharam por resumo, e cada nova leitura encontrava lacunas que a anterior não
vira. Esta trabalha requisito a requisito, e o §9 dá o comando que confere que nenhum requisito
ficou sem linha nem sem destino, que a evidência citada existe e que os tickets dizem o mesmo que
a matriz. O comando não prova que o estado de cada linha está certo: isso é o trabalho da revisão
adversarial, que corrigiu 22 linhas (§4.2). Uma verificação seguinte pode ainda corrigir estados;
não deve encontrar um requisito sem linha nem uma lacuna sem destino.

## 2. Método

1. **Fonte.** O texto do documento, sem as imagens, foi guardado em
   [`../produto/fluxo-de-vendas-whatsapp.md`](../produto/fluxo-de-vendas-whatsapp.md), com as três
   tabelas da casa. Os valores dos exemplos (nomes, preços, códigos) são ilustrativos e não viram
   requisitos.
2. **Extracção.** Cada frase com um «deve», uma opção de menu, um estado, um dado a recolher ou um
   indicador virou um requisito atómico. Uma opção de menu é um requisito por si (R-317 a R-323).
   Requisitos repetidos em secções diferentes ficam os dois, com referência cruzada na nota.
3. **Auditoria de omissões.** Um subagente adversarial recebeu só o documento e a lista, com a
   ordem de procurar o que faltava (§3).
4. **Verificação.** Nove subagentes em paralelo, um por bloco de requisitos, leram o código, os
   manifestos de `staging`, as migrações, o canon e os epics, e deram a cada requisito um estado,
   a evidência em `caminho:linha` e a escala. As contradições entre verificadores decidiram-se com
   leitura própria (§4.2).
5. **Destino.** Cada estado que não é LIGADO tem um destino: um ticket existente cujo bloco o cobre
   (com a linha, §6.2), ou um dos tickets novos (§6.1), ou FORA com a razão escrita.

### 2.1 Os estados

| Estado | Significado |
|---|---|
| LIGADO | Existe e corre em `staging` com a configuração do manifesto |
| FLAG | Existe em código, mas uma flag ou configuração o desliga em `staging` |
| DESENHO | Está nas specs ou nos documentos técnicos, sem código que o faça |
| AUSENTE | Nem código nem desenho |
| FORA | Fora de âmbito, com razão escrita (decisão do fundador ou do canon) |

A escala de cada linha é a da casa: **CONFIRMADO** (lido no código ou no manifesto), **INDÍCIO**
(inferência ou fonte secundária), **NÃO VERIFICADO**.

## 3. Os requisitos e a auditoria

A lista completa está na matriz (§5): 323 requisitos, R-001 a R-323.

### 3.1 O que o auditor encontrou na primeira lista

A primeira lista tinha 283 requisitos. O auditor de omissões devolveu **24 omissões, 22 fusões,
7 distorções e 5 inconsistências** do documento-fonte. O tratamento foi:

- **Omissões:** acrescentadas como R-284 a R-323, sem renumerar as linhas que já estavam a ser
  verificadas. Inclui o canal, a base externa de stock, os quatro blocos do §12, o estado da
  conversa guardado, o comprovativo da venda, os carrinhos abandonados e uma linha por opção de
  menu (R-317 a R-323).
- **Fusões e distorções:** 38 linhas reescritas para dizerem uma só coisa e na letra do documento
  (R-007, R-011 a R-014, R-018, R-022, R-024, R-029, R-031 a R-033, R-041, R-045, R-054, R-066,
  R-067, R-078, R-079, R-081, R-083, R-089, R-109, R-120, R-127, R-138, R-145, R-153, R-161, R-172,
  R-180, R-195, R-198 a R-200, R-218, R-219, R-263, R-276).
- **Inconsistências do documento-fonte**, que ficam escritas e não se resolvem aqui. A principal: o
  documento põe «Pagamento em verificação» entre os estados da encomenda (R-152), mas é um estado
  do pagamento. A matriz trata-o como estado do pagamento (R-248), e as três máquinas ficam
  separadas (§4.4).

## 4. Visão geral

### 4.1 Contagens

117 EXISTE ligado em staging, 41 EXISTE atrás de flag desligada, 76 SÓ DESENHADO, 88 AUSENTE, 1 FORA DE ÂMBITO. São **206** requisitos que não estão ligados, e todos têm destino.

### 4.2 Correcções feitas na consolidação e na revisão adversarial

Na consolidação, cinco linhas mudaram de estado depois de cruzar verificadores ou de ler o código à
mão:

| R | De | Para | Porquê |
|---|---|---|---|
| R-078 | DESENHO | LIGADO | O cliente ouve «em stock» ou «sem stock», e o stock volta a conferir-se na criação (`services/com/src/orders/create_order.ts:670`). O número fica escondido por decisão |
| R-081 | AUSENTE | LIGADO | A lista de quantidades já mostra quantidade, preço e disponibilidade (`nos.py:3079`) |
| R-127 | AUSENTE | LIGADO | O botão de confirmar existe no resumo final (`nos.py:2949`) |
| R-309 | LIGADO | DESENHO | O `propose_cart` não confere a quantidade (`services/com/src/orders/cart.ts:415-432`); só a criação confere. O comentário de `nos.py:2273` diz o contrário |
| R-310 | LIGADO | FLAG | `KAMBA_PAY_CONFORMIDADE` vazio em `staging` (`infra/k3s/staging/manifestos/pay.yaml:14`) desliga o RPS do ProxyPay: sem *webhook* nem reconciliação |

A revisão adversarial independente corrigiu mais dezassete, todas lidas de novo no código:

| R | Para | Porquê |
|---|---|---|
| R-136, R-198, R-312 | FLAG | O varrimento das reservas é biblioteca por agendar (`infra/k3s/staging/jobs.yaml:222-236`, `services/com/src/reservations/expire.ts:1-10`) e a expiração das cobranças só corre com o RPS, desligado. Destino: KAM-289 |
| R-150 | AUSENTE | O MED só descarrega imagens do dono (`packages/core-ts/src/chr/chr.ts:638-643`). Destino: KAM-384 e KAM-402 |
| R-147 | DESENHO | Banco, titular e IBAN não são estruturados. Destino: KAM-402 |
| R-228, R-229, R-289 | DESENHO | Não há estado de conversa explícito (`services/agr/src/kamba_agr/estado.py:65`). Destino: KAM-416. As R-230 a R-247 ficam ligadas pelo comportamento de cada passo; a explicitação do estado é a linha R-289 |
| R-265, R-266, R-268, R-269 | DESENHO | Só contadores globais sem tenant. Destino: KAM-412 |
| R-035, R-036, R-319 | AUSENTE | A capacidade existe por texto, mas não a opção no menu inicial, como na R-317 e na R-318. Destino: KAM-383 |

E três notas foram corrigidas sem mudar o estado: R-008 (são três ofertas, não cinco), R-078 (o
cliente só ouve «sem stock» quando falta) e R-292 (a reconciliação do ProxyPay está desligada).

### 4.3 Por etapa

| Grupo | Total | LIGADO | FLAG | DESENHO | AUSENTE | FORA |
|---|---:|---:|---:|---:|---:|---:|
| Visão geral — Introdução e visão geral | 26 | 13 | 4 | 6 | 3 | 0 |
| Etapa 01 — Entrada e recepção | 17 | 6 | 0 | 1 | 10 | 0 |
| Etapa 02 — Pesquisa | 26 | 10 | 5 | 4 | 7 | 0 |
| Etapa 03 — Apresentação | 16 | 6 | 0 | 9 | 1 | 0 |
| Etapa 04 — Selecção e configuração | 9 | 2 | 0 | 5 | 2 | 0 |
| Etapa 05 — Carrinho | 17 | 8 | 0 | 3 | 6 | 0 |
| Etapa 06 — Identificação do cliente | 9 | 1 | 0 | 1 | 7 | 0 |
| Etapa 07 — Entrega ou levantamento | 17 | 1 | 0 | 8 | 8 | 0 |
| Etapa 08 — Validação e confirmação | 15 | 9 | 1 | 3 | 2 | 0 |
| Etapa 09 — Pagamento | 26 | 7 | 13 | 3 | 3 | 0 |
| Etapa 10 — Confirmação do pagamento | 16 | 7 | 5 | 2 | 2 | 0 |
| Etapa 11 — Preparação e conclusão | 20 | 5 | 1 | 3 | 11 | 0 |
| §6 — Situações excepcionais | 17 | 2 | 5 | 3 | 6 | 1 |
| §7 — Arquitectura funcional | 17 | 8 | 1 | 6 | 2 | 0 |
| §8 — Stock muito grande | 13 | 9 | 1 | 0 | 3 | 0 |
| §9 — Estados da conversa | 22 | 13 | 0 | 7 | 2 | 0 |
| §10 — Backoffice | 16 | 9 | 0 | 1 | 6 | 0 |
| §11 — Indicadores | 13 | 0 | 1 | 8 | 4 | 0 |
| §12 — Estratégia de implementação | 7 | 0 | 3 | 1 | 3 | 0 |
| §13 — Decisões a fechar | 4 | 1 | 1 | 2 | 0 | 0 |
| **Total** | **323** | **117** | **41** | **76** | **88** | **1** |

O que a tabela diz, etapa a etapa:

- **Etapa 01 (entrada).** A saudação é texto livre; não há menu de cinco opções, cliente recorrente
  nem retoma proactiva. Vai ao KAM-383 e ao KAM-409.
- **Etapas 02 a 04 (pesquisa, apresentação, selecção).** A pesquisa por texto, a correcção de erros,
  a actualização do índice e o filtro dos comercializáveis estão ligados. Faltam a referência e o
  código de barras (KAM-385), os filtros estruturados (KAM-386), a ficha do produto (KAM-388) e as
  variantes (KAM-389). A pesquisa semântica corre lexical em `staging` (KAM-063, KAM-199).
- **Etapa 05 (carrinho).** O carrinho tem uma linha e vive 30 minutos no *checkpoint*. KAM-392 e
  KAM-393.
- **Etapa 06 (identificação).** Só existe o número do WhatsApp, cifrado. KAM-394.
- **Etapa 07 (entrega).** O AGR fixa `levantamento` em silêncio. KAM-395, KAM-396 e KAM-397.
- **Etapa 08 (confirmação).** O resumo tem artigo e total, e três botões. KAM-398 e KAM-399.
- **Etapas 09 e 10 (pagamento).** Só a transferência pelo ManualProvider está ligada (KAM-318). O
  cliente não escolhe o meio, o Multicaixa Express está desligado de forma fixa, o numerário existe
  só na biblioteca, e não há recusado, parcial nem expiração das cobranças manuais. KAM-400 a
  KAM-405.
- **Etapa 11 (preparação e conclusão).** Depois de `paga`, a encomenda não anda: a rota de transição
  não tem chamador. KAM-406, KAM-407 e KAM-408.
- **§10 e §11 (backoffice e indicadores).** O painel lê encomendas filtradas por estado; não há
  resumo do dia, fila, gestão de reservas nem indicadores. KAM-410, KAM-411 e KAM-412.

### 4.4 Por bloco do §12

| Grupo | Total | LIGADO | FLAG | DESENHO | AUSENTE | FORA |
|---|---:|---:|---:|---:|---:|---:|
| Bloco 1 — Catálogo e pesquisa | 64 | 27 | 6 | 18 | 13 | 0 |
| Bloco 2 — Processo comercial | 78 | 24 | 2 | 18 | 34 | 0 |
| Bloco 3 — Pagamentos | 42 | 14 | 18 | 5 | 5 | 0 |
| Bloco 4 — Operação e inteligência | 29 | 9 | 1 | 9 | 10 | 0 |
| Transversal — Entrada, excepções, estados, arquitectura e decisões | 110 | 43 | 14 | 26 | 26 | 1 |
| **Total** | **323** | **117** | **41** | **76** | **88** | **1** |

O §12 do documento recomenda começar pelo Bloco 1. A ordem do §7 segue outra regra: começa pelo que
desbloqueia mais tickets (carrinho, identificação, levantamento, meio de pagamento), e o Bloco 1
corre em paralelo.

### 4.5 As três máquinas de estado

Ficam separadas, porque o documento as mistura num ponto (R-152) e o sistema já as separa.

**Conversa.** O estado é o `stage` do grafo (`services/agr/src/kamba_agr/estado.py:66`) mais o
`mode` da conversa (`db/migrations/versions/0009_conversas.py:104`), que diz quem fala (agente,
humano, pausa). Os estados de negócio que o §9 do documento pede (a pesquisar, carrinho aberto, a
recolher dados, à espera de pagamento, concluída) não estão todos no `stage`: o carrinho e os dados
vivem no estado do turno, e `done` só o escreve o fecho de *handoff* (`nos.py:3719`). O turno é
guardado no *checkpoint*, mas não como estado de negócio legível (R-289), e o carrinho expira em
30 minutos (`services/agr/src/kamba_agr/verticais/vendedor/nos.py:134-136`). Tickets: KAM-416,
KAM-383, KAM-392, KAM-393, KAM-394, KAM-408.

**Encomenda.** Doze estados na `0030` (`db/migrations/versions/0030_encomendas_e_estados.py:316`),
de `criada` a `reembolsada`. As transições de entrega estão atrás de `COM_DELIVERY_ENABLED`, desligada
em `staging`. Não há preparação, conferência nem pronta, e nenhum serviço chama a transição depois
de `paga`. Tickets: KAM-399 (cancelamento), KAM-406 (preparação), KAM-408 (entrega e conclusão).

**Pagamento.** Dez estados na `0029` (`db/migrations/versions/0029_ledger_de_pagamentos.py:170`).
A confirmação manual auditada (KAM-318) leva a `paga`; uma rejeição devolve a cobrança a `emitida`,
sem estado de recusa visível; não há estado parcial; em `staging` nenhuma cobrança manual expira.
Tickets: KAM-400, KAM-401, KAM-402, KAM-403, KAM-404, KAM-405.

## 5. A matriz

Uma linha por requisito. «Ticket que já o refere» é o que o verificador encontrou no backlog (pode
ser parcial); «Destino» é onde a lacuna se fecha.

| R | Secção | Requisito | Estado | Evidência | Ticket que já o refere | Destino | Escala | Nota |
|---|---|---|---|---|---|---|---|---|
| R-001 | Intro | O sistema consulta o stock | LIGADO | services/agr/src/kamba_agr/tls/com.py:338; specs/EPIC-03_Agent_Runtime_Verticais.md:8456 | KAM-334; KAM-045 | — | CONFIRMADO | get_price_stock devolve fact stock (livre = quantidade − reservada); em staging, fact 20 medido a 2026-12-21. |
| R-002 | Intro | O sistema localiza produtos | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2116; services/agr/src/kamba_agr/tls/idx.py:157 | KAM-061; KAM-031 | — | CONFIRMADO | search_catalog sobre o índice, com limiar e pergunta de ambiguidade (KAM-062). |
| R-003 | Intro | O sistema gere encomendas | LIGADO | services/com/src/orders/create_order.ts:888; services/com/src/api/interna.ts:647 | KAM-044; KAM-046 | — | CONFIRMADO | Encomendas no orders_mirror com máquina de estados e transições por versão; criação pela saga do §6.3. |
| R-004 | Intro | O sistema acompanha pagamentos | LIGADO | db/migrations/versions/0029_ledger_de_pagamentos.py:170; services/agr/src/kamba_agr/verticais/vendedor/nos.py:392 | KAM-053, KAM-318 | — | CONFIRMADO | Ledger payment_events e cobranças; o Vendedor diz o estado do pagamento por frase. Caminho manual activo em staging. |
| R-005 | Intro | O sistema controla a entrega | FLAG | db/migrations/versions/0030_encomendas_e_estados.py:356; services/com/src/server.ts:138 | KAM-050 | KAM-408 | CONFIRMADO | paga→em_entrega→entregue atrás de COM_DELIVERY_ENABLED, ausente do staging; só estados, sem entrega modelada. Diferido por specs/INDICE.md:536. |
| R-006 | Intro | O assistente integra-se com o sistema de gestão de stock, e não é um fluxo sobre catálogo estático | DESENHO | services/com/src/produtos/consultas.ts:197; specs/EPIC-05_Pagamentos_Billing.md:2665 | KAM-099 (critério 2); KAM-381 (seguimento 9, não aberto) | KAM-390 | CONFIRMADO | Registo próprio tem coluna de quantidade, mas só a semente de staging a escreve; dono não declara (5B do KAM-277, sem ticket). |
| R-007 | Intro | O cliente entra em contacto | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2078; services/agr/src/kamba_agr/verticais/vendedor/nos.py:1825 | KAM-031 (objectivo); KAM-061 (objectivo) | — | CONFIRMADO | Pesquisa por texto livre sem operador: classify → retrieve (search_catalog) → compose; classificadores LLM ligados em staging. |
| R-008 | Intro | O cliente compara opções | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2996; specs/EPIC-03_Agent_Runtime_Verticais.md:8456 | KAM-375 (critério 9) | — | INDÍCIO | Lista até três ofertas com nome e preço (LIMIT 3 em libs/py-core/src/kamba_core/idx/pesquisa.py:136); «ver mais» atrás de KAMBA_PAGINACAO_DO_VENDEDOR, ausente de staging; sem comparar atributos (ficha no KAM-388). |
| R-009 | Intro | O cliente adiciona vários artigos ao carrinho | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2318; services/com/src/orders/cart.ts:370 | nenhum | KAM-392 | CONFIRMADO | COM e tool aceitam items[] (02 §6.2); o grafo monta carrinho de UMA linha; novo pedido substitui a linha. |
| R-010 | Intro | O cliente confirma a encomenda | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2466; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2528 | KAM-283 (confirmar no turno seguinte) | — | CONFIRMADO | Botão confirm:{cart_id} → confirm_gate → create_order → criar_pedido. |
| R-011 | Intro | O cliente paga | LIGADO | services/agr/src/kamba_agr/eventos/handlers.py:300; services/com/src/payments/efeito.ts:420 | KAM-318, KAM-284, KAM-055 | — | CONFIRMADO | Paga pelo manual (dono confirma) e aviso order.paid ao cliente; texto sem número nem valor. |
| R-012 | Intro | Nem todas as etapas exigem um operador (o âmbito depende da decisão 3 do §13, R-282) | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2528; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2712 | KAM-031 (objectivo); KAM-318 (objectivo) | — | INDÍCIO | Compra fecha sem operador; mas confirmação do pagamento manual é da loja (ADR-013) e preço sob_consulta vai ao dono. |
| R-013 | Intro | Pagamento por Multicaixa Express (electrónico, mediante integração disponível) | FLAG | packages/core-ts/src/pagamentos/proxypay/opg.ts:1; services/pay/src/server.ts:137 | KAM-056, KAM-278 (bloqueio KAM-103) | KAM-405 | CONFIRMADO | Adaptador OPG só biblioteca, proxypayOpgEnabled:false fixo; KAMBA_PAY_CONFORMIDADE vazia em staging desliga também o RPS. |
| R-014 | Intro | Pagamento por transferência bancária para a conta da loja | LIGADO | services/agr/src/kamba_agr/eventos/handlers.py:851; services/agr/src/kamba_agr/tls/pagamento_manual.py:285 | KAM-318 | — | CONFIRMADO | Transferência fora da plataforma pelo ManualProvider; instruções da conta, declaração «paguei», confirmação do dono. |
| R-015 | Intro | Pagamento em numerário quando a operação da loja o permitir | FLAG | packages/core-ts/src/pagamentos/manual.ts:661; services/pay/src/emissao.ts:300 | KAM-054 | KAM-401 | CONFIRMADO | cod só na biblioteca; a emissão fixa codActivado:false. Numerário na loja só desenhado (docs/tecnica/04:147). |
| R-016 | Intro | Entrega ao domicílio | DESENHO | services/com/src/orders/intents.ts:154; docs/tecnica/07_Geo_Logistica_Federada.md:32 | nenhum | KAM-395 | CONFIRMADO | COM aceita entrega_modo 'entrega', mas AGR nunca a envia e não há morada; 07:32 põe GEO em C, INDICE:536 em Fase 2. |
| R-017 | Intro | Levantamento na loja | DESENHO | services/agr/src/kamba_agr/tls/com.py:106; docs/tecnica/07_Geo_Logistica_Federada.md:32 | nenhum | KAM-397 | CONFIRMADO | Levantamento fixado em silêncio em todas as encomendas; cliente não é informado nem recebe morada/horário da loja. |
| R-018 | Intro | Clientes que preferem mensagens de voz são servidos (capacidade; o qualificador «quando tecnicamente suportado» de R-042 aplica-se) | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:1611; services/agr/src/kamba_agr/__main__.py:442 | KAM-036 (objectivo, critério 3, aberto); KAM-107 (objectivo, aberto) | KAM-036; KAM-107 | CONFIRMADO | Nó stt existe mas a porta PortaDeStt nunca é ligada: nota de voz recebe ask_repeat a pedir texto. |
| R-019 | Intro | Clientes que não conhecem a referência exacta do produto | FLAG | libs/py-core/src/kamba_core/idx/pesquisa.py:131; services/agr/src/kamba_agr/__main__.py:952 | KAM-063; KAM-199 | KAM-415 | INDÍCIO | Lexical por palavras do nome com tolerância a erros está ligado; descrição livre semântica depende do vector, desligado em staging (sem modelo). |
| R-020 | Intro | Disponibilidade de stock em diferentes lojas ou armazéns | AUSENTE | — | nenhum | KAM-391 | CONFIRMADO | offer_terms tem chave (tenant_id, sku), sem loja nem armazém; nenhum desenho de stock multi-local. |
| R-021 | Intro | Intervenção humana em situações excepcionais | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/encaminhadores.py:117; services/agr/src/kamba_agr/verticais/vendedor/nos.py:3594 | KAM-034 (objectivo); KAM-370 (critério «O handoff abre conversa viva», [x]) | — | CONFIRMADO | Handoff por pedido, guarda sensível/injecção repetida, falha upstream, orçamento aceite; HND/Chatwoot ligado em staging (KAMBA_HND_URL). |
| R-022 | §1 Etapa 1 | Entrada: saudação | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:3439; services/agr/src/kamba_agr/verticais/vendedor/nos.py:1912 | KAM-358 (critério saudação); KAM-359 (objectivo) | — | CONFIRMADO | Saudação → boas-vindas (flag KAMBA_JORNADA_DO_VENDEDOR ligada em staging), intenção por regras+LLM, encaminhamento por r_intent. |
| R-023 | §1 Etapa 2 | Pesquisa por nome, categoria, marca, referência, características ou descrição | AUSENTE | — | nenhum | KAM-385 | CONFIRMADO | Nome LIGADO; marca só como palavra do nome; categoria/características não indexadas; referência (SKU) não pesquisável. Parte mais fraca: referência. |
| R-024 | §1 Etapa 3 | Apresentação dos resultados: produtos disponíveis, preços, variantes e stock (imagens em R-296) | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2938; specs/EPIC-03_Agent_Runtime_Verticais.md:8024 | KAM-362; KAM-375 (critério 8) | KAM-389; KAM-362 | CONFIRMADO | Nome, preço e «sem stock» saem; imagem não chega (KAM-362) e variantes não existem; stock exacto FORA (D2). |
| R-025 | §1 Etapa 4 | Selecção: escolha de variantes, quantidades e adição ao carrinho | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:3079; services/agr/src/kamba_agr/validador/render.py:103 | KAM-375 (critério 8, parcial) | KAM-389 | CONFIRMADO | Quantidade por lista qty: ligada; var: aceite sem emissor (sem fact de variante); adição = substituição de linha única. |
| R-026 | §1 Etapa 5 | Gestão do carrinho: revisão, alteração de quantidades, remoção e continuação | AUSENTE | — | nenhum | KAM-392 | CONFIRMADO | Sem revisão/alteração/remoção/continuar; acções do carrinho são confirm:, cancelar, falar_com_humano. |
| R-027 | §1 Etapa 6 | Identificação do cliente: nome, contacto e dados necessários | AUSENTE | — | nenhum | KAM-394 | CONFIRMADO | Só o número WhatsApp (contact_endpoints.phone_enc, 0003:251); platform.contacts sem nome nem outros dados; grafo sem nó de identificação. |
| R-028 | §1 Etapa 7 | Entrega ou levantamento: modalidade, localização e cálculo dos custos | DESENHO | services/agr/src/kamba_agr/tls/com.py:101; docs/tecnica/07_Geo_Logistica_Federada.md:76 | nenhum | KAM-395 | CONFIRMADO | Sem nó de modalidade, local ou custo; 07 desenha P: ≤10 zonas e taxa manual. Fase 2 em INDICE:536. |
| R-029 | §1 Etapa 8 | Resumo e confirmação: validação de produtos, valores e stock (condições em R-295) | LIGADO | services/com/src/orders/create_order.ts:664; services/com/src/orders/create_order.ts:669 | KAM-046 (critério 6); KAM-290 | — | CONFIRMADO | Na confirmação revalida total (PRICE_CHANGED), stock (OUT_OF_STOCK) e tecto (LIMIT_EXCEEDED); «condições» não definidas. |
| R-030 | §1 Etapa 9 | Pagamento por Multicaixa Express, transferência ou numerário, conforme as opções disponíveis | FLAG | services/pay/src/server.ts:137; services/pay/src/emissao.ts:300 | KAM-054, KAM-056, KAM-318 | KAM-400 | CONFIRMADO | Só transferência (manual) activa; Express e numerário atrás de flag ou na biblioteca. |
| R-031 | §1 Etapa 10 | Confirmação do pagamento: verificação da transacção | LIGADO | services/com/src/payments/efeito.ts:420; db/migrations/versions/0032_confirmacao_manual_auditada.py:1149 | KAM-054, KAM-055, KAM-318 | — | INDÍCIO | Verificação é humana (dono, desafio do valor M-4) e a encomenda passa a paga automaticamente; verificação electrónica atrás de flag. |
| R-032 | §1 Etapa 11 | Conclusão: encaminhamento para entrega ou levantamento (comprovativo em R-294, preparação em R-173) | AUSENTE | — | nenhum | KAM-408 | CONFIRMADO | Sem comprovativo/recibo ao cliente; só o aviso order.paid «Vamos preparar» (handlers.py:300). Preparação e encaminhamento também ausentes. |
| R-033 | §1 | Fluxo não linear: voltar à pesquisa, adicionar, alterar quantidades ou pedir assistência a qualquer momento | AUSENTE | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2314; services/agr/src/kamba_agr/estado.py:149 | nenhum | KAM-392 | CONFIRMADO | Voltar à pesquisa e pedir humano a qualquer momento existe; carrinho tem um só artigo e nova proposta substitui-o: não acrescenta nem altera quantidades. |
| R-034 | Etapa 01 | Mensagem inicial de boas-vindas com menu de cinco opções | AUSENTE | services/agr/src/kamba_agr/verticais/vendedor/nos.py:287; services/agr/src/kamba_agr/verticais/vendedor/degradado/textos.py:104 | nenhum (KAM-037 só modo degradado; KAM-358 boas-vindas em texto livre) | KAM-383 | CONFIRMADO | Boas-vindas aprovada é texto livre sem menu; menu de 3 botões (pedido/loja/humano) só no modo degradado. |
| R-035 | Etapa 01 | Opção «Consultar uma encomenda» | AUSENTE | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2763 | nenhum | KAM-383 | CONFIRMADO | Corrigido na revisão adversarial: a consulta por texto existe (intenção encomenda, exige referência), mas não há a opção no menu inicial; o botão só existe no modo degradado. Igual à R-317. |
| R-036 | Etapa 01 | Opção «Informações sobre a loja» | AUSENTE | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2811; services/agr/src/kamba_agr/tls/get_store_info.py:16 | nenhum | KAM-383 | CONFIRMADO | Corrigido na revisão adversarial: a intenção info_loja existe por texto e devolve só nome, zona, Plus Code e fuso (sem morada nem horário, get_store_info.py:16-27); não há a opção no menu inicial. |
| R-037 | Etapa 01 | Identificar clientes recorrentes pelo número de telefone | AUSENTE | — | nenhum | KAM-383 | INDÍCIO | Contacto identificado por telefone (contact_id) e thread persiste, mas nenhum comportamento reconhece o cliente recorrente. |
| R-038 | Etapa 01 | Recuperar carrinhos pendentes quando existirem | AUSENTE | services/agr/src/kamba_agr/estado.py:149; services/agr/src/kamba_agr/verticais/vendedor/nos.py:136 | nenhum | KAM-383 | CONFIRMADO | Carrinho persiste no checkpoint 30 min (botão antigo ainda vale); nenhuma retoma: a entrada não o recupera nem o anuncia. |
| R-039 | Etapa 01 | Recuperar encomendas pendentes quando existirem | AUSENTE | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2694 | nenhum | KAM-383; KAM-409 | CONFIRMADO | Só reactivo: «paguei» escolhe a única cobrança pendente (flag ligada); estado do pedido exige referência. Sem retoma à entrada. |
| R-040 | Etapa 01 | Não obrigar o cliente a percorrer menus para procurar produtos | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:1102; services/agr/src/kamba_agr/verticais/vendedor/nos.py:1825 | KAM-031 (objectivo); KAM-359 (objectivo) | — | CONFIRMADO | Nenhum menu obrigatório: texto livre vai direito à pesquisa pelas regras e pelo classificador. |
| R-041 | Etapa 01 | Aceitar texto livre (quando tecnicamente suportado, como R-042 e R-043) | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:1308; infra/k3s/staging/manifestos/agr.yaml:72 | KAM-359 (objectivo) | — | CONFIRMADO | Texto livre gravado pelo CHR (agent_messages) e classificado; KAMBA_CLASSIFICADORES_DO_VENDEDOR ligada em staging. |
| R-042 | Etapa 01 | Aceitar áudio quando tecnicamente suportado | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/encaminhadores.py:90; services/agr/src/kamba_agr/__main__.py:1145 | KAM-036 (objectivo, aberto); KAM-107 (objectivo, aberto) | KAM-036; KAM-107 | CONFIRMADO | Áudio encaminhado ao nó stt, sem fornecedor STT: responde a pedir texto. Spike e pipeline por fazer. |
| R-043 | Etapa 01 | Aceitar imagens quando tecnicamente suportado | AUSENTE | packages/core-ts/src/chr/chr.ts:638; services/agr/src/kamba_agr/verticais/vendedor/nos.py:653 | nenhum | KAM-384 | CONFIRMADO | Foto do cliente não é guardada (só persona dono) nem legendada; turno image cai em texto e reusa a última frase. |
| R-044 | Etapa 01 | Disponibilizar atendimento humano | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:408; services/agr/src/kamba_agr/verticais/vendedor/nos.py:3594 | KAM-034 (objectivo); KAM-370 (critério «O handoff abre conversa viva», [x]) | — | CONFIRMADO | Intenção humano e botão falar_com_humano abrem handoff no HND/Chatwoot, ligado em staging. |
| R-045 | Etapa 02 | Não apresentar milhares de produtos ao cliente | LIGADO | libs/py-core/src/kamba_core/idx/pesquisa.py:136; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2116 | KAM-061 | — | CONFIRMADO | Pesquisa devolve até 3 ofertas (LIMIT 3), nunca o catálogo inteiro. |
| R-046 | Etapa 02 | Pesquisa por nome | LIGADO | db/indice.py:287; libs/py-core/src/kamba_core/idx/pesquisa.py:131 | KAM-061 | — | CONFIRMADO | Ramos trigrama e fts sobre nome_norm, em staging (idx.yaml). |
| R-047 | Etapa 02 | Pesquisa por categoria | DESENHO | libs/py-core/src/kamba_core/idx/consumidor.py:39; db/indice.py:187 | nenhum | KAM-386 | CONFIRMADO | categoria_canon existe no índice (peso B) mas o consumidor não a escreve; offer_terms.categoria (0088) não chega ao IDX. |
| R-048 | Etapa 02 | Pesquisa por marca | LIGADO | db/indice.py:186; libs/py-core/src/kamba_core/idx/consumidor.py:40 | KAM-062 | — | INDÍCIO | Marca só encontrada se estiver no nome; marca_canon sai do léxico, vazio em staging. |
| R-049 | Etapa 02 | Pesquisa por referência (SKU) | AUSENTE | — | nenhum | KAM-385 | CONFIRMADO | fts e trigrama cobrem nome/marca/categoria/descr, não o sku (db/indice.py:184-188). Mostrar SKU é FORA; pesquisar por ele não. |
| R-050 | Etapa 02 | Pesquisa por características | DESENHO | db/indice.py:188; libs/py-core/src/kamba_core/idx/consumidor.py:113 | nenhum | KAM-386 | CONFIRMADO | descr_norm desenhada (peso C) mas vazia: offer_terms não tem descrição nem atributos. |
| R-051 | Etapa 02 | Pesquisa por intervalo de preço | LIGADO | libs/py-core/src/kamba_core/idx/pesquisa.py:132; libs/py-core/src/kamba_core/idx/pesquisa.py:133 | KAM-355; KAM-062 (critério 2) | — | CONFIRMADO | «entre 100 e 150 mil», «até X» extraídos do texto e filtram a oferta viva em *_minor. |
| R-052 | Etapa 02 | Pesquisa por utilização | FLAG | services/agr/src/kamba_agr/__main__.py:952; specs/INDICE.md:544 | KAM-063; KAM-199 | KAM-386 | INDÍCIO | Utilização só casa por palavras do nome; precisa do semântico (desligado) e de descrição indexada (vazia). |
| R-053 | Etapa 02 | Pesquisa por descrição livre | FLAG | services/agr/src/kamba_agr/tls/idx.py:44; services/agr/src/kamba_agr/__main__.py:952 | KAM-063; KAM-199 | KAM-415 | CONFIRMADO | Texto livre passa ao fts com OR; o ramo semântico existe mas fica lexical sem modelo no kamba-embed. |
| R-054 | Etapa 02 | Texto da pergunta de pesquisa («Que produto procura?…») | AUSENTE | services/agr/src/kamba_agr/verticais/vendedor/nos.py:289; canon/textos-ao-cliente.yaml:88 | nenhum | KAM-387 | CONFIRMADO | «Que produto procura?» aprovado e ligado; sem a dica nome/marca/referência; anúncio de resultados não é texto aprovado (sai do compose). |
| R-055 | Etapa 02 | O motor consulta a base de dados de produtos | LIGADO | libs/py-core/src/kamba_core/idx/pesquisa.py:124; libs/py-core/src/kamba_core/idx/pesquisa.py:131 | KAM-061 | — | CONFIRMADO | idx.candidatos juntado à platform.v_oferta_viva. |
| R-056 | Etapa 02 | O motor considera sinónimos | DESENHO | libs/py-core/src/kamba_core/idx/normalizacao.py:497; libs/py-core/src/kamba_core/idx/lexico.py:47 | KAM-062 (critério 7); KAM-199 | KAM-415 | CONFIRMADO | Mecanismo de sinónimos no q_or ligado; léxico vazio em staging (só golden_search insere termos) até validação PT-AO. |
| R-057 | Etapa 02 | O motor considera erros ortográficos | LIGADO | libs/py-core/src/kamba_core/idx/normalizacao.py:82; db/indice.py:287 | KAM-062 (critério 5) | — | CONFIRMADO | Correcção por vocabulário do tenant (similarity ≥ 0,6), word_similarity pg_trgm e unaccent; não depende do léxico. |
| R-058 | Etapa 02 | O motor interpreta descrições em linguagem natural | FLAG | services/agr/src/kamba_agr/verticais/vendedor/nos.py:1459; services/agr/src/kamba_agr/__main__.py:952 | KAM-063; KAM-199 | KAM-415 | CONFIRMADO | Normalização determinística extrai preço/moeda/ambiguidade; interpretação semântica desligada (Piloto lexical, ADR-L012). |
| R-059 | Etapa 02 | Filtro por categoria | AUSENTE | — | nenhum | KAM-386 | CONFIRMADO | search_catalog só aceita max_preco_minor (tls/idx.py:94-96); o 05 §9.1 não prevê filtro por categoria. |
| R-060 | Etapa 02 | Filtro por marca | AUSENTE | — | nenhum | KAM-386 | CONFIRMADO | Sem filtro de marca: único filtro aceite é max_preco_minor (tls/idx.py:94-96). |
| R-061 | Etapa 02 | Filtro por preço | LIGADO | libs/py-core/src/kamba_core/idx/pesquisa.py:132; services/agr/src/kamba_agr/tls/idx.py:96 | KAM-355 | — | CONFIRMADO | Tecto e mínimo de preço na oferta viva, nunca no índice. |
| R-062 | Etapa 02 | Filtro por características | AUSENTE | — | nenhum | KAM-386 | CONFIRMADO | Sem atributos no catálogo nem filtro por características (tls/idx.py:94-96). |
| R-063 | Etapa 02 | Só produtos comercializáveis | LIGADO | libs/py-core/src/kamba_core/idx/pesquisa.py:131; db/migrations/versions/0037_oferta_viva.py:185 | KAM-253 | — | CONFIRMADO | WHERE v.publicado: estado publicado, não apagado, sem categoria_restrita; screening despublica (KAM-253); visivel no índice. |
| R-064 | Etapa 02 | Consultar stock actualizado | DESENHO | libs/py-core/src/kamba_core/idx/pesquisa.py:21; db/migrations/versions/0037_oferta_viva.py:70 | KAM-381; KAM-051 (critério 7) | KAM-390 | CONFIRMADO | Sem nível de stock na vista: disponivel sai None, sem filtro stock_disp>0. Bloqueado pela D3 (proposta KAM-381). |
| R-065 | Etapa 02 | Ordenar por relevância | LIGADO | libs/py-core/src/kamba_core/idx/pesquisa.py:134 | KAM-061; KAM-064 | — | CONFIRMADO | ORDER BY o_score (RRF lexical) desc, desempate por preço e sku. |
| R-066 | Etapa 02 | Com muitos resultados, páginas de 3 a 5 produtos | FLAG | services/agr/src/kamba_agr/__main__.py:402; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2098 | KAM-356 (critério 5) | KAM-356 (critério 5) | CONFIRMADO | Páginas de 5, total 15, keyset; KAMBA_PAGINACAO_DO_VENDEDOR ausente do manifesto de staging; falta latência k3s. |
| R-067 | Etapa 03 | Apresentação de um produto com nome, preço e disponibilidade, e a pergunta de escolha (forma derivada do exemplo, ilustrativa) | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2887; services/agr/src/kamba_agr/validador/render.py:421 | KAM-358 (critério 4); KAM-375 | — | CONFIRMADO | Nome, preço, «sem stock» e lista «Ver opções» ligados; referência e stock exacto FORA pela decisão de 2026-12-15. |
| R-068 | Etapa 03 | Cada produto tem identificador único (SKU) | LIGADO | db/migrations/versions/0028_offer_terms_e_price_quotes.py:249 | KAM-043 | — | CONFIRMADO | sku é chave por tenant; não se mostra ao cliente (FORA, «Esconder os dois», 2026-12-15), vai no vínculo do bloco. |
| R-069 | Etapa 03 | Cada produto tem nome comercial | LIGADO | db/migrations/versions/0028_offer_terms_e_price_quotes.py:255 | KAM-043; KAM-331 | — | CONFIRMADO | offer_terms.nome obrigatório e chega à OfferView desde o KAM-331. |
| R-070 | Etapa 03 | Cada produto tem fotografia | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2938; specs/EPIC-03_Agent_Runtime_Verticais.md:8040 | KAM-362 | KAM-362 | CONFIRMADO | Compose cita media_ref, mas o índice não o produz e o Outbound não envia mídia de catálogo; foto só na ingestão. |
| R-071 | Etapa 03 | Cada produto tem descrição | DESENHO | services/com/src/port/contrato.ts:286; docs/tecnica/03_Core_Comercio_Medusa.md:248 | nenhum | KAM-388 | CONFIRMADO | offer_terms e RascunhoDeProduto sem descrição; só o esqueleto do registo próprio e a porta a prevêem. |
| R-072 | Etapa 03 | Cada produto tem preço de venda | LIGADO | db/migrations/versions/0028_offer_terms_e_price_quotes.py:263; services/agr/src/kamba_agr/validador/render.py:414 | KAM-043; KAM-331 | — | CONFIRMADO | preco_minor inteiro com preco_tipo; o renderizador só o mostra com fact price do mesmo sku. |
| R-073 | Etapa 03 | Cada produto tem características técnicas | DESENHO | docs/tecnica/03_Core_Comercio_Medusa.md:248; libs/py-core/src/kamba_core/catalogo/extraccao.py:49 | nenhum | KAM-388 | CONFIRMADO | Catálogo AI extrai marca/cor/tamanho para a ingestão; não chegam ao produto (offer_terms) nem ao cliente. |
| R-074 | Etapa 03 | Cada produto tem variantes (tamanho, cor, modelo, capacidade…) | DESENHO | db/migrations/versions/0028_offer_terms_e_price_quotes.py:258; services/agr/src/kamba_agr/validador/render.py:103 | KAM-375 (critério 8); KAM-099 (critério 2) | KAM-389 | CONFIRMADO | medusa_variant_id nunca atribuído; prefixo var: sem emissor; variantes só texto livre na ingestão. |
| R-075 | Etapa 03 | Cada produto tem quantidade disponível | DESENHO | db/migrations/versions/0033_reservas_de_stock.py:255; services/com/src/produtos/consultas.ts:197 | KAM-099 (critério 2) | KAM-390 | CONFIRMADO | Coluna existe; só semente de staging/kamba_batch a escreve; ajustarStock não a grava (5B do KAM-277). Número ao cliente FORA. |
| R-076 | Etapa 03 | Cada produto tem localização do stock, quando aplicável | AUSENTE | — | nenhum | KAM-391 | CONFIRMADO | Sem coluna, tabela ou desenho de localização do stock; o 03 só descreve o Inventory do Medusa. |
| R-077 | Etapa 03 | Cada produto tem condições de garantia, quando aplicáveis | DESENHO | docs/tecnica/03_Core_Comercio_Medusa.md:848; libs/py-core/src/kamba_core/catalogo/completude.py:117 | nenhum | KAM-388 | CONFIRMADO | Garantia pedida ao dono em electrónica, fica na ingestão; não está no produto nem na apresentação. |
| R-078 | Etapa 03 | O stock apresentado na pesquisa é informativo | LIGADO | services/com/src/orders/create_order.ts:670 | KAM-334 | — | CONFIRMADO | Corrigido na consolidação: o cliente ouve «em stock» ou «sem stock» sem número (decisão de 2026-12-15) e o stock confere-se de novo na criação da encomenda. |
| R-079 | Etapa 03 | O stock revalida-se, sobretudo, antes de confirmar a encomenda | LIGADO | services/com/src/orders/create_order.ts:670; services/com/src/reservations/reserve.ts:468 | KAM-045; KAM-279 | — | CONFIRMADO | createOrder recusa OUT_OF_STOCK e reserva (COM_RESERVA_NA_CRIACAO=1 em staging); quantidade nula (indicativo) passa sem verificar. |
| R-080 | Etapa 04 | Recolher as características necessárias para identificar exactamente o artigo | DESENHO | docs/tecnica/03_Core_Comercio_Medusa.md:846; services/agr/src/kamba_agr/validador/render.py:103 | KAM-375 (critério 8) | KAM-389 | CONFIRMADO | Só desambiguação da pesquisa (KAM-062); sem atributos estruturados para identificar o artigo exacto. |
| R-081 | Etapa 04 | Mensagem de selecção com quantidade, preço unitário e disponibilidade | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:3079 | KAM-375 | — | CONFIRMADO | Corrigido na consolidação: a lista de quantidades mostra quantidade, preço e disponibilidade; as opções em falta são as R-082, R-320 e R-321. |
| R-082 | Etapa 04 | Opção «Ver detalhes técnicos» | AUSENTE | — | nenhum | KAM-388 | CONFIRMADO | Nenhuma opção, tool ou texto «ver detalhes técnicos»; não há dados técnicos no produto. |
| R-083 | Etapa 04 | Com variantes (tamanho, cor, capacidade, modelo ou voltagem), a escolha é obrigatória antes de avançar | DESENHO | services/agr/src/kamba_agr/validador/render.py:103; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2015 | KAM-375 (critério 8) | KAM-389 | CONFIRMADO | Renderizador e resolvedor aceitam var:, nenhum nó emite; devolvido ao fundador como decisão de produto. |
| R-084 | Etapa 04 | Validar que a combinação seleccionada existe | DESENHO | services/agr/src/kamba_agr/validador/render.py:103; db/migrations/versions/0028_offer_terms_e_price_quotes.py:258 | KAM-375 (critério 8) | KAM-389 | CONFIRMADO | Sem modelo de variante, não há combinação a validar; só existência do sku (get_price_stock). |
| R-085 | Etapa 04 | Validar que a combinação seleccionada tem stock | DESENHO | services/com/src/orders/create_order.ts:670; services/com/src/reservations/reserve.ts:468 | KAM-375 (critério 8) | KAM-389 | CONFIRMADO | Stock validado por sku na criação; por combinação de variante, inexistente. |
| R-086 | Etapa 05 | Vários produtos numa única encomenda | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2318; services/com/src/orders/cart.ts:370 | nenhum | KAM-392 | CONFIRMADO | Backend soma várias linhas; o Vendedor só envia uma linha por carrinho. |
| R-087 | Etapa 05 | Carrinho disponível durante toda a sessão | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:136; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2384 | KAM-283 (cart atravessa turnos) | — | CONFIRMADO | Cart no checkpoint (thread_id tenant:contact) com TTL 30 min, proposta; vencido conta como ausente. |
| R-088 | Etapa 05 | Carrinho recuperável em futuras conversas (idealmente) | AUSENTE | services/agr/src/kamba_agr/verticais/vendedor/nos.py:1019 | nenhum | KAM-393 | CONFIRMADO | Após 30 min o carrinho é tratado como ausente; não há recuperação em conversa futura. |
| R-089 | Etapa 05 | Resumo do carrinho com linhas (quantidade × preço) e subtotal (forma derivada do exemplo, ilustrativa) | AUSENTE | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2942; services/agr/src/kamba_agr/validador/render.py:589 | nenhum | KAM-392 | INDÍCIO | Mostra nome do artigo e «Total: X Kz»; sem linha quantidade × preço nem subtotal por linha. |
| R-090 | Etapa 05 | Opção «Continuar a comprar» | AUSENTE | — | nenhum | KAM-392 | CONFIRMADO | Sem opção «Continuar a comprar»; botões fixos confirm:/cancelar/humano. |
| R-091 | Etapa 05 | Opção «Alterar quantidades» | AUSENTE | — | nenhum | KAM-392 | CONFIRMADO | Sem opção; repetir o pedido com outra quantidade substitui a linha (draft_version+1). |
| R-092 | Etapa 05 | Opção «Remover um produto» | AUSENTE | — | nenhum | KAM-392 | CONFIRMADO | Sem remoção de linha; «cancelar» larga o carrinho inteiro. |
| R-093 | Etapa 05 | Opção «Finalizar compra» | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2949; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2528 | KAM-283 | — | CONFIRMADO | O botão confirm:{cart_id} é o «Finalizar»; cria a encomenda. |
| R-094 | Etapa 05 | Adicionar produtos de diferentes categorias | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2318 | nenhum | KAM-392 | CONFIRMADO | Depende de carrinho multi-linha, que só existe no COM/tool. |
| R-095 | Etapa 05 | Quantidades diferentes por produto | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2318 | nenhum | KAM-392 | CONFIRMADO | Uma quantidade por carrinho de linha única; multi-quantidade só no contrato items[]. |
| R-096 | Etapa 05 | Recalcular automaticamente os valores | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2338; services/com/src/orders/cart.ts:344 | KAM-046 (critério 1) | — | CONFIRMADO | Total recalculado no backend a cada propose_cart (fact total, ADR-007). |
| R-097 | Etapa 05 | Impedir quantidades superiores ao stock disponível | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:3078; services/com/src/reservations/consultas.ts:114 | KAM-375; KAM-045 (critério 1) | — | CONFIRMADO | Lista qty: até ao fact stock (máx. 10); recusa atómica na reserva; propose_cart não confere stock. |
| R-098 | Etapa 05 | Validar preços actualizados | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2567; services/com/src/orders/create_order.ts:664 | KAM-290; KAM-046 (critério 6) | — | CONFIRMADO | Preço revalidado na proposta e na criação; mudança devolve PRICE_CHANGED e repropõe. |
| R-099 | Etapa 05 | Manter o carrinho associado ao cliente | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2384; specs/02_Dicionario_de_Dados_Canonico.md:51 | KAM-283 | — | CONFIRMADO | Cart no estado do thread_id {tenant_id}:{contact_id}, checkpointer Postgres. |
| R-100 | Etapa 05 | Não confundir carrinho com encomenda confirmada | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2600; services/agr/src/kamba_agr/verticais/vendedor/nos.py:180 | KAM-341; KAM-283 | — | CONFIRMADO | stage awaiting_confirm vs awaiting_payment; «Cancelar» diz que não avança, sem falar de encomenda. |
| R-101 | Etapa 05 | Adicionar ao carrinho não reserva stock | LIGADO | services/com/src/orders/cart.ts:370; services/com/src/orders/create_order.ts:888 | KAM-046 (critério 1) | — | CONFIRMADO | propose_cart sem efeitos; reserva só na criação da encomenda. |
| R-102 | Etapa 06 | Textos de recolha de dados para clientes novos (nome, contacto, usar o número do WhatsApp, já é cliente) | AUSENTE | — | nenhum | KAM-394 | CONFIRMADO | canon/textos-ao-cliente.yaml não tem textos de recolha de nome/contacto/«já é cliente»; precisam de aprovação do fundador. |
| R-103 | Etapa 06 | Nome completo, obrigatório | AUSENTE | — | nenhum | KAM-394 | CONFIRMADO | Sem coluna nome em platform.contacts (0003:144) nem nome no dicionário para o cliente; AGR não pergunta. |
| R-104 | Etapa 06 | Telefone, obrigatório | LIGADO | db/migrations/versions/0003_identidade_de_contacto.py:251; services/com/src/orders/contacto.ts:112 | KAM-206 | — | INDÍCIO | Telefone = número WhatsApp, captado automaticamente e cifrado; dono vê-o mascarado e auditado. Não se pergunta; staging do CHN não conferido. |
| R-105 | Etapa 06 | Segundo contacto, opcional | AUSENTE | — | nenhum | KAM-394 | CONFIRMADO | Sem segundo contacto em código, dicionário ou desenho. |
| R-106 | Etapa 06 | NIF, conforme necessidade fiscal | AUSENTE | — | nenhum | KAM-394 | CONFIRMADO | NIF do cliente não se recolhe; minimização só o mascara e sem padrão definido (docs/minimizacao.md:240). Fiscal (a confirmar por parecer). |
| R-107 | Etapa 06 | Email, opcional | AUSENTE | — | nenhum | KAM-394 | CONFIRMADO | Email do cliente não se recolhe; só é mascarado pela minimização (docs/minimizacao.md:202). |
| R-108 | Etapa 06 | Observações, opcional | AUSENTE | — | nenhum | KAM-394 | CONFIRMADO | orders_mirror sem campo de observações do cliente; rascunho só tem linhas e entrega_modo. |
| R-109 | Etapa 06 | Recolha progressiva: não é preciso recolher todos os dados no início; a recolha acompanha a necessidade da operação | DESENHO | docs/tecnica/07_Geo_Logistica_Federada.md:61; docs/minimizacao.md:204 | nenhum | KAM-394 | INDÍCIO | Princípio de minimização (ADR-010, APD a confirmar por parecer) desenhado; não há recolha nenhuma para ser progressiva. |
| R-110 | Etapa 07 | Pergunta da modalidade de recepção com as opções | AUSENTE | — | nenhum | KAM-395 | CONFIRMADO | tls/com.py:101 regista que nenhum nó pergunta a modalidade; 07 não desenha a pergunta ao cliente. |
| R-111 | Etapa 07 | Modalidade entrega ao domicílio | DESENHO | services/com/src/orders/intents.ts:154; docs/tecnica/07_Geo_Logistica_Federada.md:32 | nenhum | KAM-395 | CONFIRMADO | Valor 'entrega' aceite pelo COM e CHECK da 0030; P em 07 = entrega própria da PME; AGR nunca a escolhe. |
| R-112 | Etapa 07 | Modalidade levantamento na loja | LIGADO | db/migrations/versions/0030_encomendas_e_estados.py:590; services/agr/src/kamba_agr/tls/com.py:106 | nenhum | — | INDÍCIO | Único modo usado, por omissão e sem opção ao cliente; nada lhe é dito sobre levantar. |
| R-113 | Etapa 07 | Modalidade levantamento num ponto de recolha (se disponível) | AUSENTE | — | nenhum | KAM-397 | CONFIRMADO | «Ponto de recolha» em 07:301 é o do estafeta, não do cliente; sem pontos de levantamento. |
| R-114 | Etapa 07 | Morada: província | AUSENTE | — | nenhum | KAM-395 | CONFIRMADO | geo.delivery_address (07:148) não tem província; nada em código. |
| R-115 | Etapa 07 | Morada: município | DESENHO | docs/tecnica/07_Geo_Logistica_Federada.md:148 | nenhum | KAM-395 | CONFIRMADO | municipio em geo.delivery_address, sem migração; GEO em C (07:32) e Fase 2 (INDICE:536). |
| R-116 | Etapa 07 | Morada: distrito ou bairro | DESENHO | docs/tecnica/07_Geo_Logistica_Federada.md:148 | nenhum | KAM-395 | CONFIRMADO | bairro desenhado (reverse Nominatim em C); sem código. |
| R-117 | Etapa 07 | Morada: rua ou referência | DESENHO | docs/tecnica/07_Geo_Logistica_Federada.md:111; docs/tecnica/07_Geo_Logistica_Federada.md:148 | nenhum | KAM-395 | CONFIRMADO | Rua/referência cabem em texto_ref livre; sem código. Lint de PII proíbe coluna «morada» (get_store_info.py:19). |
| R-118 | Etapa 07 | Morada: ponto de referência | DESENHO | docs/tecnica/07_Geo_Logistica_Federada.md:111; docs/tecnica/07_Geo_Logistica_Federada.md:142 | nenhum | KAM-395 | CONFIRMADO | Texto de referência e lista de pontos de referência do cluster desenhados; sem código. |
| R-119 | Etapa 07 | Morada: contacto para entrega | AUSENTE | — | nenhum | KAM-395 | CONFIRMADO | Sem contacto próprio para entrega; 07:61 só diz que o estafeta não recebe o telefone. |
| R-120 | Etapa 07 | Aceitar referências locais, sem depender exclusivamente de código postal ou morada formal | DESENHO | docs/tecnica/07_Geo_Logistica_Federada.md:91; docs/tecnica/07_Geo_Logistica_Federada.md:111 | nenhum | KAM-395 | CONFIRMADO | Pin como fonte da verdade e texto livre; AGR aceita tipo location (estado.py:74) mas o Vendedor ignora-o. |
| R-121 | Etapa 07 | Custo da entrega pela tabela de preços da loja e pela zona de destino | DESENHO | docs/tecnica/07_Geo_Logistica_Federada.md:218; docs/tecnica/07_Geo_Logistica_Federada.md:240 | nenhum | KAM-396 | CONFIRMADO | geo.delivery_zone e quote_delivery só no doc; P: ≤10 zonas com taxa fixa. Sem linha de envio no carrinho. |
| R-122 | Etapa 07 | Levantamento: apresentar as lojas disponíveis | AUSENTE | — | nenhum | KAM-397 | CONFIRMADO | Um tenant = uma loja; sem modelo de várias lojas ou pontos de levantamento. |
| R-123 | Etapa 07 | Levantamento: morada | AUSENTE | — | nenhum | KAM-397 | CONFIRMADO | get_store_info devolve só zona e plus_code; tenants sem morada (get_store_info.py:17), decisão por tomar. |
| R-124 | Etapa 07 | Levantamento: horário de atendimento | AUSENTE | — | nenhum | KAM-397 | CONFIRMADO | Horário não existe no esquema (get_store_info.py:24); o comentário aponta KAM-041, que é spike Medusa — credor errado. |
| R-125 | Etapa 07 | Levantamento: disponibilidade para preparar a encomenda | AUSENTE | — | nenhum | KAM-397 | CONFIRMADO | Sem prazo/disponibilidade de preparação; reservas de stock (0033) não dizem quando está pronta. |
| R-126 | Etapa 08 | Resumo final antes de pedir o pagamento: cliente, produtos com valores, subtotal, entrega, total, local de entrega | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2942; services/agr/src/kamba_agr/tls/com.py:106 | nenhum | KAM-396 | CONFIRMADO | Resumo = artigo + total; sem cliente, entrega, taxa nem local (levantamento fixo; GEO em docs/tecnica/07). |
| R-127 | Etapa 08 | Opção «Confirmar encomenda» no resumo final | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2949 | KAM-290 | — | CONFIRMADO | Corrigido na consolidação: o botão confirm:{draft} existe no resumo final. |
| R-128 | Etapa 08 | Ao confirmar, passo 1: verificar novamente o preço | LIGADO | services/com/src/orders/create_order.ts:664 | KAM-046 (critério 6) | — | CONFIRMADO | total_esperado_minor comparado com o total recalculado; diferente → PRICE_CHANGED, não cria. |
| R-129 | Etapa 08 | Passo 2: verificar a disponibilidade de todas as unidades | LIGADO | services/com/src/orders/create_order.ts:669; services/com/src/reservations/consultas.ts:114 | KAM-046 (critério 6); KAM-045 | — | CONFIRMADO | autoridadeDeStock na fase 1 e UPDATE condicional na reserva; indicativo sem quantidade passa. |
| R-130 | Etapa 08 | Passo 3: validar a zona de entrega | DESENHO | docs/tecnica/07_Geo_Logistica_Federada.md:76; services/agr/src/kamba_agr/tls/com.py:106 | nenhum | KAM-396 | CONFIRMADO | Zonas desenhadas (07, P: lista ≤10); entrega_modo fixo levantamento; COM_DELIVERY_ENABLED desligado. |
| R-131 | Etapa 08 | Passo 4: calcular o total definitivo | LIGADO | services/com/src/orders/cart.ts:344; services/com/src/orders/create_order.ts:664 | KAM-046 | — | CONFIRMADO | Total definitivo no backend; sem taxa de entrega (levantamento). |
| R-132 | Etapa 08 | Passo 5: criar o registo da encomenda | LIGADO | services/com/src/api/interna.ts:647; services/com/src/orders/mirror.ts:55 | KAM-046; KAM-178 (critério 3) | — | CONFIRMADO | Saga idempotente por intent_key grava order_intents e orders_mirror; não usa a porta createOrder. |
| R-133 | Etapa 08 | Passo 6: gerar um código único da encomenda | LIGADO | db/migrations/versions/0030_encomendas_e_estados.py:566; db/migrations/versions/0030_encomendas_e_estados.py:183 | KAM-044 (critério 5) | — | CONFIRMADO | numero_publico: 8 caracteres Crockford base32, DEFAULT na base, único por tenant. |
| R-134 | Etapa 08 | Passo 7: reservar temporariamente o stock, conforme as regras da loja | LIGADO | services/com/src/orders/create_order.ts:888; infra/k3s/staging/manifestos/com.yaml:63 | KAM-279; KAM-045 | — | CONFIRMADO | Reserva na T2 com COM_RESERVA_NA_CRIACAO=1 em staging; não reserva se confirmação do dono pendente. |
| R-135 | Etapa 08 | Prazo da reserva configurável (ex.: 30 min para pagamento electrónico) | DESENHO | services/com/src/reservations/contrato.ts:72; packages/core-ts/src/pagamentos/expiracao.ts:68 | KAM-045 (critério 2) | KAM-398 | CONFIRMADO | Constantes: provisória 24h15, 48 h omissão, Express 30 min; ttl_tenant por loja não é lido de configuração. |
| R-136 | Etapa 08 | Libertação automática da reserva quando expira | FLAG | services/com/src/reservations/expire.ts:1; infra/k3s/staging/jobs.yaml:222 | KAM-289 | KAM-289 | CONFIRMADO | Corrigido na revisão adversarial: o varrimento é biblioteca, por agendar (jobs.yaml:222-236), e a expiração das cobranças só corre com o RPS activo, desligado em staging (pay.yaml:14). |
| R-137 | §3 Etapa 09 | Modalidades de pagamento conforme os meios suportados pela loja | FLAG | services/pay/src/emissao.ts:152; services/pay/src/emissao.ts:190 | KAM-318, KAM-277 | KAM-400 | CONFIRMADO | O meio decide-se pela conta da loja (payment_accounts; facilitador ganha). Sem menu de meios; só manual activo. |
| R-138 | §3 9.1 | Integração com um PSP que inicia a transacção | FLAG | services/pay/src/server.ts:124; infra/k3s/staging/manifestos/pay.yaml:14 | KAM-056, KAM-278 (bloqueio KAM-103) | KAM-405 | CONFIRMADO | ProxyPay RPS feito contra sandbox, mas CONFORMIDADE vazia em staging → rps null, sem webhook nem reconciliação. |
| R-139 | §3 9.1 | Passo 1: o cliente selecciona Multicaixa Express | AUSENTE | — | nenhum | KAM-400 | INDÍCIO | Nenhum passo em que o cliente escolha o meio; o adaptador OPG existe mas nada o selecciona. |
| R-140 | §3 9.1 | Passo 2: o sistema cria uma intenção de pagamento | FLAG | services/pay/src/emissao.ts:11; packages/core-ts/src/pagamentos/proxypay/opg.ts:173 | KAM-056, KAM-277 | KAM-405 | CONFIRMADO | payment_charges criada (manual activo); para Express push o createCharge OPG só existe na biblioteca. |
| R-141 | §3 9.1 | Passo 3: o prestador disponibiliza o mecanismo de pagamento | FLAG | packages/core-ts/src/pagamentos/proxypay/opg.ts:173 | KAM-056 (bloqueio KAM-103) | KAM-405 | CONFIRMADO | Push OPG só biblioteca, flag desligada. |
| R-142 | §3 9.1 | Passo 4: o cliente autoriza no canal indicado | FLAG | packages/core-ts/src/pagamentos/proxypay/opg.ts:70 | KAM-056 (bloqueio KAM-103) | KAM-405 | CONFIRMADO | Aprovação na app (90 s) modelada no OPG; não implantado. |
| R-143 | §3 9.1 | Passo 5: o sistema recebe a confirmação da transacção | FLAG | packages/core-ts/src/pagamentos/proxypay/opg.ts:14; services/pay/src/worker.ts:1 | KAM-056, KAM-278 | KAM-405 | CONFIRMADO | Callback é dica, confirma por status(); statusQuery por confirmar por escrito (ADAPTER_CANNOT_CONFIRM). |
| R-144 | §3 9.1 | Passo 6: a encomenda passa automaticamente a paga | FLAG | services/com/src/payments/efeito.ts:420; services/pay/src/server.ts:137 | KAM-055, KAM-279 | KAM-405 | CONFIRMADO | COM passa a paga ao ler payment.confirmed (activo); o evento do PSP não chega porque o adaptador está desligado. |
| R-145 | §3 9.1 | Mensagem «pronta para pagamento» do Multicaixa Express com código da encomenda, valor, método e instruções | FLAG | services/agr/src/kamba_agr/eventos/handlers.py:714 | KAM-284 | KAM-400 | CONFIRMADO | Texto da referência (Pagamentos por Referência no Multicaixa Express) aprovado 2026-12-02; só para conta ProxyPay, inactiva. Sem texto OPG ao cliente. |
| R-146 | §3 9.1 | Não afirmar que está pago só porque o cliente o diz | LIGADO | db/migrations/versions/0030_encomendas_e_estados.py:651; services/agr/src/kamba_agr/tls/pagamento_manual.py:93 | KAM-055, KAM-318 | — | CONFIRMADO | paga exige via autenticada (CHECK); «paguei» só abre pendente_confirmacao; guarda PROMESSA_PAGO na saída. |
| R-147 | §3 9.2 | Mensagem com banco, titular, IBAN, valor e referência (código da encomenda) | DESENHO | services/agr/src/kamba_agr/eventos/handlers.py:851; services/com/src/payments/referencia_ao_cliente.ts:57 | KAM-318 | KAM-402 | CONFIRMADO | Corrigido na revisão adversarial: as instruções são texto livre da conta com valor, prazo e número público; banco, titular e IBAN não são estruturados nem garantidos. |
| R-148 | §3 9.2 | Pedido de envio do comprovativo na conversa | AUSENTE | — | nenhum | KAM-402 | CONFIRMADO | O desenho pede «paguei», não o comprovativo; o aviso diz que o comprovativo não confirma. Pedi-lo é decisão de produto (ADR-013). |
| R-149 | §3 9.2 | Passo 1: o cliente efectua a transferência | LIGADO | services/agr/src/kamba_agr/eventos/handlers.py:903 | KAM-318 | — | CONFIRMADO | Acto do cliente fora da plataforma; as instruções saem na janela de 24 h. |
| R-150 | §3 9.2 | Passo 2: o cliente envia o comprovativo | AUSENTE | packages/core-ts/src/chr/chr.ts:638 | nenhum | KAM-384; KAM-402 | CONFIRMADO | Corrigido na revisão adversarial: o MED só descarrega imagens do dono (persona === dono, chr.ts:638-643); o comprovativo do cliente não é guardado (ver R-043). |
| R-151 | §3 9.2 | Passo 3: o sistema associa o comprovativo à encomenda | FLAG | db/migrations/versions/0032_confirmacao_manual_auditada.py:473; services/agr/src/kamba_agr/tls/pagamento_manual.py:366 | KAM-054, KAM-318 | KAM-402 | CONFIRMADO | Coluna evidencia_ref (nao_prova) existe; o AGR passa sempre None: o comprovativo nunca se associa à cobrança. |
| R-152 | §3 9.2 | Passo 4: a encomenda fica «Pagamento em verificação» | LIGADO | db/migrations/versions/0032_confirmacao_manual_auditada.py:1026; services/agr/src/kamba_agr/tls/pagamento_manual.py:366 | KAM-054, KAM-318 | — | CONFIRMADO | manual_declarar põe a cobrança em pendente_confirmacao; a encomenda fica em aguarda_pagamento (INDÍCIO). |
| R-153 | §3 9.2 | Passo 5: operador ou integração bancária valida a entrada efectiva dos fundos | LIGADO | services/agr/src/kamba_agr/tls/pagamento_manual.py:478; db/migrations/versions/0032_confirmacao_manual_auditada.py:1149 | KAM-054, KAM-318 | — | CONFIRMADO | Dono valida pelo valor visto na app do banco (M-1..M-5). Integração bancária: nenhuma. |
| R-154 | §3 9.2 | Passo 6: o sistema actualiza a encomenda para «Paga» | LIGADO | services/com/src/payments/efeito.ts:420; infra/k3s/staging/manifestos/com-pagamentos.yaml:62 | KAM-055, KAM-279 | — | CONFIRMADO | payment.manual_confirmed → transition para paga no consumidor com-pagamentos implantado. |
| R-155 | §3 9.2 | Um comprovativo não constitui confirmação; valida-se a entrada efectiva do dinheiro | LIGADO | docs/media.md:18; services/agr/src/kamba_agr/tls/pagamento_manual.py:86 | KAM-020, KAM-054 | — | CONFIRMADO | Nenhum caminho lê a imagem; avisos M-9 ao cliente e ao dono dizem-no. |
| R-156 | §3 9.3 | Numerário na loja, com a encomenda reservada até ao levantamento | DESENHO | docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md:147 | nenhum | KAM-401 | INDÍCIO | Numerário citado no desenho do Piloto; sem fluxo de levantamento na loja nem reserva até ao levantamento ligada ao pagamento. |
| R-157 | §3 9.3 | Numerário na entrega, ao estafeta, se a política da loja permitir | FLAG | packages/core-ts/src/pagamentos/manual.ts:661; services/pay/src/emissao.ts:300 | KAM-054 | KAM-401 | CONFIRMADO | cod com opt-in só na biblioteca; a emissão nunca o pede. |
| R-158 | §3 9.3 | O estafeta ou operador confirma o recebimento | DESENHO | docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md:203 | nenhum | KAM-401 | CONFIRMADO | Confirmação por dono + código de entrega desenhada; estafeta é fase C. Sem código. |
| R-159 | §3 9.3 | Só é paga depois dessa confirmação | FLAG | db/migrations/versions/0030_encomendas_e_estados.py:651; services/pay/src/emissao.ts:300 | KAM-054, KAM-055 | KAM-401 | CONFIRMADO | A regra «paga só com confirmação» vale para todos; o caminho cod está desligado. |
| R-160 | §4 | Evidência do Multicaixa Express: resposta confirmada do prestador | FLAG | packages/core-ts/src/pagamentos/proxypay/opg.ts:14 | KAM-056 (bloqueio KAM-103) | KAM-405 | CONFIRMADO | Confirmação por status() autenticado só na biblioteca. |
| R-161 | §4 | Evidência da transferência: crédito efectivamente recebido ou validado pelo banco | LIGADO | db/migrations/versions/0032_confirmacao_manual_auditada.py:1149; services/agr/src/kamba_agr/tls/pagamento_manual.py:91 | KAM-054, KAM-318 | — | INDÍCIO | Validação = dono confirma o valor na app do banco; não há crédito lido do banco. |
| R-162 | §4 | Evidência do numerário na loja: registo de recebimento | DESENHO | docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md:147 | nenhum | KAM-401 | INDÍCIO | manual_confirmations regista confirmações humanas, mas sem registo próprio de numerário na loja. |
| R-163 | §4 | Evidência do numerário na entrega: confirmação do agente de entrega | DESENHO | docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md:203 | nenhum | KAM-401 | CONFIRMADO | Agente de entrega/custódia de numerário é Clusters (docs/tecnica/07). |
| R-164 | §4 | Estado de pagamento «Pendente de pagamento» | LIGADO | db/migrations/versions/0029_ledger_de_pagamentos.py:172; db/migrations/versions/0030_encomendas_e_estados.py:318 | KAM-053, KAM-044 | — | CONFIRMADO | Cobrança emitida / encomenda aguarda_pagamento. |
| R-165 | §4 | Estado «Pagamento em processamento» | FLAG | db/migrations/versions/0029_ledger_de_pagamentos.py:173 | KAM-053, KAM-056 | KAM-403 | CONFIRMADO | aguarda_cliente só se alcança pelo push OPG; iniciada é transitória e invisível ao cliente. |
| R-166 | §4 | Estado «Pagamento em verificação» | LIGADO | db/migrations/versions/0029_ledger_de_pagamentos.py:174; services/agr/src/kamba_agr/verticais/vendedor/nos.py:393 | KAM-054, KAM-318 | — | CONFIRMADO | pendente_confirmacao, dita ao cliente por frase. |
| R-167 | §4 | Estado «Pagamento confirmado» | LIGADO | db/migrations/versions/0029_ledger_de_pagamentos.py:175; db/migrations/versions/0030_encomendas_e_estados.py:320 | KAM-053, KAM-055 | — | CONFIRMADO | paga na cobrança e na encomenda. |
| R-168 | §4 | Estado «Pagamento recusado» | FLAG | db/migrations/versions/0029_ledger_de_pagamentos.py:177; db/migrations/versions/0032_confirmacao_manual_auditada.py:867 | KAM-053, KAM-056 | KAM-403 | CONFIRMADO | falhada só por provider; a rejeição manual devolve a cobrança a emitida, sem estado recusado visível. |
| R-169 | §4 | Estado «Pagamento expirado» | FLAG | services/pay/src/server.ts:241; services/pay/src/expiracao.ts:1 | KAM-289, KAM-298 | KAM-403 | CONFIRMADO | Expiração só para contas ProxyPay e só com rps activo; em staging nenhuma cobrança expira, nem a manual. |
| R-170 | §4 | Estado «Pagamento parcialmente recebido» | AUSENTE | — | nenhum | KAM-403 | CONFIRMADO | Sem estado parcial: valor diferente → payment.failed (efeito.ts:386) ou rejeição manual sem tolerância (M-4). |
| R-171 | §4 | Estado «Pagamento reembolsado» | FLAG | db/migrations/versions/0029_ledger_de_pagamentos.py:179; infra/k3s/staging/manifestos/com-pagamentos.yaml:62 | KAM-050, KAM-197 | KAM-404 | CONFIRMADO | Estados reembolso_pendente/reembolsada existem; o consumidor no modo reembolsos não está implantado em staging. |
| R-172 | §4 | Mensagem «Pagamento confirmado!» ao cliente com encomenda, valor recebido, estado e o aviso de que a equipa vai preparar | AUSENTE | services/agr/src/kamba_agr/eventos/handlers.py:300 | KAM-284 | KAM-400 | CONFIRMADO | order.paid diz «O seu pagamento foi confirmado…» sem encomenda, valor nem estado; texto ausente do canon/textos-ao-cliente.yaml. |
| R-173 | §5 | O pagamento confirmado desencadeia automaticamente a preparação | AUSENTE | — | nenhum | KAM-406 | CONFIRMADO | order.paid só envia frase ao cliente; nenhum processo de preparação é desencadeado. paga é terminal na prática. |
| R-174 | §5 | Ciclo 1: pagamento confirmado | LIGADO | services/com/src/payments/efeito.ts:420; infra/k3s/staging/manifestos/com-pagamentos.yaml:62 | KAM-279 | — | CONFIRMADO | Transição para paga pelo consumidor de pagamentos implantado em staging (modo pagamentos). |
| R-175 | §5 | Ciclo 2: separação (o armazém recebe a lista de artigos e quantidades) | AUSENTE | — | nenhum | KAM-406 | CONFIRMADO | Sem lista de separação para armazém nem estado correspondente. |
| R-176 | §5 | Ciclo 3: conferência (artigos, quantidades, variantes, estado físico) | AUSENTE | — | nenhum | KAM-406 | CONFIRMADO | Sem conferência da encomenda; o motivo «conferencia» em produtos/contrato.ts:207 é ajuste de stock, não da encomenda. |
| R-177 | §5 | Ciclo 4: preparação (embalagem, identificação, documentação) | AUSENTE | — | nenhum | KAM-406 | CONFIRMADO | Sem embalagem, identificação nem documentação. |
| R-178 | §5 | Ciclo 5: expedição ou disponibilização | DESENHO | docs/tecnica/07_Geo_Logistica_Federada.md:317; db/migrations/versions/0030_encomendas_e_estados.py:356 | nenhum | KAM-408 | CONFIRMADO | Aresta paga→em_entrega atrás de COM_DELIVERY_ENABLED (ausente de staging); ninguém a dispara. GEO só desenhado. |
| R-179 | §5 | Ciclo 6: entrega ao cliente com registo da recepção e conclusão | DESENHO | docs/tecnica/03_Core_Comercio_Medusa.md:630; services/com/src/orders/transition.ts:269 | KAM-204 | KAM-408 | CONFIRMADO | transition grava papel e instante (0071), mas nenhum chamador leva a entregue: /internal/transition sem cliente. |
| R-180 | §5 | Mensagem «está a ser preparada» | AUSENTE | services/agr/src/kamba_agr/eventos/handlers.py:300 | KAM-284 | KAM-406 | CONFIRMADO | Existe «Vamos preparar o seu pedido» no order.paid; falta a actualização «pronta». |
| R-181 | §5 | O cliente consulta o estado da encomenda pela conversa | LIGADO | services/agr/src/kamba_agr/tls/com.py:440; services/agr/src/kamba_agr/verticais/vendedor/nos.py:3209 | KAM-178 | — | INDÍCIO | get_order_status ligada ao /internal/get-order; estado dito por frase aprovada (FRASE_DO_ESTADO). |
| R-182 | §5 | Estado operacional «Confirmada» (encomenda criada) | LIGADO | services/com/src/port/contrato.ts:251; db/migrations/versions/0030_encomendas_e_estados.py:962 | KAM-044 | — | CONFIRMADO | Nasce «criada» (trigger order_nasce_criada); o nome «Confirmada» não existe no dicionário. |
| R-183 | §5 | Estado «Paga» (pagamento validado) | LIGADO | db/migrations/versions/0030_encomendas_e_estados.py:320; db/migrations/versions/0030_encomendas_e_estados.py:651 | KAM-044, KAM-055 | — | CONFIRMADO | paga exige paga_at e via autenticada. |
| R-184 | §5 | Estado «Em preparação» | AUSENTE | — | nenhum | KAM-406 | CONFIRMADO | Estado em_preparacao não existe no CHECK nem no grafo (0030:317-328). |
| R-185 | §5 | Estado «Em conferência» | AUSENTE | — | nenhum | KAM-406 | CONFIRMADO | Estado de conferência não existe. |
| R-186 | §5 | Estado «Pronta para levantamento» | AUSENTE | — | nenhum | KAM-406 | CONFIRMADO | Sem estado «pronta»; o levantamento é paga→entregue directo (doc 03:598). |
| R-187 | §5 | Estado «Em trânsito» | FLAG | db/migrations/versions/0030_encomendas_e_estados.py:356; db/migrations/versions/0046_estados_adicionais_da_encomenda.py:74 | KAM-050 | KAM-408 | CONFIRMADO | em_entrega atrás de COM_DELIVERY_ENABLED, ausente de staging; nenhum código a dispara. |
| R-188 | §5 | Estado «Entregue» | DESENHO | db/migrations/versions/0030_encomendas_e_estados.py:355; services/com/src/api/interna.ts:765 | KAM-204 | KAM-408 | CONFIRMADO | Estado e aresta existem na base, sem flag; inalcançável: nenhum serviço nem ecrã chama /internal/transition. |
| R-189 | §5 | Estado «Cancelada» | LIGADO | services/com/src/port/contrato.ts:251; services/com/src/orders/sem_referencia.ts:141 | KAM-044; KAM-289 | — | CONFIRMADO | cancelada por prazo sem referência e por recusa/silêncio do dono; não por pedido do cliente. |
| R-190 | §6 | Produto sem stock: sugerir alternativas disponíveis | DESENHO | docs/tecnica/05_Indice_Pesquisa_Motor_Atencao.md:270; services/agr/src/kamba_agr/verticais/vendedor/nos.py:311 | nenhum | KAM-387 | CONFIRMADO | Desenho oferece indisponíveis e o mais próximo acima do tecto; código só diz «Não há unidades suficientes». |
| R-191 | §6 | Quantidade insuficiente: informar a quantidade disponível | FORA | services/agr/src/kamba_agr/verticais/vendedor/nos.py:311; services/agr/src/kamba_agr/validador/render.py:421 | KAM-358 (critério 4) | FORA: Decisão do fundador de 2026-12-15 («Esconder os dois»: SKU e stock exacto), `specs/EPIC-03_Agent_Runtime_Verticais.md:7828`. A mensagem de quantidade insuficiente fica sem número. | CONFIRMADO | Falta dita sem número; dizer a quantidade contraria «Esconder os dois» (2026-12-15), que prevalece sobre a decisão A. |
| R-192 | §6 | Produto não encontrado: sugerir categorias ou encaminhar para operador | AUSENTE | services/agr/src/kamba_agr/verticais/vendedor/nos.py:170; services/agr/src/kamba_agr/verticais/vendedor/nos.py:3373 | nenhum | KAM-387 | CONFIRMADO | Encaminhar para colega LIGADO (botão humano); sugerir categorias ou alternativas não existe nem está desenhado. |
| R-193 | §6 | Preço alterado: pedir nova aceitação | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2567; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2338 | KAM-290 | — | CONFIRMADO | PRICE_CHANGED repropõe com total novo e cart_id novo; botão antigo deixa de valer. |
| R-194 | §6 | Carrinho abandonado: lembrete, respeitando as regras de comunicação | AUSENTE | — | nenhum | KAM-393 | CONFIRMADO | Sem detecção nem lembrete de carrinho abandonado; retomar_conversa (KAM-354) é outra coisa. |
| R-195 | §6 | Pagamento não confirmado: manter pendente | LIGADO | db/migrations/versions/0032_confirmacao_manual_auditada.py:867; services/agr/src/kamba_agr/tls/pagamento_manual.py:32 | KAM-054, KAM-318 | — | CONFIRMADO | Rejeição manual devolve a cobrança a emitida; o cliente pode declarar de novo. Tentativa+1 no provider. |
| R-196 | §6 | Transferência não identificada: reconciliação financeira | FLAG | packages/core-ts/src/pagamentos/anomalias.ts:1195; specs/EPIC-05_Pagamentos_Billing.md:1543 | KAM-060 | KAM-404 | CONFIRMADO | Reconciliação por extracto CSV só na biblioteca; critério do KAM-060 por marcar; sem ingestão nem caso para ops. |
| R-197 | §6 | Pagamento duplicado: reembolso ou regularização | FLAG | db/migrations/versions/0051_casos_de_reembolso_pelo_pay.py:1; infra/k3s/staging/manifestos/com-pagamentos.yaml:62 | KAM-060, KAM-197 | KAM-404 | CONFIRMADO | Duplicado → refund_cases só no caminho do provider (hmac/consulta); consumidor de reembolsos não implantado. |
| R-198 | §6 | Reserva expirada: libertar o stock | FLAG | services/com/src/reservations/expire.ts:1; infra/k3s/staging/jobs.yaml:222 | KAM-289 | KAM-289 | CONFIRMADO | Corrigido na revisão adversarial: nenhuma reserva expira em staging; ver R-136. |
| R-199 | §6 | Cliente quer cancelar: verificar o estado da encomenda | DESENHO | docs/tecnica/03_Core_Comercio_Medusa.md:621; services/agr/src/kamba_agr/verticais/vendedor/nos.py:180 | nenhum | KAM-399 | CONFIRMADO | criada→cancelada «cliente desiste» desenhada; sem rota nem nó; sem política de cancelamento. |
| R-200 | §6 | Produto indisponível após pagamento: bloquear a expedição | DESENHO | services/com/src/orders/late_payment.ts:242; specs/EPIC-04_Core_Comercio.md:1712 | KAM-050 | KAM-406 | CONFIRMADO | Só pagamento tardio sem stock marca excepção e emite order.exception sem consumidor; resolução com cliente é critério 2 por cumprir. |
| R-201 | §6 | Falha na entrega: reagendar ou encaminhar para atendimento | FLAG | db/migrations/versions/0046_estados_adicionais_da_encomenda.py:74; services/agr/src/kamba_agr/verticais/vendedor/nos.py:397 | KAM-050 | KAM-408 | CONFIRMADO | entrega_falhada↔em_entrega atrás da flag desligada; Vendedor só diz o estado, sem reagendar; handoff genérico existe. |
| R-202 | §6 | O cliente nunca recomeça uma compra por falha numa etapa posterior | AUSENTE | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2567; services/agr/src/kamba_agr/eventos/handlers.py:303 | KAM-290 (parcial) | KAM-398 | INDÍCIO | Preço mudado e botão velho retomam; carrinho vencido, encomenda expirada ou UPSTREAM obrigam a recomeçar/handoff. |
| R-203 | §7 | Separar o assistente WhatsApp dos sistemas das operações comerciais | LIGADO | services/agr/src/kamba_agr/tls/com.py:16; services/agr/src/kamba_agr/tls/idx.py:1 | KAM-025 (objectivo); KAM-046 (objectivo) | — | CONFIRMADO | AGR só fala com COM/IDX/PAY por API interna e tools; não escreve encomendas nem stock. |
| R-204 | §7 | Orquestrador de conversação: sessão, contexto, estados, encaminhamento | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/grafo.py:46; services/agr/src/kamba_agr/verticais/vendedor/nos.py:1535 | KAM-025, KAM-026, KAM-031 (objectivo) | — | CONFIRMADO | AGR: thread por conversa, checkpointer Postgres (esquema lg), janela de mensagens, stage e encaminhadores. |
| R-205 | §7 | Integração com ERP / gestão comercial externa | DESENHO | specs/tickets/KAM-381.md:138; specs/tickets/KAM-381.md:120 | KAM-381 (§4, seguimentos 9–10, não abertos) | KAM-390 | CONFIRMADO | Nenhuma integração ERP; conectores de leitura só como faseamento proposto, depois do CSV. |
| R-206 | §7 | Integração com logística externa | DESENHO | docs/tecnica/07_Geo_Logistica_Federada.md:572 | nenhum | KAM-408 | CONFIRMADO | Tupuca/Kubinga só como parcerias a estudar, API NÃO VERIFICADO; Fase 2 em INDICE:536. |
| R-207 | §7 | Componente catálogo central (produtos, categorias, preços, variantes) | DESENHO | db/migrations/versions/0028_offer_terms_e_price_quotes.py:247; db/migrations/versions/0088_categoria_da_oferta.py:8 | KAM-043; KAM-209; KAM-381 | KAM-389 | CONFIRMADO | Produtos, preços e categoria fechada ligados; variantes não estruturadas; D3 em proposta. |
| R-208 | §7 | Componente motor de pesquisa | LIGADO | infra/k3s/staging/manifestos/idx.yaml:61; services/agr/src/kamba_agr/tls/idx.py:188 | KAM-061; KAM-193 | — | CONFIRMADO | Serviço idx e ponte de eventos no k3s de staging. |
| R-209 | §7 | Componente motor de stock (consultar e reservar) | LIGADO | services/com/src/reservations/reserve.ts:456; infra/k3s/staging/manifestos/com.yaml:63 | KAM-045; KAM-279 | — | CONFIRMADO | Consulta (get_price_stock) e reserva com expiração ligadas em staging. |
| R-210 | §7 | Componente motor de vendas (carrinho, encomendas) | LIGADO | services/com/src/orders/cart.ts:370; services/com/src/orders/create_order.ts:888 | KAM-046; KAM-178 | — | CONFIRMADO | COM serve propose-cart, create-order e get-order; Registo Medusa ausente (medusa_order_id nulo). |
| R-211 | §7 | Componente motor de pagamentos (criar e validar) | LIGADO | services/pay/src/emissao.ts:277; infra/k3s/staging/manifestos/pay.yaml:74 | KAM-278, KAM-318 | — | CONFIRMADO | Serviço pay implantado cria cobranças manuais; validação pelo ledger e manual_confirmar. |
| R-212 | §7 | Componente gestão de clientes (histórico, identificação) | AUSENTE | — | nenhum | KAM-394 | CONFIRMADO | Identidade por contact_id e encomendas por contacto existem; sem ficha/lista de clientes no painel. KAM-208 (P2) é só correlação. |
| R-213 | §7 | Componente gestão logística (entregas, levantamentos) | DESENHO | docs/tecnica/07_Geo_Logistica_Federada.md:343; db/migrations/versions/0030_encomendas_e_estados.py:356 | nenhum | KAM-408 | CONFIRMADO | Dispatch, delivery_job_view e geo.* só desenhados (C); estados de entrega atrás da flag; INDICE:536 difere. |
| R-214 | §7 | Componente backoffice (operação e supervisão humana) | LIGADO | services/onboarding-web/src/painel/rotas.ts:802; infra/k3s/staging/manifestos/chatwoot.yaml:1 | KAM-099 | — | INDÍCIO | Painel light do dono e Chatwoot implantados; sem backoffice de operação de encomendas nem de ops. |
| R-215 | §7 | Componente analytics (conversão, vendas, desempenho) | DESENHO | docs/tecnica/06_Dados_Eventos_Analytics.md:411; specs/INDICE.md:540 | nenhum | KAM-412 | CONFIRMADO | Schema dat só tem llm_call_log; agg_tenant_dia/job_run só no doc 06 §9.1. INDICE §6:540 e doc 00 §4 (06:95) diferiam Analytics; fonte events_log. |
| R-216 | §8 | Não colocar o catálogo no contexto do modelo | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2078; services/agr/src/kamba_agr/tls/idx.py:94 | KAM-061 (objectivo) | — | CONFIRMADO | Catálogo nunca vai ao modelo: retrieve chama search_catalog e só as ofertas do turno (até 3) entram no estado. |
| R-217 | §8 | Catálogo numa base própria com pesquisa optimizada | LIGADO | db/indice.py:199; db/indice.py:200 | KAM-061 | — | CONFIRMADO | idx.search_doc com GIN fts e GIN trigrama, RLS por tenant. |
| R-218 | §8 | A IA transforma a intenção numa pesquisa estruturada (os campos do JSON do §8 são exemplo) | AUSENTE | — | nenhum | KAM-386 | CONFIRMADO | A query é o texto cru truncado (nos.py:1459); preço/moeda saem da normalização sem LLM; categoria/marca/disponibilidade não. |
| R-219 | §8 | O motor devolve só os relevantes | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2134; services/agr/src/kamba_agr/tls/idx.py:86 | KAM-061; KAM-064 | — | CONFIRMADO | Limiar 0,3 (proposta) corta candidatos; o compose apresenta-os. |
| R-220 | §8 | A IA conversa; o sistema comercial executa as operações e garante a consistência | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2466; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2528 | KAM-031 (confirm_gate); KAM-046 (objectivo) | — | CONFIRMADO | Modelo só classifica/redige; confirm_gate e create_order chamam o COM, números citados de facts (ADR-007). |
| R-221 | §8 | Pesquisa por código de barras | AUSENTE | — | nenhum | KAM-385 | CONFIRMADO | Nenhuma ocorrência de código de barras/EAN/GTIN em código, specs ou docs. |
| R-222 | §8 | Pesquisa semântica para descrições livres | FLAG | services/agr/src/kamba_agr/__main__.py:952; specs/INDICE.md:544 | KAM-063; KAM-199 | KAM-415 | CONFIRMADO | Modo híbrido implementado; staging lexical por falta de modelo; limiar híbrido por calibrar (tls/idx.py:44). |
| R-223 | §8 | Índice actualizado sempre que um produto ou preço muda | LIGADO | db/migrations/versions/0052_subscricoes_idx_e_agr.py:65; libs/py-core/src/kamba_core/idx/consumidor.py:73 | KAM-061; KAM-194 | — | CONFIRMADO | catalog.product_changed reescreve o documento; preço lido ao vivo da oferta, nunca do índice. |
| R-224 | §8 | Stock por armazém ou filial | AUSENTE | — | nenhum | KAM-391 | CONFIRMADO | Stock é uma linha por (tenant, sku); nem armazém nem filial no código ou nos tickets. |
| R-225 | §8 | Reserva de stock transaccional | LIGADO | services/com/src/orders/create_order.ts:888; services/com/src/reservations/reserve.ts:212 | KAM-279; KAM-045 | — | CONFIRMADO | Reserva na mesma transacção da encomenda, sob savepoint; falha desfaz a criação. |
| R-226 | §8 | Controlo de concorrência: não vender a última unidade a dois clientes | LIGADO | services/com/src/reservations/consultas.ts:114; services/com/src/reservations/reserve.ts:212 | KAM-045 (critério 1) | — | CONFIRMADO | UPDATE … WHERE quantidade − reservada ≥ q; só barra stock_modo garantido; indicativo sem quantidade não barra. |
| R-227 | §8 | Registo de todas as alterações de preço e de stock | LIGADO | services/com/src/produtos/produtos.ts:713; services/com/src/produtos/produtos.ts:443 | KAM-043 (critério 5); KAM-012 | — | INDÍCIO | audit_log com hash antes/depois e eventos price_changed/stock.adjusted; reservas não verificadas; linha em staging não lida. |
| R-228 | §9 | S01 Atendimento inicial | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:1535 | nenhum | KAM-416 | CONFIRMADO | Corrigido na revisão adversarial: o comportamento existe (ingest e boas-vindas), mas não há estado S01 explícito. |
| R-229 | §9 | S02 Identificação da intenção | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:1825 | nenhum | KAM-416 | CONFIRMADO | Corrigido na revisão adversarial: o classify com nove intenções existe, mas não há estado explícito. |
| R-230 | §9 | S03 Pesquisa de produtos | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2078 | KAM-031; KAM-061 (objectivo) | — | CONFIRMADO | Nó retrieve (search_catalog); stage browsing. |
| R-231 | §9 | S04 Apresentação de resultados | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2236; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2897 | KAM-356 (flag própria desligada); KAM-357 (objectivo) | — | CONFIRMADO | tools_read + compose; até 3 ofertas; «ver mais» atrás de KAMBA_PAGINACAO_DO_VENDEDOR, ausente do manifesto (desligada). |
| R-232 | §9 | S05 Selecção de produto | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2997; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2089 | KAM-375 (objectivo) | — | CONFIRMADO | Lista seleccionável opt:{sku} resolvida sem LLM; ultima_oferta lembra o artigo (KAM-358). |
| R-233 | §9 | S06 Configuração de produto | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:3079; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2269 | KAM-375 (objectivo) | — | INDÍCIO | Quantidade pela lista qty:{n}; variantes só como SKUs distintos na lista, sem passo de atributos (tamanho/cor). |
| R-234 | §9 | S07 Carrinho | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2264; services/agr/src/kamba_agr/estado.py:66 | KAM-283 (objectivo); KAM-046 | — | CONFIRMADO | cart_build + propose_cart, stage awaiting_confirm; carrinho de um só artigo (ver R-033). |
| R-235 | §9 | S08 Identificação do cliente | AUSENTE | — | nenhum | KAM-394 | INDÍCIO | Nenhum nó recolhe nome, morada ou dados do cliente; a encomenda leva só contact_id. |
| R-236 | §9 | S09 Escolha da entrega | DESENHO | services/agr/src/kamba_agr/tls/com.py:106; db/migrations/versions/0030_encomendas_e_estados.py:356 | nenhum no grafo (KAM-050 estados; docs/tecnica/07 desenho) | KAM-395 | CONFIRMADO | entrega_modo fixo em levantamento; entrega atrás de COM_DELIVERY_ENABLED (ausente de staging); sem nó de escolha. |
| R-237 | §9 | S10 Revisão da encomenda | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2466; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2393 | KAM-290 (objectivo) | — | CONFIRMADO | Resumo do carrinho com total citado e botão confirm:{cart_id}; preço mudado mostra outra vez. |
| R-238 | §9 | S11 Confirmação da encomenda | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2528; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2600 | KAM-031; KAM-283 (objectivo) | — | CONFIRMADO | confirm_gate → create_order idempotente no COM; stage passa a awaiting_payment. |
| R-239 | §9 | S12 Selecção do pagamento | AUSENTE | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2727 | nenhum | KAM-400 | INDÍCIO | Cliente não escolhe o meio: a cobrança vem da configuração da loja (manual); sem passo de selecção. |
| R-240 | §9 | S13 Pagamento pendente | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2600; db/migrations/versions/0030_encomendas_e_estados.py:318 | KAM-361 (objectivo); KAM-284 | — | CONFIRMADO | stage awaiting_payment; encomenda aguarda_pagamento; instruções após registo (flag ligada em staging). |
| R-241 | §9 | S14 Pagamento em verificação | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2712; db/migrations/versions/0030_encomendas_e_estados.py:319 | KAM-318 (objectivo) | — | CONFIRMADO | «paguei» → declarar_pagamento → pendente_confirmacao até a loja confirmar (ADR-013). |
| R-242 | §9 | S15 Pagamento confirmado | LIGADO | services/agr/src/kamba_agr/eventos/handlers.py:300; db/migrations/versions/0030_encomendas_e_estados.py:320 | KAM-284 (objectivo) | — | CONFIRMADO | order.paid envia «pagamento confirmado» ao cliente; o stage da conversa não muda. |
| R-243 | §9 | S16 Preparação da encomenda | DESENHO | docs/00-KAMBA-documento-mestre.md:2668; db/migrations/versions/0030_encomendas_e_estados.py:316 | nenhum | KAM-406 | CONFIRMADO | em_preparacao só no diagrama do documento mestre; os doze estados do COM não o têm. |
| R-244 | §9 | S17 Expedição / levantamento | DESENHO | docs/00-KAMBA-documento-mestre.md:2670; db/migrations/versions/0030_encomendas_e_estados.py:356 | KAM-050 (estados adicionais) | KAM-408 | CONFIRMADO | para_levantar só em desenho; em_entrega atrás de COM_DELIVERY_ENABLED, desligada em staging. |
| R-245 | §9 | S18 Venda concluída | DESENHO | services/com/src/orders/transition.ts:269; db/migrations/versions/0030_encomendas_e_estados.py:355 | KAM-204 (registo de quem confirma) | KAM-408 | CONFIRMADO | paga→entregue existe no COM, mas nenhum serviço chama /internal/transition: estado inalcançável no caminho real. |
| R-246 | §9 | S19 Cancelamento | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:1862; services/agr/src/kamba_agr/verticais/vendedor/nos.py:180 | KAM-341 (defeito 5) | — | CONFIRMADO | Cliente larga o carrinho por texto/botão; encomenda cancelada só por dono ou prazo, não a pedido do cliente. |
| R-247 | §9 | S20 Atendimento humano | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:3683; db/migrations/versions/0009_conversas.py:104 | KAM-034; KAM-018; KAM-370 (critério handoff, [x]) | — | CONFIRMADO | handoff_prepare/wait/close com interrupt; modo humano da conversa; Chatwoot em staging. |
| R-248 | §9 | Estado da conversa separado do estado da encomenda e do estado do pagamento | LIGADO | services/agr/src/kamba_agr/estado.py:66; db/migrations/versions/0030_encomendas_e_estados.py:316 | KAM-035; KAM-044; KAM-018 | — | CONFIRMADO | Três máquinas separadas: stage (checkpoint AGR) + mode (0009:104); encomenda (0030); cobrança (0029:170). S01–S20 não existem como enumeração. |
| R-249 | §10 | Painel: encomendas de hoje | LIGADO | services/onboarding-web/src/painel/rotas.ts:810; services/onboarding-web/src/painel/pagina.ts:252 | KAM-190 | — | CONFIRMADO | Filtro por dia (Luanda) mas sempre com um estado; sem contagem nem vista agregada de hoje. |
| R-250 | §10 | Painel: pagamentos pendentes | LIGADO | services/onboarding-web/src/painel/rotas.ts:810 | KAM-099 | — | CONFIRMADO | Vista por omissão é aguarda_pagamento; pendente_confirmacao por filtro. Lista, não indicador. |
| R-251 | §10 | Painel: vendas confirmadas | LIGADO | services/onboarding-web/src/painel/pagina.ts:252 | KAM-099 | — | CONFIRMADO | Filtro estado=paga lista vendas confirmadas; sem total agregado. |
| R-252 | §10 | Painel: em preparação | AUSENTE | — | nenhum | KAM-410 | CONFIRMADO | Estado de preparação não existe, logo não há vista. |
| R-253 | §10 | Painel: fila operacional (encomenda, estado, valor) | LIGADO | services/onboarding-web/src/painel/pagina.ts:259 | KAM-099 | — | CONFIRMADO | Tabela referência, estado, valor, data; só leitura, um estado de cada vez. |
| R-254 | §10 | Consultar todas as encomendas | LIGADO | services/onboarding-web/src/painel/rotas.ts:802; services/onboarding-web/src/painel/rotas.ts:849 | KAM-099 | — | CONFIRMADO | Lista paginada por estado e detalhe; sem «todas» de uma vez nem linhas de artigos. |
| R-255 | §10 | Acompanhar pagamentos | LIGADO | services/onboarding-web/src/painel/rotas.ts:810 | KAM-099 | — | INDÍCIO | Só pelos estados da encomenda; sem vista de cobranças/referências. |
| R-256 | §10 | Validar transferências | LIGADO | services/agr/src/kamba_agr/tls/pagamento_manual.py:24; infra/k3s/staging/manifestos/agr.yaml:90 | KAM-318 | — | INDÍCIO | Dono confirma escrevendo o valor no canal do dono (owner_actions confirmar_pagamento); não pelo painel nem por botão. |
| R-257 | §10 | Gerir reservas | AUSENTE | services/onboarding-web/src/painel/pagina.ts:188 | nenhum | KAM-411 | CONFIRMADO | Reservas automáticas (COM_RESERVA_NA_CRIACAO=1); o painel só mostra o número reservado, sem gestão. |
| R-258 | §10 | Corrigir encomendas com autorização | AUSENTE | — | nenhum | KAM-411 | CONFIRMADO | Nenhuma rota escreve na encomenda; única escrita é ver o contacto (auditado). Medusa Admin sem superfície. |
| R-259 | §10 | Acompanhar stock | LIGADO | services/onboarding-web/src/painel/pagina.ts:188; services/onboarding-web/src/painel/rotas.ts:718 | KAM-099 | — | CONFIRMADO | Stock e reservadas por produto, editável com PATCH idempotente. |
| R-260 | §10 | Gerir entregas | DESENHO | docs/tecnica/07_Geo_Logistica_Federada.md:303 | nenhum | KAM-408 | CONFIRMADO | GEO/estafetas só desenhados (INDICE §6 punha-os em Clusters; agora fase P). |
| R-261 | §10 | Assumir conversas do WhatsApp | LIGADO | services/worker-canal/src/hnd_servidor.ts:538; packages/core-ts/src/modos/modos.ts:109 | KAM-018; KAM-019; KAM-370 (critério handoff, [x]) | — | CONFIRMADO | Chatwoot assume por handoff; echo do dono silencia o bot (modo dono). |
| R-262 | §10 | Consultar o histórico completo do cliente | AUSENTE | — | nenhum | KAM-411 | INDÍCIO | Painel sem histórico do cliente; Chatwoot só mostra conversas passadas a humano. |
| R-263 | §10 | Identificar vendas perdidas | AUSENTE | — | nenhum | KAM-411 | CONFIRMADO | Filtros expirada/cancelada dão vendas perdidas parciais; carrinhos abandonados não existem. |
| R-264 | §11 | Indicador: conversas iniciadas | FLAG | db/piloto_export.py:30; docs/tecnica/06_Dados_Eventos_Analytics.md:413 | KAM-109 | KAM-412 | CONFIRMADO | piloto-export calcula conversas/dia por tenant, CLI manual fora de staging; agg_tenant_dia.conversas só desenho. Fonte: mensagens de saída, conversations. |
| R-265 | §11 | Indicador: pesquisas realizadas | DESENHO | services/agr/src/kamba_agr/tls/camada.py:1125 | nenhum | KAM-412 | CONFIRMADO | Corrigido na revisão adversarial: só um contador global sem tenant; o indicador por loja não existe. Fonte por tenant: tool_audit. |
| R-266 | §11 | Indicador: produtos consultados | DESENHO | services/agr/src/kamba_agr/tls/camada.py:1125 | nenhum | KAM-412 | CONFIRMADO | Corrigido na revisão adversarial: contador global de get_price_stock sem tenant nem SKU; o indicador por loja não existe. |
| R-267 | §11 | Indicador: produtos adicionados | AUSENTE | — | nenhum | KAM-412 | CONFIRMADO | Carrinho vive no estado do grafo (checkpointer), sem evento nem tabela; só order.created.linhas pós-encomenda em events_log. |
| R-268 | §11 | Indicador: carrinhos criados | DESENHO | services/agr/src/kamba_agr/tls/camada.py:1125 | nenhum | KAM-412 | CONFIRMADO | Corrigido na revisão adversarial: contador global de propose_cart (propostas, não carrinhos), sem tenant. |
| R-269 | §11 | Indicador: encomendas confirmadas | DESENHO | services/agr/src/kamba_agr/tls/camada.py:1125; services/onboarding-web/src/painel/pagina.ts:253 | nenhum | KAM-412 | CONFIRMADO | Corrigido na revisão adversarial: contador global e lista filtrada por estado; nenhuma contagem por loja. |
| R-270 | §11 | Indicador: pagamentos concluídos | DESENHO | docs/tecnica/06_Dados_Eventos_Analytics.md:414; services/com/src/payments/metricas.ts:45 | nenhum | KAM-412 | CONFIRMADO | agg_tenant_dia.pedidos_pagos só desenho; com_payment_to_paid_seconds existe mas o Prometheus não raspa a 3013. Fonte: order.paid, payment.confirmed. |
| R-271 | §11 | Indicador: encomendas canceladas | DESENHO | docs/tecnica/06_Dados_Eventos_Analytics.md:415; docs/eventos.md:520 | nenhum | KAM-412 | INDÍCIO | Só pedidos_expirados desenhado em agg_tenant_dia; canceladas nem isso. Fonte: order.cancelled/order.expired, order_state_log. |
| R-272 | §11 | Indicador: valor médio da encomenda | AUSENTE | — | nenhum | KAM-412 | CONFIRMADO | Nem código nem desenho do indicador; derivável de orders_mirror.total_minor ou gmv_pago_minor/pedidos_pagos (desenho). |
| R-273 | §11 | Indicador: tempo até ao pagamento | AUSENTE | — | nenhum | KAM-412 | CONFIRMADO | Nada; com_payment_to_paid_seconds mede outro atraso (evento→order.paid). Derivar de orders_mirror.criado_at→paga_at ou payment.reference_issued→confirmed. |
| R-274 | §11 | Indicador: taxa de abandono | AUSENTE | — | nenhum | KAM-412 | CONFIRMADO | Sem definição nem dados de carrinho persistidos. Derivável de tool_audit propose_cart sem criar_pedido, order.expired, order_intents. |
| R-275 | §11 | Indicador: produtos mais procurados | DESENHO | docs/tecnica/06_Dados_Eventos_Analytics.md:436 | nenhum | KAM-412 | CONFIRMADO | Só sinal_procura_semana (procuras sem resultado, k≥5) desenhado; assistant_queries não existe em migração; query.* não emitidos. |
| R-276 | §11 | Indicador prioritário («particularmente importante»): conversão entre encomenda confirmada e pagamento recebido | DESENHO | docs/tecnica/06_Dados_Eventos_Analytics.md:555 | nenhum | KAM-412 | CONFIRMADO | Doc 06 §13 desenha conversa→pedido pago, não encomenda→pago; derivável de pedidos_criados/pedidos_pagos. Fonte: order.created, order.paid. |
| R-277 | §12 Bloco 1 | Importação do stock existente | DESENHO | specs/tickets/KAM-381.md:211; services/com/src/produtos/consultas.ts:197 | KAM-381 (seguimento 9, não aberto) | KAM-390 | CONFIRMADO | Importação CSV pelo ajustarStock proposta; depende da 5B do KAM-277, sem ticket. |
| R-278 | §12 Bloco 4 | Recomendações de produtos | AUSENTE | — | nenhum | KAM-413 | CONFIRMADO | Sem recomendações; o 05 §9.1 só desenha «destaque» como desempate, sem código. |
| R-279 | §12 Bloco 3 | Reconciliação financeira | FLAG | services/pay/src/reconciliacao.ts:1; services/pay/src/server.ts:237 | KAM-056, KAM-060, KAM-278 | KAM-404 | CONFIRMADO | Reconciliação da fila ProxyPay desligada (rps null); extracto só biblioteca; nada reconcilia transferências manuais. |
| R-280 | §13 | Decisão 1: gestão do stock por ERP, sistema de facturação ou Excel | DESENHO | specs/tickets/KAM-381.md:120; specs/tickets/KAM-381.md:214 | KAM-381 (seguimento 10, não aberto); KAM-106 | KAM-414 | CONFIRMADO | Pergunta aberta: que sistemas as PME usam é NÃO VERIFICADO; vai para as entrevistas. |
| R-281 | §13 | Decisão 2: modelo de venda, várias categorias ou uma específica | LIGADO | db/migrations/versions/0088_categoria_da_oferta.py:8 | KAM-209 | — | INDÍCIO | Plataforma aceita várias categorias da lista fechada (fundador, 2026-11-21); decisão comercial por PME não registada. |
| R-282 | §13 | Decisão 3: automatização, chatbot autónomo com operador para excepções ou etapas aprovadas por funcionário | FLAG | services/agr/src/kamba_agr/concierge/politica.py:81; services/agr/src/kamba_agr/verticais/vendedor/nos.py:3727 | KAM-114 (objectivo); KAM-377; KAM-370 (critério «concierge chega à inbox viva», aberto) | KAM-414 | INDÍCIO | Autónomo+handoff ligado; aprovação humana (concierge) só por entitlement por tenant, medição viva por fechar. Decisão não ratificada. |
| R-283 | §13 | Recomendação: começar pelo motor de catálogo, pesquisa e stock | DESENHO | specs/tickets/KAM-381.md:155; services/com/src/produtos/produtos.ts:686 | KAM-381 | KAM-390 | CONFIRMADO | Catálogo e pesquisa ligados; escrita da quantidade pelo dono em falta; D3 (motor) só em proposta. |
| R-284 | §7 | O canal é a WhatsApp Business Platform | LIGADO | services/gwy/src/webhook.ts:1; infra/k3s/staging/manifestos/gwy.yaml:1 | KAM-013 | — | INDÍCIO | Webhook Meta único (ADR-001) implantado em staging; número real depende de KAM-016/KAM-017. |
| R-285 | §7 | Integração com a base externa de stock e armazéns | AUSENTE | — | nenhum | KAM-390 | INDÍCIO | Catálogo nasce da foto/painel do dono e do Registo interno; sem integração com base externa de stock nem armazéns. |
| R-286 | §7 | Integração com bancos como sistema externo | DESENHO | specs/INDICE.md:466 | KAM-103 | KAM-405 | CONFIRMADO | Bancos só como contratos D4; hoje só o facilitador ProxyPay em sandbox, sem ligação directa a bancos. |
| R-287 | §7 | Camada «motor de vendas» (pesquisa, carrinho, stock, encomendas, pagamentos, entregas) entre o orquestrador e os sistemas externos | FLAG | services/com/src/orders/graph.ts:19; services/agr/src/kamba_agr/tls/com.py:106 | KAM-044 | KAM-395 | CONFIRMADO | COM/PAY/IDX cobrem pesquisa, carrinho, stock, encomendas, pagamentos; entregas atrás de COM_DELIVERY_ENABLED (desligada), levantamento fixo. |
| R-288 | §4 | Nenhum pagamento se confirma sem evidência fiável | LIGADO | packages/core-ts/src/pagamentos/manual.ts:2; services/pay/src/recepcao.ts:2 | KAM-054 | — | CONFIRMADO | `paga` só por callback ProxyPay verificado ou confirmação da loja auditada (ADR-013); comprovativo por mensagem não confirma. |
| R-289 | §9 | O estado da conversa é explícito e fica guardado | DESENHO | services/agr/src/kamba_agr/estado.py:65; services/agr/src/kamba_agr/checkpointer.py:133 | nenhum | KAM-416 | CONFIRMADO | Corrigido na revisão adversarial: o checkpoint guarda o estado do turno, mas o stage tem quatro valores e os estados S01–S20 não são explícitos. |
| R-290 | §12 Bloco 1 | Bloco 1, primeiro: importação do stock, categorias e referências, motor de pesquisa, apresentação, disponibilidade | AUSENTE | — | nenhum | KAM-390 | INDÍCIO | Puxa para baixo: importação do stock existente. Pesquisa IDX, apresentação, categorias e disponibilidade existem e ligadas (services/agr/src/kamba_agr/verticais/vendedor/nos.py:2078). |
| R-291 | §12 Bloco 2 | Bloco 2: carrinho, identificação de clientes, encomendas, reserva de stock, entrega e levantamento | FLAG | services/com/src/orders/graph.ts:19; infra/k3s/staging/manifestos/com.yaml:63 | KAM-044 | KAM-395 | CONFIRMADO | Puxa: entrega atrás de COM_DELIVERY_ENABLED. Carrinho (um artigo), contacto, encomendas e reserva na criação ligados; levantamento fixo. |
| R-292 | §12 Bloco 3 | Bloco 3: Multicaixa Express, transferência, validação, reconciliação financeira, confirmação automática | FLAG | packages/core-ts/src/pagamentos/proxypay/opg.ts:158; packages/core-ts/src/pagamentos/proxypay/index.ts:68 | KAM-056 | KAM-405 | CONFIRMADO | Puxa: OPG (Multicaixa Express) atrás de proxypay_opg_enabled, ausente do pay em staging (D4). A referência e o manual estão ligados; a reconciliação do ProxyPay está desligada com o RPS (R-310). |
| R-293 | §12 Bloco 4 | Bloco 4: backoffice, atendimento humano, gestão logística, indicadores, recuperação de carrinhos, recomendações | AUSENTE | — | nenhum | KAM-393; KAM-413 | INDÍCIO | Puxam: recuperação de carrinhos, gestão logística e recomendações ausentes. Handoff humano, painel light e KPIs existem. |
| R-294 | §1 Etapa 11 | Emissão de comprovativo da venda ao cliente | AUSENTE | — | nenhum | KAM-407 | CONFIRMADO | Recibo fora do âmbito do KAM-284 (specs/EPIC-03_Agent_Runtime_Verticais.md:6073); nenhum ticket o recebe. |
| R-295 | §1 Etapa 8 | Validar as condições da venda antes de confirmar | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2466; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2393 | KAM-031 | — | CONFIRMADO | confirm_gate e createOrder revalidam preço e stock (PRICE_CHANGED, STALE_CONFIRMATION) antes de criar a encomenda. |
| R-296 | §1 Etapa 3 | Os resultados apresentados levam a imagem do produto | DESENHO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2938; specs/EPIC-03_Agent_Runtime_Verticais.md:8024 | KAM-362 | KAM-362 | CONFIRMADO | Bloco media no compose (KAM-357); media_ref da oferta e entrega pelo Outbound só em proposta (KAM-362, ext:D3). |
| R-297 | §3 9.1 | Depois da confirmação do PSP, o cliente recebe automaticamente a confirmação da encomenda | LIGADO | services/agr/src/kamba_agr/eventos/handlers.py:300; registry/vendedor.yaml:134 | KAM-284 | — | INDÍCIO | order.paid notifica o cliente automaticamente; texto fora de canon/textos-ao-cliente.yaml, aprovação não verificada. |
| R-298 | §5 | Notificar o cliente quando a encomenda estiver pronta para entrega ou levantamento | AUSENTE | — | nenhum | KAM-406 | CONFIRMADO | Nenhum aviso de pronta/entrega (fora do âmbito KAM-284); em_entrega atrás de COM_DELIVERY_ENABLED; levantamento sem notificação. |
| R-299 | Intro | Escala: catálogo de milhares de produtos (grande volume de stock) | DESENHO | specs/EPIC-06_Indice_Pesquisa.md:618; specs/EPIC-06_Indice_Pesquisa.md:138 | KAM-193 | KAM-193; KAM-077 | CONFIRMADO | p95 lexical 343 ms e híbrido 511 ms em máquina partilhada vs alvo 80/120 ms (5 000 docs); referência pende KAM-077. |
| R-300 | Intro | O cliente procura produtos | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2078; infra/k3s/staging/manifestos/idx.yaml:1 | KAM-061 | — | CONFIRMADO | retrieve chama search_catalog no IDX por tenant. |
| R-301 | Intro | O cliente recebe a confirmação do pagamento | LIGADO | services/agr/src/kamba_agr/eventos/handlers.py:300; registry/vendedor.yaml:134 | KAM-284 | — | INDÍCIO | Aviso order.paid serve referência e pagamento manual; texto não registado no canon. |
| R-302 | §1 Etapa 1 | Entrada: identificação da intenção | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:1825; services/agr/src/kamba_agr/__main__.py:418 | KAM-359 | — | CONFIRMADO | classify por ids, regras e classificador LLM; KAMBA_CLASSIFICADORES_DO_VENDEDOR ligada em staging. |
| R-303 | §1 Etapa 1 | Entrada: encaminhamento | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/arestas.py:1; services/agr/src/kamba_agr/verticais/vendedor/encaminhadores.py:1 | KAM-031 | — | CONFIRMADO | Tabela de arestas e encaminhador por nó, incluindo handoff humano. |
| R-304 | §1 Etapa 10 | Actualização automática da encomenda depois de verificado o pagamento | LIGADO | services/com/src/payments/efeito.ts:18; infra/k3s/staging/manifestos/com-pagamentos.yaml:18 | KAM-279 | — | INDÍCIO | Consumidor de pagamentos do COM transita a encomenda para paga e emite order.paid. |
| R-305 | §1 | Ao voltar atrás, o cliente não perde o trabalho já feito | AUSENTE | — | nenhum | KAM-392 | INDÍCIO | Checkpointer guarda o estado, mas o carrinho é de um artigo (services/agr/src/kamba_agr/verticais/vendedor/nos.py:2318) e outro produto substitui-o; sem «voltar atrás». |
| R-306 | Etapa 02 | O sistema funciona como motor de pesquisa comercial | LIGADO | services/agr/src/kamba_agr/tls/idx.py:1; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2078 | KAM-061 | — | CONFIRMADO | Pesquisa híbrida RRF por tenant com limiar LIMIAR_DO_RRF. |
| R-307 | Etapa 02 | Texto do anúncio dos resultados («Encontrei algumas opções…») | AUSENTE | — | nenhum | KAM-387 | CONFIRMADO | Nenhum texto de anúncio dos resultados no código nem no canon; os resultados saem como blocos item. |
| R-308 | Etapa 02 | Opção «ver mais» para a página seguinte | FLAG | services/agr/src/kamba_agr/__main__.py:1117; services/agr/src/kamba_agr/verticais/vendedor/nos.py:3017 | KAM-356 | KAM-356 (critério 5) | CONFIRMADO | KAMBA_PAGINACAO_DO_VENDEDOR ausente do manifesto agr de staging; espera medição de latência. |
| R-309 | Etapa 03 | O stock revalida-se quando o cliente adiciona o produto | DESENHO | docs/tecnica/02_Agent_Runtime_Verticais.md:507; services/com/src/orders/cart.ts:415 | nenhum | KAM-392 | CONFIRMADO | Corrigido na consolidação (verificadores em contradição; lido à mão): o propose_cart resolve as linhas sem conferir a quantidade (cart.ts:415-432); o stock só se confere na criação. O comentário de nos.py:2273 diz o contrário e está velho. |
| R-310 | §3 9.1 | O PSP devolve a confirmação electrónica da transacção | FLAG | infra/k3s/staging/manifestos/pay.yaml:14 | KAM-056; KAM-278 | KAM-278 | CONFIRMADO | Corrigido na consolidação: KAMBA_PAY_CONFORMIDADE vazio em staging desliga o RPS do ProxyPay, logo não há webhook nem reconciliação, apesar da flag a true. |
| R-311 | §6 | Pagamento não confirmado: permitir nova tentativa | AUSENTE | — | nenhum | KAM-403 | INDÍCIO | Expiração/recusa só convidam a novo pedido (services/agr/src/kamba_agr/eventos/handlers.py:303); sem nova tentativa de pagamento da mesma encomenda. |
| R-312 | §6 | Reserva expirada: pedir nova validação ao cliente | FLAG | services/agr/src/kamba_agr/eventos/handlers.py:303; infra/k3s/staging/jobs.yaml:222 | KAM-289 | KAM-403; KAM-289 | CONFIRMADO | Corrigido na revisão adversarial: o aviso order.expired existe, mas nada expira em staging; ver R-136. |
| R-313 | §6 | Cliente quer cancelar: aplicar a política de cancelamento | AUSENTE | — | nenhum | KAM-399 | INDÍCIO | Só cancela o carrinho antes de confirmar (services/agr/src/kamba_agr/verticais/vendedor/nos.py:1862); o cliente não cancela encomenda criada, sem política. |
| R-314 | §6 | Produto indisponível após pagamento: iniciar a resolução com o cliente | AUSENTE | — | nenhum | KAM-406 | INDÍCIO | COM marca excepção sem stock no pagamento tardio (services/com/src/orders/late_payment.ts:11); ninguém contacta o cliente. |
| R-315 | §8 | A IA apresenta os resultados e ajuda a escolher | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:2998; services/agr/src/kamba_agr/verticais/vendedor/nos.py:2897 | KAM-375 | — | CONFIRMADO | compose mostra itens com preço/stock citados e lista seleccionável opt:, com jornada ligada em staging. |
| R-316 | §10 | Identificar carrinhos abandonados | AUSENTE | — | nenhum | KAM-393 | CONFIRMADO | Nenhum código nem ticket identifica carrinhos abandonados. |
| R-317 | Etapa 01 | Opção «Comprar produtos» | AUSENTE | — | nenhum | KAM-383 | CONFIRMADO | Sem menu inicial; a saudação pede o produto em texto livre (services/agr/src/kamba_agr/verticais/vendedor/nos.py:284). |
| R-318 | Etapa 01 | Opção «Procurar um produto específico» | AUSENTE | — | nenhum | KAM-383 | CONFIRMADO | A procura é só por texto livre; não há opção de menu. |
| R-319 | Etapa 01 | Opção «Falar com um assistente» | AUSENTE | services/agr/src/kamba_agr/verticais/vendedor/nos.py:408 | nenhum | KAM-383 | CONFIRMADO | Corrigido na revisão adversarial: o botão «Falar com um colega» existe no carrinho e nas ofertas, mas não há a opção no menu inicial. |
| R-320 | Etapa 04 | Opção «Adicionar ao carrinho» | LIGADO | services/agr/src/kamba_agr/verticais/vendedor/nos.py:3079; services/agr/src/kamba_agr/saida.py:142 | KAM-375 | — | INDÍCIO | Lista de quantidades qty: após artigo único com stock (jornada ligada); rótulo «Ver opções», não «Adicionar ao carrinho». |
| R-321 | Etapa 04 | Opção «Consultar outro produto» | AUSENTE | — | nenhum | KAM-388 | CONFIRMADO | Só texto livre: nova pesquisa substitui a oferta; sem botão. |
| R-322 | Etapa 08 | Opção «Alterar dados» no resumo final | AUSENTE | — | nenhum | KAM-398 | CONFIRMADO | O resumo leva só Confirmar, Cancelar e Falar com um colega (services/agr/src/kamba_agr/verticais/vendedor/nos.py:2949). |
| R-323 | Etapa 08 | Opção «Voltar ao carrinho» no resumo final | AUSENTE | — | nenhum | KAM-398 | CONFIRMADO | Sem opção; o carrinho não se reabre a partir do resumo. |

## 6. Mapa requisito → ticket

### 6.1 Tickets novos

Todos na fase 1 (P). O KAM-382 é o desta análise.

| Ticket | Prio | Epic | Dependências | Requisitos |
|---|---|---|---|---|
| KAM-383 — A entrada do Vendedor: menu inicial com opções, cliente recorrente reconhecido e retoma proactiva do carrinho e da encomenda pendente | P1 | EPIC-03 | KAM-393, KAM-409, KAM-394, KAM-397 | R-034, R-035, R-036, R-037, R-038, R-039, R-317, R-318, R-319 |
| KAM-384 — A imagem enviada pelo cliente: guardada, com a legenda lida, sem reler a frase antiga, e encaminhada para o passo em curso | P1 | EPIC-03 | ext:KAM-104 | R-043, R-150 |
| KAM-385 — Pesquisa por referência (SKU) e por código de barras | P2 | EPIC-06 | — | R-023, R-049, R-221 |
| KAM-386 — Categoria, marca e características no índice, e filtros estruturados extraídos do pedido do cliente | P2 | EPIC-06 | KAM-388 | R-047, R-050, R-052, R-059, R-060, R-062, R-218 |
| KAM-387 — Sem resultados e sem stock: alternativas e categorias ao cliente, e os textos do fluxo de pesquisa | P2 | EPIC-03 | KAM-386 | R-054, R-190, R-192, R-307 |
| KAM-388 — A ficha do produto: descrição, características técnicas e garantia no catálogo, e «ver detalhes» e «outro produto» ao cliente | P2 | EPIC-04 | — | R-071, R-073, R-077, R-082, R-321 |
| KAM-389 — Variantes estruturadas: combinações por produto com stock próprio, escolha obrigatória antes do carrinho, e validação da combinação | P2 | EPIC-04 | KAM-388 | R-024, R-025, R-074, R-080, R-083, R-084, R-085, R-207 |
| KAM-390 — O stock escrito pelo dono e a importação de produtos, preços e stock por folha de cálculo ou CSV | P1 | EPIC-04 | ext:D3 | R-006, R-064, R-075, R-205, R-277, R-283, R-285, R-290 |
| KAM-391 — Stock por armazém ou loja física, e a localização do stock quando aplicável | P2 | EPIC-04 | KAM-390 | R-020, R-076, R-224 |
| KAM-392 — O carrinho de várias linhas: adicionar, alterar quantidades, remover e continuar a comprar, com stock e preço revalidados a cada alteração | P1 | EPIC-04 | — | R-009, R-026, R-033, R-086, R-089, R-090, R-091, R-092, R-094, R-095, R-305, R-309 |
| KAM-393 — O carrinho guardado por cliente, recuperável noutras conversas, e o lembrete de carrinho abandonado dentro das regras de comunicação | P1 | EPIC-04 | KAM-392 | R-088, R-194, R-293, R-316 |
| KAM-394 — A identificação do cliente: nome, segundo contacto, NIF, email e observações, recolhidos só quando a operação precisa | P1 | EPIC-04 | KAM-393, ext:KAM-104 | R-027, R-102, R-103, R-105, R-106, R-107, R-108, R-109, R-212, R-235 |
| KAM-395 — Entrega ao domicílio: a pergunta da modalidade e a morada por referências locais (província, município, bairro, ponto de referência, contacto) | P1 | EPIC-04 | KAM-394 | R-016, R-028, R-110, R-111, R-114, R-115, R-116, R-117, R-118, R-119, R-120, R-236, R-287, R-291 |
| KAM-396 — Zonas e custo de entrega por loja, validados ao confirmar e somados ao total definitivo da encomenda | P1 | EPIC-04 | KAM-395 | R-121, R-126, R-130 |
| KAM-397 — Levantamento: a morada, o horário e o prazo de preparação da loja ao cliente, os pontos de recolha, e as informações da loja | P1 | EPIC-04 | — | R-017, R-113, R-122, R-123, R-124, R-125 |
| KAM-398 — A revisão final da encomenda: cliente, entrega e condições no resumo, as opções alterar dados e voltar ao carrinho, e o prazo da reserva por loja | P1 | EPIC-04 | KAM-392, KAM-394, KAM-396, KAM-397 | R-135, R-202, R-322, R-323 |
| KAM-399 — O cancelamento da encomenda pelo cliente, pela política de cancelamento da loja, com a reserva libertada | P1 | EPIC-04 | KAM-404, KAM-406 | R-199, R-313 |
| KAM-400 — A escolha do meio de pagamento pelo cliente entre os meios activos da loja, e os textos do pagamento com encomenda e valor | P1 | EPIC-05 | — | R-030, R-137, R-139, R-145, R-172, R-239 |
| KAM-401 — Numerário na loja e na entrega: a encomenda reservada até ao levantamento e o recebimento confirmado pelo dono, de forma auditada | P1 | EPIC-05 | KAM-400, KAM-397, KAM-395, KAM-406, KAM-408 | R-015, R-156, R-157, R-158, R-159, R-162, R-163 |
| KAM-402 — O comprovativo de transferência: pedido ao cliente, associado à cobrança como evidência que não prova, e os dados bancários estruturados | P1 | EPIC-05 | KAM-318, KAM-384 | R-147, R-148, R-150, R-151 |
| KAM-403 — Pagamento recusado e parcialmente recebido, nova tentativa sobre a mesma encomenda, e a expiração das cobranças manuais | P1 | EPIC-05 | KAM-289 | R-165, R-168, R-169, R-170, R-311, R-312 |
| KAM-404 — Reembolsos implantados em staging, pagamento duplicado regularizado, e reconciliação das transferências manuais não identificadas | P1 | EPIC-05 | KAM-197, KAM-060 | R-171, R-196, R-197, R-279 |
| KAM-405 — Multicaixa Express (OPG): o pedido de pagamento no telemóvel do cliente, contra sandbox ou duplo, atrás de flag, até ao contrato com o PSP | P1 | EPIC-05 | KAM-278, KAM-400, ext:KAM-103 | R-013, R-138, R-140, R-141, R-142, R-143, R-144, R-160, R-286, R-292 |
| KAM-406 — O ciclo de preparação depois do pagamento: em preparação, em conferência e pronta para levantamento, quem dispara cada transição, e os avisos ao cliente | P1 | EPIC-04 | KAM-050 | R-173, R-175, R-176, R-177, R-180, R-184, R-185, R-186, R-200, R-243, R-298, R-314 |
| KAM-407 — O comprovativo da venda ao cliente: um recibo não fiscal com a encomenda, as linhas, o valor pago e a data | P2 | EPIC-04 | KAM-406 | R-294 |
| KAM-408 — A entrega física e a conclusão: em trânsito, entregue com o registo da recepção, falha de entrega com reagendamento, e o fecho da conversa | P1 | EPIC-04 | KAM-406, KAM-395 | R-005, R-032, R-178, R-179, R-187, R-188, R-201, R-206, R-213, R-244, R-245, R-260 |
| KAM-409 — Consultar uma encomenda pela conversa: o estado das encomendas do cliente e a retoma da pendente | P1 | EPIC-03 | — | R-039 |
| KAM-410 — O painel do dia: encomendas de hoje, pagamentos pendentes, confirmadas e em preparação, a fila operacional, e a validação de transferências no painel | P1 | EPIC-09 | KAM-406 | R-252 |
| KAM-411 — O painel de gestão: reservas, correcção de encomendas com autorização, histórico do cliente, vendas perdidas e carrinhos abandonados | P2 | EPIC-09 | KAM-393, KAM-394 | R-257, R-258, R-262, R-263 |
| KAM-412 — Os indicadores de vendas por loja: funil, valor médio, tempo até ao pagamento, conversão de encomenda em pagamento, cancelamentos e mais procurados | P2 | EPIC-09 | KAM-393, KAM-410 | R-215, R-264, R-265, R-266, R-267, R-268, R-269, R-270, R-271, R-272, R-273, R-274, R-275, R-276 |
| KAM-413 — Recomendações de produtos ao cliente: complementares e da mesma categoria, sem dados de outras lojas | P2 | EPIC-06 | KAM-386 | R-278, R-293 |
| KAM-414 — As três perguntas do §13 do documento de vendas nas entrevistas do KAM-106: sistema de stock, categorias vendidas e aprovação humana | P2 | EPIC-10 | — | R-280, R-282 |
| KAM-415 — Pesquisa semântica e léxico PT-AO validado em P: as caixas que o INDICE §6 deixava na Fase 2 | P2 | EPIC-06 | KAM-386 | R-019, R-053, R-056, R-058, R-222 |
| KAM-416 — O estado de negócio da conversa explícito e guardado: os estados S01 a S20 do documento sobre o `stage` e o `mode` | P1 | EPIC-03 | — | R-228, R-229, R-289 |

### 6.2 Tickets existentes que já cobrem a lacuna

| Ticket existente | O que cobre (linha do bloco) | Requisitos |
|---|---|---|
| KAM-036; KAM-107 | STT da nota de voz: o KAM-036 (EPIC-03, critério 3 por marcar) e o spike KAM-107 (EPIC-10) | R-018, R-042 |
| KAM-356 (critério 5) | «ver mais» com flag própria, desligada até à medição: EPIC-06, KAM-356 critério 5 | R-066, R-308 |
| KAM-362 | imagem do produto entregue ao cliente: EPIC-03, KAM-362 | R-024, R-070, R-296 |
| KAM-193; KAM-077 | escala e carga: EPIC-06 (KAM-193) e EPIC-08 (KAM-077) | R-299 |
| KAM-289 | expiração automática da encomenda, da reserva e da cobrança: EPIC-05, KAM-289 (título e contexto) | R-136, R-198, R-312 |
| KAM-278 | conformidade do ProxyPay em `staging`, *webhook* e reconciliação: EPIC-05, KAM-278 | R-310 |

## 7. Ordem de implementação proposta

*Proposta.* Os lotes são as camadas de dependência: um ticket entra no lote seguinte ao do mais
alto de que depende (só dependências entre estes tickets; as externas estão no §6.1). Dentro de um
lote os tickets correm em paralelo, mas as migrações fundem uma de cada vez, porque a cadeia do
alembic só aguenta uma revisão por fundir. O `lote.py` da fábrica escolhe, dentro de cada lote,
quem leva a vaga da migração.

| Lote | Tickets |
|---|---|
| 1 | KAM-384 (P1), KAM-385 (P2), KAM-388 (P2), KAM-390 (P1), KAM-392 (P1), KAM-397 (P1), KAM-400 (P1), KAM-403 (P1), KAM-404 (P1), KAM-406 (P1), KAM-409 (P1), KAM-414 (P2), KAM-416 (P1) |
| 2 | KAM-386 (P2), KAM-389 (P2), KAM-391 (P2), KAM-393 (P1), KAM-399 (P1), KAM-402 (P1), KAM-405 (P1), KAM-407 (P2), KAM-410 (P1) |
| 3 | KAM-387 (P2), KAM-394 (P1), KAM-412 (P2), KAM-413 (P2), KAM-415 (P2) |
| 4 | KAM-383 (P1), KAM-395 (P1), KAM-411 (P2) |
| 5 | KAM-396 (P1), KAM-408 (P1) |
| 6 | KAM-398 (P1), KAM-401 (P1) |

> **Nota de 2026-12-24.** Dois acertos posteriores, por decisão do fundador: o KAM-396 passa para antes do KAM-395, e o KAM-458 (o tradutor de escolhas) entra antes dos tickets que fazem perguntas novas ao cliente. As dependências em vigor são as do [`INDICE`](../../specs/INDICE.md) §4; a tabela acima fica como foi escrita.

O KAM-414 está no lote 1 e pode correr já: só acrescenta perguntas às entrevistas do KAM-106.

## 8. Decisões para o fundador

### 8.1 Registo: o que o fundador já decidiu

A 2026-12-22, o fundador decidiu que tudo o que o documento pede entra na fase P, incluindo o que o
INDICE §6 punha em Fase 2 ou 3 (geo e logística, analytics, pesquisa híbrida). Está escrito no §6 do
INDICE. Não é uma proposta; as decisões abaixo são o que ela deixa em aberto.

### 8.2 Decisões em aberto

> **Nota de decisão (2026-12-22).** O fundador respondeu «Aceito as 11»: as onze decisões abaixo ficam decididas **como estão propostas**. A 5 e a 10 continuam **(a confirmar por parecer)**, e a 7 mantém a ressalva do texto do recibo. O texto abaixo fica como foi escrito para a pergunta; cada ticket dependente (KAM-390, KAM-394, KAM-395, KAM-398, KAM-402, KAM-407, KAM-414, KAM-415, KAM-416) tem a decisão escrita, e o ADR-L012 tem a Decisão 3 marcada como substituída. As decisões 2, 4 e 11 não têm ticket próprio: a 2 não pede nada a construir, a 4 mantém o R-191 FORA, e a 11 (aprovar os textos por lote) vale para todos os tickets com texto ao cliente.

Cada uma tem opções e a recomendada marcada *proposta*. Nenhuma está decidida.

1. **§13.1 — onde vive o stock.** (a) integração com ERP; (b) folha de cálculo ou CSV primeiro,
   ERP depois; (c) só o painel. *Proposta:* (b). O KAM-390 entrega o painel e o CSV; o ERP espera
   pela evidência das entrevistas (KAM-414) e pela D3 (proposta no KAM-381).
2. **§13.2 — modelo de venda.** (a) várias categorias; (b) uma só. *Proposta:* (a). O catálogo e
   o índice já servem várias categorias por loja; nada a construir para esta decisão.
3. **§13.3 — automatização.** (a) autónoma, com operador para excepções; (b) cada encomenda aprovada
   por um funcionário; (c) escolha por loja. *Proposta:* (c) com (a) por omissão; as perguntas ao
   mercado vão no KAM-414.
4. **R-191 — a mensagem de quantidade insuficiente.** O documento pede o número de unidades.
   (a) manter sem número, pela decisão de 2026-12-15 («Esconder os dois»); (b) mostrar o número
   disponível quando o cliente pede mais. *Proposta:* (a). A linha fica FORA.
5. **Pesquisa semântica e o ADR-L012.** O ADR-L012 deixou o Piloto lexical (2026-11-16); a decisão
   de 2026-12-22 põe a pesquisa híbrida em P (KAM-415). (a) o ADR-L012 fica substituído e o KAM-415
   corre num destino autorizado (ADR-008), a confirmar por parecer; (b) o ADR-L012 mantém-se e as
   linhas R-019, R-053, R-056, R-058 e R-222 passam a FORA. *Proposta:* (a).
6. **Comprovativo de transferência.** (a) evidência auxiliar que não prova, na coluna da `0032`,
   sem mudar o ADR-013; (b) não guardar o comprovativo. *Proposta:* (a); `paga` continua a exigir a
   confirmação humana auditada (KAM-402).
7. **Comprovativo da venda.** (a) recibo não fiscal em P; (b) esperar pela factura AGT (D7).
   *Proposta:* (a), com o texto a dizer que não é factura (a confirmar por parecer). KAM-407.
8. **Nomes novos dos estados** da encomenda (preparação, conferência, pronta), do pagamento
   (recusado, parcial) e da conversa (KAM-416). (a) entram no dicionário §3 como proposta no PR de
   cada ticket, antes das migrações; (b) uma emenda única ao dicionário antes do lote 1.
   *Proposta:* (a), a regra da casa.
9. **Limites do prazo da reserva por loja.** (a) entre 30 minutos e 72 horas, com os prazos de hoje
   como omissão; (b) prazo fixo da plataforma, como hoje. *Proposta:* (a). KAM-398.
10. **Dados pessoais do cliente** (nome, NIF, email, morada, imagens). (a) recolha mínima e
    progressiva, cifrada por loja, com pedido de apagamento; (b) só o telefone, como hoje, e a
    entrega por *handoff*. *Proposta:* (a), a confirmar por parecer (APD); a activação em produção
    espera pelo KAM-104.
11. **Textos ao cliente.** Todos os textos novos destes tickets precisam da aprovação do fundador
    antes de ligar as flags. (a) aprovar por lote, num documento por lote; (b) aprovar ticket a
    ticket. *Proposta:* (a).

## 9. Como verificar a completude

Da raiz do repositório, com o Python do projecto:

```bash
python -I - <<'EOF'
import io, os, re
t = io.open('docs/analises/ANALISE-56-fluxo-de-vendas-vendedor.md', encoding='utf-8').read()
L = [c for c in (l.split(' | ') for l in t.splitlines() if re.match(r'\| R-\d{3} \|', l)) if len(c) == 9]
R = [c[0][2:] for c in L]
sem_destino = [c[0][2:] for c in L if c[3] != 'LIGADO' and c[6].strip() in ('', '\u2014')]
fora_sem_razao = [c[0][2:] for c in L if c[3] == 'FORA' and not c[6].startswith('FORA: ')]
ligado_com_destino = [c[0][2:] for c in L if c[3] == 'LIGADO' and c[6].strip() not in ('', '\u2014')]
caminhos = [p for c in L for p in re.findall(r'([\w./-]+\.\w+):\d+', c[4]) if not os.path.exists(p) and '/' in p]
indice = io.open('specs/INDICE.md', encoding='utf-8').read()
tickets = sorted(set(re.findall(r'KAM-\d{3}', ' '.join(c[6] for c in L))))
fora_do_indice = [k for k in tickets if ('| ' + k + ' |') not in indice]
reciproco = []
for n in range(383, 417):
    f = io.open('specs/tickets/KAM-%d.md' % n, encoding='utf-8').read()
    m = re.search(r'que este ticket fecha: ([R0-9, -]+)\.', f)
    no_ticket = set(m.group(1).split(', ')) if m else set()
    na_matriz = set(c[0][2:] for c in L if re.search(r'\bKAM-%d\b' % n, c[6]))
    if no_ticket != na_matriz:
        reciproco.append(n)
print(len(set(R)), len(R) - len(set(R)), sorted(set('R-%03d' % i for i in range(1, 324)) - set(R)),
      sem_destino, fora_sem_razao, ligado_com_destino, caminhos, fora_do_indice, reciproco)
EOF
```

A saída esperada é `323 0 [] [] [] [] [] [] []`: 323 requisitos, nenhum repetido, nenhum em falta,
nenhum não ligado sem destino, nenhum FORA sem razão, nenhum LIGADO com destino, nenhum caminho de
evidência inexistente, todos os tickets de destino no §4 do INDICE, e os requisitos de cada ticket
novo iguais aos da matriz. O que o comando não confere: que o estado de cada linha é verdadeiro, e
que a lista cobre o documento-fonte. Isso conferiu-o a revisão adversarial (§4.2).

## 10. Observações fora da matriz

- **Comentários que mentem.** `services/agr/src/kamba_agr/tls/com.py:40` ainda diz que o cliente
  ouve «N unidades»; `nos.py:2273-2277` diz que o `propose_cart` confere o stock;
  `services/agr/src/kamba_agr/tls/get_store_info.py:24` atribui o horário ao KAM-041. Corrigem-se no
  KAM-390, no KAM-392 e no KAM-397.
- **Imagem do cliente** (INDÍCIO, não ensaiado): um turno `image` sem texto pode reler a última frase
  guardada, o defeito do KAM-341 por outra porta. O primeiro critério do KAM-384 é o ensaio.
- **Métrica de pagamento sem raspagem.** `com_payment_to_paid_seconds` é servida na porta 3013 e o
  catálogo raspa a 3002 (`ops/metricas/catalogo.yaml:1026`). É do KAM-080 e entra no KAM-412.
- **Texto do `order.paid`** fora do canon (`services/agr/src/kamba_agr/eventos/handlers.py:300`).
  Entra no KAM-400.

## Tabela de aprovação

| Papel | Nome | Assinatura | Data |
|---|---|---|---|
| Fundador | — | — | — |
| Responsável de Produto | — | — | — |

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | Primeira versão (KAM-382): 323 requisitos, a matriz verificada contra a `publico/main` `1b32cdf0` e corrigida pela revisão adversarial, os tickets KAM-383 a KAM-416 e onze decisões para o fundador. | Equipa KAMBÁ (redigido por agente) |
| 1.1 | Dezembro 2026 | Nota de decisão no §8.2: o fundador aceitou as onze decisões como propostas a 2026-12-22 («Aceito as 11»); a medição não muda. | Equipa KAMBÁ (redigido por agente) |
