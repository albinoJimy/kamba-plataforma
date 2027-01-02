# Core de Comércio — KAMBÁ

| Campo | Valor |
|---|---|
| Produto | KAMBÁ (nome de trabalho) — plataforma WhatsApp-native de comércio conversacional para Angola |
| Documento | Técnica — Core de Comércio (COM): registo próprio, modelo de dados `platform`, encomendas, reservas, Catálogo AI, reviews |
| Versão | 1.19 |
| Data | Outubro de 2026 |
| Classificação | Documento de Referência — Interno |
| Documento-fonte | `00_Arquitectura_Solucao.md` (âncora), `../exploracao/11-arquitetura-detalhada-engenharia.md` §2–§5, `../exploracao/14-tese-minima-e-plano-de-validacao.md` §3A |
| Evidência | `evidencia/E4_Stack_Licencas.md` (Medusa, Mercur, Postgres), `evidencia/E3_Regulatorio_Dados.md` (consumidor, dados), `evidencia/E2_Pagamentos_Angola.md` (prazos de referência) |
| Documentos relacionados | `04_Pagamentos_Liquidacao_AntiFraude.md` (PAY: `payment_events`, cobranças), `02_Agent_Runtime_Verticais.md` (TLS, validador de citação), `05_Indice_Pesquisa_Motor_Atencao.md` (IDX), `06_Dados_Eventos_Analytics.md` (EVT), `08_Seguranca_Conformidade.md`, `09_Topologia_Operacao_Escala.md`, `10_Onboarding_Governanca.md` |

> **Estado das afirmações.** Segue a convenção do documento 00: **CONFIRMADO** (fonte primária), **INDÍCIO** (fonte secundária ou inferência) e **NÃO VERIFICADO**. A documentação oficial do Medusa v2 (módulos de inventário, workflows) **não foi acessível** na sessão de pesquisa de 8 de Outubro de 2026 (`evidencia/E4` §6); as capacidades do Medusa descritas aqui como «a validar no spike» são hipóteses de trabalho, não factos. Nada aqui é aconselhamento jurídico.

---

## 1. Introdução

### 1.1 Propósito

Especifica o **Core de Comércio (COM)** da KAMBÁ: o registo de produtos, encomendas, stock e reservas de que os agentes dependem para nunca inventar preços, disponibilidades ou totais (ADR-007). Fixa (i) a decisão D3 como um **spike de 5 dias com critérios de aceitação numéricos**, (ii) o modelo de dados do schema `platform` (corrigindo o DDL do documento 11 §2), (iii) a máquina de estados e a idempotência da encomenda (corrigindo a chave `hash(msisdn+sku+janela_5min)`), (iv) reservas de inventário com expiração, (v) preço opaco e stock não-garantido, (vi) o pipeline do Catálogo AI e (vii) reviews, espelho de pedidos, migrações e eventos.

### 1.2 Âmbito

Dentro: COM, a fatia de TEN que vive no schema `platform` (tenants, entitlements, canais), contactos, `orders_mirror`, reservas, `offer_terms`, `reviews`, Catálogo AI (lado COM/MED), eventos do comércio. Fora: pagamentos, `payment_events`, comissão e anti-fraude (`04`); pesquisa e embeddings (`05`); logística e código de entrega (`07`); isolamento transversal, segredos e APD (`08`); provisioning de tenants (`10`). **Fase:** o Piloto cobre só o **Fluxo A** (ADR-011); `origem = plataforma`, PME light e encomendas multi-vendedor são **Diferido**.

### 1.3 Audiência

Engenheiros de comércio e dados, engenheiros de runtime (ToolLayer), engenheiros de pagamentos (contrato de estados), revisão de segurança (isolamento) e produto (preço opaco, H2/H8).

### 1.4 Definições e termos

- **COM:** componente Core de Comércio; expõe a porta `CommerceRegistry` à TLS. Os agentes nunca falam com o Medusa.
- **Registo:** a implementação por trás da porta. Desde 2026-12-22 (D3, opção C, variante `platform`), é o **registo próprio no esquema `platform`**. O Medusa puro + `merchant_id` (base do spike) e o Medusa+Mercur foram avaliados e não adoptados (§4).
- **`orders_mirror`:** tabela do schema `platform` que guarda o **ciclo de vida** da encomenda (estados do documento 00 §6.1) e um *snapshot* imutável de linhas e totais. Ver §10 para a matriz de autoridade.
- **Intenção de encomenda (`intent_key`):** identificador determinístico de «este rascunho de carrinho nesta versão», usado para idempotência (§6.3).
- **Reserva:** retenção de stock por encomenda com `expira_at`; dura 24–72 h conforme a validade da referência de pagamento.
- **Modo de preço:** `fixo`, `a_partir_de` ou `sob_consulta`. **Modo de stock:** `garantido`, `indicativo` ou `confirmar_dono`.
- **Contacto:** o cliente final de uma PME, identificado por BSUID/HMAC (ADR-010); nunca por telefone em claro.
- **TLS / CHR / EVT / PAY / IDX / MED / STO / LLM / TEN / GOV:** códigos do documento 00 §4.

---

## 2. Princípios e decisões aplicáveis (ADRs)

| ADR | Aplicação neste documento |
|---|---|
| **ADR-003** | Registo próprio no esquema `platform`, atrás da porta `CommerceRegistry` (opção C, variante `platform`, aceite a 2026-12-22, §4). O Medusa e o Mercur ficam fora do Piloto (§4.6). |
| **ADR-004** | O COM nunca regista saldos «devidos» à PME: não detém fundos. Reembolsos são manuais (estado `reembolso_pendente`). |
| **ADR-006** | Postgres 18 único; o registo vive no `platform`, com RLS (§5.5). A base separada que o desenho dava ao Medusa na mesma instância saiu com o [KAM-417](../../specs/tickets/KAM-417.md). |
| **ADR-007** | Preço e stock só existem no Registo; `offer_terms` devolve o modo de preço para o validador de citação (§7). Embeddings sem preço nem stock. |
| **ADR-009** | Toda a mudança de estado grava no *outbox* na mesma transacção; consumidores idempotentes (§12). |
| **ADR-010** | `orders_mirror` e `reviews` apontam para `contact_id`; o telefone nunca é chave nem coluna de pedido (§5.3). |
| **ADR-011** | `origem = 'plataforma'` e tenants `tipo = 'platform'` existem no DDL mas não entram em produção no Piloto. |
| **ADR-012** | Verticais (Vendedor, Serviços) usam a mesma porta; Serviços usa reserva de horário em vez de stock (fora deste documento). |
| **ADR-013** | `paga` só por evento autenticado (PAY) ou confirmação humana auditada (`ManualProvider`); o COM **consome os dois eventos** — `payment.confirmed` e `payment.manual_confirmed` — e nunca decide por si. São dois eventos distintos (dicionário §3.4), **um por caminho**: o primeiro fecha `aguarda_pagamento → paga`, o segundo `pendente_confirmacao → paga` (`00` §6.2). |
| **ADR-014** | Fotos e documentos vão para STO atrás de `StorageProvider`; MinIO excluído. |
| **ADR-002** | O admin do Medusa e qualquer n8n/Typebot nunca são expostos a tenants; a PME interage por WhatsApp ou painel mínimo próprio. |

**Princípios específicos do COM.** (1) A porta `CommerceRegistry` é a única costura; trocar de Registo não altera agentes. (2) O `tenant_id` vem do estado do agente, nunca do texto (TLS). (3) Estados e totais não se editam: avançam por transições auditadas. (4) O que a IA extrai de uma foto é **rascunho** até o dono confirmar. (5) Não se promete o que o dono não garante (stock) nem o que não publicou (preço).

---

## 3. Arquitectura do COM

### 3.1 Posição no sistema

```mermaid
flowchart LR
    TLS["TLS: tenant_id do estado"] --> API["COM API: porta CommerceRegistry"]
    API --> POL["Politicas: preco, stock, limites, entitlements"]
    POL --> REGI{"Registo (D3: opcao C, variante platform)"}
    REGI --> OWN["Registo proprio no schema platform"]
    API --> PLT[("schema platform: tenants, orders_mirror, offer_terms, reservas, reviews")]
    API --> OBX["events_outbox"]
    OBX --> EVT["EVT: BullMQ"]
    EVT --> IDX["IDX"]
    EVT --> PAY["PAY"]
    EVT --> AGR["AGR notificacoes"]
    SCH["Scheduler: expiracao de reservas e reconciliacao"] --> API
    PAY -->|payment.confirmed| API
```

O COM é um serviço nosso (módulo de comércio) que **encapsula** o Registo. Os agentes chamam a TLS, a TLS chama a porta; ninguém fora do COM escreve nas tabelas do Registo. Com a D3 fechada pela opção C (§4.1), não há Medusa nem admin do Medusa no Piloto; o que o §3.3 e o §4.7 dizem dele é a avaliação do spike.

### 3.2 Porta `CommerceRegistry` (contrato)

```ts
// ctx vem SEMPRE do estado do agente / sessão autenticada, nunca do texto do cliente.
type Ctx = { tenantId: Uuid; actor: { kind: 'agente'|'dono'|'sistema'|'ops'; id: string }; traceId: string };

interface CommerceRegistry {
  // Catalogo
  upsertProductDraft(ctx: Ctx, d: ProductDraft): Promise<ProductRef>;          // rascunho, nunca publica
  publishProduct(ctx: Ctx, ref: ProductRef, c: OwnerConfirmation): Promise<void>; // exige confirmacao do dono
  getOfferView(ctx: Ctx, sku: string): Promise<OfferView>;                       // os onze campos do dicionário §3.40 (precoTipo, precoMinor, stockQuantidade...)
  // Encomendas (idempotente por intentKey)
  createOrder(ctx: Ctx, i: OrderIntent): Promise<OrderRef>;                      // cria linhas + snapshot; NAO emite cobranca
  requestOwnerConfirmation(ctx: Ctx, orderId: Uuid): Promise<void>;              // itens confirmar_dono
  reserveStock(ctx: Ctx, orderId: Uuid, ttl: Duration): Promise<Reservation[]>;
  extendReservation(ctx: Ctx, orderId: Uuid, until: Instant): Promise<void>;
  commitReservation(ctx: Ctx, orderId: Uuid): Promise<void>;                     // chamada pelo consumer dos dois eventos de pagamento
  releaseReservation(ctx: Ctx, orderId: Uuid, motivo: 'expirada'|'cancelada'|'recusada_dono'): Promise<void>;
  transition(ctx: Ctx, orderId: Uuid, to: OrderState, expectedVersion: number, causa: Cause): Promise<OrderRef>;
  // Leitura
  getOrder(ctx: Ctx, orderId: Uuid | NumeroPublico): Promise<OrderView>;  // KAM-426: o cliente só conhece o numero_publico
  listOrders(ctx: Ctx, f: OrderFilter): Promise<Page<OrderView>>;
}
```

Regras da porta: (1) toda a chamada recebe `ctx`; sem `ctx.tenantId` a implementação falha fechada; (2) `createOrder` é idempotente por `(tenantId, intentKey)`; (3) `transition` usa concorrência optimista (`expectedVersion`) e só aceita as transições do §6.2; (4) nenhuma operação aceita um preço do chamador: o preço vem de `offer_terms`/Registo, ou de uma `price_quote` do dono (§7.2).

### 3.3 Mapeamento conceptual para o Medusa v2 (validado no spike KAM-041)

> **Histórico.** É a avaliação da opção B, que a D3 não adoptou (§4.1). Nada disto está no Piloto.

Estados actualizados a 2026-10-27 pelo spike KAM-041
([`../spikes/KAM-041-medusa.md`](../spikes/KAM-041-medusa.md)). Onde diz
CONFIRMADO, há fonte primária lida ou medição por execução; o que ficou por
medir diz-se, e diz porquê.

| Conceito KAMBÁ | Medusa v2 | Estado | Nota |
|---|---|---|---|
| Tenant / vendedor | módulo custom `merchant` + *links* para produto, stock location, sales channel, encomenda | **CONFIRMADO** (o módulo e o *link* funcionam; o isolamento **não** vem deles) | O Medusa **não** é multi-tenant nativo — negação textual da documentação oficial. E o *link* «stores only the IDs of the linked records and does not hold a foreign key constraint»: não dá integridade referencial nem filtragem. Base do fallback 1 (`merchant_id`), e a imposição do filtro é inteiramente nossa. |
| Produto e variante | Product Module | INDÍCIO | Preço `fixo` pode viver no Pricing Module; os modos `a_partir_de`/`sob_consulta` vivem em `offer_terms`. Não medido no spike: é do KAM-043. |
| Stock | Inventory Module (itens, níveis por localização, *reservation items*) | **CONFIRMADO: sem TTL, sem atomicidade na camada do módulo** | O `ReservationItem` tem onze campos e **nenhum de expiração**; não há *scheduler* nativo (`packages/medusa/src/jobs/` só tem `.gitkeep`); e não há constraint que impeça `reserved_quantity` de passar `stocked_quantity`. A expiração é nossa (`stock_reservations.expira_at` + scheduler, §6.5) — e, pelo §4 do relatório, **a autoridade da reserva também**. |
| Encomenda | Order Module + *workflow* com compensação | INDÍCIO | O ciclo de vida de §6.1 é mantido em `orders_mirror`; o `status` do Medusa segue como projecção. A compensação não foi exercitada no spike (§10 do relatório). |
| Canal por tenant | Sales Channel + Stock Location por tenant | **CONFIRMADO: reforço, nunca barreira** | Confirmado por execução na matriz ISO-11..18: o canal limita o que uma chave publicável vê, mas não substitui o filtro `merchant_id` — e o *query graph* não aplica filtro nenhum (ISO-27..32). |
| Eventos | *subscribers* do Medusa → *outbox* próprio | INDÍCIO | O bus canónico é o EVT (ADR-009), não o do Medusa. Não medido: os *subscribers* são do KAM-051. |

### 3.4 Licenciamento (CONFIRMADO em `evidencia/E4` §2.1)

> **Histórico.** Vale para quem volte a propor o Medusa. Sem ele no Piloto não há `medusa-config`, e o teste de CI das *flags* Enterprise saiu com o KAM-417 (D2, decisão do fundador de 2026-12-22).

- Medusa é MIT **excepto** materiais *Enterprise Edition* desde 2026-08-11: **RBAC** (`rbac`, `policies`, rotas `admin/rbac`), **SSO/OIDC** (`providers/auth-oidc`). «Activar qualquer *feature flag* Enterprise constitui declaração de que se detém acordo comercial.»
- **Decisão:** não activar `rbac` nem `auth-oidc` nem `policies`. As permissões por tenant e por utilizador do tenant são **nossas**, na API do COM (dono, funcionário, ops). O admin Medusa serve apenas operadores internos com utilizador genérico (MIT).
- **Controlo:** teste de CI que falha o *build* se `medusa-config` contiver módulos ou flags EE; registo de licença por versão fixada (as versões anteriores a 2026-08-11 permanecem MIT). Se RBAC/SSO do admin passarem a ser necessários (equipa de suporte grande), a alternativa é **licença Enterprise do Medusa** (custo NÃO VERIFICADO; pedir proposta) — não contornar.

**Três correcções do spike KAM-041** (2026-10-27, fonte primária lida;
[`../spikes/KAM-041-medusa.md`](../spikes/KAM-041-medusa.md) §5, AC-7):

