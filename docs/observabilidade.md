# Observabilidade da KAMBÁ

| Campo | Valor |
|---|---|
| Ticket | KAM-080 |
| Âmbito | Métricas, logs JSON, alertas, painéis e a sua verificação por máquina |
| Fontes | [`tecnica/09_Topologia_Operacao_Escala.md`](tecnica/09_Topologia_Operacao_Escala.md) §9 e §13, [`tecnica/08_Seguranca_Conformidade.md`](tecnica/08_Seguranca_Conformidade.md) §7.3, ADR-010, ADR-018 |
| Estado | **Parcial, e medido.** O que falta tem credor escrito em [`../ops/metricas/catalogo.yaml`](../ops/metricas/catalogo.yaml) |
| Não cobre | Custo por tenant (KAM-081), os runbooks (KAM-083, em [`runbooks/README.md`](runbooks/README.md)). Os **SLOs e o orçamento de erro** passaram a existir com o **KAM-082**, em [`../ops/slo.md`](../ops/slo.md) — e este documento continua a não ser a fonte sobre eles |

---

## 1. O que existe, numa tabela

| Camada | Onde | Estado |
|---|---|---|
| Logs JSON sem conteúdo | `packages/core-ts/src/logger/`, `libs/py-core/src/kamba_core/logger/` | **Activo desde o KAM-068.** Os cinco serviços instalam o *logger*; o gate 2 recusa quem escreva fora dele e o gate 6 corre o X-11 |
| Métricas | 39 módulos, 180 nomes distintos | **Declaradas 182; alcançáveis em `compose` 51 na última medição, sem as dos tickets depois do KAM-225** — ver §2 |
| Exposição | `/metrics` em cada serviço construído por nós, menos o `offboarding-dados` | A porta de cada um lê-se no `prometheus.yml` |
| Recolha | [`../infra/compose/prometheus/prometheus.yml`](../infra/compose/prometheus/prometheus.yml) | A lista lê-se no ficheiro. Cada serviço construído por nós tem alvo ou dispensa escrita (`tools/compose_prod/tests/test_alvos.py`, KAM-449) |
| Regras de alerta | [`../infra/compose/prometheus/regras/kamba.yml`](../infra/compose/prometheus/regras/kamba.yml) | As do KAM-080, que o §3 conta, e as que vieram depois. Com o KAM-463, **6 das 12 linhas** do §9.2 têm regra |
| Comportamento das regras | [`../infra/compose/prometheus/regras/testes/kamba_test.yml`](../infra/compose/prometheus/regras/testes/kamba_test.yml) | `promtool test rules`; os casos contam-se no ficheiro |
| Encaminhamento | [`../infra/compose/alertmanager/alertmanager.yml`](../infra/compose/alertmanager/alertmanager.yml) | Por severidade. **Não notifica** — ver §4 |
| Runbooks | [`runbooks/README.md`](runbooks/README.md) — `RB-K01…RB-K10` | **Escritos pelo KAM-083** no modelo comum, com cada comando marcado `verificado` ou `não verificado`; **nenhum ensaiado** ainda. As duas listas alerta ↔ runbook estão no §5 do índice |
| Regras de SLO | [`../infra/compose/prometheus/regras/kamba-slo.yml`](../infra/compose/prometheus/regras/kamba-slo.yml) e `kamba-manutencao.yml` | **KAM-082.** 8 *recording rules* do orçamento de 216 min, 2 alertas de *burn rate*, e a bandeira das janelas de manutenção. Definição em [`../ops/slo.md`](../ops/slo.md) |
| Painéis | [`../ops/paineis/`](../ops/paineis/) | **Nove**, como código — o do orçamento de erro é do KAM-082, os dois de custo do KAM-081 e os dois de KPIs (onboarding, churn e dormentes) do KAM-117. **O Grafana não corre** — ver §6 |
| Verificação | `tools/obs_lint`, `make obs-lint`, `make obs-promtool` | **Não ligada a nenhum portão** — ver §7 |
| Envio para Loki | — | **Não existe.** Loki é AGPL-3.0 — ver §6 |
| Sonda externa | — | **Não existe.** Não há produção — ver §5 |

---

## 2. Catálogo de métricas

O catálogo legível por máquina é [`../ops/metricas/catalogo.yaml`](../ops/metricas/catalogo.yaml), e é a superfície que o `obs_lint` verifica. Cobre as métricas que as regras e os painéis citam, mais as doze séries que o critério 2 do KAM-080 nomeia — **não** é o inventário das 109.

### 2.1 As contagens, com o instrumento que as produz

As contagens têm comando, e o comando está no repositório — `tools/obs_lint/contar_metricas.py`:

```text
$ python tools/obs_lint/contar_metricas.py --detalhe
...
contar_metricas: 39 modulos de metricas, 180 nomes distintos (piso: ver o predicado 2 na docstring)
```

**Os números de cima mediram-se no ramo do KAM-530, sobre `b7191c6f8`; os do resto da secção valem sobre `90c00c71`** — o ramo do KAM-079 com a `main` integrada (`b79d1e8c`), medida **depois** da integração e depois de fechados os achados da revisão adversarial. Não é zelo, e a história deste parágrafo prova-o: ele dizia `765ea18` (o ramo do KAM-048) e avisava que havia um PR ao lado — o KAM-055 — a acrescentar um módulo ao mesmo inventário; esse fundiu, os números mudaram, e quem integrou em segundo remediu. Um número de contagem sem a ponta onde foi medido é a classe de erro que este documento existe para não repetir, e um que não se remede na integração é a mesma classe por outra porta.

**O predicado está escrito antes da contagem**, na *docstring* do próprio ficheiro, porque uma contagem feita antes de se definir o que conta produz números errados com a mesma firmeza com que produziria os certos. Um predicado mais largo dá outro número — e está certo para esse predicado.

A reconciliação de 180 para **182**: o módulo `services/com/src/metricas.ts` conta **0** pelo predicado, porque os seus dois nomes são declarados em `services/com/src/repo-base/index.ts:80,83` e **importados** pelo módulo que os expõe. 180 + 2 = 182. (Dizia «163 para 165» até ao KAM-530, que mediu as duas na mesma ponta.) (Dizia «161 para 163» até ao KAM-225, que mediu as duas na mesma ponta.) (Dizia «160 para 162» até ao KAM-219, que mediu as duas na mesma ponta.) (Dizia «158 para 160» até ao KAM-203, que mediu as duas na mesma ponta.) (Dizia «155 para 157» até ao KAM-210, que mediu as duas na mesma ponta.) (Dizia «152 para 154» até ao KAM-200, que mediu as duas na mesma ponta.) (Dizia «149 para 151» até ao KAM-117, que mediu as duas na mesma ponta.) (Dizia «142 para 144» desde o KAM-063: o KAM-194 levou o bloco de saída a 144 e não esta linha. O KAM-095 mediu as duas na mesma ponta.) (O bloco de saída acima e esta linha diziam 128 e 130 depois de o KAM-060 ter levado o §1 a 129 e 131: a propagação daquele ticket foi ao §1 e não chegou aqui. O KAM-033 mediu as duas na mesma ponta.)

**O número de declaradas sobe com os tickets, e os outros dois não.** Entre a primeira medição deste ticket e esta, o KAM-091 fundiu com um `provisioning/metricas.ts` de **6** métricas que **nenhum serviço importa** — logo as declaradas passaram de 109 a 115 e as servidas ficaram nas mesmas. É a leitura central deste ticket, agora com um exemplo que não é meu: o problema não é faltarem métricas, é faltarem serviços que as importem.

E **repetiu-se à letra, uma segunda vez e já depois deste ticket fundir**: o KAM-116 trouxe um `sms/metricas.ts` de **sete** nomes que nenhum serviço importa — quem vai ligar a porta `SmsProvider` é o KAM-086 —, e as declaradas passaram de 115 a **122** com as servidas e as alcançáveis **nas mesmas**. O inventário de módulos do `obs_lint` apanhou-o, que é exactamente o que ele existe para fazer.

**E o KAM-060 é o caso que anda no sentido contrário, por escolha e não por acaso.** Ele acrescenta uma métrica — o `fraud_signals_total{regra}` do motor de anomalias de pagamento — e **não** acrescenta módulo: põe-na no `services/com/src/payments/metricas.ts`, que o KAM-055 criou. Medido nas duas pontas, na árvore desta integração, com a `publico/main` em `77a579bd` dentro: **23 módulos** antes e depois, 128 → **129** nomes. (Na árvore do ramo antes de integrar eram 22 e 124 → 125 — os três números mudaram porque o KAM-079 fundiu pelo meio e trouxe um módulo e quatro nomes. **É a razão de a contagem se medir na ponta que vai fundir e não na que se cortou**, e é o que a nota desta secção já dizia.) A razão é o custo, medido antes de se escrever: o inventário de módulos é um **conjunto nomeado** (`tools/obs_lint/tests/test_contar_metricas.py`), pelo que um `fraude/metricas.ts` novo custava aquela lista fechada **mais** as duas superfícies de prosa que citam os totais — uma delas no `specs/EPIC-08`, que tinha um PR aberto ao lado no dia. O preço desta escolha é um comentário no cabeçalho daquele módulo, que passa a ter dois donos e a dizer porquê; a alternativa era um vermelho do *gate* 4 numa suite que não é daquele ticket.

É também o primeiro caso em que uma métrica desta árvore nasce **com eixo**, e vale dizer porque é admissível: a etiqueta `regra` tem domínio fechado de **oito** valores, fixos no `REGRAS` do motor e repetidos por extenso no catálogo. O `OBS-I` recusa **identificadores**, não **dimensões pequenas** — é a leitura da `channel_quality{rating}` que o próprio catálogo escreve —, e o `tenant_id`, o `contact_id` e o `charge_id` ficam de fora dela, como ficam do histograma vizinho.

