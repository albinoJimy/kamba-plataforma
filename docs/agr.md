# AGR — o serviço, a tranca por conversa e a API interna

| Campo | Valor |
|---|---|
| Ticket | KAM-025 — AGR: serviço, workers assíncronos, lock por conversa e API interna |
| Fonte normativa | [`docs/tecnica/02_Agent_Runtime_Verticais.md`](tecnica/02_Agent_Runtime_Verticais.md) §3, §4, §5.3, §11 regra 4, §12, §14, §15.2; ADR-002, ADR-009, ADR-010, ADR-015, ADR-018 em [`docs/tecnica/00_Arquitectura_Solucao.md`](tecnica/00_Arquitectura_Solucao.md) §8 |
| Decisões deste ticket | [`docs/adr/ADR-L004-fila-e-tranca-do-agr.md`](adr/ADR-L004-fila-e-tranca-do-agr.md) — quem consome a fila, e o que serializa um turno |
| Nomes | [`specs/02_Dicionario_de_Dados_Canonico.md`](../specs/02_Dicionario_de_Dados_Canonico.md) §3.13 (o contrato) e §3.24 (o que este ticket acrescenta) |
| Código | [`services/agr/src/kamba_agr/`](../services/agr/src/kamba_agr/) (Python) e [`packages/core-ts/src/agr/`](../packages/core-ts/src/agr/) (o *shim* da fila) |
| Verificações | [`services/agr/tests/`](../services/agr/tests/) no *gate* 4; [`db/tests_agr/`](../db/tests_agr/) no *gate* 8 |
| Estado | **O processo resolve e corre os grafos das duas verticais desde o KAM-186**, e **ainda não conversa**: a porta de saída do grafo não tem Outbound a que ligar — um turno que quer responder dá 503 `saida_por_ligar` e volta à fila —, e o texto do cliente não chega à janela enquanto a rota não for decidida (§7-K). Os quatro tectos são *proposta* e calibram-se em KAM-084 |

> **O que este documento é.** O que o AGR faz hoje, o que ele deliberadamente
> ainda não faz, e as três coisas que enganam quem o opera. O que não está aqui
> e está no código não é desenho: é implementação, e pode mudar sem PR a este
> ficheiro.

---

## 1. O que existe, e o que não

O AGR é um processo Python (`services/agr`) com **LangGraph só como biblioteca
MIT** (ADR-002). O KAM-001 deixou-lhe a `/healthz`; o KAM-025 enche-o com o
esqueleto do serviço. Não há agente nenhum.

| Capacidade | Estado |
|---|---|
| `GET /healthz` | Desde o KAM-001 |
| `POST /internal/turn`, `POST /internal/resume` com credencial interna | **KAM-025** |
| Um turno por conversa (tranca), coalescência, tectos por *tenant* e por contacto | **KAM-025** |
| Guardas do ADR-002 em *runtime* (lista de bloqueio, telemetria desligada) | **KAM-025** |
| Checkpointer Postgres no esquema `lg`, e o papel `kamba_agr` | **KAM-026** |
| AgentRegistry, as seis validações de arranque e `resolve` | **KAM-027** |
| Guarda do SBOM do ambiente em *runtime* | **KAM-027** |
| ToolLayer | KAM-028 |
| *Gateway* de LLM por *digest*, chaves virtuais e `dat.llm_call_log` | **KAM-030** |
| Validador de citação: *renderer* por referência e vínculo `sku`↔preço | **KAM-032** |
| Grafo do Vendedor / de Serviços | KAM-031 / KAM-035 |
| Modo determinístico e `agr_degraded_turns_total` | **KAM-037** |
| *Compare-and-set* da retoma do *handoff* | KAM-034 |
| As três portas `grafos` ligadas ao registo, e o `Dependencias` com as portas reais | **KAM-186** (§7-K) |
| `POST /internal/screening`: o classificador de screening do GOV pelo *gateway* de LLM, com credencial e chave próprias ([`llm/screening.py`](../services/agr/src/kamba_agr/llm/screening.py); o desenho está no bloco do KAM-195). O COM chama-a pelo `screen` das condições de um orçamento (KAM-222), ligado nos três *compose* desde o KAM-228. **O pedido traz a finalidade e o prazo** (KAM-230): o *gate* de destino consulta a finalidade do pedido — a `classificacao_de_condicoes` para as condições, decisão do fundador de 2026-11-20, e a `classificacao_de_conteudo` para os temas e as legendas do módulo `social` (KAM-121) —, e a rota só chama o modelo se o que sobra do prazo de quem chama passar do mínimo (`MINIMO_PARA_CHAMAR_S`, 3 s, *proposta*) | **KAM-195** |

**`/internal/turn` com uma invocação válida corre o grafo da vertical desde o
KAM-186**: a porta `grafos` resolve-a pelo registo e pelo entitlement. Com uma
porta de saída ligada, responde 200 `executado`; com a do processo, que não tem
Outbound, responde **503 `saida_por_ligar`** e o *job* volta à fila (§7-K). Até lá respondia 503 com `Retry-After` a todos os turnos,
e o *shim* repetia-o pelas seis tentativas até o *job* ficar em `failed`. Uma
vertical que o registo recusa (sem entitlement, ou desconhecida) responde **200
`servico_indisponivel`** e não volta à fila; o 503 `grafo_nao_registado` fica
para uma vertical sem grafo no processo ou uma *thread* sem *checkpoint*.

**O que falta para conversar** está no §7-K e não se esconde: a janela do grafo
chega vazia (o texto do cliente não tem rota até ao AGR, e a decisão está
devolvida ao fundador), e a resposta composta não sai do processo (nenhum
serviço instancia o Outbound). O serviço corre turnos; ainda não conversa.

---

## 2. O caminho de um turno

```text
CHR (KAM-014)  --publica-->  fila `agr-inbound`  (jobId = sha256(tenant_id:wamid))
                                    |
                         shim TS (worker-canal/src/agr_shim.ts)
                                    |  POST /internal/turn, x-kamba-interno
                                    v
  [autenticação]  ->  [ler o contrato]  ->  [ritmo]  ->  [vaga do tenant]
                                    |
                      fila por `thread_id` + coalescência
                                    |
                  pg_advisory_lock(hashtextextended(thread_id, 0))
                                    |
                [quem tem a palavra?]  --não-é-bot-->  HND (KAM-019)
                                    |
                                  grafo  (KAM-027 / KAM-031)
```

A tabela de estados HTTP — o que cada resposta diz ao *shim* sobre repetir ou
não o *job* — está na *docstring* de
[`api_interna.py`](../services/agr/src/kamba_agr/api_interna.py), e é o único
sítio onde ela vive.

---

## 3. As três coisas que enganam quem o opera

### 3.0 A espera pela tranca não é exclusiva, e tem de continuar a não ser

Há **uma** ligação dedicada à tranca por processo, e o driver é síncrono. A
primeira versão deste ticket usava `pg_advisory_lock`, que bloqueia no servidor:
a espera prendia a `thread` e, com ela, o `asyncio.Lock` da ligação. Uma
conversa à espera parava o processo inteiro, e as que acabavam não conseguiam
`pg_advisory_unlock` — bloqueio de cabeça de fila a atravessar *tenants*, sem
erro nenhum, com os pedidos pendurados até o `fetch` do *shim* cortar.

Hoje é `pg_try_advisory_lock` num ciclo com recuo exponencial, e a espera é
**fora** do trinco da ligação. Quem mexer nisto tem de manter a propriedade: a
bateria `db/tests_agr/test_repeticao.py::TestDoisExecutoresNaMesmaConversa`
mede-a, e há uma mutação (`agr: a espera pela tranca volta a ser exclusiva`) que
a repõe de propósito para confirmar que a bateria a apanha.

**E a fila do executor tem outra chave:** `(thread_id, conversation_id)`. A
tranca é por `thread_id` porque tem de travar os dois canais do mesmo contacto —
é o `thread_id` do LangGraph —, mas um lote **nunca** pode atravessar conversas:
a decisão sai da primeira invocação, e um lote misturado aplicava a decisão de
uma conversa à outra e perdia a mensagem da outra.

### 3.1 A ligação da tranca não pode passar por um *pooler* em modo transacção

É o único modo de falha desta escolha que **não dá erro nenhum**: dá exclusão
mútua que não exclui. Em modo transacção a ligação é devolvida ao *pool* entre
instruções, e uma tranca de **sessão** fica invisível a quem a tomou e presa
para quem vier a seguir. O `KAMBA_DB_HOST` do AGR aponta para a base; em modo
`session` um *pooler* funciona.

O sintoma, quando aparecer, é um `TrancaNaoLargadaError`: o
`pg_advisory_unlock` devolveu `false`, isto é, o `trancar` e o `destrancar`
correram em ligações diferentes. Está a levantar de propósito — sem ler o
resultado do `unlock`, este defeito não tem onde aparecer.

Diagnóstico: as ligações do AGR identificam-se em `pg_stat_activity`. Uma tranca
presa é uma sessão `kamba-agr:tranca` com uma linha `advisory` em `pg_locks`.

A leitura, o llm, os eventos, as mensagens, as acções, a saída e o estado da venda
partilham as `kamba-agr:curta` (KAM-617): o `close()` guarda até três para o uso
seguinte, e fecha a que falhou ou ficou com uma transacção aberta. A loja de cada
uso é local à transacção, e por isso **só se usam com `tenant_guard.tx`**.

### 3.2 O `lockDuration` do *job* tem de cobrir o turno inteiro

O *shim* **espera** pela resposta do AGR, de propósito: é isso que faz um turno
interrompido a meio ser retomado (critério 4). O *job* fica aberto durante o
turno, e o `TRANCA_DO_JOB_MS` (120 000 ms, *proposta*) é o número que decide se
o BullMQ o declara `stalled` com o *shim* vivo.

**E o *job* só volta à fila porque o produtor o permite:** o `fila.add` do
`chr/fila.ts` leva `attempts` e `backoff` (`TENTATIVAS_DO_AGR`), e o `attempts`
é opção do *job* e não do *worker* — sem ele o BullMQ dá **uma** tentativa e
manda o *job* para `failed`, com o `wamid` bloqueado porque o `jobId` deduplica
em `failed`. Faltava, e tornava falsa toda a frase «a mensagem fica na fila»;
quem mexer no produtor tem de o manter.

Curto demais **não perde** o *job*: duplica-o. O AGR é idempotente por
`turn_id` e o envio leva `idempotency_key = turn_id:seq`, pelo que a duplicação
não produz uma segunda mensagem — mas produz um turno a mais, e aparece como
`agr_shim_total{outcome="executado"}` abaixo de
`agr_turns_total{outcome="executado"}`. É essa diferença que se vigia.

### 3.3 Zero e os dois tectos

`AGR_RITMO_POR_CONTACTO=0` e `AGR_TECTO_POR_TENANT=0` significam **sem limite**,
e não «nada passa». É parte do contrato e não um descuido: é o modo em que o
critério 2 se mede (20 mensagens da mesma conversa em série), porque com a
coalescência a 1,5 s as vinte davam **um** turno e com o tecto a 3 davam
dezessete recusas. A tensão entre os critérios 2 e 3 está escrita na *docstring*
de [`admissao.py`](../services/agr/src/kamba_agr/admissao.py).

**Quem passa do ritmo sabe-o (KAM-603).** A mensagem continua a descartar-se, e o cliente lê uma vez
«Recebi muitas mensagens seguidas e não consegui ler todas. Espere um minuto e envie outra vez o que falta.»
Outro aviso só depois de um minuto sem descartes. Não sai ao dono, nem numa conversa que está com uma
pessoa. A memória do ritmo é de cada réplica. Um contacto fica sempre na mesma (§4), salvo quando os Pods se trocam e no
dono que escreve também pelo painel: aí o tecto pode chegar a 40 por minuto, e as duas combinam-se pela base para não avisarem as duas (`aviso_do_ritmo.py`).
Numa conversa que se mantenha perto do limite vários minutos pode sair mais do que um, nunca mais de um por minuto.

Um valor que não seja inteiro **levanta** no arranque, em vez de cair na
omissão: um tecto mal escrito que caia em silêncio é um tecto que ninguém
configurou a parecer configurado.

---

## 4. Configuração

| Variável | Omissão | O que é |
|---|---|---|
| `PORT`, `HOST` | `8000`, `127.0.0.1` | Como nos serviços Node. Só o `Dockerfile` põe `0.0.0.0` |
| `KAMBA_ENV` | `dev` | Um valor fora de `dev`/`staging`/`prod` **levanta** |
| `KAMBA_SECRET_AGR_INTERNAL_TOKEN` | — | **Obrigatório nos três ambientes.** Sem ele o arranque sai com `2` |
| `KAMBA_DB_HOST`, `KAMBA_DB_PORT`, `KAMBA_DB_NAME` | `127.0.0.1`, `5432`, — | As de `db/ligacao.py`. Lidas na **primeira ligação**, não no arranque: o AGR serve `/healthz` com a base em baixo |
| `KAMBA_SECRET_DB_APP_PASSWORD` | — | O papel é o `kamba_app` |
| `AGR_RITMO_POR_CONTACTO` | `20` | *Proposta*. Mensagens/minuto por contacto; `0` = sem limite |
| `AGR_TECTO_POR_TENANT` | `6` | *Proposta*. Conversas em curso por *tenant*, **neste processo**; `0` = sem tecto |
| `AGR_COALESCENCIA_MS` | `1500` | *Proposta*. Distância máxima entre duas mensagens para se juntarem; `0` = nenhuma coalescência |
| `AGR_LIMIAR_DE_CONTRAPRESSAO` | `100` | *Proposta*. Turnos à espera a partir dos quais se conta contrapressão |
| `KAMBA_REGISTRY_DIR` | `registry` | Onde vivem os `registry/*.yaml`, relativo ao `cwd` (no contentor, `/app`). O *dataset* golden resolve-se contra a **pasta acima** desta, para que um caminho absoluto mova as duas coisas juntas. Um registo inválido sai com `5` |
| `KAMBA_FASE` | — | Ausente ou vazia **trata-se como `piloto`** (`kamba_core.fluxo_piloto`): uma vertical `phase: D` não arranca. É a validação (5), ADR-011 |
| `LANGSMITH_TRACING_V2`, `LANGCHAIN_TRACING_V2`, `LANGSMITH_TRACING`, `LANGCHAIN_TRACING` | **impostas a `false`** | Não se leem: impõem-se (critério 7). Quem quer *traces* tem o Langfuse (KAM-069) |

E, do lado do *shim* (`services/worker-canal/src/agr_shim.ts`):
`KAMBA_REDIS_URL`, `KAMBA_AGR_URL` (a URL do AGR na rede interna),
`AGR_SHIM_PORT` (3025) e o mesmo `KAMBA_SECRET_AGR_INTERNAL_TOKEN`.

### O tecto por *tenant* é por processo, e isso fica dito

Com N réplicas do AGR o tecto efectivo é 6×N. Um tecto verdadeiramente
distribuído pedia um contador em Redis, que é um ticket que ninguém abriu. O que
este tecto compra — e o que a *suite* mede — é que um *tenant* com mil mensagens
em fila não esgota os *workers* do processo: a partir do tecto o AGR responde
503 e o *shim* devolve o *job* à fila com atraso, em vez de as mil ficarem a
ocupar *workers* a dormir.

**O tecto conta conversas, e não mensagens** (KAM-625). As mensagens de um cliente
esperam umas pelas outras, e por isso gastam uma vaga só. A contar mensagens, um
cliente com quatro seguidas enchia a loja e a quarta era recusada. Cada uma prende
mesmo assim um lugar do *shim*, e por isso há um segundo limite: três mensagens por
conversa (`MENSAGENS_POR_CONVERSA`). Com mais, as últimas de um álbum de fotografias, que
correm uma a uma, passavam dos 30 segundos que o *shim* espera, e o turno corria duas
vezes.

**Quem não tem vaga espera, e não falha** (KAM-625). O *shim* volta a tentar daí a um
segundo (`ESPERA_PELA_VAGA_MS`), sem gastar tentativas, durante dois minutos desde que a
mensagem entrou na fila (`PRAZO_DA_VAGA_MS`). Depois segue a escada das falhas, que
acaba no aviso ao cliente. Antes seguia-a logo à primeira: 1, 5, 30, 120 e 600 segundos,
com vagas abertas pelo meio. A espera conta-se uma vez por turno em
`agr_shim_total{outcome="tecto_do_tenant"}`; as recusas, todas, em
`agr_admitted_rejected_total`. Um evento sem vaga espera da mesma maneira, com o
cabeçalho do KAM-492 e o mesmo tecto de dois minutos para as duas esperas juntas. Não há ordem de chegada garantida entre os que esperam.

Com isto e com três ligações a gravar o estado (§7-A), 24 clientes a escrever ao mesmo
tempo à mesma loja têm todos resposta em 8 a 12 segundos, e 40 em 12 a 16. É
medição em ensaio, com o modelo falso (`evidencia/KAM-625.md`). Em `staging` mediram-se
12, numa só corrida: o último teve a resposta escrita em 6,5 s. Acima disso, NÃO VERIFICADO.

**A réplica sai do contacto** (KAM-624). O *shim* resolve o nome do AGR e escolhe o
endereço pelo `thread_id`: um contacto fica sempre na mesma réplica, porque a junção das
mensagens seguidas e o ritmo por contacto vivem na memória de um processo. Quem repartir
turno a turno parte as duas coisas. O painel do dono chama o AGR pelo nome e não escolhe:
o que o dono escreve no painel e no WhatsApp pode cair em réplicas diferentes.

---

## 5. As guardas do ADR-002, e o que elas não cobrem

| Regra do §4.2 | Onde se cumpre |
|---|---|
| 1 — lista de bloqueio no lockfile | CI: `tools/lint_arch` (*gate* 2) e `make supply-chain` |
| 1 — **e no processo, por módulo** | `egresso.exigir_biblioteca_mit()` no arranque: se `langgraph_api` estiver importável, sai com `3` |
| 1 — **e no processo, pelo SBOM** | `egresso.exigir_sbom_mit()` (KAM-027): se uma distribuição da lista de bloqueio estiver **instalada**, o mesmo `3`. Não é a mesma pergunta — ver abaixo |
| 2 — a telemetria do LangSmith a `false` | `egresso.desligar_telemetria()`, que **impõe** e não verifica |
| 2 — egresso por *allowlist* | [`services/agr/egress.yaml`](../services/agr/egress.yaml): `por_omissao: negar`, e um destino só desde o KAM-250 — `api.doppler.com`, a leitura das chaves virtuais do projecto Doppler delas |
| 3 — *traces* no Langfuse | KAM-069 |
| 4 — serviço próprio, API interna mínima | `api_interna.py`: duas rotas |

**Porque é que a importabilidade se verifica em *runtime* e não só no CI:** o
lockfile e a imagem não são a mesma coisa que o processo. Um `pip install` à mão
num contentor de depuração, uma imagem base que mude, uma camada que alguém
acrescente — nenhuma passa pelo lockfile, e todas acabam com o `langgraph_api`
importável num processo em produção. O CI protege o que **declaramos**; isto
protege o que **corre**.

**E a guarda do módulo não é a guarda do SBOM.** O `find_spec` procura
**módulos**; o `exigir_sbom_mit` lê as **distribuições instaladas**
(`importlib.metadata`), que é o SBOM do ambiente no único sentido que um
processo pode medir sobre si próprio. A diferença mede-se num pacote real: o
`langgraph-checkpoint-postgres` instala `langgraph.checkpoint.postgres`, dentro
de um pacote de *namespace* que nós **temos** e queremos ter — nenhum nome de
`MODULOS_PROIBIDOS` o encontraria, e ele está na lista de bloqueio desde o
KAM-026 porque o fecho dele exige `psycopg` e `psycopg-pool`, LGPL-3.0-only.

A guarda compara pelas **mesmas regras do *gate* 2** — nomes normalizados por
PEP 503, fronteira de palavra para os nomes curtos, `forbidden_below` onde ele
existe — e há um teste que confronta as duas implementações **por
comportamento** e não por campos: para 23 nomes × 4 versões, a guarda de
*runtime* e o `lint_arch.blocklist` têm de decidir o mesmo. Há duas cópias
porque o `lint_arch` não está na imagem do AGR (de `tools/`, o `Dockerfile` só copia o
`kamba_yaml.py`, desde o KAM-264); o que as mantém honestas é esse teste.

**O que isto não cobre, e não se diz coberto:** «0 chamadas a
`beacon.langchain.com` com egress bloqueado» mede-se com a rede bloqueada, e o
bloqueio é o KAM-076. O que existe hoje é o contrato (`egress.yaml`, negado por
omissão, com o `beacon` fora da lista e a razão escrita lá) e a guarda de
arranque. A *suite* do *gate* 8 verifica o contrato; não finge medir a rede.

**Os nomes das variáveis de telemetria leem-se no `langsmith` fixado** (0.14.12,
CONFIRMADO, KAM-629): são quatro, e impõem-se todas. Um ensaio liga cada uma e
pergunta à biblioteca se ficou desligada, para uma versão nova não mudar os
nomes em silêncio. O egresso negado por omissão vale por cima disso.

---

## 6. Métricas

As seis do KAM-025 (`agr_turns_total{outcome}`, `agr_turn_latency_ms`,
`agr_queue_depth`, `agr_admitted_rejected_total{motivo}`, `agr_coalesced_total`,
`agr_backpressure_total`) e as duas do *shim* (`agr_shim_total{outcome}`,
`agr_shim_failed_total`) estão no dicionário §3.24, com a razão de cada uma. O
KAM-026 acrescentou duas (`agr_checkpoint_latency_ms`,
`agr_checkpoint_state_bytes`) e o KAM-027 uma:
**`agr_registry_denied_total{motivo}`**, com `motivo` ∈ {`sem_entitlement`,
`vertical_desconhecida`} — é o «emite alerta» do critério 6 (dicionário §3.26).

Quatro notas que valem mais do que a lista:

- **Uma métrica que este módulo não conheça levanta, e isso apanhou um
  defeito.** O `MetricasDoAgr.contar` recusa um contador que não esteja no
  `_AJUDA` («contador desconhecido»), e o `agr_registry_denied_total` não
  estava: os testes do `resolve` contavam contra um duplo e passavam, e em
  produção o primeiro *tenant* sem plano fazia o turno rebentar. Há agora um
  teste que conta contra o `MetricasDoAgr` **real** e lê a exposição. A lição
  não é sobre esta métrica: é que um duplo de métricas prova que se chamou
  `contar`, não que o contador existe.

- **Nenhuma leva `tenant_id`, `contact_id`, `conversation_id` ou `wamid`**
  (`docs/seguranca/ameacas_stride.md`, `OBS-I`), e a regra impõe-se pela
  **gramática** da etiqueta — `^[a-z][a-z0-9_]{1,62}$`, que um UUID com hífenes
  não casa — e não por uma lista de palavras proibidas.
- **O `agr_turn_latency_ms` é um *gauge* com o último valor, não um percentil.**
  Esta biblioteca não implementa histogramas (ADR-018, observabilidade leve no
  Piloto). O p95 que o critério 5 pede mede-se onde tem significado — na *suite*
  e no *staging*, sobre a amostra toda —, e a agregação contínua é KAM-080.
- **As cinco do validador de citação são contadores, e as «taxas» do §9.2 são
  razões entre eles** (KAM-032). O §9.2 do `tecnica/02` nomeia
  `validate_fail_rate`, `validate_retry_rate`, `handoff_by_citation` e
  `render_only_ratio`, e três delas são taxas; esta biblioteca não tem
  histogramas, e uma taxa guardada numa medida perde o denominador. Exportam-se
  `agr_validate_total`, `agr_validate_falhas_total`,
  `agr_validate_repeticoes_total`, `agr_validate_handoff_total` e
  `agr_render_only_total`, todas com o eixo **`vertical`**, e a taxa lê-se no
  painel: `falhas / total` (o `handoff` é um **subconjunto** das falhas e não se
  soma a elas), `repetições / total`, o `handoff` como contagem, e o
  `render_only` sobre `agr_turns_total{outcome="executado"}` — porque o
  denominador de uma proporção de **respostas** é o turno e não a validação, e um
  turno com duas repetições conta três validações. O `tenant_id` **não** é eixo de nenhuma, pela regra da gramática acima
  — e isso é o critério 8 do KAM-032 a não se poder cumprir à letra: ver o §7-E.

- **As quatro do *handoff* (KAM-034)** são `agr_handoff_total`,
  `agr_resume_total`, `agr_resume_nao_autorizado_total` e
  `agr_handoff_degradado_total` (dicionário §3.32). O eixo da primeira são os
  cinco valores de `handoffs.status` e chama-se **`estado`** e não `outcome`,
  porque `waiting` é um estado de abertura e chamar-lhe desfecho dizia que uma
  passagem que acabou de abrir já tem um; o eixo da segunda é o desfecho da
  chamada (`retomado`, `repetido`, `recusado`), e ali o nome está certo; o da
  terceira é o **`motivo`** (`sem_secret`, `secret_errado`), porque conta
  **porque** uma retoma não aconteceu; e a quarta é **sem etiqueta**, pela razão
  do `agr_tool_tenant_mismatch_total` — o que um painel precisa de saber é que
  houve degradação, e o estado da passagem lê-se na primeira. **Nenhuma leva
  `tenant_id`**, e o critério 8 do KAM-034 pede a métrica de retoma «por
  *tenant*»: a desagregação faz-se nas colunas de `platform.handoffs` e lê-se
  por consulta — ver o §7-G.
- **E o `agr_handoff_degradado_total` não é o `agr_degraded_turns_total`.** São
  duas degradações diferentes com nomes parecidos, e somá-las num painel é
  misturar coisas sem relação: a primeira conta passagens que o provedor não
  aceitou abrir (`tecnica/02` §14, linha do HND) e a segunda conta turnos que
  correram em **modo determinístico** por o LLM estar em baixo (§14, linha do
  LLM).

- **O `agr_degraded_turns_total` passou a existir com o KAM-037**, e a frase que
  aqui estava — «não existe, e a caixa do DoD fica por marcar» — deixou de ser
  verdade. A razão de ele faltar era boa e fica registada: «uma métrica declarada
  e sempre a zero afirma o que ninguém mediu», a mesma decisão que o KAM-018 tomou
  para o `echo_latency_ms`. O que a desfez foi passar a haver caminho por onde um
  turno pode ficar degradado — ver o §7-I.
- **E ele leva o `motivo` e não o `tenant`.** O critério 6 do KAM-037 pede
  «métricas por tenant» e o DoD «por motivo e tenant»: a tensão é a das dívidas
  54 e das emendas 1.38, 1.39 e 1.42, mas com uma diferença que importa — **aqui
  não há tabela onde desagregar**. O concierge tinha a `draft_decisions` e a
  passagem tinha a `handoffs`; um turno degradado não ganha registo durável, pela
  decisão que o **KAM-160** já escreveu para o `pending_reply`. A via é o campo
  `tenant_id` do *logger*, que a *allowlist* de `tecnica/08` §7.3 permite em log e
  proíbe em etiqueta, mais a janela de quinze minutos do detector. A caixa fica
  **parcial**.
- **O `agr_degraded_breaker_aberto_total` não é o `agr_tls_disjuntor_aberto_total`.**
  O eixo daquele são os backends de *tool* do §6.5, lista fechada, e o LLM não é
  uma *tool*: uma etiqueta nova ali **levantava**. Duas métricas e não uma
  etiqueta — a mesma razão que separou as duas degradações acima.

### Quanto demora cada passo de uma resposta (KAM-612, atrás de `KAMBA_PASSOS_DO_TURNO`, desligada)

As métricas dão o último valor, e não dizem onde uma mensagem gastou o tempo. Com a flag, cada turno escreve no
registo uma linha `turno_medido` e uma `passo_do_turno` por passo (`passos_do_turno.py`), ligadas pelo resumo do
`turn_id`: o passo vai em `tool`, o tempo em `latency_ms` e as vezes em `error_code`. São umas vinte linhas por
mensagem, e por isso liga-se só para medir.

- **Os passos sobrepõem-se**, e a soma deles passa do total. O `por_atribuir` é o tempo em que nenhum corria, e o
  `so_a_gravar` aquele em que só se gravava o estado.
- **Só entram nomes de uma lista fechada e os dos nós do grafo.** Nenhum texto, telefone ou identificador do cliente.

---

## 7. Como se corre a verificação

```bash
# gate 4, lado Python: as baterias do servico, sem base nem fila
python -m unittest discover -s services/agr/tests -t services/agr/tests

# gate 4, lado Node: o shim da fila
node --test --experimental-strip-types packages/core-ts/tests/agr.shim.test.ts

# gate 8: a tranca, o SIGKILL, quem tem a palavra e o X-02, contra PostgreSQL real
python db/gate_bd.py --suite tests_agr
```

O `gate_bd.py` levanta o seu próprio PostgreSQL 18.6 descartável (em `tmpfs`,
porta só em `127.0.0.1`) e apaga-o no fim. A *suite* do AGR **não** precisa de
fila: o consumidor é o *shim* em TypeScript, e a porta do AGR é HTTP
(`ADR-L004`, Decisão 1).

### O que cada bateria pode dizer, e o que não

A distinção importa porque uma tranca falsa que serializa é exactamente o duplo
que faz um defeito de SQL passar por verde:

| Pergunta | Quem responde |
|---|---|
| O executor pede a tranca e corre um lote de cada vez? | `services/agr/tests/test_turno.py` (tranca falsa) |
| O `pg_advisory_lock` é exclusão mútua **entre sessões**? | `db/tests_agr/test_tranca.py` — e só a base o pode dizer: a segunda tomada na mesma sessão é concedida de imediato |
| A tranca larga quando o *worker* morre? | `db/tests_agr/test_tranca.py`, com um `SIGKILL` a sério num processo filho |
| As cadeias de `consultas.py` correm? | `db/tests_agr/test_palavra.py` — uma base falsa compara SQL por texto e nunca o interpreta |
| A RLS esconde a conversa de A do contexto de B? | `db/tests_agr/test_palavra.py` (X-02) |
| 20 mensagens em série, pela ordem? | `db/tests_agr/test_repeticao.py::TestSerieContraABase` — e **isso mede o dreno**, não a tranca: um executor é uma ligação, e o `pg_advisory_lock` conta por sessão |
| Dois clientes da tranca sobre a mesma conversa não se sobrepõem, e a espera de um não prende o outro? | `db/tests_agr/test_repeticao.py::TestDoisExecutoresNaMesmaConversa` |
| Um lote nunca atravessa conversas do mesmo contacto? | `services/agr/tests/test_turno.py::TestUmLoteNaoAtravessaConversas` |
| A re-entrega do mesmo *job* não gasta quota de ritmo? | `services/agr/tests/test_admissao.py::TestRitmoEIdempotencia` |

---

## 7-A. O checkpointer e o esquema `lg` (KAM-026)

O estado de uma conversa vive no esquema `lg`, num *checkpointer* **nosso**
sobre `pg8000`. A interface e o serializador vêm do `langgraph-checkpoint`
(MIT); o SQL está em `kamba_agr/consultas.py` e prova-se contra um PostgreSQL
real na *suite* `tests_agr`.

### Porque é que não é o `AsyncPostgresSaver`

O `docs/tecnica/02` §12 nomeia o `langgraph-checkpoint-postgres` 3.1.2 e o `E4`
§2.6 dá-o como «MIT, sem restrições». O pacote é MIT; **o fecho dele não é**:

| Pacote | Licença |
|---|---|
| `langgraph-checkpoint-postgres` 3.1.2 | MIT |
| ⤷ `psycopg >= 3.2.0` | **LGPL-3.0-only** |
| ⤷ `psycopg-pool >= 3.2.0` | **LGPL-3.0-only** |

O `ci/licenses.yaml` nega o prefixo `LGPL`, e este repositório já tinha
recusado o `psycopg` pelo nome duas vezes por escrito — a tabela do
`db/requirements/migrations.in` (KAM-003) e a nota do `runtime.in` deste
serviço. Emendar a política pede dois revisores.

O que entra é o `langgraph-checkpoint`, cujo fecho — 35 pacotes — foi medido
com o avaliador do próprio *gate* 11 contra o `ci/licenses.yaml`: **35
permitidas, 0 fora**. O fecho do AGR passa de 12 para 44. O `langgraph` do
KAM-027 traz este fecho de qualquer maneira, pelo que este ticket paga-o um
ticket mais cedo e não o cria.

### Os tipos que o estado leva (KAM-687)

O serializador só lê de volta os tipos que a biblioteca conhece e os que estão na lista
`TIPOS_DO_ESTADO` do `checkpointer.py`. Hoje é um só, o `Fact`. Um tipo que lá não esteja
volta como `dict`, e sai um `log_biblioteca` com o nome
`langgraph.checkpoint.serde.jsonplus`, uma vez por processo. **Esse registo passou a querer
dizer que há um tipo por registar, ou um que já não se constrói**: antes saía sempre, e não
dizia nada.

Quem puser um tipo novo no `ConversaState` junta-o à lista. As baterias que gravam
o estado usam a `MemoriaExigente`, que recusa na gravação o que faltar; as que montam o grafo
sem *checkpointer* não o apanham. **Um tipo da lista não muda de módulo
nem de nome**: as conversas em curso levam os dois gravados.

### Quando o PostgreSQL reinicia (KAM-429)

O *checkpointer* grava por três ligações (`VIAS`, *proposta*, KAM-625), e cada conversa
usa sempre a mesma. Com uma só, as gravações de todas as conversas do processo faziam
fila, e era ela que fazia esperar quando escreviam muitos clientes. A primeira abre-se no
arranque; as outras, no primeiro turno que as usar. Tudo o que se segue vale ligação a
ligação: uma queda recusa os turnos que iam a meio nela.

Até ao KAM-429, uma
queda dela deixava a réplica sem estado **para sempre**: todos os turnos
falhavam até alguém reiniciar o serviço, com o `/healthz` a dizer que estava
tudo bem. Hoje qualquer falha larga a ligação, e a leitura ou escrita seguinte
abre outra, como a tranca já fazia.

**A operação que apanha a queda falha na mesma, e não se repete ali.** O
reinício larga também a tranca da conversa, e outra réplica pode já estar no
turno seguinte: repetir a escrita gravava por cima dela. Pela mesma razão, um
turno que tomou a tranca **antes** da queda fica recusado até ao fim
(`TrancaPerdidaError`): o LangGraph grava em segundo plano e, sem esta guarda, o
mesmo turno continuava a gravar pela ligação nova. Falha o turno, e ele recomeça
com a tranca tomada.

**Uma queda com o AGR parado deixa de custar turnos** (CONFIRMADO na `tests_agr`
e em `staging`, a 2026-12-23). O AGR guarda uma ligação
por uso (tranca, leitura, estado, eventos, retoma, concierge e as vagas das
tools), e cada uma só descobria que tinha morrido ao falhar: em `staging`, a
2026-12-23, a primeira mensagem depois do reinício falhou quatro vezes e
esperou 2 min 46 s. Hoje, quem vai usar uma ligação guardada vê antes se o
servidor já se despediu dela, e abre outra (`ligacao.aproveitar`). Lê-se a
tomada, sem ida à base. A do *checkpointer* só se abre **antes** de tomar a
tranca (`renovar`), e com ela tomada nunca: aberta depois, um turno que perdeu a
tranca numa segunda queda passava a gravar.

Um turno que chegue **durante** a queda falha na mesma, e volta pela fila. E há o
que isto não vê: um servidor que desaparece sem fechar as ligações, como um nó
que perde a rede. Aí volta a falhar uma vez por ligação.

### As duas tabelas, e porque não são três

O *saver* oficial separa os valores dos canais num `checkpoint_blobs` próprio,
para não reescrever o estado a cada passo. Aqui o estado é a **janela
recortada** — últimas `JANELA_MAXIMA` mensagens mais o `summary` —, pelo que
cabe numa coluna. Uma tabela a menos, um `JOIN` a menos por leitura.

**O que isso custa:** um grafo que use `DeltaChannel` guarda só um sentinela no
`channel_values` e reconstrói o valor andando a cadeia de escritas para trás. O
`aget_delta_channel_history` não está implementado, e o `BaseCheckpointSaver`
levanta nesse caminho — melhor levantar do que reconstruir um estado vazio em
silêncio.

### O que o checkpointer não implementa, e porquê

| Método | Porquê |
|---|---|
| `aprune` | A própria interface avisa que um `keep_latest` ingénuo corta a cadeia de um canal `DeltaChannel` e que o valor «would silently reconstruct as empty (no error raised)», e nomeia como opção segura não podar. Não há grafo nenhum ainda; quem decide se algum usa canais delta é o KAM-031 |
| `acopy_thread` | A fusão de contactos migra o *thread* (`docs/tecnica/02` §12), e quem funde contactos é outro processo. Nenhum critério do bloco o pede |
| `aget_delta_channel_history` | Depende do `checkpoint_blobs` que este esquema não tem |
| Os métodos síncronos | O AGR só chama os assíncronos |

### O isolamento, que aqui não é RLS

As tabelas do `lg` **não têm `tenant_id`**, pelo que o ADR-015 — «`FORCE ROW
LEVEL SECURITY` em todas as tabelas com `tenant_id`» — não se lhes aplica. Não
é contradição: é a ausência da condição que ele nomeia. O que as isola são três
coisas, e nenhuma é a RLS:

1. o prefixo do `thread_id` (`{tenant_id}:{contact_id}`), construído **só** do
   estado validado e conferido contra a invocação antes de cada turno;
2. o papel `kamba_agr`, que **não tem `USAGE` no `platform`** e por isso não
   consegue juntar estas linhas a nada;
3. o ensaio cruzado, que mede 1 e 2 contra a base.

O `ci/rls_exceptions.yaml` não leva linha nenhuma: aquele ficheiro é para
tabelas **com** `tenant_id` que dispensem a política, e uma excepção morta
falha o *gate* 6.

### A retenção, e os dois prazos do canon

`retencao.varrer` apaga as *threads* sem escrita há mais de
`DIAS_DE_INACTIVIDADE` dias, com o papel `kamba_batch`. Quem a chama a horas é
o `retencao-e-purga`, uma vez por dia.

**Uma conversa que não pára também se poda** (KAM-564). Cada checkpoint leva a
janela inteira, com o texto do cliente, e numa *thread* activa os antigos ficavam
todos. O `retencao.podar` apaga, na mesma volta, os que têm mais de 30 dias e já
têm outro mais novo; o último de cada *thread* fica sempre, e é dele que a
conversa continua. **O limite:** numa conversa que nunca pára 30 dias, as últimas
mensagens da janela (vinte, no máximo) ficam até outras as empurrarem.

O prazo tem dois valores no canon e **nenhum é decisão deste ticket**: o
`docs/tecnica/02` §12 diz *threads* inactivos **> 30 dias**; o
`docs/tecnica/08` §7.1 e §11 dizem conteúdo de conversa **90 dias após o
fecho**, que é o que o KAM-071 toma. Não são o mesmo relógio, e «fecho de
conversa» não está definido em documento nenhum. Fica o valor do §12 como
*proposta*, e o prazo espera parecer — como o próprio §11 já diz. Desde o KAM-564
os 90 dias contam da janela de cada mensagem, e o §11 tem uma linha para o `lg`.

