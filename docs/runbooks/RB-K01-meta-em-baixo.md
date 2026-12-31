# Runbook RB-K01 — Meta em baixo, ou a ingestão parou

| Campo | Valor |
|---|---|
| ID | **RB-K01** |
| Versão | 1.9 |
| Cenário | A Cloud API da Meta não aceita envios, ou deixámos de receber *webhooks* |
| Severidade | **P1** |
| Alertas que o activam | `ingress_parado` (P1), `entrada_publica_em_baixo` (P1), `sonda_da_entrada_ausente` (P2) e `alvo_em_baixo` (P1), em [`../../infra/compose/prometheus/regras/kamba.yml`](../../infra/compose/prometheus/regras/kamba.yml). **Por fazer:** a sonda de fora do servidor (D1/KAM-105) |
| Gatilho manual | Uma PME diz que o bot não responde; erros de envio vistos nos logs; aviso da Meta |
| Nível de degradação | **N3** (envio falha) ou **N6** (ingress inoperante) — doc 09 §12 |
| Dono | Plataforma/SRE |
| Última revisão | 2026-11-09 (KAM-083) |
| Último ensaio | **Nunca.** Injecção em *staging*, roteiro em [`folha-de-ensaio.md`](folha-de-ensaio.md) §3.1; precisa de *staging* com *host* (KAM-077). Credor: o fundador |
| Linha canónica | [`../tecnica/09_Topologia_Operacao_Escala.md`](../tecnica/09_Topologia_Operacao_Escala.md) §13, linha RB-K01; §12, N3 e N6 |
| Estado | **Proposta**, não ensaiada |

---

## 0. Antes de começar

Quatro factos medidos que mudam o que este runbook consegue fazer hoje:

1. **O GWY arranca nos três compose.** O `services/gwy/src/server.ts` exige
   `KAMBA_QUEUE_URL` e `KAMBA_AMBIENTE` e os segredos `meta_app_secret` e
   `meta_verify_token`, que nenhum compose dava quando este runbook se escreveu
   ([`../evidencia/KAM-083.md`](../evidencia/KAM-083.md) §5). O de `dev` dá-os, o de
   `staging` desde o KAM-273, e o de `prod` desde o KAM-293, pelo ficheiro de
   segredos do KAM-260. Um `ingress_parado` com o GWY de pé já não é este defeito.
2. **Nada envia para a Meta.** O cliente da Graph API (`ClienteDaGraph`,
   `packages/core-ts/src/outbound/`) existe e nenhum serviço o instancia; o
   nenhum dos quatro processos que o compose corre desde o KAM-187 envia. O ramo «envio» deste
   runbook descreve o comportamento do módulo, não de um processo a correr.
3. **Não há métrica por código de erro da Meta** (`ops/metricas/catalogo.yaml`,
   série «erros 130429/131049», estado `inexistente`). A separação «Meta» contra
   «nós» faz-se pelos logs e pelo `up`, não por um gráfico.
4. **O Alertmanager só avisa dos P1, por SMS e só em `staging`** ([`README.md`](README.md) §6):
   os outros vêem-se se alguém for ver.

## 1. Cenário e gatilho

| Alerta | Condição exacta | O que quer dizer |
|---|---|---|
| `ingress_parado` | `sum(increase(gwy_requests_total[10m]))`, mais o que uma réplica nova já trazia na primeira leitura, `== 0` **ou** `absent(gwy_requests_total)`, entre as 06:00 e as 22:00 UTC (07:00–23:00 WAT) | Nenhum *webhook* contado em 10 min em horário comercial. **Não distingue** «a Meta não envia» de «o GWY não recebe» — o §2 distingue |
| `entrada_publica_em_baixo` | nenhuma resposta boa nas duas últimas sondas, uma por minuto, a qualquer hora | A nossa entrada não responde a quem chega pelo nome público. **É nossa, e não da Meta:** ir ao §2.1. Não vê a falha do servidor nem a da rede dele |
| `sonda_da_entrada_ausente` | a sonda sem alvo durante 10 min | Ninguém está a olhar para a entrada. A entrada pode estar boa: ver o fim do §2.1 |
| `alvo_em_baixo` | `up == 0` durante 2 min, com leituras de menos de 60 s, para **qualquer** alvo | Um processo que o Prometheus **descobre** não responde ao `/metrics`. **Não apanha um contentor parado:** os alvos descobrem-se por DNS (`dns_sd_configs`), e uma réplica parada sai do DNS do Docker — medido a 2026-11-09 —, pelo que deixa de ter série `up` em vez de a ter a 0. O §2, ponto 1, conta os alvos por isso |