E **uma terceira vez, com uma diferença que vale nomear**: o KAM-048 trouxe um `services/com/src/servicos/reminders/metricas.ts` de **três** nomes, e as declaradas passaram de 122 a **125** com as servidas e as alcançáveis nas mesmas. A diferença é o **sítio**: os dois exemplos anteriores eram módulos de `packages/core-ts`, isto é, biblioteca à espera de quem a ligue; este vive **dentro de um serviço** que não o expõe — o `services/com/src/metricas.ts` serve a porta `/metrics` do COM e não importa estes três nomes, porque quem vai ligar o módulo dos lembretes é o KAM-071. Vale nomear porque desfaz uma leitura cómoda: «está dentro de um serviço» não quer dizer «é servido», e o inventário do `obs_lint` foi outra vez o que o apanhou.

**E a propriedade é uma classe e não um caso**, o que se mediu em vez de se supor: o KAM-055 trouxe um `services/com/src/payments/metricas.ts` pelo mesmo caminho, e já está nesta árvore. A primeira versão desta nota chamava ao módulo dos lembretes «o primeiro» dentro de um serviço — uma afirmação sobre a **ordem de fusão** e não sobre o código, que ficava falsa se o outro fundisse primeiro. O ordinal saiu; a propriedade fica.

**E o KAM-055 fundiu com o `services/com/src/payments/metricas.ts`, que é o caso paralelo que o parágrafo acima nomeia** — isto é, a classe tem agora dois membros e não um com uma promessa ao lado. **Mas o degrau dele é outro, e é o que vale separar:** esta métrica **é** importada e servida, porque o processo do consumidor de pagamentos expõe-na no seu próprio `/metrics`; o que lhe falta é ser **alcançável**, porque o `scrape_config` do `com` aponta para a porta 3002 e aquele processo serve na 3013. Os lembretes faltam na **exposição**, o pagamento falta na **recolha** — e por isso as três linhas do §2.2 não se movem ao mesmo tempo nem pela mesma razão. A caixa «Custo e métricas» do KAM-055 fica devolvida por causa disto, com credor **KAM-080**.

**E o KAM-079 acrescenta uma falta que não é nenhuma das duas acima:** trouxe um `libs/py-core/src/kamba_core/backup/metricas.py` de **quatro** nomes, e as declaradas passaram de 126 a **130** com as servidas e as alcançáveis nas mesmas. Os outros exemplos desta página são TypeScript — contado hoje, dois em `packages/core-ts` e dois dentro do COM; este é **Python, em `libs/py-core`**, a mesma biblioteca onde vive o espelho das métricas do TEN. **Mas o sítio não é a propriedade que o distingue:** é que **a fonte dos seus valores não está no processo que o importar**. O `ten/metricas.py` conta recusas que o próprio processo decidiu; estes quatro números lêem-se do `pgbackrest info` de **fora**, e por isso três das quatro são *gauges* com `definir` e não contadores que se incrementam. Os lembretes faltam na exposição, o pagamento falta na recolha, e este falta **na fonte**: não há pgBackRest a correr, porque não há `repo1`, porque a **D1/KAM-105** não decidiu. Das três faltas, é a única que não se fecha com um `scrape_config` nem com um `import`.

**E o KAM-193 traz um módulo que é biblioteca e é servido ao mesmo tempo.** O `libs/py-core/src/kamba_core/idx/metricas.py` declara **três** nomes — `idx_query_ms{ramo,modo}`, `idx_results_total` e `idx_mode{modo}`, com domínios fechados e sem tenant nem texto de pergunta —, e as declaradas passam de 135 a **138**. Vive em `libs/py-core`, como o `backup` do KAM-079, mas **não** lhe falta a fonte nem a exposição: o executor do `search_catalog` escreve-o e a `/metrics` do AGR serve-o ao lado do registo do próprio AGR, pelo que as «restantes» do §2.2 não se movem. Foi módulo novo e não três nomes no `kamba_agr/metricas.py` por uma razão de forma: o `idx_query_ms` tem **dois** eixos, e o registo do AGR só sabe escrever um. **A ponta onde isto foi medido:** o ramo do KAM-193 sobre a `publico/main` em `f7e32c84`; há outros PRs abertos no mesmo lote, e quem fundir em segundo remede.

**E o KAM-063 acrescenta dois nomes ao mesmo módulo, e não um módulo.** O `embedding_latency_ms{uso}` e o `embedding_fallback_total{motivo}` são os do DoD dos embeddings, com domínios fechados (`uso` em `catalogo` e `consulta`; `motivo` em cinco valores) e sem tenant nem texto de pergunta, e vivem no `kamba_core.idx.metricas` porque é o registo que o AGR já serve na `/metrics` — o inventário de módulos não muda, e as «restantes» do §2.2 também não, porque são servidas. As contagens passam a **26 módulos, 142 nomes** e **144** declaradas. **A ponta onde isto foi medido:** o ramo do KAM-063 sobre a `publico/main` em `a6bb0ae0`; quem fundir em segundo remede.
**E o KAM-194 traz dois nomes que nascem servidos e alcançáveis no mesmo PR.** O `packages/core-ts/src/eventos/metricas_ponte.ts` é módulo novo com **um** nome — `evt_ponte_total{outcome}`, domínio fechado de três desfechos —, e o `kamba_core.idx.metricas` do KAM-193 ganha mais um, `idx_reindexed_total`, sem etiquetas. Sobre os números do KAM-063, as contagens passam a **27 módulos, 144 nomes** e **146** declaradas (eram 26, 142 e 144). Os dois têm processo, rota e alvo: o `ponte.ts` serve o primeiro na 3194 (`job` `ponte`, dois serviços) e o processo do IDX o segundo na 8061 (`job` `idx`). As «restantes» do §2.2 ficam em 68; as alcançáveis continuam a ser a medição do KAM-080 e não se remedem aqui. **A ponta onde isto foi medido:** o ramo do KAM-194 com a `publico/main` integrada em `aff72d29`, que já traz o KAM-063, o KAM-049, o KAM-197 e o KAM-196 (nenhum dos três últimos acrescenta métricas); quem fundir em segundo remede.

**E o KAM-095 traz um módulo importado e não servido, como o `painel` do KAM-099.** O `packages/core-ts/src/capacidade/metricas.ts` declara **cinco** nomes — `es_lista_espera_entradas{estado}`, `es_lista_espera_espera_media_segundos`, `es_lista_espera_convites_total{desfecho}`, `es_vagas_concedidas_7d` e `es_limite_7d{origem}`, com domínios fechados de cinco, quatro e dois valores e sem caso nem *tenant* —, e as contagens passam a **28 módulos, 149 nomes** e **151** declaradas (eram 27, 144 e 146). O `onboarding-web` importa-o — a lista de espera é o `CapacityGate` do guia, e o temporizador recalcula os *gauges* a cada minuto —, mas aquele processo não tem rota `/metrics`, pelo que as cinco entram nas «restantes» do §2.2. Quem as vai servir é o processo de lote do onboarding, onde o adaptador SQL da lista tem de correr (credor **KAM-092**). **A ponta onde isto foi medido:** o ramo do KAM-095 com a `publico/main` integrada em `ec22756c` (o KAM-097, o KAM-056, o KAM-124 e o KAM-092 já fundidos, sem nenhuma métrica a mais).

**E o KAM-117 traz um módulo do tipo do `backup`: declarado, não servido, e com a fonte fora de qualquer processo vivo.** O `libs/py-core/src/kamba_core/kpis/metricas.py` declara **três** *gauges* — `onboarding_activation_minutes`, `churn_signal{sinal}` e `tenants_dormentes` —, o `sinal` com domínio fechado de cinco e nenhum com etiqueta de *tenant* (o por-tenant sai das vistas `v_churn_signals` e `v_tenant_dormente`, pela regra do §2.3). Os valores saem do *job* `churn-daily`, que corre em lote como `kamba_batch` e não tem `/metrics`, pelo que os três entram nas «restantes» do §2.2 e nenhuma regra de alerta os cita. As contagens passam a **29 módulos, 152 nomes** e **154** declaradas (eram 28, 149 e 151). **A ponta onde isto foi medido:** o ramo do KAM-117 sobre a `publico/main` em `0c393555` (o KAM-095 e o KAM-092 já fundidos); o KAM-094, o KAM-058, o KAM-072 e o KAM-096 correm ao lado, e quem fundir em segundo remede.

**E o KAM-210 traz outro do mesmo tipo.** O `packages/core-ts/src/offboarding/metricas.ts` declara **dois** *gauges* e **um** contador — `offboarding_fases{fase,estado}`, `offboarding_fases_paradas{fase}` e `offboarding_execucoes_total{fase,desfecho}` —, com domínios fechados (sete e seis, sete, três e três) e sem *tenant*. Os dois *gauges* recalculam-se a cada volta do ciclo do off-boarding a partir da `platform.offboarding_run`, e cobrem as **sete** fases, também as três do lado dos dados; o contador conta as chamadas do ciclo às três fases deste lado. O processo de lote do onboarding serve-os na 3014, e a regra do `kamba-offboarding.yml` cita o `offboarding_fases_paradas`, que entra no catálogo com os outros dois. As contagens passam a **31 módulos, 158 nomes** e **160** declaradas (eram 30, 155 e 157); as «restantes» do §2.2 não se movem, porque são servidas. **A ponta onde isto foi medido:** o ramo do KAM-210 sobre a `publico/main` em `94502bc6`; o KAM-203, o KAM-204, o KAM-205 e o KAM-211 correm ao lado, e quem fundir em segundo remede.

