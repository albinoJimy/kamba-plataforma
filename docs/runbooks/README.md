# Runbooks operacionais — índice, modelo único e ligação aos alertas

| Campo | Valor |
|---|---|
| Ticket | **KAM-083** — Runbooks operacionais (`specs/EPIC-08_Topologia_Operacao.md`) |
| Versão | 1.71 |
| Fontes | [`../tecnica/09_Topologia_Operacao_Escala.md`](../tecnica/09_Topologia_Operacao_Escala.md) §9.2 (alertas), §12 (degradação N0–N6), §13 (os dez runbooks), §16 (*on-call*) |
| Ensaios | [`folha-de-ensaio.md`](folha-de-ensaio.md) — o roteiro de cada ensaio, a folha de tempos e o calendário do *game day* |
| Evidência | [`../evidencia/KAM-083.md`](../evidencia/KAM-083.md) |
| Estado | **Proposta.** Os dez procedimentos estão escritos; **nenhum foi ensaiado** e nenhum texto às PMEs está aprovado. Ambos são de pessoas, não deste repositório |

> **O que este índice garante e o que não garante.** Garante que cada runbook segue
> o mesmo modelo, que cada comando diz se foi corrido e contra o quê, e que a
> ligação alerta ↔ runbook está medida nos dois sentidos (§5). **Não garante que
> um runbook funciona** — isso só um ensaio por outra pessoa o diz, e o
> critério 2 do bloco exige-o antes de fechar.

---

## 1. Os runbooks

| ID | Ficheiro | Cenário | Severidade | Activado por | Nível (§12) |
|---|---|---|---|---|---|
| RB-K01 | [`RB-K01-meta-em-baixo.md`](RB-K01-meta-em-baixo.md) | A Meta não aceita envios, ou a ingestão parou | P1 | `ingress_parado`, `alvo_em_baixo`; manual | N3, N6 |
| RB-K02 | [`RB-K02-facilitador-em-baixo.md`](RB-K02-facilitador-em-baixo.md) | O facilitador de pagamentos falha ou cala-se | P1 | `avisos_de_pagamento_recusados`, `pagamento_sem_aviso`, `reconciliacao_a_falhar`; manual | N4 |
| RB-K03 | [`RB-K03-llm-em-baixo-ou-sem-budget.md`](RB-K03-llm-em-baixo-ou-sem-budget.md) | LLM lento, em baixo ou sem *budget* | P1 → P3 | `fila_de_entrada_a_crescer`, `fila_do_agente_a_crescer`, `latencia_de_resposta_alta`, `llm_sem_budget`, `orcamento_do_modelo_perto`, `orcamento_do_modelo_esgotado`, `orcamento_do_modelo_por_medir`, `guarda_do_perigo_sem_resposta`; manual | N1, N2 |
| RB-K04 | [`RB-K04-quality-rating-vermelho.md`](RB-K04-quality-rating-vermelho.md) | A Meta baixou a qualidade do número ou de um *template* | P1, P2, P3 | `qualidade_do_numero_vermelha`, `qualidade_do_numero_por_ler`, `qualidade_do_numero_amarela` (só `staging`, KAM-441); manual | — |
| RB-K05 | [`RB-K05-free-tier-esgotado.md`](RB-K05-free-tier-esgotado.md) | As 1.000 *service messages* grátis do mês aproximam-se do fim | P2, P3 | **manual** | — |
| RB-K06 | [`RB-K06-token-ou-ligacao-invalidados.md`](RB-K06-token-ou-ligacao-invalidados.md) | A Meta parou ou desligou o número (`account_update`), ou token inválido | P1, P2 | `numero_parado_pela_meta`, `numero_com_aviso_da_meta`, `aviso_da_meta_por_tratar`, `avisos_da_meta_por_medir` (só `staging`, KAM-441); manual | N3 |
| RB-K07 | [`RB-K07-rotacao-de-segredos.md`](RB-K07-rotacao-de-segredos.md) | Rotação de um segredo, planeada ou em incidente | P3 (P1 em incidente) | **manual** (calendário do inventário) | — |
| RB-K08 | [`RB-K08-base-de-dados-e-restauro.md`](RB-K08-base-de-dados-e-restauro.md) | BD indisponível ou corrompida; restauro PITR | P1, P2 | **manual** (as regras estão por escrever) | N5 |
| RB-K09 | [`RB-K09-flood-e-denial-of-wallet.md`](RB-K09-flood-e-denial-of-wallet.md) | Pico de um contacto ou IP; custo de LLM anómalo | P3 → P1 | `llm_sem_budget` (via RB-K03); manual | N2 |
| RB-K10 | [`RB-K10-incidente-de-seguranca.md`](RB-K10-incidente-de-seguranca.md) | Incidente de segurança | P1 | `tool_com_dados_de_outro`, `resposta_com_fuga_travada` (P2, uma tentativa travada); manual | — |

Fora da lista fechada do §13 há mais doze: quatro que alertas reais apontam,
[`degradacao-do-agr.md`](degradacao-do-agr.md) (KAM-037),
[`orcamento-de-erro.md`](orcamento-de-erro.md) (KAM-082),
[`trust-e-safety.md`](trust-e-safety.md) (KAM-200) e
[`offboarding.md`](offboarding.md) (KAM-210), cinco procedimentos sem
alerta, [`rotacao-de-chaves-de-llm.md`](rotacao-de-chaves-de-llm.md) (KAM-030),
[`simulacro-de-dr.md`](simulacro-de-dr.md) (KAM-085),
[`deploy-e-reversao.md`](deploy-e-reversao.md) (KAM-078),
[`compra-real-staging.md`](compra-real-staging.md) (KAM-281) e
[`../../ops/runbooks/secrets-export.md`](../../ops/runbooks/secrets-export.md)
(KAM-010), e um cujo alerta é uma linha de uma vista e não uma regra Prometheus,
[`churn.md`](churn.md) (KAM-117). O KAM-353 acrescentou um, que alertas reais apontam:
[`resposta-que-nao-chegou.md`](resposta-que-nao-chegou.md), e o KAM-429 o
[`evento-na-fila-de-mortos.md`](evento-na-fila-de-mortos.md), com alertas desde o KAM-465, o KAM-433 o
[`pagamento-retido.md`](pagamento-retido.md), o KAM-494 o [`base-sem-ligacoes.md`](base-sem-ligacoes.md), e o KAM-499 o
[`releitura-dos-conteudos.md`](releitura-dos-conteudos.md), [`nome-por-rever.md`](nome-por-rever.md), e o KAM-527 o
[`alertas-por-sms.md`](alertas-por-sms.md), e, desde o KAM-529, o
[`limitacao-por-decidir.md`](limitacao-por-decidir.md), e o KAM-514 o
[`credencial-sem-dono.md`](credencial-sem-dono.md) e, desde o KAM-447, o
[`atendimento-por-configurar.md`](atendimento-por-configurar.md). O KAM-448 acrescentou o
[`atendimento-de-uma-loja.md`](atendimento-de-uma-loja.md), um procedimento sem alerta, e o KAM-533 o
[`anomalia-de-pagamento.md`](anomalia-de-pagamento.md), e o KAM-531 o
[`registo-por-decidir.md`](registo-por-decidir.md), o KAM-530 o
[`loja-por-nascer.md`](loja-por-nascer.md), com dois, o KAM-540 o
[`caso-por-ver.md`](caso-por-ver.md), o KAM-676 o
[`limite-por-entregar.md`](limite-por-entregar.md), um procedimento sem alerta, o KAM-677 o
[`visita-a-uma-loja.md`](visita-a-uma-loja.md), também sem alerta, o KAM-541 o
[`numero-por-confirmar.md`](numero-por-confirmar.md), o KAM-537 o
[`recurso-orfao.md`](recurso-orfao.md), o KAM-547 o
[`activacao-parada.md`](activacao-parada.md), o KAM-606 o
[`fotografia-por-apagar.md`](fotografia-por-apagar.md), o KAM-550 o
[`templates-da-loja.md`](templates-da-loja.md), o KAM-546 o
[`publicar-contratos.md`](publicar-contratos.md), um procedimento sem alerta, o KAM-543 o
[`sincronizacao-da-loja.md`](sincronizacao-da-loja.md), o KAM-548 o
[`numero-por-registar.md`](numero-por-registar.md), o KAM-544 o
[`cartao-da-loja-na-meta.md`](cartao-da-loja-na-meta.md), e, sem alerta, o KAM-556 o
[`dono-sem-telemovel.md`](dono-sem-telemovel.md) e o KAM-558 o
[`autorizacao-da-apd.md`](autorizacao-da-apd.md), o KAM-574 o
[`instalar-producao.md`](instalar-producao.md), também sem alerta, e o KAM-576 o
[`apagamento-de-um-cliente.md`](apagamento-de-um-cliente.md), o KAM-534 o
[`mensalidade.md`](mensalidade.md), e, sem alerta, o KAM-609 o
[`trocar-fornecedor-de-sms.md`](trocar-fornecedor-de-sms.md), e o KAM-044 o
[`encomendas-e-stock.md`](encomendas-e-stock.md), e, sem alerta, o KAM-649 o
[`convidar-uma-loja.md`](convidar-uma-loja.md) e o KAM-653 o
[`rede-privada-e-pagina-dos-gestores.md`](rede-privada-e-pagina-dos-gestores.md). **Não foram reescritos aqui:** o bloco do KAM-083 pede os dez do §13, e
estes têm dono próprio. Entram nas duas listas do §5 porque a regra do §9.2 vale
para eles também.

