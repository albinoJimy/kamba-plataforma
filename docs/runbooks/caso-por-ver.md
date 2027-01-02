# Runbook — um caso que o sistema passou a uma pessoa

**Esboço** (KAM-540). Os comandos correm nos testes contra um PostgreSQL real; o procedimento inteiro **não foi ensaiado em `staging`**.

| Campo | Valor |
|---|---|
| Cenário | O sistema abriu um caso que nenhuma outra lista da consola mostra: um dono preso por ligar outro número, um teste da loja que falhou três vezes, uma mudança da conta que recebe o dinheiro, um cliente que diz que não recebeu o que pagou (KAM-676), ou um tipo de caso novo |
| Severidade | P2 (*proposta*) |
| Quem age | **Uma pessoa** com uma chave de pagamentos. Levantar uma suspensão é de **outra** |
| Prazo | 1 dia útil de Luanda, como o resto da fila ([`../revisao.md`](../revisao.md)). **Uma mudança de conta sem prova de ser o dono não espera por esse prazo**: liga-se já, e suspende-se ao fim de 1 hora (§2), porque pode ser alguém que roubou o WhatsApp da loja |
| Alertas que apontam para aqui | `casos_por_ver_parados` (P2): um caso por entrar na fila há uma hora, um com 80 % do prazo gasto, ou uma resposta por aplicar há uma hora (*proposta*). `conta_mudou_sem_prova` (P1, KAM-661): toca logo que uma conta muda sem prova de ser o dono. `conta_mudada_ha_uma_hora` (P1, KAM-664): passou 1 hora desde a mudança, e o caso continua por decidir |
| Estado | **Esboço** |

## 1. Ver

```bash
ssh -t breakglass@<servidor> '2026-12-28T18:00:00+01:00 casos por ver'
```

```text
pagamentos> casos
```

Cada caso traz o id, há quanto tempo está à espera, a loja, o que aconteceu, o que acontece se esperares, o que fazer antes de decidir, e cada comando com a consequência. **Não há telefone do dono**: está na lista de contactos da KAMBÁ (§2).

**As mudanças da conta ou do NIF da mesma loja lêem-se num só bloco** (KAM-650), e as que ninguém provou ser do dono vêm primeiro, com `URGENTE`. Exemplo, com dados inventados:

```text
7f3a…  ha 6d22h  loja 1b2c… (Loja Exemplo)
    URGENTE: a conta que recebe o dinheiro, ou o NIF dela, mudou, e NAO se provou que foi o dono
    sao 2 casos da mesma loja, e respondem-se juntos
    o que mudou (2), do mais recente para o mais antigo:
      2026-12-30 10:12  mudou a conta. SEM codigo do dono: nao se sabe quem a fez
      2026-12-25 11:05  de 'BAI' ...9876 para 'BFA' ...1234, com o mesmo titular. Confirmou-a o dono, com o codigo no WhatsApp dele
    agora: recebe em 'BIC' ...4321, com o NIF ...8877
    em jogo: desde a primeira, 3 encomendas pagas por transferencia (45 000 Kz); 1 por pagar agora (12 500 Kz)
    ja se verificou: nada prova que foi o dono
    ultima resposta da KAMBA a uma mudanca da conta desta loja: nenhuma
```

Da conta e do NIF só se vêem os quatro últimos algarismos. O nome do banco vai entre aspas porque foi a loja que o escreveu. As mudanças por confirmar mostram-se todas; só as confirmadas pelo dono se cortam, a partir da oitava. Se outra pessoa já mandou suspender a loja, a lista di-lo e não pede outra suspensão. Uma mudança anterior ao KAM-650 pode dizer «mudou a conta ou o NIF», sem se saber qual.

Os que começam por `RESPONDIDO` já tiveram resposta, e ficam à vista porque é daqui que se desfazem.

**Com a página dos gestores ligada** (KAM-654), os mesmos casos respondem-se lá, com a chave, e as regras são estas. O que se decide num lado vê-se no outro. Levantar uma
suspensão faz-se aqui. Se a página falhar, decide-se aqui.

**Só se responde ao que se viu.** A consola pede-te `casos` na mesma sessão, e recusa a resposta se entretanto se juntou outra mudança ao caso.

## 2. Responder

**Fala com o dono primeiro, pelo número dele na lista de contactos da KAMBÁ ([`convidar-uma-loja.md`](convidar-uma-loja.md) §4) e nunca pelo WhatsApp da loja.** Nem a consola nem a página o mostram. Numa mudança de conta sem prova, não ter o número conta como ele não atender. O motivo leva 5 a 120 letras, sem telefone nem IBAN; fica no registo com o teu nome e o dono não o lê.