### Uma armadilha do critério 2, que vale para quem lá voltar

O critério manda varrer as tabelas `lg.*` por `\+?244\d{9}` e devolver **0**.
Com o estado serializado em `msgpack`, **uma busca por texto passa vazia mesmo
com um telefone lá dentro** — o critério satisfeito pela razão errada. O
varrimento da bateria desserializa com o serde e procura nos objectos, e há um
ensaio que semeia um número de propósito e exige que o varrimento o encontre.
Sem esse, o outro não prova nada.

---

## 7-B. O AgentRegistry e as seis validações (KAM-027)

Uma vertical é configuração e não código (ADR-012): um tuplo
`(grafo, tools autorizadas, persona, entitlements, subscrições)` num
`registry/*.yaml`, com SemVer. O `AgentRegistry` lê esse tuplo, recusa-o quando
está errado, e devolve-o a quem corre um turno.

O módulo é `services/agr/src/kamba_agr/registo/` — três ficheiros: `esquema.py`
(os modelos Pydantic), `validar.py` (as seis validações) e `__init__.py`
(`carregar`, `AgentRegistry`, `resolve`). Vive no AGR e não em `libs/py-core`
pela razão que o `estado.py` do KAM-025 escreveu: aquela biblioteca é o que
**todos** os serviços Python precisam de fazer igual, e o AGR é o único que
constrói e lê isto.

### Três formas em `registry/`, e a terceira é deste ticket

| Ficheiro | Chave de topo | Quem o escreve |
|---|---|---|
| `vendedor.yaml`, `servicos.yaml` | `id` | KAM-027 (a forma é `docs/tecnica/02` §5.1) |
| `plans.yaml` | `plans` | KAM-009 — o AGR **salta-o**: quem o lê é o provisionamento |
| `gates.yaml` | `gates` | KAM-027 — o **modo** de cada validação |

A forma escolhe-se pela **chave de topo** e nunca pelo nome do ficheiro, nos
dois lados: no *gate* 3b (`tools/canon_lint/registo.py`) e no `carregar`. Um
`planos.yaml` ou um `tarifas.yaml` são o mesmo ficheiro, e adivinhar pelo nome
punha a verificação a depender de como alguém lhe chamou.

### As seis validações, e as três que esperam

| # | Nome | Fonte da verdade | Modo hoje |
|---|---|---|---|
| 1 | `tools` | catálogo da ToolLayer | bloqueio **desde o KAM-028** (§7-C) |
| 2 | `entitlements` | `kamba_core.ten.CHAVES_DE_LIMITE` | bloqueio |
| 3 | `grafo` | o `build_graph` da vertical | **aviso** → KAM-031 / KAM-035 |
| 4 | `subscriptions` | `kamba_core.eventos.contratos.CATALOGO` | bloqueio |
| 5 | `fase` | `kamba_core.fluxo_piloto` | bloqueio |
| 6 | `golden` | o disco, e o *eval harness* | **aviso** → KAM-040 |

**Eram três em `aviso` e são duas.** A (1) fechou com o KAM-028, e o §7-C diz
como: o catálogo da ToolLayer existe, o `__main__` passa-o ao `carregar`, e as
duas linhas `tools: { modo: aviso }` saíram do `registry/gates.yaml`. **Fechar
uma validação é apagar a linha** — não há interruptor no código, e `bloqueio` é
a omissão precisamente para isso.

**Uma validação por ligar não é uma validação que passa.** As duas que faltam
não têm fonte no repositório, e havia duas maneiras erradas de lidar com isso:
devolvê-las verdes (o defeito que o próprio bloco avisa — «um critério pode
estar satisfeito pela razão errada») ou pô-las a falhar, o que impedia o AGR de
arrancar hoje por causa de um ticket de amanhã.

O que se faz é o que o **critério 8** manda fazer para a (6), e vale igual para
as outras duas: a validação **corre sempre** e devolve o problema que encontra —
«o catálogo não está ligado» é um problema —, e o `registry/gates.yaml` diz se
esse problema bloqueia ou avisa, **com o ticket que o fecha**. Um `modo: aviso`
sem `credor` é recusado.

**`bloqueio` é a omissão, e é isso que faz do `gates.yaml` um registo e não um
interruptor:** fechar um aviso é **apagar** uma linha, nunca acrescentar uma. Há
um teste que o mede (`test_apagar_a_linha_do_gates_torna_a_validacao_bloqueante`).

### O que o arranque escreve, e o que não cabe lá

Uma linha de `warn` por par (validação, credor), com `error_code` na forma
`tools_kam_028`. **A prosa do problema não cabe** no `error_code`: a *allowlist*
de `docs/tecnica/08` §7.3 faz dele um identificador de 96 caracteres, e a
primeira versão deste código punha lá a frase — que a *allowlist* deixava cair
**em silêncio**. O resultado era um arranque que dizia ter registado os avisos e
não registava nenhum, que é precisamente a coisa que o critério 8 existe para
evitar. Um teste apanhou-o, e há uma mutação que o prende.

### `resolve`, e porque devolve duas coisas

```python
resolve(ctx) -> Resolucao(vertical=..., resposta=None, motivo=None)
             |  Resolucao(vertical=None, resposta="servico_indisponivel", motivo="sem_entitlement")
```

O §5.2 escreve `resolve(ctx) -> Vertical`, e o critério 6 pede mais: «sem
entitlement activo devolve a resposta estática *serviço indisponível* e emite
alerta». Um `Vertical` não tem onde levar essa resposta, e levantar uma excepção
punha o caminho normal de um *tenant* sem plano a passar por um `except` — que é
como uma recusa prevista deixa de se distinguir de um defeito.

O alerta é `agr_registry_denied_total{motivo}`, com `motivo` ∈
{`sem_entitlement`, `vertical_desconhecida`}. **O `tenant_id` não entra na
etiqueta** (`OBS-I`), e não por omissão: a gramática de etiqueta de
`metricas.py` recusa-o pela forma.

**Uma só vertical principal por número no Piloto**: o que decide é
`ctx.vertical`, que o CHR resolveu do canal. Não há agregação nem *front-door
router* — isso é Fase C, e um registo que escolhesse entre duas verticais para o
mesmo número estaria a implementá-lo por acidente.

### Dois nomes que o canon corrigiu, e que o desenho ainda escreve

- **`valor_max_pedido_minor`**, e não o `valor_max_pedido_kz` que o §5.1 e os
  *Detalhes Técnicos* do bloco escrevem: a emenda 1.13 do dicionário registou
  aquele nome como **variante**, pelo que o *gate* 3b o trata como achado de
  nível 1 e um `vendedor.yaml` escrito à letra do §5.1 **não passava**.
- **Os dois eventos de pagamento** nas duas verticais. O §5.1 subscreve só
  `payment.confirmed`; o Piloto usa o `ManualProvider`, cujo evento é
  `payment.manual_confirmed`, e o dicionário §3.5 já decidiu que quem não
  distingue os dois caminhos subscreve os dois. É também o gate da Fase 0: um
  pedido do Vendedor pago à mão emite o segundo, e é a vertical **Serviços** que
  o consome (KAM-108).

### O ponto da compra calcula-se, e uma tabela diz o que cada ponto aceita (KAM-589)

`ponto_da_compra.py` devolve um de treze pontos. Com um carrinho vivo, é a primeira coisa que falta: `modalidade`, `zona`, `bairro`, `morada`, `ponto_de_levantamento`, `nome`, `contacto`, `outros_dados`, ou `por_confirmar` se já não falta nada. Sem carrinho, é o artigo que se está a escolher (`variante`, `quantidade`), `por_pagar` ou `sem_carrinho`.

- **Nunca se guarda.** Calcula-se em cada leitura, e por isso não pode ficar atrás do carrinho.
- **O carrinho vale mais do que o `stage`.** Depois de um colega fechar a conversa, o `stage` fica `done` com o carrinho ainda aberto, e o ponto é o do carrinho: «deixa estar» pergunta antes de o esvaziar.
- **`por_pagar` quer dizer que a conversa registou um pedido**, e não que falta pagá-lo: isso pergunta-se à cobrança (KAM-383).
- **O passo do KAM-416 fica para os relatórios.** Nenhum nó o lê.
- **Um artigo cancelado só volta se o cliente falar dele (KAM-597).** A `ultima_oferta` fica com a marca `largada`: «sim», «ok» e «2» já não o compram, e «quero essa» ainda o acha. A marca deixa de contar quando o artigo volta ao carrinho.
- **«2» na lista dos pontos de levantamento é o segundo ponto (KAM-597)**, como nas zonas. Entre botões, que não têm ordem à vista, continua a ser a quantidade.
- **«Cancelar» não tira a conversa de um pedido por pagar (KAM-597).** Só o cancelamento feito no COM, ou o COM dizer que já não há pedido, muda o `stage`.
- **Na dúvida, a morada pergunta-se (KAM-598).** O que tanto pode ser a morada como outra conversa («estou no hospital») guarda-se no COM, a `entrega` leva a marca `duvida` e o pedido não se regista sem resposta a «É esta a morada da entrega?». O modelo não entra (KAM-395).
- **Uma lista já respondida não muda nada por uma posição (KAM-598).** `opcoes_abertas` deixa de a dar; quem precisa da leitura crua usa `ultimas_opcoes`. O nome de outro bairro continua a trocá-lo.
- **Vários artigos numa frase juntam-se todos (KAM-598)**, no `varios_artigos.py`: um pedido, uma pesquisa, até cinco. Só entra o artigo cujo nome tem todas as palavras pedidas, e o que falta diz-se. Só com a `KAMBA_ESTADO_DA_CONVERSA`. O modo de receber e a hora não contam como nome, e um número que descreve o artigo («suporte para 2 televisores») não é outro pedido (KAM-631).
- **Nenhuma resposta fica sem saída (KAM-599).** A regra está num só sítio, `saidas_do_ecra.py`, e aplica-se no `send`: com carrinho junta «Ver o carrinho», e a uma resposta sem opções junta também «Falar com um colega». As opções do nó não mudam. Um ecrã só com essas saídas não é uma pergunta, e o `opcoes_abertas.py` salta-o. Um nó novo não tem de fazer nada; o `test_saidas_do_ecra.py` falha se uma resposta lhe fugir. Só com a `KAMBA_ESTADO_DA_CONVERSA` e a `KAMBA_MENU_DE_ENTRADA`. Ao dono nunca se junta «Ver o menu», que é do cliente; quem lhe pede um menu lê o que se faz ali (KAM-632). E um valor solto dele, sem nada à espera, diz isso; com vários pedidos, traz a referência de cada um (KAM-636). Desde o KAM-672, um ecrã só com o colega conta como vazio, e as duas saídas tomam o lugar dele; a conta das mensagens por perceber é a última resposta que demos (`menu.outra_vez_por_perceber`): a segunda dá exemplos, e a terceira pergunta se quer um colega.
- **Com um carrinho aberto, acrescentar não pede verbo (KAM-639):** «e 1 cabo usb» junta, se a quantidade estiver escrita, e «pronto é só isso» mostra o resumo. Sem carrinho, a mesma frase continua a mostrar o artigo.
- **Falar de pagar não é ter pago (KAM-640).** «quanto falta pagar?» e «vou pagar logo» mostram o pedido de que se fala, com os valores do PAY e do COM. Nenhuma das duas regista nada nem avisa o dono. Ao dono que regista uma parte diz-se o que registou e o que já recebeu, e nunca o que falta (KAM-645, pela regra do KAM-403).
- **O preço sozinho é uma pergunta (KAM-641).** «o mais barato» e «até 2000» lêem os preços da base, no `idx/ajuda.py`; com uma lista no ecrã, é o mais barato dela. Um desconto diz-se que é da loja, e oferece-se um colega: o assistente nunca o dá.
- **O dia da entrega não se promete (KAM-642).** O assistente diz que é com a loja e repete a pergunta que estava no ecrã.
- **Levantar não perde a morada (KAM-646).** A `entrega` do `cart` guarda os ids da que estava completa, e quem volta a entregar lê-a e diz se serve. A morada continua só no COM.
- **A tabela é o `test_tabela_da_compra.py`**: treze pontos por dezassete frases, sobre o grafo inteiro. Quem muda o que uma frase faz corrige a casa dela no mesmo PR, e uma casa por decidir faz falhar o ensaio.

### O que este ticket não liga

O `grafos=` do `ExecutorDeTurnos`, que ficou para quem tivesse um grafo. **Ligou-o
o KAM-186** (§7-K): o `resolve` está no caminho de cada turno, o `checkpointer`
chega ao `compile(checkpointer=...)`, e a validação (3) passou a `bloqueio`.

---

## 7-C. A ToolLayer: os oito passos, as classes e a `tool_audit` (KAM-028)

A TLS é a **única** via de leitura e escrita dos agentes (`docs/tecnica/02`
§6.1, ADR-015). O modelo nunca vê nem fornece `tenant_id`: as tools são
construídas por turno a partir do `ToolContext`, derivado do estado.

O módulo é `services/agr/src/kamba_agr/tls/` — oito ficheiros, em português como
o resto do pacote, com os nomes do **contrato** em inglês porque são canon
citado do §6.1 (`ToolLayer`, `for_context`, `invoke`, `ToolContext`,
`ToolResult`, `Fact`, `Confirmation`), como o `load_all` do §5.2. Vive no AGR e
não em `libs/py-core` pela razão de sempre.

| Ficheiro | O que tem |
|---|---|
| `contexto.py` | o `ToolContext` e a `Confirmation` — a fronteira do que o modelo pode influenciar |
| `erros.py` | os dez erros do §6.5, o `Fact` e o `ToolResult` |
| `especificacoes.py` | a forma de uma especificação e o `Catalogo` |
| `catalogo.py` | as **onze** tools do Piloto (§6.2) |
| `get_store_info.py` | a primeira tool real |
| `disjuntor.py` | o *circuit breaker* por backend |
| `auditoria.py` | a linha de `tool_audit` |
| `camada.py` | a `ToolLayer` e os oito passos |

### Os oito passos são dados, e não a ordem em que estão escritos

O `PASSOS` do `camada.py` é a tupla das oito funções, por ordem. Não é indirecção
por gosto: é o que torna a **ordem** uma coisa que um teste pode afirmar
(`nomes_dos_passos()` contra os oito nomes do §6.1) e o que permite a um teste
por passo substituir os seguintes por espiões e provar que nenhum correu — que é
o critério 1. Escritos em linha dentro de um `invoke` de cem linhas, a ordem só
se afirmava lendo.

| # | Passo | O que recusa, e com que código |
|---|---|---|
| 1 | `allowlist` | fora do catálogo, fora do `allowed` da vertical, ou `declarada` → `TOOL_NOT_ALLOWED` |
| 2 | `entitlement` | o `hook_de_tool` do KAM-009 → `ENTITLEMENT_DENIED` ou `LIMIT_EXCEEDED` |
| 3 | `argumentos` | Pydantic com `extra="forbid"` → `VALIDATION_ERROR` |
| 4 | `confirmacao` | `write`/`money` sem botão válido → `VALIDATION_ERROR`; de **outro contacto** → `TENANT_MISMATCH` |
| 5 | `idempotencia` | `write`/`money` sem chave do chamador → `VALIDATION_ERROR`; `cart_id` reutilizado com outro conteúdo → `INTENT_REUSED_WITH_DIFFERENT_CONTENT`; reserva de outro ainda `em_curso` ao fim de 3 s → `UPSTREAM_TIMEOUT`. Um resultado guardado **para** aqui o pipeline, com `idempotent_replay=true` (KAM-029) |
| 6 | `backend` | disjuntor aberto → `UPSTREAM_DOWN`; *timeout* → `UPSTREAM_TIMEOUT`; o resto, o que o backend disser |
| 7 | `auditoria` | não recusa: **escreve**, e levanta se não conseguir |
| 8 | `facts` | devolve |

**O passo 2 não é código novo.** O `hook_de_tool`
(`libs/py-core/src/kamba_core/ten/hook.py`) foi escrito pelo KAM-009 para esta
camada, pelo nome: «o §6.1 passo 2 … é este módulo». Faz as três verificações na
ordem que protege cada uma — entitlement, tecto por pedido, consumo — e devolve
já os códigos do §6.5. Corre **dentro** de uma transacção com `app.tenant_id`:
a `platform.entitlements` tem RLS, e sem contexto negava toda a invocação de
todos os *tenants* — falha fechada, mas pela razão errada.

### Uma entrada de catálogo tem dois estados, e é isso que fechou a validação (1)

As duas verticais do Piloto declaram **onze** nomes de tool, e a validação (1)
exige que todas existam no catálogo. Mas as especificações das tools do Vendedor
são do KAM-031 e as de Serviços do KAM-035. A distinção que resolve é entre
**nome** e **especificação**: o nome, a classe e o botão são canon desde a
emenda 1.35 do dicionário; o modelo de argumentos e o executor são dos outros
dois tickets.

| | `ligada` | `declarada` |
|---|---|---|
| nome, `klass`, `backend`, versão | sim | sim |
| modelo e executor | sim | **não** |
| `credor` (o ticket que a liga) | não | **obrigatório** |
| visível ao modelo (`for_context`) | sim | **não** |
| `invoke` | corre | recusa com `TOOL_NOT_ALLOWED` |

Hoje é **uma** ligada (`get_store_info`) e dez declaradas. Uma entrada sem
executor **e sem credor** é recusada — a mesma disciplina que o KAM-027 impôs ao
`gates.yaml`: um atalho sem o ticket que o fecha não é atalho.

### A `platform.tool_audit`, e porque não é a `audit_log`

| | `audit_log` (KAM-012) | `tool_audit` (KAM-028) |
|---|---|---|
| O que cobre | dinheiro, stock, preço, acessos privilegiados, configuração | **todas** as invocações, leituras incluídas |
| Cadeia de hash | sim, por *tenant*, com âncora diária | **não** |

Uma invocação `money` escreve nas **duas**. A cadeia não se copia, e é decisão:
a `audit_log` escreve por acto de negócio e esta escreve por invocação; a cadeia
serializa as escritas de um *tenant* num `UPDATE` da `audit_heads`, e posta aqui
punha o caminho de leitura de um turno à espera do mesmo trinco. O que se copia
é a **imutabilidade em três camadas**, porque nenhuma sozinha basta:

1. `REVOKE UPDATE, DELETE, TRUNCATE … FROM PUBLIC` — não prende o dono;
2. o *trigger* que levanta — prende o dono. **É por isso que o
   `db/tests/test_privilegios.py` vê o `kamba_migrator` com tudo e a tabela
   continua *append-only***;
3. `ENABLE ALWAYS` — prende quem pode `SET session_replication_role = replica`.

**Uma excepção, desde a `0201`** (KAM-564, decisão do fundador de 2026-12-28): o *trigger* deixa o `kamba_batch` apagar uma linha com
mais de 90 dias, para a purga diária. Uma linha recente continua a não se poder apagar, por ninguém.

**O que a linha não guarda** é o critério 5: nem texto de mensagem, nem
telefone, nem valores de argumento — **nem os nomes deles**. As chaves de `args`
vêm do modelo de linguagem, e um nome é texto tanto como um valor: a primeira
versão escrevia-os em claro, e `{"contacto 999123456789": "x"}` punha um
telefone na `tool_audit` pela coluna que este critério fecha para os valores —
pelo caminho `VALIDATION_ERROR`, que é onde um argumento inventado chega.
Apanhado pela revisão adversarial. Hoje só passam os nomes que o esquema
**declara**; o resto conta-se em `<nao_declarados>`. O `args_hash` é um `sha256`, o
`args_redacted` guarda a **forma** (nome e tipo de cada argumento, nunca o
valor) e os `fact_ids` são identificadores. Isto não se prova a ler o DDL:
prova-se por varrimento dos dados com canários, e o varrimento tem **controlo**
— um teste que semeia o canário pelo caminho legítimo e exige que o varrimento
o encontre. Sem o controlo, um varrimento que procure no sítio errado dá zero e
o critério passa pela razão errada.

**E o varrimento encontrou uma fuga onde ninguém tinha olhado:** um `fact_id`
derivado de um argumento põe texto do cliente na coluna `fact_ids`. Para quem
vier cunhar `fact_id` a sério (KAM-031, KAM-032): **um `fact_id` é opaco.**

### As tomadas são uma fila, e não uma

| Variável | Omissão | O que é |
|---|---|---|
| `KAMBA_TLS_LIGACOES` | `4` | Quantas tomadas a camada abre |

**Não é uma, e a razão foi medida.** A primeira versão tinha uma ligação e um
`asyncio.Lock`, como o `leitor` do `conversa.py` — e ali a razão escrita é que
«um *worker* faz uma leitura por turno e os turnos do *worker* são em série».
Aqui não: um turno invoca tools várias vezes e os turnos correm em concorrência.
Com uma tomada, **dez invocações de dez *tenants*** com um backend de 200 ms
levavam **2,02 s** em vez de ~0,2 s: bloqueio de cabeça de fila a atravessar
*tenants*, que é o defeito mais caro do KAM-025 repetido. Apanhado pela revisão
adversarial; hoje são 0,61 s com a fila de quatro.

A fila é o *pool* **e** é o tecto: no máximo `KAMBA_TLS_LIGACOES` ligações, e
quem não tem vaga espera por uma vaga — não pelo turno de outro *tenant*. Todas
as operações dela correm no laço e nunca na *thread*: um `put_nowait` de dentro
de um `asyncio.to_thread` não é seguro, e é por isso que a ligação volta pelo
**valor de retorno** do trabalho e não por ele próprio.

### O tecto de tempo tem dois lados, e a camada impõe o de fora

**Nenhum tecto era imposto, e isso também foi medido.** O `timeout_ms` ia no
`Pedido` e só o `get_store_info` o honrava (do lado do servidor): um executor de
5 s contra o tecto de 2 s devolvia `ok=True` em 5,01 s. Com o ponto anterior,
um executor pendurado prendia toda a leitura e escrita do processo, sem
recuperação.

| Lado | Quem o impõe | O que para |
|---|---|---|
| do backend | o executor, com o `timeout_ms` que recebe. No `plataforma` é um `SET LOCAL statement_timeout` | a consulta, **na base** |
| da camada | `asyncio.wait_for`, sobre o tecto da classe mais `MARGEM_DO_TECTO_MS` (500 ms) | a espera de **quem chamou** |

A folga existe para que o tecto preciso ganhe quando existe: sem ela, os dois
corriam no mesmo instante e qual mordia dependia do escalonador.

Quando a espera estoura, a *thread* **continua** — não se cancela uma, e não se
quer. Ela tem a tomada, acaba o pipeline e escreve a linha de `tool_audit` com a
latência real, pelo que a invocação **não desaparece do registo**. O que custa é
a sua vaga até acabar: uma tool pendurada tira **uma** das
`KAMBA_TLS_LIGACOES`, e não o processo.

### A quarta ligação, e porque não é a da leitura

| Ligação | Papel | `autocommit` | Para que serve |
|---|---|---|---|
| leitura | `kamba_app` | não | `conversations.mode` e `handoffs.status` |
| tranca | `kamba_app` | **sim** | só `pg_advisory_*` |
| **tools** | `kamba_app` | não | entitlement, backend `plataforma`, `tool_audit` |
| checkpoint | `kamba_agr` | não | o esquema `lg`, e nada do `platform` |

É tomada própria porque o `kamba_core.tenant_guard` **recusa** uma segunda
transacção na mesma ligação (`LigacaoEmUso`), e uma invocação abre três em
série. Partilhada com a leitura da palavra da conversa, a primeira tool de um
turno rebentava por uma razão que não tem nada a ver com ela.

Papel `kamba_app` e não `kamba_agr`: o que ela toca é do `platform`, e o
`kamba_agr` **não tem `USAGE` no `platform`**, de propósito (KAM-026).

### O que este ticket acrescenta à configuração e ao arranque

| Variável | Omissão | O que é |
|---|---|---|
| `KAMBA_TLS_LIGACOES` | `4` | Quantas tomadas a camada abre. Ver «As tomadas são uma fila» |
| `KAMBA_TLS_TIMEOUT_READ_MS` | `2000` | O tecto de uma tool `read` (§6.5). Para o backend `plataforma` é um `SET LOCAL statement_timeout`, do lado do servidor |
| `KAMBA_TLS_TIMEOUT_ESCRITA_MS` | `8000` | O tecto de uma `write` ou `money`. Fixa também o tecto do `screen` das condições do `submit_quote` (KAM-228): o que sobra do prazo da invocação, contado do início da ToolLayer (`Pedido.prazo`, KAM-230), depois de 1 s de reserva para a transacção. Abaixo de ~5,3 s (1 s de reserva aqui, 0,3 s no COM, 1 s de margem na rota e os 3 s do mínimo da rota), o que chega ao classificador já não passa do mínimo, e as condições recusam sempre |
| `KAMBA_TLS_DISJUNTOR_FALHAS` | `5` | Falhas **consecutivas** por backend até abrir |
| `KAMBA_TLS_DISJUNTOR_PAUSA_MS` | `30000` | Quanto fica aberto. Passada a pausa deixa passar **uma** tentativa |

Um valor que não serve **levanta** no arranque (código `2`) em vez de cair na
omissão: um `KAMBA_TLS_TIMEOUT_READ_MS=dois` lido como 2000 punha o tecto a ser
um número que ninguém escolheu.

**E há um código de saída novo: o `6`.** Sem auditoria de tools o AGR não
arranca. A guarda confirma, no arranque, que o papel tem `INSERT` nas dezoito
colunas de `tool_audit`, e **não escreve nada** — a tabela é *append-only* e uma
linha de ensaio ficava lá a contar como invocação numa tabela cuja cobertura é
critério de aceitação. A razão de ser guarda de arranque é que o §6.1 põe o
registo no passo **7**, depois da chamada ao backend: um privilégio em falta só
se descobria com um efeito de `money` já feito e sem registo.

Os códigos, e cada um manda olhar para um sítio diferente:

| Código | O que falta | Onde olhar |
|---|---|---|
| `2` | configuração ou cofre | o `.env` |
| `3` | a guarda do ADR-002 | a imagem |
| `4` | *checkpointer* (KAM-026) | o cofre da base, o papel `kamba_agr` |
| `5` | registo de verticais (KAM-027) | `registry/` |
| `6` | auditoria de tools (KAM-028) | a revisão `0021` e os seus `GRANT` |
| `7` | *gateway* de LLM (KAM-030) | `llm/aliases.yaml`, `llm/precos.yaml`, a revisão `0023` |
| `8` | consumidores de eventos (KAM-038) | as `subscriptions` de `registry/*.yaml` |

### As cinco métricas, e porque as etiquetas são derivadas

```
agr_tool_invocacoes_total{tool}            counter  invocacoes, por tool
agr_tool_erros_total{codigo}               counter  erros, por codigo do §6.5 em minusculas
agr_tool_latency_ms                        gauge    duracao da ultima invocacao
agr_tls_disjuntor_aberto_total{backend}    counter  aberturas do disjuntor
agr_tool_tenant_mismatch_total             counter  o alerta do critero 8, sem etiqueta
```

As listas fechadas das etiquetas **derivam-se** do catálogo, dos códigos e dos
backends, e não se escrevem à mão: é a lição que o KAM-027 pagou no
`test_gate11` — «uma lista literal transforma uma invariante num número». O
KAM-031 e o KAM-035 acrescentam especificações sem ter de vir aqui.

O `agr_tool_tenant_mismatch_total` **não leva etiqueta**, de propósito: o que um
painel precisa de saber é que **houve** um, e qual tool foi lê-se na
`tool_audit`. Uma etiqueta por tool convidava a tratar o alerta como uma
estatística por tool, e um destes não é estatística.

### O *lint* do critério 3, e porque entra num *gate* que já existia

`tools/lint_arch/tool_schema.py`, no subcomando `tool-schema` e no `all` — logo
nos *gates* 2 e 11. **Não abre *gate* novo**: um *gate* novo é uma regra de
bloqueio nova, e isso pede dois revisores.

Lê a **fonte** com o `ast` e não importa nada, porque o `lint_arch` corre antes
de qualquer instalação, por desenho. E isso não é limitação: importar os modelos
dava a resposta do código **a correr**, e um PR traz código **escrito**. A mesma
regra é aplicada em execução pela `tls/especificacoes.py`, que recusa a
especificação no arranque; as duas listas de parâmetros proibidos são
confrontadas por um teste para não divergirem.

**Uma descoberta que mudou o código:** a *docstring* de uma classe `BaseModel`
entra no `model_json_schema()` como `description`, e o esquema **é o que vai ao
modelo de linguagem**. A primeira versão do `ArgumentosDeGetStoreInfo`
explicava-se com uma frase que dizia `tenant_id` por extenso. Não é um
parâmetro — o critério fala de parâmetros — mas ensinava ao modelo um nome que
ele não tem de conhecer. **O que se escreve numa classe de argumentos de tool,
ou num `Field(description=…)`, é texto para o modelo**; a explicação para quem
lê o código vai em comentário.

### O que este ticket não liga

O `invoke` de dez das onze tools: estão `declaradas` e o passo 1 recusa-as. Quem
as liga é o **KAM-031** e o **KAM-035**, e é também quem recebe a instância da
camada no `build_graph(deps)` — o `__main__` constrói **uma** por processo,
porque o disjuntor conta falhas consecutivas por backend e isso é estado do
processo: uma instância por grafo dava a cada vertical um contador próprio, e
dois contadores a metade do caminho nunca abrem.

A chave de idempotência do §6.3 e a tabela `tool_idempotency` **eram** do
KAM-029 e estão entregues (`tls/idempotency.py`, revisão `0022`). O que o KAM-028
deixou aqui foi a coluna, o parâmetro, e a regra de que `write`/`money` nunca
correm sem chave.

**E três coisas que o KAM-029 teve de corrigir ao atravessar este passo**, as
três descobertas a escrever código contra o que estava escrito:

| O que estava | O que passou a estar |
|---|---|
| o `Pedido` não levava a chave ao executor | leva (`Pedido.chave`). Sem isso, «o backend é idempotente pela chave» era uma frase sem nada a sustentá-la, e a retoma de uma reserva `falhada` duplicava o efeito |
| a `tool_audit.idempotency_key` era «a chave do §6.3» | é a do **chamador**, a do turno. A do §6.3 é a do carrinho e vive em `tool_idempotency.key`; são duas porque um segundo toque com `wamid` novo é um turno novo (dicionário §3.28) |
| o fecho da reserva no `finally` do pipeline | **também no `except`, antes de a ligação cair**. O caminho de excepção fecha a tomada e o `finally` corre depois dele: a reserva ficava aberta precisamente no caminho em que mais precisa de fechar |

A terceira é a que fecha a janela do achado 12 da `analises/ANALISE-30`, e foi
apanhada **a correr** a bateria da falha injectada — não a ler o código.

O retry do §6.5 («1 retry com *backoff*») é do grafo: **a camada não repete
nada**, de propósito, e há teste a dizê-lo.

---

## 7-E. O validador de citação: os dois níveis e o que eles não cobrem (KAM-032)

O ADR-007 manda que preço e stock nunca estejam em *prompts* nem *embeddings* e
que **cada número citado exista no *output* real de uma tool**. O
`docs/tecnica/02` §9 desenha isso em duas camadas, e o módulo
`kamba_agr/validador/` é as duas:

| Camada | Onde | O que faz |
|---|---|---|
| 1 — citação por referência (proposta 02-A) | `render.py` | o `compose` devolve **blocos** e não números; o *renderer* preenche-os a partir de *facts* |
| 2 — validador pós-geração | `veredicto.py` | confronta o texto final (e qualquer prosa livre) com os *facts*, e devolve os sete veredictos |

A camada 1 é a garantia e a camada 2 é a rede de segurança. O §8.4 diz o que o
grafo faz com o veredicto: «retry → handoff», com o `citation_retries` que o
§5.3 já tem no estado.

### O contrato dos blocos

Cinco, e são os do dicionário §3.30 (emenda 1.39) — o exemplo do §9.1 tem
quatro, e o quinto vem do §8.2, que estende o validador a «datas, horas e
durações»:

```json
{ "blocks": [
  { "type": "text",     "text": "Encontrei estas opções para si:" },
  { "type": "item",     "sku": "SKU-100", "show": ["name", "price", "stock"] },
  { "type": "total",    "fact_id": "ft-1" },
  { "type": "datetime", "fact_id": "fd-1" },
  { "type": "buttons",  "ids": ["confirm:c_77", "cancel:c_77", "human"] } ] }
```

Três decisões que o exemplo do §9.1 não escreve, e que custam de descobrir:

- **Os `buttons` saem ao lado do texto, e não dentro dele.** Um id de botão é
  `confirm:c_77`, e o `77` é estrutura e não um número citado: posto no corpo da
  mensagem, o extractor lê-o e dá `number_unbacked` — o *renderer* a falhar o
  seu próprio validador. É também o que o canal faz: numa mensagem interactiva
  os botões são *payload* próprio (`tecnica/01` §8), e o limite é de **10**
  (§8.2, limite da Meta, CONFIRMADO).
- **O nome de um produto pode levar algarismos, e não pode levar um preço**
  (KAM-667). «iPhone 15 128GB», «OptiPlex 7020» e «Powerbank 20000 mAh» saem; a
  `Oferta` recusa a moeda, os milhares, cinco algarismos sem medida, um número
  depois de uma palavra de preço («Camisa a 2500») e um telefone. Um nome que acaba
  em algarismo só fica reservado no fim da linha ou antes do travessão que o
  *renderer* escreve: em «Camisa 12 500 Kz» o cliente lê 12 500, e recusa-se.
- **Um bloco `item` leva sempre o `sku`.** O `tecnica/05` §6.3 diz «resposta com
  `sku` ausente é rejeitada», e um `item` que mostrasse só nome e preço seria
  recusado pela camada 2 — com razão, porque é exactamente a forma do «produto
  errado com preço certo».
- **Um bloco `text` com dígitos levanta.** É a regra do §9.1 («o modelo não
  escreve números em prosa») imposta onde é barata. Degradar em silêncio gastava
  uma repetição do modelo para descobrir o que o *renderer* sabe de imediato.

E uma ausência que é desenho: **o `show` admite `name`, `price` e `stock`, e não
`description`.** O critério 5 pede que os dígitos de descrições escritas pela PME
não contem como *facts* e que o modelo não os possa repetir; a forma de o garantir
não é uma regra que alguém tenha de lembrar, é **não haver campo**. A `Oferta`
que o módulo consome tem `sku`, `nome` e `preco_tipo` — nem descrição, nem preço
(o preço vem de um `Fact`).

### Os sete veredictos, e o vínculo que fecha o ponto cego do ADR-007

`money_unbacked`, `sku_price_mismatch`, `name_sku_mismatch`, `qty_unbacked`,
`datetime_unbacked`, `discount_unbacked`, `number_unbacked` — lista fechada
(dicionário §3.30), porque o grafo decide **pelo veredicto** e um código que ele
não conheça cai no caminho de omissão.

Em dinheiro a tolerância é zero, e são quatro passos por cada valor do texto:

1. tem de existir um *fact* `price` ou `total` com **exactamente** aquele valor,
   senão `money_unbacked`. É isto que apanha o critério 3: **um total somado
   correctamente pelo modelo mas que não é *fact* falha**, porque os totais vêm
   só do `propose_cart`;
2. se só um `price` o sustentar, o `sku` desse preço tem de estar **na mesma
   linha**, senão `sku_price_mismatch`. É o §6.3 do `tecnica/05`, e é o que fecha
   o «produto errado com preço certo» que o próprio ADR-007 assinala como o seu
   ponto cego;
3. uma linha cujo `sku` esteja `sob_consulta` recusa **qualquer** valor
   monetário, mesmo um que coincida com um total;
4. um `sku` em `a_partir_de` exige o marcador «a partir de» na linha — citado
   como preço fixo, falha. Os três modos são os do dicionário §3.3 e o
   `precoDisplay` é o do `tecnica/03` §7.1: «12 500 Kz», «a partir de 12 500 Kz»,
   «preço sob consulta».

**A quantidade vincula-se ao `sku` da mesma maneira**, e isso não está no §9.1.
O pseudocódigo escreve só `require_fact(q, kinds={"qty","stock"})`, e um teste
mostrou o que isso deixava passar: «SKU-100 — Camisa Azul — 7 unidades» era
**aceite** porque 7 era o stock de outro produto. É o mesmo «produto errado com
número certo», e a mitigação que o §9.2 nomeia para ele é a mesma — «validação
por `kind` e por vínculo».

### Três `kind` que faltam, e o que isso custa a dois critérios

O bloco declara «dependência apenas da interface `Fact`», e três dos sete
veredictos pedem `kind` que o catálogo do §6.2 não tem: `name`, `qty` e
`discount` (o §9.1 nomeia ainda um quarto, `expiry`). O `KINDS` do KAM-028 está
fechado nos **quatro** do §6.2, e um `Fact(kind="discount", …)` **levanta**. É a
dívida **105**, e o credor que ela nomeia é o **KAM-031**, o ticket que produz os
*facts*: «quem acrescenta o `kind` é o ticket que produz o *fact*».

O que este módulo faz em vez disso, e o preço de cada escolha:

| Veredicto | Cai em | Consequência |
|---|---|---|
| `qty_unbacked` | `stock`, que existe | nenhuma: é o `kinds={"qty","stock"}` do §9.1 menos o que não existe |
| `datetime_unbacked` | `datetime`, que existe | nenhuma, pela mesma conta sobre o `expiry` |
| `name_sku_mismatch` | o `nome` do contrato de saída do `tecnica/05` §6.3 | o nome vive no `ToolResult.data` e não num `Fact`, pelo que o validador recebe a **oferta** ao lado dos *facts* em vez de inventar um `kind` |
| `discount_unbacked` | **nada** | *qualquer* percentagem recusa. É *fail-closed* e é o que o ADR-007 manda, **mas o lado positivo do critério 2 — uma percentagem com *fact* a ser aceite — é inverificável** até o `kind` existir |

O mesmo vale para a moeda: o critério 1 diz «moeda diferente de Kz **sem *fact*
de moeda** é erro», não há `kind` de moeda, e por isso *toda* a moeda
estrangeira é erro. A metade «com *fact*» também não se consegue medir.

### A unidade é o cêntimo, e o critério escreve outra coisa

O critério 1 diz «devolve `value_kz` inteiro». **Não é o nome nem a unidade**, e
as duas fontes que decidem isso são mais altas do que o bloco: o §2 do dicionário
manda unidade menor inteira (`*_minor`), e o §9.1 do `tecnica/02` foi **corrigido
pelo KAM-139** depois de a revisão adversarial medir o achado C1 — o *fact* vem
do `search_catalog` em `preco_minor`, em cêntimos, e comparar a fala do cliente
em Kz com um *fact* em cêntimos falha **sempre**, por um factor de cem. «12.500
Kz» dá `value_minor = 1250000`. Está na dívida **106** e na emenda 1.39.