---

## 2. Onde vivem, e porque não é onde o bloco diz

O critério 1 do bloco escreve `ops/runbooks/RB-K01..RB-K10.md`. Os dez vivem em
**`docs/runbooks/`**, onde o KAM-080 os criou, e mudá-los de pasta não é uma
decisão de redacção:

- o `runbook_url` de cada regra de alerta aponta para
  `…/blob/main/docs/runbooks/<ficheiro>` — mudar a pasta é editar as regras de
  alerta, que são do fundador;
- o `tools/obs_lint` resolve esse URL contra `docs/runbooks/` (`RUNBOOKS` em
  `tools/obs_lint/lint.py`) e tem um ensaio que exige um ficheiro por número
  `RB-K01`…`RB-K10` nessa pasta; o `tools/backup_lint` procura o RB-K08 no mesmo
  sítio. Mudar a pasta é mudar o critério de dois *linters* de portão.

A leitura fica escrita, e a decisão devolvida a quem escreveu o critério: **ou o
critério passa a dizer `docs/runbooks/`, ou a mudança de pasta faz-se num ticket
que possa tocar nas regras e nos *linters*.** O `ops/runbooks/` continua a ter o
`secrets-export.md`, que é anterior aos dois.

---

## 3. O modelo único

Todos os dez seguem esta ordem de secções. O cabeçalho é uma tabela de campos, e
os campos são os que o critério 1 enumera.

| Campo do cabeçalho | O que leva |
|---|---|
| ID, Versão | O número do §13 e a versão do documento (igual à última linha do controlo de versões) |
| Cenário | Uma frase |
| Severidade | A do §9.2; se houver duas, a condição de cada uma |
| Alertas que o activam | O nome da regra em `infra/compose/prometheus/regras/`, ou **nenhum**, com a razão e o credor da regra que falta |
| Gatilho manual | Quem pode abrir este runbook sem alerta, e a partir de quê |
| Nível de degradação | O nível N0–N6 do §12 em que o sistema fica |
| Dono | Um **papel** do doc 09 §16, nunca uma pessoa |
| Última revisão | Data e ticket |
| Último ensaio | Data, tipo e quem — ou **nunca**, com o roteiro e o credor |

| Secção | O que leva |
|---|---|
| 0. Antes de começar | O que **hoje** não funciona e muda o procedimento. Lido primeiro, porque é o que faz um passo certo falhar |
| 1. Cenário e gatilho | A condição exacta e o que a distingue dos runbooks vizinhos |
| 2. Diagnóstico | Consultas e comandos exactos, por ordem, cada um com a marca do §4 |
| 3. Mitigação | Passos numerados. Cada passo diz quem o faz e o que se confirma antes do seguinte |
| 4. Critério de recuperação | Condições verificáveis, cada uma com o comando que a verifica |
| 5. Escalamento | Primário → secundário (15 min) → arquitecto (doc 09 §16), e quem de fora |
| 6. Comunicação | Interna; e, para K01, K02, K04, K05 e K06, o texto à PME em português de Angola, marcado **proposta por aprovar** |
| 7. Factos de terceiros | Cada facto sobre Meta, facilitador ou provedor com estado e fonte |
| Controlo de versões | Uma linha por alteração |

---

## 4. Convenções

**Cada comando leva uma marca, e só uma:**

- **`verificado`** — foi corrido, diz-se contra quê e quando (por exemplo, «contra
  o Prometheus v3.7.3 do compose, com as regras do repositório, a 2026-11-09»);
- **`não verificado`** — não foi corrido, e diz-se porquê. A razão mais comum é a
  de todo o repositório: **não há produção**, e um comando que só faz sentido
  contra o sistema real não se verifica numa máquina de desenvolvimento.

Um comando sem marca é defeito do runbook. Um comando `não verificado` não é um
comando errado — é um comando cujo erro ainda ninguém viu.

**Os comandos são para o *host* de produção, e chamam os contentores pelo nome**
(`docker exec kamba-prod-<serviço>-<n>`, `docker logs`, `docker restart`), e não por
`docker compose -f infra/compose/docker-compose.prod.yml …`. A razão é medida: o compose
tem mais de uma dezena de variáveis obrigatórias (`${VAR:?…}`, segredos incluídos) e
**interpola o ficheiro inteiro mesmo para um `ps` ou um `logs`** — sem elas, sai com
«required variable KAMBA_COMMIT_SHA is missing». Correr o diagnóstico pelo compose
obrigava a pôr segredos na *shell* de quem está de serviço. O nome dos contentores é
`<projecto>-<serviço>-<n>`, com o projecto `kamba-prod` do `name:` do compose (medido
num projecto de ensaio com duas réplicas: `-1` e `-2`); em *staging* é `kamba-staging`.
**Só recriar um serviço** (`up -d`, para ler um ambiente novo) passa pelo compose, e
então pelo lançador do [ADR-L002](../adr/ADR-L002-injeccao-de-segredos.md)
(`doppler run -- docker compose …`), que é `não verificado` porque não há conta. Em
`prod`, desde o KAM-260, o valor de um segredo entra pelo ficheiro do serviço que o
lançador carrega em cada arranque (ADR-L002 §8, *proposta*): escreve-se primeiro,
com `doppler run -- python -m compose_prod segredos --destino /run/kamba/segredos`, e
depois **reinicia-se** o serviço (`restart`, ou `up -d --force-recreate`). Um `up -d`
sozinho não o recria quando só o ficheiro mudou (isto é do *compose*; no k3s, [RB-K07](RB-K07-rotacao-de-segredos.md) §3.0).

