# Runbook — uma anomalia de pagamento por ver, ou os pagamentos por verificar

**Esboço** (KAM-533). Os comandos correm nos testes contra um PostgreSQL real; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | Um de dois. **Uma anomalia:** a verificação diária do registo dos pagamentos, ou a procura de quinze em quinze minutos, encontrou uma coisa que uma pessoa tem de ver. **Os pagamentos por verificar:** uma das duas tarefas não corre, ou falha, e deixou de se saber se há alguma |
| Severidade | P1 com gravidade 3 ou mais, e quando a verificação pára; P2 o resto (*proposta*) |
| Quem age | **Uma pessoa** com uma chave de pagamentos (KAM-484). Uma de nomes (KAM-503) não serve aqui |
| Alertas que apontam para aqui | `pagamento_anomalia_grave` (P1), `pagamento_anomalia_por_ver` (P2, mais de um dia), `pagamentos_por_verificar` (P1), `pagamentos_por_medir` (P2) |
| Estado | **Esboço** |

## 1. Ver

Entra com a tua chave, dentro da rede do servidor, com um prazo e uma razão:

```bash
ssh -t breakglass@<servidor> '2026-12-28T18:00:00+01:00 anomalias de pagamento por ver'
```

```text
pagamentos> anomalias
```

Mostra as que ninguém viu, as mais graves primeiro: o id, a gravidade, o que é, a loja, a cobrança, o pedido e o valor. A mesma coisa aparece uma vez,
por muitas vezes que a tarefa a encontre.

## 2. O que cada uma quer dizer

| O que diz | Gravidade | O que pode ser | O que se faz |
|---|---|---|---|
| o registo deste pagamento foi alterado | 5 | Alguém com a base toda mudou ou apagou uma linha, ou um restauro ficou a meio. **Nenhum papel da aplicação consegue fazê-lo** | §3 |
| falta uma linha que ontem estava no registo | 5 | O mesmo, no fim da cadeia: um pagamento registado que desapareceu | §3 |
| o estado da cobrança não é o que o registo dela dá | 5 | A cobrança diz «paga» e os eventos não, ou ao contrário | §3 |
| segundo pagamento de uma cobrança já paga | 4 | O cliente pagou duas vezes. Se já houver um caso de devolução, o dono vê-o no painel | Confirma que a loja o devolve |
| dinheiro recebido que não fecha nenhuma cobrança | 3 | Pagou tarde, ou com a referência errada | Fala com a loja: de que pedido é |
| dez ou mais avisos falsos na conta desta loja, numa hora | 4 | Alguém tenta fingir pagamentos, ou o segredo da conta mudou de um lado só | Confirma o segredo com o prestador; [`RB-K02`](RB-K02-facilitador-em-baixo.md) |
| três ou mais pagamentos com o valor errado, numa hora | 3 | O valor mudou depois de emitida a referência, ou alguém experimenta | Vê as cobranças da conta |
| quem comprou é quem confirma pagamentos nesta loja | 4 | O dono a experimentar a loja dele, ou vendas inventadas para subir de nível | Uma é ensaio; muitas falam-se com a loja |
| uma pessoa confirmou muito mais pagamentos do que as outras | 2 | Uma semana forte, ou alguém a confirmar o que não recebeu | Pede dois ou três comprovativos |
| o mesmo cliente deixou três ou mais entregas por pagar | 2 | Um cliente que encomenda e não paga | Avisa a loja |

As regras e os limiares são os do KAM-060, ainda por calibrar. **Mudá-los é decisão do fundador.**

## 3. O registo mexido

1. **Não corrijas nada na base.** O registo só se acrescenta, e o que está errado é a prova.
2. Se não se souber já porquê, `parar <loja>` pára as confirmações dessa loja ([`pagamento-retido.md`](pagamento-retido.md)).
3. Guarda uma cópia da base desse dia antes que a rotação a apague, e vê no `audit_log` as sessões do acesso de excepção desde a última verificação boa.
4. Compara com o prestador ou com o extracto da loja quanto entrou de facto. Avisa o fundador.

## 4. Dizer que se viu

```text
pagamentos> anomalia-vista <id>
motivo: compra de ensaio do dono
```

O motivo leva 5 a 300 letras, sem telefone nem IBAN, e fica no registo com o teu nome. **Não muda o pagamento, a cobrança nem a loja:** só tira a anomalia
da lista e do alerta. Volta a aparecer se acontecer outra vez: outra alteração no mesmo registo, um estado
que se corrigiu e voltou a divergir, ou mais três divergências (dez avisos falsos) depois de a teres visto. Enquanto nada mudar, não volta.

## 5. Os pagamentos por verificar

| O que se vê | O que se faz |
|---|---|
| `verificacao-dos-pagamentos` ou `anomalias-dos-pagamentos` sem *Jobs* novos | `kubectl -n kamba-staging get cronjob`: está parado (`SUSPEND`)? |
| *Jobs* que falham | O registo diz `verificacao_dos_pagamentos_incompleta` com o código do PostgreSQL. `42501` é um privilégio que falta, `57014` um prazo que acabou. A loja não vem no registo |
| `pagamentos_por_medir` | O `onboarding-lote` não lê a base, ou não corre ([`nome-por-rever.md`](nome-por-rever.md) §4) |

Correr uma volta à mão não estraga nada: `kubectl -n kamba-staging create job --from=cronjob/verificacao-dos-pagamentos <nome>`. Para só contar, sem gravar
(**não ensaiado em `staging`**; o número fica no registo do *Job*, em `contadas_<o que é>_<quantas>`):

```bash
kubectl -n kamba-staging create job --from=cronjob/verificacao-dos-pagamentos contar-pagamentos --dry-run=client -o json |
  kubectl patch --local -f - --type=json -o json \
    -p '[{"op":"add","path":"/spec/template/spec/containers/0/command/-","value":"--contar"}]' |
  kubectl create -f -
```

**Ao ligar num ambiente novo, corre as duas tarefas à mão antes de ligar a variável no `onboarding-lote`.** Os relógios contam desde a migração, e sem uma
volta feita o `pagamentos_por_verificar` toca logo.

## 6. Limites

- O último elo de cada cobrança guarda-se **na mesma base**. Quem mexer no registo e nessa tabela não é apanhado até haver um destino fora do servidor (KAM-079).
- Uma paragem da procura entre uma e seis horas não toca, e as duas regras da última hora (avisos falsos e valores errados) não vêem o que se passou nela.
- Na conta da própria KAMBÁ, os valores errados contam-se loja a loja: três lojas com um cada não chegam.
- Um segundo pagamento a mais na mesma cobrança abre outra anomalia, mas o sinal guardado é o do primeiro. O evento está no registo dos pagamentos.
- Avisos falsos a uma conta que não cobrou nada nos últimos trinta dias não se vêem (R-02), nem os que chegarem à conta da própria KAMBÁ.
- A comparação com o extracto (R-08) só corre quando o dono o envia (KAM-404).
- **Uma anomalia não retém nada sozinha.** A acção sugerida pela regra fica escrita no sinal, e quem decide é uma pessoa.

---

## 7. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | Criado pelo **KAM-533**, em esboço | Equipa KAMBÁ (redigido por agente) |