| O que aconteceu | O comando |
|---|---|
| **Ligou outro número**, e foi engano | `soltar-numero <id>`: o número errado fica desligado, e ele volta a poder ligar o certo. Se ligar outro número errado, abre-se outro caso. Se já tinha feito o teste com o número errado, repete-o com o certo |
| Ligou outro número, e a consola diz que **o registo não está num passo em que se ligue um número** | `manter-numero <id>`, e abre um ticket com o id: o registo parou (cancelado, abandonado) ou ainda não chegou lá |
| Ligou outro número, e **é esse que ele quer** | `manter-numero <id>`, e abre um ticket: o número confirmado no registo é o outro, e soltá-lo não chega |
| Ligou outro número, e não sabes de quem é | `manter-numero <id>`: continua preso, e soltas depois com `soltar-numero` |
| **O teste falhou** três vezes | Vê a causa com ele (§3), e depois `visto <id>`. Ele pode repetir o teste sem ti |
| **A conta, ou o NIF dela, mudou**, e o dono diz-te de viva voz a conta certa | `nao-suspender <id>`: aceita todas as mudanças dessa loja que a lista mostrou. Se entretanto entrou outra, ou se a conta de agora já não é a que viste, recusa, e vês `casos` outra vez |
| A conta mudou, e o dono diz que não foi ele, ou engana-se nela | `suspender-loja <id>` **logo**: os clientes deixam de poder comprar. Levanta-se depois (§4). As outras mudanças ficam na lista, e aceitam-se com `nao-suspender` quando o dono as confirmar |
| A conta mudou **sem prova de ser o dono**, e ele não atende | Insiste até fazer **1 hora desde a mudança**, a que `casos` diz em «ha»; a data certa está na linha da própria mudança. Se então não a confirmou, `suspender-loja <id>`. Se só viste o caso depois dessa hora, liga uma vez, e suspende se ele não atender |
| A conta mudou com o código do dono, e ele não atende | Volta a ligar. Se o prazo (1 dia útil) acabar sem ele o confirmar, `suspender-loja <id>` |
| **Um cliente diz que não recebeu** o que pagou, e a loja tem prova da entrega | `loja-entregou <id>`: o valor deixa de contar no que a loja tem por entregar. Ninguém avisa o cliente |
| Um cliente diz que não recebeu, e não há prova | `nao-entregou <id>`, e diz ao dono que devolva o dinheiro no painel, em «Devoluções». O valor conta até ele o fazer, e a resposta não se desfaz |
| Um caso que a consola não sabe tratar | Nenhum comando. Abre um ticket com o id. **O alerta fica ligado até alguém o fechar no código ou na base** |
| `nao ha nada a responder` | Nada. É um nome que já mudou, ou uma loja que já está limitada. Não dá alerta |

**Ligar já, e suspender ao fim de 1 hora** é a regra do fundador de 2027-01-01, para uma conta que mudou sem prova de ser o dono. Poupa uma loja honesta a uma paragem sem razão, e custa até uma hora de pagamentos que podem ir para a conta errada. Por isso a hora conta-se da mudança, e não de quando alguém a viu. Se só há uma pessoa com chave de pagamentos, a loja que se suspende não se levanta (§4).

**O que perguntar ao dono de uma conta que mudou:** se a mudou, quando e para que banco, e os quatro últimos algarismos do IBAN onde recebe e do NIF. Se a loja não tem IBAN no painel e manda instruções escritas à mão, a consola diz em que acabam os números que lá estão: pede-lhe os quatro últimos de **cada** número que lá pôs, também os do Multicaixa Express, e compara. Dois números de conta seguidos podem aparecer como um só: se ele disser mais do que a consola mostra, não é sinal de roubo. Não lhe leias o que está no ecrã: quem o tem de dizer é ele. Nada se suspende sozinho enquanto esperas, e quem paga por transferência manda o dinheiro para a conta nova.

**O que perguntar ao dono de uma encomenda que o cliente diz não ter recebido:** quem entregou, quando, a quem, e que prova tem: uma assinatura, uma fotografia, a mensagem do estafeta. Pede-lhe que fale com o cliente: se este responder à loja que afinal recebeu, o caso sai da lista sozinho. Com duas pessoas a dizê-lo, a loja só vende a quem paga ao receber até responderes, e a linha «a loja tem … por entregar» di-lo (só com a `KAMBA_LIMITE_POR_ENTREGAR` ligada).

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

Em minutos o `onboarding-lote` aplica-a. A loja só volta a vender se nada mais a parar: uma restrição da Meta, outra suspensão nesta lista. **Uma loja que já
estava `restrito` quando a suspendeste não volta sozinha**: continua na lista, com a frase «a loja continua parada», e dá alerta ao fim de uma hora. Abre um ticket.

O dono sabe por SMS que foi suspensa e que voltou, sem a razão. Sem fornecedor de SMS, ou com a entrega de documentos desligada (`KAMBA_DOCUMENTOS_DA_LOJA`), não sai nada: **diz-lho tu**.

## 5. Quando o alerta toca

**`conta_mudou_sem_prova`**: abre `casos`, liga ao dono, e segue o §2. Apaga-se quando respondes a todas as mudanças sem prova dessa loja, ou quando ela fica suspensa.

**`conta_mudada_ha_uma_hora`**: passou 1 hora desde a mudança. Se o dono ainda não a confirmou, `suspender-loja <id>`. O sistema só avisa, e nunca suspende sozinho. Os dois alertas ficam acesos até responderes, e o SMS só se repete ao fim de 12 horas: antes de saíres, vê se `casos` mostra outra loja na mesma situação.

**`casos_por_ver_parados`**:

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