**Segredos, pessoas e contactos.** Um segredo cita-se pelo **nome da entrada** em
[`../../ops/secrets-inventory.yaml`](../../ops/secrets-inventory.yaml), nunca pelo
valor. Uma pessoa cita-se pelo **papel** (doc 09 §16, `docs/seguranca/resposta_incidentes.md`
§3), e um contacto externo pelo **canal** (por exemplo, «*Direct Support* da Meta,
pelo Business Manager»). **O repositório é público**: números, endereços e nomes
vivem fora dele, num sítio com controlo de acesso.

**Factos de terceiros** levam o estado da escala do conjunto (**CONFIRMADO**,
**INDÍCIO**, **NÃO VERIFICADO**) e a fonte, herdados da fonte e não promovidos.

---

## 5. Alertas ↔ runbooks: as duas listas

A regra do doc 09 §9.2 é «alerta sem runbook é removido». Medida nos dois
sentidos a 2026-11-09 sobre as regras de `infra/compose/prometheus/regras/`
(`kamba.yml`, `kamba-slo.yml`, `kamba-manutencao.yml`) e as entradas
`regras_por_escrever` de [`../../ops/metricas/catalogo.yaml`](../../ops/metricas/catalogo.yaml).
O comando e a saída estão em [`../evidencia/KAM-083.md`](../evidencia/KAM-083.md) §3. O
KAM-200 acrescentou o `kamba-trust.yml`, com as duas regras de Trust & Safety, a
2026-11-17, o KAM-210 o `kamba-offboarding.yml`, com a da fase parada do
off-boarding, o KAM-203 a do recálculo da confiança no `kamba-trust.yml`, e o
KAM-219 a da recusa da base sobre o tecto, no mesmo ficheiro, e o KAM-225 a
da mesma recusa lida do registo do PostgreSQL e a do registo parado, ainda no
mesmo; o KAM-353 as três do que não chega ao cliente no `kamba.yml`, com o
[`resposta-que-nao-chegou.md`](resposta-que-nao-chegou.md); o KAM-465 as quatro da fila de mortos e o KAM-463 as três
de receber um pagamento, no mesmo ficheiro, o KAM-433 as duas de um pagamento retido
e o KAM-495 as duas das confirmações suspensas. O
`obs_lint` verifica o `runbook_url` de todas.

**Nenhum alerta foi removido nem alterado aqui.** Mudar o que dispara, ou para
onde aponta, é do fundador; o que se entrega é a medição.

### 5.1 As regras que existem, e para onde apontam

