# Runbook — a mensalidade das lojas

**Esboço** (KAM-534). Os comandos correm nos testes contra um PostgreSQL real, e **não foram ensaiados em `staging`**. Está tudo desligado: ligar em produção é ordem do fundador (§7).

| Campo | Valor |
|---|---|
| Cenário | Uma loja transferiu, um aviso não chegou ao dono, o preço de uma loja muda, ou a cobrança parou |
| Severidade | P2, e P3 para um aviso por entregar (*proposta*) |
| Quem age | Quem tem uma chave de pagamentos. **Dar um mês por pago e trocar a nossa conta são duas pessoas** |
| Alertas que apontam para aqui | `mensalidade_parada`, `mensalidade_paragem_a_espera`, `mensalidade_sem_preco`, `mensalidade_muitas_paragens` e `mensalidade_declaracao_esquecida` (P2); `mensalidade_aviso_por_entregar` e `mensalidade_declaracao_por_ver` (P3) |
| Estado | **Esboço** |

**O que está em jogo:** ao décimo dia sem pagar, e com os avisos entregues, o assistente da loja deixa de responder. O cliente não lê nada, e o dono responde à mão. As encomendas pagas seguem até ao fim.

## 1. Ver

```bash
ssh -t breakglass@<servidor> '2027-02-01T12:00:00+01:00 ver o extracto e as mensalidades'
```

```text
pagamentos> mensalidades
```

Mostra a conta onde recebemos, e de cada loja: o que paga no mês seguinte, o que está por pagar, quem já aprovou, o que o dono diz ter transferido, e os avisos que não lhe chegaram.

`custos <mês> <custo fixo em dólares>` mostra o que cada loja nos custou e quantas é preciso ter a pagar ([`../../ops/custo.md`](../../ops/custo.md) §8).

Os dois também se lêem na página dos gestores (KAM-657), se estiver ligada, com os mesmos valores. Lá, o fim de um mês é o último dia dele, e aqui é o dia seguinte. Outro mês, outro câmbio ou o custo fixo verdadeiro pedem-se aqui.

## 2. Uma loja transferiu

**Também se responde na página dos gestores** (KAM-657): confirmar o mês, dizer que o dinheiro não está no extracto, e dizer que falaste com o dono (§3). As aprovações dos dois lados somam-se, e a
mesma pessoa conta uma vez. Os acordos (§4) e a conta (§5) mudam-se só aqui.

A página da loja pede que a descrição da transferência leve **os primeiros oito caracteres do id da cobrança**, em maiúsculas. São os do id que o `mensalidades` mostra.

1. Abre o extracto **do banco**, e não um comprovativo que a loja te mandou.
2. `aprovar-mes <id>`: escreves o valor que viste e de onde vem («extracto de 13/01, linha 42»), sem telefone nem IBAN, e com a data escrita com barras.
3. **Outra pessoa, com a chave dela**, faz o mesmo. Só então o mês fica pago, em cerca de vinte segundos, e o assistente, se parou por esse mês, volta em menos de um minuto.

| O que a consola diz | O que fazer |
|---|---|
| o valor não bate | não aproves. Se a loja pagou a menos, fala com ela; nada aqui aceita um pagamento parcial |
| já aprovaste | falta outra pessoa, e não outra vez tu |

**Vê o extracto todos os dias úteis.** Nem todos os donos dizem que transferiram, e um pagamento que ninguém viu deixa o assistente parar. Uma só aprovação já segura a paragem.

**O dono diz que já transferiu** (KAM-605). Escreve a referência na página «Mensalidade», e o `mensalidades` mostra «O DONO DIZ QUE TRANSFERIU». O assistente dele não pára até alguém responder, e por isso a resposta é nossa dívida: o alerta toca ao segundo dia, e mais alto ao quinto.

| O extracto | O que fazer |
|---|---|
| O dinheiro está lá | `aprovar-mes <id>`, como acima |
| Ainda não está | espera um dia útil: uma transferência de outro banco pode demorar (NÃO VERIFICADO quanto) |
| Não está, e já devia estar | telefona ao dono, para o número da [lista de contactos da KAMBÁ](convidar-uma-loja.md) (§4), e pede-lhe o comprovativo. Só depois `nao-encontrada <id>`, com o dia até onde leste o extracto |

Depois de `nao-encontrada`, o dono recebe o último aviso outra vez, e o assistente pára três dias depois dele. Não volta a poder declarar esse mês; se o dinheiro aparecer, `aprovar-mes` funciona na mesma.
**Com dois meses não encontrados num semestre, e ainda por pagar, a declaração seguinte já não segura nada**, e a consola di-lo. Um mês que afinal se pagou não conta.
**Uma aprovação errada não se retira.** A segunda pessoa não aprova, a paragem dessa loja fica à espera, e o alerta diz-te. Abre um ticket.