**E o KAM-200 traz um módulo que nasce servido, alcançável e citado por regra, no mesmo PR.** O `packages/core-ts/src/trust/metricas.ts` declara **três** contadores — `ts_sinais_total{tipo}`, `ts_sancoes_total{passo,origem}` e `ts_varreduras_total{varredura,desfecho}` —, com domínios fechados (nove, quatro e dois, quatro e dois — **dez** e **seis** desde o KAM-208, que acrescenta o `comprador_noutra_loja_do_dono` e as varreduras `pseudonimos` e `compradores_do_dono`; e **sete** desde o KAM-209, com a varredura `precos`, que traz também um *gauge*, `ts_ofertas_nao_avaliadas{motivo}`, com dois no `motivo`; o `tipo` passa a **onze** no KAM-504, com o `mudanca_de_conta_confirmada`) e sem *tenant*, sinal nem caso. Contam o que é **novo**, no `ServicoDeTrust` (e o `mudanca_de_conta` e o `mudanca_de_conta_confirmada`, que nascem num *trigger*, na varredura que os põe num caso); as varreduras contam depois do `COMMIT`, e o consumidor dentro da transacção do `consumir`, pelo que um efeito desfeito e repetido conta duas vezes — o limite está escrito no módulo. O processo de lote do onboarding serve-os na 3014, ao lado das quatro da fila de revisão, e as duas regras do `kamba-trust.yml` citam o `ts_sancoes_total`, que entra no catálogo com o `ts_sinais_total`. As contagens passam a **30 módulos, 155 nomes** e **157** declaradas (eram 29, 152 e 154); as «restantes» do §2.2 não se movem, porque são servidas. **A ponta onde isto foi medido:** o ramo do KAM-200 sobre a `publico/main` em `234e4739`; o KAM-098, o KAM-118, o KAM-190 e o KAM-195 correm ao lado, e quem fundir em segundo remede.

**E o KAM-203 traz outro módulo servido, alcançável e citado por regra no mesmo PR, no mesmo processo.** O `packages/core-ts/src/confianca/metricas.ts` declara **dois** contadores — `confianca_recalculos_total{origem,desfecho}` e `confianca_mudancas_total{motivo}` —, com domínios fechados (quatro e três, e os seis motivos de `trust_level.motivo`) e sem *tenant*. Contam depois do `COMMIT` da transacção de cada tenant, pelo que uma mudança desfeita não conta. O processo de lote do onboarding serve-os na 3014, ao lado dos de T&S, e a regra `confianca_recalculo_com_falhas` do `kamba-trust.yml` cita o primeiro; os dois entram no catálogo. Módulo próprio, e não dois nomes no `trust/metricas.ts`, porque a fonte é o recálculo da confiança, que o T&S não conhece. As contagens passam a **32 módulos, 160 nomes** e **162** declaradas (eram 31, 158 e 160, depois do KAM-210); as «restantes» do §2.2 não se movem, porque são servidas. **A ponta onde isto foi medido:** o ramo do KAM-203 com a `publico/main` integrada em `61900afe`, o último do lote 11 a fundir.

**E o KAM-219 traz um módulo que não é de domínio: é do `tenant_guard`.** O `packages/core-ts/src/tenant_guard/metricas.ts` declara **um** contador sem etiquetas — `tenant_guard_tecto_recusado_total` —, que conta as recusas da base (`42501`) sobre `platform.trust_level` vistas no `catch` do `comTenant` e do `comBatch`, uma vez por erro. A base recusa antes de qualquer *trigger*, e o compose não recolhe o registo do PostgreSQL: quem vê a recusa é quem recebeu o erro. Por isso o contador é do processo e é servido por **três**, todos os que usam os *helpers* com uma rota `/metrics` — o `onboarding-lote` (3014), o `com` (3002) e o `worker-canal-entrada` (3013) —, e a regra `confianca_tecto_escrita_recusada` do `kamba-trust.yml` cita-o. **O limite, dito no módulo e no bloco do KAM-219:** uma ligação directa, um processo Python, uma transacção aberta à mão (o `consumir` dos eventos, entre outras) ou uma consulta solta num *pool* não chegam aqui. As contagens passam a **33 módulos, 161 nomes** e **163** declaradas (eram 32, 160 e 162); as «restantes» do §2.2 não se movem, porque é servido. **A ponta onde isto foi medido:** o ramo do KAM-219 sobre a `publico/main` em `f0a31b54`; o KAM-123, o KAM-207 e o KAM-217 correm ao lado, e quem fundir em segundo remede.

**E o KAM-225 traz o par dele, lido do outro lado.** O `libs/py-core/src/kamba_core/registo_pg/metricas.py` declara **dois** nomes sem etiquetas — o contador `registo_pg_tecto_recusado_total` e o *gauge* `registo_pg_idade_do_registo_segundos` —, o primeiro a mesma recusa `42501` sobre `platform.trust_level`, mas **lida do registo do PostgreSQL** e não do erro que um processo recebeu: o servidor escreve-a em `jsonlog` num volume próprio, e um recolector nosso (`python -m kamba_core.registo_pg`, serviço `registo-pg` na rede `ops`, decisão do fundador de 2026-11-21) lê três campos de cada linha e conta a de um papel que não é o `kamba_batch`. Vê o que o do KAM-219 não via — a ligação directa, o processo Python, a consulta solta — e não diz que processo foi; por isso os dois coexistem, e a regra `confianca_tecto_recusado_no_registo` do `kamba-trust.yml` cita este. O *gauge* é a idade do `jsonlog` mais novo, e a regra `registo_pg_registo_parado` dispara acima de duas horas: é o que impede o recolector de ficar cego em silêncio com ficheiros velhos no volume. Nasce servido e alcançável (`job` `registo_pg`, porta 8225). As contagens passam a **34 módulos, 163 nomes** e **165** declaradas (eram 33, 161 e 163); as «restantes» do §2.2 não se movem, porque os dois são servidos. **A ponta onde isto foi medido:** o ramo do KAM-225 integrado com a `publico/main` em `95826f19`; o lote 17 e o lote 18 correm ao lado, e quem fundir em segundo remede.

**E o KAM-251 dá *job* ao consumidor `dono`, que já servia `/metrics`.** O `onboarding-provisionamento` (3015) serve a `tenant_guard_tecto_recusado_total`, que passa a ser servida por **quatro** processos e não por três, e as quatro `evt_*` do módulo de eventos; corria em `prod` desde o KAM-241 sem *job* (`onboarding_provisionamento`, `../infra/compose/prometheus/prometheus.yml`). Nenhum nome novo: as cinco séries já eram alcançáveis por outros *jobs*, pelo que as contagens deste parágrafo e do §2.2 não se movem.

### 2.2 Declaradas, servidas, alcançáveis — três números e não um

| | Antes | Depois |
|---|---|---|
| Declaradas em código | 115 | 115 |
| Servidas por **algum** processo que o repositório define | 23 | 67 |
| Alcançáveis numa pilha de `docker compose` | **7** | **51** |

A diferença entre as duas últimas linhas são os processos `publicador`, `consumidor`, `entrada` e `agr_shim` do `worker-canal`: servem 16 métricas entre si, existem como *scripts* no `package.json` e **não aparecem em nenhum `Dockerfile` nem compose**. Em compose, antes deste ticket, só `gwy:3010` (5) e `com:3002` (2) eram raspáveis.

Este ticket acrescentou o AGR, com **44**.

As restantes 64 não estão por esquecimento. Os **onze** módulos `outbound`, `metering`, `hnd`, `qualidade`, `coexistencia`, `avisos`, `consentimento`, `modos`, `onboarding`, `provisioning` e `sms` do `packages/core-ts` **não são importados por nenhum serviço** — medido com `grep -rn "core-ts/outbound" services`, que dá zero. São biblioteca à espera de quem as ligue, e expô-las publicava zeros permanentes. (Eram dez e 48 à data do KAM-080; o `sms` entrou com o KAM-116 e trouxe sete nomes, o `reminders` do COM com o KAM-048 e trouxe três, e o `kamba_core.backup` com o KAM-079 e trouxe quatro. Os dois últimos **não** são de `core-ts`: o primeiro vive dentro de um serviço que não o expõe, e o segundo em `libs/py-core`, à espera de um processo que lhe leia os valores de fora — ver §2.1. O `painel` do `onboarding-web` entrou com o KAM-099 e trouxe dois, importados pelas rotas que contam e sem rota que os servisse; **saiu destas restantes com o KAM-190**, que deu ao `onboarding-web` o `GET /metrics` (porta 3003, `job` `onboarding_web` no Prometheus). A `capacidade` do KAM-095 trouxe cinco, do mesmo tipo: importada pelo `onboarding-web`, sem rota que a sirva — ver §2.1. O `kamba_core.kpis` do KAM-117 trouxe três, do tipo do `backup`: os valores saem de um *job* de lote sem `/metrics` — ver §2.1. A `revisao` do KAM-089 trouxe quatro, e era do mesmo tipo do `sms` até o KAM-198 lhe dar processo: o processo de lote do onboarding (`onboarding-lote` no compose, porta 3014) serve as quatro em `/metrics`, recalculadas a cada volta do ciclo da fila, e o Prometheus raspa-o.)

### 2.3 A regra das etiquetas, e porque é que o `tenant_id` não serve

O `OBS-I` de `seguranca/ameacas_stride.md` — que vive no repositório privado — **recusa identificadores, não dimensões pequenas**. A frase é do dicionário §3.16, na linha da `channel_quality{rating}`: uma etiqueta de três valores fechados passa onde uma de *tenant* não passava.

