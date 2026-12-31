# Billing da plataforma — a assinatura das PMEs, a dupla de ops e a factura-recibo

| Campo | Valor |
|---|---|
| Documento | `docs/billing.md` |
| Ticket | KAM-059 — Billing da plataforma: assinatura via PaymentProvider (beneficiário próprio) |
| Estado | **Proposta.** O ciclo, a cobrança e as barreiras estão na revisão do billing e medidos em `db/tests_pagamentos/test_subscricao_e_billing.py`; o processo da factura-recibo é manual e está **a confirmar por parecer** (D7) |
| Âmbito | Como a KAMBÁ cobra a assinatura às PMEs: o ciclo mensal, quem confirma um pagamento por transferência, como se emite a factura-recibo, e a régua (§5, KAM-058 e KAM-534). Não a comissão, que no Piloto é só sombra |
| Fontes | `docs/tecnica/04` §9, §10.4, §11, §12 e §13; `specs/02` §3.67 e §3.72; ADR-004, ADR-013, ADR-017; D2, D4, D7, D8, D10 |

| Aprovação | Nome | Data |
|---|---|---|
| Fundador | *(por ratificar)* | — |

## 1. O ciclo

A KAMBÁ cobra a assinatura com a **mesma** interface de pagamento com que as PMEs cobram as
suas vendas, numa conta de `plataforma_receita_propria` — é isso que evita activar o tenant
`platform`, vedado por D2.

A assinatura nasce sozinha quando a loja fica activa, com **30 dias grátis** (fundador, 2026-12-27): o primeiro mês
começa no dia em que eles acabam, ou no dia 28 quando esse dia for 29, 30 ou 31. Por cada subscrição `ativa` ou
`em_atraso` com o assistente a responder, no início do período:

1. a volta de abertura (`abrirCiclos`, em `../packages/core-ts/src/pagamentos/billing.ts`, como
   `kamba_pay`) lê as **parcelas** do mês pela `platform.mensalidade_parcelas` e abre o ciclo — ou nada, se já
   existe: a base tem um ciclo por subscrição e por período. As parcelas são a base (45 000 Kz, o total com o IVA
   dentro quando o houver), os módulos com preço decidido, e um acordo por cima. Ficam presas ao mês e somam o valor
   dele. Sem preço da base, ou sem conta confirmada da KAMBÁ, não se abre mês nenhum e há alerta;
2. na mesma transacção, cria a cobrança (tentativa 1, válida **72 h**) na conta de receita
   própria, regista-a no *ledger* e põe o ciclo em `cobranca_emitida`;
3. quando o pagamento entra no *ledger* — autenticado pelo facilitador, ou confirmado por ops
   com dupla aprovação (§2) —, a base põe o ciclo em `paga` e emite o evento de ciclo pago, na
   mesma transacção do pagamento.

Num ciclo `paga` ou `anulado` não se cria cobrança nova (o gatilho `payment_charges_ciclo_vivo`).
Uma cobrança que já existia quando o ciclo foi anulado, se for paga, fica paga no *ledger* — o
dinheiro chegou — e o ciclo continua `anulado`, sem evento: cancelar a cobrança ao anular o ciclo,
e tratar o que chegar depois, é da régua.

**Quem corre isto** (KAM-534) são dois processos, para que nenhum tenha os direitos do outro: o serviço `pay`, como `kamba_pay`,
abre os meses e dá por pagos os que duas pessoas aprovaram; o `onboarding-lote`, como `kamba_batch`, cria as assinaturas, avisa,
pára e retoma (§5). Ambos só com a `KAMBA_MENSALIDADE` ligada, e **nenhum ambiente a tem**. O `pay` chama a guarda da
comissão ao arrancar (§4, KAM-059); a G-2 e a G-4 continuam funções que nenhum processo chama ao arrancar.

**Sem conta EMIS própria (D4, NÃO VERIFICADO)**, a cobrança do Piloto é por transferência: o
emissor é o `emissorManual` (método `manual`, sem referência), e as instruções de pagamento são
as `manual_instrucoes` da conta da KAMBÁ. O callback de um facilitador sobre a conta da KAMBÁ
**não tem caminho** ainda: o `resolve_webhook_token` devolve o `tenant_id` da conta, que é nulo,
e a cobrança do ciclo é do tenant que paga.