## 3. Um aviso não chegou ao dono

O SMS falhou, a loja não tem telemóvel confirmado, ou os SMS estão desligados. Enquanto não chegar, os dias não contam e o assistente não pára.

Telefona ao dono, para o número da [lista de contactos da KAMBÁ](convidar-uma-loja.md) (§4), diz-lhe o valor, a data e onde vê a conta (painel, «Mensalidade»), **e nunca lhe dites o IBAN**. Se o que não chegou foi o último aviso, diz-lhe também que o assistente pára daí a três dias se não pagar. Depois `avisado <id>`. Os dias contam a partir daí.
«Entregue» quer dizer que o fornecedor aceitou o SMS, e não que o dono o leu.

## 4. O preço

| O que se quer | Como |
|---|---|
| Uma loja paga mais do que a base | `acordo <loja> <valor> [<data em que acaba>]`. É a parte **por cima** da base, em kwanzas. Um acordo novo substitui o anterior. Abaixo da base não há |
| Acabar um acordo, ou desligar um módulo | `acabar-parcela <id>` |
| Ligar um módulo pago | `modulo <loja> <modulo> [<data>]`, com o acordo do dono escrito. Só os que têm preço decidido pelo fundador; hoje não há nenhum |
| Os limites de venda de uma loja | `plano <loja> <free\|vendedor>`. Ver «O plano», abaixo |
| Mudar a base, para todas as lojas | uma linha nova no `price_book`, por migração, com a decisão do fundador citada. Não há comando |

Tudo conta **a partir do mês seguinte**. A consola pede-te que escrevas quanto a loja passa a pagar ao todo, mostra-te o total de antes ao lado do novo, e só grava com um `sim`. Se o total não bater com o que a base calcula, nada muda. O dono recebe um SMS com o valor novo.

**O plano** (KAM-439) conta logo, na encomenda seguinte:

| Plano | Por encomenda | Por dia, em transferências confirmadas à mão |
|---|---|---|
| `free` | 50 000 Kz | 200 000 Kz |
| `vendedor` | 500 000 Kz | 2 000 000 Kz |

- **O plano não chega.** Vale o menor entre ele e o nível de confiança da loja: uma loja nova vende até 50 000 Kz nos dois planos, sobe sozinha aos 150 000 com o histórico dela, e aos 500 000 só com 20 vendas e uma visita nossa, confirmada por duas pessoas: [`visita-a-uma-loja.md`](visita-a-uma-loja.md).
- Acima de 20 000 Kz, uma transferência pede duas pessoas da loja. Se só houver uma, o comando diz `FALTA UMA SEGUNDA PESSOA`: liga ao dono, para o mesmo número.
- Com a cobrança ligada (§7), quem tem assinatura passa sozinho ao `vendedor`. Uma loja que paga não volta ao `free`. **A passagem automática não diz a ninguém que falta a segunda pessoa**: antes de ligar a cobrança, vê que lojas só têm uma.

## 5. A nossa conta

`propor-conta` por uma pessoa, `confirmar-conta <id>` por outra, que escreve o IBAN inteiro **lido do contrato do banco, e não do ecrã da primeira**. Os meses já abertos ficam com a conta que mostraram. Sem conta confirmada não se abre mês nenhum.

## 6. Os alertas

| Alerta | O que ver |
|---|---|
| `mensalidade_parada` | Um dos dois processos não acaba uma volta: o `pay` (abre os meses e dá por pago) ou o `onboarding-lote` (avisa, pára e retoma). O registo de cada um diz `mensalidade_…` com o código. **Uma só aprovação que o registo de pagamentos recuse sempre faz o mesmo**, e segura a paragem de todas as lojas: o registo do `pay` diz qual. Com o `pay` parado há mais de dez minutos ninguém pára |
| `mensalidade_paragem_a_espera` | Há doze horas que uma loja devia ter parado. Falta uma segunda aprovação (§2), ou o `pay` está parado |
| `mensalidade_aviso_por_entregar` | §3 |
| `mensalidade_declaracao_por_ver`, `mensalidade_declaracao_esquecida` | §2. Um dono espera por nós há dois dias, ou há cinco. **Com uma só aprovação continua a tocar**: falta a segunda pessoa |
| `mensalidade_sem_preco` | O plano da loja não tem linha em vigor no `price_book` para o mês que vem |
| `mensalidade_muitas_paragens` | Mais de cinco no mesmo dia. **Confirma primeiro no extracto**: é mais provável um dia por ler do que seis lojas a falhar |