**O `alvo_em_baixo` não é só deste runbook.** Ler a etiqueta `job` e encaminhar:

| `job` | Vai para |
|---|---|
| `gwy` | **aqui** — §2 |
| `agr` | [RB-K03](RB-K03-llm-em-baixo-ou-sem-budget.md) §3, ramo «o AGR não responde» |
| `com` | **nenhum runbook cobre o COM em baixo.** Fazer o §3.1 deste (reinício e logs) trocando `gwy` por `com`, e abrir incidente. Lacuna registada em [`README.md`](README.md) §5.2 |

## 2. Diagnóstico

Por ordem. Os quatro primeiros dizem se a falha é nossa.

```bash
# 1. Quantos alvos há por job, e quais estão a 0?
docker exec kamba-prod-prometheus-1 \
  promtool query instant http://127.0.0.1:9090 'count by (job) (up)'
docker exec kamba-prod-prometheus-1 \
  promtool query instant http://127.0.0.1:9090 'up == 0'
```
`verificado` contra o Prometheus v3.7.3 do compose (imagem por *digest*), com as regras
do repositório, num contentor isolado, a 2026-11-09. **O primeiro é o que conta:** o
esperado é `gwy` 2, `agr` 1, `com` 1, `prometheus` 1. Um `job` que **falta**, ou com menos
alvos, é um processo parado — o `up == 0` não o mostra (§1). O segundo mostra só os que
existem e não respondem.

```bash
# 2. Chegam webhooks? (0 = nada em 10 min; sem resultado = a série não existe)
docker exec kamba-prod-prometheus-1 \
  promtool query instant http://127.0.0.1:9090 'sum(increase(gwy_requests_total[10m])) + (sum(gwy_requests_total unless last_over_time(gwy_requests_total[1h] offset 10m)) or vector(0))'
# e quantos foram recusados por assinatura (uma rotação mal feita dá 401 a tudo: RB-K07)
docker exec kamba-prod-prometheus-1 \
  promtool query instant http://127.0.0.1:9090 'increase(gwy_sig_fail[10m])'
```
`verificado` na mesma pilha isolada (a forma da consulta e do comando; sem GWY a correr,
a primeira devolve vazio). Os nomes das métricas são os de
`packages/core-ts/src/entrada/metricas.ts`, sem etiquetas.

```bash
# 3. O GWY está vivo, e o que diz?
docker ps -a --filter label=com.docker.compose.project=kamba-prod --filter label=com.docker.compose.service=gwy
docker logs --since 30m kamba-prod-gwy-1
```
São duas réplicas: ver também `kamba-prod-gwy-2`. `não verificado` contra produção.
Procurar, no campo `outcome` das linhas JSON: `excepcao_nao_tratada` (o processo morreu —
é como sai uma variável de ambiente em falta, §0, ponto 1: o tratador de excepções do
*logger* escreve o `outcome` e a classe do erro, **não** a mensagem);
`cofre_inacessivel_no_arranque`; e `fila_indisponivel` (a fila falhou, e a Meta recebeu
503). Os nomes são os de `packages/core-ts/src/logger/index.ts` e
`services/gwy/src/webhook.ts`.

```bash
# 4. A fila de entrada aceita e está a ser consumida?
docker exec kamba-prod-queue-1 valkey-cli ping
docker exec kamba-prod-queue-1 valkey-cli LLEN bull:wa-inbound:wait
docker exec kamba-prod-queue-1 valkey-cli LLEN bull:wa-inbound:active
docker exec kamba-prod-queue-1 valkey-cli ZCARD bull:wa-inbound:delayed
docker exec kamba-prod-prometheus-1 \
  promtool query instant http://127.0.0.1:9090 'inbound_queue_depth'
```
`verificado` o `valkey-cli` na imagem `valkey/valkey:9.1.2` do compose, isolada, a
2026-11-09. A chave `bull:<fila>:wait` é a forma por omissão do BullMQ, a mesma que a
suite `db/tests_eventos` do *gate* 8 lê. O `inbound_queue_depth` é a **soma** das três
(`wait`, `delayed`, `active`: `getJobCounts` em `eventos/filas_bullmq.ts`); um `LLEN` só do
`wait` não é o mesmo número. `inbound_queue_depth` a **-1** quer dizer que
o GWY não consegue ler a fila. Uma fila a crescer **sem** consumidor é o estado de hoje
em `prod` — o compose corre o consumidor desde o KAM-187, mas em `prod` o `entrada.ts` não arranca — o KAM-008 recusa as chaves de identidade vindas do ambiente e não há cofre (`../identidade.md` §8, linha 2) —, e não um sintoma de Meta em baixo.