| Regra | Sev. | Aponta para | O runbook fala dela? | Nota |
|---|---|---|---|---|
| `ingress_parado` | P1 | RB-K01 | sim | O §9.2 dá-lhe o destino «RB-K01/K08»; a regra aponta só o RB-K01, e o caminho do *webhook* não toca na base |
| `alvo_em_baixo` | P1 | RB-K01 | sim, **e encaminha** | `up == 0`, com leituras de menos de 60 s, dispara por **qualquer** alvo — o AGR e o COM incluídos —, e só o do `gwy` é ingestão. O RB-K01 §1 encaminha os outros. **E não dispara por um contentor parado** (ver §5.2) |
| `fila_de_entrada_a_crescer` | P2 | RB-K03 | sim, **e encaminha** | A fila de entrada a crescer é, hoje em `prod`, quase sempre falta de consumidor (o `entrada.ts` não arranca, `../identidade.md` §8 linha 2) e não o LLM |
| `fila_do_agente_a_crescer` | P2 | RB-K03 | sim | — |
| `latencia_de_resposta_alta` | P2 | RB-K03 | sim | — |
| `llm_sem_budget` | P3 | RB-K03 | sim | O RB-K09 é o destino quando o consumo não se explica; está no **comentário** da regra, não na anotação |
| `degradacao_acima_do_limiar` | P2 | `degradacao-do-agr.md` | sim | — |
| `disjuntor_do_llm_aberto` | P2 | `degradacao-do-agr.md` | sim | — |
| `orcamento_de_erro_burn_rapido` | P2 | `orcamento-de-erro.md` | sim | — |
| `orcamento_de_erro_burn_lento` | P3 | `orcamento-de-erro.md` | sim | — |
| `ts_suspensao_decidida` | P3 | `trust-e-safety.md` | sim | KAM-200. Não é do §9.2 |
| `ts_escada_automatica_acima_do_ritmo` | P2 | `trust-e-safety.md` | sim | KAM-200. Não é do §9.2; o ritmo é *proposta* |
| `offboarding_fase_parada` | P2 | `offboarding.md` | sim | KAM-210. Não é do §9.2; a folga e o `for` são *proposta* |
| `confianca_recalculo_com_falhas` | P2 | `trust-e-safety.md` | sim | KAM-203. Não é do §9.2; a janela é *proposta* |
| `confianca_tecto_escrita_recusada` | P2 | `trust-e-safety.md` | sim | KAM-219. Não é do §9.2; a severidade e a janela são *proposta*, e só vê o que passa pelo `tenant_guard` |
| `confianca_tecto_recusado_no_registo` | P2 | `trust-e-safety.md` | sim | KAM-225. Não é do §9.2; a severidade e a janela são *proposta*, e lê o registo do PostgreSQL pelo `registo-pg` |
| `registo_pg_registo_parado` | P2 | `trust-e-safety.md` | sim | KAM-225. Não é do §9.2; as duas horas são *proposta*. O recolector deixou de ver o registo |
| `resposta_com_janela_fechada` | P3 | `resposta-que-nao-chegou.md` | sim | KAM-353. Não é do §9.2; a severidade e a janela são *proposta* |
| `envio_desistido_pela_graph` | P2 | `resposta-que-nao-chegou.md` | sim | KAM-353, e só os clientes desde o KAM-622. Não é do §9.2; a severidade e a janela são *proposta* |
| `resposta_suprimida_sem_turno` | P2 | `resposta-que-nao-chegou.md` | sim | KAM-353. Não é do §9.2; o contador deve ficar a zero |
| `mensagem_ao_cliente_perdida` | P2 | `resposta-que-nao-chegou.md` | sim | KAM-488. Não é do §9.2; a severidade e a janela são *proposta* |
| `pagamento_na_fila_de_mortos` | P1 | `evento-na-fila-de-mortos.md` | sim | KAM-465. É a linha «DLQ de `payment.*`» do §9.2, que lhe dá o RB-K02; esse é o do facilitador em baixo e não trata a entrada |
| `resposta_na_fila_de_mortos` | P2 | `evento-na-fila-de-mortos.md` | sim | KAM-465. Não é do §9.2; a severidade e as 24 h são *proposta* |
| `resposta_por_tratar_na_fila_de_mortos` | P2 | `evento-na-fila-de-mortos.md` | sim | KAM-006. A mesma resposta depois das 24 h, até alguém fechar a entrada |
| `evento_na_fila_de_mortos` | P2 | `evento-na-fila-de-mortos.md` | sim | KAM-465. A hora é a do KAM-006 |
| `fila_de_mortos_por_ler` | P2 | `evento-na-fila-de-mortos.md` | sim | KAM-465. Não é do §9.2; os 900 s e os 10 min são *proposta* |
| `avisos_de_pagamento_recusados` | P1 | RB-K02 | sim | KAM-463. A linha *Callbacks* do §9.2, primeira metade |
| `pagamento_sem_aviso` | P1 | RB-K02 | sim | KAM-463. A segunda metade; a margem de 5 min é *proposta* |
| `reconciliacao_a_falhar` | P2 | RB-K02 | sim | KAM-463. Não é do §9.2; a severidade e o limiar são *proposta* |
| `pagamento_retido_por_decidir` | P2 | `pagamento-retido.md` | sim | KAM-433. Não é do §9.2; a severidade e as 4 h são *proposta* |
| `pagamentos_retidos_por_ler` | P2 | `pagamento-retido.md` | sim | KAM-433. Não é do §9.2; os 15 min são *proposta*. Falta a série, ou o `onboarding-lote` está em baixo |
| `confirmacoes_suspensas_por_decidir` | P2 | `pagamento-retido.md` | sim | KAM-495. Não é do §9.2; a severidade e o dia são *proposta* |
| `confirmacoes_suspensas_por_ler` | P2 | `pagamento-retido.md` | sim | KAM-495. Não é do §9.2; os 15 min são *proposta* |
| `base_quase_sem_ligacoes` | P2 | `base-sem-ligacoes.md` | sim | KAM-494. Não é do §9.2; os 80 % e os cinco minutos são *proposta* |
| `conteudos_por_ler` | P2 | `releitura-dos-conteudos.md` | sim | KAM-499. Não é do §9.2; as 12 h e a meia hora são *proposta* |
| `nomes_por_rever_parados` | P2 | `nome-por-rever.md` | sim | KAM-503. Não é do §9.2; a hora, os 80 % do prazo e o quarto de hora são *proposta* |
| `nomes_por_rever_por_medir` | P2 | `nome-por-rever.md` | sim | KAM-503. Não é do §9.2; os 15 min são *proposta* |
| `atendimento_por_configurar` | P2 | `atendimento-por-configurar.md` | sim | KAM-447. Não é do §9.2; a severidade e os 15 min são *proposta* |
| `pagamento_anomalia_grave` | P1 | `anomalia-de-pagamento.md` | sim | KAM-533. A linha «sinal de anomalia de pagamento com severidade ≥ 3» do §9.2; apaga-se quando uma pessoa a marca como vista |
| `pagamento_anomalia_por_ver` | P2 | `anomalia-de-pagamento.md` | sim | KAM-533. Não é do §9.2; o dia é *proposta* |
| `pagamentos_por_verificar` | P1 | `anomalia-de-pagamento.md` | sim | KAM-533. Não é do §9.2; as 30 h, as 6 h e a severidade são *proposta* |
| `pagamentos_por_medir` | P2 | `anomalia-de-pagamento.md` | sim | KAM-533. Não é do §9.2; os 15 min são *proposta* |
| `limitacoes_por_decidir_paradas` | P2 | `limitacao-por-decidir.md` | sim | KAM-529. Não é do §9.2; a hora, os 80 % do prazo e o quarto de hora são *proposta* |
| `conta_mudou_sem_prova` | P1 | `caso-por-ver.md` | sim | KAM-661. Não é do §9.2; toca logo, pela regra do fundador de 2027-01-01 (ligar já, suspender ao fim de 1 hora) |
| `conta_mudada_ha_uma_hora` | P1 | `caso-por-ver.md` | sim | KAM-664. Não é do §9.2; a outra metade da mesma regra: passou 1 hora, e é altura de suspender. Só avisa |
| `casos_por_ver_parados` | P2 | `caso-por-ver.md` | sim | KAM-540. Não é do §9.2; a hora, os 80 % do prazo e o quarto de hora são *proposta* |
| `cofre_sem_dono_por_tratar` | P3 | `credencial-sem-dono.md` | sim | KAM-514. Não é do §9.2; a severidade e as 24 h são *proposta* |
| `cofre_sem_dono_por_medir` | P3 | `credencial-sem-dono.md` | sim | KAM-514. Não é do §9.2; as 13 h são *proposta* |
| `recurso_sem_loja` | P3 | `recurso-orfao.md` | sim | KAM-537. Não é do §9.2; a severidade e o dia de margem são *proposta* |
| `recursos_sem_loja_por_medir` | P3 | `recurso-orfao.md` | sim | KAM-537. Não é do §9.2; as 26 h e a hora e meia são *proposta* |
| `mes_seguinte_da_base_por_criar` | P3 | `meses-da-base-por-criar.md` | sim | KAM-582. Não é do §9.2; a severidade, os 10 dias e as horas são *proposta* |
| `particoes_por_medir` | P3 | `meses-da-base-por-criar.md` | sim | KAM-582. Não é do §9.2; os 15 min são *proposta* |
| `mensalidade_parada` | P2 | `mensalidade.md` | sim | KAM-534. Não é do §9.2; a meia hora é *proposta*. Só toca com a mensalidade ligada, como as outras da mensalidade |
| `mensalidade_paragem_a_espera` | P2 | `mensalidade.md` | sim | KAM-534. Não é do §9.2; as 12 h são *proposta* |
| `mensalidade_aviso_por_entregar` | P3 | `mensalidade.md` | sim | KAM-534. Não é do §9.2; o dia é *proposta* |
| `mensalidade_declaracao_por_ver` | P3 | `mensalidade.md` | sim | KAM-605. Não é do §9.2; os dois dias são *proposta* |
| `mensalidade_declaracao_esquecida` | P2 | `mensalidade.md` | sim | KAM-605. Não é do §9.2; os cinco dias são *proposta* |
| `mensalidade_sem_preco` | P2 | `mensalidade.md` | sim | KAM-534. Não é do §9.2; a hora é *proposta* |
| `mensalidade_muitas_paragens` | P2 | `mensalidade.md` | sim | KAM-534. Não é do §9.2; as cinco são a *proposta* do KAM-058 |
| `conversas_do_chatwoot_fora_do_prazo` | P3 | `conversas-fora-do-prazo.md` | sim | KAM-564. Não é do §9.2; a severidade e as 13 h são *proposta* |
| `conversas_do_chatwoot_por_medir` | P3 | `conversas-fora-do-prazo.md` | sim | KAM-564. Não é do §9.2; as 13 h são *proposta* |
| `apagamento_a_falhar` | P2 | `apagamento-de-um-cliente.md` | sim | KAM-576. Não é do §9.2; a severidade e a meia hora são *proposta* |
| `apagamento_parado` | P2 | `apagamento-de-um-cliente.md` | sim | KAM-576. Não é do §9.2; a severidade e a meia hora são *proposta* |
| `apagamento_atrasado` | P2 | `apagamento-de-um-cliente.md` | sim | KAM-576. Não é do §9.2; os 20 dias são os do KAM-070 |
| `apagamentos_por_medir` | P2 | `apagamento-de-um-cliente.md` | sim | KAM-576. Não é do §9.2; os 15 min são *proposta* |
| `registo_por_decidir_parado` | P2 | `registo-por-decidir.md` | sim | KAM-531. Não é do §9.2; o dia é *proposta*, e conta horas de relógio |
| `registo_aviso_por_dar` | P2 | `registo-por-decidir.md` | sim | KAM-531. Não é do §9.2; a hora é *proposta* |
| `antivirus_assinaturas_antigas` | P2 | `registo-por-decidir.md` | sim | KAM-531. Não é do §9.2; a semana é *proposta* |
| `registos_por_medir` | P2 | `registo-por-decidir.md` | sim | KAM-531. Não é do §9.2; os 15 min são *proposta* |
| `antivirus_sem_resposta` | P2 | `registo-por-decidir.md` | sim | KAM-531. Não é do §9.2; os 15 min são *proposta* |
| `loja_aprovada_por_nascer` | P2 | `loja-por-nascer.md` | sim | KAM-530. Não é do §9.2; a severidade, a meia hora e os dez minutos são *proposta* |
| `lojas_por_nascer_por_medir` | P2 | `loja-por-nascer.md` | sim | KAM-530. Não é do §9.2; os 15 min são *proposta* |
| `encomendas_por_reconciliar` | P2 | `encomendas-e-stock.md` | sim | KAM-044. Não é do §9.2; os 5 min são do critério 7 e a severidade é *proposta* |
| `encomendas_por_reconciliar_por_medir` | P2 | `encomendas-e-stock.md` | sim | KAM-044. Não é do §9.2; os 15 min são *proposta* |
| `numero_da_loja_por_confirmar` | P2 | `numero-por-confirmar.md` | sim | KAM-541. Não é do §9.2; a hora é *proposta* |
| `numeros_das_lojas_por_medir` | P2 | `numero-por-confirmar.md` | sim | KAM-541. Não é do §9.2; os 15 min são *proposta* |
| `activacao_parada` | P2 | `activacao-parada.md` | sim | KAM-547. Não é do §9.2; a hora é *proposta* |
| `fotografia_por_apagar` | P2 | `fotografia-por-apagar.md` | sim | KAM-606. Não é do §9.2; a hora é *proposta* |
| `activacoes_por_medir` | P2 | `activacao-parada.md` | sim | KAM-547. Não é do §9.2; os 15 min são *proposta* |
| `template_da_loja_recusado` | P2 | `templates-da-loja.md` | sim | KAM-550. Não é do §9.2; a severidade é *proposta* |
| `template_da_loja_por_aprovar` | P2 | `templates-da-loja.md` | sim | KAM-550. Não é do §9.2; os dois dias são *proposta* |
| `templates_das_lojas_por_medir` | P2 | `templates-da-loja.md` | sim | KAM-550. Não é do §9.2; os 15 min são *proposta* |
| `sincronizacao_por_pedir` | P2 | `sincronizacao-da-loja.md` | sim | KAM-543. Não é do §9.2; a hora é *proposta* |
| `sincronizacao_por_acabar` | P3 | `sincronizacao-da-loja.md` | sim | KAM-543. Não é do §9.2; as 12 h são do KAM-017 |
| `sincronizacoes_por_medir` | P2 | `sincronizacao-da-loja.md` | sim | KAM-543. Não é do §9.2; os 15 min são *proposta* |
| `numero_por_registar` | P2 | `numero-por-registar.md` | sim | KAM-548. Não é do §9.2; a hora é *proposta* |
| `numeros_por_registar_por_medir` | P2 | `numero-por-registar.md` | sim | KAM-548. Não é do §9.2; os 15 min são *proposta* |
| `pagamento_da_loja_por_fechar` | P3 | `cartao-da-loja-na-meta.md` | sim | KAM-544. Não é do §9.2; os três dias são *proposta* |
| `pagamentos_das_lojas_por_medir` | P2 | `cartao-da-loja-na-meta.md` | sim | KAM-544. Não é do §9.2; os 15 min são *proposta* |
| `orcamento_do_modelo_perto` | P3 | `RB-K03-llm-em-baixo-ou-sem-budget.md` | sim | KAM-571. O §9.2 pede 80% do *budget* **diário**; o nosso tecto é mensal |
| `orcamento_do_modelo_esgotado` | P1 | `RB-K03-llm-em-baixo-ou-sem-budget.md` | sim | KAM-571. Não é do §9.2; P1 por escolha do fundador de 2026-12-28, para sair por SMS |
| `orcamento_do_modelo_por_medir` | P2 | `RB-K03-llm-em-baixo-ou-sem-budget.md` | sim | KAM-571. Não é do §9.2; os 15 min são *proposta* |
| `guarda_do_perigo_sem_resposta` | P2 | `RB-K03-llm-em-baixo-ou-sem-budget.md` | sim | KAM-626. Não é do §9.2; as três numa hora são *proposta* |
| `conteudos_por_medir` | P2 | `releitura-dos-conteudos.md` | sim | KAM-499. Não é do §9.2; os 15 min são *proposta* |
| `screening_gasto_alto` | P2 | `releitura-dos-conteudos.md` | sim | KAM-499. Não é do §9.2; os 3 USD são *proposta* |
| `conteudo_ilegivel` | P2 | `releitura-dos-conteudos.md` | sim | KAM-499. Não é do §9.2; a severidade é *proposta* |
| `alertas_sms_a_falhar` | P2 | `alertas-por-sms.md` | sim | KAM-527. Não é do §9.2; a severidade e a janela são *proposta* |
| `alertas_sms_tecto_atingido` | P2 | `alertas-por-sms.md` | sim | KAM-527. Não é do §9.2; os tectos são *proposta* |
| `alertas_sms_parado` | P2 | `alertas-por-sms.md` | sim | KAM-527. Não é do §9.2; a janela é *proposta* |

