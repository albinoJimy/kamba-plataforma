# Runbook — um pagamento retido por um limite da loja

**Esboço** (KAM-433). Os comandos correm nos testes contra um PostgreSQL real; o procedimento inteiro
**não foi ensaiado em `staging`**, e nenhum passo está ratificado.

**Não leva número RB-K**, pela razão do [`orcamento-de-erro.md`](orcamento-de-erro.md): a série
`RB-K01`–`RB-K10` é a lista fechada do [`docs/tecnica/09`](../tecnica/09_Topologia_Operacao_Escala.md)
§13.

| Campo | Valor |
|---|---|
| Cenário | A loja confirmou um pagamento manual e um limite reteve-o. O dono ouviu que a KAMBÁ verifica, e a encomenda fica por pagar até alguém decidir |
| Severidade | P2 (*proposta*) |
| Quem age | Operação, com o papel `kamba_batch`. **Libertar pede duas pessoas**; recusar, uma |
| Alertas que apontam para aqui | `pagamento_retido_por_decidir` (P2), com o mais antigo à espera há mais de 4 h (*proposta*); `pagamentos_retidos_por_ler` (P2), sem leitura há 15 min |
| Estado | **Esboço** |

## 1. Ver

```bash
python db/retidos.py listar
```

Mostra os que estão retidos agora, os mais antigos primeiro: o pedido, o valor, a razão (`limite_diario`
ou `limite_por_contacto`), a loja, e quem já aprovou a libertação e porquê.

**Se o alerta é o `pagamentos_retidos_por_ler`**, corre o `listar` à mesma e vê depois o Pod do
`onboarding-lote`: é ele que lê a idade, e o registo diz `retidos_por_ler` quando a leitura falha.

**O alerta é um para todos.** Com ele já ligado, um segundo pagamento retido não dá outro.

## 2. Verificar

O que se verifica é se **o dinheiro entrou na conta da loja**, e não se a loja diz que sim: foi ela que
confirmou. Uma imagem de comprovativo não é prova. Pede à loja o movimento no extracto do banco e confere
o valor e a data. Se as confirmações da loja estão a subir de repente, pode ser o WhatsApp do dono em mãos
erradas: liga-lhe para o número que a KAMBÁ já tinha, antes de libertar.

**Em numerário** não há extracto. O dono ouviu que guarde o dinheiro e que escreva outra vez no dia
seguinte; com o limite livre, a confirmação dele passa sem ninguém daqui, e a linha sai da lista.

**Se suspeitas do WhatsApp do dono, recusar não chega.** Quem o tiver pode confirmar outra vez, e com o limite
livre a confirmação passa: a retenção trava o ritmo, e não a pessoa. Escala ao fundador **antes** de decidir,
para a loja deixar de confirmar pagamentos enquanto se verifica. Hoje isso não tem comando.

## 3. Decidir

| A situação | O comando |
|---|---|
| O dinheiro entrou | `python db/retidos.py libertar <id> --operador <nome> --motivo "<texto>"`, **duas vezes, por duas pessoas** |
| O dinheiro não entrou, ou não se consegue provar | `python db/retidos.py recusar <id> --operador <nome> --motivo "<texto>"` |

O motivo leva 5 a 300 letras, **sem telefone nem IBAN**: a base recusa nove algarismos seguidos. O
nome é o de quem decide. **A ferramenta não prova quem está ao teclado**: duas aprovações com nomes
diferentes escritas pela mesma pessoa contornam a regra, e quem tem a credencial do lote é que a guarda.

**Não se usa em produção enquanto isto não mudar**: antes, quem decide tem de se identificar com uma credencial
sua, e a mesma identidade não conta duas vezes. É um ticket próprio.

Se a loja repetir a mesma confirmação, a linha fica a mesma, com a idade e a aprovação já dadas. Se confirmar
**outra pessoa, ou outro valor**, nasce uma linha nova, e a aprovação antiga não conta para ela.

## 4. O que acontece a seguir

**Os avisos ao dono e o pedido à segunda pessoa só existem com a `KAMBA_SEGUNDA_PESSOA` ligada no `agr`, e o aviso
ao cliente de uma recusa com a `KAMBA_PAGAMENTOS_INCOMPLETOS`.** Sem elas, fala tu com a loja; e um pagamento acima
do limiar, mesmo libertado, não tem por onde a segunda pessoa o confirmar.

- **Libertado, até ao limiar das duas pessoas da loja:** o pedido fica pago, e o cliente é avisado como em
  qualquer pagamento. O dono ouve-o quando escrever à loja.
- **Libertado, acima do limiar:** fica a faltar a segunda pessoa da loja. O pedido a ela sai quando o dono
  escrever; diz-lhe que escreva. Se o limite ainda estiver esgotado, a confirmação dela também fica retida, e
  decide-se outra vez.
- **Recusado:** a cobrança volta a esperar pagamento. O cliente ouve que o pagamento não foi recebido, e o
  dono ouve-o quando escrever. **Se já tinha fechado por prazo**, fica fechado, e o cliente não é avisado.

**Os limites não mudam com isto.** Uma loja que os atinge todos os dias precisa de outros limites, e isso é
decisão do fundador.

## 5. Quando o comando recusa

| A mensagem | O que fazer |
|---|---|
| Já não está retido, ou já foi decidido | Volta a correr o `listar` |
| Quem confirmou já não pode confirmar nesta loja | Só se pode recusar. Outra pessoa da loja confirma depois |
| Já fechou por prazo, e o valor pede duas pessoas | Só se pode recusar. A loja devolve o dinheiro, ou combina um pedido novo |

Nada disto se contorna à mão na base: um `UPDATE` na cobrança fica sem a linha do *ledger* e sem o aviso.

## 6. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | Emissão, em esboço (KAM-433) | Equipa KAMBÁ (redigido por agente) |