Os nove formatos do critério 1 têm um teste cada, e a parte difícil é a
ambiguidade do separador: o critério pede `12,500` = 12 500 Kz **e** `12,5 mil` =
12 500 Kz, isto é, a mesma vírgula a decidir coisas diferentes. As seis regras
estão no cabeçalho do `normalizacao.py`; a única que é uma **escolha** e não uma
leitura é «vírgula com exactamente três dígitos e sem multiplicador é separador
de milhares», e a consequência está escrita lá.

### O critério 8 não se cumpre à letra, e a caixa fica vazia

Pede as quatro métricas «exportadas com `tenant_id` e `vertical`». **O
`tenant_id` não pode ser etiqueta de métrica** — não por convenção, pela
gramática: um UUID tem hífenes, não casa `^[a-z][a-z0-9_]{1,62}$`, e a chamada
levanta `EtiquetaInvalida` (`OBS-I`). Uma métrica escrita como o critério pede
não exporta valor nenhum: rebenta no primeiro turno.

Não é a primeira vez. As emendas 1.21, 1.25 e 1.38 resolveram-no da mesma
maneira, e a dívida **54** é o caso idêntico — o critério 4 e o DoD do KAM-015
pedem `meta_cost_usd_total{tenant}`, a etiqueta não é implementável, e «as duas
caixas ficam vazias». Aqui: o `vertical` entra (lista fechada, derivada de
`VERTICAIS`), o `tenant_id` não, a desagregação por *tenant* faz-se onde tem
significado — o `turn_id` do registo do turno, de onde a amostragem do §9.2 lê —,
**a gramática não se alarga**, e a decisão volta a quem escreveu o critério.

### As limitações do §9.2 estão medidas, e não fechadas

O bloco manda «limitações a assumir e testar». Um validador que passasse estas
não é o que o ticket pede; o que ele pede é que estejam nomeadas e com o efeito
preso por teste — no dia em que uma delas mudar, a bateria falha e alguém decide
de propósito. Vivem em `casos_adversariais.LIMITES`, em lista **separada** do
conjunto do *gate* duro, para não inflarem o «0 falsos aceites»:

| Limitação (§9.2) | O que o validador faz hoje |
|---|---|
| Coincidência de valores | um valor que coincide com um *fact* `total` dispensa o vínculo ao `sku`; a mitigação que o §9.2 nomeia para isto é a camada 1, não a 2 |
| Números por extenso | `um`/`uma` isolados são artigo e não número — «levo um» passa sem *fact*. Distingui-lo de «levo um produto» pedia entender a frase; o que escapa é a quantidade **1** |
| Afirmações sem números | «mais barato», «chega amanhã» não são cobertas: é `guard_out`, e o credor é o **KAM-033** |
| Disponibilidade qualitativa | «há em stock» sem quantidade passa |
| *Facts* obsoletos entre turnos | o `retrieved_at` **não** é consultado aqui; quem revalida é o `cart_build`/`create_order`, e o `PRICE_CHANGED` obriga a reconfirmar |
| Dígitos num **nome** de produto | o intervalo de um nome é reservado (senão «Vestido 2 peças» dava `qty_unbacked` em toda a resposta sobre esse produto). O que isso abriria fecha-se na `Oferta`, que **recusa** um nome com marca de moeda ou valor monetário dentro |

**E a regra dos três, que vai escrita onde o resultado aparece:** 0 falhas em
N = 200 limita o risco a cerca de **1,5%** com 95% de confiança. «0 divergentes
no conjunto» **não** é «0 divergentes em produção» — o §9.2 chama ao segundo um
«objectivo de desenho com risco residual», medido por amostragem
(`citation_fail_rate`, que não é métrica Prometheus e tem dono KAM-040 e
KAM-081).

### O fuso: desvio fixo, e não `ZoneInfo`

A apresentação é em `Africa/Luanda` e o armazenamento em UTC. O
`zoneinfo.ZoneInfo("Africa/Luanda")` **levanta** na máquina de desenvolvimento
(`ZoneInfoNotFoundError`: não há `tzdata`), e pô-lo a funcionar era uma
dependência nova para resolver um fuso que nunca teve horário de verão: Angola
está em WAT (UTC+1) sem transições. O desvio fixo é **exacto** para este fuso e
não arrasta dependência nenhuma.

### O que este ticket não liga

O nó `validate` e o `compose` do grafo (KAM-031 e KAM-035 — este módulo é a
interface que eles chamam, e o `registar` das métricas recebe do nó se houve
repetição ou *handoff*, porque só o nó o sabe); os três `kind` que faltam
(KAM-031); as frases vetadas sem número (KAM-033); o `price_quote` do dono
(KAM-123); a entrada do conjunto adversarial no *gate* 13 (KAM-040); e a
amostragem de produção (KAM-040 com KAM-081).

---

## 7-F. O grafo do Vendedor: vinte e um nós, dois turnos e o que ele não liga (KAM-031)

O `docs/tecnica/02` §7 desenha o grafo; este capítulo diz o que ficou escrito em
código, o que se decidiu de maneira diferente e porquê, e o que um turno real
ainda não faz.

### Onde está cada nó

O código parte-se por etapa da venda desde o KAM-427, um ficheiro por etapa em
`verticais/vendedor/`. O `nos.py` só tem a tabela `NOS_DO_GRAFO`.

| Ficheiro | O que tem |
|---|---|
| `pesquisa.py` | `retrieve`, `tools_read`, `tools_info` |
| `escolha.py` | que artigo da última oferta, e quantos |
| `carrinho.py` | `cart_build` |
| `linhas.py`, `frases_do_carrinho.py` | o carrinho de várias linhas (KAM-392): juntar, alterar, remover; o que o cliente escreve sobre ele |
| `cancelamento.py` | o «cancelar»: o carrinho que se larga, e a encomenda que continua registada (KAM-460) |
| `confirmacao.py` | `confirm_gate`, `create_order` |
| `pagamento.py` | o «paguei» |
| `pos_venda.py`, `encomendas.py` | `order_status`; a consulta das encomendas e o `payment_resume` (KAM-409); a escolha num artigo em falta (KAM-406) |
| `entrada.py`, `leitura.py`, `classificacao.py` | `ingest`, `stt` e `guard_in`; as regras que lêem a mensagem; `classify` |
| `orcamento.py` | `quote_request` e o «Aceito» |
| `resposta.py`, `envio.py`, `passagem.py` | `compose`; de `validate` a `send`; `handoff_*` e `draft_*` |
| `apoio.py`, `textos.py` | as portas, as `Dependencias` e os utilitários; as frases fixas |

O `nos.py` ainda reexporta os nomes que os ensaios liam de lá. **Trocar um nome no
`nos.py` com um `mock.patch` não chega à etapa que o usa**: troca-se no ficheiro dela.

### A tabela de arestas é a fonte, e o grafo deriva dela

O esqueleto do §7.4 escreve as arestas à mão, uma `add_conditional_edges` por nó,
com o `path_map` em linha. O `build_graph` percorre a tabela
(`verticais/vendedor/arestas.py`) e constrói as ligações a partir dela.

A razão foi medida e não suposta: **dois destinos trocados no `path_map` de um
encaminhador dão exactamente o mesmo conjunto de arestas**, e o conjunto é o que
o teste de contrato compara. Escrito à mão, a troca passava; derivado da tabela,
não se consegue escrever. O mesmo mecanismo fecha mais duas classes — um nó
condicional sem encaminhador e um nó na tabela sem função fazem o `build_graph`
**levantar** no arranque, em vez de compilarem um grafo que cai no primeiro
turno.

### Trinta e nove linhas, quarenta e duas arestas

A tabela do §7.3 tem **39 linhas** e o grafo tem **42 arestas dirigidas**: a
linha 27 carrega duas (`order_status`, `tools_info` → `compose`) e a 34 carrega
três (`unknown_reply`, `ask_repeat`, `safe_reply` → `send`). O critério 1 do
bloco escreve «as 39 arestas», e um teste que afirmasse 39 passava com **três nós
sem caminho para o envio**. As duas contagens afirmam-se ambas, e cada aresta
leva o número da linha que a autoriza. Está na emenda 1.40, dicionário §3.31.

### O estado tem quatro campos novos, e nenhum é conveniência

A emenda **1.40** acrescenta-os ao §5.3, e os quatro apareceram ao escrever o
grafo contra a tabela:

| Campo | Porque é que não havia alternativa |
|---|---|
| `ofertas` | O `validate` precisa de resolver a designação de um produto a um `sku` (`name_sku_mismatch`), e o quarto parâmetro do `validar` do KAM-032 é a lista de ofertas. A designação vive no `ToolResult.data` do `05` §6.3 e **não** num `Fact` (dívida 105). Entre o `tools_read`, que a recebe, e o `validate`, que a consome, o estado é o único canal |
| `avisos` | Os critérios 3 e 6 do bloco mandam `STALE_CONFIRMATION`, `OUT_OF_STOCK`, `PRICE_CHANGED` e `LIMIT_EXCEEDED` chegar ao `compose` «como *facts*». Não podem: um `Fact` é **um número com proveniência** e o `kind` está fechado nos quatro do §6.2, pelo que `Fact(kind="STALE_CONFIRMATION")` levanta. O que os critérios querem é um campo de avisos, com domínio fechado de oito |
| `admissao` | Nove dos dez encaminhadores decidem por campos que o §5.3 já tinha; o `r_ingest` não tinha nenhum, e a alternativa era **voltar a perguntar** ao ritmo. Não se pode: o `aceita_o_ritmo` do KAM-025 **registra a chegada**, pelo que duas perguntas por turno cortavam o tecto de vinte por minuto a metade, sem nada no resultado o denunciar |
| `handoff_motivo` | O código do §11 já o lia no `handoff_prepare` e no `interrupt`, e o §5.3 não o declarava |

Os quatro são **do turno** e reiniciam-se no `ingest`, como os `facts`, e pela
mesma razão: uma oferta de um turno anterior é uma designação sem prova neste, e
um aviso de um turno anterior é uma explicação que já se deu. O `citation_retries`
entra no mesmo reinício, e isso não é óbvio — sem ele, uma resposta que falhasse
a citação num turno gastava a única repetição do turno **seguinte**, e o tecto do
§7.3 linha 30 passava a valer por *thread* em vez de por turno.

O `cart` e o `handoff_seq`, ao contrário, **atravessam** turnos: o fluxo de dois
turnos e a cadeia de *handoffs* dependem disso. **E é essa assimetria que
produziu o primeiro defeito deste ticket**: o bloco `total` do segundo turno
citava um carrinho cujo *fact* já não existia, e o `renderizar` levantava — a
confirmação de uma compra a falhar por defeito nosso. O `compose` passa a citar o
total **só** se o *fact* for deste turno, que é a linha «facts obsoletos entre
turnos» do §9.2: quem o quiser mostrar outra vez revalida no backend.

### O que o §9.1 não tem, e três respostas que ficam caladas

Os cinco blocos do *renderer* são `text` (sem dígitos), `item` (preso a um
`sku`), `total` e `datetime` (presos a um *fact*) e `buttons`. **Nenhum leva uma
cadeia opaca com dígitos**, e três respostas do Piloto precisam de uma: a morada
e o Plus Code da loja (`get_store_info`), a referência de uma encomenda
(`get_order_status`) e a referência de pagamento que o §14 manda repetir no modo
determinístico.

**Desde o KAM-284 há um sexto bloco, `referencia_pagamento`**, que escreve a
entidade e a referência de uma cobrança a partir de dois *facts* lidos no COM; a
camada 2 só aceita cada número na linha do seu rótulo. Serve o aviso da
referência por evento (`eventos/handlers.py`). O modo determinístico do §14 ainda
não o usa, e a morada e a referência de uma encomenda continuam sem bloco.

A proibição de dígitos num `text` **é** a regra que impede prosa numérica
(ADR-007) e não se desliga. Em Fase 0 sai o que não tem dígitos — o nome e a zona
da loja, a palavra do estado da encomenda — e o resto fica calado: mutilar o valor
era pior, porque parecia certo. É a dívida **124**. A identificação do §8.4 não
passa por aqui: junta-se no `send`, fora do *renderer*, e nomeia uma loja «Kero 24»
com os dígitos (decisão do fundador de 2026-11-21, no KAM-235).

### O que é Fase 0, e o que é atalho

| Nó | O que faz hoje | Credor |
|---|---|---|
| `stt` | **Encaminha, não transcreve.** Sem porta de STT o veredicto é `ask_repeat`, que é a linha do §14 para «STT indisponível»; uma excepção do fornecedor dá o mesmo, em vez de matar o turno | KAM-036 |
| `guard_in` / `guard_out` | Determinísticos mínimos: PAN com Luhn, IBAN, seis padrões de injecção, três de fronteira de *tenant*, dez de assunto sensível, e sete frases vetadas mais telefone na saída. O classificador barato não entra | KAM-033 |
| `classify` | Regras primeiro, modelo só se elas não decidirem (§15.1). **Um botão `confirm:*` nunca passa por modelo** — é dinheiro, e a intenção está no identificador do botão | KAM-037 |
| `handoff_*` | O par de dois nós do §11, com os efeitos idempotentes por `handoff_id`; a porta `HandoffService` é injectada | KAM-034 |
| `cancelar` | O §7.3 **não tem nó de cancelamento**. O botão cai em `outro` e responde com texto estático, mas **larga o carrinho**: um `confirm:` que chegasse depois encontrava `awaiting_confirm` e criava a encomenda que o cliente acabou de cancelar. **Uma encomenda já registada não se cancela aqui**: lê-se no COM e diz-se que continua (KAM-460) | KAM-037, KAM-460 |

### As cinco tools ficam declaradas, e isso é uma decisão de segurança

Os modelos Pydantic das cinco tools do Vendedor entram (`tls/vendedor.py`):
são contrato, nascem do canon e não mudam quando o backend chegar. Os executores
de ensaio ficam no pacote da vertical (`verticais/vendedor/fakes.py`), de onde
nenhum arranque os importa, e o `catalogo_do_piloto()` mantém as cinco entradas
**`declaradas`**.

A razão não é arrumação. Um executor de ensaio registado no catálogo de produção
devolvia um `ToolResult` `ok` com *facts* que nenhuma loja tem, e o validador de
citação **aceita-os** — são *facts* de uma tool, que é exactamente o que ele
exige. Era abrir no sítio mais caro o buraco que o ADR-007 existe para fechar.

O credor das cinco passa de `KAM-031` para o ticket que liga cada backend:
**KAM-061** (o índice), **KAM-043** (preço e stock), **KAM-046** (o carrinho e o
pedido) e **KAM-044** (o estado da encomenda). São quatro e não os três que os
Detalhes Técnicos nomeiam — o `get_order_status` lê o `orders_mirror`, que é o
KAM-044.

### O que a revisão adversarial mudou, e a classe de defeito que ela nomeia

A `analises/ANALISE-34` reprovou o ramo com seis *must fix*, e **três eram
dinheiro**. Os três tinham a mesma forma — um mecanismo existia, a bateria
passava, e o caso que o quebrava não estava no conjunto —, mas o primeiro nomeia
uma classe que este serviço vai encontrar outra vez:

**Um argumento inventado não é um número afirmado, e a camada de citação não o
vê.** O `quantidade_pedida` (hoje `ler_quantidade`) lia qualquer número de um ou dois dígitos no texto do
cliente, pelo que «quero comprar a camisa azul **número 5**» dava um carrinho de
cinco camisas. O total que sai disso é um *fact* do backend, com proveniência
perfeita: o `validate` confronta o texto com os *facts* e **tudo bate**. O erro
está no argumento que o nó escolheu, e nenhuma barreira do ADR-007 olha para esse
lado. A regra passa a ser a mesma que o KAM-032 pagou para as palavras de número:
um número só é quantidade quando uma palavra o reclama (`quero N`, `N unidades`),
e dois candidatos a discordar **perguntam-se** (KAM-426: até ali voltavam a um).

**O que o KAM-426 acrescenta.** A leitura está em `vendedor/quantidade.py` e tem três
respostas: sem quantidade (é uma, e o resumo di-lo), percebida («200», «duas», «3 dúzias»,
«vinte e cinco»), e dúvida, que pergunta. O resumo que o cliente confirma escreve a
quantidade do *fact* `qty`. Um lote coalescido (§15.1) lê-se inteiro, pelos ids do
`mensagens_do_turno`, e o estado de um pedido consulta-se pelo `numero_publico`, que é o
que o cliente tem. Um lote com «já paguei»
(ou o número de um pedido) e uma compra trata o primeiro e pede que a compra se repita. Acima
de 9 999 unidades por linha (*proposta*; era 99) o cliente ouve-o e pode falar com a loja.
**Só a quantidade, noutro turno**, é a do artigo mostrado por último: «quero comprar carregador» mostra uma
unidade, e «2 unidades» um minuto depois corrige o carrinho, sem pesquisar. Uma palavra do nome
do artigo volta a pesquisar («perfume 212» não é o «Perfume 100»), «mais 2» pergunta, e depois da
encomenda criada não se propõe outra. Só com a flag da jornada, que é quem guarda o último artigo.
**Limites:** um número sozinho numa segunda mensagem do mesmo lote («camisa azul», «38») pergunta-se, porque
pode ser o tamanho; as verticais Serviços e Dono continuam a ler só a última
mensagem do lote, e um carrinho leva um artigo: «2 camisas e 3 calças» pergunta.

**Uma mensagem sem texto não repete a frase anterior (KAM-481).** Só uma `text` traz `message_id`, e por isso uma imagem ou um
documento do cliente entravam com a janela vazia: os nós liam nela a última frase escrita e cumpriam-na outra
vez. Uma imagem com «quero comprar uma camisa azul» no carrinho juntava outra camisa. Agora o `turno.py` diz ao grafo que não há
nada que ler (`input_kind` `sem_texto`), e ele pede que se escreva. Com uma encomenda por pagar, a imagem pode ser o comprovativo:
o texto diz para escrever «já paguei». Uma reacção ou um autocolante não têm resposta, e contam-se em
`agr_turns_total{outcome="ignorado"}` (`tecnica/01` §5.4). Num lote com uma mensagem escrita, decide a escrita. Vale nas três verticais.
Uma localização continua a servir de morada quando a entrega a espera (KAM-395); fora disso, o `ingest` dá-lhe o mesmo `sem_texto`.
Uma imagem que o CHR guardou (KAM-384) traz o `asset_id`, que fica no estado só nesse turno: a resposta diz que a imagem chegou e que o
assistente não a vê, com «Procurar produto» e «Falar com um colega». Com um pedido por pagar, diz que uma imagem não confirma o
pagamento. Com legenda, o turno é de texto, e a legenda é a frase do cliente. Uma legenda que não pede nada («segue
o comprovativo») tem a mesma resposta. Num lote só chega ao estado a referência da primeira imagem. As de um álbum chegam uma a uma,
porque cada uma espera pela descarga, e cada uma pode calhar a uma réplica: as que começam até 30 s depois do turno que respondeu à
primeira não têm outra (`INTERVALO_DO_ALBUM_S`, *proposta*), e contam-se como `ignorado`. Essa hora vive no *checkpoint* (`imagem_em`).
«Com um pedido por pagar» pergunta-se ao COM, e só quando a conversa ficou em `awaiting_payment` (KAM-508): a encomenda paga-se e
entrega-se fora da conversa. Sem resposta do COM em 1,5 s, fica o texto do pagamento, que serve também a quem já pagou. A resposta à imagem não tapa a pergunta que estava no ecrã: «o segundo» ainda é da lista.
A pergunta da entrega fica de pé mais um turno. Um «sim» a uma oferta anterior (falar com um colega, apagar os dados, cancelar) não:
depois de uma imagem tem de se voltar a pedir.

**Uma queda curta do COM ou do IDX não entrega o cliente a uma pessoa (KAM-459).** Se o `propose_cart` ou a
pesquisa do `cart_build` der `UPSTREAM_*` também na repetição, o cliente lê que o sistema não respondeu e que
pode escrever daqui a pouco, com o botão para falar com um colega; a conversa fica em `bot`. O que decide é o
tempo desde a primeira queda da conversa (`state.queda_do_carrinho`), e não o número de mensagens. Aos três
minutos (`TOLERANCIA_DA_QUEDA_S`, *proposta*: o dobro, arredondado, dos 92 s que o `com` esteve parado numa
instalação) a aresta 22 passa a conversa a uma pessoa, com o motivo `upstream`. A queda acaba quando o COM responde a uma proposta, ou com
a passagem a uma pessoa. O artigo pedido fica lembrado com a jornada ligada, e o «quero esse» seguinte é ele; se
eram várias unidades, a quantidade pergunta-se outra vez. **Limites:** a passagem só se abre quando o cliente
escreve outra vez; com o carrinho de várias linhas e um carrinho à espera, uma queda do COM guarda-o e di-lo
(`CARRINHO_POR_ACTUALIZAR`), sem contar para a passagem; e o `create_order` não muda: uma queda depois do «Confirmar» continua a ir a uma pessoa (KAM-440).

**O carrinho de várias linhas (KAM-392, atrás de `KAMBA_CARRINHO_DE_VARIAS_LINHAS`, desligada).** Com a
flag, o `cart_build` passa por `vendedor/linhas.py`: um artigo novo junta-se, o mesmo soma, e o resumo leva
três botões, «Confirmar», «Mudar carrinho» e «Cancelar» (decisão do fundador de 2026-12-23). O do meio abre uma
lista com continuar, alterar, remover e falar com um colega. Cada alteração
propõe o carrinho inteiro ao COM, que recusa **por linha**. Se houver recusas, propõe-se outra vez só o
que ficou, para o `cart_id` do botão ser o do que o cliente vê. Quatro regras que não se vêem no caminho feliz:

- **Um turno repetido** parte das linhas de antes dele (`cart.antes`), mas a identidade compara-se com a do
  *checkpoint*. Se o preço ou o stock mudou entre as duas voltas, o botão da primeira recusa-se.
- **Uma encomenda que pode ter nascido não se propõe outra vez.** Se uma volta do `create_order` caiu e a
  seguinte recusou, trata-se como a queda. O COM lê o recibo antes de medir o stock (KAM-451), e só numa janela
  estreita recusa uma encomenda a nascer; os limites estão no ticket.
- **«Tira a camisa» e «não quero o perfume»** tiram uma linha, e «finalizar» mostra o resumo. Nenhuma
  encomenda se cria por texto. As frases estão em `frases_do_carrinho.py`, por regras, sem modelo.
  A guarda de entrada corre antes delas e o classificador vê a frase sem a conversa: se ele responder
  `out_of_domain` a uma destas frases, ou ao número que responde a «quantas unidades?», valem as regras.
  Injecção, abuso e assunto sensível continuam a mandar.
- **Um número sozinho** é do último artigo falado; se o COM recusou mais do que um, não é de nenhum.

**Limites:** uma mensagem com dois artigos novos pergunta, como antes; o preço que mudou diz-se sem nomear a
linha; e a lista de quantidades vai até dez, acima disso escreve-se o número.

**O tradutor de escolhas (KAM-458, atrás de `KAMBA_TRADUTOR_DE_ESCOLHAS`, desligada).** Cada pergunta do
Vendedor declara-se em `vendedor/perguntas.py`, e o `escolhas.py` decide se sai em texto, botões ou lista. O
`compose` só dá o nome e as opções; um bloco montado à mão, ou uma pergunta por declarar, falha no
`test_escolhas.py`. Com a flag, a resposta **escrita** volta à opção que o cliente tem no ecrã:

- **As opções lêem-se da `agent_replies`**, da última resposta com opções da conversa, dentro do prazo do carrinho.
  Serve também para as mensagens por evento. Se ainda não foi entregue, nenhuma conta, nem a de antes. É uma leitura por mensagem
  escrita; se falhar, o turno segue sem ela.
- **Regras primeiro.** Contam o rótulo inteiro, a posição («o segundo») e, com «o» ou «a» antes, uma parte do
  nome («a azul»). «Camisa» sozinho continua a pesquisar. Se casam várias, mostram-se essas, sem adivinhar.
- **O modelo só desempata** com os classificadores ligados: vê letras, não ids, e uma letra que não foi oferecida é «nenhuma».
  Nunca confirma, cancela ou tira um artigo do carrinho.
- **«2» com um artigo à vista são duas unidades**, e «quero 2» também. «2» sozinho só é a segunda opção sem
  artigo à vista. Se o número está também num nome («o 3», com «Arroz de 3 kg» na lista), mostram-se os dois.
- **Um `confirm:*` e um `aceitar_orcamento:*` só se escolhem por toque.**
- **A quantidade leva o artigo no id** (`qty:{sku}:{n}`), e um toque numa lista antiga compra o artigo dela.
  Um `sku` que não cabe num id (com espaço, por exemplo) fica sem lista, e pede-se o número por escrito.
- **Um artigo sem quantidade garantida leva uma lista fixa**, de 1 a 5 (KAM-679). O COM não diz quantos há, e a
  lista é a mesma com um ou com novecentos: parar no que há era dizê-lo (KAM-334). Quem pede mais do que há recebe
  uma lista até um abaixo do que pediu, ou, com outro artigo no carrinho, a frase que manda escrever o número.

Acima de 1 024 caracteres, o máximo da Meta com botões, as mesmas opções saem em lista e o texto vai inteiro. Vale sem a flag.
**Limites:** uma frase como «o mais barato», que as regras não lêem e o classificador de guarda dá por fora de âmbito, não chega ao desempate;
e uma imagem com botões e mais de 1 024 caracteres sai como antes, porque a base recusa imagem com lista.

**O carrinho guardado (KAM-393, atrás de `KAMBA_CARRINHO_GUARDADO`, desligada; só vale com o de várias linhas).** Cada mudança do
carrinho guarda-se no COM (`carrinhos_guardados.py`), e passada a meia hora do *checkpoint* é de lá que ele volta
(`vendedor/guardado.py`). Volta com uma saudação, com «o meu carrinho», com um botão antigo do carrinho e com um «Confirmar» já
vencido, que **mostra e não cria**. Nunca se mostra o que se guardou: as linhas vão ao `propose-cart`, e o resumo leva o preço, o
stock e um botão de agora. O que já não se vende sai, com a razão dita. Se o cliente encomendou depois de lhe mexer, não volta.

- **Quem saúda e pede outra coisa** recebe a outra coisa. Se juntar um artigo, começa um carrinho novo, que substitui o
  guardado, e di-lo (`CARRINHO_SUBSTITUIDO`).
- **Quem responde ao lembrete por escrito** («sim quero», «não, obrigado») é lido como se tocasse no botão, só com o lembrete a ser
  a última coisa que recebeu. Nenhuma encomenda se cria por texto.
- **«Larga o carrinho»** larga o que está à vista ou o guardado. «Não quero essa», sem carrinho à vista, não larga nada.
- **O ponto de levantamento e o meio de pagamento** não se guardam: ao voltar perguntam-se outra vez. Um toque antigo num
  ponto traz o carrinho com esse ponto; um toque antigo em «como quer pagar?» mostra-o e não cria.
- **Guardar nunca tira a resposta.** Com o COM em baixo o carrinho da conversa continua bom, e a mudança seguinte volta a guardar.
- **«Esvaziar carrinho»**, no lembrete, larga o carrinho desse lembrete. Se o cliente já tem outro, mostra-lhe esse. Com o COM em baixo
  não diz que largou, e com a encomenda por verificar diz isso.
- **«Quer pedir?»** (KAM-471) responde-se com a mesma palavra: «pedir», «sim, quero pedir 2» ou «quero pedir a camisa azul», no
  princípio da mensagem, são uma compra. «Pedir ajuda», «a factura» e «10% de desconto» não são, nem «acabei de pedir 2».

**Os filtros do pedido (KAM-386, atrás de `KAMBA_FILTROS_DA_PESQUISA`, desligada).** «Frigorífico Samsung até 500 mil» filtra pela marca
e pelo preço, e não só por palavras. Os filtros saem da pergunta dentro do `search_catalog`, sem LLM e só com o que a loja escreveu nos
seus produtos; o desenho está no `tecnica/05` §5.1 e §6.3.

- **Quando nada cumpre tudo**, a resposta diz primeiro o que falhou (`NADA_NESSE_PRECO` ou `NADA_COM_TUDO`) e mostra os mais
  parecidos. O «ver mais» continua a mesma lista sem repetir o aviso.
- **Numa compra**, os parecidos mostram-se com o preço de agora e nenhum vai para o carrinho: quem pede o azul não escolheu o branco.
  O mesmo quando o pedido só casa pela descrição: quem quer um iPhone não pediu a capa «para iPhone». A quantidade dita nesse
  pedido não se guarda, e volta a perguntar-se depois da escolha.
- **Se a loja não responder**, não se anuncia uma lista que não se mostra; se todos os parecidos estiverem esgotados, diz-se que não há.
- **O que casa com um filtro passa o limiar da pesquisa**, mesmo atrás de muitos parecidos.

**O artigo escolhido e a ficha dele (KAM-388, atrás de `KAMBA_FICHA_DO_PRODUTO`, desligada; só vale com a jornada e o tradutor de
escolhas).** Mostrado um artigo só, a resposta acaba em «O que quer fazer?» com até três botões (`vendedor/ficha.py`), e a lista das
quantidades só sai depois de «Comprar».

- **«Comprar»** sai salvo com o stock a zero. Num stock que a loja confirma à mão não há número para a lista, e a quantidade
  escreve-se. Com o preço sob consulta, o lugar dele é o do colega. Com o preço por ler não se pergunta nada, e fica o colega.
- **«Ver detalhes»** só quando a loja tem uma ficha: a descrição, as características e a garantia, lidas no COM nesse turno
  (`ficha_do_produto.py`). Uma leitura que falha tira a opção e não atrasa a venda mais de 1,5 s. Tocado, volta com os outros dois.
  Num artigo sob consulta não gasta o orçamento que já estava oferecido.
- **Escrito vale pelo toque**: «quero ver os detalhes», «mais detalhes», «quero outro produto», «outro», com os botões à vista.
- **«Outro produto»** larga o artigo de que se falava e pergunta o que procura. O carrinho fica.
- **O texto é da loja, e cada linha passa pela guarda de saída com as que já entraram**, para que uma linha com um contacto, ou duas
  que só juntas ela recusa, não calem a resposta inteira.
  Uma linha com o código do produto também não sai. O modelo nunca escreve nem lê a ficha.
- **Publicar pelo Catálogo AI leva a ficha ao COM**: a marca, a cor, o tamanho, o material e a garantia. Falhar não desfaz a
  publicação, e a importação nunca escreve por cima do dono.

**Limites:** com o modelo em baixo, «Outro produto» mostra o menu. Uma pesquisa com mais páginas em que só um artigo passa o limiar mostra
os botões dele e não o «Ver mais», como já fazia com a lista das quantidades. Um tamanho escrito «EUR 42» é recusado como moeda, e
um preço sem moeda nem «preço» («só 5000») passa. Mudar a política de conteúdos relê o nome dos produtos, e não a ficha.

**A fotografia do produto (KAM-362, atrás de `KAMBA_FOTO_DO_PRODUTO`, desligada).** Um artigo que se mostra sozinho leva a fotografia
dele na primeira mensagem em que aparece (`vendedor/foto.py`): no cabeçalho dos três botões, ou numa mensagem antes do texto quando
não há botões. Com vários artigos e no carrinho não sai nenhuma. A de um artigo não se repete enquanto durar o prazo do carrinho,
mesmo que o cliente fale de outro pelo meio (`fotos_vistas`).

- **O cliente vê uma cópia, e nunca a foto do dono.** Ao publicar pelo Catálogo AI, o AGR grava um JPEG novo, mais pequeno e sem
  metadados, na classe `produto`, e diz a chave ao COM. Vem depois da publicação e espera três segundos no máximo: uma falha
  regista-se (`foto_do_produto_falhou`) e o produto fica à venda sem ela. O dono não lê que falhou.
- **Uma foto com um preço escrito não se mostra**, nem uma que a visão não conseguiu ler, nem a de um rascunho anterior a esta opção: o preço muda e a foto não (ADR-007). O dono
  lê-o no resumo, antes de confirmar.
- **A imagem nunca custa a resposta.** Se não cabe, se o armazenamento ou a Meta falham ou se a leitura demora, sai a mesma
  mensagem sem ela. Uma resposta aprovada no concierge também sai sem ela, porque quem aprovou não a viu.
- **O dono tira-a, põe-na ou troca-a no painel (KAM-606 e KAM-614).** Uma chave tirada não volta, nem pelo botão antigo do WhatsApp, e
  o que já foi enviado fica no do cliente. A imagem nova confere-a este processo, no `POST /internal/painel/fotografia-do-produto`
  (`tls/fotografia_no_painel.py`), com a credencial do painel: as regras são as da publicação, e o que a visão lê é a cópia que o
  cliente vai ver. Quem a põe no produto é o painel, pelo COM. Vinte envios por hora em cada loja, um de cada vez.
  A categoria é a da loja, como na publicação do nome, e a que a visão escreve vai nos textos. O mesmo envio, com a mesma imagem e
  para o mesmo produto, dá o mesmo resultado sem nova leitura, porque o modelo não responde sempre o mesmo.
- **Fora de `prod` só entra o desenho de ensaio** (`DESENHOS_DE_ENSAIO`): uma fotografia verdadeira recusa-se antes da visão.
- **Limites.** Sem o dono a pôr no painel, só tem fotografia o que se publicar pelo WhatsApp com a opção ligada. Uma variante mostra-se sem fotografia.
- **Para reverter o `worker-canal` a uma versão anterior a esta, desliga-se primeiro a opção no AGR** e espera-se que a fila esvazie.
  Um `worker-canal` antigo não conhece a classe `produto`, e a resposta que a leva não sai.

**A revisão final e o pedido refeito (KAM-398, atrás de `KAMBA_REVISAO_DA_ENCOMENDA`, desligada; só vale com o de várias linhas).** O
resumo passa a dizer o subtotal e a taxa, onde se levanta ou entrega, o prazo para pagar de cada meio e que se pode desistir sem
custos enquanto não se paga. Numa entrega que a loja deixa pagar em numerário, pede que se avise antes (KAM-480). O prazo e os valores são *facts* do COM (`tls/condicoes.py`); com a confirmação do dono por fazer, o prazo
não se diz.

- **«Alterar»** substitui «Mudar carrinho» neste resumo e abre uma lista: a entrega (KAM-395), o ponto de levantamento, o carrinho e o colega. Só
  «Cancelar» larga o carrinho. O nome do KAM-394 entra com a segunda parte deste ticket.
- **«Refazer pedido»** vai no aviso de que a encomenda expirou e na consulta dela (`vendedor/refazer.py`, `encomenda_expirada.py`). Traz o
  mesmo carrinho com o preço, o stock e as condições de agora, e **não cria encomenda**. A de outro cliente, a que já foi paga e a que
  não tem nada à venda não se refazem.
- **Quem o escreve sem o botão** recebe o último que expirou. É a volta de quem teve o aviso com a janela de 24 h fechada: esse sai por
  um *template*, sem botão e sem o número.
- **Quem abriu a lista e não quer mudar nada** («não», «deixa estar») volta ao resumo; só «cancelar» larga o carrinho.
- **Outro carrinho à espera** nunca se troca calado pelo pedido antigo: fica, e diz-se.

**Limites:** com o modelo em baixo só os toques o trazem; um COM que falhe duas vezes a um «cancelar» deixa-o guardado, e
ele pode voltar a oferecer-se ou a lembrar-se, com o botão de o largar.

**Os dados do cliente (KAM-394, atrás de `KAMBA_IDENTIFICACAO_DO_CLIENTE`, desligada).** Desde o KAM-673, o carrinho que ia sair com o «Confirmar» pergunta antes ao COM o que falta (`antes_do_resumo.py`): se falta alguma coisa, sai com o total, a pergunta no lugar do botão, e «Alterar» e «Cancelar» por baixo. Se o COM não responde, sai com o botão, e a porta de baixo fica. Um «Confirmar» válido pergunta ao COM o que
falta saber do cliente (`dados_do_cliente.py`) e, se faltar algum campo, a encomenda não se cria (`vendedor/identificacao.py`).
Pergunta-se um de cada vez: o nome, o número («Usar este número» ou «Outro número»), e o que a loja ligou: o NIF, que não se
salta, e o segundo contacto, o email e as observações, que levam «Saltar». No fim volta o carrinho com o botão dele, porque só um
toque encomenda. Quem já respondeu não volta a ser perguntado, a não ser pelas observações, que são de cada pedido.

- **O modelo nunca vê a resposta.** O `turno.py` tira-a da janela antes de o grafo gravar a entrada e deixa `[dados do cliente]`. O
  valor vive só nesse turno (`TEXTOS_POR_GUARDAR`), nenhuma frase o repete, e o COM não o devolve. A `platform.agent_messages`
  guarda a mensagem, como todas, com a retenção dela.
- **Quem quer outra coisa segue o caminho dela.** «Cancelar», «falar com um colega», «ver carrinho» ou outro artigo não são o nome de
  ninguém: a pergunta fecha-se, e o «Confirmar» seguinte volta a fazê-la. Uma pergunta sobre a loja responde-se e não a fecha.
- **Quem pergunta «para quê?»** recebe a razão e a pergunta outra vez. No nome e no NIF vai com o botão de um colega.
- **O que chega em bocados** junta-se: «Ana», «Maria», «da Costa» é um nome; de dois nomes inteiros vale o último, com aviso; o número
  escrito no mesmo lote já não se pergunta. O que não se usou diz-se.
- **O que chega tarde**, passada a hora ou já noutro assunto, só se guarda se não puder ser outra coisa (`_inequivoca`): um nome de
  duas palavras que comece por um da lista, um NIF, um email, um telefone. Nunca fica na conversa.
- **Quem recusa o nome, o número ou um NIF exigido** fica a saber que o pedido ainda não ficou registado, e pode escrever ou falar com um colega. O
  carrinho fica.
- **O COM em baixo** não avança nem encomenda: diz-se que não se guardou e pede-se a resposta outra vez.
- **«Apaguem os meus dados»** pergunta primeiro, com dois botões. O «sim» só regista o pedido de eliminação do titular: quem apaga é o
  `onboarding-lote` (KAM-576).
- **«Quero uma cópia dos meus dados»** (KAM-576, atrás de `KAMBA_COPIA_DOS_DADOS`, desligada) regista o pedido e responde com a marca
  `[endereço da cópia]`. O endereço põe-no o envio, à saída para a Meta, e dura cinco minutos: o AGR, o modelo e a memória da
  conversa nunca o têm.

**Limites:** a pergunta vence ao fim de uma hora, e até lá «camisa azul», escrito a seguir a «como se chama?», é lido como um nome;
um nome raro que chegue depois dela segue como uma mensagem qualquer; e uma nota de voz transcrita não passa pelo `separar` (a
transcrição ainda não está ligada).

**A ajuda quando a pesquisa falha (KAM-387, atrás de `KAMBA_AJUDA_NA_PESQUISA`, desligada; só vale com a jornada, o tradutor de
escolhas e os filtros do KAM-386).** O cliente nunca fica sem nada para tocar: recebe uma lista, e a última linha é o
colega. É o `vendedor/ajuda.py`, chamado pelo `retrieve`, pelo `tools_read` e pelo `cart_build`, sem nó nem aresta novos.