## 2. Confirmar um pagamento por transferência: a dupla de ops

A PME é quem paga, pelo que **não** confirma o próprio pagamento: o caminho do dono
(`manual_declarar`, `manual_confirmar`) recusa uma cobrança de ciclo. Quem confirma é ops, e o
`docs/tecnica/04` §9 manda que seja «com motivo e dupla aprovação»:

1. uma pessoa lê o extracto bancário da KAMBÁ e aprova na consola do acesso de excepção, com a chave dela
   (`aprovar-mes`, [`runbooks/mensalidade.md`](runbooks/mensalidade.md) §2): cobrança, valor lido e **motivo** — o motivo é
   obrigatório e diz de onde vem a prova («extracto bancário de 13/11, linha 42»), nunca dados do pagador;
2. **a primeira aprovação não conclui**. Fica registada (`billing_ops_approvals`) e a cobrança
   continua `emitida`;
3. uma **segunda pessoa**, diferente, faz o mesmo. A consola só regista: na volta seguinte, em segundos, o `pay` escreve o
   pagamento no *ledger* (`authn_method = 'manual'`, `actor_kind = 'ops'`, com o motivo), e o ciclo fica `paga`.

A mesma pessoa a aprovar duas vezes não conta. Um valor diferente do da cobrança é recusado.

**O que a base garante, e o que não garante — dito sem eufemismo.** A base garante que o
pagamento de ops só entra com **dois `actor_id` diferentes**, cada um com motivo e com o valor da
cobrança, e que o evento é de um deles e de `ops`. **Não autentica pessoas**: o `actor_id` é a
o código da chave com que a pessoa entrou na consola (KAM-484), e um chamador com a
credencial do papel de billing que inventasse dois identificadores passava. A barreira contra isso
é a da consola e a da credencial, e não a da base. O que a base fecha por inteiro é o outro lado:
**o ledger de um ciclo só se escreve numa ligação do `kamba_pay`** (o gatilho
`payment_events_billing_papel`), pelo que nem os turnos do agente nem nenhum processo de uma PME —
que corre como `kamba_app`, no contexto da PME que deve — consegue pagar o próprio ciclo, nem com
um pagamento «autenticado» escrito à mão na porta do ledger. E o `kamba_pay` só escreve no ledger
dos ciclos, nunca no das encomendas.

## 3. A factura-recibo da assinatura

**Nenhum documento fiscal sai do código da KAMBÁ** (DP 71/25, CONFIRMADO: emitir sem software
validado pela AGT não é válido; `docs/tecnica/04` §13). A porta `InvoiceProvider` está declarada
em `billing.ts` com os seis métodos do §13 e **não tem implementação**: é Clusters, com o
parceiro certificado por decidir (D7). Um ensaio do `pagamentos.billing.test.ts` afirma que
nenhuma classe a implementa e que nenhuma função ou rota emite factura.

**No Piloto, o processo é manual e registado** — *(a confirmar por parecer)*:

1. o evento de ciclo pago é o gatilho: ops tem a lista dos ciclos `paga` do dia;
2. ops emite a factura-recibo da assinatura **no software de facturação certificado pela AGT que
   a KAMBÁ contratar** (D7), com os dados do ciclo — os dados fiscais da PME (os que o registo do
   tenant tiver; quais são exigidos é parte do parecer), o período, o plano e o valor;
3. o número fiscal da factura-recibo fica registado no software certificado, que é o registo
   fiscal; a referência dele guarda-se junto do ciclo quando houver a tabela de pedidos de
   factura do §13 (`invoice_requests`, Clusters);
4. o envio do documento à PME é pelo canal de avisos ao dono.

O que fica **NÃO VERIFICADO** e não se decide aqui: o software (D7) e se o regime da KAMBÁ a
obriga já à e-factura (fase 2 a 01-01-2027, INDÍCIO forte, `docs/tecnica/04` §13); se o
`valor_minor` do precário inclui IVA, e a taxa (`iva_pct` 14,00 por omissão, a confirmar com
contabilista); e o prazo de conservação fiscal (CGT).

## 4. A comissão é sombra