**5. É a Meta?** Só depois de 1–4 dizerem que o nosso lado está bem:

- a página de estado da Meta para a WhatsApp Business Platform — **o endereço não está
  neste repositório nem na [lista de contactos](../seguranca/contactos_incidentes.md)**,
  que não tem linha para ele (a linha «Meta» é o *Direct Support* e o contacto de
  segurança). Falta acrescentá-la, fora do repositório; NÃO VERIFICADO qual é;
- o `proxy-saida` deixa sair? `docker logs --since 30m kamba-prod-proxy-saida-1`
  (`não verificado`): pedidos a `graph.facebook.com` recusados ou sem resposta são
  problema de saída nosso (egress ou DNS), não da Meta.

### 2.1 A entrada pública não responde (KAM-522)

A sonda sai do Prometheus, passa pelo proxy de saída, e entra pelo nome público como um cliente. A causa vê-se no erro da última volta:

```bash
kubectl -n kamba-staging exec deploy/prometheus -- wget -qO- 'http://127.0.0.1:9090/api/v1/targets?scrapePool=entrada_publica'
```
`verificado` num cluster de ensaio, a 2026-12-27. O `lastError`:

| O erro diz | A causa provável | Onde ver |
|---|---|---|
| `failed to verify certificate` | O certificado acabou, ou o Traefik está a dar o dele por não ter o nosso | `kubectl -n kamba-entrada get certificate` (`-n kamba-staging`, enquanto o servidor não passar pelo KAM-581) |
| `Service Unavailable` | Nada atende na porta (o Traefik parou), ou o proxy de saída nunca conseguiu resolver o nome | `kubectl -n kube-system get pods`, e o `motivo` no registo do `proxy-saida` |
| `502 Bad Gateway` | O GWY não atende, ou nenhuma borda está pronta | `kubectl -n kamba-staging get pods`, os `gwy` e o `proxy-tls` |
| `404` | O Traefik não tem a rota (`kubectl -n kamba-entrada get ingress`); ou a borda ou o GWY são de uma versão sem a rota `/sonda` | os Pods `proxy-tls` e `gwy`, e a imagem deles |
| `Forbidden` | O proxy de saída não tem o nome na lista: o nome mudou, e o proxy ainda é o antigo | `kubectl -n kamba-staging get pods`, a idade do `proxy-saida` |
| `context deadline exceeded` | Alguém aceita a ligação e não responde em 10 s | os registos do Traefik, da borda e do GWY, por esta ordem |
| `lookup proxy-saida` ou `proxyconnect` | **O proxy de saída parou.** A entrada pode estar boa, mas as respostas aos clientes também não saem | `kubectl -n kamba-staging get pods`, o `proxy-saida` |

A resposta traz o nome público: não se cola num ticket nem num canal.

**Na instalação que traz a sonda, um P1 de poucos minutos é de esperar**, enquanto houver um GWY antigo, sem a rota, a responder. Se passar disso, é verdadeiro.

**Um nome público apagado não se vê aqui:** o proxy de saída guarda o último endereço bom até reiniciar.

**Sem alerta não quer dizer que se chega cá de fora.** Se a rede do servidor cair, a sonda pode continuar a responder. Com queixas de clientes, abre-se o endereço num telefone, fora da rede do servidor.

**O `sonda_da_entrada_ausente`** quer dizer que a última instalação não leu o nome público. O registo dela diz porquê, na linha «a entrada publica fica sem sonda». Se foi por falta de
licença, o operador aplica o `infra/k3s/release/puxar.yaml` e a instalação seguinte põe-na.

## 3. Mitigação

### 3.1 A falha é nossa (o GWY ou a fila)

1. **Não há pressa de dados:** com o GWY a responder 5xx ou em baixo, a Meta
   **re-entrega os *webhooks* até 7 dias** com *backoff* (CONFIRMADO, §7). A pressa é
   de clientes sem resposta, não de mensagens perdidas.
