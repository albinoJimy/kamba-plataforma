# Runbook — um caso que o sistema passou a uma pessoa

**Esboço** (KAM-540). Os comandos correm nos testes contra um PostgreSQL real; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | O sistema abriu um caso que nenhuma outra lista da consola mostra: um dono preso por ligar outro número, um teste da loja que falhou três vezes, uma mudança da conta que recebe o dinheiro, ou um tipo de caso novo |
| Severidade | P2 (*proposta*) |
| Quem age | **Uma pessoa** com uma chave de pagamentos. Levantar uma suspensão é de **outra** |
| Prazo | 1 dia útil de Luanda, como o resto da fila ([`../revisao.md`](../revisao.md)). **Uma mudança de conta vê-se primeiro**: pode ser alguém que roubou o WhatsApp da loja |
| Alertas que apontam para aqui | `casos_por_ver_parados` (P2): um caso por entrar na fila há uma hora, um com 80 % do prazo gasto, ou uma resposta por aplicar há uma hora (*proposta*) |
| Estado | **Esboço** |

## 1. Ver

```bash
ssh -t breakglass@<servidor> '2026-12-28T18:00:00+01:00 casos por ver'
```

```text
pagamentos> casos
```

Cada caso traz o id, há quanto tempo está à espera, a loja, o que aconteceu e o comando que lhe responde. **Não há telefone, NIF nem conta**: o contacto do dono está com quem trata da loja.

Os que começam por `RESPONDIDO` já tiveram resposta, e ficam à vista porque é daqui que se desfazem.

**Só se responde ao que se viu.** A consola pede-te `casos` na mesma sessão, e recusa a resposta se entretanto se juntou outra mudança ao caso.

## 2. Responder

**Fala com o dono primeiro, pelo número do registo dele e nunca pelo WhatsApp da loja.** O motivo leva 5 a 120 letras, sem telefone nem IBAN; fica no registo com o teu nome e o dono não o lê.

| O que aconteceu | O comando |
|---|---|
| **Ligou outro número**, e foi engano | `soltar-numero <id>`: o número errado fica desligado, e ele volta a poder ligar o certo. Se ligar outro número errado, abre-se outro caso. Se já tinha feito o teste com o número errado, repete-o com o certo |
| Ligou outro número, e a consola diz que **o registo não está num passo em que se ligue um número** | `manter-numero <id>`, e abre um ticket com o id: o registo parou (cancelado, abandonado) ou ainda não chegou lá |
| Ligou outro número, e **é esse que ele quer** | `manter-numero <id>`, e abre um ticket: o número confirmado no registo é o outro, e soltá-lo não chega |
| Ligou outro número, e não sabes de quem é | `manter-numero <id>`: continua preso, e soltas depois com `soltar-numero` |
| **O teste falhou** três vezes | Vê a causa com ele (§3), e depois `visto <id>`. Ele pode repetir o teste sem ti |
| **A conta, ou o NIF dela, mudou**, e o dono confirma-to de viva voz | `nao-suspender <id>` |
| A conta mudou, e o dono não sabe, ou não atende | `suspender-loja <id>`: os clientes deixam de poder comprar. Levanta-se depois |
| Um caso que a consola não sabe tratar | Nenhum comando. Abre um ticket com o id. **O alerta fica ligado até alguém o fechar no código ou na base** |
| `nao ha nada a responder` | Nada. É um nome que já mudou, ou uma loja que já está limitada. Não dá alerta |

**`suspender-loja` pára uma loja que pode estar a vender bem.** Se a dúvida é só sobre quem confirma os pagamentos, `parar <loja>` ([`pagamento-retido.md`](pagamento-retido.md)) trava o
dinheiro sem fechar a loja.

## 3. A causa de um teste falhado

| O que a lista diz | Onde se olha |
|---|---|
| a mensagem de teste não chegou | o dono escreveu para outro número, ou a Meta não entrega |
| o assistente não respondeu | o `agr`, e a chave de LLM da loja |
| a resposta não chegou ao telefone | o envio pela Meta |
| o aviso de consentimento não foi aceite | o dono não tocou em «Continuar» |

## 4. Levantar uma suspensão

`levantar-suspensao <id>`, **por quem não a decidiu**: a consola recusa-o à mesma pessoa. Com uma só chave de pagamentos activa ninguém a levanta.

Em minutos o `onboarding-lote` aplica-a. A loja só volta a vender se nada mais a parar: uma mensalidade por pagar, uma restrição da Meta, outra suspensão nesta lista. **Uma loja que já
estava `restrito` quando a suspendeste não volta sozinha**: continua na lista, com a frase «a loja continua parada», e dá alerta ao fim de uma hora. Abre um ticket.

O dono sabe por SMS que foi suspensa e que voltou, sem a razão. Sem fornecedor de SMS, ou com a entrega de documentos desligada (`KAMBA_DOCUMENTOS_DA_LOJA`), não sai nada: **diz-lho tu**.

## 5. Quando o alerta toca

Corre isto como administrador da base:

```sql
SELECT tenant_id, caso_id, especie, causa, caso_estado, desde FROM platform.v_casos_por_ver WHERE parado ORDER BY desde;
```

| O que se vê | O que é |
|---|---|
| `em_triagem_automatica` | o `onboarding-lote` não o pôs na fila: o registo dele diz `drenar` entre os passos que falharam |
| `aberto` | ninguém respondeu a tempo (§2) |
| `continua_parada` | levantou-se a suspensão, e a loja já estava restrita antes: é preciso pô-la a vender à mão (ticket) |
| `por_aplicar` | a resposta não chegou à loja: o registo do `onboarding-lote` diz `reaplicar` |
| Um caso que a consola não mostra | é de um registo que ainda não é loja: a consola só lê as lojas. Abre um ticket |

Se o `onboarding-lote` estiver em baixo não há contagem nenhuma: quem o diz é o `nomes_por_rever_por_medir` ([`nome-por-rever.md`](nome-por-rever.md)).