`commission_enabled` está desligada por omissão, global e por tenant, e ligá-la sem
`parecer_ref` (D8) **recusa o arranque** do `pay` (`verificarComissao`, com a `KAMBA_COMMISSION_ENABLED`, a
`KAMBA_COMMISSION_TENANTS` e a `KAMBA_COMMISSION_PARECER_REF`). A guarda vê se a referência está escrita, e não se o
parecer existe ou serve: isso confere-o quem a escreve. Mesmo com parecer, a base só
aceita `modo = 'sombra'` (`commission_accruals_so_sombra`): passar a facturar comissão é uma
revisão nova que cite o parecer, e nunca uma *flag*. A sombra mede *unit economics* sobre os
pagamentos autenticados pelo facilitador — nunca se factura e nunca se retém (ADR-004, ADR-017).
A taxa da sombra não tem omissão: é «por contrato» e não está decidida. Por isso a sombra não corre em processo nenhum.

## 5. A régua: avisar, parar o assistente e retomar

Um mês por pagar segue a régua (`../packages/core-ts/src/pagamentos/regua.ts`, como `kamba_batch`), em dias civis de Luanda:

| Dia | Passo | O que acontece |
|---|---|---|
| D+0 | `pedido` | SMS ao dono: o mês já se pode pagar |
| D+3 (*proposta*) | `lembrete` | SMS ao dono; a subscrição passa a `em_atraso` |
| D+7 (*proposta*) | `aviso` | SMS com o dia em que o assistente deixa de responder. Numa loja cujo número só vive na plataforma, diz que ninguém vai responder |
| D+10 (fundador, 2026-12-27) | `paragem` | **O assistente pára**, sem mensagem ao cliente. A loja não muda de estado, o dono responde à mão e as encomendas pagas seguem até ao fim |

**Cada dia conta da entrega do aviso anterior**, e não do início do mês. Um processo que esteve parado não manda dois avisos
seguidos, um SMS que não chegou trava os seguintes, e a data que cada aviso promete nunca chega mais cedo. Um aviso que não
chega é uma tarefa para uma pessoa, à vista na consola.

**Ninguém pára por falha nossa.** A paragem espera, com alerta, enquanto o `pay` estiver parado ou houver uma aprovação a
meio. Espera também quando o dono diz, na página «Mensalidade», que já transferiu, até uma pessoa da KAMBÁ responder: uma vez
por mês, e já sem efeito para quem tem dois meses não encontrados em 180 dias e ainda por pagar (KAM-605). Pago o mês, o assistente volta na volta seguinte, e os dias parados não se cobram.

**O Trust & Safety manda.** A uma loja suspensa por ele não se abre mês nem se avisa, e pagar não lhe levanta a sanção.

O dono vê em «Mensalidade», no painel, o que paga e de que é feito, até quando, e a conta para onde transfere. Nenhum SMS leva
conta nem ligação. A paragem tem *flag* própria (`KAMBA_PARAGEM_DO_ASSISTENTE`), também desligada,
que só vale com a da cobrança. Sem ela, os donos recebem só o pedido e o lembrete: nenhum texto promete uma paragem que não há.

O aviso prévio que a lei exige para parar um serviço pago é INDÍCIO (Art. 16.º da Lei 15/03), **a confirmar por parecer**.

## 6. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Novembro 2026 | KAM-059: emissão inicial — o ciclo, a dupla de ops, o processo manual da factura-recibo e a comissão em sombra. | Equipa KAMBÁ |
| 1.1 | Novembro 2026 | KAM-058: a régua de cobrança (§5) e o agendamento pelo `ProcessoDaCobranca` (§1). | Equipa KAMBÁ |
| 1.2 | Dezembro 2026 | KAM-534: os dois processos que correm isto, desligados; o teste de 30 dias, as parcelas e a consola; a falta da mensalidade pára o assistente e já não suspende a loja (§1, §2 e §5). | Equipa KAMBÁ (redigido por agente) |
| 1.3 | Dezembro 2026 | KAM-605: o dono diz que já transferiu, e o assistente não pára até a KAMBÁ responder (§5). | Equipa KAMBÁ (redigido por agente) |
| 1.4 | Dezembro 2026 | KAM-059, critério 7: o `pay` recusa arrancar com a comissão ligada e sem parecer (§4). | Equipa KAMBÁ (redigido por agente) |