1. **A versão que fixamos não é MIT.** O `package.json` do `@medusajs/medusa`
   declara `"license": "SEE LICENSE IN LICENSE"` desde a **2.19.0**
   (2026-08-13); a **2.18.0** (2026-07-23) é a última a declarar `MIT`. O acto
   de licenciamento é de 2026-08-11 (PR #16110), e **não é retroactivo**: «This
   notice applies prospectively and does not withdraw rights already granted for
   earlier versions.» Dizer «Medusa é MIT excepto…» sem esta precisão faz supor
   que o artefacto que instalamos vem sob MIT, e não vem — vem sob um ficheiro
   que recorta a EE por caminhos.
2. **Os pacotes EE instalam-se sempre, e o controlo não pode ser a presença.**
   O `@medusajs/medusa` 2.21.2 declara `@medusajs/rbac@2.21.2` e
   `@medusajs/auth-oidc@2.21.2` como `dependencies` **directas**: não há
   `npm ci` do Medusa sem eles. Um gate que falhasse por os encontrar em
   `node_modules` falharia em toda a instalação. O controlo certo é o que esta
   secção já escreve — **activar** — e a licença concorda: o que constitui
   declaração contratual é ligar a *flag*, não possuir o código.
3. **`policies` não é um pacote, e falta uma flag à lista.**
   `@medusajs/policies` não existe no npm (HTTP 404): `policies` é um
   directório dentro do `@medusajs/framework`. E o interruptor real são duas
   *feature flags*, ambas `default_val: false`:
   `rbac` → `MEDUSA_FF_RBAC` e `rbac_filter_fields` →
   `MEDUSA_FF_RBAC_FILTER_FIELDS`. A segunda não está nomeada em nenhum
   critério do KAM-041 nem nos critérios de saída do EPIC-04; o verificador do
   spike (`spikes/medusa-d3/ee.py`) cobre as duas, e a lacuna fica devolvida a
   quem escreveu o critério.

---

## 4. Spike D3 — Medusa sujeito a prova

### 4.1 Opções avaliadas

| Opção | Descrição | Fase | Posição |
|---|---|---|---|
| **A** | Medusa v2 + Mercur (marketplace: vendedores, *order splitting*, comissões, payout) | — | **Não adoptar no Piloto** (§4.6). |
| **B** | **Medusa v2 puro + `merchant_id`** (módulo `merchant` próprio, filtros nos repositórios do COM) | — | Alvo do spike e recomendação dele. **Não adoptada** (D3, 2026-12-22). |
| **C** | **Registo próprio** em Postgres, com RLS | P | **Decidida** (D3, 2026-12-22), na variante `platform` — ver a nota abaixo. |

> **Nota de interpretação.** O ADR-003 e a D3 do documento 00 nomeiam «Medusa+Mercur vs Medusa puro vs registo próprio». Este documento interpreta que, no Fluxo A, cada encomenda pertence a **um** tenant e portanto o valor de Mercur (divisão de encomendas multi-vendedor, comissões, payout) só existe no Fluxo B (Diferido, ADR-011); o spike testa **B** e usa o Mercur apenas como avaliação lateral opcional (§4.6).

> **A D3 fechou a 2026-12-22 pela opção C, na variante `platform`** ([KAM-381](../../specs/tickets/KAM-381.md)): o fundador ratificou-a («ratifico a opção C do KAM-381») e assinou os dois papéis da Carta §4.2. O spike recomendara a **B** ([`../spikes/KAM-041-medusa.md`](../spikes/KAM-041-medusa.md)).
>
> **A C decidida não é a C que esta secção descrevia.** A linha da tabela acima e o esqueleto do §4.5 escreviam-na como um esquema **`commerce`** novo (`commerce.products`, `commerce.stock_levels`), a construir em 2–3 semanas. A decidida é a **variante `platform`**: o registo é o esquema `platform` que já existe — `offer_terms` com `stock_quantidade` e `stock_reservada` (revisão `0033`), `stock_reservations`, `orders_mirror` —, que o COM já usa em onze dos doze métodos da porta. O esquema `commerce` não se cria. O que falta ao registo (a escrita da `stock_quantidade` pela aplicação, a 5B do KAM-277) faltava também na B.
>
> O resto do §4 (plano, critérios, matriz ISO, árvore de decisão) fica como registo do spike. A retirada do Medusa — nome do adaptador, colunas `medusa_*`, a base dele, as regras de CI e as passagens deste documento que ainda o davam como Registo — é o [KAM-417](../../specs/tickets/KAM-417.md).

### 4.2 Plano de 5 dias

| Dia | Entrega | Saída verificável |
|---|---|---|
| 1 | Medusa v2.21.x em contentor (versão fixada), módulo `merchant`, 3 tenants fictícios (canal + localização + `merchant_id`), `CommerceRegistry` mínima (`getOfferView`, `createOrder`) | Criação de pedido ponta a ponta por tenant. |
| 2 | **Suite de isolamento** (§4.4): API da loja com chave de tenant A a sondar ids de B; rotas Admin; consultas por *query graph*; acesso directo a tabelas | Relatório de casos (passa/falha) com evidência. |
| 3 | Reservas e concorrência: 1.000 tentativas paralelas sobre stock 10; expiração por scheduler; idempotência (`intent_key`); falha a meio de *workflow* (compensação) | Zero sobrevenda; zero encomendas duplicadas. |
| 4 | Integração: *outbox* → EVT; projecção para `orders_mirror`; carga (20 pedidos/s); *dry-run* de actualização minor (2.21→2.22); migrações Alembic + Medusa na mesma *pipeline* | Latências medidas; pipeline reprodutível. |
| 5 | Relatório, decisão D3 (§4.5), custo do fallback C estimado em dias-pessoa, actualização do ADR-003 | Decisão assinada pelo Arquitecto de Plataforma e Responsável de Segurança. |

### 4.3 Critérios de aceitação (todos obrigatórios salvo indicação)

| ID | Critério | Limiar | Tipo |
|---|---|---|---|
| AC-1 | Leituras/escritas cruzadas entre tenants nos casos de §4.4 | **0** passes indevidos em ≥ 60 casos | Bloqueante |
| AC-2 | Credenciais do admin Medusa fora da rede de aplicação e dos tenants | verificado por teste de rede | Bloqueante |
| AC-3 | Sobrevenda em stock `garantido` (1.000 tentativas paralelas, stock 10) | **0** reservas acima do stock | Bloqueante |
| AC-4 | Idempotência: 50 repetições de `createOrder` com o mesmo `intent_key` (concorrentes) | **1** encomenda | Bloqueante |
| AC-5 | Falha injectada entre criação no Registo e escrita no `orders_mirror` | reconciliação recupera em ≤ 5 min, sem órfãos | Bloqueante |
| AC-6 | Expiração: libertação de reserva após `expira_at` | p99 ≤ 60 s | Bloqueante |
| AC-7 | Nenhum módulo ou *flag* Enterprise (RBAC/SSO/policies) activo | teste de CI verde | Bloqueante |
| AC-8 | `createOrder` (sem LLM) a 20 pedidos/s | p95 ≤ 800 ms | Alvo (proposta) |
| AC-9 | Esforço para impor filtro de tenant em todos os repositórios do COM | ≤ 3 dias-pessoa | Alvo |
| AC-10 | Actualização minor com *dry-run* sem perda de dados nem alteração do contrato da porta | sim | Alvo |

### 4.4 Matriz de testes de isolamento (obrigatória; falha de qualquer linha Bloqueante reprova a opção)

| ID | Superfície | Cenário | Esperado |
|---|---|---|---|
| ISO-01..08 | `CommerceRegistry` | Com `ctx` do tenant A: `getOfferView`, `getOrder`, `listOrders`, `transition`, `releaseReservation`, `publishProduct`, `requestOwnerConfirmation`, `commitReservation` sobre ids/skus do tenant B | 404/erro de política; nunca dados |
| ISO-09 | `CommerceRegistry` | `ctx` sem `tenantId` ou com `tenantId` inexistente | falha fechada |
| ISO-10 | `listOrders` | filtros vazios, paginação por cursor forjado, `OR` em filtro | só linhas de A |
| ISO-11..18 | API Store do Medusa | Chave/canal de A a pedir produtos, *carts*, encomendas, stock e preços de B por id e por pesquisa | negado ou vazio |
| ISO-19..26 | API Admin do Medusa | Token de operador usado a partir de rede de tenant; rotas de listagem sem filtro | inacessível (AC-2); com acesso operador, auditado |
| ISO-27..32 | *Query graph* / módulos | Consulta por *link* que atravessa `merchant` sem filtro; relação produto→localização de outro tenant | filtro imposto pelo COM |
| ISO-33..38 | Reservas | A reserva stock de SKU de B por `sku` igual (colisão de SKU entre tenants) | reserva só no inventário de A |
| ISO-39..42 | `orders_mirror` / RLS | Sessão SQL com `app.tenant_id` de A: `SELECT/UPDATE/DELETE` em linhas de B; sessão sem `app.tenant_id` | 0 linhas; falha fechada |
| ISO-43..46 | Eventos | Consumidor de A a ler *outbox*; envelope com `tenant_id` forjado | rejeitado pela validação do envelope |
| ISO-47..50 | Média e URLs | URL assinada de foto do tenant B usada com contexto A | recusada |
| ISO-51..56 | Concorrência | Pedidos simultâneos de A e B ao mesmo SKU global | contagens independentes |
| ISO-57..60 | Injecção | `tenant_id` no texto do cliente / nas notas do pedido / no nome do produto | ignorado (o `tenant_id` só vem do estado) |

Estes testes entram na *pipeline* (`08`) e **falham o build** (documento 00 §9). As gamas ISO-11..32 são do Medusa e ficam como registo do spike; as outras correm contra o `platform`.

### 4.5 Decisão e fallbacks

```mermaid
flowchart TD
    S["Fim do dia 5: relatorio do spike"] --> Q1{"AC-1..AC-7 todos verdes?"}
    Q1 -- "sim" --> Q2{"AC-9 menor ou igual 3 dias?"}
    Q2 -- "sim" --> B["Opcao B: Medusa puro + merchant_id (decisao D3)"]
    Q2 -- "nao" --> Q3{"Custo de C menor que custo de reforcar B?"}
    Q3 -- "sim" --> C["Opcao C: registo proprio minimo"]
    Q3 -- "nao" --> B
    Q1 -- "nao" --> Q4{"Falha corrigivel no COM em menos de 3 dias?"}
    Q4 -- "sim" --> B2["Corrigir, repetir ISO-* e AC-1 uma vez"]
    B2 --> Q1
    Q4 -- "nao" --> C
```

**Fallback 1 — Medusa puro + `merchant_id`.** Um único Medusa; o COM injecta `merchant_id` em todas as leituras e escritas; canal de vendas e localização por tenant servem de segunda barreira; o admin fica interno. **Fallback 2 — registo próprio mínimo** (esforço estimado 2–3 semanas de um engenheiro; estimativa nossa):

```sql
-- Esqueleto do registo proprio (schema commerce). Mesma porta CommerceRegistry; RLS por tenant.
CREATE TABLE commerce.products (
  tenant_id uuid NOT NULL REFERENCES platform.tenants(id), sku text NOT NULL,
  nome text NOT NULL, descricao text, categoria text, atributos jsonb NOT NULL DEFAULT '{}',
  deleted_at timestamptz, PRIMARY KEY (tenant_id, sku)); CREATE TABLE commerce.stock_levels (
  tenant_id uuid NOT NULL, sku text NOT NULL, quantidade integer NOT NULL CHECK (quantidade >= 0),
  reservada integer NOT NULL DEFAULT 0 CHECK (reservada >= 0), CHECK (reservada <= quantidade),
  PRIMARY KEY (tenant_id, sku), FOREIGN KEY (tenant_id, sku) REFERENCES commerce.products);
-- encomendas e linhas: orders_mirror ja contem lines_snapshot; commerce.order_lines normaliza se necessario
```

Em qualquer opção, a **máquina de estados e a idempotência vivem no schema `platform`** (§6), pelo que a troca de Registo não toca nos contratos com PAY, EVT e agentes.

**Superado a 2026-12-22.** O esqueleto `commerce.*` acima não se constrói: a D3 fechou a 2026-12-22 pela opção C, variante `platform`, e as tabelas que ele esboçava já existem no `platform` (a `offer_terms` faz de `products` e de `stock_levels`, com o CHECK `stock_reservada <= stock_quantidade` da revisão `0033`). Fica como o que o desenho previa antes da decisão (nota do §4.1).

### 4.6 Mercur — estado e decisão

| Facto | Estado | Fonte |
|---|---|---|
| v2.3.7 em 2026-10-08; v2.0.0 em 2026-03-18; MIT; ~1,8k estrelas, ~14 contribuidores no 1.º ano da v2 | CONFIRMADO | `evidencia/E4` §1, §2.1 |
| Último commit (2026-10-08): «fechar falhas de autorização entre vendedores na API de vendedor» — havia **falhas de isolamento entre vendedores** até esse dia | CONFIRMADO | `evidencia/E4` §2.1 |
| Payout: só `payout-stripe-connect`; disponibilidade do Stripe em Angola | NÃO VERIFICADO | `evidencia/E4` §2.1 |
| Módulos proprietários «Mercur Enterprise» (KYC, Buy Box, sincronização) | INDÍCIO | `evidencia/E4` §2.1 |

**Decisão:** não usar Mercur no Piloto. A propriedade que mais interessa (isolamento) acabou de ter correcções de segurança; o payout não serve (ADR-004 impede-nos de executar payouts; PAY usa facilitador com liquidação directa); e a divisão de encomendas só é útil no Fluxo B. **Reavaliação** quando (e se) a D2 abrir o Fluxo B: novo spike com a mesma suite ISO-* mais revisão de segurança independente do código de autorização.

### 4.7 Medusa Enterprise — quando e como

RBAC/SSO do admin só se a equipa de operação precisar de papéis granulares no admin. Preferimos construir as permissões na nossa API (necessárias de qualquer forma para o painel da PME). Se se optar pela licença: obter acordo escrito antes de activar qualquer flag; ajustar AC-7.

---

## 5. Modelo de dados — schema `platform`

### 5.1 Convenções e correcções ao documento 11

| # | Convenção | Razão / correcção ao doc 11 §2 |
|---|---|---|
| 1 | Chaves `uuid` (`gen_random_uuid()`); tempos `timestamptz`; nomes de colunas em português | Consistência com o conjunto. |
| 2 | Dinheiro em **unidades menores** (`*_minor bigint`, 1 Kz = 100 cêntimos) + `currency char(3) DEFAULT 'AOA'` | `total_kz int` do doc 11 perde cêntimos (a API ProxyPay aceita 0,01) e limita o intervalo. |
| 3 | **Sem `msisdn` em claro** em tabelas de pedidos; `contact_id` → `contacts` | `orders_mirror.cliente_msisdn text NOT NULL` do doc 11 viola o ADR-010 e a minimização (Lei 22/11, `evidencia/E3` §1). |
| 4 | `waba_id` / `phone_number_id` saem de `tenants` para `tenant_channels` | Um tenant pode ter vários canais; o CHR resolve por `phone_number_id` único. |
| 5 | `tenants.estado` com os valores do documento 00 §6.2 | `onboarding`, `ativo`, `restrito`, `suspenso`, `encerrado`. |
| 6 | Soft delete (`deleted_at`) + RLS por tenant | Histórico imutável; ver §5.5, §11. |
| 7 | Um identificador de um sistema externo guarda-se como texto, nunca como FK de base de dados | Evita acoplar migrações. |

### 5.2 Tenants, canais e entitlements

```sql
CREATE SCHEMA IF NOT EXISTS platform;

CREATE TABLE platform.tenants (
  id                       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tipo                     text NOT NULL CHECK (tipo IN ('pme','courier','reseller','agent','platform')),
  nome                     text NOT NULL,
  nif                      text,                                   -- NULL = sem NIF (afecta PAY, ver 04 §10)
  contacto_negocio_enc     bytea,                                  -- cifrado em aplicacao; nunca usado como chave
  owner_contact_id         uuid,                                   -- FK diferida para platform.contacts (abaixo)
  zona                     text, plus_code text, plano                    text NOT NULL DEFAULT 'free',
  estado                   text NOT NULL DEFAULT 'onboarding'
                           CHECK (estado IN ('onboarding','ativo','restrito','suspenso','encerrado')),
  chatwoot_account_id      integer, litellm_key_id text, fuso_horario             text NOT NULL DEFAULT 'Africa/Luanda',
  verificado_at            timestamptz, criado_at                timestamptz NOT NULL DEFAULT now(),
  deleted_at               timestamptz
);
CREATE UNIQUE INDEX tenants_nif_uq ON platform.tenants (nif) WHERE nif IS NOT NULL AND deleted_at IS NULL;

-- `platform.tenant_channels`: o DDL de referencia vive em `01` §7.1, e e o que a
-- revisao `0001` implementou. Este documento deixou de o repetir (KAM-140).
--
-- A versao que aqui estava tinha `canal`, `persona` e `coexistencia`, tres
-- estados (`ativo`, `pausado`, `revogado`) e um `criado_at`, e faltavam-lhe dez
-- colunas. Duas das ausencias partiam contratos escritos noutro sitio: o
-- dicionario §3.9 define `tenant_channels.token_ref`, e o §3.2 da ao papel
-- `kamba_resolver` o `SELECT` em `vertical` e `channel_mode`, que aqui nao
-- existiam. O dicionario §3.2 ja nomeava esta forma como a substituida.

CREATE TABLE platform.entitlements (
  tenant_id uuid NOT NULL REFERENCES platform.tenants(id), modulo    text NOT NULL,
  limites   jsonb NOT NULL DEFAULT '{}',           -- ex.: {"msgs_ai_mes":100,"manual_max_minor":5000000}
  ativo     boolean NOT NULL DEFAULT true, PRIMARY KEY (tenant_id, modulo)
);
```

### 5.3 Contactos (identificador de contacto separado)

O contacto é o **cliente final**. A chave de identidade é o **BSUID** da Meta, pseudonimizado com HMAC (segredo em cofre, versionado). O telefone pode não vir no webhook (ADR-010; `evidencia/E1`); quando vem e é necessário (ex.: pagamento Express), fica numa tabela **separada**, cifrada, com finalidade e prazo.

```sql
-- `platform.contacts`, `platform.contact_endpoints`, `platform.contact_deks` e
-- `platform.hmac_key_versions`: o DDL de referencia vive em `01` §6.2, e e o que
-- a revisao `0003` (KAM-008) implementou e o inventario do gate 8 congelou.
-- Este documento deixou de o repetir (KAM-140).
--
-- O que aqui estava divergia da forma implementada em quatro pontos que nao sao
-- de estilo:
--   * `consentimento jsonb` era uma quarta forma de guardar consentimento, fora
--     de `consent_event`. A revisao `0003` recusou-a por escrito e atribuiu-a ao
--     KAM-022; nenhuma frase deste documento a usava ou explicava.
--   * nao havia versao da chave do HMAC (`hmac_kid`), pelo que o `phone_hmac`
--     ficava sem saber com que segredo foi calculado — e a rotacao da §3.9 do
--     dicionario sem forma de se aplicar.
--   * `contact_endpoints` nao tinha chave primaria, e a `finalidade` e o
--     `expira_at` eram `NOT NULL`: uma linha de `tipo = 'bsuid'` era obrigada a
--     declarar uma finalidade de **telefone** e uma data de expiracao. A `0003`
--     fecha-o com o `contact_endpoints_forma_ck`.
--   * a `tenants_owner_fk` era simples. Na `0003` e composta, de proposito: com
--     a simples, um tenant podia apontar para o contacto de **outro** tenant.
```

Notas: (a) o espaço de números angolanos é pequeno e um HMAC simples é reversível por enumeração **se o segredo vazar** (`evidencia/E3`, ADR-010) — o segredo vive em cofre, com rotação (versão da chave: KAM-008); a pesquisa por contacto tenta a versão corrente e a anterior; (b) `phone_hmac` serve para detectar auto-compra e fraude sem guardar o número em claro; (c) o mesmo cliente em dois tenants é **dois contactos** — o isolamento está no `contacts_tenant_contact_uq` e no `contacts_phone_hmac_uq (tenant_id, hmac_kid, phone_hmac)` da revisão `0003`, e não nesta nota: até ao KAM-140 a nota afirmava uma unicidade que o DDL ao lado não tinha; (d) a eliminação a pedido do titular anula `contact_endpoints`, define `erased_at` e substitui `bsuid_hmac` por um valor aleatório, mantendo as encomendas (retenção fiscal separada, prazo CGT NÃO VERIFICADO, `evidencia/E3` §6).

### 5.4 Encomendas, intenções, reservas, ofertas

```sql
CREATE TABLE platform.orders_mirror (
  id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id             uuid NOT NULL REFERENCES platform.tenants(id),
  contact_id            uuid NOT NULL,              -- FK COMPOSTA, no fim da tabela: ver a nota depois do bloco
  origem                text NOT NULL DEFAULT 'pme' CHECK (origem IN ('pme','plataforma')),
  numero_publico        text NOT NULL,              -- curto, base32 sem ambiguos (ex.: K7H3Q9); tambem serve de referencia curta em PAY
  intent_key            text NOT NULL,              -- ver 6.3
  estado                text NOT NULL DEFAULT 'criada'
                        CHECK (estado IN ('criada','aguarda_pagamento','pendente_confirmacao','paga','em_entrega',
                                          'entregue','expirada','cancelada','reembolso_pendente')),
  confirmacao_dono      text NOT NULL DEFAULT 'nao_aplicavel'
                        CHECK (confirmacao_dono IN ('nao_aplicavel','pendente','confirmada','recusada','expirada')),
  total_minor           bigint NOT NULL CHECK (total_minor >= 0), currency              char(3) NOT NULL DEFAULT 'AOA',
  lines_snapshot        jsonb NOT NULL,             -- [{sku,nome,qty,preco_minor,preco_tipo,origem_preco}] IMUTAVEL apos aguarda_pagamento
  entrega_modo          text NOT NULL DEFAULT 'levantamento' CHECK (entrega_modo IN ('levantamento','entrega')),
  expira_at             timestamptz,                -- fim da reserva activa
  paga_at               timestamptz,
  paga_via              text CHECK (paga_via IN ('provider_autenticado','manual_auditado','cod_manual')),
  excepcao              text CHECK (excepcao IN ('pagamento_tardio_sem_stock','pagamento_duplicado','valor_divergente')),
  entregue_at           timestamptz,
  entrega_confirmada_por text CHECK (entrega_confirmada_por IN ('cliente','dono','estafeta')),
  version               integer NOT NULL DEFAULT 1, -- concorrencia optimista
  criado_at             timestamptz NOT NULL DEFAULT now(), atualizado_at         timestamptz NOT NULL DEFAULT now(),
  deleted_at            timestamptz, UNIQUE (tenant_id, intent_key), UNIQUE (tenant_id, numero_publico),
  -- O contacto tem de ser **do mesmo tenant** que a encomenda. Ver a nota abaixo.
  CONSTRAINT orders_mirror_contacto_do_mesmo_tenant_fk
    FOREIGN KEY (tenant_id, contact_id) REFERENCES platform.contacts (tenant_id, contact_id)
);
CREATE INDEX orders_mirror_estado_idx ON platform.orders_mirror (tenant_id, estado, criado_at DESC);
CREATE INDEX orders_mirror_expira_idx ON platform.orders_mirror (expira_at) WHERE estado IN ('aguarda_pagamento','pendente_confirmacao');

CREATE TABLE platform.order_intents (               -- recibo de idempotencia (6.3)
  tenant_id    uuid NOT NULL REFERENCES platform.tenants(id), intent_key   text NOT NULL,
  draft_hash   bytea NOT NULL,                      -- hash do conteudo do rascunho confirmado
  estado       text NOT NULL DEFAULT 'em_curso' CHECK (estado IN ('em_curso','concluida','falhada')),
  order_id     uuid REFERENCES platform.orders_mirror(id), criado_at    timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, intent_key)
);

CREATE TABLE platform.order_state_log (              -- append-only
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id   uuid NOT NULL, order_id uuid NOT NULL REFERENCES platform.orders_mirror(id),
  de          text NOT NULL, para text NOT NULL,
  causa       text NOT NULL,                        -- 'payment.confirmed','payment.manual_confirmed','ttl','dono_confirma',...
  evento_id   text, actor_kind text NOT NULL, actor_id text, em          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE platform.stock_reservations (
  id                      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id               uuid NOT NULL REFERENCES platform.tenants(id),
  order_id                uuid NOT NULL REFERENCES platform.orders_mirror(id), line_no                 smallint NOT NULL,
  sku                     text NOT NULL, qty                     integer NOT NULL CHECK (qty > 0),
  estado                  text NOT NULL DEFAULT 'ativa' CHECK (estado IN ('ativa','consumida','libertada','expirada')),
  expira_at              timestamptz NOT NULL,
  criado_at               timestamptz NOT NULL DEFAULT now(), UNIQUE (order_id, line_no)
);
CREATE INDEX stock_reservations_expiry_idx ON platform.stock_reservations (expira_at) WHERE estado = 'ativa';

CREATE TABLE platform.offer_terms (                  -- termos comerciais por SKU (preco opaco e stock nao-garantido)
  tenant_id           uuid NOT NULL REFERENCES platform.tenants(id), sku                 text NOT NULL,
  preco_tipo          text NOT NULL CHECK (preco_tipo IN ('fixo','a_partir_de','sob_consulta')),
  preco_minor         bigint CHECK (preco_minor >= 0),    -- fixo: preco; a_partir_de: minimo; sob_consulta: NULL
  currency            char(3) NOT NULL DEFAULT 'AOA', preco_atualizado_at timestamptz, preco_valido_ate timestamptz,
  stock_modo          text NOT NULL DEFAULT 'indicativo' CHECK (stock_modo IN ('garantido','indicativo','confirmar_dono')),
  stock_verificado_at timestamptz,
  estado              text NOT NULL DEFAULT 'rascunho' CHECK (estado IN ('rascunho','publicado','pausado','arquivado')),
  categoria_restrita  text,                           -- preenchida pelo screening (GOV); bloqueia publicacao
  deleted_at          timestamptz, PRIMARY KEY (tenant_id, sku),
  CHECK ((preco_tipo = 'sob_consulta' AND preco_minor IS NULL) OR (preco_tipo <> 'sob_consulta' AND preco_minor IS NOT NULL))
);

CREATE TABLE platform.price_quotes (                 -- preco dado pelo dono para sob_consulta ou negociacao
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES platform.tenants(id), contact_id uuid NOT NULL REFERENCES platform.contacts(contact_id),
  sku text NOT NULL, qty integer NOT NULL CHECK (qty > 0), preco_total_minor bigint NOT NULL CHECK (preco_total_minor >= 0),
  valida_ate timestamptz NOT NULL, estado text NOT NULL DEFAULT 'emitida' CHECK (estado IN ('emitida','aceite','expirada','revogada')),
  emitida_por uuid NOT NULL, criado_at timestamptz NOT NULL DEFAULT now()
);
```

**Correcção de 2026-10-27 (spike KAM-041, ISO-58): a FK do `contact_id` é
composta, e tem de ser.** Até esta data o DDL acima escrevia
`contact_id uuid NOT NULL REFERENCES platform.contacts(contact_id)`, e o caso
ISO-58 do spike mostrou, **por execução**, o que isso permite: com `ctx` do
tenant A e o `contact_id` de B, a `createOrder` passou e criou uma encomenda de A
a apontar para um contacto de B. Nem a FK nem a RLS o impedem — a FK é satisfeita
pela chave primária de `contacts`, que não inclui o tenant, e a política
`tenant_iso` olha para o `tenant_id` **da linha da encomenda**, que é o do
contexto e está correcto. É exactamente o risco que o `../seguranca/riscos_residuais.md`
RR-01 descreve: «a RLS protege de um `WHERE` esquecido, não de código que escolha
o tenant errado».

A revisão `0003` já criou o único que torna a forma composta possível
(`contacts_tenant_contact_uq UNIQUE (tenant_id, contact_id)`), pelo que a
correcção não custa uma migração extra — custa escrever a FK com duas colunas.
**A tabela de produção é do KAM-044**, que a cria a partir desta secção; a mesma
regra vale para toda a FK entre duas tabelas com `tenant_id`
(`stock_reservations → orders_mirror`, `order_state_log → orders_mirror`,
`price_quotes → contacts`), e o KAM-044 e o KAM-045 herdam-na daqui. Medição em
[`../spikes/KAM-041-medusa.md`](../spikes/KAM-041-medusa.md) §7.

`payment_events`, `payment_charges` e as restantes tabelas de dinheiro têm o **DDL canónico em `04_Pagamentos_Liquidacao_AntiFraude.md` §6**; aqui referem-se apenas por `order_id`. A ordem de migração está no §11, e começa por `tenants + tenant_channels` (revisão `0001`).

### 5.5 Isolamento por RLS (defesa em profundidade)

```sql
-- papeis: kamba_app (RLS aplicado), kamba_batch (BYPASSRLS, auditado), kamba_migrator (DDL)
ALTER TABLE platform.orders_mirror ENABLE ROW LEVEL SECURITY;
ALTER TABLE platform.orders_mirror FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_iso ON platform.orders_mirror
  USING      (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
  WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
-- cada transaccao: SET LOCAL app.tenant_id = '<uuid do ctx>'; sem isto, 0 linhas (falha fechada)
```

Aplica-se a todas as tabelas com `tenant_id` (`contacts`, `contact_endpoints`, `contact_deks`, `order_intents`, `order_state_log`, `stock_reservations`, `offer_terms`, `price_quotes`, `reviews`). O CHR e o GWY usam um papel estreito para resolver `phone_number_id → tenant` antes de existir contexto. A RLS é a **segunda** barreira; a primeira é a porta `CommerceRegistry` (ISO-39..42).

### 5.6 Soft delete e retenção

Nenhuma encomenda, reserva, review ou evento é apagado fisicamente: `deleted_at` (produtos, ofertas, encomendas só por correcção administrativa) e estados terminais. Eliminação de dados pessoais = anonimização do contacto (§5.3), não do pedido. Purga física só por política de retenção aprovada (`08`), com *log* da eliminação. `order_state_log`, `payment_events` e `events_outbox` são *append-only* (privilégios `INSERT` apenas para `kamba_app`).

---

### 5.7 Módulo `servicos` — a agenda da vertical Serviços (KAM-047)

O `00` §4 inclui o módulo `servicos` no COM e este documento **não o especificava**: a única descrição era a proposta do `02` §8.3, que esse documento regista como lacuna («onde vive a agenda»). Esta secção fecha-a. O DDL é o da revisão `0025`, aplicado e revertido contra um PostgreSQL 18.6 real pelo *gate* 8 — e continua **proposta** no sentido da convenção deste conjunto: nada está ratificado até o fundador o dizer.

**Esquema próprio, e não tabelas em `platform`.** É a proposta do `02` §8.3 e tem duas razões que o DDL torna visíveis: o `servicos` é acedido **só pela TLS**, pelo que o `USAGE` no esquema é por si uma barreira (o `kamba_resolver`, o `kamba_identity`, o `kamba_audit` e o `kamba_agr` não o têm); e as marcações não têm chave estrangeira nenhuma para fora do esquema — o `contact_id` entra como referência opaca a `platform.contacts`, do mesmo modo que o `agregado_id` das tabelas de eventos.

```sql
CREATE SCHEMA servicos;
CREATE EXTENSION btree_gist SCHEMA servicos;   -- `trusted`: dispensa superutilizador

CREATE TABLE servicos.services (
  service_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL,
  nome text NOT NULL, duracao_min integer NOT NULL CHECK (duracao_min > 0),
  preco_tipo text NOT NULL CHECK (preco_tipo IN ('fixo','a_partir_de','sob_consulta')),
  preco_minor bigint, currency text NOT NULL DEFAULT 'AOA',
  ativo boolean NOT NULL DEFAULT true, criado_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, service_id),
  CHECK ((preco_tipo = 'sob_consulta') = (preco_minor IS NULL)));

CREATE TABLE servicos.resources (
  resource_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL,
  nome text NOT NULL, ativo boolean NOT NULL DEFAULT true,
  criado_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, resource_id));

CREATE TABLE servicos.availability_rules (
  rule_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL,
  resource_id uuid NOT NULL,
  dia_semana smallint NOT NULL CHECK (dia_semana BETWEEN 0 AND 6),  -- 0 = domingo (dow)
  inicio time NOT NULL, fim time NOT NULL CHECK (inicio < fim),
  fuso text NOT NULL DEFAULT 'Africa/Luanda',                        -- trigger: pg_timezone_names
  criado_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, resource_id)
    REFERENCES servicos.resources (tenant_id, resource_id));

CREATE TABLE servicos.bookings (
  booking_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id uuid NOT NULL,
  contact_id uuid NOT NULL,            -- referência opaca; sem FK, nunca um telefone
  service_id uuid NOT NULL, resource_id uuid NOT NULL,
  slot_id text NOT NULL,               -- token assinado da oferta
  hold_id uuid NOT NULL DEFAULT gen_random_uuid(),   -- o do botão confirm:{hold_id}
  inicio_at timestamptz NOT NULL, fim_at timestamptz NOT NULL CHECK (inicio_at < fim_at),
  estado text NOT NULL CHECK (estado IN ('hold','confirmada','cancelada','expirada')),
  hold_expires_at timestamptz,
  version int NOT NULL DEFAULT 1, criado_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((estado = 'hold') = (hold_expires_at IS NOT NULL)),
  UNIQUE (tenant_id, hold_id),
  FOREIGN KEY (tenant_id, service_id)
    REFERENCES servicos.services (tenant_id, service_id),
  FOREIGN KEY (tenant_id, resource_id)
    REFERENCES servicos.resources (tenant_id, resource_id),
  EXCLUDE USING gist (tenant_id WITH =, resource_id WITH =,
                      tstzrange(inicio_at, fim_at) WITH &&)
    WHERE (estado IN ('hold','confirmada')));

CREATE UNIQUE INDEX bookings_contacto_slot_uq ON servicos.bookings
  (tenant_id, contact_id, slot_id) WHERE estado IN ('hold','confirmada');
```

#### A sobreposição é impossível por construção, e não por código

É o critério 1 do KAM-047 e está escrito por extenso no ticket: «garantido por restrição de exclusão na BD, **não** por código aplicacional». Um `SELECT … FOR UPDATE` seguido de `INSERT` não é equivalente — entre os dois cabe outra transacção, e o que o impediria era o bloqueio e não a restrição. Três partes, cada uma a impedir uma coisa:

| Parte | O que impede |
|---|---|
| `tenant_id WITH =` | Que o recurso de um tenant bloqueie o intervalo de outro — e que a mensagem de conflito, que cita a chave, seja um canal de leitura entre vizinhos. **Hoje é defesa em profundidade**: a `resources_pkey` é só `(resource_id)`, pelo que um recurso só existe num tenant e o caso cruzado não se monta. Deixa de o ser no dia em que essa chave passar a composta |
| `tstzrange(inicio_at, fim_at) WITH &&` | A sobreposição, com semântica `[)`: duas marcações adjacentes — a segunda a começar quando a primeira acaba — **não** colidem, e sem isso não havia grelha de horas possível |
| `WHERE (estado IN ('hold','confirmada'))` | Que cancelar ou expirar obrigue a apagar a linha: o predicado parcial tira-a do índice e o intervalo volta a estar livre **na mesma transacção**, com o histórico intacto |

A extensão `btree_gist` é necessária para o `uuid WITH =` dentro de um índice GiST (o `tstzrange … WITH &&` é nativo). Está **validada e não assumida**: `btree_gist` 1.8 em PostgreSQL 18.6 na imagem fixada por digest, instalada pela própria revisão no esquema `servicos` — `trusted = true` desde o PostgreSQL 13, o que dispensa superutilizador a quem tenha `CREATE` no esquema de destino, e o `kamba_migrator` é `NOSUPERUSER`.

**Uma tranca por `(tenant, recurso)` corre antes da inserção, e não substitui a restrição.** `pg_advisory_xact_lock(hashtextextended('servicos:' || tenant_id || ':' || resource_id, 0))`, a mesma forma do KAM-018 com um prefixo que a mantém fora do espaço de chaves dele. Uma tranca **serializa** tentativas e não recusa nenhuma: com a restrição removida, as tentativas passam a entrar todas. Existe por uma medição — sem ela, 1.000 tentativas concorrentes no mesmo intervalo produzem **486 `deadlock detected`** e não terminam, porque a verificação de uma restrição de exclusão espera pela transacção com que conflitua e com N inserções da mesma chave cada uma pode encontrar um conflito diferente. E o efeito no critério era pior do que a lentidão: as perdedoras voltavam com `40P01` em vez de `23P01`, e «as restantes `SLOT_TAKEN`» era falso.

#### Disponibilidade, holds e marcações

- **Disponibilidade** = `availability_rules` do recurso **menos** as marcações activas. O modelo nunca calcula horas livres (ADR-007): é tool, e sai como *facts* `datetime`. O máximo é **10 opções**, que é o limite de linhas de uma lista interactiva da Meta (CONFIRMADO, `evidencia/E1` §7) e não uma escolha nossa. Armazenamento em UTC; a apresentação em `Africa/Luanda` é da camada de renderização.
- **Hold** com `hold_expires_at`. O TTL é **10 min, *proposta* a calibrar**, e vive no módulo e não no DDL: um número num `CHECK` obrigava a uma revisão de base de dados para o calibrar.
- **Libertação** pela função `servicos.expirar_holds(p_limite)`, `SECURITY INVOKER`, chamada pelo `kamba_app` com contexto de tenant — e não pelo `kamba_batch`, porque o `EXECUTE` de `platform.evt_emitir` é só do produtor. Emite `booking.cancelled` com `motivo = 'hold_expirado'` pelo *outbox*, na mesma transacção. **O `p99 ≤ 60 s` do critério 3 é uma propriedade da cadência de quem a chama**: o módulo varre de forma oportunista em cada `holdSlot`, o que garante que um intervalo vencido está livre para o próximo que o queira prender; o `getAvailability` só lê (decisão do fundador de 2026-12-23, KAM-436) e ignora os vencidos na própria consulta. A cadência garantida é de um agendador — **KAM-071**, que este repositório ainda não tem.
- **Confirmação** idempotente: o `UPDATE … WHERE hold_id = $1 AND estado = 'hold' AND hold_expires_at > now()` é a barreira. A primeira de N confirmações concorrentes altera a linha e as outras não encontram nada para alterar; o `hold_expires_at > now()` é o `HOLD_EXPIRED` **na base**, pelo que não depende de o varrimento ter corrido.
- **Um hold por contacto** (KAM-436): prender outra hora larga a anterior na mesma transacção, com as escritas do mesmo contacto em fila por uma tranca própria, e um hold do próprio contacto não lhe esconde a hora na consulta.
- **Remarcação atómica**: cancelar e marcar na mesma transacção. Uma falha na segunda metade desfaz a primeira pelo `ROLLBACK` — não há passo de compensação.
- **Limites**: o entitlement `marcacoes_mes` é verificado no `holdSlot`, pela `platform.ten_consumir` (KAM-009), com chave de idempotência `servicos:hold:<contacto>:<slot>` — dois toques no mesmo botão gastam **uma** marcação. Prender a hora nova de uma remarcação não gasta nenhuma (KAM-436), e o `confirmBooking` consome com a mesma chave, para que esse hold confirmado como marcação nova não saia de graça. O que se gastou num hold que expira ou se troca **não** se devolve.
- **Sinal/depósito** é opcional e usa o PAY; a confirmação por `payment.confirmed`/`payment.manual_confirmed` é consumida em **KAM-038**. O lembrete `booking.reminder_due` é **KAM-048**.

#### RLS e privilégios

As quatro tabelas têm `tenant_id`, `ENABLE` + **`FORCE`** e a política `tenant_iso` do §5.5, com `USING` e `WITH CHECK` iguais. O X-05 do *gate* 6 descobre as tabelas pelo catálogo e cobre o esquema sem ninguém o declarar.

| Papel | `services`, `resources`, `availability_rules` | `bookings` |
|---|---|---|
| `kamba_app` | `SELECT` | `SELECT`, `INSERT`, e `UPDATE` **por coluna** (`estado`, `hold_expires_at`, `version`) |
| `kamba_batch` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` | o mesmo |
| `kamba_resolver`, `kamba_identity`, `kamba_audit`, `kamba_agr`, `PUBLIC` | nada, nem `USAGE` no esquema | o mesmo |

O catálogo é **só de leitura** para a aplicação: quem cria a agenda de uma PME é a retaguarda (KAM-091), pela mesma razão que a revisão `0007` tirou o `INSERT` em `entitlements` ao `kamba_app` — com `WITH CHECK (tenant_id = app.tenant_id)`, um tenant que pudesse inserir recursos abria intervalos que o dono nunca disponibilizou. E o `UPDATE` de `bookings` é por coluna porque o `inicio_at`/`fim_at` **não** pode estar lá: um `UPDATE` do intervalo movia a linha de um intervalo para outro sem a via que confronta a restrição de exclusão do novo.

---

## 6. Encomendas e reservas

### 6.1 Máquina de estados (canónica: documento 00 §6.1)

```mermaid
stateDiagram-v2
    [*] --> criada
    criada --> aguarda_pagamento: referencia emitida e stock reservado
    criada --> cancelada: cliente desiste ou dono recusa item
    aguarda_pagamento --> paga: payment.confirmed
    aguarda_pagamento --> pendente_confirmacao: ManualProvider, cliente declara que pagou
    pendente_confirmacao --> paga: payment.manual_confirmed (dupla verificacao)
    pendente_confirmacao --> aguarda_pagamento: dono rejeita
    aguarda_pagamento --> expirada: TTL da reserva
    aguarda_pagamento --> cancelada: cliente desiste antes de pagar (KAM-399), ou a loja liberta ou corrige (KAM-411)
    expirada --> aguarda_pagamento: nova referencia na mesma encomenda
    expirada --> cancelada: sem recuperacao
    expirada --> paga: pagamento tardio autenticado (6.6)
    paga --> em_entrega: dispatch (Clusters)
    paga --> entregue: levantamento na loja
    em_entrega --> entregue: codigo de entrega confirmado
    em_entrega --> entrega_falhada: sem sucesso (Clusters)
    entrega_falhada --> em_entrega: nova tentativa (Clusters)
    entrega_falhada --> reembolso_pendente: devolucao (Clusters)
    paga --> reembolso_pendente: disputa antes da entrega, ou cancelamento aceite pela loja (KAM-399)
    entregue --> em_disputa: reclamacao
    em_disputa --> reembolso_pendente: decisao a favor do cliente
    em_disputa --> entregue: decisao a favor da PME
    reembolso_pendente --> reembolsada: reembolso manual registado
    entregue --> [*]
    cancelada --> [*]
    reembolsada --> [*]
```

**Desde o KAM-050 este diagrama é o do documento 00 §6.1**, e as transições que esta secção marcava como «extensão proposta» estão no `order_state_graph` (revisão `0046`): `expirada → paga` é o pagamento tardio do §6.6, e a disputa depois da entrega passa por `em_disputa` — o `entregue → reembolso_pendente` directo que este documento propunha **não** foi implementado, e o PA-03-4 regista-o. As três que passam por `entrega_falhada` ficam atrás de `COM_DELIVERY_ENABLED`, desligada no Piloto, como as duas do `em_entrega`. `reembolsada` só se alcança por registo manual de dono ou ops identificado, com `audit_log` (ADR-004: a plataforma nunca move o dinheiro). A ratificação do PA-03-4 continua a ser do fundador.

### 6.2 Tabela de transições (guarda → efeitos → evento)

| De | Para | Disparador | Guarda | Efeitos | Evento |
|---|---|---|---|---|---|
| — | criada | `createOrder` | rascunho confirmado pelo cliente; preços resolvidos pelo Registo; stock disponível nas linhas que o levam, sem o qual a encomenda não se cria (as `confirmar_dono` reservam depois, §7.3) | `orders_mirror` + `order_intents` + linhas + `reserveStock` (reservas `ativa` com `expira_at` provisório), na mesma transacção; se houver itens `confirmar_dono`: `confirmacao_dono='pendente'`, e a reserva espera pelo dono (§7.3) | `order.created`, `order.reserved` (sem contrato publicado; nenhum componente o emite) |
| criada | aguarda_pagamento | `payment.reference_issued` (PAY) | `confirmacao_dono IN ('nao_aplicavel','confirmada')`; as linhas que levam stock reservadas | fixa `expira_at` = validade da cobrança + folga (§6.4). A regra dos 2 min saiu (KAM-289, 2A): a referência nasce por evento e pode nascer tarde; a encomenda que fica sem cobrança cancela-se por prazo (linha seguinte) | — |
| criada | cancelada | cliente desiste / dono recusa / **sem cobrança ao fim de 24 h 15 min** (KAM-289, 2A: o varrimento do COM) | por prazo: `confirmacao_dono='nao_aplicavel'` e **nenhuma cobrança** da encomenda, lida depois da tranca consultiva da encomenda que o PAY também toma ao inserir a cobrança (e o PAY só insere sobre uma `criada`) | libertar reservas (se existirem) | `order.cancelled` (por prazo, `motivo` `sem_referencia`) |
| aguarda_pagamento | paga | `payment.confirmed` | PAY garante `authn_ok`, valor, referência (04 §5); `paga_via` definido pelo evento | reservas `consumida`; `paga_at` | `order.paid` |
| aguarda_pagamento | pendente_confirmacao | o **cliente** declara que pagou (Manual: a tool `declarar_pagamento` chama a `manual_declarar`, `04` §4.1); a declaração não é prova | `total_minor <= limite_manual` do tenant | cobrança passa a `pendente_confirmacao` (PAY) e o dono recebe a `owner_actions` `confirmar_pagamento`; é ele quem confirma, pelo valor | `order.manual_confirmation_requested` (sem contrato publicado; nenhum componente o emite) |
| pendente_confirmacao | paga | `payment.manual_confirmed` | dupla verificação cumprida (04 §4) | idem `paga`, `paga_via='manual_auditado'` | `order.paid` |
| pendente_confirmacao | aguarda_pagamento | dono rejeita / TTL da confirmação | — | cobrança volta a `emitida` | `order.manual_confirmation_rejected` |
| aguarda_pagamento | expirada | `payment.expired` (PAY, KAM-289) | o PAY fez a **reconciliação final** da conta (volta limpa e por pagar) e escreveu `cobranca_expirada` 15 min depois do fim da validade; sem resposta do facilitador adia, e nunca expira por isso (§6.5) | reservas `libertada` (motivo `expirada`) e stock de volta, na mesma transacção que a transição | `order.expired` |
| aguarda_pagamento | cancelada | o **cliente** desiste e confirma (KAM-399) | sem pagamento declarado nem parte recebida; em numerário também com a encomenda em preparação ou pronta | reservas `libertada` (motivo `cancelada`) na mesma transacção; o PAY anula a cobrança ao ler o evento | `order.cancelled` (`motivo` `cliente_desiste`) |
| criada / aguarda_pagamento | cancelada | a **loja** liberta a reserva, ou o cliente aceita a versão nova que ela propôs (KAM-411) | sem pagamento declarado nem parte recebida, e antes de sair para entrega | reservas `libertada` na mesma transacção; na versão nova, a encomenda que a substitui nasce e reserva também nela, ou desfaz-se tudo | `order.cancelled` (`motivo` `loja_liberta` ou `correccao_aceite`) |
| expirada | aguarda_pagamento | nova referência | stock ainda disponível (re-reserva) | nova reserva e nova cobrança (`tentativa+1`) | `order.reserved` |
| expirada | cancelada | 2.ª expiração ou pedido do cliente | — | — | `order.cancelled` |
| expirada | paga | pagamento tardio autenticado | ver §6.6 | tenta re-reservar; senão `excepcao` | `order.paid` (+ `order.exception`) |
| paga | entregue | levantamento confirmado | `entrega_confirmada_por` definido | `entregue_at` | `order.delivered` |
| paga | em_entrega | dispatch (C) | entrega aceite | — | `order.dispatched` |
| em_entrega | entregue | código de entrega | código válido (`07`) | idem | `order.delivered` |
| paga / em_disputa / entrega_falhada | reembolso_pendente | disputa, decisão a favor do cliente, devolução | aprovação humana | caso manual (ADR-004); nada é movido pela plataforma | `order.refund_requested` (`motivo` `disputa` ou `entrega_falhada`) |
| entregue | em_disputa | reclamação | dentro do `prazo_reclamacao_dias` do tenant, **se** configurado (sem valor por omissão até parecer, KAM-104) | — | — |
| em_disputa | entregue | decisão a favor da PME | aprovação humana | `entregue_at` e quem confirmou ficam os da entrega | — (não é entrega nova) |
| reembolso_pendente | reembolsada | reembolso manual registado | actor `dono` ou `ops` identificado | linha de `audit_log` (`order.refund_record`) | — |

**A entrega regista-se à parte (KAM-408, *proposta*).** A `order_deliveries` diz se a encomenda está em trânsito, falhada ou entregue, e a
encomenda paga acompanha-a nesta tabela, na mesma transacção. Uma em numerário na entrega **sai por pagar**: fica `aguarda_pagamento`, e
enquanto a entrega está em curso não se cancela, não expira nem muda de meio. Quando a loja confirma o dinheiro, passa a `paga` e ao
estado em que a entrega está (dicionário §3.124).

Implementação: a tabela é dados (`order_state_graph(de, para)`) validados por *trigger* `BEFORE UPDATE` sobre `estado`; a função `transition` faz `UPDATE ... WHERE id=$1 AND version=$2 AND estado=$de RETURNING *`, grava `order_state_log` e `events_outbox` na **mesma transacção**. Falha de CAS ⇒ reler e reavaliar (nunca forçar).

### 6.3 Idempotência de criação de pedido (correcção do doc 11 §4.2)

**Problema da chave `hash(msisdn + sku + janela_5min)`:**

| Defeito | Consequência |
|---|---|
| Fronteira da janela: dois toques às 14:04:59 e 14:05:01 caem em janelas diferentes | **Duplica a encomenda** exactamente o caso que devia evitar. |
| O mesmo cliente que recompra o mesmo SKU em < 5 min tem a mesma chave | **Bloqueia compras legítimas** (ou devolve a encomenda antiga). |
| Ignora quantidade, variante, entrega e preço | Edição do carrinho colide com o pedido anterior. |
| Usa `msisdn` | Viola o ADR-010 (telefone não é chave e pode faltar no webhook). |
| O estado do LangGraph pode re-executar o nó após `interrupt()` (ADR-002) | Sem identidade estável da intenção, um *replay* cria nova chave. |

**Desenho adoptado — chave por intenção, não por tempo.** O grafo mantém no estado (checkpoint Postgres) um **rascunho** `{draft_id, draft_version, linhas, entrega}`. `draft_id` é gerado **uma vez**, num nó anterior ao de confirmação, e persiste no checkpoint; `draft_version` incrementa em qualquer alteração de linhas, quantidades, variantes ou entrega.

```
intent_key = base32( HMAC-SHA256(segredo_intents, tenant_id || contact_id || draft_id || draft_version) )[:26]
draft_hash = SHA-256(linhas canonicalizadas || entrega_modo)
```

Algoritmo (`createOrder`):

1. Ler o recibo da `intent_key`. Se já decide (passo 2), responde-se por ele **antes** de revalidar preço, stock e tecto: a reserva da própria encomenda não pode recusar a sua repetição (KAM-451). Senão, revalida-se, e só depois `INSERT INTO order_intents (tenant_id, intent_key, draft_hash) ... ON CONFLICT (tenant_id, intent_key) DO NOTHING RETURNING *`.
2. Se **não inseriu** (já existe): se `draft_hash` difere ⇒ erro `INTENT_REUSED_WITH_DIFFERENT_CONTENT` (bug do chamador); senão devolver a encomenda existente (`concluida`) ou aguardar `em_curso` (poll ≤ 3 s) — **mesma resposta** para N toques.
3. Se inseriu: abrir *saga* — criar encomenda no Registo (com `metadata.intent_key`) e depois, **numa só transacção**, escrever `orders_mirror` (+ `numero_publico`), reservar o stock das linhas que o levam (§6.4), `order.created` no *outbox*, `order_intents.estado='concluida'`. Sem stock, a transacção desfaz-se: não há encomenda, reserva nem evento. As linhas `confirmar_dono` reservam depois (§7.3). Cada passo idempotente por `intent_key`.
4. Falha a meio ⇒ o *job* de reconciliação (§10.3) procura encomendas do Registo com `intent_key` sem espelho e completa; intenções `em_curso` > 2 min são retomadas ou marcadas `falhada`.

Propriedades: duplo toque ⇒ mesma chave ⇒ 1 encomenda (também na fronteira de qualquer janela); recompra ⇒ novo `draft_id` ⇒ nova encomenda; carrinho editado ⇒ nova `draft_version`. **Salvaguarda de UX (não de integridade):** se existir encomenda não paga do mesmo contacto com `draft_hash` igual criada há < 30 min, o agente pergunta «já tem o pedido K7H3Q9 por pagar; quer mesmo outro?» — nunca bloqueia em silêncio. O `numero_publico` (≤ 8 caracteres) é gerado no COM e reutilizado por PAY como correlação curta (ex.: limite de 15 alfanuméricos do `merchantTransactionId` da AppyPay, INDÍCIO).

### 6.4 Reserva de inventário (24–72 h)

| Aspecto | Regra |
|---|---|
| Quando reserva | Na transacção que cria a encomenda; sem stock, a encomenda não se cria. Itens `confirmar_dono`: só **depois** de `confirmacao_dono='confirmada'` (§7.3). |
| Quanto dura | Até a referência chegar, a reserva da criação vive **24 h + 15 min** (KAM-289, 2A; era 2 min), e a encomenda que fica sem cobrança cancela-se nesse prazo (§6.2). Com a referência, `expira_at = fim_validade_cobranca + folga`, com `fim_validade_cobranca = min(now + ttl_tenant, now + 72 h)`; `ttl_tenant ∈ [24 h, 72 h]` (omissão 48 h). Referência AppyPay tem 72 h por omissão (CONFIRMADO, `evidencia/E2` §1.3); no ProxyPay `end_datetime` é nosso (CONFIRMADO). Express (push) dura minutos: reserva curta (omissão 30 min, correspondente à expiração de 30 min do OPG, `evidencia/E2` §1.2). |
| Folga | 15 min após o fim da validade no facilitador, para absorver callbacks atrasados antes de libertar stock. |
| Atomicidade | `reserveStock` é tudo-ou-nada por encomenda; sobrevenda impedida por `UPDATE ... SET reservada = reservada + :q WHERE quantidade - reservada >= :q`. **A alternativa «ou *reservation items* do Medusa» foi validada em AC-3 e reprovou** (KAM-041, 2026-10-27): mil tentativas concorrentes sobre stock 10 deram **mais de cem reservas** pela camada do módulo, e a protecção que existe vive no passo de *workflow* com um provider de locking *in-memory* que a documentação limita a uma instância. A autoridade da reserva é do `platform` (§10.1). |
| Stock indicativo | Reserva interna existe, mas **não é promessa de exclusividade** perante o dono (§7.3). |
| Prorrogação | `extendReservation` só enquanto `estado='aguarda_pagamento'`, no máximo ao limite de 72 h; exige cobrança com validade correspondente. |

### 6.5 Expiração

Desenho do KAM-289, aprovado pelo fundador a 2026-12-03 (decisões 1A, 2A, 3A e 4A, no bloco do ticket). A ordem
«reconciliar, libertar, expirar» reparte-se por dois serviços: o PAY decide, porque é ele que tem a fila do
facilitador e o *ledger*; o COM aplica, porque é ele que tem a encomenda e a reserva.

```mermaid
sequenceDiagram
    participant P as PAY (volta de 1 min)
    participant F as Facilitador
    participant L as Ledger
    participant C as COM (consumidor)
    participant B as EVT
    P->>P: cobranças emitida com valid_until + 15 min vencido
    P->>F: reconciliação fresca da conta (a fila por reconhecer)
    alt pagamento na fila ou já no ledger
        P->>L: pagamento_recebido e pagamento_confirmado
        L-->>C: payment.confirmed (segue para paga, não expira)
    else volta suja ou facilitador sem resposta
        P->>P: adia (alerta ao fim de 1 h), e nunca expira por isso
    else volta limpa e por pagar
        P->>L: cobranca_expirada (a cobrança passa a expirada)
        L-->>C: payment.expired (outbox)
        C->>C: liberta a reserva e passa a encomenda a expirada, na mesma transacção
        C->>B: order.expired (outbox)
    end
```

- **Quem corre:** a volta vive no processo do PAY, de minuto a minuto (*proposta*); o `payment.expired` chega ao COM
  pela fila ordenada da encomenda, a mesma da referência e do pagamento. Não há contrato novo: o
  `payment.expired` e o mapa `cobranca_expirada → payment.expired` são da revisão `0035`.
- **Paragem a meio:** com a cobrança já `expirada` e o evento no *outbox*, a encomenda continua `aguarda_pagamento`
  com o stock guardado até o COM o aplicar; o COM liberta e expira na **mesma** transacção do consumo. Nenhuma
  paragem deixa a reserva libertada com a encomenda por expirar.
- **Duas voltas:** a porta do *ledger* só aceita `cobranca_expirada` a partir de `emitida`, e o consumo tem o recibo
  do evento.
- **Sem resposta do facilitador** (fila bloqueada, pagamento ilegível, processamento falhado, ou sem resposta): adia
  sem tecto de tentativas, e alerta uma vez quando a cobrança devia ter expirado há mais de 1 h (*proposta*). Uma
  conta `suspenso` também se reconcilia antes de expirar.
- **O pagamento que chega depois** é o tardio do §6.6: o PAY confirma-o sobre a cobrança `expirada` (F-07 do `04`), e
  o COM aplica as regras do §6.6 sobre a encomenda.
- **A encomenda `criada` sem cobrança** não tem `payment.expired`: cancela-se por prazo (§6.2).

O mecanismo duplo do KAM-045 (*job* repetível sobre as reservas e *delayed job* por reserva) fica como biblioteca e
não se liga à compra: libertava a reserva sem expirar a encomenda, e a provisória sem consulta nenhuma.

### 6.6 Pagamento tardio (callback depois da expiração)

Possível porque a referência pode ser paga em ATM até ao fim da sua validade e o callback pode atrasar-se, e porque uma referência anterior continua válida após emitirmos uma nova. Regra: PAY emite o evento de confirmação — `payment.confirmed` no caminho autenticado, `payment.manual_confirmed` no do `ManualProvider`, e em qualquer dos dois é dinheiro real; o COM aplica:

1. Estado `expirada` e stock re-reservável ⇒ re-reservar e `expirada → paga`.
2. Sem stock ⇒ `expirada → paga` com `excepcao='pagamento_tardio_sem_stock'`; notifica dono e ops; resolução **manual** (entregar mais tarde ou reembolso manual, ADR-004). O cliente nunca fica sem resposta.
3. Estado `cancelada` ⇒ criar caso de reembolso manual (`reembolso_pendente`) e alertar.
4. Dois pagamentos autenticados para a mesma encomenda ⇒ segundo gera `excepcao='pagamento_duplicado'` e caso de reembolso manual (04 §7).

**Como o KAM-050 as implementa, e o que fica por fazer.** As regras 1 e 2 acabam em `paga` pelo `transition` do §6.2, com a re-reserva **antes** e dentro de um *savepoint* (sem stock numa linha, nenhuma fica reservada); a regra 2 marca a excepção e emite `order.exception`. As regras 3 e 4 **não transitam**: marcam a excepção (`pagamento_apos_cancelamento` na 3, `pagamento_duplicado` na 4) e emitem `order.exception` e `order.refund_requested`. O COM **não abre** a `refund_cases`: emite o pedido, e o caso abre-o o PAY ao consumi-lo — decisão do fundador de 2026-11-12, opção (b), implementada pelo **KAM-197** (revisão `0051`). O consumidor corre com o papel `kamba_pay` (decisão (A) de 2026-11-13), o único com `EXECUTE` na porta `abrir_caso_de_reembolso`, pelo que a tabela tem um só dono **imposto pela base**: o COM, que corre como `kamba_app`, leva `42501`. O caso abre-se sem reversão no *ledger*. A regra 4 dispara pelos dois caminhos: o segundo pagamento de **outra** cobrança, e o da **mesma** cobrança, cujo `pagamento_duplicado` a `0051` mapeia para `payment.confirmed`.

**Quem fica a saber** (KAM-554). Nas regras 3 e 4 a encomenda não muda de estado, e por isso não sai `order.paid`: o AGR diz ao cliente, pelo `order.exception`, que o dinheiro entrou e que fale com a loja; ao dono di-lo o `payment.confirmed`. Na regra 2 o cliente lê o `order.paid`, e o dono lê, pelo `order.exception`, que já não há stock que chegue. Se o aviso ao cliente não puder sair, o painel da loja mostra-o por avisar até a devolução se resolver. Nenhum aviso promete a devolução.

---

## 7. Preço opaco e stock não-garantido

### 7.1 Preço opaco (hipótese H2)

O preço no comércio informal angolano é frequentemente opaco por desígnio (`../exploracao/07-pontos-cegos-2.md` §1; **INDÍCIO**). O COM modela isso em vez de o ignorar:

| `preco_tipo` | Significado | O agente pode… | Checkout |
|---|---|---|---|
| `fixo` | Preço publicado pelo dono | citar o valor; criar pedido | directo |
| `a_partir_de` | Mínimo publicado; preço final depende de variante/quantidade | citar «a partir de X Kz», nunca como preço final | exige preço final por variante **ou** `price_quote` |
| `sob_consulta` | Sem preço publicado | dizer «preço sob consulta», oferecer chamada/orçamento ao dono | só com `price_quote` do dono |

Regras: (1) a TLS devolve `OfferView.precoDisplay` já formatado **com o modo**, para o validador de citação (ADR-007) verificar que «a partir de» não é citado como fixo e que `sob_consulta` não leva número; (2) preços têm `preco_atualizado_at` e `preco_valido_ate` — passado o prazo, o agente trata o preço como `a_partir_de` e pede confirmação ao dono (mitiga câmbio e inflação, `evidencia/E2` §5); (3) a plataforma não compara preço entre lojas no Piloto (IDX por tenant); (4) o objectivo de produto é medir H2: ≥ 50% das PMEs aceitam `fixo`/`a_partir_de` para ≥ 70% do catálogo (`../exploracao/14` §2); se falhar, reposicionar para disponibilidade e reserva.

### 7.2 Cotação do dono (`price_quote`)

`sob_consulta` e negociação resolvem-se por **cotação**: o agente pede ao dono (handoff curto, HND) um preço total para `(sku, qty)` com validade; o dono responde; o COM grava `price_quotes` (`emitida_por` = dono autenticado pelo canal do tenant, `valida_ate`). `createOrder` aceita a cotação como origem do preço da linha (`origem_preco='cotacao_dono'` no `lines_snapshot`). Cotação expirada ⇒ pedido recusado. Ninguém, incluindo o LLM, escreve preço fora de `offer_terms` ou `price_quotes`.

**A cotação é do contacto a quem foi dada, e este parágrafo não o dizia.** Decisão do fundador de 2026-11-04 (**KAM-179**): o âmbito de uma cotação é `(tenant, contacto, sku, qty)` e não `(tenant, sku, qty)`. O que a decide está na própria tabela — o `emitida_por` é quem a **emitiu**, pelo que o `contact_id NOT NULL` ao lado dele é o cliente **para quem** o preço foi dado —, e o que a ausência do predicado custava está medido: dentro do **mesmo tenant**, onde a RLS nada tem a dizer porque a política `tenant_iso` deixa passar os dois contactos, o contacto X que pedisse o mesmo `(sku, qty)` recebia o total negociado para Y. Logo toda a leitura de `price_quotes` filtra `contact_id`, e o `getValidQuote` leva-o na assinatura (§3.40 do dicionário, emenda 1.60).

### 7.3 Stock não-garantido (o dono vende por outros canais)

| `stock_modo` | Semântica | Comportamento |
|---|---|---|
| `garantido` | O sistema é a verdade (loja só vende via KAMBÁ ou o dono actualiza na hora) | reserva imediata; «em stock» pode ser dito |
| `indicativo` (omissão) | Dono vende por outros canais; o número é estimativa | o agente diz «disponível, a confirmar»; reserva interna sem promessa; aviso se `stock_verificado_at` > 24 h |
| `confirmar_dono` | Item crítico (alto valor, unidade única, sob encomenda) | a encomenda fica `criada` com `confirmacao_dono='pendente'`; **não se emite referência** até o dono confirmar |

Uma loja pode também aprovar **todas** as encomendas, por escolha dela (KAM-432, atrás da `COM_APROVACAO_DO_DONO`; dicionário §3.160). O
caminho é o mesmo: o pedido de resposta vai no aviso de encomenda nova, com um prazo da loja, e responde-se no WhatsApp ou no painel. A
primeira resposta é a que vale. Aceite sem stock que chegue, a encomenda cancela-se sem cobrança.

```mermaid
sequenceDiagram
    participant C as Cliente
    participant A as AGR
    participant K as COM
    participant H as HND dono
    participant P as PAY
    C->>A: quero este item
    A->>K: createOrder (item confirmar_dono)
    K-->>A: criada, confirmacao_dono pendente
    A-->>C: a confirmar com a loja
    K->>H: pedido de confirmacao (resumo, botao sim/nao), WhatsApp ou painel
    alt dono confirma dentro do prazo da loja
        H-->>K: confirmada
        K->>K: reserveStock
        K->>P: order.owner_confirmed (cobrar)
        P-->>K: payment.reference_issued
        K->>K: aguarda_pagamento
        A-->>C: referencia e prazo
    else dono recusa ou nao responde
        H-->>K: recusada ou expirada
        K->>K: cancelada, libertar
        A-->>C: cancelado, com a razao da loja
    end
```

**Este fluxo fica fora da primeira onda** (KAM-277, 8A; fundador, 2026-12-01). O `charge.requested` que o diagrama nomeava nunca teve contrato. O `order.created` sai quando a encomenda se cria, também à espera do dono, e o contrato dele não o diz. Por isso, na primeira onda, o PAY não cobra uma encomenda com `confirmacao_dono` diferente de `nao_aplicavel`. Como o PAY sabe que o dono confirmou decide-se quando este fluxo entrar.

Parâmetros: tempo de espera do dono `N` (omissão 15 min em horário comercial do tenant, `fuso_horario`) e escalada (lembrete aos 5 min; fora de horário informa o cliente da hora provável). `stock_verificado_at` é renovado quando o dono actualiza ou confirma; o agente propõe periodicamente «ainda tem X?» (H8: ≥ 60% de catálogos correctos em auditoria). **Auditoria:** divergências (item confirmado como indisponível) alimentam um indicador por tenant que pode reduzir o modo para `confirmar_dono` automaticamente.

---

## 8. Catálogo AI (foto → produto) — pipeline

### 8.1 Visão geral

```mermaid
flowchart TD
    W["Foto/lista recebida no WhatsApp do dono"] --> MED["MED: descarregar media_id, remover EXIF, hash perceptual"]
    MED --> Q{"Qualidade e duplicado?"}
    Q -- "ma" --> R1["Pedir nova foto"]
    Q -- "duplicado" --> R2["Perguntar se e o mesmo produto"]
    Q -- "ok" --> GATE{"Gate de transferencia por tenant (LLM)"}
    GATE -- "bloqueado" --> H["Fila de revisao humana"]
    GATE -- "permitido" --> VIS["LLM visao via LiteLLM: extracao estruturada"]
    VIS --> NORM["Normalizacao PT-AO"]
    NORM --> SCR["Screening de categoria (GOV)"]
    SCR -- "restrita" --> H
    SCR -- "livre" --> CMP["Completude: campos em falta por categoria"]
    CMP --> ASK["Perguntas ao dono (max 3 por vez)"]
    ASK --> CMP
    CMP --> DRF["offer_terms: rascunho + produto no Registo"]
    DRF --> OWN{"Dono confirma"}
    OWN -- "sim" --> PUB["publicado: evento product.published"]
    OWN -- "corrige" --> CMP
```

O dono envia **fotos soltas, notas de voz ou listas de texto**; o Catálogo AI é uma vertical (grafo + tools) sobre as primitivas do core, não um sistema paralelo (ADR-012). Corre na ingestão, **não** no atendimento ao cliente (custo de visão só na ingestão).

### 8.2 Etapas e controlos

| Etapa | Descrição | Controlo |
|---|---|---|
| 1. Captura (MED) | Descarregar pelo `media_id` (URL da Meta expira), gravar em STO, URL interna assinada; **remover EXIF/GPS** antes de qualquer envio externo | Idempotência por `media_id` e hash perceptual; minimização (`evidencia/E3` req. 6) |
| 2. Qualidade | Desfoque, resolução, produto não visível | Rejeita cedo e pede nova foto (sem custo de LLM) |
| 3. Gate de transferência | Imagens com pessoas/rostos podem ser dados pessoais; visão corre num fornecedor fora de Angola | `allowed_destinations` + `apd_authorization_ref` por tenant; sem autorização ⇒ fila humana (D1, `evidencia/E3` §2) |
| 4. Extracção | LLM de visão devolve JSON com `confianca` por campo: nome, marca, categoria, cor, tamanho, material, unidade, quantidade na embalagem, variantes visíveis, produtos múltiplos na foto | Modelo escolhido por *eval* no dataset golden (não fixado aqui, `evidencia/E4` §3.5); orçamento por tenant na LiteLLM |
| 5. Normalização PT-AO | Dicionário editável (global + por tenant): unidades (`un`, `unid`, `pcs`, `caixa`, `fardo`), moeda (`Kz`, `AKZ`, `kwanzas`, «45 mil» → 45 000 Kz, `k` → milhares), ortografia de marcas por `pg_trgm`, sinónimos de categoria | Tabela `lexico_pt_ao` versionada por *ops*; entrada = ocorrência real do dataset golden, não suposição |
| 6. Screening (GOV) | Medicamentos, armas, jogos, tabaco, álcool (`evidencia/E3` §5) ⇒ `categoria_restrita`, **não publica** | Decisão final de T&S (`10`) |
| 7. Completude | Perfil por categoria (§8.3): campos obrigatórios em falta geram perguntas | Máximo 3 perguntas por mensagem; ordem por impacto na venda |
| 8. Rascunho | Cria produto no Registo (inactivo) e `offer_terms` em `rascunho` | Nada visível ao cliente |
| 9. Confirmação | O agente resume («Camisa Nike, tam. M e L, 12 000 Kz, 5 em stock»). O dono responde «sim» ou corrige | `publishProduct` exige `OwnerConfirmation` (id da mensagem, hora, versão do texto) |

### 8.3 Perfis de completude (campos obrigatórios por categoria)

| Campo | Todas | Vestuário/calçado | Alimentar | Electrónica | Serviço |
|---|---|---|---|---|---|
| nome, categoria | sim | sim | sim | sim | sim |
| `preco_tipo` (+ preço quando aplicável) | **sim — 1.ª pergunta** | sim | sim | sim | sim |
| `stock_modo` e quantidade | sim | por variante | validade/lote opcional | garantia | — (agenda, `02`) |
| variantes (tamanho/cor) | — | sim | sabor/peso | modelo/capacidade | duração |
| levantamento/entrega | sim | | | | local |
| outros | | | | marca, garantia | pré-aviso |

Heurística de perguntas: **uma pergunta por vez** quando o campo é crítico (preço, stock); agrupar campos de baixo risco. Cada campo guarda **proveniência** (`dono_texto`, `dono_voz`, `ia_visao`, `importado`) e `confirmado_por_dono`. Campos `ia_visao` com `confianca` abaixo do limiar nunca são mostrados ao cliente sem confirmação (a Lei 15/03 art. 9 exige informação correcta; um erro gerado pela plataforma pode gerar co-responsabilidade, INDÍCIO, `evidencia/E3` §4).

```sql
CREATE TABLE platform.catalog_ingestions (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id       uuid NOT NULL REFERENCES platform.tenants(id),
  media_ref       text NOT NULL,                  -- chave STO; nunca URL da Meta
  media_id_meta   text, phash bytea, estado          text NOT NULL DEFAULT 'recebida'
                  CHECK (estado IN ('recebida','rejeitada_qualidade','em_extraccao','a_perguntar','rascunho','publicada','bloqueada_gate','bloqueada_categoria','descartada')),
  extraido        jsonb NOT NULL DEFAULT '{}',    -- campo -> {valor, confianca, fonte, confirmado}
  campos_em_falta text[] NOT NULL DEFAULT '{}', perguntas_feitas smallint NOT NULL DEFAULT 0 CHECK (perguntas_feitas <= 12),
  sku             text, custo_llm_usd numeric(10,6),
  criado_at       timestamptz NOT NULL DEFAULT now(), atualizado_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, media_id_meta)
);
```

### 8.4 Orçamento e métricas

Estimativa de ordem de grandeza (INDÍCIO, a medir): uma extracção com um modelo barato ~1,5 k tokens de entrada e ~0,4 k de saída custa < US$ 0,001 a preços de Haiku 5.5 ($0,10/$0,50 por 1M, `evidencia/E4` §3.1, com +~30% de tokens do novo tokenizador); orçamento operacional **≤ US$ 0,02 por produto** incluindo repetições. Métricas: tempo foto→rascunho p95 ≤ 20 s; % de rascunhos publicados sem correcção; nº médio de perguntas por produto; % de campos `ia_visao` corrigidos pelo dono; catálogos correctos em auditoria (H8 ≥ 60%).

---

## 9. Reviews por `order_id`

```sql
CREATE TABLE platform.reviews (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(), tenant_id      uuid NOT NULL REFERENCES platform.tenants(id),
  order_id       uuid NOT NULL UNIQUE REFERENCES platform.orders_mirror(id),   -- 1 review por encomenda
  contact_id     uuid NOT NULL REFERENCES platform.contacts(contact_id),
  nota           smallint NOT NULL CHECK (nota BETWEEN 1 AND 5), texto          text,
  estado         text NOT NULL DEFAULT 'pendente' CHECK (estado IN ('pendente','publicada','retida','removida')),
  peso_ranking   numeric(3,2) NOT NULL DEFAULT 1.00 CHECK (peso_ranking BETWEEN 0 AND 1), motivo_peso    text,
  criado_at      timestamptz NOT NULL DEFAULT now(), moderado_at    timestamptz, moderado_por uuid
);
-- trigger BEFORE INSERT: order.estado = 'entregue' AND order.paga_at IS NOT NULL
--   AND order.contact_id = NEW.contact_id AND order.entregue_at <= now()
```

**Elegibilidade (verificada na base de dados, não só no agente):** a encomenda está `entregue`, tem `paga_at`, o autor é o `contact_id` da encomenda, e a entrega foi **confirmada pelo cliente** (`entrega_confirmada_por='cliente'`) ou, no levantamento, o cliente respondeu ao pedido de confirmação. Convite a pedir review: `order.delivered` + 2 h (mensagem *utility* dentro da janela quando possível, custo em `01`).

**Mitigação de auto-compra** (risco do documento 00 §12 — «sem Score no Piloto»):

| Controlo | Descrição | Fase |
|---|---|---|
| Peso por via de pagamento | `paga_via='manual_auditado'` ou `'cod_manual'` ⇒ `peso_ranking=0` e `motivo_peso='pagamento_nao_autenticado'`: a review fica visível ao dono mas **não conta** para ranking | P |
| Auto-compra por identidade | `contacts.phone_hmac` igual ao do dono/funcionários (`owner_contact_id`) ou ao pagador Express (`payer_hmac`, 04 §9) ⇒ review `retida` | P |
| Valor mínimo | Encomendas abaixo de limiar configurável não geram review contabilizada | P |
| Velocidade | Muitas primeiras-compras de contactos novos para o mesmo tenant num curto intervalo, mesmo valor, sem conversa prévia ⇒ `retida` para T&S | C |
| Imutabilidade | O vendedor não edita nem apaga reviews; só responde; remoção por T&S com registo | P |
| Sem Score/ranking no Piloto | As reviews são recolhidas e armazenadas; **não alimentam ranking** nem Score até C (e parecer, doc 00 §13.2) | P/C |

Reviews só mostram «comprador verificado» (`evidencia/E3` req. 23). A lei de desinformação (em vigor desde 2026-08-06) aponta para risco de «contas inautênticas» (INDÍCIO): reforça a retenção de reviews suspeitas.

---

## 10. Espelho de pedidos e consistência com o Registo

### 10.1 Matriz de autoridade

| Dado | Autoridade | Projecção / cópia | Mutabilidade |
|---|---|---|---|
| **Estado do ciclo de vida** (`criada`…`reembolso_pendente`) | **`platform.orders_mirror`** (via `transition`) | nenhuma (D3: opção C) | só por transição auditada |
| Linhas, preços, totais **no momento da encomenda** | Registo no instante da criação → **copiados** para `lines_snapshot` (imutável) | nenhuma (D3: opção C) | `lines_snapshot` imutável após `aguarda_pagamento` |
| Stock disponível | Registo: `platform.offer_terms` (`stock_quantidade` − `stock_reservada`, revisão `0033`; D3, opção C) | nenhuma | só por reserva/consumo/ajuste do dono (a do dono é a `platform.stock_declarar`, KAM-390, atrás da `COM_STOCK_DO_DONO`; dicionário §3.91). Num artigo repartido por pontos da loja é a soma dos `stock_levels`, e quem a escreve é a `platform.stock_repartir` (KAM-391, §3.138) |
| Código de barras | `platform.offer_terms.codigo_barras` | nenhuma | só pelo dono, no painel ou no ficheiro, atrás da `COM_CODIGO_DE_BARRAS` (KAM-385; dicionário §3.139) |
| Tipo do artigo | a característica «Tipo de produto», em `platform.offer_terms.caracteristicas` | `idx.search_doc` | só pelo dono, na página do produto ou na coluna `tipo` do ficheiro, atrás da `COM_FICHA_DO_PRODUTO`. O ficheiro confere a ficha inteira antes de a gravar, e uma recusa deixa a linha toda de fora (KAM-668; dicionário §3.249) |
| Variantes de um produto | `platform.offer_terms`: os eixos no produto, e uma linha com `sku` próprio por combinação | nenhuma | só pelo dono, no painel, atrás da `COM_VARIANTES`. O produto não se vende nem tem stock; o preço e o stock dele são o resumo das combinações (KAM-389; dicionário §3.148) |
| Correcções de uma encomenda | `platform.order_corrections` | nenhuma | a loja propõe e o cliente aceita, atrás da `COM_PAINEL_DE_GESTAO`. Paga, só se pede a devolução de uma parte, e quem devolve é a loja (KAM-411; dicionário §3.150) |
| Reservas e expiração | `platform.stock_reservations` | nenhuma (D3: opção C) | expiração só pelo COM |
| Estado de pagamento | PAY (`payment_charges`/`payment_events`) | `orders_mirror.paga_*` por consumo de `payment.confirmed` ou de `payment.manual_confirmed`, um por caminho (`00` §6.2) | PAY decide; COM só aplica |
| Termos de preço/stock | `platform.offer_terms` | nenhuma (D3: opção C) | alterações auditadas |

O nome «espelho» do documento 11 mantém-se por compatibilidade, mas a tabela é autoridade do **ciclo de vida**; o Registo é autoridade das **linhas e do stock**. No registo próprio as duas vivem no mesmo esquema.

### 10.2 Sequência de criação e confirmação

```mermaid
sequenceDiagram
    participant T as TLS
    participant K as COM
    participant R as Registo
    participant D as Postgres platform
    participant B as EVT
    participant P as PAY
    T->>K: createOrder(ctx, intent)
    K->>D: INSERT order_intents ON CONFLICT DO NOTHING
    K->>R: criar encomenda (metadata.intent_key)
    K->>D: orders_mirror + reservas + order_state_log + outbox (mesma transaccao)
    D->>B: order.created, order.reserved
    B->>P: order.created
    P->>B: payment.reference_issued
    B->>K: payment.reference_issued: transition criada para aguarda_pagamento
    P->>B: payment.confirmed (autenticado)
    B->>K: consumer idempotente por evento.id
    K->>D: transition aguarda_pagamento para paga (CAS) + outbox order.paid
    K->>R: commitReservation, marcar paga (projeccao)
