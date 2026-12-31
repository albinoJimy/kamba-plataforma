# Runbook — um alerta grave por SMS

Medido em `staging` a 2026-12-28 com SMS verdadeiros ([KAM-527](../evidencia/KAM-527.md) §6). Os tectos só se provaram no ensaio.

| Campo | Valor |
|---|---|
| Cenário | Chegou um SMS «KAMBA staging P1», ou devia ter chegado e não chegou |
| Severidade | A do alerta que o SMS diz. As três regras deste runbook são P2 (*proposta*) |
| Quem age | O fundador: é o único número que recebe |
| Alertas que apontam para aqui | `alertas_sms_a_falhar`, `alertas_sms_tecto_atingido`, `alertas_sms_parado` |
| Estado | `staging`. Em `prod` o processo corre com a `KAMBA_SMS_ENVIO` a `desligado` e não manda nada (KAM-592): §5 |

## 1. O que chega, e quando

```text
KAMBA staging P1: entrada publica em baixo, desde 27/12 12:05.
KAMBA staging P1 CONTINUA: entrada publica em baixo, desde 27/12 12:05.
KAMBA staging: resolvido as 27/12 12:31: entrada publica em baixo.
```

A hora é a de Luanda. O nome é o do alerta em [`kamba.yml`](../../infra/compose/prometheus/regras/kamba.yml), com espaços: a regra diz que runbook abrir.

| Situação | SMS |
|---|---|
| Um P1 novo | Um, na hora, de dia ou de noite. Se acenderam vários alvos juntos, diz «(com e mais 2)» |
| Outro alvo do mesmo alerta (o `pay` cai uma hora depois do `com`) | Outro, com o nome dele |
| O mesmo ainda aceso | Outro ao fim de 12 h |
| Resolvido | Um, 15 min depois, com a hora a que se apagou |
| Apagou-se e voltou em menos de 15 min | Nenhum: conta como o mesmo incidente |
| Voltou depois do «resolvido» | Um, mas só 30 min depois do último SMS dele aceso |
| Mais de 4 do mesmo alerta, ou 12 ao todo, em 24 h | Nenhum. O último diz «ULTIMO SMS: tecto atingido» |
| Um alvo resolvido, com outro do mesmo alerta ainda aceso | Nenhum: o «resolvido» sai quando estiverem todos |
| O `ingress_parado` (dez minutos de dia sem webhooks) | Nenhum em `staging`: uma loja de teste parada não é avaria. Continua à vista no Alertmanager. Em `prod` conta como os outros P1 (§5) |
| P2 e P3 | Nunca |

Os valores são *proposta*, e estão em [`regras.ts`](../../services/onboarding-web/src/alertas/regras.ts). Cada SMS custa entre 13 e 420 Kz, conforme a rede (INDÍCIO, KAM-483).

**Só acabou quando chega o «resolvido».** Se o mesmo alvo falhar outra vez nos 15 min depois de se apagar, não chega SMS nenhum até ao
lembrete das 12 h: depois de um conserto, confirma-se no Alertmanager. A espera existe porque uma instalação tira as séries do
Prometheus por uns minutos, e cada volta custava dois SMS (KAM-578). Com um silêncio pelo meio, os 15 min são 30.

**O «desde» do lembrete pode ser o do último reinício do Prometheus**, e não o da avaria.

**«ULTIMO SMS» não quer dizer que acabou.** A partir daí, os alertas novos só se vêem no Alertmanager.

## 2. Os alertas deste caminho

São P2 e vêem-se só no Alertmanager: um P1 ia pelo caminho que falhou.

| Alerta | O que ver |
|---|---|
| `alertas_sms_a_falhar` | O registo do `alertas-sms`: `alertas_por_sms_por_configurar` é a chave ou o número em falta; `alerta_por_sms_falhou` traz a causa (`sms_sem_saldo`, `sms_chave_recusada`, `sms_sem_ligacao`, `sms_recusado`, `sms_incerto`) |
| `alertas_sms_tecto_atingido` | Que alerta gastou os SMS. O registo `alerta_calado_pelo_tecto` diz o nome dos que ficaram calados |
| `alertas_sms_parado` | Se o Pod arranca. O registo `alertas_conta_por_guardar` é o volume: os SMS saem na mesma, e um reinício dá os tectos por gastar. **Este alerta apaga-se ao fim de um dia** mesmo com o processo parado, e não acende por um que nunca arrancou |

Para calar um alerta conhecido, põe-se um silêncio no Alertmanager, com prazo: o SMS deixa de sair e o tecto não se gasta.

## 3. O que este caminho não cobre

