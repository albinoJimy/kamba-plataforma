# Runbook — a visita a uma loja, antes dos 500 000 Kz por encomenda

**Esboço** (KAM-677). Os comandos correm nos testes contra um PostgreSQL real; o procedimento **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | Uma loja no nível 1 pede a visita, ou uma visita registada deixou de ser verdade |
| Severidade | P3 (*proposta*). A loja continua a vender até 150 000 Kz por encomenda paga antes |
| Quem age | **Duas pessoas** da KAMBÁ, cada uma com a chave dela da consola de pagamentos. Com uma só, nenhuma loja lá chega |
| Alertas que apontam para aqui | Nenhum. O painel da loja diz ao dono que peça a visita ao contacto dele na KAMBÁ |

> **Para que serve.** Quem paga antes perde o dinheiro se a loja desaparecer. A visita diz que ela existe, e onde se encontra. Não diz que vai entregar: isso dizem-no as 20 vendas.

## 1. Antes de ir

Quem visita, e quem paga a deslocação, decide o fundador. Vai só a lojas no nível 1. A loja abre o nível 2 quando tiver as duas coisas, por qualquer ordem: a visita, e 20 vendas em 60 dias a pelo menos 10 clientes que disseram que receberam.

## 2. Registar e confirmar

```bash
ssh -t breakglass@<servidor> '2027-01-02T18:00:00+01:00 pagamentos: visita a uma loja'
```

```text
pagamentos> lojas rita
pagamentos> registar-visita <loja> 2027-01-02
pagamentos> visitas
pagamentos> confirmar-visita <id>
```

1. **Quem foi à loja** regista-a: o dia, a morada onde a encontrou (bairro, rua, referência) e o que viu. Sem nomes nem telefones de pessoas. Sozinha não muda nada.
2. **Outra pessoa**, com a chave dela, lê `visitas` e confirma. Não precisa de lá ir, mas tem de verificar alguma coisa por si: por exemplo, falar com o dono por vídeo à porta da loja, ou ver as fotografias de quem foi. Escreve o que confirmou e como. **Não confirma por a primeira ter dito.**
3. A loja sobe na volta diária em que tiver as vendas. Se já as tem, sobe na volta seguinte.

Para vender até 500 000 Kz precisa também do plano pago: [`mensalidade.md`](mensalidade.md).

## 3. Anular

`anular-visita <id>`, com o motivo, depois de ver `visitas` na mesma sessão.

- Uma visita **por confirmar**: basta uma pessoa, e pode-se registar outra.
- Uma visita **que vale**: duas pessoas. Entre uma e outra continua a contar. Anulada, a loja volta ao nível 1 em minutos, e as 20 vendas contam-se de novo desde aí.
- Se registarem e confirmarem outra visita antes de a loja descer, ela fica no nível 2: volta a ter uma visita que vale.
- **Um pedido para anular não se retira.** Se a primeira pessoa se enganou, a segunda não faz nada, e a visita continua a valer.

**Se a loja estiver a enganar clientes, não é por aqui.** Isto só lhe baixa o valor de cada encomenda. Pára-a pelo [`trust-e-safety.md`](trust-e-safety.md).

## 4. Quando corre mal

| O que se vê | O que fazer |
|---|---|
| «esta chave já deu o primeiro passo» | Falta outra pessoa. Não se contorna com uma segunda chave da mesma |
| «veja primeiro `visitas`» | A visita mudou desde que a viste, ou ainda não a viste nesta sessão |
| «esta loja já tem uma visita à espera, ou uma que vale» | `visitas` mostra-a. Se estiver errada, `anular-visita` |
| A visita vale, e a loja não sobe | Faltam as vendas. Só contam as de 10 000 Kz ou mais que o cliente disse ter recebido, 14 dias depois e sem queixa, e de cada cliente uma por dia |
| A visita foi anulada, e a loja continua no nível 2 ao fim de dez minutos | O `onboarding-lote` parou, ou o recálculo falha: [`trust-e-safety.md`](trust-e-safety.md) §4 |

## 5. O que fica escrito, e o que fica por decidir

- Quem registou, quem confirmou, quem anulou, quando e com que palavras: na `store_visit`, que ninguém apaga, e no `audit_log`.
- A morada pode ser a casa do dono. Só a consola a mostra, e deixa de a mostrar quando a loja encerra. Por quanto tempo se guarda depois de a loja sair está por decidir (a confirmar por parecer).
- De quanto em quanto tempo se repete a visita está por decidir. Até lá, uma visita vale até ser anulada.