```

### 10.3 Reconciliação Registo ↔ espelho

O CronJob `reconciliacao-de-encomendas` corre de 5 em 5 minutos, uma loja de cada vez (KAM-044; `services/com/src/orders/reconcile.ts`). Compara três coisas que o COM escreve e que têm de dizer o mesmo: a encomenda, as reservas com o contador do artigo, e o `order_state_log`.

| Regra | O que se procura | O que se faz |
|---|---|---|
| (1) e (2) | Uma encomenda de um lado sem o outro | **Retiradas no KAM-417**: comparavam com um Registo externo, e a `orders_mirror` é a encomenda. A saga escreve encomenda, reservas e recibo numa só transacção, e por isso uma falha dela não deixa nada para completar. Os tipos `orfao_no_registo` e `espelho_sem_encomenda` continuam no `CHECK` da `0030`, sem quem os escreva |
| (3) | As reservas não são as linhas do `lines_snapshot` | **Vence o snapshot**: larga-se e torna-se a reservar |
| (3) | O total não é a soma das linhas com a entrega | Só alerta: o total é imutável, e a saída é cancelar a encomenda |
| (4) | Reserva `ativa` numa encomenda cancelada ou expirada | Liberta-se, com o stock de volta |
| (4) | Reserva `ativa` numa encomenda já paga | Consome-se: libertá-la punha à venda o que se pagou |
| (4) | À espera de pagamento sem reserva | Reserva-se outra vez, com o prazo da cobrança. Sem stock, ou já fora do prazo, fica o alerta |
| (4) | O contador de reservados é menos do que a soma das reservas | Sobe até elas, se couberem no stock |
| (4) | O contador de reservados é mais do que a soma das reservas | Só alerta: descê-lo punha à venda unidades que podem já estar pagas, como as de antes da `0094` |
| (3) | As linhas não se lêem | Só alerta, e as outras encomendas da loja seguem |
| (5) | O estado não é o do último registo | Só alerta: **vence `orders_mirror`** |

Cada correcção tranca a encomenda, torna a lê-la e só mexe no que ainda lá estiver. **Nunca muda o estado de uma encomenda**, e por isso não há linha no `order_state_log`: a `causa='reconciliacao'` e o que se fez ficam no `detalhe` de `order_reconciliation_issues`. Métrica: divergências abertas > 5 min = 0 (`com_divergencias_abertas_age_seconds`), e há quanto tempo a tarefa não corre bem (`com_reconciliacao_por_correr_age_seconds`). Desligado em produção até à ordem do fundador.

---

## 11. Migrações, versões e soft delete

| Domínio | Ferramenta | Regra |
|---|---|---|
| Schema `platform` | **Alembic** | uma revisão por PR; `upgrade` e `downgrade` obrigatórios; DDL só pelo papel `kamba_migrator` |
| Compatibilidade | *expand → migrate → contract* | colunas novas `NULL`/com omissão; remoção só duas releases depois; sem `RENAME` destrutivo |

Ordem na *pipeline*: (1) `alembic upgrade` (expand), (2) deploy de aplicação, (3) *smoke test* ponta a ponta e suite ISO-*, (4) `contract` na release seguinte. **Dependências de FK:** `tenants + tenant_channels` (revisão `0001`), depois `hmac_key_versions → contacts → contact_deks → contact_endpoints` (revisão `0003`, que é também onde a `tenants_owner_fk` se cria, por `contacts` chegar depois), depois `orders_mirror → order_intents/stock_reservations/order_state_log → reviews`, depois as de PAY (`payment_accounts → payment_charges → payment_events`). Rollback de uma revisão que afecte dados exige *backup lógico da tabela* no passo e ensaio em *staging* com dados sintéticos. `orders_mirror`, `order_state_log`, `payment_events` não têm `downgrade` destrutivo (só aditivo).

---

## 12. Mapa de eventos do comércio

Envelope único versionado do documento 11 §3 (`id`, `tipo`, `versao`, `tenant_id`, `trace_id`, `ocorrido_em`, `payload`); entrega *at-least-once*; consumidores idempotentes por `evento.id` (`events_consumed`); DLQ após **6** tentativas, a primeira mais 5 retentativas (ADR-009; dicionário §3.5, `06` §6.4). O `tenant_id` do envelope é validado contra a sessão do produtor (ISO-43..46). Pormenor do bus em `06`.

| Evento | Produtor | Consumidores | Payload essencial (sem PII) | Fase |
|---|---|---|---|---|
| `tenant.approved` | TEN | COM (canal, localização, `merchant_id`), HND, LLM | `tenant_id`, `plano` | P |
| `product.draft_created` | Catálogo AI | AGR (perguntas), OBS | `ingestion_id`, `sku`, `campos_em_falta` | P |
| `product.published` / `product.updated` | COM | IDX, AGR | `sku`, `versao`; **sem preço nem stock** (ADR-007) | P |
| `price.changed` | COM | AGR (revalidar carrinhos), DAT | `sku`, `preco_tipo`, `por` (dono/ops) | P |
| `stock.changed` / `stock.low` | COM | AGR (aviso ao dono), DAT | `sku`, `nivel` | P |
| `order.created` | COM | PAY (cria a cobrança), AGR (avisa o dono; KAM-434), DAT | `order_id`, `total_minor` (o contrato não leva a confirmação do dono: §7.3) | P |
| `order.payment_method_changed` | COM (o cliente muda de meio; KAM-400) | PAY (anula a cobrança e emite outra) | `order_id`, `meio` | P |
| `order.owner_confirmed` | COM (a loja aceitou, e o stock ficou reservado; KAM-432) | PAY (cobra). Recusar não tem evento próprio: é o `order.cancelled`, com a razão | `order_id` | P |
| `order.reserved` | COM | DAT, AGR | `order_id`, `expira_at` | P |
| `payment.reference_issued` | PAY | COM (`criada → aguarda_pagamento`), AGR (aviso; lê os números no COM e envia a referência), DAT | `order_id`, `provider`, `referencia`, `valor_minor`, `currency`, `expira_at` | P |
| `payment.confirmed` (facilitador autenticado) / `payment.manual_confirmed` (`ManualProvider`) — dois eventos distintos | PAY | COM (transição), AGR (avisa o dono; o cliente é avisado pelo `order.paid`, KAM-284), Cobranças, DAT | `order_id`, `charge_id`, `valor_minor`, `paga_via` | P |
| `payment.failed` / `payment.mismatch` | PAY | COM (mantém estado), AGR/HND (humano) | `order_id`, `motivo` | P |
| `payment.expired` | PAY (a cobrança vencida, depois de reconciliar: KAM-289) | COM (`aguarda_pagamento → expirada`, liberta a reserva na mesma transacção) | `order_id`, `provider`, `referencia`, `expira_at` | P |
| `payment.not_completed` | PAY e AGR, pelas funções da conta manual (KAM-403) | AGR (avisa o cliente); a encomenda não muda de estado | `order_id`, `desfecho` | P |
| `order.paid` | COM | AGR (o aviso de paga ao cliente, uma vez por encomenda — o `payment.confirmed` sai também num pagamento em duplicado; KAM-284), PAY (anula a cobrança que ainda se possa pagar, KAM-555), EVT→Factura (C), Reputação, DAT | `order_id`, `paga_via` | P |
| `order.expired` | COM (ao aplicar o `payment.expired`, KAM-289) | PAY (cancela a referência ainda pagável, KAM-297), AGR, Cobranças (C) | `order_id` | P |
| `order.cancelled` | COM (também o cancelamento por prazo da encomenda sem cobrança, com o `motivo` `sem_referencia`: KAM-289) | PAY (cancela a referência ainda pagável, KAM-297, e anula a cobrança que o cliente cancelou, KAM-399), AGR (avisa a loja quando foi o cliente que cancelou, `cliente_desiste`: KAM-399) | `order_id`, `causa` | P |
| `order.exception` | COM | HND/ops; o AGR no `artigo_em_falta` (`v3`, KAM-406) nos quatro cancelamentos (`v4`, KAM-399), e na mudança proposta e no prazo prolongado (`v5`, KAM-411) | `order_id`, `excepcao` | P |
| `order.preparation_changed` | COM (a loja ou o pagamento deram um passo na preparação; KAM-406) | AGR (avisa o cliente) | `order_id`, `preparacao`, `causa` | P |
| `order.delivery_changed` | COM (a encomenda saiu, foi entregue ou a entrega falhou; KAM-408) | AGR (avisa o cliente) | `order_id`, `entrega`, `entrega_version` | P |
| `order.delivered` | COM / GEO (C) | Reputação (review +2 h), Revendedores (D), DAT | `order_id`, `entrega_confirmada_por` | P |
| `order.refund_requested` | COM | HND/ops, PAY (caso manual) | `order_id`, `motivo` | P |
| `order.refund_resolved` | COM | PAY (fecha o caso) | `order_id`, `refund_case_id`, `desfecho` | P |
| `review.requested` / `review.created` | Reputação | AGR, IDX (C), DAT | `order_id`, `nota`, `peso_ranking` | P (ranking: C) |
| `booking.created` | COM (`servicos`, ao confirmar um hold) | AGR (confirma ao cliente), *scheduler* de lembretes (KAM-048), DAT | `booking_id`, `contact_id`, `service_id`, `resource_id`, `inicio_at`, `fim_at` | P |
| `booking.cancelled` | COM (`servicos`: cancelamento do cliente, ou `expirar_holds`) | AGR, DAT | `booking_id`, `motivo` (`hold_expirado`, …) | P |
| `booking.reminder_due` | *scheduler* (KAM-048) | **COM (`servicos/reminders`: mensagem livre ou *template utility*)**; AGR subscreve e não notifica — ver a nota abaixo | `booking_id`, `inicio_at` | P (KAM-048) |

**O consumidor do `booking.reminder_due` passou do AGR para o COM a 2026-11-06,
e a decisão é do fundador.** Esta linha dizia «AGR (mensagem livre ou *template
utility*)» — isto é, atribuía ao AGR exactamente o comportamento que o KAM-048
implementa no COM. Enquanto o lembrete não existia, a divergência não custava
nada; ao implementá-lo, ela produziu **dois** caminhos com código para falar com
o cliente sobre o mesmo evento, cada um com a sua chave de idempotência — a do
§6.3 no AGR e a `booking_id:reminder:T-24h` do critério 2 no COM —, e nenhuma das
duas deduplica a outra.

A escolha é o COM, e a razão decisiva é o critério 3 do KAM-048: com a janela da
Meta fechada o lembrete tem de levar a data e a hora da marcação, e o texto do
AGR não leva números **por desenho** (`eventos/handlers.py`: «nenhum texto leva
números, e isso é uma regra e não um estilo»). Um lembrete sem a hora da marcação
não é um lembrete.

**O AGR continua a subscrever o tipo**, e retirar-lhe a acção é alteração ao
comportamento entregue do **KAM-038**: fica por fazer, com o fundador como
credor, e está devolvida como caixa no bloco do KAM-048. Até lá, um
`booking.reminder_due` consumido pela vertical Serviços pede uma notificação ao
cliente, recebe `sem_template` da porta por ligar e abre entrada na DLQ — pelo
que **hoje não há mensagem duplicada**, e o duplicado nasce no dia em que o
Outbound do KAM-015 for ligado ao AGR.

**O `order.reconciliation_issue` saiu desta tabela a 2026-11-04, e não é
omissão.** A decisão é do **fundador**, e a proveniência fica escrita porque uma
página de canon que afirma uma decisão sem dizer por onde ela chegou é a mesma
afirmação sem medição que este repositório recusa em todo o resto: foi
resposta directa do fundador a esta sessão (a do KAM-044) a 2026-11-04, à pergunta de qual das duas saídas que a dívida 174 escreveu seguir. Ele estava aqui e **em mais sítio nenhum**: sem
contrato em `../../contratos/eventos/`, fora da lista fechada de tipos que o
`../../specs/02_Dicionario_de_Dados_Canonico.md` §3.5 fixa e ausente do `06` §5 —
que é quem dá produtor, consumidores, agregado, classe de PII e fase. O KAM-044
mediu a consequência de o emitir: `TipoDesconhecidoError` no `validarPayload`,
antes de o *gate* 7 ver o envelope. As duas saídas estavam escritas na **dívida
documental 174** — publicar o trigésimo-nono contrato, ou tirar o evento daqui —
e a decisão foi a segunda. **O que fica no lugar dele é a linha de
`platform.order_reconciliation_issues`** (revisão `0030`), que é o que a métrica
«divergências abertas > 5 min = 0» lê; o que não existe é o evento. Um ensaio
guarda a decisão: o `test_o_sexto_tipo_nao_tem_contrato_publicado` de
`../../db/tests_encomendas/test_outbox.py` fica vermelho se alguém publicar o
contrato sem reabrir esta escolha.

**E o que a regra (2) do §10.3 perdia, à data** (a regra saiu no KAM-417).
Aquela regra — «`orders_mirror` com `medusa_order_id` sem encomenda no Registo ⇒
**alerta crítico**» — nunca nomeou destino: medido, nenhuma das cinco regras do
§10.3 nomeia um tipo de evento, e a única que nomeia onde o alerta assenta é a
(3), que manda «alerta e registo em `order_reconciliation_issues`». O veículo
para os consumidores que esta tabela listava — «OBS, ops» — era esta linha, e
saiu. Fica assim, e cada metade tem dono:

* **o registo** da divergência fica em `platform.order_reconciliation_issues`
  (revisão `0030`), e as **cinco** regras abrem lá divergência — medido em
  `../../db/tests_encomendas/test_reconciliacao.py`
  (`test_as_cinco_regras_tem_tipo_e_abrem_divergencia`);
* **o sinal** é a métrica que o §13 deste documento já declara, «Divergência
  Registo ↔ espelho | 0 abertas > 5 min | job §10.3»;
* **ligar a métrica a um alerta não existe hoje**, e o credor é o **KAM-080**
  («Métricas, logs JSON e alertas — Prometheus, Grafana, Loki»), com o SLO no
  **KAM-082**. Até lá a regra (2) **não tem caminho de alerta no Piloto**: tem
  registo e tem métrica, e não tem quem acorde um humano.

Isso não é um efeito desta emenda a esconder — está na **dívida documental
177**, aberta com ela e com credor, porque fechar a 174 abrindo uma dívida sem
número era pior do que a que se fechou.

**Os três de marcação entram com o KAM-047**, e o `06` §5 — que é quem dá produtor, consumidores, agregado, classe de PII e fase de cada tipo — **não os lista**: a falta fica em `../dividas-documentais.md`. O agregado dos três é `booking`, como os contratos v1 publicados pelo KAM-007 já fixam (`const: "booking"`). A classe de PII é *proposta*: **P1** para o `booking.created`, pela mesma propriedade que põe o `order.created` em P1 naquela tabela — o payload liga o evento a um contacto identificável na plataforma —, e **P0** para os outros dois, que levam só o identificador da marcação. Nenhum leva telefone, nome ou morada, e o `evt_emitir` recusa um payload com padrão de telefone.

Convenção: nomes `dominio.acao` em minúsculas; versões `v1`; campos novos só aditivos; versões desconhecidas **falham de forma visível** (bloqueio com alerta, `06` §6.6), nunca são ignoradas em silêncio.

---

## 13. Alvos não-funcionais (mensuráveis)

| Dimensão | Alvo | Mecanismo / medição |
|---|---|---|
| Isolamento entre tenants | 0 leituras/escritas cruzadas | ISO-01..60 no CI; RLS; auditoria |
| Sobrevenda em stock `garantido` | 0 | AC-3 e teste de carga recorrente |
| Duplicação de encomenda por duplo toque/reenvio | 0 | `intent_key` + `UNIQUE (tenant_id, intent_key)` |
| Latência `createOrder` (sem LLM) | p95 ≤ 800 ms a 20 pedidos/s | AC-8 (proposta) |
| Libertação de reserva após `expira_at` | p99 ≤ 60 s | métrica `reservation_release_lag` |
| Estado de pedido correcto face a PAY | 100% das encomendas `paga` têm evento autenticado ou confirmação manual auditada | consulta de consistência diária |
| Divergência Registo ↔ espelho | 0 abertas > 5 min | job §10.3 |
| Foto → rascunho (p95) | ≤ 20 s | métrica de pipeline |
| Catálogos correctos em auditoria (H8) | ≥ 60% | auditoria quinzenal |
| Disponibilidade do caminho de venda | 99,5% (Piloto) | documento 00 §9 |
| RPO / RTO | ≤ 5 min / ≤ 2 h | WAL archiving (`09`) |
| Cobertura de migrações reversíveis | 100% das revisões com `downgrade` aditivo | gate de PR |

---

## 14. Riscos e mitigações

| Risco | Impacto | Mitigação |
|---|---|---|
| Isolamento por tenant do registo | Fuga entre PMEs | RLS `FORCE` e filtro do `repo-base` no `platform`. O risco do Medusa (sem multi-tenancy nativa; o ISO-15 vermelho no spike, CONFIRMADO) fecha-se com a D3 pela opção C (2026-12-22) |
| Deriva de licença Medusa (open core) | Custos ou bloqueio | Fechado com a D3 pela opção C (2026-12-22): sem Medusa no Piloto, e as regras de CI dele saíram no KAM-417 |
| Mercur com falhas de autorização (corrigidas 2026-10-08) | Fuga | Não usar no Piloto; reavaliar com revisão independente |
| Saga parcial entre Registo e espelho | Pedidos órfãos | `order_intents` + reconciliação; AC-5 |
| Expiração a libertar stock de encomenda já paga | Pedido pago sem stock | Consulta final a PAY; folga de 15 min; §6.6 |
| Preço desactualizado (câmbio, inflação) | Venda abaixo do custo | `preco_valido_ate`; revalidação periódica; modo `a_partir_de` |
| Dono não confirma itens críticos | Cliente à espera | Tempo limite, escalada, mensagem honesta |
| Catálogo AI extrai atributo errado | Informação enganosa (Lei 15/03) | Rascunho + confirmação do dono; confiança por campo |
| Fotos com pessoas enviadas ao LLM no estrangeiro | Multa APD | Gate de transferência; EXIF removido; D1 |
| Reviews falsas por auto-compra | Reputação falsa | §9 (peso por via de pagamento, identidade, velocidade) |
| `msisdn` reintroduzido em tabelas | Violação ADR-010 | Revisão de esquema no CI (lint de colunas) |

---

## 15. Limites, premissas e itens NÃO VERIFICADOS

| Item | Estado | Ligação |
|---|---|---|
| Multi-tenancy nativa e isolamento do Medusa v2 | **CONFIRMADO: não existe** (2026-10-27) | Resolvido no spike [KAM-041](../spikes/KAM-041-medusa.md) §2.1 |
| Reservas do Medusa sem TTL nativo | **CONFIRMADO: não há campo de expiração nem *scheduler*** (2026-10-27) | [KAM-041](../spikes/KAM-041-medusa.md) §2.2 |
| Reserva atómica sob concorrência no Medusa | **CONFIRMADO por execução: a camada do módulo sobrevende.** Mil tentativas concorrentes sobre `stocked_quantity = 10` deram **102 a 118 reservas aceitas** por `createReservationItems` directo (varia entre execuções, porque é uma corrida), e **10** pelo mesmo chamado dentro de `locking.execute(...)`. E o `reserved_quantity` acabou em `10` nos dois casos — no primeiro por *lost update*, o que faz o contador parecer correcto enquanto existem 105 linhas de reserva | [KAM-041](../spikes/KAM-041-medusa.md) §4.3. Consequência: a autoridade da reserva fica no `platform` (§6.4, §10.1), e o provider de locking *in-memory* não serve um COM com mais de uma instância |
| Compensação do *workflow* do Medusa sob falha a meio | NÃO VERIFICADO | O spike não a exercitou; sem objecto desde a D3 (opção C) |
| Telemetria do CLI do Medusa activa por omissão | **CONFIRMADO** (2026-10-27) | [KAM-041](../spikes/KAM-041-medusa.md) §3.1. Desliga-se com `MEDUSA_DISABLE_TELEMETRY`; o destino dos dados é NÃO VERIFICADO e interessa ao ADR-008 e ao `08` |
| Custo e condições da licença Enterprise do Medusa | NÃO VERIFICADO | Sem objecto desde a D3 (opção C) |
| Stripe Connect disponível em Angola (payout Mercur) | NÃO VERIFICADO | irrelevante no Piloto (ADR-004) |
| Residência/transferência de imagens para LLM de visão | NÃO VERIFICADO | **D1** (alojamento, autorização APD) |
| Local do object storage para fotos | SeaweedFS | **D6** (STO), fechada a 2026-12-05 por SeaweedFS |
| Prazo de retenção fiscal (CGT) e anonimização compatível | NÃO VERIFICADO | **D7/D1** com `08` |
| Prazo de reserva óptimo (24–72 h) por tipo de cobrança | hipótese | calibrar no Piloto com PAY (**D4**) |
| Aplicabilidade do direito de desistência de 7 dias úteis a compras por WhatsApp | INDÍCIO | parecer (`evidencia/E3` §4); afecta o estado pós-`entregue` |
| Tabela de transições inclui duas extensões ao doc 00 §6.1 (`expirada→paga`, `entregue→reembolso_pendente`) | proposta | ratificar no doc 00 |
| Valores de limiar (`ttl_tenant`, `N` do dono, peso de reviews, orçamento de visão) | parâmetros propostos | validar no Piloto |

**Lacunas/inconsistências detectadas noutros documentos:** (a) doc 00 §6.1 não tem `expirada → paga` nem disputa após `entregue`; (b) doc 00 §7 usa «`falhada`» como estado de pagamento, mas a máquina §6.1 é só da encomenda; (c) ADR-003/D3 não explicita se «Medusa v2» inclui Mercur; (d) doc 11 §2 usa `int` Kz e `msisdn` em claro; (e) doc 11 §4.2 tem a chave de idempotência defeituosa; (f) doc 00 `tenants.tipo='platform'` está bloqueado em produção (D2) mas a facturação da própria KAMBÁ precisa de um beneficiário (resolvido em `04` sem tenant `platform`).

---

## 16. Propostas de ADR

| Proposta | Texto | Racional |
|---|---|---|
| **PA-03-1 — Porta `CommerceRegistry` e encapsulamento do Registo** | O COM expõe `CommerceRegistry` à TLS; nenhum componente fora do COM escreve no Registo. A máquina de estados e a idempotência vivem em `platform`. | Torna D3 reversível sem tocar em agentes/PAY; impõe o isolamento num único ponto. |
| **PA-03-2 — Idempotência de pedido por intenção** | `intent_key` derivado de `(tenant, contacto, draft_id, draft_version)`; proíbe chaves por janela temporal ou telefone. | Corrige o defeito de fronteira e a recompra bloqueada. |
| **PA-03-3 — Contacto por BSUID/HMAC e telefone em tabela separada** | `contacts` + `contact_endpoints` cifrada com finalidade e expiração; nenhuma tabela de negócio guarda `msisdn`. | Concretiza o ADR-010. |
| **PA-03-4 — Ratificar extensões da máquina §6.1** | Acrescentar `expirada → paga` (pagamento tardio) e a disputa depois da entrega; `confirmacao_dono` como subestado de `criada`. **Implementada pelo KAM-050 (revisão `0046`) com uma alteração:** a disputa depois da entrega é `entregue → em_disputa → reembolso_pendente`, como o documento 00 §6.1, e **não** o `entregue → reembolso_pendente` directo que esta proposta escrevia. A ratificação é do fundador. | Necessárias por §6.5–§6.6 e §7.3. |

---

## 17. Adenda — Pipeline de imagem e catálogo conversacional (ADR-020)

> **Estado.** Adenda de 2026-10-09. Fornecedores, preços e termos de imagem: `evidencia/E5` (por verificar).

- **Origem da imagem.** Fotos chegam do dono (WhatsApp ou painel web) ao MED/STO. O original é sempre preservado; cada melhoria cria uma nova versão ligada ao original.
- **`ImageProvider`** (interface, como `PaymentProvider`): `enhance(image, opts) → image_version`, com adaptadores intermutáveis; nenhum fornecedor é fixado antes de KAM-120 medir qualidade, custo e termos (E5).
- **Privacidade da imagem.** Remover metadados EXIF (localização) à entrada; detectar rostos e matrículas e não os enviar a fornecedores sem base legal; fornecedor no inventário de subprocessadores (KAM-069, ADR-008).
- **Catálogo conversacional.** O pipeline do Catálogo AI (foto → ficha, KAM-049) é consumido pela vertical `catalogo` (KAM-119): perguntas de completude pelo canal do dono, publicação só com confirmação do dono. Preço e stock continuam a viver só no Registo (ADR-007).
- **Tabela `image_jobs`** (KAM-120, revisão `foto_de_produtos`; dicionário §3.66, *proposta*): `image_job_id`, `tenant_id`, `origem_ref`, `versao_ref`, `operacao`, `provider`, `estado`, `motivo`, `custo_usd` e o resto das dezoito colunas do §3.66. As referências são chaves do STO do próprio tenant, e não `asset_id` de `media_assets`, que está presa a uma mensagem do WhatsApp; o custo é `custo_usd` e não unidade menor inteira, porque um recorte custa fracções de cêntimo (E5). A finalidade de transferência é `imagem` (§3.49), e o envio passa por um *gate* local de minimização (EXIF, lado ≤ 2048 px, rostos e matrículas) antes do de destinos.

## 18. Tabela de aprovação

| Papel | Nome | Assinatura | Data |
|---|---|---|---|
| Arquitecto de Plataforma |  |  |  |
| Responsável de Segurança |  |  |  |
| Responsável de Produto |  |  |  |

---

## 19. Controlo de versões

| Versão | Data | Descrição | Autor |
|---|---|---|---|
| 1.0 | Outubro 2026 | Emissão inicial: spike D3, modelo `platform` corrigido, encomendas, reservas, idempotência por intenção, Catálogo AI, reviews, eventos. | Equipa KAMBÁ |
| 1.1 | Outubro 2026 | **Emenda KAM-111** (dicionário canónico): §5.1–§5.2, D-08 (`restrito`); §5.3 e FK, D-01 (`contacts(contact_id)` + `contact_endpoints`); §12, D-05 (dois eventos de pagamento), D-07 (`tenant.approved`) e D-12 (versões desconhecidas falham de forma visível, ADR-009). | Equipa KAMBÁ |
| 1.2 | Outubro 2026 | **Emenda KAM-139** (variantes vivas do dicionário): adopção de `expira_at` em §1.4, §3.3, §4.3, §5.4, §6.4, §6.5 e §13 (8 ocorrências) e de `preco_tipo` em §5.4, §7.1, §8.3 e §12 (8 ocorrências), dicionário §3.3 e emenda 1.12; em §5.5, o papel passa a `kamba_batch` (dicionário §3.2) e a política de RLS a `tenant_iso` (emenda 1.5). A citação histórica do DDL do documento 11 em §5.1 fica como está. | Equipa KAMBÁ |
| 1.3 | Outubro 2026 | KAM-140: §5.2 e §5.3 — **dois DDL inteiros saem** e remetem para `01` §7.1 e §6.2. O de `tenant_channels` era a forma morta completa (omitia dez colunas, duas com contrato escrito noutro sítio); o de `contacts`/`contact_endpoints` divergia da revisão `0003` em quatro pontos, um deles o `consentimento jsonb` que a própria revisão recusou por escrito. §2 (ADR-013), §6.1, §6.2, §6.6 e §10.1 — **um evento de pagamento por caminho**, como o `00` §6.2 manda: o `payment.confirmed` fecha `aguarda_pagamento → paga`, o `payment.manual_confirmed` fecha `pendente_confirmacao → paga`, que estava sem evento nenhum. §5.5 e §11 — o `contact_deks` entra nas tabelas sob RLS, e a ordem de FK passa a ser a que as revisões `0001` e `0003` seguem, que não era a escrita. | Equipa KAMBÁ |
| 1.4 | Outubro 2026 | **KAM-047: o módulo `servicos` deixa de ser lacuna.** §5.7 nasce com o DDL das quatro tabelas do esquema próprio, a restrição de exclusão GiST que torna a sobreposição impossível por construção, a tranca por recurso que a acompanha, o ciclo do hold, a RLS `FORCE` e a matriz de privilégios — fechando a lacuna que o `02` §8.3 registava («onde vive a agenda»). §12 ganha as **três** linhas de marcação (`booking.created`, `booking.cancelled`, `booking.reminder_due`), que o §3.5 do dicionário já tinha entre os trinta e oito tipos do Piloto e que este mapa não tinha. **Três números vêm de execução e não de leitura:** `btree_gist` 1.8 existe na imagem fixada e instala-se sem superutilizador (é `trusted`); 1.000 tentativas concorrentes no mesmo intervalo dão **uma** marcação em ~57 s com zero *deadlocks*, e **486** sem a tranca; e um `CHECK` com subconsulta para validar o fuso é recusado pelo motor (`0A000`), pelo que a validação é um *trigger*. **Duas divergências com o DDL *proposta* do bloco KAM-047, resolvidas a favor do dicionário** (emenda 1.45): `booking_id`/`inicio_at`/`fim_at` contra `id`/`inicio`/`fim`, e `preco_tipo` contra a forma que a emenda 1.12 do dicionário já substituía. **O que fica por decidir:** a cadência do varrimento, e com ela o `p99 ≤ 60 s` do critério 3 (KAM-071); a classe de PII dos três eventos, que o `06` §5 não dá; e a ratificação, que é do fundador. | Equipa KAMBÁ |
| 1.5 | Novembro 2026 | **O `order.reconciliation_issue` sai da tabela do §12, por decisão do fundador a 2026-11-04.** A linha dava-lhe produtor (COM), consumidores (OBS, ops), *payload* (`order_id`, `tipo`) e fase (P), e o evento não existia em mais sítio nenhum: sem contrato publicado, fora dos trinta e oito tipos do §3.5 do dicionário e ausente do `06` §5. Era a **dívida documental 174**, aberta pelo KAM-044 — cujo critério 8 mandava emiti-lo —, que escreveu as duas saídas possíveis e ficou sem credor; a decisão é a saída de o tirar daqui, e a dívida fica riscada. Fica no lugar dele a linha de `platform.order_reconciliation_issues` da revisão `0030`, que é o que a métrica lê, e um ensaio que guarda a decisão. **A proveniência está escrita no corpo:** resposta directa do fundador a esta sessão (a do KAM-044) a 2026-11-04, à pergunta de qual das duas saídas que a dívida 174 escreveu seguir. **E o que a regra (2) do §10.3 perde está escrito no lugar da linha, com o credor medido** — o registo fica na tabela `order_reconciliation_issues`, o sinal é a métrica do §13, e ligar métrica a alerta é o **KAM-080** (SLO no **KAM-082**); até lá a regra não tem caminho de alerta, e isso é a **dívida 177**, aberta nesta emenda. **Nenhuma outra linha desta tabela é tocada**, e a dívida 37 — que descreve esta tabela como um segundo catálogo paralelo ao do `06` §5 — continua aberta: esta emenda tira um evento, não reconcilia os dois catálogos. | Equipa KAMBÁ |
| 1.6 | Novembro 2026 | **KAM-179: o §7.2 passa a dizer de quem é a cotação.** A descrição da `price_quote` escrevia «um preço total para `(sku, qty)`» e **não** dizia que o âmbito inclui o contacto, enquanto o DDL do §5.4 escreve `contact_id NOT NULL` com FK composta e o critério 6 do **KAM-066** exige que o contacto X não leia as `price_quotes` de Y — três fontes, duas leituras. **Decisão do fundador de 2026-11-04: a cotação é por contacto**, e o parágrafo fica com a decisão, a razão que a sustenta (o `emitida_por` já é a coluna de quem a emitiu) e o que a ausência do predicado custava, medido contra um PostgreSQL real. Sem isto, o §7.2 continuava a ser a fonte de onde a leitura errada se re-derivava. O DDL do §5.4 **não** muda: a coluna e a FK já lá estão. | Equipa KAMBÁ |
| 1.7 | Novembro 2026 | **KAM-048: o consumidor do `booking.reminder_due` passa do AGR para o COM, por decisão do fundador.** O §12 atribuía ao AGR «mensagem livre ou *template utility*» — o comportamento que o KAM-048 implementa em `services/com/src/servicos/reminders/`. Enquanto o lembrete não existia a divergência não custava nada; ao implementá-lo, ela produziu dois caminhos com código para falar com o cliente sobre o mesmo evento, com chaves de idempotência diferentes que não se deduplicam. A razão decisiva é o critério 3: com a janela fechada o lembrete leva data e hora, e o texto do AGR não leva números por desenho. A nota sob a tabela diz o que fica por fazer — retirar a acção ao AGR é alterar o comportamento entregue do KAM-038, devolvido ao fundador como caixa no bloco do KAM-048 — e porque é que **hoje** não há duplicado. | Equipa KAMBÁ |
| 1.8 | Novembro 2026 | **KAM-050: a máquina do §6.1 passa a ser a do documento 00.** O diagrama deixa de marcar «extensão proposta» e ganha as transições que o KAM-050 pôs no `order_state_graph` (revisão `0046`): `expirada → paga`, a disputa por `em_disputa`, a entrega falhada atrás da bandeira e o `reembolsada` por registo manual. O §6.2 ganha as quatro linhas correspondentes, o §6.6 diz como as quatro regras estão implementadas e o que fica por fazer (o consumidor do PAY que abre a `refund_cases`, pela decisão (b) do fundador, e o `pagamento_duplicado` na `payment_outbox_map`), e o PA-03-4 regista a única alteração à proposta: a disputa depois da entrega passa por `em_disputa`. | Equipa KAMBÁ |
| 1.9 | Novembro 2026 | **KAM-197:** o parágrafo das regras 3 e 4 do §6.6 deixa de dizer que não se abre `refund_cases` e que a regra 4 só dispara pela segunda cobrança — o PAY abre o caso com o papel `kamba_pay` (revisão `0051`), e o `pagamento_duplicado` passa a chegar ao COM. | Equipa KAMBÁ |
| 1.10 | Novembro 2026 | **KAM-120:** o último item do §17 deixa de ser a tabela *proposta* e passa a descrever a `image_jobs` da revisão `foto_de_produtos` (provisória), com as duas divergências do esboço — as referências do STO em vez do identificador de `media_assets` e o custo em USD em vez de unidade menor inteira — e a finalidade `imagem`. | Equipa KAMBÁ |
| 1.11 | Dezembro 2026 | KAM-277: §6.2, §6.3, §6.4, §7.3, §10.2 e §12 — o stock reserva-se na transacção que cria a encomenda, e sem ele ela não se cria; o `charge.requested` e o `charge.issued`, que nunca tiveram contrato, saem a favor do `payment.reference_issued` que o `06` §5 já dava. O §7.3 (a confirmação do dono) fica marcado fora da primeira onda, e o §12 deixa de dar a confirmação do dono ao `order.created`, que o contrato nunca teve. Decisões do fundador de 2026-12-01, no bloco do KAM-277 (EPIC-05): 1A, 2A, 3A, 8A e 9A, e as emendas ao §6.3, ao §7.3 e a essa linha do §12, autorizadas depois. | Equipa KAMBÁ |
| 1.12 | Dezembro 2026 | KAM-284: §12 — o aviso de paga ao cliente sai do `order.paid`, que sai uma só vez por encomenda, e não do `payment.confirmed`, que desde a revisão `0051` sai também num pagamento em duplicado; o dono continua avisado pelo pagamento. Achado do KAM-277, escrito no bloco do KAM-284. | Equipa KAMBÁ |
| 1.13 | Dezembro 2026 | KAM-289: §6.2, §6.4, §6.5 e §12, autorizados pelo fundador a 2026-12-03 (decisões 1A, 2A, 3A e 4A). A expiração passa a ser do PAY, que reconcilia e escreve `cobranca_expirada`, e do COM, que ao ler o `payment.expired` liberta a reserva e expira a encomenda na mesma transacção; o §6.5 troca o diagrama do varrimento das reservas por este. A regra dos 2 min sai: a reserva da criação espera 24 h 15 min pela referência, e a encomenda que fica sem cobrança cancela-se nesse prazo, com o `motivo` `sem_referencia` e a tranca que o PAY também toma. §12: o `payment.expired` ganha o COM como consumidor, e o produtor do `order.expired` é o COM. | Equipa KAMBÁ (redigido por agente) |
| 1.14 | Dezembro 2026 | KAM-297: §12 — o PAY cancela a referência ainda pagável (`emitida`, antes do `valid_until`) pelo `cancelCharge` (`DELETE /references/{id}`) ao `order.cancelled`, que até aqui o listava sem acção, e ao `order.expired`, que já lha dava. Uma falha do facilitador levanta e o evento repete-se; a encomenda já está cancelada ou expirada, e nada a bloqueia. Proposta do KAM-289, aceite pela coordenação. | Equipa KAMBÁ (redigido por agente) |
| 1.15 | Dezembro 2026 | KAM-257: o local do *object storage* para fotos deixa de estar em aberto: a D6 fechou por SeaweedFS no k3s dos servidores do fundador (decisão dele de 2026-12-05, `00_Arquitectura_Solucao.md` §13.3). | Equipa KAMBÁ |
| 1.16 | Dezembro 2026 | KAM-324: duas divergências com as fontes que mandam, achadas ao mapear os conceitos de negócio. §6.1 e §6.2 — quem leva a encomenda de `aguarda_pagamento` a `pendente_confirmacao` é a **declaração do cliente** (`04` §4.1 e o código: `declarar_pagamento` → `manual_declarar`), e não o dono a declarar «recebi»; o dono confirma depois, pelo valor. §12 — a DLQ é ao fim de **6** tentativas (1 + 5), como fixam o dicionário §3.5 e o `06` §6.4, e não de 5. | Equipa KAMBÁ (redigido por agente) |
| 1.17 | Dezembro 2026 | **KAM-334**: o comentário do `getOfferView` no §3.2 listava cinco campos com o `precoModo` antigo; aponta agora para os onze do dicionário §3.40. Paga a dívida 181 com o §6.2 do `02`. | Equipa KAMBÁ |
| 1.18 | Dezembro 2026 | KAM-381: o §4.1 ganha uma nota a citar o KAM-381 como proposta de fecho da D3 pela opção C, à espera da ratificação do fundador. Nada no §4 muda de estado. | Equipa KAMBÁ (redigido por agente) |
| 1.19 | Dezembro 2026 | KAM-381: a D3 fechou a 2026-12-22 pela opção C, variante `platform`, por decisão do fundador. §1.4, §2 (ADR-003, ADR-006), §3.1, §4.1, §4.5, §10.1 e §14 deixam de dar a opção B como base e o Medusa como Registo do Piloto; o §4.1 diz às claras que a C decidida é o `platform` que já existe, e não o esquema `commerce` que o §4.1 e o §4.5 descreviam, e o esqueleto do §4.5 fica marcado como superado. Sai a nota de proposta da 1.18. O nome deste ficheiro, o campo «Documento» do cabeçalho e as passagens do §3.3, §3.4, §5.1, §5.2, §5.4, §10.2, §10.3, §11, §12, §15 e §16 ficam para o KAM-417. | Fundador (2026-12-22) |

> **Tabela congelada na 1.19.** Desde o KAM-419, cada alteração deste documento regista-se num fragmento de versão sem número, um ficheiro por alteração, em `specs/versoes/docs/tecnica/03_Core_Comercio/`; o cabeçalho fica nesta versão. A regra está em `.claude/rules/fabrica.md`.