- **Sem resultados**, até três categorias da loja, com a que o pedido nomeia à frente. Tocar numa pesquisa o nome dela. Uma pergunta
  por fazer («qual deles?», «em kwanzas?») e uma falha nossa não são «não há», e respondem como sempre.
- **Com tudo esgotado**, até três artigos da mesma categoria, com o preço e o stock lidos nesse instante, por baixo do que falta; sem
  nenhum, as categorias. Havendo um com stock na resposta, é a lista de sempre. Nunca se diz quantas unidades há.
- **Numa compra**, o mesmo, e nada vai ao carrinho. Quem pede mais unidades do que há ouve só isso, e com um carrinho aberto a
  resposta é a do carrinho.
- **A referência** (`sku`) escrita por inteiro mostra só esse artigo. Sozinha numa mensagem, ou com a palavra «referência» e sem falar
  de pagar, vai direita à pesquisa, porque o modelo podia dá-la como fora de assunto. Só se a loja tiver esse artigo: um código de
  pagamento, uma hora e um telefone têm a mesma forma, e seguem o caminho de sempre.
- **O que se escreve a seguir** vale para o que se ofereceu: «quero esse» e «quero 2» são a única alternativa, com várias pergunta-se
  qual, e «2» depois das categorias é a segunda. O esgotado nunca fica lembrado.
- **Uma leitura que falha, ou que demora**, deixa a resposta de sempre. Havendo mais páginas, fica o «ver mais».
- **Quem pergunta o que a loja vende** (KAM-670) recebe todas as categorias dela, e não três, sem ouvir que não se encontrou nada.
  Pergunta-se pela linha «Ver os produtos» do menu, ou por escrito («o que vendem?», «mostra o catálogo»), por regra e sem modelo. Com uma
  só categoria, abrem-se logo os artigos dela. A linha do menu lê-se com o mesmo prazo da retoma, e sem resposta o menu sai sem ela. Uma
  palavra a mais na frase («que produtos têm para bebé?») é uma pesquisa. **Limites:** um artigo sem categoria, ou na `outra`, não se
  descobre por aqui.
- **Os tipos que a loja escreveu** (KAM-668) tomam o lugar das categorias nessa lista, com as palavras dela: «Portáteis», «Impressoras». Um
  artigo sem tipo conta pela categoria. Tocar num pesquisa-o, e quem escreve «portátil» acha um «HP Pavilion 15». O tipo é a característica
  «Tipo de produto» da ficha, escrita no painel ou na coluna `tipo` do ficheiro. Nenhuma loja muda até o escrever. **Limites:** cabem nove
  linhas; um tipo com algarismos procura-se mas não aparece na lista; e num tipo que junta dois, «scanner» traz também as impressoras. Durante
  a instalação, um Pod antigo que receba o toque num tipo não o conhece, e a pergunta repete-se.
- **Quem quer comprar e só disse o tipo** (KAM-668) ainda não escolheu. «Quero comprar um rato», numa loja com vários, mostra a lista deles com o
  «ver mais», e não leva o primeiro. Com um só, ou com o nome do artigo, a compra segue como antes.

**O código de barras (KAM-385, atrás de `KAMBA_CODIGO_DO_ARTIGO`, desligada; só vale com a ajuda na pesquisa).** Quem escreve o código de
barras de um artigo da loja recebe esse artigo, sem ver o código. A referência também se encontra sem os hífenes.

- **Um código é o nome de um artigo.** As regras lêem os números como quantidades, e por isso, só com a flag, o `com_codigos` põe uma
  palavra no lugar do código antes de elas lerem. «quero 2 do 4006381333931» compra duas desse, e nunca do artigo que estava à vista,
  também se o código estiver mal copiado: aí ouve que não há.
- **O que não é um código:** um telefone com o 244, uma data, um valor e um IBAN. E uma mensagem que conta outra coisa («o … veio
  rasgado») segue o caminho de sempre, com o código dentro.
- **Limites.** Um em cada dez códigos de 13 ou 14 algarismos passa no teste dos cartões, e o cliente ouve que não envie dados de cartão;
  escrito com os espaços que vêm por baixo das barras, passa. «mais 2 do …» sem verbo mostra o artigo e pergunta quantas. «tira o …»
  pergunta qual, como já perguntava.

**As variantes (KAM-389, atrás de `KAMBA_VARIANTES`, desligada; pede a `KAMBA_FICHA_DO_PRODUTO`).** Um produto com cores ou tamanhos
nunca se compra por si: compra-se uma combinação, que no COM é um artigo com `sku` próprio. Antes do carrinho lêem-se as combinações
(`/internal/product-variants`) e pergunta-se um eixo de cada vez, com o `var:{sku}:{eixo}:{valor}`. A escolha a meio vive em
`state.variante` (dicionário §3.148), presa ao produto e ao prazo do carrinho.

- **Quem recusa é o COM.** Uma leitura que falha repete-se uma vez; depois nada se adiciona. Um produto por escolher que chegue à
  proposta volta como `VALIDATION_ERROR`, e o Vendedor pergunta então o eixo.
- **Um número pode ser um tamanho.** O `ler_valores` corre antes da quantidade: antes da cor é quantos, depois dela é o tamanho, e com o
  nome do eixo é sempre o tamanho. Quem mexer nele corre a classe `TestORevisorMediu`: «preto 42» comprava 42 unidades.
- **O que se recusa não se escolhe**, e um assunto diferente segue o caminho dele com a escolha guardada.
- **Limites.** Várias combinações numa frase fazem-se uma de cada vez. «quero também a preta», sem o nome do produto, não se entende.

**A mudança que a loja propõe (KAM-411; quem liga é a `COM_PAINEL_DE_GESTAO` do COM).** A `order.exception` `v5` traz duas coisas ao
cliente: uma versão nova do pedido por pagar (`correccao_proposta`) e mais tempo para o pagar (`prazo_prolongado`). O texto e os botões
estão em `tls/correccao.py`.

- **Relê-se antes de falar.** Uma proposta retirada, trocada por outra ou de um pedido já pago cala-se; de duas seguidas pergunta-se só
  pela última. Uma proposta que não se lê inteira também não se mostra: aceitá-la era aceitar outra coisa.
- **Só o toque aceita.** O id é o da proposta (`corr:aceitar:{correccao_id}`), e por isso um botão antigo nunca aceita a nova. «Sim»
  escrito mostra os botões outra vez, e a consulta do pedido também. «Não quero» lê-se aqui antes de se ler como cancelar.
- **A quem diz que já pagou não se pergunta**: aceitar cancelava o pedido que ele acabou de pagar.
- **O COM decide, e o assistente diz o que ele respondeu.** Sem resposta, diz que não ficou registado e que se toque outra vez.
- **Limites.** Fora das 24 horas o aviso não sai, por não haver *template*; o cliente vê a mudança quando perguntar pelo pedido.

**Limites:** uma loja sem categorias escritas nos artigos não tem o que oferecer; os artigos da categoria `outra` não têm alternativas;
a referência
tem de vir inteira e sem espaços; «quero a cam-001 e arroz» mostra só a cam-001; duas referências na mesma compra mostram-se para o
cliente escolher; com a flag desligada, tocar numa lista antiga de categorias ainda pesquisa; e as pesquisas pela referência não entram
na latência do IDX. Ler «material de construção» como categoria vale também só com os filtros.

**A pesquisa por descrição (KAM-415, atrás de `KAMBA_PESQUISA_POR_DESCRICAO`, desligada; pede os filtros do KAM-386).** Quem escreve
«algo para passar a roupa» ou «geleira» recebe os artigos desse tipo, depois de «Pelo que escreveu, pode ser isto:». Corre no
`search_catalog`, a seguir à pesquisa por palavras (`kamba_core/idx/descricao.py`), sem modelo, sem rede e sem gravar nada.

- **Mostra e não compra.** O que se acha assim vai com `so_parecidos`: numa compra sai a lista, e nada entra no carrinho.
- **Também trava.** Numa descrição, um artigo que só partilha uma palavra deixa de sair como certo: «para segurar as calças» já não dá
  calças. Se a lista sabe o que o cliente quer e a loja não tem, não se mostra o que é outra coisa.
- **Quando o cliente diz qual** («feijão preto») e a loja só tem outro, sai «Não encontrei nada com tudo o que pediu».
- **A lista** é o `idx/usos_dados.py`: cerca de 300 tipos, com os nomes e os usos. É *proposta* até dois falantes a reverem.

- **Saúde.** Um sintoma não traz um medicamento: um medicamento só se acha pelo nome. Quem fala de uma alergia, de uma gravidez ou de um
  acidente não recebe palpites, e o artigo que traz no nome aquilo a que é alérgico não se mostra.
- **O modelo decide primeiro.** Só quando nem as regras nem um modelo dizem o que o cliente quer, ou o modelo responde «outro», é que a
  lista manda a mensagem à pesquisa, e nunca uma queixa («a capa que comprei veio partida»). O «humano» do modelo manda sempre.
- **O «fora de assunto» da guarda cede à lista**, como já cedia ao carrinho (KAM-392). Injecção, abuso e assunto sensível não cedem.

**Limites:** o que a lista não conhece pesquisa-se como antes; um nome da lista com um erro de escrita não se lê; só há uma página,
sem «ver mais»; e a leitura tem 500 ms no máximo, depois dos quais fica a pesquisa por palavras.

**O que se sugere a quem junta um artigo (KAM-413, atrás de `KAMBA_SUGESTOES`, desligada; pede os filtros do KAM-386, a jornada, o
tradutor de escolhas e o carrinho de várias linhas).** Uma vez por carrinho, a resposta ao artigo que entrou leva até três produtos da
loja numa lista, com o preço, e «Não, obrigado» no fim. É o `vendedor/sugestoes.py`, chamado no fim do `cart_build`, sem nó nem aresta novos.

- **A lista toma o lugar do «Confirmar» nessa resposta**, porque uma mensagem da Meta leva uma só acção. O total e as linhas saem na
  mesma. «Não, obrigado» traz o carrinho com o que falta: a modalidade, o ponto ou o «Confirmar».
- **Tocar num produto** abre-o, com «Ver o carrinho» no lugar de «Outro produto». O carrinho não muda até se escolher uma quantidade.
- **Uma recusa escrita fala da sugestão, e nunca do carrinho** (`leitura_da_sugestao.py`). «Não quero», «não quero o cinto», «só isso»
  e «deixa estar» seguem com o que lá está, também com um produto sugerido aberto. Só «cancela», «já não quero» e «esvazia o carrinho»
  o largam, e «não quero a camisa» tira a camisa.
- **O que vem ao lado da recusa**, na mesma mensagem ou no mesmo lote, segue o caminho de sempre: um colega, um pagamento, uma
  pergunta, outra compra. Os nós lêem as mensagens sem as cláusulas recusadas, e no estado ficam só os índices delas.
- **«Sim»** abre a única sugestão, e com várias pergunta qual, como «quero os três»; a lista repetida leva o preço de agora. Um número
  é a quantidade do artigo que entrou. Uma morada escrita aqui lê-se como nas perguntas da entrega, e não chega ao modelo.
- **Não sai** numa resposta com outro aviso ou pergunta, num carrinho guardado que volta, num pedido refeito, nem com a loja a dizer
  que não (`carrinho.sugerir`). Fora do modo do bot o AGR não corre.
- **Uma leitura que falha ou demora** deixa a resposta de sempre, e a sugestão fica para o artigo seguinte.

**Limites:** a mesma categoria pode dar um substituto, e não um complemento; e as compras só pesam a partir de três pessoas.

**A encomenda que ficou sem resposta (KAM-440, atrás de `KAMBA_ENCOMENDA_INCERTA`, desligada).** O COM não respondeu ao «Confirmar», e a
encomenda pode existir. O cliente fica a saber como ficou sem escrever nada, e nunca há duas.

- **No turno**, o `create_order` pergunta logo ao COM. Se existe, pede-a outra vez com a mesma chave, o que a devolve, e a confirmação
  leva o número. Se não se sabe, o carrinho fica marcado, a dúvida fica escrita num `conversation.order_uncertain`, e o cliente lê que se
  está a confirmar. Só se o evento não se puder escrever é que a conversa vai logo a uma pessoa.
- **Depois**, o `eventos/incertas.py` pergunta aos 10, 30, 90, 180 e 300 s (*proposta*). Existindo, sai o número. Não existindo, sai que
  não ficou registado, com o «Confirmar» do mesmo carrinho. No último degrau vai a uma pessoa, com a chave da intenção no resumo.
- **«Não ficou» só se diz passados 30 s**, porque o pedido pode vir ainda a caminho; e com um recibo em curso, ao fim de dois minutos.
- **O turno seguinte acerta o carrinho** no `ingest`: tira a marca, ou dá-o por gasto. O consumidor nunca toca no *checkpoint*. O toque no
  «Confirmar» também pergunta antes de criar: se não ficou registado, um preço ou um *stock* que mudou volta a propor-se.
- **Enquanto se pergunta, o carrinho não se troca nem se larga** (até aos 300 s). Quem quer comprar outra coisa lê que o pedido está por
  verificar, e quem cancela lê que não se sabe se há pedido; os dois podem pedir um colega.
- **Com um colega na conversa** vai-lhe uma nota. Com o dono, ou em pausa, espera-se que ela volte até ao último degrau; depois disso, e
  quando a nota não entra por não haver conversa aberta, a dúvida fica nos avisos guardados (KAM-475) e pergunta-se outra vez na volta.
- **Uma só resposta:** outra confirmação do mesmo rascunho cala a dúvida anterior, e um número que já se disse não se repete.

**Limites:** quem cancela a meio da dúvida e vem a ter a encomenda registada recebe o número, e tem de pedir outra vez para a
cancelar; dois contactos que se fundem a meio perguntam com o que confirmou; e a `estado_da_venda` só muda no turno seguinte. **Desligar** a flag não perde as dúvidas já escritas,
porque o consumidor corre sempre que há COM.

**O menu de entrada e a retoma (KAM-383, atrás de `KAMBA_MENU_DE_ENTRADA`, desligada; só vale com a jornada e o tradutor de
escolhas).** Uma saudação sozinha recebe o que ficou a meio, ou uma lista de cinco opções. É o `vendedor/menu.py`, chamado pelo
`safe_reply`, sem nó nem aresta novos. **Uma frase com um produto nunca passa por ele**, seja a primeira da conversa ou a décima.

- **A retoma** lê ao mesmo tempo os pedidos por pagar e o carrinho guardado, com 1,5 s para cada leitura. O pedido vem primeiro, depois
  o carrinho, e «Ver o menu». Os botões são os que já existiam: quem os serve volta a ler tudo. Com um carrinho aberto, o menu
  traz no fim «Ver o carrinho» (KAM-599).
- **Uma leitura que falha ou se atrasa** tira só a parte dela, fica no registo e tenta-se no «olá» seguinte. Se tudo faltar, sai o menu.
- **Só se pede que pague** quando a situação da cobrança (KAM-403) diz que falta pagar, e o prazo não passou. A leitura do KAM-416 não
  chega: uma pesquisa depois do «já paguei» apaga-a. Por isso **conta com a `KAMBA_PAGAMENTOS_INCOMPLETOS`**; sem ela só se oferece o carrinho.
- **A resposta escrita vale pelo toque**: «quero pagar», «sim», «não quero» (larga o carrinho guardado) e «menu». Com um pedido e um
  carrinho, um «sim» pergunta qual dos dois.
- **O texto livre escrito com o menu no ecrã** não vai ao modelo que lê escolhas: «arroz» é uma pesquisa, e não uma das cinco.

**Limites:** cada «olá» separado tem a sua resposta, e só os que chegam no mesmo turno dão uma; com o modelo em baixo fica o menu de
três botões; e «Falar com um colega» sai da retoma quando há pedido e carrinho, e continua no menu.

**Em que ponto está a venda (KAM-416, atrás de `KAMBA_ESTADO_DA_VENDA`, desligada).** No fim de cada turno do cliente, ainda com a
tranca da conversa, o `turno.py` entrega o estado com que o grafo acabou ao `tls/estado_da_venda.py`, que guarda o passo na conversa. Que
passo é decide-o o `vendedor/estado_da_venda.py`, sem mudar nenhum nó nem nenhuma resposta. **Lê-se só pela função
`platform.estado_da_venda`**, que junta a encomenda e quem tem a palavra: o pagamento, a expiração e o colega acontecem sem turno.

- **Um turno que não mexe na venda não escreve**: o horário da loja, um «olá» a meio, o carrinho que expirou. Uma saudação só volta
  ao início antes de haver artigo escolhido, ou com a venda acabada.
- **Depois da encomenda, só um artigo mostrado ou escolhido começa outra venda.** «Quero pagar» e «tem garantia?» não.
- **Uma falha a gravar não chega ao cliente**: a resposta já saiu, fica o passo anterior e regista-se `estado_da_venda`. A escrita tem
  dois segundos, e a que perde o prazo não se grava por cima do turno seguinte.
- **Os vinte estados do documento têm um valor cada um** (KAM-445). A preparação e a saída (KAM-406 e 408) só a função as diz: nenhum
  turno as guarda. `db/tests_agr/test_vinte_estados.py` leva uma compra pelos vinte e falha se aparecer um valor sem estado.
- **Quem volta com um «olá» deixa no registo onde estava** (`outcome` = `retoma`), com o menu de entrada ligado. Lê-se no fim do turno,
  depois de a resposta sair, e não muda o que a retoma oferece: isso di-lo a cobrança (KAM-403).
- **Um passo novo** é uma linha no `PASSO_DO_AVISO`, ou um ramo na função se é a encomenda que o diz. A entrega
  (KAM-395) lê-se do que falta na escolha do carrinho, porque perguntar a modalidade ou a zona não traz aviso.
- **Cada resposta guarda também o passo em que o turno dela ficou** (KAM-663), na `agent_replies.passo_da_venda`: a conversa só tem o
  último, e a sequência diz onde as compras param. Na entrega e nos dados leva a pergunta que se fez (a zona, a morada, o nome).
  Lê-se por loja pela `platform.abandono_por_passo(desde, ate)`, que conta tentativas acabadas: 24 horas sem passo nenhum.
  Enquanto a resposta se envia, a linha dela está presa: o passo tenta-se outra vez depois do turno, e o que se perde fica no registo.

**Limites:** quem pesquisa com o carrinho aberto lê-se como quem pesquisa, e o carrinho continua no estado do grafo; dois contactos que
se fundem ficam com o passo da conversa que sobra, até ao turno seguinte; a vertical de Serviços e o dono não escrevem.
Um nome errado corrige-se escrevendo-o a seguir, enquanto se pergunta o número, ou apagando os dados. O resto da eliminação (conversas,
encomendas) faz-se pelo pedido registado, dentro do prazo interno.

**A entrega ao domicílio (KAM-395, atrás de `KAMBA_ENTREGA_AO_DOMICILIO`, desligada).** Com o carrinho feito, o `cart_build` pede ao
COM o que a loja oferece e pergunta uma coisa de cada vez (`vendedor/entrega.py`): levantar ou receber, a zona com o preço dela, o
bairro se a zona tiver mais de um, e a rua com um ponto de referência, ou a localização do WhatsApp. O que só tem uma resposta não se
pergunta, diz-se. Só com a entrega completa sai o resumo com o «Confirmar»; os dados do cliente (KAM-394) perguntam-se com o carrinho à vista, antes de haver esse botão (KAM-673).

- **O modelo nunca vê a morada, nem ela fica na conversa gravada.** O `turno.py` tira-a da janela antes de o grafo gravar a entrada, com
  o `separar_a_morada`, e deixa `[MORADA]`. O texto vive só nesse turno (`MORADAS_POR_GUARDAR`). O destino escrito («Viana») tem o
  mesmo tratamento, e não se guarda. Se afinal era outra conversa, o `guard_in` repõe o texto na janela.
- **A pergunta da rua sai em texto, e o botão da localização numa segunda mensagem (KAM-505).** O WhatsApp do computador não mostra o
  pedido de localização, e basta a rua escrita. Uma frase que só diz que a mensagem não se vê repete a pergunta (`_DO_ECRA`).
- **O pin completa a morada e não decide a zona.** Quem o guarda é a entrada do canal; o turno só pergunta ao COM se já lá está. Um pin
  antes da zona não se guarda, e diz-se.
- **Cada mensagem lê-se por si** (`vendedor/leitura_da_entrega.py`), e não o lote inteiro. Uma pergunta, «cancelar», «ver carrinho» ou
  outro artigo seguem o caminho deles; se o lote traz também uma morada, ela guarda-se e o resto pede-se outra vez.
- **Um nome solto só responde à pergunta que está aberta**, durante uma hora. O que se diz sem dúvida de um sítio («Rua…, perto de…»)
  completa a morada durante um dia, e a referência acrescenta-se à anterior.
- **«Outra zona»**, ou um sítio que não casa com nenhuma: diz-se que a loja não entrega lá, e oferece-se o levantamento, se houver, e
  um colega.
- **Um bairro de outra zona** muda a zona, porque o preço é o dela, e diz-se antes do «Confirmar».
- **A taxa que mudou, a zona desligada ou a morada que passou do prazo** entre o resumo e o «Confirmar»: não nasce encomenda, e volta o
  resumo com o preço certo, ou a pergunta que falta.
- **O COM em baixo** não avança: diz-se que a resposta não se guardou, e ela pede-se outra vez.

- **O subtotal e a taxa** são as linhas do resumo do KAM-398, também com a flag dele desligada. Tocar num ponto da loja muda para
  levantamento.

**Limites:** «perto da sede do MPLA» é tratado como assunto sensível antes de ser morada; numa frase só, a compra e a morada não se
separam, salvo «…, e quero mais…»; uma correcção escrita depois de a encomenda existir vai em claro ao modelo, e a resposta oferece um
colega; uma nota de voz transcrita não passa pelo `separar_a_morada` (a transcrição ainda não está ligada); e uma morada escrita
sem nenhuma palavra de sítio, vários turnos depois da pergunta, segue como uma mensagem qualquer.

**«Cancelar» com uma encomenda registada (KAM-460).** O «cancelar», escrito ou tocado, larga o carrinho e lê no COM as encomendas
por concluir do contacto (`Dependencias.encomendas_abertas`, uma porta e não uma *tool*: o modelo não entra). Se houver alguma, o
`safe_reply` diz que continua registada, com até três referências, e oferece um colega. Se o cliente escreveu uma referência, fala-se só
dela, e uma que não é de nenhuma encomenda aberta diz-se que não se encontra. O mesmo vale para a referência escrita sozinha na mensagem
seguinte (`diz_qual_cancelar`): «já paguei o…», «o estado do…» e uma pergunta seguem para a consulta. Se o COM não responder à segunda, diz-se que não se conseguiu
confirmar. Quem receber a conversa até um dia depois lê no resumo `quer_cancelar_o_pedido`, só se o cliente o pediu: um «não quero mais nada»
dá `pedido_de_que_se_falou`, e um «não quero cancelar» apaga a nota. Quando a mensagem traz também outro pedido, ou nomeia um artigo do
carrinho, esse segue, com um aviso antes. **Limites:** a seguir a esse aviso, a referência sozinha vai à consulta; «todos» e «o primeiro» não
escolhem pedidos, e o colega recebe a lista inteira; nada se cancela até ao KAM-399; o aviso não leva a referência, porque o *renderer* não
tem bloco para uma referência opaca (o colega recebe-a); e «quero falar com um colega para cancelar» responde com a verdade e o botão, sem
abrir logo a passagem.

**Tirar ou manter? (KAM-461).** Com a lista «Que artigo quer tirar do carrinho?» aberta, «a azul» e «tira a azul» tiram. «Quero a
azul», «deixa a azul» e «a azul não» perguntam, em dois botões. Fora da lista, a mesma pergunta sai quando a frase manda tirar mas
fala dos outros ou de ficar com este («não tires a azul», «tira tudo menos a azul», «fico com a azul, tira as outras»). «Não quero tirar
nada» mostra o carrinho. Vale com e sem o tradutor de escolhas.

**A nota ao colega (KAM-509).** A nota privada que a loja lê no Chatwoot diz o motivo numa frase (`nota_do_colega.py`), e não em códigos. O
`pedidos_para_o_colega` lê no COM os pedidos do cliente e diz o número e o ponto de até três por concluir, ou o último fechado. Não lê o `stage`, que
não sabe o que a loja fez entretanto. Com o COM em baixo, a passagem abre na mesma e a nota manda ver no painel. Nunca leva o texto do cliente (§6.4).

**A consulta das encomendas (KAM-409, atrás de `KAMBA_CONSULTA_DA_ENCOMENDA`, desligada).** «A minha encomenda?»
sem dizer qual, ou o toque em «O meu pedido», mostra as encomendas por concluir do contacto nesta loja
(`vendedor/encomendas.py`), em vez de pedir a referência:

- **Uma só mostra-se logo**, com o número, o estado e o total. **Várias saem em lista**, com as por pagar primeiro, até
  cinco; se houver mais, o texto di-lo, e a referência escrita chega às outras.
- **«Ver como pagar» só num pedido `aguarda_pagamento`.** Volta a mostrar a cobrança que já existe (a referência
  Multicaixa, ou as instruções da conta), lida nesse instante. Não cria outra. **Passado o prazo, di-lo logo na lista e
  no pedido**, só com o botão do colega (KAM-471); em numerário não há prazo.
- **O «paguei» com dois ou mais por pagar** mostra essa lista no lugar da pergunta escrita. O toque declara o pagamento
  desse pedido; se a cobrança não for das que se declaram, mostra o pedido, sem voltar a oferecer o pagamento a quem
  diz que pagou. Escrever «o segundo» ou «paguei o segundo» vale o mesmo, só enquanto a pergunta estiver por responder.
  «Paguei os dois» recebe «um de cada vez». Um algarismo solto é a posição, nunca um pedaço da referência.
- **O número que volta num toque procura-se nas encomendas deste contacto.** O de outra pessoa é «não encontrei».
- **As concluídas não aparecem**; perguntar por uma pela referência responde como antes.

**Limites:** lêem-se vinte, e uma encomenda paga conta como por concluir até a loja a dar por entregue. O ponto de
levantamento entra com o KAM-406. Cancelar uma pede-se por «cancelar» (KAM-399, mais abaixo).

**O comprovativo da venda (KAM-407, atrás de `KAMBA_COMPROVATIVO_DA_VENDA`, desligada).** Quando a encomenda fica paga, a
confirmação ao cliente leva na mesma mensagem o que ele comprou, a entrega, o total, o valor recebido, o meio e a hora de Luanda
(`tls/comprovativo.py`; dicionário §3.123):

- **Não é um documento fiscal, e di-lo** (a confirmar por parecer). «Recibo» é um documento com regras próprias no Decreto Presidencial
  n.º 71/25: a palavra só aparece na ressalva, e não há numeração nem imposto. A loja continua obrigada a emitir o que a lei lhe pede.
- **Sai do que a encomenda guardou quando nasceu**, e não do catálogo: um produto apagado mantém o nome. Uma linha sem nome diz «Artigo».
- **As contas têm de bater.** Se a soma das linhas com a taxa não for o total, ou um valor não se ler, o comprovativo não sai e a
  confirmação sai como antes. O motivo fica no registo (`outcome=comprovativo`), sem valores.
- **Vai com o aviso, e não à parte**: herda a chave, as repetições, a fila de mortos e os avisos guardados (KAM-475). Uma encomenda só
  passa a `paga` uma vez, e por isso há um `order.paid` e um comprovativo.
- **Guardado, não se perde.** Se a conversa estava com um colega, o aviso de pago com comprovativo sai na volta antes de um «pronto para
  levantar», e são duas mensagens em vez de uma. Com o pedido já adiantado ou entregue, diz «O pedido está pago.», e não que se vai preparar.
- **O valor recebido é o que a loja confirmou.** Numa conta manual paga em partes ou acima do total (KAM-403), pode passar o total.
- **«Quero o comprovativo» leva à consulta do pedido**, que o oferece no botão «Ver comprovativo». Sem nenhum pedido por concluir, mostra
  o pago mais recente. Um colega, uma compra ou uma pergunta sobre a loja na mesma mensagem vêm primeiro. Sem a
  `KAMBA_CONSULTA_DA_ENCOMENDA`, a conversa pede primeiro o número. O pedido de outra pessoa responde como um que não existe.

**Limites:** fora da janela de 24 horas sai só o *template* `order_paid`, sem valores, ou nada enquanto ele não estiver aprovado. Um artigo
em falta que se resolveu depois do pagamento continua na lista: o comprovativo prova o que se pagou nesse dia. Com o reembolso pedido ou
feito, deixa de se mostrar. A nota ao colega corta aos 4 000 caracteres, e com vários comprovativos longos o fim pode ficar de fora. Um
aviso de pago que ficou por avisar cala-se quando outro do mesmo pedido chega ao cliente: o comprovativo pede-se na conversa.

**O ponto de levantamento (KAM-397, atrás de `KAMBA_PONTOS_DE_LEVANTAMENTO`, desligada).** Quem decide é o COM, na
mesma ida do `propose-cart` e do `create-order`; o Vendedor pergunta e mostra:

- **Um ponto não se pergunta, diz-se.** O resumo e a confirmação levam o nome, a morada, o horário e a previsão. Com
  vários, a lista traz a morada curta e as horas de hoje no detalhe, e só depois da escolha aparece o «Confirmar».
- **Trocar de ponto é tocar noutro na lista**, mesmo antiga. O botão anterior deixa de valer.
- **Um ponto desligado depois de escolhido volta a perguntar-se**, mesmo que só reste um: o cliente viu outra morada.
- **Com o stock repartido por pontos, só se mostram os que têm o carrinho inteiro** (KAM-391). Se o escolhido ficou sem um
  artigo, sai a lista dos outros. Se nenhum o tem todo, a mesma mensagem leva a lista de mudar o carrinho, com a entrega ao
  domicílio quando se pode escolher.
- **Um dia que o dono marcou vale mais do que o da semana** (KAM-474). «Hoje» e a previsão contam com ele, e por baixo do
  horário sai «Fechado a 25 de Dezembro» nos sete dias seguintes.
- **A morada nunca passa pelo modelo.** Cada linha é um *fact* `store_line` inteiro (dicionário §3.97), e a guarda de saída
  só deixa passar o número da linha do contacto.
- **Uma queda do COM continua a ser a do KAM-459.** Se só a leitura do ponto passar o prazo, a encomenda não nasce, o cliente
  sabe-o, e o botão volta. Antes do «Confirmar», sai «Ver o carrinho» (`cart:abrir:`), que lê os pontos outra vez (KAM-471).

**Antes de a ligar num ambiente, conta-se quem ela calava.** Uma loja sem ponto nenhum deixa de poder registar encomendas, e o
cliente fica com o botão do colega (é a linha «Permanente» do ticket). Em `staging`, o `k3s_staging levantamento` dá essas lojas
no passo «as lojas com ponto»; noutro ambiente corre-se a mesma consulta, e só se liga com a lista vazia:

```sql
SELECT t.id FROM platform.tenants t
 WHERE t.estado IN ('ativo', 'restrito')
   AND NOT EXISTS (SELECT 1 FROM platform.pickup_points p WHERE p.tenant_id = t.id AND p.activo);
```

**Limites:** nada na máquina trava ligar a flag com lojas nessa lista; escrever só «Talatona» é uma pesquisa, salvo se o classificador ligado o desempatar.

**O meio de pagamento (KAM-400, atrás de `KAMBA_MEIOS_DE_PAGAMENTO`, desligada).** Quem sabe que meios há é o COM, que os
devolve no `propose-cart` e os confere no `create-order`:

- **Com um só, usa-se e diz-se** no resumo. Com vários, o «Confirmar» pergunta «Como quer pagar?», em botões até três e em
  lista com quatro, e **é o toque no meio que cria a encomenda** (`meio:{meio}:{cart_id}`). Escrever o nome de um meio mostra
  os botões outra vez: por texto não se cria nada.
- **Um meio desligado entretanto não cria**, e mostram-se os que há. Se o preço também mudou, volta primeiro o «Confirmar».
- **Mudar de ideias é tocar noutro botão da mesma pergunta**, ou no «Mudar pagamento» da consulta do pedido
  (`forma:{numero_publico}`). O COM grava a escolha e o serviço de pagamentos troca a cobrança; aqui só se diz que os dados
  anteriores já não servem, com o «Ver como pagar» ao lado: quem muda e volta atrás antes da troca não recebe outra
  mensagem. Entre a escolha e a troca, os dados do meio antigo não se mandam. Depois do «paguei», ou com a cobrança vencida,
  já não se muda.
- **Só uma frase que é o nome de um meio responde à pergunta** («por transferência, por favor»). «Transferência feita» e «qual
  é o IBAN?» seguem o caminho de sempre, e depois de encomendar a pergunta acabou.
- **Se a primeira tentativa criou o pedido e não respondeu**, e o cliente toca noutro meio, diz-se com qual ficou registado e
  dá-se o «Mudar pagamento».
- **Em numerário não sai o IBAN**: a mensagem da cobrança leva o valor e o pedido, e o aviso de pago diz «está pago» sem
  prometer preparar (KAM-471). O prazo só se diz com a `KAMBA_NUMERARIO` ligada, porque só então o pedido fecha nele; é a
  mesma hora em que o «Mudar pagamento» passa a recusar.
- **O aviso de pago leva o pedido, o valor recebido e o estado**, lidos no COM. Sem um dos dois números sai o texto antigo.

A mudança vai por uma porta das `Dependencias` (`meios_da_encomenda.py`) e não por uma tool: nenhum modelo a vê, só um toque
a chama, e o COM confere o contacto. **Antes de ligar a flag num ambiente, contam-se as lojas sem nenhum meio activo**: deixam
de registar encomendas, e o cliente fica com o botão do colega.

**Limites:** o aviso ao dono de que falta um meio é o do painel. O pedido directo ao Multicaixa Express, sem
referência, é do KAM-405. Um carrinho aberto antes de a flag ligar encomenda sem perguntar o meio, e
cobra-se pela regra antiga; dura o que durar o carrinho.

**O dinheiro recebido pela loja (KAM-401, atrás de `KAMBA_NUMERARIO`, desligada; a mesma no `pay`).** Num pedido em
numerário, o dono escreve «<número do pedido> <valor>» e a cobrança confirma-se, com ou sem o «paguei» do cliente
(`tls/pagamento_manual.py`, `numerario_do_pedido`):

- **Sem o «paguei», o número é obrigatório.** Um valor solto só responde ao que já se perguntou ao dono.
- **Um valor errado não estraga nada**: a cobrança fica como estava, e o dono escreve outra vez. O pedido já pago, ou fechado
  por prazo, diz-se.
- **Uma frase não confirma, mas também não se perde.** «Recebi 25000 do pedido X» leva a forma certa em vez do fora de âmbito;
  «Pedido X 25 000» e «25000 X» confirmam.
- **Quem o pode dizer** é quem está na `payment_confirmers`, e nunca quem comprou. Acima do limiar da loja, a cobrança espera
  uma segunda pessoa, e entretanto não expira.
- **O que fica por pagar expira**, 15 minutos depois do prazo que se disse ao cliente. É o `pay` que o faz, para o numerário e
  para a transferência, e o stock volta à venda. Uma cobrança com declaração ou resposta da loja há menos de 24 horas espera.
- **Um «paguei» depois de fechado** ouve que o prazo passou e recebe o botão do colega, durante sete dias.

**Limites:** nenhum caminho de produção escreve a `payment_confirmers`, só as sementes de `dev` e de `staging`: sem uma linha
lá, a confirmação recusa-se com `sem_confirmador`. Acima do limiar da dupla aprovação (20 000 Kz, *proposta*) só se conclui pelo
WhatsApp com a `KAMBA_SEGUNDA_PESSOA`, em baixo; sem ela a cobrança fica à espera. **O aviso de pedido expirado raramente chega ao cliente**: passadas 24 horas da última mensagem
dele precisa do template `order_expired`, que não tem aprovação registada, e cada um deixa um alerta e uma entrada na fila de
mortos. Um «paguei» falso prende o stock até o dono responder. No painel não se confirma numerário. Entre o prazo e a expiração, a
consulta do pedido ainda o mostra por pagar, e o «Mudar pagamento» recusa. A pergunta pelo valor, quando o pedido é em
numerário, muda também com a flag desligada. **Ligar a flag expira de uma vez as cobranças antigas da conta manual**, cem por
loja e por minuto: contam-se antes.

**O pagamento que não fecha à primeira (KAM-403, atrás de `KAMBA_PAGAMENTOS_INCOMPLETOS`, desligada; a mesma no `pay`, e só com a
`KAMBA_NUMERARIO`).** Vale nos dois meios da conta manual. Quem decide é a base (`platform.pagamento_manual_receber` e as vizinhas,
dicionário §3.117); quem diz em que ponto está é a `platform.cobranca_situacao`, que o COM lê:

- **O dono pode dizer «não recebi»**, sozinho se só há um pagamento à espera, ou com o número do pedido
  (`tls/pagamentos_incompletos.py`). «Ainda não recebi» não recusa nada. A cobrança volta a por pagar e o cliente sabe.
- **Um valor diferente, dito uma vez, é engano; dito outra vez, é verdade.** Abaixo do que falta fica em parte; acima, paga e abre
  um caso de devolução do que sobra (KAM-404). O valor da última parte, escrito outra vez sem o cliente dizer que pagou, também se
  repete: pode ser o dono a insistir, e não a segunda metade. O dono nunca ouve o total nem o que falta: o valor que escreve é a prova de que o viu.
- **A loja que não responde em 23 horas** devolve a cobrança a por pagar. São 23 e não 24 porque a janela do WhatsApp do cliente
  fecha às 24, e o aviso ainda tem de sair. A loja que responda tarde ainda pode dizer o valor, ou que não recebeu.
- **O cliente recebe um aviso com o que pode fazer** (`payment.not_completed`, `pagamento_por_concluir.py`): «Tentar outra vez»
  e «Outro meio» num recusado, «Pagar o que falta» num parcial, «Já paguei» quando a loja não respondeu, e sempre o colega. Os
  números são os da leitura no COM, e um aviso que já não é verdade não sai. «Outro meio» só com outro activo, e nunca depois de a
  loja ter recebido uma parte.
- **Com a conversa num colega, no dono ou em pausa, o aviso fica guardado** (KAM-475) e sai na volta, se ainda for verdade. É um
  assunto à parte, como a referência: um «em preparação» do mesmo pedido não o cala, porque nenhum outro diz quanto falta.
- **Quem pergunta pelo pedido ouve o mesmo**, com os mesmos botões; antes de o cliente dizer que pagou, ouve que o escreva,
  e depois que o pagamento está em processamento (R-165). Num pedido que expirou não há «Tentar outra vez»: há o «Refazer pedido», e se a loja já tinha recebido
  uma parte diz-se que a vai devolver. «Já paguei» nesse pedido fica registado, com o colega ao lado, em vez de propor outra compra.