O critério 3 do KAM-080 escreve «`tenant_id` permitido como etiqueta». O dicionário, nas emendas **1.21** (para a `meta_cost_usd_total{tenant}` do KAM-015) e **1.25** (para as métricas do KAM-023), já decidiu o contrário, **duas vezes**, e com a saída escrita: *«o por-*tenant* e o por-canal saem de consulta»*.

Onde as duas discordam prevalece o dicionário, que é fonte de nível 4 contra o nível 8 de um bloco de ticket. O `obs_lint` encaixa as duas leituras sem contradizer nenhuma:

1. o **nome** `tenant_id` passa — é o que o critério 3 escreve à letra;
2. um nome permitido por nome tem de declarar **lista fechada de valores**, nunca só um tecto;
3. todo o valor de domínio casa `^[a-z][a-z0-9_]{1,62}$` — e **um UUID não casa**, porque tem hífenes e começa muitas vezes por dígito.

A regra 2 nasceu de um furo medido: sem ela, `tenant_id` com `cardinalidade_maxima: 64` passava **sem que nenhum valor fosse olhado**, e 64 UUIDs cabem num tecto de 64. É a 2 que faz a 3 correr, e é a 3 que torna a 1 honesta.

**O por-tenant, então, de onde sai?** De SQL. O `SQL_CUSTO_DO_TENANT` do `packages/core-ts/src/outbound/consultas.ts` soma micro-dólares por tenant e período. Hoje **não** agrupa por categoria, o que o critério 7 pede: fica em §8.

---

## 3. Alertas

As **8** regras estão em [`../infra/compose/prometheus/regras/kamba.yml`](../infra/compose/prometheus/regras/kamba.yml), validadas por `make obs-promtool`.

A aritmética, porque é fácil de errar e eu errei-a: as 8 regras cobrem **4 das 12 linhas** do §9.2 (a fila dá duas regras, uma por serviço); **8 linhas** do §9.2 ficam por escrever; e **3** das regras não são do §9.2.

| Alerta | Sev. | §9.2 | Runbook | Nota |
|---|---|---|---|---|
| `ingress_parado` | P1 | linha 1 | RB-K01 | A metade de «0 mensagens > 10 min». A outra é a linha seguinte |
| `entrada_publica_em_baixo` | P1 | linha 1 | RB-K01 | «Sonda falha 2×», de minuto a minuto e a qualquer hora (KAM-522). **Corre no mesmo servidor:** não vê a falha dele nem a da rede dele |
| `sonda_da_entrada_ausente` | P2 | **não** | RB-K01 | A sonda não tem alvo (KAM-522) |
| `alertas_sms_a_falhar`, `alertas_sms_tecto_atingido`, `alertas_sms_parado` | P2 | **não** | `alertas-por-sms.md` | O caminho do SMS (KAM-527). Só se vêem no Alertmanager |
| `alvo_em_baixo` | P1 | **não** | RB-K01 | `up == 0`, com leituras de menos de 60 s (KAM-463). Acrescentada: é o que apanha **uma** réplica morta de duas |
| `fila_de_entrada_a_crescer` | P2 | linha 2 | RB-K03 | Mede **profundidade**, não a idade do mais antigo |
| `fila_do_agente_a_crescer` | P2 | linha 2 | RB-K03 | Idem, do lado do AGR |
| `latencia_de_resposta_alta` | P2 | linha 3 | RB-K03 | **Último** valor com guarda de trânsito, não um p95 |
| `llm_sem_budget` | P3 | linha 10 | RB-K03 | Dispara quando a **conversa pára**, aos 95% do tecto (KAM-626); aos 80% do tecto mensal dispara o `orcamento_do_modelo_perto` (KAM-571) |
| `guarda_do_perigo_sem_resposta` | P2 | **não** (KAM-626) | RB-K03 | Três numa hora, *proposta*. Conta as lojas juntas, sem dizer qual: lê-se na `dat.llm_call_log` |
| `degradacao_acima_do_limiar` | P2 | **não** (KAM-037) | `degradacao-do-agr.md` | Fiel |
| `disjuntor_do_llm_aberto` | P2 | **não** (KAM-037) | `degradacao-do-agr.md` | Fiel |
| `tool_com_dados_de_outro`, `resposta_com_fuga_travada` | P2 | **não** (KAM-600) | RB-K10 | Uma tentativa **travada**. Contam desde a primeira amostra, porque o contador nasce a 1. Os limiares são *proposta* |

**Três das que vêm do §9.2 medem um predicado mais fraco** do que ele escreve, e está dito na anotação `limite` de cada uma. Não se marca uma caixa com prova que não é a pedida, e uma regra que diga «p95» sobre um *gauge* do último valor seria exactamente isso — o AGR não tem histogramas, por decisão do ADR-018 escrita no próprio `metricas.py`.

As **oito que faltavam** à data do KAM-080 estão em `regras_por_escrever` do catálogo, cada uma com o que falta e o credor: callbacks, WAL, restauro mensal, *quality rating*, *free tier*, `account_update`, segredo a expirar e memória. O *quality rating* e o `account_update` têm regra desde o KAM-441. Não se escreveram como YAML inerte de propósito: **um alerta que nunca dispara parece cobertura**, e é pior do que a sua ausência porque ninguém volta a olhar.

### 3.1 As duas classes de defeito que estas regras aprenderam a evitar

Nenhuma das duas é visível pelo `promtool check rules`, e nenhuma é visível pelo `obs_lint`. **Só se vêem a correr as regras** — e é por isso que existe o `testes/kamba_test.yml`, com 17 casos.

| Classe | O que mordeu | Remédio |
|---|---|---|
| **Série ausente não é série a zero** | O `ingress_parado` com `increase(...) == 0`: um `increase()` sobre uma série que desapareceu devolve **nada**, e uma expressão sem resultado não dispara. A regra ficava calada precisamente quando o ingress parava | `absent()` |
| **Série que nasce a 1 não é série que subiu** | Os três `increase(...) > 0` do AGR: o `exposicao()` não emite séries a zero, pelo que o contador **nasce já a 1** e o Prometheus não atribui subida à primeira amostra. Os alertas exigiam **duas** ocorrências para avisar da primeira | `or (c > 0 unless c offset <janela>)` |

E uma terceira, que não é de PromQL mas de leitura: o `for: 10m` por cima de um `increase[10m]` **soma-se** à janela, e o `ingress_parado` levava 20 min a disparar contra os ≤ 11 min que o critério 5 pede. A janela já é a duração.

### 3.2 O décimo-segundo alerta não tem runbook, e isso é um conflito do canon

O §9.2 escreve «Escalar» na linha da memória, e não um `RB-K`. Mas o mesmo §9.2 diz **«alerta sem runbook é removido»**, e o critério 4 deste ticket exige `runbook_url` em todas. As três afirmações não cabem juntas.

Não se resolveu aqui: criar um `RB-K11` excede os dez *stubs* que o ticket manda criar, e apontar um alerta de capacidade para um dos dez seria mandar quem atende para uma página que não fala de capacidade. **Fica medido**, no catálogo e nesta linha, para quem governa o §9.2 decidir.

### 3.3 Cada alerta aponta para um runbook que fala dele

Parece óbvio e não era: a primeira versão tinha **cinco dos seis** alertas a apontar para o RB-K03, e dois deles — os do AGR — para uma página que não os menciona. Pior, o RB-K03 nomeava `fila_idade`, `latencia_p95` e `orcamento_llm`, **três nomes que não existiam em regra nenhuma**.

Um `runbook_url` que resolve para um ficheiro existente cumpre a regra do §9.2 **na forma**; que o ficheiro fale do alerta é o que a cumpre **no efeito**. O `obs_lint` só pode verificar a primeira — a segunda verifica-se lendo, e foi assim que se corrigiu. Os dois do AGR apontam agora para `runbooks/degradacao-do-agr.md`, que os reivindica por escrito.

---

## 4. Canal de alertas e escalamento

### 4.1 Os P1 saem por SMS em `staging`, e em `prod` estão desligados

Nos dois ambientes, o `primario-p1` do Alertmanager chama o `alertas-sms`, que manda um SMS ao fundador pela Kassala: canal escolhido por ele a 2026-12-27 (KAM-527). Quando sai, quando se cala e o que fica por cobrir está em [`runbooks/alertas-por-sms.md`](runbooks/alertas-por-sms.md). O `primario-p2` e o `registo-p3` não têm notificador: vêem-se só no Alertmanager.

**Em `prod` o envio está desligado** (KAM-592), e a saída para a Kassala fechada.

> **Dito sem rodeios:** até o fundador o mandar ligar, em `prod` as regras avaliam, os alertas ficam visíveis no Alertmanager, e **nenhum ser humano é notificado**.

O que falta antes de ligar está em [`../infra/k3s/prod/lista.yaml`](../infra/k3s/prod/lista.yaml).

### 4.2 O escalamento inicial

Do `docs/tecnica/09` §16, e **é procedimento humano**:

```text
primário  →  secundário (15 min)  →  arquitecto
```

- rotação semanal entre **≥ 3** pessoas; cobertura **07:00–23:00 WAT** (horário de comércio);
- fora dele, **só P1** chama o primário, e a degradação graciosa (§12) protege os dados;
- passagem de turno escrita; *post-mortem* sem culpa em ≤ 5 dias; revisão trimestral de acessos.

**O Alertmanager não implementa isto, e vale dizer porquê:** ele reenvia ao mesmo `receiver` em `repeat_interval` e **não sabe** que o primeiro humano não respondeu. Quem saberia é um sistema de *paging* com confirmação de recepção, que não existe aqui. O que a configuração dá é `repeat_interval: 15m` nos P1, para que o alerta volte enquanto ninguém o silencia.