| Se falhar | O que acontece | Quem cobre |
|---|---|---|
| O servidor, a rede ou a energia dele | Nem alerta nem SMS | A vigia de fora (UptimeRobot, grátis), de 5 em 5 min. **Os cinco minutos são um limite aceite pelo fundador a 2026-12-27** |
| O Prometheus ou o Alertmanager | Nem alerta nem SMS | **Ninguém** |
| O `alertas-sms` | O alerta só se vê no Alertmanager | **Ninguém** em tempo útil: o `alertas_sms_parado` também só se vê lá |
| O `proxy-saida` | O SMS não sai. A `entrada_publica_em_baixo` dispara, mas só se vê no Alertmanager | **Ninguém**: a vigia de fora vê a entrada, que continua boa |
| A Meta deixa de entregar os webhooks, com a entrada de pé | O `ingress_parado` acende e não dá SMS em `staging`: não se distingue de uma loja sem clientes | **Ninguém**, em `staging` |
| A Kassala a responder mal (5xx, ou sem resposta) | Não se sabe se o SMS saiu, por isso conta para o tecto e tenta-se na chamada seguinte. Com três P1 acesos, pouco mais de uma hora disto gasta as 24 h | **Ninguém**: o `alertas_sms_a_falhar` e o `alertas_sms_tecto_atingido` só se vêem no Alertmanager |
| A aplicação de mensagens do telefone | Pode pôr o SMS no spam, e talvez sem tocar. Aconteceu aos códigos do KAM-483 e, a 2026-12-30, aos dois SMS da `entrada_publica_em_baixo` ([evidência](../evidencia/KAM-527.md) §7) | **Ninguém**, salvo a entrada em baixo, que a vigia de fora também vê. **Limite aceite pelo fundador a 2026-12-30.** Quem recebe marca o remetente «KAMBA» como seguro; que isso chegue é NÃO VERIFICADO |
| O telefone desligado ou sem rede | O SMS só chega quando ele voltar, se chegar | **Ninguém**: só uma segunda pessoa a receber |
| A Kassala, o saldo ou a rede do telemóvel | O SMS não sai, ou sai e não chega. A Kassala não diz se chegou | **Ninguém** |

A base, a fila, o WhatsApp e os nossos serviços podem estar todos em baixo: este caminho não os usa.

Na rede `ops` não há credencial entre os processos. Quem tomasse um deles podia gastar o tecto, calar um alerta verdadeiro, ou mandar um alerta falso com palavras à
escolha no lugar do nome. Não podia pôr algarismos nem ligações no texto, nem mudar o destino.

## 4. Ensaiar

**Manda dois SMS verdadeiros**, e só com a autorização do fundador. No nó:

```bash
k3s kubectl -n kamba-staging exec deployment/alertmanager -- amtool --alertmanager.url=http://127.0.0.1:9093 \
  alert add ensaio_do_sms severity=P1 componente=alertas \
  --start="$(date -u +%FT%TZ)" --end="$(date -u -d '+40 min' +%FT%TZ)"
```

1. Em menos de um minuto chega «KAMBA staging P1: ensaio do sms».
2. Entre os 15 e os 25 min o Alertmanager volta a chamar, e não chega nada.
3. Aos 55 min, mais até 6, chega «resolvido», com a hora dos 40.

**Só conta com `alertas_sms_total{resultado="repetido"}` a subir pelo menos um**: sem repetição, o silêncio do passo 2 não
prova nada. Os `enviado` sobem dois.

## 5. Ligar em produção

É ordem do fundador. Até lá o `alertas_sms_a_falhar` acende, e é verdade: ninguém está a ser avisado. O Alertmanager esconde-o, como a
todos os P2 e P3, enquanto o `ingress_parado` estiver aceso: sem clientes, das 7 às 23 h de Luanda. Um P1 fica à vista e o registo diz
`alerta_por_sms_falhou` com a causa `sms_por_configurar`, que aqui quer dizer «desligado» e não avaria.

O que tem de estar feito antes está em [`lista.yaml`](../../infra/k3s/prod/lista.yaml). O telefone de quem opera vem do cofre, do
`KAMBA_SECRET_SMS_ALERTAS_DESTINO`. Ligado e incompleto, o processo não arranca e o registo `alertas_por_sms_recusado` diz o que falta.

**Com poucas lojas, o `ingress_parado` gasta SMS sem haver avaria**: acende com dez minutos de dia sem mensagens de cliente nenhum, até quatro
SMS por dia. Antes de ligar escolhe-se se ele manda SMS, como em `staging` não manda, ou se espera por mais movimento.

**Risco aceite pelo fundador a 2026-12-30, que não trava a abertura:** o SMS é o único caminho. Um alerta grave pode cair no spam do telefone, ou não chegar com
ele desligado ou sem rede, e ninguém o sabe. No telefone de quem opera, marca-se antes o remetente «KAMBA» como seguro. Só uma segunda pessoa a receber cobre o resto.

## 6. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | Dezembro 2026 | Criado pelo KAM-527 | Equipa KAMBÁ (redigido por agente) |
| 0.2 | Dezembro 2026 | **KAM-527**: medido em `staging`, e o SMS que o telefone põe no spam | Equipa KAMBÁ (redigido por agente) |
| 0.3 | Dezembro 2026 | **KAM-578**: o «resolvido» espera 15 min, e um alerta que volta nesse prazo não dá SMS | Equipa KAMBÁ (redigido por agente) |
| 0.4 | Dezembro 2026 | **KAM-574**: em `prod` a escolha dos SMS passa a ser explícita | Equipa KAMBÁ (redigido por agente) |
| 0.5 | Dezembro 2026 | **KAM-592**: o processo passa a existir em `prod`, desligado, e o que é preciso para o ligar (§5) | Equipa KAMBÁ (redigido por agente) |
| 0.6 | Dezembro 2026 | **KAM-527**: dois alertas também vieram marcados como spam, e a decisão de ficar só com o SMS | Equipa KAMBÁ (redigido por agente) |