2. Se os logs mostram arranque recusado: corrigir a variável ou o segredo em falta
   (§0) e `doppler run -- docker compose -f infra/compose/docker-compose.prod.yml up -d gwy`.
3. Se o GWY está vivo e encravado: reiniciar **a réplica** que não responde —
   `docker restart kamba-prod-gwy-1` ou `kamba-prod-gwy-2`, **uma** vez. Qual é, diz o
   `up == 0` do §2 (a etiqueta `instance`) ou os logs; a outra continua a receber.
4. Se a fila está em baixo: o GWY responde 503 e a Meta repete — tratar a fila
   (`docker restart kamba-prod-queue-1`) e confirmar o §4. **Não** esvaziar a fila à mão.
5. Se a BD está em baixo: o caminho do *webhook* **não toca na BD**, pelo que não é
   isto que pára a ingestão; ver o [RB-K08](RB-K08-base-de-dados-e-restauro.md).

Todos os comandos deste ramo: `não verificado` contra produção.

### 3.2 A falha é da Meta (envio ou entrega)

1. **Não martelar.** O módulo de saída repete só os códigos `130429`, `1` e `2`, até
   **4 tentativas** com *backoff* de base 250 ms e o `Retry-After` a mandar
   (`packages/core-ts/src/outbound/limites.ts`; acima de 60 s, a resposta do assistente
   sai da fila e volta no tempo pedido); `131049` e `131047` **não** se
   repetem. Não se reenfileira nada à mão por cima disto.
2. Silenciar os alertas que vão repetir enquanto a causa é externa, **com prazo**:
   ```bash
   docker exec kamba-prod-alertmanager-1 \
     amtool --alertmanager.url=http://127.0.0.1:9093 silence add alertname=ingress_parado \
     --duration=2h --author="<papel>" --comment="RB-K01: Meta em baixo, incidente <id>"
   ```
   `verificado` contra o Alertmanager v0.28.1 do compose, isolado, a 2026-11-09.
   O `ingress_parado` já inibe os P2 e P3 do mesmo ambiente (`inhibit_rules` do
   `alertmanager.yml`).
3. **Avisar as PMEs pelo canal alternativo** (§6). Por WhatsApp não chega — é o canal
   que falhou.
4. Abrir caso no *Direct Support* da Meta, pelo Business Manager (canal na lista de
   contactos), se a página de estado não reconhecer o problema em 30 min.

### 3.3 Depois de recuperar

1. Confirmar o §4.
2. Ver a fila a escoar (`inbound_queue_depth` do §2, ponto 4, a descer) — **em `prod` hoje não escoa**: o
   compose corre o consumidor (KAM-187), mas em `prod` o `entrada.ts` não arranca — o KAM-008 recusa as chaves de identidade vindas do ambiente e não há cofre (`../identidade.md` §8, linha 2).
3. Conciliar o `status` das mensagens enviadas durante a falha — **não há ferramenta**;
   é trabalho do módulo de saída quando estiver ligado.
4. Expirar o silêncio: `docker exec kamba-prod-alertmanager-1 amtool --alertmanager.url=http://127.0.0.1:9093 silence expire "<id>"`
   (`verificado` como o `silence add`).

## 4. Critério de recuperação

- `count by (job) (up)` com os alvos esperados, e `up == 0` sem resultado (§2, ponto 1);
- a consulta do §2, ponto 2, acima de 0 em horário comercial. É a conta do alerta: soma também o que uma réplica nova já trazia na primeira leitura;
- `inbound_queue_depth` ≥ 0 e a descer;
- `amtool --alertmanager.url=http://127.0.0.1:9093 alert query alertname=ingress_parado`
  sem linhas.

## 5. Escalamento

Primário → secundário (15 min) → Arquitecto (doc 09 §16). De fora: *Direct Support*
da Meta (Business Manager). Se os logs mostrarem `gwy_sig_fail` a subir depois de uma
rotação, é o [RB-K07](RB-K07-rotacao-de-segredos.md); se houver sinal de abuso, o
[RB-K10](RB-K10-incidente-de-seguranca.md).

## 6. Comunicação

**Interna:** linha temporal do incidente; o canal operacional é o da D10 — entretanto,
o canal do fundador.