O horário comercial entra em **UTC** na regra `ingress_parado`: 07:00–23:00 WAT = **06:00–22:00 UTC**, e o `hour()` do Prometheus é em UTC. Sem a conversão, o alerta disparava todas as noites — e um alerta que dispara todas as noites ensina a equipa a ignorá-lo. Há um caso de teste só para isto.

---

## 5. O que não se pode medir aqui, e não se finge

| Critério | O que pede | Porque não fecha |
|---|---|---|
| 1 (canário) | o telefone e o texto-canário **não ficam em Loki** | **Não há Loki.** O canário de PII existe e corre — é o X-11 do gate 6, sobre a saída dos dois *loggers*, com 1 030 *fixtures* — mas mede o **emissor**, não o destino. Medir o emissor não é medir o Loki |
| 4 (injecção) | cada regra **dispara numa injecção de falha em *staging*** | **Não há *staging* a correr.** O que se mediu, e é mais do que antes: as 8 regras passam `promtool check rules`, cada uma cita uma métrica que um processo serve (`obs_lint`), e **17 casos de `promtool test rules`** confrontam o que cada regra faz com o que devia fazer — incluindo os quatro casos em que ela não disparava. **Não é injecção em *staging***: é o motor de regras com séries sintéticas, sem pilha, sem GWY a morrer de verdade e sem Alertmanager a receber |
| 5 (sonda) | mensagem de teste a cada 5 min **ao número de teste de produção**; P1 em ≤ 11 min ao parar o GWY | **Não há produção nem número de teste de produção**, e a sonda tem de correr **fora do *host***. Não se escreveu uma sonda contra `localhost`: isso não é uma sonda externa, é um teste a chamar-se sonda. **O que se mediu da metade que não depende dela:** o `ingress_parado` dispara em **8 min** quando o GWY morre e em **11 min** quando fica vivo sem trânsito, os dois com caso de teste. A versão anterior levava 15 e 20. **KAM-522:** há uma sonda pela entrada pública, com o nome e o certificado verdadeiros, mas sai do mesmo servidor. Não fecha este critério |
| 6 (consumo) | consumo da pilha de monitorização **medido** (alvo ≤ 1,5 GB) | Mediu-se o que existe: Prometheus **1 024 MiB** e Alertmanager **256 MiB** de tecto declarado = **1 280 MiB**, dentro do alvo. **Não é a medição que o critério pede** — aquela é consumo em execução da pilha completa, e a pilha completa inclui Grafana (512 MiB) e Loki (256 MiB), que não correm. Com eles o tecto declarado dá **2 048 MiB**, acima do alvo |

---

## 6. O Grafana e o Loki são AGPL-3.0

Esta é a decisão que o KAM-076 devolveu a este ticket, e que este ticket devolve a quem pode tomá-la.

O [`../ci/licenses.yaml`](../ci/licenses.yaml) nega o prefixo `AGPL`, e a lista `negadas` não é «não permitida»: é **proibida**, e só passa com *waiver* que cite um ADR. A evidência do KAM-076 (`evidencia/KAM-076.md`) escreveu-o na própria linha do manifesto: *«**AGPL-3.0**, que `ci/licenses.yaml` nega por prefixo: entrar exige fechar a licença com um ADR, e isso não é deste ticket»*.

**Também não é deste.** Alterar `ci/licenses.yaml` ou escrever um *waiver* é mexer no critério de um portão que bloqueia, o que é regra de bloqueio e decisão do fundador.

O que se entregou em vez disso é a parte que **é nossa** e não depende de correr o programa:

- os painéis em JSON do esquema do Grafana, versionados em [`../ops/paineis/`](../ops/paineis/) — **quatro deste ticket**, e o do orçamento de erro acrescentado pelo KAM-082;
- o [`../ops/paineis/provisionamento.yaml`](../ops/paineis/provisionamento.yaml), que os monta quando houver Grafana;
- a verificação: o `obs_lint` lê os painéis como terceira superfície — **incluindo o `templating` e as `annotations`, que vivem fora de `panels`, e as subpastas, que o *file provider* do Grafana lê recursivamente**.

**O registo do PostgreSQL recolhe-se desde o KAM-225, e isso não é o Loki.** Para ver a recusa `42501` sobre `platform.trust_level` que não passa pelo `tenant_guard`, o servidor escreve `jsonlog` num volume próprio, com 24 h de retenção, e um recolector **nosso** — `registo-pg`, `python -m kamba_core.registo_pg` — lê-o só de leitura, na rede `ops`, e serve **um contador** e a idade do registo. Não envia linhas a lado nenhum, não guarda texto e lê três campos (`user`, `state_code`, `message`); o servidor deixa de escrever o texto das consultas recusadas (`log_min_error_statement=panic`). Foi a opção A que o fundador escolheu a 2026-11-21, contra um recolector de terceiros (Vector, Fluent Bit ou mtail) e contra uma função `SECURITY DEFINER` a ler o registo de dentro da base. O envio de registos para um destino com pesquisa continua a ser a decisão deste parágrafo.

**Substitutos permissivos existem e não se escolheram.** Para registo, e não como recomendação: o Vector é MPL-2.0 (que a *allowlist* já permite) e o Alloy é Apache-2.0, ambos no lugar do agente de recolha; a Perses é Apache-2.0 no lugar dos painéis. Trocar um componente que o **título do ticket nomeia** é decisão de desenho e de canon, não de quem o executa — fica medido, não tomado.

---

## 7. A verificação por máquina, e porque é que não está num portão

`tools/obs_lint` tem dois comandos e **três superfícies**:

```bash
make obs-lint       # cardinalidade + runbooks + canário
make obs-promtool   # promtool check rules E test rules, da imagem fixada
```

| Regra | O que recusa |
|---|---|
| `etiqueta_proibida` | `contact_id`, telefone, BSUID, `wamid`, `contact_hmac`, … (16 nomes, com razão escrita cada) — num selector, numa cláusula `by`/`on`, **ou criada** por `label_replace`/`label_join` |
| `etiqueta_sem_dominio` | uma etiqueta sem lista fechada nem tecto; e um nome permitido por nome (`tenant_id`) que traga **só** tecto |
| `dominio_grande` | mais de 64 valores |
| `etiqueta_fora_da_gramatica` | um nome que não casa `^[a-z][a-z0-9_]{1,62}$`, declarado **ou criado** |
| `valor_fora_da_gramatica` | um **valor** que não casa — é aqui que o UUID cai |
| `alerta_sem_runbook` | um alerta sem `runbook_url` |
| `runbook_inexistente` | um `runbook_url` que não resolve para ficheiro no disco |
| `severidade_invalida` | `severity` fora de P1/P2/P3 |
| `metrica_fora_do_catalogo` | uma regra **ou painel** que cita métrica fora do catálogo, **incluindo escondida num `{__name__="…"}`** |
| `metrica_sem_produtor` | uma regra ou painel que cita métrica com `exposta_por: []` — a promessa que o catálogo fazia e o *lint* não cumpria |

O canário tem **16 negativas e 2 positivas**; cada negativa tem de morder **exactamente** a sua regra, as dez obrigatórias vêm do código (e não das *fixtures*, para que uma pasta vazia não dê «tudo verde») e exigem-se ≥ 2 positivas, para que um *lint* que recuse tudo não passe. **94 testes**, 91% de cobertura.

Cinco das dezasseis negativas existem porque a revisão adversarial mediu o furo correspondente: um escape que um portão podia ter apanhado vira portão, e nesta casa a forma de um portão se provar é a *fixture* negativa.

> **Não está ligado a nenhum `ci-*`, e isso é deliberado.**
>
> O critério 3 escreve «o CI falha». Este ticket entrega o *lint* e a medição de que ele morde, e **pára aí**: ligar uma verificação que trava fusões é alteração de **regra de bloqueio**, e isso é decisão do fundador.
>
> Vale pelos dois caminhos, e o segundo é o que parece inofensivo: um *job* novo no `ci.yaml` acrescenta um **contexto exigido** ao *ruleset* da `main` (e teria de entrar no `esperados=13` escrito à mão); e uma linha dentro do `ci-2` — o caminho que o `log-lint` e o `money-lint` usaram — não cria contexto novo mas muda o **critério** de um portão que já bloqueia. É a mesma fronteira, por outra porta.
>
> Para ligar, quando essa decisão existir, é **uma linha** no alvo `ci-2` do `Makefile`, ao lado do `@$(MAKE) log-lint`:
>
> ```make
> 	@$(MAKE) obs-lint
> ```

### 7.1 O que o `obs_lint` não cobre

Prova que o **catálogo, as regras e os painéis** respeitam a política. **Não** prova:

- **que o código não declara uma etiqueta que o catálogo não conhece** — para isso teria de ler TypeScript, e um varredor de TypeScript cego às cadeias é um defeito medido nesta casa (KAM-066). Quem fecha esse lado são as bibliotecas de métricas, que já recusam por gramática **em execução**;
- **semântica temporal** — se uma regra dispara quando deve. Isso é o `promtool test rules`, e a razão de ele existir é que três alertas passaram este *lint* e o `check rules` sem nunca poderem disparar;
- **que o runbook fala do alerta** — só que o ficheiro existe. Ver §3.3.

Há uma verificação que lê o **texto servido** em vez do código: `services/agr/tests/test_healthz.py::TestMetricas::test_depois_de_contar_o_corpo_traz_o_formato_sem_identificadores`. Ela olha para os **nomes** de etiqueta e para a **forma dos valores** (UUID, `+244…`, `9########`, 32 hex, `wamid.…`); a primeira metade, sozinha, era prova tautológica — os nomes de eixo do AGR vêm de dois literais e não podem variar.

---

## 8. Divergências e dívidas que este ticket deixa nomeadas