### 5.2 Lista A — alertas sem runbook

**Entre as regras escritas: nenhuma.** Todas têm `runbook_url`, e o
`tools/obs_lint` exige que o ficheiro exista.

**Entre os alertas que o §9.2 pede e não estão escritos: um.** A linha
«Memória > 80% sustentada» (P3) do §9.2 tem «Escalar» na coluna do runbook, e
não um RB-K. Não tem regra (não há *exporter* de contentores) nem runbook; o
catálogo já a regista com o credor «quem governa o §9.2». **Credor: o fundador**
— a resposta é um runbook novo fora da lista fechada do §13, ou a remoção da
linha.

**E um alerta escrito que não apanha o caso para que foi acrescentado.** O
`alvo_em_baixo` (`up == 0`) existe, diz o comentário da regra, para apanhar «**uma**
réplica morta de duas, o COM em baixo, e o AGR em baixo». Os alvos descobrem-se por
DNS (`dns_sd_configs` do `prometheus.yml`), e **um contentor parado sai do DNS do
Docker** — medido a 2026-11-09 num projecto de ensaio com duas réplicas: com uma parada,
o nome resolve só para a outra. Um alvo que não resolve **não tem série `up`**, e uma
série ausente não é uma série a 0: a regra fica calada. Só apanha um processo que
resolve e não responde. Os runbooks contam os alvos com `count by (job) (up)` (RB-K01
§2); mudar a regra — por exemplo com `absent` por `job`, ou um `count` abaixo do
esperado — é **do fundador**.