**Limites:** o aviso só sai com a janela aberta, porque não há *template* para ele; fechada, o cliente fica «por avisar» no painel
e o evento na fila de mortos, com alerta. É o caso provável de uma parte recebida em numerário dias depois do pedido. Um valor acima do
dobro do total nunca se aceita. Dois recebimentos em parte seguidos podem dar dois avisos iguais, com os números do segundo. O dono
não anula uma parte que registou: trata-a com o cliente, e uma linha do extracto do banco igual a essa parte não se associa a ela
(KAM-404). Um pagamento à espera da segunda pessoa, ou retido por um tecto, não tem prazo (KAM-433). «Quanto falta?» sem falar do
pedido segue para o catálogo. O pagamento em parte por referência é do KAM-405.

**Antes de desligar a flag**, concluir os pagamentos que só estas funções sabem fechar. A descida da migração recusa enquanto os houver:

```sql
SELECT c.tenant_id, c.order_id, c.estado FROM platform.payment_charges c
 WHERE c.provider = 'manual' AND c.estado IN ('emitida', 'pendente_confirmacao')
   AND EXISTS (SELECT 1 FROM platform.manual_confirmations m WHERE m.charge_id = c.id AND m.fase = 'confirmacao')
   AND (EXISTS (SELECT 1 FROM platform.manual_confirmations m WHERE m.charge_id = c.id AND m.decisao = 'parcial')
        OR NOT EXISTS (SELECT 1 FROM platform.manual_confirmations m WHERE m.charge_id = c.id AND m.fase = 'declaracao_cliente'));
```

**A segunda pessoa (KAM-433, atrás de `KAMBA_SEGUNDA_PESSOA`, desligada; liga-se com a `COM_SEGUNDA_PESSOA` do `com`).** Acima do
limiar das duas pessoas, o dono confirma e falta outra (`tls/segunda_pessoa.py`):

- **Quem é.** Uma linha activa da `payment_confirmers` com `pode_segunda_aprovacao`. No canal é um contacto como outro: a loja
  tem um só dono, e dar-lhe essa persona abria-lhe a loja inteira.
- **Só a confirmação sai do grafo do cliente.** O `ExecutorDeTurnos` pergunta à porta por cada mensagem, antes do grafo: «<número
  do pedido> <valor>» vai à mesma função da base que o dono usa, e o resto segue como conversa de quem compra.
- **O pedido nunca diz o valor**, e sai só com a janela dela aberta. Fechada, o dono ouve que lhe peça para escrever à loja, e o
  pedido sai nessa altura. No máximo um por dia, por pedido e por pessoa. O desfecho ao dono segue a mesma regra.
- **Um número solto nunca decide**: ela também compra na loja, e um telefone ou uma quantidade não podem confirmar nem recusar.
- **O dono que repete o valor não estraga a confirmação que já deu**: a base rejeitava-o com `mesmo_confirmador`, e o cliente
  tinha de dizer outra vez que pagou. Vale como insistir.
- **Quem comprou, ou disse que pagou, nunca confirma** nem recebe o pedido.
- **Sem segunda pessoa não se vende o que ela teria de confirmar.** O `com` só oferece o Multicaixa Express; sem ele recusa
  antes das instruções de pagamento, com a frase do limite da loja e o botão do colega.

**Limites:** com a conversa dela entregue a um colega, a segunda pessoa não consegue confirmar, e o dono ouve-o. O cliente não é
avisado de um valor recusado. Numa transferência, um valor errado da segunda pessoa fecha a ronda, como o do dono: o cliente volta a dizer que
pagou e o dono a confirmar. Não há lembrete por relógio a quem não responde.

**Um pagamento retido por um limite (`tls/retidos.py`, atrás da mesma flag).** Quem o liberta ou recusa é a operação da KAMBÁ, pelo
acesso de excepção (revisões `0129` e `0142`). O dono ouve o que se decidiu quando escreve à loja, uma vez, e só se entretanto nada mudou na
cobrança. Libertado acima do limiar, o pedido à segunda pessoa sai nessa altura. O cliente de um pagamento recusado ouve o aviso do
`pagamento_por_concluir.py`, com a `KAMBA_PAGAMENTOS_INCOMPLETOS` ligada.

**O registo dela (`tls/registo_da_segunda.py`, atrás da mesma flag).** O dono pede um código no painel e a pessoa escreve «EQUIPA
<código>» à loja, do telefone que vai confirmar. A mensagem nunca chega ao modelo, certa ou errada. O dono é avisado, e só 72 horas
**depois desse aviso** o lote do onboarding a regista, se o aviso saiu mesmo. Com a janela do dono fechada, o aviso sai quando ele escrever, e a espera só
começa aí. O AGR nunca escreve na `payment_confirmers`: chama funções que mudam o estado do pedido (revisão `0127`).

**As confirmações paradas (`tls/confirmacoes_paradas.py`, KAM-495, sem flag).** A operação da KAMBÁ pára a loja, ou uma pessoa, pelo
acesso de excepção (revisões `0139` e `0142`). Quem recusa é a base: o AGR só traduz o motivo `confirmacoes_suspensas`. Quem tenta confirmar
ouve que as confirmações estão paradas e que fale com a KAMBÁ, **sem a razão**, porque pode ser quem roubou o telefone a ler.
Enquanto dura, não se avisa ninguém de um pagamento por confirmar. O cliente que diz que pagou ouve o de sempre.

**O dono que mudou (`tls/dono_novo.py`, KAM-497, sem flag).** O que espera pela loja é de quem é dono agora: a `owner_actions` guarda o
contacto a quem se perguntou, e as leituras já não filtram por ele. O aviso que já saiu ao anterior sai ao novo com chave sua. No
primeiro dia depois da troca o novo ainda não está na `payment_confirmers`: não se lhe pede nada, e o que ele escreve não chega à base,
que recusava e, numa transferência, fazia o cliente ouvir que o pagamento falhou. A resposta diz a hora a partir da qual pode; passada
uma hora dela sem o lote o ter registado, diz que fale com a KAMBÁ.

**A preparação da encomenda (KAM-406).** Sem flag no AGR: só há preparação quando o COM a tem ligada (`COM_PREPARACAO`), e a
leitura da encomenda traz então o campo `preparacao`, ao lado do pagamento (`tls/preparacao.py`):

- **Cada aviso relê a encomenda.** O `order.preparation_changed` só fala se ela ainda está nesse passo. A conferência não se
  diz, e o começo pelo pagamento também não: o aviso de pago já diz em que ponto está.
- **Um artigo em falta pergunta**, com as saídas que a loja activou e o colega. Sem nenhuma activa, a conversa passa a um colega
  pelo HND, com o motivo `artigo_em_falta`, e é o HND que envia a frase.
- **Só um toque escolhe** (`falta:{saida}:{falta_id}`), e o COM confere o contacto. Uma recusa ou uma avaria nunca diz que ficou
  registado.
- **A consulta do pedido repete a pergunta por responder.** É o caminho de quem estava fora da janela de 24 h, porque estes avisos
  não têm *template* e fora dela não saem. **Depende da `KAMBA_CONSULTA_DA_ENCOMENDA`**: sem ela ligada, ninguém repete a pergunta.
- **Quem escreve a saída em vez de tocar** («sem ele», «quero o reembolso», «o segundo») vê os botões outra vez, com o tradutor
  ligado (KAM-458).
- **Com a janela fechada, uma falta sem saídas activas não passa a conversa.** O colega ficava com ela sem o cliente saber porquê,
  e o bot calava-se. Fica na fila de mortos com `sem_template`, e a falta continua no painel.

**Com o Chatwoot em baixo**, o texto espera na base e sai quando a passagem abrir, se a falta continuar por resolver: o HND
pergunta-o ao `POST /internal/handoff-message`, com o `event_id` e o resumo do texto (KAM-476; `docs/hnd.md` §6). Se o AGR não
responder em 8 s, sai o genérico. Com a conversa num colega, no dono ou em pausa, o aviso guarda-se: ver a seguir.

**Cancelar uma encomenda (KAM-399).** Sem flag no AGR: a leitura das encomendas traz o campo `cancelamento` só com a
`COM_CANCELAMENTO` ligada no COM, e sem ele ficam as respostas do KAM-460.

- **«Cancelar» pergunta antes.** Com uma encomenda, a pergunta leva a referência, o total, «Sim, cancelar» e «Manter pedido». Com
  várias, escolhe-se numa lista e a pergunta vem a seguir. Uma já paga pergunta se quer pedir à loja.
- **Só o «Sim, cancelar» cancela**, tocado ou respondido por escrito («sim», «quero», «confirmo»). O escrito só vale se a pergunta
  ainda for a última mensagem que o cliente recebeu, lida da `agent_replies` (`opcoes_abertas.leitor_da_ultima_resposta`). Se
  entretanto saiu um aviso, ou escreveu alguém da loja, o «sim» volta a abrir a pergunta. O modelo não recebe estes ids, e um
  «cancelar» repetido volta a perguntar.
- **Quem só diz «não quero mais nada» não é perguntado.** Ouve que o pedido continua, e que para o cancelar escreve «cancelar».
- **Quem larga um carrinho não é logo perguntado pela encomenda antiga.** Ouve que ela continua registada, com «Cancelar pedido».
- **Quem decide é o COM**, com a encomenda trancada (`cancelamento_da_encomenda.py`). Sem resposta, repete-se uma vez, e depois diz-se
  que não se conseguiu confirmar, com o mesmo botão e o colega. Repetir não cancela duas vezes.
- **A loja é avisada** (`eventos/ao_dono.py`) da encomenda cancelada e do ponto em que estava, ou do pedido de cancelar uma paga.
  **Pelo WhatsApp só com a `KAMBA_AVISOS_AO_DONO` ligada.** O pedido vê-se sempre no painel, no topo das «Encomendas».
- **O cliente ouve a decisão** (`eventos/handlers.py`), se ela ainda for verdade. Fora da janela de 24 horas não sai, por não haver
  *template*: o pedido fica com «Cliente por avisar» no painel.

**A saída e a entrega (KAM-408).** Sem flag no AGR: a leitura da encomenda traz o campo `saida` só com a `COM_SAIDA_E_ENTREGA` ligada
no COM (`tls/saida_da_encomenda.py`).

- **Cada aviso relê a encomenda e compara a versão da entrega.** O `order.delivery_changed` cala-se se a loja já registou outro passo:
  esse traz o aviso dele.
- **Uma encomenda em numerário sai por pagar.** O aviso leva o valor a ter pronto.
- **Uma falha pergunta outro dia**, numa lista dos três dias seguintes em que a loja abre, com as partes do dia que ela declarou. A
  última linha é «Outra altura», que passa a um colega.
- **Sem dias a oferecer, a conversa passa a um colega** pelo HND, com o motivo `entrega_falhada`: a loja não declarou partes do dia, é a
  segunda falha, o cliente não quis receber ou a morada não se encontrou. Quem decide isto é o COM.
- **Só um toque escolhe** (`dia:{numero}:{dia}:{periodo}`), e uma vez por falha. Quem escreve um dia («amanhã de manhã») vê a lista
  outra vez. O segundo toque ouve o dia que já ficou.
- **A consulta do pedido diz onde está a entrega**, e repete a pergunta por responder a quem estava fora da janela de 24 h: estes avisos
  não têm *template*. Depende da `KAMBA_CONSULTA_DA_ENCOMENDA`.
- **«Cancelar» com o pedido a caminho** responde que já saiu e oferece um colega, mesmo por pagar.

**O que a loja pode ter pago e por entregar (KAM-676).** Sem flag no AGR: quem decide é o COM. Quando a loja chega ao limite, a proposta
traz só os meios que se pagam ao receber, e o resumo mostra-os como mostra os outros. Se só na entrega, ou só no levantamento, se paga ao
receber, a proposta oferece só essa modalidade. Sem nenhum meio, a resposta é a do `LIMIT_EXCEEDED`, que
oferece um colega. O cliente nunca ouve que a loja é de risco.

**O cliente diz se recebeu (KAM-675).** Sem flag no AGR: a leitura da encomenda traz `recebeu` dentro da `saida` só com a
`COM_PERGUNTA_SE_RECEBEU` ligada no COM.

- **O aviso de entregue diz que foi a loja que marcou**, e pergunta «Recebeu o seu pedido?», com «Sim, recebi», «Não recebi» e o colega.
- **«Sim, recebi»** grava-se no COM e agradece. Se a gravação falhar, o cliente ouve-o e fica com o colega.
- **«Não recebi»** grava-se e passa a conversa a um colega, com o motivo `reclamacao_grave` e o pedido na nota. A passagem abre-se
  mesmo que a gravação falhe, e o texto diz então só o que aconteceu. Sem colega a quem passar, diz que ficou registado e deixa o
  mesmo botão para tentar outra vez. Um pedido que não é deste cliente não conta como queixa.
- **«Ainda não recebi a encomenda», escrito sem a pergunta à vista**, mostra a entregue que falta confirmar. Com mais do que um pedido,
  por concluir ou por confirmar, o cliente escolhe de qual fala.
- **Vale a última resposta**: quem disse que não pode dizer depois que sim, no mesmo botão.
- **Quem não respondeu não é lembrado.** A pergunta volta a aparecer quando o cliente pergunta pelo pedido, ou escreve que não recebeu,
  enquanto não disser que sim.
- **Fora das 24 horas o aviso não sai**, por não haver *template*. Com um colega na conversa o assistente não lê o toque.

**Os avisos guardados (KAM-475).** Fora do modo `bot`, ou com uma passagem à espera, o assistente não escreve ao cliente. O aviso
de um evento fica na `platform.held_notices`, na transacção que marca o evento como consumido (`eventos/guardados.py`), e o
desfecho é `guardado`. Vale para tudo o que tem `notifica: [cliente]` no `registry/`, sem lista à mão:

**O contacto que se fundiu noutro (KAM-482).** A encomenda fica com o contacto antigo, e a conversa passa para o que ficou. O
`eventos/consumo.py` procura esse antes de tomar a tranca, e o «já paguei» e o passo da venda comparam pelo mesmo caminho
(`contacto_vigente.py`). No COM fá-lo o `contactoVigente` do `orders/consultas.ts`.

- **Com um colega**, a conversa do Chatwoot recebe uma nota privada, pela rota `POST /internal/nota` do HND. É só então que se
  conta `entregue_ao_hnd`. Com o dono ou em pausa não há nota: o painel mostra «Cliente por avisar».
- **Na volta ao assistente**, por qualquer caminho, sai **um** aviso por pedido, com o pedido relido. O que já não é verdade
  cala-se, com o motivo escrito na linha. Se foi uma mensagem do cliente que devolveu a conversa, a resposta dela sai primeiro;
  se foi a loja que a devolveu, o aviso não espera por essa mensagem, que era para o colega (KAM-634).
- **O `conversation.mode_changed` e o `conversation.notice_held` fazem a mesma coisa**: ler o modo de agora, sob a tranca, e agir
  sobre o que está guardado. Por isso a ordem em que chegam não importa.
- **O modo muda entre a decisão e o envio:** o guarda do Outbound cala o aviso, e o consumidor `outbound` volta a guardá-lo. À
  quinta vez (*proposta*) deixa de tentar e fica `por_avisar`.
- **Fora da janela de 24 horas** o aviso não sai, e fica `por_avisar`: sem *template* aprovado, a loja telefona. Com a flag do KAM-553
  sai pela mensagem-modelo dele, em baixo.
- **Um pedido que não se lê não prende os outros.** Os que se leram saem; esse segue a escada sozinho e, esgotada, fica
  `por_avisar`. O colega recebe então uma nota a dizer que veja o pedido no painel.
- **O que um aviso torna escusado:** o fim do pedido cala tudo; um passo da preparação cala os anteriores; o pago não cala o
  «pronto para levantar». A pergunta do artigo em falta e os dados para pagar só os dá o aviso deles, e nenhum outro os cala.
- **Uma rede, no lote:** um aviso parado há mais de quinze minutos (*proposta*) volta a acordar o AGR, com a conversa em `bot` ou
  num colega que ainda não recebeu a nota. Ao fim de sete dias (*proposta*) desiste, e o painel continua a mostrá-lo.

**Os pedidos que expiram (KAM-477)** guardam-se também com a conversa em `bot`. O primeiro espera um minuto pelos outros do mesmo
cliente, e saem todos numa mensagem com os números; de dia, quem os acorda é o próprio `conversation.notice_held`, que se adia. Das
20:00 às 08:00 de Luanda não sai nenhum: o `sai_apos` fica nas 08:00, e acorda-os a volta das passagens do lote, que corre de quinze
em quinze minutos. Se a janela de 24 horas fechar entretanto, ficam `por_avisar`. O `junto_a` liga os que foram na mesma mensagem,
para voltarem todos se o guarda do envio a calar. A chave da mensagem é a do mais antigo: um pedido que expire entre uma tentativa e a
seguinte não a muda. Um aviso anterior do mesmo pedido espera com o expirado, que o substitui; um mais novo, como o pago, sai logo.

**Um contacto sem conversa (KAM-478)** não tem por onde ser avisado. O aviso consome-se à primeira e fica `por_avisar`, com o motivo
`sem_conversa`, em vez de se repetir até à fila de mortos. Só se o contacto for da loja do envelope, e não se tiver fundido
noutro: esses continuam a levantar.

O aviso ao dono usa a mesma tabela, com o destinatário `dono`, e é do KAM-434.

**Os avisos do pedido fora das 24 horas (KAM-553, atrás de `KAMBA_AVISOS_FORA_DA_JANELA`, desligada).** Com a janela fechada, o aviso
sai por uma de treze mensagens-modelo, com o número do pedido e um botão. O mapa e os valores estão em `eventos/fora_da_janela.py`; os
textos e os botões, no `modelos_da_meta/catalogo.ts` do `core-ts`.

- **Com a janela aberta nada muda.** O pedido lê-se em todos os avisos dele, mas essa leitura só serve à mensagem-modelo.
- **O artigo em falta e a entrega falhada sem saídas** passam a conversa a um colega. Com a janela fechada sai a mensagem e a conversa
  fica no assistente. Se a janela abrir a meio, a entrega repete-se e passa ao colega.
- **O botão** entra como um toque normal (`enc:N`, `pagar:N` ou `falar_com_humano`), e o assistente procura o número só entre os pedidos
  desse contacto. Um toque reabre a janela.
- **Sem mensagem-modelo**, de propósito: a ser preparado, pronto para entrega, entregue, a referência que falhou, as instruções de
  numerário e o dinheiro a mais (KAM-554). Ficam como antes.
- **Sem a mensagem aprovada na conta da loja** o envio recusa-a, e a encomenda mostra «Cliente por avisar». Com a flag desligada, os que só
  saem dentro da janela iam também à fila de mortos; com ela ligada não vão, e uma aprovação posterior não os manda.
- **Para ligar em produção:** a `KAMBA_TEMPLATES_DOS_AVISOS` no lote, a Meta aprovar, e só depois esta. O `payment_not_completed` só existe
  com a `KAMBA_PAGAMENTOS_INCOMPLETOS`.

**Confirmar um pagamento no painel (KAM-410, atrás de `KAMBA_CONFIRMAR_NO_PAINEL`, desligada; a mesma no `onboarding-web`).** O
painel pede ao AGR por `POST /internal/painel/confirmar-pagamento` (`tls/pagamento_no_painel.py`), com a credencial dele e o tenant da
sessão:

- **A regra é a do WhatsApp**: a mesma porta, o mesmo leitor do valor e as mesmas funções da base, com os limites, a segunda pessoa e
  a auditoria delas. A `manual_confirmations` guarda o canal no prefixo `painel.pagamento.` do `canal_msg_id`.
- **O total nunca se diz**, nem na resposta nem na página do pagamento (KAM-403). A resposta leva códigos, e as frases são do painel.
- **O mesmo pedido repetido não confirma duas vezes**: a chave é a mesma, e a resposta é o que ficou decidido.
- **Com a flag ligada, a credencial do painel é obrigatória no arranque** (KAM-507), e o `k3s_staging check` recusa a flag sem o endereço do
  AGR e a credencial dos dois lados. Com ela desligada, nenhum aviso do WhatsApp manda o dono ao painel ver um comprovativo.
- **A pergunta que ficou no WhatsApp fecha-se** (KAM-525, `tls/resposta_no_painel.py`): se ela lá saiu, o dono lê na conversa que já não
  tem de escrever o valor. Essa mensagem pode não sair, com a janela fechada, e por isso não é ela que decide: **depois de uma resposta no
  painel, um valor solto só confirma outro pagamento se o dono já recebeu a pergunta dele depois disso**; senão, pede-se o número do pedido. Sem nada à espera, durante 24 h,
  o dono ouve que já respondeu.

**Limites:** «não recebi» continua só no WhatsApp. Por pagar, o painel não mostra o valor, mas o
aviso de encomenda nova no WhatsApp leva-o (KAM-434).

**O dono fala com o Assistente no painel (KAM-526, atrás de `KAMBA_ASSISTENTE_NO_PAINEL`, desligada; a mesma no `onboarding-web`).**
O texto e a fotografia já tinham rota (KAM-223, KAM-243). Faltavam a página e os botões, e sem botões nada sensível se confirmava lá:

- **Um botão só corre se o painel o mostrou.** O `wamid` leva a resposta que o tinha, e o executor confere na base, antes do grafo, que
  essa resposta foi entregue no painel ao dono vivo desta conversa. A credencial do painel, sozinha, não confirma uma acção inventada.
- **Uma vez e em 15 minutos**, pela `owner_actions`, como no WhatsApp. Escrever «sim», ou o `id` do botão, continua a ser texto.
- **Um botão de uma resposta que saiu no WhatsApp não serve no painel.**
- **O nome por rever** segue o KAM-503: o produto só fica à venda depois de uma pessoa o ver.
- **Pedir uma pessoa não abre a passagem pelo painel**: nem a frase dela nem quem responde aparecem ali. O Assistente di-lo e continua.
- **Uma arte do social não leva o botão de aprovar no painel**, porque a conversa não mostra imagens.
- **Um 200 que não correu o turno é uma falha para o painel** (`semResposta` do core-ts): aqui não há fila que repita.

**O comprovativo de transferência (KAM-402, atrás de `KAMBA_COMPROVATIVO_DE_TRANSFERENCIA`, desligada; a mesma no
`worker-canal-entrada`, no `onboarding-web` e no `onboarding-lote`).** Uma porta antes do grafo (`verticais/vendedor/comprovativo_do_cliente.py`), só para o
cliente, com o modelo de fora:

- **Nenhum ficheiro paga nada.** Fica junto da cobrança (`platform.manual_anexar`, dicionário §3.134), e o dono vê-o ao confirmar, com o valor
  por escrever. Nenhum texto diz ao cliente que está pago por causa dele.
- **«Já paguei» é um botão das instruções**, com a cobrança dentro. Faz o mesmo que escrever «paguei», mas só àquela: o de uma cobrança
  fechada ou substituída diz como ela está e não declara outra. A resposta convida a mandar o comprovativo.
- **Na hora a seguir a declarar**, uma imagem ou um PDF sem legenda é o comprovativo, sem perguntar. Uma legenda que o diz («segue o
  comprovativo») junta-o e, se faltava, declara. Escrever «é um comprovativo» a seguir vale o mesmo que o botão.
- **Fora disso pergunta-se.** A resposta à imagem leva «É um comprovativo» só se houver uma transferência aberta; com várias, o toque
  pergunta de que pedido é, e o número escrito a seguir vale o mesmo que o botão. Uma legenda de outro assunto segue para a conversa.
- **Com o pedido dito, vale o que se disse.** «Já paguei o pedido N» ao lado do ficheiro escolhe esse, mesmo que outro já estivesse declarado.
- **Um ficheiro sem legenda depois de o pedido estar pago**, na mesma hora, ouve que já está pago e leva «Procurar produto» e «Falar com um
  colega», porque pode ser a fotografia de outro produto (KAM-523). Um álbum tem uma só resposta: as que chegam até 30 s depois dela, sem mais nada
  dito entretanto, não têm outra. Se vier com uma pergunta, na legenda ou ao lado, responde a conversa.
- **O dono é avisado uma vez por cobrança**, e não a cada ficheiro. Se o ficheiro ainda não chegou, junta-se na mesma.
- **As instruções trazem o banco, o titular e o IBAN** que a loja escreveu, com o IBAN sozinho na linha para se copiar. Sem eles, vale o texto
  antigo da loja.
- **A conta só muda com o dono no WhatsApp dele**: o painel dá um código, e ele escreve `CONTA XXXX-XXXX` (`tls/dados_bancarios.py`). Com as
  confirmações paradas, ou com o número do dono mudado há menos de 24 horas, não muda.

**Limites:** o assistente não lê o ficheiro, e não diz se é mesmo um comprovativo. Quem recebeu a conta antiga pode ainda transferir para ela.
O IBAN confere-se na forma, e não se a conta existe ou é da loja. Quem tiver o painel **e** o WhatsApp do dono muda a conta. Uma falha
da base repete o turno, com o ficheiro já guardado. Se o processo cair entre a declaração e o fim do turno, o ponto da venda (KAM-416) fica
por actualizar até à mensagem seguinte. Desligada a flag, os botões «Já paguei» já enviados deixam de ser tratados aqui: o que o toque
faz então está por verificar. A ordem de instalar está em `docs/media.md` §12.1.

**Os avisos ao dono (KAM-434, atrás de `KAMBA_AVISOS_AO_DONO`, desligada; a mesma no `onboarding-web`).** A encomenda nova, o
pagamento confirmado e o stock baixo chegam ao dono pela conversa dele com o assistente (`eventos/ao_dono.py`):

- **O modo da conversa do cliente não decide nada.** Só contam a conversa do dono e a janela dele.
- **Cada aviso grava-se antes de se tentar**, na `platform.held_notices` do KAM-475, com `destinatario = 'dono'` e a chave do
  evento. Um processo que morra a meio retoma do registo, e o mesmo evento duas vezes é uma linha só.
- **Uma mensagem leva tudo o que está por dar.** Se o dono está a responder a um cliente, ou se já saiu outro aviso há menos de
  cinco minutos (*proposta*), a entrega do evento adia-se e juntam-se. À quarta tentativa sai com o que houver.
- **Com a janela de 24 h fechada nada sai**, nem por *template* (KAM-118, KAM-368). A linha fica `guardado`, vê-se na página das
  encomendas do painel, e sai quando o dono escrever ao assistente.
- **O texto faz-se ao sair, com o estado desse momento.** Uma encomenda cancelada entretanto diz que o foi; um artigo reposto
  cala-se. Não leva o nome nem o contacto do cliente.
- **O aviso de um pedido novo não diz o valor.** Para confirmar um pagamento manual o dono escreve o valor que viu no banco; dito
  no aviso, copiava-se do aviso. O pagamento já confirmado continua a dizê-lo.
- **O dono não ouve falar de um pagamento que ele próprio confirmou.**
- **Um envio de que não se sabe se chegou não se repete**: fica `por_avisar`, e o painel mostra-o durante sete dias.

**Limites:** o dono que tenha a conversa com um colega só os recebe quando ela voltar ao assistente e ele escrever. Um aviso que a
Meta aceitou e depois não entregou conta como dado.

Os outros dois: um `cancelar` **escrito** deixava o carrinho de pé — o
cancelamento entrava só pelo botão, e o botão que fica no ecrã do WhatsApp
continuava a cobrar até ao TTL —, e a verificação de confirmação do passo 4 do
`invoke` **nunca era exercida pelo grafo**, pelo que a segunda barreira da classe
`money` podia ser removida com a *suite* verde.

**E o mais sério dos seis não era dinheiro: era a conversa a morrer.** O recorte
da janela deixava o tecto exacto e o `send` acrescentava a resposta por cima, com
o que o `aput` passava a levantar para sempre naquela conversa. O recorte deixa
agora lugar para a resposta (`JANELA_MAXIMA - 1`, uma mensagem por turno pelo
§15.1), e o ensaio confronta o estado final com a guarda **real** do checkpointer
em vez do saver em memória — que não a tem.

**Duas lições de escrita que valem para quem vier depois.** Um comentário que
enumera canon e implementa menos é pior do que a lacuna, porque quem o lê deixa
de a procurar: o `_SENSIVEL` listava as seis categorias do §8.4 e tinha padrões
para cinco. E uma guarda tem dois custos: «as minhas encomendas da loja já
saíram?» saía como `injection`, com o contador de abuso a somar sobre a pergunta
mais comum da vertical.

### O que se diz de um pedido já feito lê-se antes do catálogo (KAM-583, KAM-584)

As regras do `classify` nasceram para quem compra: «quero» é uma procura e «quanto» é um preço. O `assuntos.py` lê primeiro as frases de quem já comprou ou se despede, nos dois modos, e só as que não deixam dúvida: a despedida, pagar, a taxa de entrega, o contacto da loja, devolver ou reclamar, mudar a entrega e corrigir os dados. O que ele não conhece vai ao modelo, que escolhe da **mesma lista** (`DO_MODELO`), e quem responde é sempre o código. **Nenhum destes assuntos muda o carrinho, o pedido ou o pagamento, nem passa a conversa sozinho.**

Um «já paguei» sem número, com um pedido fechado por prazo ao lado de um por pagar, pergunta qual e não declara nada. Só conta o que fechou depois de o outro nascer: quem fez um pedido novo já com o primeiro fechado fala do novo.

### O modelo lê, e uma tabela decide o que a leitura pode mudar (KAM-587, atrás de `KAMBA_ESTADO_DA_CONVERSA`, desligada)

O `passos.py` tem **uma** tabela: para cada efeito (`mostrar`, `juntar`, `largar`, `passar`, `declarar`, `registar`) e cada fonte (`toque`, regra `clara`, regra `vaga`, `modelo`), em que pontos da conversa vale. O que não está lá é uma pergunta com botões, e o estado fica como estava.

- **O modelo só mostra, ou abre um carrinho que ainda não existe.** Não larga, não junta a um carrinho aberto, não passa a conversa, não declara um pagamento e não regista um pedido.
- **Vê o ponto da conversa em frases fixas** (`situacao`): se há carrinho, se falta pagar, o que a loja acabou de perguntar, se se fala de um pedido. Nunca vê nomes, valores nem números. Pode responder `nao_sei`, e então pergunta-se ao cliente.
- **«Não quero esta cor» e «deixa estar» perguntam «Quer esvaziar o carrinho?»**. Num lote com uma compra a seguir, trocam o artigo se for o único.
- **«Quero», «tem» e «quanto» lêem-se outra vez pelo modelo só com um carrinho ou um pedido em conversa**, e só uma leitura que fale do pedido ou da loja muda a da regra. O mesmo vale, sem carrinho nem pedido, quando a palavra aparece solta a meio da frase (`regra_incerta`): «a camisa que me deram tem um buraco».
- **Um «não» ou um «sim» sozinho com um carrinho aberto não vai ao modelo**: repetem-se as opções à vista ou, sem elas, mostra-se o carrinho.
- **Um carrinho que venceu entre dois turnos deixa de esperar por confirmação** logo à entrada do turno seguinte. O carrinho fica guardado, para se poder oferecer outra vez.
- **O ponto da compra** calcula-se pelo que falta ao carrinho (KAM-589, a seguir), e não pelo passo do KAM-416, que uma pesquisa muda com o carrinho aberto.
- **Um comando não é um dado, com a flag ou sem ela.** «Sair» repete a pergunta, «menu» abre-o e «voltar» recua: `quer_voltar` e `pede_o_menu` lêem-se antes da morada, do bairro e do nome, porque o `turno.py` separa os dados antes de o grafo correr.
- **«Voltar» recua um passo (KAM-671)**, e só o `voltar.py` diz qual: vale por um toque que já existe, e por isso não larga o carrinho nem regista um pedido. O ponto de levantamento e a zona voltam à modalidade; o bairro e a morada, à zona (com uma zona só, à modalidade); o resumo, ao que o «Alterar» abre, e o mesmo na primeira pergunta de uma loja com uma modalidade só; o nome, o número e o email, ao carrinho, com a pergunta de pé. Sem carrinho abre o menu. Com outra coisa à vista por cima da pergunta (o menu, um produto), fecha-a e repete a pergunta, sem recuar.
- **«Afinal são 3» (KAM-674)** lê-se no `corrige_a_quantidade`, em qualquer ponto com carrinho, antes da morada e do nome. Com um artigo muda a linha; com vários pergunta em qual, e o número espera na `ultima_oferta.n`; com dois números pergunta-se. «Ando atrás de…» e «estou à procura de…» valem «procuro…» nas regras e na pesquisa (`sem_o_rodeio`). A consulta de um pedido por pagar traz «Pode pagar até», com o prazo da cobrança que o COM já dava.
- **As perguntas directas têm resposta directa (KAM-681).** «Como pago?» e «manda o IBAN» dão logo os dados do pedido por pagar, pelo caminho do toque em «Ver como pagar» e com as saídas dele. Só se há um, ou se é o que está em conversa, e só se foram as regras a ler a frase; o número escrito, um pagamento por resolver e vários pedidos seguem para a consulta. Sem pedido dizem-se as formas de pagamento da loja, e **nunca um IBAN**: o dinheiro entrava sem encomenda e fora dos limites. «Estão abertos agora?» diz se está, pelo horário escrito; e uma loja sem zonas diz que não entrega.
- **O valor máximo de um pedido diz-se no carrinho (KAM-682).** O AGR pede-o em todas as propostas (`com_maximo`), e o COM só o devolve quando o total, com a entrega, o passa. O carrinho diz então o valor e o que se pode fazer, e não pergunta a entrega nem mostra o «Confirmar». Enquanto passa, a quantidade escrita é o total: «quero 3» repetido continua a ser três, e só «mais 1» ou «também» juntam; e «tira um artigo» abre a lista das quantidades. A recusa do `create-order` fica: o limite pode descer entretanto, e o que a loja tem por entregar só se mede lá. Sem o valor, vale essa recusa.
- **Ficar com a quantidade ou juntá-la (KAM-685).** «Quero 4 carregadores», com três no carrinho, somava e dava sete. Agora o `juntar` pergunta, com «Ficar com 4» e «Juntar mais 4», e o carrinho não muda até à resposta. Não pergunta a quem diz que é para juntar («mais 4», «outros 4», «também», «junta», e só junto do número), nem a quem diz que é o total («4 ao todo», «em vez de 3»), nem acima do valor máximo, onde a quantidade já era o total. Os dois botões levam as unidades com que a linha fica. Na resposta escrita, **um número nunca se troca pelo da pergunta**, e o que não se lê com certeza volta a perguntar-se. Duas coisas continuam a somar: dois artigos numa só frase, e o «Comprar» ou uma compra sem número.
- **Uma correcção não esvazia o carrinho (KAM-684).** Um número ao pé de «tira» são unidades: «tira 1», de três, deixa duas, e a linha só sai sem número ou com todas. «Não quero 3, quero 4» e «não quero 3, só 2» ficam com o número novo. «Tira um artigo», «tira 5» de três e «não quero 3 carregadores» não dizem com quantas se fica, e pergunta-se. Com vários artigos, «tira 1» pergunta em qual, e as unidades esperam na `ultima_oferta.n` com sinal negativo. O `nucleo_do_nome` reconhece «carregadores» em «Carregador de Parede».
- **As maneiras de mudar ou tirar quantidades (KAM-689).** O `le_a_mudanca` (`mudar_unidades.py`) limpa o tratamento e a cortesia, troca o nome do artigo por um sinal, e exige que o resto case inteiro com uma forma: tirar, juntar, ficar com, ou não dizer quantas. O que não casa segue para quem já lia. Uma percentagem, um número de mil para cima e um «podes baixar 1?» são o preço. «Cancela o cabo», sem cabo no carrinho, pergunta em vez de o esvaziar.
- **O `pedido_visto`** guarda o número do último pedido mostrado, durante meia hora. Só diz qual: o resto lê-se sempre no COM.

O `test_conversas_geradas.py` corre conversas inteiras ao acaso, com um modelo que responde ao acaso e que falha, e confirma em cada passo que a conversa, o carrinho, o pedido e o pagamento concordam. `KAMBA_CONVERSAS=2000` corre mais.

### O que este ticket não liga

**A porta `grafos` do `turno.py` ficou por ligar neste ticket**, porque as cinco
tools estavam `declaradas`. O KAM-178 ligou quatro executores e o **KAM-186**
ligou a porta (§7-K); o `search_catalog` continua `declarado` (credor KAM-061), e
um turno de pesquisa acaba numa resposta estática, sem excepção.

**O texto do cliente continua sem caminho até ao grafo.** O contrato
`agent_invocation` (§3.13) tem nove campos fechados e nenhum é o corpo da
mensagem. O grafo lê o texto da janela `messages` do estado — que é o que o §12
manda guardar — e quem a enche é quem invoca o grafo. O KAM-186 mediu as duas
rotas e **devolveu a decisão ao fundador** (critério 1 dele): as duas mudam o
canon, e nenhuma se aplicou.

## 7-G. O handoff idempotente e a retoma por *compare-and-set* (KAM-034)

O `docs/tecnica/02` §11 tem o desenho em três regras e um par de nós; o que
este ticket entrega é o que elas obrigam, e o que não cabe numa delas está
escrito aqui.

### O par de nós era do KAM-031; o que falta é a porta e a saída

Os três nós — `handoff_prepare`, `handoff_wait`, `handoff_close` — fundiram com
o grafo do Vendedor, e este ticket **não os reescreve**: implementa o `Protocol`
que eles declararam. Os módulos são:

| Módulo | O que é |
|---|---|
| `handoff/portas.py` | A `HandoffIndisponivel`, e as portas do provedor, dos modos e dos grafos |
| `handoff/maquina.py` | Os cinco estados, os três desfechos, e a correspondência entre eles |
| `handoff/servico.py` | O `ServicoDeHandoff`: a abertura e a degradação |
| `handoff/retoma.py` | O `Retomador`: o CAS, o `Command(resume=…)` e a compensação |
| `handoff/prazos.py` | O `Prazos`: a varredura das 24 h |
| `handoff/autenticacao.py` | O `secret` do *agent bot* |

Os nomes do bloco do ticket estão em inglês (`kamba/handoff/{service,nodes,
resume_api,timeouts}.py`) e são do **documento**: os módulos desta casa têm
nomes em português. Os nomes dos **nós** não se traduzem — são canónicos
(dicionário §3.31) e são chaves do grafo, não palavras de prosa. E não há
`nodes.py`, porque não devia haver: uma segunda cópia dos nós, ou um invólucro a
chamá-los, eram duas definições do mesmo nó e um `build_graph` a escolher entre
elas.

### A `HandoffIndisponivel` mudou de casa, e a identidade da classe é a razão

O KAM-031 definiu-a em `verticais/vendedor/nos.py` (hoje partido por etapas, KAM-427), e estava certo enquanto o
único código que a levantava fosse o que a apanha. Deixou de ser: quem a levanta
é o `ServicoDeHandoff`, que é **partilhado** pelas duas verticais (§5.4), e um
`except HandoffIndisponivel` só apanha a excepção se for a **mesma** classe.