**À PME — proposta, por aprovar pelo Responsável de Produto.** Vai por **e-mail**
(canal alternativo). O envio automático de avisos ao dono (`avisos`, KAM-115) existe
e não está ligado, e o fornecedor de e-mail está `pendente` no inventário de
subprocessadores (`gov/subprocessadores.yaml`, entrada `email_sms`): **até lá o envio
é manual**, a partir do canal operacional.

> **Assunto:** KAMBÁ — mensagens do WhatsApp com atraso
>
> Caro parceiro,
>
> Desde as {hora} (hora de Luanda) o WhatsApp está com falhas no envio e na
> recepção de mensagens. A causa {é do lado da Meta, que gere o WhatsApp | está do
> nosso lado e já estamos a tratar}.
>
> Os pedidos dos seus clientes não se perdem: ficam guardados e são respondidos
> assim que o serviço voltar. Enquanto isso, se tiver um cliente à espera de uma
> resposta urgente, pode atendê-lo directamente pelo seu telefone.
>
> Voltamos a escrever quando estiver resolvido.
>
> Equipa KAMBÁ

E, ao recuperar: «Desde as {hora} o WhatsApp voltou a funcionar normalmente. As
mensagens que ficaram pendentes estão a ser respondidas.»

A frase «não se perdem» só é verdade na janela de 7 dias da Meta e **com consumidor a
correr** — em `prod` hoje não há: em `prod` o `entrada.ts` não arranca — o KAM-008 recusa as chaves de identidade vindas do ambiente e não há cofre (`../identidade.md` §8, linha 2). Quem aprovar o texto tem de o saber.

## 7. Factos de terceiros

| Facto | Estado | Fonte |
|---|---|---|
| A Meta re-entrega *webhooks* falhados até 7 dias, com *backoff* exponencial | **CONFIRMADO** | `E1`, linha da re-entrega de *webhooks* |
| O comportamento de desactivação do *webhook* depois de falhas prolongadas | **NÃO VERIFICADO** | doc 09 §12, N6 |
| `130429` é débito excedido e repete-se; `131049` não se repete | do código (`outbound/limites.ts`) e do simulador (`docs/meta-sim.md`) | — |

---

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Novembro 2026 | O *stub* do KAM-080 passa a runbook no modelo comum (**KAM-083**): encaminhamento do `alvo_em_baixo` por `job`, diagnóstico «nós contra a Meta» com comandos marcados, mitigação por ramo, critério de recuperação, e o texto à PME por aprovar. O §0 regista que o GWY do compose não arranca tal como está escrito | KAM-083 |
| 1.1 | Novembro 2026 | **KAM-187**, integrado depois deste: a falta de consumidor da `wa-inbound` deixa de ser atribuída ao KAM-187, que pôs os quatro processos do `worker-canal` no compose; em `prod` continua, porque o `entrada.ts` não arranca (`../identidade.md` §8, linha 2) | Equipa KAMBÁ |
| 1.2 | Dezembro 2026 | **KAM-293:** o facto 1 do §0 deixa de dizer que o GWY não arranca: os três compose dão-lhe o que o arranque exige (o de `prod` pelo ficheiro de segredos do KAM-260). | Equipa KAMBÁ |
| 1.3 | Dezembro 2026 | **KAM-463**: o `alvo_em_baixo` só conta leituras com menos de 60 s, para um Pod já substituído não dar um P1 falso. | Equipa KAMBÁ (redigido por agente) |
| 1.4 | Dezembro 2026 | **KAM-518**: o `ingress_parado` soma os pedidos de todas as réplicas antes de comparar com zero, e as consultas do §2 e do §4 também | KAM-518 |
| 1.5 | Dezembro 2026 | **KAM-518**: o que uma réplica nova recebe antes da primeira leitura do Prometheus passa a contar no `ingress_parado` | KAM-518 |
| 1.6 | Dezembro 2026 | **KAM-522**: a sonda da entrada pública, com o §2.1 para ler a causa e o que ela não vê | KAM-522 |
| 1.8 | Dezembro 2026 | **KAM-581**: o certificado e a rota mudam para o `kamba-entrada`, e uma borda em baixo passa a dar 502 | KAM-581 |
| 1.7 | Dezembro 2026 | **KAM-527**: em `staging` os P1 saem por SMS; em `prod` ninguém é avisado | KAM-527 |
| 1.9 | Dezembro 2026 | **KAM-518**: as consultas do §2 e do §4 passam a ser a conta do alerta; sem a parcela da réplica nova diziam «nada em 10 min» com mensagens a entrar | KAM-518 |