E **dois encaminhamentos que estão certos na forma e tortos no efeito**, na
tabela 5.1: o `alvo_em_baixo` e o `fila_de_entrada_a_crescer` apontam para
runbooks cujo cenário não é o seu caso mais provável. Os dois runbooks encaminham
por escrito; corrigir o `runbook_url` é editar a regra, e fica com o fundador. **E
um caso sem destino nenhum:** o `alvo_em_baixo` com `job="com"` (o COM em baixo) não
é coberto por runbook nenhum — o RB-K01 §1 diz o que fazer entretanto e regista a
falta. Credor: o fundador (um runbook novo fora do §13, ou o COM dentro de um dos dez).

### 5.3 Lista B — runbooks sem alerta

**Cinco dos dez RB-K** não têm regra nenhuma a apontar para eles — os da tabela, menos o
RB-K02 (tem três desde o KAM-463 e faltam-lhe duas), e o RB-K09 (abaixo). Cada um declara o **gatilho manual** no cabeçalho, que é o que
o critério 3 aceita como alternativa.

| Runbook | Porque não tem alerta | Regra que falta, e credor |
|---|---|---|
| RB-K02 | Tem as três do KAM-463; a da DLQ de `payment.*` (KAM-465) aponta para o `evento-na-fila-de-mortos.md` | duas: anomalia de pagamento ≥ 3 e órfão > 24 h — KAM-080 |
| RB-K05 | `meta_free_tier_used_ratio` sem serviço | *free tier* — KAM-023 |
| RB-K07 | nada publica a idade dos segredos | segredo a expirar — KAM-072 |
| RB-K08 | o pgBackRest não corre em compose nenhum (D1) | WAL e restauro mensal — KAM-079, KAM-071/KAM-078, D1/KAM-105 |
| RB-K10 | tem as duas do KAM-600, que vêem uma tentativa travada. Um incidente que ninguém travou não se detecta por limiar | nenhuma |

O **RB-K09** fica entre as duas listas: nenhuma regra aponta para ele, e o
`llm_sem_budget` nomeia-o num comentário da regra. O runbook declara os dois
caminhos (a partir do RB-K03, e manual).

E fora da lista do §13, cinco procedimentos sem alerta:
`rotacao-de-chaves-de-llm.md`, `simulacro-de-dr.md` e
`../../ops/runbooks/secrets-export.md` — são calendário, não incidente — e
`deploy-e-reversao.md` (KAM-078), que é de *release*, e
`compra-real-staging.md` (KAM-281), que é uma campanha de medição em `staging` e
não um incidente. Este último **devia** ter
alerta para a reversão que falha (o `reversao_falhou` do `tools/release`), e
não o tem: não há *pipeline* de deploy que o emita. **Não
declaram gatilho manual** no formato deste modelo (medido), porque não o seguem;
não se reescreveram aqui (§1).

### 5.4 A verificação em CI que o critério 3 pede

O sentido **alerta → runbook existente** já é verificado em CI pelo
`tools/obs_lint` (regras `alerta_sem_runbook` e `runbook_inexistente`, no
*gate* 4). O sentido **runbook → alerta ou gatilho manual** não é verificado por
máquina nenhuma: as listas acima foram medidas, não impostas. **Não se acrescentou
a regra ao `obs_lint` aqui**, porque acrescentar o que um *linter* de portão
recusa é mudar o critério do portão. Credor: **o fundador**, com a medição feita.

---

## 6. O estado do sistema que todos os runbooks herdam

Lê-se uma vez aqui, e cada runbook repete na secção 0 só o que lhe muda o
procedimento.

| Facto | Consequência para quem opera | Fonte |
|---|---|---|
| **Não há produção.** O compose de produção corre em `KAMBA_DATA_CLASS=synthetic` e não há *host* (D1/KAM-105) | Nenhum comando contra produção foi corrido | `docs/observabilidade.md`, `infra/backup/cobertura.yaml` |
| **O Alertmanager só avisa dos P1, por SMS e só em `staging`** (KAM-527). Em `prod` o envio está desligado e ninguém é avisado (KAM-592) | Um P2 ou um P3 vê-se no Alertmanager e não chega a um telemóvel: quem está de serviço tem de **ir ver**. O que o SMS não cobre está em [`alertas-por-sms.md`](alertas-por-sms.md) §3 | [`../../ops/on-call.md`](../../ops/on-call.md) §3, KAM-069 |
| **Nenhum consumidor lê a `wa-inbound` em produção** | O compose corre os quatro processos do `worker-canal` desde o KAM-187, mas o `entrada.ts` não arranca com `KAMBA_ENV=prod`: o KAM-008 recusa as chaves de identidade vindas do ambiente e não há cofre. O GWY aceita e enfileira; nada processa. Uma fila de entrada a crescer é isto antes de ser outra coisa | [`../identidade.md`](../identidade.md) §8, linha 2 (o fundador); `specs/EPIC-08` bloco KAM-187 |
| **O AGR responde 503 `saida_por_ligar` aos turnos que respondem** (a porta `grafos` está ligada desde o KAM-186; a de saída não tem Outbound) | O turno corre o grafo, não chama o LLM, e repete até `failed`. Não é o LLM | `specs/EPIC-03` bloco KAM-186; `docs/agr.md` §7-K |
| **Não há escala de *on-call*** com pessoas | «Escalar ao secundário» não tem destinatário | `ops/on-call.md`, credor o fundador |
| **Não há sonda de fora do servidor** | A do KAM-522 entra pela porta pública, mas corre no mesmo servidor: se ele ou a rede dele caírem, ninguém avisa | `docs/observabilidade.md`, D1/KAM-105 |
| **O GWY do compose não arranca tal como está escrito**: exige `KAMBA_QUEUE_URL`, `KAMBA_AMBIENTE` e os dois segredos da Meta, e nenhum compose lhos passa | Numa pilha levantada assim, o `ingress_parado` dispara e a causa é nossa | `services/gwy/src/server.ts`; [RB-K01](RB-K01-meta-em-baixo.md) §0 |

---