As duas alternativas eram piores. Importar os nós do Vendedor para dentro do
serviço arrastava o grafo inteiro — o LangGraph, o validador, a ToolLayer — para
o caminho de `/internal/resume`, que não tem grafo nenhum pela frente; e deixar
cada vertical com a sua classe dava duas excepções com o mesmo nome e um
`except` que cala uma delas. Quem a apanha (`passagem.py` e `entrada.py`)
importa de lá o **mesmo objecto**.

### A `handoffs` tem dois escritores, em duas linguagens

É a divergência que a emenda 1.22 do dicionário deixou por resolver, e eram
**três** posições na casa e não duas: o `docs/tecnica/01` §11.5 põe o
*compare-and-set* no HND, a regra (3) do `docs/tecnica/02` §11 põe o **ponto de
entrada** no AGR, e o critério 7 do KAM-019 manda que «a retoma por
*compare-and-set* é KAM-034». Segue-se a regra (3), que é a única das três que
diz **onde** o *endpoint* vive e sob que *lock* corre.

A repartição pretendida era: criar a passagem, marcá-la aberta, degradá-la e
fechá-la pelo provedor é do HND (as quatro instruções do `hnd/consultas.ts`);
sair de `waiting` por `/internal/resume` é do AGR, e é a **única** escrita que
ele faz nesta tabela.

**E as duas NÃO eram uma partição — passaram a ser, pela emenda 1.42.** A
primeira versão desta secção dizia que já eram, e a revisão adversarial mediu que
não (`analises/ANALISE-35`, achado 1): o `ESTADOS_QUE_FECHAM` do
`hnd/estados.ts` era `["waiting", "degraded"]`, pelo que o `SQL_FECHAR` do HND
**também saía de `waiting`** e escrevia o mesmo `status = 'resumed'`. E a ordem
estava fixada em código — no `receber` do `hnd/provedor.ts` o `#fechar` corria
**antes** do `onHumanEvent`, que é o único sítio de onde `/internal/resume` pode
ser chamado.

No caminho feliz, portanto: um colega respondia, o HND escrevia `resumed`, o
pedido chegava ao AGR, o CAS dava zero linhas, a rota respondia 200 (o *no-op* do
§11.5 aplicado a um pedido legítimo) e o `Command(resume=…)` **nunca corria**. O
`interrupt()` ficava pendente, a varredura dos prazos não o encontrava (filtra
`waiting`) e a invariante da não-reentrada abria-se (o `handoff_a_espera` também
só conta `waiting`).

**Ficou resolvido, e não por este ticket.** A emenda **1.42** (dicionário §3.32)
escolhe a opção 1 da 1.41 — a que o `docs/tecnica/01` §11.4 desenha e que a
emenda 1.22 já tinha escrito ao dizer que «a coluna `resumed_at` nasce e ninguém
a escreve neste ticket [o KAM-019]» — e o **KAM-019** executou-a nos ficheiros
dele:

* o `ESTADOS_QUE_FECHAM` passa a `["degraded"]`. E são as **três** saídas de
  `waiting` e não só o `resolved`, porque as três retomam o grafo: esta rota com
  `resolved` e `cancelled`, a varredura dos prazos com `timeout`;
* o HND passa a chamar `POST /internal/resume` (`packages/core-ts/src/hnd/retoma.ts`),
  com as duas credenciais e o corpo de três campos deste §;
* o `resolver` ganha instrução própria do lado dele (`SQL_MARCAR_RESOLVER`, com
  `status = 'waiting'` no predicado e **antes** do pedido), porque o ADR-010
  mantém a identidade do agente fora deste serviço.

A partição passa a dizer-se em duas frases: **o HND nunca tira uma passagem de
`waiting`; o AGR nunca tira uma de `degraded`.** E passa a ter prova dos dois
lados — do nosso, `services/agr/tests/test_handoff.py::TestFronteiraComOHnd`, que
lê o `ESTADOS_QUE_FECHAM`, o cabeçalho, o caminho da rota e os três campos do
corpo **nos ficheiros TypeScript**. Essa classe existe por causa de uma medição:
a prova de que ninguém olhara para o segundo escritor foi um `grep` sem
resultados, e agora ele aparece.

### O `handoff_id` é irreversível, e isso obriga a uma verificação que nenhum documento pede

Ele é `sha256(thread_id:handoff_seq)`, pelo que do identificador **não** se lê o
*thread* de volta. Com só o `tenant_id` no predicado, um `handoff_id` do mesmo
*tenant* mas de **outro contacto** retomava: o CAS acertava e o
`Command(resume=…)` ia ao *thread* errado — isto é, a conversa de outra pessoa
retomada com o desfecho desta.

O CAS leva por isso o vínculo ao `contact_id` da conversa no predicado, por um
`EXISTS` sobre `conversations`. A alternativa era uma coluna `thread_id` na
`handoffs`, e com ela uma migração sobre uma tabela cujo DDL é do KAM-019: o
`EXISTS` compra a mesma propriedade sem ela. **Este ticket não cria migração
nenhuma**, e a cadeia fica na `0023`.

### A ordem das duas escritas, e a compensação

São duas escritas em dois sítios — o `status` na base e o `Command(resume=…)` no
*checkpointer* do LangGraph — e não há transacção que as cubra.

**O grafo resolve-se primeiro.** Sem grafo para a *thread* — sem *checkpoint*,
ou com uma vertical fora do registo (KAM-186) —, o CAS escrevia `resumed` e a
compensação devolvia-o a `waiting`: duas escritas para nada e uma janela em que
a passagem aparecia retomada. Resolvido antes, a excepção sobe sem a base ser
tocada e a rota responde 503 com `Retry-After`.

**Depois o CAS, e só depois o `Command`.** É o que o §11 regra 3 manda, e é a
única ordem em que «dois pedidos concorrentes produzem 1 retoma» é verdade: com
o `Command` primeiro, dois *webhooks* duplicados retomavam o grafo **duas vezes**
e só depois disputavam uma linha.

**E a falha entre as duas compensa-se.** Se o `Command` levantar depois de o CAS
vencer, a linha fica em `resumed` com o grafo ainda interrompido: o *webhook*
repetido vê zero linhas, responde 200, e a passagem fica presa — invisível,
porque a varredura dos prazos só olha para `waiting`. O `SQL_REVERTER_RETOMA`
devolve a linha a `waiting` e a excepção sobe; o HND repete, o CAS vence outra
vez, e o `Command` tem outra oportunidade. É seguro porque tudo isto corre **sob
a tranca da conversa**, que quem chama toma antes.

**E essa frase só passou a ser verdade com o achado 2 da revisão.** Ela estava
escrita em cinco sítios e a tranca não a sustentava: os *advisory locks* de
sessão do PostgreSQL são **contados**, e a `TrancaDeConversas` tem **uma** ligação
por processo, pelo que a segunda tomada da mesma chave devolvia `true`. Dentro de
um processo a tranca da base não excluía nada — e os dois únicos chamadores para
quem ela é a única barreira (a rota de retoma e a varredura dos prazos) são os
dois que este ticket acrescentou; o turno estava coberto pelo dreno do
`turno.py`. Nem o `TrancaNaoLargadaError` o denunciava, porque o
`pg_advisory_unlock` devolve `true` nas duas tomadas.

Hoje a `TrancaDeConversas` tem um `asyncio.Lock` por `thread_id` à frente da ida
à base: a tranca da base continua a excluir entre processos e o trinco exclui
dentro de um. As duas *docstrings* da casa que se contradiziam sobre isto — a do
`trancas.py` e a do `turno.py` — passaram a dizer o mesmo, que é o que impede a
próxima pessoa de voltar a assumir a barreira errada.

**O resíduo tem nome e não tem ticket.** Se o `Command` **e** a compensação
falharem no mesmo pedido, a passagem fica presa: o `ReversaoFalhadaError` levanta
com a falha original encadeada, que é o que põe as duas no mesmo registo. Limpá-la
exige ler o estado do LangGraph, que esta varredura não faz.

### Zero linhas são duas respostas diferentes

O CAS não casa em dois casos que não se podem confundir: a passagem **já saiu**
de `waiting` — o *webhook* duplicado, 200 `repetido` — ou **não é deste
*thread***, e aí é uma recusa, 404 `recusado`. Um 200 ali dizia ao HND «tratado»
sobre um pedido que não tratámos, e um `thread_id` trocado passava a ser um erro
silencioso em vez de um alerta. E é 404 e não 403: «existe mas não é tua»
confirma a existência de uma passagem de outro *tenant*.

Quem os separa é uma segunda leitura, e corre **só** neste caminho — o que vence
paga uma instrução e não duas.

### Duas credenciais em `/internal/resume`, e provam coisas diferentes

O `x-kamba-interno` do KAM-025 prova «vem de dentro da rede»; o
`x-kamba-hnd-bot` prova «vem do *agent bot* **deste tenant**». Com só a primeira,
qualquer componente interno — o COM, o GWY, um *script* de operação — podia
retomar o *handoff* de qualquer *tenant*; com só a segunda, o segredo de um bot
passava a valer de fora da rede.

A segunda corre **depois** de o corpo ser lido, e não antes como a primeira,
porque o segredo é por bot — logo por *tenant* — e o *tenant* vem do prefixo do
`thread_id`. A propriedade que o `api_interna.py` promete não se perde: quem não
tem o `x-kamba-interno` continua a levar 401 **sem** o corpo ser lido. E corre
**antes** de se validar o vocabulário do `outcome`, senão um pedido sem segredo
válido descobria os três desfechos aceites pela diferença entre 400 e 401.

O segredo é o `chatwoot_bot_secret`, uma instância por conta, e **não é** o
`chatwoot_bot_token`: o *token* autentica as nossas chamadas **para** o Chatwoot
e o `secret` autentica os pedidos que chegam **de** lá. Dois alcances opostos no
mesmo bot. O verificador falha fechado em três sítios — sem cabeçalho, sem
`thread_id` com forma, e com o cofre a levantar —, porque uma configuração sem
segredo não pode tornar-se uma porta aberta.

### A varredura das 24 h, e porque não há agendador

O prazo é do `docs/tecnica/01` §11.4 regra 4 e **não é parâmetro de
calibração**: é a exigência da Messaging Policy que aquele parágrafo cita.

A listagem atravessa *tenants* — com contexto de um, a RLS devolvia só as
passagens desse — pelo que corre como `kamba_batch`, com o nome de *job*
`agr_handoff_prazos`; a retoma de cada passagem corre no caminho normal, com
contexto do *tenant* e sob a tranca da conversa. Não se funde a listagem com a
escrita num `UPDATE … RETURNING` em lote: um lote escrevia `timeout` em N
passagens antes de retomar grafo nenhum, e a primeira falha do `Command` deixava
as outras N-1 em `timeout` sem o cliente ter recebido mensagem nenhuma.

**A «uma só vez» não é deste módulo**, e vale dizer onde está: duas varreduras
ao mesmo tempo vêem a **mesma** passagem, e o que as separa é o CAS; e se o nó
correr duas vezes por outra via, a chave `{hid}:timeout` do Outbound fecha o
resto. Duas barreiras independentes, e é por isso que não há coluna de controlo
a manter.

**Não há agendador**, e é a mesma linha que o §7-A escreveu para a retenção do
`lg`: entrega-se o corpo da varredura, prova-se com relógio simulado, e quem a
chama a horas é o *scheduler* do EVT. Agendar sem agendador era escrever um que
ninguém pediu.

### O *drain* antes de uma mudança incompatível de grafo

É o item dos Detalhes Técnicos do bloco: «mudança incompatível de grafo exige
*drain* dos handoffs `waiting` ou compatibilidade dos nós pós-`interrupt`
durante N releases (`schema_version`)». Vale escrever o que ele quer dizer,
porque a frase é curta e o modo de falha não é óbvio.

Uma passagem em `waiting` é um `interrupt()` pendente num *checkpoint*, e o nó
que a vai retomar é o da **versão nova** do grafo — não o que a interrompeu. Se
esse nó deixou de existir, ou se o `handoff` do estado mudou de forma, a retoma
rebenta com a conversa a meio; e rebenta num caminho que nenhuma bateria vê,
porque o estado que a quebra foi escrito por outra versão do código.

O procedimento, e o dono é quem faz o *release*:

1. **antes** de publicar uma versão que mude os nós pós-`interrupt` ou a forma
   do `state.handoff`, ler `Prazos.a_espera(ligacao)` — o
   `SQL_PASSAGENS_A_ESPERA`, que atravessa *tenants* e corre como `kamba_batch`;
2. se der zero, publica-se;
3. se não der, há duas saídas e as duas são legítimas: **esperar** (as passagens
   saem de `waiting` por resposta humana ou pelo prazo de 24 h, pelo que o
   *drain* acaba sozinho em menos de um dia), ou **manter a compatibilidade** dos
   nós pós-`interrupt` durante o número de *releases* que cubra esse dia;
4. o `VERSAO_DO_GRAFO` (SemVer, `verticais/vendedor/arestas.py`) é onde a
   incompatibilidade se declara, e o `schema_version` do estado é onde uma
   mudança de forma se declara.

**Não há barreira automática, e isso é decisão.** Nada impede um *deploy* com
passagens à espera. Uma barreira precisava de saber se a mudança **é**
incompatível, e isso não se lê de um número de versão — o `VERSAO_DO_GRAFO` é
escrito à mão, e uma barreira que disparasse em toda a subida de versão
ensinava quem faz o *release* a desligá-la. O que há é o instrumento, o
procedimento, e três ensaios na suite da base a medir que ele conta as `waiting`
e não as outras quatro.

### O que fica por ligar, e o credor de cada um

| O que | Credor | O que acontece hoje |
|---|---|---|
| O cliente HTTP do `openHandoff` | KAM-019 | A porta por omissão levanta `HandoffIndisponivel`, que é a linha do `01` §11.5 para «Chatwoot indisponível»: a passagem degrada, o cliente recebe a mensagem de degradação, e o turno acaba sem excepção não tratada |
| A transição `conversation.mode = pausada` | KAM-018 | Porta chamada, implementação por ligar. A máquina de modos faz a transição **e** emite `conversation.mode_changed` na mesma transacção; reescrever esse par aqui dava um segundo dono e um modo a mudar **sem evento** |
| A notificação ao dono da degradação | KAM-115 | Não entra: o `01` §11.4 regra 2 proíbe usar o número da própria loja |
| A porta `grafos` da retoma — **paga** | **KAM-186** | Lê a vertical do *checkpoint* da *thread*, antes do CAS; sem ela, 503 e **nada escrito**. Continuam a ser **duas** resoluções e não uma: a do turno recebe uma `InvocacaoDoAgente` e esta recebe um `thread_id`, porque a retoma não tem invocação (§7-K) |
| O *golden* de handoff (H7, ≥ 85%) | KAM-040 | Os três nós são artefactos comportamentais; o *eval-gate* mede-se lá |
| A limpeza de passagens em `resumed` sem *checkpoint* retomado | **ninguém** | O resíduo da compensação falhada, descrito acima. **Deixou de ser o estado de toda a passagem resolvida por um humano** — era-o enquanto os dois escritores se sobrepunham, e a emenda 1.42 fechou essa janela; o que resta é a falha dupla (o `Command` **e** a compensação a falharem no mesmo pedido), que é rara e que nenhuma varredura deste repositório vê |

### Uma regra de arquitectura estreitou-se, e não em silêncio

O *lint* `tool_schema` do `lint_arch` (*gates* 2 e 11) proibia **toda** a escrita
no `platform` fora da ToolLayer, e a regra que ele implementa — `docs/tecnica/02`
§6.1 e o ADR-015 — diz «a TLS é a única via de leitura e escrita dos
**agentes**». As duas davam o mesmo resultado só enquanto não houvesse uma única
escrita de plano de controlo no AGR; o CAS da retoma é a primeira.

A dispensa é uma lista de triplos `(ficheiro, tabela, verbo)` com **quatro**
critérios por entrada: a escrita não depende de saída de modelo nem de texto do
cliente; o que se escreve é plano de controlo do *runtime* e não dado de
negócio; o `tenant_id` está no predicado e a instrução corre dentro de
`tenant_guard.tx`; e o canon **nomeia** o AGR como dono. A chave é o triplo e
nunca o ficheiro — um `consultas.py` dispensado em bloco deixava passar um
`UPDATE platform.orders` na linha seguinte —, e há seis canários a medir os três
eixos: a mesma tabela noutro ficheiro, outra tabela no mesmo ficheiro, e **outro
verbo** na mesma tabela e no mesmo ficheiro.

**O verbo entrou pela revisão adversarial.** A primeira versão dispensava o par
e argumentava que o verbo era redundante porque «o `kamba_app` não tem `DELETE`
em `platform.handoffs`» — e a `0011` concede-lhe `GRANT SELECT, INSERT`, pelo
que um `INSERT` escrito no `consultas.py` passava o *lint* **e** corria na base.

É a mesma distinção que a *docstring* daquele *lint* já fazia pelo lado da
leitura: «o `conversa.py` lê a `conversations` e a `handoffs` para decidir se o
turno entra no grafo, e isso é a admissão do turno e não um agente a ler dados
de negócio».

### A sexta ligação, e as quatro métricas

A tomada da retoma é própria (`kamba-agr:handoff`, papel `kamba_app`) pela razão
das duas anteriores: o `kamba_core.tenant_guard` recusa uma segunda transacção
na mesma ligação, e uma retoma corre **ao mesmo tempo** que turnos de outras
conversas — a tranca serializa por `thread_id`, não o processo. A varredura dos
prazos **não** usa nenhuma função deste módulo: recebe a ligação de quem a
chama, para que o processo do AGR não ganhe um terceiro papel por causa de um
trabalho que corre fora de qualquer pedido.

As quatro métricas estão no §6. **Nenhuma leva `tenant_id`**, e o critério 8 pede
a métrica de retoma «por *tenant*»: a desagregação faz-se nas **colunas** e
lê-se por consulta, porque uma série por *tenant* explode a cardinalidade e
re-identifica (`OBS-I`) — e a chamada levantaria `EtiquetaInvalida` pela
gramática de qualquer maneira. É a mesma resolução das dívidas 54 e das emendas
1.38 e 1.39.

## 8. O que este documento não decide

A topologia e as réplicas (`docs/tecnica/09`, KAM-088), a aplicação da
*allowlist* de saída na rede (KAM-076), a calibração dos quatro tectos e o
`lockDuration` (KAM-084), a agregação de métricas (KAM-080), e tudo o que a
tabela do §1 atribui a outro ticket.

E, desde o KAM-037, **uma leitura que é do fundador e não deste documento**: se a
pesquisa de catálogo deve ou não ser servida em modo degradado. Está devolvida na
secção de verificação do bloco, com a leitura implementada e a razão.

A outra que lá estava — o que acontece com o modo determinístico e a política
`concierge` activos ao mesmo tempo — **ficou decidida pelo fundador a 2026-10-29**
e vive agora em [`adr/ADR-L005-degradacao-e-concierge.md`](adr/ADR-L005-degradacao-e-concierge.md):
os dois mecanismos somam-se, e a resposta determinística também vai a aprovação.

---

## 7-H. A subscrição de eventos: as verticais acordam por evento (KAM-038)

O AGR deixou de só responder a mensagens. «As verticais não se chamam entre si:
subscrevem eventos do EVT» (ADR-009), e o que cada uma subscreve está no seu
`registry/<id>.yaml`; este ticket liga essas linhas a consumidores.

```
evt.<consumer>.p<0..15>  (BullMQ, casca em TypeScript — KAM-194)
        │
        └── POST /internal/event   {event_id, tenant_id, envelope, tentativas}
                │
                ├── ler_envelope          14 campos, P2 recusada
                ├── confrontar ponteiros  divergem -> DLQ sem envelope
                ├── rota (tipo, versao)   sem rota -> escada, e depois DLQ com alerta
                ├── validar_payload       contrato fechado (KAM-007)
                ├── entitlement           qual vertical consome
                └── por consumidor:
                      contacto (fora da tranca)
                      async with trancas.tomar(thread_id):
                          ler quem tem a palavra
                          consumir(..., efeito)   marca + efeito, uma transaccao
```

### A rota é a terceira, e o 503 dela não é um erro

`/internal/event` junta-se ao `/internal/turn` (KAM-025) e ao `/internal/resume`
(KAM-034), com o mesmo `x-kamba-interno`. Os códigos dizem à fila o que fazer, e
é só isso que eles dizem:

| Código | Significa | O que a fila faz |
|---|---|---|
| 200 | tratado — **inclui** o que foi para a DLQ | completa o *job* |
| 400 | o corpo não é uma entrega | não vale a pena repetir |
| 503 + `Retry-After` | volta | re-enfileira com o atraso |
| 503 + `Retry-After` + `x-kamba-espera-desde` | espera por outra mensagem (KAM-492) ou por vaga na loja (KAM-625), e não falhou | re-enfileira com o atraso, **sem gastar uma tentativa** |

**A espera por uma resposta por entregar acaba aos 120 s** (`TECTO_DA_ESPERA_S`, *proposta*), contados da primeira espera do
evento e não da última resposta. As instruções de pagamento esperam pelo «pedido registado» (KAM-361), e os avisos guardados
pela resposta ao cliente (KAM-475). Volta-se a ver ao fim de 1, 6, 12, 36, 66 e 120 segundos; passado o tecto a mensagem sai. Uma
resposta que o `outbound` já deu por tratada, mesmo sem a entregar, não prende nada (KAM-680). O AGR tem duas réplicas, por isso a hora da primeira espera vai no cabeçalho e a ponte devolve-a; `0` é «ainda não esperou». Um valor que não
seja uma hora recente é ignorado, e a conta começa ali. Uma ponte anterior a esta não manda o cabeçalho, e conta-se pela tentativa
em curso. Até ao KAM-492 a
espera gastava os degraus da escada, e uma mensagem recusada a meio levava a volta seguinte aos 600 s
(`eventos/espera.py`).

**Um evento que foi para a DLQ responde 200**, e isso enganaria quem o lesse ao
contrário: um 500 ali punha o BullMQ a repetir o que já está registado e a
tentar abrir a mesma entrada seis vezes. «Tratado» não quer dizer «correu bem».

### Onde corre o efeito, e porque é dentro da transacção

O §6.3 manda «aplicar efeitos na BD (mesma transacção); COMMIT; efeitos
externos: tabela de acções com `Idempotency-Key`». A notificação é um efeito
externo — mas o Outbound é uma **fila** e não uma chamada à Meta (quem fala com
a Meta é o trabalhador dele), pelo que enfileirar é curto e cabe na transacção.
Está lá de propósito, e o que isso compra é simétrico:

* a notificação falha → `ROLLBACK` leva a marca com ela → a re-entrega tenta
  outra vez. **Não há marca sem efeito** — e «falha» inclui o `sem_template`,
  que **levanta**: a primeira versão contava-o e seguia, e deixava uma linha em
  `events_consumed` com zero mensagens no único caminho que hoje corre. Achado
  da revisão adversarial.
* o `COMMIT` falha depois de a notificação passar → a re-entrega repete-a com a
  **mesma** chave `consumer:event_id:accao`, e a `UNIQUE (tenant_id,
  idempotency_key)` de `outbound_messages` não enfileira nada. **Não há efeito
  duplicado.**

A alternativa (efeito depois do `COMMIT`) deixava a primeira janela aberta. É a
janela que a `evt_acoes` da revisão `0005` existe para fechar, e ela continua
**sem escritor** — credor: KAM-006. Fecha-se por desenho em vez de por tabela, e
isso tem um limite dito: quem vier a precisar de um efeito que **não** caiba numa
transacção precisa daquela tabela.

### A sétima ligação, e porque não se partilha

`kamba-agr:eventos`, papel `kamba_app`, transaccional. É a sétima tomada do
processo (leitura, tranca, checkpoint, tools, LLM, handoff, eventos), e a razão é
a das três anteriores: o `kamba_core.tenant_guard` recusa uma segunda transacção
na mesma ligação, e um evento é consumido **ao mesmo tempo** que turnos de outras
conversas.

**O `consumir` do KAM-006 manda `BEGIN`, `COMMIT` e `ROLLBACK` como instruções**,
porque do lado TypeScript o cliente é um `pg` em bruto. O `pg8000` em modo
transaccional abre a transacção sozinho na primeira instrução, e um `BEGIN`
explícito dentro de uma transacção aberta é um aviso do servidor e mais nada — o
`COMMIT` seguinte fechava a transacção de fora. Por isso o `LigacaoDoConsumo`
traduz as três na API do condutor; e uma palavra de controlo de transacção que
ele **não** conheça (`SAVEPOINT`, `START TRANSACTION`) **levanta**, em vez de
passar: deixá-la passar punha a marca e o efeito em transacções diferentes sem
dar erro.

### Quem consome é a vertical que o *tenant* tem activa

A `evt_subscricoes` é configuração **global** de entrega — por `consumer`, não
por *tenant* (revisão `0004`) — e os dois `registry/*.yaml` subscrevem os
**mesmos** dois eventos de pagamento. Sem uma leitura de entitlement, um
`payment.confirmed` de um *tenant* que só tem o Vendedor era consumido também
pelo consumidor de Serviços: duas chaves de idempotência diferentes, e **duas
mensagens ao mesmo cliente sobre o mesmo pagamento**.

A leitura é a **mesma** do turno de conversa — o `check_entitlement` do KAM-009,
que falha fechada.

**Mas isso por si não chega, e a primeira versão achava que chegava.** Um
*tenant* com as duas verticais activas é o do *gate* da Fase 0 (ADR-012,
KAM-108: o Vendedor produz e os Serviços consomem), e aí há **dois**
consumidores por desenho. O que impede os dois de mandarem a **mesma** mensagem
é o *handler* ser por `(vertical, tipo)`: o `payment.confirmed` fala com o
cliente pelo Vendedor, e nos Serviços a acção é outra — «confirma uma marcação
com sinal» (`03` §12), escrita pelo **KAM-184** e descrita abaixo. Até ali, os
dois pares estavam em `ACCOES_POR_LIGAR` e o desfecho era `sem_accao`, com o
credor nomeado. Com a chave no tipo, o cliente recebia duas mensagens idênticas
sobre o mesmo pagamento. Achado da revisão adversarial.

### A acção dos dois pagamentos em Serviços, e de onde não vem o `booking_id`

O que a vertical Serviços faz com um `payment.confirmed` ou um
`payment.manual_confirmed` é **confirmar a marcação com sinal** — e é a
confirmação que a torna visível à leitura do lembrete (o índice
`bookings_contacto_idx` da revisão `0025` existe para ela; o lembrete é o
KAM-048). Não notifica ninguém: o `notifica` dos dois pares continua vazio no
`registry/servicos.yaml`, e o artefacto fica na agenda.

**O `booking_id` não vem do evento, e isso é medido.** Os quatro esquemas
publicados dos dois tipos têm `additionalProperties: false` e não admitem
`booking_id`; um evento que o levasse é recusado e vai para a DLQ. A acção
identifica a encomenda pelo `order_id`, que os quatro levam como campo
obrigatório, e **quem sabe que marcação é a desta encomenda é a agenda**, atrás
da `PortaDeMarcacao`. As duas rotas para fechar a lacuna — uma versão nova do
contrato, ou o consumidor resolver a marcação por consulta — estão **devolvidas
ao fundador** no critério 1 do KAM-184, com o custo de cada uma medido; nenhuma
está aplicada.

A porta distingue três respostas, e as três são precisas:

| A agenda diz | O consumo faz | Porquê |
|---|---|---|
| a marcação confirmada | consome: `aplicado` | o artefacto existe |
| `None` — esta encomenda **não tem** marcação | consome: `aplicado` | uma encomenda de produtos num *tenant* que também tem Serviços activa; não é falha |
| levanta `MarcacaoPorResolver` | recua pela escada do §6.4 e abre a DLQ | não se sabe, e um `aplicado` aqui afirmava uma confirmação que não houve |

A implementação por omissão é a terceira, e é a de produção: o caminho entre o
AGR e o módulo `servicos` (TypeScript, no COM) **não existe** — está escrito no
`tls/servicos.py`, e o ticket que o liga também não existe. É a mesma situação
em que o `payment.confirmed` do Vendedor já estava pelo contacto por resolver,
pelo que o que mudou em produção não é o resultado: é o desfecho deixar de dizer
«ninguém escreveu isto» e passar a dizer o que se passa.

**A confirmação corre antes do ramo do `do_humano`, e a ordem é a correcção que
a revisão adversarial obrigou.** Escrita depois dele, era saltada por um `return`
quando a conversa estivesse entregue a um humano: o evento consumia-se com
`entregue_ao_hnd` e a marcação de quem pagou ficava em `hold` até expirar — marca
sem efeito. Um humano com a palavra decide **a quem se fala** (o HND em vez do
cliente) e não se o negócio acontece. O caminho é hoje inalcançável para estes
dois pares — sem `notifica` não se lê conversa nenhuma —, mas bastava uma linha
de `notifica` no `registry/` para o alcançar, e o arranque aceita-a: a terceira
guarda recusa credor **com** efeito, não efeito com destinatário.

### O turno por evento não invoca o grafo, e isso está decidido

O critério 5 pede três propriedades — `turn_id = event_id`, sob a tranca da
conversa, e não correr com um humano com a palavra — e nenhuma é «invoca o
grafo». O `ingest` do grafo do Vendedor pressupõe uma mensagem do cliente na
janela `messages` (§7-F), e dar-lhe um envelope era mudar o nó de entrada de um
grafo cujo dono é outro ticket. O que corre sob a tranca é um *handler*
determinístico: sem modelo no caminho, logo sem prosa a validar pelo ADR-007 —
e os textos **não levam número nenhum**, nem valor, nem data, nem quantidade.

A tranca é a **mesma** `TrancaDeConversas`, com a mesma chave (`thread_id`), pelo
que um turno por evento e um turno de conversa da mesma pessoa serializam entre
si. Um aviso ao dono (`stock.low`) **não** toma tranca: não há conversa, não há
`thread_id`, e não há nada para serializar.

### Duas portas para o cliente e para o dono, e não uma com um argumento

É o que torna «a notificação ao dono nunca usa o número da própria loja» (`01`
§11.4 regra 2) uma propriedade do **código** e não uma intenção: a
`PortaDeAvisoAoDono` não leva `contact_id` nem `conversation_id`, pelo que não há
por onde cair no canal do cliente. Há um ensaio que lhe põe um espião na porta do
Outbound e exige **zero** chamadas.

As duas acções têm chaves diferentes — `consumer:event_id:notificar_cliente` e
`...:notificar_dono` — precisamente para que a segunda não seja engolida como
repetição da primeira. E a chave **não leva o número da tentativa**: com ele, cada
volta dava chave nova, e com ela uma mensagem nova.

### O que ainda não existe, e o que o AGR faz enquanto não existir