1. **O `exposicao()` do AGR não emite séries a zero.** Faz `if not series: continue`, pelo que um processo acabado de arrancar serve um corpo **vazio** e **um contador nasce já a 1**. Contraria a regra que os módulos TypeScript escrevem, e teve consequência real: três alertas não disparavam na primeira ocorrência (§3.1). **Não se corrigiu** — o comportamento está preso por três testes de outro ticket (`test_metricas.py::test_a_exposicao_vazia_e_vazia` exige exactamente `""`), é decisão do módulo (KAM-025/KAM-037) e invertê-la é mexer no critério de outro ticket. O remédio ficou do lado das regras, com o `unless`. **Se alguém fizer o AGR emitir zeros, o `unless` passa a ser redundante e pode sair** — e há um caso de teste de controlo que mostra isso.
2. **O `SQL_CUSTO_DO_TENANT` não agrupa por categoria.** O critério 7 pede o `pricing` «exposto como métrica agregada por tenant e categoria». A persistência **já existe** — `platform.outbound_messages.pricing jsonb`, com `billable`, `pricing_model`, `type` e `category`, desde a revisão `0010` — e **nenhuma migração é necessária**. O que falta é (a) o `statuses[]` do webhook levar o `pricing` até ao `Saida.ingerir`, que hoje não acontece porque o `EventoDeEntrada` não tem campo para ele e o braço `outbound` do encaminhador é um esqueleto, e (b) um `GROUP BY` por categoria. O primeiro é do ticket que ligar o estágio de saída.
3. **Não há métrica por código de erro da Meta.** O critério 2 nomeia `130429` e `131049`. O que existe é `outbound_rate_limited_total{origem="meta"}`, que conta um `130429` repetido pelo *backoff* e não cobre o `131049`. Uma métrica `{codigo}` com domínio fechado nos três códigos do `E1` seria admissível pelo `OBS-I`.
4. **Em *staging*, todo o alerta sai com `ambiente: prod`.** O `external_labels` está no `prometheus.yml`, que **os dois composes montam sem *override***. A linha é anterior a este ticket, mas é este ticket que faz *staging* **produzir** alertas — antes o Prometheus só se raspava a si próprio e não tinha `rule_files`. Duas consequências: o `inhibit_rules` do Alertmanager fecha com `equal: [ambiente]` e tudo em *staging* casa com tudo de «prod»; e a prova que o critério 5 pede é literalmente «ao parar o GWY em *staging*», cujo alerta diria `ambiente="prod"`. **Não se corrigiu aqui** porque as duas saídas são do mesmo nível: ou um segundo ficheiro de configuração quase idêntico (duplicação de ~100 linhas por uma etiqueta), ou templating no compose — e nenhuma é obviamente certa. Credor: o ticket que puser *staging* a correr.
5. **A amostragem semanal de logs em `prod` continua sem agendamento.** O `tools/log_policy/amostra.py` existe e está testado, e o `docs/logs.md` diz que a origem seria o Loki — que não existe.

---