**Para pôr todos os assistentes a responder já:** `KAMBA_PARAGEM_DO_ASSISTENTE: desligada` no `worker-canal-entrada`, e a seguir no `onboarding-lote`, no *job* `lembretes`, no `agr` e no `worker-canal-hnd`. Nada se perde, mas a base continua a dizer que as lojas estão paradas: a página do dono também, e não se lhes abre mês novo. Voltam ao normal quando pagarem, ou param outra vez quando se ligar.
Desligar a `KAMBA_MENSALIDADE` no `worker-canal-entrada` faz o mesmo: a paragem só vale com as duas ligadas no mesmo processo.

## 7. Ligar

Nenhum ambiente tem isto ligado. Duas *flags*, e a segunda não vai com a primeira.

**Antes:** o fundador aprova os seis SMS e a página; os SMS ao dono estão ligados (`KAMBA_SMS_ENVIO`), senão cada aviso é um telefonema; há duas pessoas com chave de pagamentos; e a conta está confirmada (§5).

1. **Cobrar.** `KAMBA_MENSALIDADE: ligada` no `pay`, no `onboarding-lote` e no `onboarding-web`, e só no `pay` a `KAMBA_PAY_BILLING_DB_URL`, com a cadeia do `kamba_pay`. Sem ela o `pay` recusa arrancar. O `pay` não a tem hoje de propósito: não leva a chave do nosso registo de pagamentos sem precisar dela.
2. **Só depois de um mês cobrado sem surpresas, parar.** `KAMBA_PARAGEM_DO_ASSISTENTE: ligada` no `onboarding-lote`, e as duas *flags* no `worker-canal-entrada`, no *job* `lembretes`, no `agr` e no `worker-canal-hnd`. **Os cinco no mesmo dia**: sem elas nos dois últimos, os avisos continuam a convidar o cliente a escrever a quem não lhe responde. Até lá, os donos só recebem o pedido e o lembrete, e nenhum texto fala em parar. Quem já deve recebe primeiro o último aviso, e pára três dias depois dele. O prazo de aviso prévio é *(a confirmar por parecer)*.

**Ao ligar, toda a loja activa ganha uma assinatura.** O teste conta-se do dia em que ficou activa: uma loja com mais de 30 dias começa a pagar **no mês seguinte** ao dia em que se liga, e nunca o que ficou para trás.

## 8. As lojas que já pagavam à mão

Antes de ligar, para cada loja que já pagou meses fora do sistema, escreve-se a assinatura dela com `cobrar_desde` no primeiro dia **depois** do último mês pago, e o `periodo_dia` igual ao dia desse dia (ou 28). É uma escrita numa tabela, feita por migração ou por quem opera a base, com o extracto à frente. A régua não cria outra: há uma assinatura por loja.
Assim nenhum mês se cobra duas vezes. Esses meses não têm cobrança no sistema, e por isso a H1 do Piloto (KAM-109) **não os vê sozinha**: juntam-se à mão ao relatório, com o extracto como prova.

## 9. O que isto não faz

- Não emite factura. A factura-recibo sai do software certificado, à mão ([`../billing.md`](../billing.md) §3).
- Não devolve dinheiro. Quem pagou duas vezes trata-se por fora, com um ticket.
- Não levanta uma sanção: uma loja suspensa pelo Trust & Safety continua suspensa depois de pagar, e enquanto o estiver não se lhe abre mês nenhum.
- Uma encomenda por pagar quando o assistente pára segue o prazo dela e expira. O dono vê-a no painel até lá.

## 10. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | Emissão inicial, em esboço (KAM-534). | Equipa KAMBÁ (redigido por agente) |
| 0.2 | Dezembro 2026 | KAM-605: o dono diz que já transferiu (§2 e §6), e a paragem liga-se também no `agr` e no `worker-canal-hnd` (§7). | Equipa KAMBÁ (redigido por agente) |
| 0.3 | Dezembro 2026 | O comando `custos` (§1, KAM-081). | Equipa KAMBÁ (redigido por agente) |
| 0.4 | Janeiro 2027 | O comando `plano` e os limites de cada plano (§4, KAM-439). | Equipa KAMBÁ (redigido por agente) |
| 0.5 | Janeiro 2027 | KAM-657: as mensalidades também se lêem e confirmam na página dos gestores (§1 e §2). | Equipa KAMBÁ (redigido por agente) |