## 7. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Novembro 2026 | Criado pelo **KAM-083**: índice dos dez runbooks, o modelo único, as convenções de marca dos comandos, as duas listas alerta ↔ runbook medidas, e o estado do sistema que todos herdam | KAM-083 |
| 1.1 | Novembro 2026 | **KAM-186**: a linha «O AGR responde 503 a todos os turnos» passa a dizer o 503 que fica — o `saida_por_ligar` — e que a porta `grafos` está ligada. | Equipa KAMBÁ |
| 1.2 | Novembro 2026 | **KAM-187**, integrado depois deste: a linha «nenhum consumidor lê a `wa-inbound`» passa a dizer porquê — o compose corre os quatro processos, e em `prod` o `entrada.ts` não arranca | Equipa KAMBÁ |
| 1.3 | Novembro 2026 | **KAM-117**: o esboço [`churn.md`](churn.md) entra na lista dos que estão fora do §13 (passam a seis). O alerta dele é a linha aberta da `v_churn_signals`, por tenant, e não uma regra Prometheus. | Equipa KAMBÁ |
| 1.4 | Novembro 2026 | **KAM-200**: o esboço [`trust-e-safety.md`](trust-e-safety.md) entra na lista dos que estão fora do §13 (passam a sete), e as duas regras do `kamba-trust.yml` na tabela do §5.1 (passam a doze). | Equipa KAMBÁ |
| 1.5 | Novembro 2026 | **KAM-210**: o esboço [`offboarding.md`](offboarding.md) entra na lista dos que estão fora do §13 (passam a oito), e a regra do `kamba-offboarding.yml` na tabela do §5.1 (passam a treze). | Equipa KAMBÁ |
| 1.6 | Novembro 2026 | **KAM-203**: a regra `confianca_recalculo_com_falhas` entra no `kamba-trust.yml` e na tabela do §5.1 (passam a catorze, depois da do KAM-210), com o §4 do [`trust-e-safety.md`](trust-e-safety.md). Nenhum runbook novo. | Equipa KAMBÁ |
| 1.7 | Novembro 2026 | **KAM-219**: a regra `confianca_tecto_escrita_recusada` entra no `kamba-trust.yml` e na tabela do §5.1 (passam a quinze), com o §5 do [`trust-e-safety.md`](trust-e-safety.md). Nenhum runbook novo. | Equipa KAMBÁ |
| 1.8 | Novembro 2026 | **KAM-225**: as regras `confianca_tecto_recusado_no_registo` e `registo_pg_registo_parado` entram no `kamba-trust.yml` e na tabela do §5.1 (passam a dezassete), com o §6 e o §7 do [`trust-e-safety.md`](trust-e-safety.md). Nenhum runbook novo. | Equipa KAMBÁ |
| 1.9 | Novembro 2026 | **KAM-247**: sai a linha «O LiteLLM do compose não tem base de dados». Tem a `kamba_litellm` desde a decisão do fundador de 2026-11-23 (opção A1), e o RB-K03 §0, ponto 3, diz o que mudou. | Equipa KAMBÁ |
| 1.10 | Novembro 2026 | **KAM-078 (preparação do lote 24)**: entra o [`deploy-e-reversao.md`](deploy-e-reversao.md) na lista dos que ficam fora do §13 (passam a nove) e nos procedimentos sem alerta do §5 (passam a quatro), com a nota de que a reversão que falha devia ter alerta e não tem. | Equipa KAMBÁ |
| 1.11 | Novembro 2026 | **KAM-260**: recriar um serviço de `prod` para ler um segredo novo passa a escrever primeiro o ficheiro do serviço que o lançador carrega (ADR-L002 §8, *proposta*). | Equipa KAMBÁ |
| 1.12 | Dezembro 2026 | **KAM-281**: entra o [`compra-real-staging.md`](compra-real-staging.md), o guião da compra real em `staging`, na lista dos que ficam fora do §13 (passam a dez) e nos procedimentos sem alerta do §5 (passam a cinco). | Equipa KAMBÁ |
| 1.13 | Dezembro 2026 | **KAM-353**: entra o [`resposta-que-nao-chegou.md`](resposta-que-nao-chegou.md), o runbook das três regras novas do `kamba.yml` (`resposta_com_janela_fechada`, `envio_desistido_pela_graph`, `resposta_suprimida_sem_turno`), na lista dos que ficam fora do §13 (passam a onze) e na tabela do §5.1 (passam a vinte). | Equipa KAMBÁ |
| 1.14 | Dezembro 2026 | **KAM-429**: entra o [`evento-na-fila-de-mortos.md`](evento-na-fila-de-mortos.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.15 | Dezembro 2026 | **KAM-465**: as quatro regras da fila de mortos, com o [`evento-na-fila-de-mortos.md`](evento-na-fila-de-mortos.md). | Equipa KAMBÁ (redigido por agente) |
| 1.16 | Dezembro 2026 | **KAM-463**: o `alvo_em_baixo` só conta leituras com menos de 60 s, para um Pod já substituído não dar um P1 falso. | Equipa KAMBÁ (redigido por agente) |
| 1.17 | Dezembro 2026 | **KAM-463**: as três regras de receber um pagamento, com o [`RB-K02`](RB-K02-facilitador-em-baixo.md), que deixa de estar sem alerta. | Equipa KAMBÁ (redigido por agente) |
| 1.18 | Dezembro 2026 | **KAM-433**: as duas regras de um pagamento retido por um limite, com o [`pagamento-retido.md`](pagamento-retido.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.19 | Dezembro 2026 | **KAM-488**: a regra `mensagem_ao_cliente_perdida`, no [`resposta-que-nao-chegou.md`](resposta-que-nao-chegou.md). | Equipa KAMBÁ (redigido por agente) |
| 1.20 | Dezembro 2026 | **KAM-494**: a regra `base_quase_sem_ligacoes`, com o [`base-sem-ligacoes.md`](base-sem-ligacoes.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.21 | Dezembro 2026 | **KAM-495**: as duas regras das confirmações suspensas, no [`pagamento-retido.md`](pagamento-retido.md). | Equipa KAMBÁ (redigido por agente) |
| 1.22 | Dezembro 2026 | **KAM-499**: as quatro regras da releitura dos conteúdos, com o [`releitura-dos-conteudos.md`](releitura-dos-conteudos.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.23 | Dezembro 2026 | **KAM-503**: as duas regras dos nomes de produtos por rever, com o [`nome-por-rever.md`](nome-por-rever.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.24 | Dezembro 2026 | **KAM-522**: as duas regras da sonda da entrada pública, no [`RB-K01`](RB-K01-meta-em-baixo.md). | Equipa KAMBÁ (redigido por agente) |
| 1.25 | Dezembro 2026 | **KAM-527**: os três alertas do [`alertas-por-sms.md`](alertas-por-sms.md), e o §6: em `staging` os P1 saem por SMS. | Equipa KAMBÁ (redigido por agente) |
| 1.26 | Dezembro 2026 | **KAM-529**: a regra das limitações por decidir, com o [`limitacao-por-decidir.md`](limitacao-por-decidir.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.27 | Dezembro 2026 | **KAM-514**: as duas regras das credenciais sem dono, com o [`credencial-sem-dono.md`](credencial-sem-dono.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.28 | Dezembro 2026 | **KAM-447**: a regra da loja sem o atendimento configurado, com o [`atendimento-por-configurar.md`](atendimento-por-configurar.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.29 | Dezembro 2026 | **KAM-448**: o [`atendimento-de-uma-loja.md`](atendimento-de-uma-loja.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.30 | Dezembro 2026 | **KAM-533**: as quatro regras das anomalias de pagamento, com o [`anomalia-de-pagamento.md`](anomalia-de-pagamento.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.31 | Dezembro 2026 | **KAM-441**: sete regras dos avisos da Meta, três no [`RB-K04`](RB-K04-quality-rating-vermelho.md) e quatro no [`RB-K06`](RB-K06-token-ou-ligacao-invalidados.md), que saem da lista B. | Equipa KAMBÁ (redigido por agente) |
| 1.32 | Dezembro 2026 | **KAM-531**: as cinco regras dos registos das lojas novas e do antivírus, com o [`registo-por-decidir.md`](registo-por-decidir.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.33 | Dezembro 2026 | **KAM-530**: as duas regras das lojas aprovadas que não nascem, com o [`loja-por-nascer.md`](loja-por-nascer.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.34 | Dezembro 2026 | **KAM-540**: a regra dos casos por ver, com o [`caso-por-ver.md`](caso-por-ver.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.35 | Dezembro 2026 | **KAM-541**: as duas regras do número ligado a uma loja, com o [`numero-por-confirmar.md`](numero-por-confirmar.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.36 | Dezembro 2026 | **KAM-547**: as duas regras da loja que passou o teste e não se activou, com o [`activacao-parada.md`](activacao-parada.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.37 | Dezembro 2026 | **KAM-550**: as três regras das mensagens-modelo de cada loja, com o [`templates-da-loja.md`](templates-da-loja.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.38 | Dezembro 2026 | **KAM-546**: o [`publicar-contratos.md`](publicar-contratos.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.39 | Dezembro 2026 | **KAM-543**: as três regras da sincronização do WhatsApp de uma loja, com o [`sincronizacao-da-loja.md`](sincronizacao-da-loja.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.40 | Dezembro 2026 | **KAM-548**: as duas regras do número novo por registar na Meta, com o [`numero-por-registar.md`](numero-por-registar.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.41 | Dezembro 2026 | **KAM-556**: o [`dono-sem-telemovel.md`](dono-sem-telemovel.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.42 | Dezembro 2026 | **KAM-544**: as duas regras da loja a que só falta o pagamento à Meta, com o [`cartao-da-loja-na-meta.md`](cartao-da-loja-na-meta.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.43 | Dezembro 2026 | **KAM-558**: o [`autorizacao-da-apd.md`](autorizacao-da-apd.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.44 | Dezembro 2026 | **KAM-564**: as duas regras das conversas do Chatwoot fora do prazo, com o [`conversas-fora-do-prazo.md`](conversas-fora-do-prazo.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.45 | Dezembro 2026 | **KAM-571**: as três regras do tecto do modelo por loja, no `RB-K03`. | Equipa KAMBÁ (redigido por agente) |
| 1.46 | Dezembro 2026 | **KAM-571**: o `orcamento_do_modelo_esgotado` passa a P1. | Equipa KAMBÁ (redigido por agente) |
| 1.47 | Dezembro 2026 | **KAM-576**: as quatro regras do apagamento a pedido de um cliente, com o [`apagamento-de-um-cliente.md`](apagamento-de-um-cliente.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.48 | Dezembro 2026 | **KAM-574**: o [`instalar-producao.md`](instalar-producao.md), na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.49 | Dezembro 2026 | **KAM-582**: as duas regras dos meses seguintes da base, com o [`meses-da-base-por-criar.md`](meses-da-base-por-criar.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.50 | Dezembro 2026 | **KAM-592**: o §6 diz que em `prod` o envio dos alertas por SMS está desligado. | Equipa KAMBÁ (redigido por agente) |
| 1.51 | Dezembro 2026 | **KAM-600**: o RB-K10 passa a ter duas regras, que vêem uma tentativa travada. | Equipa KAMBÁ (redigido por agente) |
| 1.52 | Dezembro 2026 | **KAM-534**: as cinco regras da mensalidade das lojas, com o [`mensalidade.md`](mensalidade.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.53 | Dezembro 2026 | **KAM-605**: as duas regras do dono que diz que já transferiu, no [`mensalidade.md`](mensalidade.md). | Equipa KAMBÁ (redigido por agente) |
| 1.54 | Dezembro 2026 | **KAM-606**: a regra da fotografia que um dono tirou e continua guardada, com o [`fotografia-por-apagar.md`](fotografia-por-apagar.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.55 | Dezembro 2026 | **KAM-609**: o [`trocar-fornecedor-de-sms.md`](trocar-fornecedor-de-sms.md), em esboço e sem alerta, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.56 | Dezembro 2026 | **KAM-537**: as duas regras do que ficou sem loja, com o [`recurso-orfao.md`](recurso-orfao.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.57 | Dezembro 2026 | **KAM-044**: as duas regras das encomendas que não batem certo com o stock, com o [`encomendas-e-stock.md`](encomendas-e-stock.md), em esboço, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.58 | Dezembro 2026 | **KAM-622**: o `envio_desistido_pela_graph` deixa de contar as recusas do destino fictício da verificação de `staging`. | Equipa KAMBÁ (redigido por agente) |
| 1.59 | Janeiro 2027 | **KAM-626**: o `guarda_do_perigo_sem_resposta`, no `RB-K03`. | Equipa KAMBÁ (redigido por agente) |
| 1.60 | Janeiro 2027 | **KAM-649**: o [`convidar-uma-loja.md`](convidar-uma-loja.md), em esboço e sem alerta, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.61 | Janeiro 2027 | **KAM-650**: o [`caso-por-ver.md`](caso-por-ver.md) passa a mostrar o que mudou na conta de uma loja, o que perguntar ao dono e a resposta que aceita as mudanças juntas. | Equipa KAMBÁ (redigido por agente) |
| 1.62 | Janeiro 2027 | **KAM-661**: o alerta `conta_mudou_sem_prova`, e no [`caso-por-ver.md`](caso-por-ver.md) a regra do fundador: ligar já ao dono, e suspender ao fim de 1 hora. | Equipa KAMBÁ (redigido por agente) |
| 1.63 | Janeiro 2027 | **KAM-664**: o alerta `conta_mudada_ha_uma_hora`, e no [`caso-por-ver.md`](caso-por-ver.md) a hora conta-se da mudança da conta. | Equipa KAMBÁ (redigido por agente) |
| 1.64 | Janeiro 2027 | **KAM-653**: o [`rede-privada-e-pagina-dos-gestores.md`](rede-privada-e-pagina-dos-gestores.md), em esboço e sem alerta, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.65 | Janeiro 2027 | **KAM-654**: o [`RB-K10`](RB-K10-incidente-de-seguranca.md) §2 confere as decisões assinadas na página dos gestores, e o [`caso-por-ver.md`](caso-por-ver.md) diz que os casos também se respondem lá. | Equipa KAMBÁ (redigido por agente) |
| 1.66 | Janeiro 2027 | **KAM-655**: o [`pagamento-retido.md`](pagamento-retido.md) §3 diz que também se liberta e retoma na página dos gestores, e que as aprovações dos dois lados se somam. | Equipa KAMBÁ (redigido por agente) |
| 1.67 | Janeiro 2027 | **KAM-656**: o [`registo-por-decidir.md`](registo-por-decidir.md) §1 e §5 dizem que os documentos também se abrem e decidem na página dos gestores, e o [`rede-privada-e-pagina-dos-gestores.md`](rede-privada-e-pagina-dos-gestores.md) diz como se põe uma pessoa com os dois perfis. | Equipa KAMBÁ (redigido por agente) |
| 1.68 | Janeiro 2027 | **KAM-657**: o [`mensalidade.md`](mensalidade.md) §1 e §2 dizem que as mensalidades e os custos também se lêem na página dos gestores, e que um mês se confirma lá. | Equipa KAMBÁ (redigido por agente) |
| 1.69 | Janeiro 2027 | **KAM-676**: o [`limite-por-entregar.md`](limite-por-entregar.md), em esboço e sem alerta, na lista dos que ficam fora do §13, e no [`caso-por-ver.md`](caso-por-ver.md) o cliente que diz que não recebeu. | Equipa KAMBÁ (redigido por agente) |
| 1.70 | Janeiro 2027 | **KAM-677**: o [`visita-a-uma-loja.md`](visita-a-uma-loja.md), em esboço e sem alerta, na lista dos que ficam fora do §13. | Equipa KAMBÁ (redigido por agente) |
| 1.71 | Janeiro 2027 | **KAM-688**: no [`convidar-uma-loja.md`](convidar-uma-loja.md), a lista com o número de cada dono, que o [`registo-por-decidir.md`](registo-por-decidir.md) pede antes de a loja abrir, e no [`caso-por-ver.md`](caso-por-ver.md) o que perguntar quando a loja tem instruções de pagamento escritas à mão. | Equipa KAMBÁ (redigido por agente) |