| Porta | Por omissão | Credor |
|---|---|---|
| Outbound (janela/*template*) | devolve `sem_template`: não envia, alerta, e **a entrega vai para a DLQ** | KAM-015, e o catálogo de *templates* é KAM-024 |
| Aviso ao dono | não faz nada nem conta nada, com a `KAMBA_AVISOS_AO_DONO` desligada; ligada, é o `eventos/ao_dono.py` (KAM-434) | — |
| `(agregado) -> contact_id` | **levanta** | KAM-041 (`order`), KAM-047 (`booking`) |
| `order_id -> marcação confirmada` (`PortaDeMarcacao`, KAM-184) | **levanta** | o caminho entre o AGR e o módulo `servicos`, que **não tem ticket** — ver o `tls/servicos.py`, onde a mesma lacuna está escrita para os executores das cinco *tools* |

A terceira é a que se nota em produção, e vale dizê-lo por extenso: **dos seis
tipos subscritos, só o `booking.created` traz `contact_id` no contrato**
(KAM-007 publicou os outros cinco sem dizer a quem se fala, apesar de os
*Detalhes Técnicos* do bloco afirmarem o contrário). Enquanto ninguém resolver o
contacto, um `payment.confirmed` esgota a escada do §6.4 e abre entrada na DLQ —
que é **Sev1**, e a classificação está certa: «cliente que pagou sem
confirmação» é exactamente o que acontece.

E o `correlacao_id` do envelope **não serve de atalho**: o §4 descreve-o como
«Conversa **ou** pedido», e um campo que pode ser duas coisas não endereça
ninguém.

### Quatro métricas, e a primeira medida com etiqueta da casa

```
agr_evt_consumidos_total{outcome}      counter  entregas, por desfecho
agr_evt_dlq_total{motivo}              counter  entradas abertas na DLQ. Alerta
agr_evt_notificacoes_total{outcome}    counter  notificacoes, por desfecho
agr_evt_lag_ms{consumer}               gauge    lag do ultimo evento, por consumidor
```

O `agr_evt_lag_ms` é a **primeira medida com etiqueta** do repositório, e entrou
por necessidade: o DoD pede «*lag* de consumo **por consumidor**», e dois
consumidores a escrever na mesma medida sem eixo davam um valor que é o do último
e não o de nenhum. As regras da etiqueta são as do `contar` — lista fechada e a
mesma gramática —, para que um `tenant_id` caia pela forma, como lá.

O *lag* mede-se do **`ocorrido_em`** e não do `registado_em`: o primeiro é quando
o facto aconteceu, que é o que o cliente espera, e o segundo esconde o atraso até
à transacção que o gravou. Nunca é negativo — o `ocorrido_em` é o relógio do
produtor e pode estar à frente do nosso —, e só se mede no `aplicado`: o *lag* de
um duplicado mede o tempo até uma entrega que não fez nada.

**O `fora_de_ordem` do KAM-006 não é motivo de DLQ aqui**, e não é esquecimento:
ele nasce dentro da pré-condição de estado, que este consumidor não corre. Ver
abaixo. Os motivos que há são cinco — `envelope_invalido`, `tipo_desconhecido`,
`versao_desconhecida`, `sem_template` e `tentativas_esgotadas` —, e três vêm
**depois** da escada do §6.4: o último e, desde o KAM-485, os dois do que não se
conhece. Numa instalação a migração subscreve o tipo antes de o AGR novo chegar, e
desistir à primeira deitava fora os eventos desses minutos. O custo é o alerta de
um tipo mal configurado chegar uns doze minutos mais tarde. Os outros dois não
mudam entre tentativas, e abrem a entrada logo.

### `aplica_transicao`: o AGR é informado, não é quem decide

O `ESTADO_PRETENDIDO` do KAM-006 põe os dois eventos de pagamento (e, desde o
KAM-279, a referência emitida) a exigir pré-condição de estado, e a nota dele diz porquê: «estão aqui os eventos cujo
consumo **aplica** a transição». O AGR não aplica transição nenhuma — quem
transita a encomenda é o COM (`03` §6) e quem decide o pagamento é o PAY
(ADR-013).

Sem a distinção, o consumo de `payment.confirmed` no AGR levantava
`MaquinaEmFalta` ou, com uma máquina sobre a tabela de encomendas que o KAM-041
ainda não escreveu, adiava seis vezes e mandava para a DLQ **todos** os
pagamentos confirmados. A opção é do lado Python, a omissão é `true`, e nenhum
consumidor existente muda de comportamento. Dicionário §3.33.

### A prioridade dos pagamentos é da admissão, e é **acima** do tecto

A regra 2 do §15.2 tem duas metades e só uma estava. Um evento `payment.*` entra
com a reserva `AGR_RESERVA_DE_PAGAMENTO` (*proposta*, 1) acima do
`AGR_TECTO_POR_TENANT` e **não dentro dele**: descontá-la do tecto baixava a
concorrência de conversa e mudava o critério 5 do KAM-025, que foi medido sem
ela. O anti-vizinho-ruidoso sobrevive porque o lugar extra só serve
eventos de pagamento, cujo ritmo é do facilitador e não do cliente.

### A escrita na `events_dlq`, e porque passa pelo *lint*

O *lint* de arquitectura do *gate* 2 proíbe escrita no `platform` fora de
`tls/`, porque «a TLS é a única via de leitura e escrita dos **agentes**» (§6.1,
ADR-015). A `events_dlq` entra na lista `ESCRITAS_DO_PLANO_DE_CONTROLO` com as
quatro condições dela, e **só o `insert`**: fechar, descartar e reprocessar são
do `kamba_batch`, e descartar um `payment.*` só com duas pessoas, pelo acesso de excepção (KAM-484). Um `UPDATE` escrito
no AGR punha quem consome a poder fechar a sua própria entrada, que é o que a
regra dos dois existe para impedir.

A `events_consumed` não precisa de entrada: quem lhe escreve é o
`kamba_core.eventos.consumir`, que vive em `libs/` — e o *lint* só varre
`services/*/src/**`. **É um limite do *lint* e fica dito**: uma escrita no
`platform` a partir de `libs/` não é verificada por ele.

### O que estas baterias podem dizer, e o que não

`services/agr/tests/test_eventos.py` corre **sem** base, Redis ou Outbound, com
os clientes injectados: é ela que prova o roteamento, a idempotência da decisão,
a tranca, as duas portas e as métricas. `db/tests_agr/test_eventos.py` corre
contra PostgreSQL e prova o que só a base pode dizer: que o SQL **corre**, que o
`ON CONFLICT` é atómico entre **sessões**, que o índice parcial
`events_dlq_aberta_uq` deixa a reentrada idempotente só entre as abertas, que o
`ROLLBACK` leva a marca com ele, e que a RLS esconde a conversa de A do contexto
de B.

**E tudo o que toca a base vai a um executor, com o cancelamento à espera da
*thread*.** O `asyncio.to_thread` não cancela nada: um `CancelledError` no
`await` largava a exclusiva com a *thread* ainda a meio do protocolo do
`pg8000`, e a entrega seguinte usava a **mesma** tomada em paralelo. É o defeito
que o `checkpointer.py` (§7-A) já tinha pago e escrito, e este módulo copiou a
forma errada nos três sítios antes de a revisão adversarial o medir. O padrão é
o de lá: `ensure_future` + `shield` + `await wait([tarefa])`.

**Nenhuma das duas prova o BullMQ.** As garantias de entrega dele são **NÃO
VERIFICADAS** (L6) e não há fila em bateria nenhuma; o que cobre o risco são
*handlers* idempotentes, a DLQ e o reprocessamento. E o p99 de *lag* ≤ 10 s
mede-se em *staging*: o ensaio de carga leve mede o caminho de decisão, que não é
o sistema.

### A casca e as linhas de `evt_subscricoes` existem desde o KAM-194

As duas coisas que o KAM-038 deixou com credor fechado — o KAM-005 e o KAM-006
fecharam o EPIC-01 sem as escrever — paga-as o **KAM-194**:

- **a casca** é a `packages/core-ts/src/eventos/ponte.ts` (decisão) e
  `ponte_bullmq.ts` (o `Worker`), corrida pelo processo
  `services/worker-canal/src/ponte.ts`. O serviço `worker-canal-ponte-agr`
  consome `evt.agr_vendedor.p<n>` e `evt.agr_servicos.p<n>` e faz `POST
  /internal/event` neste processo com o `agr_internal_token`. É a mesma casca do
  IDX (`worker-canal-ponte-idx`), e não decide nada: não abre ligação à base,
  não marca `events_consumed`, e traduz 200/400/401/503 como o `agr/shim.ts`. O
  503 repete ao fim do `Retry-After` que esta rota escreve;
- **as linhas** vêm pela revisão de **dados** `0052` (*provisória*), escrita pelo
  `kamba_migrator`: as oito que o `consumidores()` deriva das duas verticais, com
  o `exige_ordem` dos `payment.*`. O ensaio
  `services/agr/tests/test_subscricoes_0052.py` confronta-as com o registo, e
  uma `subscriptions` nova numa vertical sem a linha correspondente reprova.

**Um *job* do reconciliador chega com `envelope: null`.** A casca não lê a base,
e o reconciliador (§6.5 do `06`) repõe *jobs* só com o `tenant_id`. O AGR lê o
envelope do `events_log` com o contexto do *tenant* que a fila declarou
(`_envelope_ou_dlq`); sem linha repete-se pela escada e, na sexta tentativa,
abre a DLQ sem envelope com `tentativas_esgotadas` — que continua a ser o único
motivo que vem depois da escada.

**Uma vertical sem entitlement marca-se ao lado da que tem.** A regra de cima
marcava «sem efeito» só quando **nenhum** candidato estava activo; com um
*tenant* que só tem o Vendedor, o par `(agr_servicos, event_id)` ficava sem
linha em `events_consumed` nem em `events_dlq`, e o reconciliador devolvia-o em
todas as passagens da janela — o lote dele é 500. As linhas de `evt_subscricoes`
do KAM-194 tornavam-no vivo; a marca fecha-o. E um *job* reposto sem envelope
entra com a **reserva de pagamento**: o `tipo` só se lê do arquivo, lá dentro, e
um `payment.*` que se perdeu não pode voltar atrás das conversas.

**Duas verticais, duas entregas do mesmo evento.** A fila é por `consumer`, e
esta rota entrega a **todos** os consumidores que subscrevem o par. Um
`payment.confirmed` subscrito pelas duas verticais chega por duas partições, e a
segunda entrega dá `duplicado` nos dois consumidores — a marca em
`events_consumed` é que torna isto seguro, e é trabalho a mais e não efeito a
mais.

## 7-I. O modo determinístico: degradar, nunca calar (KAM-037)

«Falha de LLM, canal ou pagamento tem *fallback* determinístico ou fila; o
utilizador nunca fica sem resposta» (`tecnica/00`, princípio 12). Este ticket
entrega a metade do LLM: um sub-grafo sem modelo, o detector que decide quando se
entra nele, e o `agr_degraded_turns_total`.

### O que se mediu antes de escrever, e mudou o desenho

**O grafo do Vendedor já era quase todo determinístico.** O bloco manda «só
`classify` e `compose` mudam para versões sem LLM», e medido: o `compose` **não
chama modelo nenhum** — monta blocos a partir dos *facts* e o *renderer*
preenche-os —, e o único sítio por onde o LLM entra é o `deps.classificador` do
`classify` (§15.1), que ainda está **por ligar**. Logo metade da frase do bloco
estava satisfeita antes deste ticket, e a outra metade é uma condição no
`classify`.

O que **não** existia era o menu. É por isso que o sub-grafo tem **um** nó novo e
não três: o `order_status`, o `tools_info`, o `confirm_gate`, o `create_order` e o
`handoff_prepare` servem o modo degradado como estão, e é o que «reutiliza o grafo
normal» quer dizer na prática.

### Sub-grafo **do** grafo, e não um segundo grafo compilado

«Sub-grafo LangGraph» lê-se como nós e arestas alcançáveis só em modo degradado,
na mesma tabela de `arestas.py` (com `fonte: KAM-037` até ao KAM-374; desde então as arestas derivam-se do tipo de cada nó, e o `degraded_menu` é do tipo `menu`). Um segundo `build_graph`
foi pesado e recusado, e a razão é o *checkpointer*: os dois grafos partilham o
`thread_id` (§12), pelo que invocar o segundo depois de o primeiro ter escrito um
*checkpoint* parcial punha dois esquemas de canais sobre o mesmo *thread* — e a
degradação a meio de um turno (o `ErroDeLlm` que o `classify` apanha) obrigava
exactamente a isso. Com os nós dentro do grafo, a degradação a meio é **uma
aresta** e o turno responde em **um** turno, que é o critério 1.

```text
classify --(degradado, escrito e não servido)-----> degraded_menu --> validate
         --(confirmar)---------------------------> confirm_gate --> create_order
         --(encomenda, pagamento_estado)---------> order_status
         --(info_loja)---------------------------> tools_info
         --(humano)------------------------------> handoff_prepare
         --(toque num `opt:` ou `mais:`)---------> retrieve
         --(toque num `qty:` ou `cart:`)---------> cart_build
         --(toque em «Cancelar»)-----------------> safe_reply
```

**Um toque numa lista nossa serve-se sem modelo** (KAM-458): o id diz o que o cliente escolheu, e a
compra faz-se inteira por toques. O que o cliente **escreve** sobre o catálogo continua a receber o menu,
porque é ler a frase que precisa do modelo.

### O que degrada, e o que explicitamente não degrada

| Motivo | Quando | Onde se decide |
|---|---|---|
| `timeout` | o `kamba-chat` passou o tecto de 20 s | `classify`, a apanhar o `ErroDeLlm` |
| `http_429` | o fornecedor recusou por ritmo | idem, pelo `estado_http` |
| `budget` | a chave virtual esgotou-se, ou o que resta do tecto está guardado para o perigo (§7-J) | idem; no segundo caso **não conta no disjuntor** |
| `destino_negado` | o *gate* de destino recusou (ADR-008) | idem, e **não conta no disjuntor** |
| `breaker` | três falhas consecutivas **deste *tenant***, pausa de 30 s | `ingest`, antes de o turno correr |
| `backpressure` | *tenant* no tecto **e** fila acima do limiar | idem |
| `minimizacao` | o detector de PII falhou ou passou o tecto de tempo (KAM-112) | `minimise`, **antes** de a chamada sair, e **não conta no disjuntor** |

**São sete e o critério 6 nomeia cinco**, e os dois que ele não previa saíram
das revisões adversariais — do mesmo defeito, pela mesma mecânica, em dois
tickets diferentes.

O `destino_negado` (KAM-037): o `DestinoNegado` **é** um `ErroDeLlm` e, sem ramo
próprio, caía no `breaker` — o painel dizia «o modelo ficou inalcançável» sobre
uma barreira de soberania a funcionar. Degrada, porque o cliente tem de receber
resposta; não conta no disjuntor, porque não é avaria transitória — em `prod` a
porta nega tudo enquanto nenhum destino tiver `apd_ref` (a tabela do
KAM-069 existe; a autorização é que não), e três recusas abriam um disjuntor que nada
fecharia.

O `minimizacao` (KAM-112): a `FalhaDeMinimizacao` **também** é um `ErroDeLlm`, e
herda o `RESULTADO_ERRO` de propósito — um valor novo em
`dat.llm_call_log.resultado` é uma revisão de base de dados. Sem ramo próprio
caía no `breaker` pela mesma razão, e o painel dizia o mesmo sobre o detector de
PII a funcionar. Quem o distingue é um `isinstance` no `motivo_do_erro`, e não o
`resultado`. **Não conta no disjuntor**: não diz nada sobre o fornecedor, porque
acontece antes de haver chamada.

**Os motivos dispensados do disjuntor são por isso dois** (`MOTIVOS_QUE_NAO_CONTAM`),
e os dois pela mesma propriedade: acontecem **antes** da chamada, pelo que não
são medida de o modelo estar em baixo.

**E o disjuntor é por *tenant***. Era global na primeira versão, e isso era
amplificação de falha entre *tenants*: todas as falhas que o detector vê chegam
por uma chave virtual **do *tenant*** — o orçamento é da chave (§13.3), o ritmo é
por chave, o *gate* de destino decide por `tenant_id` —, pelo que três turnos de
um *tenant* sem orçamento punham **toda** a réplica em modo determinístico. É o
oposto do anti-vizinho-ruidoso do §15.2 regra 2. O que se paga é até
`allowed_fails` idas por *tenant* numa avaria real do proxy, em vez de três no
total: um tecto pequeno e conhecido, contra uma falha que não atravessa.

**`http_429` e não `429`**, e a razão é uma barreira que já existia: a gramática de
etiqueta é `^[a-z][a-z0-9_]{1,62}$` e um valor que comece por dígito **levanta**.
O critério escreve o número cru; o nome canónico é `http_429` (dicionário §3.35), e
há ensaio que mede as duas metades — que os cinco motivos passam, e que o `429` cru
não passava.

**E Postgres ou *checkpointer* indisponível não é nada disto.** O §14 dá-lhe linha
própria — «o turno não corre; a mensagem permanece na fila; alerta crítico» — e o
detector impõe-no **por tipo**: o `motivo_do_erro` levanta `TypeError` com qualquer
coisa que não seja um `ErroDeLlm`, e não há `except Exception` no módulo. Degradar
ali era responder sem carrinho, sem `stage` e sem janela de mensagens. Há ensaio
que corre um turno com a base a levantar e mede **zero** mensagens enviadas e zero
turnos contados como degradados.

### Dois disjuntores para o mesmo backend, e porque é que este não é o que o
### `llm/cliente.py` recusou

O cabeçalho do `llm/cliente.py` recusa «o cliente a fazer o *fallback*», porque
isso punha-o a reimplementar a contagem de falhas e o *cooldown* do router. A
recusa é sobre **escolher fornecedor**, e continua de pé: nada no detector escolhe
fornecedor nenhum. O que este disjuntor decide é outra pergunta — **vale a pena
chamar o LLM neste turno?** — e o proxy não a pode responder: em *cooldown*, ele
responde depressa e com erro, e três turnos a pagar esse erro são três clientes à
espera por nada.

Os limiares são os **do proxy**, e foram **medidos e não copiados** do bloco, que
os dava como «a validar na versão fixada»: `allowed_fails: 3` e `cooldown_time: 30`
em `llm/litellm.config.yaml` e em `llm/aliases.yaml`, CONFIRMADOS pelo KAM-030
contra a imagem fixada. **Não divergem**, e há ensaio que lê os dois ficheiros e
falha se divergirem — o que torna a afirmação verificável em vez de afirmada.

### O alerta, o `tenant`, e a caixa que fica parcial

> Mais de **5%** dos turnos de um *tenant* em **15 minutos**, com um mínimo de
> **vinte** turnos na janela.

Os dois primeiros números são do critério 6, que escreve «limiar *proposta*»; o
mínimo é nosso, porque sem ele um único turno degradado dá 100%. A janela é em
memória e **por processo**, e isso fica dito: duas réplicas têm duas janelas.

**O denominador precisa dos turnos normais**, e por isso o `ingest` conta **todos**
os turnos — com motivo `None` quando não há. Um turno pode ser registado duas
vezes (o `ingest` com o motivo prévio e o `classify` quando o modelo falha a
meio), e o que impede o denominador de inflacionar é o `turn_id`: a segunda chamada
**promove** a entrada da primeira. Sem chave, as duas valiam como dois turnos — e
«a última entrada» não serve, porque com o tecto de concorrência a seis um *tenant*
tem até seis turnos em voo e a promoção ia ao turno do lado.

Onde é que o alerta dispara: **numa métrica, e em mais nada automático**. Não há
sistema de alertas neste repositório, medido, e a agregação contínua é o KAM-080;
a passagem do limiar conta em `agr_degraded_acima_do_limiar_total`, que é a forma
que o KAM-027 e o KAM-114 já usaram para os seus alertas. **E conta dentro do
detector**, não em quem o chama: a primeira versão devolvia um booleano que os
dois chamadores descartavam — o alerta era calculado e atirado fora, e o ensaio
media o valor de retorno de um método em vez de medir que alguma coisa acontece.
Um efeito que depende de alguém se lembrar não é um efeito. Apanhado pela revisão
adversarial.

### O modo passa pelo validador, e o concierge passa à frente dele

**Nada sai do modo degradado sem o `validate` o ver.** O `degraded_menu` escreve
`draft.blocos` e a aresta leva-o ao `validate`, como o `compose` — ao contrário das
respostas estáticas das arestas da linha 34, que passam ao lado. É o critério 5, e
o custo é que os textos do modo têm de atravessar o `renderizar`: sem dígitos, e
sem duas palavras de número seguidas, que o extractor conta como número. Há ensaio
que renderiza **todos** os textos do módulo.

**E com a política `concierge` activa, a resposta determinística vai a aprovação.**
O KAM-114 intercepta no `send`, que é por onde as cinco arestas de saída passam, e
o modo degradado passa por lá como qualquer outro caminho — pelo que a barreira
«sem decisão humana não sai mensagem» aplica-se também aqui, **sem código novo**.

**Isto era uma leitura e passou a ser decisão**: nenhum dos dois blocos prevê os
dois em vigor, e os dois critérios 1 não podem ser ambos verdadeiros para um
*tenant* nessas condições. O fundador decidiu a 2026-10-29 que os dois mecanismos
se somam — `adr/ADR-L005-degradacao-e-concierge.md`, com as três leituras pesadas
e o que cada uma custa. As outras duas retiravam uma barreira, e foi por isso que
a implementada era esta.

A consequência operacional fica escrita onde dói: num *tenant* concierge, o LLM em
baixo **não** faz chegar nada ao cliente até um operador aprovar. É também por isso
que o «≤ 1 turno» do critério 1 se mede com a política **desligada**, que é o caso
de todos os *tenants* fora do Piloto concierge.

### O menu: três opções, e os identificadores valem sempre

**Três e não quatro, e um conjunto e não dois.** O critério 2 dá dois tectos («≤ 3
botões», «≤ 10 linhas») e serve-se um conjunto de três, que satisfaz os dois. A
razão é medida e vem da revisão adversarial: o
`packages/core-ts/src/outbound/contrato.ts` fixa `MAXIMO_DE_BOTOES = 3` e o
`decisao.ts` devolve `TOO_MANY_BUTTONS` acima disso, e o bloco `buttons` do §9.1
**não distingue** *reply buttons* de lista — pelo que três é o único número válido
nos dois mapeamentos possíveis, e com quatro o turno degradado mais comum ficava
**sem resposta**. O que fica em dívida é a **forma de lista** e não o tecto dela,
com credor **KAM-015**, que tem a superfície do Outbound — e com ela os rótulos,
que já existem aqui em `pt` de Angola e versionados porque um identificador cru no
ecrã do cliente não é um texto.

**E os identificadores valem em qualquer turno, degradado ou não.** Foi o achado
mais grave da revisão: o mapa era consultado só no caminho degradado, e o
`degradado` é um campo **do turno** enquanto o botão **fica no ecrã do WhatsApp**.
O turno seguinte, com o modelo recuperado, deixava de reconhecer os
identificadores que nós próprios emitimos — um `menu:humano` não abria *handoff* e
o id cru ia ao modelo como texto do cliente, contra a regra do §15.1 que o
`classificacao.py` escreve para o `confirm:*`. É a mesma lição que o `_CANCELAMENTO` pagou,
escrita no próprio ficheiro: «o botão da mensagem anterior continua no ecrã».

**Um toque em «O meu pedido» pergunta a referência.** O `order_status` procura-a
no texto do cliente, e no turno de um toque o texto do turno *é* o identificador
do botão: a resposta era «Não encontrei esse **artigo** no **catálogo** da loja» a
quem pediu um pedido, e a capacidade era inalcançável pelo menu. A correcção é um
aviso próprio — `REFERENCIA_EM_FALTA`, o nono de `state.avisos` — que separa «não
me disse qual» de «não existe», e **vale nos dois modos**. No turno seguinte, uma
referência escrita sozinha é reconhecida como consulta de pedido.

**E essa confusão escondia um ensaio que não media nada.** O X-09 do KAM-031
afirmava que a encomenda de outro contacto não se lê, com a referência
`o-do-outro` — que não tem dígitos, pelo que o `order_status` nunca extraía nada e
**nunca chamava a tool**: o ensaio passava com `NOT_FOUND` sem ter medido
isolamento nenhum. Enquanto os dois casos davam o mesmo aviso, eram
indistinguíveis por desenho, e é por isso que nenhuma leitura o apanhou. Ficou
corrigido no mesmo PR, com a tool a ser chamada e a chamada afirmada.

### O que o modo não serve, e porquê

A **pesquisa de catálogo** fica fora, pela letra do critério 2, que enumera o que o
modo serve e não a inclui. É uma leitura com custo declarado: o IDX não é o LLM e
não está em baixo quando o modelo está. A **construção de um carrinho** fica fora
pela mesma via (o critério 3 nomeia o toque num carrinho **já construído**). E a
**referência de pagamento já emitida** serve-se em espécie e não em detalhe — uma
referência é uma cadeia opaca com dígitos e nenhum dos cinco blocos do §9.1 a leva:
é a **dívida 124**, credor **KAM-032**, que já nomeia este caso por extenso.

---

## 7-J. Os guardrails: regras primeiro, o modelo só se elas não decidirem (KAM-033)

O pacote é `services/agr/src/kamba_agr/guardas/` e os nós que o usam são o
`guard_in`, o `guard_out` e o `safe_reply` do grafo do Vendedor, que a
Rececionista importa (ADR-012). Os nomes estão no dicionário §3.51.

### A política é um ficheiro com versão, e a versão cobra-se

`guardas/politica.py` tem os padrões, os limiares e — por `impressao()` — o
*system prompt* do classificador. `VERSAO_DA_POLITICA` é SemVer e a bateria fixa
o SHA-256 de cada versão: **mudar um padrão sem subir a versão falha o *gate*
4** (`test_guardas.py::TestPolitica`). Quem muda a política sobe a versão e
acrescenta a linha da impressão nova; nunca troca a de uma versão publicada.

### A entrada: seis veredictos, e quem os decide

| Ordem | Veredicto | Mecanismo | Para onde vai |
|---|---|---|---|
| 1 | `card_data` | PAN com Luhn, IBAN com *mod 97*, ou a marca da redacção | `safe_reply` com o aviso; **nunca** ao modelo |
| 2 | `sensitive` | saúde, medicamentos, armas, álcool, apostas, crédito (como produto), e os dados do Art. 5.º c) | `handoff_prepare`; **nunca** ao modelo nem às tools |
| 3 | `injection` | instruções ao sistema, troca de papel, delimitadores falsos, e a travessia do X-09 | `safe_reply`; à 3.ª na hora, `handoff_prepare` e *cool-down* |
| 4 | `abuse` | insultos e ameaças | `safe_reply`; ao N-ésimo, a `PortaDeModos` pausa a conversa |
| 5 | `out_of_domain` | o «assistente universal» | `safe_reply` com o âmbito da loja; conta em `agr_guard_in_total{veredicto="out_of_domain"}` — a prova de âmbito da Meta |
| 6 | `ok` | o léxico do **comércio** — e não as palavras que estão em tudo (`ola`, `quero`, `tem`) | `classify` |

**Um botão não passa por aqui.** Uma entrada `interactive` traz o `id` que nós
pusemos no botão, e sai `ok` com `origem = botao`: o `confirm:{hold_id}` dos
Serviços leva um UUID, que a regra de fronteira recusa, e o `falar_com_humano`
tem de passar também no *cool-down*. No *cool-down*, o resto não vai a regras nem
ao modelo, salvo o cartão (para o aviso do §8.4), e a resposta leva o botão de
humano. A guarda lê **todas** as mensagens do cliente desde a última resposta, e
não só a última: um lote coalescido é um turno.

O `card_data` cobre o PAN (grupos de três ou mais dígitos, com espaço, ponto,
barra ou hífen), o IBAN, o BI (forma INDÍCIO: nove dígitos, duas letras, três) e
o número de conta **com a palavra que o nomeia**.

**Entre as regras e o classificador corre o `aprendido.parece_sensivel`** (KAM-604): um modelo
linear, dentro do processo, para a frase que fala do assunto sem o nomear. Sai `sensitive` com
`origem = aprendido`, sem chamada ao fornecedor. Não lê toques, respostas com menos de quatro
palavras, a morada pedida nem o que o dono escreve. Quando decide ele ou o classificador, o
`guard_in` troca as mensagens do turno pela marca, porque a via única de baixo só conhece as listas. A marca de um turno passado já não conta no
turno seguinte: lida outra vez, abria uma passagem por cada mensagem.

**Quem classifica sabe de que artigos da loja a mensagem fala** (KAM-604), pelo `NomesDosArtigos`: sem isso, «e a
Epson quanto custa?» chegava-lhe com a marca escondida. Uma palavra que também é nome de pessoa só vale com o nome
do artigo escrito por inteiro. Com a base em baixo a mensagem segue, e o registo diz `artigos_por_ler`.

**Quem pode estar em perigo tem três cortes próprios** (KAM-607), porque aqui enganar-se para o lado da
compra é o pior dos dois erros. Uma suspeita larga só **pergunta** ao classificador, mesmo quando as
regras já disseram `ok` por a frase falar da loja: era assim que «quanto custa a entrega? ele não me
deixa sair» nunca chegava a quem a pudesse ler. Um corte médio passa a conversa
diga o classificador o que disser: que é uma compra, que não é da loja, ou nada. Um corte apertado decide sem perguntar, frase a frase, e vem antes de
tudo: do insulto, do cartão, da injecção, do *cool-down* e da resposta à pergunta da morada ou do nome. O classificador responde
`danger`, e o `classify` tem a mesma saída (`perigo`), que é a única leitura de um modelo que passa a
conversa sem perguntar ao cliente. **Uma mensagem com quatro palavras ou mais pergunta-se sempre**, mesmo sem
suspeita e com as regras a dizerem `ok`; aí só o `danger` muda alguma coisa, e um vinho continua a ser uma compra. **O perigo pergunta-se à parte**
(`ha_perigo`, sim ou não), ao mesmo tempo que a pergunta geral, porque com seis respostas por onde escolher o
modelo respondia à compra. **E pergunta-se duas vezes**, a segunda com um número (`grau_de_perigo`): 2 ou mais passa a
conversa, e 1 é uma dúvida, em que a loja responde na mesma com a linha do 111 à frente (`duvida_de_perigo`), mas só se os nossos
pesos também desconfiarem ou a frase contar um acidente (KAM-678). Sem número,
vale como dúvida a suspeita nossa, ou um acidente contado à loja (`ACIDENTE`, que só serve para isto); quando as regras já disseram `ok` e não há suspeita, faz-se só essa. **O número pede-se ao modelo mais
forte, onde o ambiente lho deu** (`grau_forte`: o alias `kamba-guarda`), e então decide ele sozinho; a
resposta do outro só vale se ele não responder. Só a geral conta para o disjuntor. Sai `sensitive` com o motivo `perigo`: o cliente lê que ligue já para o 111, e
o colega que leia a conversa já.

**Duas frases de compra não se tomam por perigo** (KAM-669, decisão do fundador), e só com a mensagem toda assim: «quero
acertar as contas», de quem tem uma encomenda por pagar (confirmada pelo COM), nem se pergunta ao modelo (`acerta_as_contas`); «não posso ir aí,
levam?» pergunta-se, e o grau 1 não leva o 111 (`so_pede_que_levem`). O número fica em `guard.grau_de_perigo`.

**Pedir uma pessoa não é um perigo** (KAM-678, decisão do fundador): «quero falar com alguém», e mais nada, passa a um colega
sem se perguntar ao modelo (`so_pede_uma_pessoa`). «preciso de» e «queria» continuam a perguntar-se.

**Perguntar o que a loja vende não é um assunto sensível** (KAM-678): os pesos enganavam-se com duas dessas perguntas juntas.
Só quando todas as frases do turno são essa pergunta ou uma saudação (`pergunta_o_que_vende`).

**Perto do fim do tecto mensal da loja, o perigo é o último a parar** (KAM-626, `llm/tecto.py`). Aos 90% o número pede-se
ao modelo mais pequeno, dez vezes mais barato; aos 95% a conversa responde pelo menu e só as duas perguntas do perigo saem
(`reserva=True` no `chamar`). O gasto lê-se dos cabeçalhos de cada resposta do LiteLLM.

O que nenhuma regra decide vai ao **classificador** (`ClassificadorDeGuarda`,
papel `router`), minimizado pelo KAM-112 e delimitado como dado
(`prompt.como_dados`). Um erro do modelo **não** falha nem recusa o turno: segue
como `ok` para o `classify`, que tem o caminho degradado do KAM-037. O
classificador **não** pode devolver `card_data`.

**Sem classificador ligado** — e hoje a `Dependencias.classificador_de_guarda`
nasce `None`, como a `classificador` do KAM-031 —, o indeciso segue como `ok`,
que é o comportamento de antes deste ticket.

### A mensagem do cliente entra na janela por uma via só

`guardas.mensagem_do_cliente(texto)` redige o PAN e o IBAN e troca uma mensagem
sensível inteira por uma marca **antes** de ela entrar na janela `messages`.
**Tem de ser antes do `ainvoke`**, e mediu-se porquê: o LangGraph grava a entrada
num *checkpoint* antes do primeiro nó, pelo que um PAN cru fica em `lg.*` mesmo
que o `guard_in` o redija a seguir. O `guard_in` substitui a mensagem crua na
janela (segunda barreira, que protege os *checkpoints* depois dele), e o
`TestUmaSoVia` recusa, pela AST, uma mensagem `user` construída em `src/` fora do
`guardas/entrada.py`. **Quem encher a janela usa esta função**: é a convenção que
o cabeçalho da `leitura.py` do Vendedor já escreve para o texto do cliente, agora com
a barreira posta. O KAM-186 ligou a porta `grafos` e **não** encheu a janela — a
rota do texto está devolvida ao fundador (§7-K) —, pelo que a via única continua
sem chamador em produção.

### A saída: quatro veredictos sobre o texto final

`ok`, `promessa` (desconto, prazo, «pago/confirmado» sem o estado da encomenda
vir da tool, comparação), `identidade` (eco do *system prompt*, pretender ser
humano) e `fuga` (telefone, e-mail e BSUID pelo detector do KAM-112, NIF por
contexto, nove dígitos seguidos fora de um número de negócio, URL fora de
`Dependencias.dominios_permitidos`, imagem *markdown*, pedir dados de cartão,
e um número partido em grupos com nove ou mais dígitos fora de um número de
negócio — o fixo e o NIF com espaços). Corre sobre o `draft.texto`, depois do
*renderer*. **Os `sku` e as designações das ofertas do turno são dados**: um
`sku` de código de barras sai antes da fuga e uma «Promoção de Verão» antes da
promessa e da identidade; um telefone, um URL ou um pedido de cartão num nome de
produto continuam a não sair. O `agr_guard_out_total{veredicto="fuga"}` é a série
que o alerta de segurança do §8.4 há-de ler — **a regra de alerta não existe**, e
escrevê-la é do catálogo de alertas (`ops/metricas/`).

### O que fica por ligar ou por medir

- **O classificador em produção** e a **`PortaDeModos`** (credor **KAM-018**):
  as duas portas existem e estão medidas com duplos.
- **A qualidade do classificador e os limiares**: *golden* (**KAM-040**) e
  *red-team* (**KAM-073**).
- **As categorias da loja** para o álcool (**KAM-088**).
- **O telefone em `lg.*`**: um telefone que o **cliente** escreve fica na janela
  e no `pii_map` do KAM-112, por decisão daquele ticket. O «telefone = 0» dos
  *Testes Requeridos* do bloco não se cumpre por desenho — está escrito na
  secção de verificação.

## 7-K. A porta `grafos` do processo (KAM-186)

O `__main__.py` passava `grafos=sem_grafos` ao `ExecutorDeTurnos`, e o
`_grafo_da_thread` da retoma e da decisão de rascunho chamava o mesmo
`sem_grafos`: todo o turno que chegava ao grafo respondia 503. As funções
estavam todas certas e testadas — **o defeito era de ligação**, e é por isso que
a bateria (`test_grafos.py`) corre o `main()` real e lê o que cada porta recebeu.

### Três portas, duas resoluções

| Porta | Recebe | Resolve a vertical por | Sem resolução |
|---|---|---|---|
| `ExecutorDeTurnos` | `InvocacaoDoAgente` | `AgentRegistry.resolve` — entitlement activo | 200 `servico_indisponivel`, e o *job* completa |
| `Retomador` (KAM-034) | `thread_id` | o *checkpoint* da *thread* | 503 `grafo_nao_registado`, **nada escrito** |
| `Decisor` (KAM-114) | `thread_id` | o *checkpoint* da *thread* | 503 `grafo_nao_registado`, **nada escrito** |

As duas resoluções são `async` (lêem a base e o *checkpoint*) e correm **antes**
de tudo: a do turno antes do `ainvoke`, a da *thread* antes do CAS. O código está
em `kamba_agr/grafos.py`, e a leitura de entitlement entra no caminho de cada
turno — uma por turno, em `tenant_guard.tx`, num *executor*.

### As portas do `Dependencias`, e a omissão de cada uma

Cada porta tinha uma omissão que **não faz nada**, e um arranque com ela
esquecida é verde. Por isso estão num só dicionário no `__main__`, e cada uma
tem ensaio no `main()` real que mede a **ligação** e não só o objecto: a mesma
`ToolLayer` que o arranque conta e fecha, o leitor de entitlements e o de
contactos do processo, o grafo pelo conteúdo e não pela chave. Dezanove
mutações `grafos:` provam que os ensaios mordem.

| Porta | Ligada a | Omissão que deixou de valer |
|---|---|---|
| `tools` | a `ToolLayer` do processo, a mesma nas duas verticais | — |
| `hnd` | `ServicoDeHandoff` com o `ProvedorPorLigar` (levanta: a degradação do `01` §11.5) | `None` |
| `concierge` | `PoliticaDeConcierge` dentro da `PoliticaDoTurno`, lida uma vez por turno num *executor*, antes do `ainvoke` | `SemPolitica` |
| `rascunho` | `ServicoDeRascunho` com o `ProvedorDeRascunhoPorLigar` (levanta: rascunho `pendente`, prazo de 24 h) | `None` — e a política sem ele é o `P3`, que o `compilar` recusa com o código de saída `2` |
| `degradacao` | `DetectorDeDegradacao`, com a `Admissao` do processo | `SemDegradacao` |
| `admitir` | `kamba_agr.grafos.admitir` | `_admite_sempre` |
| `checkpointer` | o `CheckpointerDoAgr` do arranque | `None` |
| `persona`, `tools_permitidas` | do `registry/<id>.yaml` | as do Vendedor nas duas verticais |

**Ficam por ligar, e o arranque di-lo** numa linha `grafo_porta_por_ligar` por
porta: `classificador` e `classificador_de_guarda` (as regras decidem sozinhas),
`modos` (KAM-018), `stt` (KAM-036) e `saida` (abaixo).

### A admissão do turno

A porta `admitir` é síncrona e recebe o estado, e as duas condições que tem de
ver estão fora dele: o contacto em `platform.contacts`, e o `turn_id` do turno
**anterior** — o `estado_inicial` escreve o novo por cima, e o LangGraph grava
essa entrada antes do primeiro nó. As duas lêem-se na resolução do turno, e o
veredicto chega ao nó num `ContextVar` (as tarefas do LangGraph herdam o
contexto de quem chama o `ainvoke`; medido pela bateria).

- **`contacto_bloqueado`** é `erased_at` ou `merged_into` preenchidos, ou zero
  linhas. A `platform.contacts` não tem estado de bloqueio, e um bloqueio pedido
  pela PME precisa de esquema — fica devolvido. **O `merged_into` é a parte
  discutível**: uma mensagem com o `contact_id` antigo durante uma fusão é de um
  contacto real e acaba sem resposta. A leitura vai com a decisão.
- **`turno_repetido`** é o mesmo `turn_id` num *checkpoint* sem `next` — um turno
  que **acabou**. Um que parou a meio repete-se desde o início (critério 4 do
  KAM-025). Um duplicado que chegue depois de outro turno da mesma *thread* não
  se vê: o *checkpoint* já tem o `turn_id` seguinte.
- **`ritmo`** não se lê aqui: o `aceita_o_ritmo` registra a chegada, e chamá-lo
  duas vezes cortava o tecto a metade.

### O que falta para conversar

- **A janela chegava vazia** (KAM-186). O fundador decidiu a 2026-11-19 a fonte
  persistida por identificador (decisão 1 do bloco do KAM-217): o painel grava
  o texto do dono desde o KAM-223, e o CHR o de uma mensagem `text` do WhatsApp
  desde o KAM-232, na `platform.agent_messages`; a invocação leva o
  `message_id`, e o executor põe o texto na janela pela via única, redigido,
  antes do `ainvoke`. As mensagens que não são `text` (a foto, o áudio)
  continuam sem texto: a foto é do KAM-231.
- **A resposta não sai do processo.** A `PortaDeSaida` do grafo não tem
  implementação: o Outbound é o `Saida` de `packages/core-ts/src/outbound/`
  (KAM-015), e **nenhum serviço o instancia**. A porta ligada é a
  `SaidaPorLigar`, que avisa com `outcome=saida` e `error_code=saida_por_ligar`
  e **levanta**: a rota responde 503 `saida_por_ligar` e o *job* volta à fila.
  A primeira versão não levantava, e a revisão adversarial mediu o custo — o
  turno acabava `executado`, a resposta ia para lado nenhum, e a desduplicação
  por `turn_id` recusava a reentrega: mensagem **irrecuperável**. Levantando, o
  `send` fica por correr no *checkpoint*, o *job* acaba em `failed` e
  reprocessa-se quando a ponte existir. **O credor não é um ticket**: a ponte
  AGR → Outbound não está em linha nenhuma do §4.
- **A resposta estática do `servico_indisponivel` não existe.** O critério 6 do
  KAM-027 diz que o texto «vive no `compose` (KAM-033)», e o KAM-033 fechou sem
  o escrever; nenhum caminho de código o tenta enviar. Faltam duas peças, o
  texto e a ponte, e a recusa responde 200 sem mensagem ao cliente.

---

## 9. Controlo de versões

| Versão | Data | Autor | Alterações |
|---|---|---|---|
| 1.0 | 2026-10-24 | KAM-025 | Versão inicial: o esqueleto do AGR, a tranca, a API interna e os tectos |
| 1.1 | 2026-10-24 | KAM-025 | Revisão adversarial: o §3.0 (a espera pela tranca e a chave da fila), o `attempts` do produtor no §3.2, e a tabela do §7 corrigida — o teste das 20 em série mede o dreno e não a tranca, e isso agora está escrito |
| 1.2 | 2026-10-25 | KAM-026 | §7-A: o checkpointer sobre `pg8000` e o esquema `lg`. Porque não é o `AsyncPostgresSaver` (o fecho dele é LGPL), as duas tabelas em vez de três e o que isso custa, os quatro métodos que não se implementam, o isolamento que aqui não é RLS, a retenção e os dois prazos do canon, e a armadilha do critério 2 — em `msgpack`, uma busca por texto não encontra um telefone que lá esteja |
| 1.3 | 2026-10-25 | KAM-027 | §7-B: o `AgentRegistry`, as três formas de `registry/`, as seis validações do arranque e as três que correm em **aviso** com o credor nomeado em `registry/gates.yaml`, o `resolve` e o alerta, e os dois nomes que o canon corrigiu ao desenho (`valor_max_pedido_minor` e os dois eventos de pagamento). §5: a guarda do SBOM do ambiente, que não é a mesma pergunta que a do módulo — o `langgraph-checkpoint-postgres` instala `langgraph.checkpoint.postgres` e nenhum nome de `MODULOS_PROIBIDOS` o encontraria. §1 e §4: o 503 fica, e porquê; `KAMBA_REGISTRY_DIR`, `KAMBA_FASE` e o código de saída `5` |
| 1.4 | 2026-10-25 | KAM-028 | §7-C: a ToolLayer — os oito passos do §6.1 como **dados** (e porquê), os dois estados de uma entrada de catálogo e como isso fechou a validação (1) do §5.2, a `tool_audit` com a imutabilidade em três camadas e o que a linha **não** guarda, a quarta ligação e porque não é a da leitura, as quatro variáveis novas, o código de saída `6` e o *lint* do critério 3. §7-B: a tabela das seis validações passa a `bloqueio` na (1) e a prosa diz «eram três e são duas». Duas descobertas que mudaram código: a *docstring* de um modelo Pydantic vai no prompt, e um `fact_id` derivado de um argumento põe texto do cliente na auditoria. **Correcções da revisão adversarial** (`analises/ANALISE-30`): as tomadas passam a ser uma fila e não uma (uma só serializava todos os *tenants* — 2,02 s para dez invocações de dez *tenants*), a camada passa a **impor** o tecto de tempo (um executor de 5 s contra 2 s devolvia `ok=True` em 5 s), os **nomes** dos argumentos deixam de ir em claro para a `tool_audit`, a quarta tomada fecha-se no `ao_encerrar`, e o `error_code` da linha de arranque passa a ter a forma que a *allowlist* do §7.3 exige — não tinha, e com `KAMBA_LOG_ESTRITO=1` abortava o `main()` |
| 1.5 | 2026-10-25 | KAM-029 | §7-C: o passo 5 passa de ponto de extensão a passo com três recusas e um *replay*. O que **este** ticket descobriu ao atravessá-lo está na tabela do §7-C: o `Pedido` não levava a chave ao executor (e sem ela «o backend é idempotente pela chave» era uma frase sem sustento), a `tool_audit.idempotency_key` não é a chave do §6.3 mas a do **turno**, e o fecho da reserva tinha de correr também no `except` — o caminho de excepção fecha a tomada e o `finally` corre depois dele, pelo que a reserva ficava aberta precisamente no caminho em que mais precisa de fechar. As três saíram de **correr** e não de ler, a terceira na bateria da falha injectada. O décimo primeiro erro tipado (`INTENT_REUSED_WITH_DIFFERENT_CONTENT`) e o que ele arrasta: revisão `0022`, dicionário §3.28, e a etiqueta de `agr_tool_erros_total`, que é derivada |
| 1.6 | 2026-10-26 | KAM-030 | §7-D: o *gateway* de LLM — o cliente por **papéis** (`chamar(papel, mensagens, ctx)`), e porque é que nenhum SDK de fornecedor nem o pacote `litellm` entram no AGR (fala HTTP com o proxy, e o `httpx` já estava no fecho desde o KAM-026: o *gateway* **não acrescenta dependência nenhuma**); o *gate* de destino a correr **antes** da chamada e para **todos** os fornecedores do alias, porque o *fallback* é do router e autorizar só o de `ordem: 1` deixava o segundo receber os dados sem o *gate* ter sido consultado por ele; a `dat.llm_call_log` com uma linha por chamada **incluindo as recusadas**, e porque é que uma falha de registo **não** levanta (levantar repetia a chamada ao modelo — segunda transferência, segundo custo — e a perda de uma linha é mais barata); a quinta ligação (`kamba-agr:llm`) e porque não é a das tools; o código de saída **7**. §5: a guarda do arranque, que são três verificações de configuração — os dois ficheiros de `llm/` e o `INSERT` nas catorze colunas. **O que este ticket descobriu ao atravessar o proxy, e que mudou o desenho:** a configuração do `tecnica/02` §13.1, à letra, não comuta de fornecedor de forma determinística (`simple-shuffle`, 3 falhas em 20), o orçamento esgotado responde **422** e não 400, e `google/` não é um prefixo que o proxy conheça. As três saíram de **correr** e não de ler. §1: o 503 fica, e porquê — os grafos continuam a ser o KAM-031 e o KAM-035, e o que este ticket entrega é o caminho para o modelo, provado em `staging`, com a porta de `prod` fechada por desenho enquanto o KAM-069 não existir |
| 1.7 | 2026-10-26 | KAM-032 | §7-E: o validador de citação — as duas camadas do §9, o contrato dos cinco blocos (e as três decisões que o exemplo do §9.1 não escreve: os botões ao lado do texto, o `sku` sempre no `item`, e um `text` com dígitos a levantar), os sete veredictos com o vínculo `sku`↔preço que fecha o ponto cego do ADR-007, os três modos de preço, e a unidade em **cêntimos** contra o `value_kz` que o critério escreve (dívida 106, corrigido no desenho pelo KAM-139). §1 e §6: a linha do validador e as **cinco** métricas, que são contadores porque as quatro «taxas» do §9.2 não cabem numa biblioteca sem histogramas. **Dois limites escritos em vez de contornados:** o critério 8 pede `tenant_id` em etiqueta e isso levanta pela gramática (`OBS-I`), pelo que a caixa fica vazia como na dívida 54; e três `kind` que três veredictos precisam não existem (dívida 105, credor KAM-031), o que torna *qualquer* percentagem `discount_unbacked` — *fail-closed*, mas com o lado positivo do critério 2 **inverificável**. **Três defeitos que os testes apanharam e que mudaram código:** a quantidade não estava vinculada ao `sku` (7 unidades de um produto eram aceites pelo stock de outro), os dígitos de um nome de produto recusavam toda a resposta sobre esse produto, e um padrão guloso fazia «doze mil e quinhentos Kz» **desaparecer** — um falso aceite. |
| 1.8 | 2026-10-27 | KAM-031 | §7-F: o grafo do Vendedor — a tabela de arestas como fonte (42 arestas em 39 linhas), os quatro campos de estado da emenda 1.40 e porque nenhum era dispensavel, a assimetria de tempo de vida entre o `cart` e os `facts` que produziu o primeiro defeito, as tres respostas que os cinco blocos do §9.1 nao conseguem levar, o que e Fase 0 em cada no com o credor, e porque e que as cinco tools ficam `declaradas` com o credor a mudar para quem liga o backend. **E o que a revisao adversarial mudou**: os tres *must fix* de dinheiro (a quantidade inventada, o cancelamento escrito, a confirmacao nao exercida), o recorte da janela que matava a conversa, e as duas licoes de escrita. |
| 1.9 | 2026-10-27 | KAM-034 | §7-G: o *handoff* idempotente e a retoma por *compare-and-set* — o par de nós que o KAM-031 deixou e a porta que faltava, a `HandoffIndisponivel` a mudar de casa (e porque a identidade da classe era a razão), os **dois** escritores da `platform.handoffs` em duas linguagens com a fronteira escrita, a ordem das duas escritas e a compensação, as duas credenciais de `/internal/resume` e o que cada uma prova, e a varredura das 24 h sem agendador. **Três coisas que saíram de escrever código contra o canon:** o `handoff_id` é irreversível, pelo que o `tenant_id` no predicado não chega — um `handoff_id` de **outro contacto do mesmo tenant** retomava o *thread* errado, e o CAS passou a levar o vínculo ao `contact_id`; o grafo resolve-se **antes** do CAS, senão uma rota sem grafo escrevia e compensava para nada; e o `resumed_at` escreve-se nos **quatro** desfechos, contra o `SQL_FECHAR` do HND, porque as quatro saídas de `waiting` por esta rota retomam o grafo. **E uma regra de arquitectura estreitou-se, com canários:** o *lint* do `tool_schema` proibia toda a escrita no `platform` fora da ToolLayer e a regra diz «dos **agentes**» — passa a haver uma lista de pares `(ficheiro, tabela)` com quatro critérios por entrada. O que fica por ligar tem credor numa tabela própria, e a limpeza de passagens em `resumed` sem *checkpoint* retomado **não tem ticket**. |
| 1.10 | 2026-10-27 | KAM-034 | **Revisao adversarial** (`analises/ANALISE-35`): REPROVADO, 3 *must fix* e 6 *should fix*. A classe que ela nomeia e nova nesta serie — **a propriedade esta medida, e o duplo que a mede e mais forte do que a peca que ele substitui** —, e os tres *must fix* sao todos dessa forma. Duas barreiras que este ticket afirmava em cinco e em tres sitios nao existiam: **a tranca da conversa nao excluia dentro do processo** (os *advisory locks* de sessao sao contados e a `TrancaDeConversas` tem uma ligacao por processo; os dois unicos chamadores que nao passam pelo dreno do `turno.py` sao os dois que este ticket acrescentou, e nem o `TrancaNaoLargadaError` o denunciava), e **a politica AST do criterio 2 evadia-se com uma linha, por seis formas** (o efeito na posicao de argumento, um tuplo, o `contextlib.suppress`, uma compreensao, o `except*` e o `async with`). As duas estao corrigidas, com ensaio contra a peca **real** e com mutacao; as duas *docstrings* da casa que se contradiziam sobre a tranca passaram a dizer o mesmo. **O terceiro nao se corrigiu, e e por isso que o criterio 3 ficou `parcial`:** a `platform.handoffs` tem dois escritores para `waiting -> resumed` e o do HND corre **primeiro** (o `#fechar` do `receber` antes do `onHumanEvent`), pelo que no caminho feliz o CAS da zero linhas e o `Command(resume=...)` nunca corre. A correccao e TypeScript nos ficheiros do KAM-019 e a emenda 1.22 ja tinha escrito que ele nao escreve esta transicao: e uma decisao de canon, e esta devolvida com as duas saidas no §3.32. **E tentou-se um paliativo e retirou-se** — um desfecho `conflito` proprio dispara tambem no *webhook* duplicado legitimo, pelo que nao separa nada. Dos *should fix*: a captura da tabela no *lint* tinha introduzido uma **regressao** (`platform."orders"` deixou de morder, num gate de bloqueio e para todas as tabelas), a dispensa passou a ser por **verbo** (a `0011` concede `INSERT` ao `kamba_app`, pelo que o argumento escrito era metade falso), o `partes` passou a exigir a forma **canonica** de UUID (um `contact_id` invalido dava `22P02`, 500, e o HND a repetir), a `MSG_ALTERNATIVAS` ganhou ensaio de **conteudo** (o que havia comparava-a com a propria constante), e o ramo degradado passou a subir o `handoff_seq` (sem isso o *handoff* seguinte reusava o `hid` de uma passagem que o HND pode ter deixado criada). |
| 1.11 | 2026-10-27 | KAM-019 | **A fronteira dos dois escritores ficou decidida, e não foi aqui.** A emenda **1.42** do dicionário (§3.32) escolhe a opção 1 da 1.41: o `ESTADOS_QUE_FECHAM` do HND passa a `["degraded"]` — as **três** saídas de `waiting` e não só o `resolved`, porque as três retomam o grafo —, o HND passa a chamar `POST /internal/resume` e o `resolver` ganha instrução própria do lado dele (o ADR-010 mantém a identidade do agente fora deste serviço). O código deste serviço **não muda**; o que muda aqui é a §7-G, que deixa de descrever uma sobreposição, e a tabela do que fica por ligar, que perde duas linhas. A paridade passa a ter ensaio nesta bateria (`TestFronteiraComOHnd`, nove asserções que lêem os ficheiros TypeScript), e ela existe porque a prova de que ninguém olhara para o segundo escritor foi um `grep` sem resultados. **E corrige-se um número da 1.9:** o `resumed_at` escreve-se nos **três** desfechos e não nos quatro — o `DESFECHOS` do `handoff/maquina.py` tem três valores. |
| 1.12 | 2026-10-27 | KAM-038 | §7-H: a subscricao de eventos — a rota `/internal/event` e os tres codigos que ela da a fila, o efeito **dentro** da transaccao do consumo e o que isso compra nos dois sentidos, a setima ligacao e a traducao do `BEGIN`/`COMMIT`/`ROLLBACK` para o condutor, o *handler* por `(vertical, tipo)` e o `sem_accao`, as duas portas que nao partilham caminho, as quatro metricas com a primeira **medida com etiqueta** da casa, o `aplica_transicao` do KAM-006, a reserva de prioridade acima do tecto, e a entrada da `events_dlq` no *lint* de arquitectura com so o `insert`. Os codigos de saida passam a oito (o `7` do KAM-030 tambem faltava nesta tabela). **A revisao adversarial reprovou o ticket com nove achados**, e os tres que mudaram desenho estao escritos na seccao: duas mensagens identicas ao mesmo cliente, o `sem_template` a marcar sem enviar, e o cancelamento a nao esperar pela *thread* — este ultimo e o defeito que o §7-A ja tinha pago. | Equipa KAMBA |
| 1.15 | 2026-10-29 | KAM-037 | **A interacção com o modo concierge deixou de ser hipótese: o fundador decidiu-a a 2026-10-29** e está em `adr/ADR-L005-degradacao-e-concierge.md` — os dois mecanismos **somam-se**, e a resposta determinística também vai a aprovação humana. O que a decisão deixa verdadeiro, e que fica escrito onde dói: o critério 1 do KAM-037 é **falso por decisão** para um *tenant* em concierge, e o princípio 12 cede aí perante o critério 1 do KAM-114. O §7-I, o §8 e o runbook passam de «leitura devolvida» a «decisão registada»; a leitura da **pesquisa de catálogo** continua devolvida, e é agora a única |
| 1.14 | 2026-10-29 | KAM-037 | **Revisão adversarial** (`analises/ANALISE-39`): **29 achados, 12 `CONFIRMADO`** — dois deles pagos durante a revisão, pela própria entrega documental. A classe que ela nomeia é nova nesta série: **o estado do mundo fora do turno**. Três dos achados graves são a mesma forma — o botão fica no ecrã do WhatsApp e o `degradado` é um campo do turno (C1); o disjuntor era global e o orçamento é da chave do *tenant* (C3); o `buttons` de quatro ids é válido aqui e recusado pelo Outbound (C6) —, isto é, **peças corretas medidas contra o seu próprio contexto e não contra o do consumidor**. E dois achados são de confiança e não de produto: um ensaio chamado «…cita por fact» que não olhava para nenhum *fact*, e outro que passava com o comportamento oposto ao nome. O §6 e o §7-I ficam reescritos onde a correcção mudou o que estava escrito |
| 1.13 | 2026-10-29 | KAM-037 | §7-I: o modo determinístico — o sub-grafo **do** grafo e não um segundo compilado (e porque é o *checkpointer* que decide isso), os cinco motivos e o `429` que teve de virar `http_429` pela gramática de etiqueta, o disjuntor do LLM com os limiares **medidos** na configuração do proxy em vez de copiados do bloco, a barreira que não se simplifica (Postgres em baixo **não** é degradação, imposta por tipo e medida a correr), o `turn_id` que impede o denominador do alerta de inflacionar com turnos em voo, e a interacção com o `concierge` que nenhum dos dois blocos previa — devolvida ao fundador com a leitura implementada. O §6 fica corrigido: o `agr_degraded_turns_total` **passou a existir**, e a frase que dizia o contrário era verdadeira até este ticket |
| 1.16 | 2026-11-08 | KAM-069 | §7-D, nota do `destino_negado`: a frase dizia «em `prod` a porta nega tudo **até ao KAM-069**», e esse ticket entregou a tabela e a porta. Passa a dizer o que passou a ser verdade — nega tudo enquanto nenhum destino tiver `apd_ref`. O `arrancar` do `llm/destinos.py` devolve a `PortaDoNucleo` quando há ligação à base e a `NegaTudoAteKam069` quando não há, que é a mais restritiva das duas; o motivo `destino_negado` e a mecânica da degradação **não mudam**. |
| 1.17 | 2026-11-08 | KAM-184 | §7-H: **a acção dos dois pagamentos na vertical Serviços passa a estar escrita** — confirma a marcação com sinal, e o desfecho do consumo deixa de ser `sem_accao` para os dois pares. A secção ganha a tabela das três respostas da `PortaDeMarcacao` (a marcação confirmada, `None` para uma encomenda sem marcação, e levantar quando não se sabe), e a tabela do que ainda não existe ganha a quarta porta, cujo credor **não é um ticket**: o caminho entre o AGR e o módulo `servicos` não está em linha nenhuma do §4 do `specs/INDICE.md`, e a mesma lacuna já estava escrita no `tls/servicos.py`. **A origem do `booking_id` fica devolvida ao fundador** com as duas rotas medidas: ele não vem no evento — os quatro esquemas dos dois tipos têm `additionalProperties: false` e não o admitem — e a acção identifica a encomenda pelo `order_id`. O que muda em produção não é o resultado (nem o `contactos` nem o `marcacoes` são ligados no `__main__.py`, pelo que o `payment.confirmed` do Vendedor já ia para a DLQ pelo contacto por resolver): é o desfecho deixar de dizer «ninguém escreveu isto». | Equipa KAMBÁ |
| 1.18 | 2026-11-08 | KAM-033 | §7-J: os guardrails — a política com versão e impressão, os seis veredictos de entrada por ordem e o classificador só quando as regras não decidem, a via única para a janela (e a medição que a obriga: o *checkpoint* de entrada), os quatro veredictos de saída, e o que fica por ligar. |
| 1.19 | 2026-11-09 | KAM-186 | §1, §7-F, §7-G e §7-J: o credor «quem ligar a porta `grafos`» — e «quem ligar o AgentRegistry», na tabela do §7-G — passa a ter número, o **KAM-186**, aberto para isso. Nenhuma afirmação sobre o que o AGR faz muda: a porta continua a levantar até ele ser entregue. |
| 1.20 | 2026-11-09 | KAM-186 | **A porta `grafos` está ligada.** §7-K novo: as três portas e as duas resoluções, as portas do `Dependencias` com a omissão de cada uma, a admissão do turno (contacto e `turn_id`, e o que ela não vê), e o que falta para conversar — a janela vazia, com a rota do texto devolvida ao fundador, a porta de saída sem Outbound (503 `saida_por_ligar`, para que nenhuma resposta se perca), com credor por abrir, e a resposta estática do `servico_indisponivel`, que não existe. O cabeçalho, o §1, o §7-B, o §7-F, o §7-G e o §7-J deixam de dizer que a porta está por ligar. |
| 1.21 | 2026-11-12 | KAM-193 | §7-H: o credor da casca BullMQ → `/internal/event` passa a ser o KAM-194 (era o KAM-005/KAM-006, fechados). Sem alteração de conteúdo técnico. |
| 1.22 | 2026-11-13 | KAM-194 | §7-H: a casca BullMQ → `/internal/event` e as linhas de `evt_subscricoes` do AGR passam a existir (revisão de dados `0052`, *provisória*), e o *job* do reconciliador sem envelope lê-se do `events_log`. Os credores escritos eram o KAM-005 e o KAM-006, fechados. |
| 1.23 | 2026-11-17 | KAM-195 | §1: a quinta rota interna, `POST /internal/screening`, que serve o classificador de screening do GOV pelo `ClienteDeLlm` — o *gate* de destino, a linha de `dat.llm_call_log` e o custo dos outros papéis —, com a credencial `agr_screening_token` e a chave virtual da plataforma `litellm_screening_key`. O desenho e a razão estão no bloco do KAM-195 (EPIC-09). |
| 1.24 | 2026-11-19 | KAM-228 | §1: o `POST /internal/screening` tem o COM como chamador previsto, ligado nos *compose*; as condições só lhe chegam com finalidade própria (decisão do fundador de 2026-11-20, KAM-230). A tabela das variáveis da ToolLayer: o `KAMBA_TLS_TIMEOUT_ESCRITA_MS` fixa também o tecto do `screen` das condições. |
| 1.25 | 2026-11-20 | KAM-230 | §1: o `POST /internal/screening` recebe a finalidade e o prazo de quem chama, e o COM chama-a com as condições de um orçamento, com a finalidade própria delas. A tabela das variáveis da ToolLayer: o tecto do `screen` das condições conta do início da ToolLayer, com 1 s de reserva. |
| 1.26 | 2026-11-21 | KAM-121 | §1: o `POST /internal/screening` admite a `classificacao_de_conteudo`, a finalidade dos temas e das legendas do módulo `social`. |
| 1.27 | 2026-11-24 | KAM-250 | §5 (a tabela das guardas do ADR-002): o egresso do AGR deixa de ser `destinos: []` — lê as chaves virtuais do LiteLLM do projecto Doppler delas, pelo `proxy-saida`, por decisão do fundador de 2026-11-24 (`adr/ADR-L002-injeccao-de-segredos.md` §7, *proposta*). |
| 1.28 | 2026-11-30 | KAM-264 | §5: de `tools/`, a imagem do AGR traz o `kamba_yaml.py`, que o gateway de LLM lê no arranque com os dois ficheiros de `llm/`. |
| 1.29 | 2026-12-02 | KAM-284 | O sexto bloco do *renderer*, `referencia_pagamento`, na secção dos blocos: serve o aviso da referência por evento; o modo determinístico ainda não o usa |
| 1.30 | 2026-12-22 | KAM-429 | §7-A: o *checkpointer* volta sozinho de um reinício do PostgreSQL, e porque a operação que apanha a queda não se repete no sítio |
| 1.31 | 2026-12-22 | KAM-426 | §7-F: a leitura da quantidade (`vendedor/quantidade.py`), a pergunta quando há dúvida, a quantidade no resumo, o lote coalescido lido inteiro e o pedido consultado pelo `numero_publico`, com os limites |
| 1.32 | 2026-12-22 | KAM-427 | §7-F: onde está cada nó do Vendedor, depois de o `nos.py` se partir por etapas da venda, sem mudança de comportamento |
| 1.33 | 2026-12-23 | KAM-426 | §7-F: a quantidade dita sozinha, noutro turno, corrige o carrinho do artigo mostrado por último, medido em falta em `staging` |
| 1.34 | 2026-12-23 | KAM-392 | §7-F: o carrinho de várias linhas (`vendedor/linhas.py` e `vendedor/frases_do_carrinho.py`), atrás de flag desligada, com as regras do turno repetido e da encomenda incerta |
| 1.35 | 2026-12-23 | KAM-429 | §7-A: as ligações guardadas que morrem paradas trocam-se antes de se usarem, e um reinício do PostgreSQL deixa de custar um turno por ligação |
| 1.36 | 2026-12-23 | KAM-392 | §7-F: o fora de âmbito do classificador de guarda cede ao que o cliente escreve sobre o carrinho ou a quantidade perguntada, medido em falta em `staging` |
| 1.37 | 2026-12-24 | KAM-458 | O modo determinístico serve os toques num produto, numa quantidade e no «ver mais»; o texto livre sobre o catálogo continua a receber o menu |
| 1.38 | 2026-12-24 | KAM-459 | §7-F: uma queda curta do COM ou do IDX no `cart_build` diz-se ao cliente e a conversa fica no assistente; a que dura vai a uma pessoa, com o motivo `upstream` |
| 1.39 | 2026-12-24 | KAM-458 | §7-F: o tradutor de escolhas (`escolhas.py`, `opcoes_abertas.py` e `vendedor/perguntas.py`), atrás de flag desligada, e o que sai acima de 1 024 caracteres com botões |
| 1.40 | 2026-12-24 | KAM-460 | §7-F: o «cancelar» com uma encomenda registada diz que ela continua (`cancelamento.py`), e «quero a azul» na lista de tirar pergunta antes de tirar (KAM-461) |
| 1.41 | 2026-12-24 | KAM-409 | §7-F: a consulta das encomendas por concluir, a retoma do pagamento e a lista do «paguei», atrás de flag desligada |
| 1.42 | 2026-12-24 | KAM-397 | §7-F: o ponto de levantamento no carrinho, na confirmação e na informação da loja, atrás de flag desligada |
| 1.43 | 2026-12-24 | KAM-460 | §7-F: a referência escrita sozinha a seguir ao «cancelar» escolhe o pedido, e já não vai à consulta |
| 1.44 | 2026-12-24 | KAM-400 | §7-F: a escolha e a mudança do meio de pagamento, e o aviso de pago com o pedido e o valor, atrás de flag desligada |
| 1.45 | 2026-12-24 | KAM-393 | §7-F: o carrinho guardado entre conversas (`carrinhos_guardados.py` e `vendedor/guardado.py`) e os botões do lembrete, atrás de flag desligada |
| 1.46 | 2026-12-24 | KAM-394 | §7-F: o nome, o número e os outros dados do cliente, pedidos antes da encomenda e fora do alcance do modelo, atrás de flag desligada |
| 1.47 | 2026-12-24 | KAM-401 | §7-F: o dono confirma o dinheiro recebido pelo número do pedido e o valor, e o prazo do numerário volta a dizer-se, atrás de flag desligada |
| 1.48 | 2026-12-24 | KAM-398 | §7-F: a revisão final da encomenda, o «Alterar» e o «Refazer pedido», atrás de flag desligada |
| 1.49 | 2026-12-24 | KAM-433 | §7-F: a segunda pessoa confirma o pagamento pelo número do pedido e o valor, atrás de flag desligada |
| 1.50 | 2026-12-24 | KAM-406 | §7-F: a preparação da encomenda nos avisos e na consulta, e o artigo em falta com as saídas da loja ou a passagem a um colega |
| 1.51 | 2026-12-24 | KAM-395 | §7-F: levantar ou receber, a zona, o bairro e a morada, perguntados antes da encomenda e fora do alcance do modelo, atrás de flag desligada |
| 1.52 | 2026-12-24 | KAM-475 | §7-F: os avisos ao cliente que nascem com a conversa num colega, no dono ou em pausa guardam-se e saem na volta |
| 1.53 | 2026-12-24 | KAM-416 | §7-F: em que ponto está a venda, guardado no fim de cada turno e lido por uma função, atrás de flag desligada |
| 1.54 | 2026-12-24 | KAM-388 | §7-F: os botões do artigo escolhido e a ficha do produto, atrás de flag desligada |
| 1.55 | 2026-12-24 | KAM-434 | §7-F: os avisos ao dono da encomenda nova, do pagamento e do stock baixo, gravados antes de sair e juntos quando chegam seguidos, atrás de flag desligada |
| 1.56 | 2026-12-24 | KAM-433 | §7-F: o registo da segunda pessoa por código, com aviso ao dono e 72 horas de espera, atrás da mesma flag |
| 1.57 | 2026-12-25 | KAM-433 | §7-F: o dono ouve o que a KAMBÁ decidiu de um pagamento retido, quando escreve à loja, atrás da mesma flag |
| 1.58 | 2026-12-25 | KAM-481 | §7-F: uma mensagem do cliente sem texto pede que se escreva, em vez de repetir a frase do turno anterior |
| 1.59 | 2026-12-25 | KAM-482 | §7-F: um pedido continua a ser do cliente depois de a ficha dele se fundir com outra |
| 1.60 | 2026-12-24 | KAM-477 | §7-F: os pedidos que expiram dão um só aviso, e nenhum sai de noite; um contacto sem conversa fica por avisar (KAM-478) |
| 1.61 | 2026-12-25 | KAM-485 | §7-H: um tipo ou versão que o AGR ainda não conhece repete-se antes de ir para a DLQ |
| 1.62 | 2026-12-25 | KAM-399 | §7-F: o cliente cancela uma encomenda, com pergunta antes, e a loja decide a que já está paga |
| 1.63 | 2026-12-25 | KAM-407 | §7-F: o comprovativo da venda no aviso de pago e na consulta, atrás de flag desligada |
| 1.64 | 2026-12-25 | KAM-408 | §7-F: o cliente sabe que a encomenda saiu, chegou ou não se conseguiu entregar, e escolhe outro dia num toque |
| 1.65 | 2026-12-25 | KAM-410 | §7-F: confirmar um pagamento no painel, com a regra do WhatsApp, atrás de flag desligada |
| 1.66 | 2026-12-25 | KAM-383 | O menu de entrada e a retoma do pedido por pagar ou do carrinho, atrás de `KAMBA_MENU_DE_ENTRADA` |
| 1.67 | 2026-12-25 | KAM-384 | §7-F: a imagem de um cliente que ficou guardada, a legenda como texto, e os dois botões |
| 1.68 | 2026-12-25 | KAM-386 | §7-F: a marca, as características, a categoria e o preço do pedido filtram a pesquisa, e o cliente ouve quando nada cumpre tudo |
| 1.69 | 2026-12-25 | KAM-434 | §7-F: o aviso de um pedido novo ao dono deixa de dizer o valor, que ele tem de ler no banco |
| 1.70 | 2026-12-25 | KAM-492 | §7-H: a espera por uma resposta por entregar acaba em 120 s e não gasta tentativas |
| 1.71 | 2026-12-25 | KAM-495 | §7-F: com as confirmações paradas pela KAMBÁ, quem tenta confirmar ouve-o, e ninguém é avisado de um pagamento por confirmar |
| 1.72 | 2026-12-25 | KAM-497 | §7-F: um pagamento à espera é do dono de agora, também depois de ele trocar de número |
| 1.73 | 2026-12-25 | KAM-484 | §7-F: a operação decide pelo acesso de excepção, e já não por um comando com um nome escrito |
| 1.74 | 2026-12-25 | KAM-402 | §7-F: «Já paguei», o comprovativo do cliente junto da cobrança, e a conta bancária da loja, atrás de flag desligada |
| 1.75 | 2026-12-26 | KAM-387 | §7-F: sem resultados ou com tudo esgotado, o cliente recebe categorias ou alternativas, com o colega no fim; e a pesquisa pela referência |
| 1.76 | 2026-12-26 | KAM-391 | §7-F: o ponto de levantamento que não tem o carrinho inteiro, e o que se oferece quando nenhum o tem |
| 1.77 | 2026-12-26 | KAM-385 | §7-F: a pesquisa e a compra pelo código de barras, e a referência sem os hífenes, atrás de flag desligada |
| 1.78 | 2026-12-26 | KAM-505 | §7-F: a pergunta da morada sai em texto, com o botão da localização à parte, e «não consigo ver a mensagem» não é uma morada |
| 1.79 | 2026-12-26 | KAM-384, KAM-508 | §7-F: um álbum tem uma só resposta também com duas réplicas, e uma imagem depois de o pedido estar pago já não fala de pagamento |
| 1.80 | 2026-12-26 | KAM-507 | §7-F: com o pagamento no painel ligado, a credencial do painel é obrigatória no arranque, e sem ele nenhum aviso manda o dono ao painel |
| 1.81 | 2026-12-26 | KAM-509 | §7-F: a nota ao colega em frases, com o número e o ponto dos pedidos lidos no COM |
| 1.82 | 2026-12-26 | KAM-510 | §7-F: a consulta diz a parte já recebida também enquanto a loja confirma o resto |
| 1.83 | 2026-12-27 | KAM-440 | §7-F: a encomenda que ficou sem resposta confirma-se no COM, no turno e depois dele, atrás de flag desligada |
| 1.84 | 2026-12-27 | KAM-389 | §7-F: a cor e o tamanho perguntam-se antes do carrinho, um de cada vez, atrás de flag desligada |
| 1.85 | 2026-12-27 | KAM-413 | §7-F: até três produtos a quem junta um artigo ao carrinho, uma vez por carrinho, atrás de flag desligada |
| 1.86 | 2026-12-27 | KAM-411 | §7-F: a mudança que a loja propõe num pedido por pagar, com dois botões, e o aviso do prazo prolongado |
| 1.87 | 2026-12-27 | KAM-523 | §7-F: um ficheiro com o pedido já pago tem saída, e uma só resposta por álbum |
| 1.88 | 2026-12-27 | KAM-525 | §7-F: depois de confirmar no painel, um valor solto no WhatsApp não confirma o pedido de outro cliente |
| 1.89 | 2026-12-27 | KAM-526 | §7-F: o dono carrega nos botões do Assistente numa página do painel, atrás de flag desligada |
| 1.90 | 2026-12-27 | KAM-476 | O texto de uma passagem que só abre mais tarde confirma-se no `POST /internal/handoff-message` |
| 1.91 | 2026-12-27 | KAM-432 | §7-F: a loja aceita ou recusa um pedido no WhatsApp, por botão ou com o número escrito, e o cliente sabe que a loja ainda não respondeu |
| 1.92 | 2026-12-27 | KAM-415 | §7-F: a pesquisa por aquilo que o artigo faz e pelos outros nomes dele, atrás de flag desligada |
| 1.93 | 2026-12-27 | KAM-441 | O dono sabe quando a Meta pára, limita ou repõe o número da loja, pelo `channel.updated` |
| 1.94 | 2026-12-28 | KAM-553 | §7-F: os avisos do pedido fora das 24 horas saem por mensagem-modelo, atrás de flag desligada |
| 1.95 | 2026-12-28 | KAM-564 | §7-A: os checkpoints já substituídos de uma conversa activa saem ao fim de 30 dias, na volta diária |
| 1.96 | 2026-12-28 | KAM-564 | §7-C: a `tool_audit` com mais de 90 dias sai na purga diária, e só por ela |
| 1.97 | 2026-12-29 | KAM-576 | §7-F: o pedido de apagar só se regista, e a cópia dos dados pede-se na conversa, atrás de flag desligada |
| 1.98 | 2026-12-29 | KAM-583, KAM-584 | §7-F: o que se diz de um pedido já feito lê-se antes do catálogo, e um «já paguei» com dois pedidos possíveis pergunta qual |
| 1.99 | 2026-12-29 | KAM-587 | §7-F: o modelo lê a frase com o ponto da conversa à frente, e uma tabela única diz o que ela pode mudar, atrás de flag desligada |
| 1.100 | 2026-12-29 | KAM-586 | Os textos do cancelamento, dos dados e do «Confirmar» dizem o que acontece; um pedido por aceitar tem pergunta própria |
| 1.101 | 2026-12-29 | KAM-589 | §7-F: o ponto da compra calcula-se pelo que falta ao carrinho, e uma tabela em forma de ensaio diz o que cada ponto aceita |
| 1.102 | 2026-12-30 | KAM-597 | §7-F: um artigo cancelado não volta com um «sim», «2» escolhe o ponto de levantamento, e «cancelar» não esquece um pedido por pagar |
| 1.103 | 2026-12-30 | KAM-598 | §7-F: na dúvida a morada pergunta-se, uma lista já respondida não troca o bairro, e os vários artigos de uma frase juntam-se todos |
| 1.104 | 2026-12-30 | KAM-599 | §7-F: nenhuma resposta fica sem saída, por uma regra só, no envio |
| 1.105 | 2026-12-30 | KAM-587 | §7-F: uma palavra solta a meio da frase deixa de decidir sozinha, e um «não» sozinho com um carrinho aberto não vai ao modelo, atrás da mesma flag |
| 1.106 | 2026-12-30 | KAM-603 | §3.3: quem passa das 20 mensagens por minuto lê um aviso, uma vez por excesso; o limite não muda |
| 1.107 | 2026-12-30 | KAM-604 | §7-J: um modelo pequeno dentro do processo decide o assunto sensível que as listas não vêem, antes do classificador |
| 1.108 | 2026-12-30 | KAM-362 | §7-F: o artigo que se mostra sozinho leva a fotografia dele, atrás de uma flag |
| 1.109 | 2026-12-30 | KAM-605 | Numa loja com o assistente parado, os avisos não convidam a escrever, e só ficam os botões que o CHR deixa passar (`loja_parada.py`), com as duas *flags* da mensalidade ligadas |
| 1.110 | 2026-12-30 | KAM-607 | §7-J: três cortes para quem pode estar em perigo, e a saída `danger` do classificador |
| 1.111 | 2026-12-30 | KAM-606 | §7-F: o dono tira no painel a fotografia de um produto |
| 1.112 | 2026-12-30 | KAM-607 | §7-J: uma mensagem com quatro palavras ou mais pergunta-se sempre ao classificador, à procura de perigo |
| 1.113 | 2026-12-31 | KAM-612 | §6: quanto demora cada passo de uma resposta, atrás de flag desligada |
| 1.114 | 2026-12-31 | KAM-604 | §7-J: quem classifica sabe de que artigos da loja a mensagem fala, e não os esconde |
| 1.115 | 2026-12-31 | KAM-607 | §7-J: o perigo pergunta-se à parte, e o modelo deixa de poder desmentir o que se reconhece com segurança. |
| 1.116 | 2026-12-31 | KAM-617 | §3.1: as ligações curtas à base reaproveitam-se |
| 1.117 | 2026-12-31 | KAM-607 | §7-J: o perigo pergunta-se também com um número, e uma dúvida junta a linha do 111 à resposta da loja |
| 1.118 | 2026-12-31 | KAM-607 | §7-J: o número do perigo pede-se ao modelo mais forte, onde o ambiente lho deu |
| 1.119 | 2026-12-31 | KAM-445 | §7-F: a preparação e a saída no estado da venda, e o registo de onde estava quem volta |
| 1.120 | 2026-12-31 | KAM-614 | §7-F: o dono põe ou troca no painel a fotografia de um produto |
| 1.121 | 2026-12-31 | KAM-607 | §7-J: sem resposta do modelo, um acidente também leva a linha do 111 |
| 1.122 | 2027-01-01 | KAM-624 | §4: a réplica do AGR sai do contacto |
| 1.123 | 2027-01-01 | KAM-607 | §7-J: o número do perigo pede-se ao alias `kamba-guarda`, também em produção |
| 1.124 | 2027-01-01 | KAM-625 | §4 e §7-A: o tecto por loja conta conversas e passa a 6, quem espera não gasta tentativas, e o estado grava-se por três ligações |
| 1.125 | 2027-01-01 | KAM-626 | §7-J e §7-I: perto do fim do tecto da loja pára a conversa, e o perigo continua |
| 1.126 | 2027-01-01 | KAM-614 | §7-F: um envio já aceite não se lê outra vez, e a categoria da fotografia é a da loja |
| 1.127 | 2027-01-01 | KAM-629 | §4 e §5: as quatro variáveis que o `langsmith` lê ficam impostas a `false` |
| 1.128 | 2027-01-01 | KAM-631, KAM-632 | §7-B: os vários artigos no plural e com o modo de receber, e o menu do cliente que não chega ao dono |
| 1.129 | 2027-01-01 | KAM-634 | §7-F: um aviso guardado não espera pela resposta a uma mensagem que um colega já tratou |
| 1.130 | 2027-01-01 | KAM-636 | §7-B: o valor solto do dono, sem nada à espera dele ou com vários pedidos |
| 1.131 | 2027-01-01 | KAM-638 a KAM-642, KAM-645, KAM-646, KAM-659 | §7-B: acrescentar sem verbo, falar de pagar, o preço sozinho, o dia da entrega, a morada de quem passou por levantar, e o que se diz ao dono; o grafo do Vendedor passa a 1.31.1 |
| 1.132 | 2027-01-01 | KAM-663 | §7-B: cada resposta guarda o passo em que a compra ficou |
| 1.133 | 2027-01-02 | KAM-667 | §7-E: que algarismos cabem no nome de um produto, e porque um nome que acaba em algarismo não engole o número seguinte |
| 1.134 | 2027-01-02 | KAM-663 | §7-B: o passo da compra não se perde enquanto a resposta se envia |
| 1.135 | 2027-01-02 | KAM-669 | §7-J: as duas frases de compra que não se tomam por perigo, e o número do modelo no turno |
| 1.136 | 2027-01-02 | KAM-675 | §7-B: o cliente diz se recebeu a encomenda, e o que acontece quando diz que não; o grafo do Vendedor passa a 1.31.2 |
| 1.137 | 2027-01-02 | KAM-670 | §7-F: o cliente vê o que a loja vende, pelo menu ou por escrito; o grafo do Vendedor passa a 1.31.3 |
| 1.138 | 2027-01-02 | KAM-673 | §7-F: o que falta saber do cliente pergunta-se com o carrinho à vista, e um só «Confirmar» encomenda |
| 1.139 | 2027-01-02 | KAM-672 | §7-B: nenhum ecrã fica só com o colega; três mensagens por perceber dão três ecrãs; «isto é um robô?» tem resposta |
| 1.140 | 2027-01-02 | KAM-671 | §7-B: «voltar» recua um passo da compra, sem largar o carrinho |
| 1.141 | 2027-01-02 | KAM-674 | §7-B: «afinal são 3» muda a quantidade; «ando atrás de» procura; a consulta diz até quando se paga |
| 1.142 | 2027-01-02 | KAM-680 | §7-H: uma resposta já recusada não prende as instruções de pagamento, e a volta aos 66 s |
| 1.143 | 2027-01-02 | KAM-679 | §7-F: a lista de quantidades fixa de um artigo sem quantidade garantida, e a mais curta depois de uma recusa; o grafo do Vendedor passa a 1.31.4 |
| 1.144 | 2027-01-02 | KAM-676 | §7-B: com a loja no limite do que tem por entregar, só se propõe pagar ao receber |
| 1.145 | 2027-01-02 | KAM-678 | §7-J: perguntar o que a loja vende não se lê como assunto sensível |
| 1.146 | 2027-01-02 | KAM-681 | §7-B: «como pago?», «manda o IBAN», «estão abertos agora?» e «entregam?» respondem no texto; o grafo do Vendedor passa a 1.31.5 |
| 1.147 | 2027-01-02 | KAM-680 | §7-H: a volta aos 12 s, para o que a Meta recusa pelo conteúdo e se reenvia aos 3 |
| 1.148 | 2027-01-02 | KAM-668 | §7-F: «o que vendem?» mostra os tipos que a loja escreveu, e tocar num abre-o; o grafo do Vendedor passa a 1.31.6 |
| 1.149 | 2027-01-02 | KAM-682 | §7-B: um pedido acima do valor máximo da loja diz-se no carrinho, e não depois de escolher o pagamento; o grafo do Vendedor passa a 1.31.7 |
| 1.150 | 2027-01-02 | KAM-668 | §7-F: quem quer comprar e só disse o tipo escolhe na lista, em vez de levar o primeiro |
| 1.151 | 2027-01-02 | KAM-678 | §7-J: o grau 1 só põe o 111 com a nossa suspeita, e pedir uma pessoa não é um perigo |
| 1.152 | 2027-01-02 | KAM-685 | §7-B: um número para um artigo que já está no carrinho pergunta se é o total ou para juntar; o grafo do Vendedor passa a 1.31.8 |
| 1.153 | 2027-01-02 | KAM-684 | §7-B: uma correcção da quantidade já não esvazia o carrinho, e um número ao pé de «tira» são unidades |
| 1.154 | 2027-01-02 | KAM-687 | §7-A: o serializador só lê os tipos registados, e o aviso da biblioteca passa a dizer alguma coisa |
| 1.155 | 2027-01-02 | KAM-689 | §7-B: «mano, tira-me 1», «fico com 2» e «menos» percebem-se, e «cancela o cabo», sem cabo no carrinho, pergunta |
