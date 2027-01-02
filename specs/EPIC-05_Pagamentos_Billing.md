# EPIC-05 — Pagamentos e Billing

| Campo | Valor |
|---|---|
| Produto | KAMBÁ (nome de trabalho) — plataforma WhatsApp-native de comércio conversacional para Angola |
| Documento | Epic — Pagamentos e Billing |
| Versão | 1.40 |
| Data | Outubro de 2026 |
| Classificação | Documento de Referência — Interno |
| Documento-fonte | `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` |
| Documentos relacionados | `../docs/tecnica/00_Arquitectura_Solucao.md`, `../docs/tecnica/03_Core_Comercio.md`, `../docs/tecnica/06_Dados_Eventos_Analytics.md`, `../docs/tecnica/08_Seguranca_Conformidade.md`, `../docs/tecnica/evidencia/E2_Pagamentos_Angola.md`, `specs/INDICE.md`, `specs/01_Engineering_Standards_e_Handoff.md`, `specs/EPIC-04_Core_Comercio.md` |

---

## 1. Visão do Epic

O **PAY** é o componente que torna a terceira fundação da KAMBÁ — *dinheiro confirmado só por evento autenticado, com liquidação directa à PME e a plataforma nunca na posse dos fundos* — arquitecturalmente verificável. Entrega a interface `PaymentProvider` (com `verifyCallback` e `reconcile`, sem as quais a regra do ADR-013 não é implementável), o *ledger* `payment_events` *append-only* com escrita só por função, o `ManualProvider` (o único meio de pagamento com que o Piloto pode arrancar, porque o contrato bancário e do facilitador é caminho crítico de papel e não de engenharia), o adaptador do facilitador (ProxyPay, se o contrato existir), a régua e o billing da assinatura da própria KAMBÁ e a detecção de anomalias. Os esquemas SQL são os de `../docs/tecnica/04` §6 e §11; este epic não os reinventa.

O epic existe porque a falha de pagamento em Angola tem um vector documentado e barato: o comprovativo editado (perdas de 500 000 Kz ou mais, com detenção confirmada pela Polícia, `../docs/tecnica/evidencia/E2` §4). Por isso a imagem nunca é prova; o estado `paga` só é alcançável por HMAC verificado, consulta autenticada ao facilitador ou confirmação humana auditada, limitada e com dupla verificação. Os limites do `ManualProvider` (50 000 Kz por pedido, dupla aprovação acima de 20 000 Kz), a régua D+3/D+7/D+10 e a banda cambial de ±5% são **propostas a calibrar no Piloto**; preços do ProxyPay, rate limits, assinatura do callback OPG e prazo de onboarding bancário são **NÃO VERIFICADOS** e cada ticket afectado traz critério de saída. Payouts, escrow, sub-adquirência e comissão sobre transacção ficam fora do Piloto.

Concretiza os ADRs **ADR-004** (plataforma sem fundos; guardas G-1..G-6), **ADR-013** (pagamento só por evento autenticado), **ADR-017** (assinatura primeiro, comissão desligada), **ADR-009** (outbox na mesma transacção), **ADR-010** (pagador por `contact_id`), **ADR-007** (valores e referências vêm da cobrança, nunca do LLM) e **ADR-015** (RLS `FORCE` e classe de tool `money`), com **ADR-011** a manter `origem='plataforma'` no DDL sem correr em produção. **Fase 0:** KAM-052 a KAM-055 (o `payment.manual_confirmed` é parte do gate **KAM-108**). **Fase 1:** KAM-056 a KAM-060, condicionados a **D4** (facilitador), **D8** (enquadramento BNA) e **D10** (canal operacional da KAMBÁ).

---

## 2. Critérios de Saída do Epic

- [ ] Nenhuma cobrança nem encomenda está `paga` sem evento com `authn_ok=true` e `authn_method IN ('hmac_sha256','status_pull','humano_auditado')`: a consulta de consistência diária devolve 0 linhas e o `CHECK confirmar_exige_autenticacao` está activo em produção.
- [ ] `UPDATE`, `DELETE` e `TRUNCATE` sobre `payment_events` falham para `kamba_app` e `kamba_ops`; o `INSERT` só é possível por `append_payment_event`; a cadeia de *hashes* é verificada diariamente e a cabeça exportada.
- [ ] A suite de conformidade de adaptador (`../docs/tecnica/04` §3.5) está verde para o `ManualProvider` e, se o contrato existir, para o ProxyPay RPS; sem ela verde o adaptador não é activável.
- [ ] Callback duplicado ×10 produz 1 efeito; valor ± 1 cêntimo produz `pagamento_divergente`; HMAC inválido não altera estado, devolve 401 e fica registado.
- [ ] `ManualProvider`: pedido acima de `manual_max_minor` é recusado; confirmação com valor ≠ `amount_minor` é rejeitada; acima do limiar de dupla verificação não há `paga` sem segunda aprovação de outro confirmador.
- [ ] Guardas G-1..G-6 testadas: beneficiário = PME (*trigger*), `payout`/`refund` devolvem `NOT_SUPPORTED`, não existe `balance`/`wallet`, `commission_enabled=false`.
- [ ] Fase 0: a demonstração do gate KAM-108 mostra `payment.manual_confirmed` a levar a encomenda a `paga` e o evento consumido pela vertical Serviços sem excepção no core.
- [ ] Alvos de `../docs/tecnica/04` §14 medidos: p95 pagamento → `paga` ≤ 5 s; ack de callback p99 < 500 ms; 0 órfãos abertos > 24 h.
- [ ] Billing: dois ciclos de execução do mesmo período produzem 1 `billing_cycle` e 1 cobrança; a régua suspende no D+10 uma única vez e reactiva na regularização.
- [ ] Cada item NÃO VERIFICADO (D4, D8, D10) tem decisão escrita ou *feature flag* desligada com critério de saída registado no ticket.

---

## 3. Tabela Resumo de Tickets

| ID | Título | Tipo | Estimativa | Prioridade | Dependências |
|---|---|---|---|---|---|
| KAM-052 | Interface PaymentProvider (com `verifyCallback` e `reconcile`) e beneficiário por conta | feature | M | P0 | KAM-003, KAM-008 |
| KAM-053 | Ledger `payment_events` append-only (INSERT por função) e unicidade | feature | L | P0 | KAM-052, KAM-004, KAM-008 |
| KAM-054 | ManualProvider: confirmação humana auditada, limites e dupla verificação | feature | L | P0 | KAM-052, KAM-053, KAM-015, KAM-014, KAM-012 |
| KAM-055 | Eventos `payment.confirmed` e `payment.manual_confirmed` e transição da encomenda | feature | M | P0 | KAM-054, KAM-044, KAM-005, KAM-006 |
| KAM-056 | Adapter ProxyPay: referências, callbacks HMAC, reconciliação e expiração | feature | L | P1 | KAM-052, KAM-053, ext:KAM-103, KAM-013, KAM-010 |
| KAM-057 | Avaliação do segundo facilitador (AppyPay) e matriz de decisão | spike | S | P2 | KAM-052, ext:KAM-103 |
| KAM-058 | Régua de cobrança D+3/D+7/D+10 | feature | M | P1 | KAM-055, KAM-015, KAM-059, ext:KAM-101 |
| KAM-059 | Billing da plataforma: assinatura via PaymentProvider (beneficiário próprio) | feature | L | P1 | KAM-052, KAM-054, KAM-009 |
| KAM-060 | Detecção de anomalias de pagamento (valor divergente, duplicados, padrões) | feature | M | P1 | KAM-053, KAM-054 |
| KAM-175 | Um `DELETE` sem linhas no *ledger* `payment_events` não é recusado: o *trigger* por instrução só cobre o `TRUNCATE` | fix | S | P1 | KAM-053 |
| KAM-197 | PAY: abre a `refund_cases` ao consumir `order.refund_requested` | feature | L | P1 | KAM-050, KAM-053 |
| KAM-277 | O desenho do caminho de produto do pagamento com o ProxyPay: quem cria a cobrança, quem transita e quem reserva o stock | spike | S | P1 | KAM-055 |
| KAM-278 | O serviço de pagamentos em `staging`: o *callback* na borda, o ProxyPay em *sandbox* e a saída de rede | feature | L | P1 | KAM-277, KAM-056, KAM-273, KAM-271, KAM-272, KAM-276, ext:KAM-103 |
| KAM-288 | O papel de base próprio do serviço de pagamentos, antes de `prod` | feature | M | P1 | KAM-278 |
| KAM-289 | A expiração automática da encomenda, da reserva e da cobrança, e o pagamento que chega depois | feature | L | P1 | KAM-278, KAM-279 |
| KAM-297 | O pagamento simulado na *sandbox* para o guião, o *callback* por referência e a rota do cancelamento | feature | M | P1 | KAM-278, KAM-281 |
| KAM-298 | A loja cuja única conta está `suspenso` sai da volta da expiração, e as cobranças dela ficam `emitida` | fix | S | P1 | KAM-288, KAM-289 |
| [KAM-318](tickets/KAM-318.md) | O `ManualProvider` não corre em serviço nenhum: a cobrança manual, a declaração do cliente e a confirmação do dono por WhatsApp | feature | L | P1 | KAM-054, KAM-108, KAM-123, KAM-278, KAM-284 |
| [KAM-368](tickets/KAM-368.md) | O aviso ao dono de um «paguei» perde-se em silêncio com a janela do dono fechada: nem *template*, nem registo, nem entrega quando o dono volta | fix | M | P1 | KAM-318 |
| [KAM-380](tickets/KAM-380.md) | Depois dos avisos de pagamento entregues quando o dono volta, a saudação dele recebe a resposta de recurso «Por aqui trato da sua loja… Prefere falar com uma pessoa?» | fix | S | P2 | KAM-368 |
| [KAM-400](tickets/KAM-400.md) | A escolha do meio de pagamento pelo cliente entre os meios activos da loja, e os textos do pagamento com encomenda e valor | feature | M | P1 | KAM-425, KAM-427, KAM-458 |
| [KAM-401](tickets/KAM-401.md) | Numerário na loja e na entrega: a encomenda reservada até ao levantamento e o recebimento confirmado pelo dono, de forma auditada | feature | M | P1 | KAM-400, KAM-397, KAM-395, KAM-406, KAM-408, KAM-398, KAM-403 |
| [KAM-402](tickets/KAM-402.md) | O comprovativo de transferência: pedido ao cliente, associado à cobrança como evidência que não prova, e os dados bancários estruturados | feature | M | P1 | KAM-318, KAM-384, KAM-458 |
| [KAM-403](tickets/KAM-403.md) | Pagamento recusado e parcialmente recebido, nova tentativa sobre a mesma encomenda, e a expiração das cobranças manuais | feature | M | P1 | KAM-289, KAM-404, KAM-458 |
| [KAM-404](tickets/KAM-404.md) | Reembolsos implantados em staging, pagamento duplicado regularizado, e reconciliação das transferências manuais não identificadas | feature | M | P1 | KAM-197, KAM-060 |
| [KAM-405](tickets/KAM-405.md) | Multicaixa Express (OPG): o pedido de pagamento no telemóvel do cliente, contra sandbox ou duplo, atrás de flag, até ao contrato com o PSP | feature | L | P1 | KAM-278, KAM-400, ext:KAM-103, KAM-403, KAM-458 |
| [KAM-433](tickets/KAM-433.md) | Os limites de dinheiro com saída: o segundo confirmador da loja e a libertação do pagamento retido | feature | M | P1 | KAM-430 |
| [KAM-676](tickets/KAM-676.md) | O dinheiro que os clientes pagaram e ainda não receberam tem um limite por loja | feature | L | P1 | KAM-404, KAM-675 |
| [KAM-439](tickets/KAM-439.md) | O plano que inclui a vertical Serviços, e o plano pago que uma loja pode escolher | feature | S | P1 | KAM-436 |
| [KAM-484](tickets/KAM-484.md) | Quem decide um pagamento retido identifica-se com credencial própria | feature | M | P1 | KAM-433 |
| [KAM-495](tickets/KAM-495.md) | Quando roubam o WhatsApp de quem confirma pagamentos, a operação pára as confirmações dessa loja | feature | M | P1 | KAM-433 |
| [KAM-497](tickets/KAM-497.md) | Quando o dono muda, ou muda de número, os pagamentos por confirmar chegam ao número novo | fix | M | P1 | KAM-495 |
| [KAM-504](tickets/KAM-504.md) | A conta bancária confirmada pelo dono fica à vista de uma pessoa, e não limita a loja sozinha | fix | M | P1 | KAM-402 |
| [KAM-507](tickets/KAM-507.md) | O dono abre o comprovativo e confirma o pagamento no painel, e nenhuma flag se liga sem aquilo de que precisa | fix | S | P1 | KAM-402, KAM-410 |
| [KAM-510](tickets/KAM-510.md) | Com uma parte do pagamento recebida, o cliente e o dono vêem quanto já entrou | fix | S | P2 | KAM-403, KAM-410 |
| [KAM-519](tickets/KAM-519.md) | Confirmar a conta bancária deixa de se bloquear com a troca do dono e com a paragem da loja | fix | S | P2 | KAM-402, KAM-497 |
| [KAM-523](tickets/KAM-523.md) | Quem envia um ficheiro com o pedido já pago tem uma só resposta, e com saída | fix | S | P2 | KAM-384, KAM-402 |
| [KAM-535](tickets/KAM-535.md) | Quem diz «já paguei» com outro pedido acabado de fazer é perguntado de qual fala | fix | S | P2 | KAM-318, KAM-402, KAM-409 |
| [KAM-525](tickets/KAM-525.md) | Depois de confirmar no painel, um valor escrito no WhatsApp não confirma o pedido de outro cliente | fix | S | P1 | KAM-403, KAM-410 |
| [KAM-533](tickets/KAM-533.md) | Os pagamentos são verificados todos os dias, e uma anomalia chega a uma pessoa | fix | M | P1 | KAM-053, KAM-060, KAM-484 |
| [KAM-534](tickets/KAM-534.md) | A mensalidade da loja cobra-se, avisa-se e regulariza-se sem ninguém se lembrar dela | feature | L | P2 | KAM-058, KAM-059, KAM-439, KAM-483, KAM-484, KAM-530 |
| [KAM-554](tickets/KAM-554.md) | Um cliente cujo dinheiro entrou e não pagou o pedido fica a sabê-lo, e a loja sabe quando já não há stock | fix | S | P1 | KAM-399, KAM-404 |
| [KAM-555](tickets/KAM-555.md) | Quem muda de meio de pagamento e paga pela referência antiga fica com o pedido pago, e não paga outra vez | fix | S | P1 | KAM-289, KAM-400 |
| [KAM-584](tickets/KAM-584.md) | Um «já paguei» com dois pedidos possíveis pergunta qual, e a resposta diz o número | fix | S | P1 | KAM-401 |
| [KAM-605](tickets/KAM-605.md) | Numa loja parada nada convida o cliente a escrever, e quem já transferiu não pára sem resposta | fix | M | P2 | KAM-534 |
| [KAM-645](tickets/KAM-645.md) | Ao registar uma parte do pagamento, o dono lê quanto registou e quanto já recebeu | fix | S | P3 | — |

---

## KAM-052 — Interface PaymentProvider (com `verifyCallback` e `reconcile`) e beneficiário por conta

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 0 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | M |
| Dependências | KAM-003, KAM-008 |
| Bloqueia | KAM-045, KAM-046, KAM-053, KAM-054, KAM-056, KAM-057, KAM-059 |
| Responsável sugerido | Arquitecto de Plataforma |
| Documentos de referência | `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` (§3, §6.2, §10.2, §10.4), `../docs/tecnica/00_Arquitectura_Solucao.md` (ADR-004, ADR-011, ADR-013), `../docs/tecnica/evidencia/E2_Pagamentos_Angola.md` |

### Contexto
O contrato de quatro métodos do doc 00 §4 (`createCharge`, `status`, `refund`, `payout`) não permite verificar a autenticidade de um callback nem reconciliar um pagamento perdido; a PA-04-1 acrescenta `verifyCallback`, `listUnacknowledged`, `acknowledge`, `cancelCharge` e `capabilities`. A interface é uma costura definitiva (princípio 8): fixa-se agora, os adaptadores engrossam por fase. A conta de pagamento passa a ter beneficiário explícito (PA-04-4), o que torna o ADR-004 verificável e permite à KAMBÁ cobrar a própria assinatura sem activar o tenant `platform` (vedado por D2).

### Objectivo
Entregar o pacote `pay-core` com a interface completa, `ProviderCapabilities`, registo de adaptadores com regras de activação, a tabela `payment_accounts` (DDL de `../docs/tecnica/04` §6.2) com o *trigger* de beneficiário (G-1), as *flags* G-2 e o *harness* reutilizável da suite de conformidade.

### Critérios de Aceitação
- [x] A interface TypeScript contém os 8 métodos de `../docs/tecnica/04` §3.1 e os tipos `Minor = bigint`, `Metodo`, `ChargeResult`, `ProviderErr`; um *lint* falha o *build* se um montante for `number` ou vírgula flutuante em qualquer ficheiro de `pay-core`.
- [x] O registo recusa activar um adaptador com `callbackAuth='none'` e `statusQuery=false` (erro `ADAPTER_CANNOT_CONFIRM`), excepto adaptadores só de confirmação humana (`ManualProvider`), e recusa chamar uma capacidade não declarada.
- [x] `refund` e `payout` de qualquer adaptador devolvem `NOT_SUPPORTED`; com `payouts_enabled=true` sem adaptador marcado `psp_licenciado` o serviço não arranca (teste de arranque).
- [x] A migração cria `payment_accounts` conforme §6.2, é reversível (inversa testada) e o índice `payment_accounts_um_ativo` impede 2 contas activas do mesmo `provider` para um tenant.
- [x] O *trigger* `assert_beneficiary` rejeita: cobrança de encomenda cuja conta tem `tenant_id` ≠ `tenant_id` da cobrança; conta `plataforma_receita_propria` usada numa encomenda; conta partilhada entre dois tenants (3 testes).
- [x] A verificação de arranque G-4 falha se alguma conta de `tenant` apontar para uma entidade EMIS da KAMBÁ (lista de entidades da KAMBÁ em configuração).
- [x] A coluna `credenciais_ref` só aceita caminho do cofre; um teste de varrimento de colunas e fixtures por padrões de segredo devolve 0 ocorrências.
- [x] A transição de `payment_accounts.estado` (`nao_iniciado` … `ativo`/`revogado`, §10.2) é uma função pura; `nao_iniciado → ativo` é rejeitada e `teste_sandbox_ok → ativo` exige o sinal «primeira cobrança real conciliada».
- [x] O *harness* expõe os 10 casos obrigatórios de `../docs/tecnica/04` §3.5 como testes parametrizáveis por adaptador e um `FakeProvider` passa todos.

### Detalhes Técnicos
- **Componentes:** PAY, TEN. Módulos `services/pay/src/provider/{types,registry,capabilities}.ts`, `services/pay/src/accounts/`, `migrations/NNNN_payment_accounts.sql`, `services/pay/test/conformance/` (*harness*).
- **Regra de activação (pseudocódigo):** `activate(adapter) { if (!adapter.humanOnly && adapter.capabilities.callbackAuth !== 'hmac' && !adapter.capabilities.statusQuery) throw AdapterCannotConfirm; if (!conformance.green(adapter.id)) throw ConformanceRequired; }`. O campo `humanOnly` é uma extensão mínima a `ProviderCapabilities`; regista-se na revisão.
- **Ordem de migração** (`../docs/tecnica/04` §6): `…orders_mirror → payment_accounts → payment_charges → payment_events`. `payment_accounts` só referencia `tenants`; as FK para `orders_mirror` são acrescentadas por KAM-055 e a de `billing_cycles` por KAM-059.
- RLS `FORCE` em `payment_accounts` por `tenant_id` (nulo para a conta da KAMBÁ, acessível só ao papel de billing). `webhook_token` gerado na aplicação, opaco, 32 bytes aleatórios.
- Notas: `iec`, `pos_id` e `entidade` são identificadores EMIS da PME; o prazo e os requisitos bancários para os obter são NÃO VERIFICADOS (D4/KAM-103) e não bloqueiam este ticket.

### Testes Requeridos
- Unit: registo e regras de activação; função de transição de `estado`; conversão `Minor` ↔ `decimal2`/`inteiro_kz`.
- Integração (Postgres real): *trigger* G-1 (3 casos), RLS cruzada (tenant A não lê contas de B), migração aplicar/reverter.
- Contrato: `FakeProvider` contra o *harness* da suite §3.5.
- Segurança: varrimento de segredos em colunas e fixtures; arranque com `payouts_enabled=true`.

### Definition of Done
- [x] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] Plataforma sem fundos (ADR-004): G-1, G-2 e G-4 verificados por teste; sem `balance`, `wallet` nem `escrow` no código ou na UI.
- [x] Isolamento de tenant: RLS `FORCE` em `payment_accounts` e caso novo na suite cruzada (KAM-066).
- [x] Sem segredos em código, logs ou colunas; `credenciais_ref` só aponta ao cofre.
- [x] Migração reversível com inversa testada; dependências fixadas; cobertura do módulo de dinheiro ≥ 90%.
- [ ] Dois revisores (P0 de dinheiro); decisão sobre `humanOnly` registada no PR.

### Verificação dos Critérios de Aceitação

Uma linha por critério, com a prova nomeada. Os comandos e os resultados estão no
corpo do PR; o que esta tabela dá é **onde** a propriedade se mede.

| # | Critério | Estado | Prova |
|---|---|---|---|
| 1 | Os 8 métodos de §3.1, os tipos `Minor`/`Metodo`/`ChargeResult`/`ProviderErr`, e um *lint* que falha o *build* com `number` ou vírgula flutuante | **satisfeito** | Os oito estão na `interface PaymentProvider` de `packages/core-ts/src/pagamentos/tipos.ts`, e `Minor = bigint`. O *lint* é o `tools/money_lint`, no **gate 2** (`make money-lint`, dentro de `ci-2`, que o CI corre) — e não num *job* novo, porque isso acrescentaria um contexto exigido ao *ruleset* de `main`, que é alteração de regra de bloqueio. **Seis regras, com canário de treze negativas e sete positivas**, e o canário corre no gate e não só num `unittest`. **Cinco formas passavam o lint e foi uma revisão adversarial a medi-las**: a conversão dentro de um literal de *template*, o separador de milhares num decimal (`50_000.00` — o estilo da casa era o que cegava o lint), o expoente, o `+` unário — que estava na *docstring* e não estava implementado — e o `number` por asserção e por tipo de retorno. **Nota de letra:** o critério diz «falha o *build*» e isto é o gate 2 (tipos), não o gate 1 (*build*). Bloqueia de facto |
| 2 | O registo recusa activar quem não pode confirmar (`ADAPTER_CANNOT_CONFIRM`), excepto `ManualProvider`, e recusa chamar capacidade não declarada | **satisfeito** | `registo.ts`, com `activar` e `chamar`. **Implementa-se a regra dos *Detalhes Técnicos* (`callbackAuth !== 'hmac'` e sem `statusQuery`) e não a do critério**, e a diferença é o `desconhecido`: o AppyPay está em NÃO VERIFICADO na matriz do §3.2 e activava-se pela letra. O §3.4 já manda tratar o desconhecido como `none` por escrito, e o princípio 1 do §2 é *fail closed*; o conjunto recusado **contém** o do critério. Dívida **151**. **Duas correcções da revisão adversarial:** o `capabilities.metodos` **não era lido por linha nenhuma de produção** — medido, `createCharge` aceitava `cod` num adaptador que só declara `referencia`, e um pedido de pagamento à entrega recebia uma referência Multicaixa —, e a dispensa do `humanOnly` era **auto-atribuída**, isto é, a guarda do ADR-013 desligava-se com uma linha nas capacidades do adaptador que ela devia medir. Entram `suporta()`/`cobrar()` e a `PoliticaDeActivacao` com listas fechadas |
| 3 | `refund` e `payout` devolvem `NOT_SUPPORTED`; com `payouts_enabled=true` sem `psp_licenciado` o serviço não arranca | **satisfeito** | `chamar` **devolve** a recusa (não lança) e o adaptador nunca é chamado — a G-2 a morder no registo. A primeira versão lançava, e a revisão adversarial apanhou a divergência: o critério escreve «devolvem» e o §3.1 tipa o retorno, pelo que o `RefundResult` ficava inalcançável pelo caminho recomendado. A G-2 passa a morder também na **declaração**: `refund: true` ou `payout: true` recusam a activação (o §10.4 tem dois mecanismos e só o segundo estava imposto). O teste de arranque é `pagamentos.arranque.test.ts`, «com payouts_enabled=true e sem psp_licenciado, o serviço não arranca» → `PAYOUTS_SEM_PSP_LICENCIADO`. **A lista de PSP reconhecidos está vazia e só D8 a abre**, pelo que a *flag* ligada recusa sempre; o caminho positivo mede-se com uma política explícita |
| 4 | A migração cria `payment_accounts` conforme §6.2, é reversível, e `payment_accounts_um_ativo` impede 2 contas activas do mesmo `provider` | **satisfeito** | Revisão `0027`, com `down_revision = "0026"`. **Uma divergência face ao §6.2, e é a única:** `beneficiary_kind` é `pme` e não `tenant`, porque o dicionário §3.4 fecha o domínio e o gate 3b recusa o valor do documento — medido, dezanove achados sobre uma migração copiada à letra. Dívida **149**. A inversa é o `TestDowngradeDa0027`, que desce a `0026`, exige que a tabela, a função, o índice e a política **desapareçam**, e sobe outra vez. O índice é o `TestIndiceUnicoParcial`, com cinco ensaios: dois activos recusados, o predicado a ser **dois** estados e não um, o par livre depois de `revogado`, dois tenants com o mesmo `provider`, e — o que fica dito para não parecer descuido — que o índice **não** limita a KAMBÁ a uma conta própria, porque um índice único do PostgreSQL não considera dois `NULL` iguais |
| 5 | O *trigger* `assert_beneficiary` rejeita os três casos (3 testes) | **satisfeito** | `TestGuardaDoBeneficiario`, contra PostgreSQL real, com os três nomeados: `test_caso_1_encomenda_com_conta_de_outro_tenant_e_recusada`, `test_caso_2_conta_da_plataforma_numa_encomenda_e_recusada` e `test_caso_3_a_conta_nao_e_um_recurso_partilhado_entre_tenants` — este **com dois tenants e não um**, porque provar que a conta de A recusa a cobrança de B uma vez não prova que ela não é um recurso partilhado; provar que recusa B **e** C prova. Mais o caminho feliz (sem ele os três podiam estar a recusar tudo) e o billing numa conta de PME. **O *trigger* liga-se a uma tabela de ensaio com a forma da `payment_charges`**, que é do KAM-055: o que corre é a função que vai para produção, com contas reais e recusas reais do servidor; o que falta é a tabela a que ela se vai ligar. É o recurso que o `test_x05_catalogo.py` já usa, e é mais honesto do que não medir |
| 6 | A verificação de arranque G-4 falha se alguma conta de `tenant` apontar para uma entidade EMIS da KAMBÁ | **satisfeito** | `verificarG4` em `arranque.ts`, com a lista em `config/kamba_emis.yaml` e espelhada em TypeScript (confrontadas **como texto** por ensaio, o desenho do `config/meta_rates.yaml`). **As três listas estão vazias e o estado é NÃO VERIFICADO** (D4, KAM-103): com elas vazias a guarda passa sempre, e é um zero que não diz nada. Por isso a lista é um **parâmetro sem omissão** — a revisão adversarial mostrou que a omissão fazia a guarda ler a constante compilada, pelo que editar o YAML não mudava nada no serviço a correr — e há **controlo positivo**: `recusa uma conta de pme que aponte para a entidade da KAMBÁ`, e os três identificadores medidos um a um. Mais o lado que não se pode recusar: a conta de receita própria **com** a entidade da KAMBÁ passa, senão o KAM-059 era impossível |
| 7 | `credenciais_ref` só aceita caminho do cofre; o varrimento de colunas e fixtures devolve 0 | **satisfeito** | A forma está no `CHECK` da revisão **e** é a mesma expressão do `SecretRef` do KAM-010, confrontadas como texto (`test_a_forma_do_credenciais_ref_e_a_do_secretref`). Os valores recusados são as formas em que um segredo chega de facto — PEM, `base64` com enchimento, maiúsculas, espaços, 300 caracteres — e montam-se por **concatenação**, porque o *gate* 9 recusou o *commit* da primeira versão deste ensaio, com razão: um literal com prefixo de fornecedor é indistinguível de uma chave viva para quem varre, e o remédio errado era declarar o ficheiro em `ci/secrets-allow.yaml`. O varrimento é o `TestSemSegredosNasColunas`, e corre com os **padrões do gate 9** e não com uma segunda lista escrita à mão: as onze colunas de texto de uma conta completa, mais as *fixtures* (o próprio ficheiro), mais o **controlo positivo** que exige que o varrimento veja uma chave de API. `scan_secrets tree` limpo em 1501 ficheiros |
| 8 | A transição de `estado` é função pura; `nao_iniciado → ativo` rejeitada; `teste_sandbox_ok → ativo` exige o sinal | **satisfeito** | `estados.ts`, função pura (`test_e_pura`). A tabela é a do `stateDiagram-v2` do §10.2 e **nenhuma a mais**: o ensaio percorre os 81 pares `(estado, gatilho)` e exige que os **72** que o diagrama não tem sejam recusados. `nao_iniciado → ativo` é recusada por **ausência de aresta** e não por caso especial. O sinal é exigido **só** naquela aresta, e isso mede-se nos dois sentidos — sem o sinal recusa, com `false` recusa, e a regularização `suspenso → ativo` **não** o pede, senão uma PME regularizada ficava travada. **Uma correcção da revisão adversarial:** o `podeCobrar` devolvia só `ativo`, duas linhas abaixo de uma constante que dizia o contrário, e com isso **nenhuma conta chegava a `ativo`** — a transição exige uma cobrança real, que ele recusava em `teste_sandbox_ok`. Um impasse que só aparecia com a primeira PME. `suspenso → revogado` não existe no diagrama e fica na dívida **152** |
| 9 | O *harness* expõe os 10 casos de §3.5 parametrizáveis por adaptador, e o `FakeProvider` passa todos | **satisfeito** | `conformidade.ts`, com `CASOS` de **dez** entradas, contadas por ensaio e confrontadas com a transcrição do §3.5 pela ordem do documento. O `FakeProvider` passa os dez. **E o caso que mede autenticidade foi reescrito, porque a primeira versão não media nada:** uma revisão adversarial construiu dois adaptadores obviamente defeituosos — um que não verifica assinatura nenhuma e um que verifica HMAC e **ignora a conta** — e mediu que os dois passavam os dez casos e eram activados; reproduzido, o primeiro aceita um callback forjado sem chave. A causa era estrutural: o caso recebia a mutação **de quem estava a ser medido**. Passa a exigir a recusa de um callback **genuinamente assinado para outra conta**, que é agnóstica ao formato e mata os dois, e os dois ficam como ensaio permanente. **Os dez casos têm canário** (eram cinco), com ensaio a exigir que nenhum fique sem — e foi um canário a descobrir que o caso 2 estava vazio. O caso 2 passa a medir a divergência de ±1 **contra a cobrança**, que é o que o §3.5 nomeia; o caso 7 conta as cobranças criadas no facilitador; e o `status()` deixou de ser um memorando do callback, que tornava o caso 10 tautológico |

#### Verificação do Definition of Done

| Caixa | Estado | Nota |
|---|---|---|
| Todos os Critérios de Aceitação satisfeitos e demonstráveis | **satisfeito** | Os nove acima, cada um com prova nomeada. Duas divergências face à letra ficam declaradas e não escondidas: a regra de activação segue os *Detalhes Técnicos* e não o critério 2 (dívida 151), e o `beneficiary_kind` segue o dicionário e não o §6.2 (dívida 149) |
| Plataforma sem fundos (ADR-004): G-1, G-2 e G-4 verificados por teste; sem `balance`, `wallet` nem `escrow` | **satisfeito** | G-1 no `TestGuardaDoBeneficiario` (contra PostgreSQL) e em `pagamentos.contas.test.ts`; G-2 e G-4 em `pagamentos.arranque.test.ts`, as duas a **recusar o arranque** e as duas com controlo positivo. Os três nomes não existem: o `money_lint` recusa-os neste directório (regra `sem_fundos`, com canário) e o `test_nao_ha_colunas_de_dinheiro_nem_saldos` recusa `%saldo%`, `%balance%`, `%_minor` e `%_kz` em `platform` — a `payment_accounts` **não tem coluna de dinheiro nenhuma**, e isso é a G-3 e não uma omissão. Verificado por `grep` independente na revisão adversarial: três ocorrências na árvore, todas legítimas |
| Isolamento de tenant: RLS `FORCE` em `payment_accounts` e caso novo na suite cruzada (KAM-066) | **satisfeito** | `rls.enable_tenant_rls("payment_accounts")`, que emite `ENABLE`, `FORCE` e a política `tenant_iso`. A tabela entra no X-03, X-04 e X-05 do **gate 6** sem ninguém a declarar (a descoberta é pelo catálogo), e o que se declarou foram as três listas fechadas: a da descoberta, a de políticas — **uma** e não duas, porque «políticas permissivas somam-se por OU» — e a dos nomes com `tenant_iso`. A receita de sementes é `_payment_account`, com `escrita_do_papel=False`, porque o `kamba_app` **lê e não escreve**: nesta tabela o X-03/X-04 troca «a política recusa a escrita» por «o privilégio nem existe», que é mais forte. A suite cruzada ponta a ponta é o **KAM-066** e continua a ser dele |
| Sem segredos em código, logs ou colunas; `credenciais_ref` só aponta ao cofre | **satisfeito** | O critério 7 acima, mais `scan_secrets tree` limpo em 1501 ficheiros — e o *gate* 9 **recusou** o primeiro *commit* deste ticket, duas vezes, o que é a prova de que ele morde sobre esta árvore. Nada se declarou em `ci/secrets-allow.yaml`: as formas de ensaio montam-se por concatenação e um local chamou-se `emitido` em vez do nome óbvio, porque o padrão `atribuicao` não distingue um literal de uma chamada de função. Nenhum valor de segredo em coluna nenhuma, medido com os padrões do gate 9 |
| Migração reversível com inversa testada; dependências fixadas; cobertura do módulo de dinheiro ≥ 90% | **satisfeito** | A inversa é o `TestDowngradeDa0027` (critério 4). **Nenhuma dependência nova**, em Node ou em Python: o módulo usa o `node:crypto` da biblioteca padrão e o `money_lint` só a biblioteca padrão do Python — pelo que não há *lockfile* a mexer nem SBOM a crescer. A cobertura é a do estrato `critico` do `ci/thresholds.yaml`, que já tinha o padrão `pagamentos` a 90% escrito «para os tickets que os vão criar (KAM-052 em diante)»: **não se acrescentou padrão nenhum**, e este directório é o dia em que ele começa a morder. **Medido à parte, por ficheiro, e a razão fica dita:** o `coverage_gate.py` agrega **por estrato**, pelo que passar o gate 4 não prova que este módulo esteja acima de 90% — a medição independente da revisão adversarial deu **96,00% de linhas** no módulo |
| Dois revisores (P0 de dinheiro); decisão sobre `humanOnly` registada no PR | *(caixa vazia)* — **não satisfeito** | **Metade cumpre-se e a outra não, e a caixa fica vazia por causa da que não cumpre.** A decisão sobre o `humanOnly` **está registada no PR**, como os *Detalhes Técnicos* mandam, e com o acrescento que a revisão levantou (A22): a recusa `HUMAN_ONLY_INCOERENTE` é uma recusa **nova** que o bloco não tem, e a dispensa passou a ser uma lista fechada em vez de um booleano que o adaptador se atribui. **Os dois revisores não existem:** nesta fase funde-se com CI verde sem esperar revisão humana (decisão do fundador), e uma revisão adversarial é **evidência, não é um revisor** — ela mede, não assina. Há uma, independente, com 23 achados CONFIRMADO, registada em `../docs/analises/ANALISE-41-interface-paymentprovider.md`. **E diz-se por extenso, porque é informação que o fundador pode querer usar:** este é um ticket **P0 de dinheiro** e o critério pede dois revisores **explicitamente** — é um dos poucos do conjunto que o faz. Esconder isso atrás de «não há revisores nesta fase» seria pior do que a caixa vazia. O mesmo vale para a nota do `ci/thresholds.yaml`, que escreve «alterar este ficheiro pede dois revisores»: este ticket **não** o alterou, pelo que a questão não se põe aqui |

### Handoff para Claude Code

```text
És o executor do ticket KAM-052 da KAMBÁ. Lê specs/EPIC-05_Pagamentos_Billing.md (bloco KAM-052),
docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md (§3.1, §3.5, §6.2, §10.2, §10.4) e ADR-004/011/013.
Objectivo: pacote pay-core com a interface PaymentProvider completa (8 métodos), ProviderCapabilities,
registo com regras de activação, tabela payment_accounts com trigger assert_beneficiary (G-1),
flags G-2 e o harness da suite de conformidade (§3.5).
- Minor é bigint; sem floats em montantes; refund/payout => NOT_SUPPORTED.
- Adaptador sem HMAC e sem statusQuery não confirma (excepto humano-only).
- credenciais_ref guarda caminho do cofre, nunca o segredo. RLS FORCE. Migração reversível.
Não expandas escopo: ledger (KAM-053), ManualProvider (KAM-054) e ProxyPay (KAM-056) são tickets próprios.
Testes: unit, integração (trigger, RLS, migração), contrato (FakeProvider). PR com o template (§7).
```

---

## KAM-053 — Ledger `payment_events` append-only (INSERT por função) e unicidade

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 0 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | L |
| Dependências | KAM-052, KAM-004, KAM-008 |
| Bloqueia | KAM-054, KAM-056, KAM-060, KAM-175, KAM-197, KAM-533 |
| Responsável sugerido | Engenheiro de Pagamentos |
| Documentos de referência | `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` (§5, §6, §7, §8), `../docs/tecnica/06_Dados_Eventos_Analytics.md` (§6.1), `../docs/tecnica/08_Seguranca_Conformidade.md` (§3.3, §4.5), ADR-009, ADR-013, ADR-015 |

### Contexto
O DDL do doc 11 tinha `UNIQUE (provider, referencia)` (mistura *dedupe* com estado), `estado` + `boolean` na mesma linha, `valor_kz int` e nenhum mecanismo contra `UPDATE`/`DELETE`; `../docs/tecnica/04` §6.1 corrige-o. O ledger regista factos (`pagamento_recebido`) e decisões (`pagamento_confirmado`, `pagamento_divergente`) separadamente; o estado é derivado e vive em `payment_charges`, a única tabela mutável de PAY. Os docs 00 e 08 falam em `callback_hmac_ok`; o campo canónico é `authn_ok` com `authn_method`.

### Objectivo
Implementar `payment_charges`, `payment_callbacks_inbox` e `payment_events` com imutabilidade por privilégios e *triggers*, a função `append_payment_event` (único caminho de escrita, projecta o estado e escreve no *outbox*), `next_state`, `rebuild_charge_state`, a cadeia de *hashes* com verificação diária e o *handler* genérico `POST /hooks/pay/{provider}/{webhook_token}` que grava no *inbox* antes de qualquer 2xx.

### Critérios de Aceitação
- [x] `UPDATE`, `DELETE` e `TRUNCATE` em `payment_events` falham como `kamba_app` e como `kamba_ops` (3 testes); `INSERT` directo como `kamba_app` falha por permissão e `SELECT * FROM append_payment_event(...)` funciona.
- [x] Inserir `pagamento_confirmado` com `authn_ok=false`, ou com `decisao='rejeitada'`, é rejeitado pelo `CHECK`; a função recusa também se `valor_minor ≠ amount_minor` ou `account_id` difere da cobrança, mesmo que o `CHECK` passe.
- [x] Dois eventos do mesmo `(provider, account_id, referencia, tipo_evento)` recebem `sequencia` 1 e 2; 20 chamadas concorrentes sobre a mesma cobrança produzem sequências 1..20 sem lacunas (`FOR UPDATE`).
- [x] O mesmo `provider_event_id` num `pagamento_recebido` duas vezes produz 1 linha no ledger e o recibo `duplicado` (G7); a mesma referência em duas contas (entidades) distintas é aceite.
- [x] `next_state` cobre todas as transições de `../docs/tecnica/04` §7.1 e rejeita as restantes; um teste de propriedade com 1 000 sequências aleatórias válidas mostra `rebuild_charge_state(c)` igual a `payment_charges.estado`.
- [x] `row_hash = sha256(prev_hash ‖ campos canónicos)`; alterar um byte com superutilizador num teste faz o *job* `verify_ledger_chain` falhar e alertar; a cabeça da cadeia é exportada diariamente via `StorageProvider` (*fake* em teste).
- [x] Token desconhecido devolve 404 uniforme com recibo `token_desconhecido`; HMAC inválido devolve 401, deixa `payment_callbacks_inbox.estado='hmac_invalido'` e `sig_ok=false` e escreve 0 linhas em `payment_events`; o corpo é durável antes do 2xx; ack p99 < 500 ms a 50 pedidos/s.
- [x] A escrita no `events_outbox` ocorre na mesma transacção: uma falha forçada no *outbox* reverte também a linha do ledger.
- [ ] A vista `v_payment_events_audit` expõe `callback_hmac_ok = (authn_method='hmac_sha256' AND authn_ok)` para os alvos de `../docs/tecnica/08` §14.

### Detalhes Técnicos
- **Componentes:** PAY, EVT. DDL exactamente o de `../docs/tecnica/04` §6.2 (`payment_charges`, `payment_callbacks_inbox`, `payment_events`, `deny_mutation`, índices `payment_events_entrega_uq`, `payment_charges_ref_uq`, `payment_charges_activa_uq`).
- **As três colunas de dinheiro deste ticket estão ratificadas, e a ratificação chegou depois delas.** A allowlist `EM_UNIDADE_MENOR` de `db/tests/test_catalogo.py` (*gate* 8) — onde este ticket inscreveu `payment_charges.amount_minor`, `payment_events.valor_minor` e o `valor_minor` da vista `v_payment_events_audit` — foi **ratificada pelo fundador a 2026-11-03**: KAM-172, [`../docs/adr/ADR-L008-allowlist-de-colunas-em-unidade-menor.md`](../docs/adr/ADR-L008-allowlist-de-colunas-em-unidade-menor.md). Este ticket fundiu **no mesmo dia** da decisão (`94bd634`, `2026-11-03 09:25:39 +0100`) e escreveu as três entradas com a pergunta **escrita como aberta** no próprio `EM_UNIDADE_MENOR`; o ADR-L008 cobre-as, e nenhuma se mexe. **A ordem dentro do dia é INDICIO e não se afirma:** o *commit* tem hora, a decisão tem data e não hora, e nada no registo as ordena — o que vale sem a ordem é o que importa, e basta. O que fica a valer para quem vier depois: coluna nova em `platform` com `*_minor` paga a sua linha com a razão pela qual **não é um saldo**, em `bigint` e nos **dois sentidos**; `saldo`, `balance` e `_kz` continuam proibidos **sem excepção**, com canário que o prova.
- `order_id` e `billing_cycle_id` ficam sem FK nesta migração (`CHECK` de exclusividade mantém-se); KAM-055 acrescenta a FK para `orders_mirror` e KAM-059 a de `billing_cycles`.
- **Fluxo do worker** (`../docs/tecnica/04` §5.1): `inbox.insert → verifyCallback → 2xx`; o worker avalia G2–G7 e escreve `pagamento_recebido` + `pagamento_confirmado`/`pagamento_divergente`. Sem assinatura (OPG, EMIS) o callback é só dica e segue `status_pull`.
- O tipo de evento de *outbox* sai de uma tabela de mapeamento `(tipo_evento, authn_method) → tipo EVT` que KAM-055 preenche; aqui testa-se com um mapeamento de teste.
- O *handler* corre no serviço `pay` atrás do GWY; o papel `kamba_pay_hooks` (estreito) resolve `webhook_token → account` antes de existir contexto de tenant.
- RLS `FORCE` em `payment_charges` e `payment_events` (`tenant_id`); o *inbox* não tem `tenant_id` e só é acessível pelo papel estreito.

### Testes Requeridos
- Unit: `next_state`, cálculo de `row_hash`, canonicalização de campos.
- Integração (Postgres real): privilégios, *triggers*, concorrência (20 sessões), RLS cruzada, migração reversível.
- Propriedade: reconstrução do estado a partir do ledger.
- Contrato: o *handler* contra os casos de `../docs/tecnica/04` §3.5 com um `FakeProvider` (HMAC adulterado, duplicado ×10, fora de ordem).
- Carga: ack p99 do *handler*.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] Pagamento só por evento autenticado: não existe caminho de código que escreva `paga` fora de `append_payment_event`.
- [x] Idempotência: duplicados ×10 produzem 1 efeito; chaves `provider_event_id` e `sequencia` testadas.
- [x] Isolamento: RLS `FORCE` e caso novo na suite cruzada; `SECURITY DEFINER` apenas em `append_payment_event`, na lista aprovada.
- [ ] Privacidade: `payload` redigido sem PII; referências mascaradas em logs; sem telefone.
- [ ] Observabilidade: métricas `callback_ack_ms`, `payment_events_total{tipo}`, alerta de HMAC inválido por conta.
- [ ] Migração reversível; cobertura ≥ 90%; dois revisores.

### Verificação dos Critérios de Aceitação

Uma linha por critério, com a prova nomeada. Os comandos e os resultados estão no
corpo do PR; o que esta tabela dá é **onde** a propriedade se mede.

| # | Critério | Estado | Prova |
|---|---|---|---|
| 1 | `UPDATE`, `DELETE` e `TRUNCATE` em `payment_events` falham como `kamba_app` e como `kamba_ops` (3 testes); `INSERT` directo como `kamba_app` falha por permissão e `SELECT * FROM append_payment_event(...)` funciona | **satisfeito, com uma substituição declarada** | `TestPrivilegiosDoLedger` e `TestNemOSuperutilizador` em `db/tests_pagamentos/test_porta.py`, contra PostgreSQL real. **O `kamba_ops` não existe nesta base** — os papéis são oito (`db/bootstrap.py`) e o dicionário §3.2 registra `kamba_ops` como **variante proibida**, pelo que criá-lo contradizia o canon. As três mutações correm contra `kamba_app`, `kamba_batch` (que tem `BYPASSRLS`, e é portanto o mais forte dos três) e `kamba_audit` (o papel de ops que existe), e **mais uma via que o critério não pede**: o superutilizador, que é o único que os `REVOKE` não prendem e que o `deny_mutation` recusa na mesma. O `INSERT` directo dá `42501` **antes** de qualquer `CHECK`, e a linha do ensaio é deliberadamente válida em tudo o mais para que a razão da recusa seja o privilégio e não o conteúdo. A chamada legítima é `SELECT * FROM`, como o critério escreve, em `test_a_porta_funciona_como_app` |
| 2 | Inserir `pagamento_confirmado` com `authn_ok=false`, ou com `decisao='rejeitada'`, é rejeitado pelo `CHECK`; a função recusa também se `valor_minor ≠ amount_minor` ou `account_id` difere da cobrança, mesmo que o `CHECK` passe | **satisfeito** | **As duas metades têm ensaio separado, e é o que o «mesmo que o `CHECK` passe» exige.** A função: `TestNaoHaSegundaPorta`, com `test_a_porta_recusa_confirmar_sem_autenticacao`, `test_a_porta_recusa_valor_diferente_do_da_cobranca` e `test_a_porta_recusa_conta_diferente_da_da_cobranca` — esta última é a mais importante das três, porque **nenhum `CHECK` a pode fazer**: nenhuma restrição de `payment_events` consegue ler o `amount_minor` da `payment_charges`. O `CHECK` sozinho: `TestOsCheckMordemSozinhos`, com `INSERT` directo pelo superutilizador, que é a única via que resta — sem `INSERT` concedido, nenhum caminho da aplicação chega lá, e um `CHECK` nunca exercitado é um `CHECK` que ninguém sabe se está a valer. Inclui o `humano_exige_actor` e o `payment_events_um_sujeito`, com a sonda positiva de cada um. **E uma terceira recusa que a revisão adversarial mediu como contornável:** `p_account_id => NULL` saltava o G2 **em silêncio** — `NULL <> x` avalia a `NULL`, o `IF` não disparava, e o `INSERT` gravava o `account_id` da própria cobrança, pelo que não havia `NOT NULL` que o apanhasse depois. O predicado é agora `IS NULL OR IS DISTINCT FROM`, e o nulo tem ensaio (`TestOG2ComContaNula`) — e não era hipotético: o recibo `token_desconhecido` do `hooks.ts` grava `accountId: null` |
| 3 | Dois eventos do mesmo `(provider, account_id, referencia, tipo_evento)` recebem `sequencia` 1 e 2; 20 chamadas concorrentes sobre a mesma cobrança produzem sequências 1..20 sem lacunas (`FOR UPDATE`) | **satisfeito** | `TestSequenciaSobConcorrencia` em `test_concorrencia.py`: vinte ligações próprias (na mesma ligação a segunda tomada da tranca é concedida de imediato e não haveria disputa), `sequencias == list(range(1, 21))` e **zero** falhas — com a tranca na cobrança elas esperam-se umas pelas outras em vez de colidirem. **Mais um passo de canário**, que é o que torna o resto honesto: copia a função para uma com outro nome **sem** o `FOR UPDATE`, repete as vinte, e exige que colidam com `23505`. Sem ele, em série o `1 + count(*)` dá sempre o número certo e o critério ficava por provar. E `test_duas_sequencias_de_tipos_diferentes_contam_a_parte`, porque um `count(*)` sobre a cobrança inteira — o erro fácil de escrever — passava o primeiro ensaio |
| 4 | O mesmo `provider_event_id` num `pagamento_recebido` duas vezes produz 1 linha no ledger e o recibo `duplicado` (G7); a mesma referência em duas contas (entidades) distintas é aceite | **satisfeito** | `TestIdempotenciaDaEntrega`: a segunda chamada dá `23505` e o ledger fica com **uma** linha; `test_dez_duplicados_dao_um_efeito` é a caixa do DoD («duplicados ×10 produzem 1 efeito») medida com dez tentativas. A mesma referência em duas contas: `test_a_mesma_referencia_em_duas_contas_e_aceite`, que é o defeito que o §6.1 corrige no documento 11 (uma referência Multicaixa é Entidade + Referência, `evidencia/E2` §2). O recibo `duplicado` é decidido por `reciboDoVeredicto` em `packages/core-ts/src/pagamentos/gates.ts` e medido em `pagamentos.gates.test.ts`; **a escrita dele no `payment_callbacks_inbox` é do adaptador do *worker*, que não existe** — ver a nota de escopo abaixo |
| 5 | `next_state` cobre todas as transições de `../docs/tecnica/04` §7.1 e rejeita as restantes; um teste de propriedade com 1 000 sequências aleatórias válidas mostra `rebuild_charge_state(c)` igual a `payment_charges.estado` | **satisfeito** | `TestNextState` transcreve as arestas do diagrama do §7.1 e afirma as três coisas: que todas estão, que os seis factos sem transição devolvem o mesmo estado, e que **todo o resto do produto `(estado × tipo × decisão)`** dá `NULL` — é esta terceira que o «rejeita as restantes» pede, e uma máquina que devolvesse o estado de entrada por omissão passava as duas primeiras. Mais `test_para_paga_ha_um_caminho_so`, varrido sobre o produto inteiro. A propriedade: `TestReconstrucao`, **mil** sequências com semente fixa, cada uma uma cobrança com os seus eventos, e a reconstrução comparada com a projecção **e** com o que o §7.1 diz — mais a asserção de que as mil chegam a pelo menos cinco estados distintos e uma delas a `paga`, porque mil cobranças que nunca saíssem de `iniciada` concordavam sempre e o ensaio não media transição nenhuma |
| 6 | `row_hash = sha256(prev_hash ‖ campos canónicos)`; alterar um byte com superutilizador num teste faz o *job* `verify_ledger_chain` falhar e alertar; a cabeça da cadeia é exportada diariamente via `StorageProvider` (*fake* em teste) | **satisfeito** | A fórmula: `TestFormulaDoElo` varre cada posição de argumento, e **isso não bastava** — a revisão adversarial mostrou que o ensaio era tautológico quanto à pergunta que a frase faz: varrer os argumentos da função só cobre os campos que já estão no elo, e **nove** das vinte e três colunas estavam de fora (o `actor_id`, o `actor_kind`, o `motivo`, o `ocorrido_at`, o `tenant_id`, o `order_id` e o `billing_cycle_id` entre elas). Medido: adulterar qualquer uma delas devolvia **zero** elos partidos. O elo cobre agora **vinte e duas** colunas, as quatro que ficam fora têm razão escrita no `FORA_DO_ROW_HASH`, e o ensaio que conta é o `test_toda_a_coluna_esta_no_elo_ou_declarada_fora`, que compara a lista com o **catálogo** nos dois sentidos — uma coluna nova que ninguém ponha no elo nem declare fora dele falha. Mais o `TestAFormulaRecalculaEmPython`, que recalcula o `sha256` **fora** do PostgreSQL como o ledger de auditoria da `0006` faz: sem ele a fórmula só era comparada consigo própria, porque o verificador chama a mesma função que a escreveu. A detecção: `test_um_byte_alterado_com_superutilizador_e_apanhado`, pela única via de adulteração que existe (o `deny_mutation` recusa a todos, pelo que o ensaio tem de desligar o *trigger* como dono), e `test_uma_linha_removida_no_meio_e_apanhada_pelo_encadeamento`, que a fórmula sozinha não veria. O `ENABLE ALWAYS` dos **três** *triggers* lê-se do catálogo em **dois** sítios, e os dois fazem falta: o `TestTriggersSaoAlways` mede o estado **vivo** no fim da suite (apanha quem desligue um *trigger* e se esqueça de o repor) e o `TestDowngradeDa0029` mede-o depois de **reaplicar a revisão ele próprio** (apanha quem lhe tire o `ALTER`). Só o segundo existia por boa razão — ver «Nove mutações, e a que sobreviveu» abaixo. A âncora: `pagamentos.ledger.test.ts` com armazenamento *fake*, e **`test_sem_ancora_nao_e_conforme_mesmo_com_a_cadeia_intacta`** é o ensaio mais importante desse ficheiro — uma cadeia de *hashes* detecta adulteração de quem não a recalcula, e o que a torna uma prova contra quem tem a base é a cabeça estar fora do *host* |
| 7 | Token desconhecido devolve 404 uniforme com recibo `token_desconhecido`; HMAC inválido devolve 401, deixa `payment_callbacks_inbox.estado='hmac_invalido'` e `sig_ok=false` e escreve 0 linhas em `payment_events`; o corpo é durável antes do 2xx; ack p99 < 500 ms a 50 pedidos/s | **satisfeito, com um limite nomeado** | `pagamentos.hooks.test.ts`. O 404: medido com **quatro** *tokens* diferentes, mesmo corpo e mesmo recibo — um corpo que distinguisse «mal formado» de «não existe» era um oráculo —, e a entrega grava-se com `account_id` nulo **antes** do 404, que é o que torna um varrimento de *tokens* auditável. **Uniforme na forma, e não no tempo:** a primeira versão do módulo afirmava «o mesmo corpo e o mesmo tempo», e a revisão adversarial apanhou que nada no caminho iguala os tempos — o do *token* desconhecido não passa pelo `verifyCallback` e é mais curto. A afirmação foi corrigida em vez de a medição ser inventada. O 401: `estado='hmac_invalido'` e `authn_ok=false` (**`sig_ok` é o nome substituído**: o dicionário §3.4 põe-no na coluna «Substitui» e o canónico é `authn_ok`), e **zero** escritas no ledger como propriedade do caminho — nada é encaminhado, pelo que o *worker* nunca é chamado. O «antes do 2xx» mede-se pela **ordem** das chamadas às portas, comparada com a do §5.1: `test_o_corpo_e_gravado_antes_de_verificar_e_antes_do_2xx`. **O limite:** o p99 é medido no caminho deste módulo, a 50 pedidos/s em lotes de um segundo, com as portas a custarem 1 ms cada — **não** num *endpoint* HTTP, porque `services/pay/` não existe nesta árvore (dívida 148). O alvo do §14 mede-se no GWY com a métrica `callback_ack_ms`, que este módulo emite em todos os códigos de resposta. **E há um prazo**, que a revisão adversarial pediu: um `verifyCallback` que nunca resolvesse pendurava o pedido indefinidamente, e o módulo não tinha `timeout`, `AbortSignal` nem `Promise.race` em sítio nenhum. São 300 ms (*proposta*, calibra-se com um adaptador real no KAM-056), e esgotado o prazo a entrega fica em `erro` e a resposta é **200** — o corpo já é durável e um 5xx geraria reentregas do que já ficou. **E um quarto código, que o §5.1 não tem e que fica declarado:** `413` para um corpo acima de 64 KiB, e é o único caso em que a entrega **não** fica gravada |
| 8 | A escrita no `events_outbox` ocorre na mesma transacção: uma falha forçada no *outbox* reverte também a linha do ledger | **satisfeito** | `TestOutboxNaMesmaTransaccao`, com a sonda positiva primeiro (o caminho que funciona, antes de o partir) e a falha forçada por um *trigger* `BEFORE INSERT` sobre o `events_outbox` criado e apagado pelo próprio ensaio, com asserção de que caiu. **A primeira versão forçava-a com um `payload` que tinha padrão de telefone, contando com a guarda de PII do `evt_emitir`, e não funcionou** — o `payload` que vai para o *outbox* não é o do evento, é uma projecção que a função constrói. Desse achado saiu a guarda de PII da própria porta (`TestPrivacidadeDoPayload`). E `test_sem_mapeamento_nao_ha_evento_de_dominio_e_o_ledger_grava`, que é o que deixa esta revisão fundir antes do KAM-055 |
| 9 | A vista `v_payment_events_audit` expõe `callback_hmac_ok = (authn_method='hmac_sha256' AND authn_ok)` para os alvos de `../docs/tecnica/08` §14 | *(caixa vazia)* — **não satisfeito, e a medição está entregue** | A vista existe, com `security_invoker = true`, e expõe o predicado — **com a coluna chamada `authn_hmac_ok`**. Os dois nomes que o critério escreve estão os dois na coluna «Substitui» do dicionário §3.4, e são dois casos diferentes: `hmac_sha256 → hmac` é uma tradução que a emenda 1.13 (KAM-141, linha 4) escreveu **com este ticket nomeado**, e está feita; `callback_hmac_ok` é **variante de nível 1** do *gate* 3b e não se traduz, porque é o nome da coluna que o critério pede. **Medido:** a primeira versão da revisão escrevia-o e o `canon_lint` devolveu dois achados `[variante]` (na vista e no `COMMENT ON`), porque o nível 1 varre todos os tokens, incluindo o interior das cadeias. Nenhuma entrada de `canon/extensoes.yaml` o salva — o leitor recusa-a com erro de configuração —, e o `ci/canon-allow.yaml` cobre só a superfície `documentos`, que é porque o nome **pode** aparecer no §6.1 do doc 04 e não numa migração. Mudar o que o *gate* 3b aceita é alteração de regra de bloqueio: a decisão é do fundador, e o que este ticket entrega é a medição e não a implementação |

#### Verificação do Definition of Done

| Caixa | Estado | Nota |
|---|---|---|
| Todos os Critérios de Aceitação satisfeitos e demonstráveis | *(caixa vazia)* — **não satisfeito** | Oito dos nove. O critério 9 não se cumpre porque o nome que ele pede é proibido por uma fonte acima dele, e a medição está na linha 9 acima. Dois critérios ficam **satisfeitos com limite declarado** e não escondido: o `kamba_ops` do critério 1 não existe e está registado como variante proibida, e o p99 do critério 7 é do caminho do *handler* e não de um *endpoint* |
| Pagamento só por evento autenticado: não existe caminho de código que escreva `paga` fora de `append_payment_event` | **satisfeito** | **Provado por privilégio e não por `grep`** — e **a revisão adversarial mostrou que a prova estava incompleta, e que esta caixa estava marcada em falso.** Fica escrito porque é o achado mais grave do ticket.

A primeira versão tentava **quatro** vias: `UPDATE` directo na cobrança, `INSERT` no ledger, a porta com `authn_ok=false`, a porta com `decisao='rejeitada'`. **Faltava a quinta, que é a óbvia:** o `kamba_app` tem `INSERT` na `payment_charges`, e o `estado` tinha domínio mas não tinha valor inicial imposto — pelo que um `INSERT … VALUES (…, 'paga', …)` passava, com o contexto do próprio tenant, e deixava uma cobrança **paga com zero eventos no ledger**. Qualquer um dos dez estados entrava, incluindo o `reembolso_pendente` que este bloco declara inalcançável. **E o único detector excluía-a por construção:** o *job* do §8 compara a projecção com a reconstrução só para cobranças **com** eventos, e uma cobrança forjada não tem nenhum.

Conflui-se «ninguém tem `UPDATE`» com «não há caminho para escrever `paga`», e as duas coisas não são a mesma. Fecha-a o *trigger* `payment_charges_nasce_iniciada` (`BEFORE INSERT`, `ENABLE ALWAYS`), e não um `CHECK` — um `CHECK (estado = 'iniciada')` é avaliado em toda a versão da linha e impedia a própria projecção de mover o estado. O ensaio é o `TestAQuintaVia`, com os nove estados não-iniciais, as duas colunas de resultado (`motivo_falha` e `requer_humano`, que também nasciam preenchíveis), a sonda positiva e o caso que mostra que a porta **continua** a mover o estado.

`TestNaoHaSegundaPorta` cobre as outras quatro e exige o `SQLSTATE` de cada recusa, com a via que **passa** ao lado. **Ninguém tem `UPDATE` em `payment_charges`**, o `kamba_batch` incluído. Do outro lado, `test_nenhuma_escrita_e_um_update_de_estado` em `pagamentos.gates.test.ts` afirma que nenhum veredicto do *worker* produz um estado — só tipos de evento |
| Idempotência: duplicados ×10 produzem 1 efeito; chaves `provider_event_id` e `sequencia` testadas | **satisfeito** | Critérios 3 e 4 acima. O `payment_events_entrega_uq` é **parcial com o tipo no predicado**, que é o §6.2 à letra, e `test_o_mesmo_provider_event_id_noutra_conta_e_aceite` mostra porque é que a conta faz parte da chave: dois facilitadores podem numerar as entregas a partir de 1 |
| Isolamento: RLS `FORCE` e caso novo na suite cruzada; `SECURITY DEFINER` apenas em `append_payment_event`, na lista aprovada | **satisfeito** | `rls.enable_tenant_rls` nas duas tabelas com `tenant_id`, com as bandeiras lidas do catálogo em `TestRlsDasDuasTabelas` e a sonda positiva antes das leituras cruzadas. **O ensaio que este ticket acrescenta ao que o X-03/X-04 já fazem** é `TestADefinerSobRls`: a porta corre `SECURITY DEFINER` e **não** contorna o `FORCE` — uma chamada com o contexto de B sobre uma cobrança de A recusa, e o ledger de A fica vazio. É a única forma de medir a afirmação central do `db/rls.py`, que nomeia este ticket como credor. `SECURITY DEFINER` **uma só**, e chegar lá custou **três** tentativas na resolução do `webhook_token` — as duas primeiras falharam por razões opostas, e fica escrito porque a terceira só se entende contra elas. **(1)** `SECURITY DEFINER` sozinho **não funciona**: corre como o dono, que é `NOBYPASSRLS`, e o `FORCE` prende-o — zero linhas sem contexto de tenant. É a lição que o `db/rls.py` escreve e que nomeia este ticket como credor, e re-aprendi-a aqui. **(2)** `SECURITY INVOKER` mais política `USING (true)` mais `GRANT` por coluna **funciona e abre um buraco**, que a revisão adversarial mediu: com `SELECT` na coluna do *token* — que o `INVOKER` obriga a ter, porque a função a compara — o papel fazia `SELECT webhook_token FROM payment_accounts` e **enumerava** o segredo de callback de todas as PMEs (36 linhas, 36 *tokens*, sem contexto). **(3)** A política carrega o predicado: `USING (webhook_token = NULLIF(current_setting('app.webhook_token', true), ''))`. A expressão de uma política é do **dono** da tabela e os privilégios de coluna conferem-se contra as colunas da **consulta**, pelo que o papel compara a coluna do segredo **sem ter `SELECT` nela** — sem *token*, zero linhas; com um, uma. Sem enumeração e sem segunda `DEFINER`. Medido: `TestOPapelEstreito` |
| Privacidade: `payload` redigido sem PII; referências mascaradas em logs; sem telefone | *(caixa vazia)* — **parcial** | **A primeira metade está feita e é uma barreira**, não uma convenção: a porta recusa um `payload` ou um `motivo` com padrão de telefone, com os **mesmos** dois padrões do `evt_emitir` da `0004` e um ensaio de paridade que lê os dois corpos do catálogo (`TestPrivacidadeDoPayload`). Num ledger *append-only* isto conta mais do que noutra tabela: um telefone que entre não sai, nem com `UPDATE`. A `payment_callbacks_inbox` guarda o corpo cru — tem de guardar, porque o HMAC é sobre ele — e os cabeçalhos passam por uma lista de **inclusão**. **A segunda metade não está feita:** «referências mascaradas em logs» exigiria um redactor de `referencia` no logger, e este ticket não escreve registo nenhum — o `log_policy` do gate 2 passa a 0 achados porque nenhum ficheiro novo escreve fora do logger, o que é diferente de mascarar. Fica para quem escrever o serviço `pay` |
| Observabilidade: métricas `callback_ack_ms`, `payment_events_total{tipo}`, alerta de HMAC inválido por conta | *(caixa vazia)* — **parcial** | O `callback_ack_ms` é **emitido** pelo *handler* em todos os códigos de resposta, com ensaio (`test_a_metrica_do_ack_e_emitida_em_todos_os_codigos`), e o alerta de HMAC inválido por conta também (`ALERTA_HMAC`, com o `account_id` e o `provider`). O `payment_events_total{tipo}` está **declarado e não emitido**: quem o emitiria é o *worker*, por tipo de evento escrito, e o *worker* não existe. **E há um quarto alerta**, que a revisão adversarial tornou necessário: o `pay_ledger_leitura_falhou`, para uma **leitura** do *job* que não correu. É diferente dos outros — eles dizem «a cadeia está partida» e este diz «não se conseguiu verificar» —, e confundi-los era o pior dos dois mundos: um *job* que não corre a parecer um *job* que passou. E nenhum dos quatro chega a um colector: as portas `medir` e `alertar` são opcionais e nesta árvore não há quem as ligue, porque não há `services/pay/` |
| Migração reversível; cobertura ≥ 90%; dois revisores | *(caixa vazia)* — **não satisfeito** | **Duas de três.** A reversibilidade é o `TestDowngradeDa0029`, que afirma as três partes que o ciclo do *gate* 8 é cego para ver: que o papel **não** se apaga, que a política `pay_hooks_token` sobre a tabela da `0027` **cai** (deixá-la pendurada estraga o `downgrade` da revisão **anterior**), e que a função `assert_beneficiary` fica. A cobertura: `hooks.ts` 98,5%, `ledger.ts` 100% e `gates.ts` medido no mesmo LCOV, contra o mínimo de 90% do estrato `critico`, que o `ci/thresholds.yaml` já aplicava a `*/pagamentos/*` desde o KAM-052 — nenhum padrão novo. **Os dois revisores não se cumprem:** nesta fase funde-se com CI verde sem esperar revisão humana (instrução do fundador), e uma revisão adversarial é evidência e não um revisor. Fica dito, como no KAM-052, que este é um ticket **P0 de dinheiro** e que o critério pede dois revisores **explicitamente** — é informação que o fundador pode querer usar para abrir excepção |

#### O que fica para os tickets que este bloqueia

Nomeado porque uma lacuna nomeada é informação e uma lacuna silenciosa é um
defeito à espera:

* **o processo do *worker*.** A parte **avaliar** do §5.1 está feita e medida —
  `avaliarGates` em `gates.ts`, G2 a G7 pela ordem do §5, com dezanove ensaios —
  e a parte **orquestrar** não: ler o *inbox*, abrir a transacção, chamar a
  porta por cada escrita do veredicto, marcar o recibo. É I/O e vive no serviço
  `pay`, que **não existe nesta árvore** (dívida documental 148, aberta pelo
  KAM-052). O que não fica frouxo é a barreira: mesmo um *worker* mal escrito
  não consegue escrever `paga` sem passar pela porta;
* **as duas FK** — `payment_charges.order_id` → `orders_mirror` (KAM-055) e
  `billing_cycle_id` → `billing_cycles` (KAM-059). O `CHECK` de exclusividade
  fica nesta revisão, porque não depende de tabela nenhuma;
* **o conteúdo da `payment_outbox_map`** (KAM-055). A tabela fica **vazia**, e um
  `tipo_evento` sem linha nela não produz evento de domínio e o ledger grava-se
  na mesma — é isso que deixa esta revisão fundir primeiro;
* **o `EXECUTE` da porta para o `kamba_batch`.** A reconciliação do §8 vai
  precisar dele (KAM-056); nesta revisão não há quem a chame como lote, e um
  privilégio sem chamador é uma porta aberta sem ninguém a usar;
* **o G8** (limites da confirmação humana, M-2..M-5) é do **KAM-054**: só se
  aplica ao `ManualProvider` e os tectos que ele mede são *propostas* a calibrar
  no Piloto. Avaliá-lo aqui era inventar os valores.

#### Três divergências com o `../docs/tecnica/04`, e o que se fez com cada uma

1. **O quarto valor de `authn_method` era uma pergunta escrita para este
   ticket**, e fica respondida. O §6.2 fixa quatro valores no `CHECK` e anota que
   o `sistema` «não tem contrapartida no dicionário» e que «a decisão pertence a
   quem escrever o KAM-053». A resposta é que a pergunta do documento — «um
   pagamento confirmado pela própria plataforma é `consulta` ou exige um valor
   novo?» — tem a premissa errada: um `pagamento_confirmado` **nunca** é
   `sistema`, porque a restrição `confirmar_exige_autenticacao` não o inclui e a
   base recusa (medido em `test_o_check_recusa_confirmado_autenticado_por_sistema`).
   O `sistema` serve os factos de ciclo de vida que não vêm de fora, e entra no
   dicionário §3.4 pela emenda 1.54.
2. **Três arestas do §7.1 não têm evento que as accione, e ficam recusadas.** A
   `paga --> reembolso_pendente: disputa` não tem tipo de evento nos dezassete do
   §6.2 — abrir um caso é `refund_cases` (§6.3, KAM-054) —, e a divergência a
   partir de `aguarda_cliente` e de `pendente_confirmacao` não está desenhada,
   embora o G4 possa bater nos dois estados. O critério 5 manda seguir o §7.1 à
   letra, e é o que o `next_state` faz; a lacuna é do §7.1 e está em
   `../docs/dividas-documentais.md`.
3. **«Confirmação humana auditada» é um `authn_method`, não um tipo de evento.**
   O §7.1 desenha `pendente_confirmacao --> paga: confirmacao humana auditada`, e
   ler a frase como um tipo de evento (o `confirmacao_manual_registada`) criava um
   segundo caminho para `paga` que **não passa** pela restrição
   `confirmar_exige_autenticacao` — a segunda porta que este ticket existe para
   não ter. Para `paga` há um caminho só, varrido sobre o produto inteiro em
   `test_para_paga_ha_um_caminho_so`.

#### Uma divergência com o §6.2 que é aditiva, e um *trigger* que se antecipa

* **`CONSTRAINT payment_events_hashes_sha256`** não está no §6.2: exige que os
  três *hashes* tenham 32 octetos. É um desvio **aditivo**, pela razão da `0006`
  — sem ele um `prev_hash` de outro comprimento passava, e a verificação da
  cadeia deixava de poder afirmar que compara `sha256` com `sha256`.
* **O `CREATE TRIGGER payment_charges_beneficiario` liga-se nesta revisão**, e o
  comentário da `0027` escreve que seria do KAM-055. É a única coisa que contraria
  o que ficou escrito, e a razão é que a `payment_charges` nasce **aqui**: deixar
  uma tabela de dinheiro dois tickets sem a guarda G-1 do §10.4 não é «não
  alargar o escopo», é tirar uma barreira que já existe, construída e testada,
  por causa de uma frase escrita quando se supunha que a tabela nasceria mais
  tarde. O que fica para o KAM-055 é o que ele tem de ser: a FK para
  `orders_mirror`.

#### A revisão adversarial reprovou o ramo, e o que ela mudou

Uma revisão independente, por um agente que não viu o raciocínio de quem
escreveu o ramo. Procurou **doze** classes de defeito, devolveu **doze achados**
— onze confirmados por medição — e **reprovou a fusão** com três `must fix`. Os
números e as sondas estão no corpo do PR; o que esta secção dá é o que mudou no
ticket por causa deles.

Os três `must fix` tinham a mesma assinatura, e é a que esta casa nomeia como o
seu modo de falha: **a caixa estava marcada e o ensaio que a apoiava media outra
coisa.**

| # | O achado | O que estava marcado | O que se fez |
|---|---|---|---|
| 1 | O `kamba_app` cria uma cobrança **já em `paga`**, com zero eventos no ledger: o `estado` tinha domínio mas não tinha valor inicial imposto | «não existe caminho de código que escreva `paga` fora de `append_payment_event`», provado com **quatro** vias | o *trigger* `payment_charges_nasce_iniciada` e o `TestAQuintaVia`. Ver a caixa do DoD acima |
| 2 | As **duas vistas** não tinham `GRANT`: `42501 permission denied for view`. A âncora externa do §8 falhava na primeira execução real, e o `kamba_audit` não abria a vista que existe para ele. E o *job* **lançava** contra a sua própria docstring quando o `rebuild_charge_state` levantava, deixando a âncora por escrever | «a cabeça da cadeia é exportada diariamente via `StorageProvider`» | `GRANT SELECT` nas duas, com o `TestPrivilegiosDasVistas` a lê-las **como papel** — que é a única forma de o medir, e que nenhum ensaio fazia (os de catálogo inspeccionam como administrador e o `test_privilegios.py` não tem matriz para vistas). E cada leitura do *job* dentro do seu `try`, com o alerta `pay_ledger_leitura_falhou` e `conforme` falso |
| 3 | **Nove** das vinte e três colunas do ledger fora do elo, o `actor_id` e o `tenant_id` incluídos: reescreviam-se sem a cadeia dar por nada | «`row_hash = sha256(prev_hash ‖ campos canónicos)`», com um ensaio que varria «cada posição» | o elo cobre **vinte e duas** colunas; o `test_toda_a_coluna_esta_no_elo_ou_declarada_fora` compara a lista com o **catálogo** nos dois sentidos; e o `TestAFormulaRecalculaEmPython` recalcula o `sha256` fora do PostgreSQL, como a `0006` faz |

Os `should fix`, todos corrigidos no mesmo PR: o `p_account_id => NULL` a saltar
o G2 (critério 2 acima); o `pagamento_orfao` que a sua própria tabela torna
impossível de escrever (dívida 169); a enumeração do `webhook_token` (caixa do
isolamento acima); a célula do §3.42 a dizer `SECURITY DEFINER` onde o código
diz `INVOKER`, e a do §3.4 a afirmar no mesmo parágrafo que o quarto valor está
decidido e que fica por decidir (emenda 1.55 do dicionário); e a afirmação de
que o 404 é uniforme **no tempo**, que nada no módulo garantia (critério 7).

Dos `nice to have`: o `confirmacao_manual_revertida`, recusado em todo o produto
`(estado × tipo × decisão)`, entra na dívida 166, e o código `413` fica
declarado. O que **não** se mexeu: a revisão leu o *trigger* `assert_beneficiary`
ligado nesta revisão como «defensável» e não como achado, e confirmou que não há
colisão de ficheiros com o PR #102.

#### Nove mutações, e a que sobreviveu

As barreiras desta revisão têm agora **catorze** mutações em `db/mutacoes.py`,
uma por barreira, e correm na suite `tests_pagamentos`. Na primeira execução
**oito foram apanhadas e uma sobreviveu**: «os *triggers* do ledger deixam de ser
`ALWAYS`» — isto é, a revisão passava a criá-los sem o `ALTER`, e a suite inteira
continuava verde.

A causa não era a mutação: era um ensaio a escrever o estado que outro ensaio
afirma. O `TestCadeiaEscritaPelaPorta` tem de **desligar** o
`payment_events_imutavel` para adulterar um byte, e repunha-o com `ENABLE
ALWAYS` **fixo**; o `TestTriggersSaoAlways`, que corre depois no mesmo ficheiro,
lia um `A` escrito por esse vizinho. Medido numa cópia da árvore: a suite deu
código de saída **0**, e um diagnóstico impresso no próprio ensaio mostrou
`[('payment_events_imutavel', 'A'), …]` numa base onde o `ALTER` nunca correu.

Corrigiu-se nas duas pontas: o restauro repõe **o que estava** (`_desligar_trigger`
devolve o `tgenabled` anterior), e a asserção passou a existir também no
`TestDowngradeDa0029`, **que reaplica a revisão ele próprio** — e aí o que o
catálogo diz foi escrito pela migração e por mais nada.

**É a razão de as mutações existirem**, e vale escrevê-la: os ensaios estavam
verdes, o `ENABLE ALWAYS` estava no diff, e a leitura do código não distinguia
este caso do caso bom. O que o distinguiu foi tirar a barreira e exigir que
alguém desse por isso. Hoje as catorze são apanhadas.

#### Um achado sobre uma barreira que não se consegue exercitar

O `WITH CHECK` da política `tenant_iso` sobre a `payment_charges` **é
inalcançável** pelo `kamba_app`, e as duas formas de o tentar estão medidas em
`test_o_with_check_da_cobranca_e_inalcancavel_e_isso_fica_medido`: com o contexto
de A e o `tenant_id` de B, o *trigger* `assert_beneficiary` compara os dois e
recusa; com o contexto de C e o `tenant_id` de A, ele não vê a conta e recusa. Nos
dois casos o *trigger* corre `BEFORE INSERT` e ganha.

Não é um defeito — são duas barreiras independentes e a primeira dá a mensagem
mais útil —, mas **é preciso que alguém o saiba**: quem ler «a tabela tem
`tenant_iso` com `WITH CHECK`» supõe que há um ensaio a prová-lo, e não há nesta
tabela. Onde o `WITH CHECK` **é** medido é no `payment_events`, pela porta
(`TestADefinerSobRls`).

### Handoff para Claude Code

```text
És o executor do ticket KAM-053 da KAMBÁ. Lê specs/EPIC-05_Pagamentos_Billing.md (bloco KAM-053) e
docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md (§5, §6.1, §6.2, §7, §8) e docs/tecnica/06 §6.1.
Objectivo: tabelas payment_charges, payment_callbacks_inbox e payment_events (DDL de §6.2, sem copiar o doc 11),
imutabilidade por REVOKE + triggers, função SECURITY DEFINER append_payment_event (FOR UPDATE, sequencia,
cadeia de hashes, projecção de estado, outbox na mesma transacção), next_state, rebuild_charge_state,
job verify_ledger_chain e o handler POST /hooks/pay/{provider}/{token} que grava no inbox antes do 2xx.
- Nunca UPDATE/DELETE no ledger; correcções por eventos compensatórios.
- Callback duplicado => 1 efeito. HMAC inválido => 401, inbox hmac_invalido, 0 linhas no ledger.
Não expandas escopo: ManualProvider (KAM-054), eventos de domínio (KAM-055) e ProxyPay (KAM-056) à parte.
Testes: privilégios, concorrência, propriedade (rebuild), RLS, migração. PR com o template (§7).
```

---

## KAM-054 — ManualProvider: confirmação humana auditada, limites e dupla verificação

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 0 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | L |
| Dependências | KAM-052, KAM-053, KAM-015, KAM-014, KAM-012 |
| Bloqueia | KAM-055, KAM-059, KAM-060, KAM-096, KAM-318 |
| Responsável sugerido | Engenheiro de Pagamentos |
| Documentos de referência | `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` (§4, §6.3, §7.2 F-18, §9), `../docs/tecnica/08_Seguranca_Conformidade.md` (§4.6), `../docs/tecnica/evidencia/E2_Pagamentos_Angola.md` (§4), ADR-013, ADR-015 |

### Contexto
O Piloto arranca sem facilitador: contratos com banco, EMIS e facilitador dependem de papel e de prazos NÃO VERIFICADOS (D4/KAM-103). Até lá cada PME opera no nível T1: o cliente paga fora (transferência, depósito) e o dono confirma. A fraude de comprovativos editados está documentada, pelo que a confirmação é um evento humano auditado e limitado (M-1..M-10), nunca a leitura de uma imagem.

### Objectivo
Implementar o `ManualProvider` (`manual`, e `cod` desligado por omissão), as tabelas `payment_confirmers`, `manual_confirmations` e `refund_cases`, a máquina de confirmação (declaração do cliente → desafio do valor → confirmação → segunda aprovação) e a reversão auditada, com todos os limites lidos de `entitlements.limites`.

### Critérios de Aceitação
- [x] Um `createCharge(manual)` acima de `manual_max_minor` (proposta 50 000 Kz) devolve `REJECTED` e a encomenda não avança; no limite exacto é aceite; o valor é lido do tenant, não de constante.
- [x] Confirmação enviada por um BSUID que não está em `payment_confirmers` activo (incluindo mensagem «sou o dono») não tem efeito e grava `confirmacao_manual_rejeitada`; o cliente nunca confirma (teste com o BSUID do cliente).
- [x] A declaração «paguei» (texto ou imagem) só cria `manual_confirmations.fase='declaracao_cliente'` e a cobrança `pendente_confirmacao`; a imagem é arquivada com `evidencia_ref` rotulado `nao_prova` e nenhum módulo do `ManualProvider` lê o conteúdo da imagem (*lint* de importações de OCR/visão = 0).
- [x] Desafio do valor: o dono escreve o valor visto na sua app; `amount_minor − 1` cêntimo rejeita (`valor_bate=false`, cobrança volta a `emitida`); valor igual avança, sem tolerância.
- [x] Até `manual_dupla_acima_minor` (proposta 20 000 Kz) uma confirmação gera `pagamento_confirmado` com `authn_method='humano_auditado'` e `actor_id` não nulo; acima, a cobrança fica `pendente_confirmacao`, a segunda aprovação pelo mesmo contacto é rejeitada e só a de outro confirmador com `pode_segunda_aprovacao=true` conclui.
- [x] `manual_daily_max_minor` e `manual_max_por_contacto_24h` excedidos retêm a confirmação para ops com `fraud_signals.accao='reter_confirmacao'`.
- [x] Sem resposta do dono em 24 h (omissão, F-18) a cobrança volta a `pendente_confirmacao → emitida` com `confirmacao_manual_rejeitada` e a reserva mantém-se até `expires_at`.
- [x] Reversão: `confirmacao_manual_revertida` + `refund_cases` aberto + cobrança `paga → reembolso_pendente`; nenhuma linha é apagada (a contagem do ledger só cresce).
- [x] A mesma mensagem (`canal_msg_id`) processada 2 vezes produz 1 confirmação; `metodo='cod'` com *opt-in* desligado devolve `REJECTED`.

### Detalhes Técnicos
- **Componentes:** PAY, TLS (classe `money`), HND. DDL de `payment_confirmers`, `manual_confirmations`, `refund_cases` em `../docs/tecnica/04` §6.2–6.3; acrescenta-se `UNIQUE (charge_id, canal_msg_id)` em `manual_confirmations` como índice de idempotência (proposta, regista-se no PR).
- **Máquina:** `emitida → pendente_confirmacao` (declaração) `→ [desafio] → [dupla?] → paga | emitida` (§4.1). Cada fase escreve uma linha em `manual_confirmations` e um evento no ledger por `append_payment_event`.
- Parâmetros em `entitlements.limites`: `manual_max_minor`, `manual_daily_max_minor`, `manual_max_por_contacto_24h`, `manual_dupla_acima_minor`; valores iniciais são **propostas a calibrar no Piloto** (M-10).
- As mensagens ao dono e ao cliente são *templates* parametrizados com o aviso fixo (M-9); o envio é feito por uma porta `OwnerNotifier` (implementada com o outbound, ver riscos). O `sender` é identificado pelo BSUID do canal do tenant (CHR), nunca pelo texto.
- Os eventos `payment.*` para o EVT e a transição da encomenda ficam em KAM-055.

### Testes Requeridos
- Unit: regras M-1..M-5 e M-8 como tabela de casos (valor, papel, limiar).
- Integração: fluxo completo com `FakeOwnerNotifier`; TTL de 24 h com relógio simulado; concorrência de duas confirmações simultâneas.
- Abuso: BSUID forjado, confirmação do cliente, imagem com valor diferente do declarado.
- Idempotência: repetição de `canal_msg_id`; RLS cruzada em `payment_confirmers`.

### Definition of Done
- [x] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] Pagamento só por evento autenticado: o caminho `humano_auditado` exige actor, desafio de valor e limites; nenhum código marca `paga` por imagem ou texto do cliente.
- [x] Idempotência: repetir a mesma confirmação não duplica efeitos; teste de repetição presente.
- [x] Isolamento de tenant e de contacto: RLS em `payment_confirmers` e `manual_confirmations`; caso novo na suite cruzada.
- [x] Privacidade: sem telefone nem texto de mensagem nos logs; contacto por `contact_id`.
- [ ] Observabilidade: `manual_confirmations_total{fase}` e alerta de desvio semanal (`../docs/tecnica/08` §4.6).
- [ ] Dois revisores; cobertura ≥ 90%; limites registados como propostas a calibrar.

### Verificação dos Critérios de Aceitação

Medição de **2026-11-04**, sobre a revisão `0032`, o `packages/core-ts/src/pagamentos/manual.ts`
e as suites `db/tests_pagamentos/test_confirmacao_manual.py` e
`packages/core-ts/tests/pagamentos.manual.test.ts`. Uma linha por critério, com a prova
**nomeada**: o nome do ensaio e a saída da execução, e não a conclusão de quem o escreveu.

Os comandos, e o que cada um devolveu:

| Comando | Resultado |
|---|---|
| `python -m dict_export --root .. --check` | `0` — «`canon/dicionario.yaml` corresponde a `specs/02_…`» |
| `python -m canon_lint --root .. check` | `0` — «conforme»; dicionário v1.59, 688 entradas; **32** ficheiros de migração, 1138 instruções, 66 tabelas, 621 colunas, 504 valores de `CHECK` |
| `python -m canon_lint --root .. canario` | `0` — «10 negativas vermelhas com a mensagem esperada, 10 positivas verdes» |
| `python -m lint_refs / lint_backlog / lint_handoff / lint_contagens --root .. check` | `0` nos quatro |
| `python -m lint_arch --root .. all` | `0` nos cinco passos |
| `pnpm run build` (contentor `node:24.21.0-alpine`) | `0` |
| `pnpm -r run typecheck` | `0` |
| `pnpm --filter @kamba/core-ts run test` | `0` — **1955** ensaios, 1954 verdes, **0** vermelhos |
| `python db/gate_bd.py --suite tests_pagamentos` | `0` — **206** ensaios, `OK` em 192 s (103 do KAM-053 e **103** deste ticket: 95 em `test_confirmacao_manual.py` e 8 em `test_downgrade_0032.py`). **A primeira versao desta linha dizia 181 e estava errada** — era anterior ao `test_downgrade_0032.py`, um ficheiro de ensaios do proprio ticket, e a revisao adversarial apanhou-o |
| `python db/gate_bd.py --suite tests_isolamento` | `0` — 79 ensaios, `OK` (*gate* 6, com o X-05 a descobrir as quatro tabelas novas) |
| `python db/gate_bd.py --suite tests` (subconjunto: inventário, catálogo, privilégios, migração) | `0` — 110 ensaios, `OK` |
| `python tools/coverage_gate.py --root .` | estrato `critico` a **97%** (mínimo 90%); `manual.ts` a **99%** (948/954 linhas), módulo `pagamentos` a 98% |

**O que esta medição não cobre, e diz-se junto com o resultado:** a suite `tests` correu em
**subconjunto** (os quatro módulos que uma migração nova pode partir) e não inteira — a inteira
esgota os 900 s do `gate_bd.py` num ensaio de mutação de `tools/` que nada tem a ver com este
ramo, e isso é o `shortcut:` do alvo `ordem-dos-ensaios` e não um achado deste ticket. O CI
corre-a inteira, com o seu próprio tempo.

| # | Critério | Estado | Prova |
|---|---|---|---|
| 1 | `createCharge(manual)` acima de `manual_max_minor` devolve `REJECTED` e a encomenda não avança; no limite exacto é aceite; o valor é lido do tenant, não de constante | **satisfeito** | `pagamentos.manual.test.ts`, bloco «createCharge — o tecto por pedido». A fronteira mede-se **dos dois lados e no ponto**: `tecto` passa, `tecto − 1` passa, `tecto + 1` dá `ProviderError('REJECTED')`. **O «não de constante» é o caso que vale**: «o tecto vem do tenant e não de constante» corre o **mesmo** montante (600 000 cêntimos) contra dois tenants — um com `manual_max_minor = 500 000` e outro com `50 000 000` — e exige recusa num e aceitação no outro, sem o código mudar. O módulo não tem nenhum dos quatro números: o `PROPOSTAS_DE_OMISSAO` é tabela de documentação, e «nenhuma decisão muda se a tabela de propostas for outra» prova-o. **E `null` recusa** («sem tecto declarado recusa»), que é a leitura fechada do critério 2 do KAM-009 — «sem tecto» não quer dizer «sem limite». Do lado da base há **segunda** barreira, e não é deste ticket: o `KA007` da revisão `0030` (KAM-044) recusa pôr uma encomenda em `pendente_confirmacao` com `total_minor` acima do tecto manual, lido pela **mesma** `platform.ten_tecto` que o `checkCeiling` chama |
| 2 | Confirmação de um BSUID que não está em `payment_confirmers` activo (incluindo «sou o dono») não tem efeito e grava `confirmacao_manual_rejeitada`; o cliente nunca confirma | **satisfeito** | `TestQuemConfirma`, nove ensaios. Recusa: `test_um_bsuid_fora_da_tabela_nao_tem_efeito` (decisão `rejeita`, motivo `sem_confirmador`, cobrança de volta a `emitida`, `confirmacao_manual_rejeitada` no ledger), `test_e_o_pagamento_nao_fica_pago` (**zero** `pagamento_confirmado`), `test_um_confirmador_inactivo_e_como_um_que_nao_existe`. **O cliente**: `test_o_cliente_nunca_confirma_o_seu_proprio_pagamento` — é o ensaio que o critério nomeia («teste com o BSUID do cliente») — e `test_nem_quando_o_cliente_esta_na_tabela_de_confirmadores`, que é a ordem das portas a ser medida: com a tabela consultada **antes** do cliente, um erro de provisionamento deixava-o confirmar o próprio pagamento. **A sonda positiva**: `test_o_dono_confirma_e_a_cobranca_fica_paga`. **O «sou o dono» mede-se por estrutura e não por comportamento**: a `EntradaDaConfirmacao` do `manual.ts` não tem campo nenhum que leve uma afirmação de quem envia, e «sou o dono não é um campo» prende as oito chaves dela — não há por onde o texto entrar, e **não existir** é o que fecha a porta. E `test_o_authn_ok_distingue_quem_falhou_de_o_que_falhou`: um BSUID forjado grava `authn_ok = false`, um confirmador legítimo com o valor errado grava `true` |
| 3 | A declaração «paguei» só cria `fase='declaracao_cliente'` e a cobrança `pendente_confirmacao`; a imagem é arquivada com `evidencia_ref` rotulado `nao_prova` e nenhum módulo do `ManualProvider` lê a imagem (*lint* = 0) | **satisfeito** | `TestDeclaracaoDoCliente`, seis ensaios. O «só»: `test_a_declaracao_nao_confirma_nada` exige que os eventos do ensaio sejam **exactamente** `['confirmacao_manual_pedida']` — não basta o estado estar certo. `test_o_evento_da_declaracao_nao_e_uma_origem_autenticada`: `authn_ok = false`, `decisao = 'informativo'`, motivo `declaracao_do_cliente_nao_e_prova`. O rótulo é **imposto pela base**, não por convenção: `manual_confirmations_evidencia_ck` (`LIKE 'nao_prova:%'`), com `test_a_evidencia_sem_o_rotulo_nao_entra` (23514), a sonda positiva `test_a_evidencia_com_o_rotulo_entra`, e `test_o_rotulo_tem_de_estar_no_principio` — um `LIKE` mal escrito aceitava o rótulo no meio da cadeia. **O *lint* de importações**: «nenhum modulo do adaptador importa OCR ou visao, e ha canario» varre os três módulos do adaptador contra `IMPORTACOES_PROIBIDAS` (13 fragmentos) e dá **zero**; e tem **um canário por fragmento**, nas três formas (estática, dinâmica, maiúsculas), mais a sonda negativa (`node:crypto` e a cadeia `"ocr"` não são achados). Um canário só provava que a varredura apanha **um** nome |
| 4 | Desafio do valor: `amount_minor − 1` cêntimo rejeita (`valor_bate=false`, cobrança volta a `emitida`); valor igual avança, sem tolerância | **satisfeito** | `TestDesafioDoValor`, quatro ensaios, e o cêntimo é medido nos **dois** sentidos: `test_um_centimo_a_menos_rejeita_e_a_cobranca_volta_a_emitida` e `test_um_centimo_a_mais_tambem`, com `valor_bate = false` e estado `emitida`. A sonda positiva é `test_o_valor_igual_avanca`. `test_o_valor_declarado_e_o_veredicto_ficam_no_registo` prende as duas fases por extenso — a declaração e a rejeição, com o valor errado guardado —, que é o M-6. Do lado puro, `pagamentos.manual.test.ts` acrescenta a ausência de tolerância **relativa**: um por mil de 4 000 000 de cêntimos também rejeita |
| 5 | Até `manual_dupla_acima_minor` uma confirmação gera `pagamento_confirmado` com `actor_id` não nulo; acima, a cobrança fica `pendente_confirmacao`, a segunda aprovação pelo mesmo contacto é rejeitada e só a de outro confirmador com `pode_segunda_aprovacao=true` conclui | **satisfeito, com um nome corrigido** | `TestDuplaAprovacao`, sete ensaios. `test_no_tecto_exacto_uma_confirmacao_basta` (a fronteira), `test_acima_do_tecto_a_primeira_nao_paga` (fica `pendente_confirmacao`), `test_a_segunda_pelo_mesmo_contacto_e_rejeitada` (`mesmo_confirmador`), `test_outro_confirmador_sem_a_marca_tambem_nao_conclui` (`sem_segunda_aprovacao`) e a sonda positiva `test_so_outro_confirmador_com_a_marca_conclui`, que prende as três fases pela ordem. `test_o_evento_humano_tem_actor_e_authn_method_manual` prende `authn_ok`, `decisao='aceite'`, `actor_kind='dono'` e o `actor_id` **do segundo** confirmador. **O nome corrigido**: o critério escreve `authn_method='humano_auditado'`, valor que não existe no domínio de quatro do §6.2 e que o `payment_events_authn_method_ck` da `0029` **recusa** — e o lado errado é o critério, porque o §4.2 M-6 escreve `manual`. Dívida documental **184**, emenda 1.61 do dicionário (§3.45) |
| 6 | `manual_daily_max_minor` e `manual_max_por_contacto_24h` excedidos retêm a confirmação para ops com `fraud_signals.accao='reter_confirmacao'` | **satisfeito** | `TestLimitesDaJanela`, **catorze** ensaios. Os dois limites retêm com a **sua** regra (`manual_limite_diario` e `manual_limite_por_contacto_24h`, severidade `3`, acção `reter_confirmacao`), `test_retida_nao_fica_paga` exige **zero** `pagamento_confirmado`, e as duas sondas positivas estão lá (`test_no_tecto_diario_exacto_passa`, `test_uma_abaixo_do_tecto_do_contacto_passa`). `test_sem_tecto_de_janela_declarado_retem` é a leitura fechada. **E dois ensaios que medem o desenho e não a regra**: `test_a_janela_conta_o_contacto_que_declarou_e_nao_quem_confirma` — a dimensão do §9 é o comprador, e um tecto por confirmador era um tecto de vendas — e `test_a_janela_nao_ve_o_tenant_vizinho`, sem o qual uma PME com muitas vendas esgotava o tecto da PME ao lado. A ordem das portas é medida no módulo puro: «retem vence a dupla» (uma segunda assinatura não resolve um tecto diário) e «o valor errado vence os limites» (quem recebesse «retido» em vez de «o valor não bate» aprendia que acertou no valor) |
| 7 | Sem resposta do dono em 24 h a cobrança volta a `pendente_confirmacao → emitida` com `confirmacao_manual_rejeitada` e a reserva mantém-se até `expira_at` | **satisfeito** | `TestSilencioDoDono`, **sete** ensaios. `test_dentro_da_janela_nao_expira` (zero linhas, estado intacto) e `test_passada_a_janela_volta_a_emitida`, com relógio simulado **pela janela** (`p_janela_horas => 0`) e não pelo `now()` do servidor — mexer no relógio falseava também a janela de 24 h da `manual_janela` e a cadeia de *hashes*. `test_e_escreve_a_rejeicao_e_o_evento` prende o motivo `silencio_do_dono`, `authn_ok = false` e `actor_kind = 'sistema'`. **A metade fácil de perder** é `test_a_reserva_mantem_se_ate_expira_at`: o `valid_until` fica igual e **não** há `cobranca_expirada` — uma implementação que limpasse tudo de uma vez punia o cliente por um silêncio que não é dele. E a sonda positiva do critério inteiro, `test_depois_de_voltar_a_emitida_o_cliente_pode_declarar_outra_vez`, mostra que o caminho continua a funcionar. **O nome é `expira_at` e o critério escreve `expires_at`**: o *gate* 3b recusa a variante (medido), dívida documental **185** |
| 8 | Reversão: `confirmacao_manual_revertida` + `refund_cases` aberto + cobrança `paga → reembolso_pendente`; nenhuma linha é apagada | **satisfeito** | `TestReversao`, **onze** ensaios, e correm sobre uma cobrança que chegou a `paga` **pelo caminho humano inteiro** (`cobranca_paga`) — pelo que não podem ficar verdes sobre um caminho de confirmação que não funcione. `test_a_reversao_abre_o_caso_e_move_a_cobranca` prende o estado e o caso (`aberto`, o valor da cobrança, o motivo). **A propriedade que não se negoceia** está em dois ensaios: `test_nenhuma_linha_e_apagada_e_a_contagem_so_cresce` exige a contagem a crescer **e** que o `pagamento_confirmado` que a reversão desfaz **fique** no ledger, e `test_e_a_barreira_nao_e_a_funcao_mas_a_tabela` corre `DELETE` e `UPDATE` **com superutilizador**, incluindo os que **não casam linha nenhuma** — que é a metade que o KAM-175 fechou. `test_reverter_sem_motivo_e_recusado` (três formas de vazio) e `test_o_caso_leva_o_valor_da_cobranca_e_nao_um_argumento` fecham a «abuso de reembolso» do §9. A aresta nova é medida sozinha em `test_a_quinta_aresta_existe_e_so_de_paga`: `paga` dá `reembolso_pendente` e `emitida` continua a dar `NULL` |
| 9 | A mesma mensagem (`canal_msg_id`) processada 2 vezes produz 1 confirmação; `metodo='cod'` com *opt-in* desligado devolve `REJECTED` | **satisfeito** | `TestIdempotencia`, **oito** ensaios: a declaração e a confirmação repetidas devolvem a **mesma** linha com `repetida = true`, **sem** evento novo e com uma fase só; `test_a_repeticao_nao_levanta` (três vezes); e `test_a_unicidade_e_por_cobranca_e_nao_global` — o mesmo `canal_msg_id` noutra cobrança é outro facto, porque os identificadores de mensagem vêm da Meta e uma colisão global fazia o dono ver «já confirmou» sobre um pedido que nunca tocou. **A concorrência** é `test_duas_confirmacoes_simultaneas_em_ligacoes_proprias`, em `ThreadPoolExecutor` e não em série: uma confirma, a outra é recusada pela guarda de estado, e há **um** `pagamento_confirmado` no ledger. O `cod` é o bloco «createCharge — o opt-in do cod» do `pagamentos.manual.test.ts`: desligado dá `REJECTED`, ligado passa (sonda positiva), a omissão **é** desligada, recusa-se mesmo dentro do tecto (a ordem importa: a mensagem certa é «sem opt-in» e não «acima do tecto»), e um método que o adaptador não cobre dá `NOT_SUPPORTED` e não `REJECTED` |

**Três barreiras que os critérios não pedem e que o ticket entrega**, porque sem elas os
critérios eram afirmações sobre um caminho de código e não propriedades da base:

| Barreira | O que fecha | Prova |
|---|---|---|
| `payment_events_g8_humano` (*trigger* `BEFORE INSERT`, `ENABLE ALWAYS`) | **O G8 do §5, que não existia em sítio nenhum.** Até aqui um `pagamento_confirmado` com `authn_method='manual'` e um `actor_id` qualquer passava — sem confirmador, sem desafio de valor e sem limites —, e o caminho humano era o único dos três do G1 sem guarda. Passa a exigir, na mesma transacção, uma fase de `manual_confirmations` desta cobrança que **conclua**, com `valor_bate` e com o **mesmo** actor | `TestG8DoCaminhoHumano`, **onze** ensaios, todos pelo **superutilizador** (o único com `INSERT` na tabela): sem fase recusa, com a fase passa (sonda positiva), a fase de **outro** actor não serve, uma fase com o valor errado não serve, e uma `declaracao_cliente` não é uma fase que conclua — que é o caminho mais directo do ataque, o cliente a declarar e isso a bastar. `test_o_confirmado_por_hmac_nao_e_afectado` separa «o G8 funciona» de «o G8 parte o outro caminho», e `test_o_trigger_e_always_e_o_replica_nao_o_salta` fecha a fenda do `session_replication_role` |
| A guarda de estado da `manual_confirmar` | **Uma confirmação sobre uma cobrança que já não espera confirmação escrevia a fase antes de o ledger recusar** — e a fase, com `valor_bate` verdadeiro, é exactamente o que o G8 exige. A transacção revertia, mas o desenho passava a depender de ela reverter. Saiu do ensaio de concorrência, que encontrou um `23514` com uma mensagem sobre transições onde a resposta certa era «esta cobrança já não espera confirmação» | `TestGuardaDeEstado`, quatro ensaios: `emitida` recusa, `paga` recusa, **nenhuma das duas deixa fase escrita**, e `pendente_confirmacao` passa (sonda positiva) |
| «A aplicação lê as quatro e não escreve nenhuma» | Com `INSERT` concedido, duas das quatro tabelas desfaziam uma guarda e não só uma convenção: no `payment_confirmers` um tenant acrescentava-se a si próprio à lista de quem pode confirmar (e o `WITH CHECK` da `tenant_iso` **não** o impedia — a linha era do próprio tenant), e na `manual_confirmations` escrevia-se uma `declaracao_cliente` com o `actor_contact_id` à escolha, o que faz escolher **quem o cliente é** | `TestPrivilegiosDasQuatroTabelas`: a sonda positiva (a aplicação **lê** as quatro), `42501` no `INSERT` das quatro, `42501` no `UPDATE` e no `DELETE` das duas de registo, e a sonda positiva do conjunto — ler-e-não-escrever **não** bloqueia o caminho, porque as cinco funções correm |

**E duas medições que não são de um critério e que o ticket trouxe:**

- **A tabela pura do `manual.ts` e a função da base concordam caso a caso.**
  `TestAcordoComATabelaPura` corre **onze** casos — legítimo, cliente, estranho, inactivo, valor
  a menos, valor a mais, diário, por contacto, sem diário, acima da dupla, sem dupla — e exige a
  mesma `decisao` e o mesmo `motivo` dos dois lados, contra um PostgreSQL real. As duas a
  divergir é o defeito perfeito: a suite de unidade verde, a base a recusar outra coisa, e o
  agente a dizer ao dono uma razão que não é a razão.
- **As cadeias SQL que o módulo envia correm.** `TestCadeiasDoModulo` lê as seis constantes
  `SQL_MANUAL_*` **do próprio ficheiro TypeScript** e corre cada uma contra a base, com a
  cobrança no estado que ela pede. Sem isto, uma mudança de nome de parâmetro na revisão deixava
  o módulo a falar com uma função que não existe, e **nenhum gate dava por nada**: o *gate* 4
  compila TypeScript e não fala com a base.

### A revisão adversarial, e o que ela mudou

Uma passagem, três instrumentos em paralelo — a revisão SQL como atacante, os
ensaios e a evidência das caixas, e a concordância entre as duas implementações
da regra —, cada um sem ter visto o raciocínio de quem escreveu. Devolveram
**quarenta e três** achados. Os que mudaram o ramo estão abaixo; os que não
mudaram estão na dívida documental **187 a 190**, com credor cada.

**Os três convergiram num defeito só, e é o mais grave que este ticket teve.**

> A fase `confirmacao` é escrita por **três** decisões — `confirma`, `retem` e
> `exige_segunda`, as três com `valor_bate` verdadeiro, porque as três passam o
> M-4 antes de se decidirem — e **quatro** leitores liam-na como aprovação.

| Leitor | O que deixava passar |
|---|---|
| **o G8** | Aceitava a fase de uma confirmação **retida para ops** como prova de que M-1…M-5 foram cumpridos. E o `kamba_app` tem `EXECUTE` em `append_payment_event` — tem de ter, é o caminho do facilitador —, pelo que bastava chamar a porta do ledger com `authn_method='manual'` e o `actor_id` daquela tentativa para a cobrança ficar **paga**: sem a segunda assinatura do M-5 e por cima da retenção do M-3. Era exactamente o ataque que o cabeçalho da revisão diz que o G8 existe para fechar |
| **a primeira assinatura do M-5** | Contava uma tentativa retida como aprovação, pelo que uma cobrança acima do limiar ficava paga com **uma** aprovação genuína e um registo a dizer `segunda_aprovacao`. E, ao contrário, trancava o próprio confirmador fora da cobrança dele **para sempre**, com `mesmo_confirmador` |
| **a `manual_janela`** | Somava ao dia o dinheiro de cobranças que **não** foram pagas, contra o que o `COMMENT` dela afirma — e a primeira retenção do dia empurrava a seguinte, propagando «retido para análise» a confirmações legítimas. No caminho da dupla era pior: depois de um `exige_segunda`, a própria cobrança em avaliação já estava no conjunto e a porta somava-lhe o montante **outra vez** |
| **a idempotência** | Devolvia `decisao = 'confirma'` para **tudo** o que não fosse `rejeicao`. A reentrega de uma mensagem retida — que é a razão escrita para este ramo não levantar, porque quem reentrega é o CHR — respondia «confirmado» com `motivo = 'limite_diario'` e `estado_novo = 'pendente_confirmacao'`, três campos a contradizerem-se. E o `canal_msg_id` da mensagem «paguei» do próprio cliente devolvia `confirma` com `valor_bate` nulo |

**Nenhum dos quatro se corrige por si:** o predicado que faltava é o mesmo nos
quatro. Fecha-se com a coluna `manual_confirmations.decisao`, de domínio fechado,
que faz o registo dizer **o que aconteceu** — que é o que o M-6 pede — em vez de
deixar quatro leitores a inferi-lo de uma fase sobrecarregada. Emenda 1.62 do
dicionário.

**Sobre a ressalva de governação que um dos revisores levantou**, e que vale
responder por escrito: ele escreveu que «alterar o critério do G8 é mudar um
gate, logo a decisão é do fundador e eu entrego a medição, não a
implementação». A cautela é a certa e a regra não se aplica aqui. O critério do
§5 é «G8 | Limites (só humano): M-2..M-5 cumpridos» e **não muda**: o que muda é
a implementação, que era *mais fraca* do que o critério que diz cumprir. Só o
ramo `confirma` da `manual_confirmar` é alcançável com M-1, M-3, M-4 e M-5 todos
cumpridos, pelo que `decisao = 'confirma'` é o procurador fiel daquela frase e
`fase IN (…)` era um procurador mais fraco do que ela. Aproximar a implementação
do critério é correcção; a regra de bloqueio que precisa do fundador é a que
acrescenta um contexto exigido ao *ruleset*, e nenhuma destas linhas o faz.

**As outras oito correcções de produto:**

| O que | Porque era defeito |
|---|---|
| O M-4 **saltava** com `p_valor_declarado_minor` nulo | `v_bate := (p_valor = amount)` dá `NULL`, e `IF NOT v_bate` com `NULL` não dispara: a execução seguia para os limites e para a dupla e podia chegar a `confirma` **sem o desafio do valor ter corrido**. O que impedia o pagamento era só o G8 — isto é, uma regra do §4.2 passava a depender de um *trigger* do §5. É a lição que a `0029` escreveu no `_append` (`NULL <> x` avalia a `NULL`) e que este ticket não aplicou. Passa a `IS NOT DISTINCT FROM` |
| A `manual_confirmar` **não exigia os dois argumentos** sem os quais não há acto humano | Com `p_actor_contact_id` nulo a decisão certa era tomada e o `INSERT` morria no `NOT NULL` com `23502`, pelo que a fase de `rejeicao` e o `confirmacao_manual_rejeitada` que o M-6 exige **não se escreviam** |
| A `manual_reverter` aceitava **qualquer** actor | Escrevia `actor_kind='ops'` sem confrontar ninguém com `payment_confirmers`: um turno de conversa movia qualquer cobrança `paga` para `reembolso_pendente` e abria um caso pelo valor inteiro — a «abuso de reembolso» do §9. O argumento escrito de defesa protegia o **montante** do caso e não a legitimidade de quem o abre |
| A idempotência da `manual_reverter` casava **qualquer** fase | Um `canal_msg_id` já usado por uma confirmação fazia a função sair pelo ramo da repetição e **não reverter nada**, em silêncio. Passa a casar só fases `reversao` — e a dizer por extenso que o identificador pertence a outra fase, em vez de deixar chegar um `23505` do `manual_confirmations_msg_uq` |
| «Quem é o cliente» era a declaração **mais antiga** | A `manual_expirar_confirmacao` já lia a mais **recente**, e as duas discordavam: com duas declarações na mesma cobrança — alcançável depois de uma ronda expirar, e há ensaio disso —, a guarda do M-1 protegia o declarante antigo e o cliente da ronda a correr não estava protegido por guarda nenhuma |
| A primeira assinatura não tinha **fronteira de ronda** | A aprovação de uma ronda que o F-18 já fechou servia de primeira assinatura numa ronda nova: a dupla do M-5 concluía-se com uma assinatura de ontem. Passa a recortar por `criado_at >= v_ronda` |
| O `rotuloDaEvidencia` lia «o que vem antes do primeiro dois-pontos» | `sto://a/b.jpg` dava `"sto"`: uma referência **sem** rótulo a passar por rotulada, no campo cuja única função é dizer «isto não é prova». Lê agora contra o rótulo único, com a mesma forma do `CHECK` da base |
| Mais quatro no `manual.ts` | O `clienteContactId` nulo **saltava** a porta do M-1 em vez de recusar (a base levanta: os dois lados passam a falhar fechado); a `janelaDeSilencioSegundos` devolvia **segundos** e dizia no comentário que era para o parâmetro que é em **horas** — quem a seguisse punha a janela do F-18 em dez anos, e saiu por não ter chamador nem ensaio; o `expiraEm` aceitava um instante **sem fuso**, que o `Date` lê em hora local e devolve com `Z` de aspecto correcto; e o `evidenciaNaoProva` não aparava nem recusava rotular o que já estava rotulado, corrompendo a referência numa tabela sem `UPDATE` |

**E seis achados sobre a própria evidência deste bloco, que é a parte que mais
vale.** Duas caixas estavam marcadas sem prova que as sustentasse:

- **O critério 6 não tinha medição de acumulação nenhuma.** Em todos os ensaios
  da janela a soma do dia e a contagem do contacto começavam a zero, pelo que
  `soma + amount > tecto` dava o mesmo que `amount > tecto`: o que estava medido
  era um tecto **por pedido**, não um tecto diário nem um de 24 h. A mutação que
  isso deixava sobreviver é apagar os dois termos acumulados da função — e a
  regra que eles implementam é a que o §9 nomeia contra «um comprador a juntar
  confirmações». Fechado com seis ensaios que confirmam **uma** cobrança e medem
  a seguinte, incluindo o que prova que uma retenção **não** consome o tecto.
- **A caixa «pagamento só por evento autenticado» apoiava-se num G8 que não
  media limite nenhum** — ver acima. Fechada com quatro ensaios que semeiam a
  fase de cada decisão e exigem que só a `confirma` sirva, com a sonda positiva
  a mudar **uma** coisa: a decisão.
- A janela do F-18 estava medida **em leitura e não em grandeza**: trocar
  `hours =>` por `mins =>` deixava os dois ensaios verdes. Fechado com um ensaio
  que empurra a declaração duas horas para trás e exige que `3` não expire e `1`
  expire.
- A sonda de RLS da `manual_confirmar` **ficava verde pela guarda de estado**:
  corria sobre uma cobrança `paga`, onde a invisibilidade e o estado levantam o
  mesmo `23514`. Corre agora sobre uma em `pendente_confirmacao` e prende a
  mensagem da RLS.
- O irmão negativo do `humano_exige_actor`, no `test_porta.py`, **passou a ficar
  verde pelo G8** que este ticket acrescentou: eu corrigi a sonda positiva e
  deixei a irmã. Semeia agora a fase também.
- O canário do *lint* de importações **era derivado da lista que guarda**:
  apagar `"ocr"` dela deixava o ensaio verde com uma varredura que já não
  procura OCR. A composição da lista está presa à parte, e a varredura passou a
  ver importações partidas por linhas, que a regex anterior não via.

**E duas medições que este bloco e o código *nomeavam* e que não existiam** —
`test_as_propostas_nao_entram_em_decisao_nenhuma` e
`test_a_tabela_pura_concorda_com_a_base`. É a mesma classe de defeito que uma
caixa marcada com evidência que não a sustenta, dentro dos ficheiros que a
condenam. Os nomes foram corrigidos para os ensaios que existem.

**O que fica sem se fechar, com credor:** as quatro dívidas **187 a 190** — a
aresta da **disputa** do §7.1, que este ticket não fechou (deu-lhe uma vizinha,
a reversão do M-8); o `pode_confirmar` que o M-1 nomeia e que não existe em DDL
nenhum; as duas metades de regras de ops implementadas a meio, com o
`exigir_dupla` do domínio de `fraud_signals` escrito e nunca usado (credor
KAM-060); e a guarda do cliente a ler a sua única fonte de verdade de um
argumento do chamador, que só fecha com a FK para `orders_mirror` que o KAM-055
traz. E uma observação de forma do terceiro instrumento, aceite: o
`TestAcordoComATabelaPura` não lê o `manual.ts` — é uma terceira transcrição das
regras, pelo que um erro em que os dois lados concordem fica verde. O padrão
certo está no ficheiro ao lado (`TestCadeiasDoModulo`, que lê as constantes do
próprio ficheiro TypeScript); fechá-lo exige exportar os casos do TS para JSON
no *build*, e isso é uma peça de infra-estrutura de ensaios e não deste ticket.
Fica dito aqui em vez de marcado.

### Verificação da Definition of Done

| Caixa | Estado | Prova |
|---|---|---|
| Todos os Critérios de Aceitação satisfeitos e demonstráveis | **satisfeito** | Os nove acima. **São nove e não oito**, e vale dizê-lo: a contagem é a do bloco |
| Pagamento só por evento autenticado: o caminho `humano_auditado` exige actor, desafio de valor e limites; nenhum código marca `paga` por imagem ou texto do cliente | **satisfeito** | Três barreiras em série, e nenhuma depende das outras. (1) O `next_state` dá `paga` por **um** caminho só — `pagamento_confirmado` com `decisao='aceite'` —, que é o único que passa pela `confirmar_exige_autenticacao` (KAM-053). (2) O `humano_exige_actor` impõe o `actor_id`. (3) O **G8** exige a fase auditada com o mesmo actor e com `valor_bate`. Da imagem: a `manual_declarar` não escreve `pagamento_confirmado` nenhum (`test_a_declaracao_nao_confirma_nada`), e nenhum módulo do adaptador lê o conteúdo dela (*lint* com canário por fragmento) |
| Idempotência: repetir a mesma confirmação não duplica efeitos; teste de repetição presente | **satisfeito** | Critério 9. A chave é a restrição `manual_confirmations_msg_uq` e não um `ON CONFLICT`: a segunda chamada **lê** a linha e devolve-a com `repetida = true`, sem escrever evento nenhum — e não levanta, porque quem reentrega uma mensagem teria de distinguir «já estava» de «falhou» apanhando um `23505` pelo nome da restrição. Cobre os três caminhos que escrevem: declaração, confirmação e reversão |
| Isolamento de tenant e de contacto: RLS em `payment_confirmers` e `manual_confirmations`; caso novo na suite cruzada | **satisfeito, com a fronteira escrita** | RLS `FORCE` e política `tenant_iso` nas **quatro** tabelas (`rls.enable_tenant_rls`), e o X-05 do *gate* 6 descobre-as pelo catálogo — entram na verificação sem ninguém as declarar, e o `ci/rls_exceptions.yaml` continua **vazio**. Casos novos na suite cruzada: a `refund_cases` e o `fraud_signals` ganharam **receita de sementes**, pelo que o X-03/X-04/X-05 corre sobre elas. As outras duas estão em `SEM_RECEITA_COM_RAZAO`, cada uma com a sua razão escrita — a `manual_confirmations` porque nenhum papel tem `INSERT` e o `charge_id` obriga a semear uma cobrança (que já está dispensada pelo `assert_beneficiary`), e o `payment_confirmers` por uma razão que essa lista ainda não tinha: **nenhuma das seis colunas dela pode levar um canário** (dois domínios fechados, dois booleanos, um instante e duas FK), e libertar o `contact_id` parte a bateria de identidade — medido, sete ensaios vermelhos. O isolamento das duas prova-se no `TestIsolamentoDaConfirmacao`, com sete ensaios que incluem o que essa bateria não sabe fazer: as funções `DEFINER` **recusam** com o contexto de B sobre uma cobrança de A (o `FORCE` prende também o dono), e um contacto que **está** em `payment_confirmers` do tenant B não confirma uma cobrança de A — que é a RLS cruzada que esta caixa nomeia |
| Privacidade: sem telefone nem texto de mensagem nos logs; contacto por `contact_id` | **satisfeito** | Por inventário e por barreira, e não por convenção. O `test_inventario.py` declara as quatro tabelas coluna a coluna com a resposta a «isto guarda dados pessoais?», e **nenhuma** guarda telefone, BSUID ou nome: o confirmador é um `contact_id`, o `canal_msg_id` é um identificador opaco da Meta e não o conteúdo da mensagem, e a `evidencia_ref` é uma referência ao anexo e nunca o anexo. A barreira do `payload` é a da `append_payment_event` (guarda de PII da `0004`, que recusa padrões de telefone no `payload` **e** no `motivo`), e os `payload` que este ticket escreve levam identificadores e agregados. Os *templates* do M-9 passam por «nenhum aviso tem telefone nem texto do cliente» |
| Observabilidade: `manual_confirmations_total{fase}` e alerta de desvio semanal | *(caixa vazia)* — **parcial** | **Declarado e não emitido**, pela mesma razão que o `payment_events_total{tipo}` do KAM-053: a emissão é I/O e quem a faria é o serviço `pay`, que **não existe** nesta árvore (dívida 148). O que está feito: o nome da métrica (`METRICA_CONFIRMACOES`), as etiquetas (uma série por fase, com ensaio que prende as cinco contra `FASES`) e o nome do alerta (`ALERTA_DESVIO_SEMANAL`). O **limiar** do desvio fica de fora de propósito — é *proposta* e calibra-se no **KAM-096**; escrevê-lo num módulo que não lê *entitlements* era o endurecimento silencioso que o `PROPOSTAS_DE_OMISSAO` existe para evitar. Credor: o serviço `pay`, o mesmo do *worker* do §5.1 |
| Dois revisores; cobertura ≥ 90%; limites registados como propostas a calibrar | *(caixa vazia)* — **duas de três** | **Cobertura: satisfeita.** `tools/coverage_gate.py` dá o estrato `critico` a **97%** (mínimo 90%), com o `manual.ts` a **99%** (948/954 linhas) e o módulo `pagamentos` a 98%. **Limites: satisfeito.** Os quatro vivem em `entitlements.limites` e nenhum está em constante — `PROPOSTAS_DE_OMISSAO` é documentação, com ensaio a provar que não entra em decisão nenhuma, e as **duas chaves de janela não têm proposta nenhuma** porque o §4.2 M-3 não dá valor a nenhuma (dívida **186**, credor KAM-096). A emenda 1.61 do dicionário registra os quatro como propostas. **Dois revisores: devolvida, e não bloqueia.** A revisão adversarial deste ramo é **uma** das duas assinaturas — um agente que não viu o raciocínio de quem escreveu —, e a segunda é um revisor de dinheiro que só o fundador pode nomear. **E o fundador decidiu que na fase inicial as fusões seguem com o CI verde sem esperar revisão humana, e isso vale até produção** — pelo que a caixa fica vazia com o credor escrito e **não** é uma condição de fusão. A diferença importa: uma caixa vazia por decisão registada é informação, e uma caixa marcada «em espírito» era uma assinatura inventada. Credor: **o fundador** |

**O que não se cumpre, nomeado:**

- **A observabilidade fica a meio, e a metade que falta não é deste ticket.** As métricas e o
  alerta estão nomeados e testados; emiti-los exige um processo que chame as portas, e esse
  processo é o serviço `pay`. É a mesma fronteira que o KAM-053 escreveu para o
  `payment_events_total{tipo}` e para os quatro alertas do ledger.
- **O segundo revisor de dinheiro não está nomeado, e isso não bloqueia a fusão.** A
  revisão adversarial cobre uma das duas assinaturas que a DoD pede; a outra é uma
  decisão de quem pode nomear revisores de dinheiro. O fundador decidiu que na fase
  inicial as fusões seguem com o CI verde sem esperar revisão humana, e isso vale até
  produção: a caixa fica vazia com o credor escrito, e não marcada «em espírito».
- **Três divergências entre o bloco e fontes acima dele ficam registadas e não emendadas**
  (dívidas **184**, **185** e **186**): o `authn_method='humano_auditado'` do critério 5, que a
  base recusa e que o próprio §4.2 M-6 contradiz; o `expires_at` do critério 7, que o *gate* 3b
  recusa; e os dois limites do M-3 que o documento nomeia e **não quantifica** — este último com
  consequência medida, porque um tenant sem eles tem **todas** as confirmações retidas para ops.
  A letra de um critério é de quem o escreveu; o que este ticket entrega é a medição.
- **A suite `tests` do *gate* 8 correu em subconjunto** (quatro módulos) e não inteira, pela
  razão escrita acima da tabela de comandos. O CI corre-a inteira.
- **Uma ressalva de forma, e fica escrita em vez de corrigida.** O *commit* de *merge* que
  integrou a `main` (o `8047a46`, do KAM-178) leva ao colo duas coisas que deviam ter tido
  *commit* próprio: o `db/tests_pagamentos/test_downgrade_0032.py` e a passagem da
  `downgrade` da revisão a chamar `rls.disable_tenant_rls`. **Não se reescreve**, e a
  razão é a mesma que a dívida 170 dá para um caso próximo: reescrever a história custa
  um *force-push* e um ciclo inteiro de CI para mudar a **forma** de uma coisa cujo
  **conteúdo** está certo, e o *gate* 2 dispensa `^Merge ` por construção — pelo que
  trocava um defeito de forma por um de história. Diz-se aqui porque um *commit* de
  *merge* que traz código de produto é exactamente o que um revisor deve poder ver sem
  ter de o descobrir.

### Handoff para Claude Code

```text
És o executor do ticket KAM-054 da KAMBÁ. Lê specs/EPIC-05_Pagamentos_Billing.md (bloco KAM-054) e
docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md (§4 inteiro, §6.3, §7.2 F-18, §9) e ADR-013.
Objectivo: ManualProvider com payment_confirmers, manual_confirmations e refund_cases; fluxo
declaração do cliente -> desafio do valor -> confirmação -> segunda aprovação acima do limiar.
- Só confirma quem está em payment_confirmers (BSUID do canal), nunca por texto; o cliente nunca confirma.
- Imagem de comprovativo = evidencia_ref 'nao_prova'; nunca a leias para decidir.
- Limites (50.000 Kz, 20.000 Kz) vêm de entitlements e são PROPOSTAS a calibrar; sem tolerância no valor.
- Reverter = evento compensatório + refund_cases; nunca apagar. Tudo via append_payment_event.
Não expandas escopo: eventos EVT e transição da encomenda (KAM-055); anomalias (KAM-060).
Testes: unit (tabela M-1..M-5), integração, abuso, idempotência, RLS. PR com o template (§7).
```

---

## KAM-055 — Eventos `payment.confirmed` e `payment.manual_confirmed` e transição da encomenda

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 0 |
| Tipo | feature |
| Prioridade | P0 |
| Estimativa | M |
| Dependências | KAM-054, KAM-044, KAM-005, KAM-006 |
| Bloqueia | KAM-058, KAM-096, KAM-097, KAM-108, KAM-117, KAM-267, KAM-277, KAM-282 |
| Responsável sugerido | Engenheiro de Pagamentos |
| Documentos de referência | `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` (§5, §7.1), `../docs/tecnica/06_Dados_Eventos_Analytics.md` (§4, §5, §6.3), `../docs/tecnica/03_Core_Comercio.md` (§6.2, §6.5, §6.6), `../docs/tecnica/00_Arquitectura_Solucao.md` (§6.1, §13.2), ADR-009, ADR-013 |

### Contexto
O gate da Fase 0 (KAM-108) exige que uma conversa real crie um pedido, receba `payment.confirmed` ou `payment.manual_confirmed` e que o evento seja consumido pela vertical Serviços. `payment.manual_confirmed` existe porque misturar os dois sob `payment.confirmed` esconderia a diferença de autenticação (`../docs/tecnica/06` §5). O COM só transita a encomenda por estes eventos; o `falhada` da cobrança nunca é estado de encomenda.

### Objectivo
Registar os contratos v1 dos eventos de pagamento, preencher o mapeamento ledger → evento, e implementar no COM o consumidor idempotente e ordenado que leva `aguarda_pagamento`/`pendente_confirmacao` a `paga`, consome as reservas e emite `order.paid`.

### Critérios de Aceitação
- [x] Existem `contratos/eventos/payment.confirmed/v1.schema.json`, `payment.manual_confirmed`, `payment.reference_issued`, `payment.failed` e `payment.expired` com `additionalProperties:false`, sem telefone nem texto, e o teste de compatibilidade (KAM-007) passa.
- [x] `pagamento_confirmado` com `authn_method` em `hmac_sha256`/`status_pull` emite `payment.confirmed`; com `humano_auditado` emite `payment.manual_confirmed`; nunca existe um emitido sem o `authn_ok=true` correspondente no ledger.
- [x] O mesmo evento entregue 10 vezes produz 1 transição, 1 `order.paid` e 1 linha em `events_consumed`.
- [x] O consumidor está registado com `exige_ordem=true`; um `payment.*` que chega antes de `aguarda_pagamento` é adiado 5 s e, esgotadas as tentativas, vai para a DLQ sem aplicar transição inválida.
- [x] `paga_via` fica `provider_autenticado` ou `manual_auditado` conforme o evento; as reservas passam a `consumida` e `paga_at` é preenchido na mesma transacção que `order_state_log`.
- [x] Um evento cujo `valor_minor` difere de `orders_mirror.total_minor` não transita a encomenda e gera `payment.failed`.
- [ ] Um `payment.confirmed` para encomenda `expirada` ou `cancelada` não aplica a transição (o caso completo é KAM-050), vai para a DLQ com `erro='estado_incompativel'` e alerta Sev1.
- [x] Migração `NNNN_payment_order_fks` acrescenta as FK `payment_charges.order_id` e `payment_events.order_id` para `orders_mirror`, reversível.
- [ ] p95 de `payment.confirmed` no ledger até `order.paid` ≤ 5 s em 100 eventos simulados.

### Detalhes Técnicos
- **Componentes:** PAY, COM, EVT. Produtor: `append_payment_event` via `evt_emitir`; consumidor no COM com `transition` por CAS (`UPDATE … WHERE id AND version AND estado`), conforme `../docs/tecnica/03` §6.2.
- **Payload:** `order_id`, `charge_id`, `provider`, `referencia`, `valor_minor`, `moeda='AOA'`, `autenticacao{metodo, provider_event_id}`. O doc 06 §4 exemplifica `valor_kz`; `../docs/tecnica/03` §5.1 e `../docs/tecnica/04` usam unidades menores. Este ticket fixa `valor_minor` e regista a divergência em Riscos.
- **O nome `*_minor` de que este ticket depende está ratificado, e `valor_kz` continua proibido.** A comparação que o critério 2 pede — o `valor_minor` do evento contra `orders_mirror.total_minor` — assenta em colunas `*_minor` dentro de `platform`, e a allowlist `EM_UNIDADE_MENOR` de `db/tests/test_catalogo.py` (*gate* 8) que as autoriza foi **ratificada pelo fundador a 2026-11-03**: KAM-172, [`../docs/adr/ADR-L008-allowlist-de-colunas-em-unidade-menor.md`](../docs/adr/ADR-L008-allowlist-de-colunas-em-unidade-menor.md). Duas consequências práticas: a `payment_charges` e a `payment_events` deste caminho chegaram já com o **KAM-053** (revisão `0029`) e as suas entradas estão escritas, pelo que este ticket não acrescenta coluna de dinheiro nenhuma a `platform` — só as FK; e a divergência do doc 06 §4, que exemplifica `valor_kz`, continua a resolver-se contra este ticket e não a favor dele — o sufixo `_kz` é proibido **sem excepção** no *gate* 8, com canário que o prova.
- A reconciliação final antes de expirar (`../docs/tecnica/03` §6.5) e o pagamento tardio (§6.6) são de KAM-045/KAM-050; aqui só se garante que não há transição inválida.
- Tabela de mapeamento versionada em `payment_event_map` (SemVer); alterá-la é MINOR.
- `payment.failed` e `payment.expired` alimentam o HND (humano) e o COM; DLQ de `payment.*` é Sev1 (`../docs/tecnica/06` §6.4).
- O consumidor usa o padrão de `../docs/tecnica/06` §6.3 e requer `events_consumed`. **A frase anterior desta linha dizia que faltava o KAM-006 nas dependências do mestre, e isso deixou de ser verdade:** as três superfícies — a linha do §4 de `specs/INDICE.md`, a tabela-resumo do §3 deste epic e a tabela deste bloco — escrevem todas `KAM-054, KAM-044, KAM-005, KAM-006`, e o *gate* 3c confirma-as a dizer o mesmo. Corrigido pelo PR do KAM-055, que a mediu ao arrancar.

### Testes Requeridos
- Unit: mapeamento ledger → evento; comparação de valor.
- Integração: ledger → outbox → consumidor → `orders_mirror` com Postgres e Redis reais; ordem inversa; duplicados ×10; concorrência de duas transições (CAS).
- Contrato: schemas v1 e *lint* de PII (`../docs/tecnica/06` §7.3).
- Fim-a-fim: caminho Manual até `order.paid` consumido pela vertical Serviços (insumo do KAM-108).

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] Pagamento só por evento autenticado: `paga` só por estes dois eventos; sem atalho por input de utilizador.
- [ ] Idempotência: duplicados ×10 e reentrega após *crash* a meio testados.
- [ ] Isolamento: o consumidor aplica `tenant_id` do envelope e RLS; caso na suite cruzada.
- [x] Privacidade: eventos sem telefone, nome ou texto; só `contact_id` e referências.
- [ ] Observabilidade: métricas de lag `payment→order.paid` e DLQ de `payment.*`; versão SemVer dos schemas atribuída.
- [ ] Migração reversível; dois revisores.

### Verificação dos Critérios de Aceitação

Medição de **2026-11-06**, contra o PostgreSQL **18.6** descartável que o
[`../db/gate_bd.py`](../db/gate_bd.py) levanta (`pgvector/pgvector:0.8.7-pg18`,
fixado por *digest*) e contra o Node **24.21.0** em contentor, fixado pelo mesmo
*digest* que o `.node-version` escolhe. Reproduz-se com:

```text
python db/gate_bd.py --suite tests_pagamentos    -> Ran 229 tests / OK
pnpm --filter @kamba/core-ts run test            -> tests 2198, pass 2197, fail 0
pnpm --filter @kamba/com run test                -> tests 382,  pass 382,  fail 0
pnpm -r run typecheck                            -> 0
python db/mutacoes.py --aplicaveis               -> 969 mutacoes conferidas, 0 nao aplicaveis
canon_lint check / canario / dict_export --check  -> 0 / 0 / 0
```

**O que esta revisão descobriu, e que não está nos critérios:** encher a
`payment_outbox_map` **não era suficiente e não era o trabalho**. O passo (7) da
`0029` emitia com agregado `payment_charge` e um `payload` de cobrança, e os
cinco contratos que o critério 1 nomeia declaram `agregado.tipo` com
`const: "order"` e um `payload` fechado que exige `order_id`. As duas metades do
defeito mediram-se: o envelope violava o esquema do próprio evento, **e** o
consumidor não conseguia funcionar — o `ESTADO_PRETENDIDO` pergunta pelo estado
de um agregado `order` e a `MaquinaNaBase` devolve `null` para qualquer outro,
pelo que todo o `payment.confirmed` adiava e acabava na DLQ por tentativas
esgotadas. Os critérios 1 e 3 não podiam ser verdadeiros ao mesmo tempo com o
produtor como estava.

| # | Critério | Estado | Evidência |
|---|---|---|---|
| 1 | Os cinco esquemas v1 com `additionalProperties:false`, sem telefone nem texto, e o teste de compatibilidade (KAM-007) passa | **satisfeito**, e **não por este ticket** | Os cinco existem desde o KAM-007 (`ef3d351`) e o KAM-159 acrescentou-lhes a `v2`. Medido nos cinco: `additionalProperties: false` em **todos** os níveis de objecto (4, 4, 3, 3 e 3 níveis), `classe_pii` com `enum: ["P0"]`, `agregado.tipo` com `const: "order"`, e nenhum `$defs`/`oneOf`/`allOf`/`patternProperties`. O `contract_diff pii` dá **0** nomes de campo proibidos e **0** ficheiros com padrão de telefone sobre os **76** contratos; o classificador de compatibilidade é a verificação `diff` do mesmo comando. **Duas divergências declaradas:** os *Detalhes Técnicos* escrevem `charge_id` no `payload` e nenhum dos cinco o tem — a `v1` e a `v2` estão publicadas, pelo que acrescentá-lo é uma `v3` e não uma correcção, credor **KAM-007**; e o `payload.motivo` do `payment.failed/v1` é `{"type": "string"}` nu, sem `maxLength` nem `pattern`, que nenhuma verificação do *gate* 7 apanha (credor **KAM-007**, registado em `../docs/dividas-documentais.md`) |
| 2 | `pagamento_confirmado` com `hmac`/`consulta` emite `payment.confirmed`; com `manual` emite `payment.manual_confirmed`; nunca existe um emitido sem `authn_ok=true` | **satisfeito** | As **sete** linhas da `payment_outbox_map` que a `0035` escreve, confrontadas com a constante declarada em `test_fks_e_mapa.py` (`test_o_mapa_e_exactamente_o_declarado`, `assertEqual` do conjunto inteiro — uma linha **a mais** é tão grave como uma a menos). A terceira metade é uma **barreira e não uma convenção**: a `payment_evt_payload` levanta `23514` se o `authn_ok` não for verdadeiro (`test_o_payload_recusa_um_confirmado_sem_autenticacao`, nos dois tipos). **A tradução dos três nomes do critério estava decidida em três superfícies**, e nenhuma é interpretação: o `payment_events_authn_method_ck` da `0029` fecha o domínio em `hmac`/`consulta`/`manual`/`sistema` (KAM-053, emenda 1.13 do KAM-141), e os contratos publicados declaram `enum: [hmac, consulta]` no `payment.confirmed` e `enum: [manual]` no `payment.manual_confirmed`. A divergência da letra é a dívida **180**, com credor |
| 3 | O mesmo evento 10 vezes produz 1 transição, 1 `order.paid` e 1 linha em `events_consumed` | **satisfeito** | `test_o_mesmo_evento_dez_vezes...` de `../services/com/tests/payments.efeito.test.ts`, com o `consumir` da biblioteca e **não** só com o efeito — a idempotência vive no `INSERT … ON CONFLICT DO NOTHING`, e testar o efeito dez vezes media a função errada (ela não é idempotente, e não tem de ser). Afirma os quatro números: desfechos `["aplicado", ×9 "duplicado"]`, `version` 3→4 (**uma** transição), **um** `order.paid`, **uma** linha de `order_state_log` e **um** consumo de reservas, com **dez** tentativas de marca. A unicidade `(consumer, event_id)` e a RLS da tabela são medidas em `db/tests_eventos_consumo/` (KAM-006) e não aqui |
| 4 | O consumidor está registado com `exige_ordem=true`; um `payment.*` antes de `aguarda_pagamento` é adiado 5 s e, esgotadas as tentativas, vai para a DLQ sem transição inválida | **satisfeito** | **Três barreiras, e nenhuma substitui as outras.** (a) A restrição `evt_subscricoes_payment_exige_ordem` da `0005` recusa a configuração errada do lado da base. (b) O processo declara `exigeOrdem: true` e **verifica** ao arrancar: `../services/com/tests/payments.arranque.test.ts` mede os quatro casos de recusa (sem linha, uma das duas em falta, inactiva, `exige_ordem` falso) e a sonda positiva, mais a propriedade que justifica as duas leituras serem duas (a global passa com zero subscrições e a desta não). **As decisões vivem no `arranque.ts` e não no `consumidor.ts`, e a separação é medida:** o padrão `*/payments/*` cai no estrato `critico` de `../ci/thresholds.yaml`, cujo limiar de 90% é **agregado** (o `tools/coverage_gate.py` soma as linhas de todos os ficheiros do estrato e compara uma percentagem só, partilhada com `tenant_guard`, `identity`, `storage`, `logger` e `ten`), e o ponto de entrada — dois `Client` do `pg`, um `Worker` do BullMQ e um `serve` do Hono — não produz cobertura V8: ficaria a **0% das suas linhas** a diluir esse agregado. Sem partir o ficheiro, excluir a casca excluía também as guardas. (c) O adiamento e a DLQ são do `consumir`/`processar` e estão medidos em `packages/core-ts/tests/eventos.consumo.test.ts` com o `ADIAMENTO_POR_OMISSAO = 5` e as `TENTATIVAS = 6`. **A linha de `evt_subscricoes` é configuração de implantação e não migração** — medido: nada neste repositório semeia uma subscrição, para nenhum consumidor, e a tabela diz que consumidores estão implantados. **E `evt_subscricoes` não é a única superfície que diz quem subscreve, nem este é o único consumidor destes dois eventos** — vale dizê-lo, porque um produtor escrito sem saber quem consome é meio trabalho. Medido no `registry/` da base integrada (`bb9b5c6`, depois do KAM-039): a vertical **`vendedor`** subscreve os dois com `notifica: [cliente, dono]` e tem texto para ambos no `eventos/handlers.py`, e a **`servicos`** subscreve-os **sem** `notifica`, com desfecho `sem_accao` contado e credor **KAM-047** no `ACCOES_POR_LIGAR`. As duas são declaração de configuração por vertical e não linhas daquela tabela. **A consequência para este ticket está escrita no módulo delas e não é nova:** a `PortaDeContacto` por omissão (`ContactoPorLigar`) levanta, pelo que um `payment.confirmed` esgota a escada do §6.4 e abre entrada Sev1 na DLQ enquanto ninguém resolver `(order, id) → contact_id` — credor **KAM-041**, nomeado lá. Este ticket **não** cria essa dívida: antes dele o envelope saía agregado por `payment_charge`, que aquela porta também não resolve. O que ele muda é que o agregado passa a ser o `order`, que é exactamente aquele de que o KAM-041 é credor — isto é, torna a dívida pagável em vez de a deixar sem endereço. **E «registado» lê-se pelo precedente do KAM-006**, que é quem criou este mecanismo: o critério 7 daquele bloco («o arranque falha com `payment.*` sem ordem») fechou com **as duas** metades — a restrição e a verificação de arranque —, com a razão escrita «as duas existem porque uma guarda que depende da outra não é uma guarda». Aqui há uma **terceira**, que aquela não tem: o KAM-006 verifica só a invariante global, e esta verifica que a subscrição **deste** consumidor existe e está activa — sem ela, o processo ficava vivo, verde e surdo, porque o publicador só entrega a uma subscrição activa |
| 5 | `paga_via` fica `provider_autenticado` ou `manual_auditado` conforme o evento; as reservas passam a `consumida` e `paga_at` é preenchido na mesma transacção que `order_state_log` | **satisfeito** | `test_a_via_de_pagamento_deriva_da_causa_e_nao_de_um_argumento`, nos dois tipos, confrontado com o `VIA_POR_CAUSA` do contrato do módulo — **o `paga_via` não se passa, deriva da causa** dentro do `transition`, e passá-lo por argumento abria a porta a um chamador que dissesse `manual_auditado` sobre um evento do facilitador. O `paga_at` e a linha de registo saem no mesmo caso feliz (`test_o_caminho_feliz...`: o `paga_at` é o `$6` do `SQL_TRANSITAR` e é afirmado igual ao relógio injectado — a propriedade é vir do `agora` das dependências e não de um `now()`; mais uma linha de `order_state_log` e um `order.paid`). **As reservas têm aqui uma afirmação mais fraca, e diz-se:** o duplo deste ficheiro conta as chamadas ao `SQL_CONSUMIR` sem lhe ler a instrução, ao contrário do que faz com o `SQL_TRANSITAR` — que a propriedade seja «passam a `consumida`» é medido no `commitReservation` do KAM-045, com a sua própria bateria contra a base. «Na mesma transacção» **não é combinado: é imposto** — o `CONSTRAINT TRIGGER` diferido `order_estado_exige_log` da `0030` exige no `COMMIT` que uma encomenda que chega a `paga` cite um evento **com recibo de consumo neste tenant**, pelo que esta barreira só é satisfazível de dentro de um consumidor |
| 6 | Um evento cujo `valor_minor` difere de `orders_mirror.total_minor` não transita e gera `payment.failed` | **satisfeito** | `test_um_valor_diferente_do_total_nao_transita_e_emite_payment_failed`: o estado e a `version` não mudam, **nem se tenta o CAS**, zero reservas consumidas, e um `payment.failed` com `motivo` e `order_id`. Mais `test_um_valor_maior_do_que_2^53_compara_se_sem_arredondar`, que é o caso que um `Number()` perdia **em silêncio** — o `total_minor` é `bigint` e dois valores que diferem de **um** acima do inteiro seguro são iguais em `Number`, o que aqui decide entre pagar a encomenda e emitir uma falha. E `test_payloadDeFalha...`, que mede o `payload` contra o que o contrato exige: a `referencia` **omite-se** quando não vem (um `null` não é um `string`) e o `provider` de um `payment.manual_confirmed` é `manual`, porque aquele contrato não tem o campo e o `payment.failed` exige-o |
| 7 | Um `payment.confirmed` para encomenda `expirada` ou `cancelada` não aplica a transição, vai para a DLQ com `erro='estado_incompativel'` e alerta Sev1 | **vazia**, `parcial` | **As duas primeiras metades estão medidas; a terceira não existe e não é deste ticket.** A classificação é nova (`ESTADOS_INCOMPATIVEIS` e `EstadoIncompativel`, com `CODIGO = 'estado_incompativel'`) e vai à DLQ **à primeira tentativa**: `processar() sobre um estado terminal` afirma o código na coluna `erro` e o `tentativas` a **1** — pelo caminho do `Adiar` eram seis tentativas e meia hora de fila para acabar em `adiado_sem_resolver`, que esconde a razão a quem abre a entrada. **E a ordem da verificação é o que faz os dois estados sairem por aqui**, com ensaio próprio: a aresta `expirada → paga` está na `TRANSICOES` de propósito (pagamento tardio do Multicaixa, **KAM-050**) e o `podeTransitar` diz «pode», pelo que uma classificação depois dele deixava o efeito aplicar uma transição que o grafo da base recusa; o `cancelada` não tem arestas e diz «não», que é o caminho do adiamento. Sev1 é por construção (`payment.` nos `PREFIXOS_SEV1`). **O que falta é a regra de alerta**, que vive em `../infra/compose/prometheus/regras/kamba.yml` e não no consumidor: fica inscrita em `../ops/metricas/catalogo.yaml` com severidade P1, *runbook* RB-K02 e credor **KAM-080** |
| 8 | Migração `NNNN_payment_order_fks` acrescenta as FK `payment_charges.order_id` e `payment_events.order_id` para `orders_mirror`, reversível | **satisfeito** | `0035_payment_order_fks.py`, `down_revision = "0034"` confirmado na integração. **Afirmado por objecto e pelo nome, primeiro em `head` a exigir presença**: `test_em_head_esta_tudo` é a pré-condição de todos os outros, e cada asserção de ausência leva o controlo positivo na mesma consulta (a `payment_charges_tenant_fk`, que **tem** de ficar) — sem isso, uma consulta cega lia-se como «o `downgrade` funcionou». Ao `pg_constraint` e **não** ao `pg_indexes`: uma `FOREIGN KEY` aparece só no primeiro. A forma das três é medida campo a campo (`(2, "a", "a", False, "s")`: duas colunas, `NO ACTION` nos dois sentidos, não diferida, `MATCH SIMPLE`), e cada campo fecha uma lista fechada da casa. **E o `downgrade` da porta não se mede por a função existir** — ela existe antes e depois, porque o `downgrade` a substitui: o que se mede é o **corpo**, pelo `pg_get_functiondef`, que volta a dizer `'payment_charge'` e deixa de citar a `payment_evt_payload`. Ciclo `upgrade → downgrade → upgrade` com a pré-condição medida no meio. Mais **três mutações** novas em `db/mutacoes.py`, as três a mutar **a ligação e não só a função** |
| 9 | p95 de `payment.confirmed` no ledger até `order.paid` ≤ 5 s em 100 eventos simulados | **vazia**, `parcial` | **O instrumento está entregue e medido; a medição não correu.** O histograma `com_payment_to_paid_seconds` existe, é exposto no `/metrics` do processo, está inscrito em `../ops/metricas/catalogo.yaml`, e tem o corte de **5 s** nos cestos de propósito — um histograma cujo corte mais próximo fosse 3 ou 10 obrigava a interpolar entre dois cestos para responder à pergunta que este critério faz. O leitor do p95 tem ensaio nos dois sentidos (95 rápidas em 100 dão 1 s; **96** rápidas não bastam e o número passa do alvo), e o `lagEmSegundos` devolve `null` em vez de `NaN` com um instante ilegível. **O que falta é correr 100 eventos pela cadeia real** — ledger → *outbox* → publicador → fila → consumidor —, que precisa do arnês com PostgreSQL **e** Redis de `packages/core-ts/tests_bd/`. É o mesmo fim-a-fim que os *Testes Requeridos* deste bloco dão como «insumo do KAM-108»; credor **KAM-108** |

#### Definition of Done

| # | Caixa | Estado | Evidência |
|---|---|---|---|
| 1 | Todos os Critérios de Aceitação satisfeitos e demonstráveis | **vazia** | Sete de nove. O 7 fica `parcial` por falta da **regra** de alerta (credor KAM-080) e o 9 por falta da medição ponta-a-ponta (credor KAM-108). Nenhuma das duas é trabalho que este ticket possa fazer sem furar uma fronteira: a regra de alerta sobre uma série que nenhum colector raspa é «um alerta que nunca dispara», que este repositório recusa por escrito, e a medição pede um arnês de fila que é do gate da Fase 0 |
| 2 | Pagamento só por evento autenticado: `paga` só por estes dois eventos; sem atalho por input de utilizador | **satisfeito** | Três barreiras, e duas já existiam. O `pagamentoAutenticado` do módulo exige `actor.kind = sistema` e uma `causa` em `CAUSAS_QUE_PAGAM`; o `order_estado_exige_log` da `0030` exige no `COMMIT` o registo com actor `sistema`, evento não nulo, causa num dos dois **e** recibo de consumo desse evento neste tenant; e a `payment_evt_payload` desta revisão recusa emitir um confirmado sem `authn_ok`. **A quarta entrou pela revisão adversarial deste ticket, e é a primeira do lado de quem aplica o dinheiro:** as três acima são todas do produtor ou da base, e nenhuma lê o `payload` que chega da fila — o `validarPayload` compara só o conjunto de nomes de campo **de topo**, pelo que um `payment.confirmed` com `autenticacao.authn_ok: false` passava-o e pagava a encomenda, apesar do `const: true` do contrato. O `efeito.ts` passa a recusá-lo com `PagamentoNaoAutenticadoError` (`test_um_confirmado_com_authn_ok_falso_nao_paga_a_encomenda`, e `test_o_authn_ok_tem_de_ser_true_e_nao_so_verdadeiro_ish` sobre as seis formas que um `=== false` deixaria passar). Era profundidade e não furo aberto — o único produtor é a porta do ledger, que recusa a montante —, mas a caixa diz «sem atalho». O efeito recusa também um tipo que não paga (`test_um_tipo_que_nao_paga_e_recusado_em_vez_de_transitar`, zero instruções na base) e um `payload` cujo `order_id` não bate o `agregado.id` do envelope — a garantia de ordem foi calculada para o agregado, pelo que aplicar o `payload` era transitar uma encomenda que nunca foi ordenada |
| 3 | Idempotência: duplicados ×10 e reentrega após *crash* a meio testados | **vazia**, `parcial` | Os duplicados ×10 estão medidos (critério 3). A **reentrega após *crash* a meio** não: precisa de matar o processo entre o `COMMIT` da marca e o efeito — e não há entre eles, porque partilham a transacção, pelo que o caso que o DoD pede é o do *job* reentregue pela fila depois de a transacção **abortar**. Isso mede-se com fila real, e o instrumento é o `consumidor_runner.ts`. Credor **KAM-108**, com o critério 9 |
| 4 | Isolamento: o consumidor aplica `tenant_id` do envelope e RLS; caso na suite cruzada | **vazia**, `parcial` | O `tenant_id` do envelope está medido, e de forma estrutural: o `consumir` faz `SET LOCAL app.tenant_id` como **primeira** instrução, e o `estadoDe` passou a receber a ligação da transacção por argumento — com o cliente no construtor, a `MaquinaNaBase` lia a `orders_mirror` por outra sessão, sem contexto, e sob RLS `FORCE` isso devolve `null` **sempre**, o que a pré-condição lê como «a encomenda ainda não existe» e adia até à DLQ. Há ensaio da propriedade (`test_a_maquina_real_le_a_orders_mirror_pela_ligacao_da_transacao`) e o caso de dois tenants da FK composta (`test_uma_cobranca_para_encomenda_de_outro_tenant_e_recusada`). **O que falta é o caso na suite cruzada** (X-05 de `db/tests_isolamento/`): a `payment_charges` e a `payment_events` estão em `SEM_RECEITA_COM_RAZAO` por razões da `0029` que esta revisão não muda, e o consumidor é TypeScript — o cruzado dele pede o arnês de fila. Credor **KAM-108** |
| 5 | Privacidade: eventos sem telefone, nome ou texto; só `contact_id` e referências | **satisfeito** | Os cinco `payload` não têm campo de telefone, nome ou texto livre — medido campo a campo —, e o `contract_diff pii` dá zero sobre os 76 contratos. A jusante há duas guardas que já existiam e que esta revisão **não** afrouxa: a da porta do ledger (que vê o `payload` e o `motivo`) e a do `evt_emitir`. **Uma ressalva declarada:** o `payload.motivo` do `payment.failed/v1` é texto livre sem limite, e o valor que este ticket lá põe é um dos nove `MOTIVOS_DE_FALHA` — fechado por construção deste lado, aberto no contrato. Credor **KAM-007** |
| 6 | Observabilidade: métricas de lag `payment→order.paid` e DLQ de `payment.*`; versão SemVer dos schemas atribuída | **vazia**, `parcial` | O *lag* é emitido e exposto (critério 9), e a DLQ **já estava**: o *gauge* `evt_dlq_open` do `eventos/metricas.ts`, publicado pela ligação de operação, com o `payment.` nos `PREFIXOS_SEV1` — escrever aqui uma segunda contagem era uma segunda fonte para um número que já tem uma. A versão dos esquemas é a `1`, que é a que o critério 1 escreve e a que as subscrições de `registry/` declaram. **O que falta é o fio até ao colector:** o `scrape_config` do `com` aponta para a porta **3002** (o servidor) e este processo serve na **3013**, e acrescentar um alvo para um processo que o `compose` não levanta produz um `up 0` permanente — que este repositório recusa por escrito (KAM-076). Pôr o processo no `compose` é trabalho de implantação. Credor **KAM-080**, com a regra de alerta |
| 7 | Migração reversível; dois revisores | **vazia**, `parcial` | A reversibilidade está medida (critério 8). Os **dois revisores** não se cumprem, como no KAM-052, no KAM-053 e no KAM-054, e pela mesma razão: nesta fase funde-se com CI verde sem esperar revisão humana, e uma revisão adversarial é evidência e não um revisor. Fica dito que este é um ticket **P0 de dinheiro** que substitui o corpo da única porta de escrita do ledger, e que o critério pede dois revisores **explicitamente** — é informação que o fundador pode querer usar para abrir excepção. Credor: **o fundador** |

#### Alterações fora dos critérios, declaradas

1. **O passo (7) da `append_payment_event` é substituído.** É a nota do topo desta secção, e sem ela os critérios 1 e 3 não podiam ser verdadeiros ao mesmo tempo. O corpo da função escreve-se **uma vez** no `_porta(passo_sete)` e o que está duas vezes são os dois fragmentos do passo (7) — o que torna as duas versões idênticas **por construção** em tudo o resto, e nenhuma edição futura pode desviar uma da outra por descuido. **E a fidelidade da cópia mediu-se, não se afirmou:** renderizando as funções sem base de dados (um `alembic.op` que apanha o SQL) e diferenciando o corpo da `0035` **com o passo (7) da `0029`** contra o `_append()` da `0029`, o diff dá **três** linhas, e as três são o re-embrulho de **um comentário** — o que citava «o `jsonb_build_object` do passo (7)», que a versão nova não usa, porque o `motivo` passa a viajar como argumento da `payment_evt_payload`. Fora disso, e fora do `CREATE OR REPLACE`, o corpo é byte a byte o da `0029`. Era a afirmação de maior risco do ramo, e é a que menos se vê a olho em duzentas linhas de SQL.
2. **A FK de `refund_cases.order_id`** não está no critério 8 e entra. O repositório nomeia este ticket como credor dela em **quatro** sítios independentes (a nota da `0032`, o comentário da `0029`, o `test_as_fk_nao_apagam_em_cascata` e o `test_nao_ha_fk_para_fora_de_platform`), todos com a mesma razão: pôr a FK de `order_id` só num dos lados deixava o par incoerente.
3. **A porta passa a recusar um `pagamento_divergente` sem `motivo`.** Antes escrevia a linha. As três alternativas eram piores: inventar um motivo (dados falsos num ledger *append-only*), não emitir (perder um sinal Sev1 que o §6.4 manda levar ao HND), ou emitir um envelope que o esquema do `payment.failed` rejeita. Um ensaio existente escrevia-o nulo e passou a trazer `valor_divergente`.
4. **O `estadoDe` da `MaquinaDeEstados` recebe a ligação por argumento.** A razão está na caixa 4 do DoD. Nenhum chamador de produção existia (a `MaquinaNaBase` nunca tinha sido construída), e os dois duplos de teste declaram `estadoDe()` sem parâmetros e continuam a satisfazer a interface.
5. **A semente e a limpeza de `db/tests_pagamentos/` mudam**, porque a FK as obriga: o `criar_cobranca` punha um `order_id` aleatório e passa a semear a encomenda; as limpezas apagam só o que não está referenciado, e os contactos e os tenants ficam — a forma que a `db/tests_encomendas/base.py` já usa desde o KAM-044. E o `test_downgrade.py` daquela suite passa a autorizar a cópia lógica da `0030` (`KAMBA_DOWNGRADE_0030_COPIA`), porque atravessa um `downgrade` que se recusa com encomendas na tabela — **145**, medido. **E o `CAMINHOS["falhada"]` passa a trazer `motivo`:** a barreira do ponto 3 tornava-o inutilizável, e nenhum ensaio o usava — a suite ficava verde com uma receita de semente partida à espera de quem a chamasse. Corrigido **e exercitado** (`test_o_payment_failed_sai_pela_receita_de_semente_e_valida`), porque corrigir sem exercitar era repetir o defeito um nível abaixo.
6. **`../ci/thresholds.yaml` ganha uma entrada em `excluidos`:** o ponto de entrada `services/com/src/payments/consumidor.ts`. **Não é dispensa de um limiar, é classificação de um ficheiro novo** — o que o ficheiro de limiares existe para fazer, e o que o estrato `restante` já faz por omissão a tudo o que não bate nenhum padrão. A razão é a dos três precedentes que lá estão (`eventos/trabalhador_bullmq.ts`, `chr/fila.ts`, `agr/trabalhador.ts`): é casca sobre BullMQ e `pg`, que só uma fila real exercita e que não produz cobertura V8. **O que paga o preço é a separação:** o módulo foi partido em dois **por causa desta linha**, para que as duas guardas de arranque, o `exigir`, o `porta` e o `criarApp` ficassem num ficheiro **medido** no estrato `critico` — sem a separação, excluir a casca excluía também as guardas. **O limiar de 90% do `critico` é agregado por estrato e não por ficheiro** (`tools/coverage_gate.py`), pelo que o que a exclusão evita não é uma reprovação deste ficheiro: é ele entrar a 0% das suas linhas e diluir o agregado que o `critico` partilha com cinco outros padrões. O `efeito.ts`, que é onde o dinheiro se decide, fica medido.

#### Uma divergência de vocabulário, medida e não lida

O `../docs/tecnica/04` §5 escreve o motivo de uma divergência na forma curta
(`motivo='valor'`, `'entidade'`, `'referencia'`) e os nove `MOTIVOS_DE_FALHA` da
`0029` — que o `payment_charges_motivo_falha_ck` fecha — usam a forma longa
(`valor_divergente`, …). O `p_motivo` viaja para aquela coluna no passo (6b),
pelo que a forma curta dá `23514`. Apanhou-se a correr, não a ler. Quem manda na
coluna é o DDL; a prosa do §5 fica como está, e a divergência fica aqui escrita.

#### O que isto desbloqueia no KAM-045 é **uma** caixa e não três, e mediu-se

O KAM-045 fundiu com os critérios 3, 4 e 5 em `parcial`, e a caixa 1 da DoD dele
diz que «as três razões são da mesma família: pedem uma transição de estado da
encomenda (que exige um evento autenticado, **KAM-055**) ou um **agendador**
(**KAM-071**)». Lido ao nível da célula de cada um, não são três:

* **critério 5 — este ticket.** A metade que faltava era «com `payment.confirmed`
  autenticado a encomenda segue para `paga`», e a célula nomeia o KAM-055 por
  extenso. A capacidade existe agora; marcar a caixa é de quem é dono daquele
  bloco, com a sua própria medição.
* **critério 4 — não.** A célula nomeia **só** o KAM-071: o «p99 ≤ 60 s em
  execução» depende do agendador, que não existe.
* **critério 3 — não, e por duas razões.** Precisa do agendador (KAM-071, para o
  relógio simulado das duas reservas) **e** de um consumidor de `charge.issued`,
  que aquela célula atribui ao KAM-055 — e que **não está nos nove critérios
  deste bloco**. Nenhum deles fala de `charge.issued` nem de
  `criada → aguarda_pagamento`; o `ESTADO_PRETENDIDO` da biblioteca tem só os
  dois eventos que pagam, e `charge.issued` não tem ficheiro em
  `../contratos/eventos/`. O contrato que lhe corresponde é o
  `payment.reference_issued`, que o `../docs/tecnica/06` §5 dá ao COM com
  «→ `aguarda_pagamento`» e que esta revisão **mapeia** no *outbox* sem lhe
  acrescentar consumidor.

  Não se faz aqui porque alargar o consumidor a uma terceira transição é
  escopo que nenhum critério pede, e fazê-lo em silêncio era exactamente o que
  esta casa não quer. **Credor: o fundador**, que decide se a atribuição da
  célula do KAM-045 vale como critério deste bloco ou se abre ticket próprio.

#### O espelho em Python da biblioteca de eventos fica atrás, e fica dito

O `../libs/py-core/src/kamba_core/eventos/` é o espelho em Python do
`packages/core-ts/src/eventos/`, e a paridade entre os dois é medida por **97**
ensaios — que continuam verdes com este ramo (medido:
`python -m unittest discover -s libs/py-core/tests -t libs/py-core/tests -p "test_eventos_*.py"`
→ `Ran 97 tests / OK`). Verdes porque **nenhum deles compara o conjunto de
saídas** entre os dois idiomas: o espelho tem `Adiar` e `ForaDeOrdem`, não tem
`EstadoIncompativel`, e o `estado_de(tipo, id)` dele continua sem o argumento da
ligação.

Não se mexe aqui, e a razão é de âmbito e não de custo: o critério 4 pede o
consumidor **no COM**, que é TypeScript, e o consumidor Python serve as
verticais do AGR — que, pelo `../docs/tecnica/06` §5, **avisam** e não transitam
encomendas. A divergência não tem hoje caminho de dano. Mas é uma divergência
numa classificação de segurança entre dois idiomas da mesma biblioteca, e essa é
a classe de defeito que esta casa nomeia uma camada acima (dois documentos a
dizer coisas diferentes). Fica escrita no `../docs/consumo.md`, emenda 1.2.
Credor: **KAM-006**, que é quem é dono da paridade.

#### Um achado que a FK desta revisão desbloqueia, e que não se faz aqui

A barreira `order_estado_exige_log` da `0030` ancora-se no `events_consumed`, e
o comentário dela diz por extenso porquê: «não é o `payment_events` da `0029`
porque o `payment_charges.order_id` **não tem FK** — é do KAM-055 — e uma
barreira que assentasse numa coluna que ninguém impõe não é uma barreira». A FK
agora existe, pelo que o obstáculo escrito desapareceu e a âncora **pode** passar
a exigir também a linha do ledger. **Não se faz aqui:** é uma barreira P0 de
dinheiro escrita por outro ticket, e endurecer o critério de uma barreira não
está nos critérios deste. Credor: **o fundador**, ou um ticket próprio no
EPIC-04.

### Handoff para Claude Code

```text
És o executor do ticket KAM-055 da KAMBÁ. Lê specs/EPIC-05_Pagamentos_Billing.md (bloco KAM-055),
docs/tecnica/04 (§5, §7.1), docs/tecnica/06 (§4, §5, §6.3) e docs/tecnica/03 (§6.2, §6.5, §6.6).
Objectivo: schemas v1 dos eventos payment.*, mapeamento ledger -> evento (hmac/status_pull => payment.confirmed;
humano_auditado => payment.manual_confirmed) e consumidor idempotente e ordenado no COM que leva a encomenda a
paga, consome reservas, preenche paga_via/paga_at e emite order.paid; FK de orders_mirror nas tabelas de PAY.
- Valor do evento tem de bater com total_minor; senão payment.failed, sem transição.
- Estado incompatível (expirada/cancelada) => DLQ Sev1, nunca transição inválida (KAM-050 trata o tardio).
- CAS por version; evento duplicado => 1 efeito.
Não expandas escopo: ManualProvider (KAM-054), pagamento tardio e disputas (KAM-050), régua (KAM-058).
Testes: unit, integração (Postgres+Redis), contrato de schemas, fim-a-fim Manual. PR com o template (§7).
```

---

## KAM-056 — Adapter ProxyPay: referências, callbacks HMAC, reconciliação e expiração

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | L |
| Dependências | KAM-052, KAM-053, ext:KAM-103, KAM-013, KAM-010 |
| Bloqueia | KAM-072, KAM-278 |
| Responsável sugerido | Engenheiro de Pagamentos |
| Documentos de referência | `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` (§3.2, §3.3, §3.5, §5, §7.2, §8), `../docs/tecnica/evidencia/E2_Pagamentos_Angola.md` (§1.2), `../docs/tecnica/08_Seguranca_Conformidade.md` (§4.5), D4 |

### Contexto
O ProxyPay RPS v2 é o facilitador preferido pela arquitectura: HMAC-SHA256 em `X-Signature` (CONFIRMADO), fila de reconciliação `GET /payments` e `DELETE /payments/{id}` (CONFIRMADO). Estão **NÃO VERIFICADOS**: preços, rate limit (existe HTTP 429), assinatura do callback OPG, janela de duas chaves e o prazo de onboarding bancário. A chave HMAC é a própria API key. Este ticket só se executa com contrato (KAM-103, D4); sem ele fica atrás de *flag* e o Piloto segue em `ManualProvider`.

### Objectivo
Implementar o adaptador ProxyPay RPS (referência) com `createCharge`, `verifyCallback`, `listUnacknowledged`/`acknowledge`, `cancelCharge`, o *job* de reconciliação e a expiração, e, por detrás de uma segunda *flag*, o OPG (Express) tratado como dica com `status_pull`.

### Critérios de Aceitação
- [x] `createCharge(referencia)` faz `POST /reference_ids` e `PUT /references/{id}` com `amount` em `decimal2` convertido de `Minor`, `end_datetime = valid_until` e `custom_fields = {charge: chargeId}` sem PII; repetir o `PUT` com o mesmo `id` não cria 2.ª referência.
- [x] `verifyCallback` valida `X-Signature = hex(HMAC-SHA256(API_KEY, corpo cru))` em tempo constante com chave corrente ou anterior (janela de duas chaves); 1 byte alterado devolve 401 e `hmac_invalido`.
- [ ] A suite de conformidade (§3.5) passa 10/10 no *sandbox*, incluindo callback ×10 → 1 efeito, valor ± 1 cêntimo, referência desconhecida → `pagamento_orfao`, pagamento após `valid_until`, *timeout* com resposta perdida e HTTP 429.
- [ ] O *job* de reconciliação corre de 5 em 5 min por conta activa e antes de expirar uma reserva; só chama `DELETE /payments/{id}` **depois** do *commit* e só para cobranças nossas; um pagamento desconhecido gera alerta e não é reconhecido.
- [x] O lag de reconciliação p99 ≤ 10 min (`reconciliation_lag`) num teste com 100 pagamentos perdidos; se o `DELETE` falhar, o pagamento reaparece e G7 absorve-o.
- [x] Sem *timestamp* assinado, a janela «±5 min» não é aplicada; a defesa de *replay* é G7 e um teste prova que reentregar um corpo válido não repete o efeito.
- [ ] Um `fee` do evento é guardado em `payload.fee` em 100% dos pagamentos do *sandbox*.
- [ ] OPG (se activado): `Idempotency-Key = chargeId`; resposta perdida repete o POST só até 5 min e depois consulta `status()`; sem `statusQuery` confirmado por escrito, o callback é dica e nunca confirma sozinho; códigos 2001/2003/2004/3000 mapeiam as mensagens de `../docs/tecnica/04` §3.3.
- [ ] Saída para NÃO VERIFICADO: sem contrato à data de fim da Fase 1 o adaptador permanece com `proxypay_enabled=false` e regista-se a decisão (gatilho H5); preços e rate limit só entram em configuração depois de recebidos por escrito.

### Detalhes Técnicos
- **Componentes:** PAY, GWY. Módulos `services/pay/src/adapters/proxypay/{rps,opg,verify,reconcile}.ts`; credenciais por conta em `credenciais_ref` (corrente e anterior); **uma chave de API dedicada por PME** para a KAMBÁ.
- **Mapeamento:** `Authorization: Token <API_KEY>` (RPS) e `Bearer` (OPG); *sandbox* `https://api.sandbox.proxypay.co.ao`; *Mock Payment* para testes; números OPG de teste `900000000` (aceita), `900002004` (*timeout*), `900003000` (recusa), `9XXXXXXXX` (rejeita).
- **Capabilities:** RPS `callbackAuth='hmac'`, `statusQuery=true`, `reconciliationQueue=true`, `amountFormat='decimal2'`; OPG `callbackAuth='desconhecido'` até resposta.
- *Backoff* exponencial com *jitter* para 429; o valor do limite é NÃO VERIFICADO e fica em configuração.
- Reconhecer pagamentos de outra integração da PME roubaria-lhe pagamentos: nunca `DELETE` sem cobrança nossa correspondente (`../docs/tecnica/04` §8 regra b).

### Testes Requeridos
- Contrato com *sandbox* e *Mock Payment* no CI (suite §3.5 completa).
- Unit: conversão `Minor` ↔ `decimal2`, janela de duas chaves, mapeamento de códigos.
- Integração: reconciliação com `listUnacknowledged` simulado, *commit* antes de `DELETE`, perda de callback.
- Segurança: corpo adulterado, chave errada, token desconhecido.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis (ou *flag* desligada com decisão registada).
- [x] Pagamento só por evento autenticado: confirmação só por HMAC ou `status_pull`; o OPG sem assinatura não confirma sozinho.
- [x] Plataforma sem fundos: credenciais da PME, liquidação directa; `payout`/`refund` `NOT_SUPPORTED`.
- [x] Idempotência: `PUT` por `id`, G7 e `Idempotency-Key` testados.
- [ ] Sem segredos: chaves no cofre; rotação coordenada com KAM-072.
- [ ] Suite de conformidade verde antes da activação em produção; dois revisores.

### Verificação dos Critérios de Aceitação

Medição de **2026-11-16**, contra o Node **24.21.0** em contentor, fixado pelo mesmo
*digest* que o `.node-version` escolhe, e contra um **servidor ProxyPay falso** que
escuta em `127.0.0.1` ([`../packages/core-ts/tests/pagamentos.proxypay.servidor.ts`](../packages/core-ts/tests/pagamentos.proxypay.servidor.ts)).
**Nenhum ensaio tocou no fornecedor**: sem contrato não há chaves, e o *sandbox* é o
`ext:KAM-103`. Reproduz-se com:

```text
node --test tests/pagamentos.proxypay.rps.test.ts \
  tests/pagamentos.proxypay.reconcile.test.ts \
  tests/pagamentos.proxypay.opg.test.ts          -> tests 76, pass 76, fail 0
python -m money_lint --root .. lint              -> 21 ficheiros, 0 achados
python -m log_policy --root .. lint              -> 0 achados
```

**Onde vive o adaptador.** Não há `services/pay/` (dívidas 148 e 213): os quatro módulos
do bloco têm os nomes dele, mas em
[`../packages/core-ts/src/pagamentos/proxypay/`](../packages/core-ts/src/pagamentos/proxypay/index.ts),
exportados como `proxypay` de `@kamba/core-ts/pagamentos`, com um quinto, o `http.ts`, que
é o transporte que os outros partilham. Atrás da `PaymentProvider` do KAM-052, **sem mudar
um tipo dela**, e sem migração: a reserva `chargeId → referência` que torna o
`createCharge` idempotente é uma porta (`ReferenciasEmitidas`), e em produção é a coluna
`referencia` da `payment_charges`, escrita pelo serviço `pay`.

**O que a árvore não fixa, e o adaptador lê como hipótese que falha fechada.** O `E2` §1.2
confirma as rotas, o `Token`/`Bearer`, a assinatura e os seis campos de conciliação, e
**não** confirma: o nome `datetime` do instante do pagamento, que o corpo do callback é o
objecto do pagamento sem envelope, que a fila `GET /payments` é uma lista JSON, a forma da
resposta do `POST /reference_ids`, o `Accept` da versão 2 e a rota `DELETE /references/{id}`
do `cancelCharge`. Cada uma recusa com `VALIDATION` o que não tiver a forma esperada — um
`amount` como número JSON, por exemplo, é recusado em vez de convertido, porque o
`JSON.parse` já o passou por vírgula flutuante. Confirmam-se na primeira corrida no
*sandbox*.

**O que a revisão adversarial mudou.** Quinze achados, todos verificados contra o código, e
os três mais graves eram do *job* e nenhum avermelhava ensaio nenhum: (1) a fila
`GET /payments` não tem cursor, e **cem órfãos à cabeça** — que a regra b proíbe apagar —
tapavam para sempre o resto da fila; o *job* passa a detectá-lo (`filaBloqueada`) e a
dizê-lo, porque destapar é decisão de ops sobre um pagamento que não é nosso; (2) o
`antesDeExpirar` **expirava uma encomenda paga** quando o `processar` falhava ou a fila
estava tapada, e passa a levantar `ExpiracaoAdiada` em vez de decidir sobre uma volta suja,
e a pedir uma volta que comece **depois** do pedido; (3) uma conta com a chave revogada
**parava a volta de todas as seguintes**, em silêncio, e passa a ficar nas `falhas` da
volta, entregues ao `aoFalhar`. E quatro do contrato: um pagamento **sem** `charge` nos
`custom_fields` era tratado como nosso — nós enviamo-lo sempre, e o `E2` dá como CONFIRMADO
que passa para o pagamento, pelo que a ausência é de outra integração da PME e o `DELETE`
roubava-lho; o `status()` dizia `pendente` ou `expirada` sobre uma cobrança paga e já
reconhecida, e passa a dizer `desconhecida` fora da fila; repetir um `chargeId` com outro
montante **reescrevia** a referência já dada ao cliente, e passa a recusar; e uma chave
vazia no cofre deixava forjar o HMAC, e passa a não contar. O `cancelCharge` deixou de ler
um 404 como sucesso numa rota por confirmar, a chave anterior revogada deixou de derrubar a
corrente, e um 5xx no `POST` do OPG passou a `TIMEOUT_UNKNOWN`, porque pode chegar depois de
o push ter saído. **E um canário passava pela razão errada:** o da chave anterior ficava
vermelho pela pré-condição do *harness*, sem chamar o adaptador; o canário passou a ser o
cofre a resolver a anterior na corrente, e fica vermelho dentro do adaptador.

| # | Critério | Estado | O que se mediu |
|---|---|---|---|
| 1 | `createCharge` faz `POST /reference_ids` e `PUT /references/{id}` com `amount` `decimal2`, `end_datetime = valid_until` e `custom_fields = {charge}` sem PII; repetir o `PUT` não cria 2.ª referência | **satisfeito** | `proxypay/rps: criterio 1` em `pagamentos.proxypay.rps.test.ts`: a sequência exacta dos dois pedidos e o corpo guardado pelo servidor (`"1024.09"` de `102409n`, o `end_datetime`, `{charge: chargeId}`); o mesmo `chargeId` duas vezes dá **um** `POST`, dois `PUT` ao mesmo id e uma referência; a resposta do `PUT` perdida dá `TIMEOUT_UNKNOWN` e a repetição reutiliza o id. **Sem PII por construção:** qualquer campo além de `charge` recusa sem sair pedido nenhum. Os limites 0,01 e 99.999.999,99 aceitam, 0 e 100.000.000,00 recusam |
| 2 | `verifyCallback` valida `X-Signature` em tempo constante, chave corrente ou anterior; 1 byte alterado → 401 e `hmac_invalido` | **satisfeito** | `proxypay/rps: criterio 2`: o HMAC é o do `node:crypto` (oráculo fora do alvo); **cada** byte do corpo alterado, um a um, e **cada** caractere da assinatura levantam `AuthError`, tal como a chave de outra conta, o cabeçalho em falta e a assinatura truncada; a chave anterior verifica e deixa de verificar sem a `credenciais_ref` anterior. A comparação é `timingSafeEqual` sobre os 32 bytes, calculada com **as duas** chaves antes de decidir. O 401 e o `hmac_invalido` são o `hooks.ts` do KAM-053 a traduzir o `AuthError`, e estão medidos lá |
| 3 | A suite de conformidade do §3.5 passa 10/10 **no *sandbox*** | **parcial** — 10/10 contra o servidor falso; o *sandbox* é do `ext:KAM-103` | `proxypay/rps: criterio 3`: o `correr` do KAM-052, sem mudar uma linha, dá `proxypay_rps: os 10 casos passam`, com o 429, a resposta perdida e o callback de outra conta por HTTP verdadeiro. **E morde**: quatro canários estragam uma ligação do adaptador cada — a memória das referências, a chave partilhada entre PMEs, o 429 trocado por 503, a chave anterior resolvida na corrente — e o caso de cada um fica vermelho. A corrida no *sandbox* precisa das chaves, que se pedem à TimeBoxed, e isso é acto do fundador |
| 4 | O *job* corre de 5 em 5 min por conta activa e antes de expirar; só `DELETE` depois do *commit* e só para cobranças nossas; desconhecido → alerta, sem reconhecer | **parcial** — o *job* e as duas regras medem-se; não há processo que o arranque | `proxypay/reconcile: criterio 4`: a ordem `commit → delete` lê-se do registo intercalado dos dois lados; um `processar` que levante não deixa sair `DELETE` e o pagamento volta na volta seguinte; um órfão passa pelo *ledger*, gera alerta e fica na fila do servidor; **a mesma referência com o `charge` de outra integração, ou sem `charge` nenhum, também é órfã**. O `Reconciliador` agenda a 5 min, salta contas que não estão `activa`, não sobrepõe voltas da mesma conta, e **uma conta que falhe não pára as outras**; o `antesDeExpirar` reconcilia numa volta que começa depois do pedido e **não decide** sobre uma volta com falhas ou com a fila tapada por cem órfãos (`ExpiracaoAdiada`, os dois casos medidos). **O que falta:** o processo que chame o `agendar` é do serviço `pay`, que não existe (dívidas 148 e 213) — a mesma fronteira que o KAM-053 e o KAM-054 escreveram para as métricas |
| 5 | `reconciliation_lag` p99 ≤ 10 min com 100 pagamentos perdidos; `DELETE` falhado → reaparece e G7 absorve | **satisfeito** | `proxypay/reconcile: criterio 5`: cem pagamentos sem callback, espalhados por 25 min, cinco voltas de relógio falso; os cem entram no *ledger* uma vez cada, a fila fica vazia, e o p99 do lag fica dentro do alvo. **O alvo cumpre-se por construção do período**, e é isso que o ensaio mede: com voltas de 5 min, nenhum pagamento espera mais do que uma volta, e o que perde o `DELETE` espera duas (10 min, no limite). Na terceira volta o servidor devolve 503 a um `DELETE`: a volta conta-o, a seguinte lê-o outra vez (21 lidos, 21 reconhecidos) e o G7 do duplo não lhe dá segundo efeito. O G7 da base é o `UNIQUE` do KAM-053; aqui mede-se que o adaptador lhe dá **a mesma chave** pelas duas vias (`rps:<id>` no callback e na fila) |
| 6 | Sem *timestamp* assinado não há janela de ±5 min; reentregar um corpo válido não repete o efeito | **satisfeito** | `criterio 6: sem janela de tempo, e o replay da sempre a mesma chave do G7`: um corpo de há um ano verifica, e dez entregas dele dão **uma** chave. Não há código de janela nenhum no adaptador |
| 7 | O `fee` é guardado em `payload.fee` em 100% dos pagamentos **do *sandbox*** | **parcial** — 100% contra o servidor falso | O `payloadDoPagamento` põe o `fee` em unidade menor, como texto (`"1500"` de `"15.00"`), e o `verifyCallback` devolve-o no evento; no ensaio dos cem, os cem têm-no — porque o servidor falso o põe em todos, que é precisamente o que só o *sandbox* pode dizer. Um `fee` como número JSON recusa. A medição no *sandbox* é do `ext:KAM-103` |
| 8 | OPG: `Idempotency-Key = chargeId`; resposta perdida repete o POST só até 5 min e depois consulta `status()`; callback é dica; códigos 2001/2003/2004/3000 | **parcial** — tudo menos a consulta depois dos 5 min, que a API documentada não mostra | `pagamentos.proxypay.opg.test.ts`: o cabeçalho é o `chargeId`; a resposta perdida repete pela mesma chave aos 4 min e o servidor cria **uma** transacção; aos 5 min e 1 ms não sai `POST` e levanta `CriacaoIncerta` com a hora da nova tentativa (30 min, F-09); uma ligação recusada não conta como primeira tentativa, e um 5xx no `POST` é `TIMEOUT_UNKNOWN`; o callback **nunca** dá evento — o valor vem do `status()`, autenticado — e sem consulta confirmada por escrito o registo recusa activar o OPG com `ADAPTER_CANNOT_CONFIRM`; os sete códigos dão as mensagens do §3.3, todas com o aviso anti-*phishing*. **A divergência:** o critério diz «depois consulta `status()`», e a consulta OPG que se conhece é pelo id da transacção, que se perdeu com a resposta — uma consulta por `chargeId` não está documentada no `E2` (NÃO VERIFICADO que exista); o §7.2 F-09 já prevê o desfecho `criacao_incerta`. Devolvida ao Engenheiro de Pagamentos, com a pergunta à TimeBoxed (consulta por `Idempotency-Key`?) |
| 9 | Sem contrato no fim da Fase 1 fica `proxypay_enabled=false` e regista-se a decisão (H5); preços e *rate limit* só por escrito | **parcial** — o mecanismo está; a decisão é do fundador no fim da Fase 1 | As duas *flags* nascem desligadas, e com a primeira desligada o `activarProxyPay` **recusa** em vez de ignorar; ligada, o registo continua a exigir a suite verde (`CONFORMANCE_REQUIRED`). Nenhum preço nem limite do facilitador está no código: o `RECUO_PROPOSTO` é o recuo **nosso** ao 429, marcado proposta |

| # | Definition of Done | Estado | O que se mediu |
|---|---|---|---|
| 1 | Todos os critérios satisfeitos (ou *flag* desligada com decisão registada) | **parcial** | Quatro dos nove; os cinco parciais dependem do *sandbox* (3, 7), do serviço `pay` (4), de uma resposta da TimeBoxed (8) e de uma decisão do fundador (9) |
| 2 | Pagamento só por evento autenticado; o OPG sem assinatura não confirma sozinho | **satisfeito** | O RPS só devolve evento com HMAC verificado (`hmac`) ou da fila autenticada (`consulta`); o OPG nunca devolve evento do callback e não se activa sem consulta confirmada (critério 8) |
| 3 | Plataforma sem fundos: credenciais da PME, liquidação directa; `payout`/`refund` `NOT_SUPPORTED` | **satisfeito** | `refund` e `payout` devolvem `NOT_SUPPORTED` nos dois adaptadores e as capacidades declaram `false`, que o `_coerencia` do registo exige; as credenciais são a `credenciais_ref` de cada conta de PME |
| 4 | Idempotência: `PUT` por `id`, G7 e `Idempotency-Key` testados | **satisfeito** | Critérios 1, 5, 6 e 8 |
| 5 | Sem segredos: chaves no cofre; rotação coordenada com KAM-072 | **parcial** | A chave resolve-se pela `credenciais_ref` em cada chamada e não sai para mensagem nenhuma (ensaio próprio); a janela de duas chaves está medida. A rotação coordenada é o KAM-072 |
| 6 | Suite verde antes da activação em produção; dois revisores | **parcial** | A activação exige a suite verde por construção; a verde no *sandbox* é do `ext:KAM-103`, e os dois revisores de dinheiro são do fundador |

**O que fica devolvido, com credor:**

- **A corrida no *sandbox*** (critérios 3 e 7, e as seis formas de corpo acima) — `ext:KAM-103`: o fundador pede as chaves; o Engenheiro de Pagamentos corre a suite e confirma as formas.
- **O processo que arranca o *job*** a cada 5 min e que liga as portas `cobrancaNossa`, `processar` e `alertarOrfao` ao *worker* do §5.1 — o serviço `pay` (dívidas 148 e 213).
- **A consulta OPG depois dos 5 min** (critério 8) — Engenheiro de Pagamentos, com a pergunta à TimeBoxed.
- **A decisão de H5 no fim da Fase 1** (critério 9) e os dois revisores — o fundador.
- **A rotação coordenada** — KAM-072.

### Handoff para Claude Code

```text
És o executor do ticket KAM-056 da KAMBÁ. Lê specs/EPIC-05_Pagamentos_Billing.md (bloco KAM-056),
docs/tecnica/04 (§3.2, §3.3, §3.5, §5, §7.2, §8) e docs/tecnica/evidencia/E2 §1.2. Só avanças com o contrato KAM-103
(D4); senão deixa o adaptador atrás da flag proxypay_enabled=false.
Objectivo: adaptador ProxyPay RPS (POST /reference_ids, PUT /references/{id}, X-Signature HMAC sobre o corpo cru,
GET/DELETE /payments) + job de reconciliação; OPG (Express) atrás de segunda flag, tratado como dica + status_pull.
- Janela de duas chaves; nunca DELETE antes do commit; nunca reconhecer pagamentos que não são cobranças nossas.
- Sem timestamp assinado: sem janela ±5 min; a defesa é a idempotência G7.
- Preços e rate limit são NÃO VERIFICADOS: não os inventes; fica em configuração.
Não expandas escopo: AppyPay (KAM-057), rotação de chaves (KAM-072).
Testes: suite de conformidade §3.5 no sandbox, unit, integração, segurança. PR com o template (§7).
```

---

## KAM-057 — Avaliação do segundo facilitador (AppyPay) e matriz de decisão

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 1 |
| Tipo | spike |
| Prioridade | P2 |
| Estimativa | S |
| Dependências | KAM-052, ext:KAM-103 |
| Bloqueia | — |
| Responsável sugerido | Arquitecto de Plataforma |
| Documentos de referência | `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` (§3.2, §3.4, §10.2), `../docs/tecnica/evidencia/E2_Pagamentos_Angola.md` (§1.3, §9 perguntas 11–15), D4 |

### Contexto
A AppyPay cobre num só contrato Express, referência, débito directo e Unitel Money, e declara não intervir no fluxo financeiro (termos cl. 1.5, CONFIRMADO). O preço público é 0,40% por cobrança (mínimo 50 Kz, máximo 1 500 Kz, IVA a acrescer; CONFIRMADO). A documentação técnica (Stoplight) **não foi lida**: assinatura do *webhook*, *retries*, idempotência, ambiente de testes, modelo *partner/ISV* e esquema de autenticação são NÃO VERIFICADOS (INDÍCIO por SDKs de terceiros). A responsabilidade da AppyPay limita-se ao valor pago no último mês.

### Objectivo
Produzir uma decisão escrita (adoptar, adiar ou rejeitar) sobre a AppyPay como segundo facilitador, com matriz comparada ao ProxyPay, perguntas enviadas por escrito e a declaração de `ProviderCapabilities` que o adaptador teria. Sem código de produção.

### Critérios de Aceitação
- [ ] As perguntas 11–15 de `../docs/tecnica/evidencia/E2` §9 foram enviadas por escrito à AppyPay e o registo de envio (data, canal) está anexado; as respostas ou a sua ausência estão datadas.
- [x] A matriz tem pelo menos 12 critérios (assinatura de *webhook*, consulta de estado, *retries*, idempotência, ambiente de testes, autenticação, `merchantTransactionId` ≤ 15, reembolso, Unitel Money, preço, prazo de onboarding, estrutura de fundos), cada um com estado CONFIRMADO/INDÍCIO/NÃO VERIFICADO e fonte.
- [x] Nenhum critério NÃO VERIFICADO é tratado como facto na decisão; cada um tem uma pergunta aberta ou um critério de saída.
- [x] A decisão inclui o rascunho de `ProviderCapabilities` da AppyPay e a regra: só se implementa o adaptador se o *webhook* for assinado **ou** existir consulta de estado confirmada por escrito (ADR-013).
- [x] O custo total por transacção está modelado em dois componentes (facilitador + comissão bancária/EMIS) com os intervalos marcados e o impacto no preço da PME; o prazo de onboarding e a pessoa singular sem NIF ficam registados como NÃO VERIFICADOS.
- [ ] O registo da decisão segue o formato MADR com numeração após ADR-019, estado «proposto», e é revisto por Arquitecto e Responsável de Produto.
- [x] Tempo-limite: 2 dias úteis de trabalho; o que não ficou verificado vai para o relatório, não para a decisão.

### Detalhes Técnicos
- **Componentes:** PAY. Saída: `docs/decisoes/MADR-pay-segundo-facilitador.md` e `docs/pagamentos/matriz_facilitadores.md`.
- **Dados de partida (não os confundir com verificados):** `POST /charges`, base `gwy-api.appypay.co.ao/v2.0`, OAuth2 *client credentials*, *sandbox* `gwy-api-tst` — INDÍCIO [BLOG/código]. O `numero_publico` (≤ 8 caracteres) serviria de `merchantTransactionId`.
- Contrapartes a comparar: ProxyPay RPS/OPG (KAM-056), EMIS directo (não recomendado: callback não assinado e sem consulta, INDÍCIO), MoMenu e Paybyrd como candidatos (estrutura de fundos NÃO VERIFICADA).
- Liquidação: Express no fecho do TPA virtual e referências às 20:00 (CONFIRMADO); D+0/D+1 por banco NÃO VERIFICADO; a interface nunca promete «dinheiro na hora».
- Lacuna conhecida: o FTBAI (transferência de fundos) existe no SDK de terceiros; não é para usar (payouts fora do Piloto).

### Testes Requeridos
- Revisão por pares do relatório contra a lista de verificação: cada afirmação tem estado e fonte.
- Verificação de que a decisão não contradiz ADR-004 nem ADR-013.
- Se houver *sandbox* acessível, uma chamada de teste documentada (opcional, sem dados reais).

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [ ] Decisão escrita e registada; perguntas por escrito anexadas com datas.
- [x] Nenhum NÃO VERIFICADO transformado em requisito sem critério de saída.
- [x] Plataforma sem fundos: nenhuma opção avaliada exige detenção de fundos ou payouts da KAMBÁ.
- [x] Sem segredos nem dados reais de PME em anexos.

### Verificação dos Critérios de Aceitação

**Entregue a 2026-11-08, com cinco dos sete critérios e três das cinco caixas da DoD.** As saídas
são quatro: a matriz em `../docs/pagamentos/matriz_facilitadores.md`, a decisão em
`../docs/adr/ADR-L011-segundo-facilitador-appypay.md` (estado **proposto**, recomendação **adiar**),
as perguntas redigidas em `../docs/pagamentos/perguntas_appypay.md`, e a linha 204 de
`../docs/dividas-documentais.md`. **Nenhuma contraparte foi contactada, nenhuma conta criada,
nenhuma credencial pedida e nenhum *sandbox* chamado.**

**O facto que mudou o ticket a meio.** O «Contexto» deste bloco diz que a documentação Stoplight da
AppyPay «não foi lida», e o `../docs/tecnica/evidencia/E2_Pagamentos_Angola.md` §0 explica porquê: a
SPA não renderizava. A 2026-11-08 renderizou num navegador, sem *login*, termos nem *cookie banner*,
e leu-se directamente. Daí as duas leituras que pesam: a **consulta de estado está documentada**
(`GET /charges/{id}`), e **o *webhook* publicado não mostra assinatura**. A segunda é silêncio da
página e não negativa escrita, e fica NÃO VERIFICADO. O «Contexto» não se emenda — é a premissa com
que o ticket foi escrito.

| # | Critério | Estado | Evidência |
|---|---|---|---|
| 1 | Perguntas 11–15 enviadas por escrito, com registo de envio e respostas datadas | **não satisfeito** | As perguntas estão **redigidas**, com data de redacção 2026-11-08, em `../docs/pagamentos/perguntas_appypay.md` §2: as cinco do E2, a 11-a do KAM-103 e quatro acréscimos declarados (11-b, 11-c, 12-a, 12-b). O registo de envio (§3) nasce vazio. **Enviar é contactar uma contraparte, e isso é do fundador.** Credor: **o fundador** |
| 2 | Matriz com ≥ 12 critérios, cada um com estado e fonte | **satisfeito** | `../docs/pagamentos/matriz_facilitadores.md` §3: **dezanove** linhas, as doze que o critério enumera pela ordem dele mais sete; cada linha com estado e fonte nas duas metades (AppyPay e ProxyPay), e as fontes datadas e com URL no §1.2 |
| 3 | Nenhum NV tratado como facto na decisão; cada um com pergunta ou critério de saída | **satisfeito** | A última coluna da matriz §3 dá pergunta ou saída a cada linha com NV; o ADR-L011 §2 ponto 5 e §4 decidem **adiar** precisamente por não decidir sobre NV, e o §6 escreve `'desconhecido'` e `'NÃO VERIFICADO'` nos campos do rascunho em vez de os preencher |
| 4 | Rascunho de `ProviderCapabilities` e a regra do ADR-013 na decisão | **satisfeito** | ADR-L011 §6 — os treze campos do tipo `ProviderCapabilities` que o KAM-052 já implementou em `../packages/core-ts/src/pagamentos/tipos.ts` (os onze do `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` §3.1 mais `humanOnly` e `pspLicenciado`), cada um com o estado da matriz, e os dois que não se sabem (`chargeTtl`, `idempotencyWindow`) escritos de forma a **não compilar**; e §4.1 (a regra, com as palavras do critério). A primeira versão escrevia onze campos com cadeias em campos numéricos: apanhou-o a revisão adversarial |
| 5 | Custo em dois componentes com intervalos e impacto no preço da PME; prazo de *onboarding* e pessoa singular sem NIF como NV | **satisfeito** | Matriz §4: o componente da AppyPay CONFIRMADO (anexo dos termos, lido directamente), o da ProxyPay NV, o bancário como intervalo marcado INDÍCIO, a soma por valor de encomenda e o impacto na margem da PME; prazo e pessoa singular nas linhas 11 e 17 da matriz §3, os dois **NV** |
| 6 | MADR com numeração após ADR-019, estado «proposto», revisto por Arquitecto e Responsável de Produto | **parcial** | MADR e «proposto»: `../docs/adr/ADR-L011-segundo-facilitador-appypay.md`. **Numeração:** `ADR-L011`, pela regra do `../docs/adr/README.md` e pelo precedente do KAM-010 — leitura **devolvida ao fundador** no ADR-L011 §5, com a divergência escrita (os «Detalhes Técnicos» deste bloco pedem `docs/decisoes/`). **A revisão por Arquitecto e Responsável de Produto não foi feita**, e a tabela de aprovação da matriz está vazia. Credor: **o fundador** |
| 7 | Tempo-limite de 2 dias úteis; o não verificado vai para o relatório | **satisfeito** | Ramo criado e PR #164 aberto no mesmo dia, 2026-11-08. O relatório é a matriz §6, à parte da decisão |

#### Definition of Done

| # | DoD | Estado | Evidência |
|---|---|---|---|
| 1 | Todos os Critérios de Aceitação satisfeitos | **não satisfeito** | Os critérios 1 e 6 estão abertos, os dois com credor **fundador** |
| 2 | Decisão escrita e registada; perguntas anexadas com datas | **parcial** | A decisão está escrita (ADR-L011) e as perguntas anexadas com a data de **redacção**; faltam as datas de envio e de resposta, que dependem do envio. Credor: **o fundador** |
| 3 | Nenhum NV transformado em requisito sem critério de saída | **satisfeito** | Os gatilhos do ADR-L011 §4.2 e as condições de rejeição do §4.3 são todos respostas escritas ou medições nomeadas; nenhum NV entra como requisito |
| 4 | Nenhuma opção exige detenção de fundos ou *payouts* | **satisfeito** | Termos da AppyPay cl. 1.5 (liquidação directa, CONFIRMADO); o FTBAI fica **fora** (matriz §3 linha 12; ADR-L011 §6 `payout: false`); o §4.3 do ADR-L011 faz rejeitar um modelo de parceiro com entidade ou liquidação da plataforma |
| 5 | Sem segredos nem dados reais de PME | **satisfeito** | Nenhuma credencial, nenhum *token* e nenhum nome de pessoa nos quatro ficheiros: o *token* de exemplo e o identificador de recurso que a documentação da AppyPay publica **não** foram copiados, e o nome de contacto que ela mostra também não |

**O que os «Testes Requeridos» pediam, e o que se fez.** A revisão por pares contra a lista de
verificação é a revisão adversarial deste PR. A verificação contra o ADR-004 e o ADR-013 está no
ADR-L011 §8. **A chamada de teste ao *sandbox*, que o bloco dá como opcional, não se fez**: exige
credenciais, as credenciais exigem conta, e pedir uma ou abrir a outra é contacto com contraparte.

**A revisão adversarial: treze achados, verificados antes de mexer — doze entraram e um morreu.** Releu
as fontes da AppyPay renderizadas e as da ProxyPay. Os que mudaram texto: **(1)** a página de
erros da AppyPay documenta a recusa do identificador repetido (código 726), que a primeira versão
dava como inferência sobre um 409 — verificado na página, e a linha 4 da matriz e a hipótese do
ADR-L011 §7 subiram; **(2)** os estados de cobrança são cinco numa página e quatro noutra;
**(3)** a divergência 60/90 s estava atribuída à página errada; **(5)** o «RPS sem *timestamp*»
era silêncio promovido a CONFIRMADO, contra o próprio `04` §5; **(7)** «a ProxyPay não oferece
Unitel Money» era INDÍCIO usado como facto numa consequência do ADR; **(8)** três NV da ProxyPay
estavam sem pergunta nem saída, contra a frase da matriz que dizia que todos tinham; **(9)** a
pontuação de D4 da AppyPay no KAM-103 **muda** (24 para 33) e a matriz dizia que não;
**(10)** o rascunho de `ProviderCapabilities` ignorava o tipo que o KAM-052 já implementou;
**(11)** o gatilho 2 aceitava qualquer resposta e citava uma secção inexistente; **(12)** três
alíneas da pergunta 12 eram acréscimos não declarados. Os menores (4, 6) entraram também. O
**(13)** — o critério 7 a citar um PR que ainda não existia — morreu ao abrir o PR #164.

### Handoff para Claude Code

```text
És o executor do ticket KAM-057 da KAMBÁ (spike, S, sem código de produção).
Lê specs/EPIC-05_Pagamentos_Billing.md (bloco KAM-057), docs/tecnica/04 (§3.2, §3.4, §10.2) e
docs/tecnica/evidencia/E2 (§1.3, §9 perguntas 11-15).
Objectivo: matriz de decisão AppyPay vs ProxyPay (>= 12 critérios, cada um com CONFIRMADO/INDÍCIO/NÃO VERIFICADO e
fonte), rascunho de ProviderCapabilities, perguntas por escrito e decisão adoptar/adiar/rejeitar em formato MADR.
- A documentação Stoplight não foi lida: tudo o que vier de SDKs de terceiros é INDÍCIO.
- Só se implementa se o webhook for assinado OU houver consulta de estado confirmada por escrito.
Não escrevas adaptador; não inventes preços, prazos nem limites. Entrega: relatório + decisão + registo de perguntas.
```

---

## KAM-058 — Régua de cobrança D+3/D+7/D+10

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-055, KAM-015, KAM-059, ext:KAM-101 |
| Bloqueia | KAM-534 |
| Responsável sugerido | Engenheiro de Pagamentos |
| Documentos de referência | `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` (§11.2), `../docs/tecnica/00_Arquitectura_Solucao.md` (§6.2, D10), `../docs/tecnica/03_Core_Comercio.md` (§12), `../docs/tecnica/evidencia/E3_Regulatorio_Dados.md` (§4, Art. 16.º Lei 15/03), ADR-017 |

> **Emendado pelo [KAM-534](tickets/KAM-534.md)** (decisão do fundador de 2026-12-27): no D+10 o assistente pára e a loja não é suspensa. O que este bloco diz da suspensão e da reposição descreve
> o que se entregou em Novembro de 2026 e já não corre; o que vale está no [`docs/billing.md`](../docs/billing.md) §5.

### Contexto
A régua é a sequência de cobrança da **assinatura da KAMBÁ às PMEs** (`../docs/tecnica/04` §11.2): D+0 referência, D+3 lembrete, D+7 aviso de suspensão, D+10 `ativo → suspenso` («falta de pagamento», doc 00 §6.2), e regularização → `ativo`. Os dias são **parâmetros propostos** a calibrar no Piloto. Há dois pontos abertos: o canal por onde a KAMBÁ fala com o dono é a decisão **D10** (o Fluxo A usa o número da PME e o tenant `platform` está vedado); e a classificação Meta de uma mensagem de cobrança (utility vs marketing) é NÃO VERIFICADA. A régua não cobra comissão (ADR-017) nem tem poder para suspender por outro motivo.

### Objectivo
Implementar o motor da régua sobre `billing_cycles`, idempotente por passo, com relógio injectável, canal de notificação por porta (`OwnerNotifier`), suspensão e reactivação do tenant, e métricas.

### Critérios de Aceitação
- [x] Para um ciclo `cobranca_emitida` não paga, o motor produz exactamente os passos D+3, D+7 e D+10; reexecutar o motor 5 vezes no mesmo dia não duplica nenhum passo (unicidade `(billing_cycle_id, passo)`).
- [x] No D+10 o tenant passa `ativo → suspenso` uma única vez, com `audit_log` e evento `tenant.suspended`; o CHR passa a rejeitar o tenant antes do AGR (teste fim-a-fim).
- [ ] Pagamento autenticado no D+9 cancela os passos pendentes e o tenant não é suspenso; pagamento no D+11 repõe `suspenso → ativo` em p95 ≤ 60 s após `payment.confirmed`.
- [x] Os dias (3, 7, 10) e o texto vêm de configuração versionada; mudar um valor aplica-se apenas a ciclos abertos depois (aviso prévio, Art. 16.º da Lei 15/03 em INDÍCIO, a confirmar por parecer).
- [x] Cada lembrete é *template* parametrizado (valor, referência, prazo vêm da cobrança no `ledger`, nunca do LLM) com aviso anti-*phishing* fixo; um teste falha se o texto contiver um número que não seja campo da cobrança.
- [x] O motor entrega por `OwnerNotifier`; até D10 fechar, o adaptador por omissão cria tarefas de ops numa lista diária (*fallback* manual) e nenhuma mensagem sai pelo número de um tenant para outro assunto que não seja o dele.
- [x] A suspensão nunca apaga dados, nunca bloqueia o titular de exportar os seus dados e respeita o estado `restrito` da Meta (não o sobrepõe).
- [x] O relógio é injectável: o teste de 11 dias corre em < 5 s.

### Detalhes Técnicos
- **Componentes:** PAY, TEN, GOV. Módulos `services/pay/src/dunning/{engine,steps,config}.ts`; tabela `billing_dunning_steps(billing_cycle_id, passo, executado_at, resultado)` com `UNIQUE (billing_cycle_id, passo)` (proposta).
- **Dependência de dados:** consome `subscriptions` e `billing_cycles` de KAM-059 (DDL em `../docs/tecnica/04` §11.2); o mestre não declara a dependência (ver problemas). Até KAM-059 estar `Done`, o motor testa-se com fixtures desse DDL.
- **Recebido do KAM-059** (caixa que fica com este ticket como credor): o **agendamento** dos dois *jobs* do billing — o `abrirCiclos` (abertura de ciclos e cobranças) e o `acumularSombra` (comissão em sombra, que espera também a taxa de medição, D8) de `../packages/core-ts/src/pagamentos/billing.ts` — as transições de `subscriptions.estado` para `em_atraso` e `suspensa`, que o KAM-059 deixa só com o domínio e a leitura (um tenant `em_atraso` mantém os limites, e continua a abrir ciclo); o cancelamento da cobrança em aberto quando um ciclo se anula (um pagamento que chegue depois fica no *ledger* e o ciclo continua `anulado`, sem evento); e a chamada ao `verificarArranque` — com a guarda da comissão sem `parecer_ref` — no arranque do processo que correr esses *jobs*, que é o primeiro processo do PAY a ler as *flags* de dinheiro.
- **Eventos:** `billing.reminder_due` (interno) e `tenant.suspended`/`tenant.reactivated` (catálogo `../docs/tecnica/06` §5); sem PII no payload.
- **Canal:** `OwnerNotifier` com adaptadores *WhatsApp via outbound* (KAM-015, dentro da janela ou *template utility*) e *ops manual*. A categoria Meta do *template* é NÃO VERIFICADA (pergunta D2/KAM-101); saída: se a Meta o classificar como marketing, o adaptador WhatsApp fica desligado e a régua usa o canal de ops.
- Suspensão não é instantânea no cliente final: o CHR responde com mensagem determinística de loja indisponível (princípio 12).

### Testes Requeridos
- Unit: calendário de passos com relógio simulado; configuração versionada.
- Integração: ciclo completo D+0 → D+10 → regularização com Postgres real e `FakeOwnerNotifier`.
- Idempotência: reexecução do motor e *crash* a meio de um passo.
- Contrato: nenhum número em mensagens fora dos campos da cobrança.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] Idempotência: cada passo tem chave e teste de repetição.
- [x] Números só de tools: valores e referências dos lembretes vêm da cobrança.
- [x] Privacidade: nenhum telefone nem texto de mensagem em logs ou eventos; contacto do dono por `contact_id`.
- [ ] Observabilidade: `dunning_step_total{passo}`, `tenants_suspended_by_dunning_total`; alerta se > N suspensões/dia (N proposta).
- [x] Sem comissão: a régua só trata assinatura (ADR-017); canal D10 documentado como decisão aberta.

### Verificação dos Critérios de Aceitação

**Sete caixas de oito nos critérios, e quatro de seis na Definition of Done.** Eram cinco: o 2 e o 7
fechou-os o **KAM-098**, que era o credor dos dois (o fim-a-fim do CHR com um AGR espião, e a
exportação ensaiada com o tenant suspenso). Fica **parcial** o 3, pela razão que a linha dele diz: o
mecanismo está medido contra a base, e nenhum processo corre a régua em produção.

**Onde vive a régua.** Não há `services/pay/` (dívidas 148 e 213), e o bloco escreve
`services/pay/src/dunning/{engine,steps,config}.ts`. O motor é
`../packages/core-ts/src/pagamentos/regua.ts` e o processo que o agenda é
`../packages/core-ts/src/pagamentos/processo.ts`, no estrato `critico` do `../ci/thresholds.yaml`
sem padrão novo. A tabela é a `billing_dunning_steps` da revisão
[`0062_regua_de_cobranca.py`](../db/migrations/versions/0062_regua_de_cobranca.py), sobre a
`0061` do KAM-201, com os nomes no dicionário §3.72.

**Quatro decisões de desenho que os critérios não escreviam, e a razão de cada uma.**

* **A régua não tem grafo de estados.** Suspende e repõe pela porta `transition_tenant` da `0058`
  (KAM-092), como `kamba_batch`, e emite o evento de suspensão e o de reactivação na mesma
  transacção, só quando a porta devolve verdadeiro — repetir dá falso, e não há segundo evento.
  Reescrever a porta para os emitir copiava o corpo da `0058`, e as mutações sobre ela deixavam de
  morder.
* **O D+0 é a emissão da primeira cobrança do ciclo** (o «D+0 referência» do bloco), em Luanda, e
  **a suspensão nunca salta o aviso**: um motor que volta atrasado executa o aviso e espera os dias
  que a versão dá entre os dois. Foi a revisão adversarial que o pediu (abaixo).
* **`restrito` e `suspenso` adiam a suspensão, e não a gravam.** Uma suspensão por cima de um
  `restrito` seguida de uma reposição a `ativo` apagava a restrição da Meta; gravá-la como «sem
  transição» deixava o tenant `ativo` e em dívida para sempre quando a restrição saísse.
* **Nenhuma mensagem sai, e a tarefa de ops é o passo gravado.** Com `canal = 'ops'`, a lista
  diária lê-se da tabela (`listaDeOps`) e a mensagem refaz-se do *ledger*: o texto não se guarda.

**As medições, nesta máquina, contra PostgreSQL 18 em Docker e Node 24.21 em contentor**, com a
revisão da régua sobre a `0059` da `publico/main` (`0c393555`), antes da integração: os ensaios de
`../packages/core-ts/tests/pagamentos.regua.test.ts` → **42 de 42**, com os do billing e do arranque
→ **88 de 88**; `../db/tests_pagamentos/test_regua_de_cobranca.py` → **`Ran 17 tests` / `OK`**; a
suite `tests_lote` do *gate* 8 — que corre o `correrRegua` verdadeiro, como `kamba_batch`, em
`../packages/core-ts/tests_bd/regua.bd.test.ts` — → **`Ran 7 tests` / `OK`** (dezassete ensaios TypeScript, cinco da régua), a imprimir os onze dias com
cinco voltas por dia em **626 ms** e a reposição de vinte tenants numa volta de **380 ms**;
o *gate* 3b inteiro → **conforme**; `money_lint`, `log_policy`, `lint_arch`, `lint_backlog`,
`lint_refs`, `lint_handoff`, `lint_contagens` e `lint_bloco` → **conforme**; `python
db/mutacoes.py --aplicaveis` → **1180 conferidas, 0 não aplicáveis**. **O que não se mediu, e
diz-se:** a suite inteira `../db/tests/` do *gate* 8 e o `../db/tests_isolamento/` do *gate* 6 não
cabem nos 900 s do `gate_bd.py` com a máquina carregada — correram os módulos das listas fechadas
(`test_catalogo`, `test_inventario`, `test_privilegios` e `test_migracao` → **`Ran 81 tests` /
`OK`**; `test_x05_catalogo` → **`Ran 34 tests` / `OK`**) e o resto decide o CI; o `typecheck`
correu dirigido aos ficheiros tocados (zero erros), e o do `core-ts` inteiro decide o CI; a suite
`supply_chain` não correu (o diff não toca em dependências, compose, Dockerfile nem `ci/`).

| # | Critério | Estado | O que se mediu, e com que comando |
|---|---|---|---|
| 1 | Exactamente D+3, D+7 e D+10; cinco execuções no mesmo dia não duplicam (`UNIQUE (billing_cycle_id, passo)`) | **satisfeito** | `onze dias pelo motor verdadeiro…` (suite `tests_lote`): cinco voltas por dia do D+0 ao D+10, e três passos, um de cada. `test_um_passo_por_ciclo` (`23505`) e `test_o_gravar_do_modulo_absorve_a_repeticao`; `o UNIQUE (billing_cycle_id, passo) recusa um passo repetido escrito à mão pelo lote`. Na base falsa, o critério 8 abaixo, com as datas de cada passo |
| 2 | D+10 `ativo → suspenso` uma vez, com `audit_log` e evento de suspensão; o CHR rejeita antes do AGR (fim-a-fim) | **satisfeito** — fechado pelo **KAM-098** | `onze dias…`: uma linha no `tenant_state_log`, **um** evento no *outbox* com `motivo = falta_de_pagamento`, uma `batch.run` no `audit_log` pela `audit_append` da `0006`, e repetir não emite. `test_criterio_2_a_suspensao_pela_porta_do_kam_092_uma_vez_com_registo_e_evento` valida o envelope contra o contrato v1 (`jsonschema`) e lê o `SQL_CANAL` do CHR como `kamba_resolver`. **Era a falta, e fechou-se:** o ensaio corria o `ResolvedorDeCanal` contra a base e a `tenantGate` — que nega `processar_entrada` a um `suspenso` —, e não o `Chr` com um AGR espião; e a *cache* do resolvedor (`TTL_MS` = 60 s) serve o estado antigo até expirar: desde o KAM-201 o CHR invalida-a pelo evento de activação, e não ainda pelo de suspensão que esta régua passa a emitir (credor: **KAM-098**, cujo critério do canal desligado exige que o CHR deixe de encaminhar um tenant que muda de estado — a mesma invalidação por evento, e o fim-a-fim com o `Chr` e um AGR espião) **Fechado pelo KAM-098:** a revisão do off-boarding (`*_offboarding.py`) acrescenta a subscrição `chr` da suspensão v1, e o efeito do CHR (`chr/activacao.ts`, `TIPOS_QUE_ESQUECEM_O_TENANT`) esquece o tenant na *cache* também nela. O fim-a-fim é o `a suspensão pela régua (KAM-058, critério 2): chega ao consumidor do CHR, e a mensagem seguinte já não chega ao AGR espião`, na `tests_chr`: um tenant `ativo` chega ao AGR espião do `Chr`, a suspensão pelas cadeias da régua (`SQL_REGUA_TRANSITAR` e `SQL_REGUA_EMITIR`) emite o evento, o controlo mostra a *cache* velha ainda a encaminhar, e depois do `consumir` com o efeito do CHR a mensagem seguinte **não** chega ao AGR. As três fontes da subscrição (revisão, `registry/chr.yaml` e o efeito) confrontam-se em `services/agr/tests/test_subscricoes_0052.py` O encaminhamento do evento pelas linhas da `evt_subscricoes` é do publicador do KAM-005, medido na suite dele; aqui o envelope é o que a régua escreveu no *outbox*, e a linha da subscrição mede-a o `test_o_chr_subscreve_a_suspensao_e_o_encerramento` |
| 3 | Pagamento no D+9 cancela os passos pendentes; no D+11 repõe `ativo` em p95 ≤ 60 s | **parcial** — o mecanismo está medido; nenhum processo de produção corre o `agendar`; credor: **KAM-078** | `o pagamento no D+9 cancela o passo pendente e o tenant não é suspenso` e, no D+11, `onze dias…` (o pagamento autenticado pelo *ledger*, o gatilho da `0055` põe o ciclo em `paga`, a volta seguinte repõe e emite a reactivação). O p95: a reposição corre em **cada** volta, de `INTERVALO_DA_REGUA_MS` = 30 s (*proposta*) em 30 s, e a volta de vinte reposições mede **380 ms** — o pior caso é o intervalo mais a volta. **Lido sobre o facto do *ledger***, e não sobre o envelope `payment.confirmed`, que uma cobrança de ciclo não emite (dívida 213). **A falta:** o `ProcessoDaCobranca` e o `agendar` são as funções que um processo chama, e não há processo do PAY que as corra (dívidas 148 e 213). Credor: **KAM-078**, que liga ao agendador os *jobs* do deploy e mede no *smoke* de *staging* o caminho até `paga`; é lá que o `ProcessoDaCobranca` arranca e que o p95 de 60 s se mede. **Relido pelo KAM-534 (2026-12-30):** a régua já não suspende a loja, pára o assistente. Os dois processos existem, desligados em todos os ambientes, com voltas de 20 s; na base, vinte lojas pagas voltam numa volta (`regua.bd.test.ts`). A caixa espera pela medição em `staging`; credor: **KAM-534** |
| 4 | Dias e texto de configuração versionada; uma mudança só vale para ciclos abertos depois; prazo legal em INDÍCIO | **satisfeito** | `VERSOES_DA_REGUA`, validada ao carregar (`recusa versões sem ordem, repetidas, com dígitos ou com campos desconhecidos`); `mudar um valor aplica-se só aos ciclos que abrem depois` (a versão escolhe-se pelo D+0, e o passo grava a `config_versao`). O Art. 16.º da Lei 15/03 fica INDÍCIO, **a confirmar por parecer**, no dicionário §3.72 e no `../docs/billing.md` §5 |
| 5 | *Template* com valor, referência e prazo da cobrança, nunca do LLM; aviso anti-*phishing* fixo; um teste falha com um número que não seja campo | **satisfeito** | `os números de cada mensagem são todos campos da cobrança, e o aviso anti-phishing vai em todas` (três formas de pagamento × três passos), `o valor, a referência e o prazo saem da cobrança e da versão` e o controlo `o detector morde num número que não é campo`. O motor não tem dependência de LLM nenhuma; os textos não levam dígitos (a validação recusa-os) |
| 6 | Entrega por `OwnerNotifier`; até D10 fechar, tarefas de ops numa lista diária; nenhuma mensagem pelo número de um tenant para outro assunto | **satisfeito** | `o notificador por omissão é o de ops e não sai mensagem nenhuma`; `o caminho pelo OwnerNotifier não se constrói sem a decisão D10` (`CanalD10Fechado`); `a lista diária de ops refaz a mensagem do ledger`, e contra a base a tarefa da suspensão no D+10 (`onze dias…`) |
| 7 | A suspensão não apaga dados, não bloqueia a exportação do titular e respeita `restrito` | **satisfeito** — a exportação fechou-a o **KAM-098** | `test_criterio_7_a_suspensao_nao_apaga_dados` (cinco tabelas, as mesmas contagens) e `o motor não apaga nada: nenhuma instrução dele é um DELETE ou um TRUNCATE`; `um tenant restrito não é suspenso nem sai do restrito` (base e base falsa, com a suspensão a chegar quando a restrição sai). **Era a falta, e fechou-se:** o módulo da exportação (`../libs/py-core/src/kamba_core/direitos/exportacao.py`) não lê o estado do tenant — lido, e não ensaiado. Credor: **KAM-098**, cuja exportação corre também a partir de um tenant `suspenso` (`suspenso → encerrado`, por T&S) **Fechado pelo KAM-098:** `test_sai_de_um_tenant_suspenso` (`db/tests/test_offboarding.py`) exporta, pelo `kamba_core.offboarding.exportar` como `kamba_app` com o contexto do tenant, um tenant `suspenso`: o pacote traz o contacto, a fase conclui, e o tenant continua `suspenso`. A exportação não lê o estado do tenant, de propósito, e o encerramento por T&S (`suspenso → encerrado`) é o caminho que a usa E pela exportação do **titular** do KAM-070, que era a lacuna nomeada: `test_o_titular_exporta_os_seus_dados_de_um_tenant_suspenso` corre o `direitos.exportacao.exportar` como `kamba_app`, para um contacto de uma loja suspensa e sem pedido de encerramento nenhum, e recebe o contacto e a conversa |
| 8 | Relógio injectável: o teste de 11 dias corre em < 5 s | **satisfeito** | `critério 8 — onze dias com o relógio injectado, cinco voltas por dia, em menos de 5 s`: **49 ms**, e contra a base **626 ms** |

| # | Definition of Done | Estado | O que se mediu |
|---|---|---|---|
| 1 | Todos os critérios satisfeitos e demonstráveis | **parcial** | Sete de oito; o 3 fica parcial, com a falta dita na linha e o credor **KAM-078**. O 2 e o 7 fechou-os o **KAM-098** |
| 2 | Idempotência: cada passo tem chave e teste de repetição | **satisfeito** | A chave é `(billing_cycle_id, passo)`, com o trinco por ciclo e a pergunta antes do efeito; `idempotência — uma falha a meio da suspensão reverte tudo, e a volta seguinte faz o passo uma vez` (o «*crash* a meio» dos testes requeridos) e as cinco voltas por dia contra a base |
| 3 | Números só de tools: valores e referências vêm da cobrança | **satisfeito** | Critério 5 |
| 4 | Privacidade: nenhum telefone nem texto de mensagem em logs ou eventos; contacto por `contact_id` | **satisfeito** | O evento leva só o `motivo` (`{}` na reactivação); o `audit_log` leva o SHA-256 de `de>para:motivo`; o texto não se guarda (refaz-se do *ledger*); o `notificadorPeloDono` passa o `contactId` ao `OwnerNotifier`. O `log_policy` dá zero achados |
| 5 | Observabilidade: as duas métricas; alerta acima de N suspensões por dia | **parcial** | `dunning_step_total{passo,resultado}` e `tenants_suspended_by_dunning_total` contadas pela porta `MetricasDaRegua` (ensaio `onze dias…` na base falsa), e o `alertaDeSuspensoes` acima de `LIMIAR_DE_SUSPENSOES_POR_DIA` = 5 (*proposta*) no relatório que o `agendar` entrega (`o alerta dispara acima do limiar de suspensões do dia`). **A falta:** nenhum processo serve as séries num `/metrics`, pelo que a regra de alerta no Prometheus fica com o credor da observabilidade (**KAM-080**) |
| 6 | Sem comissão; canal D10 documentado como decisão aberta | **satisfeito** | A régua só lê ciclos de assinatura; D10 no dicionário §3.72, no `../docs/billing.md` §5 e na guarda `CanalD10Fechado` |

**Recebido do KAM-059.** O **agendamento** dos dois *jobs* é o `ProcessoDaCobranca`: a abertura e a
sombra uma vez por dia de Luanda, a régua em cada volta, e uma falha da abertura não pára a régua
(`achado 4 — uma abertura que falha não pára a régua, e repete-se na volta seguinte`). A sombra só
corre com uma taxa, que continua sem omissão (D8). As transições de `subscriptions.estado` para
`em_atraso` (em qualquer passo executado) e `suspensa` (na suspensão), e de volta a `ativa`, estão
medidas contra a base. O `verificarArranque` corre no construtor do processo, com a guarda da
comissão (`o arranque recusa-se com a comissão ligada sem parecer`) — o que fecha a metade «falha no
arranque» do critério 7 do KAM-059 **como função**; o processo que a corre em produção continuava por
existir, e desde 2026-12-31 é o `pay` (KAM-059, critério 7). **Fica aberto:** cancelar a cobrança em aberto quando um ciclo se anula — nenhum código anula
ciclos hoje, e a primeira escrita desse caminho é a que a deve trazer.

**O que a revisão adversarial mudou.** Uma revisão independente — sem o raciocínio de quem escreveu —
levantou doze achados, cinco CONFIRMADOS: quatro fecharam-se com ensaio, e o terceiro fica dito. **(1)** A reposição
levantava uma sanção de T&S: o Trust (KAM-097) suspende por um `UPDATE` que não passa pelo registo de
estados e, sobre um tenant já suspenso pela régua, não muda nada — pagar a assinatura repunha `ativo`
por cima da sanção. Fecha-se com a pergunta à `ts_sanction` no `SQL_REGUA_POR_REPOR`
(`test_a_reposicao_so_levanta_o_que_a_regua_suspendeu`, contra a base, e o recurso provido a soltá-la).
**(2)** A suspensão podia sair sem aviso prévio nenhum (um ciclo aberto tarde, ou o motor em baixo
do D+2 ao D+10): o D+0 passou a ser a emissão da cobrança e a suspensão passou a esperar o aviso.
**(3)** O cancelamento da cobrança de um ciclo anulado não estava feito — dito acima. **(4)** Uma falha
da abertura parava a régua, e o relatório perdia-se: os *jobs* correm em `try` e o `agendar` entrega
o relatório. **(5)** Um pagamento entre a leitura dos ciclos e o passo suspendia quem acabara de pagar:
o estado do ciclo relê-se sob o trinco. Dos **PLAUSÍVEIS**, fecharam-se dois: o `restrito` passou a
adiar (7), e a ordem das trancas passou a ser a do `transition_tenant`, com a transição de outro estado
a reverter (9). **Ficam ditos:** com o `notificadorPeloDono`, um *crash* depois da entrega e antes do
`COMMIT` repete o aviso, e a chave de idempotência não chega ao `OwnerNotifier` (6, só morde quando a
D10 fechar); a referência expira às 72 h e nada emite a tentativa 2 — o texto diz «peça uma nova no
painel» (8); o Trust levanta uma suspensão da régua num recurso provido, porque escreve o estado por
`UPDATE` e não pela porta do KAM-092 (o inverso do 1, e do lado do Trust).

**Mutações.** **Sete, em `../db/mutacoes.py`**, cada uma com o ensaio que a mata nomeado ao lado: o
passo deixa de ser único, a tabela perde o `FORCE`, o lote ganha `UPDATE`, o canal solta-se do
resultado (as quatro da revisão, suite `tests_pagamentos`); e, no motor, deixar de adiar a suspensão
de um `restrito` (suite `tests_lote`), a reposição a ignorar o motivo da suspensão e a ignorar as
sanções de T&S (suite `tests_pagamentos`). **Não corridas aqui**: a nocturna decide.

### Handoff para Claude Code

```text
És o executor do ticket KAM-058 da KAMBÁ. Lê specs/EPIC-05_Pagamentos_Billing.md (bloco KAM-058),
docs/tecnica/04 §11.2, docs/tecnica/00 §6.2 e a decisão aberta D10.
Objectivo: motor da régua de cobrança da assinatura (D+3 lembrete, D+7 aviso, D+10 ativo->suspenso, regularização
-> ativo) sobre billing_cycles, idempotente por (billing_cycle_id, passo), relógio injectável, canal por porta
OwnerNotifier (fallback: lista de ops até D10 fechar).
- Dias e textos são PROPOSTAS em configuração versionada; valores/referências vêm da cobrança, nunca do LLM.
- Suspender não apaga dados; pagamento D+9 cancela passos pendentes; D+11 reactiva em <= 60 s (p95).
Não expandas escopo: criação de ciclos e cobranças é KAM-059; comissão não existe no Piloto.
Testes: unit (calendário), integração (ciclo completo), idempotência. PR com o template (§7).
```

---

## KAM-059 — Billing da plataforma: assinatura via PaymentProvider (beneficiário próprio)

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | L |
| Dependências | KAM-052, KAM-054, KAM-009 |
| Bloqueia | KAM-058, KAM-534 |
| Responsável sugerido | Responsável de Produto |
| Documentos de referência | `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` (§10.4, §11, §12, §13), `../docs/tecnica/00_Arquitectura_Solucao.md` (ADR-017, §6.2), `../docs/tecnica/08_Seguranca_Conformidade.md` (§8.8, §8.10), `../docs/tecnica/evidencia/E2_Pagamentos_Angola.md` (§5, §6, §7) |

### Contexto
No Piloto a receita é **assinatura**; a comissão sobre transacção fica desligada até parecer (D8, ADR-017) porque a atribuição é inauditável (a PME e o cliente falam no próprio número) e a plataforma não pode deduzi-la da liquidação (ADR-004). A KAMBÁ cobra as PMEs com a mesma interface `PaymentProvider` (*dogfooding*), numa `payment_account` com `beneficiary_kind='plataforma_receita_propria'` para não activar o tenant `platform` (D2). Sem conta EMIS própria o *fallback* é transferência com `ManualProvider` e factura manual. A KAMBÁ não emite facturas fiscais próprias (DP 71/25, CONFIRMADO; D7).

### Objectivo
Implementar `price_book`, `subscriptions`, `billing_cycles` e `commission_accruals` (modo sombra), a abertura idempotente de ciclos e cobranças, o pagamento do ciclo por evento autenticado ou confirmação de ops com dupla aprovação, e a ligação do plano aos `entitlements`.

### Critérios de Aceitação
- [x] A migração cria as 4 tabelas de `../docs/tecnica/04` §11.2 e a FK `charges_billing_fk`; `UNIQUE (subscription_id, periodo)` garante 1 ciclo por período e a migração é reversível.
- [x] O *job* de abertura de ciclos corre 2 vezes para o mesmo período e produz 1 `billing_cycle` e 1 `payment_charge` (`UNIQUE (billing_cycle_id, tentativa)`); a cobrança tem validade de 72 h.
- [x] A cobrança usa só contas `plataforma_receita_propria`; criá-la numa conta de PME falha pelo *trigger* G-1 e uma cobrança de encomenda nesta conta também.
- [x] `payment.confirmed` autenticado leva o ciclo a `paga`; o mesmo evento 10× produz 1 transição e 1 evento `billing.cycle_paid`.
- [x] Com `ManualProvider` no billing, a confirmação é de ops (`actor_kind='ops'`) com motivo obrigatório e duas pessoas distintas; uma só aprovação não conclui.
- [x] Alterar uma linha de `price_book` (nova `valido_de`) não altera ciclos já em `cobranca_emitida`; só se aplica ao ciclo seguinte, e a alteração fica no `audit_log`.
- [x] `commission_enabled=false` por omissão (global e por tenant): `commission_accruals` só aceita `modo='sombra'`, `UNIQUE (payment_event_id)` evita duplicados, e arrancar com `commission_enabled=true` sem `parecer_ref` (D8) falha no arranque.
- [x] Mudar `subscriptions.plano` actualiza os `entitlements` do tenant (KAM-009) na mesma transacção; um tenant `em_atraso` mantém os limites até à suspensão da régua.
- [x] Nenhum documento fiscal é emitido por este ticket: um teste confirma que não existe rota nem função de emissão (C-04).
- [x] Está definido (processo documentado; interface `InvoiceProvider` como gancho, implementação Diferida) como a KAMBÁ emite a **factura-recibo** da sua própria assinatura às PMEs em conformidade com a AGT, via software certificado (D7); no Piloto é um processo manual registado, sem emitir facturas a partir de código próprio (a confirmar por parecer; E2).

### Detalhes Técnicos
- **Componentes:** TEN, PAY. Módulos `services/pay/src/billing/{cycles,price_book,accruals}.ts`; DDL em `../docs/tecnica/04` §11.2. `iva_pct` tem 14,00 por omissão no DDL; confirmar com contabilista (NÃO está em `../docs/tecnica/evidencia/`).
- **Ciclo:** abre no início do período → cria cobrança (`referencia`, 72 h) → paga → `billing.cycle_paid`; o pedido de factura-recibo (porta `InvoiceProvider`) é Clusters (D7). Débito directo recorrente exige IEC da KAMBÁ: Clusters.
- **Sombra de comissão:** deriva de `payment.confirmed` com `paga_via='provider_autenticado'`; nunca factura e nunca retém (ADR-004, ADR-017).
- Valores em `*_minor`; preços do plano são decisão de produto (não inventar aqui); câmbio e margem: alerta de 15% da mensalidade em KAM-081, `fx_reference` e revisão semestral (banda ±5% proposta) ficam registados como seguimento.
- A conta EMIS própria da KAMBÁ é NÃO VERIFICADA (D4); saída: `ManualProvider` + factura manual.

### Testes Requeridos
- Unit: cálculo de período e valor com `price_book` versionado; guarda de `commission_enabled`.
- Integração: ciclo completo com `FakeProvider` e `ManualProvider`; dupla aprovação de ops; alteração de preço a meio.
- Idempotência: *job* ×2, `payment.confirmed` ×10.
- Segurança: G-1 nos dois sentidos; RLS cruzada em `subscriptions` e `billing_cycles`.

### Definition of Done
- [x] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] Plataforma sem fundos: a receita é da KAMBÁ como comerciante; sem retenção nem repasse de vendas; comissão desligada.
- [x] Pagamento só por evento autenticado ou confirmação humana de ops com dupla aprovação.
- [x] Idempotência: ciclos e cobranças com chave e teste de repetição.
- [x] Isolamento: RLS `FORCE` com a conta da KAMBÁ acessível só ao papel de billing; caso na suite cruzada.
- [ ] Migração reversível; dois revisores; parecer D8 referenciado para qualquer activação futura de comissão.

### Verificação dos Critérios de Aceitação

**As dez caixas dos critérios, e cinco de seis na Definition of Done.** O critério 7 fechou a 2026-12-31: o `pay` lê a
`commission_enabled`, global e por loja, e chama a `verificarComissao` antes de abrir seja o que for. Os **dois
revisores** são nomeação do fundador, como no KAM-052 a KAM-055.

**Onde vive o billing.** Não há `services/pay/` (dívidas 148 e 213). O módulo é
`../packages/core-ts/src/pagamentos/billing.ts`, no estrato `critico` do `../ci/thresholds.yaml`
sem padrão novo, e as barreiras vivem na revisão
[`0055_billing_da_plataforma.py`](../db/migrations/versions/0055_billing_da_plataforma.py)
(sobre a `0054` da Foto de produtos, KAM-120, pela ordem da fila). O papel de billing que o
`../docs/tecnica/04` §6.2 nomeia é o **`kamba_pay`** do KAM-197 — a dívida 154 fica paga.

**Três decisões de desenho que os critérios não escreviam, e a razão de cada uma.**

* **O ciclo ouve o *ledger*, e não o `payment.confirmed`.** Uma cobrança de ciclo não emite
  `payment.confirmed`: a `0035` fechou os cinco `payment.*` às cobranças de encomenda, porque
  agregam por `order`. O gatilho `payment_charges_ciclo_pago` corre quando a projecção do
  *ledger* põe a cobrança do ciclo em `paga` — dentro da transacção do pagamento —, passa o ciclo
  a `paga` e emite o evento novo de ciclo pago (§3.67 do dicionário, contrato em
  `../contratos/eventos/`). A divergência de texto está na dívida 213.
* **A dupla de ops tem tabela própria, e o G8 da `0032` não muda de corpo.** O G8 exige uma fase
  de `manual_confirmations` com o `actor_contact_id` do evento, e essa coluna tem FK para
  `contacts`: ops não é um contacto (a identidade da equipa é do IdP, §3.65). Reescrever a
  `exigir_fase_manual` copiava o corpo para a revisão nova e desligava, em silêncio, qualquer
  mutação sobre a `0032`. Em vez disso o *trigger* da `0032` ganha `WHEN (NEW.billing_cycle_id IS
  NULL)` e os ciclos ganham o seu, `payment_events_g8_ops`; e o caminho do dono fecha-se aos
  ciclos — a PME é quem paga.
* **O *ledger* de um ciclo só se escreve pelo `kamba_pay`, e o `kamba_pay` só escreve o dos
  ciclos.** O gatilho `payment_events_billing_papel` decide pelo `session_user`, que um
  `SECURITY DEFINER` não troca. Foi a revisão adversarial que o tornou necessário (abaixo).
* **O billing corre como `kamba_pay`, e não numa `SECURITY DEFINER`.** O dono das funções é
  `NOBYPASSRLS` e o `FORCE` prende-o: dentro de uma `DEFINER` a conta de `tenant_id` nulo é
  invisível e o `assert_beneficiary` recusava toda a cobrança de ciclo (a lição da `0027`). A
  política `pay_receita_propria` dá ao `kamba_pay`, e só a ele, a leitura da conta própria — cinco
  colunas, sem o `webhook_token` nem o `credenciais_ref`.

**As medições, nesta máquina, contra PostgreSQL 18 em Docker e Node 24.21 em contentor**, na
árvore integrada — o ramo fundido com a `main` em `119ecf5f`, com a `0055` sobre a `0054` do
KAM-120 no topo da cadeia: a suite **inteira** `../db/tests_pagamentos/` → **`Ran 311 tests` /
`OK`**; os ensaios de catálogo, inventário, privilégios e migração do *gate* 8, com os de descida
da Foto de produtos e da `0034` (`test_catalogo`, `test_inventario`, `test_privilegios`,
`test_migracao`, `test_foto_schema`, `test_downgrade_0034`) → **`Ran 110 tests` / `OK`**; a suite
**inteira** `../db/tests_isolamento/` do *gate* 6 → **`Ran 83 tests` / `OK`**; o *gate* 3b inteiro
(`dict_export --check`, `canon_lint check` e o canário) → **conforme**; as suites do `canon_lint`
(**244**), do `dict_export` (**41**), do `contract_diff` (**118**, com 84 contratos conformes) e do
`lint_bloco` (**41**) → **OK**; `lint_backlog`, `lint_refs`, `lint_handoff`, `lint_contagens` e
`lint_bloco` → **conforme** (125 blocos emparelhados, e o piso fica em 62); `python db/mutacoes.py
--aplicaveis` → **1138 conferidas, 0 não aplicáveis**. Antes da integração,
sobre a `aff72d29`: `../db/tests_pagamentos/test_subscricao_e_billing.py` → **`Ran 43 tests` /
`OK`**; os de `../packages/core-ts/tests/` → **2849 ensaios, 0 falhas** (medidos antes das
correcções da revisão), com o `typecheck` do `core-ts` e do COM a zero, e os do billing e do
arranque, depois da revisão, **54 de 54**, com o `billing.ts` a **100 %** de linhas; os do
`py-core` de eventos e de retenção → **`Ran 90 tests` / `OK`**. **O que não se mediu, e diz-se:** a suite
inteira `../db/tests/` do *gate* 8 esgotou os 900 s do `gate_bd.py` com a máquina carregada —
**não medida** aqui; decide o CI.

| # | Critério | Estado | O que se mediu, e com que comando |
|---|---|---|---|
| 1 | Migração com as 4 tabelas do §11.2 e a `charges_billing_fk`; `UNIQUE (subscription_id, periodo)`; reversível | **satisfeito** | As quatro tabelas e uma quinta, a `billing_ops_approvals` (critério 5). `test_um_ciclo_por_periodo` (`23505`); `test_a_cobranca_aponta_para_um_ciclo_que_existe_e_do_mesmo_tenant` (um ciclo inexistente ou de outro tenant é recusado — primeiro pelo gatilho `payment_charges_ciclo_vivo` —, e a `charges_billing_fk` medida pelo catálogo: composta, `(tenant_id, billing_cycle_id)` → `(tenant_id, id)`); `test_o_ciclo_nao_aponta_para_a_subscricao_de_outro_tenant` (`23503`); `test_dominios_e_limites`. Reversível: o `downgrade` larga tudo o que o `upgrade` cria e repõe o G8 da `0032` sem a condição; corre no ciclo do `test_reembolsos_do_pay.py` (que desce à `0050`) e no `test_migracao` do *gate* 8, e **recusa-se** com cobranças de ciclo na base (`test_o_downgrade_recusa_com_cobrancas_de_ciclo`), pela razão da `0051`. Os desvios do DDL estão na dívida 212 |
| 2 | *Job* ×2 no mesmo período → 1 ciclo e 1 cobrança; validade 72 h | **satisfeito** | `test_o_job_duas_vezes_da_um_ciclo_e_uma_cobranca_de_72_h`, com as cadeias SQL do `billing.ts` (`ConsultaDoTypeScript`): um ciclo, uma cobrança, `valid_until = agora + 72 h`, `emitida`, ciclo `cobranca_emitida`. A ordem e a atomicidade do `abrirCiclos` medem-se em `pagamentos.billing.test.ts` (uma transacção por subscrição; uma falha reverte a dela e não pára as outras) |
| 3 | Cobrança só em contas `plataforma_receita_propria`; G-1 nos dois sentidos | **satisfeito** | `test_uma_cobranca_de_ciclo_numa_conta_de_pme_e_recusada_pelo_g1` (`23514`, o `assert_beneficiary` da `0027`, `INVOKER`, que vê a conta pela política do `kamba_pay`; e a cadeia do *job* nem a escolhe) e `test_uma_cobranca_de_encomenda_na_conta_da_kamba_e_recusada_pelo_g1` (`23514`, pelo administrador — o `kamba_pay` nem lá chega: o `INSERT` dele é sem `order_id`, `test_o_billing_nao_cria_nem_paga_cobrancas_de_encomenda`). E a conta tem de estar `ativo`: `test_uma_conta_da_kamba_que_nao_esta_activa_nao_cobra` |
| 4 | Pagamento autenticado leva o ciclo a `paga`; ×10 → 1 transição e 1 evento de ciclo pago | **satisfeito** | `test_dez_vezes_o_mesmo_pagamento_da_uma_transicao_e_um_evento`: dez `pagamento_confirmado` com `hmac` e o mesmo `provider_event_id`, um aceite, cobrança e ciclo `paga`, **um** envelope no *outbox*, validado contra o contrato (`jsonschema`). Lido como o **facto** autenticado no *ledger* e não como o envelope `payment.confirmed`, que a cobrança de ciclo não emite (dívida 213). `test_o_ciclo_nao_fica_paga_sem_a_cobranca_paga` e `test_o_grafo_do_ciclo` medem que o `paga` só se atinge por aí; `test_a_pme_nao_paga_o_proprio_ciclo_pelo_ledger` que o «autenticado» não se escreve à mão (`hmac` e `consulta` pelo `kamba_app` → `42501`); `test_um_ciclo_pago_nao_recebe_cobranca_nova` e `test_o_pagamento_de_um_ciclo_anulado_fica_no_ledger_e_nao_o_paga` que um ciclo dá um pagamento e um evento |
| 5 | Com `ManualProvider`, confirmação de ops (`actor_kind='ops'`), motivo obrigatório, duas pessoas distintas; uma não conclui | **satisfeito** | `test_uma_aprovacao_nao_conclui_e_a_segunda_de_outra_pessoa_conclui` (a mesma pessoa duas vezes não conta; o evento sai com `ops`, `manual` e o motivo), `test_sem_motivo_ou_com_outro_valor_nao_ha_aprovacao`, `test_o_ledger_recusa_a_confirmacao_manual_sem_a_dupla` (uma aprovação, ou `actor_kind='dono'`, pela porta do *ledger* directa), `test_duas_aprovacoes_nao_servem_outro_actor_nem_outro_tipo`, `test_duas_aprovacoes_sem_motivo_no_evento_nao_entram`, `test_uma_aprovacao_de_outro_tenant_nao_conta` e `test_uma_confirmacao_manual_do_dono_nao_entra_numa_cobranca_de_ciclo`. **O limite, dito:** a base garante dois `actor_id` diferentes e não autentica pessoas — quem autentica é a consola, no IdP, com MFA (KAM-196); um chamador com a credencial do `kamba_pay` que inventasse dois identificadores passava. É a forma do `review_decision_log.revisor_id` da `0048`, e está escrita em `../docs/billing.md` §2 |
| 6 | Linha nova de `price_book` não altera ciclos em `cobranca_emitida`; só o seguinte; fica no `audit_log` | **satisfeito** | `test_o_preco_novo_nao_toca_no_ciclo_emitido_e_fica_auditado` (o ciclo mantém o valor; o seguinte abre com o novo; uma linha `price.update` com a entidade `price_book` e o actor `staff`), `test_o_valor_de_um_ciclo_nao_muda_depois_de_abrir`, `test_um_preco_sem_actor_nao_entra_e_so_o_lote_escreve`. O preço é o do **início** do período (`precoEmVigor`, em `pagamentos.billing.test.ts`) |
| 7 | `commission_enabled=false` por omissão, global e por tenant; só `sombra`; `UNIQUE (payment_event_id)`; ligar sem `parecer_ref` falha no arranque | **satisfeito** desde 2026-12-31 | `verificarComissao` em `pagamentos.arranque.test.ts` (sete ensaios: global, por tenant, em branco, desligado explícito, com parecer, e pelo `verificarArranque`). Na base: `test_so_sombra_e_so_o_calculo_da_taxa`, `test_a_sombra_mede_o_pagamento_autenticado_uma_vez` (o `UNIQUE` absorve a repetição), `test_a_sombra_nao_deriva_de_um_evento_que_nao_e_pagamento_autenticado` e `test_um_pagamento_confirmado_manual_nao_entra_na_sombra`. **Relido pelo KAM-534 (2026-12-30):** os processos que correm a cobrança não ligam a comissão nem a sombra, e nenhum chama o `verificarArranque` ao arrancar. A caixa ficou por marcar até haver um processo que lesse a `commission_enabled`. **Desde 2026-12-31 é o `pay`:** `services/pay/tests/config.test.ts`, «a comissao, global ou de uma loja, sem a referencia do parecer nao arranca» e «o processo verdadeiro sai com 2 e diz porque». A sombra continua sem correr, porque a taxa não está decidida |
| 8 | Mudar o plano actualiza os `entitlements` na mesma transacção; `em_atraso` mantém os limites | **satisfeito** | `test_o_plano_e_os_entitlements_mudam_numa_instrucao` (o `SQL_MUDAR_PLANO`: subscrição, `tenants.plano`, os módulos do plano garantidos e os outros desligados, numa só instrução), `test_em_atraso_mantem_os_limites` (o `ten_tecto` não muda, e a subscrição continua a abrir ciclo), `test_so_o_lote_muda_o_plano` |
| 9 | Nenhum documento fiscal emitido; um teste confirma que não há rota nem função de emissão (C-04) | **satisfeito** | `billing: criterio 9` em `pagamentos.billing.test.ts`: varre `packages/`, `services/` e `libs/` (mais de cem ficheiros — o zero tem controlo), afirma que nenhuma classe implementa a `InvoiceProvider` e que nenhuma função nem rota emite factura, e prova que os detectores mordem num texto que emite |
| 10 | Processo definido para a factura-recibo da assinatura; `InvoiceProvider` como gancho, implementação Diferida | **satisfeito**, como *proposta* | `../docs/billing.md` §3: o processo manual registado do Piloto, com software certificado pela AGT **por escolher** (D7) e **a confirmar por parecer**; a porta com os seis métodos do `04` §13 em `billing.ts`, sem implementação |

| # | Definition of Done | Estado | O que se mediu |
|---|---|---|---|
| 1 | Todos os critérios satisfeitos e demonstráveis | **satisfeito** desde 2026-12-31 | Os dez; o 7 fechou com a guarda no arranque do `pay` |
| 2 | Plataforma sem fundos: receita da KAMBÁ como comerciante; sem retenção nem repasse; comissão desligada | **satisfeito** | A cobrança de ciclo só numa conta de `plataforma_receita_propria` (G-1, critério 3); nenhuma escrita de dinheiro sai da plataforma (o `refund` e o `payout` continuam `NOT_SUPPORTED`); a comissão é sombra por restrição da base e por guarda de arranque (critério 7). As cinco colunas `_minor` novas estão no `EM_UNIDADE_MENOR` de `../db/tests/test_catalogo.py`, cada uma com a razão de não ser um saldo (ADR-L008) |
| 3 | Pagamento só por evento autenticado ou confirmação humana de ops com dupla aprovação | **satisfeito** | O gatilho `billing_cycles_transicao` (o `paga` exige a cobrança `paga` no *ledger*) e o `payment_events_g8_ops`; critérios 4 e 5 |
| 4 | Idempotência: ciclos e cobranças com chave e teste de repetição | **satisfeito** | `billing_cycles_periodo_uq` e o `payment_charges_billing_tentativa_uq` da `0029`, com `ON CONFLICT` no *job*; o *job* ×2 e o pagamento ×10 (critérios 2 e 4); nenhuma cobrança nova num ciclo pago ou anulado (`payment_charges_ciclo_vivo`); a aprovação repetida da mesma pessoa (`billing_ops_approvals_pessoa_uq`) |
| 5 | Isolamento: RLS `FORCE` com a conta da KAMBÁ acessível só ao papel de billing; caso na suite cruzada | **satisfeito** | `tenant_iso` com `FORCE` nas quatro tabelas de tenant; `test_a_conta_da_kamba_e_visivel_so_ao_papel_do_billing` (o `kamba_app` e o `kamba_audit` lêem zero), `test_o_billing_nao_ve_as_contas_de_pme_de_outro_tenant`, `test_o_billing_nao_le_o_token_nem_as_credenciais` (`42501`), `test_rls_cruzada_nas_subscricoes_e_nos_ciclos`, `test_rls_cruzada_na_sombra_e_nas_aprovacoes`, `test_o_billing_nao_escreve_um_ciclo_noutro_tenant`; os nove gatilhos em `ENABLE ALWAYS` (`test_os_gatilhos_do_billing_correm_sempre`). **Na suite cruzada** (*gate* 6): receitas novas para a `subscriptions` e a `billing_cycles` em `../db/tests_isolamento/sementes.py`, e a `commission_accruals` e a `billing_ops_approvals` no `SEM_RECEITA_COM_RAZAO`, com a razão (assentam no *ledger*); as três listas do `test_x05_catalogo.py`, com as duas políticas novas do `kamba_pay` |
| 6 | Migração reversível; dois revisores; parecer D8 referenciado para activar comissão | **parcial** | Reversível (critério 1) e o parecer D8 é a condição escrita do arranque e da revisão que largar o `commission_accruals_so_sombra` (critério 7, `../docs/billing.md` §4). **Os dois revisores ficam por nomear** — credor: **o fundador** |

**O que a revisão adversarial mudou.** Uma revisão independente — sem o raciocínio de quem escreveu, com oito sondas de ataque, dezassete mutações de base e oito de TypeScript — reprovou o ramo com **dois achados altos**, os dois CONFIRMADOS por sonda. **(A1)** O `kamba_app` — o papel dos turnos do agente, no contexto da PME que **deve** — pagava o ciclo com um `pagamento_confirmado` `hmac` ou `consulta` escrito à mão na porta do *ledger*, onde tem `EXECUTE` desde a `0029`; o G8 de ops só olhava para o `manual`. **(A2)** O `INSERT` e o `EXECUTE` que este ramo dava ao `kamba_pay` deixavam-no criar e pagar cobranças **de encomenda** de qualquer tenant. Fecham-se com o gatilho `payment_events_billing_papel` (pelo `session_user`) e com o `INSERT` por coluna, sem `order_id`. **Médios:** (M1) uma tentativa 2 de um ciclo já pago era criada e paga — dinheiro duas vezes, sem sinal —, e fecha-se com o `payment_charges_ciclo_vivo`; (M2) cinco guardas sem ensaio que as mordesse: quatro ganharam ensaio, e a quinta — o filtro de tenant do G8 de ops — **saiu**, porque a RLS já fazia o trabalho e nenhum ensaio o podia morder (e a mutação dele, que este ramo dizia apanhada, sobrevivia); e a suite estava vermelha nas duas fotografias medidas — o `assertErroSql` sobre uma ligação em `autocommit`, e a FK entre tenants medida contra o índice errado. **Baixos:** o detector do C-04 não via funções em seta (passa a ver, e o ensaio reutiliza os padrões em vez de os copiar); o `COMMENT` do `assert_beneficiary` dizia que o billing corria como `kamba_batch` (reescrito, e o `downgrade` repõe-no); a sombra e as aprovações não tinham caso cruzado (ensaio novo); uma conta da KAMBÁ `suspenso` aceitava cobranças, e o preço de um plano descontinuado ressuscitava (os dois corrigidos, com ensaio). **Ficam como PLAUSÍVEL, ditos:** o `motivo` de ops é texto livre e só o `append` lhe passa a guarda de telefone; e o `downgrade` apaga subscrições e preços sem guarda quando não há cobranças de ciclo — são configuração, e a guarda que importa (a das cobranças) está lá.

**Mutações.** **Quinze, em `../db/mutacoes.py`, e as quinze apanhadas** pela suite do billing, cada uma
numa cópia da árvore com o seu PostgreSQL: o `paga` sem o *ledger*, uma aprovação de ops a bastar,
o G8 do dono de volta aos ciclos, o dono a confirmar o próprio ciclo, a comissão facturável, a
sombra a aceitar o caminho humano, a política do PAY aberta às contas das PMEs, o preço auditado
noutra entidade, qualquer papel no *ledger* de um ciclo, o `kamba_pay` no *ledger* das
encomendas, uma cobrança nova num ciclo pago, o pagamento a olhar para um ciclo anulado, o G8 de
ops sem `ENABLE ALWAYS`, e o G8 de ops a aceitar outro `actor_kind` ou um actor sem aprovação. As
sete últimas são as que a revisão mediu como sobreviventes ou abertas, e cada uma tem o ensaio que a
mata nomeado ao lado. A do filtro de tenant do G8 de ops **saiu da lista com o filtro**: sobrevivia,
porque a RLS fazia o trabalho dele.

**O que fica aberto, e com quem.** O agendamento do `abrirCiclos` e do `acumularSombra` e as
transições da subscrição para `em_atraso` e `suspensa` — **KAM-058**. O callback de um
facilitador sobre a conta própria da KAMBÁ — depende de a KAMBÁ ter conta EMIS ou contrato com um
facilitador (**D4**, KAM-103), que este ticket não podia obter sem contactar ninguém. A taxa da
sombra — contrato, depois do parecer (**D8**). O software de facturação certificado — **D7**. Os
preços e o IVA — produto e contabilista. Os dois revisores — o fundador.

### Handoff para Claude Code

```text
És o executor do ticket KAM-059 da KAMBÁ. Lê specs/EPIC-05_Pagamentos_Billing.md (bloco KAM-059),
docs/tecnica/04 (§10.4, §11, §12, §13) e ADR-004, ADR-013, ADR-017.
Objectivo: price_book versionado, subscriptions, billing_cycles e commission_accruals (só 'sombra'); abertura
idempotente de ciclo+cobrança (72 h) numa payment_account 'plataforma_receita_propria'; ciclo paga por
payment.confirmed autenticado ou por confirmação de ops com dupla aprovação; plano -> entitlements.
- commission_enabled=false; sem parecer_ref (D8) o arranque falha se ligarem; nunca deduzir da liquidação.
- Não emitas facturas fiscais (DP 71/25; InvoiceProvider é Clusters). Preços do plano e IVA: não inventes.
Não expandas escopo: régua (KAM-058), margem cambial (KAM-081), débito directo (Clusters).
Testes: unit, integração (FakeProvider/Manual), idempotência, G-1 nos dois sentidos, RLS. PR com o template (§7).
```

---

## KAM-060 — Detecção de anomalias de pagamento (valor divergente, duplicados, padrões)

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-053, KAM-054 |
| Bloqueia | KAM-404, KAM-533 |
| Responsável sugerido | Engenheiro de Pagamentos |
| Documentos de referência | `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` (§7.2, §8, §9, §14), `../docs/tecnica/08_Seguranca_Conformidade.md` (§4.6), `../docs/tecnica/evidencia/E2_Pagamentos_Angola.md` (§4), ADR-013 |

### Contexto
O motor de sinais do Piloto é determinístico: regras que gravam `fraud_signals` e accionam `reter_confirmacao`, `exigir_dupla`, `bloquear_contacto` ou `suspender_manual`; modelos estatísticos só em Clusters com dados do próprio *ledger*. Todos os limiares são **propostas a calibrar no Piloto**. Este ticket cobre os sinais de pagamento; a escada de sanções e o Trust & Safety de tenants são de KAM-097 (EPIC-09).

### Objectivo
Implementar o motor de regras sobre `payment_events`, `payment_charges` e `manual_confirmations`, a tabela `fraud_signals`, as acções automáticas sobre o `ManualProvider`, os alertas, e a reconciliação diária por extracto bancário carregado pelo dono (`ajuste_reconciliacao`).

### Critérios de Aceitação
- [x] Existem as regras R-01 a R-08 (abaixo) como dados versionados com limiar configurável; cada uma tem um caso sintético que a dispara e um que não dispara.
- [x] 3 `pagamento_divergente` na mesma conta em 1 h (limiar proposto) criam `fraud_signals` de severidade ≥ 3 e alertam ops; HMAC inválido acima de N/hora por conta (N proposto) alerta (F-05).
- [ ] `pagamento_orfao` cria sinal imediato e alerta; a métrica «órfãos abertos > 24 h» é 0 no teste de 7 dias simulados e dispara alerta se > 0.
- [x] Um `pagamento_duplicado` cria `refund_cases` e sinal; o 2.º pagamento nunca confirma a encomenda (G6).
- [ ] Auto-compra: pagador cujo `payer_hmac` ou `contacts.phone_hmac` coincide com o do dono ou de funcionários cria sinal com acção `reter_confirmacao`; o `ManualProvider` respeita a acção (a confirmação fica retida até ops).
- [ ] Confirmações manuais por semana acima de k vezes a mediana do tenant (k proposto) criam sinal `exigir_dupla` para as seguintes (`../docs/tecnica/08` §4.6).
- [ ] O CSV de extracto carregado pelo dono é comparado com as cobranças `paga`; cada diferença gera `ajuste_reconciliacao` compensatório (nunca `UPDATE`) e um caso para ops; um CSV repetido não duplica ajustes.
- [x] Os sinais não contêm telefone nem texto: só `contact_id`, `charge_id`, regra e severidade; o `detalhe` passa o *lint* de PII.
- [x] Reproduzir 10 000 eventos sintéticos corre o motor em < 60 s e produz sinais idênticos em duas execuções (determinismo).

### Detalhes Técnicos
- **Componentes:** PAY, GOV, OBS. Módulos `services/pay/src/fraud/{rules,engine,actions}.ts`; DDL de `fraud_signals` em `../docs/tecnica/04` §6.3; correr por `payment_events` (gatilho) e por *job* periódico.
- **Regras (propostas):** R-01 divergência repetida; R-02 HMAC inválido em massa; R-03 órfão; R-04 duplicado; R-05 auto-compra (`payer_hmac`/`phone_hmac`); R-06 desvio de confirmações manuais; R-07 *no-show* de COD → exigir sinal por referência; R-08 diferença extracto × `paga`.
- **Acções:** `registar`, `reter_confirmacao`, `exigir_dupla`, `bloquear_contacto`, `suspender_manual` (tenant); enforcement no `ManualProvider` por *flags* em `entitlements`, nunca por escrita no ledger.
- **Fronteira com KAM-097:** este ticket produz sinais de pagamento; o consumo para sanções e reviews retidos é de KAM-097/REP.
- Extracto bancário: ingestão por CSV no Piloto; API do banco é Clusters e NÃO VERIFICADA.

### Testes Requeridos
- Unit: cada regra com casos positivo e negativo; determinismo.
- Integração: sinal → acção → `ManualProvider` (retenção efectiva).
- Cenários sintéticos: comprovativo falso repetido, callback forjado, auto-compra, duplicado.
- Carga: 10 000 eventos.

### Definition of Done
- [ ] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] Pagamento só por evento autenticado: o motor nunca escreve `paga`; só sinais e eventos compensatórios.
- [x] Privacidade: sinais por `contact_id`; sem telefone nem texto em `detalhe`, logs ou eventos.
- [ ] Observabilidade: `fraud_signals_total{regra}`, painel de órfãos e de retenções.
- [x] Isolamento: RLS em `fraud_signals`; caso na suite cruzada.
- [x] Limiares registados como propostas a calibrar, com plano de revisão no Piloto.

### Verificação dos Critérios de Aceitação

Medição de **2026-11-08**, contra o PostgreSQL **18.6** descartável que o
[`../db/gate_bd.py`](../db/gate_bd.py) levanta (`pgvector/pgvector:0.8.7-pg18`,
fixado por *digest*) e contra o Node **24.21.0** em contentor, fixado pelo mesmo
*digest* que o `.node-version` escolhe. Reproduz-se com:

```text
python db/gate_bd.py --suite tests_pagamentos  -> Ran 249 tests in 250s / OK
python db/gate_bd.py --suite tests_isolamento  -> Ran 83 tests in 262s / OK
pnpm run build                                 -> 0
pnpm -r run typecheck                          -> 0
node --test tests/pagamentos.anomalias.test.ts -> tests 115, pass 115, fail 0
node --test tests/payments.anomalias.test.ts   -> tests 20,  pass 20,  fail 0
python db/mutacoes.py --aplicaveis             -> 987 conferidas, 0 nao aplicaveis
python -m tools.obs_lint lint                  -> 29 metricas, 9 etiquetas, 0 achados
python -m tools.money_lint lint                -> 14 ficheiros, 0 achados
python -m tools.log_policy lint                -> 275 TS e 132 Python, 0 achados
```

**A fronteira que decidiu a forma deste ticket, e que não estava no bloco.** A
`platform.fraud_signals` existe desde a revisão
[`0032`](../db/migrations/versions/0032_confirmacao_manual_auditada.py) (KAM-054)
e era **SELECT-only para os três papéis**: o laço das quatro tabelas daquele
ticket faz `REVOKE ALL … FROM PUBLIC` e dá apenas `GRANT SELECT` a `kamba_app`,
a `kamba_batch` e ao papel de auditoria. A razão está escrita por extenso no
*docstring* dela, e é boa: «`fraud_signals` com `INSERT`, quem é vigiado
escrevia no registo de vigilância». Seis critérios deste bloco dizem «criam
`fraud_signals`», e **nenhum papel os conseguia escrever** — um vão entre dois
tickets e não um defeito de nenhum: o KAM-054 escreveu, com razão, que o KAM-060
«não acrescenta tabela» — e não acrescenta, a tabela está lá —, e não previu que
faltaria o **escritor**.

**A primeira versão deste ramo devolveu isso como seis caixas vazias, e estava
errada.** A correcção é do fundador e vale escrevê-la, porque é uma regra e não
uma preferência: o caminho de escrita **é** o KAM-060, seis critérios `parcial`
é metade do ticket, e uma caixa cujo credor é o próprio ticket **morre quando o
PR funde** — fundir arquiva a sessão, e o combinado-para-depois desaparece com
ela. O escritor entra aqui.

**Desde o KAM-533 (Dezembro de 2026) o motor corre com hora**, e corrige-se o que esta medição não viu: as leituras do motor nunca tinham corrido contra
a base com o papel do lote, e falhavam. Um órfão acende um P1 na volta seguinte, e um painel deixou de ser a única forma de o ver. As caixas vazias continuam
vazias à letra: a métrica «órfãos abertos > 24 h» não existe com esse nome, as acções `reter_confirmacao` e `exigir_dupla` ficam escritas no sinal sem travar
nada, e o extracto é do KAM-404. Ver [`tickets/KAM-533.md`](tickets/KAM-533.md).

#### A porta de escrita, e porque é que ela *preserva* a decisão do KAM-054

A revisão deste ramo cria `platform.registar_sinal_de_anomalia(…)`,
`SECURITY DEFINER`, com `GRANT EXECUTE` **ao `kamba_batch` e a mais ninguém**, e
um índice `(tenant_id, regra, criado_at)` que torna barata a guarda de janela
dela. Não há tabela nova e não há coluna nova.

O argumento é do fundador e é melhor do que o que eu tinha: **quem a `0032`
protegeu de escrever foi o vigiado** — o `kamba_app`, que serve turnos de
conversa e corre com o contacto do outro lado da linha a decidir o que acontece
a seguir. O motor de anomalias corre **em lote**, não num turno; dar-lhe
`EXECUTE` não devolve a caneta a quem é vigiado. Se o grantee fosse o
`kamba_app`, esta revisão estava a desfazer o KAM-054 e não a completá-lo.

**E não é prosa: quebra.** O
`test_o_lote_escreve_e_a_aplicacao_nao` afirma as duas metades — o lote escreve,
a aplicação leva `42501` —, e a mutação «o `EXECUTE` passa para a aplicação»
deixa o corpo intacto, as três barreiras a morder, e mata **só** esse ensaio.

**Três barreiras, cada uma a fechar o que um `GRANT INSERT` deixava aberto:**

| Barreira | O que fecha, e porque é que mora na função |
|---|---|
| a `regra` | lista fechada das oito regras de anomalia. **É aqui e não na tabela**: a coluna `regra` da `0032` é `text NOT NULL` **sem `CHECK`**, e o `test_a_coluna_nao_tem_check_e_e_por_isso_que_a_funcao_tem` demonstra-o com um `INSERT` do superutilizador que **passa** — sem esse canário, a recusa era indistinguível de um `CHECK` que já existisse. As duas regras do M-3 são **recusadas**: escreve-as a `manual_confirmar`, dentro da transacção da confirmação, e deixar um lote forjá-las era abrir pela porta de serviço a decisão que o KAM-054 fechou pela da frente |
| o `detalhe` | sem chave de PII, **a qualquer profundidade**. A primeira versão usava `jsonb_each_text`, que lê só o topo, com o comentário a dizer «todos os níveis» — canon a mentir sobre o código ao lado, apanhado antes de empurrar. Passou a `jsonb_path_query($.**)`, com ensaio do caso aninhado |
| a janela | um sinal igual dentro dela devolve o `id` do que existe em vez de escrever linha nova. Sem isto, o *job* periódico escrevia a mesma anomalia uma vez por corrida, e um registo de vigilância com mil cópias do mesmo facto é um registo que ninguém lê. Usa `IS NOT DISTINCT FROM` e não `=`: um `charge_id = NULL` nunca é verdadeiro, e com `=` os sinais **sem** cobrança (a R-02 e a R-06) escapavam à guarda |

#### O `SECURITY DEFINER` dá privilégio e **não** dá isolamento, e isso mediu-se a doer

A `0032` põe `FORCE ROW LEVEL SECURITY` nas quatro tabelas e escreve a razão:
«o `FORCE` é o que faz as quatro funções `SECURITY DEFINER` **não** contornarem
o isolamento: elas correm como o `kamba_migrator`, que é `NOBYPASSRLS`, e o
`FORCE` vincula também o dono da tabela. O `app.tenant_id` de quem chamou
continua a ser o que a política avalia — dão privilégio e não dão isolamento».

Eu li essa frase e não lhe tirei a consequência. A primeira corrida do *gate* 8
com a porta instalada deu **nove erros com uma causa só**:

```text
42501: new row violates row-level security policy for table "fraud_signals"
  PL/pgSQL function registar_sinal_de_anomalia(…) line 69
```

**Lido como obstáculo, era a barreira a funcionar.** Não se contornou de dentro
da função — um `set_config` no corpo dela punha a porta a furar o que a `0032`
desenhou. O contexto define-se em quem chama, e o `escritaSobre` do
`../services/com/src/payments/anomalias.ts` fá-lo por tenant, que é o que o
motor já fazia para **ler**. E a dificuldade virou duas propriedades com ensaio:
`test_a_porta_nao_escreve_um_sinal_para_outro_tenant` (contexto de A, sinal para
B, `42501` da **política**, e nem o `BYPASSRLS` do `kamba_batch` salva porque a
função corre como o dono) e
`test_sem_contexto_de_tenant_a_porta_nao_escreve` (falha fechada). Do lado do
TypeScript há um `SinalDeOutroTenant` que recusa **antes** da base, para dar a
razão em vez do `SQLSTATE`.

#### A revisão adversarial: catorze achados, e três derrubaram caixas marcadas

Uma revisão, lançada assim que o *diff* existiu. **Não contestei nenhum
achado**, e verifiquei dois por execução antes de mexer — os dois saíram
exactamente como ela os mediu. A tabela está por gravidade, com o que mudou.

| # | O achado | O que mudou, e o ensaio que o prende |
|---|---|---|
| 1 | **Bloqueava.** Os sinais da R-08 saíam **fora** da guarda de PII: o laço do `semPii` vivia dentro do `avaliar`, que corre a R-01 até à R-07, e os da reconciliação saem por outra função. E levavam a `referencia` que o dono escreveu no CSV dentro do `provider_event_id` — isto é, era a via por onde um telefone entrava num `fraud_signals`. Medido: `semPii` sobre o sinal que este ramo emitia devolve «o valor de `provider_event_id` tem forma de telefone» | O `_exigirSemPii` passou a correr nas **duas** saídas, e o `provider_event_id` leva um **digest** da chave `(conta, referência)` em vez do texto. `A1 — os sinais da R-08 passam pela guarda de PII` |
| 2 | A reconciliação indexava por referência **sozinha**, e a `0029` escreve que o par único é `(account_id, referencia)` «**com** a conta, porque uma referência Multicaixa é Entidade + Referência». Duas contas com `REF001`: o `Map` guardava a última, e uma linha que batia **exactamente** com a primeira produzia um ajuste falso de 200 000 atribuído ao tenant da segunda | A chave passou a `(conta, referência)`, e uma linha que case mais do que uma cobrança é **ambígua**: vai para ops em vez de ser atribuída ao palpite. `A2` e `A2b` |
| 3 | A mesma referência duas vezes no **mesmo** CSV dava dois ajustes com o mesmo `provider_event_id` e montantes diferentes — escritos os dois num *ledger* que não se corrige. Na passagem seguinte o `jaAjustados` calava os dois, pelo que «um CSV repetido não duplica» era verdadeiro **por acidente** depois de a primeira corrida já ter duplicado | Desduplica dentro do lote e não só contra o *ledger*. `A3` |
| 4 | A R-03, a R-04 e a R-05 **ignoravam a janela** declarada, e a R-03 e a R-04 ignoravam o limiar — duas delas nem recebiam a `Configuracao`. O critério 1 diz «limiar **configurável**» e a caixa estava marcada; o ensaio que a prendia afirmava `typeof === "number"`, isto é, media **presença no mapa** e não efeito | As cinco regras com janela aplicam-na, e a `CobrancaObservada` ganhou o `criadoEm` que a R-05 e a R-07 não tinham onde medir. `A4` e `A4b` |
| 5 | O `respeitarAccao` endurecia a decisão e preservava o resto: um `retem` saía com `regra: "M-5"`, e o M-5 é a dupla verificação que **nunca** retém. Pior: um `exigir_dupla` sobre uma confirmação já em `fase: "segunda_aprovacao"` voltava a pedir a segunda assinatura **que já tinha sido dada** — a cobrança nunca confirmava enquanto o sinal estivesse na janela. Um impasse num caminho de dinheiro | O `_endurecer` passou a ler a `fase`, e a `regra`/`motivo` passam a ser os da anomalia. O `bloquear_contacto` deixou de produzir um `retem` anónimo. `A5`, `A5b`, `A5c` |
| 6 | A R-06 **nunca** dispara com exactamente dois contactos activos, e a nota dizia que dispara. É álgebra: com `a <= x`, disparar exige `x(2 − k) > ka`, impossível para `k >= 2` por grande que seja o desvio — `[1, 1000]` dá mediana 500,5 e corte 1501,5 | A nota e o `PLANO_DE_CALIBRACAO` passaram a dizer o piso real: **três** contactos activos. `A6` |
| 7 | O `_ordenar` não desempatava a R-02, e a saída seguia a ordem da **entrada**. A R-02 é a única regra cujo sinal tem `chargeId` **e** `contactId` nulos — conta por conta, e a conta vive no `detalhe` —, pelo que os três termos davam chave idêntica a todos os sinais dela. O ensaio do determinismo não o via porque usava **uma** conta só: verde pela razão errada, no ensaio que este bloco nomeia como «o que importa» | Quarto termo no `_ordenar`, sobre o `detalhe` serializado com as chaves ordenadas — ordem **total** e não um campo escolhido à mão. `A7` |
| 8 | Quatro buracos no `semPii`, três alcançáveis pelo tipo que ele guarda: o `typeof valor !== "string") continue` saltava os `number` (e um móvel angolano são nove dígitos), o padrão exigia `9` à cabeça e não apanhava um fixo de Luanda, o mesmo `continue` saltava objectos, e a lista de chaves não tinha `observacao`, `nota`, `descricao` nem `comentario` | Os quatro fechados. **E alargar o padrão colidiu de imediato com os UUID**: um `account_id` sem os traços é um corrido de trinta e dois dígitos, e nove dígitos *dentro* de trinta e dois casavam — a guarda passou a recusar todo o sinal que leve uma conta. Emendou-se o padrão (dois `lookaround` mais isenção para a forma de UUID) e não o ensaio. `A8` |
| 9 | **Nenhum processo corre o motor**, e a prosa afirmava «o motor corre em lote». E o `_cobranca` lia `c.referencia` no SQL e **descartava-a** no mapeamento, pelo que o `referenciaPorCobranca` da reconciliação não tinha produtor nenhum | A `referencia` e o `criado_at` passaram a ser mapeados, e a escrita ficou ligada (`SQL_REGISTAR_SINAL` + `escritaSobre`). **O condutor do *job* continua a não existir**, e está declarado abaixo com credor em vez de afirmado |
| 10 | O `contar` levantava no meio do laço do motor: uma falha de **observabilidade** matava a **detecção**, invertendo a ordem que o `detectarAnomalias` foi escrito para proteger | Guardado, com o `ALERTA_DE_CONTAGEM` próprio. `A10` |
| 11 | O canário do contador lia um valor **absoluto** de um *singleton*, e tinha uma asserção vazia (`antes.total(regra) === 0` sobre uma instância nova, que devolve sempre 0) | Mede o **delta**. `LIGAÇÃO — a corrida conta cada sinal` |
| 12 | Uma referência com `:` partia o `provider_event_id`, que era concatenação por `:` com o campo do meio livre. `PLAUSÍVEL`: a ambiguidade estava confirmada, a colisão não | Fechado pelo mesmo digest do achado 1: o id já não leva texto livre |
| 13 | Uma cobrança `paga` de método `referencia` **sem** referência era invisível — nem ajuste, nem caso para ops, contra a letra do critério 7 | Motivo `paga_sem_referencia`, só para o método que a devia ter. `A13` |
| 14 | Dois números desta secção não batiam com a suite (por **defeito**: a secção prometia menos do que entregava) | Corrigidos na célula do critério 1 |

**O que ela levantou e matou**, e fica registado para não voltar na auditoria
seguinte: que houvesse outro caminho de escrita em `fraud_signals` (laço da
`0032`, zero `GRANT` nas `0033`–`0036`, zero `INSTEAD OF` em `db/`, a
`manual_confirmar` como único escritor e constrangida às duas regras do M-3, e a
matriz de `test_privilegios.py` a dar `set()` aos sete papéis de execução — só o
`kamba_migrator` escreve, por ser dono); que o `respeitarAccao` afrouxasse
algum veredicto (varrimento das 20 combinações: nenhuma baixa a decisão, e
`rejeita` devolve-se por identidade); que o digest de 16 hexadecimais colidisse
(64 bits, aniversário a ~2³² lotes — a colisão real era de **chave**); e que os
três canários de ligação não morressem (corridos: cada um mata **só** o ensaio
que o nomeia, e as funções ficam verdes).

#### Os três canários da ligação, medidos nas duas direcções

É a lição que esta casa paga mais vezes — uma função correcta ligada ao sítio
errado passa todos os ensaios dela —, e por isso não se afirma: mediu-se,
desfazendo cada ligação e correndo as suites outra vez.

| Ligação desfeita | O que morre | O que continua verde |
|---|---|---|
| `SINAIS.exposicao()` fora do `criarApp` | `LIGAÇÃO — o /metrics serve a contagem de sinais` | as outras 19 de `payments.anomalias.test.ts`, incluindo o `exposicao` da própria classe |
| `contar:` fora do `correrMotorDeAnomalias` | `LIGAÇÃO — a corrida conta cada sinal no contador deste serviço` | as 115 de `pagamentos.anomalias.test.ts`, o `detectarAnomalias` incluído |
| `respeitarAccao` fora do `decidirConfirmacao` | `LIGACAO — a auto-compra retem a confirmacao pelo caminho inteiro` | o `avaliar`, o `avaliarConfirmacao` e o `respeitarAccao`, os três |

E no lado da base, **as duas primeiras das oito mutações mutam a ligação e não o
predicado**: o `EXECUTE` a passar para a aplicação e o `REVOKE` de `PUBLIC` a
desaparecer deixam o corpo intacto e as três barreiras a morder — o que muda é
*quem* pode chamar.

| # | Critério | Estado | Evidência |
|---|---|---|---|
| 1 | Existem as regras R-01 a R-08 como dados versionados com limiar configurável; cada uma tem um caso sintético que a dispara e um que não dispara | **satisfeito** | O `REGRAS` de [`../packages/core-ts/src/pagamentos/anomalias.ts`](../packages/core-ts/src/pagamentos/anomalias.ts), com o `LIMIARES_PROPOSTOS`/`JANELAS_PROPOSTAS` **separados** dele — a separação é o que torna o limiar um dado: quem calibra substitui o mapa e não mexe na tabela. **E «configurável» passou a ser medido e não afirmado:** o achado 4 mostrou que três das oito ignoravam a janela ou o limiar que o mapa lhes dava, e o ensaio que supostamente a prendia media `typeof === "number"` — presença no mapa, não efeito. Agora o `A4` e o `A4b` passam uma configuração apertada e exigem lista vazia, com a sonda positiva ao lado. **O par positivo-negativo é por regra:** R-01 tem 1 disparo e 4 não-disparos, R-02 tem 1 e 3, R-03 1 e 1, R-04 1 e 1, R-05 2 e 3, R-06 1 e 4, **R-07 1 e 4**, **R-08 3 e 3** (os dois últimos corrigidos pelo achado 14: a secção dizia 3 e 2). Quatro ensaios de estrutura prendem o inventário: as oito existem sem buracos, cada uma tem limiar **e** janela **e** plano de calibração, cada `accao` está no domínio fechado do `fraud_signals_accao_ck`, e os nomes são distintos. Uma suite que só medisse disparos ficava verde sobre um motor que dispara sempre — que num motor de fraude é pior do que um que não dispara nunca, porque ensina ops a ignorar sinais |
| 2 | 3 `pagamento_divergente` na mesma conta em 1 h criam `fraud_signals` de severidade ≥ 3 e alertam ops; HMAC inválido acima de N/hora por conta alerta (F-05) | **satisfeito** | **As três metades, e a terceira é a que a primeira versão deste ramo não tinha.** (a) A R-01 dispara com três divergências na mesma conta dentro da hora e **não** com duas, nem com três fora da hora, nem com três repartidas por duas contas; a severidade é **3**, que é o que o critério escreve à letra. O sinal é **um por conta e não um por evento** — três divergências numa hora são *uma* anomalia. A R-02 dispara às dez recusas de `payment_inbox` em `hmac_invalido` e não às nove, e **não se escreve sinal sem tenant**: a `payment_inbox` da `0029` não tem `tenant_id` (um callback forjado chega antes de se saber de quem é), pelo que o tenant deriva da conta pelas cobranças dela. (b) O alerta é o `pay_fraude_sinal_severo`, medido nos **dois** sentidos: um sinal severo alerta, e um de severidade 2 (a R-07) **não** alerta — o par que prende o alerta a «há sinais severos» em vez de «há sinais». (c) **A linha fica na base**, pela `platform.registar_sinal_de_anomalia`: 249 ensaios do *gate* 8 em verde, com o privilégio medido nas duas direcções, a lista fechada de regras confrontada contra o `pg_get_functiondef` da função **instalada**, e a RLS a recusar um sinal de outro tenant. Do lado do TypeScript, o `LIGAÇÃO — a corrida persiste os sinais pela porta, e não por INSERT` afirma os oito parâmetros e o contexto do tenant, com o duplo a recusar-se a responder a um `INSERT` |
| 3 | `pagamento_orfao` cria sinal imediato e alerta; a métrica «órfãos abertos > 24 h» é 0 no teste de 7 dias simulados e dispara alerta se > 0 | **vazia**, `parcial` | **O sinal e o alerta estão inteiros; a métrica e o teste de 7 dias não.** O que está: um órfão basta, a idade em horas vai no `detalhe` e **arredonda para baixo** — «aberto há 23,9 h» não é «aberto há 24 h» —, o `orfaosAbertos` do relatório conta-os, o `pay_fraude_orfao_aberto` dispara com um órfão de 30 h e **não** com um de 2 h, e a linha fica na base. **E ligar a janela pôs a nu um valor errado meu:** a R-03 tinha janela de 24 h, e o critério manda alertar sobre órfãos **com mais de 24 h** — a janela excluía exactamente o caso que importa. Passou a 720 h, com a razão escrita, e a de-duplicação ficou onde pertence: na guarda de janela da porta, não no motor. **O que falta:** o `fraud_signals_total` **conta sinais e não mede idades**, pelo que «órfãos abertos > 24 h» não é uma série — é um *gauge* que um processo tem de publicar, e o motor corre em lote sem `/metrics` próprio. Sem série, simular sete dias para ler um número que o Prometheus não vê media o motor, que já está medido. A regra fica em [`../ops/metricas/catalogo.yaml`](../ops/metricas/catalogo.yaml), em `regras_por_escrever`. Credor: **KAM-080** |
| 4 | Um `pagamento_duplicado` cria `refund_cases` e sinal; o 2.º pagamento nunca confirma a encomenda (G6) | **satisfeito** (desde o KAM-197) | **Fechado pelo KAM-197**, que era o credor: o PAY abre a `refund_cases` ao consumir o `order.refund_requested` (porta `abrir_caso_de_reembolso`, papel `kamba_pay`, revisão `0051`), o `pagamento_duplicado` passa a chegar ao COM pela `payment_outbox_map`, e a R-04 passa a dizer **qual** caso no `detalhe` (`refund_case` com o `id`, ou `por_abrir` enquanto o consumo não o abriu) — com os ensaios nomeados na verificação daquele bloco. O 2.º pagamento continua a não confirmar a encomenda: no COM é o ramo `duplicado`, que não transita. **O texto que se segue é o registo do estado anterior, e fica como estava:** duas das três metades estavam satisfeitas, e a terceira não era deste ticket. O sinal calcula-se (um duplicado basta, severidade 4) e **fica na base**; o `detalhe` **diz que o caso de reembolso está por abrir** em vez de o supor (`refund_case: "por_abrir"`, com ensaio próprio) — um sinal que não o dissesse fazia parecer a ops que o caso existe. **O `refund_cases` não se abre aqui, e é decisão e não omissão:** tem o mesmo regime da `fraud_signals` (escreve-o só a `manual_reverter`), e abri-lo é uma decisão sobre o **fluxo de reembolso** — quem o fecha, com que prova — e não sobre detecção: um caso aberto por um lote, sem reversão no *ledger*, é um caso que ninguém sabe fechar. **A decisão chegou a 2026-11-12** (fundador, opção b): o PAY abre o caso ao consumir `order.refund_requested`, com o papel dele e um só dono da tabela. **O G6 já é imposto, e a montante deste motor:** um `payment.*` sobre uma encomenda em estado terminal vai à DLQ com `erro='estado_incompativel'` à primeira tentativa, pelo `processar` do KAM-055, e a `payment_charges_activa_uq` da `0029` impede duas cobranças a correr sobre a mesma encomenda. Este motor **não** repete essa decisão: repeti-la era tê-la em dois sítios, e o que falhasse primeiro decidia. Credor **KAM-197** |
| 5 | Auto-compra: `payer_hmac` ou `contacts.phone_hmac` coincidente com o do dono ou de funcionários cria sinal com acção `reter_confirmacao`; o `ManualProvider` respeita a acção | **vazia**, `parcial` | **O sinal, a acção e a retenção no adaptador estão medidos; a retenção *efectiva* em produção não.** A R-05 dispara pelas **duas** vias e isso não é redundância: o `payer_hmac` cobre o Express (a `0029` escreve a coluna «HMAC do msisdn Express do pagador, anti-auto-compra, §9») e o `contacts.phone_hmac` cobre o caminho **manual**, onde não houve Express. Compara-se HMAC com HMAC e **nunca um `contact_id`**: um dono que pague com o telefone dele a uma cobrança cujo cliente é outro contacto passava por qualquer comparação de identificadores. Dois HMAC nulos **não** são a mesma pessoa. A acção é `reter_confirmacao`, e o `ManualProvider` respeita-a pelo `decidirConfirmacao`, que é **composição e não cirurgia**: o `avaliarConfirmacao` do KAM-054 fica byte a byte como estava, porque um campo novo na `EntradaDaConfirmacao` punha o oráculo em TypeScript a divergir da `platform.manual_confirmar` — o defeito que aquele ticket passou três revisões a fechar. **A propriedade que faz disto uma barreira: uma rejeição continua uma rejeição.** Se um `reter_confirmacao` tornasse o `valor_nao_bate` num `retem`, um atacante que recebesse «retido para análise» em vez de «o valor não bate» aprendia que acertou no valor — e é a razão escrita no `manual.ts`. Medido nas 20 combinações pela revisão adversarial: nenhuma baixa a decisão. **O que falta, e é uma decisão e não trabalho:** a retenção que vale em produção é da `platform.manual_confirmar`, que **não lê** `fraud_signals` — fazê-la ler é editar a função do KAM-054, isto é, mexer na barreira de outro ticket. Credor: **o fundador** |
| 6 | Confirmações manuais por semana acima de k vezes a mediana do tenant criam sinal `exigir_dupla` para as seguintes | **vazia**, `parcial` | **A pergunta que o critério deixa em aberto é «mediana de que população».** A mediana das **semanas** do tenant transforma um tenant que cresce numa anomalia permanente, porque a semana corrente é sempre acima da mediana histórica. A população que o `../docs/tecnica/08` §4.6 nomeia é o **contacto**, que é a mesma leitura que a `manual_janela` do KAM-054 já tomou por escrito: «o risco é um comprador a juntar confirmações, não um dono a confirmar as vendas dele». **Quatro propriedades com ensaio, e três são fronteiras:** o limite é **estrito** (três contra uma mediana de 1 e k=3 **não** dispara); só a `decisao = 'confirma'` conta (nove `retem` do mesmo contacto não disparam); fora da semana não conta; e a mediana de um número par é a **média dos dois do meio**, com ensaio que só discrimina com k=1, onde as duas fórmulas se separam. **E o achado 6 corrigiu uma afirmação falsa desta casa:** a regra precisa de **três ou mais** contactos activos — com dois, `x(2−k) > ka` é impossível para qualquer `k >= 2`, por grande que seja o desvio. A nota dizia o contrário. O «para as seguintes» é o `respeitarAccao`, que endurece um `confirma` em `exige_segunda`, **não afrouxa** um `retem` do M-3 e **não** volta a pedir a segunda que já foi dada. **O que falta é o mesmo do critério 5:** o lado da base. Credor: **o fundador** |
| 7 | O CSV de extracto é comparado com as cobranças `paga`; cada diferença gera `ajuste_reconciliacao` compensatório (nunca `UPDATE`) e um caso para ops; um CSV repetido não duplica ajustes | **vazia**, `parcial` | **Três das quatro metades estão medidas, e a quarta esbarra numa coluna `NOT NULL`.** As **quatro** diferenças, e nenhuma é simétrica da outra: `sem_cobranca_paga`, `valor_diferente`, `paga_sem_extracto` e `paga_sem_referencia` (esta entrou pelo achado 13). O «nunca `UPDATE`» é **estrutural e não prometido**: as seis cadeias de leitura são varridas por um ensaio que recusa qualquer verbo de escrita e exige `SELECT` no início de cada uma, e a **única** cadeia de escrita tem o seu próprio varrimento, que exige que ela vá pela função `SECURITY DEFINER` e não por `INSERT` — se alguém acrescentar uma escrita, o ensaio morre antes de o PR abrir. O «um CSV repetido não duplica» está medido ponta a ponta, **e o achado 3 mostrou que estava verdadeiro por acidente**: duas linhas iguais no *mesmo* lote davam dois ajustes com o mesmo id e montantes diferentes, e na passagem seguinte o `jaAjustados` calava os dois. Desduplica agora dentro do lote. **A idempotência é do motor e não da base, o que foi medido:** o índice único de `provider_event_id` da `0029` é **parcial** e só cobre o `pagamento_recebido` — dívida **203**. O `lerExtracto` recusa em vez de saltar e recusa um valor com vírgula decimal em vez de o truncar. O digest do lote deriva do **conteúdo normalizado** e não dos bytes. **O que falta, e as duas faltas são diferentes:** escrever o `ajuste_reconciliacao` no *ledger* é possível (o `kamba_app` tem `EXECUTE` na `append_payment_event`) mas **não para a linha órfã** — a `payment_events.charge_id` é `NOT NULL`, pelo que uma linha de extracto que não casa cobrança nenhuma **só** pode ser o «caso para ops» do critério; e **não há tabela de casos de ops** nesta árvore. Credor: **o fundador**. **Actualizado a 2026-12-24 (KAM-404):** o dono carrega o extracto no painel, um CSV repetido não duplica entradas, e a linha que não casa com encomenda nenhuma já tem onde ficar: a `platform.bank_entries`, numa lista que **o dono** associa à mão, e não um caso para ops. Continua por fazer o `ajuste_reconciliacao` no *ledger*, e por isso a caixa fica vazia |
| 8 | Os sinais não contêm telefone nem texto: só `contact_id`, `charge_id`, regra e severidade; o `detalhe` passa o *lint* de PII | **satisfeito** | **A caixa estava marcada e o achado 1 derrubou-a; está marcada outra vez por razão diferente.** O defeito era de **cobertura da guarda** e não da guarda: o laço vivia dentro do `avaliar` e os sinais da R-08 saíam por outra função, com a `referencia` do CSV dentro do `provider_event_id`. O `_exigirSemPii` corre agora nas **duas** saídas, e o id leva um digest da chave em vez do texto. **Duas guardas que correm as duas, e a razão de serem duas é a mensagem de erro.** Por **nome**: dezanove chaves, e recusa quem as **contenha** (`telefone_do_pagador`, `texto_da_mensagem`) — as cinco últimas entraram pelo achado 8, porque a lista tinha `texto` e `mensagem` e não tinha os nomes que alguém usa de facto (`observacao`, `nota`, `descricao`, `comentario`, `razao`). Por **forma**: um valor com forma de telefone é recusado mesmo numa chave inocente, **a qualquer tipo** (o `typeof !== "string") continue` saltava os `number`, e um móvel são nove dígitos) e **a qualquer profundidade**. O padrão aceita móvel **e** fixo, e isso custou um falso positivo imediato que se corrigiu no padrão e não no ensaio: nove dígitos *dentro* de um UUID sem traços casavam, e a guarda passou a recusar todo o sinal que leve uma conta. O `contact_id` **passa**, que é o que o critério escreve à letra. O motor **levanta** em vez de filtrar: filtrar era uma regra a deixar de disparar sem ninguém saber. **E a guarda da base é a terceira**, dentro da porta, com `jsonb_path_query($.**)`: o `semPii` é o oráculo, e a recusa que vale é a da função |
| 9 | Reproduzir 10 000 eventos sintéticos corre o motor em < 60 s e produz sinais idênticos em duas execuções | **satisfeito** | **Também esta caiu pelo achado 7 e volta por razão diferente.** 10 000 `pagamento_divergente` repartidos por **cem** contas — cem de propósito, porque com uma só a R-01 agregava num sinal e o ensaio media o laço em vez da agregação. Produz **100** sinais, `deepEqual` entre duas execuções, e o ficheiro inteiro (115 ensaios) corre em menos de 2 s, com o limite de 60 s afirmado no próprio ensaio. (A revisão mediu também o caso que este ramo não corria: 10 000 órfãos **com** 10 000 cobranças, onde o `_contactoDa` é linear por sinal — **4 512 ms**, com folga de 13× nos 60 s.) **E o determinismo tem um segundo ensaio, que é o que importa:** a ordem das linhas da fotografia não muda a saída. **Era verde pela razão errada:** usava 12 recusas **todas da mesma conta**, pelo que só existia um sinal da R-02 e o empate nunca aparecia — e a R-02 é a única regra cujo sinal tem `chargeId` e `contactId` nulos, isto é, a única onde o empate existe. O `_ordenar` ganhou um quarto termo sobre o `detalhe` serializado (ordem **total**, não um campo à mão) e o `A7` mede duas contas trocadas na entrada |

#### Definition of Done

| # | Caixa | Estado | Evidência |
|---|---|---|---|
| 1 | Todos os Critérios de Aceitação satisfeitos e demonstráveis | **vazia** | Quatro de nove. Os cinco que faltam dividem-se em três causas, e nenhuma é «por escrever»: o **4** e o **7** pedem decisões sobre fluxos de outros tickets (abrir o `refund_cases` sem reversão no *ledger*; uma tabela de casos de ops que não existe); o **5** e o **6** pedem que a `platform.manual_confirmar` leia `fraud_signals`, isto é, editar a barreira do KAM-054; e o **3** pede uma série de idade que o `fraud_signals_total` não é. **Mais uma falta que atravessa tudo e que o achado 9 nomeou:** nenhum processo corre o motor. As quatro camadas estão medidas — o motor, a porta, o contador servido e a raiz de composição — e falta o **condutor**: um `job` que chame o `correrMotorDeAnomalias` por tenant, com ligação real e cadência. É trabalho de implantação (um processo no `compose`, uma entrada no `package.json`, a cadência) e não de detecção, e enquanto não existir as oito séries do `/metrics` ficam a zero por falta de **produtor** e não de alcance. Credor: **o fundador**, ou um ticket de implantação |
| 2 | Pagamento só por evento autenticado: o motor nunca escreve `paga`; só sinais e eventos compensatórios | **satisfeito** | **Estrutural e não disciplina.** As seis cadeias de leitura são varridas por um ensaio que recusa `INSERT`/`UPDATE`/`DELETE`/`TRUNCATE`/`MERGE` e exige `SELECT` no início de cada uma; a **única** cadeia de escrita tem varrimento próprio que exige a chamada à função e recusa `INSERT`. As portas que este módulo declara não têm operação de escrita sobre cobranças, e a única escrita que ele propõe é um `ajuste_reconciliacao` — um evento compensatório do próprio *ledger*, que soma e nunca corrige |
| 3 | Privacidade: sinais por `contact_id`; sem telefone nem texto em `detalhe`, *logs* ou eventos | **satisfeito** | O critério 8, **em três camadas e não numa**: o `semPii` do motor (oráculo), a recusa da porta com `jsonb_path_query($.**)` (a que vale), e o `detalhe` dos quatro alertas, que leva contagens, nomes de regra e `account_id` e nada mais. O encaminhamento do alerta para o `logger` fica a cargo de quem chama, de propósito, porque o `log` da biblioteca tem *allowlist* de campos (`../docs/tecnica/08` §7.3) e passar-lhe o detalhe era contorná-la. O `log_policy` dá **0 achados** em 275 ficheiros TS e 132 Python — e deu **1** antes de a porta de persistência deixar de se chamar `registar`, que é o nome da porta sem tipos do *logger* |
| 4 | Observabilidade: `fraud_signals_total{regra}`, painel de órfãos e de retenções | **vazia**, `parcial` | **A métrica está entregue, exposta, no catálogo e agora alimentada; os dois painéis não se desenharam.** O `fraud_signals_total{regra}` vive no `services/com/src/payments/metricas.ts` — **no módulo que já existia e não num novo**, e a escolha mediu-se: o inventário de módulos do `obs_lint` é um conjunto nomeado, e um módulo novo custava essa lista fechada mais duas superfícies de prosa, uma delas num epic com PR aberto ao lado. Medido antes e depois, na árvore da integração: **23 módulos** nas duas pontas, 128 → **129** nomes. (Antes de integrar eram 22 e 124 → 125: o KAM-079 fundiu pelo meio e trouxe um módulo e quatro nomes, o que é a razão de a contagem se medir na ponta que vai fundir.) A etiqueta `regra` tem **domínio fechado** de oito valores, e é admissível por isso: o `OBS-I` recusa identificadores, não dimensões pequenas. Uma regra desconhecida **levanta** em vez de abrir a cardinalidade — e o achado 10 mostrou que esse levantamento matava a corrida **antes** dos alertas, pelo que passou a ser guardado com alerta próprio. As oito séries saem a **zero** antes do primeiro sinal. O `obs_lint` dá 0 achados com 29 métricas e 9 etiquetas, e o canário continua a morder nas 16 negativas. **Os painéis ficam por desenhar** pela regra que o `ops/paineis/pagamentos.json` já escrevia: um gráfico a zero sobre uma série que ninguém raspa *parece* dizer «não há órfãos» quando o que diz é «ninguém está a contar» — e hoje há **duas** razões para o zero, o alvo da 3013 e o condutor do *job* que não existe. Credor: **KAM-080** |
| 5 | Isolamento: RLS em `fraud_signals`; caso na suite cruzada | **satisfeito** | As duas metades existem desde o KAM-054 (a RLS e os privilégios em `../db/tests/test_privilegios.py`; o caso cruzado em `../db/tests_isolamento/`, com a receita de semente e a linha `("platform", "fraud_signals", "tenant_id")` do X-05). **E este ticket acrescenta-lhes duas propriedades que não existiam, porque a porta nova as exigia:** no contexto de A, pedir um sinal para B leva `42501` da **política** — e nem o `BYPASSRLS` do `kamba_batch` salva, porque a função corre como o dono —, e sem contexto nenhum a porta falha fechada. As duas descobriram-se a doer (nove erros do *gate* 8 numa primeira corrida), e são a prova, nesta função, da frase que a `0032` escreveu: «dão privilégio e não dão isolamento» |
| 6 | Limiares registados como propostas a calibrar, com plano de revisão no Piloto | **satisfeito** | As **duas** metades: o `LIMIARES_PROPOSTOS` e o `JANELAS_PROPOSTAS` são mapas **separados** das regras, e o `PLANO_DE_CALIBRACAO` diz, **por regra**, com que dado se calibra. Um limiar marcado «proposta» sem dizer *como* se calibra é uma proposta que ninguém vai calibrar, e o ensaio `cada regra tem limiar, janela e plano de calibracao` prende as três superfícies. Três das oito dizem «não se calibra» com a razão (um órfão é sempre um órfão, um duplicado é sempre um duplicado, a coincidência de HMAC é binária), que é informação e não omissão. **E o plano da R-06 passou a dizer o piso estrutural** que o achado 6 mediu: três contactos activos, que é limite do desenho e não calibração |

#### Alterações fora dos critérios, declaradas

1. **A revisão que cria a porta de escrita.** Não está nos critérios — eles supõem a tabela escrevível — e é o que os torna mensuráveis. Sem tabela nova e sem coluna nova: uma função `SECURITY DEFINER`, o seu `REVOKE`/`GRANT`, e um índice. A sétima entrada do `ci/secdef_allowlist.yaml` é propagação obrigatória: o X-05 do *gate* 6 é fechado **nos dois sentidos** — «é `SECURITY DEFINER` e não está na lista» **e** «está na lista e não existe».
2. **O `ops/paineis/pagamentos.json` muda de texto.** A afirmação que lá estava — «nenhuma métrica de pagamentos está exposta» — já era imprecisa antes deste ticket. Não se acrescentou consulta nenhuma, e o `obs_lint` continua a contar **22 consultas em 5 painéis**.
3. **O `ops/metricas/catalogo.yaml` ganha a métrica e duas entradas em `regras_por_escrever`.** As regras entram ali e **não** em `infra/compose/prometheus/regras/`, pela razão que aquele ficheiro escreve: um alerta sobre uma série que nenhum colector raspa nunca dispara, e um alerta que nunca dispara *parece cobertura*.
4. **O `services/com/src/payments/metricas.ts` passa a importar de `@kamba/core-ts/pagamentos`.** O `REGRAS_CONHECIDAS` **deriva** do `REGRAS` do motor em vez de ser uma segunda lista literal.
5. **Não se tocou no `./efeito.ts`.** É declarado porque a tentação era real: o efeito do KAM-055 é onde cada pagamento aterra e já detecta valor divergente. Mas os cinco contratos de `payment.*` **não têm `charge_id`** (dívida do KAM-055), pelo que o efeito não consegue produzir um sinal com chave de cobrança; e a divergência que ele vê já entra no *ledger* como `pagamento_divergente`, que é o que a R-01 lê. Ligar ali um segundo contador duplicava a contagem do mesmo facto.
6. **O `MINIMO_DE_BLOCOS_MEDIDOS` do `tools/lint_bloco/lint.py` sobe de 44 para 45, e este número mediu-se TRÊS vezes com três resultados.** É o melhor retrato que este epic tem da regra: **86** medidos na base de corte (com o piso em 42, pelo que esta secção pedia 43 — e foi escrita); **89** com a `publico/main` em `77a579bd` dentro, onde o piso da `main` já era 44 e o 44 servia, pelo que a emenda se **reverteu**; e **90** com a `5941a11f`, depois de o KAM-184 fundir e trazer o 90.º bloco, onde `90 // 2` são 45 e a emenda se paga. A mesma secção não pagou e pagou, sem uma linha dela mudar. **Logo a dívida não é do ticket: é da ordem de fusão**, e é por isso que a nota daquele ficheiro manda ler a conta da árvore que vai fundir e não da que se cortou. O literal da `mutacao.py` acompanhou (quarta vez em quatro epics), e nenhum portão compara os dois — quem o apanha é o `--aplicaveis`. Zero achados neste epic nas três medições.
7. **Oito mutações novas em `db/mutacoes.py`**, e as duas primeiras mutam a **ligação**. Medido: 987 mutações conferidas, 0 não aplicáveis.

#### O formato do extracto é **nosso**, e isso é uma afirmação com estado

**NÃO VERIFICADO.** Nenhum anexo de evidência deste conjunto fixa o formato de
extracto de um banco angolano, e o `../docs/tecnica/evidencia/E2_Pagamentos_Angola.md`
não responde à pergunta. Logo as três colunas que o `lerExtracto` aceita
(`referencia;valor_minor;data`) são uma **proposta** — um ficheiro que o dono
preenche, não um CSV que um banco exporta —, e a ingestão de um formato real é
trabalho de quem tiver o extracto à mão. O bloco já o diz do lado da API («API do
banco é Clusters e NÃO VERIFICADA»); fica dito também do lado do ficheiro.

É a mesma disciplina que decidiu o desenho inteiro deste ticket: o `E2`
classifica o comportamento da ProxyPay como **NÃO VERIFICADO** (a *sandbox* na
linha 28, os preços na 58, as duas porque o portal só mostra ecrã de *login*),
pelo que **nenhuma** das oito regras depende de resposta de facilitador. Todas
derivam do que é interno e verificável: a `payment_events`, a `payment_charges`,
a `manual_confirmations`, a `payment_inbox` e o `contacts.phone_hmac`. Que as
oito cabiam todas nessa fronteira é medição e não sorte — o §9 do
`../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` foi escrito sobre o
*ledger* de propósito.

#### O que a R-07 não faz, e porquê

Os *Detalhes Técnicos* escrevem «R-07 *no-show* de COD → exigir sinal por
referência», e **«exigir sinal por referência» não está no domínio das acções**:
o `fraud_signals_accao_ck` da `0032` fecha-o em `registar`, `reter_confirmacao`,
`exigir_dupla`, `bloquear_contacto` e `suspender_manual`, e um sexto valor é uma
alteração de `CHECK`. Logo a regra **registra**, e a recomendação viaja no
`detalhe` com o credor: a «Fronteira com KAM-097» do próprio bloco escreve que
«este ticket produz sinais de pagamento; o consumo para sanções e reviews
retidos é de KAM-097/REP». Escolher `bloquear_contacto` aqui era implementar a
sanção de outro ticket com o nome errado, e deixar o `detalhe` a recomendar o
que nunca aconteceria.

#### A `fraud_signals` não tem coluna de estado, e «sinal aberto» não é expressável

Medido, e é uma lacuna real que fica escrita em vez de contornada: a tabela da
`0032` tem `id, tenant_id, contact_id, charge_id, regra, severidade, accao,
detalhe, criado_at` — **sem estado**. Ops não tem onde registar que fechou um
sinal, pelo que «os sinais abertos deste contacto» não se consegue consultar.

O `accaoEmVigor` e o `decidirConfirmacao` recebem, por isso, os sinais da
**janela** e não os «abertos», e as *docstrings* deles dizem-no — a primeira
versão dizia «que ainda não foram fechados por ops», que era uma afirmação sobre
uma coluna que não existe. Acrescentar a coluna é uma decisão sobre o ciclo de
vida de um sinal, não sobre a escrita dele, e não se toma aqui.

### Handoff para Claude Code

```text
És o executor do ticket KAM-060 da KAMBÁ. Lê specs/EPIC-05_Pagamentos_Billing.md (bloco KAM-060),
docs/tecnica/04 (§7.2, §8, §9) e docs/tecnica/08 §4.6.
Objectivo: motor determinístico de regras R-01..R-08 sobre o ledger e as confirmações manuais, tabela fraud_signals,
acções reter_confirmacao/exigir_dupla/bloquear_contacto/suspender_manual aplicadas por flags no ManualProvider,
alertas e reconciliação diária por extracto CSV (ajuste_reconciliacao compensatório).
- Limiares são PROPOSTAS a calibrar; regras como dados versionados.
- O motor nunca altera estado de pagamento nem escreve 'paga'; sem PII nos sinais.
Não expandas escopo: sanções e T&S (KAM-097), modelos estatísticos (Clusters).
Testes: unit por regra, integração com ManualProvider, cenários sintéticos, determinismo. PR com o template (§7).
```

---

## KAM-175 — Um `DELETE` sem linhas no *ledger* `payment_events` não é recusado: o *trigger* por instrução só cobre o `TRUNCATE`

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 0 |
| Tipo | fix |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-053 |
| Bloqueia | — |
| Responsável sugerido | Engenheiro de Pagamentos |
| Documentos de referência | `../db/migrations/versions/0029_ledger_de_pagamentos.py`, `../db/migrations/versions/0030_encomendas_e_estados.py` (a nota dos *triggers*), `../db/tests_pagamentos/test_porta.py`, `../db/tests_pagamentos/test_cadeia.py`, `../db/tests_pagamentos/test_downgrade.py`, `../db/tests_encomendas/test_isolamento.py`, `../docs/dividas-documentais.md` (dívidas 175 e 176), `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` §6.2, `../docs/tecnica/08_Seguranca_Conformidade.md` §6, ADR-013, ADR-015 |

### Contexto

**A barreira que torna o *ledger* `append-only` tem um caso que passa, e o caso
é o que não apaga nada.** A revisão `../db/migrations/versions/0029_ledger_de_pagamentos.py`
protege a `platform.payment_events` com dois *triggers* sobre a mesma função
`platform.deny_mutation()`, os dois `ENABLE ALWAYS`:

* `payment_events_imutavel` — `BEFORE UPDATE OR DELETE … FOR EACH ROW`;
* `payment_events_sem_truncate` — `BEFORE TRUNCATE … FOR EACH STATEMENT`.

Um *trigger* por linha **não dispara quando não há linha nenhuma**. Logo um
`DELETE FROM platform.payment_events WHERE <predicado que não casa>` não é
recusado por nenhum dos dois: devolve `DELETE 0` a quem o escreveu e passa.

**Medido, e não deduzido.** A 2026-11-03, contra um PostgreSQL **18.6** real
(`pgvector/pgvector:0.8.7-pg18`, a mesma imagem do `../infra/compose/docker-compose.dev.yml`),
com a forma da `0029` reproduzida numa tabela de ensaio:

| Instrução | Forma da `0029` | Forma da `0030` (KAM-044) | Forma que este ticket impõe |
|---|---|---|---|
| `DELETE` **com** linhas | recusado (`42501`) | recusado | recusado |
| `DELETE` **sem** linhas | **`DELETE 0`** | recusado | recusado |
| `UPDATE` **sem** linhas | **`UPDATE 0`** | **`UPDATE 0`** | recusado |
| `TRUNCATE` | recusado | recusado | recusado |

**São duas metades e a dívida 175 só nomeia uma.** A dívida descreve o `DELETE`;
a mesma medição mostra que o `UPDATE` sem linhas **também** passa, pela mesma
razão e sem nada de novo — um `UPDATE … WHERE <predicado que não casa>` devolve
`UPDATE 0`. E mostra mais: a forma que o KAM-044 escreveu para o
`platform.order_state_log` (`BEFORE TRUNCATE OR DELETE … FOR EACH STATEMENT`)
fechava o `DELETE` e **deixava o `UPDATE` aberto** — medido a **2026-11-03**,
antes da revisão `0031`, que o **KAM-176** entregou a 2026-11-04 e que fechou
essa metade. A frase fica no passado porque é um registo de medição, e ficava a
descrever a forma antiga em presente (achado 15 da revisão adversarial do
KAM-176). Fechar aqui só o `DELETE` seria
repetir um nível abaixo a omissão que este ticket existe para fechar, pelo que
as duas metades entram nos critérios.

**A consequência, que é o que torna isto um defeito e não arrumação.** Nenhuma
linha se perde: o que falha é a **propriedade**, não os dados. Quem audita a
tabela — e é o que o `../docs/tecnica/08_Seguranca_Conformidade.md` §6 e o
critério de saída deste epic mandam fazer — corre a instrução proibida e lê
`DELETE 0` sem erro, que é indistinguível de «a tabela aceita `DELETE` e não
havia nada para apagar». A afirmação «`UPDATE`, `DELETE` e `TRUNCATE` sobre
`payment_events` falham» passa a ter de ser lida com uma ressalva que não está
escrita em sítio nenhum, e um *ledger* de dinheiro é o pior sítio para uma
ressalva tácita.

**O que fecha, e a prova de que é o `FOR EACH STATEMENT` que fecha.** Um
`BEFORE … FOR EACH STATEMENT` corre **uma vez por instrução**, antes de haver
linhas, pelo que a recusa é a mesma para o caso que apaga e para o que não
apaga. Medido nas duas direcções: com os dois *triggers* ligados, o `DELETE`
sem linhas é recusado; desligado **só** o por instrução, o mesmo `DELETE`
devolve `DELETE 0`. É esse par que torna o critério 4 um canário e não uma
afirmação.

**Como apareceu.** Na revisão adversarial do KAM-044 (PR #112), que ao escrever
a barreira do `order_state_log` reparou que a tabela anterior tem a mesma
lacuna. A nota da revisão dizia que a lacuna «fica registada no PR deste», e a
revisão respondeu o que era preciso responder: **o corpo de um PR não é
versionado**, pelo que registar ali é não registar. Está na **dívida 175** de
`../docs/dividas-documentais.md` (linha de versões 1.90), e este ticket é o
credor dela.

**Três tabelas irmãs têm a mesma lacuna e não são deste ticket.** Medido no
mesmo varrimento das revisões: a `platform.audit_log` (`0006`, KAM-012), a
`platform.tool_audit` (`0021`, KAM-028) e a `dat.llm_call_log` (`0023`,
KAM-030) escrevem todas o par «por linha para `UPDATE`/`DELETE`, por instrução
só para `TRUNCATE`» — a forma da `0029`, com as duas metades abertas. Não se
tocam aqui, e a razão é a fronteira que a própria dívida 175 desenhou: a
barreira de uma tabela decide-se em quem a tem. Ficam registadas na **dívida
176**, com credor por tabela. A `dat.llm_call_log` tem ainda uma pergunta
própria, porque é **particionada**: a `0023` mediu que o `BEFORE UPDATE OR
DELETE … FOR EACH ROW` e o `BEFORE TRUNCATE … FOR EACH STATEMENT` no pai são
aceites e que uma partição nova os herda, e **nada ali diz** se um
`BEFORE DELETE … FOR EACH STATEMENT` no pai se comporta do mesmo modo. Isso
mede-se no ticket dela, não neste.

### Objectivo

Fazer com que a `platform.payment_events` recuse `UPDATE`, `DELETE` e
`TRUNCATE` **independentemente de quantas linhas a instrução toca**, pela mesma
função `deny_mutation` e sem *trigger* novo: o que muda é a lista de eventos do
*trigger* por instrução que já existe. E deixar escrito, no ficheiro, qual dos
dois *triggers* passa a dar a propriedade — porque depois desta alteração o por
linha já não é o que a dá.

### Critérios de Aceitação

- [x] 1. O `payment_events_sem_truncate` da `0029` passa a
  `BEFORE TRUNCATE OR DELETE OR UPDATE … FOR EACH STATEMENT`, continua
  `ENABLE ALWAYS` e continua a chamar a `platform.deny_mutation()`. **Não há
  *trigger* novo e não há função nova**: os dois nomes de *trigger* ficam como
  estão, que é o que mantém verdes o `TestTriggersSaoAlways` do
  `../db/tests_pagamentos/test_cadeia.py` e os dois confrontos do
  `../db/tests_pagamentos/test_downgrade.py`, que prendem o par
  `[('payment_events_imutavel', 'A'), ('payment_events_sem_truncate', 'A')]`.
  Medido: um `DELETE` sem linhas e um `UPDATE` sem linhas passam a ser recusados
  com `42501` (`insufficient_privilege`), que é o `SQLSTATE` que a função já
  levanta e que a suite já afirma.
- [x] 2. **As duas metades, e não só a do `DELETE`.** O ensaio cobre os quatro
  casos, cada um com a sua asserção: `DELETE` sem linhas, `UPDATE` sem linhas,
  `DELETE` com linhas e `TRUNCATE`. Fechar só o `DELETE` satisfazia a dívida 175
  à letra e deixava aberta a metade que a medição deste ticket encontrou — e que
  é a metade que o KAM-044 deixou aberta no `order_state_log`.
- [x] 3. **O que a barreira não impede continua a não impedir**, e há ensaio que
  o prova em vez de o supor: o `INSERT` pela `platform.append_payment_event`
  passa, o `SELECT` passa, e o `DROP TABLE` do `downgrade` da `0029` passa — um
  `DROP TABLE` não é um `DELETE`, o que a `0029` já escreve e que aqui se mede
  (confirmado contra o PostgreSQL 18.6). Sem este critério, a prova de que a
  barreira morde é indistinguível de uma tabela que ninguém consegue abrir.
- [x] 4. **Canário obrigatório, e nos dois sentidos.** Desligado **só** o
  `payment_events_sem_truncate` — com o `payment_events_imutavel` ligado —, o
  `DELETE` sem linhas tem de **passar** (`DELETE 0`) e o `UPDATE` sem linhas
  também. É isso, e só isso, que prova que quem recusa o caso sem linhas é o
  *trigger* por instrução: com os dois ligados, os dois casos são recusados e
  nenhum dos dois ensaios distingue qual deles mordeu. O `ALTER TABLE` do
  canário corre na ligação **transaccional** e é revertido, pela razão escrita
  no `TestCanarioDoTrigger` do `../db/tests_encomendas/test_grafo.py`: um
  `ALTER TABLE` confirmado deixava a base do *gate* 8 sem barreira para os
  ensaios seguintes, e a suite passava a medir uma tabela sem *trigger*.
- [x] 5. **O `payment_events_imutavel` fica ou sai, com a razão escrita.**
  Medido: depois do critério 1 ele é **estritamente redundante** — com o por
  linha desligado e o por instrução ligado, um `DELETE` com linhas continua a
  ser recusado. A recomendação é **ficar**, e a razão não é defesa em
  profundidade: é que o `_desligar_trigger` do `../db/tests_pagamentos/test_cadeia.py`
  o desliga **pelo nome** para forjar um elo partido, e o
  `../db/tests_pagamentos/test_downgrade.py` prende os dois nomes. Qualquer das
  duas decisões serve; o que não serve é ficar sem a frase, porque quem ler a
  `0029` depois desta alteração vai ler o *trigger* por linha como a origem da
  propriedade, e já não é.
- [x] 6. **O `_desligar_trigger` do `../db/tests_pagamentos/test_cadeia.py`
  passa a desligar os dois**, e isto não é arrumação: é o único ensaio existente
  que esta alteração **quebra**. Ele desliga só o `payment_events_imutavel` e
  depois corre `DELETE FROM platform.payment_events WHERE id = %s` para partir
  um elo da cadeia de *hashes*; medido que, com o critério 1 aplicado, o
  *trigger* por instrução passa a recusar esse `DELETE`. O `_repor_trigger`
  continua a repor **o que estava** e não o que devia estar, pela razão que já
  está escrita nele.
- [x] 7. **A alteração entra na `0029` ou numa revisão nova, e a escolha está
  medida.** O que a decide é uma pergunta de facto: existe algum ambiente onde a
  `0029` já foi aplicada e que não se reconstrói de zero? O `alembic` guarda uma
  linha em `alembic_version` e mais nada, pelo que uma edição à `0029` é
  **invisível** para uma base que já a correu — se houver uma, a forma certa é
  uma revisão nova com `DROP TRIGGER` e `CREATE TRIGGER`, com `down_revision` a
  apontar para a última. Se não houver (e o *gate* 8 reconstrói sempre de zero),
  a edição no sítio é a forma certa, porque uma revisão nova para corrigir uma
  linha deixa duas verdades na cadeia. A resposta escreve-se no ticket; o que não
  se aceita é escolher sem a pergunta.
- [x] 8. A nota da `0029` passa a dizer o que os dois *triggers* fazem **depois**
  desta alteração, e porque é que são dois: o bloco do `_eventos()` que hoje diz
  «um *trigger* `BEFORE UPDATE OR DELETE` e outro `BEFORE TRUNCATE`» descreve a
  forma antiga, e uma nota que descreve a forma antiga é pior do que nenhuma. A
  nota do `../db/migrations/versions/0030_encomendas_e_estados.py` que aponta
  esta lacuna para a dívida 175 passa a dizer que ela tem credor.
- [x] 9. **O critério de saída do epic não se emenda aqui.** O segundo da lista
  diz «`UPDATE`, `DELETE` e `TRUNCATE` sobre `payment_events` falham para
  `kamba_app` e **`kamba_ops`**», e o `kamba_ops` não existe — é a **dívida
  167**, com credor KAM-053, e emendar a letra de um critério é de quem o
  escreveu. Fica dito, e fica como está: este ticket toca no *trigger*, não na
  redacção do critério.

### Detalhes Técnicos

- **Onde.** `../db/migrations/versions/0029_ledger_de_pagamentos.py`, a função
  `_eventos()` (o `CREATE TRIGGER payment_events_sem_truncate` e a nota do
  *docstring*), ou a revisão nova que o critério 7 decidir. Mais os ensaios de
  `../db/tests_pagamentos/` — `test_porta.py` (as recusas) e `test_cadeia.py`
  (o `_desligar_trigger`). O `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md`
  **não muda**: o §6.2 prescreve a tabela e a imutabilidade, não a lista de
  eventos do *trigger*.
- **A medição completa, para quem a quiser repetir.** Numa tabela de ensaio com
  a função `deny_mutation` e o par de *triggers* da `0029`, contra o PostgreSQL
  18.6: `DELETE` sem linhas → `DELETE 0`; `UPDATE` sem linhas → `UPDATE 0`;
  `DELETE` com linhas → `42501`. Com o por instrução em
  `BEFORE TRUNCATE OR DELETE OR UPDATE`: os quatro casos recusados, `INSERT` e
  `SELECT` intactos, `DROP TABLE` intacto. Com `SET session_replication_role =
  replica` e os dois `ENABLE ALWAYS`: recusado — o `ALWAYS` continua a valer
  para o por instrução, pela mesma razão da `0006` que a `0029` cita.
- **Porque é que o `UPDATE` cabe no mesmo *trigger*.** O PostgreSQL aceita
  `BEFORE UPDATE … FOR EACH STATEMENT`; o que um *trigger* por instrução não tem
  é `OLD` e `NEW`, e a `deny_mutation` não os usa — ela levanta excepção com o
  `TG_OP` e o `TG_TABLE_NAME`, que estão disponíveis nos dois níveis. É por isso
  que a alteração é à lista de eventos e não à função.
- **O `FOR EACH ROW` para `TRUNCATE` não existe**, o que é a razão original de
  serem dois *triggers* e não um: o `TRUNCATE` só admite por instrução. O que
  esta alteração faz é notar que o por instrução, existindo, cobre também os
  outros dois — e que o custo é nulo, porque uma instrução que fosse passar já
  era recusada.
- **O que a alteração não pode quebrar, e onde se verifica.** O
  `../db/tests_pagamentos/base.py` **não** apaga do `payment_events` na limpeza,
  de propósito e com a razão escrita; a FK `payment_events_charge_fk` é
  restritiva e não há `ON DELETE CASCADE` a entrar na tabela, pelo que nenhum
  `DELETE` legítimo noutra tabela cai aqui. Confirmar os dois antes de aplicar:
  um `DELETE` em cascata sobre uma tabela *append-only* passava a ser recusado,
  e a recusa aparecia no sítio errado.
- **O caminho pelo qual isto não se apanha hoje.** O
  `../db/tests_pagamentos/test_porta.py` corre `DELETE FROM platform.payment_events`
  **sem** `WHERE` sobre uma tabela com linhas, pelo que o *trigger* por linha
  morde e o ensaio fica verde. É a armadilha que o KAM-171 nomeia: o instrumento
  está certo e o predicado é que não cobre a população — e o caso que falta é
  precisamente o que não toca linha nenhuma.

### Testes Requeridos

- Integração (`db/tests_pagamentos/`): `DELETE FROM platform.payment_events
  WHERE <predicado que não casa>` é recusado com `42501`, como semente e como
  administrador.
- Integração: o mesmo para `UPDATE … WHERE <predicado que não casa>`.
- Integração: os casos que já existiam continuam verdes — `UPDATE`, `DELETE` e
  `TRUNCATE` com linhas, para os papéis de aplicação (por privilégio) e para o
  superutilizador (pelo *trigger*).
- Sonda positiva: `INSERT` pela `append_payment_event` e `SELECT` passam depois
  da alteração.
- Canário: desligado **só** o `payment_events_sem_truncate`, o `DELETE` sem
  linhas passa e o `UPDATE` sem linhas passa; o `ALTER TABLE` é revertido na
  mesma transacção.
- Catálogo: os dois *triggers* continuam a reportar `A` em
  `pg_trigger.tgenabled` depois da migração e depois do `downgrade` e novo
  `upgrade` — os dois confrontos do `test_downgrade.py` ficam como estão.
- *Gate* 8: a revisão (ou a edição) sobe, desce e volta a subir numa base limpa,
  sem objectos residuais.
- Não-regressão do `test_cadeia.py`: o ensaio do elo removido no meio continua a
  partir a cadeia, agora com os dois *triggers* desligados.

### Definition of Done

- [x] Todos os Critérios de Aceitação satisfeitos e demonstráveis.
- [x] **As duas metades fechadas** — `DELETE` e `UPDATE` sem linhas —, cada uma
  com ensaio próprio.
- [x] **Canário verde quando a barreira morde e vermelho quando deixa de
  morder**, com o `ALTER TABLE` revertido.
- [x] A escolha entre editar a `0029` e abrir revisão nova **respondida pela
  pergunta do critério 7**, e não por preferência.
- [x] A nota da `0029` descreve a forma nova, e diz qual dos dois *triggers* dá
  a propriedade.
- [x] O `_desligar_trigger` do `test_cadeia.py` desliga os dois, e o ensaio do
  elo removido continua a provar o que provava.
- [x] *Gate* 8 verde: `upgrade`, `downgrade`, `upgrade` sem resíduos.
- [x] **A dívida 175 riscada** em `../docs/dividas-documentais.md`, neste PR.
- [x] **A dívida 176 não é riscada** — as três tabelas irmãs ficam aos seus
  credores — e a `0029` não ganha nenhuma alteração que lhes diga respeito.
- [x] Linha de «Controlo de versões» em cada documento formal tocado, e o campo
  `Versão` do cabeçalho a condizer.
- [x] Revisão adversarial independente, com os achados fechados por teste.

### Verificação dos Critérios de Aceitação

Medição de **2026-11-04**, contra o PostgreSQL **18.6** descartável que o
[`../db/gate_bd.py`](../db/gate_bd.py) levanta (`pgvector/pgvector:0.8.7-pg18`,
fixado por *digest*). Reproduz-se com:

```text
python db/gate_bd.py --suite tests_pagamentos    -> Ran 103 tests in 84.446s / OK
python db/mutacoes.py --aplicaveis               -> 953 mutacoes conferidas, 0 nao aplicaveis
python db/mutacoes.py tests_pagamentos           -> 14 corridas, 0 nao apanhadas
```

A terceira é a que prova que os ensaios **mordem**: corre o *gate* inteiro uma
vez por mutação, com uma barreira da `0029` desfeita de cada vez, e exige que
falhe. A mutação nova deste ticket — «o *trigger* por instrução volta a cobrir só
o `TRUNCATE`» — é apanhada por **quatro** ensaios, o primeiro deles o
`test_o_delete_sem_linhas_e_recusado`.

Eram **93** ensaios antes deste ticket e são **103** depois: entram dez, sete em
`TestBarreiraNaoDependeDeQuantasLinhas` e três em
`TestCanarioDoTriggerPorInstrucao`, os dois em
[`../db/tests_pagamentos/test_porta.py`](../db/tests_pagamentos/test_porta.py).
**Três dos dez entraram pela revisão adversarial** e estão nomeados nas células
1, 5 e na secção dos achados, abaixo.

**E a alteração quebrou exactamente os dois ensaios que o critério 6 previu, e
só esses.** Com o *trigger* já alterado e o `_desligar_trigger` ainda a desligar
um só, a suite saiu `Ran 93 tests / FAILED (errors=2)`, com
`42501 'tabela append-only: UPDATE proibido em payment_events'` no
`test_um_byte_alterado_com_superutilizador_e_apanhado` e
`42501 '… DELETE proibido …'` no
`test_uma_linha_removida_no_meio_e_apanhada_pelo_encadeamento`. É a medição que
torna o critério 6 um facto em vez de uma precaução.

| # | Critério | Estado | O que se mediu, e onde |
|---|---|---|---|
| 1 | O `payment_events_sem_truncate` passa a `BEFORE TRUNCATE OR DELETE OR UPDATE … FOR EACH STATEMENT`, `ENABLE ALWAYS`, mesma função, sem *trigger* nem função nova | **marcada** | A linha está na `_eventos()` da [`../db/migrations/versions/0029_ledger_de_pagamentos.py`](../db/migrations/versions/0029_ledger_de_pagamentos.py); os `ALTER TABLE … ENABLE ALWAYS` e os dois nomes ficaram como estavam. **A lista de eventos está presa no catálogo**, e passou a estar por causa da revisão adversarial (achado 10): os três confrontos que já existiam — `test_cadeia.TestTriggersSaoAlways.test_os_dois_triggers_do_ledger_sao_always`, `test_downgrade.TestDowngradeDa0029.test_em_head_os_triggers_do_ledger_sao_always` e `test_depois_de_voltar_a_subir_tudo_volta` — comparam **nomes e `tgenabled`** (`[('payment_events_imutavel', 'A'), ('payment_events_sem_truncate', 'A')]`) e não dizem nada sobre que eventos cada *trigger* cobre; valem para o `ENABLE ALWAYS` e para a reaplicação, não para a forma. Entrou o `test_a_lista_de_eventos_do_trigger_esta_no_catalogo`, que lê o `pg_get_triggerdef` dos dois e exige os três verbos no por instrução, os dois no por linha, o nível de cada um, e que o por linha **não** tenha `TRUNCATE` (o `FOR EACH ROW` não o admite, que é a razão de serem dois). Não se compara a frase inteira porque o `pg_get_triggerdef` reordena os eventos pela ordem canónica do catálogo, que não é a ordem em que a revisão os escreveu — o que é propriedade é o conjunto e o nível, não a ordem do texto. O `42501` é o da função, medido nos ensaios do critério 2 |
| 2 | As **duas metades**, cada caso com a sua asserção: `DELETE` sem linhas, `UPDATE` sem linhas, `DELETE` com linhas e `TRUNCATE` | **marcada** | Quatro asserções em `TestBarreiraNaoDependeDeQuantasLinhas`, com o predicado `WHERE id = -1` (o `id` é `GENERATED ALWAYS AS IDENTITY` e começa em 1, pelo que não casa com linha nenhuma **e não é constante**): `test_o_delete_sem_linhas_e_recusado` e `test_o_update_sem_linhas_e_recusado`, separados de propósito — uma asserção que cobrisse os dois não distinguia qual regrediu —, e `test_o_que_ja_era_recusado_continua_recusado` com os dois `subTest` do `DELETE` com linhas e do `TRUNCATE`. Os quatro saem `42501`. Mais um quinto: `test_os_dois_casos_sem_linhas_tambem_na_ligacao_de_semente` mede os dois casos sem linhas **fora** do `SAVEPOINT` do `assertErroSql`, na ligação de semente em `autocommit`, que é o que separa «a barreira recusa» de «o embrulho do ensaio recusa» |
| 3 | O que a barreira não impede continua a não impedir: `INSERT` pela porta, `SELECT` e o `DROP TABLE` do `downgrade` | **marcada** | `test_a_sonda_positiva_insert_pela_porta_e_select_passam`: o `append_payment_event` devolve `event_id` e os dois eventos do ensaio ficam legíveis depois da alteração. O `DROP TABLE` mede-se onde ele corre — `test_downgrade.TestDowngradeDa0029.test_o_downgrade_leva_tabelas_vistas_funcoes_indices_e_politicas` e `test_depois_de_voltar_a_subir_tudo_volta` correm o `downgrade` pelo `alembic` e falhariam se a barreira o apanhasse; um `DROP TABLE` não é um `DELETE` e o *trigger* não dispara (confirmado contra o 18.6). Sem este critério, as quatro recusas do critério 2 eram indistinguíveis de uma tabela inutilizada |
| 4 | Canário nos dois sentidos, com o `ALTER TABLE` revertido | **marcada** | `TestCanarioDoTriggerPorInstrucao.test_sem_o_trigger_por_instrucao_o_caso_sem_linhas_passa`: desligado **só** o `payment_events_sem_truncate` — e o ensaio lê o `tgenabled` do `payment_events_imutavel` e exige `'A'`, para que isto seja canário do por instrução e não de «a tabela não tem *triggers*» —, o `DELETE` sem linhas e o `UPDATE` sem linhas **passam**, com `rowcount == 0` nos dois. O lado «ligado, recusa» é o critério 2. O `ALTER TABLE` corre na ligação transaccional e o `finally` faz `rollback`, pela razão do `TestCanarioDoTrigger` de [`../db/tests_encomendas/test_grafo.py`](../db/tests_encomendas/test_grafo.py). Mais `test_com_o_por_instrucao_desligado_o_caso_com_linhas_continua_recusado`, que é a outra metade: com o por instrução desligado, um `DELETE` **com** linhas continua `42501` — pelo por linha |
| 5 | O `payment_events_imutavel` fica ou sai, **com a razão escrita** | **marcada** | **Fica**, e a razão está escrita no comentário imediatamente acima do `CREATE TRIGGER payment_events_sem_truncate` da `0029`: não é defesa em profundidade, é que o `_desligar_trigger` o desliga **pelo nome** e os dois confrontos do `test_downgrade.py` prendem o par de nomes — removê-lo era mexer em três ensaios para não ganhar barreira nenhuma. **A redundância está medida, e a primeira versão desta célula citava o ensaio errado** — achado 3 da revisão adversarial, `CONFIRMADO`. A afirmação é «com o **por linha** desligado e o por instrução ligado, um `DELETE` e um `UPDATE` com linhas continuam recusados», e o ensaio que estava citado (`test_com_o_por_instrucao_desligado_o_caso_com_linhas_continua_recusado`) desliga o *trigger* ao contrário: prova a proposição **inversa**, que o por linha ainda morde. Entrou o ensaio simétrico — `test_sem_o_por_linha_o_caso_com_linhas_continua_recusado` —, que desliga só o `payment_events_imutavel`, confirma que o por instrução ficou em `'A'`, semeia linhas (sem elas o por instrução recusaria de qualquer forma e a asserção deixava de medir «com linhas») e exige `42501` nos dois verbos. Os dois canários juntos dão a tabela inteira: cada *trigger* sozinho fecha o caso com linhas, e só o por instrução fecha o caso sem linhas. A *docstring* da `_eventos()` passa a dizer, por extenso, que quem dá a propriedade é o por instrução |
| 6 | O `_desligar_trigger` do `test_cadeia.py` desliga os dois, e o ensaio do elo removido continua a provar o que provava | **marcada** | O auxiliar passou a devolver um `dict` nome → `tgenabled` sobre a constante `TRIGGERS_DO_LEDGER`, a desligar os dois e a repor **o que estava** em cada um (o `_repor_trigger` mantém a disciplina que o seu próprio *docstring* explica: repor `ENABLE ALWAYS` fixo contaminava o `TestTriggersSaoAlways`). Os dois ensaios que a alteração quebrou — `test_um_byte_alterado_com_superutilizador_e_apanhado` e `test_uma_linha_removida_no_meio_e_apanhada_pelo_encadeamento` — voltam a verde provando o mesmo: o elo adulterado é o único apontado, e o buraco no meio é denunciado pelo `prev_hash` do elo seguinte. E o `TestTriggersSaoAlways`, que corre depois deles no mesmo ficheiro, continua a ler `'A'` nos dois |
| 7 | A alteração entra na `0029` ou numa revisão nova, **e a escolha está medida** | **marcada** | **Edição no sítio**, e a pergunta do critério respondeu-se por medição: não existe base onde a `0029` tenha sido aplicada e que não se reconstrua de zero. Três medições, escritas também no comentário da `0029`: (a) o *gate* 8 corre contra a base descartável que o `db/gate_bd.py` cria e destrói — o `exigir_base_descartavel` de [`../db/tests/base.py`](../db/tests/base.py) recusa qualquer nome que não seja o dela, por **igualdade** e não por sufixo, e a suite faz `downgrade base`; (b) não há alvo de `Makefile` nem *script* de `initdb` que corra `alembic` contra a base do `../infra/compose/docker-compose.dev.yml` — `grep -rn alembic` sobre o `Makefile`, o `infra/compose/`, o `.github/workflows/` e os `*.sh`/`*.tf` dá **zero** fora de `db/` e de prosa em `docs/`, e o único ficheiro de `initdb` é o `01-bases-e-extensoes.sql`; (c) os `../infra/envs/staging/` e `../infra/envs/prod/` apontam para o módulo `provider-pendente`, com `chaves_ssh_de_administracao = []` e a nota «não há host», e não há ficheiro `*.tfstate` no repositório. E **(d), que entrou pela revisão adversarial** (achado 1, `MORTO`): o revisor notou que o `../db/migrations/README.md` §«Como se usa» manda correr `python -m alembic … upgrade head` à mão e que o PostgreSQL do compose guarda os dados num volume **nomeado** (`postgres-data`), que sobrevive a `make down` — logo uma máquina de desenvolvimento seria uma base nessas condições. **Não é**, e o próprio README o diz no seu último parágrafo: «não há ainda forma de aplicar as migrações ao PostgreSQL do compose de desenvolvimento: a rede de dados é interna e não publica portas». Medido no `../infra/compose/docker-compose.dev.yml`: o serviço `db` não tem `ports:` («sem `ports:`, de propósito», verificado por execução a 2026-10-10) e está só na rede `data`, que é `internal: true` — o `alembic` do anfitrião não lhe chega. A medição (b) respondia a uma pergunta mais estreita do que o critério faz, e o achado tinha razão nisso; a resposta ao critério não muda, e agora tem a medição que lhe faltava. Uma revisão nova para corrigir uma linha deixava duas verdades na cadeia.<br><br>**E a frase «a resposta oposta à do KAM-176, pela mesma pergunta e com a mesma regra» era falsa** — achado 2, `CONFIRMADO`. A `0029` também fundiu em `main` (`94bd634`, #104), antes da `0030` (`84f3169`, #112), pelo que o critério 5 do KAM-176 — que decide por «a `0030` fundiu, logo qualquer clone que tenha corrido `alembic upgrade head` a tem» — aplicado à `0029` daria **revisão nova**, e não edição no sítio. As duas regras são diferentes: a do KAM-175 pergunta se existe **base viva** que a correu e não se reconstrói; a do KAM-176 toma o ter fundido como suficiente. Pela medição deste ticket, a regra do KAM-176 não se sustenta nem para a `0030` — não há base nessas condições para revisão nenhuma. **Não se emenda aqui:** o critério 5 do KAM-176 dá a resposta por escrito e com razão, e emendar a letra de um critério é de quem o escreveu. O KAM-176 segue a letra dele (revisão nova) e a divergência fica registada no bloco dele, devolvida a quem o escreveu |
| 8 | A nota da `0029` descreve a forma nova; a nota da `0030` diz que a dívida 175 tem credor | **marcada** | A *docstring* da `_eventos()` da `0029` deixou de dizer «um *trigger* `BEFORE UPDATE OR DELETE` e outro `BEFORE TRUNCATE`» e passa a dizer o que cada um cobre, qual dá a propriedade, que o por linha é estritamente redundante, e porque é que são dois (o `FOR EACH ROW` não admite `TRUNCATE`). A nota dos *triggers* da [`../db/migrations/versions/0030_encomendas_e_estados.py`](../db/migrations/versions/0030_encomendas_e_estados.py) passa a dizer que a dívida 175 **tem credor e está paga** (KAM-175) e que a metade do `UPDATE` continua aberta ali, com credor KAM-176 — nenhuma linha de DDL da `0030` é tocada |
| 9 | O critério de saída do epic **não se emenda aqui** | **marcada** | Fica como está. O `kamba_ops` do segundo critério de saída não existe nesta base — os papéis são oito e nenhum se chama assim, medido no `ATRIBUTOS` de [`../db/bootstrap.py`](../db/bootstrap.py) (`migrator`, `app`, `batch`, `resolver`, `identity`, `audit`, `agr`, `pay_hooks`) e preso no `../db/tests/test_privilegios.py`; a primeira versão desta célula citava o `PAPEIS_DE_APLICACAO` do `test_porta.py`, que tem **três** entradas e não registava nada sobre oito — achado 8 da revisão adversarial —, é a **dívida 167** com credor KAM-053, e emendar a letra de um critério é de quem o escreveu. O diff deste PR não toca na §2 nem na lista de critérios de saída do epic |

**Fora dos critérios, uma alteração que a correcção obriga e que vale ser dita:
a mutação do `payment_events_imutavel` deixou de poder ser morta.** O
[`../db/mutacoes.py`](../db/mutacoes.py) tinha «revisão 0029: o *trigger* de
imutabilidade deixa de cobrir o `DELETE`» (`BEFORE UPDATE OR DELETE` →
`BEFORE UPDATE`, no por linha). Depois do critério 1 essa mutação
**sobreviveria** — o `DELETE` continua recusado pelo outro *trigger* —, e uma
mutação que não se consegue matar não mede cobertura. Foi substituída por
«revisão 0029: o *trigger* por instrução volta a cobrir só o `TRUNCATE`»
(`BEFORE TRUNCATE OR DELETE OR UPDATE` → `BEFORE TRUNCATE`), que repõe
exactamente o defeito que este ticket fecha, e **está apanhada**:
`python db/mutacoes.py tests_pagamentos` → `14 mutacao(oes) corrida(s), 0 nao
apanhada(s)`, com a nova a morrer em quatro ensaios, o primeiro deles o
`test_o_delete_sem_linhas_e_recusado`. É esse o sentido «vermelho quando deixa de
morder» do canário: com a lista de eventos reposta na forma antiga, a revisão
deixa de fechar o caso sem linhas e os ensaios novos ficam vermelhos.

**E a contagem das mutações da `0029` é catorze, não quinze.** O comentário do
`../db/mutacoes.py` escrito pelo KAM-044 diz «quinze», e eram catorze no dia em
que a frase foi escrita: medido com `grep -c "', REV29,"` sobre o ficheiro em
`c75d523` (**14**) e depois da troca (**14**, porque uma mutação substitui uma).
Corrigido no mesmo PR, por ser um número em prosa dentro de um ficheiro que este
ticket já altera e porque esta secção o citava — não entra como linha de dívida.

#### Definition of Done

| Caixa | Estado | Prova |
|---|---|---|
| Todos os CA satisfeitos e demonstráveis | **marcada** | Os nove acima, cada um com ensaio nomeado |
| As duas metades fechadas, cada uma com ensaio próprio | **marcada** | `test_o_delete_sem_linhas_e_recusado` e `test_o_update_sem_linhas_e_recusado` |
| Canário verde quando morde e vermelho quando deixa de morder, com o `ALTER TABLE` revertido | **marcada** | O «verde quando morde» é o critério 2; o «passa quando se desliga» é `test_sem_o_trigger_por_instrucao_o_caso_sem_linhas_passa`, com `rollback` no `finally`; e o «vermelho quando a barreira sai da revisão» é a mutação nova, abaixo |
| A escolha respondida pela pergunta do critério 7 | **marcada** | As três medições do critério 7, escritas no ficheiro e não só aqui |
| A nota da `0029` descreve a forma nova e diz qual *trigger* dá a propriedade | **marcada** | Critério 8 |
| O `_desligar_trigger` desliga os dois, e o ensaio do elo removido continua a provar o que provava | **marcada** | Critério 6, com a saída `FAILED (errors=2)` de antes da emenda como controlo |
| *Gate* 8 verde: `upgrade`, `downgrade`, `upgrade` sem resíduos | **marcada** | Localmente, `db/gate_bd.py --suite tests_pagamentos` → 100 ensaios, `OK`, e inclui o `TestDowngradeDa0029` inteiro (`downgrade` até à `0028` e novo `upgrade`, com tabelas, vistas, funções, índices e políticas confrontados em cada ponta); mais `db/mutacoes.py tests_pagamentos`, que corre o gate inteiro uma vez por mutação. No CI, o *job* «gate 8 — migrações» do PR, verde na corrida registada no corpo |
| A dívida 175 riscada neste PR | **marcada** | Linha 175 de [`../docs/dividas-documentais.md`](../docs/dividas-documentais.md) riscada, com os nomes dos ensaios na própria linha |
| A dívida 176 não é riscada, e a `0029` não ganha nada que lhes diga respeito | **marcada** | A linha 176 fica inteira, com os quatro credores (KAM-012, KAM-028, KAM-030, KAM-176). O diff não toca na `0006`, na `0021`, na `0023`, nem na parte de DDL da `0030` |
| Linha de «Controlo de versões» em cada documento formal tocado, e o campo `Versão` a condizer | **marcada** | Este epic em **1.8** (cabeçalho e última linha a condizer) e `docs/dividas-documentais.md` em **1.94** |
| Revisão adversarial independente, com os achados fechados por teste | **marcada** | Uma passagem sobre o ramo empurrado, por um agente que não viu este raciocínio: **treze achados, dez `CONFIRMADO`**, verificados um a um contra a árvore que funde. Cinco fecharam por **ensaio novo ou emenda de ensaio**, cinco por emenda de texto, um por dívida (a **178**) e dois ficaram `MORTO` com a evidência que os matou. A tabela está na secção seguinte |

#### Achados da revisão adversarial

Treze levantados, **dez `CONFIRMADO`** e três `PLAUSÍVEL`. Nenhum mostrou o SQL
errado: o que mostraram foi **cinco afirmações a valer menos do que diziam
valer**, que é o modo de falha desta casa. Os dois `must fix` eram os dois sobre
a decisão do critério 7, e os dois resolveram-se por medição — um ficou `MORTO`,
o outro era uma frase falsa que saiu.

Cada achado foi reverificado contra `6684b32` e não contra o `a4f3701` que a
revisão leu: o ramo ganhou entretanto o *commit* de integração do `main`, e dois
achados (o 6 e o 7) já estavam fechados por ele quando a revisão respondeu.

| # | Achado | Estado | O que o fechou |
|---|---|---|---|
| 1 | A medição (b) do critério 7 responde a uma pergunta mais estreita: o `db/migrations/README.md` manda correr `alembic upgrade head` à mão, e a base do compose tem volume **persistente** | **MORTO** | O último parágrafo do próprio README: «não há ainda forma de aplicar as migrações ao PostgreSQL do compose de desenvolvimento: a rede de dados é interna e não publica portas». Medido no compose: o serviço `db` não tem `ports:` e está só na rede `data`, `internal: true`. O `alembic` do anfitrião não lhe chega — **mas o achado tinha razão sobre a pergunta**, e a medição (d) entrou na célula 7 por causa dele |
| 2 | «A resposta oposta à do KAM-176, pela mesma pergunta e com a mesma regra» é falso: a `0029` também fundiu em `main` | **CONFIRMADO** | A frase saiu. A `0029` fundiu em `94bd634` (#104) e a `0030` em `84f3169` (#112); as duas regras são de facto diferentes, e a do KAM-176 aplicada à `0029` daria revisão nova. A divergência está escrita na célula 7 e **devolvida a quem escreveu o critério 5 do KAM-176** — que se segue à letra |
| 3 | A redundância do por linha é dada como «medido» e o ensaio citado prova a proposição **inversa** | **CONFIRMADO** | Ensaio novo: `test_sem_o_por_linha_o_caso_com_linhas_continua_recusado`, que desliga só o `payment_events_imutavel` e exige `42501` nos dois verbos com linhas semeadas |
| 4 | «Vinte caixas marcadas» e as onze caixas da DoD continuavam `- [ ]` no bloco | **CONFIRMADO** | As onze passaram a `- [x]`. Eram nove marcadas de vinte e são vinte |
| 5 | O `docs/tecnica/04` §6.2 **prescreve** a lista de eventos (linhas 357 e 359), ao contrário do que os *Detalhes Técnicos* dizem, e passou a descrever a forma antiga | **CONFIRMADO** | **Dívida 178**, com credor **KAM-053**. Não se emenda aqui: o ticket manda por escrito não tocar naquele documento, e emendar a letra de uns *Detalhes Técnicos* é de quem os escreveu. O *gate* 3b não o apanha — a superfície de `docs/tecnica/**` do `canon_lint` corre só o nível 1, variantes de nome |
| 6 | «A `0029` continua com quinze mutações»: são **catorze** | **CONFIRMADO** | Já fechado em `6684b32`, antes de a revisão responder: `grep -c "', REV29,"` dá 14 em `c75d523` e 14 depois da troca. O comentário de `db/mutacoes.py` que era a fonte do erro foi corrigido no mesmo *commit* |
| 7 | Colisão do `1.94` em `docs/dividas-documentais.md` com o que o #118 já inscreveu | **CONFIRMADO** | Já fechado em `6684b32`: a nossa linha passou a `1.95`. O achado lia o `a4f3701`, onde a colisão estava |
| 8 | «como o `PAPEIS_DE_APLICACAO` do `test_porta.py` já registava» — tem três entradas, não registava nada sobre oito papéis | **CONFIRMADO** | A citação passou para o `ATRIBUTOS` do `db/bootstrap.py`, que é onde os oito estão |
| 9 | A *docstring* do `test_o_que_ja_era_recusado_continua_recusado` diz que ele mede «com linhas», e depois da correcção a população deixou de ser carga da asserção | **CONFIRMADO** | A *docstring* foi reescrita: diz que **media** o caso com linhas e deixou de o medir por causa deste ticket, e remete para o canário, que é quem o mede agora |
| 10 | Nada no catálogo prendia a **lista de eventos**: os três confrontos comparam nomes e `tgenabled` | **CONFIRMADO** | Ensaio novo: `test_a_lista_de_eventos_do_trigger_esta_no_catalogo`, pelo `pg_get_triggerdef`. A célula 1 deixou de dizer que «o catálogo confirma» o que o catálogo não confirmava |
| 11 | O predicado constante-falso (`WHERE false`) não estava medido, e a propriedade é afirmada sem ressalva | **MORTO** | Medido: o `WHERE false` **é** recusado. Entrou como `subTest` ao lado do `WHERE id = -1` nos dois ensaios das metades, em `PREDICADOS_SEM_LINHAS`. O `One-Time Filter: false` não impede o *trigger* por instrução de disparar |
| 12 | A metade «`DROP TABLE` do `downgrade`» do critério 3 apoia-se numa corrida que o revisor não pôde repetir | **PLAUSÍVEL → fechado** | O *job* «gate 8 — migrações» do PR, que corre `TestDowngradeDa0029` inteiro, com a corrida citada no corpo do PR. O revisor não levantou base, e di-lo |
| 13 | Um `INSERT … ON CONFLICT DO UPDATE` passa a ser recusado **mesmo sem conflito**, pelo que «o custo é nulo» não é estritamente verdade | **CONFIRMADO** | Medido e **declarado** em vez de ficar surpresa: `test_o_insert_com_on_conflict_do_update_tambem_e_recusado`. Não quebra caminho nenhum hoje — a `append_payment_event` não usa `ON CONFLICT`, e a idempotência dela vem do `FOR UPDATE` na cobrança e da `payment_events_uq` —, mas quem escrever a próxima porta precisa de o saber antes |

**O que a revisão procurou e não encontrou**, que é a parte que distingue «não
encontrei» de «não procurei»: caminhos legítimos que a barreira passe a morder
(varrimento ficheiro a ficheiro de toda a `db/`, mais os `.ts` de
`packages/core-ts/src/pagamentos/` — zero, sem `ON DELETE CASCADE`, sem FK a
referenciar a tabela, sem `MERGE`); canário não revertido ou estado de *trigger*
contaminado (o `finally` e o `tearDown` revertem os dois); `rowcount` a devolver
`-1` (e, mesmo que devolvesse, a asserção **falhava** em vez de passar
falsamente); `assertErroSql` satisfeito por privilégio em vez de pelo *trigger*
(o canário mata-o: o **mesmo** papel corre a instrução com sucesso quando o
*trigger* está desligado); e escopo (`git diff --stat` toca sete ficheiros,
com `.github/`, `ci/`, `specs/01` e `docs/tecnica/` intactos).

### Handoff para Claude Code

```text
És o executor do ticket KAM-175 da KAMBÁ.
Lê specs/EPIC-05_Pagamentos_Billing.md (bloco KAM-175 e bloco KAM-053),
db/migrations/versions/0029_ledger_de_pagamentos.py (a funcao _eventos),
db/migrations/versions/0030_encomendas_e_estados.py (a nota dos triggers),
db/tests_pagamentos/test_porta.py, db/tests_pagamentos/test_cadeia.py,
db/tests_pagamentos/test_downgrade.py, db/tests_pagamentos/base.py,
db/tests_encomendas/test_isolamento.py e db/tests_encomendas/test_grafo.py.
Objectivo: a platform.payment_events recusa UPDATE, DELETE e TRUNCATE
independentemente de quantas linhas a instrucao toca.
- O payment_events_sem_truncate passa a BEFORE TRUNCATE OR DELETE OR UPDATE ...
  FOR EACH STATEMENT, ENABLE ALWAYS, com a mesma funcao deny_mutation. Sem
  trigger novo e sem funcao nova: os dois nomes ficam como estao, senao partes o
  TestTriggersSaoAlways e os dois confrontos do test_downgrade.py.
- SAO DUAS METADES. A divida 175 fala do DELETE; o UPDATE sem linhas tambem
  passa hoje, pela mesma razao. Fecha as duas. Medido contra o PostgreSQL 18.6:
  com a forma da 0029, DELETE sem linhas da DELETE 0 e UPDATE sem linhas da
  UPDATE 0; com a forma do KAM-044 (TRUNCATE OR DELETE), o UPDATE continua a
  passar -- nao copies essa forma, que e meia.
- Canario obrigatorio: desligado SO o payment_events_sem_truncate, o DELETE sem
  linhas tem de passar. Com os dois ligados nenhum ensaio distingue quem mordeu.
  O ALTER TABLE corre na ligacao transaccional e e revertido -- ver o
  TestCanarioDoTrigger de db/tests_encomendas/test_grafo.py.
- O _desligar_trigger de db/tests_pagamentos/test_cadeia.py passa a desligar os
  dois. E o unico ensaio que esta alteracao quebra: ele apaga uma linha para
  partir a cadeia de hashes, e o trigger por instrucao passa a recusar isso.
- Antes de escolher onde a alteracao entra, responde: existe ambiente onde a 0029
  ja foi aplicada e que nao se reconstroi de zero? Se existir, revisao nova com
  DROP TRIGGER e CREATE TRIGGER. Se nao, edicao no sitio. Escreve a resposta.
- Sonda positiva: INSERT pela append_payment_event e SELECT continuam a passar, e
  o DROP TABLE do downgrade tambem (um DROP TABLE nao e um DELETE).
- Risca a divida 175 de docs/dividas-documentais.md neste PR.
Nao expandas escopo: as tres tabelas irmas da divida 176 (platform.audit_log do
KAM-012, platform.tool_audit do KAM-028, dat.llm_call_log do KAM-030) NAO se
tocam -- a barreira de uma tabela decide-se em quem a tem, e a llm_call_log e
particionada e tem uma pergunta propria. O kamba_ops do segundo criterio de saida
do epic e a divida 167, com credor KAM-053: nao o emendes.
Testes: as quatro recusas, as duas sondas positivas, o canario nos dois sentidos,
o catalogo depois do downgrade, gate 8, e a nao-regressao do test_cadeia.py.
PR com o template da seccao 7 de specs/01_Engineering_Standards_e_Handoff.md, e com
o titulo na forma tipo(KAM-175): descricao no imperativo.
Commits: fix(KAM-175): …
```

---

## KAM-197 — PAY: abre a `refund_cases` ao consumir `order.refund_requested`

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | L |
| Dependências | KAM-050, KAM-053 |
| Bloqueia | KAM-404 |
| Responsável sugerido | Engenheiro de Pagamentos |
| Documentos de referência | `EPIC-04_Core_Comercio.md` (bloco KAM-050, regras 3 e 4 e a sua verificação), `EPIC-05_Pagamentos_Billing.md` (bloco KAM-060, critério 4 e a sua verificação), `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` (§6.2, §6.3, §7.2), ADR-004, ADR-013 |

### Contexto

Dois tickets entregues deixaram a mesma caixa à espera da mesma decisão: quem abre um caso de
reembolso quando o dinheiro chegou a uma encomenda que já não o pode receber. O KAM-050 emite
`order.refund_requested` nas regras 3 (pagamento autenticado numa encomenda `cancelada`) e 4
(segundo pagamento autenticado na mesma encomenda, `excepcao='pagamento_duplicado'`), e não abre o
caso: a `refund_cases` é do PAY. O KAM-060 calcula o sinal do duplicado e escreve no `detalhe` que
o caso está **por abrir** (`refund_case: "por_abrir"`), pela mesma razão.

**A decisão é do fundador, de 2026-11-12, opção (b):** o PAY abre o caso, com o papel dele, ao
consumir `order.refund_requested`. A `refund_cases` fica com **um só dono**, e o COM não ganha
escritor nela. O caso abre-se **sem reversão no *ledger***: o dinheiro entrou e não sai pela
plataforma (ADR-004). Quem executa a devolução é a PME, a partir da conta dela, e o caso é o
registo disso (`../docs/tecnica/04` §6.3).

### Objectivo

Um consumidor no PAY que, ao receber `order.refund_requested`, abre o caso na `refund_cases` uma
só vez por pedido, e que fecha as caixas que o KAM-050 e o KAM-060 deixaram à espera desta
decisão.

### Critérios de Aceitação

- [x] Um consumidor do PAY subscreve `order.refund_requested` e abre o caso na `refund_cases` com o papel do PAY, **sem reversão no *ledger***: nenhuma linha nova em `payment_events` e nenhuma cobrança muda de estado por causa dele. É idempotente: o mesmo evento entregue dez vezes abre um caso.
- [x] O `pagamento_duplicado` está mapeado no `payment_outbox_map`, para que o segundo pagamento autenticado chegue ao COM como o evento que a regra 4 do KAM-050 lê.
- [x] KAM-050, regra 3: um pagamento autenticado numa encomenda `cancelada` termina com o caso de reembolso manual aberto na `refund_cases` (e o alerta que a regra já emite).
- [x] KAM-050, regra 4: um segundo pagamento autenticado na mesma encomenda termina com `excepcao='pagamento_duplicado'` e o caso de reembolso manual aberto.
- [x] KAM-060, critério 4: um `pagamento_duplicado` cria a `refund_cases` e o sinal; o `detalhe` do sinal deixa de dizer `por_abrir` quando o caso existe, e o 2.º pagamento continua a nunca confirmar a encomenda (G6).

### Detalhes Técnicos

- **Componentes:** PAY (consumidor, `refund_cases`, `payment_outbox_map`), EVT (subscrição), COM (só o evento que já emite).
- **Um dono só:** o consumidor corre com o papel do PAY; o COM não ganha privilégio de escrita na `refund_cases`.
- As caixas do KAM-050 e do KAM-060 marcam-se nos blocos deles quando este ticket as fechar, com a evidência nomeada.

### Testes Requeridos

- Integração: regra 3 e regra 4 de ponta a ponta, do pagamento ao caso aberto; duplicados ×10 do `order.refund_requested`.
- Base de dados: o caso abre sem linha nova no *ledger*; o COM não escreve na `refund_cases`.

### Definition of Done

- [x] Critérios de Aceitação satisfeitos e demonstráveis, e as caixas do KAM-050 e do KAM-060 actualizadas.
- [x] Isolamento: RLS da `refund_cases` intacta; a abertura corre no tenant do envelope.
- [x] Pagamento só por evento autenticado: nada move dinheiro pela plataforma.

### Verificação dos Critérios de Aceitação

**Cinco caixas de cinco nos critérios, e três de três na Definition of Done.** Duas decisões do
fundador dão a forma ao ticket, e as duas ficam registadas aqui com a data: a **(b)**, de
2026-11-12 — o PAY abre o caso, com o papel dele, sem reversão no *ledger* e com um só dono da
tabela —, e a **(A)**, de 2026-11-13 — esse papel é **um papel novo**, `kamba_pay`, porque o COM e o
*worker* do PAY corriam os dois como `kamba_app` e uma porta concedida ao `kamba_app` fazia de «o
COM não escreve» uma convenção. **A estimativa passa de M a L** por causa da segunda: um papel novo
é o `../db/bootstrap.py`, o `../db/ligacao.py`, um segredo no `../ops/secrets-inventory.yaml` e no
`../.env.example`, o `../db/gate_bd.py` e as matrizes de papéis das suites.

**Onde vive o consumidor do PAY.** Não há `services/pay/`. O código do PAY está em
`../packages/core-ts/src/pagamentos/` e os processos dele em `../services/com/src/payments/` (o
consumidor de `payment.*` do KAM-055 e a composição do motor do KAM-060). O consumidor deste
ticket é **o mesmo processo noutro modo** (`COM_PAGAMENTOS_MODO=reembolsos`), com a ligação
`KAMBA_PAY_DB_URL` do `kamba_pay`: um ponto de entrada novo era um ficheiro que só se exercita com
PostgreSQL e Redis reais, e entrava nos `excluidos` do `../ci/thresholds.yaml` — uma alteração a um
limiar, que é do fundador. A escolha do modo e as guardas de arranque vivem no `arranque.ts`, que é
medido.

**As medições, nesta máquina, contra PostgreSQL 18.6 em Docker e Node 24.21 em contentor**, com a
revisão na árvore como `0050` sobre a `0049` — **e renumerada depois para `0051`, sobre a `0050` do KAM-049**, por ordem do orquestrador do lote; e integrada sobre a `main` em `303ed1cd`, onde a `0050` já fundiu. **Na árvore integrada**, com a `0051` no topo: `--suite tests_pagamentos` → **`Ran 268 tests` / `OK`**, `--suite tests` → **`Ran 918 tests` / `OK`**, `--suite tests_isolamento` → **`Ran 83 tests` / `OK`**, os ensaios Node do COM → **`tests 544 / pass 544`** e os de `pagamentos.*` do core-ts → **`tests 336 / pass 336`**, com o *typecheck* de todos os pacotes a zero, e `mutacoes --aplicaveis` → **1114, 0 não aplicáveis**. Antes da integração:
`python db/gate_bd.py --suite tests_pagamentos` → **`Ran 268 tests` / `OK`** (com os dois ensaios do `downgrade` que a revisão adversarial pediu); `--suite tests` →
**`Ran 901 tests` / `OK`**; `--suite tests_isolamento` → **`Ran 83 tests` / `OK`**; os ensaios de `../services/com/tests/payments.*` e
`orders.*` → **`tests 234 / pass 234 / fail 0`**, com o `typecheck` do COM a zero; os de
`../packages/core-ts/tests/pagamentos.*` → **`tests 336 / pass 336`**, com o `typecheck` a zero; os três
comandos do *gate* 3b → **conforme**, com o canário a morder; `python db/mutacoes.py --aplicaveis`
→ **1110 conferidas, 0 não aplicáveis**.

| # | Critério | Estado | O que se mediu, e com que comando |
|---|---|---|---|
| 1 | Consumidor do PAY de `order.refund_requested`, caso aberto com o papel do PAY, sem reversão no *ledger*; idempotente (×10 → um caso) | **satisfeito** | A porta `platform.abrir_caso_de_reembolso` da `0051`, `SECURITY DEFINER` e com `EXECUTE` **só** do `kamba_pay` (`test_a_porta_so_tem_execute_para_o_papel_do_pay`). Sem *ledger*: `test_o_caso_abre_sem_linha_nova_no_ledger` conta as linhas de `payment_events` do tenant e o estado da cobrança antes e depois. Idempotente em **duas** camadas: na base, `test_duplicados_x10_dao_um_caso` (o `pedido_evento_id` com o índice único parcial `refund_cases_pedido_uq`), com o controlo `test_dois_pedidos_sao_dois_casos` e a recusa `test_uma_repeticao_que_diverge_e_recusada`; no consumo, `duplicados x10 pelo consumir: um caso` (`payments.reembolsos.test.ts`, nove `duplicado` e um `aplicado`). A subscrição verifica-se ao arrancar (`exigirSubscricaoActiva`), pela razão do KAM-055: a linha de `evt_subscricoes` é configuração de implantação |
| 2 | `pagamento_duplicado` no `payment_outbox_map` | **satisfeito** | Duas linhas, `(pagamento_duplicado, hmac)` e `(pagamento_duplicado, consulta)` → `payment.confirmed` v1. `test_o_duplicado_sai_como_payment_confirmed_valido` escreve o segundo pagamento pela porta do *ledger*, lê o envelope do `events_outbox` e valida-o contra o contrato publicado com `jsonschema` — agregado `order`, o valor do **segundo** pagamento e `authn_ok` verdadeiro. `test_um_duplicado_sem_autenticacao_nao_publica`: sem `authn_ok`, a `payment_evt_payload` da `0035` recusa. O `test_o_mapa_e_exactamente_o_declarado` do KAM-055 passa a afirmar as nove linhas. A dívida **211** fica paga |
| 3 | KAM-050, regra 3: pagamento autenticado numa `cancelada` termina com o caso aberto (e o alerta) | **satisfeito**, por elos | O COM emite o `order.refund_requested` com `pagamento_apos_cancelamento` (os ensaios `regra 3: …` do KAM-050, sem alteração), e o PAY abre o caso com esse motivo: `os quatro motivos chegam a porta como vieram` no efeito e `test_um_motivo_fora_do_contrato_e_recusado` na porta, com o confronto da lista instalada contra o ficheiro do contrato (`test_os_motivos_da_porta_sao_os_do_contrato`). **Medido elo a elo e não numa corrida só**: a corrida pela fila real é o arnês do gate da Fase 0 (credor **KAM-108**, como a do KAM-055) |
| 4 | KAM-050, regra 4: segundo pagamento autenticado → `pagamento_duplicado` e o caso aberto | **satisfeito**, por elos | Os três elos, e o que faltava era o primeiro: o duplicado da **mesma** cobrança chega ao COM (critério 2), o COM marca a excepção e pede o reembolso (os três `regra 4: …` do KAM-050), e o PAY abre o caso (critério 1). O duplicado de uma **segunda** cobrança já chegava como `payment.confirmed`. O mesmo credor para a corrida única |
| 5 | KAM-060, critério 4: o duplicado cria a `refund_cases` e o sinal; o `detalhe` deixa de dizer `por_abrir` quando o caso existe; o 2.º pagamento nunca confirma a encomenda | **satisfeito** | A R-04 lê os casos que o PAY abriu (`SQL_ANOMALIAS_REEMBOLSOS`, a sétima leitura da fotografia) e casa cada duplicado com **um** caso, por tenant, cobrança e valor: `com o caso aberto, o sinal diz qual e (KAM-197)`, `um caso de outra cobranca, de outro valor ou de outro tenant nao conta`, `dois duplicados e um caso: so um deles fica com o caso` e a ordem invertida da fotografia. Pela costura: `LIGAÇÃO — o sinal de duplicado leva o caso que o PAY abriu (KAM-197)` mede que o caso lido da base chega ao `detalhe` que a porta escreve, com o controlo sem caso. **A abertura é assíncrona**, pelo que um sinal calculado antes do consumo diz `por_abrir` — e é verdade no instante em que se escreve; a janela do escritor não o reescreve. O 2.º pagamento não confirma: no COM é o ramo `duplicado` do `ramoDoPagamento`, que não transita |

| # | Definition of Done | Estado | O que se mediu |
|---|---|---|---|
| 1 | Critérios satisfeitos e demonstráveis, e as caixas do KAM-050 e do KAM-060 actualizadas | **satisfeito** | Os cinco acima. O critério 4 do KAM-050 e o critério 4 do KAM-060 passam a `satisfeito` nos blocos deles, com a evidência nomeada |
| 2 | Isolamento: RLS da `refund_cases` intacta; a abertura corre no tenant do envelope | **satisfeito** | Nenhuma política mexida (o X-05 do *gate* 6 passa: `Ran 83 tests` / `OK`). A porta lê a encomenda sob RLS — o `DEFINER` dá privilégio e não dá isolamento —, e `test_a_encomenda_de_outro_tenant_nao_abre_caso` recusa a encomenda de B no contexto de A e o tenant de B no contexto de A, com zero linhas em B; `test_sem_contexto_de_tenant_a_porta_nao_abre` falha fechado. O consumo define o `app.tenant_id` do envelope antes do efeito (`consumir` do KAM-006) |
| 3 | Pagamento só por evento autenticado: nada move dinheiro pela plataforma | **satisfeito** | A porta não chama o *ledger* nem toca na cobrança (critério 1, e a mutação `revisao 0051: a porta toca na cobranca` morre por isso). O efeito do PAY só chama a porta: o duplo de `payments.reembolsos.test.ts` recusa qualquer instrução sobre `payment_events`, `append_payment_event` ou `payment_charges`. O duplicado só chega ao COM autenticado |

**Um só dono, medido.** `test_o_papel_do_com_nao_abre_caso_pela_porta`: o `kamba_app` leva `42501`
na porta; `test_o_papel_do_com_nao_insere`: e na tabela. `test_kamba_app_nao_assume_outro_papel`
passa a incluir o `kamba_pay` — um `SET ROLE` dava ao COM a porta que o papel existe para lhe negar.

**Listas fechadas em que este ticket tocou**, todas com a entrada nova e a razão: o `ATRIBUTOS` do
bootstrap, o `PAPEIS` e o `VARIAVEL_DA_SENHA` da ligação, o `test_existem_os_nove_e_so_os_nove` e o
`test_so_o_batch_contorna_a_rls` do catálogo, a matriz do `test_privilegios` (o `kamba_pay` em todas
as tabelas, com as três de consumo por extenso e as três colunas da DLQ), o inventário de colunas e
de índices parciais, o `funcoes_permitidas` do X-05 com o `ci/secdef_allowlist.yaml` (oitava
entrada), o `MAPEAMENTO` do `test_fks_e_mapa`, o `CADEIAS_DAS_ANOMALIAS` (de seis a sete), o
inventário de segredos e as três listas de variáveis de papel (`gate_bd`, `ensaio_consumidores`,
`dr_simulacro`). **Sete mutações novas** no `../db/mutacoes.py`, e a quinta muta a **ligação** do
mapa e não um predicado.

**Uma alteração fora dos critérios, e declarada: o escritor do `pagamento_duplicado`.** Com o
mapeamento, o tipo passou a chegar ao COM como `payment.confirmed`, e o G6 do
`../packages/core-ts/src/pagamentos/gates.ts` devolve `duplo` **também** em `iniciada`, `falhada` e
`cancelada` — não só depois de paga. Numa `falhada` por valor divergente (F-02) a encomenda continua
em `aguarda_pagamento`, e o evento pagava-a sem o humano que o F-02 exige. O
`escritasDoVeredicto` passa a prescrever o `pagamento_duplicado` **só** nos `ESTADOS_DO_DUPLICADO`
(`paga`, `reembolso_pendente`, `reembolsada`); nos outros fica o facto (`pagamento_recebido`) e o
alerta do veredicto, como no `divergente` fora de `emitida`. Ensaio: `KAM-197: so depois de paga o
duplo escreve pagamento_duplicado` (`pagamentos.gates.test.ts`). **É a escolha conservadora e é
reversível**: se o fundador quiser que um pagamento sobre uma cobrança `cancelada` (uma tentativa
substituída, F-06) peça reembolso pela regra 3, é uma linha naquela lista.

**A revisão adversarial**, independente e sem acesso ao raciocínio do executor, sobre o diff e os
requisitos, com as mutações. Seis achados, cada um verificado contra o código antes de gerar
trabalho:

| # | O que ela encontrou | Veredicto | O que mudou |
|---|---|---|---|
| 1 | A mutação «a repetição que diverge passa» sobrevivia: o `AND` liga antes do `OR`, pelo que desligava só a comparação da encomenda, e o ensaio só variava o valor e o motivo | **CONFIRMADO** | O ensaio ganhou o subcaso `encomenda` (outra encomenda do mesmo tenant), e o comentário da mutação diz o que ela faz |
| 2 | O `duplo` não é só «depois de paga»: o G6 devolve-o em `iniciada`, `falhada` e `cancelada`, e numa `falhada` o `payment.confirmed` pagava a encomenda | **CONFIRMADO** | O escritor corrigido (parágrafo acima), e a prosa da `0051` e deste bloco que afirmava o contrário |
| 3 | A guarda do `downgrade` da `0051` não tinha ensaio nem mutação | **CONFIRMADO** | `TestDowngradeDa0051`: a recusa com um caso aberto por pedido e o ciclo sem casos (coluna, porta, mapa e privilégios do `kamba_pay` saem e voltam), mais a mutação que tira o `NO FORCE` |
| 4 | Prosa contra código: um nome de função que não existe, «um duplicado não autenticado continua sem evento» (é recusado) e o comentário de uma mutação | **CONFIRMADO** | Corrigidos |
| 5 | O `refund_case` de um sinal escrito antes do consumo fica `por_abrir` | **PLAUSÍVEL**, declarado | É a leitura do critério 5 escrita acima: o sinal é verdadeiro no instante em que se escreve, e a janela do escritor não o reescreve. Se o critério pedir a reescrita, é uma decisão sobre o ciclo de vida de um sinal (a `fraud_signals` não tem coluna de estado — dívida da `0039`), e volta ao fundador |
| 6 | O arranque do modo `reembolsos` não recusa subscrições **a mais** no mesmo `consumer` | **PLAUSÍVEL**, aceite | Um `consumer` partilhado com `payment.*` mandava esses eventos à DLQ com `tipo inesperado` — falha alta e não silenciosa. Fica escrito |

E o que ela investigou e **matou**: os privilégios do `kamba_pay` contra todo o SQL do caminho de
consumo (chegam, e não sobra nada), o isolamento da porta, a concorrência do `ON CONFLICT` sobre o
índice parcial, a reentrega F-01, as listas fechadas e o duplo dos ensaios em TypeScript, que lê o
texto da instrução.

### Handoff para Claude Code

```text
És o executor do ticket KAM-197 da KAMBÁ. Lê specs/EPIC-05_Pagamentos_Billing.md (blocos KAM-197 e
KAM-060) e specs/EPIC-04_Core_Comercio.md (bloco KAM-050, regras 3 e 4, com a verificação).
Objectivo: o PAY abre a refund_cases ao consumir order.refund_requested, com o papel dele e sem
reversão no ledger; mapear pagamento_duplicado no payment_outbox_map.
Regras: um dono só da refund_cases (o COM não escreve nela); idempotente; nada move dinheiro.
Testes: as regras 3 e 4 de ponta a ponta, duplicados x10, e o ledger sem linha nova.
```

---

## KAM-277 — O desenho do caminho de produto do pagamento com o ProxyPay: quem cria a cobrança, quem transita e quem reserva o stock

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 1 |
| Tipo | spike |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-055 |
| Bloqueia | KAM-278, KAM-279, KAM-281, KAM-284 |
| Responsável sugerido | Equipa de Comércio e Pagamentos |
| Documentos de referência | `../docs/tecnica/00_Arquitectura_Solucao.md`, `../docs/tecnica/02_Agent_Runtime_Verticais.md`, `../docs/tecnica/03_Core_Comercio.md` (§6.2, §12), `../docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md` (§4.1), `../docs/tecnica/06_Dados_Eventos_Analytics.md` (§5), `../docs/dividas-documentais.md` (37, 148, 198), `../packages/core-ts/src/pagamentos/`, `../db/migrations/versions/0055_billing_da_plataforma.py`, o bloco do KAM-267 |

### Contexto

Da primeira onda do ambiente real (KAM-270 a KAM-284): o fundador decidiu a 2026-12-01 um ambiente completo e sem simuladores, em `staging`, num k3s em servidores dele, com contas reais de teste, para validar a compra de ponta a ponta. Substitui, como caminho, o KAM-267 e o KAM-268, que ficam parados.

A análise do KAM-267 mediu, por leitura na `cf14541e`, o que se segue (**CONFIRMADO** por leitura):

- O canon tem **cinco** versões de quem emite a cobrança, e não três.
- Só o `kamba_app` e o lote podem criar uma cobrança de encomenda. O papel `kamba_pay` está barrado pela base (revisão `0055`).
- A reserva de stock na passagem a pagamento não tem chamador.
- O `commitReservation` não baixa a `stock_quantidade` (o comentário do `reserve.ts` diz-o, como **NÃO VERIFICADO** que desça), e a revisão `0033` não a inclui na concessão de `UPDATE` da aplicação.
- O `createOrder` não reserva, não pede cobrança e não transita; a rota `/internal/transition` existe.
- Não há `services/pay`, e o ProxyPay é só biblioteca.

A opção do caminho de produto desse texto foi escrita para a confirmação manual. Com o ProxyPay, a referência vem de fora, e a chamada e a transacção deixam de ser atómicas.

### Objectivo

Que o fundador receba opções para decidir a forma, antes de haver código, e que a decisão fique escrita.

### Critérios de Aceitação

- [x] **As opções, uma por uma**, com prós, contras, o que fica reversível, o que obriga a canon ou a esquema novo e uma recomendação. Respondem a: quem cria a cobrança; quem passa a encomenda a `aguarda_pagamento`; quem reserva o stock e o que acontece sem stock; com que papel corre o serviço de pagamentos; quem escreve o `stock_quantidade`; **quem baixa a quantidade ao consumir, e com que privilégio**; quem consome o `payment.reference_issued` para levar a referência ao cliente; e se a confirmação do dono (`confirmar_dono`) entra na primeira onda.
- [x] **O ProxyPay medido, e não a confirmação manual:** a ordem das chamadas, a falha de cada lado (referência pedida e base por gravar; base gravada e referência por pedir), a expiração, a repetição do *callback* e o pagamento depois de a reserva vencer, com ficheiro e linha.
- [x] **As cinco versões do canon comparadas** numa tabela, com a secção de cada uma, e o que a decisão obriga a emendar. Emendar o canon é do fundador.
- [x] **Nenhuma opção fica escolhida por este ticket.** A resposta do fundador, com a data, fica na secção «Decisões do fundador».
- [x] **Sem código.** Nada muda fora de documentos, e os linters ficam verdes.

### Detalhes Técnicos

- **Componentes:** nenhum; só documentos.
- **Esquema:** nenhum; o que cada opção pedir fica nomeado.
- **A dívida 37** do `../docs/dividas-documentais.md` regista a divergência entre o `../docs/tecnica/03` e o `../docs/tecnica/06`.

### Testes Requeridos

- Uma leitura por agente independente que tenta refutar cada medição.
- Os linters de documentação.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Opções para o fundador

Escritas a 2026-12-01 sobre a `publico/main` em `b4a559e3`, para o fundador decidir, e entregues à
coordenação antes de haver resposta. As respostas estão em «Decisões do fundador», abaixo. Nada correu
contra uma base nem contra a *sandbox*: são medições por leitura. As linhas citadas são as dessa ponta. Entre ela e a `f9c789c7`, base deste ramo, nada mudou em `services`,
`packages`, `libs`, `db`, `contratos`, `registry` nem `docs/tecnica`. A integração da `6f66b274` trouxe o
KAM-282, o KAM-283, o KAM-270, o KAM-273 e o KAM-274, e nenhum dos ficheiros de código que mudaram é citado aqui.

| Nome curto | Onde está |
|---|---|
| `rps.ts`, `verify.ts`, `reconcile.ts` | `../packages/core-ts/src/pagamentos/proxypay/` |
| `gates.ts`, `hooks.ts` | `../packages/core-ts/src/pagamentos/` |
| `consumo.ts`, `trabalho.ts`, `estados.ts` | `../packages/core-ts/src/eventos/` |
| `efeito.ts` | `../services/com/src/payments/` |
| `reserve.ts`, `expire.ts`, `consumers.ts`, `scheduler.ts`, `reservations/consultas.ts` | `../services/com/src/reservations/` |
| `create_order.ts`, `late_payment.ts` | `../services/com/src/orders/` |
| `adapters/medusa/index.ts` | `../services/com/src/adapters/medusa/` |
| `produtos.ts` | `../services/com/src/produtos/` |
| `handlers.py` | `../services/agr/src/kamba_agr/eventos/` |
| `0004`, `0027`, `0029`, `0032`, `0033`, `0035`, `0051`, `0052`, `0055`, `0065` | as revisões com esse número em `../db/migrations/versions/` |

#### O essencial, sem código

Hoje o cliente confirma o pedido e o pedido fica parado. Três coisas não têm quem as faça: guardar o stock,
pedir a referência ao ProxyPay, e pôr o pedido «à espera de pagamento». O que recebe o pagamento e marca o
pedido como pago já existe.

O ProxyPay muda uma coisa face à confirmação manual: **a referência nasce fora da nossa base**. Há sempre um
instante em que um lado sabe e o outro não. A ordem certa das chamadas decide se esse instante faz mal.

#### O que o ProxyPay faz, medido

##### A ordem das chamadas só pode ser uma

1. `POST /reference_ids` dá o número (`../packages/core-ts/src/pagamentos/proxypay/rps.ts:260-265`).
2. Gravar a cobrança **já com o número** (`rps.ts:266-272`).
3. `PUT /references/{número}` torna-o pagável, com `end_datetime` e a nossa chave `charge` (`rps.ts:277-286`).
4. Escrever o facto `referencia_emitida`, que passa a cobrança a `emitida` e publica o
   `payment.reference_issued` (`0032:836`, `0035:363`, `0035:391-400`).

A ordem inversa (gravar a cobrança sem número e pedi-lo depois) **não é possível sem migração**: nenhum papel tem
`UPDATE` na `payment_charges` e a função do *ledger* não escreve a `referencia` (`0029:457-459`, `0035:807-816`).
A memória de números que existe é só a dos ensaios; a de produção é a cobrança, e falta escrevê-la (`rps.ts:35-38`).

##### Se falhar a meio

| Onde falha | O que fica | Como se recupera |
|---|---|---|
| Resposta do `POST` perdida | Nada na base; um número que nunca foi pagável | Repetir pede outro número (`rps.ts:31-32`) |
| Número obtido, base por gravar | O mesmo: sem `PUT`, ninguém o paga | O mesmo |
| Base gravada, `PUT` perdido ou sem resposta | Cobrança `iniciada` com o número | Repetir faz o **mesmo** `PUT`; com outro valor ou prazo, recusa (`rps.ts:258-259`, `:492-503`) |
| `PUT` feito, facto por escrever | Referência pagável, cobrança `iniciada`, sem evento | Repetir: `PUT` igual e depois o facto. O facto repetido é recusado pela base (só `iniciada → emitida`, `0032:836`), pelo que se lê o estado antes |
| Prazo vencido antes de acabar | `iniciada` para sempre, e **bloqueia** outra cobrança da encomenda (`0029:187-192`, `:562-566`) | O adaptador recusa um prazo passado (`rps.ts:251-254`); a saída é `pagamento_rejeitado_provider → falhada` (`0029:1187-1188`) e uma tentativa nova |
| A base recusa a cobrança pelo tecto de confiança (*trigger* `payment_charges_dentro_do_tecto`, revisão `0065`): loja sem nível, ou valor acima do tecto | Número pedido e não pagável; encomenda `criada` com stock reservado | Repetir **não** resolve. O `createOrder` só confere o tecto manual (`create_order.ts:668-674`). O serviço confere antes do `POST` e trata a recusa como definitiva (KAM-278) |

O cliente **só recebe a referência a partir do facto**, pelo que nenhum destes casos lhe dá um número que a base
não conheça. Um pagamento sobre `iniciada` não confirma: fica só o registo (`gates.ts:71-75`, `:311-322`).

##### A repetição do *callback*

- O mesmo pagamento tem a mesma chave pelo *callback* e pela fila (`verify.ts:209-216`), e a base só aceita um
  `pagamento_recebido` por chave (`0029:908-912`). O G7 corre antes do G6, pelo que a reentrega sai «duplicado»
  e não «segundo pagamento» (`gates.ts:169-191`).
- **O recebido e a decisão têm de ir na mesma transacção.** Se o processo morrer entre os dois, a repetição lê
  «já registado» e o pagamento nunca confirma.
- **Reinício entre o 2xx e a escrita:** a entrega fica gravada, mas não se consegue verificar outra vez, porque a
  assinatura não se guarda (`hooks.ts:367-373`; `verify.ts:107-109`) e o caminho bom não marca a entrega como
  autenticada (`hooks.ts:355-356`). Quem a recupera é a fila do ProxyPay, de 5 em 5 minutos (`reconcile.ts:36-37`).
- **O 200 ao fim de 300 ms:** se o cofre demorar mais, responde-se 200 e a entrega fica em `erro`
  (`hooks.ts:97`, `:351-352`). Também só a fila a recupera.

##### A expiração

- O ProxyPay recusa pagamentos depois do `end_datetime`; não depende de cancelarmos (`rps.ts:394-398`, com a rota
  de cancelar **NÃO VERIFICADA**).
- **A consulta final nunca diz «não foi paga».** O `status()` só sabe responder `paga` ou `desconhecida`
  (`rps.ts:48-50`, `:300-323`), e o varrimento de reservas **adia** com `desconhecida` (`expire.ts:178-179`). Ligado
  assim, nenhuma reserva vencida devolve stock. Existe a peça certa, que lê a fila e depois o *ledger*
  (`reconcile.ts:300-311`), e ninguém a chama.
- **Uma reserva pedida pela porta do COM nasce sem confirmação** (`adapters/medusa/index.ts:764-769`,
  `reserve.ts:208-220`), e o varrimento trata-a como provisória: **liberta-a sem perguntar** (`expire.ts:198-200`,
  `:390-395`). Quem a confirma é o `fixarPrazo`, que espera um evento sem contrato (`consumers.ts:66-90`).
- O varrimento liberta a reserva e **não** passa a encomenda a `expirada`. Ninguém corre o varrimento hoje
  (`scheduler.ts:45-56`).

##### O pagamento depois de a reserva vencer

| Situação | O que acontece hoje |
|---|---|
| Encomenda `expirada`, cobrança `emitida` | Funciona: re-reserva e paga, ou paga com excepção se não há stock (`late_payment.ts:226-250`) |
| Encomenda `aguarda_pagamento` com a reserva já libertada | **Paga sem stock e sem excepção**: é o ramo normal, e consumir zero reservas devolve `ok` (`late_payment.ts:104-109`; `efeito.ts:403-412`) |
| Cobrança `expirada` | **Ninguém fica a saber.** O veredicto «tardio» escreve só o registo (`gates.ts:266-269`), esse tipo não publica evento (`0035:341-347`), e a seguir a fila do facilitador é limpa (`reconcile.ts:160-174`) |

Nada escreve `cobranca_expirada` hoje (`git grep` em `services`, `packages` e `libs`: zero escritores). **Enquanto
ninguém o escrever, a terceira linha não existe**, e as duas primeiras dependem da 9.

##### Stock

- Disponível é `stock_quantidade − stock_reservada` (`reservations/consultas.ts:118-121`). Ao reservar, o disponível
  **desce**; ao pagar, não muda, porque a reserva consumida fica a contar (`reserve.ts:243-247`). Isto é: o
  disponível já desce exactamente uma vez. O que fica errado é o **número que o dono vê**, que nunca desce
  (`produtos.ts:1091-1099`).
- Nenhum serviço escreve a `stock_quantidade`; a aplicação não tem esse privilégio (`0033:219-232`). Só a semente de
  dev, com o papel de lote (`../db/semente_dev.py:407-416`). Uma oferta `garantido` sem quantidade não se reserva, mas
  **a encomenda cria-se na mesma**, porque a verificação salta o nulo (`reserve.ts:463`).

#### As cinco versões do canon

| # | Onde | Quem pede a cobrança | Quem reserva | Quem passa a `aguarda_pagamento` |
|---|---|---|---|---|
| i | `../docs/tecnica/03` §6.2 (`:618`), §10.2 (`:897-910`), §12 (`:950-951`) | O COM, por `charge.requested` | O COM, antes | O COM, ao receber `charge.issued` |
| ii | `../docs/tecnica/06` §5 (`:142`, `:147`) | O PAY, ao ler `order.created` | O COM, ao ler `order.created` | O COM, ao ler `payment.reference_issued` |
| iii | `../docs/tecnica/04` §4.1 (`:158-159`) | O AGR chama o PAY (caso manual) | não diz | não diz |
| iv | `../docs/tecnica/02` §6.2 (`:336`) | A ferramenta `criar_pedido`, síncrona | A mesma ferramenta, no COM | não diz |
| v | `../docs/tecnica/00` (`:310-316`) | A TLS chama o PAY | A TLS chama o COM | não diz |

`charge.requested` e `charge.issued` não têm contrato (dívidas 37 e 198). O `payment.reference_issued` tem, mas
**sem a entidade**, que o cliente precisa para pagar (`../contratos/eventos/payment.reference_issued/v2.schema.json`).
A (ii) tem um defeito próprio: o PAY e a reserva leem o mesmo evento em paralelo, e o cliente podia receber uma
referência de um pedido sem stock.

#### 1. Quem cria a cobrança, e quem passa a encomenda a «aguarda pagamento»?

**1A. Por eventos que já existem, com o stock guardado antes (recomendada).** O COM guarda o stock ao criar a
encomenda. O serviço de pagamentos lê o `order.created` e pede a referência. O COM lê o `payment.reference_issued`
e transita, no mesmo consumidor que já trata os pagamentos.
- Prós: nenhum contrato novo. A referência só nasce com stock guardado. O ProxyPay em baixo não faz falhar a
  conversa: o pedido existe e a referência chega depois. Referência e pagamento da mesma encomenda passam na mesma
  fila, pela ordem, enquanto a referência não estiver em repetição.
- Contras: o cliente recebe a referência numa segunda mensagem. Toca no consumidor do dinheiro
  (`efeito.ts:274-280`, `estados.ts:81-84` e o espelho em Python). Se a leitura da referência estiver em
  repetição por um erro técnico, o pagamento espera 25 segundos (cinco esperas de 5 s) e vai para a DLQ como alarme grave, reprocessável (`consumo.ts:90`,
  `trabalho.ts:104-111`). Não serve as encomendas que esperam pelo dono (ver 8).
- Reversível: sim, tirando as duas linhas de subscrição do ambiente; o código fica.
- Canon/esquema: emenda ao `03`, `06`, `04`, `02` e `00` e ao dicionário («os dois eventos»); fecha as dívidas 37 e 198.
  Esquema nenhum. São duas linhas de subscrição por ambiente: o serviço ao `order.created` e o COM ao
  `payment.reference_issued`. Só entram pelo dono da base (`0004:423` dá só leitura ao lote), como configuração de
  implantação, porque dizem que consumidores estão implantados (dicionário §3.48).

**1B. Chamada directa, dentro da conversa (versões iii a v).** A ferramenta que cria o pedido chama o serviço de
pagamentos e espera a referência.
- Prós: uma mensagem só. A falha é visível no momento. Serve a confirmação do dono sem eventos novos.
- Contras: a conversa espera pelo ProxyPay (duas chamadas). Sem resposta, não se sabe se a referência existe, e o
  passo de retomar tem de ser construído. Caminho interno novo do AGR ou do COM para o serviço, e uma ferramenta de
  dinheiro a mais no AGR.
- Reversível: pouco, depois de o AGR depender dela. Canon: emenda ao `03` e ao `06`. Esquema nenhum.

**1C. Eventos novos, como o `03` escreve.** COM pede por `charge.requested`, PAY responde por `charge.issued`.
- Prós: o pedido diz explicitamente «já há stock, cobra isto até tal hora». Serve a confirmação do dono.
- Contras: **dois contratos novos**, com o *outbox*, o dicionário e o `06`. O `payment.reference_issued` passa a
  dizer quase o mesmo que o `charge.issued`. Atrasa a onda.
- Reversível: não na prática; um contrato publicado fica.

**1D. O ProxyPay dentro do COM, sem serviço.**
- Prós: menos peças. Contras: põe a chave da loja e a saída para o facilitador no processo do comércio, contra a
  separação do canon, e contradiz o KAM-278, que é um serviço. Reversível, com trabalho.

#### 2. Quem reserva, e quando?

**2A. O COM, na mesma transacção que cria a encomenda (recomendada).**
- Prós: ou há encomenda com stock, ou não há encomenda. Duas pessoas na última unidade: uma ganha, a outra ouve
  «esgotado» na hora. Usa a reserva que já existe, sem mudar a base.
- Contras: guarda stock desde a confirmação e não desde a referência, como o `03:670` diz («ao emitir cobrança»). Se
  o serviço de pagamentos estiver parado, o stock fica preso até alguém o libertar (ver 9). O recibo da encomenda tem
  de ser fechado como falhado quando não há stock, senão o cliente fica dois minutos sem conseguir repetir.
- Reversível: sim. Canon: uma linha do `03` §6.4. Esquema nenhum.

**2B. O COM, ao receber a referência.** O cliente pode ter na mão a referência de um pedido sem stock. Não recomendo.

**2C. O serviço de pagamentos pede a reserva ao COM antes de emitir.** Cumpre o `03` à letra, e acrescenta uma rota e
uma chamada entre serviços. Só faz sentido com a 1B.

#### 3. E sem stock?

**3A. Não se cria a encomenda: «esgotado» (recomendada).** O código e o aviso já existem (`OUT_OF_STOCK`). Nada a
limpar. Inclui a oferta `garantido` sem quantidade declarada, que hoje passa.
**3B. Cria-se e cancela-se.** Fica registo da procura; mais um pedido cancelado e um evento por cada tentativa.
**3C. Cria-se e espera pelo dono.** Pede a confirmação do dono, que não tem eventos (ver 8).
Todas reversíveis; nenhuma pede esquema.

#### 4. Com que papel de base corre o serviço de pagamentos?

Hoje o papel `kamba_pay` está barrado por desenho: não pode criar cobranças de encomenda nem escrever no *ledger*
delas (`0055:1080-1086`, `:866-872`). O desenho do KAM-053 diz que quem escreve é o papel da aplicação
(`hooks.ts:33-36`).

**4A. O da aplicação para cobrar e escrever, e o estreito dos *callbacks* para os receber (recomendada, só
`staging`).** `kamba_app` (`0029:1788`, `:1968-1969`) e `kamba_pay_hooks` (`0029:1796-1799`, `:1922-1925`).
- Prós: **nenhuma migração**. É o que o código descreve. Cobranças e *ledger* continuam só pela função da base.
- Contras: o serviço novo vê, no tenant em que está, mais tabelas do que precisa. A lista de contas a reconciliar
  atravessa lojas: em `staging` vem da configuração; com muitas lojas pede o papel de lote.
- Reversível: sim, é configuração. Condição: **rever antes de `prod`**, com um ticket da 4C.

**4B. Alargar o `kamba_pay`.** Uma migração que mexe em privilégios e **desfaz** a separação entre a facturação da
KAMBÁ e o dinheiro das lojas. Não recomendo.

**4C. Um papel novo, só para cobranças de encomenda.** O mais apertado. Pede migração, `bootstrap` e as listas
fechadas do gate 8. Certo para `prod`; atrasa a primeira onda sem ganho numa loja fictícia.

#### 5. Quem escreve a quantidade em stock?

**5A. Só o comando que monta a loja de `staging`, com o papel de lote (recomendada).** O mesmo que a semente de dev já
faz. Sem migração. Contra: o dono ainda não declara stock pelo painel (hoje também não: `produtos.ts:1006-1012`).
Reversível.
**5B. Também o dono, pelo painel.** É o produto certo e tem credores antigos (KAM-043/049). Pede o privilégio para a
aplicação, uma **migração**, e decidir o que significa um número absoluto com vendas em curso. Proponho ticket
próprio, fora da onda.
**5C. Também o stock da publicação (KAM-231).** Igual à 5B no privilégio. Vai com ela.

#### 6. Quem baixa a quantidade ao vender, e com que privilégio?

**6A. Ninguém, como hoje.** O disponível já está certo (desce uma vez, na reserva). Sem migração.
- Contra: o dono vê «10» depois de vender 3, e os reservados acumulam vendidos. Quando a 5B chegar, um dono que
  conte as 7 que tem e escreva «7» fica com 4 disponíveis.
**6B. Uma função da base que só subtrai, na mesma transacção que consome as reservas (recomendada).** Baixa a quantidade
e os reservados do mesmo número; o disponível não mexe e o número do dono fica certo.
- Privilégio: a aplicação recebe só `EXECUTE` nessa função; não ganha escrita livre da coluna. A função só desconta
  reservas da encomenda que acabaram de passar a consumidas, e repeti-la não desconta outra vez. O molde existe: é o da
  função do *ledger*.
- Contras: **uma migração com privilégio** (vaga e lista fechada do gate 8).
- Reversível: a migração desce; o que já foi descontado não se repõe sozinho.
- Canon: emenda ao dicionário §3.46 (`:3399`, `:3469`).
**6C. Dar à aplicação escrita na coluna.** Migração menor, e qualquer código da aplicação passa a poder subir ou descer
stock. Não recomendo.
**6D. Coluna nova «vendida».** Mais legível, mais esquema e canon. Não é preciso agora.

#### 7. Quem leva a referência ao cliente?

**7A. O AGR, com o `payment.reference_issued` como aviso, e os números lidos no COM (recomendada).** O evento acorda o
AGR; a entidade, a referência, o valor, o prazo e o contacto vêm de uma leitura no COM, com proveniência (ADR-007).
- Prós: contrato intacto. Os números vêm da cobrança e não do evento, o que também evita a dívida 200 (o valor do
  evento não é conferido). A mesma leitura dá o `contact_id`, sem telefone.
- Contras: uma rota interna nova no COM. Uma revisão **de dados** com a subscrição (como a `0052`, porque as do AGR saem do
  `registry/`), que ocupa vaga e corre em todos os ambientes; em `prod` nunca dispara, porque nada emite o evento. O texto fixo do AGR hoje proíbe números
  (`handlers.py:42-47`): é o bloco novo que o KAM-284 já manda trazer ao fundador. O `handlers.py:162-173` levanta
  enquanto o contacto não se ligar.
- Reversível: sim.
**7B. Uma versão 3 do evento, com a entidade.** Contrato novo, e continua a faltar o contacto.
**7C. A resposta da própria conversa.** Só existe com a 1B.

#### 8. A confirmação do dono entra na primeira onda?

**8A. Não (recomendada).** A loja de `staging` só tem ofertas `garantido`, e o serviço **recusa** cobrar uma encomenda
com `confirmacao_dono` diferente de `nao_aplicavel`, com ensaio. É preciso dizê-lo: o `order.created` sai também para
essas encomendas, **sem** dizer que esperam pelo dono (o contrato não tem o campo, apesar do que o `03:946` dizia), e o `03:741`
proíbe a referência antes do «sim».
- Contra: fica por provar, e o guião do KAM-281 di-lo. Reversível.
**8B. Sim.** Com a 1A pede três contratos novos (`order.owner_confirmation_requested`, `owner_confirmed`,
`owner_rejected`) e a pergunta ao dono, que também não existe. Com a 1B pede só a pergunta. Aumenta a onda.

#### 9. A expiração automática entra na primeira onda?

Esta pergunta não está no bloco; saiu da medição, e sem ela a 2 e a 3 ficam com uma ponta solta.

**9A. Não (recomendada).** Nenhum processo liberta reservas nem escreve `cobranca_expirada`. A referência leva prazo
curto (24 h) e o ProxyPay fecha-a sozinho. Um pagamento que chegue tarde encontra a reserva e a cobrança
`emitida`, e confirma, enquanto ninguém libertar a reserva à mão.
- Prós: as duas situações más da tabela do pagamento tardio não acontecem enquanto ninguém libertar à mão. Nada novo a construir.
- Contras: um pedido por pagar prende o stock da loja de teste; liberta-se repondo a loja (a limpeza do KAM-276), e só
  depois do fim da referência mais a folga, ou com a encomenda passada a `expirada` na mesma operação. O KAM-281
  lista-o como não provado. Precisa de ticket antes de `prod`.
- Reversível.
**9B. Sim.** Um processo que reconcilia primeiro e, na mesma transacção, liberta a reserva **e** passa a encomenda a
`expirada`; e o tardio sobre cobrança `expirada` passa a publicar um evento. Pede serviço, desenho e provavelmente
migração do mapa de eventos. É um ticket grande.

#### O que as recomendadas obrigam a emendar

| Documento | Emenda | Onde fica |
|---|---|---|
| `../docs/tecnica/03` §6.2, §6.4, §10.2 e §12 | A reserva é na criação da encomenda; o `charge.requested` e o `charge.issued` saem a favor do `payment.reference_issued` | Neste PR |
| `../docs/tecnica/03` §6.3 (passo 3), §7.3 e §12 (o `order.created`) | A *saga* reserva; a confirmação do dono fica fora da primeira onda; o contrato não leva a `confirmacao_dono` | Neste PR, com a segunda autorização |
| `../docs/tecnica/06` §5 | O COM reserva ao criar, e não ao ler o `order.created` | Neste PR |
| `../docs/tecnica/04` §4.1, `../docs/tecnica/02` §6.2 e `../docs/tecnica/00` §7 | Quem pede a cobrança é o serviço, por evento | Neste PR |
| Dicionário: o consumidor do COM lê três eventos e não dois | Descreve código que não existe | **KAM-279** |
| Dicionário §3.46: a função da 6B | Vai com a migração | **KAM-279** |
| Dívida 37 (só a parte de quem emite) e dívida 198 | A 198 fica paga; a 37 fica aberta, com a parte paga escrita | Neste PR |
| Dívida 148 | Fecha com o serviço | **KAM-278** |

#### Como se mediu

Os comandos, na ponta citada, e o que deram. Os de leitura são `git show b4a559e3:<ficheiro>` na linha citada.

| Comando | Saída |
|---|---|
| `git grep -nE "cobranca_expirada" -- services packages libs` | Uma linha, num ensaio (`pagamentos.gates.test.ts:317`): nenhum escritor |
| `git grep -nE "UPDATE .*payment_charges" -- services packages libs` | Vazia |
| `git grep -n '"activa"' -- packages/core-ts/src services` | Uma linha: `reconcile.ts:231` |
| `git grep -nE "reserveStock\|reservar\(" -- services/com/src/orders` | O único chamador é o `late_payment.ts:178` |
| `git grep -n '"payment.failed"' -- services packages libs` | O emissor (`efeito.ts:371`), os contratos gerados e ensaios: nenhum consumidor |
| `git grep -n 'payment.reference_issued' -- services packages libs` | Os contratos gerados e nada mais: nenhum consumidor |

### Decisões do fundador

| Data | Autor | Pergunta | Decisão |
|---|---|---|---|
| 2026-12-01 | O fundador (respondida no chat da coordenação, e trazida por ela) | 1. Quem cria a cobrança e quem transita | **1A:** o serviço de pagamentos lê o `order.created`; o COM transita ao ler o `payment.reference_issued`. Nenhum contrato novo. O cliente recebe a referência em segunda mensagem |
| 2026-12-01 | O fundador (idem) | 2. Quem reserva, e quando | **2A:** o COM, na transacção que cria a encomenda |
| 2026-12-01 | O fundador (idem) | 3. Sem stock | **3A:** não se cria a encomenda, «esgotado», também na oferta `garantido` sem quantidade declarada |
| 2026-12-01 | O fundador (idem) | 4. O papel do serviço | **4A:** `kamba_app` para cobrar e escrever, `kamba_pay_hooks` para receber, **só em `staging`**. Revê-se antes de `prod` |
| 2026-12-01 | O fundador (idem) | 5. Quem escreve a quantidade | **5A:** só o comando que monta a loja de `staging`, com o papel de lote |
| 2026-12-01 | O fundador (idem) | 6. Quem baixa a quantidade | **6B:** uma função da base que só subtrai, na transacção que consome as reservas. É a única migração **de esquema** que sai deste desenho; a 7A pede ainda uma revisão de dados |
| 2026-12-01 | O fundador (idem) | 7. Quem leva a referência ao cliente | **7A:** o AGR, com o `payment.reference_issued` como aviso e os números lidos no COM |
| 2026-12-01 | O fundador (idem) | 8. A confirmação do dono | **8A:** fora da primeira onda |
| 2026-12-01 | O fundador (idem) | 9. A expiração automática | **9A:** fora da primeira onda. Um pedido por pagar prende o stock da loja de teste |
| 2026-12-01 | O fundador (idem, depois da revisão adversarial) | As migrações | **Aceita as duas:** a de esquema da 6B e a revisão de dados da 7A |
| 2026-12-01 | O fundador (idem) | Mais três emendas ao `03` | **Autoriza** o §6.3 (passo 3), o §7.3 e, no §12, o `confirmacao_dono` do `order.created`. Só texto, sem mudar contrato |

Foram aceites as nove recomendadas. Com as nove, ao fundador foi dito: uma migração (6B), nenhum contrato novo, as emendas de
texto a cinco documentos do canon, a referência em segunda mensagem, o pedido por pagar a prender o stock de teste e
a revisão dos papéis antes de `prod`.

**Corrigido depois da resposta**, pela revisão adversarial de 2026-12-01, e devolvido à coordenação. O texto das
opções, acima, já leva a correcção. O fundador respondeu ao primeiro ponto:

- **«Uma migração» era curto.** A 6B é a única de esquema, e a 7A pede uma revisão **de dados**, que também ocupa vaga. A
  opção 7A já a nomeava; o resumo que foi ao fundador não. **Aceites as duas**, na tabela acima.
- **A 9A dizia que as duas situações más «não podem acontecer».** Não acontecem enquanto ninguém libertar uma reserva à
  mão com a referência ainda pagável. A regra de limpeza fica no KAM-276 e no KAM-281.
- **Faltava o tecto de confiança**, que a base confere na cobrança. Na loja de `staging` o comando do KAM-276 semeia o
  nível, pelo que não muda a primeira onda.
- **A ordem na fila** entre a referência e o pagamento não vale durante uma repetição.

**Dois credores por abrir**, que a coordenação abre com o número dela (este ticket não toma número):

1. **O papel do serviço de pagamentos antes de `prod` (4C).** Um papel só para cobranças de encomenda, com migração,
   `bootstrap` e as listas fechadas do gate 8. Depende do KAM-278, e nenhum serviço de pagamentos corre em `prod`
   antes dele.
2. **A expiração automática (9B).** Um processo que reconcilia primeiro e, na mesma transacção, liberta a reserva e
   passa a encomenda a `expirada`; o pagamento tardio sobre cobrança `expirada` passa a publicar um evento. Revê
   também a regra dos dois minutos do `../docs/tecnica/03` §6.2, que este PR deixa como está e que, ligada com a
   1A, libertaria o stock de um pedido cuja referência ainda pode nascer. Depende do KAM-278 e do KAM-279, e é
   condição para `prod`.

**Emendado com a segunda autorização:** o `../docs/tecnica/03` no §6.3 passo 3 (a *saga* reserva), no §7.3 (o diagrama,
e a nota de que fica fora da primeira onda) e no §12 (o `order.created` sem `confirmacao_dono`). Como o serviço de
pagamentos sabe que o dono confirmou fica por decidir, com a 8.

**O que sobra por emendar**, e que fica ao ticket que executa:

- O dicionário, onde diz «dois eventos», o credor do `charge.requested` e a vida da reserva provisória: **KAM-279**.
- Os blocos antigos que ainda nomeiam o `charge.requested` (o KAM-045 e o KAM-046 no EPIC-04, o KAM-055 neste e o KAM-267 no
  EPIC-08) são registo do que era verdade então, e não se reescrevem.

### Verificação dos Critérios de Aceitação

Oito caixas (5 critérios e 3 linhas de DoD), **oito marcadas**. Medido no ramo `feature/KAM-277-pagamento-proxypay`
sobre a base `f9c789c7`, a 2026-12-01, e outra vez depois de integrar a `6f66b274`. É um *spike* que desenha e não implementa.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | As opções, uma por uma, com prós, contras, reversibilidade, canon ou esquema e recomendação | **satisfeito** | «Opções para o fundador»: nove perguntas. As oito do critério (1 a 8) mais a expiração automática (9), que a medição obrigou a perguntar. Cada uma tem a recomendação marcada | — |
| 2 | O ProxyPay medido, com ficheiro e linha | **satisfeito** | «O que o ProxyPay faz, medido»: a ordem das chamadas, as seis falhas a meio (as duas do critério e quatro vizinhas), a expiração, a repetição do *callback* e o pagamento tardio. Por leitura; a *sandbox* não se tocou | **KAM-278** (a *sandbox*) |
| 3 | As cinco versões do canon numa tabela e o que a decisão obriga a emendar | **satisfeito** | «As cinco versões do canon», com secção e linha, e a tabela «O que as recomendadas obrigam a emendar». O fundador autorizou as emendas dessa lista, e depois as três do `03` | — |
| 4 | Nenhuma opção escolhida por este ticket; a resposta na secção «Decisões do fundador» | **satisfeito** | As nove linhas das perguntas, de 2026-12-01, e as duas da segunda resposta. O texto que foi ao fundador recomendava e não escolhia, e chegou-lhe pela coordenação | — |
| 5 | Sem código; linters verdes | **satisfeito** | `git diff --name-only refs/remotes/publico/main` só lista `docs/`, `specs/` e a nota do piso no `tools/lint_bloco/lint.py`. O piso do `lint_bloco` fica em 106: mediram-se **213** emparelhados na árvore da integração, e `213 // 2` são 106. Os linters de documentação saem com 0 | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição registados | **satisfeito** | «Como se mediu», e cada afirmação com ficheiro e linha. A revisão adversarial, num agente independente, voltou a correr os seis comandos de `git grep` (saídas iguais), abriu as linhas citadas e devolveu treze achados, aplicados antes da fusão; os que tocam no que o fundador leu estão em «Corrigido depois da resposta» | — |
| 2 | Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado | **satisfeito** | `scan_secrets` a 0, e a revisão adversarial procurou-os no *diff* | — |
| 3 | Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número | **satisfeito** | O *diff* não traz nenhum | — |

### Handoff para Claude Code

```text
És o executor do ticket KAM-277 da KAMBÁ (o desenho do pagamento com o ProxyPay).
Lê specs/EPIC-05_Pagamentos_Billing.md (bloco KAM-277), docs/tecnica/03_Core_Comercio.md, docs/tecnica/04_Pagamentos_Liquidacao_AntiFraude.md, docs/tecnica/06_Dados_Eventos_Analytics.md e o bloco KAM-267.
Objectivo: opções ao fundador sobre quem cria a cobrança, quem transita e quem reserva.
Regras: não escolhes; sem código; cada afirmação com ficheiro e linha.
Testes: a refutação independente e os linters.
```

---

## KAM-278 — O serviço de pagamentos em `staging`: o *callback* na borda, o ProxyPay em *sandbox* e a saída de rede

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | L |
| Dependências | KAM-277, KAM-056, KAM-273, KAM-271, KAM-272, KAM-276, ext:KAM-103 |
| Bloqueia | KAM-279, KAM-280, KAM-281, KAM-288, KAM-289, KAM-297, KAM-318, KAM-405 |
| Responsável sugerido | Equipa de Comércio e Pagamentos (com Plataforma/SRE) |
| Documentos de referência | `../packages/core-ts/src/pagamentos/hooks.ts`, `../packages/core-ts/src/pagamentos/proxypay/`, `../packages/core-ts/src/pagamentos/registo.ts`, `../infra/compose/caddy/Caddyfile`, `../infra/egress/proxy-saida.yaml`, `../tools/compose_prod/README.md`, o bloco do KAM-056 |

### Contexto

Da primeira onda do ambiente real (KAM-270 a KAM-284): o fundador decidiu a 2026-12-01 um ambiente completo e sem simuladores, em `staging`, num k3s em servidores dele, com contas reais de teste, para validar a compra de ponta a ponta. Substitui, como caminho, o KAM-267 e o KAM-268, que ficam parados.

O adaptador ProxyPay existe (`../packages/core-ts/src/pagamentos/proxypay/`), e nenhum processo o arranca. O `POST /hooks/pay/{provider}/{webhook_token}` existe como *handler* e não é montado em serviço nenhum. As *flags* nascem desligadas, e o FQDN do facilitador não está na lista de saídas (**CONFIRMADO** por leitura e `git grep` na `da470668`). Um serviço novo em `prod` é decisão do fundador.

As chaves da *sandbox* pedem-se à TimeBoxed pelo fundador. O código avança sem elas, e o ticket fecha com elas.

### Objectivo

Que um serviço de pagamentos em `staging` crie uma referência na *sandbox* do ProxyPay e receba o *callback* assinado pela borda, na forma que o KAM-277 decidir.

### Critérios de Aceitação

- [ ] **O serviço corre no *compose* e no manifesto de `staging`**, saudável, com a imagem e a sonda do padrão da casa. Não existe no *compose* de `prod`, e um ensaio confere-o.
- [x] **A conta ProxyPay da loja nasce por comando**, sobre a loja do KAM-276, com a chave e o *token* do *webhook* no cofre. O comando não imprime nenhum dos dois, e recusa `prod` e `dev`.
- [x] **O *callback* é servido** no caminho do *handler*, só pela borda de `staging`, com o *token* no caminho e a assinatura do corpo bruto. Assinatura ou corpo inválidos respondem 401; um *token* que não resolve responde 404, com o corpo uniforme do `hooks.ts`. Nenhum deixa linha no *ledger*, e a entrega fica no *inbox* como a tabela prevê.
- [x] **O *worker* avalia G2 a G7** e escreve pela porta do *ledger*, com o papel que a decisão do KAM-277 der. Valor diferente, referência desconhecida e pagamento tardio têm ensaio cada um. Um processo que reinicia entre o 2xx e a escrita não perde a entrega. O `payment.confirmed` sai com o `produtor` preenchido.
- [x] **A idempotência:** o mesmo *callback* duas vezes produz um só facto no *ledger* e um só evento.
- [x] **O reforço da confirmação, conforme a L-40 do registo interno de segurança.** O detalhe lê-se lá e não se escreve aqui, no PR nem na evidência; o ensaio e a correcção vão num só *commit*, e a evidência de antes da correcção fica no registo interno. *(Decisão do fundador de 2026-12-02.)*
- [x] **Um pagamento que o adaptador não lê não pára os outros:** a reconciliação lê pagamento a pagamento, e o ilegível dá alerta, nunca é reconhecido e a volta conta como não limpa; o *callback* com essa forma também não se perde. Um ensaio com cinco pagamentos legíveis e um ilegível (valor como número, hora sem fuso) prova que os cinco se processam. *(Medido pelo KAM-267 na `0b47a606`; decisão reversível da coordenação.)*
- [ ] **As formas que só a *sandbox* mostra ficam medidas:** a primeira coisa feita com as chaves é criar, tornar pagável, simular o pagamento e consultar os pagamentos, com o corpo redigido no bloco. O identificador da entidade com zero à esquerda, o valor e a comissão como número, a hora sem fuso ou noutro fuso e uma validade dada só ao dia ficam tratados ou recusados com ensaio. *(Medido pelo KAM-267; decisão reversível da coordenação.)*
- [ ] **A saída é só para a *sandbox*:** a lista de `prod` não muda, e o `git diff` dela é vazio; a de `staging`, própria, acrescenta só o FQDN da *sandbox*. Mede-se de dentro do contentor que o da *sandbox* abre e o de produção não. A separação das listas é um desvio listado no KAM-270.
- [ ] **A *sandbox* responde:** uma referência cria-se, aparece na consulta, e o *mock* de pagamento da *sandbox* produz o *callback* que fecha o passo. Sem chaves, este critério fica por marcar, com os ensaios contra um servidor local a cobrir a mecânica.
- [x] **As *flags* continuam desligadas por omissão**, e só a configuração de `staging` as liga.
- [x] **O papel de base do serviço** é o que o KAM-277 decidir. Uma mudança de privilégios pede vaga de migração.
- [x] **O comando que cria a conta em `teste_sandbox_ok` tem duas travas independentes**, como a semente de `dev`: a variável do ambiente e outra coisa que a variável não diga. Recusa antes de abrir ligação, com um ensaio por ambiente e um por trava. Sem ele, a linha (q) do ADR não entra. *(Decisão reversível da coordenação, pelo §4.2 do `../docs/adr/ADR-L013-ambiente-de-validacao.md`.)*
- [x] **O *compose* de `prod` não monta nem refere nenhum ficheiro de `staging` deste ticket** (a borda, as saídas e a configuração do serviço): um ensaio falha se nomear um deles, com canário. Se outro ticket já tiver criado o ensaio, este acrescenta os seus ficheiros. *(Decisão reversível da coordenação, pelo §4.2 do `../docs/adr/ADR-L013-ambiente-de-validacao.md`.)*
- [x] **Nada muda em `prod`, nem nos ficheiros que o *compose* de prod monta.** O `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml infra/compose/docker-compose.prod.yml infra/compose/caddy infra/compose/envoy infra/egress/proxy-saida.yaml llm/aliases.yaml llm/litellm.config.yaml` sai vazio. O que `staging` precisar de diferente vai para um ficheiro próprio de `staging`; o que tiver de ser comum vai ao fundador, pela coordenação, antes do código.

### Detalhes Técnicos

- **Componentes:** um serviço novo, `core-ts` só onde a montagem obrigar, a borda e as listas de saídas.
- **Esquema:** nenhum sem vaga de migração.
- **O que o KAM-277 decidiu** (fundador, 2026-12-01), para este ticket: o serviço lê o `order.created` (1A) e recusa
  uma encomenda com `confirmacao_dono` diferente de `nao_aplicavel`, com ensaio (8A); a referência leva 24 h (9A); corre
  com `kamba_app` para cobrar e escrever e `kamba_pay_hooks` para receber, **só em `staging`** (4A). Antes de `prod` o
  papel revê-se (4C), por um ticket que a coordenação abre. O `pagamento_recebido` e o facto que o decide
  (`pagamento_confirmado` ou outro) escrevem-se na mesma transacção.
- **O tecto de confiança** (revisão `0065`) recusa a cobrança de uma loja sem nível ou de um valor acima dele, e repetir não
  resolve: o serviço confere-o antes do `POST`, e o bloco diz o que faz com a recusa definitiva.
- **A reconciliação não veria conta nenhuma:** o `reconcile.ts:231` compara com `"activa"`, que não existe no domínio da
  base; o valor é `'ativo'` (revisão `0027`); os ensaios usam a mesma palavra e passam. Corrige-se aqui, com um ensaio que leia o estado
  da base.
- **A verificação do *callback* pede a referência da chave:** o *handler* entrega a conta sem ela (`hooks.ts:138-145`) e o
  adaptador precisa dela (`rps.ts:346-361`). Lê-se com o papel da aplicação, depois de resolver o *token*.
- **O serviço novo em `prod`** não se decide aqui. Nada do que se faz o liga.
- **A cobertura:** o código novo cai no estrato do caminho dele em `ci/thresholds.yaml`. Excluir um caminho da medição é do fundador.
- **Fora do âmbito:** a AppyPay, o GPO próprio e o reembolso.

### Testes Requeridos

- Assinatura, corpo alterado e *token* desconhecido.
- Valor, referência e pagamento tardio.
- O reinício entre o 2xx e a escrita.
- A repetição do *callback*.
- A saída medida de dentro do contentor.
- A *sandbox* real, quando houver chaves.
- O reforço da confirmação, e o pagamento ilegível no meio de cinco legíveis.
- As duas travas do comando, e o *compose* de `prod` sem ficheiros de `staging`.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Verificação dos Critérios de Aceitação

Dezoito caixas (15 critérios e 3 linhas de DoD), **treze marcadas**. Medido no ramo `feature/KAM-278-servico-de-pagamentos`
sobre a base `70eb0c14`, a 2026-12-02, na máquina de desenvolvimento; o detalhe e os comandos estão em
`../docs/evidencia/KAM-278.md`. **Nada correu no nó de `staging` nem tocou na *sandbox*:** não há chaves.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | O serviço no *compose* e no manifesto, saudável; fora de `prod`, com ensaio | **parcial** | `services/pay/` no *compose* de `staging` e em `infra/k3s/staging/manifestos/pay.yaml`, gerado (`k3s_staging: conforme`); a imagem constrói e a sonda do *compose* responde 200 com `service: pay`; fora de `prod` pelo `TestProdNaoRefereStaging`. **Falta** o serviço saudável na pilha a correr, que pede o nó | o primeiro `aplicar` no nó, com a autorização do utilizador |
| 2 | A conta nasce por comando, com a chave e o *token* no cofre, sem os imprimir; recusa `prod` e `dev` | **satisfeito** | `db/loja_staging.py conta-proxypay`, `TestContaProxyPay` e três ensaios da `TestBase`; o cofre de `staging` é o Secret do nó (KAM-294): o *token* gera-o o `segredos` lá, e a chave entra pelo mesmo comando, de terceiros | — |
| 3 | O *callback* servido só pela borda de `staging`; 401, 404 uniforme, nenhum facto | **satisfeito** | A rota `/hooks/pay/*` no `Caddyfile` de `staging`, conferida contra o código pelo `TestBorda`; os três códigos no `callback.test.ts` | — |
| 4 | G2 a G7 pela porta, com o papel decidido; valor, referência e tardio; o reinício; o `produtor` | **satisfeito** | `services/pay/src/worker.ts`; `callback.test.ts` (um caso por veredicto, o reinício reposto pela fila, e a repetição por `23505`); `TestWorker` contra PostgreSQL com `produtor = pay`. | — |
| 5 | O mesmo *callback* duas vezes: um facto, um evento | **satisfeito** | `callback.test.ts`; o `23505` da outra via no `TestWorker` | — |
| 6 | O reforço da confirmação (L-40) | **satisfeito** | Os dois *commits* `fix(KAM-278): o reforço da confirmação (L-40)`, cada um com o seu ensaio e a sua correcção; a evidência de antes e de depois está no registo interno. Confirmado pela coordenação a 2026-12-02 | — |
| 7 | Um ilegível não pára os outros | **satisfeito** | `entradasPorReconhecer` no `rps.ts` e o `reconcile.ts`; cinco legíveis e dois ilegíveis (valor como número, hora sem fuso); o *callback* com essa forma fica em `erro`, com alerta, e a fila não o reconhece | — |
| 8 | As formas que só a *sandbox* mostra | **parcial** | Tratadas ou recusadas com ensaio (`pagamentos.proxypay.formas.test.ts`); **falta** o corpo real da *sandbox* | chaves do fundador |
| 9 | A saída só para a *sandbox*, medida de dentro do contentor | **parcial** | `saidas.yaml` de `staging` com um FQDN a mais; `git diff` da lista de `prod` vazio; o `envoy` gerado, num contentor, dá 200 à *sandbox* e 403 à produção do facilitador, e o de `prod` 403 aos dois. **Falta** a medição de dentro do contentor do `pay`, no cluster: está escrita no `tools/k3s_staging/ensaio.py` (`saidas()`) e não correu | o `ensaio.py` no nó, com a autorização do utilizador |
| 10 | A *sandbox* responde | **por marcar** | Sem chaves. A mecânica coberta contra o servidor local (critérios 3 a 5 e 7) | chaves do fundador |
| 11 | As *flags* desligadas por omissão; só `staging` as liga | **satisfeito** | `config.test.ts`; a única linha `KAMBA_PAY_PROXYPAY_ENABLED: "true"` está no *compose* de `staging` | — |
| 12 | O papel do serviço é o decidido | **satisfeito** | `kamba_app` e `kamba_pay_hooks` (4A), sem migração; o `kamba_pay_hooks` não lê a `credenciais_ref` (`TestConta`) | — |
| 13 | O comando com duas travas, um ensaio por ambiente e por trava | **satisfeito** | As travas do comando da loja; `TestContaProxyPay` (valores de `prod` e `dev`, cluster de `prod` e `dev`) e o passo de dentro | — |
| 14 | `prod` não refere ficheiro de `staging` deste ticket, com canário | **satisfeito** | `TestProdNaoRefereStaging` acrescentado com o serviço (`services/pay/`, `KAMBA_PAY_`); a borda e as saídas de `staging` já estavam nas recusas do KAM-273 e do KAM-272 | — |
| 15 | Nada muda em `prod` | **satisfeito** | O `git diff --name-only` do critério sai vazio | — |

**A recusa definitiva** (o detalhe que os «Detalhes Técnicos» pedem): uma encomenda que espera pelo dono, uma loja sem
conta que possa cobrar, ou sem nível de confiança ou acima do tecto, **não pede número**. O evento consome-se, sai o
alerta `pay_cobranca_recusada_<motivo>`, e a encomenda fica `criada` com o stock reservado; a expiração é do KAM-289.

**A reconciliação** corrige o `"activa"` lendo o estado da base pelo `podeCobrar`: reconciliam-se `ativo` e
`teste_sandbox_ok`, que é o estado da conta de `staging` (linha (q)). Com só o `ativo`, a volta não lhe tocava.

**Decisão técnica minha, reversível:** a subscrição ao `order.created` entra por ambiente (a linha do `pay` no `db/subscricoes.py`,
passo do `db/preparar_staging.py`) e não por revisão. **Decisão do fundador de 2026-12-02 (opção A, pela coordenação):** o
`services/pay` é um serviço próprio, com a linha «só `staging`, ADR-L013 (m)» no
`../docs/tecnica/09_Topologia_Operacao_Escala.md` §3.1, que o `tools/lint_arch` e o enum do `/healthz` espelham; não entra
no *compose* de `prod`.

**Decisão do fundador de 2026-12-02 (pela coordenação):** as duas linhas de registo do `services/pay` ficam autorizadas —
o `PACOTES_NODE` do `../Makefile`, para o *gate* 4 o medir, e os `proprios` do `../ci/licenses.yaml`, para o *gate* 11.

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **parcial** | Onze dos quinze, com comando e saída em `../docs/evidencia/KAM-278.md`; faltam o 1, o 8, o 9 e o 10 | os credores acima |
| 2 | Nenhum segredo nem dado pessoal | **satisfeito** | `scan_secrets staged` limpo; as chaves e os *tokens* dos ensaios são literais sem entropia | — |
| 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador de conta | **satisfeito** | Só o FQDN público da *sandbox* do facilitador, que o `E2` e a lista de `prod` já nomeavam; a entidade da conta vem dos valores e nunca do repositório | — |

### Handoff para Claude Code

```text
És o executor do ticket KAM-278 da KAMBÁ (o serviço de pagamentos em staging).
Lê specs/EPIC-05_Pagamentos_Billing.md (bloco KAM-278), packages/core-ts/src/pagamentos/hooks.ts, packages/core-ts/src/pagamentos/proxypay e o bloco KAM-277.
Objectivo: uma referência na sandbox e o callback assinado recebido pela borda.
Regras: só staging; nenhum serviço novo em prod; nenhuma chave no repo nem no chat; sem esquema sem vaga.
Testes: a assinatura, a repetição, a saída e a sandbox.
```

---

## KAM-288 — O papel de base próprio do serviço de pagamentos, antes de `prod`

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-278 |
| Bloqueia | KAM-298 |
| Responsável sugerido | Equipa de pagamentos (com o Responsável de Segurança) |
| Documentos de referência | `../db/bootstrap.py`, `../db/ligacao.py`, `../db/migrations/versions/0029_ledger_de_pagamentos.py`, `../db/migrations/versions/0055_billing_da_plataforma.py`, `../packages/core-ts/src/pagamentos/`, os blocos do KAM-277 (4A a 4C) e do KAM-278 |

### Contexto

Aberto pela coordenação depois dos KAM-273, KAM-277, KAM-282 e KAM-283, por decisão do fundador a 2026-12-01 (respostas no chat da coordenação). Não é da primeira onda do ambiente real e não bloqueia o KAM-281.

Decisão 4A do KAM-277: em `staging` o serviço de pagamentos corre com os papéis que já existem, e revêem-se antes de `prod`. A opção 4C, que este ticket executa, é um papel só para cobranças de encomenda.

O papel da aplicação vê, no tenant em que está, mais tabelas do que o serviço precisa, e o `kamba_pay` está barrado por desenho das cobranças de encomenda (**CONFIRMADO** por leitura, no KAM-277). Enquanto este ticket não fechar, **nenhum serviço de pagamentos corre em `prod`**.

### Objectivo

Que o serviço de pagamentos corra com um papel que faz o que o desenho lhe dá e mais nada, sem desfazer a separação entre a facturação da KAMBÁ e o dinheiro das lojas.

### Critérios de Aceitação

- [x] **A lista dos privilégios vai ao fundador antes da migração:** por tabela, coluna e função, com quem a usa no código do KAM-278. A resposta fica no bloco, e até lá os critérios seguintes ficam por marcar.
- [x] **O papel existe** por uma revisão nova, com vaga pedida à coordenação, e pelo `bootstrap`. Não é o `kamba_pay`, não herda dele, e o `kamba_pay` não ganha nada.
- [x] **O serviço corre com ele:** o circuito do KAM-278 (cobrança, facto, *callback*, reconciliação) fica verde com o papel novo, e nenhum passo corre com o da aplicação. Os *callbacks* continuam a receber-se com o papel estreito deles.
- [x] **O que não pode, não faz:** um ensaio por recusa, pelo menos a tabela de outro tenant, o *ledger* fora da função da base, as cobranças de assinatura e a escrita da encomenda. Cada um corre vermelho com o papel antigo no lugar do novo, ou o bloco diz porque é que o antigo já o recusava.
- [x] **A lista de contas a reconciliar**, que atravessa lojas, tem um caminho que não dá ao papel leitura entre lojas; a escolha vai na mesma lista do primeiro critério.
- [x] **As listas fechadas do *gate* 8** ganham o papel e as permissões, com a contagem medida.
- [x] **`prod` fica fechado até aqui:** o serviço não está no *compose* de `prod`, e o `compose_prod` continua a recusar um serviço não declarado. Um ensaio prova as duas coisas. Deixa de valer só no PR que puser o serviço em `prod`, com a autorização do fundador, e é esse PR que o tira.
- [x] **Nenhum portão muda:** nada em `.github/`, no `ci/thresholds.yaml` nem nos *rulesets*.

### Detalhes Técnicos

- **Componentes:** uma revisão, o `bootstrap`, a ligação do serviço e os ensaios.
- **Esquema:** uma migração, com vaga, e o dicionário onde nomeia os papéis.
- **Ordem com o KAM-289:** este papel não escreve a encomenda. Se o KAM-289 pedir ao serviço de pagamentos que o faça, a fronteira é a que o fundador aprovar lá, e quem fundir em segundo corre as recusas do outro.
- **Se o KAM-286 já tiver fundido,** a lista das funções ganha o papel novo.
- **Fora do âmbito:** pôr o serviço em `prod`, que é do fundador.

### Testes Requeridos

- As recusas, uma por linha.
- O circuito inteiro com o papel novo.
- As listas fechadas do *gate* 8, e a subida e a descida.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Handoff para Claude Code

```text
És o executor do ticket KAM-288 da KAMBÁ (o papel de base do serviço de pagamentos).
Lê specs/EPIC-05_Pagamentos_Billing.md (blocos KAM-277, KAM-278 e KAM-288), db/bootstrap.py, db/ligacao.py e as revisões 0029 e 0055.
Objectivo: o serviço de pagamentos corre com um papel só dele.
Regras: a lista dos privilégios vai ao fundador antes da migração; vaga pedida à coordenação; o kamba_pay não ganha nada; o serviço não entra em prod.
Testes: as recusas, o circuito com o papel novo e as listas do gate 8.
```

### Decisões do fundador

A lista dos privilégios foi ao fundador antes da migração, por tabela, coluna e função e com quem a usa no código do
KAM-278, e com a escolha da lista de contas a reconciliar e da descida.

| Data | Autor | Pergunta | Decisão |
|---|---|---|---|
| 2026-12-03 | O fundador (respondida no chat da coordenação, e trazida por ela) | 1. O papel e a lista | **1A:** `kamba_pay_encomendas`, pelo `bootstrap`, sem herdar de ninguém, `NOBYPASSRLS`. Lê por coluna a encomenda (sem escrita), a conta (sem o `webhook_token` nem os dados de liquidação), o tecto, a cobrança e as quatro colunas do G7 do *ledger*; insere cobranças sem o `billing_cycle_id`; consome como o `kamba_pay` da `0051`; `EXECUTE` só na `append_payment_event`. Uma política restritiva tira-lhe as cobranças de assinatura. O `kamba_pay` não ganha nada |
| 2026-12-03 | O fundador (idem) | 2. A lista de contas a reconciliar | **2A:** uma função `SECURITY DEFINER` que devolve só o `tenant_id`, no padrão da `0084` (D1-A do KAM-236), com `EXECUTE` só do papel novo. A `KAMBA_PAY_TENANTS` sai da configuração |
| 2026-12-03 | O fundador (idem) | 3. A descida | **3A:** a `0097` desce para a `0096` exacta; o papel fica, sem privilégio nenhum |
| 2026-12-03 | O fundador (idem) | O *callback* em `staging` | O manifesto do k3s ligava também o *callback* como `kamba_app`: passa ao `kamba_pay_hooks` no mesmo PR |

### Verificação dos Critérios de Aceitação

Onze caixas (8 critérios e 3 linhas de DoD), **onze marcadas**. Medido no ramo `feature/KAM-288-papel-pay` sobre a
`publico/main` em `82aec055` (com o KAM-286, a `0096`, e o KAM-297 fundidos), a 2026-12-03, na máquina de desenvolvimento,
contra um PostgreSQL descartável do `db/gate_bd.py`. **Nada correu no nó de `staging`.**

| # | Critério | Estado | Evidência |
|---|---|---|---|
| 1 | A lista ao fundador antes da migração | **satisfeito** | «Decisões do fundador» acima; a nota com a lista medida no catálogo foi à coordenação antes de a `0097` existir |
| 2 | O papel existe, pela revisão e pelo `bootstrap`; não é nem herda do `kamba_pay`, que não ganha nada | **satisfeito** | `db/migrations/versions/0097_papel_do_pay.py` e `db/bootstrap.py`; `test_existem_os_treze_e_so_os_treze` e `test_nenhum_dos_tres_papeis_pertence_a_outro_nem_tem_membros` (lê o `ligacao.PAPEIS`); a matriz do `kamba_pay` no `test_privilegios` não mudou |
| 3 | O serviço corre com ele, e o *callback* com o papel estreito | **satisfeito** | `test_servico_pay.py` corre as nove cadeias do `sql.ts`, a do `reconciliacao.ts` e a porta do *ledger* como `kamba_pay_encomendas` (cobrança, facto, G7 e as lojas); `callback.test.ts` e `config.test.ts` do `services/pay`; o `KAMBA_PAY_DB_URL` do *compose* e do k3s com o papel novo e o `KAMBA_PAY_HOOKS_DB_URL` com o `kamba_pay_hooks` (`test_o_pay_liga_se_com_os_dois_papeis_dele_e_nao_com_o_da_aplicacao`) |
| 4 | O que não pode, não faz, vermelho com o papel antigo | **satisfeito** | `test_papel_do_pay.py`: uma tabela que não usa e escrever a encomenda (`42501`; o `kamba_app` lê e escreve), a cobrança e o *ledger* de assinatura (zero linhas; o `kamba_app` vê-os). **Já recusados pelo antigo, e por isso iguais nos dois:** o *ledger* fora da porta (o `kamba_app` nunca teve `INSERT` na `payment_events`, `0029`), a linha de outro tenant (a `tenant_iso`) e criar uma cobrança de ciclo (o novo leva `42501`; o `kamba_app` leva o `23514` do G-1, porque a conta da KAMBÁ não lhe é visível) |
| 5 | A lista de contas a reconciliar sem leitura entre lojas | **satisfeito** | `platform.pay_lojas_a_reconciliar` e a política `pay_lojas_busca`; `TestLojasAReconciliar`: só o tenant e só das lojas com conta `pme` num estado que pode cobrar (fixos na função: com os estados livres, o papel listava as lojas em qualquer estado, achado da revisão), só o papel novo a executa, a variável ligada à mão não abre nada, e três listas fechadas — as funções que leem a conta, as `SECURITY DEFINER` entre elas, e as que lhes chegam — guardam a política do dono. O papel continua a poder pôr o contexto de qualquer loja que a porta devolva: é o que a decisão 2A aceita, e o que a RLS lhe mostra é o de uma loja de cada vez |
| 6 | As listas fechadas do *gate* 8 ganham o papel e as permissões, com a contagem | **satisfeito** | Papéis: de onze para **doze** (`test_catalogo`). `EXECUTE_POR_FUNCAO`: de 118 para **119** funções, e a `append_payment_event` de dois para três papéis (`test_privilegios`). Políticas do X-05: mais três. A matriz por tabela e por coluna com o papel novo, e a `allowlist` dos `SECURITY DEFINER` com a porta |
| 7 | `prod` fechado: fora do *compose* de `prod`, e um serviço não declarado recusado | **satisfeito** | `tools/compose_prod/tests/test_pay_fora_de_prod.py`. Deixa de valer no PR que puser o serviço em `prod`, que o tira |
| 8 | Nenhum portão muda | **satisfeito** | `git diff --name-only refs/remotes/publico/main -- .github ci/thresholds.yaml` vazio. O `ci/secdef_allowlist.yaml` ganha a entrada da porta da decisão 2A, que é o dado que o *gate* 6 lê e não o critério dele |
| DoD 1 | Critérios com o comando e a saída | **satisfeito** | `python db/gate_bd.py --suite tests`, `--suite tests_pagamentos` e `--suite tests_isolamento` (aqui, por um corredor sem o limite de 900 s sobre o mesmo `gate_bd.com_contentor`); `pnpm --filter @kamba/pay run typecheck` e `run test`; `python -m unittest discover -s <ferramenta>/tests -t .` em `tools/` para o `compose_prod`, o `k3s_staging` e as ferramentas que leem os ficheiros tocados. As contagens e os resultados estão na descrição do PR |
| DoD 2 | Nenhum segredo nem dado pessoal | **satisfeito** | `scan_secrets` do *pre-commit*, limpo; as senhas dos ensaios são as descartáveis do `gate_bd.py` |
| DoD 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador | **satisfeito** | O diff não acrescenta nenhum; os UUID dos ensaios são aleatórios |

**Com o KAM-289, que fundiu antes.** A expiração do serviço corre com este papel e com as lojas da mesma porta, e não
com a `KAMBA_PAY_TENANTS`: varre as cobranças vencidas (lê a `valid_until` e o `estado`), reconcilia antes de expirar,
escreve a `cobranca_expirada` pela `append_payment_event`, tranca a emissão por um *advisory lock* (sem privilégio de
tabela) e recusa emitir fora de `criada` (lê o `estado` da encomenda). Nada disso pede `GRANT` novo, e o papel continua a
não escrever a encomenda nem a libertar reservas: isso é do COM. **Um limite que fica dito:** a porta só devolve lojas
com conta num estado que pode cobrar, pelo que uma loja cuja conta passou a `suspenso` sai também da volta da expiração;
as cobranças dela ficam `emitida` até a conta voltar, ou até um ticket que o decida. Fundindo em segundo, corri os
ensaios do KAM-289 com o papel novo.

---

## KAM-289 — A expiração automática da encomenda, da reserva e da cobrança, e o pagamento que chega depois

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | L |
| Dependências | KAM-278, KAM-279 |
| Bloqueia | KAM-298, KAM-403, KAM-555 |
| Responsável sugerido | Equipa de pagamentos (com a equipa do COM) |
| Documentos de referência | `../services/com/src/reservations/expire.ts`, `../services/com/src/reservations/scheduler.ts`, `../packages/core-ts/src/pagamentos/proxypay/reconcile.ts`, `../packages/core-ts/src/pagamentos/gates.ts`, `../docs/tecnica/03_Core_Comercio.md` §6.2, §6.4 e §6.5, os blocos KAM-045, KAM-056, KAM-277 (9A e 9B) e KAM-280 |

### Contexto

Aberto pela coordenação depois dos KAM-273, KAM-277, KAM-282 e KAM-283, por decisão do fundador a 2026-12-01 (respostas no chat da coordenação). Não é da primeira onda do ambiente real e não bloqueia o KAM-281.

Decisão 9A do KAM-277: na primeira onda nenhum processo liberta reservas nem escreve `cobranca_expirada`. A referência vence no facilitador, e um pedido por pagar prende o stock da loja de teste. É a opção 9B que este ticket executa, e é **condição para `prod`**.

Medido no KAM-277, por leitura (**CONFIRMADO** lá, e mede-se outra vez aqui):

- O varrimento de reservas existe e nada o corre. Liberta a reserva e não passa a encomenda a `expirada`.
- Uma reserva sem confirmação é provisória, e o varrimento liberta-a **sem consultar** ninguém (`expire.ts`, `provisoria` e `desfechoDe`). Com a decisão 2A é o caso normal: a reserva nasce com a encomenda, e quem a confirma espera por um evento sem contrato.
- A consulta final ao facilitador que o varrimento usa não sabe dizer «não foi paga», e por isso adia. A peça que lê a fila e depois o *ledger* existe e ninguém a chama.
- Nenhum código de produto escreve `cobranca_expirada`. No dia em que alguém o escrever, o pagamento que chegar depois fica só no registo.
- O `../docs/tecnica/03` §6.2 manda libertar a reserva dois minutos depois, se a referência não nascer. Com a decisão 1A, a referência nasce por evento e pode nascer depois: ligada assim, a regra liberta o stock de um pedido que ainda se pode pagar.

**A fronteira com o KAM-280:** o fundador decidiu a 2026-12-01 (respostas no chat da coordenação) **adiar** a expiração da reserva para fora da primeira onda e manter nela o prazo da confirmação do dono. O PR #300, do KAM-277, emendou o critério do KAM-280: a expiração das reservas não se agenda lá, e passa a ser deste ticket.

### Objectivo

Que uma encomenda por pagar expire por si, com a reserva e a cobrança, e que um pagamento que chegue depois tenha sempre um destino visível.

### Critérios de Aceitação

- [x] **O desenho vai ao fundador antes do código,** com opções: a ordem (reconciliar, libertar, expirar) e em que transacção; a regra dos dois minutos do `03` §6.2; o que acontece ao pagamento tardio em cada estado da cobrança; e se há contrato de evento novo, que é dele. A resposta fica no bloco, e até lá os critérios seguintes ficam por marcar.
- [x] **Uma encomenda vencida expira por si:** o processo reconcilia primeiro e depois, na fronteira aprovada no critério 1, liberta a reserva, passa a encomenda a `expirada` e escreve o facto da cobrança. Nenhuma paragem a meio deixa a reserva libertada com a encomenda por expirar e pagável. Duas corridas seguidas fazem-no uma vez. O ensaio corre vermelho com a encomenda deixada em `aguarda_pagamento`.
- [x] **O pagamento que existe ganha sempre:** com um pagamento na fila do facilitador ou no *ledger*, a encomenda não expira. Sem resposta do facilitador, adia, com tecto e alerta, e nunca expira por falta de resposta.
- [x] **A referência que ainda pode nascer não perde o stock:** uma encomenda sem cobrança emitida não é libertada enquanto o serviço de pagamentos puder emiti-la, e um ensaio prova-o com o serviço parado e depois de pé.
- [x] **O pagamento tardio é visível:** cada linha da tabela do pagamento tardio do KAM-277 tem um ensaio e um desfecho (paga, excepção ou devolução a tratar), e nenhuma acaba só no registo. A fila do facilitador só se limpa depois de o desfecho estar escrito.
- [x] **A limpeza manual do KAM-276** fica com a regra que tem enquanto este processo não estiver ligado, e o bloco diz o que muda nela e no guião do KAM-281 quando estiver.
- [x] **Nenhum portão muda:** nada em `.github/`, no `ci/thresholds.yaml` nem nos *rulesets*.

### Detalhes Técnicos

- **Componentes:** COM, o serviço de pagamentos do KAM-278, o `@kamba/core-ts` dos pagamentos e o processo que corre o varrimento.
- **Esquema:** provavelmente o mapa de eventos do *ledger*, com vaga pedida à coordenação; um contrato novo é do fundador.
- **Ordem com o KAM-288:** o papel próprio dos pagamentos não escreve a encomenda, e quem a passa a `expirada` é o COM ou a função que a fronteira aprovada disser. Quem fundir em segundo corre os ensaios do outro.
- **Canon:** o `03` §6.2, §6.4 e §6.5 muda só com a resposta do fundador.
- **Fora do âmbito:** o prazo da confirmação do dono e o agendamento em `prod`.

### Testes Requeridos

- A expiração na fronteira aprovada, com a paragem a meio e as duas corridas.
- A reserva provisória.
- O pagamento na fila, no *ledger* e o facilitador sem resposta.
- A referência que nasce tarde.
- A tabela do pagamento tardio, linha a linha.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Opções para o fundador

Escritas a 2026-12-03 sobre a `publico/main` em `83733fd4`, por leitura, e entregues à coordenação antes de haver
código. O que a medição acrescentou ao KAM-277:

- **O contrato e o mapa já existiam.** O `cobranca_expirada` com `sistema` publica o `payment.expired` desde a revisão
  `0035` (`MAPEAMENTO`), e o contrato tem `order_id`, `provider`, `referencia` e `expira_at`. Ninguém o escrevia nem o
  consumia (o consumidor do COM recusava-o).
- **O *ledger* já aceitava o tardio.** A `next_state` da `0032` tem `expirada + pagamento_confirmado(aceite) → paga`,
  e o F-07 do `../docs/tecnica/04` lista o recebido **e** o confirmado. Só o `escritasDoVeredicto` escrevia o recebido.
- **A reserva da criação era provisória de 2 min** (`create_order.ts`), e o varrimento do KAM-045 libertava-a sem
  consultar e sem mexer na encomenda.
- **O serviço de pagamentos emitia para uma encomenda em qualquer estado**: o `emitirReferencia` só conferia a
  `confirmacao_dono`.
- **O grafo não tem `criada → expirada`**; tem `criada → cancelada`, que o prazo do dono (KAM-280) já usa.

As quatro perguntas, com as opções que foram ao fundador:

1. **A ordem e a transacção.** **1A (recomendada):** o serviço de pagamentos varre as cobranças `emitida` vencidas há
   mais da folga, reconcilia a conta (`antesDeExpirar`) e só com a volta limpa e por pagar escreve `cobranca_expirada`,
   que publica o `payment.expired`; o COM, ao lê-lo, liberta a reserva e passa a encomenda a `expirada` na transacção do
   consumo. Sem contrato, migração nem rota nova. **1B:** o COM varre e pergunta ao serviço por uma rota interna nova,
   como o `../docs/tecnica/03` §6.5 desenhava; duas transacções em dois serviços e a retoma por construir.
2. **A regra dos 2 min.** **2A (recomendada):** sai; a reserva da criação vive até a encomenda acabar, e a encomenda
   `criada` sem cobrança cancela-se ao fim de 24 h + 15 min (*proposta*) pelo COM, com uma tranca consultiva da
   encomenda partilhada com o `INSERT` da cobrança, e o serviço deixa de emitir fora de `criada`; o motivo do
   cancelamento é novo (`sem_referencia`, *proposta*). **2B:** nenhuma `criada` se liberta sozinha. **2C:** manter os
   2 min. Variante da 2A com `criada → expirada`, que pedia a revisão 0098.
3. **O pagamento tardio.** **3A (recomendada):** o veredicto `tardio` escreve o recebido e o confirmado, sai o
   `payment.confirmed`, e o COM aplica o §6.6; a encomenda à espera com a reserva já libertada re-reserva ou paga com
   excepção. **3B:** um contrato novo e o COM decide.
4. **Sem resposta do facilitador.** **4A (recomendada):** adia sempre, sem tecto de tentativas, e alerta ao fim de 1 h
   (*proposta*) a adiar a mesma cobrança; a conta `suspenso` também se reconcilia antes de expirar.

### Decisões do fundador

| Data | Autor | Pergunta | Decisão |
|---|---|---|---|
| 2026-12-03 | O fundador (respondida no chat da coordenação, e trazida por ela) | 1. A ordem e a transacção | **1A:** o serviço de pagamentos reconcilia e escreve `cobranca_expirada`; o COM liberta e expira ao ler o `payment.expired`, numa transacção |
| 2026-12-03 | O fundador (idem) | 2. A regra dos 2 min | **2A:** sai; a encomenda `criada` sem cobrança cancela-se ao fim de **24 h 15 min**, com o motivo **`sem_referencia`**, e a tranca partilhada |
| 2026-12-03 | O fundador (idem) | 3. O pagamento tardio | **3A:** o tardio confirma, e o COM aplica o §6.6 |
| 2026-12-03 | O fundador (idem) | 4. Sem resposta do facilitador | **4A:** adia sempre, e alerta à **1 h** |
| 2026-12-03 | O fundador (idem) | O canon | **Autoriza** as emendas ao `../docs/tecnica/03` §6.2, §6.4, §6.5 e §12, e ao dicionário: o consumidor do COM, a vida da reserva e o motivo novo. Sem contrato novo e sem migração (a 0098 fica livre) |

### A limpeza do KAM-276 e o guião do KAM-281

**Enquanto o processo não estiver ligado**, a regra fica a do KAM-276: a limpeza só liberta stock depois do fim da
referência (24 h) mais a folga, ou passando a encomenda a `expirada` na mesma operação. Ligado quer dizer três coisas
juntas em `staging`: o serviço de pagamentos com esta versão (o ciclo `expiracao-das-cobrancas`), a linha
`com_pagamentos → payment.expired` do `../db/subscricoes.py` e o `CronJob` `encomendas-sem-referencia`.

**Quando estiver ligado:**

- **A limpeza deixa de ser o que liberta o stock de um pedido por pagar.** A encomenda com referência expira sozinha 15
  min depois do fim da validade (a encomenda fica `expirada` e o stock volta), e a encomenda sem referência cancela-se
  ao fim de 24 h 15 min. A limpeza continua a servir para repor a loja entre corridas, e a regra dela continua a valer
  para o que ela própria liberte à mão: nunca uma reserva com a referência ainda pagável.
- **O guião do KAM-281** deixa de listar a expiração automática como não provada. Passa a ter um passo próprio: um
  pedido que não se paga, observado 24 h 15 min depois (`expirada`, a reserva libertada, o `order.expired` publicado e o
  stock de volta). Como o passo pede um dia de espera, corre-se à parte da compra, e a corrida do dia não espera por ele.
- **O pagamento tardio** passa a ter desfecho visível (o `payment.confirmed` e o §6.6 do `../docs/tecnica/03`). O guião
  não o provoca: só acontece se o pagamento não estiver na fila do facilitador quando a expiração reconcilia, e isso não
  se escolhe de um telemóvel. Fica provado pelos ensaios deste ticket.

### O que se fez

- **Serviço de pagamentos** (`../services/pay/src/expiracao.ts`, no processo do serviço, de minuto a minuto): as cobranças
  `emitida` com o fim da validade mais 15 min vencido; **uma volta fresca da fila por conta** (`antesDeExpirar`), e só
  com a volta limpa, por cobrança, a releitura do estado e o `cobranca_expirada` pela porta, que publica o
  `payment.expired`. Volta suja ou facilitador sem resposta: adia, e alerta (`pay_expiracao_adiada`, com o `tenant_id` e
  o motivo no `error_code`, que é o que a *allowlist* do *logger* admite) uma vez por cobrança quando ela devia ter
  expirado há mais de 1 h. A conta `suspenso` também se reconcilia (`conhecerLoja`).
- **O tardio confirma** (`escritasDoVeredicto` do `../packages/core-ts/src/pagamentos/gates.ts`): recebido e
  `pagamento_confirmado(aceite)` sobre a `expirada`.
- **A barreira** (`SQL_TRANCAR_COBRANCA_DA_ENCOMENDA`, em `../packages/core-ts/src/pagamentos/expiracao.ts`): o
  `INSERT` da cobrança só entra sobre uma encomenda `criada` e depois da tranca da encomenda; o serviço recusa emitir
  fora de `criada` (`encomenda_fechada`).
- **COM**: o consumidor lê o `payment.expired` (`aplicarExpiracao`: liberta e expira na transacção do consumo); o
  caminho normal re-reserva a linha cuja reserva já saiu, ou paga com `pagamento_tardio_sem_stock`; a reserva da criação
  vive 24 h 15 min; o varrimento `../services/com/src/orders/sem_referencia.ts` cancela a `criada` sem cobrança, com a
  tranca, o motivo `sem_referencia` e a reserva libertada com o motivo `cancelada`.
- **Configuração de `staging`**: a linha `com_pagamentos → payment.expired` no `../db/subscricoes.py`, o
  `CronJob` `encomendas-sem-referencia` (de 5 em 5 min) e o ciclo `expiracao-das-cobrancas` no
  `../infra/k3s/staging/jobs.yaml`, com o manifesto gerado. **A ordem de implantação** é a que o
  `../db/preparar_staging.py` já tem: o passo `subscricoes` antes das imagens. Uma imagem nova do COM sem a linha recusa
  arrancar, e um COM antigo com o serviço novo põe cada `payment.expired` na DLQ (Sev1).

### Achados da revisão adversarial

Uma revisão, num agente independente, sobre o *diff* inteiro: onze achados. Verificados contra o código antes de gerar
trabalho:

| # | Achado | Veredicto | Destino |
|---|---|---|---|
| 1 | As duas consultas novas do COM fora do inventário fechado do `../db/tests_encomendas/consultas.py`: o gate 8 ficava vermelho | CONFIRMADO | Corrigido: no `EXERCITADAS`, com o `../db/tests_encomendas/test_sem_referencia.py` |
| 2 | A encomenda `criada` com a cobrança presa em `iniciada` (o `order.created` na DLQ depois do fim da validade), ou com a cobrança `emitida` e o `payment.reference_issued` na DLQ, prende o stock: nem o serviço a expira nem o COM a cancela | CONFIRMADO, por desenho | Fica na DLQ, à vista de ops; a saída automática pede decidir o que fazer a uma cobrança que nunca chegou a `emitida`. Credor por abrir pela coordenação |
| 3 | Uma volta da fila por cobrança vencida, e não por conta | CONFIRMADO | Corrigido: uma volta fresca por conta e por volta, com ensaio (a fila lê-se uma vez para duas vencidas) |
| 4 | Bloqueio à cabeça: 100 vencidas que adiam sempre (uma conta sem credencial) tapam as seguintes da mesma loja | CONFIRMADO | O lote é *proposta*; cada uma alerta. Fica escrito aqui, com o credor do item 2 |
| 5 | Nenhuma bandeira separa os dois lados; a ordem de implantação não estava escrita | CONFIRMADO | Escrita acima. Sem bandeira: o fundador aprovou o processo, e reverter é tirar a linha da subscrição e o `CronJob` |
| 6 | O cancelamento por prazo libertava a reserva com o motivo `expirada` | CONFIRMADO | Corrigido: `cancelada` |
| 7 | O `../docs/tecnica/03` §12 dá ao PAY «cancela referência» no `order.expired`, e o PAY não o consome | CONFIRMADO, anterior a este ticket | **KAM-297** (cancelar a referência quando a encomenda morre com ela ainda pagável, com a verificação da rota) |
| 8 | O alerta por loja sai a cada volta; o da 1 h não diz a cobrança; o conjunto dos alertados crescia sem fim | CONFIRMADO | O conjunto passa a ter só as que ainda adiam. O `charge_id` não está na *allowlist* do *logger*, e o motivo vai no `error_code` |
| 9 | O `antesDeExpirar` não conta os órfãos: um pagamento com a nossa referência e sem o `charge` passa por volta limpa | PLAUSÍVEL | O `charge` volta sempre no pagamento (`../docs/tecnica/evidencia/E2_Pagamentos_Angola.md` §1.2, CONFIRMADO). Adiar com órfãos travava a expiração de uma loja com outra integração na mesma conta |
| 10 | A barreira provava-se com o `lock_timeout`, e não com a espera | CONFIRMADO | Corrigido: um ensaio com a ligação a bloquear na tranca, numa *thread*, que acorda com o `COMMIT` do COM e não insere |
| 11 | O critério 4 e a paragem a meio no COM só tinham duplos | CONFIRMADO | Corrigido: dois ensaios no circuito real (`../db/tests_entrada/test_circuito_da_paga.py`) |

### Verificação dos Critérios de Aceitação

Dez caixas (7 critérios e 3 linhas de DoD). Medido no ramo `feature/KAM-289-expiracao` sobre a `publico/main` em
`83733fd4`, a 2026-12-03.

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | O desenho ao fundador antes do código, com opções; a resposta no bloco | **satisfeito** | «Opções para o fundador» e «Decisões do fundador» (2026-12-03, 1A, 2A, 3A e 4A), entregues à coordenação antes do primeiro *commit* | — |
| 2 | A encomenda vencida expira por si, na fronteira aprovada; nenhuma paragem a meio; duas corridas, uma vez; o ensaio vermelho com a encomenda deixada em `aguarda_pagamento` | **satisfeito** | `../services/pay/tests/expiracao.test.ts` (reconciliar primeiro; duas voltas, uma escrita); `../services/com/tests/payments.expiracao.test.ts` (libertar e expirar; o CAS perdido reverte a libertação; duas entregas); `../db/tests_entrada/test_circuito_da_paga.py` (o circuito com o publicador e o consumidor de produção; a paragem a meio com um *trigger* que recusa a `expirada` depois da libertação: a reserva e o stock ficam, e a retentativa aplica). Mutação: o efeito sem a transição põe **4** ensaios vermelhos | — |
| 3 | O pagamento que existe ganha; sem resposta adia, com tecto e alerta | **satisfeito** | `expiracao.test.ts`: o pagamento na fila entra e confirma, e a cobrança não expira; já paga não é vencida; o facilitador fechado adia, nunca expira, e alerta uma vez depois de 1 h; a fila com um ilegível adia; a conta suspensa reconcilia. `../db/tests_pagamentos/test_servico_pay.py`: a expiração sobre uma paga é recusada pela porta | — |
| 4 | A referência que ainda pode nascer não perde o stock, com o serviço parado e depois de pé | **satisfeito** | `test_a_referencia_que_nasce_tarde_nao_perde_o_stock` (o varrimento de produção corre e não a toca; a referência chega depois e a encomenda passa a `aguarda_pagamento` com a reserva); a reserva da criação vive 24 h 15 min (circuito); a barreira nas duas ordens e com a espera real (`TestBarreira`), e o controlo sem tranca reproduz o defeito | — |
| 5 | Cada linha da tabela do pagamento tardio com ensaio e desfecho; a fila só se limpa depois do desfecho escrito | **satisfeito** | Encomenda `expirada`, cobrança `emitida`: as regras 1 e 2 (`../services/com/tests/orders.pagamento_tardio.test.ts`). `aguarda_pagamento` com a reserva libertada: re-reserva e paga, ou paga com a excepção (`payments.expiracao.test.ts`). Cobrança `expirada`: recebido e confirmado (`../services/pay/tests/callback.test.ts`, `test_servico_pay.py`), e o COM aplica o §6.6 (o circuito: re-reserva e paga). A fila: uma escrita que falha deixa o pagamento na fila, e só a volta que escreve o reconhece (`expiracao.test.ts`) | — |
| 6 | A limpeza do KAM-276 fica com a regra dela até o processo estar ligado; o bloco diz o que muda | **satisfeito** | «A limpeza do KAM-276 e o guião do KAM-281», acima | — |
| 7 | Nenhum portão muda | **satisfeito** | `git diff --name-only refs/remotes/publico/main` não lista nada em `.github/` nem o `ci/thresholds.yaml`; os *rulesets* não se tocaram. O piso do `lint_bloco` sobe com esta secção (`MINIMO_DE_BLOCOS_MEDIDOS`), o que torna o *lint* mais estrito e não muda o portão | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **satisfeito** | «Como se mediu», abaixo | — |
| 2 | Nenhum segredo, telefone, NIF, IBAN nem dado pessoal | **satisfeito** | Os números dos ensaios são fictícios (série 700000…, referências 0000002xx) e as chaves são literais de ensaio; a revisão procurou-os no *diff* | — |
| 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador de conta | **satisfeito** | O *diff* não traz nenhum | — |

#### Como se mediu

| Comando | Saída |
|---|---|
| `node --test tests/*.test.ts` em `services/pay` (contentor `node:24.21.0-trixie-slim`, a árvore copiada por `tar`) | 45 ensaios, 0 falhas |
| `pnpm run test` em `services/com` | 753 ensaios, 0 falhas |
| `pnpm run test` em `packages/core-ts` | 3722 ensaios, 0 falhas |
| `pnpm run typecheck` em `packages/core-ts`, `services/pay` e `services/com` | sem erros |
| A mutação: um `return` antes da transição do `aplicarExpiracao` | 4 de 9 ensaios do `payments.expiracao.test.ts` vermelhos |
| `db/gate_bd.py`, `tests_pagamentos` | 325 ensaios, OK: 99 na corrida do `gate_bd.py`, que bateu nos 900 s com a máquina carregada, e os 226 dos módulos restantes pelo mesmo contentor sem o limite; a `test_servico_pay` outra vez depois da revisão, 20 ensaios, OK |
| `tests_encomendas`: `test_sem_referencia`, `test_outbox` (o inventário) e `test_prazo_do_dono` | 23 ensaios, OK |
| `tests` (gate 8), pelo `correr_suite.py` no contentor do gate e sem o limite de 900 s | 1597 ensaios, 1 falha: `test_retencao_bd`, a purga do `media_assets` de um tenant, que este ticket não toca. Na mesma ponta, o módulo sozinho dá 26 ensaios, OK: a falha vem do que a suite inteira deixa na base partilhada. Fica para o CI |
| `tests_entrada`: `test_circuito_da_paga` e `test_produtor` | Os quatro ensaios do circuito OK (a compra, a expiração com o tardio, a paragem a meio e a referência tardia), e o `TestOrderPaid` OK. O `setUpClass` do `TestContactMerged` não arrancou nas duas corridas locais: o GWY e o publicador ficaram vivos e sem responder dentro da janela de arranque, com a máquina carregada. Nenhum dos dois processos muda neste ticket; fica para o CI |
| `python -m unittest discover -s libs/py-core/tests -t libs/py-core/tests` | OK (1 saltado, o de sempre) |
| `python -m unittest discover -s k3s_staging/tests -t .` (de `tools/`) | 110 ensaios, OK |
| Os linters dos gates 3, 3b (os três comandos) e 3c | conformes |

### Handoff para Claude Code

```text
És o executor do ticket KAM-289 da KAMBÁ (a expiração automática).
Lê specs/EPIC-05_Pagamentos_Billing.md (blocos KAM-277, KAM-278 e KAM-289), services/com/src/reservations/expire.ts, packages/core-ts/src/pagamentos/proxypay/reconcile.ts e docs/tecnica/03_Core_Comercio.md §6.2 a §6.5.
Objectivo: a encomenda por pagar expira por si, e o pagamento tardio tem sempre um destino visível.
Regras: o desenho vai ao fundador antes do código; nunca expira por falta de resposta do facilitador; contrato e canon são do fundador; migração com vaga.
Testes: a expiração na fronteira aprovada, a reserva provisória, o pagamento que ganha, a referência tardia e a tabela do pagamento tardio.
```

---

## KAM-297 — O pagamento simulado na *sandbox* para o guião, o *callback* por referência e a rota do cancelamento

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 1 |
| Tipo | feature |
| Prioridade | P1 |
| Estimativa | M |
| Dependências | KAM-278, KAM-281 |
| Bloqueia | — |
| Responsável sugerido | Equipa de pagamentos (com Plataforma/SRE) |
| Documentos de referência | `../packages/core-ts/src/pagamentos/proxypay/rps.ts`, `../packages/core-ts/src/pagamentos/proxypay/verify.ts`, `../packages/core-ts/src/pagamentos/proxypay/reconcile.ts`, `../services/pay/`, `../tools/compra_real/`, `../docs/evidencia/KAM-281.md` §6, `../docs/tecnica/evidencia/E2_Pagamentos_Angola.md` §1, `../docs/tecnica/03_Core_Comercio.md` §12, os blocos do KAM-056, do KAM-278 e do KAM-289 e, no EPIC-08, o do KAM-281 |

### Contexto

Aberto pela coordenação a pedido do fundador, depois de lida a documentação pública da ProxyPay v2 (RPS). Não é entregue no mesmo PR.

O adaptador (`rps.ts`, `verify.ts`, `reconcile.ts`) e o `services/pay` existem desde o KAM-278, e o guião da compra real é o KAM-281 (`tools/compra_real`), que espera pelas chaves da *sandbox*. O que este ticket junta são três coisas que a documentação do facilitador mostra e que o repositório ainda não usa nem verificou:

- **O pagamento simulado.** Que existe um pagamento simulado só na *sandbox* é **CONFIRMADO** no E2 §1. A forma do pedido — `POST /payments` com `reference_id` (inteiro) e `amount` (texto), só no anfitrião da *sandbox*, que simula um pagamento Multicaixa e dispara o *webhook* ou o deixa na fila do `GET /payments` — é **INDÍCIO** (documentação pública da v2 do facilitador, lida pela coordenação a 2026-12-03; nenhum pedido feito). O `../docs/evidencia/KAM-281.md` §6 dá o pedido exacto como **NÃO VERIFICADO**.
- **O *webhook* por referência.** A documentação v2 indica que um `callback_url` nos `custom_fields` da referência substitui, para essa referência, o *webhook* configurado na conta (**INDÍCIO**, mesma fonte). Hoje o `rps.ts` recusa qualquer campo além de `charge` (`createCharge`, critério 1 do KAM-056), e o *webhook* é estático, por conta: o URL do *webhook* é configurado na conta da *sandbox* (`/hooks/pay/proxypay_rps/<token da conta>` sob o domínio de `staging`).
- **O cancelamento.** O `cancelCharge` (`DELETE /references/{id}`) está marcado **NÃO VERIFICADO** no próprio `rps.ts`, e um 404 lá é erro e não «já cancelada». O `../docs/tecnica/03` §12 dá ao PAY cancelar a referência ao `order.expired` («cancela referência»), e nenhum processo o chama. Por proposta do KAM-289, este ticket liga-o ao cancelamento e à expiração da encomenda, além de verificar a rota na *sandbox*.

### Objectivo

Que o guião da compra real prove o circuito encomenda → referência → pagamento → confirmação → aviso ao cliente na *sandbox*, sem dinheiro real, e que o adaptador fique com o *callback* por referência decidido e a rota do cancelamento verificada e ligada ao fim da encomenda.

### Critérios de Aceitação

- [ ] **Um comando versionado paga, na *sandbox*, a referência de uma encomenda de `staging`** pelo pagamento simulado (em `tools/compra_real` ou no `services/pay`, à escolha do desenho, com a escolha escrita no bloco). Recusa fora da *sandbox* e fora de `staging`, antes de abrir ligação, com um ensaio por recusa. A chave vem do cofre do nó e não é impressa.
- [ ] **O guião do KAM-281 usa-o** para provar o circuito encomenda → referência → pagamento → confirmação → aviso ao cliente, sem dinheiro real. A linha «O pedido exacto do pagamento simulado na *sandbox*» do `../docs/evidencia/KAM-281.md` §6 passa a verificada com a saída redigida da corrida, e a forma do pedido sobe de INDÍCIO a CONFIRMADO só com essa saída.
- [x] **O *callback* por referência vai ao fundador antes do código,** com opções: manter só a configuração estática pelo suporte do facilitador; enviar `callback_url` por referência só em `staging`, com o URL do ambiente; ou enviá-lo em todos os ambientes. A resposta fica no bloco, e até lá o critério seguinte fica por marcar.
- [x] **O `custom_fields` continua fechado:** seja qual for a decisão, um ensaio prova que o `rps.ts` recusa qualquer campo além dos que a decisão permite, e que nenhum segredo (chave, *token* do *webhook*) vai nele. Se a decisão admitir o `callback_url`, o URL vem da configuração do ambiente e nunca do pedido, e um ensaio recusa o campo fora de `staging` se a decisão o limitar a `staging`.
- [ ] **A rota do cancelamento verifica-se na *sandbox*:** com o comando do primeiro critério, uma referência criada e cancelada deixa de ser pagável, e o pagamento simulado sobre ela é recusado. A saída redigida fica no bloco, e o comentário NÃO VERIFICADO do `rps.ts` muda com ela. A regra do 404 só muda com a medição.
- [x] **A referência pagável cancela-se com a encomenda:** quando uma encomenda é cancelada (`order.cancelled`) ou recebe o `order.expired` com a referência ainda pagável (antes do `end_datetime`), o serviço de pagamentos cancela-a pelo `cancelCharge` (`DELETE /references/{id}`). O `../docs/tecnica/03` §12 já dá ao PAY essa acção no `order.expired` («cancela referência»); no `order.cancelled` lista o PAY como consumidor sem dizer a acção, e é este critério que lha dá. Um ensaio prova que uma falha do facilitador nessa chamada não bloqueia o cancelamento da encomenda e fica para repetir. *(Proposta do KAM-289, aceite pela coordenação.)*
- [x] **Nada real no repositório:** nenhuma chave, entidade, referência real, domínio nosso, endereço nem telefone fora da série fictícia 999 em ficheiro versionado; a saída arquivada fica redigida.
- [x] **Nenhum portão muda:** nada em `.github/`, no `ci/thresholds.yaml` nem nos *rulesets*.

### Detalhes Técnicos

- **Componentes:** o comando do pagamento simulado, o adaptador `rps.ts` (só o `custom_fields` e o comentário do cancelamento), o consumo do `order.cancelled` e do `order.expired` no `services/pay` e o guião do KAM-281.
- **Esquema:** nenhum.
- **As formas por confirmar:** o `reference_id` inteiro e o `amount` em texto vêm da documentação e são INDÍCIO; se a *sandbox* mostrar outra forma, o comando segue a medida e o bloco diz qual. As formas que só a *sandbox* mostra são do critério do KAM-278, e este ticket não as duplica.
- **Com o KAM-289:** o `order.expired` sai do processo de expiração dele. Até esse processo fundir, o ensaio usa o evento com a forma do contrato (`../contratos/eventos/order.expired/`). A expiração da encomenda e o destino do pagamento tardio continuam no KAM-289; aqui só se cancela a referência.
- **Fora do âmbito:** o OPG, a AppyPay, a expiração da encomenda e qualquer coisa em `prod`.

### Testes Requeridos

- As recusas do comando, fora da *sandbox* e fora de `staging`.
- O `custom_fields` fechado, com e sem o `callback_url` que a decisão permitir, e sem segredo nenhum.
- A corrida na *sandbox*: pagar, receber o *callback* (ou ler a fila) e confirmar; criar, cancelar e ver o pagamento recusado.
- O cancelamento da referência ao `order.cancelled` e ao `order.expired`, e a falha do facilitador que não bloqueia a encomenda e fica para repetir.

### Definition of Done

- [ ] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### O desenho: o comando vive no `services/pay`, e o guião chama-o

O comando é o `../services/pay/src/sandbox.ts`. Tem dois modos, `pagar` e `cancelamento`, e corre **dentro do Pod do `pay` de `staging`**, pelo lançador que carrega os segredos do nó (`kubectl exec deployment/pay -c pay -- /bin/sh /run/kamba/lancador.sh node services/pay/src/sandbox.ts <modo> --loja <uuid>`). O guião do KAM-281 chama-o depois das travas do `cluster.abrir`:

- `python -m compra_real pagar [--cobranca <uuid>]` paga na corrida aberta e grava `corrida-N.pagamento.json`;
- `python -m compra_real cancelamento` grava `cancelamento-N.json`.

As duas gravações passam pelo funil da evidência.

Ficou no `services/pay` e não no `tools/compra_real` por três razões:

- **A chave fica onde já está,** no `Secret` do nó (KAM-278). O comando lê-a pelo `EnvSecretProvider`, com a `credenciais_ref` da conta da loja. Não sai do Pod, não se imprime, e a linha de saída não a leva.
- **A saída de rede é a do serviço,** pelo `proxy-saida`, cuja lista de `staging` já só tem o anfitrião da *sandbox*. Não há Pod, Job nem destino novo para a conferência do KAM-281 explicar.
- **A cobrança lê-se com o papel do serviço** (`kamba_pay_encomendas`), sob RLS e no contexto da loja, pela consulta nova `SQL_COBRANCAS_PAGAVEIS`. Só conta a cobrança `emitida`, com referência e antes do `valid_until`. Se houver mais de uma, o comando pede `--cobranca`.

As recusas vêm antes de qualquer ligação:

- o `KAMBA_ENV` tem de ser exactamente `staging`;
- o `KAMBA_PAY_PROXYPAY_BASE` tem de ser exactamente o anfitrião da *sandbox* do E2 §1, sem porta, credenciais, caminho nem *query*;
- os argumentos são uuids e não se repetem.

O processo sai com:

- **2** na recusa;
- **1** quando o facilitador recusa ou não responde;
- **0** quando aceita.

**O que sai é só o *logger* do serviço.** O comando corre num serviço, e o `log_policy` (KAM-068) não lhe deixa outro caminho até ao `stdout`. Cada linha leva um `outcome` de vocabulário fechado:

- `sandbox_cobranca_<estado>`;
- um por pedido, `sandbox_<metodo>_<rota>_<estado>`, com a rota só em palavras;
- `sandbox_fila_limpa` ou `sandbox_fila_por_limpar`, no `cancelamento`, quando houve pagamentos a tirar da fila;
- o desfecho: `sandbox_pagar_aceite`, `sandbox_pagar_recusado` ou `sandbox_pagar_ja_na_fila`; `sandbox_cancelamento_verificado`, `_sem_controlo`, `_delete_falhou`, `_nao_cancela` ou `_por_verificar`; `sandbox_recusado_<motivo>`; ou `sandbox_falhou`, com a classe do erro no `error_code`.

O *logger* recusa um valor com mais de seis algarismos. Por isso a chave, a referência e o corpo da resposta não têm por onde sair. O guião lê esses `outcome` e grava-os.

**O `pagar` lê a fila antes de pagar** (`GET /payments`). Se a referência já lá tem um pagamento, não paga outra vez (`sandbox_pagar_ja_na_fila`). É o caso de um pagamento aceite cuja resposta se perdeu, a que o operador responde a repetir.

**O `cancelamento` mede a rota com controlo positivo.** Cria duas referências próprias de 1,00 Kz pelo `createCharge` do adaptador:

- **a de controlo paga-se,** e prova que o pedido do pagamento tem a forma que a *sandbox* aceita;
- **a outra cancela-se duas vezes** pelo `cancelCharge` e tenta pagar-se.

Só dá `verificado` com o controlo aceite, o primeiro `DELETE` aceite e o pagamento da cancelada recusado. Sem o controlo, uma forma errada do pedido (400, 401, 415, 422) passava por «referência cancelada». Com o primeiro `DELETE` falhado não se paga a cancelada. No fim, os pagamentos aceites tiram-se da fila (`DELETE /payments/{id}`), para não ficarem órfãos. Não toca na base.

**O que o guião não resolve.** O `outcome` não leva uuids, porque o *logger* recusa mais de seis algarismos. Por isso o guião não mostra que cobrança pagou. Com uma referência pagável de outra corrida, o `pagar` pagava essa: antes do 2.7 confirma-se no painel que só a da corrida está por pagar. Outro risco: o `kubectl exec` arranca um segundo `node` no contentor do `pay` (limite de 256Mi). Não se mediu, e a `saude` da corrida apanha um reinício.

**A referência pagável cancela-se com a encomenda** no `../services/pay/src/cancelamento.ts`. O consumidor do `pay` passa a receber o `order.cancelled` e o `order.expired` (`../db/subscricoes.py`). Os dois eventos são validados contra o contrato, e a cobrança só se cancela pelo `cancelCharge` se estiver `emitida` e antes do `valid_until`. Os outros casos:

- **Cobrança `iniciada`:** levanta, porque o `PUT` seguinte da emissão tornava pagável o que se apagasse agora. A repetição cancela-a.
- **Cobrança vencida, paga, expirada ou sem referência:** não pede nada.

**Não escreve na base:** o *ledger* não tem facto de cancelamento e o ticket não traz esquema. A cobrança fica `emitida` até a expiração do KAM-289 a passar a `expirada`.

**A falha do facilitador levanta:** o consumo reverte e o BullMQ repete o evento, até à DLQ. A encomenda já está fechada no COM, numa transacção que não é esta. O `../docs/tecnica/03` §12 passa a dar ao PAY a acção nos dois eventos (versão 1.14).

**A ligação ensaia-se,** e não só as funções. O efeito do consumidor vive em `../services/pay/src/consumo.ts`, que o `server.ts` usa. `../services/pay/tests/consumo.test.ts` passa os três eventos por ele e cruza o `EVENTOS_DO_PAY` com as linhas do `pay` no `../db/subscricoes.py`, nos dois sentidos.

**Hoje a acção está adormecida.** Com o COM de hoje, nenhum evento chega com a referência ainda pagável:

- o `order.expired` sai depois de a cobrança passar a `expirada` (KAM-289);
- o `order.cancelled` sai da encomenda `criada` sem cobrança, da confirmação do dono ou de `expirada → cancelada`;
- o `aguarda_pagamento` não tem aresta para `cancelada`.

O consumidor fica ligado para quando houver um cancelamento com a referência viva. É isso que o `03` §12 lhe dá.

**Dois limites que ficam ditos.** A regra do 404 continua a ser «erro» (`rps.ts`), e o critério diz que só muda com a medição na *sandbox*. Por isso:

- se o `DELETE` foi feito no facilitador e a resposta se perdeu no prazo, cada repetição recebe 404;
- se respondeu 2xx e o consumo não chegou a confirmar, a re-entrega recebe 404.

Nos dois casos o evento repete-se até à DLQ, onde fica visível.

### Opções para o fundador: o *callback* por referência

Entregues à coordenação a 2026-12-04, antes de qualquer código deste ponto.

**O facto que decide:** o nosso *callback* é `POST /hooks/pay/:provider/:webhook_token`, e o `webhook_token` é um segredo por conta. A documentação v2 diz que os `custom_fields` são copiados para o pagamento (**INDÍCIO**). Logo, um `callback_url` com o nosso URL levaria o *token* para cada pagamento, para a fila e para o painel da conta. O critério do `custom_fields` proíbe isso.

| | Opção | O que custa | O que dá |
|---|---|---|---|
| **A** | Só o *webhook* estático da conta; o `custom_fields` continua `{charge}` | o ensaio de fecho | o circuito prova-se na *sandbox* pela fila `GET /payments`, que a reconciliação lê; a corrida **verde** do runbook (o *callback*) espera que o URL do *webhook* seja configurado na conta da *sandbox*, como já esperava no KAM-278 |
| **B** | `callback_url` só em `staging`, com o URL da configuração do ambiente | o *token* da conta nos `custom_fields` (contra o critério), ou uma rota nova sem *token*, que reabre a autenticação do `hooks.ts` (KAM-053) | o ramo do *callback* prova-se sem esperar pela configuração da conta |
| **C** | `callback_url` em todos os ambientes | o mesmo de B, mais `prod`, que está fora do âmbito | não depender da configuração de cada conta nova |

**Recomendação: A.** B e C põem um segredo nos `custom_fields` ou reabrem a autenticação do *callback*, e nenhum dos dois cabe neste ticket. A documentação também não diz se o campo substitui o *webhook* da conta ou coexiste com ele, nem confirma a assinatura. Se o fundador quiser o *callback* sem a configuração da conta, a forma limpa é um ticket próprio para uma rota por referência sem segredo no URL.

### Decisão do fundador

**2026-12-04, opção A: só o *webhook* estático.** Chegou pela coordenação.

- **Os `custom_fields` ficam `{charge}`,** em todos os ambientes, e o `callback_url` não se envia. O `rps.ts` não muda: já recusava qualquer campo além de `charge` desde o KAM-056. O ensaio de fecho que o critério pede está em `../packages/core-ts/tests/pagamentos.proxypay.rps.test.ts`:
  - `callback_url`, `webhook_token`, `token`, `api_key` e `Authorization` recusam sem pedido nenhum;
  - o `PUT` leva só `amount`, `end_datetime` e `custom_fields = {charge}`, sem a chave.
- **O guião prova o circuito pela fila do `GET /payments`,** que a reconciliação do `pay` lê e confirma pelo mesmo *worker* do *callback*.
- **O ramo HTTP do *callback* fica por provar** até que o URL do *webhook* é configurado na conta da *sandbox* (`/hooks/pay/proxypay_rps/<token da conta>` sob o domínio de `staging`). Até lá não se dá por verde: a corrida **verde** do runbook (§4) exige a confirmação pelo *callback*.
- **Correcção de facto (2026-12-04, do fundador, pela coordenação).** Na *sandbox* do facilitador, o URL do *webhook* configura-o o fundador na própria conta, sem passar pelo suporte. As opções acima e este bloco diziam «pelo suporte»; o texto do critério 3 fica como o ticket o escreveu. A decisão A mantém-se.

### Verificação dos Critérios de Aceitação

Onze caixas: 8 critérios e 3 linhas de DoD. Medido no ramo `feature/KAM-297-sandbox` sobre a `publico/main` em `28415191`, a 2026-12-04, e com a `publico/main` em `184a1049` integrada.

**A chave da *sandbox* ainda não existe.** Por isso nenhum pedido foi feito ao facilitador. Tudo o que depende da corrida real fica por marcar, com o credor nomeado, e nada aqui o dá por verde. O mesmo vale para o ramo HTTP do *callback*, que espera pelo *webhook* estático da conta da *sandbox* (decisão A).

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Um comando versionado paga, na *sandbox*, a referência de uma encomenda de `staging`; recusa fora da *sandbox* e de `staging`, antes de abrir ligação; a chave vem do cofre do nó | **parcial** | Feito: o comando, as recusas e a chave, ver «O desenho» acima. `../services/pay/tests/sandbox.test.ts` tem um ensaio por recusa (seis valores de `KAMBA_ENV`, onze de base e oito formas de argumentos), cada um sem criar as dependências. O pagamento corre contra o servidor ProxyPay falso. Por medir: o pedido à *sandbox* real | a corrida com as chaves da *sandbox* (KAM-278) |
| 2 | O guião do KAM-281 usa-o para provar o circuito; a linha do `../docs/evidencia/KAM-281.md` §6 passa a verificada com a saída redigida, e a forma sobe a CONFIRMADO só com essa saída | **por marcar** | O guião já chama o comando: `pagar` e `cancelamento` em `../tools/compra_real/cli.py`, ensaiados em `TestPagamentoSimulado`, e o runbook passa a dizê-lo (1.1). A linha do §6 diz que o comando existe e que a forma continua INDÍCIO. Falta a corrida. Pela decisão A, o circuito prova-se pela fila do `GET /payments`, e o ramo HTTP do *callback* espera que o URL do *webhook* é configurado na conta da *sandbox* (`/hooks/pay/proxypay_rps/<token da conta>` sob o domínio de `staging`) | a corrida com as chaves da *sandbox*; e o URL do *webhook* configurado na conta da *sandbox*, para o ramo do *callback* |
| 3 | O *callback* por referência vai ao fundador antes do código, com opções; a resposta fica no bloco | **satisfeito** | «Opções para o fundador» e «Decisão do fundador», acima. As opções foram entregues antes de qualquer código deste ponto, e a resposta foi a opção A, a 2026-12-04 | — |
| 4 | O `custom_fields` continua fechado, com o ensaio que a decisão pedir, e sem segredo nenhum | **satisfeito** | Decisão A: só `{charge}`. `../packages/core-ts/tests/pagamentos.proxypay.rps.test.ts`: o `callback_url`, o `webhook_token`, o `token`, o `api_key` e o `Authorization` recusam sem pedido nenhum, e o `PUT` leva só `amount`, `end_datetime` e `custom_fields = {charge}`, sem a chave. Como a decisão não admite o `callback_url`, a recusa fora de `staging` não se aplica | — |
| 5 | A rota do cancelamento verifica-se na *sandbox*: a referência cancelada deixa de ser pagável; a saída fica no bloco, e o comentário do `rps.ts` muda com ela; a regra do 404 só muda com a medição | **parcial** | Feito: o modo `cancelamento` do comando mede a rota com controlo positivo: uma referência paga-se, a outra cancela-se duas vezes e tenta pagar-se, e os pagamentos aceites saem da fila. Os ensaios correm contra o servidor falso, incluindo a rota que não cancela, o `DELETE` que falha e o pagamento com forma errada (400, 401, 404, 415 e 422), que dá `sem_controlo` e não `verificado`. O comentário do `rps.ts` diz como se mede, e a regra do 404 não mudou. Por medir: a saída da *sandbox* real | a corrida com as chaves da *sandbox* |
| 6 | A referência pagável cancela-se com a encomenda, ao `order.cancelled` e ao `order.expired`; a falha do facilitador não bloqueia a encomenda e fica para repetir | **satisfeito** | `../services/pay/tests/cancelamento.test.ts`: os dois eventos com a forma dos contratos fazem `DELETE /references/{id}`, e a base não muda; o payload inválido e o tipo errado não chegam ao facilitador; a cobrança vencida, paga, expirada, falhada ou inexistente não pede nada; a `iniciada` levanta e a repetição cancela; o 429 levanta sem mudar a base, e a repetição cancela; o facilitador em baixo levanta sem mudar a base; o 404 continua a ser erro. A ligação: `../services/pay/tests/consumo.test.ts` passa os eventos pelo efeito que o `server.ts` usa e cruza-os com as subscrições de `staging`. Com o COM de hoje a acção está adormecida (ver «O desenho»). O `../docs/tecnica/03` §12 passa a 1.14 | — |
| 7 | Nada real no repositório | **satisfeito** | O anfitrião da *sandbox* é o público do facilitador, que o E2 §1 e o `../docs/tecnica/09` já citam. As referências e os pagamentos dos ensaios são fictícios (`9000…`, `1000000…`), e as chaves são literais de ensaio. A saída do comando e do guião sai redigida, pelo funil da evidência | — |
| 8 | Nenhum portão muda | **satisfeito** | `git diff --name-only refs/remotes/publico/main` não lista nada em `.github/` nem o `ci/thresholds.yaml`, e os *rulesets* não se tocaram. Esta secção conta para o piso do `lint_bloco` (235 emparelhados; o `MINIMO_DE_BLOCOS_MEDIDOS` fica em 117): o portão fica igual | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **por marcar** | Os critérios 1, 2 e 5 esperam pela corrida na *sandbox* | as chaves da *sandbox*, e o URL do *webhook* configurado na conta da *sandbox*, para o ramo do *callback* |
| 2 | Nenhum segredo, telefone, NIF, IBAN nem dado pessoal | **satisfeito** | A revisão procurou-os no *diff*. O comando só escreve `outcome` pelo *logger*, e o ensaio corre-o com o *logger* em modo estrito; a chave, a referência, a cobrança e a mensagem do erro não aparecem nas linhas (`../services/pay/tests/sandbox.test.ts`) | — |
| 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador de conta | **satisfeito** | O único anfitrião é o público do facilitador, já no canon. O *diff* não traz domínio nosso, endereço, nó nem conta | — |

#### Como se mediu

| Comando | Saída |
|---|---|
| `pnpm run typecheck` e `pnpm run test` em `services/pay` (contentor `node:24.21.0-trixie-slim`) | sem erros; 117 ensaios, 0 falhas |
| `pnpm run typecheck` e `pnpm run test` em `packages/core-ts` (o servidor ProxyPay falso responde ao `POST /payments`) | sem erros; 3722 ensaios, 0 falhas, antes do ensaio de fecho |
| `node --test tests/pagamentos.proxypay.rps.test.ts` em `packages/core-ts`, com o ensaio de fecho da decisão A | 50 ensaios, 0 falhas (os seis novos incluídos) |
| `pnpm run typecheck` e `pnpm run test` em `services/com` | sem erros; 753 ensaios, 0 falhas |
| `db/gate_bd.py`, `tests_pagamentos`, só a `test_servico_pay` (o contentor do gate, com um corredor focado) | 23 ensaios, OK, com o `TestPagaveis` novo; o `TestCadeias` vê a `SQL_COBRANCAS_PAGAVEIS` |
| `python -m unittest discover -s compra_real/tests -t .` (de `tools/`) | 109 ensaios, OK |
| `python -m unittest discover -s k3s_staging/tests -t .` (de `tools/`) | 111 ensaios, OK (o `test_aplicar` lê o `subscricoes_staging.py`) |
| Os linters dos gates 3, 3b (os três comandos) e 3c, de `tools/` com `--root ..` | conformes: `lint_refs`, `lint_handoff`, `lint_contagens`, `lint_backlog`, `lint_bloco` (235 emparelhados na árvore integrada com a `main` em `184a1049`, 0 achados, e o canário; `235 // 2` são 117), `canon_lint` (`check` e `canario`) e `dict_export --check` |
| `log_policy lint` e `canario`, `obs_lint`, `money_lint`, `env_lint`, `contract_diff check`, `scan_secrets tree` | 0 achados. O `log_policy` deu 1 achado na primeira versão, porque o comando escrevia no `stdout`; é por isso que o comando só fala pelo *logger* |
| `python -m unittest discover -s lint_bloco/tests -t .` (de `tools/`) | 47 ensaios, OK |

#### O que a revisão adversarial mudou

Uma revisão independente, sem o raciocínio de quem escreveu, sobre `3ae957ae`:

| # | Achado | Veredicto | O que se fez |
|---|---|---|---|
| 1 | O `cancelamento` dava `verificado` sem controlo positivo. Um 400, 401, 404, 415 ou 422 do `POST /payments` contava como «referência cancelada» | CONFIRMADO | Uma referência de controlo paga-se primeiro. Sem ela aceite, o desfecho é `sem_controlo`. Os cinco estados têm ensaio |
| 2 | Nenhum ensaio passava pela ligação (o `efeito` do `server.ts` e as subscrições) | CONFIRMADO | O efeito passa para o `consumo.ts`, com ensaio, e o cruzamento com o `subscricoes_staging.py` faz-se nos dois sentidos |
| 3 | O bloco dava o `pagar` com a corrida por argumento, e o critério 6 dizia que o facilitador em baixo também repetia e cancelava | CONFIRMADO | Corrigido no bloco |
| 4 | A acção do critério 6 está adormecida com o COM de hoje | PLAUSÍVEL | Dito no bloco e no `cancelamento.ts` |
| 5 | O `pagar` não diz que cobrança pagou, e com uma referência antiga pagável pagava essa | PLAUSÍVEL | O runbook manda confirmar no painel antes do 2.7, e o bloco di-lo |
| 6 | Um pagamento aceite cuja resposta se perdeu levava um segundo pagamento na repetição | PLAUSÍVEL | O `pagar` lê a fila antes de pagar (`sandbox_pagar_ja_na_fila`) |
| 7 | O `cancelamento` pagava depois de um `DELETE` falhado e criava um órfão | PLAUSÍVEL | Não paga. Os pagamentos aceites saem da fila no fim |
| 8 | A resposta perdida do `DELETE` também acaba na DLQ | PLAUSÍVEL | Dito no bloco |
| 9 | Um segundo `node` no contentor do `pay`, com o limite de 256Mi | PLAUSÍVEL | Não se mediu: dito no bloco, e a `saude` da corrida apanha um reinício |

### Handoff para Claude Code

```text
És o executor do ticket KAM-297 da KAMBÁ (o pagamento simulado, o callback por referência e a rota do cancelamento).
Lê specs/EPIC-05_Pagamentos_Billing.md (blocos KAM-056, KAM-278 e KAM-297), specs/EPIC-08_Topologia_Operacao.md (bloco KAM-281), packages/core-ts/src/pagamentos/proxypay/rps.ts, services/pay/, tools/compra_real/, docs/evidencia/KAM-281.md §6 e docs/tecnica/03_Core_Comercio.md §12.
Objectivo: o guião prova a compra na sandbox sem dinheiro real; o callback por referência fica decidido; a rota do cancelamento fica verificada e a referência pagável cancela-se com a encomenda.
Regras: o callback por referência vai ao fundador antes do código; o custom_fields fica fechado e sem segredos; o comando recusa fora da sandbox e de staging; a chave vem do cofre do nó; nada real no repositório.
Testes: as recusas do comando, o custom_fields fechado, o cancelamento ao order.cancelled e ao order.expired com a falha do facilitador, e a corrida na sandbox.
```

---

## KAM-298 — A loja cuja única conta está `suspenso` sai da volta da expiração, e as cobranças dela ficam `emitida`

| Campo | Valor |
|---|---|
| Epic | EPIC-05 — Pagamentos e Billing |
| Fase | 1 |
| Tipo | fix |
| Prioridade | P1 |
| Estimativa | S |
| Dependências | KAM-288, KAM-289 |
| Bloqueia | — |
| Responsável sugerido | Equipa de pagamentos (com o Responsável de Segurança) |
| Documentos de referência | `../services/pay/src/expiracao.ts`, `../services/pay/src/reconciliacao.ts`, `../packages/core-ts/src/pagamentos/estados.ts`, `../db/tests_pagamentos/`, `specs/02_Dicionario_de_Dados_Canonico.md` (o estado da conta de pagamento e os estados em que a conta cobra), os blocos do KAM-288 (decisão 2A) e do KAM-289 (decisão 4A) |

### Contexto

Aberto pela coordenação a partir da revisão adversarial do KAM-288 (PR #324), por decisão do fundador de 2026-12-04 («Fica para ticket», respondida no chat da coordenação). Não é entregue no mesmo PR.

As duas decisões que se cruzam, as duas do fundador:

- **Decisão 2A do KAM-288:** as lojas que o serviço de pagamentos percorre vêm de uma porta `SECURITY DEFINER`, a `pay_lojas_a_reconciliar`, que devolve só o `tenant_id`. Os estados da conta estão **fixos dentro dela** (os dois em que a conta cobra, `ativo` e `teste_sandbox_ok`), porque com os estados livres o papel listava as lojas em qualquer estado: é o achado da revisão do KAM-288 que os fixou.
- **Decisão 4A do KAM-289:** a cobrança só expira depois de a conta se reconciliar, e a conta `suspenso` também se reconcilia antes de expirar.

Medido por leitura sobre o ramo do KAM-288 (**CONFIRMADO** lá, e mede-se outra vez aqui): a volta da expiração percorre as lojas que a porta devolve e, dentro de cada uma, reconcilia todas as contas do facilitador em qualquer estado. Logo a conta `suspenso` reconcilia-se quando a loja tem **outra** conta num estado que cobra. Uma loja cuja **única** conta do facilitador está `suspenso` não sai da porta, não entra na volta, e as cobranças `emitida` dela ficam `emitida` para sempre: a encomenda não expira, a reserva não se liberta e o `payment.expired` não sai. O bloco do KAM-288 já o diz como limite («até a conta voltar, ou até um ticket que o decida»). Este é o ticket.

### Objectivo

Que uma cobrança `emitida` vencida de uma loja cuja única conta está `suspenso` se reconcilie e expire como as outras, sem devolver ao papel do serviço de pagamentos a lista das lojas em qualquer estado.

### Critérios de Aceitação

- [x] **A forma vai ao fundador antes do código,** com opções e o que cada uma abre ao papel `kamba_pay_encomendas`. Pelo menos: **(a)** alargar a porta aos estados que se reconciliam (os dois que cobram e o `suspenso`), fixos na função como hoje, com a volta de reconciliação a continuar a filtrar pelo estado de cada conta; **(b)** uma segunda porta só para a expiração, que devolve as lojas com cobrança `emitida` vencida, seja qual for o estado da conta; e se o `revogado` entra ou fica de fora, e porquê. A resposta fica no bloco, e até lá os critérios seguintes ficam por marcar.
- [x] **A loja só com conta suspensa expira:** um ensaio contra o PostgreSQL, com o papel `kamba_pay_encomendas`, monta uma loja cuja única conta do facilitador está `suspenso`, com uma cobrança `emitida` vencida há mais da folga e a fila do facilitador limpa, e a cobrança passa a `expirada` com o `payment.expired` publicado. O ensaio corre **vermelho** sobre a porta da `main` de hoje.
- [x] **O pagamento que existe continua a ganhar:** a mesma loja com um pagamento na fila do facilitador não expira, e com o facilitador sem resposta adia (decisão 4A do KAM-289).
- [x] **O papel não ganha mais do que a forma aprovada:** o ensaio de recusa da porta (a variável ligada à mão não abre nada, só o papel novo a executa, e as listas fechadas das funções que leem a conta) continua verde; uma loja num estado que a forma aprovada deixa de fora (pelo menos uma conta `nao_iniciado`) não é devolvida, e o ensaio diz que corre vermelho com os estados livres.
- [x] **A volta de reconciliação de 5 min não muda de comportamento** para as contas que não cobram: uma conta `suspenso` continua a ser saltada lá, com um ensaio que o prove.
- [x] **As listas fechadas do *gate* 8**, se a forma aprovada mexer em função, política ou `EXECUTE`, ganham a alteração com a contagem medida; a `ci/secdef_allowlist.yaml` ganha a porta nova, se a houver.
- [x] **Nenhum portão muda:** nada em `.github/`, no `ci/thresholds.yaml` nem nos *rulesets*.

### Detalhes Técnicos

- **Componentes:** a porta da `0097` (ou uma nova), o `../services/pay/src/expiracao.ts` e os ensaios da base.
- **Esquema:** provavelmente uma revisão, com vaga pedida à coordenação; nenhum contrato de evento novo.
- **Ordem:** depende do KAM-288 e do KAM-289 estarem na `main`. A porta nasce no KAM-288.
- **Canon:** o dicionário só muda se a forma aprovada nomear uma porta ou um conjunto de estados novo.
- **Fora do âmbito:** o que acontece à conta `suspenso` em si (a transição `suspenso → revogado` é a dívida 152), e cancelar a referência no facilitador, que é do KAM-297.

### Testes Requeridos

- A loja só com conta suspensa, contra o PostgreSQL, vermelho sobre a porta de hoje.
- O pagamento na fila e o facilitador sem resposta, na mesma loja.
- As recusas da porta, e uma loja num estado que a forma aprovada deixa de fora.
- As listas fechadas do *gate* 8, se mudarem.

### Definition of Done

- [x] Critérios satisfeitos, com o comando e a saída de cada medição registados.
- [x] Nenhum segredo, telefone, NIF, IBAN nem outro dado pessoal em ficheiro versionado.
- [x] Nenhum domínio, endereço, nome de nó, porta exposta nem identificador de conta, app ou número em ficheiro versionado; a saída arquivada fica redigida.

### Opções para o fundador

Levadas à coordenação a 2026-12-04, antes do primeiro *commit*, com o defeito medido por leitura na `main` de então: a volta da expiração e a de 5 min tiram as lojas da mesma porta (`deps.lojas`), e a porta só devolvia as lojas com conta em `ativo` ou `teste_sandbox_ok`.

- **(a) Alargar a porta (recomendada):** os estados fixos passam a `ativo`, `teste_sandbox_ok` e `suspenso`, por `CREATE OR REPLACE` com a mesma assinatura. Nenhum GRANT muda (o `CREATE OR REPLACE` guarda a ACL), a entrada do `EXECUTE_POR_FUNCAO` fica igual, a chave da `../ci/secdef_allowlist.yaml` também, e a lista fechada das funções que leem a conta como dono continua a ter uma porta. O papel passa a saber também o `tenant_id` das lojas com conta suspensa, e mais nada.
- **(b) Uma segunda porta pelas cobranças vencidas, seja qual for o estado da conta:** pedia uma política nova do dono na `payment_charges`, presa a uma variável que qualquer papel liga à mão. O que essa variável abre é código do dono a ler a cobrança na mesma transacção, e a `append_payment_event`, que o próprio `kamba_pay_encomendas` executa, lê a cobrança só pelo `id` e deixa o isolamento à RLS (`0035`). Mais uma entrada no `EXECUTE_POR_FUNCAO`, na *allowlist*, no inventário do X-05 e no dicionário.
- **(c) Uma segunda porta sobre a conta, só com o `suspenso`:** o papel executa as duas, pelo que sabe a união, que é a (a); custa uma segunda função que lê a conta como dono e as entradas novas da (b).
- **O `revogado` (recomendado: fica de fora):** nenhum escritor leva hoje uma conta a `revogado` (só a máquina pura de `../packages/core-ts/src/pagamentos/estados.ts` tem a aresta, e a `suspenso → revogado` não existe, dívida 152); o estado é terminal e ficaria na porta para sempre; e com a credencial revogada a reconciliação falha sempre, pelo que a cobrança adiava (4A) e não expirava na mesma.

### Decisões do fundador

| Data | Autor | Pergunta | Decisão |
|---|---|---|---|
| 2026-12-04 | O fundador (respondida no chat da coordenação, e trazida por ela) | 1. A forma | **(a):** alargar a porta ao `suspenso`, com os estados fixos na função; revisão `0098` por `CREATE OR REPLACE`, e o `downgrade` repõe o corpo da `0097` |
| 2026-12-04 | O fundador (idem) | 2. O `revogado` | **Fica de fora.** O limite fica escrito no bloco, com os credores |
| 2026-12-04 | O fundador (idem) | O canon | **Autoriza** a emenda ao §3.88 do dicionário e a prosa da `razao` na `../ci/secdef_allowlist.yaml` |

### O limite que fica: a cobrança viva de uma conta `revogado`

Uma cobrança `emitida` cuja única conta da loja chegue a `revogado` continua fora da volta da expiração, e fica `emitida`. Hoje não é alcançável — nenhum escritor faz a transição —, e o sítio certo para a fechar é o encerramento drenar ou cancelar as cobranças vivas antes de revogar: a aresta `suspenso → revogado` é a **dívida 152**, e o cancelamento da referência no facilitador é o `cancelCharge` do **KAM-297**. Ficam esses os credores.

### O que se fez

- **A revisão `0098`** (`../db/migrations/versions/0098_lojas_com_conta_suspensa.py`): o `CREATE OR REPLACE` da `pay_lojas_a_reconciliar` com o `IN` em `ativo`, `teste_sandbox_ok` e `suspenso`, e o resto do corpo igual ao da `0097`; o `downgrade` repõe o corpo da `0097`. Os dois corpos estão por extenso, porque o *gate* 3b lê a revisão sem a correr.
- **Nenhum código de produção muda de comportamento.** O `../services/pay/src/reconciliacao.ts` muda só o comentário da porta; a expiração já reconciliava a conta suspensa (4A), e a volta de 5 min já a saltava pelo `podeCobrar`. O que faltava era a loja chegar à volta.
- **O canon:** a linha da porta no §3.88 do dicionário (emenda 1.161, com o `canon/dicionario.yaml` regenerado) e a prosa da `razao` da porta na `../ci/secdef_allowlist.yaml`. A chave da *allowlist*, o `EXECUTE_POR_FUNCAO` e o inventário do X-05 ficam iguais.

### Achados da revisão adversarial

Uma revisão adversarial independente, read-only, sobre o *diff* (a migração, os ensaios, o TypeScript e o canon). Nenhum defeito bloqueante. Os corpos da função comparados por *script* (o da `0098` é o da `0097` com o `IN` alargado; o `downgrade` é o da `0097` exacto), o `CREATE OR REPLACE` a guardar a ACL e o dono, as listas fechadas presas à assinatura e não ao corpo, e o *gate* 3b corrido: **MORTOS**, medidos.

| # | Achado | Estado | O que se fez |
|---|---|---|---|
| 1 | A loja só com conta suspensa só expira se o facilitador ainda responder pela chave dessa conta: sem resposta, adia sem tecto (4A), com o alerta da 1 h. A prosa prometia «expiram» | PLAUSÍVEL (depende do que o facilitador faz à chave numa suspensão, NÃO VERIFICADO) | A prosa da `0098`, do §3.88 e da *allowlist* passa a dizer «entram na volta da expiração», e o limite fica escrito abaixo |
| 2 | A volta de 5 min aborta inteira se o `conhecerLoja` de uma loja falhar (o `contas()` não tem `try` por loja); a `0098` só acrescenta lojas a essa lista | PLAUSÍVEL, anterior a este ticket | Fica escrito abaixo como limite; não se muda aqui (fora do âmbito, e não é deste defeito) |
| 3 | Os três ensaios novos do `expiracao.test.ts` ficam verdes também sobre a `main`: as lojas são uma lista fixa | CONFIRMADO (cosmético) | O cabeçalho diz que são de não-regressão e onde se mede a correcção |
| 4 | Um ensaio PostgreSQL novo não passava pela porta, e a docstring descrevia uma volta que não corre | CONFIRMADO (cosmético) | Os dois ensaios começam pela porta (os dois vermelhos sobre a `0097`), e a docstring diz o que o ensaio escreve |
| 5 | A semente levava a conta de `teste_sandbox_ok` a `suspenso`, aresta que a máquina não tem | CONFIRMADO (baixo) | A semente passa por `ativo` |
| 6 | O PR do KAM-295 toma também a versão 1.160 do dicionário; o do KAM-297 toca no `test_servico_pay.py` | CONFIRMADO (integração) | Renumerado na integração: o dicionário passa a 1.161 e o EPIC-05 a 1.31, depois do KAM-295 e do KAM-297; o `test_servico_pay.py` fundiu sem conflito |

### Os limites que ficam

- **A suspensão que corta a chave no facilitador:** a cobrança adia e alerta, e não expira (4A). Se o facilitador recusar a chave de uma conta suspensa, a loja volta a ter cobranças `emitida` paradas, agora com alerta. NÃO VERIFICADO: o que o ProxyPay faz à chave numa suspensão.
- **A volta de 5 min sem `try` por loja**, anterior a este ticket: uma loja cuja leitura das contas falhe deixa a volta inteira por fazer nesse ciclo.
- **O `revogado`**, na secção acima, com os credores dívida 152 e KAM-297.

### Verificação dos Critérios de Aceitação

Dez caixas (7 critérios e 3 linhas de DoD). Medido no ramo `fix/KAM-298-conta-suspensa` sobre a `publico/main` em `e0cc5eb2`, a 2026-12-04, e integrado depois com a `main` em `85b604fa` (o KAM-296, que não toca nesta superfície além do piso do `lint_bloco`) e em `3a276c67` (o KAM-300, o KAM-295 e o KAM-297 fundidos: renumeram o dicionário, o EPIC-05 e o piso, e o `test_servico_pay.py` fundiu sem conflito).

| # | Critério | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | A forma ao fundador antes do código, com opções e o que cada uma abre ao papel; o `revogado` decidido; a resposta no bloco | **satisfeito** | «Opções para o fundador» e «Decisões do fundador» (2026-12-04, opção a e o `revogado` de fora), entregues à coordenação antes do primeiro *commit* | — |
| 2 | A loja só com conta suspensa expira, contra o PostgreSQL e com o papel `kamba_pay_encomendas`; vermelho sobre a porta de hoje | **satisfeito** | `../db/tests_pagamentos/test_servico_pay.py`, `TestLojaSoComContaSuspensa.test_entra_pela_porta_e_a_cobranca_vencida_expira`: a porta devolve a loja, o `conhecerLoja` lê a conta `suspenso`, a vencida lê-se, o `cobranca_expirada` do sistema leva a `expirada` e o `payment.expired` sai com o produtor. A fila limpa: `../services/pay/tests/expiracao.test.ts`, «com a fila limpa, expira» (não-regressão: as lojas são uma lista fixa). **Vermelho** com o corpo da `0097` reposto à mão na mesma base | — |
| 3 | O pagamento que existe continua a ganhar; sem resposta adia (4A) | **satisfeito** | `test_o_pagamento_da_fila_ganha_e_a_expiracao_e_recusada` (PostgreSQL: o pagamento confirma numa conta suspensa, a cobrança deixa de ser vencida e a porta recusa a expiração); `expiracao.test.ts`, «sem resposta do facilitador, adia e nao expira», e o ensaio do KAM-289 «uma conta suspensa tambem se reconcilia antes de expirar» | — |
| 4 | O papel não ganha mais do que a forma aprovada: as recusas da porta verdes; uma loja num estado de fora não sai, vermelho com os estados livres | **satisfeito** | `../db/tests_pagamentos/test_papel_do_pay.py`, `TestLojasAReconciliar`: os seis ensaios de recusa da `0097` verdes (a assinatura só aceita o facilitador, só o papel novo a executa, a variável à mão não abre nada, a política só do dono, e as três listas fechadas das funções que leem a conta); `test_os_estados_que_a_forma_deixa_de_fora_nao_saem` (uma loja só com conta `nao_iniciado` e outra só com `revogado` não saem, e o `IN` medido na definição); e `test_a_descida_da_0098_repoe_os_dois_estados_e_o_execute_fica` | — |
| 5 | A volta de 5 min não muda de comportamento: a conta `suspenso` continua saltada, com ensaio | **satisfeito** | `expiracao.test.ts`, «a volta de 5 min continua a salta-la»: com a loja na lista e um pagamento na fila, o `volta()` do `reconciliadorNaBase` não reconcilia a conta, não lê a fila (zero `GET`) e a cobrança fica `emitida` | — |
| 6 | As listas fechadas do *gate* 8, se a forma mexer em função, política ou `EXECUTE`; a *allowlist* ganha a porta nova, se a houver | **satisfeito** | Muda o corpo de uma função e nenhum `EXECUTE`, política ou porta: `TestExecutePorFuncao` (`../db/tests/test_privilegios.py`) verde sem alterar a lista; o inventário do `../db/tests_isolamento/test_x05_catalogo.py` verde sem alteração; a chave da *allowlist* igual, com a prosa da `razao` emendada | — |
| 7 | Nenhum portão muda | **satisfeito** | `git diff --name-only refs/remotes/publico/main` não lista nada em `.github/` nem o `ci/thresholds.yaml`; os *rulesets* não se tocaram. O piso do `lint_bloco` conta esta secção (`MINIMO_DE_BLOCOS_MEDIDOS`: 236 medidos na árvore integrada com a `main` em `3a276c67`, e sobe para 118), que é a regra dele e não uma mudança de portão | — |

#### Definition of Done

| # | Linha | Estado | Evidência | Credor |
|---|---|---|---|---|
| 1 | Critérios satisfeitos, com o comando e a saída de cada medição | **satisfeito** | «Como se mediu», abaixo | — |
| 2 | Nenhum segredo, telefone, NIF, IBAN nem dado pessoal | **satisfeito** | As referências e os identificadores dos ensaios são fictícios (série 100000050, 700000104) e as chaves são literais de ensaio | — |
| 3 | Nenhum domínio, endereço, nó, porta exposta nem identificador de conta | **satisfeito** | O *diff* não traz nenhum | — |

#### Como se mediu

| Comando | Saída |
|---|---|
| `db/gate_bd.py` (`com_contentor`, sem o limite de 900 s), os módulos tocados: `tests_pagamentos.test_papel_do_pay`, `test_servico_pay`, `test_downgrade`, `tests.test_privilegios` e `tests_isolamento.test_x05_catalogo` | 117 ensaios, OK. A suite inteira fica para o CI |
| Na mesma base, o corpo da `0097` reposto à mão e os ensaios novos outra vez | 4 vermelhos de 10: `test_devolve_so_o_tenant_das_lojas_que_se_reconciliam`, `test_os_estados_que_a_forma_deixa_de_fora_nao_saem`, `test_entra_pela_porta_e_a_cobranca_vencida_expira` e `test_o_pagamento_da_fila_ganha_e_a_expiracao_e_recusada`. Corrido outra vez depois dos achados da revisão: os mesmos 117, OK |
| `node --test tests/*.test.ts` em `services/pay` (contentor `node:24.21.0-trixie-slim`), depois do `tsc` do `packages/contracts`, do `packages/core-ts` e do `services/pay` | 49 ensaios, 0 falhas; sem erros de tipos |
| `node --test tests/*.test.ts` em `services/com` | 753 ensaios, 0 falhas |
| Os linters dos gates 3, 3b (os três comandos) e 3c, e as suites das ferramentas tocadas | conformes |

### Handoff para Claude Code

```text
És o executor do ticket KAM-298 da KAMBÁ (a loja só com conta suspensa na expiração).
Lê specs/EPIC-05_Pagamentos_Billing.md (blocos KAM-288, KAM-289 e KAM-298), services/pay/src/expiracao.ts, services/pay/src/reconciliacao.ts e a revisão 0097.
Objectivo: a cobrança vencida de uma loja cuja única conta está suspenso reconcilia-se e expira.
Regras: a forma vai ao fundador antes do código; o papel não volta a listar lojas em qualquer estado; migração com vaga.
Testes: a loja só com conta suspensa contra o PostgreSQL, vermelho sobre a porta de hoje; o pagamento que ganha; as recusas da porta.
```

---

## Riscos do Epic e itens NÃO VERIFICADOS

| Risco / item | Estado | Impacto | Mitigação ou critério de saída | Decisão |
|---|---|---|---|---|
| Sem contrato de facilitador a tempo (banco, EMIS, ProxyPay/AppyPay) | NÃO VERIFICADO (prazos de onboarding, semanas por banco) | Sem camada de pagamento autenticado | `ManualProvider` com limites; KAM-056 atrás de *flag*; H5 como gatilho de pivô | D4 |
| Preços do ProxyPay; rate limit; janela de duas chaves; assinatura do callback OPG | NÃO VERIFICADO | Custo e segurança do adaptador | Perguntas por escrito (KAM-103); OPG como dica + `status_pull`; nada em configuração antes de resposta escrita | D4 |
| Assinatura, *retries* e idempotência da AppyPay | NÃO VERIFICADO (INDÍCIO por SDKs) | Segundo facilitador inviável | KAM-057: só implementar com HMAC ou consulta confirmada | D4 |
| Enquadramento BNA do desenho A (facilitador técnico), do *push* OPG e da comissão | INDÍCIO até parecer (a confirmar por parecer) | Infracção regulatória | Guardas G-1..G-6; comissão desligada; `parecer_ref` obrigatório para activar | D8 |
| Canal operacional da KAMBÁ para falar com o dono (régua) e categoria Meta do *template* de cobrança | NÃO VERIFICADO | Régua sem canal legítimo | `OwnerNotifier` com *fallback* de ops; pergunta escrita à Meta | D10, D2 |
| Comprovativo falso no `ManualProvider`; conta WhatsApp do dono sequestrada | CONFIRMADO (fraude documentada) | Perda por fraude | Desafio de valor, dupla verificação, limites diários, notificação por segundo canal | — |
| Limites do `ManualProvider` (50 000 / 20 000 Kz), régua D+3/7/10, banda cambial ±5%, limiares de anomalia | Propostas | Calibração errada | Calibrar no Piloto com dados reais; valores em `entitlements` e configuração versionada | — |
| Divergência de contrato `valor_minor` (03/04) vs `valor_kz` (06 §4) e `callback_hmac_ok` vs `authn_ok` | Inconsistência documental | Contratos de evento incompatíveis | KAM-055 fixa `valor_minor` e `authn_ok`; actualizar `../docs/tecnica/06` | — |
| PME informal sem NIF fora do pagamento integrado | NÃO VERIFICADO (pessoa singular) | Segmento sem T2 | T1 com limite mais baixo ou T0; decisão de produto/GOV | D4 |
| Quem paga os custos em USD e o regime cambial/fiscal da receita | NÃO VERIFICADO | Margem e conformidade | Registar com contabilista antes de preços finais; alerta de margem em KAM-081 | D9 |
| Localização dos dados de pagamento (Luanda vs JNB) | Em aberto | Transferência sem registo APD | Seguir KAM-069/KAM-105; dados sintéticos até lá | D1 |

---

## Tabela de aprovação

| Papel | Nome | Assinatura | Data |
|---|---|---|---|
| Arquitecto de Plataforma |  |  |  |
| Responsável de Segurança |  |  |  |
| Responsável de Produto |  |  |  |

---

## Controlo de versões

| Versão | Data | Descrição | Autor |
|---|---|---|---|
| 1.0 | Outubro 2026 | Emissão inicial: 9 tickets (KAM-052 a KAM-060) — interface PaymentProvider, ledger, ManualProvider, eventos de pagamento, ProxyPay, avaliação AppyPay, régua, billing da plataforma e anomalias. | Equipa KAMBÁ |
| 1.1 | Outubro 2026 | KAM-129: as 3 referências ao anexo E2 e ao directório de evidência passam a `../docs/tecnica/evidencia/…`; antes não resolviam de posição nenhuma. Sem alteração de conteúdo técnico. | Equipa KAMBÁ |
| 1.2 | Outubro 2026 | KAM-145: os **16** caminhos dentro dos blocos de *handoff* passam a ser relativos à raiz do repositório, que é onde o executor corre; lidos de lá, antes apontavam para **fora** da árvore. A regra ficou declarada em `specs/01_Engineering_Standards_e_Handoff.md` §5, e o gate `lint_handoff` passa a recusá-los. Fora dos blocos de *handoff* nada muda. Sem alteração de conteúdo técnico. | Equipa KAMBÁ |
| 1.3 | Outubro 2026 | **KAM-052 entregue.** Secção «Verificação dos Critérios de Aceitação» no bloco, com os **nove** critérios e as **seis** caixas do DoD, cada um com prova nomeada. **Catorze caixas marcadas e uma vazia**, e a vazia é a dos **dois revisores**: metade cumpre-se (a decisão sobre o `humanOnly` está no PR) e a outra não — nesta fase funde-se com CI verde sem esperar revisão humana, e uma revisão adversarial é evidência e não um revisor. Fica dito no PR que este é um ticket **P0 de dinheiro** e que o critério pede dois revisores **explicitamente**, porque é informação que o fundador pode querer usar para abrir excepção. **Duas divergências face à letra, declaradas:** a regra de activação segue os *Detalhes Técnicos* e não o critério 2 (o `desconhecido` do AppyPay activava-se pela letra, dívida 151), e o `beneficiary_kind` segue o dicionário §3.4 e não o §6.2 (o gate 3b devolve dezanove achados sobre uma migração copiada à letra, dívida 149). **O `tenant_id` anulável foi decidido pelo fundador** (2026-10-29) contra uma lista fechada que dizia que as duas da auditoria eram as únicas. **E uma revisão adversarial independente reprovou o ramo** com 23 achados CONFIRMADO, 5 deles *must fix* — três eram barreiras que não podiam falhar nas condições em que tinham sido declaradas satisfeitas: o *harness* dava verde a um adaptador que não verifica assinatura nenhuma, o *lint* de dinheiro não via o idioma da casa, e o `capabilities.metodos` não era lido por linha nenhuma. Todos corrigidos; registo em `../docs/analises/ANALISE-41-interface-paymentprovider.md`. | Equipa KAMBÁ |
| 1.4 | Novembro 2026 | **KAM-053 entregue.** Secção «Verificação dos Critérios de Aceitação» no bloco, com os **nove** critérios e as **sete** caixas do DoD, cada um com prova nomeada. **Onze caixas marcadas e cinco vazias**, e as cinco têm razão escrita: o critério 9 pede uma coluna com um nome que é **variante de nível 1** do *gate* 3b (`callback_hmac_ok`) e nenhuma excepção o salva — a vista existe com `authn_hmac_ok` e o que este ticket entrega é a medição, porque mudar o que o *gate* aceita é regra de bloqueio; a privacidade cumpre-se numa metade (a porta recusa um `payload` ou um `motivo` com padrão de telefone, com os mesmos padrões do `evt_emitir`) e não na outra (mascarar referências em logs, que exige o serviço `pay`); a observabilidade emite duas das três métricas e nenhuma chega a um colector; e os **dois revisores** não se cumprem, como no KAM-052 — fica dito que é um **P0 de dinheiro** e que o critério os pede explicitamente. **Decide a pergunta que o `../docs/tecnica/04` §6.2 deixou escrita para este ticket:** o `authn_method` fica com quatro valores, e a premissa da pergunta era falsa — um `pagamento_confirmado` **nunca** é `sistema`, porque a restrição `confirmar_exige_autenticacao` não o inclui e a base recusa (medido). **Quatro defeitos que a suite apanhou na própria revisão**, todos corrigidos: o `STRICT` do `payment_event_row_hash` com o `coalesce` no corpo em vez de nos chamadores (62 ensaios no mesmo `23502`); o papel novo sem `USAGE` no esquema; a guarda de PII do `evt_emitir` que **não vê** o `payload` do ledger, de onde saiu a guarda da própria porta; e a chave do `ci/secdef_allowlist.yaml` sem os nomes dos parâmetros, que o `pg_get_function_identity_arguments` inclui — a `audit_encadear()` escondeu-o desde o KAM-004 por não ter argumentos, e a primeira entrada com argumentos deu seis falhas no X-05. **Um achado sobre uma barreira que não se consegue exercitar:** o `WITH CHECK` da `tenant_iso` sobre a `payment_charges` é inalcançável pelo `kamba_app`, porque o `assert_beneficiary` corre `BEFORE INSERT` e recusa primeiro nas duas formas de o tentar — fica medido em vez de suposto. | Equipa KAMBÁ |
| 1.5 | Novembro 2026 | **KAM-053, revisão adversarial: o ramo foi reprovado e corrigido.** Doze classes procuradas, doze achados, onze confirmados por medição, três `must fix` — e os três tinham a mesma assinatura, que é o modo de falha que esta casa nomeia: **a caixa estava marcada e o ensaio que a apoiava media outra coisa.** O mais grave: o `kamba_app` criava uma cobrança **já em `paga`** com zero eventos no ledger, porque o `estado` tinha domínio e não tinha valor inicial imposto — a caixa do DoD dizia «não existe caminho de código que escreva `paga` fora de `append_payment_event`» e tentava quatro vias, e a quinta era a óbvia; e o único detector, o *job* do §8, excluía-a por construção, porque só compara cobranças **com** eventos. Os outros dois: as duas vistas sem `GRANT` (a âncora externa falhava na primeira execução real, e nenhum ensaio o via porque os de catálogo inspeccionam como administrador), e **nove** das vinte e três colunas do ledger fora da cadeia de *hashes* — o `actor_id` e o `tenant_id` incluídos —, com o ensaio nomeado a varrer as posições de argumento da função, isto é, só os campos que já estavam dentro. Todos corrigidos com ensaio próprio, mais seis `should fix` (o `p_account_id => NULL` a saltar o G2, a enumeração do `webhook_token` pelo papel dos *webhooks*, o `pagamento_orfao` que a sua própria tabela torna impossível de escrever, duas células do dicionário erradas e a afirmação de que o 404 é uniforme no tempo). **E catorze mutações, com uma que sobreviveu** e que era um ensaio a escrever o estado que outro ensaio afirma — hoje as catorze são apanhadas. As caixas marcadas continuam onze e as vazias cinco; o que mudou foi o que as apoia. | Equipa KAMBÁ |
| 1.6 | Novembro 2026 | **KAM-172:** a allowlist `EM_UNIDADE_MENOR` do *gate* 8 está **ratificada** (2026-11-03, [`../docs/adr/ADR-L008-allowlist-de-colunas-em-unidade-menor.md`](../docs/adr/ADR-L008-allowlist-de-colunas-em-unidade-menor.md)). O **KAM-053** fundiu **no mesmo dia** da decisão e inscreveu as suas três entradas com a pergunta escrita como aberta (a ordem dentro do dia é INDICIO: o *commit* tem hora, a decisão tem data) — o ADR-L008 cobre-as, e nenhuma se mexe. O bloco leva a nota; o **KAM-055** leva a sua, que é outra: ele não acrescenta coluna de dinheiro nenhuma a `platform` (a `payment_charges` e a `payment_events` já vieram com o KAM-053) e a divergência do doc 06 §4, que exemplifica `valor_kz`, continua a resolver-se contra o sufixo `_kz`, agora com canário que o prova. | Equipa KAMBÁ |
| 1.7 | Novembro 2026 | **KAM-175** acrescentado, e **não entregue no mesmo PR**: o que se entrega é o ticket, não a correcção. Fecha a dívida 175 de [`../docs/dividas-documentais.md`](../docs/dividas-documentais.md), que a revisão adversarial do KAM-044 mediu de passagem: a barreira *append-only* da `platform.payment_events` tem um caso que passa, e é o que não apaga nada. O `payment_events_imutavel` da `0029` é `FOR EACH ROW` e **não dispara quando não há linhas**; o `payment_events_sem_truncate` é `FOR EACH STATEMENT` mas só em `BEFORE TRUNCATE`. Logo um `DELETE` com um predicado que não casa devolve `DELETE 0` e passa. **Medido a 2026-11-03 contra um PostgreSQL 18.6 real** (`pgvector/pgvector:0.8.7-pg18`, a imagem do `../infra/compose/docker-compose.dev.yml`), com a forma da `0029` reproduzida numa tabela de ensaio — e a medição acrescentou à dívida **duas coisas que ela não dizia**. Primeira: o `UPDATE` sem linhas **também** passa (`UPDATE 0`), pela mesma razão, pelo que são duas metades e não uma. Segunda: a forma que o KAM-044 escreveu para o `order_state_log` — `BEFORE TRUNCATE OR DELETE … FOR EACH STATEMENT` — fecha o `DELETE` e **deixa o `UPDATE` aberto**, pelo que copiá-la era repetir um nível abaixo a omissão que este ticket fecha. O ticket impõe `BEFORE TRUNCATE OR DELETE OR UPDATE … FOR EACH STATEMENT`, sem *trigger* novo e sem função nova: os dois nomes ficam como estão, que é o que mantém verdes o `TestTriggersSaoAlways` e os dois confrontos do `test_downgrade.py`. Três coisas ficam escritas por medição e não por suposição: o canário tem de desligar **só** o *trigger* por instrução (com os dois ligados, nenhum ensaio distingue qual deles mordeu); o `payment_events_imutavel` passa a ser **estritamente redundante** e a recomendação é ficar, porque o `_desligar_trigger` do `test_cadeia.py` o desliga pelo nome; e esse mesmo `_desligar_trigger` é **o único ensaio que a alteração quebra**, pelo que passa a desligar os dois. A escolha entre editar a `0029` e abrir revisão nova fica decidida por uma pergunta de facto — existe ambiente onde a `0029` já foi aplicada e que não se reconstrói de zero? — e não por preferência. P1, `fix`, S, depende do KAM-053, que ganha o recíproco no `Bloqueia`. **E três tabelas irmãs ficam de fora de propósito**: a `platform.audit_log` (KAM-012), a `platform.tool_audit` (KAM-028) e a `dat.llm_call_log` (KAM-030) escrevem a mesma forma da `0029` com as duas metades abertas, e a barreira de uma tabela decide-se em quem a tem — ficam na **dívida 176**, com credor por tabela. O segundo critério de saída deste epic **não se emenda aqui**: o `kamba_ops` que ele nomeia é a dívida 167, com credor KAM-053. | Equipa KAMBÁ |
| 1.8 | Novembro 2026 | **KAM-175 entregue.** Secção «Verificação dos Critérios de Aceitação» no bloco, com os **nove** critérios e as **onze** caixas do DoD, cada um com ensaio nomeado e saída de execução. **Vinte caixas marcadas e nenhuma devolvida** — e isso é excepção neste epic, pelo que vale dizer porquê: os nove critérios deste ticket pedem todos medições contra a base, e nenhum deles pede uma decisão de quem o escreveu. O `payment_events_sem_truncate` da `0029` passa a `BEFORE TRUNCATE OR DELETE OR UPDATE … FOR EACH STATEMENT`, **por edição no sítio e não por revisão nova** — a pergunta do critério 7 respondeu-se por três medições e não por preferência: não há base onde a `0029` tenha sido aplicada e que não se reconstrua de zero (o *gate* 8 cria e destrói a sua; nenhum alvo do `Makefile` nem *script* de `initdb` corre `alembic` contra a base do `../infra/compose/`; e os `../infra/envs/{staging,prod}` apontam para `provider-pendente` com «não há host» e sem `tfstate`). É a resposta **oposta** à que o KAM-176 tem para a `0030`, pela mesma pergunta e com a mesma regra — a `0030` já fundiu em `main`. **As duas metades fechadas, com ensaio separado por metade**, e o par de nomes de *trigger* intacto: a suite passou de **93** para **103** ensaios, `OK` em 84,4 s — eram 100 à entrega e a revisão adversarial acrescentou três (ver a versão 1.9). O canário corre nos dois sentidos (`TestCanarioDoTriggerPorInstrucao`), com o `ALTER TABLE` revertido no `finally` e com o por linha a ficar em `A` durante o ensaio, para ser canário do por instrução e não de «a tabela não tem *triggers*». **E a alteração quebrou exactamente os dois ensaios que o critério 6 previu, e só esses** — `Ran 93 tests / FAILED (errors=2)`, os dois do `test_cadeia.py` que desligavam um *trigger* para forjar um elo partido —, o que torna esse critério um facto medido em vez de uma precaução. **Uma alteração fora dos critérios, e declarada:** a mutação «o *trigger* de imutabilidade deixa de cobrir o `DELETE`» passou a ser **imatável** depois desta correcção (o `DELETE` fica recusado pelo outro *trigger*), e foi substituída pela que repõe o defeito que o ticket fecha — «o *trigger* por instrução volta a cobrir só o `TRUNCATE`»; corrida e **apanhada** (`python db/mutacoes.py tests_pagamentos` → 14 corridas, 0 não apanhadas). E a contagem de mutações da `0029` é **catorze** e não quinze: o comentário do `../db/mutacoes.py` dizia quinze e já estava errado em `main` (medido com `grep -c` antes e depois da troca), e corrige-se no mesmo PR por ser prosa num ficheiro que este ticket já altera. O `payment_events_imutavel` **fica**, com a razão escrita na `0029`: não é defesa em profundidade, é que três ensaios o prendem pelo nome. A dívida 175 fica **riscada**; a 176 fica inteira, com os seus quatro credores. | Equipa KAMBÁ |
| 1.9 | Novembro 2026 | **KAM-175, revisão adversarial: treze achados, dez `CONFIRMADO`, e nenhum sobre o SQL.** O núcleo passou intacto — o `BEFORE TRUNCATE OR DELETE OR UPDATE … FOR EACH STATEMENT` faz o que o PR afirma, e o eixo «caminhos legítimos que a barreira passa a morder» ficou **MORTO** por varrimento ficheiro a ficheiro de toda a `../db/`. O que a revisão encontrou foram **cinco afirmações a valer menos do que diziam valer**, que é o modo de falha desta casa, e dois `must fix` sobre a decisão do critério 7. **Os dois fecharam por medição.** O primeiro dizia que a base do compose de desenvolvimento é um ambiente que não se reconstrói de zero (o `../db/migrations/README.md` manda correr `alembic upgrade head` à mão e o volume `postgres-data` é persistente): ficou **MORTO** pelo último parágrafo do próprio README — «não há ainda forma de aplicar as migrações ao PostgreSQL do compose de desenvolvimento: a rede de dados é interna e não publica portas» — e pelo compose, onde o serviço `db` não tem `ports:` e está só numa rede `internal: true`. **Mas o achado tinha razão sobre a pergunta**, e a medição (d) entrou na célula do critério 7 por causa dele: a medição (b) respondia a «há alvo que corra `alembic`?» e não a «há base nessas condições?». O segundo era uma frase falsa e saiu: «a resposta oposta à do KAM-176, pela mesma pergunta e com a mesma regra» — a `0029` também fundiu em `main` (`94bd634`, #104), pelo que a regra do critério 5 do KAM-176 aplicada a ela daria **revisão nova**. As duas regras são diferentes, e pela medição deste ticket a do KAM-176 não se sustenta nem para a `0030`; **não se emenda aqui** — o critério 5 dá a resposta por escrito, e emendar a letra de um critério é de quem o escreveu, pelo que o KAM-176 segue a letra dele e a divergência fica devolvida no bloco dele. **Três ensaios novos**, cada um a fechar um achado: o canário **simétrico** (o critério 5 dizia «medido» e o ensaio citado provava a proposição inversa), o `pg_get_triggerdef` (nada no catálogo prendia a lista de eventos — os três confrontos comparam nomes e `tgenabled`) e o `INSERT … ON CONFLICT DO UPDATE`, que um *trigger* `BEFORE UPDATE … FOR EACH STATEMENT` recusa **mesmo sem conflito** — fica declarado em vez de ser surpresa para quem escrever a próxima porta. E duas hipóteses passaram a medição: o `WHERE false` **é** recusado (entrou como `subTest` ao lado do `WHERE id = -1`), e o `rowcount` do `pg8000` é fiável aqui. **As onze caixas da DoD estavam por marcar** — a secção dava-as como marcadas e a lista dizia o contrário; são agora vinte de vinte. E **uma dívida nova, a 178**: o `../docs/tecnica/04` §6.2 **prescreve** o `CREATE TRIGGER` nas linhas 357 e 359, ao contrário do que os *Detalhes Técnicos* deste ticket afirmam, pelo que o documento-fonte do epic ficou a descrever a forma antiga — o modo de falha que o critério 8 do próprio ticket nomeia. Credor **KAM-053**; não se emendou aqui porque o ticket manda não tocar naquele documento. | Equipa KAMBÁ |
| 1.10 | Novembro 2026 | **KAM-054 entregue.** Secção «Verificação dos Critérios de Aceitação» nova no bloco, com os **nove** critérios (são nove e não oito) e as sete caixas da DoD, cada uma com evidência nomeada — nome do ensaio e saída da execução. **Quatorze caixas marcadas e duas vazias, com o credor escrito:** a observabilidade, que fica declarada e não emitida pela mesma fronteira que o `payment_events_total{tipo}` do KAM-053 (não há `services/pay/`), e os **dois revisores**, que é uma de três — a cobertura e os limites estão satisfeitos, e o segundo revisor de dinheiro é nomeação do fundador. A revisão `0032` cria as quatro tabelas do §6.2–6.3 que faltavam, as cinco funções de fase e **duas barreiras que os critérios não pedem**: a quinta aresta do §7.1 (`paga` + `confirmacao_manual_revertida` → `reembolso_pendente`), que a `0029` deixou escrita como dívida com este ticket nomeado, e o **G8 do §5**, que **não existia em sítio nenhum** — até aqui um `pagamento_confirmado` com `authn_method='manual'` e um `actor_id` qualquer passava, sem confirmador, sem desafio de valor e sem limites, e o caminho humano era o único dos três do G1 sem guarda. **Três dívidas documentais novas** (184 a 186), as três de critérios deste bloco contra fontes acima dele, e nenhuma emendada aqui. Dicionário em **1.60** (§3.45 nova) e `docs/dividas-documentais.md` em **1.100**. | Equipa KAMBÁ |
| 1.11 | Novembro 2026 | **KAM-055 entregue.** Secção «Verificação dos Critérios de Aceitação» nova no bloco, com os **nove** critérios e as **sete** caixas do DoD, cada um com evidência nomeada. **Nove caixas marcadas e sete devolvidas**, todas com credor que sobrevive à fusão. **E o achado que define o ticket não estava nos critérios:** encher a `payment_outbox_map` — que é o que o Objectivo pede — **não era suficiente e não era o trabalho**. O passo (7) da `0029` emitia com agregado `payment_charge` e um `payload` de cobrança, e os cinco contratos que o critério 1 nomeia declaram `agregado.tipo` com `const: "order"` e um `payload` fechado que exige `order_id`; as duas metades mediram-se — o envelope violava o esquema do próprio evento, **e** o consumidor não conseguia funcionar, porque o `ESTADO_PRETENDIDO` pergunta pelo estado de um agregado `order` e a `MaquinaNaBase` devolve `null` para qualquer outro, pelo que todo o `payment.confirmed` adiava e acabava na DLQ por tentativas esgotadas. Os critérios 1 e 3 **não podiam ser verdadeiros ao mesmo tempo** com o produtor como estava. A revisão `0035` substitui o passo (7), e o corpo da porta escreve-se **uma vez** no `_porta(passo_sete)` — o que está duas vezes são os dois fragmentos do passo (7), o que torna as duas versões idênticas por construção em tudo o resto. **As três FK são compostas** `(tenant_id, order_id)`, pela lição ISO-58, e `MATCH SIMPLE`, que é o que deixa a cobrança de ciclo de billing passar; a terceira — `refund_cases` — está fora do critério 8 e entra porque o repositório nomeia este ticket como credor dela em **quatro** sítios. **O preço da FK pagou-se nas suites e não no desenho:** o `criar_cobranca` punha um `order_id` aleatório (`23503` em toda a suite), o ledger é *append-only* pelo que a encomenda que ele referencia não se apaga, e o `downgrade` da `0030` recusa-se com encomendas na tabela — **145**, medido, e a válvula `KAMBA_DOWNGRADE_0030_COPIA` já existia. **Duas barreiras novas que os critérios não pediam por este nome:** a `payment_evt_payload` recusa um confirmado sem `authn_ok` (que é o critério 2 escrito como recusa e não como convenção), um `payment.failed` sem `motivo` e um `evt_tipo` que não sabe construir — e isso **muda o que a porta aceita**, declarado, com as três alternativas que eram piores. **E o `estadoDe` da `MaquinaDeEstados` passa a receber a ligação da transacção por argumento:** com o cliente no construtor, a máquina lia a `orders_mirror` sem o `app.tenant_id` e, sob RLS `FORCE`, devolvia `null` **sempre** — adiava todos os eventos. **O que fica devolvido:** a regra de alerta Sev1 da DLQ de `payment.*` (credor KAM-080, inscrita em `../ops/metricas/catalogo.yaml` com severidade e *runbook*), a medição p95 em 100 eventos pela cadeia real e a reentrega após *crash*, que pedem o arnês de fila do gate da Fase 0 (credor KAM-108), o caso na suite cruzada (KAM-108), o fio do `/metrics` da porta 3013 até ao colector (KAM-080), e os **dois revisores**, que é nomeação do fundador como no KAM-052, no KAM-053 e no KAM-054. **E uma afirmação do KAM-045 corrigida por medição:** a caixa 1 da DoD dele dá os critérios 3, 4 e 5 como da mesma família com credor KAM-055 ou KAM-071, e lido célula a célula **só o critério 5 é deste ticket** — o 4 é só do agendador, e o 3 precisa do agendador **e** de um consumidor de `charge.issued` que nenhum dos nove critérios deste bloco pede. **E uma alteração ao ficheiro de limiares, declarada:** o ponto de entrada do processo entra nos `excluidos` de `../ci/thresholds.yaml` — classificação de um ficheiro novo e não dispensa de limiar, pela razão dos três precedentes que lá estão —, e o módulo foi **partido em dois por causa dela**, para que as duas guardas de arranque ficassem num ficheiro medido no estrato `critico` a 90%; sem a separação, excluir a casca excluía também as guardas. Dicionário em **1.66** (§3.48 nova, sete entradas), dívidas documentais em **1.108** (linhas 195 a 200) e `../ops/metricas/catalogo.yaml` com a métrica e a regra que falta. **E o que a revisão adversarial do ramo mudou, que não foi só prosa:** (a) a semente `_caso_de_reembolso` de `../db/tests_isolamento/sementes.py` escrevia `order_id = gen_random_uuid()` — legítimo até a FK existir — e passava a dar `23503` na bateria do *gate* 6 inteira, numa tabela que nada tem a ver com pagamentos; (b) o `_porta` emitia o `COMMENT` sempre igual, pelo que depois de `alembic downgrade 0034` o catálogo descrevia a porta da `0035` e nenhum ensaio ficava vermelho — o `pg_get_functiondef` não traz o `COMMENT`; (c) duas das três FK estavam medidas pelo nome e pela forma e não pelo comportamento, e o `forma_da_fk` não lia o `confrelid` nem o `confkey`, pelo que uma FK para a **tabela errada** dava a mesma forma; (d) o `validarPayload` compara só nomes de campo de topo, pelo que um `payment.confirmed` com `autenticacao.authn_ok: false` **pagava a encomenda** apesar do `const: true` do contrato — a quarta barreira da caixa 2 do DoD, e a primeira do lado de quem aplica o dinheiro; (e) «90% por ficheiro» estava errado em três sítios — o `tools/coverage_gate.py` agrega **por estrato** —, e a entrada nova de `../ci/thresholds.yaml` muda quem é medido, o que pede dois revisores pela regra escrita naquele ficheiro. Mais três mutações, uma por ensaio novo. **E três raízes de CI que a medição local não tinha apanhado**, porque correr um *linter* não é correr a suite dele: (i) as duas rotas novas do `arranque.ts` — `/healthz` e `/metrics` — eram superfícies **enumeradas sem caso de isolamento**, o que avermelhava o *gate* 6, o *gate* 8 e três das cinco falhas do *gate* 4; levam **caso real e não dispensa**, pelo precedente do KAM-178, entrando na `SONDAS_TS` e no condutor de Node, que é quem as executa; (ii) o `services/com/src/payments/metricas.ts` entra no inventário fechado de módulos do `obs_lint`, com os números a propagar para o `../docs/observabilidade.md` (1.2) e para a nota do KAM-080 no `EPIC-08` (1.7); (iii) o prefixo entre crases do dicionário, pela razão escrita na emenda 1.66 — que é **1.66 e não 1.65** porque o KAM-039 fundiu primeiro com aquele número, e renumerar na integração é a regra da casa. | Equipa KAMBÁ |
| 1.12 | Novembro 2026 | **KAM-060 entregue, com o escritor dentro e quatro das nove caixas.** Secção «Verificação dos Critérios de Aceitação» nova no bloco, com os **nove** critérios e as **seis** caixas da DoD, uma linha de evidência nomeada por caixa. **A fronteira que decidiu a forma do ticket não estava no bloco:** a `platform.fraud_signals` existe desde a `0032` e era **SELECT-only para os três papéis**, de propósito e com a razão escrita («quem é vigiado escrevia no registo de vigilância»), pelo que os seis critérios que dizem «criam `fraud_signals`» não tinham escritor. A primeira versão deste ramo devolveu isso como seis caixas vazias e **estava errada** — o caminho de escrita **é** este ticket, e uma caixa cujo credor é o próprio ticket morre quando o PR funde. Entra a revisão **`0039`** com a porta `SECURITY DEFINER`, `GRANT EXECUTE` só ao `kamba_batch` e três barreiras dentro (a regra contra lista fechada — a coluna não tem `CHECK` e há canário que o demonstra —, o `detalhe` sem PII a qualquer profundidade, e a janela que não repete o sinal a cada corrida), mais a sétima entrada do `ci/secdef_allowlist.yaml`. **E o `FORCE ROW LEVEL SECURITY` ensinou a doer que o `DEFINER` dá privilégio e não dá isolamento:** nove erros do *gate* 8 numa primeira corrida, que viraram duas propriedades com ensaio em vez de um contorno. **Uma revisão adversarial deu catorze achados e três derrubaram caixas marcadas** — os sinais da R-08 saíam fora da guarda de PII com o texto do CSV dentro (o que bloqueava), três das oito regras ignoravam o limiar que o mapa lhes dava, e o ensaio do determinismo era verde porque usava uma conta só. Todos fechados, com um ensaio por achado. Fica inteiro: as oito regras R-01 a R-08 com limiar e plano de calibração separados, a reconciliação do extracto com idempotência no lote e no *ledger*, a acção `reter_confirmacao` ligada ao veredicto do `ManualProvider` por composição — sem tocar no `avaliarConfirmacao` do KAM-054 —, e a métrica `fraud_signals_total{regra}` servida no `/metrics`, com domínio fechado no catálogo e **sem módulo de métricas novo** (23 módulos nas duas pontas, 128 → 129 nomes, medido na árvore da integração). Três ensaios medem a **ligação** e não a função, com canário nas duas direcções, e as duas primeiras das oito mutações novas mutam a ligação e não o predicado. **O piso do `lint_bloco` sobe para 45**, e o número mediu-se três vezes com três resultados — 86 na base de corte, 89 com a `77a579bd`, 90 com a `5941a11f` —, o que mostra que a dívida é da ordem de fusão e não do ticket. Dívidas **202** e **203**. A porta entra também no inventário fechado do `test_x05_catalogo.py`, que é o que o *gate* 6 lê — e é uma lista no ficheiro de teste e não no YAML. | Equipa KAMBÁ |
| 1.13 | Novembro 2026 | **KAM-057 entregue, com cinco dos sete critérios e três das cinco caixas da DoD.** Secção «Verificação dos Critérios de Aceitação» nova no bloco, com os sete critérios e as cinco caixas da DoD, cada um com evidência nomeada. As saídas: a matriz AppyPay contra ProxyPay em dezanove critérios (`../docs/pagamentos/matriz_facilitadores.md`), a decisão **proposta** — adiar, com gatilhos escritos — em `../docs/adr/ADR-L011-segundo-facilitador-appypay.md`, e as perguntas redigidas e **por enviar** em `../docs/pagamentos/perguntas_appypay.md`. **Ficam abertos o critério 1 (enviar as perguntas) e o 6 (revisão por Arquitecto e Responsável de Produto), os dois com credor o fundador.** A documentação Stoplight da AppyPay foi lida pela primeira vez a 2026-11-08, e o «Contexto» do bloco, que diz o contrário, fica como a premissa com que o ticket foi escrito. | Equipa KAMBÁ |
| 1.14 | Novembro 2026 | **KAM-197** acrescentado, no PR do **KAM-062**, que o abre e não o implementa: o PAY abre a `refund_cases` ao consumir `order.refund_requested` (decisão do fundador de 2026-11-12, opção b — um só dono da tabela, sem escritor no COM). É o credor do critério 4 do KAM-060, que passa a dizê-lo, e das regras 3 e 4 do KAM-050. O `Bloqueia` do KAM-053 ganha a aresta recíproca. | Equipa KAMBÁ |
| 1.15 | Novembro 2026 | **KAM-197 entregue.** Secção «Verificação dos Critérios de Aceitação» nova no bloco, com os cinco critérios e as três caixas da DoD, **as oito marcadas**. Regista as duas decisões do fundador que deram a forma ao ticket — a (b) de 2026-11-12 (o PAY abre o caso, sem reversão no *ledger*, com um só dono da tabela) e a **(A) de 2026-11-13**: o papel é novo, `kamba_pay`, e só ele tem `EXECUTE` na porta, pelo que o COM leva `42501`. **A estimativa passa de M a L** por causa do papel, no bloco, na tabela-resumo e no §4 do índice. O critério 4 do **KAM-060** passa a `satisfeito` no bloco dele, com o registo do estado anterior intacto. A revisão é a `0051`, provisória. | Equipa KAMBÁ |
| 1.16 | Novembro 2026 | **KAM-059 entregue, com nove dos dez critérios e quatro das seis caixas da DoD.** Secção «Verificação dos Critérios de Aceitação» nova no bloco, uma linha de evidência por caixa. A revisão do billing é a `0055`, sobre a `0054` do KAM-120 (a ordem da fila). O critério 7 fica **parcial** na metade do arranque (nenhum processo do PAY lê as *flags* de dinheiro), e os dois revisores são do fundador. O bloco do **KAM-058** ganha a linha «Recebido do KAM-059» (o agendamento dos dois *jobs*, as transições da subscrição, o cancelamento da cobrança ao anular um ciclo e a guarda de arranque da comissão). Uma revisão adversarial reprovou o ramo com dois achados altos — a PME pagava o próprio ciclo com um `hmac` escrito à mão no *ledger*, e o `kamba_pay` escrevia no *ledger* das encomendas —, fechados com o gatilho `payment_events_billing_papel` e o `INSERT` por coluna. | Equipa KAMBÁ |
| 1.17 | Novembro 2026 | **KAM-056 entregue, com quatro dos nove critérios e três das seis caixas da DoD.** Secção «Verificação dos Critérios de Aceitação» nova no bloco, uma linha de evidência por caixa. O adaptador vive em `../packages/core-ts/src/pagamentos/proxypay/` (dívidas 148 e 213), atrás da `PaymentProvider` sem lhe mudar um tipo, e sem migração. Os ensaios correm contra um servidor ProxyPay falso local, e nenhum toca no fornecedor: os critérios 3 e 7 ficam **parciais** à espera do *sandbox* (`ext:KAM-103`), o 4 à espera do processo do serviço `pay` que arranca o *job*, o 8 numa divergência devolvida (a consulta OPG depois dos 5 min não está documentada; o §7.2 F-09 já prevê `criacao_incerta`) e o 9 na decisão do fundador. A revisão adversarial rendeu quinze achados, e os três mais graves eram do *job* de reconciliação: a fila sem cursor tapada por órfãos, a expiração de uma encomenda paga quando o `processar` falhava, e uma conta com erro a parar as seguintes. | Equipa KAMBÁ |
| 1.18 | Novembro 2026 | **KAM-058 entregue, com cinco dos oito critérios e quatro das seis caixas da DoD.** Secção «Verificação dos Critérios de Aceitação» nova no bloco, uma linha de evidência por caixa. A régua vive em `packages/core-ts/src/pagamentos/regua.ts` e o processo em `processo.ts`; a revisão é a `0062`, sobre a `0061` do KAM-201 (escrita como `0064` e renumerada na integração). Os critérios 2, 3 e 7 ficam **parciais**: o CHR mede-se pelo resolvedor e pela matriz, nenhum processo de produção corre o agendamento, e a exportação do titular mede-se por leitura. Uma revisão adversarial levantou cinco achados confirmados — a reposição levantava uma sanção de T&S, a suspensão podia sair sem aviso prévio, o cancelamento da cobrança de um ciclo anulado faltava, uma falha da abertura parava a régua, e um pagamento a meio suspendia quem pagou —, quatro fechados com ensaio e o terceiro dito. | Equipa KAMBÁ |
| 1.19 | Novembro 2026 | **KAM-098 fecha as duas caixas do KAM-058 que eram dele.** O critério 2 passa a **satisfeito** com o fim-a-fim do CHR com um AGR espião (a subscrição da suspensão na revisão do off-boarding, e o efeito do CHR a esquecer o tenant), e o 7 com a exportação ensaiada a partir de um tenant suspenso. Sete dos oito critérios; o 3 continua parcial, com o KAM-078. | Equipa KAMBÁ |
| 1.20 | Novembro 2026 | **Aresta recíproca, sem alteração de conteúdo:** o `Bloqueia` do KAM-055 ganha o **KAM-267** (EPIC-08), o pagamento no ambiente de dev. Número provisório: renumera-se na integração | Equipa KAMBÁ |
| 1.21 | Dezembro 2026 | **KAM-277, KAM-278** acrescentados: a primeira onda do ambiente real, por decisão do fundador de 2026-12-01 (`staging` em k3s, sem simuladores). Não são entregues no mesmo PR. O `Bloqueia` do KAM-055 e do KAM-056 ganha a aresta recíproca. Nenhuma caixa muda. Números provisórios: renumeram-se na integração. | Equipa KAMBÁ |
| 1.22 | Dezembro 2026 | **KAM-270:** o bloco do KAM-278 ganha os ensaios do §4.2 do `../docs/adr/ADR-L013-ambiente-de-validacao.md` como critério (decisão reversível da coordenação). Nenhuma caixa muda de estado. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.23 | Dezembro 2026 | **KAM-277 entregue.** O bloco ganha as «Opções para o fundador», as nove «Decisões do fundador» de 2026-12-01 (as nove recomendadas: 1A, 2A, 3A, 4A, 5A, 6B, 7A, 8A, 9A), a segunda resposta dele (as duas migrações e mais três emendas ao `03`) e a «Verificação dos Critérios de Aceitação», com as oito caixas marcadas. O bloco do **KAM-278** ganha o que a decisão lhe dá e dois achados. Os dois credores por abrir (o papel antes de `prod` e a expiração automática) ficam escritos, sem número. Nenhum código muda. | Equipa KAMBÁ |
| 1.24 | Dezembro 2026 | **KAM-288, KAM-289** acrescentados, por decisão do fundador a 2026-12-01 (respostas no chat da coordenação), e não entregues no mesmo PR. O `Bloqueia` do KAM-278 ganha KAM-288, KAM-289. O bloco do KAM-278 ganha três critérios por medição do KAM-267: o reforço da confirmação (decisão do fundador de 2026-12-02), o pagamento ilegível que não pára os outros e as formas que só a *sandbox* mostra (decisões reversíveis da coordenação). Nenhuma caixa muda. Números provisórios: renumeram-se na integração. | Equipa KAMBÁ |
| 1.25 | Dezembro 2026 | **KAM-278 entregue em parte.** O bloco ganha a «Verificação dos Critérios de Aceitação»: treze caixas marcadas de dezoito; ficam a pilha a correr no nó, o corpo real da *sandbox*, a saída medida no Pod e a *sandbox* a responder (chaves do fundador). A decisão do fundador de 2026-12-02 (o `services/pay` próprio, só em `staging`) fica registada. Nenhuma decisão do fundador muda. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.26 | Dezembro 2026 | **KAM-297** acrescentado pela coordenação, a pedido do fundador depois de lida a documentação pública da ProxyPay v2, e não entregue no mesmo PR: o pagamento simulado na *sandbox* por comando versionado, usado pelo guião do KAM-281; o *callback* por referência (`callback_url` nos `custom_fields`), com decisão do fundador antes do código; e a rota do `cancelCharge` verificada na *sandbox* e ligada ao `order.cancelled` e ao `order.expired` (por proposta do KAM-289; o `../docs/tecnica/03` §12 já dá ao PAY essa acção no `order.expired`). A forma do pedido simulado e o `callback_url` são INDÍCIO (documentação do facilitador). Depende do KAM-278 e do KAM-281; o `Bloqueia` do KAM-278 ganha a aresta recíproca, com a linha na tabela-resumo. Nenhuma caixa muda. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.27 | Dezembro 2026 | **KAM-289 entregue.** O bloco ganha as «Opções para o fundador», as «Decisões do fundador» de 2026-12-03 (1A, 2A, 3A e 4A, e a autorização das emendas ao `../docs/tecnica/03` e ao dicionário), «A limpeza do KAM-276 e o guião do KAM-281», «O que se fez», os onze «Achados da revisão adversarial» e a «Verificação dos Critérios de Aceitação», com as dez caixas marcadas. Número provisório: renumera-se na integração. | Equipa KAMBÁ (redigido por agente) |
| 1.28 | Dezembro 2026 | **KAM-288 entregue.** Escrita como 1.26 e renumerada na integração, depois do KAM-297 e do KAM-289. O bloco ganha as «Decisões do fundador» de 2026-12-03 (1A, 2A e 3A, e o *callback* de `staging` com o papel estreito) e a «Verificação dos Critérios de Aceitação»: onze caixas marcadas de onze. Revisão `0097`. | Equipa KAMBÁ |
| 1.29 | Dezembro 2026 | **KAM-298** acrescentado pela coordenação, a partir da revisão adversarial do KAM-288 (PR #324), por decisão do fundador de 2026-12-04 («Fica para ticket»), e não entregue no mesmo PR: a porta `pay_lojas_a_reconciliar` (decisão 2A do KAM-288) só devolve lojas com conta num estado que cobra, pelo que uma loja cuja única conta está `suspenso` sai da volta da expiração (decisão 4A do KAM-289) e as cobranças dela ficam `emitida`. A forma vai ao fundador antes do código. Depende do KAM-288 e do KAM-289; o `Bloqueia` dos dois ganha a aresta recíproca, com a linha na tabela-resumo. Nenhuma caixa muda. Renumerado de 1.28 para 1.29 na integração, depois do KAM-288 (#324). | Equipa KAMBÁ |
| 1.30 | Dezembro 2026 | **KAM-297 entregue em parte.** O bloco ganha «O desenho» (o comando do pagamento simulado no `services/pay`, corrido no Pod pelo guião do KAM-281, e o cancelamento da referência ao `order.cancelled` e ao `order.expired`), as «Opções para o fundador» sobre o *callback* por referência, a «Decisão do fundador» de 2026-12-04 (A: só o *webhook* estático, com o ensaio de fecho do `custom_fields`) e a «Verificação dos Critérios de Aceitação»: cinco critérios e duas linhas de DoD satisfeitos; os que dependem da *sandbox* real ficam por marcar, com credor, e o ramo HTTP do *callback* espera que o URL do *webhook* seja configurado na conta da *sandbox* (o fundador fá-lo na conta, sem o suporte). | Equipa KAMBÁ |
| 1.31 | Dezembro 2026 | **KAM-298 entregue.** Escrita como 1.30 e renumerada na integração, depois do KAM-297. O bloco ganha as «Opções para o fundador», as «Decisões do fundador» de 2026-12-04 (a forma (a), alargar a porta ao `suspenso`, e o `revogado` de fora), o limite do `revogado` com os credores, «O que se fez», os seis «Achados da revisão adversarial», «Os limites que ficam» e a «Verificação dos Critérios de Aceitação», com as dez caixas marcadas. Revisão `0098`. | Equipa KAMBÁ |
| 1.32 | Dezembro 2026 | **KAM-318** acrescentado, sem implementação (que segue noutro PR com o mesmo número), por decisão do fundador de 2026-12-07: o `ManualProvider` nos serviços, para a demo de `staging` sem a *sandbox* da ProxyPay. O bloco vive em [`tickets/KAM-318.md`](tickets/KAM-318.md), com as cinco decisões do fundador. | Equipa KAMBÁ |
| 1.33 | Dezembro 2026 | **KAM-318 implementado.** A verificação dos critérios e os nove achados da revisão adversarial vivem em [`tickets/KAM-318.md`](tickets/KAM-318.md). | Equipa KAMBÁ |
| 1.34 | Dezembro 2026 | **Emenda ao KAM-318**, da conversa de teste do fundador em *staging* de 2026-12-16: o «paguei» com um pedido já declarado perguntava qual, e a resposta só com a referência não declarava. Atrás da flag `KAMBA_PAGUEI_ESCOLHE_O_PEDIDO`, ligada só em *staging*. A secção «Emenda de 2026-12-16» vive em [`tickets/KAM-318.md`](tickets/KAM-318.md). | Equipa KAMBÁ (redigido por agente) |
| 1.35 | Dezembro 2026 | **KAM-368** acrescentado (para o fundador; não implementado): o aviso ao dono de um «paguei» perde-se em silêncio com a janela do dono fechada. O `Bloqueia` do KAM-318 ganha o KAM-368. | Equipa KAMBÁ (redigido por agente) |
| 1.36 | Dezembro 2026 | **KAM-318 fechado**: a linha dos gates do DoD medida no #366, e a medição no WhatsApp de `staging` das emendas do #469 e do #471, confirmada pelo fundador. | Equipa KAMBÁ |
| 1.37 | Dezembro 2026 | **KAM-368 implementado, por medir em `staging`**: pela via (b) do fundador (2026-12-20), os avisos de pagamento que a janela fechada do dono reteve saem quando ele volta a escrever, atrás da flag `KAMBA_AVISO_AO_DONO_QUANDO_VOLTA`; um aviso suprimido deixa o motivo no registo, e a confirmação tardia fecha a acção `expirada`. A verificação vive em [`tickets/KAM-368.md`](tickets/KAM-368.md). | Equipa KAMBÁ (redigido por agente) |
| 1.38 | Dezembro 2026 | **KAM-368 fechado**, com a medição em `staging` de 2026-12-21: com a janela do dono fechada, o aviso do «paguei» ficou retido com o registo do motivo e saiu quando o dono escreveu, antes de ele confirmar (`../docs/evidencia/KAM-368.md`). | Equipa KAMBÁ (redigido por agente) |
| 1.39 | Dezembro 2026 | **KAM-380** acrescentado (para o fundador; não implementado): depois dos avisos de pagamento entregues quando o dono volta (KAM-368), a saudação dele recebe a resposta de recurso. Visto na medição do KAM-368 em `staging`. O `Bloqueia` do KAM-368 passa a KAM-380. | Equipa KAMBÁ (redigido por agente) |
| 1.40 | Dezembro 2026 | **KAM-400, KAM-401, KAM-402, KAM-403, KAM-404, KAM-405 acrescentados** (fase 1, P por decisão do fundador de 2026-12-22), da análise requisito a requisito do fluxo de vendas pelo WhatsApp (`../docs/analises/ANALISE-56-fluxo-de-vendas-vendedor.md`). O `Bloqueia` do KAM-289 ganha o KAM-403, o do KAM-278 o KAM-405, e o do KAM-197 e do KAM-060 o KAM-404. | Equipa KAMBÁ (redigido por agente) |

> **Tabela congelada na 1.40.** Desde o KAM-419, cada alteração deste documento regista-se num fragmento de versão sem número, um ficheiro por alteração, em `specs/versoes/specs/EPIC-05_Pagamentos_Billing/`; o cabeçalho fica nesta versão. A regra está em `.claude/rules/fabrica.md`.