## 9. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Novembro 2026 | Documento criado pelo **KAM-080**. Catálogo de métricas com o instrumento que o conta, **8** regras de alerta (4 das 12 linhas do §9.2) com **17 casos de `promtool test rules`**, dez *stubs* RB-K01–RB-K10, Alertmanager por severidade sem notificador, quatro painéis como código, e o `obs_lint` com dez regras em três superfícies e 16 negativas de canário. Mede e devolve: o canário em Loki, a injecção em *staging*, a sonda de produção, o consumo da pilha completa e a licença AGPL-3.0 do Grafana e do Loki. **A revisão adversarial encontrou 19 achados; os quatro mais graves eram alertas que não podiam disparar e cinco furos do *lint*, e estão corrigidos com caso de teste cada.** | Equipa KAMBÁ |
| 1.1 | Novembro 2026 | **KAM-116**: as contagens do §2.1 e do §2.2 passam a dizer o que o `tools/obs_lint/contar_metricas.py` mede hoje — **20 módulos, 120 nomes** (eram 19 e 113) e **122** declaradas pela reconciliação `+2` do `services/com` (eram 115) —, e os módulos não importados por nenhum serviço passam de **dez** para **onze** com o `sms`, com as restantes a subir de 48 para 55. O `sms/metricas.ts` traz **sete** nomes e **zero** servidas: é o segundo exemplo, depois do `provisioning` do KAM-091, da tese do §2.1 — o problema não é faltarem métricas, é faltarem serviços que as importem, e quem vai ligar esta porta é o KAM-086. Quem obrigou à emenda foi o inventário fechado de módulos do `obs_lint`, que é exactamente o que ele existe para fazer. | Equipa KAMBÁ |
| 1.2 | Novembro 2026 | **KAM-082**: propagação do que deixou de ser verdade neste documento. Os painéis passam de quatro a **cinco** (o do orçamento de erro), a tabela do §1 ganha a linha das **regras de SLO** (`kamba-slo.yml` e `kamba-manutencao.yml`), e o «Não cobre» deixa de dizer que os SLOs não existem — existem, em [`../ops/slo.md`](../ops/slo.md), que é a fonte sobre eles e não este documento. As contagens do §3 e do §5 **não se tocaram**: dizem «as 8 regras do `kamba.yml`» e continuam exactas. | Equipa KAMBÁ |
| 1.3 | Novembro 2026 | **KAM-048**: as contagens do §1 e do §2.1 passam a **21 módulos, 123 nomes** contados e **125** declaradas (eram 20, 120 e 122), e a aritmética das «restantes» do §2.2 de 55 para **58**. O módulo novo é o `services/com/src/servicos/reminders/metricas.ts`, e o §2.1 ganha o terceiro exemplo da mesma propagação que o `provisioning` e o `sms` pagaram. **Os números levam ao lado a ponta onde foram medidos** (`765ea18`), porque há um PR aberto ao lado (KAM-055) que acrescenta outro módulo ao mesmo inventário: quem fundir em segundo remede. E não levam ordinal — a primeira versão desta emenda chamava ao módulo «o primeiro» dentro de um serviço, que é uma afirmação sobre a ordem de fusão e não sobre o código. | Equipa KAMBÁ |
| 1.4 | Novembro 2026 | **KAM-055**, e é uma emenda de **propagação** como a 1.1: o inventário fechado de módulos de métricas do `tools/obs_lint` ficou vermelho com o `services/com/src/payments/metricas.ts`, e a mensagem do próprio *gate* manda levar os números novos a esta prosa. Medido: `contar_metricas` passa de **20 módulos, 120 nomes** para **21 módulos, 121 nomes**, e a reconciliação `+2` do `services/com` dá **123** declaradas, eram 122. **E é o degrau seguinte da tese do §2.1, e não mais um exemplo dela:** ao contrário do `provisioning` do KAM-091 e do `sms` do KAM-116, esta métrica **é** importada e servida — o consumidor de pagamentos expõe-na no seu `/metrics` —, e o que lhe falta é ser **alcançável**, porque o `scrape_config` do `com` aponta para a 3002 e aquele processo serve na 3013. As alcançáveis ficam nas mesmas, pelo que as três linhas do §2.2 não se movem ao mesmo tempo nem pela mesma razão. Os números da medição do KAM-080 no §2.2 ficam como estavam, pela razão da 1.1. **A ponta onde isto foi medido:** este ramo com a `publico/main` integrada em `74ddc23`. O número diz-se sempre com a base ao lado, porque outro ramo em revisão acrescenta um módulo ao mesmo inventário — quem fundir em segundo remede, e sem a base escrita o mesmo número é verdadeiro e falso conforme o dia. | Equipa KAMBÁ |
| 1.5 | Novembro 2026 | **KAM-079**: as contagens do §1 e do §2.1 passam a **23 módulos, 128 nomes** contados e **130** declaradas (eram 22, 124 e 126), e a aritmética das «restantes» do §2.2 de 58 para **62**. O módulo novo é o `libs/py-core/src/kamba_core/backup/metricas.py`, com quatro nomes, e o §2.1 ganha uma falta de **espécie** nova e não mais um exemplo da mesma: os lembretes do KAM-048 faltam na **exposição**, o pagamento do KAM-055 falta na **recolha**, e este falta **na fonte** — não há pgBackRest a correr, porque não há `repo1`, porque a **D1/KAM-105** não decidiu. Das três faltas, é a única que não se fecha com um `scrape_config` nem com um `import`. A série «idade do WAL» do `catalogo.yaml` sai de `inexistente` para `declarada_nao_exposta`, e as duas entradas de `regras_por_escrever` que nomeavam o KAM-079 passam a dizer o que **hoje** falta: não a métrica, mas um processo que a sirva. **A ponta onde isto foi medido:** este ramo com a `publico/main` integrada em `90c00c71`, e os números medidos **depois** da integração — o KAM-055 fundiu entretanto e trouxe outro módulo ao mesmo inventário, pelo que os números desta emenda são os da árvore com ele dentro. | Equipa KAMBÁ |
| 1.6 | Novembro 2026 | **KAM-060: a métrica `fraud_signals_total{regra}` entra no catálogo, e o §2.1 ganha o caso que anda no sentido contrário.** É a primeira série desta árvore a nascer com **eixo**, e o §2.1 escreve porque é admissível: domínio fechado de oito valores contra o `OBS-I`, que recusa identificadores e não dimensões pequenas. E é a primeira a entrar **sem** módulo de métricas novo — 23 módulos nas duas pontas, 128 → 129 nomes, medido na árvore da integração, com a `publico/main` em `77a579bd` dentro —, com a razão do custo escrita: o inventário de módulos é um conjunto nomeado e um módulo novo custava-o mais duas superfícies de prosa. | Equipa KAMBÁ |
| 1.7 | Novembro 2026 | **KAM-033**: as contagens do §1 e do §2.1 passam a **23 módulos, 131 nomes** contados e **133** declaradas (eram 129 e 131 no §1). As duas métricas novas — `agr_guard_in_total{veredicto}` e `agr_guard_out_total{veredicto}` — entram no `services/agr/src/kamba_agr/metricas.py`, que **já** era módulo do inventário, pelo que o conjunto do `obs_lint` não muda; e são **servidas** pela `/metrics` do AGR, como as outras dele, pelo que as «restantes» do §2.2 não se movem. O §2.1 tinha ficado em 128 e 130 desde o KAM-060, que levou o §1 a 129 e 131 e não chegou ao bloco de saída: corrige-se aqui, medido. **A ponta onde isto foi medido:** o ramo do KAM-033 sobre a `publico/main` em `619e9826`; há quatro PRs ao lado no mesmo dia, e quem fundir em segundo remede. | Equipa KAMBÁ |
| 1.8 | Novembro 2026 | **KAM-083**: propagação. A linha «Runbooks» do §1 dizia *stubs* à espera do KAM-083; passa a apontar o índice dos runbooks escritos, e o «Não cobre» deixa de os dar por inexistentes | KAM-083 |
| 1.9 | Novembro 2026 | **KAM-099**: propagação do inventário fechado de módulos de métricas. O `services/onboarding-web/src/painel/metricas.ts` traz **dois** nomes — `painel_pedidos_total{rota}` e `painel_erros_total{rota,motivo}`, os dois com domínios fechados e sem tenant —, e as contagens do §1 e do §2.1 passam a **24 módulos, 133 nomes** contados e **135** declaradas (eram 23, 131 e 133); as «restantes» do §2.2 passam de 62 a **64**. O módulo **é importado** pelas rotas do painel, que contam por ele, e **não é servido**: o `onboarding-web` não tem rota `/metrics`, e abri-la era uma superfície HTTP nova com o seu caso no *gate* 6. **A ponta onde isto foi medido:** o ramo do KAM-099 sobre a `publico/main` em `b55d2a84`; há quatro PRs ao lado no mesmo lote, e quem fundir em segundo remede. | Equipa KAMBÁ |
| 1.10 | Novembro 2026 | **KAM-193**: propagação do inventário fechado de módulos de métricas. O `libs/py-core/src/kamba_core/idx/metricas.py` traz **três** nomes — `idx_query_ms{ramo,modo}`, `idx_results_total` e `idx_mode{modo}` —, e as contagens do §1 e do §2.1 passam a **25 módulos, 136 nomes** contados e **138** declaradas (eram 24, 133 e 135). São **servidas** pela `/metrics` do AGR, pelo que as «restantes» do §2.2 ficam em 64; as alcançáveis do §1 continuam a ser a medição do KAM-080 e não se remedem aqui. **A ponta onde isto foi medido:** o ramo do KAM-193 sobre a `publico/main` em `f7e32c84`; quem fundir em segundo remede. | Equipa KAMBÁ |
| 1.11 | Novembro 2026 | **KAM-089**: propagação do inventário fechado de módulos de métricas. O `packages/core-ts/src/revisao/metricas.ts` traz **quatro** nomes — `review_first_decision_p90_segundos`, `review_casos{tipo,estado}`, `review_decisoes{tipo,decisao}` e `review_falsos_aprovados_ratio`, com domínios fechados e sem tenant nem caso —, e as contagens do §1 e do §2.1 passam a **26 módulos, 140 nomes** contados e **142** declaradas (eram 25, 136 e 138); as «restantes» do §2.2 passam de 64 a **68**, e os módulos do `core-ts` que nenhum serviço importa de onze a **doze**. **A ponta onde isto foi medido:** o ramo do KAM-089 com a `publico/main` integrada em `ac3f9527`, que já traz o módulo do KAM-193; as «restantes» não lhe mexem, porque o do KAM-193 é servido. | Equipa KAMBÁ |
| 1.12 | Novembro 2026 | **KAM-063**: dois nomes no módulo `libs/py-core/src/kamba_core/idx/metricas.py` — `embedding_latency_ms{uso}` e `embedding_fallback_total{motivo}`, do DoD dos embeddings —, sem módulo novo. As contagens do §1 e do §2.1 passam a **26 módulos, 142 nomes** contados e **144** declaradas (eram 26, 140 e 142); as «restantes» do §2.2 não se movem, porque o AGR serve o registo. **A ponta onde isto foi medido:** o ramo do KAM-063 sobre a `publico/main` em `a6bb0ae0`. | Equipa KAMBÁ |
| 1.13 | Novembro 2026 | **KAM-194**: propagação do inventário fechado de módulos de métricas. O `packages/core-ts/src/eventos/metricas_ponte.ts` traz **um** nome — `evt_ponte_total{outcome}`, com `outcome` em {`entregue`, `repetir`, `recusado`} e sem `consumer` nem tenant —, e o `libs/py-core/src/kamba_core/idx/metricas.py` ganha o `idx_reindexed_total`, sem etiquetas; as contagens do §1 e do §2.1 passam a **27 módulos, 144 nomes** contados e **146** declaradas (eram 26, 142 e 144, depois do KAM-063). Os dois são **servidos e raspados** no mesmo PR — `job` `ponte` (3194) e `job` `idx` (8061) —, pelo que as «restantes» do §2.2 ficam em 68. **A ponta onde isto foi medido:** o ramo do KAM-194 com a `publico/main` integrada em `aff72d29`, que já traz o KAM-063, o KAM-049, o KAM-197 e o KAM-196 (nenhum dos três últimos acrescenta métricas); quem fundir em segundo remede. | Equipa KAMBÁ |
| 1.14 | Novembro 2026 | **KAM-198**: as quatro métricas da fila de revisão (`review_first_decision_p90_segundos`, `review_casos{tipo,estado}`, `review_decisoes{tipo,decisao}`, `review_falsos_aprovados_ratio`) passam a **servidas**, pelo processo de lote do onboarding, e o `prometheus.yml` ganha o alvo `onboarding_lote`. As «restantes» do §2.2 passam de 68 a **64**, e os módulos do `core-ts` que nenhum serviço importa de doze a **onze**. Nenhum módulo de métricas novo: o inventário do `obs_lint` não muda. | Equipa KAMBÁ |
| 1.15 | Novembro 2026 | **KAM-095**, propagação do inventário de módulos: o `packages/core-ts/src/capacidade/metricas.ts` traz **cinco** nomes, importados pelo `onboarding-web` e não servidos, e as contagens do §1 e do §2.1 passam a **28 módulos, 149 nomes** e **151** declaradas (eram 27, 144 e 146). A linha da reconciliação do §2.1, que dizia «142 para 144» desde o KAM-063, passa a dizer o que se mede. **A ponta onde isto foi medido:** o ramo do KAM-095 com a `publico/main` integrada em `ec22756c` (o KAM-097, o KAM-056, o KAM-124 e o KAM-092 já fundidos, sem nenhuma métrica a mais). | Equipa KAMBÁ |
| 1.16 | Novembro 2026 | **KAM-117**, propagação do inventário de módulos: o `libs/py-core/src/kamba_core/kpis/metricas.py` traz **três** *gauges* declarados e não servidos (os valores saem do *job* de lote `churn-daily`), e as contagens do §1 e do §2.1 passam a **29 módulos, 152 nomes** e **154** declaradas (eram 28, 149 e 151). **A ponta onde isto foi medido:** o ramo do KAM-117 sobre a `publico/main` em `0c393555`. | Equipa KAMBÁ |
| 1.17 | Novembro 2026 | **KAM-190**: o `onboarding-web` passa a servir `GET /metrics` com as duas séries do painel do dono (`painel_pedidos_total{rota}`, `painel_erros_total{rota,motivo}`), e o `prometheus.yml` ganha o `job` `onboarding_web` na 3003. Os **nomes não mudam**, pelo que as contagens do inventário de módulos do §1 e do §2.1 ficam; os domínios crescem (`rota` de sete para **dez**, `motivo` de seis para **sete**, dicionário §3.76) e continuam fechados e sem tenant. O §2.2 diz que o `painel` saiu das restantes; o número delas **não** se refaz aqui, porque a linha já não somava as entradas do KAM-095 e do KAM-117, e refazê-la de cabeça era trocar um número desactualizado por outro não medido. | Equipa KAMBÁ |
| 1.18 | Novembro 2026 | **KAM-200**, propagação do inventário de módulos: o `packages/core-ts/src/trust/metricas.ts` traz **três** contadores de Trust & Safety, servidos pelo processo de lote do onboarding e citados pelas duas regras do `kamba-trust.yml`. O §1 e o §2.1 passam a **30 módulos, 155 nomes** e **157** declaradas (eram 29, 152 e 154), medidos sobre a `234e4739`; as «restantes» do §2.2 não mudam. | Equipa KAMBÁ |
| 1.19 | Novembro 2026 | **KAM-210**, propagação do inventário de módulos: o `packages/core-ts/src/offboarding/metricas.ts` traz **dois** *gauges* e **um** contador do off-boarding, servidos pelo processo de lote do onboarding e citados pela regra do `kamba-offboarding.yml`. O §1 e o §2.1 passam a **31 módulos, 158 nomes** e **160** declaradas (eram 30, 155 e 157), medidos sobre a `94502bc6`; as «restantes» do §2.2 não mudam. | Equipa KAMBÁ |
| 1.20 | Novembro 2026 | **KAM-203**, propagação do inventário de módulos: o `packages/core-ts/src/confianca/metricas.ts` traz **dois** contadores do recálculo da confiança, servidos pelo processo de lote do onboarding e citados pela regra `confianca_recalculo_com_falhas`. §1, §2.1 (a saída e a reconciliação) e o parágrafo do §2.1: **32 módulos, 160 nomes, 162 declaradas**, medido no ramo do KAM-203 com a `publico/main` integrada em `61900afe` (o KAM-210 já fundido, com a 1.19). | Equipa KAMBÁ |
| 1.21 | Novembro 2026 | **KAM-219**, propagação do inventário de módulos: o `packages/core-ts/src/tenant_guard/metricas.ts` traz **um** contador sem etiquetas, `tenant_guard_tecto_recusado_total` (a recusa `42501` da base sobre `platform.trust_level`, vista no `comTenant`/`comBatch`), servido pelo `onboarding-lote`, pelo `com` e pelo `worker-canal-entrada`, e citado pela regra `confianca_tecto_escrita_recusada`. §1, §2.1 (a saída e a reconciliação) e o parágrafo do §2.1: **33 módulos, 161 nomes, 163 declaradas**, medido no ramo do KAM-219 sobre a `publico/main` em `f0a31b54`. | Equipa KAMBÁ |
| 1.22 | Novembro 2026 | **KAM-225**, propagação do inventário de módulos: o `libs/py-core/src/kamba_core/registo_pg/metricas.py` traz **dois** nomes sem etiquetas — o contador `registo_pg_tecto_recusado_total` (a recusa `42501` sobre `platform.trust_level` lida do registo do PostgreSQL pelo recolector `registo-pg`) e o *gauge* `registo_pg_idade_do_registo_segundos` —, citados pelas regras `confianca_tecto_recusado_no_registo` e `registo_pg_registo_parado`. O §1 e o §2.1 passam a **34 módulos, 163 nomes** e **165** declaradas, com um parágrafo no §2.1 e uma nota no §6. | Equipa KAMBÁ |
| 1.23 | Novembro 2026 | **KAM-208**: o domínio do `ts_sinais_total{tipo}` passa a dez, com o `comprador_noutra_loja_do_dono`, e o do `ts_varreduras_total{varredura}` a seis, com o `pseudonimos` e o `compradores_do_dono`. Nenhum módulo nem nome novo: as contagens do inventário não se movem. Escrita como 1.22 e renumerada na integração, depois do KAM-225. | Equipa KAMBÁ |
| 1.24 | Novembro 2026 | **KAM-251**: o consumidor `dono` raspado (`job` `onboarding_provisionamento`), e a `tenant_guard_tecto_recusado_total` servida por quatro processos. Nenhuma contagem muda. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.25 | Dezembro 2026 | KAM-335: o `esperados` do agregador passa a **12**, com o gate 5 ligado por decisão do fundador de 2026-12-10. Só a contagem citada muda | Equipa KAMBÁ |
| 1.26 | Dezembro 2026 | KAM-418: o `esperados` do agregador passa a **13**, com o *gate* 4 partido em dois *jobs* (as partes e o que as junta). | Equipa KAMBÁ (redigido por agente) |
| 1.27 | Dezembro 2026 | **KAM-449**: o anfitrião do HND, o `pay` e o `com-pagamentos` passam a ser raspados, e as linhas «Exposição» e «Recolha» do §1 deixam de copiar listas, que diziam três. As contagens do §2 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.28 | Dezembro 2026 | **KAM-465**: a fila de mortos passa a dar alerta, com quatro regras; a linha da DLQ de pagamentos do §9.2 fica coberta. As contagens do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.29 | Dezembro 2026 | **KAM-463**: o `alvo_em_baixo` só conta leituras com menos de 60 s, para um Pod já substituído não dar um P1 falso. | Equipa KAMBÁ (redigido por agente) |
| 1.30 | Dezembro 2026 | **KAM-463**: o `pay` serve três contadores do que falha a receber um pagamento, com três regras; a linha dos *callbacks* do §9.2 fica coberta. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.31 | Dezembro 2026 | **KAM-433**: o `onboarding-lote` serve a `manual_retido_age_seconds`, a idade do pagamento retido mais antigo, com duas regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.32 | Dezembro 2026 | **KAM-488**: o anfitrião do HND serve a `hnd_mensagem_perdida_total`, as mensagens ao cliente que não saem mais, com uma regra. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.33 | Dezembro 2026 | **KAM-483**, propagação do inventário de módulos: o `packages/core-ts/src/avisos/sms.ts` traz **um** contador, `owner_sms_total{desfecho}`, servido pelo `onboarding-lote`. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.34 | Dezembro 2026 | **KAM-494**: o `worker-canal-consumidor` serve a `db_connections_used` e a `db_connections_max`, com uma regra. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.35 | Dezembro 2026 | **KAM-495**: o `onboarding-lote` serve a `manual_confirmacoes_suspensas_age_seconds`, a idade da suspensão de confirmações mais antiga por levantar, com duas regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.36 | Dezembro 2026 | **KAM-499**: o `onboarding-lote` serve a `screening_por_ler_age_seconds`, a `screening_gasto_usd` e a `screening_ilegiveis`, com quatro regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.37 | Dezembro 2026 | **KAM-504**: o domínio do `ts_sinais_total{tipo}` passa a onze, com o `mudanca_de_conta_confirmada`. Nenhum módulo nem nome novo. | Equipa KAMBÁ (redigido por agente) |
| 1.38 | Dezembro 2026 | **KAM-522**: a entrada pública passa a ser sondada, com duas regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.39 | Dezembro 2026 | **KAM-527**: em `staging` os P1 saem por SMS (§4.1), com três regras P2 para esse caminho. As contagens do §2 não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.40 | Dezembro 2026 | **KAM-514**: o `onboarding-lote` serve a `cofre_sem_dono` e a `cofre_sem_dono_ligado`, com duas regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.41 | Dezembro 2026 | **KAM-447**: o anfitrião do HND serve a `hnd_por_configurar_total`, com uma regra. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.42 | Dezembro 2026 | **KAM-533**: o `onboarding-lote` serve quatro *gauges* das anomalias de pagamento, com quatro regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.43 | Dezembro 2026 | **KAM-441**: os avisos da Meta sobre o número têm três métricas e sete regras, e duas das oito linhas por escrever do §3 saem. As contagens do §2 não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.44 | Dezembro 2026 | **KAM-530**: o `onboarding-lote` serve a `saga_lojas_paradas{motivo}`, com duas regras, e os contadores da saga do KAM-091, que até aqui ninguém expunha. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.45 | Dezembro 2026 | **KAM-541**: o `onboarding-lote` serve a `guia_numero_por_confirmar_age_seconds`, com duas regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.46 | Dezembro 2026 | **KAM-547**: o `onboarding-lote` serve a `onboarding_activacao_parada_age_seconds`, com duas regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.47 | Dezembro 2026 | **KAM-550**: o `onboarding-lote` serve a `loja_template_por_aprovar_age_seconds` e a `loja_templates_parados`, com três regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.48 | Dezembro 2026 | **KAM-543**: o `onboarding-lote` serve a `guia_sincronizacao_por_pedir_age_seconds` e a `guia_sincronizacao_por_acabar_age_seconds`, com três regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.49 | Dezembro 2026 | **KAM-548**: o `onboarding-lote` serve a `guia_numero_por_registar_age_seconds`, com duas regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.50 | Dezembro 2026 | **KAM-544**: o `onboarding-lote` serve a `guia_pagamento_por_fechar_age_seconds`, com duas regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.51 | Dezembro 2026 | **KAM-564**: o `onboarding-lote` serve a `atendimento_purga_lojas_em_falta` e a `atendimento_purga_ligada`, com duas regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.52 | Dezembro 2026 | **KAM-571**: o `onboarding-lote` serve a `llm_orcamento_lojas{estado}`, com três regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.53 | Dezembro 2026 | **KAM-576**: o `onboarding-lote` serve as cinco `apagamento_*`, com quatro regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.54 | Dezembro 2026 | **KAM-582**: o `onboarding-lote` serve a `base_particao_existe{tabela,mes}` e a `base_particao_omissao_bytes{tabela}`, com duas regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.55 | Dezembro 2026 | **KAM-592**: o §4.1 diz que o `alertas-sms` corre em `prod`, com o envio desligado, e que o `primario-p1` o chama nos dois ambientes. | Equipa KAMBÁ (redigido por agente) |
| 1.56 | Dezembro 2026 | **KAM-600**: dois alertas de segurança do AGR no §3, com o RB-K10. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.57 | Dezembro 2026 | **KAM-534**: o `onboarding-lote` serve o `dunning_step_total{passo}` e os cinco `mensalidade_*`, só com a `KAMBA_MENSALIDADE` ligada, com cinco regras em ficheiro próprio. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.58 | Dezembro 2026 | **KAM-605**: a `mensalidade_declaracao_por_ver_age_seconds`, só com a `KAMBA_MENSALIDADE` ligada, com duas regras no `kamba-mensalidade.yml`. | Equipa KAMBÁ (redigido por agente) |
| 1.59 | Dezembro 2026 | **KAM-606**: o `onboarding-lote` serve a `foto_retirada_por_apagar_age_seconds`, com uma regra. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.60 | Dezembro 2026 | **KAM-537**: o `onboarding-lote` serve os três `recursos_orfaos*`, com duas regras. As contagens do §2 e do §3 são do KAM-080 e não se remediram. | Equipa KAMBÁ (redigido por agente) |
| 1.61 | Janeiro 2027 | **KAM-626**: o `llm_sem_budget` e o `orcamento_do_modelo_esgotado` disparam quando a conversa pára, aos 95% do tecto; a `agr_llm_guarda_sem_resposta_total` e a sua regra. | Equipa KAMBÁ (redigido por agente) |
