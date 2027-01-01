# Pipeline de CI — gates, alvos e donos

| Campo | Valor |
|---|---|
| Ticket | KAM-002 — Pipeline de CI base: gates fail-closed |
| Fonte normativa | [`specs/01_Engineering_Standards_e_Handoff.md`](../specs/01_Engineering_Standards_e_Handoff.md) §4 (os 18 gates) e §4.1 (limiares) |
| Desenho | [`docs/tecnica/09_Topologia_Operacao_Escala.md`](tecnica/09_Topologia_Operacao_Escala.md) §7, [`docs/tecnica/08_Seguranca_Conformidade.md`](tecnica/08_Seguranca_Conformidade.md) §4.8 |
| Plataforma | GitHub Actions ([`.github/workflows/ci.yaml`](../.github/workflows/ci.yaml)) |
| Estado | Gates 1, 2, 3, 3b, 3c, 4, 5, 6, 7, 8, 9 e 11 **activos**; nenhum reservado desde o KAM-335; 10 e 12–18 fora de âmbito |

> **Nada está ratificado.** Os limiares, os donos e a plataforma de CI são
> *proposta* até o fundador os aprovar. Onde este documento diz «proposta», é
> porque nenhuma fonte canónica o decide.

---

## 1. O princípio

O pipeline é **fail-closed**: qualquer gate vermelho bloqueia a progressão. A
regra transversal do §4 acrescenta que **nenhum gate se marca `skip` sem ADR ou
aprovação registada** — e esse registo é [`ci/waivers.yaml`](../ci/waivers.yaml)
ou um ADR citado num comentário de linha inteira do *job* (o *lint* do gate 18, em
`tools/release/pipeline.py`, aceita `ADR-NNN` e `ADR-LNNN`), não uma condição no
*workflow*.

Cada gate é um alvo `make ci-<n>`. O *workflow* só os orquestra. Três razões:

1. **Qualquer gate corre à mão**, localmente, com o mesmo comando que o pipeline
   usa. Um gate que só se reproduz no CI é um gate que se depura por tentativa.
2. **Nada fica preso à plataforma.** Trocar de CI não deve custar mais do que
   reescrever `.github/workflows/ci.yaml`.
3. **A numeração é a do §4 e não se renumera.** O gate 11 é o gate 11 na
   documentação, nos *waivers* e nos tickets a jusante.

---

## 2. Gate → alvo → dono

> **Os donos são *proposta*, e vale a pena dizer porquê.** `specs/01` §4 não tem
> coluna de dono. `docs/tecnica/09` §7 atribui donos a seis gates — isolamento,
> *eval*, licenças, *supply chain*, migrações e *smoke* — e **nenhum aos gates 1,
> 2, 3, 4 e 9**. O DoD do KAM-002 exige esta tabela com donos, pelo que a coluna
> existe; os cinco que faltavam são propostos aqui e precisam de ratificação.
> A lacuna está registada em [§7](#7-lacunas-do-canon-que-este-ticket-encontrou).

| # | Gate | Alvo | Dono | Origem do dono |
|---|---|---|---|---|
| 1 | Build a partir dos lockfiles | `make ci-1` | Plataforma | **proposta** |
| 2 | Lint, formato e tipos — desde o KAM-068, nenhum serviço a escrever fora do *logger*; e desde o KAM-174, as **mensagens dos *commits* que o PR acrescenta** | `make ci-2` | Plataforma | **proposta** |
| 3 | Referências cruzadas (`KAM`, `ADR`, `D#`) e caminhos dentro dos blocos de *handoff* | `make ci-3` | Plataforma | **proposta** |
| 3b | Nomes canónicos | `make ci-3b` | Arquitecto de Plataforma | KAM-111 (activo desde o KAM-111) |
| 3c | Coerência do backlog: o §4 do `specs/INDICE.md`, o bloco de cada ticket e a tabela-resumo do §3 de cada epic | `make ci-3c` | Arquitecto de Plataforma | KAM-138 (activo desde o KAM-138) |
| 4 | Unit e cobertura — e, desde o KAM-173, as suites Python nas duas ordens, ao lado da cobertura desde o KAM-311 | `make ci-4`; no CI, desde o KAM-418, `make ci-4-<parte>` em cinco *jobs* e `make ci-4-limiar` | Plataforma | **proposta** |
| 5 | Integração: cada serviço como processo, e a bateria de contrato do armazenamento, contra PostgreSQL, fila e SeaweedFS descartáveis — a lista fechada está [logo abaixo](#o-que-o-gate-5-corre-kam-335) | `make ci-5` | Arquitecto de Plataforma (sugerido no KAM-335) | KAM-335, aberto a 2026-12-09 por decisão do fundador; ligado a 2026-12-10, também por decisão dele (*job* `gate-5-integracao`, no `needs` do agregador) |
| 6 | Isolamento de tenant e de contacto: a enumeração das superfícies e a cobertura de casos (KAM-066), o *lint* do `SET LOCAL`, os *logs* sem identificadores (X-11) e a camada SQL (RLS, X-03, X-04, X-05) | `make ci-6` | Segurança | `docs/tecnica/09` §7 (activo desde o KAM-004; o X-11 entrou com o KAM-068; a suite ponta a ponta entrou com o KAM-066) |
| 7 | Contratos | `make ci-7` | Plataforma | KAM-007 (eventos); KAM-024 (webhooks da Meta, por fazer) |
| 8 | Migrações: aplicar, reverter, voltar a aplicar — e, desde o KAM-336, cada revisão que o PR acrescenta declara a `fase` e tem um `downgrade()` com corpo | `release migracoes --base` e `make ci-8`; no CI, desde o KAM-418, `make ci-8 GRUPO8=<grupo>` em quatro *jobs* | Plataforma | `docs/tecnica/09` §7 (activo desde o KAM-003) |
| 9 | Segredos (árvore **e** história do PR) | `make ci-9` | Segurança | **proposta** |
| 10 | SAST | — | — | **lacuna**: sem ticket |
| 11 | SCA, licenças, vulnerabilidades e SBOM | `make ci-11` | Segurança | `docs/tecnica/09` §7 |
| 13 (pesquisa) | *Eval* da pesquisa: o `golden_search` contra a linha de base (§14.3 do `docs/tecnica/05`). **Aviso, não bloqueia** | `make ci-13-pesquisa` | Engenheiro de Dados/Pesquisa | KAM-199; aviso por decisão do fundador de 2026-11-16 ([ADR-L012](adr/ADR-L012-pesquisa-no-piloto.md)) |
| G1 (jornadas) | As jornadas do cliente pela pilha inteira, sobre o Graph falso, a afirmar as invariantes I1 e I3 do que lhe chega (`db/tests_jornadas/`). **Aviso, não bloqueia** | `make ci-g1` | Engenheiro de Plataforma | KAM-346; aviso por uma semana de medição, por decisão do fundador de 2026-12-14 ([ADR-L016](adr/ADR-L016-jornadas-do-cliente-em-aviso.md)) |
| G2 (jornada em `staging`) | A jornada do cliente contra a instalação de `staging`, no nó, com a I1 e a I3 e a limpeza do que criou (`tools/k3s_staging/jornada.py`). **Aviso, não bloqueia**; não é *job* do CI | o `aplicar` no fim, com o kubeconfig dele (e por isso o `puxar` de cada release); ou `make jornada-staging`, pelo `ssh` | Engenheiro de Plataforma | KAM-351; aviso por uma semana de medição, por decisão do fundador de 2026-12-14 |
| 12, 13 (agente), 14–18 | Categorias, *eval* do agente, imagem, deploy, aprovação, tag | — | ver KAM-067, KAM-078, KAM-088 | — |

`make ci` corre os **doze** activos: os seis do KAM-002 (1, 2, 3, 4, 9 e 11), o 8 do KAM-003, o 6 do KAM-004, o 7 do KAM-007, o 3b do KAM-111, o 3c do KAM-138 e o 5 do KAM-335. A frase dizia «nove» e depois «dez» — o 7 estava a faltar na conta desde que o KAM-007 o ligou, e o KAM-138 limitou-se a incrementar. `make ci-waivers` valida as excepções.

### O que o gate 5 corre (KAM-335)

O §4 dos *Standards* define o *gate* 5 como «serviços contra Postgres e Redis
reais (containers)». O *gate* 8 já leva PostgreSQL e fila a muita coisa — as
migrações, as bibliotecas e, no `tests_entrada`, alguns processos para os
critérios do KAM-013 e do KAM-279. O que lhe falta é o **serviço como processo**,
em todos os serviços e pela mesma régua, e o armazenamento. É isso que o 5 corre.

**Os contentores** sobem pelo mecanismo do 8, sem terceira lista de imagens: a
base e a fila pelo `db/gate_bd.py` (imagens fixadas por *digest* no próprio
ficheiro e no `db/fila_do_gate.py`), o SeaweedFS pelo `infra/storage/contrato.py`
(o `docker-compose.storage.yml`, fixado por *digest*). Apagam-se no fim, também
quando falha. As credenciais nascem em cada execução.

**A lista é fechada.** Uma linha nova aqui é uma linha nova no alvo `ci-5`, e o
`test_toda_a_suite_de_base_de_dados_e_invocada_por_um_gate` (suite `tests` do
gate 8) recusa uma suite do `gate_bd.SUITES` que nenhum alvo invoque **e** uma
suite que o `ci-5` e o `ci-8` invoquem os dois.

| Passo | O que corre | O que prova | Porque não está no 8 |
|---|---|---|---|
| 1 | `db/gate5_negativo.py` | O **ensaio negativo**: cinco casos — a suite dos serviços com as variáveis de ligação vazias, e sem o contentor da fila; a bateria do armazenamento, em Python e em TypeScript, com as variáveis vazias, e sem o contentor — e cada um tem de sair com código diferente de zero | É a prova de que o próprio 5 falha fechado; não mede nada que o 8 meça |
| 2 | `tests_integracao/test_gwy_e_entrada.py` | O GWY (`services/gwy/src/server.ts`) e o processo de entrada do `worker-canal` (`src/entrada.ts`): o `/healthz` dos dois no contrato, e um POST assinado ao GWY que chega à `platform.inbound_events` pela fila | O 8 corre estes dois processos no `tests_entrada` para os critérios do KAM-013 (idempotência, 503 com a fila parada, o anel do segredo). Fica como está; aqui entram com **uma** ida, a da lista uniforme |
| 3 | `tests_integracao/test_publicador.py` | O publicador do `worker-canal` (`src/publicador.ts`): um evento emitido pela base (`evt_emitir`) fica publicado, e o *job* está na fila do consumidor subscrito | O 8 corre-o no `test_produtor` (KAM-279), dentro do circuito da encomenda; aqui entra sozinho, da base para a fila |
| 4 | `tests_integracao/test_com.py` | O COM (`src/server.ts`) com a ligação `kamba_app`: `POST /internal/list-offers` lê a oferta do *tenant* pedido com o contexto dele posto pela ligação (com `FORCE` e sem contexto viriam zero linhas), e sem a credencial interna responde 401. Não prova a RLS por si: a consulta filtra também por `tenant_id`, e a RLS prova-se no gate 6 | O 8 lança-o no `tests_entrada` para o circuito da paga e o *screening*; a leitura da API interna pela RLS é do 5 |
| 5 | `tests_integracao/test_pay.py` | O PAY (`src/server.ts`) com as duas ligações de `staging` (`kamba_pay_encomendas`, `kamba_pay_hooks`): um *callback* com *token* desconhecido grava a entrega na `payment_callbacks_inbox` e só depois responde 404. Com o adaptador do ProxyPay ligado, um aviso com a assinatura errada responde 401 e sobe o `pay_callback_rejeitado_total` do `/metrics` (KAM-463) | **Nenhum ensaio lançava este processo**: o `tests_pagamentos` prova o SQL e os papéis por ligação directa |
| 6 | `tests_integracao/test_onboarding_web.py` | O onboarding-web (`src/server.ts`) com a ligação `kamba_app`: arranca no modo da base (o registo `registo_na_base`, escolhido pela variável e não pela ligação), um convite válido serve o desafio — cuja dificuldade, nesse modo, se lê dos contadores da base, pelo que uma falha da base não daria 200 —, e um forjado dá 403 | **Nenhum ensaio lançava este processo**: o `tests_lote` corre o processo de lote por dentro do pacote |
| 7 | `tests_integracao/test_agr.py` | O AGR (`python -m kamba_agr`): o arranque passa as três verificações contra a base (o *checkpointer* como `kamba_agr`, os privilégios em `tool_audit`, o `INSERT` em `llm_call_log`), o `/healthz` responde no contrato, e a API interna recusa sem credencial | **Nenhum ensaio lançava este processo**: o `tests_agr` prova as trancas e as consultas por ligação directa, e o `services/agr/tests` monta a aplicação dentro do processo de ensaio |
| 8 | `tests_integracao/test_offboarding_fila.py` | O ensaio da purga da fila do *off-boarding* (`packages/core-ts/tests_bd/offboarding_fila.bd.test.ts`, KAM-332, critério 6) contra a fila do *gate*: o `filaPelaValkey` remove os trabalhos de um *tenant* de cada fila, em todos os estados, e deixa os de outro. O teste tem de constar como passado e a razão do salto não pode aparecer: um `describe` saltado sai com 0 e conta `tests 0`, `skipped 0` (medido) | Precisa de uma fila e de nenhuma base, e nenhuma suite do 8 a levanta para ele (a `tests_lote` não tem fila). Entrou por decisão do fundador de 2026-12-10, «Vai para o gate 5»; até aí corria só à mão |
| 9 | `tests_integracao/test_documentos_da_loja.py` | Os documentos de uma loja nova, da página à aprovação (KAM-531): o `onboarding-web`, o `onboarding-lote` e o `conversor` pelo ponto de entrada deles, a consola de quem decide, e um antivírus que fala o protocolo do `clamd`. A leitura do texto é um duplo, e o resto é o verdadeiro | Precisa dos três processos ao mesmo tempo, e o `tests_lote` corre o do lote por dentro do pacote |
| 10 | `tests_integracao/test_loja_nova.py` | Uma loja nova, da aprovação à primeira resposta a um cliente (KAM-557) e à primeira encomenda com instruções de pagamento (KAM-595): dezoito serviços pelo ponto de entrada e com o ambiente do compose de `staging` (menos o interruptor do KAM-544, que está desligado e o ensaio liga), numa base só dele acabada de instalar. O ensaio faz só o que fazem as pessoas e a Meta. Os terceiros são simulados do lado de fora do `proxy-saida`, que só deixa os destinos da lista de `staging` | Cada passo tinha ensaio e nenhum via que ninguém o chamava. Precisa de todos ao mesmo tempo |
| 11 | `tests_integracao/test_antivirus_a_frio.py` | O antivírus verdadeiro a arrancar num volume vazio, do `root`, e sem rede (KAM-531, incidente de 2026-12-28): o comando, a identidade, as montagens, os limites e a sonda lêem-se do manifesto de `staging`. Pronto em menos de 50 s, e a achar o ficheiro de ensaio EICAR | Um volume novo do Docker herda a pasta da imagem, e escondia o defeito |
| 12 | `infra/storage/contrato.py` | A bateria de contrato do `StorageProvider` contra um SeaweedFS real (KAM-011): as duas pastas `tests/integracao/` (`libs/py-core` e `packages/core-ts`), com a credencial do painel (KAM-252) e o *off-boarding* (KAM-304) | Precisa de um servidor S3, que o 8 não levanta. Corria só à mão (`make storage-contrato`) |

**Porque a suite dos serviços não está no 8**, nos três casos em que o processo
já lá corre: tirar suites ao 8 mudava o critério de um *gate* que bloqueia, e pôr
a do 5 dentro do 8 também — as duas são decisão do fundador. A sobreposição é
pequena e está dita na linha de cada uma.

**O que fica fora, e dito:** o `worker-canal` corre mais três processos que falam
com a fila — o consumidor, o `agr_shim` e a ponte —, o COM corre o consumidor de
pagamentos, e o onboarding-web corre o lote e o provisionamento. A lista cobre
**cada serviço** que fala com a base ou com a fila, como o critério pede, e não
cada processo. O consumidor do COM e o publicador correm no 8 dentro do circuito
da paga.

---

## 3. O que cada gate activo faz

### Gate 1 — build

`pnpm install --frozen-lockfile --ignore-scripts`, `pnpm run build` e
`make lock-check`. As duas *flags* são a razão de ser do gate: o build vem do
*lockfile* e **não executa código de terceiros na instalação** — foi por
`postinstall` que vários ataques de cadeia de abastecimento passaram
(`docs/tecnica/08` §4.8; E4 §2.7, o incidente do LiteLLM).

`lock-check` é **offline** por desenho. A verificação dos *hashes* contra a PyPI
é `make lock-verify`, separada: o critério de aceitação do KAM-001 diz «termina
verde usando apenas lockfiles», e um gate que vai à rede por cada *pin* falha por
ligação e não por código — o que, para uma equipa em Luanda e para um *runner*
sem egresso, é o pior tipo de gate.

### Gate 2 — lint e tipos

`tsc` em todos os projectos e `lint_arch` (lista de bloqueio + estrutura +
esquemas de tool + aliases de LLM + Registo de comércio).

**Desde o KAM-028 o `lint_arch all` corre um terceiro passo: `tool-schema`.** É
o critério 3 desse ticket e o `docs/tecnica/08` §3.2 — «parâmetro de tool
chamado tenant/merchant/seller/account, ou import do repositório de escrita fora
da TLS, falha o build» —, e entra **no gate que já existia** em vez de abrir um
*job*: um *gate* novo é uma regra de bloqueio nova, e isso pede dois revisores.
Verifica duas coisas por análise da fonte, sem importar nada (o `lint_arch` só
depende da biblioteca padrão, por desenho): nenhuma classe `BaseModel` dentro de
um directório `tls/` de um serviço expõe um dos quatro parâmetros proibidos nem
deixa de declarar `extra="forbid"`; e nenhum módulo de serviço **fora** de
`tls/` tem uma instrução `INSERT`, `UPDATE` ou `DELETE` contra o schema
`platform`. A leitura **não** se verifica, e é deliberado: o `conversa.py` do
KAM-025 lê a `conversations` para decidir se o turno entra no grafo, e uma regra
que o proibisse nascia com excepção. Corre também dentro do *gate* 11, que já
chamava o `lint_arch`.

**Desde o KAM-042 há um quinto passo, que se chama `api-interna` desde o
KAM-417.** Nenhum ficheiro do COM declara uma rota `/internal/*` sem nomear o
`x-kamba-tenant`. Os comentários não contam: documentar a regra não é cumpri-la.
O limite é o da dívida 182 — nomear não é exigir —, e a recusa mede-se nos
ensaios da API do COM. Um *lint* sobre quem chama é um aviso; o que morde é a
rota a recusar. O passo chamava-se `medusa` e tinha mais três regras (o SDK e a
base do Medusa só dentro do COM, e nenhuma *flag* Enterprise num
`medusa-config`), que saíram com o Medusa por decisão do fundador de 2026-12-22
(D2 do KAM-417).

**Não há *linter* de estilo.** A escolha do ESLint ficou declarada fora de âmbito
no KAM-001 ([ADR-L001](adr/ADR-L001-toolchain.md) §8) e não se decide aqui por
conveniência de ter a coluna preenchida.

**Desde o KAM-069 o *gate* 2 tem duas verificações a mais, e nenhuma é um *job*
novo.** As duas são do *gate* de transferência do ADR-008:

* **o inventário de clientes de saída**, dentro do `structure.check` que o
  `lint-arch` já corria: um ficheiro de `services/*/src`, `packages/*/src` ou
  `libs/*/src` que escreva o FQDN de um subprocessador, ou importe um SDK de
  fornecedor, e não esteja declarado em
  [`tools/lint_arch/destinos.py`](../tools/lint_arch/destinos.py) reprova — e
  uma entrada que **declare** consultar o *gate* e cujo ficheiro perca a chamada
  também. É a segunda direcção que tem valor hoje: a primeira passaria por vazio,
  porque não há **nenhum** SDK de fornecedor no repositório;
* **`make subprocessadores`**, que corre `python -m subprocessadores --check`: a
  lista pública de subprocessadores e o mapa de tratamentos são **gerados** de
  [`gov/subprocessadores.yaml`](../gov/subprocessadores.yaml), e o passo recusa se
  o que está versionado divergir da fonte. É o desenho do `dict_export --check`
  do *gate* 3b, e pela mesma razão: dois documentos gerados que alguém edite à
  mão passam a descrever um sistema que não existe, e a lista pública é um
  compromisso com titulares de dados. Compara também o `mapa.gerado.ts`, com a
  versão do mapa aprovada em
  [`docs/seguranca/mapa_aprovacao.yaml`](seguranca/mapa_aprovacao.yaml), que a
  activação das lojas lê (KAM-513). **Um mapa por aprovar não reprova o *gate***:
  é o estado de hoje, e quem recusa é a activação.

Entraram **neste *gate*** pelo caminho do `log-lint`, do `money-lint` e do
`env-lint`: um *job* novo acrescenta um contexto exigido ao *ruleset* de `main`,
e isso é alteração de regra de bloqueio. O `esperados` do resumo e os `needs:`
do agregador não mudaram com eles. O do inventário traz o seu canário —
13 ensaios em
[`tools/lint_arch/tests/test_destinos.py`](../tools/lint_arch/tests/test_destinos.py),
com as duas direcções e um canário do canário (`litellm_virtual_key` é o nome de
um segredo e não um SDK).

**Desde o KAM-068 há um terceiro passo: `make log-lint`.** Nenhum ficheiro de
`services/*`, `packages/*` ou `libs/*` (fora das pastas `tests`) usa `console`,
`print`, `logging`, `traceback`, o `stdout` ou o `stderr`, nem sai com texto —
a única isenção é o próprio *logger*. Entrou neste *gate*, e não num *job* novo, porque é o que o *gate* 2
já é: uma verificação estática da fonte, sem executar nada. E traz o seu
canário, pela razão do *gate* 3b: 29 *fixtures* negativas têm de falhar, cada
uma pela regra do seu nome e só por ela, com as regras obrigatórias fixas no
código. A
política, o âmbito e o que o *lint* não apanha estão em [`logs.md`](logs.md) §4.1
e §7.

**Desde o KAM-174 o `lint-arch` tem um quarto e um quinto passo: as mensagens
dos *commits* que o PR acrescenta, e o canário delas.** Até aqui a forma do
assunto de um *commit* era imposta pelo *hook* local
[`tools/githooks/commit-msg`](../tools/githooks/commit-msg) e por mais nada — e
ele dispensa-se com `--no-verify` e não existe num clone antes de `make hooks`.
Com `squash_merge_commit_title: COMMIT_OR_PR_TITLE`, num PR de **um só**
*commit* o GitHub leva o assunto desse *commit* para o `main`: o KAM-164 fechou
o caminho do **título do PR**, que é o que conta quando há vários, e este fecha
o caminho do **assunto do *commit***, que é o que conta quando há um. São os dois
caminhos que existem.

Entrou **neste *gate* e não num *job* novo**, pela razão escrita para o
`log-lint`, o `money-lint` e o `env-lint`: um *job* novo acrescenta um contexto
exigido ao *ruleset* de `main`, e isso é alteração de regra de bloqueio. O
`esperados` do resumo e os `needs:` do agregador não mudaram com ele.
Reusa o `check_commit_message` de
[`tools/lint_arch/conventions.py`](../tools/lint_arch/conventions.py) e a fonte
única da forma, [`tools/conventions.json`](../tools/conventions.json) — a mesma
função e o mesmo ficheiro que o *hook* lê, para que o *gate* não possa recusar o
que o *hook* aceita.

**O intervalo é do primeiro ao segundo pai do *merge ref*, e não o do *gate* 9.**
São os *commits* próprios do PR. A ordem dos pais foi medida e não suposta: em
`refs/pull/112/merge`, a 2026-11-03, o pai 1 é a ponta de `main` e o pai 2 é a
cabeça do ramo. **A medição tem de ser sobre o *merge ref* do GitHub**, porque um
*merge* feito à mão de dentro do ramo tem a ordem inversa — há um desses no
próprio repositório (`33af7f5`) — e tomar um pelo outro daria um intervalo
invertido, isto é, zero *commits* e um verde que não significa nada.

A razão para divergir do *gate* 9 não é preferência. Nenhum dos dois intervalos
vê os assuntos históricos de `main`: são todos alcançáveis da base, e o
`rev-list base..head` exclui o alcançável da base por construção. O que torna o
do *gate* 9 inaceitável aqui é **o que funde enquanto o PR está aberto** — a base
dele é a ponta de `main` no momento do evento, pelo que um assunto fora da forma
que chegue a `main` nesse intervalo de tempo avermelhava um PR alheio, cujo autor
não pode corrigir um *commit* de `main` nem dispensá-lo. Com 22 a 30 dos últimos
140 assuntos fora da forma — o número depende do predicado, e é por isso que o
que conta é o raciocínio — não é hipótese remota. Um portão que avermelha por
acto de terceiro é um portão que se aprende a ignorar.

Com este intervalo o *commit* de *merge* sintético fica fora **por construção**:
é a cabeça do `rev-list`, não um elemento dele. Não depende da isenção `^Merge `,
e o canário prova-o correndo a mesma passagem com as `exemptHeaderPatterns`
**retiradas**.

**Cada accionamento está escrito pelo nome**, em
[`tools/lint_arch/commits.py`](../tools/lint_arch/commits.py) e não em YAML, e um
accionamento que não esteja escrito é vermelho:

| Accionamento | O que faz | Porquê |
|---|---|---|
| `pull_request` | intervalo **obrigatório**; sem *merge ref* resolúvel, vermelho | é o ponto de imposição: o único momento em que o autor ainda pode reescrever os seus *commits* |
| `push` em `main` | a passagem **não corre**, em modo declarado | o que chega por `push` já fundiu, e um *commit* de `main` não se reescreve. O *gate* 2 é contexto obrigatório do *ruleset*: um vermelho aqui travava o repositório depois de cada *merge*, sem autor que o corrigisse |
| `workflow_dispatch` | não corre, em modo declarado | é o caminho que o `ci.yaml` documenta para reexecutar sem abrir PR, e não traz *merge ref* |
| `merge_group` | intervalo obrigatório | decide um *merge*. Nomeado **por antecipação**: é a precaução que o *gate* 9 escreveu no YAML, sem a qual o portão ficava vermelho em todas as execuções no dia em que a fila de *merge* se ligasse |
| `pull_request_target` | intervalo obrigatório | idem |
| execução local | não corre, e **di-lo em voz alta** | `make ci-2` na máquina de quem desenvolve, onde não existe PR. Declarar o modo em vez de passar em silêncio é o que impede «não varri nada» de se ler como «está conforme» |

Quem decide é o **accionamento** e não a presença do SHA — e aqui a função
divergir do `decidir_intervalo` do *gate* 9 é deliberado. Em `push` o
`github.sha` é um SHA perfeitamente válido; se a presença de um SHA decidisse, a
passagem corria sobre `main` depois de cada *merge*, onde o *commit* de um
*squash* tem **um** pai e não há segundo pai para resolver.

**O *job* ganhou `fetch-depth: 0`** — tinha `actions/checkout@v5` sem `with:`,
isto é, a profundidade 1 por omissão, e nesse clone não há história de ramo
nenhuma para ler. A profundidade é 0 e não finita porque o `rev-list` precisa de
todos os *commits* que o PR acrescenta **e** do ponto onde os dois pais
convergem: uma profundidade finita que um PR grande estoure não dá erro, dá um
intervalo truncado. O `commits.py` recusa um clone raso de propósito, pelo que
uma profundidade finita poria o *gate* vermelho em vez de mentir — mas vermelho
sem correcção possível para quem tem um PR grande, o que é pior do que pagar o
clone. **O custo, medido a 2026-11-03** sobre o `albinoJimy/kamba-plataforma`
(144 *commits* em `main`): o clone passa de **1 895 para 5 905 objectos** e de
**8,2 para 16,5 MiB** de *pack* — 3,1× os objectos e 2,0× os bytes, mais 8,3 MiB
por execução.

Em tempo de relógio do *runner*, medido **por passo** nas duas corridas — a
`41649947908` com a profundidade 1 e a `41668266259` com a 0 —, porque o número
do *job* inteiro mistura o que este ticket mudou com o que não mudou:

| Passo | profundidade 1 | profundidade 0 | Delta |
|---|---|---|---|
| `actions/checkout@v5` | 2 s | 4 s | **+2 s** — é o custo do clone mais profundo |
| `./.github/actions/preparar` | 15 s | 19 s | +4 s — instala Node, Python e o `.venv`; este ticket não o toca |
| `make ci-2` | 8 s | 8 s | **0 s** — os dois passos novos ficam abaixo da resolução de 1 s |
| *job* inteiro | 29 s | 36 s | +7 s |

Os dois passos novos custam **~0,14 s** lidos dos carimbos do registo (57 ms a
leitura e 87 ms o canário), e por isso não movem o passo que os contém. O que o
clone mais profundo custa são os **2 s** do `checkout`; os 4 s do `preparar` são
variância entre corridas e não deste ticket. **São duas observações, uma de cada
lado** — não uma distribuição —, e é o que há: o *gate* 2 corre uma vez por
*commit*.

As duas variáveis em bruto (`GATE2_EVENTO`, `GATE2_MERGE_REF`) e o
`fetch-depth` são confrontados linha a linha por
[`tools/lint_arch/tests/test_ci_gate2.py`](../tools/lint_arch/tests/test_ci_gate2.py)
— não há *lint* de *workflows*, pelo que uma condição escrita no YAML não seria
verificável por teste nenhum.

**No registo do *gate* 2 o `lint-arch` aparece duas vezes, e a linha que conta é
a segunda.** Não é defeito nem duplicação nova: o `./.github/actions/preparar`
corre `make bootstrap`, e o `bootstrap` já depende de `lint-arch` — o canário do
título do PR (KAM-164) também aparece duas vezes, pela mesma razão. A diferença é
que a passagem das mensagens **declara o modo em que corre**, e na primeira
aparição declara o modo local:

```text
lint_arch: mensagens dos commits: NAO verificadas (execucao local: …)   <- bootstrap
lint_arch: mensagens dos commits: conforme                              <- make ci-2
lint_arch: mensagens dos commits: 1 commit(s) do intervalo do PR
```

O `env:` com as duas variáveis está no passo `make ci-2` e **não** no `preparar`,
pelo que a invocação do `bootstrap` não tem intervalo — e di-lo, em vez de passar
em silêncio. **Quem lê o registo tem de ler a segunda**: é a que diz quantos
*commits* varreu.

**E a segunda recusa-se a correr em modo local, que é o que fecha o único caminho
que dava verde sem ter lido nada.** Se as duas variáveis deixassem de chegar — o
`env:` sai do *job*, ou o `make` deixa de as passar ao sub-`make` — o
accionamento chegava vazio, a passagem caía no modo local e o *gate* ficava verde
sobre um PR que ninguém leu. O `ci-2` chama o `lint-arch` com
`--exigir-intervalo`, e aí um accionamento vazio **dentro do CI** é erro de
configuração (código 2) em vez de modo local.

**A guarda não se pendura na variável `CI`, e a razão foi medida.** O
`preparar` corre `make bootstrap`, que já depende de `lint-arch`: dentro de
**todos** os *jobs* que usam a acção, este subcomando corre uma vez sem as
variáveis e com `CI=true`. Uma guarda pendurada só no `CI` punha o *gate* 2
vermelho em todas as execuções, e com ele os outros *jobs* que partilham a acção.
Quem exige o intervalo é a bandeira que **só o `ci-2`** liga; e a bandeira
sozinha também não basta, porque `make ci-2` na máquina de quem desenvolve
leva-a e não tem PR. É a conjunção das duas. Oito mutações a este caminho — tirar
a bandeira do `ci-2`, tirá-la do `lint-arch`, passar o `?=` a `=`, tirar a
guarda, tirar cada metade da conjunção, pôr o `all` a correr a leitura, e trocar
os achados por lista vazia — ficam **todas** vermelhas, nenhuma sobrevivente.

**Dois rodapés seguidos passam, e isso é deliberado.** A linha em branco
exige-se antes do **primeiro** rodapé do bloco e não antes de cada um: dois
`Co-authored-by`, ou um `Refs:` seguido de um `Signed-off-by:`, são a forma
normal de os escrever, e é a que o GitHub compõe na mensagem de *squash*. Antes
disto a verificação recusava-os — um **falso positivo** que o KAM-174 tornou
bloqueante, porque até ele nenhum portão lia mensagens de *commit* e a regra só
mordia a quem tivesse o *hook* instalado. Encontrado a passar a mensagem do
próprio *merge* do KAM-174 (`c75d5234`) pelo portão que ele acabara de ligar. Um
portão que recusa o que está correcto é o que se aprende a ignorar, que é o que o
intervalo do critério 3 existia para evitar. **A regra não se desligou:** um
rodapé colado ao corpo continua a ser achado, e há ensaio que falha se deixar de
ser.

**O que esta verificação não cobre**, e fica escrito para não se confundir
cobertura com alcance:

- Um *commit* que chegue a `main` por um caminho que **não passa por um PR** —
  um *push* directo, onde a passagem não corre de propósito.
- Um PR fundido por `merge` ou por `rebase` em vez de `squash`: aí vão para
  `main` os *commits* próprios, e o que o *gate* leu foi a forma de cada um, não
  o assunto que o `main` acaba por mostrar.
- Os assuntos que o `tools/conventions.json` isenta por `exemptHeaderPatterns`
  (`^Merge `, `^Revert "`, `^fixup! `, `^squash! `). **Não se reimplementam nem
  se endurecem aqui**, e é o que mantém a regra pequena: o `Merge branch …` que o
  *git* escreve ao trazer a `main` para dentro do ramo é isento, pelo que trazer
  a `main` para dentro de um PR **não** passa a exigir baptizar o *merge* à mão.
  Medido a 2026-11-03: há 12 *merges* de forma por omissão nos últimos 300
  *commits* de `main`, e nenhum deles avermelharia.
- **Um assunto cuja primeira linha comece por `#`, no caminho do *hook*.** Com
  `-m` ou `-F` o *cleanup* do *git* é `whitespace`, que **não** tira
  comentários, pelo que `git commit -m '#123 arrumacoes' -m 'fix(KAM-174): …'`
  guarda `#123 arrumacoes` como assunto. O **gate** recusa-o (lê a mensagem no
  modo `tirar_comentarios=False`, porque uma mensagem já guardada passou pelo
  *cleanup* e um `#` que sobreviva ali é conteúdo); o ***hook* local
  aceita-o**, porque a sua entrada é o `COMMIT_EDITMSG` antes do *cleanup* e lá
  as linhas `#` são o bloco do editor. Não é divergência de **regra** — a forma
  continua a vir toda do `tools/conventions.json` — mas de **entrada**, e
  escreve-se porque significa que neste caso o *hook* não avisa e quem avisa é o
  portão. Achado A1 da revisão adversarial, medido; nenhum exemplar em `main`
  (`git log --all --format='%s' | grep -c '^#'` → 0 em 882).
- **Um ramo sem antepassado comum com `main`.** `rev-list pai1..pai2` sem
  *merge-base* devolve tudo o que o segundo pai alcança, pelo que um PR que
  reconciliasse duas linhas de história separadas poria o *gate* vermelho sobre
  dezenas de assuntos que o autor não escreveu — o inverso do que o intervalo
  existe para evitar. **Não se alcança por `pull_request`**: o GitHub não calcula
  um *merge ref* entre históricos não relacionados. Fica escrito porque este
  repositório **tem** duas linhas sem antepassado comum (o `origin` privado e o
  `publico`), e porque a mesma forma, mais branda, é real: um ramo que traga para
  dentro o ramo de **outro** PR ainda aberto põe os *commits* desse outro autor
  no intervalo. Achado A8 da revisão adversarial.
- **Um *merge ref* com mais de dois pais** era um conjunto parcial em silêncio;
  passou a ser **vermelho** (achado A7). O `refs/pull/N/merge` tem sempre dois,
  pelo que não se alcançava por `pull_request` — a guarda existe pelo
  `merge_group`, que o critério 5 escreve por antecipação com o mesmo
  `github.sha`.
- Os **22 a 30 assuntos de `main` que já estão fora da forma**. Ficam como estão:
  reescrever um *commit* de `main` troca um defeito de forma por um defeito de
  história, e o *ruleset* proíbe `non_fast_forward` precisamente para isso. A
  dívida 170 continua registada e **não** foi reescrita.

**O `commitlint` continua a ser só a via local, e a decisão é escrita.** Ele
existe — [`package.json`](../package.json) tem o *script* e as dependências, e
[`commitlint.config.cjs`](../commitlint.config.cjs) estende o
`config-conventional` e lê o `tools/conventions.json` — e o *hook* corre-o
**quando há `node` e `node_modules`**. Não passa a correr num portão, por duas
razões que se somam. A primeira é a tensão com a fonte única: o
`@commitlint/config-conventional` traz o seu **próprio *parser***, pelo que
ligá-lo ao CI punha lá uma segunda implementação da forma — mesmo com a
configuração a vir de um ficheiro só —, e é exactamente a divergência que o
`$comment` do `tools/conventions.json` existe para impedir. A segunda é que não
acrescenta cobertura: o caminho Python verifica as mesmas regras, no mesmo
intervalo, e a paridade das duas vias já tem portão próprio —
`test_conventions.py::TestFonteUnica` lê as regras activas do `.cjs` e falha se
alguma não tiver implementação do lado Python. Ligar o `commitlint` ao CI sem
medir essa paridade abria a divergência; medi-la é o que aquele teste já faz, do
lado que não precisa de `node`. O que deixa de ser verdade é o facto 4 do
KAM-174 — «uma dependência instalada, configurada e invocada por ninguém»: é
invocada pelo *hook*, e o seu papel é ser a segunda opinião local de quem tem a
*toolchain* instalada.

### Gate 3 — referências cruzadas

Falha se o repositório citar um `KAM-NNN` fora do backlog mestre, um `ADR-NNN`
fora de `docs/tecnica/00` §8, ou um `D#` fora de §13.3. Os conjuntos válidos são
**lidos das fontes canónicas**, nunca de constantes: hoje `KAM-001`–`KAM-130`,
`ADR-001`–`ADR-020`, `D1`–`D13`.

Varre `git ls-files`, não o *diff*. O *diff* torna o gate não-determinista — o
mesmo *commit* passa ou falha conforme a base — e deixa passar apodrecimento
pré-existente. Resolve também os `.claude/worktrees/*`, que são cópias completas
do repositório, ignoradas pelo git mas visíveis a qualquer varrimento do sistema
de ficheiros, cada uma com o seu próprio `KAM-999`.

**A série `D` está sobrecarregada no canon**: significa decisão aberta *e* prazo
em dias. Medido token a token sobre a árvore seguida pelo git: `D1`–`D13` são
decisões (168, 67, 62, 58, 62, 46, 41, 57, 79, 56, 10, 63 e 27 ocorrências);
`D0`, `D30` e `D60` são prazos. Um `D` fora do intervalo canónico é **aviso**,
não falha, e intervalos de prazos não se expandem — `Prazos D0–D30`
(`specs/EPIC-09`) inventava `D14`…`D29`, 32 referências que ninguém escreveu.
A correcção de fundo é o canon deixar de escrever prazos como `D30`, e está
pedida num ticket próprio.

Excepções em [`ci/refs-allow.yaml`](../ci/refs-allow.yaml), cada uma com
ficheiro, token e razão.

**E resolve as citações de secção** (`§N`, KAM-170), que eram a **quinta** família
de citação deste conjunto e a única sem portão — **8 431** ocorrências nos 158
documentos de `specs/`, `docs/` e `README.md`, e 12 671 na árvore inteira. Uma
citação é verificada quando é **endereçável**, e isso exige quatro coisas: um
designador de documento ao lado dela **com separador de directório** (um caminho
para um `.md` seguido pelo git, ou truncado ao prefixo do nome — `docs/tecnica/10`
— a acabar numa fronteira do nome e a resolver para exactamente um ficheiro); que
esse documento **numere títulos** (com ou sem `§` no título, porque dois ADRs
locais numeram `## §6 — …`); que a citação esteja fora de um bloco cercado —
**excepto dentro de um `### Handoff para Claude Code`, que se varre**, porque são
170 blocos cercados por construção e é o único sítio onde um `§N` dá uma **ordem**
ao executor seguinte; e o número resolve se for um número de título **ou o
prefixo de um**. Varre-se também a **fronteira entre duas linhas**, porque a prosa
muda de linha a ~80 colunas e um designador no fim de uma linha com o `§` no
começo da outra é forma corrente (o `docs/exploracao/06` numera `### 3.1` sob um
`## Camada 3` sem número, pelo que o `§3` é a secção-contentor e existe). O que não
for endereçável **não dá falso positivo**, e é essa fronteira que o torna um
portão: ficam de fora o `§8` nu dentro do próprio documento, o cunho abreviado
sem pasta (`` `00` §12 ``, ambíguo entre três documentos) e os *stubs* de
documentos que vivem no `albinoJimy/kamba` privado — `isolamento.md` e
`seguranca/*`, cujo caminho é igual de propósito «para que as citações espalhadas
pelo conjunto continuem a resolver». São **5 045 das 8 431** — 60% —, e o número
está escrito em vez de implícito.

**O que este passo não apanha, que é a parte que importa dizer.** A família tem
duas sub-classes, e só uma é mecanizável:

| Sub-classe | Exemplo | Apanhada? |
|---|---|---|
| **a secção não existe** | `logs.md` §7.14, quando o `logs.md` tem §7 e não tem §7.14 | **sim** |
| **a secção existe e é a errada** | «a linha de risco do §12», quando o risco está no §18 | **não** |

O escape que motivou o portão era da **segunda**: o KAM-169 escreveu dez citações
a dizer «§12» e «§16» do `tecnica/10` onde o risco está no §18 e a PA-GOV-4 no
§20.1 — e os dois números **existem** naquele documento, pelo que resolvem. A
única verificação candidata para essa metade, exigir que um identificador citado
ao lado de um `§N` ocorra dentro dessa secção, foi medida sobre a árvore e
**recusada**: 19 pares verificáveis e **7 falsos positivos**. Uma verificação que
precisa de dispensas para passar é uma nota, não um portão. A origem da lição é o
achado C-03 de
[`ANALISE-44`](analises/ANALISE-44-KAM-169-origem-do-golden-set.md).

Corpus: tudo o que o git segue, **menos** `analises/` e `evidencia/` como
**origem** — registos datados, pela mesma razão do `lint_contagens`; como
**destino** entram, e cinco citações para eles caem na condição dos títulos
numerados. Medido na `main` em `9c5fa60`, com o portão corrido contra uma árvore
limpa: **4 500** citações endereçáveis e **dez** que não resolviam (onze a contar
a que a área `tools/lint_refs/**` já dispensava), todas corrigidas no PR do
KAM-170, **sem uma única dispensa nova**. A dispensa existe e tem a forma
`§N@<destino>` — a secção **e** o documento, porque o mesmo `§7.14` está certo
num e errado noutro.

**Segundo passo: os caminhos dentro dos blocos de *handoff*** (`lint_handoff`, KAM-145). O
primeiro passo lê **identificadores** em todo o conjunto; este lê **caminhos**, e só
dentro dos blocos `### Handoff para Claude Code`, onde a regra é outra: esse bloco fala a
um processo cujo `cwd` é a raiz do repositório, pelo que ali os caminhos são relativos
à raiz (`../specs/01_Engineering_Standards_e_Handoff.md` §5). Recusa duas classes: o
caminho que, normalizado, sai da árvore, e o nome de ficheiro sem directório nenhum, que
não resolve de posição alguma. **Fora desses blocos não lê nada** — aí vale a
convenção do KAM-128, relativa à posição do ficheiro.

**Lê dois sítios, desde o KAM-155:** `specs/EPIC-*.md`, nos dez epics que mantêm os
blocos no próprio ficheiro, e `specs/tickets/*.md`, no EPIC-01, que os tirou de lá. Com
um glob só, o *gate* ficava verde sobre os dez e deixava **39** blocos sem ser lidos. A
lista de globos é explícita no código (`PADROES`) e a resolução tira repetidos: dois
globos sobrepostos contavam o mesmo ficheiro duas vezes, e a guarda da contagem passava
a mentir ao contrário — blocos a dobrar contra títulos a dobrar, que batem.

Duas guardas contra o gate mentir: o número de blocos encontrados tem de igualar o
número de blocos `## KAM-NNN` (um título mal escrito ou uma cerca que não fecha deixaria
parte da árvore sem ser lida, e o gate diria «conforme»), e uma excepção declarada que
não case nenhuma linha falha o gate.

Excepções em [`ci/handoff-allow.yaml`](../ci/handoff-allow.yaml), cada uma com o
excerto da linha e a razão. São para a linha cujo **assunto é uma forma de caminho**:
o literal que o executor tem de produzir, e não um ficheiro que ele abre. Hoje são
**quatro**, todas frases que ensinam ou ilustram a convenção de prosa do KAM-128 ou descrevem o resultado que um ticket produz.

Entra no `ci-3` e **não** como *gate* novo de propósito: um *gate* novo acrescentaria
um contexto exigido ao *ruleset* de `main`. Os sete mantêm-se.

**Terceiro passo: as contagens escritas em prosa** (`lint_contagens`, KAM-158).
«N tickets», «N ADRs», «N epics» são números que derivam de um sítio onde as
coisas se contam — as linhas `| KAM-NNN |` do `../specs/INDICE.md` §4, os
`ADR-NNN` do §8 do `tecnica/00`, os ficheiros de epic. Escritos à mão num
segundo sítio, deixam de acompanhar: aconteceu **quatro** vezes (dívidas
~~19~~, 26, 30 e o §1 do `INDICE`), e quatro vezes se corrigiu à mão. Este
passo confronta cada contagem com a sua fonte e imprime, quando falha, o sítio,
os dois números e o comando que reproduz o da fonte.

Três decisões que o tornam utilizável:

- **Lê uma zona, não o ficheiro todo.** Uma linha de «Controlo de versões» e uma
  secção «Verificação dos Critérios de Aceitação» registam o que era verdade
  **então**; corrigi-las falsearia o registo. `analises/` e `evidencia/` ficam
  de fora por inteiro, pela mesma razão: são registos datados.
- **A fonte depende de onde está escrito.** «São 11 tickets» dentro do `EPIC-04`
  fala desse epic; a mesma frase no `INDICE` fala do total. Um número passa se
  for **um dos dois** que a árvore conta, e não há terceira leitura.
- **Duas listas em [`ci/contagens-allow.yaml`](../ci/contagens-allow.yaml), com
  significados diferentes:** `excepcoes` são linhas em que o número **está
  certo** por não ser uma contagem do conjunto (a citação de um defeito passado,
  a descrição do conteúdo de outro documento) e não têm prazo; `dividas` são
  contagens **erradas** que pertencem a outro ticket, com dono, `ocorrencias` e
  `expira_em` — e a partir dessa data o *gate* falha. Uma declaração que não
  casa nada, em qualquer das duas, falha o *gate*.

E duas guardas contra dizer «conforme» sobre o vazio: cada grandeza declarada
tem de aparecer pelo menos uma vez (um padrão que deixa de casar nada não
protege nada, e isso não se vê no total), e a população encontrada tem de ficar
acima de um mínimo escrito à mão, como o `esperados=N` do resumo.

### Gate 3b — nomes canónicos

Entrou com o KAM-111. Falha se uma migração, um *schema* de evento, um ficheiro
do registo ou um documento de `docs/tecnica/` usar um nome que o dicionário
canónico substitui — e, nas três primeiras superfícies, um nome que o
dicionário não cobre e que não está em
[`canon/extensoes.yaml`](../canon/extensoes.yaml). O mecanismo, as regras e a
forma de acrescentar uma extensão estão em
[`docs/nomes-canonicos.md`](nomes-canonicos.md); aqui fica só o que o *gate* é
enquanto *gate*.

`make ci-3b` são **três passos, e os três contam**:

1. **`dict_export --check`** — [`canon/dicionario.yaml`](../canon/dicionario.yaml)
   corresponde ao §3 do dicionário. A fonte da verdade é o Markdown; o YAML é
   gerado. Um dos dois alterado sem o outro falha aqui.
2. **`canon_lint check`** — as quatro superfícies.
3. **`canon_lint canario`** — dez *fixtures* negativas têm de dar **exactamente
   um** achado, com a mensagem esperada, e dez positivas têm de passar.

> **O terceiro passo nasceu por causa das duas superfícies vazias, e fica
> depois de elas se encherem.** Quando uma superfície tem zero ficheiros, o
> passo 2 passa nela **sem ter lido nada**, e di-lo na saída («A SUPERFÍCIE
> AINDA NÃO EXISTE; nada foi verificado aqui»). Sem o canário, a prova de que
> essas verificações mordem vivia só num `unittest` — o padrão que deixou o
> *gate* 9 sete PRs sem prova (§3, *gate* 9). As duas encheram-se: `eventos`
> com o KAM-007 (os contratos de `contratos/eventos/`) e `registo` com o
> KAM-009 (`registry/plans.yaml`), e a frase deixou de aparecer na saída. O
> canário continua a correr, porque o que ele prova — que cada verificação dá
> **exactamente um** achado com a mensagem esperada — não é o mesmo que a
> superfície ter ficheiros limpos.
>
> **E o que o canário prova está no código, não no manifesto.** A primeira
> versão lia do YAML de *fixtures* quantos casos havia: com `casos: []` dava «0
> negativas vermelhas» e saída 0, e os testes continuavam verdes
> ([`ANALISE-05`](analises/ANALISE-05-KAM-111-dicionario-canonico-e-lint.md),
> B1). O conjunto de divergências com *fixture* obrigatória, as duas que podem
> não a ter e o mínimo de uma negativa por superfície estão agora em
> `tools/canon_lint/cli.py`.

> **A superfície 3 tem três formas: duas desde o KAM-009, a terceira desde o
> KAM-027.** Um ficheiro de `registry/` é uma **vertical** (chave de topo `id`,
> a forma de [`docs/tecnica/02`](tecnica/02_Agent_Runtime_Verticais.md) §5.1),
> os **planos** (chave de topo `plans`, o `registry/plans.yaml`: `plano` →
> entitlements por omissão) ou os **gates** (chave de topo `gates`, o
> `registry/gates.yaml`: o *modo* de cada validação de arranque do §5.2, com o
> ticket que a desbloqueia). A forma lê-se pela chave de topo e **nunca** pelo
> nome do ficheiro. As chaves de topo de cada forma são listas fechadas, cada
> nome de limite é confrontado com as onze chaves do dicionário §3.2, e um
> ficheiro que não seja **nenhuma** das três falha — não passa por não ter sido
> lido.
>
> Nos gates, os nomes de validação são uma lista fechada de seis (`tools`,
> `entitlements`, `grafo`, `subscriptions`, `fase`, `golden`), `modo` ∈
> {`aviso`, `bloqueio`}, e um `aviso` **exige** `credor` com a forma `KAM-NNN`.
> A razão de ser da lista fechada: um `tool` escrito por `tools` desligava a
> validação em silêncio. A mesma lista vive em `kamba_agr/registo/validar.py`,
> e há um teste que confronta as duas — se divergissem, um `gates.yaml` passava
> o *gate* e não se aplicava, ou o contrário.

**Falha fechada**, e cada sítio tem um teste que falha se a regra for retirada
(prova por mutação: `ANALISE-05` §5):

- **uma revisão que o lint não consegue seguir falha.** As revisões são Python;
  o lint lê a árvore sintáctica e resolve cadeias, constantes de módulo,
  *f-strings* sobre elas, ciclos sobre constantes e chamadas a módulos
  auxiliares **declarados** — abrindo o auxiliar e seguindo-o com os argumentos
  da chamada. É assim que lê a revisão `0002` do KAM-004, que chama `db/rls.py`.
  Tudo o resto — a API de operações do Alembic, `sa.Table`, um `import` não
  declarado, um *alias* de `op`, uma constante reatribuída, uma revisão de que
  não se leu instrução nenhuma — é achado, com a linha;
- uma instrução SQL de forma desconhecida **falha**, e um bloco `$$` com
  `CREATE` ou `ALTER` lá dentro também;
- uma coluna com domínio no dicionário num `CHECK` ilegível, ou criada sem
  `CHECK` nenhum, **falha**;
- um ficheiro com forma de superfície fora dos padrões — uma migração em
  `services/x/migrations/`, um `.sql` em qualquer sítio, um `registry/x.YAML` —
  **falha** (sentinelas). As dez mínimas estão no código, e retirá-las da
  política é erro;
- um ficheiro de política em falta, mal formado ou com uma chave que nenhum
  código lê é **erro** (saída 2), não «conforme».

**As excepções têm contagem, âncora ou prazo.**
[`ci/canon-allow.yaml`](../ci/canon-allow.yaml) lista as variantes que ficam em
`docs/tecnica/`, por ficheiro, variante e **número exacto de ocorrências**: a
décima não entra atrás da primeira, e uma excepção que já não corresponde a
nada também falha. São 31 ocorrências: 12 **históricas** (a variante é citada
para dizer que foi substituída — cada uma com a **âncora** que o prova, porque
não têm prazo) e 19 **dívidas** — divergências reais que as doze do KAM-111 não
enumeram.

> **A lista de dívidas está hoje vazia, e foi para isso que o prazo existiu.**
> Eram nove entradas e seis variantes, com prazo a 2026-11-10 — a partir do dia
> seguinte o *gate* ficava vermelho em `main` e em todos os PR, de propósito.
> O **KAM-139** pagou-as, e pagou também as nove que entretanto entraram com o
> KAM-007 e o KAM-141: **54 ocorrências em cinco documentos técnicos**, com os
> valores convertidos para unidade menor onde a troca mudava a unidade. O
> `ci/canon-allow.yaml` tem `dividas: []`.
>
> O mecanismo fica, e é o que importa aqui: uma dívida nova é uma excepção
> **com prazo**, o prazo de 30 dias é *proposta* e conta-se de `criado_em`,
> `criado_em` não pode ser futuro, e a contagem prende a ocorrência nos dois
> sentidos — mais ocorrências do que as declaradas falha, menos também.

**O *gate* não usa `ci/waivers.yaml`.** Um *waiver* dispensa um *gate*; aqui o
que se declara é uma ocorrência, com a contagem que a prende. E um *waiver*
exige `aprovacao:<quem>@<data>`, que este ticket não tinha de quem obter.

**O que a revisão adversarial mudou.** A primeira versão passou os oito *gates*
e foi reprovada: três bloqueantes, nove maiores. Os defeitos eram os que as
`ANALISE-02` e `-03` já descreviam — o canário que se esvaziava, o domínio
fechado que se contornava com a forma que o `pg_dump` escreve
(`estado::text IN (…)`), a variante que não era vista dentro de uma cadeia
(`'{"valor_max_pedido_kz": 5}'`, o único sítio onde uma migração a escreveria),
SQL não literal que passava em silêncio contra o que esta secção afirmava. Estão
corrigidos, cada um com teste; o que não está — e o que se mediu — fica em
[`docs/nomes-canonicos.md`](nomes-canonicos.md) §1 e na `ANALISE-05`.

Medido: o *job* do *gate* 3b leva **7 s** no *runner* (Python 3.12); `make
ci-3b` num contentor Linux local (Python 3.13), 0,9 s — contra os 60 s do
critério. 49 instruções (21 da revisão `0001`, 28 da `0002`), 3 tabelas, 38
colunas e 20 valores de `CHECK`; 17 documentos.

### Gate 3c — coerência do backlog

Entrou com o KAM-138. O backlog diz as mesmas coisas em **três** sítios, e até
aqui nada os comparava: a linha do ticket em [`specs/INDICE.md`](../specs/INDICE.md)
§4 (o «contrato entre epics»), o bloco `## KAM-NNN — ` — em `specs/tickets/` no
EPIC-01, pela convenção do KAM-155, e dentro do ficheiro nos outros dez — e a
«Tabela Resumo de Tickets» do §3 de cada epic. Tipo, estimativa, prioridade,
fase e dependências estão replicados, e a verificação era manual: três tickets
seguidos (KAM-128, KAM-129, KAM-130) gastaram um critério de aceitação em
«segunda passagem de verificação dá 0 divergências».

**O que o distingue de uma comparação de tabelas** é a reciprocidade
`Dependências`↔`Bloqueia`. O §4 **não tem coluna `Bloqueia`**, pelo que comparar
só os campos que as duas superfícies partilham deixa passar uma aresta declarada
de um só lado — aconteceu na primeira versão do KAM-129 (a busca G5) e outra vez
em oito tickets, que o KAM-144 teve de repor à mão, registando por escrito que a
causa era este *gate* não existir. Na entrega do KAM-138 estavam **seis** arestas
outra vez por fechar, abertas pelos quatro tickets inscritos depois do KAM-144.

O que verifica, por ordem de execução:

1. **Sincronia linha↔bloco**, nos seis campos que os dois escrevem (título,
   tipo, estimativa, prioridade, fase, dependências). A mensagem diz o ticket, o
   campo e **os dois valores**, com ficheiro e linha de cada um.
2. **Órfãos nos dois sentidos** — linha sem bloco, e bloco sem linha.
3. **A terceira superfície**: a tabela-resumo do §3, nos cinco campos que tem
   (não tem coluna `Fase`).
4. **Reciprocidade do grafo**, nos dois sentidos.
5. **Ciclos**, reportados com o caminho completo (`A → B → C → A`) e não com o
   nome de um ticket.
6. **Inversões de prioridade e de fase.**
7. **Contagens derivadas**: a contagem e o intervalo de cada epic no §3.1, a
   soma da coluna contra o TOTAL, o intervalo e o total do TOTAL, e os números
   do §1. Nenhuma se copia; todas se recalculam do §4. **Desde o KAM-419 as
   cópias geram-se:** `make backlog-sync` reescreve o §1, o §3.1, o TOTAL, o
   «Backlog mestre (N tickets)» do `README.md` e o «O *backlog* tem N tickets»
   do EPIC-07, só onde divergem do §4, e o *gate* falha com «corre `make
   backlog-sync`» quando uma delas diverge.
8. **«Controlo de versões»** de cada documento de `specs/` e `docs/`: a
   sequência não salta números, nenhum número aparece duas vezes, e onde o
   cabeçalho tem campo de versão ele iguala a última linha. O buraco e o número
   repetido são **a mesma causa vista dos dois lados** — dois ramos tomam o
   número em paralelo; se um renumera fica o buraco, se nenhum renumerar ficam
   duas emendas com o mesmo nome. A verificação da sequência sozinha não vê o
   repetido, porque trabalha sobre o conjunto.

   **Uma limitação declarada:** o *gate* lê a tabela, não o *diff*. Vê que a
   tabela é coerente consigo própria e com o cabeçalho, e **não** vê «este
   documento mudou e a tabela não acompanhou» — que é a omissão mais comum, e a
   que o KAM-138 cometeu no `dividas-documentais.md` antes da revisão
   adversarial a apanhar. Fechá-la exige ler o *diff* do PR, o que torna o
   *gate* não-determinista (o mesmo *commit* passa ou falha conforme a base),
   e é a troca que o *gate* 3 já recusou por escrito. Fica para quem tiver
   melhor ideia.
9. **Tabelas congeladas e fragmentos de versão** (KAM-419). Um documento cuja
   tabela termina na frase «Tabela congelada na N.M.» não ganha linhas: uma
   linha depois da N.M, também escrita por baixo da frase, falha. Cada
   alteração escreve um ficheiro sem número em
   `specs/versoes/<documento sem .md>/KAM-NNN-<slug>.md`, e o *gate* verifica a
   forma do nome, que o documento existe e está congelado, os campos `ticket`
   (que existe no §4 e é o do nome) e `data` (AAAA-MM-DD, não no futuro), `autor`
   ou `aprovacao`, nenhum campo desconhecido, e texto não vazio. Congelados: o
   `specs/INDICE.md`, os onze epics, este documento, o `lint-bloco.md` e os doze
   do `tecnica/`.

Três decisões que o tornam utilizável:

- **O *gate* não decide qual dos lados está certo.** Reporta os dois valores e
  falha. O §4 é o contrato e o bloco é a especificação; qual deles se corrige é
  de quem escreveu o ticket, e um lint que escolhesse por omissão esconderia
  metade dos defeitos ao «corrigi-los». **A excepção são as contagens
  copiadas** (ponto 7): aí o §4 manda por construção, e a correcção é um
  comando.
- **Os títulos comparam-se com uma regra de normalização escrita, e uma só:**
  colapsa-se a subida de directório (`../../docs/` ≡ `../docs/`). Um título pode
  conter um caminho relativo, e pela convenção do KAM-128 o caminho é relativo
  ao documento que o escreve — o §4 e um bloco de `specs/tickets/` escrevem-no
  legitimamente com profundidades diferentes. Três títulos dependem disto hoje
  (KAM-111, KAM-139, KAM-140). O resto — `código`, *itálico*, travessões —
  compara-se tal como está escrito.
- **Duas verificações nasceram como aviso, com o estado conhecido declarado em
  [`ci/backlog-allow.yaml`](../ci/backlog-allow.yaml):** as inversões e o
  controlo de versões. O estado inicial não era limpo, e a alternativa a
  declará-lo era não verificar nada. Uma inversão ou um documento que **não**
  esteja declarado falha desde o primeiro dia; quando as listas esvaziarem, as
  duas passam a falha sem ninguém mexer no código. Uma declaração que deixe de
  casar alguma coisa **falha** (código 2), como nos irmãos.
- **Dois passos a seguir, em aviso (KAM-348 e KAM-349, 2026-12-14):** o
  `python -m lint_backlog.staging` (G3) dá o ticket do fluxo do cliente contado
  como feito com a caixa de `staging` por marcar, e o `python -m
  lint_backlog.dividas` (G4) dá a dívida de código do
  [`dividas-documentais.md`](dividas-documentais.md) sem dono, sem prazo, com o
  prazo vencido ou sem ticket. Os dois correm com `--aviso`: imprimem e saem 0,
  também quando não conseguem ler. Passá-los a bloquear é decisão do fundador,
  com a medição da semana.
- **E mais dois, a E4 (KAM-352, 2026-12-14):** o `python -m lint_cliente check
  --aviso` corre quatro verificações do fluxo do cliente — um id derivado de um
  contador mutável, o texto ao cliente fora do registo `canon/textos-ao-cliente.yaml`
  ou divergente dele, a palavra com dois sentidos entre o PARAR e os botões, e a
  recusa entre serviços sem *log* com o motivo —, em aviso como o G3 e o G4. O
  `python -m lint_cliente canario` **bloqueia**: prova que cada uma das quatro
  morde o defeito que a abriu.

  **E as listas esvaziaram.** Hoje o ficheiro **não declara nada** — as três
  chaves estão ausentes —, pelo que as duas verificações já falham desde o
  primeiro dia, sem dispensa possível e sem ninguém ter mexido neste código. As
  26 declarações iniciais do KAM-138 fecharam-se por pagamento: 24 cabeçalhos de
  versão (cinco pagos de passagem pelos KAM-023, KAM-025, KAM-031 e KAM-163, e
  os **19** restantes pelo KAM-167), o buraco do `1.13` e a inversão de
  prioridade (os dois pelo KAM-165). O ficheiro fica como o registo de como se
  chegou aqui e como o sítio onde uma dispensa nova teria de ser declarada, com
  `criado_em`, `expira_em` e razão.

É **fail-closed sobre a própria entrada**: um epic sem §3, um bloco sem tabela de
campos, um campo obrigatório ausente, dois blocos para o mesmo ticket ou uma
população abaixo do mínimo escrito à mão dão código 2, não «0 divergências». Um
lint de coerência que dê verde por não ter conseguido ler nada é o modo de falha
que ele existe para não ter.

Reutiliza o leitor do §4 do `lint_refs` (`seccao` e `LINHA_BACKLOG`, públicos
desde este ticket): duas gramáticas para a mesma tabela era a forma garantida de
o *gate* 3 e o 3c discordarem sobre o que é uma linha de ticket.

Entra nos `needs` de `gates do KAM-002` e **não** no `main.json`, pela mesma
razão do 3b ([lacuna 17](#7-lacunas-do-canon-que-este-ticket-encontrou)): por
esse caminho bloqueia o *merge* na mesma, sem precisar de um *token* com
`administration: write`.

### Gate 4 — unit e cobertura

Mede com `node --test --experimental-test-coverage` (sem dependência: o Node 24
já traz) e com `coverage.py`, ambos em **LCOV** — o único formato que as duas
ferramentas emitem sem tradução nossa. Depois aplica
[`ci/thresholds.yaml`](../ci/thresholds.yaml).

#### E corre as suites Python nas duas ordens (KAM-173)

O `ci-4` lança o `make ordem-dos-ensaios` ao lado do `coverage-python`
(KAM-311, mais abaixo). Esse alvo corre `libs/py-core/tests` e
`services/agr/tests` nas duas ordens, a de omissão e a inversa, sem `coverage`,
e exige as duas verdes. É um passo e não um *job*: o `.github/workflows/ci.yaml` não é tocado,
pelo que nenhum contexto novo entra no *ruleset* de `main` — a forma com que o
`log-lint` entrou no *gate* 2 e o X-11 no 6.

Três propriedades, e as três são a razão de o passo existir em vez de ser uma
nota:

- **Cada ordem no seu processo.** Duas ordens no mesmo processo mediam a
  passagem anterior — o `sys.modules` cheio, os registos a nível de módulo
  sujos — e não a ordem.
- **A ordem é determinística.** Um embaralhamento por semente de relógio
  apanhava mais acoplamentos e tornava este *gate* intermitente, o que ensina a
  reexecutar em vez de corrigir.
- **Tem canário com duas metades**, uma *fixture* que **tem** de ficar vermelha
  na ordem inversa e uma que **tem** de ficar verde nas duas. Com só a primeira,
  um verificador que declarasse tudo dependente da ordem passava o canário e
  nunca deixava fundir nada.

> **Uma ordem a mais não prova independência de ordem.** Prova que esta ordem
> também passa. Provar independência era correr cada teste sozinho — 551
> processos do lado `libs/py-core` e 1 361 do `services/agr` — e isso é
> **isolamento**, não ordem. **E as suites de `tools/*/tests` ficam de fora**,
> por custo medido: as **18** que existiam antes deste alvo levam **1 911 s**
> numa passagem, e **1 422 desses são da `supply_chain`** — três quartos do
> total numa suite só. A execução a mais não duplicava o lado Python deste
> *gate*: multiplicava-o. Mediram-se mesmo assim, para a dívida ser informada e
> não cega — **as 18** sem nenhuma mudança de resultado, a `supply_chain`
> incluída (262 testes, 2 × 1 422 s de relógio). O prazo de revisão está no
> `Makefile`, no comentário `shortcut:` do alvo.

#### As suites de `tools/` correm em paralelo (KAM-305)

O passo «cobertura Python» era quase todo o *gate* 4: 43 dos 53 min do *job*
na corrida `47509930120`. O `coverage-python` corria as suites de
`$(SUITES_DE_TOOLS)` uma a uma, com `coverage run --append`. Agora corre-as
em dois lotes:

- **37 suites em paralelo**, `$(JOBS_COBERTURA)` de cada vez (por omissão o
  `nproc`, que no *runner* dá 4), cada uma com `coverage run --parallel-mode`
  no seu processo. A seguir, **a `supply_chain` corre sozinha**
  (`SUITES_SOZINHAS`). O `coverage combine` junta os dados antes do
  `coverage lcov`. A `libs/py-core` e o `services/agr` correm depois, como
  antes (KAM-307).
- **Fail-closed.** Antes de lançar, cada suite tem o registo
  `ci/coverage/python-<suite>.log` escrito a dizer «nao correu», e só quem
  passa o apaga. Falha toda a suite cujo registo ficou: vermelha, morta a meio
  ou nunca lançada. Um `xargs` que saia com código diferente de zero sem suite
  nomeada também falha o alvo. Cada suite imprime a sua duração.

**O resultado não muda, medido sobre a mesma árvore:**

- No *runner*, a `main` em `cf58669b` (corrida `47544496841`, em série) e o
  PR #342 em paralelo (corrida `47548684622`, a mesma árvore mais o `.md` do
  #341 e os dois ficheiros deste ticket) dão `critico` 28298/29842 e
  `restante` 150588/161781 linhas.
- Num contentor `python:3.12-slim` com a receita antiga e a nova sobre o mesmo
  *commit*, o `python-tools.lcov` sai **igual byte a byte**, e os estratos do
  `coverage_gate` também.

**Porque é que a `supply_chain` corre sozinha.** Em paralelo, cada suite fica
1,5 a 2,4 vezes mais lenta no *runner* (`canon_lint` 156 s → 263 a 575 s,
`log_policy` 91 s → 177 a 344 s). Com as suites em paralelo, o relógio do passo
mal mudava. A `supply_chain` é a que mais perde, porque copia a árvore
(`copytree`): 531 s sozinha, 784 s quase sozinha no fim da ordem alfabética, e
1 372 s quando arrancou ao lado das outras lentas. Uma tentativa de lançar as
lentas primeiro mediu **pior** (22,9 min contra 17,8 min, corridas
`47529838533` e `47527458584`) e foi desfeita.

| Receita (só as suites de `tools/`) | Corridas | Duração |
|---|---|---|
| Em série, `JOBS_COBERTURA=1` no PR #342 | `47535570780` × 3 | 1 101 s, 2 124 s, 1 545 s |
| Em paralelo, ordem alfabética | `47525232215`, `47527458584` × 2 | 1 072 s, 1 065 s, 1 066 s |
| Em paralelo, `supply_chain` sozinha no fim | `47548684622` × 2, `47556927819` | 823 s, 1 581 s, 924 s |

| Passo «cobertura Python» inteiro (com `libs/py-core` e `services/agr`), *gate* verde | Corridas | Duração | *Job* |
|---|---|---|---|
| Antes, em série | `47469970210`, `47509435497`, `47509930120`, `47509884202`, `47514547357`, `47515293124`, `47544496841` | 1 615 a 2 634 s, mediana 2 125 s | 2 061 a 3 249 s |
| Depois | `47548684622` × 2, `47556927819` | 1 129 s, 2 058 s, 1 238 s, mediana 1 238 s | 1 552 s, 2 688 s, 1 673 s |

Pelas medianas, o passo desce de 2 125 s para 1 238 s (−42%) e o *job* de 2 653 s para 1 673 s, ou seja, de 44 para 28 min. Só as suites de `tools/`, no próprio PR, descem de 1 545 s em série para 924 s.

**A variação entre *runners* chega ao dobro**: a mesma receita em série deu
1 101 s e 2 124 s no mesmo *commit*, e a `supply_chain` sozinha deu 531 s,
755 s, 1 082 s e 1 072 s (este no *runner* lento da 2.ª amostra «depois»). Por isso as amostras leem-se em conjunto, e não aos pares.

**Estado partilhado entre suites** (critério 4). Uma varredura das 38 suites
procurou escrita fora de um temporário próprio, `git` de escrita na raiz real,
portas fixas, contentores com nome e leitura de `ci/coverage/` ou de
`.coverage*`. A verificação independente do PR confirmou o resultado. Ficou um
caso só: o `git status --porcelain` de `tools/reuse_metric/fonte.py:116` na
raiz real, que pode tomar o `index.lock` de forma oportunista. Nenhum outro
ensaio precisa desse fecho, por isso não há colisão medida. Mesmo assim, o
comando de cada suite leva `GIT_OPTIONAL_LOCKS=0`, por cautela. As escritas em
`git` (`init`, `commit`, `clone`) são todas em repositórios de ensaio em
temporários; as portas são todas 0; os contentores são falsos. A
`supply_chain` corre à parte por **contenção**, e não por estado partilhado.

**O que fica para o KAM-306:** o relógio do passo é agora o lote paralelo mais
a `supply_chain`, e a `supply_chain` sozinha é mais de metade dele.

#### O tempo de cada suite de `tools/`, e onde ele está (KAM-306)

**Medido no *runner*, uma suite por *job*, com o mesmo comando do
`coverage-python`** (`coverage run --branch … -m unittest discover -s <suite>/tests -t .`)
e o `--durations` do `unittest` para o tempo de cada ensaio. Corrida
`47522367751`, de 2026-12-05, sobre a ponta do PR #341 (**CONFIRMADO** para
essa corrida). A coluna é o `Ran N tests in Xs` de cada uma, do mais lento para
o mais rápido:

| # | Suite | Ensaios | Segundos |
|---|---|---|---|
| 1 | `supply_chain` | 262 | 754,8 |
| 2 | `canon_lint` | 271 | 230,9 |
| 3 | `compose_prod` | 166 | 134,3 |
| 4 | `k3s_staging` | 119 | 119,8 |
| 5 | `log_policy` | 114 | 88,0 |
| 6 | `isolamento` | 121 | 56,4 |
| 7 | `lint_refs` (vermelha, ver abaixo) | 91 | 45,7 |
| 8 | `lint_arch` (vermelha, ver abaixo) | 590 | 23,2 |
| 9 | `scan_secrets` | 79 | 19,4 |
| 10 | `reuse_metric` | 85 | 18,7 |
| 11 | `dict_export` | 41 | 14,5 |
| 12 | `contract_diff` | 118 | 13,2 |
| 13 | `ordem_dos_ensaios` | 75 | 6,8 |
| 14 | `sbom` | 90 | 4,8 |
| 15 | `secrets_inventory` | 96 | 4,1 |
| 16 | `env_lint` | 94 | 3,4 |
| 17 | `backup_lint` | 93 | 3,3 |
| 18 | `compra_real` | 109 | 3,0 |
| 19 | `k3s_instalacao` | 60 | 2,8 |
| 20 | `lint_backlog` (vermelha, ver abaixo) | 100 | 2,7 |
| 21 | `lint_contagens` | 41 | 2,6 |
| 22 | `borda` | 57 | 2,4 |
| 23 | `eval_search` | 116 | 2,2 |
| 24 | `lint_bloco` (vermelha, ver abaixo) | 47 | 2,0 |
| 25 | `obs_lint` | 96 | 1,5 |
| 26 | `env_dev` | 41 | 1,1 |
| 27 | `llm_config` | 50 | 0,9 |
| 28 | `release` | 157 | 0,8 |
| 29 | `politica_categorias` | 24 | 0,6 |
| 30 | `money_lint` | 28 | 0,4 |
| 31 | `piloto` | 89 | 0,3 |
| 32 | `mermaid_lint` | 25 | 0,3 |
| 33 | `ruleset_check` | 133 | 0,2 |
| 34 | `dr_simulacro` | 67 | 0,2 |
| 35 | `gate_fase0` | 122 | 0,1 |
| 36 | `subprocessadores` | 27 | 0,1 |
| 37 | `gate_piloto` | 51 | 0,1 |
| 38 | `lint_handoff` | 54 | 0,0 |
| | **38 suites** | **3 999** | **1 566** |

**As quatro suites marcadas estavam vermelhas por causas alheias ao tempo**, e o
tempo delas vale na mesma: o `lint_refs` e o `lint_backlog` pelo
KAM-304, que o PR do KAM-252 reclamou e à data ainda não tinha fundido (o buraco na numeração), o `lint_bloco` pelo piso que
a `main` só subiu depois (#340), o `lint_arch`
por a própria medição ser um consumidor novo da acção `preparar`, que o
`test_ci_preparar.py` fixa. **E entre corridas a mesma suite varia quase para o dobro**
(o `log_policy` mediu 88, 129, 171 e 106 s em quatro corridas, sem mudar), pelo que o
antes e o depois de baixo se medem **no mesmo *job***: a suite com os ensaios
novos, e logo a seguir com os de `91fdcffd`.

**A causa, nas cinco mais lentas e nas duas seguintes que se tocaram:**

| Suite | Causa | O caso que a mostra | Tratada? |
|---|---|---|---|
| `supply_chain` | **Outra: o canário sobre o repositório real corria duas vezes.** Cada corrida copia o repositório e corre as verificações todas uma vez por mutação | `test_o_canario_passa_sobre_o_repositorio` e `test_canario_pela_cli`, **366 s cada** | sim — uma vez por módulo; o ensaio da CLI passa por um espião que exige a raiz e as mutações e devolve o resultado real |
| `canon_lint` | **Outra: mutantes.** Cada ensaio de `TestMutacoes` copia o que o *gate* lê e corre o `verificar` inteiro sobre a cópia (~4 s, 98 revisões lidas por AST) | `test_ficheiros_com_forma_de_superficie_fora_dela`, **57 s** — 19 subcasos, um `verificar` cada | só a repetição sobre a árvore real (`TestRepositorioReal`), dentro do ruído. O trabalho repetido entre mutantes vive **no *lint***: uma memória por revisão teria de ter por chave o texto, os auxiliares que ela chama e o dicionário, que os mutantes mudam |
| `compose_prod` | **Outra: o canário sobre a árvore real corria quatro vezes**, e mutantes | `test_todas_as_mutacoes_mordem`, `test_nao_esta_vazio`, `test_exercita_todas_as_regras` e `test_a_cli_do_canario_sai_zero`, **~22 s cada**; `test_canario_tirar_cada_variavel`, 22 s, são mais de 100 mutantes | o canário, sim — uma vez por módulo, a CLI pelo espião; os mutantes, não |
| `k3s_staging` | **Outra: mutantes.** Cada `lint.refere` corre sobre um compose diferente | `test_canario_cada_ficheiro_e_cada_forma`, **36 s**, e `test_canario_a_pasta_mae_e_a_origem_que_so_se_sabe_la`, 23 s | não: não há leitura repetida, há o custo do próprio `refere` por mutante |
| `log_policy` | **Leitura repetida do repositório:** cada mutante corre o `verificar` sobre uma cópia com **um** ficheiro mudado, e o `verificar` reanalisa os ~765 do âmbito (~5 s) | `test_cada_regra_em_cada_sitio_do_ambito`, **46–67 s** — 13 casos | sim — a análise de cada texto-fonte faz-se uma vez, com o par (função, texto) por chave: o ficheiro mutado tem texto novo e vai à função real |
| `isolamento` | **Leitura repetida:** a enumeração da árvore real uma vez por ensaio | os nove de `TestAsListasCoincidemComAEnumeracao`, **~3,5 s cada** | sim — uma vez por classe, cada ensaio com o seu conjunto |
| `lint_refs` | **Leitura repetida:** o `verificar(ROOT)` quatro vezes e o `verificar_seccoes` uma quinta, sobre a mesma árvore | `test_os_avisos_sao_so_prazos`, `test_varre_uma_quantidade_plausivel`, `test_o_repositorio_passa_o_gate_3` e `test_o_conjunto_como_esta_faz_o_check_sair_0`, **~10 s cada** | sim — uma vez por processo (`tests/repositorio.py`), cópia funda por chamador; o `check` pelo espião |

**Antes e depois, no mesmo *job*** (corridas `47526315244` e `47526623699`,
os mesmos ensaios em duas pontas; contagem igual antes e depois em todas):

| Suite | Ensaios | Antes (s) | Depois (s) | Antes (s) | Depois (s) |
|---|---|---|---|---|---|
| `supply_chain` | 262 | 934 | 478 | 760 | 390 |
| `canon_lint` | 271 | 301 | 290 | 225 | 222 |
| `log_policy` | 114 | 171 | 39 | 106 | 23 |
| `compose_prod` | 166 | 80 | 41 | 103 | 54 |
| `isolamento` | 121 | 40 | 17 | 57 | 24 |
| `lint_refs` | 91 | 46 | 11 | 46 | 11 |
| **Soma** | | **1 572** | **876** | **1 297** | **724** |

**Menos 573 a 696 s por passagem**, quase metade das seis. O que fica é o que
se mede e não se repete: um canário por suite, e um `verificar` por mutante.
Medido com as suites em série, como corriam então. **Com o KAM-305 a soma
deixou de ser o relógio do passo**: as outras correm em paralelo e a
`supply_chain` corre sozinha no fim, pelo que é a descida dela (370 a 456 s
nas duas corridas acima) a que mais encurta o relógio. Esse efeito não está
medido aqui.
**O `canon_lint` não desceu**, e diz-se: a única repetição que os ensaios
podiam tirar era a da árvore real, ~4 s em 225 a 301. Pô-lo abaixo pede uma
memória **dentro do *lint***, que este ticket não toca.

**Nenhum ensaio deixou de morder**, e mediu-se mutando o código que cada
ensaio tocado protege, uma mutação de cada vez, no *runner* (corrida
`47526623788`): **14 de 14** mortas pelos ensaios-alvo — a CLI que deixa de
chamar o canário (`supply_chain`, `compose_prod`), a regra que deixa de ver
(`imagem-sem-digest`, `imagem-por-etiqueta`, `console`, `print`), o `check` que
varre outra raiz ou sai 1, as estatísticas a zero (`por_serie`,
`enderecaveis`, `avisos`, colunas do DDL) e as excepções ignoradas. **E as
nove do `db/mutacoes.py` sobre a suite `isolamento`:** oito apanhadas; a
nona, «um tipo de superfície vazio deixa de ser erro», **sobrevive também com
os ensaios da base** — o `test_um_tipo_vazio_e_erro` fica verde porque outra
guarda levanta primeiro, com `registry` na mensagem. É anterior a este ticket,
e está no relatório dele.

#### A ordem dos ensaios corre ao lado da cobertura Python (KAM-311)

O `ci-4` corria o `ordem-dos-ensaios` **depois** do `coverage-python`, e nada o
obrigava: desde o KAM-173 o `check` corre ele próprio as duas ordens, e não lê
nada do que o `coverage-python` produz. No *gate* de referência do KAM-307
(corrida `47509930120`) eram 467 s em série. É a opção C0 do KAM-307, escolhida
pelo fundador a 2026-12-05.

**A receita.** O `ci-4` deixa de ter os dois alvos como pré-requisitos, porque
o `make` do CI corre sem `-j` e corria-os em série. O `coverage-node` continua
primeiro. Depois a receita lança o `$(MAKE) ordem-dos-ensaios` em segundo
plano, com o registo em `ci/coverage/ordem-dos-ensaios.log`, e o `$(MAKE)
coverage-python` à vista. O `wait` espera pelos dois mesmo quando um falha, o
registo do `ordem-dos-ensaios` é impresso a seguir, inteiro e sem se intercalar,
e um vermelho de qualquer dos dois falha o alvo. O `coverage_gate` só corre com
os dois verdes. O registo apaga-se quando o `ordem-dos-ensaios` passa, e fica no
artefacto `cobertura` quando falha. Nenhuma passagem sai: as mesmas suites sob o
`coverage run --branch`, e as duas ordens sem rastreador no mesmo `check`.

**Vermelho de cada lado, provado com GNU Make 4.4.1** em contentor
`python:3.12-slim`, com o `ci-4` real e os três ramos substituídos por alvos
que dormem 4 s e saem com o código pedido:

| `coverage-python` | `ordem-dos-ensaios` | Código do `make ci-4` | Segundos | `coverage_gate` | Registo da ordem |
|---|---|---|---|---|---|
| verde | verde | 0 | 4 | corre | apagado |
| verde | vermelho | 2, com `FALHA: ordem-dos-ensaios (codigo 2)` | 4 | não corre | fica |
| vermelho | verde | 2, com `[Makefile: coverage-python] Error 1` | 4 | não corre | apagado |
| vermelho | vermelho | 2, com as duas linhas | 4 | não corre | fica |

Os 4 s, em vez de 8, mostram que os dois correm ao mesmo tempo.

**Estado partilhado (critério 4).** As suites `libs/py-core/tests` e
`services/agr/tests` passam a correr ao lado das 37 de `tools/` do lote
paralelo do KAM-305. Procurou-se o que escrevem fora de um temporário próprio:
ficheiros na árvore, portas, `.coverage*` e `ci/`. Cruzou-se isso com o que as
suites de `tools/` leem.

| Quem escreve | O quê | Quem lê ao mesmo tempo | Resultado |
|---|---|---|---|
| `services/agr/tests/test_golden.py`, `test_9` | acrescentava uma linha ao `services/agr/src/kamba_agr/verticais/vendedor/nos.py` **real** e repunha-o no `finally` | o `test_e_reproduzivel` do `tools/reuse_metric`, que mede duas vezes e compara a proveniência, onde vai o `git status --porcelain` da raiz real (`arvore_suja`); e o `test_golden` da outra corrida do agr, cuja impressão do código mudava | **colisão**. Isolada: o ensaio muta agora uma cópia dos ficheiros medidos num temporário, com o `RAIZ` e o `GATES` do `golden` apontados para lá, e prova primeiro que a cópia dá a mesma impressão que a árvore |
| `services/agr/tests/test_minimizacao.py` | `ci/pii/recall.json` e `ci/pii/latencia.json`, em caminho fixo | ninguém: nenhuma suite, alvo ou *workflow* lê o `ci/pii/` | sem colisão de conteúdo: as duas corridas do agr podem escrever o mesmo ficheiro ao mesmo tempo, e o ensaio lê-o logo a seguir. Hoje não se sobrepõem, porque o agr do `coverage-python` só arranca depois das suites de `tools/`, e isso é uma hipótese de tempo. Por isso a escrita é atómica desde o seguimento do KAM-311: um temporário ao lado e `os.replace`, e quem lê vê sempre um ficheiro inteiro |
| `libs/py-core` e `services/agr`, servidores e subprocessos | portas | ninguém: todas pedem a porta 0. Três ensaios fecham a escuta e passam a porta a um filho (`test_offboarding_servico`, `test_storage_s3`, `test_submit_quote_screening`), e é a corrida normal de qualquer porta 0 | sem colisão |
| o `coverage run` da `libs/py-core` e do agr, no fim do `coverage-python` | o `.coverage` da raiz | ninguém: o `ordem-dos-ensaios` não corre `coverage`, e as suites de `tools/` usam o `tools/.coverage.*` do `--parallel-mode` | sem colisão |
| as suites de `tools/` | — | as escritas delas são todas em temporários, medido no KAM-305 | sem colisão |

**O que muda de condição:** a `libs/py-core` e o agr correm agora com o
processador partilhado com o lote paralelo de `tools/`, onde antes corriam
sozinhos. Os ensaios sensíveis ao tempo, a classe do KAM-163, podem mudar de
comportamento. O `TECTO_SEGUNDOS` do `ordem_dos_ensaios` (1 800 s por
passagem) tem dez vezes de folga sobre os ~164 s da passagem mais lenta.

**Um Ctrl-C não deixa órfãos.** Numa shell não interactiva, o `&` ignora o
SIGINT e o SIGQUIT no filho, pelo que a primeira versão, interrompida num
terminal, matava o `coverage-python` e deixava o `ordem-dos-ensaios` a correr
com ppid 1 e a escrever no registo da corrida seguinte. Achado da revisão
adversarial do KAM-311, provado com `set -m` e `kill -INT` ao grupo: o
`SigIgn` dos processos da ordem era `0x…06`. A receita abre agora com um `trap`
que, num INT, TERM ou HUP, manda TERM ao grupo inteiro. Com ele, o mesmo ensaio
não deixa nenhum processo vivo um segundo depois do sinal, e os seis casos de
vermelho e verde dão o mesmo código que antes. A receita inteira fica presa por
igualdade de texto no `test_a_receita_do_ci_4_e_esta`: a primeira versão dos
ensaios só procurava pedaços, e três mutantes que davam o *gate* verde com um
vermelho lá dentro passavam (`estado_ordem=0;` depois do `wait`, `cobertura=0;`
depois do `coverage-python`, `& true & ordem=$$!`). O ensaio exige também uma
só definição do `ci-4` e nenhuma linha de receita depois da linha em branco,
porque o make corre a última receita de um alvo repetido: um `ci-4` redefinido
no fim do ficheiro dava código 0 com a ordem vermelha. Os oito mutantes ficam
vermelhos.

**Fica registado, sem correcção:** com `make -k ci-4`, um `coverage-node`
vermelho deixava correr os outros dois alvos, porque eram pré-requisitos. Agora
estão na receita e não correm. O CI não usa `-k`.

**O ganho, medido no *runner*** (critério 7): a duração do passo `make ci-4`
com o *gate* verde, sobre a `main` que já tinha o KAM-305 e o KAM-306.

| Receita | Corridas | Duração do passo |
|---|---|---|
| Antes, em série (`main`) | `47675303544`, `47679410420`, `47684398493`, `47687703046` | 1 335, 1 749, 1 592 e 2 052 s; mediana 1 671 s |
| Depois, em paralelo | `47693144887` (PR #355, duas tentativas), `47696220636` (`main` em `472011d0`) | 1 689, 1 033 e 1 031 s; mediana 1 033 s |

São **quatro amostras antes e três depois**. Pelas medianas, o passo desce
638 s, mais do que os 467 s que a ordem dos ensaios custava em série. A
diferença a mais é variação entre *runners*, que o KAM-305 já mediu chegar ao
dobro, e não ganho deste ticket: o tecto do ganho continua a ser o tempo do
`ordem-dos-ensaios`. Pelas médias (1 682 s contra 1 251 s), a descida é de
431 s, abaixo do tecto. Nas duas tentativas da `47693144887`, cujo registo se leu, o
`ordem-dos-ensaios` acabou antes do `coverage-python`: o registo dele sai no mesmo segundo do
«testes Python verdes», sem espera.

#### As suites dos guiões da fábrica correm no mesmo passo (KAM-320)

As cinco suites de `.claude/skills/software-factory/scripts/tests/` não corriam
em nenhum *gate*. O fundador decidiu ligá-las ao 4 a 2026-12-07, pela proposta
do KAM-316. O `ci-4` lança o `$(MAKE) suites-da-fabrica` em segundo plano, logo
a seguir ao `ordem-dos-ensaios`, com o registo em
`ci/coverage/suites-da-fabrica.log`. O tratamento é o mesmo: o `wait`, o
registo impresso inteiro, a linha `FALHA: suites-da-fabrica` e o registo
apagado só no verde. O `coverage_gate` só corre com os três ramos verdes.

O custo de 305 a 524 s que o KAM-316 mediu era do Windows. No contentor
`python:3.12` as 107 correm em 2,4 s, pelo que o passo não se alonga. A matriz
de vermelhos dos três ramos está na verificação do KAM-320.

#### Em cinco partes paralelas, juntas no fim (KAM-418)

**Antes:** um *job* só, de **16,9 min** na corrida verde da `main` `50923652340`
(2026-12-21): cobertura Node 75 s, o lote paralelo das suites de `tools/` 296 s
(a `canon_lint`, com a `k3s_staging` a 250 s ao lado), a `supply_chain` sozinha
308 s, e a cobertura do `libs/py-core` e do AGR, em série, 307 s. Com o
*gate* 8 a 22,0 min ao lado, o CI de cada PR levava **22,3 min** até ao
agregador. O fundador aprovou partir os dois *gates* a 2026-12-22, com os mesmos
ensaios e o mesmo critério.

**Depois:** a *matrix* `gate-4-partes` corre cinco `make ci-4-<parte>` em
paralelo, e o `gate-4-unit` junta-as:

| Parte | O que corre |
|---|---|
| `curtas` | a cobertura Node, as suites da fábrica e as suites de `tools/` que não são longas nem sozinhas |
| `longas` | `canon_lint` e `k3s_staging` (`SUITES_LONGAS`), em paralelo |
| `sozinhas` | `supply_chain` (`SUITES_SOZINHAS`), pela contenção do KAM-305 |
| `libs-agr` | a cobertura do `libs/py-core` e do AGR |
| `ordem` | o `ordem-dos-ensaios` (KAM-173), sem `coverage`, como sempre |

- **O limiar vale sobre o total.** Cada parte de `tools/` entrega os seus dados
  de cobertura já combinados (`ci/coverage/dados-tools-<parte>.cov`) e apaga o
  LCOV parcial; o `make ci-4-limiar` combina-os num só `python-tools.lcov` e
  corre o `coverage_gate` contra o mesmo `ci/thresholds.yaml`. Combinar por
  etapas dá o mesmo total, porque o `coverage combine` é uma união.
- **Fail-closed antes do limiar:** toda a suite que a descoberta de `tools/` vê
  tem de vir na lista de uma parte (`ci/coverage/suites-<parte>.txt`), e cada
  LCOV que o `make ci-4` produziria — o do `libs/py-core`, o do AGR e um por
  pacote do `PACOTES_NODE` — tem de estar lá.
- **O contexto exigido não mudou.** O `gate-4-unit` guarda o nome «gate 4 — unit
  e cobertura» do *ruleset*, corre com `always()` e falha se alguma parte não
  terminou em `success`: um contexto exigido *skipped* não trava a fusão no
  GitHub. O agregador espera também pelas partes, e o `esperados` passou a 13.
- **O `make ci-4` local corre tudo, como antes.** As partes usam o mesmo
  `coverage-python`, com o `PARTE_PY` (`tools` ou `libs-agr`) e o
  `SUITES_DE_TOOLS` dados na linha de comando. Preso em
  `tools/lint_arch/tests/test_ci_gates_paralelos.py`.

A medição de cada *job* depois da divisão está no fim desta secção, em
«A medição da divisão (KAM-418)», debaixo do *gate* 8.

#### Os dois lados passam a medir o mesmo universo (KAM-132)

Vale dizê-lo antes da taxonomia, porque durante onze versões deste documento
«cobertura» significou **duas coisas diferentes** em cada metade do
repositório, e era o número agregado que o §4.1 comparava com o limiar:

| | O que entra no denominador | Como |
|---|---|---|
| Python | Todo o `.py` **medido por um alvo**, importado ou não — e desde o KAM-151 há um `--source=` por cada pasta do âmbito (`tools/`, `libs/py-core/src`, `services/agr/src`) | `coverage run --source=<pasta>` percorre o disco |
| Node, até ao KAM-132 | Só o que algum teste **carregou** | o V8 reporta os *scripts* que correram |
| Node, desde o KAM-132 | Todo o código do âmbito que o Node executa (`.ts`, `.mts`, `.cts`, `.tsx`, `.js`, `.mjs`, `.cjs`, `.jsx`), carregado ou não | o `coverage_gate` lê o âmbito do disco e injecta a 0% o que nenhum relatório mediu |

> **O título desta secção diz «o mesmo universo» e não «a mesma régua»**, de
> propósito: a **definição de linha** continua diferente nas duas metades
> (lacuna 23). O que o KAM-132 fechou é o universo medido, que era a assimetria
> com consequência no número — e fechou-o do lado Node. Do lado Python o
> universo não se garante por injecção mas por **cablagem**, um `--source=` por
> pasta do âmbito, e faltava o de `services/agr/src/`: é o que o **KAM-151**
> acrescentou, com o teste que torna a falta vermelha em vez de invisível
> (lacuna 25).

A consequência da linha do meio era precisa e pior do que parece: **um serviço
Node inteiro sem um único teste não fazia o *gate* 4 vermelho.** Mantinha-o
verde, porque não era medido — o limiar de 75% aplicava-se à amostra que o
próprio código escolhia, os ficheiros que alguém se lembrou de importar num
teste.

> **`--test-coverage-include` não resolve isto**, ao contrário do que a
> [§7](#7-lacunas-do-canon-que-este-ticket-encontrou) lacuna 10 supunha quando
> foi escrita. É um **filtro** sobre o que o V8 reportou, e nunca vai ao disco.
> Está medido no Node 24.21.0 — com `--test-coverage-include=src/**` sobre uma
> *suite* que carrega um ficheiro, o relatório fica com esse ficheiro e mais
> nenhum; com `--test-coverage-include=src/storage/motor.ts`, que nenhum teste
> carrega, o relatório fica **vazio** em vez de ganhar `motor.ts` a 0% — e está
> escrito no próprio Node, em `lib/internal/test_runner/coverage.js`: «This
> check filters out files that do not match the include globs».
>
> **E a *flag* de inclusão não se usa, porque faz pior do que nada.** A primeira
> versão do KAM-132 passava-lhe o âmbito, para o LCOV ficar igual ao que o
> *gate* conta. A revisão adversarial mostrou o custo por execução: a inclusão
> **retira do relatório tudo o que não esteja na lista**, e um ficheiro que
> nenhum estrato classifica não está nela — logo deixava de chegar ao *gate* e
> deixava de o falhar. Um `packages/core-ts/fora.ts` carregado por um teste
> falhava o *gate* sem a *flag* e passava com ela. A regra que impede um
> directório novo de deixar de ter cobertura exigida em silêncio tinha ficado
> **inalcançável** do lado Node.
>
> O que o `make coverage-node` passa é **`--test-coverage-exclude`** com os
> ficheiros que os `excluidos` do `ci/thresholds.yaml` já não contam. A lista
> não se escreve no `Makefile`: pede-se ao `coverage_gate`
> (`--exclusoes-node <pacote>`), que a deriva do mesmo ficheiro de limiares que
> depois classifica o que foi medido. Uma segunda lista a divergir dos limiares
> põe ficheiros fora da medição sem ninguém dar por isso, que é exactamente o
> defeito que este *gate* existe para não ter.
>
> São **caminhos exactos, não *globs***. O `ci/thresholds.yaml` lê padrões com
> `fnmatch` e o Node lê-os com o seu próprio *glob*: `*` atravessa barras num e
> não no outro, e um `./` à cabeça faz o padrão do Node não bater em nada
> (medido: `--test-coverage-include=./src/**` dá zero ficheiros). Com caminhos
> exactos não há tradução nenhuma a divergir. E o `coverage_gate` **recusa** um
> caminho com espaço em branco, porque o `Makefile` expande a lista sem aspas e
> um caminho partido em dois deixava de bater, em silêncio.

Quem conta o código sem testes é o `coverage_gate`: lê do disco os ficheiros que
os `padroes` dos estratos classificam e os `excluidos` não retiram, e **injecta
a 0%** os que nenhum relatório mediu, imprimindo-os pelo nome. O denominador de
um ficheiro injectado é o seu número de linhas, que é a régua que o próprio Node
usa — o `LF` do LCOV do Node é o número de linhas do ficheiro, comentários e
linhas vazias incluídas (medido: nos 26 registos de `packages/core-ts/src/` em
medição o `LF` deu exactamente o `wc -l` de cada um). Contam-se os terminadores
de linha do JavaScript (LF, CR, LS e PS) e **não** os do `str.splitlines` do
Python, que divide também em `\x0b`, `\x0c` e `\x85`: um ficheiro de cinco linhas
com um *form feed* dentro de um literal dá `LF:5` no Node e dava 8 pelo
`splitlines`.

A procura começa nas **raízes dos `padroes`** — os primeiros segmentos literais,
hoje `libs/`, `packages/`, `services/` e `tools/` —, e não na raiz do
repositório. Não é arrumação: `*/identity/*` apanha qualquer caminho com esse
segmento, porque o `*` do `fnmatch` atravessa barras, e uma cópia de
`packages/core-ts/src/` dentro de `tmp/` — que o `.gitignore` ignora — levava o
estrato `critico` de 94% para **46%**. Um ficheiro de limiares cujos padrões
comecem todos por `*` não diz por onde procurar, e é **erro de configuração**,
não universo vazio.

Isto tem quatro consequências que ficam ditas em vez de serem descobertas:

- **Os `excluidos` passam a valer duas vezes.** Além de tirarem um ficheiro
  medido da avaliação, tiram-no da injecção e do `--test-coverage-include`. Um
  ponto de entrada (`services/*/src/server.ts`) ou o serviço de identidade
  (`packages/core-ts/src/identity/contactos.ts`, medido contra a base de dados
  no *gate* 8) não passam a denominador por não serem carregados.
- **Acrescentar um padrão a `ci/thresholds.yaml` pode baixar o número**, porque
  traz ficheiros novos para o denominador. Antes só mudava o limiar aplicado.
- **Árvores de trabalho e pastas de ferramenta não contam.** `.claude/worktrees/`
  tem cópias inteiras do repositório; ficam fora por não estarem numa raiz, e
  uma pasta com ponto à cabeça **dentro** de uma raiz fica fora pela regra do
  ponto.
- **Um andaime de ensaio em TypeScript entra no universo se o caminho dele cair
  num padrão de estrato**, e os padrões do `critico` casam em qualquer sítio —
  `tools/` incluído. Medido a 2026-11-05 no KAM-066:
  `tools/isolamento/condutor/rotas.ts`, 1310 linhas de condutor corrido por
  `node <ficheiro> <grupo> <saída>` a partir do Python, foi reclamado pelo
  padrão `*/isolamento/*` e levou o `critico` de **94,23% a 88,07%** sozinho,
  contra 90 de mínimo. A convenção desta casa para esta espécie de ficheiro é
  `<pacote>/tests/`, onde o `**/tests/**` dos `excluidos` já o cobre — o
  precedente é o `packages/core-ts/tests/x11_conduzir.ts`, condutor do X-11
  corrido pelo `make x11`, que diz na própria *docstring* que vive em `tests/`
  **por não ser um teste**. Mover o ficheiro é trabalho normal de um PR;
  acrescentar-lhe uma linha nos `excluidos` é mudar o critério do portão, e
  isso não é de quem escreve o ticket.
- **O universo é o disco, não o índice do git.** Um ficheiro por versionar
  dentro de uma raiz conta; o número local pode portanto divergir do número do
  CI, que mede um *checkout* limpo. É a mesma propriedade do lado Python
  (`coverage run --source=.` também lê o disco) e é o que torna a demonstração
  deste *gate* reproduzível à mão, mas vale saber: **o número do CI é o que
  decide**, como já valia para o *gate* 11 (§8).

**O que custou**, no *run* do CI do PR do KAM-132 — o mesmo conjunto de oito
relatórios LCOV avaliado nas duas réguas, pelo que a única variável é a régua
(detalhe e comandos em [`evidencia/KAM-132.md`](evidencia/KAM-132.md)):

| | `restante` | `critico` |
|---|---|---|
| antes (régua antiga) | 91% — 9652/10526 linhas, 100 ficheiros | 99% — 4802/4810 linhas, 26 ficheiros |
| depois (o *gate*) | 91% — 9652/10526 linhas, 100 ficheiros | 94% — 4802/5055 linhas, 29 ficheiros |

**O `restante` é idêntico nas duas réguas, até à linha.** O que mudou está todo
no `critico`: entraram
`packages/core-ts/src/identity/index.ts`,
`packages/core-ts/src/storage/index.ts` e
`packages/core-ts/src/storage/motor.ts`, 245 linhas a 0%, que nenhum teste
importa. **No `restante` não havia nada invisível** — os seus 16 ficheiros
TypeScript são todos carregados por algum teste —, pelo que os 75% nunca
estiveram em risco e o limiar não foi tocado. O que mexe no denominador do
`restante` é o `coverage_gate` a crescer com baterias próprias, não a injecção.
**O estrato que este ticket aperta é o `critico`**: 94% contra 90% deixa cerca
de 250 linhas de folga, e três dos seus 29 ficheiros estão a 0% por nenhum teste
os importar.

E a propriedade que faltava, por execução: um módulo de **50 declarações em 355
linhas** sem um único teste, posto em `packages/core-ts/src/`, deixava o
`restante` **exactamente igual** (91%, 9418/10291, 99 ficheiros) e passa a
levá-lo a **88%** (9418/10646, 100 ficheiros). Três pontos, e o ficheiro sai
nomeado no relatório do *gate*.

**O que nenhum documento tinha é a taxonomia.** O §4.1 nomeia os estratos — «≥
90% em código de dinheiro, isolamento e validador; ≥ 75% no restante» — e não diz
como classificar um ficheiro num deles. A classificação é por *glob* de caminho,
avaliada **na ordem escrita**: o primeiro padrão que bate decide.

> **O estrato `critico` esteve vazio até ao KAM-004, e hoje só tem código de
> isolamento.** Os dois *helpers* de `tenant_guard` caem nele e estão a 100%.
> Continua a não existir código de dinheiro nem de validador no repositório: os
> padrões desses dois estão escritos para os tickets que os vão criar (KAM-052+
> pagamentos, KAM-007 validador), e o gate começa a morder neles no dia em que o
> primeiro ficheiro bater num padrão. Um limiar de 90% sobre zero ficheiros não
> protege nada — e foi por isso que isto esteve sempre dito, e não implícito.
>
> **Desde o KAM-011 o estrato tem também `*/storage/*`**: a porta de
> armazenamento, em TypeScript e em Python. É a camada «Storage» do isolamento
> (`docs/tecnica/08` §3.1), e entra inteira — a guarda e a assinatura dos
> pedidos —, porque é a assinatura que impede a URL de um objecto de abrir
> outro. Medido no *run* do PR do KAM-011: estrato `critico` a 100% (2879 de
> 2879 linhas, 18 ficheiros — os dois `tenant_guard` e os dois `storage/`).
>
> **Desde o KAM-014 o estrato tem também `*/chr/*`**: o ChannelResolver, que é
> **o sítio onde o `tenant_id` nasce** para o estado do grafo
> (`docs/tecnica/01` §7.2). Um defeito aqui não é um bug: é uma mensagem de um
> cliente entregue ao assistente de outra loja, ou uma conversa em modo `humano`
> interrompida pelo bot. A medição que conta é a de `db/tests_chr/`, **por
> ficheiro**, pela mesma razão do `identity/contactos.ts`: o CHR resolve contra
> uma base com três papéis diferentes, e sem ela só correm as recusas à entrada.
> O `chr/fila.ts` fica de fora (`excluidos`): é casca sobre o BullMQ, e quem o
> exercita é uma fila real.

Trunca-se, não se arredonda: o ticket diz «descer 1 ponto abaixo falha o gate»,
pelo que 89,9% não é 90%.

**O limiar é agregado por estrato, não por ficheiro**, porque é assim que o §4.1
o escreve: «Cobertura de linhas no restante ≥ 75%» é uma percentagem do estrato.
Isto tem uma consequência que vale dizer em vez de descobrir: **um módulo
pequeno sem testes nenhuns não faz o gate vermelho** — faz o número descer, o
que desde o KAM-132 também vale para o TypeScript, mas um estrato grande
absorve um ficheiro pequeno. Está medido, e não inferido — o PR de teste do gate
4 acrescentou primeiro um módulo de 21 linhas sem cobertura, o estrato
`restante` foi de 79,4% para 79,1% (2091/2643 linhas em 42 ficheiros), e o gate
passou. Com 2091 linhas cobertas, descer abaixo de 75% exige mais de 145 linhas
não cobertas de uma vez.

Ficheiro medido que nenhum estrato classifica **falha** o gate, e não é nota: é
a única forma de um directório novo não passar a ter cobertura exigida sem
alguém decidir isso. Um ficheiro do âmbito que nenhum relatório mediu **não**
falha por si: entra a 0% e deixa o limiar decidir — fabricar um achado a partir
de uma medição que o gate inventou seria o gate a avaliar-se a si mesmo.

> Um piso por ficheiro apanharia o módulo de 21 linhas, e o §4.1 não o pede.
> Acrescentá-lo aqui seria inventar requisito; fica registado na §7 como lacuna
> do canon, para quem decidir o limiar decidir também a sua granularidade. O
> KAM-132 não o acrescentou por essa razão, e não por ser difícil.

### Gate 9 — segredos

**Duas passagens, e nenhuma substitui a outra** (KAM-131):

| Passagem | Alcance | Comando |
|---|---|---|
| `tree` | a árvore seguida pelo git, **agora** | `scan_secrets … tree` |
| `history` | os *blobs* que o intervalo do PR acrescenta à história | `scan_secrets … history --base <ref> --head <ref>` |

Varre por **forma** e não por conteúdo: chaves com prefixo conhecido, blocos de
chave privada, credenciais em URL, e atribuições a nomes que significam segredo
com entropia suficiente. O *scanner* é o mesmo nas duas passagens; o que muda é
o conjunto de objectos que lê.

#### A segunda passagem: os *blobs* novos do PR

Até ao KAM-131 o *gate* via só a árvore final. Um segredo posto no *commit* A e
retirado no *commit* B passava — a árvore já não o tinha — e entrava no `main`
com o *merge*, porque o `main` recebe os dois *commits*. Era a lacuna 9 do
[§7](#7-lacunas-do-canon-que-este-ticket-encontrou) e o achado M8 da
[`ANALISE-02`](analises/ANALISE-02-KAM-002-pipeline-ci.md), **e era exactamente
o cenário com que esta secção justifica o *pre-commit***.

O conjunto de *blobs* sai de **duas travessias**:

- `git rev-list --objects <base>..<head>` — todo o objecto **alcançável** da
  cabeça e não da base. Dá o conjunto, mas **um** caminho por objecto: o `git`
  imprime cada objecto uma vez, com o nome em que a travessia o encontrou.
- `git log --raw -c` sobre o mesmo intervalo — dá **todos** os caminhos e o
  *commit* em que cada *blob* entrou, que é o que a correcção precisa de saber.
  `-c` e não `-m`: com `-m`, numa cabeça que é o *merge commit* de teste do PR, o
  *diff* contra cada pai arrastaria tudo o que o `main` ganhou desde a bifurcação
  — o `main` inteiro. Com `-c`, um *merge* leva só os caminhos que diferem de
  **todos** os pais: nada num *merge* limpo, e o que ele introduza por si quando
  o houver.

> **O `-c` custou duas evasões para aparecer.** A primeira versão corria
> `git log --raw` sem nenhum dos dois, e nessa forma o `git` não imprime sequer o
> cabeçalho de um *merge*. A revisão adversarial construiu, e correu, duas
> maneiras de pôr um segredo num *commit* do PR e o *gate* ficar verde: (a) um
> *evil merge* que acrescenta o **mesmo** *blob* na pasta do canário e fora dela
> — o `rev-list` nomeava só o caminho do canário, a área permitia-o, e o
> resultado dependia da ordem alfabética da travessia; (b) um *blob* que já
> estava na base e que um *evil merge* repõe fora da área — o `rev-list` exclui-o
> por ser alcançável da base, e o `log` sem `-c` não o via. Ambas fecham com o
> `-c`, e cada uma tem o seu teste. Está em
> [`ANALISE-14`](analises/ANALISE-14-KAM-131-gate-9-na-historia.md) A1 e A2.

A **deduplicação é por SHA de objecto** no que custa (ler o *blob* e casar os
padrões), e nunca na aplicação das áreas permitidas: as áreas de
[`ci/secrets-allow.yaml`](../ci/secrets-allow.yaml) aplicam-se a **todos** os
caminhos em que o *blob* entrou, com o caminho que tinha nesse *commit*. Um
segredo movido para fora da pasta do canário num *commit* intermédio é achado —
deduplicar e aplicar a área de um só caminho daria verde pelo caminho mais
conveniente.

**O que o *gate* faz quando não há intervalo está escrito, por accionamento,** e
não deixado ao caso (`tools/scan_secrets/historia.py`, `SEM_INTERVALO`):

| Accionamento | Sem SHA de base |
|---|---|
| `pull_request`, `pull_request_target`, `merge_group` | **gate vermelho** — é o accionamento que decide um *merge*, e um *gate* que não sabe o que varrer não dá passagem. Cada um destes traz a base na sua própria chave do evento, e as três estão na cadeia do `GATE9_BASE`: um accionamento *fail-closed* cuja chave não vá no *job* ficaria vermelho em **todas** as execuções no dia em que se ligar (`ANALISE-14` A10) |
| `push` com `before` a zeros (ramo novo) | modo `so-arvore`, **declarado**: não existe estado anterior, e o `main` só recebe *commits* por PRs que foram varridos |
| `workflow_dispatch`, `schedule` | modo `so-arvore`, **declarado**: o accionamento não traz intervalo |
| execução local (`make ci-9` sem as variáveis) | modo `so-arvore`, **declarado** |

No modo `so-arvore` o comando imprime `passagem da historia NAO CORRIDA` com a
razão, e um `::warning::` para que a linha chegue ao resumo do *job* — **não** dá
a passagem por satisfeita. E um intervalo que existe mas não se resolve é sempre
vermelho: base ou cabeça que o `rev-parse` não acha, um clone **raso** (com o
`fetch-depth: 0` nomeado na mensagem de erro), ou um *blob* que está no intervalo
e que o `git cat-file` não devolve.

**Num accionamento que decide um *merge*, um intervalo de zero *commits* é
erro.** A cabeça de um `pull_request` é o *merge commit* de teste, que é novo por
construção: zero *commits* ali significa que a base e a cabeça vieram trocadas,
ou iguais. Foi assim que a revisão adversarial pôs o *gate* a não varrer nada e a
dizer-se limpo, trocando duas linhas do YAML sem nenhuma asserção falhar
([`ANALISE-14`](analises/ANALISE-14-KAM-131-gate-9-na-historia.md) A3) — e é por
isso que as asserções de `test_ci_gate9.py` passaram a prender a **linha
inteira**, e não a expressão solta.

**O relatório diz o que não varreu.** Conta os *blobs* que leu e descodificou,
os *bytes* desses, e à parte os que saltou por extensão de binário e os que não
são texto UTF-8 — com as palavras `NAO varrido(s)`. A primeira versão somava os
*bytes* antes de descodificar e contava os *blobs* que *pretendia* ler: dizia «1
*blob* novo, 73 *bytes* lidos, limpo» sobre um ficheiro que não tinha varrido
(`ANALISE-14` A4). **A lista de extensões de binário fica como está** — alterar o
*scanner* por forma está fora do âmbito do KAM-131 —, e com ela fica o limite:
quem comete escolhe a extensão, e na história o ficheiro não precisa de
sobreviver ao *commit* seguinte (`ANALISE-14` A5).

O *job* passa os três valores em bruto (`github.event_name`,
`github.event.pull_request.base.sha || github.event.before`, `github.sha`) e
**não decide nada**: a decisão é uma função pura com testes. Isto é deliberado —
**não há *lint* de *workflows*** (§7, lacuna 15), pelo que uma condição escrita
em YAML não seria verificável por teste nenhum. As três linhas e o
`fetch-depth: 0` são confrontados por
`tools/lint_arch/tests/test_ci_gate9.py`, e são isso que torna uma mutação ao
YAML detectável.

> **O erro conhecido, e a sua direcção.** `github.event.pull_request.base.sha` é
> a ponta de `main` no momento do evento. Se `main` andou desde então, o
> *merge ref* que o *checkout* traz tem outro primeiro pai e o intervalo inclui
> *commits* de `main` — o *gate* varre a mais, não a menos. Um segredo já em
> `main` faria um PR inocente ficar vermelho, o que é um falso alarme mas **não**
> uma passagem indevida. Preferiu-se isso a adivinhar a base: o critério de
> aceitação 4 pede que o `base` chegue ao *gate* sem o *workflow* o adivinhar.

**O mesmo scanner corre como *hook* de pre-commit**, sobre o que está em *stage*,
e o KAM-131 **não lhe mudou o âmbito**. O ticket exige-o, e não é conveniência: um
segredo que passa o pre-commit e chega ao servidor deixa de se remover apagando
uma linha — fica na história, e a correcção passa a ser reescrever a história
**e** rodar a chave. O *hook* é local, contorna-se e pode nem estar instalado; a
segunda passagem do *gate* é a rede que apanha isso.

Áreas permitidas em [`ci/secrets-allow.yaml`](../ci/secrets-allow.yaml), por
**classe** e não por interruptor. Nem as *fixtures* são passe livre: a única área
onde um valor de forma real é permitido é a pasta do canário, que existe para
provar que o scanner funciona.

**Um digest nunca é achado.** É público por desenho — serve para verificar, não
para autenticar — e reportá-los dava 11 falsos positivos só com o SHA fictício
dos testes do KAM-001. O reconhecimento serve para **suprimir**: evita que um
`sha256:` seja lido como atribuição.

A amostra no relatório nunca revela o valor: os **quatro primeiros**
caracteres, os **dois últimos** e o comprimento. (O KAM-002 escreveu aqui
«quatro caracteres e o comprimento», e `_ofuscar` sempre mostrou seis — a
descrição estava errada, não o código. `ANALISE-14` A15.) Um relatório de
segredos que imprime o segredo copia-o para os *logs* do CI, que é exactamente
onde ele não pode estar.

> **O canário prova-se no *gate*, e não só num teste unitário.** A pasta do
> canário é a única área onde um valor com forma real é permitido, pelo que a
> varredura da árvore passa por lá sem o apanhar — e é isso que se quer. Mas
> assim a única prova de que o *scanner* detecta alguma coisa vinha de um
> `unittest`, que durante sete PRs não era corrido por nada que pudesse falhar
> (§3, *gate* 4). O `make ci-9` passou a copiar o canário para fora da área e a
> exigir nove achados ou mais; hoje dá 17. É uma leitura do CA — que pede que um
> canário numa *fixture* **falhe** o PR — e não a sua letra: a área permitida
> existe, e a prova de que o *gate* morde está agora no *gate*.

#### A *push protection* do GitHub, e porque é que ela não é um defeito

Num repositório público há **dois** detectores de segredos a olhar para o
canário: o do *gate* 9 e o do próprio GitHub. O segundo recusa o `push` com
`GH013 — Repository rule violations`, e o desbloqueio é manual, por segredo,
feito por uma pessoa na interface. Foi assim que a cópia pública ficou criada.

**O problema nunca foi o `push` que já passou: era o próximo.** Cada padrão novo
que o *scanner* aprender traz um valor novo ao canário, e volta a parar o `push`
de quem o acrescentar — com uma mensagem que não explica que é esperado.

Desde o **KAM-157** existe um [`.github/secret_scanning.yml`](../.github/secret_scanning.yml)
com um `paths-ignore` de **uma** entrada: a pasta do canário. Decisão do
fundador, 2026-10-18.

Três coisas que isto **não** é, e que importa dizer:

- **Não é uma área cega nova.** O `ci/secrets-allow.yaml` já declarava essa
  pasta como a única onde um valor com forma de segredo é permitido, com razão
  escrita e verificada por máquina. A via alinha o *scanner* do GitHub com uma
  excepção que já existia.
- **Não torna o canário invisível ao *gate* 9.** São dois *scanners*, e o nosso
  continua a varrer a pasta — e o `make ci-9` copia-a para fora da área
  permitida e exige nove achados ou mais; hoje dá 17.
- **Não pode crescer em silêncio.** O
  `tools/scan_secrets/tests/test_push_protection.py` fica vermelho se o
  `paths-ignore` deixar de coincidir **exactamente** com a área declarada, se
  ganhar um caminho a mais, ou se o nosso *scanner* alguma vez passar a ler
  aquele ficheiro. Uma área cega que ninguém declarou é o único modo de falha
  sério desta via.

**No fim, os procedimentos de troca** (KAM-577): `secrets_inventory procedimentos` falha se
um segredo do [`ops/secrets-inventory.yaml`](../ops/secrets-inventory.yaml) não apontar para
a secção do `RB-K07` que diz como se troca. Lê nomes, nunca valores. Só vê o que está no
inventário: um segredo que ninguém lá pôs não é achado aqui.

### Gate 11 — SCA, licenças, vulnerabilidades e SBOM

Gera SBOM CycloneDX 1.6 por alvo e confronta as licenças dos componentes
instalados com [`ci/licenses.yaml`](../ci/licenses.yaml). A lista de bloqueio não
se reimplementa: chama `lint_arch deps`, do KAM-001.

Lê **do disco**, não da rede: os metadados estão nos pacotes que o
`make bootstrap` instalou. Consequência a assumir: sem `bootstrap` não há
componentes para varrer, e o `Makefile` encadeia os dois.

Avaliam-se **expressões** SPDX, não cadeias. `MIT AND BUSL-1.1` (Meilisearch, E4
§2.13) falha, porque num `AND` a pior manda; `MIT OR Apache-2.0` passa, porque
num `OR` escolhemos uma permitida. Quatro veredictos, não dois:

| Veredicto | O que fazer |
|---|---|
| permitida | nada |
| negada | tirar a dependência, ou *waiver* com ADR |
| **pendente de decisão** | fechar a decisão aberta que a trava (`D#`) |
| desconhecida | descobrir a licença e registar; nunca deixar passar |

O estado `pendente_de_decisao` é exigido por `specs/EPIC-07` para Redis/Valkey: o
Valkey é `BSD-3-Clause`, que está na *allowlist*, e aprová-lo por via da licença
fecharia a **D12** pela porta de trás — a escolha entre Redis e Valkey *é* a
decisão.

#### A *allowlist* proposta pelo ticket dava três falsos vermelhos

A proposta (`MIT, Apache-2.0, BSD, ISC, PostgreSQL, MPL-2.0`) está marcada como
*proposta*. Aplicada à letra, contra as dependências que o repositório tem:

| Problema | Evidência |
|---|---|
| `BSD` não é identificador SPDX | está instalado `BSD-3-Clause` |
| `PSF-2.0` fora da lista | `typing-extensions@4.16.0`, fixado nos **dois** `.in` |
| `UNLICENSED` fora da lista | os sete `package.json` do monorepo que o declaram (os outros dois `proprios` são pacotes Python sem campo de licença) |
| `Python-2.0` fora da lista | `argparse@2.0.1`, via `js-yaml` → `cosmiconfig` → `@commitlint/load` |

Corrigido: identificadores SPDX exactos, `PSF-2.0` e `Python-2.0` acrescentados
com razão, e os pacotes do *workspace* resolvidos por **identidade** — pôr
`UNLICENSED` nas permitidas deixaria passar qualquer dependência de terceiros que
a declarasse.

#### SBOM por serviço, e não nove cópias

O `pnpm` tem uma loja única e o `venv` é um só, pelo que «o que está instalado» é
sempre o *workspace* inteiro. A primeira versão dava nove ficheiros com os mesmos
92 componentes — o que satisfaz a letra de «SBOM por serviço» e não a pergunta a
que um SBOM existe para responder.

O fecho real vem do `pnpm-lock.yaml`, por travessia a partir das dependências
directas de cada importador.

É determinista — sem *timestamp*, chaves ordenadas. Um SBOM que muda a cada
execução deixa de se poder comparar, e comparar é metade da utilidade de o ter.

##### A travessia atravessa um `link:` (KAM-133)

Uma dependência de outro pacote do próprio *workspace* resolve-se no *lockfile*
como `link:../../packages/core-ts` — um caminho relativo ao importador, e não uma
versão publicada. A primeira versão da travessia descartava essas linhas, e com
isso o `services/gwy` levava três componentes e não mostrava nem o
`@kamba/core-ts` que carrega nem o `bullmq` que o `core-ts` lhe traz. **O custo
não era o de hoje, era o do dia seguinte:** no dia em que um pacote nosso tome
uma dependência de terceiros, ela não apareceria no SBOM de nenhum dos serviços
que o carregam, e a pergunta «o que é que este serviço tem dentro» passava a ter
resposta errada sem ninguém dar por isso.

O caminho mapeia-se de volta à chave do importador (`services/gwy` +
`../../packages/core-ts` → `packages/core-ts`) e a travessia continua dali,
transitivamente, com visitado-é-visitado: dois pacotes nossos podem declarar-se
um ao outro, e uma travessia ingénua não terminaria.

**Atravessar não é copiar.** Ao entrar num pacote do *workspace* seguem-se só os
grupos que um consumidor herda — `dependencies` e `optionalDependencies` — e não
as `devDependencies`, que são as ferramentas com que esse pacote se constrói e
não fazem parte do que o serviço carrega. As `devDependencies` do **próprio**
alvo continuam a contar: sem isso a raiz, que só tem `devDependencies`, ficava
com zero componentes.

**E excluir um grupo um nível acima não chega, porque ele volta a entrar um
nível abaixo.** Um *peer* opcional já resolvido escreve-se, na secção
`snapshots:`, debaixo de `optionalDependencies:` — indistinguível a olho de uma
`optionalDependencies` verdadeira. O `bullmq@6.3.11` declara o `pg` em
`peerDependencies` com `peerDependenciesMeta.pg.optional: true`, e o `pg` só
está resolvido porque o `@kamba/core-ts` o declara nas suas `devDependencies`.
Seguir essa aresta punha o `pg` e mais treze no `services/gwy`, no `com` e no
`onboarding-web`, que não o têm — **14 de 41 componentes, por um caminho que a
exclusão de um nível acima tinha acabado de fechar.** A primeira versão do
KAM-133 publicou-os, e a revisão adversarial independente mediu-os.

Por isso lê-se também a secção `packages:`, de onde saem os *peers* opcionais de
cada pacote, e **não se segue uma aresta de `optionalDependencies:` cujo nome
seja um *peer* opcional do pacote.** Não se perde nada: um *peer* só está
resolvido porque alguém na árvore o fornece, e esse alguém declara-o. O
`ioredis` é *peer* opcional do `bullmq` exactamente pela mesma via e **continua**
no fecho dos três serviços, porque o `core-ts` o declara em `dependencies`; e as
`optionalDependencies` verdadeiras continuam a seguir-se — são elas que põem os
seis `@msgpackr-extract/*` no fecho.

**O oráculo desta regra não é um raciocínio nosso: é o próprio `pnpm`.** A
travessia é confrontada, importador a importador, com
`pnpm --filter <alvo> list --prod --depth Infinity --json`, e o oráculo medido
está guardado em `tools/sbom/tests/oraculo_pnpm.json` com o `sha256` do
*lockfile* do dia — se o *lockfile* mudar e o oráculo não, o teste diz que está
velho em vez de abençoar o erro. Era a verificação que faltava: a primeira
versão foi validada só com *fixtures* escritas por quem escreveu o código, e
elas passaram todas enquanto o documento publicava 14 componentes a mais.

**O pacote do *workspace* entra como componente, com `dependsOn` — não se
promovem só os seus terceiros.** É decisão de desenho do documento, e a razão é
que a outra forma responde pior à pergunta a que o SBOM existe para responder:
promover o `bullmq` para dentro do `gwy` e deixar o `@kamba/core-ts` de fora diz
*que* o `bullmq` lá está e não *porque* — e é «porquê» que alguém pergunta no dia
em que o `bullmq` aparecer num boletim de segurança. Os SBOM passam a ter o campo
`dependencies` do CycloneDX, ordenado nas duas dimensões como o resto do
ficheiro. **Um componente sem entrada nesse campo é um componente cujo grafo o
gerador não conhece; uma entrada com `dependsOn` vazio é um componente que não
depende de nada** — e a distinção importa, porque do lado Python há *pins* e não
um grafo resolvido, pelo que os terceiros `pypi` ficam de fora do campo em vez de
entrarem a mentir que não dependem de nada.

Há um **terceiro** estado, e é o que mente: a **entrada parcial**. O `kamba-agr`
saía com `dependsOn: [kamba-core]` quando o `pyproject.toml` declara três, e o
`starlette` e o `uvicorn` estavam no mesmo documento, com versão — com entrada,
quem lê conclui que o grafo é conhecido. Uma aresta que o manifesto declara e
cuja outra ponta está no documento **entra sempre**; omitir o nó é não afirmar o
que não se sabe, apagar a aresta é afirmar o que é falso.

**O lado Python tem a mesma ligação, e tinha o mesmo defeito.** Não por
instalação editável — o `make bootstrap` instala os três `requirements/*.txt` com
`--require-hashes --no-deps` e **não** instala `kamba-core` nem `kamba-agr` em
modo nenhum —, mas por declaração: o `services/agr/pyproject.toml` nomeia
`kamba-core` em `[project].dependencies`, e o `kamba-core` não aparecia no SBOM
do `services/agr`. Mesma travessia, mesmo gerador, mesmo ticket. Só se resolvem
nomes de pacotes **nossos**; a atribuição de terceiros do lado Python continua a
vir dos *pins* de `requirements/*.in`, que é o único sítio onde há versões.

Contagem de componentes por alvo, antes e depois, medida com
`python -m sbom --root .. check` sobre um `pnpm install --frozen-lockfile` limpo
(110 pacotes npm) e os três *locks* de Python instalados:

| Alvo | Antes | Depois |
|---|---|---|
| `kamba` (conjunto) | 142 | 142 |
| `services/gwy` | 3 | 25 |
| `services/com` | 3 | 25 |
| `services/onboarding-web` | 3 | 25 |
| `services/worker-canal` | 20 | 42 |
| `services/agr` | 8 | 9 |
| `packages/core-ts` | 38 | 39 |
| `packages/contracts` | 1 | 1 |
| `libs/py-core` | 1 | 1 |

O conjunto **não muda**, que é o que se esperava: o fecho completo já estava
certo, e é sobre ele que correm licenças e vulnerabilidades. E cada serviço
continua a ser um serviço: 25 não é 142.

> O número de um serviço é menor do que o seu fecho porque o SBOM cruza o fecho
> com o que está **no disco**: os seis `@msgpackr-extract/*` são binários por
> plataforma e só um se instala. Em fecho, cada um dos três serviços leva 27
> terceiros e três pacotes nossos.

#### Fronteira com o KAM-067

O ticket manda não duplicar. A divisão, dimensão por dimensão:

| Dimensão | Gate 11 (KAM-002) | KAM-067 |
|---|---|---|
| Unidade | por **serviço** (código-fonte, lockfiles) | por **imagem** (camadas) |
| Momento | cada **PR** | *build* da imagem e **release** |
| Artefacto | artefacto do CI, 90 dias | guardado com o *release*, no manifesto da tag |
| Gate que falha | 11 | 14 (imagem) e 18 (*release* sem SBOM) |
| Digests, cosign, quarentena, egress | **fora** | **todo** |

O gerador é o mesmo, e é por isso que vive em `tools/sbom/` e não em
`ci/supply-chain/`.

#### O que o KAM-067 acrescentou a este gate

A tabela acima foi escrita antes do KAM-067 e continua certa quanto à
**fronteira**; o que mudou é que a parte do KAM-067 que se verifica **no
repositório** passou a correr aqui, em cada PR. `make ci-11` chama, no fim,
`make supply-chain`:

| Passo | O que faz |
|---|---|
| `supply_chain check` | imagens por *digest* e no inventário; nenhuma instalação em *runtime*, e as de *build* só do *lockfile*; serviços de compose só de leitura; lista de saídas por serviço; registo de licenças por versão coerente com a política e com a lista de bloqueio; quarentena do Renovate; workflows sem chaves estáticas |
| `supply_chain canario` | copia o repositório, aplica 59 defeitos um de cada vez, e exige que cada um dê vermelho **pela regra esperada** |
| `supply_chain registo` | pergunta ao registo se cada imagem do inventário existe, com um `HEAD` por imagem. Um 404 é endereço errado; sem resposta depois de três tentativas, diz que a falha é do fornecedor, e falha na mesma (KAM-531) |

Não é um gate novo, de propósito: os gates 14 (publicação da imagem) e 18
(*release*) são do KAM-078, que é quem constrói e publica imagens. Isto é a
verificação estática, anterior a existir imagem — a mesma relação que o
varrimento da OSV tem com o gate 14, mais abaixo. O nome do *job* e
`esperados=9` no resumo não mudaram.

Uma condição do próprio `tools/sbom` também mudou: **uma licença proibida só se
dispensa com *waiver* que cite um ADR que exista**. Uma `aprovacao:<quem>@<data>` continua a
servir para uma licença por determinar, e deixou de servir para uma AGPL ou uma
BUSL (`tools/sbom/tests/test_excepcao_em_adr.py`).

O que fica por fazer — `cosign verify` real, SBOM por imagem, *flags*
*Enterprise* — e porquê, está em [`supply-chain.md`](supply-chain.md) §9. As
regras, o inventário de imagens e o guia de excepções estão no mesmo documento.

---

> **O *job* no GitHub continua a chamar-se `gate 11 — SCA, licencas e SBOM`**,
> sem a palavra «vulnerabilidades». O nome do *job* é o **contexto do *required
> check***: está no *ruleset* e nos *runs* dos seis PRs de teste que são a
> evidência da §8. Renomeá-lo invalidaria os dois ao mesmo tempo, por uma
> palavra. A tabela da §2 e esta secção dizem o que o *gate* faz; o nome do *job*
> fica estável de propósito.

#### Vulnerabilidades (OSV)

O critério de aceitação diz que o *gate* 11 «falha com vulnerabilidade crítica
**sem excepção registada**». Essa metade do *gate* não existia na primeira
versão deste ticket — e, pior do que faltar, não estava declarada em sítio
nenhum, enquanto o `ci/waivers.yaml` dizia ao leitor que `alvo` podia ser «uma
CVE». Foi a revisão adversarial que o encontrou ([`ANALISE-02`](analises/ANALISE-02-KAM-002-pipeline-ci.md) B2).

Consulta-se a **OSV** (<https://osv.dev>) por `purl`, e não `pnpm audit` ou
`pip-audit`, por três razões: é uma fonte para os dois ecossistemas, consultada
pelo identificador que o SBOM já produz, sem tradução nossa pelo meio; não
precisa de gestor de pacotes nem de credenciais, o que encaixa no «sem chaves
estáticas» do CA; e devolve o intervalo afectado por versão, pelo que a decisão
é sobre a versão que está no *lockfile*.

Só `CRITICAL` bloqueia — é o que o critério nomeia. As outras entram no
relatório como aviso, sem parar o trabalho de ninguém. Uma severidade ausente
**não** bloqueia: bloquear por falta de metadados transformaria cada aviso
incompleto num PR parado.

> **Fail-closed inclui a rede.** Se a OSV não responder, o *gate* falha. Um
> *gate* de segurança que passa quando não consegue verificar é um *gate* que
> mente. Para trabalho local sem rede existe `KAMBA_SEM_REDE=1`, que **salta** o
> varrimento dizendo-o em voz alta — e uma execução feita com ela **não**
> satisfaz o *gate* 11. O CI nunca a define.

Verificado a correr, e não por inspecção: `lodash@4.17.11` e `django@3.0.0`
devolvem 48 vulnerabilidades, 5 delas `CRITICAL`, entre as quais a
`GHSA-jf85-cpcp-j695`. Sobre os 76 componentes instalados deste repositório:
zero.

Para dispensar uma: entrada em [`ci/waivers.yaml`](../ci/waivers.yaml) com
`gate: 11` e `alvo` igual ao `purl` do pacote ou ao identificador da
vulnerabilidade. Um *waiver* sem `alvo` não dispensa nada.

**Isto não duplica o *gate* 14.** O `specs/EPIC-08` atribui ao *gate* 14
(KAM-067) «vulnerabilidade crítica sem excepção registada também falha», e é
verdade — mas por **imagem** e no **release**, sobre o que a imagem contém
depois de construída. O *gate* 11 corre por **PR**, sobre as dependências
declaradas nos *lockfiles*, antes de existir imagem nenhuma. São dois momentos e
dois objectos; apanhar no primeiro é mais barato, e não dispensa o segundo.

---

### Gate 6 — isolamento de tenant

Entrou com o KAM-004, que ligou a *row-level security*. É a **camada SQL** do
isolamento — X-03, X-04 e X-05 da matriz do `docs/tecnica/08` §3.7; as rotas, as
tools, o storage e a injecção de *prompt* (X-01, X-02, X-06 a X-10) são do
KAM-066 e não estão aqui. O desenho, a política e os papéis estão em
[`isolamento.md`](isolamento.md); esta secção é só sobre o *gate*.

Usa o mesmo PostgreSQL descartável do gate 8, pelo mesmo orquestrador
(`db/gate_bd.py --suite tests_isolamento`), e pela mesma razão: a *suite* semeia
dois tenants e ataca um com o contexto do outro, e isso não se faz contra uma
base que mais alguém use.

Três coisas tornam este *gate* difícil de satisfazer pela razão errada:

- **É parametrizado sobre o catálogo.** A *suite* pergunta à base que tabelas
  têm coluna `tenant_id`, em qualquer schema aplicacional. Uma tabela nova entra
  sozinha em todos os testes; sem receita de sementes, o *gate* falha.
- **Cada caso afirma primeiro a metade positiva.** «A não vê B» prova-se
  trivialmente com uma base vazia. Cada teste exige antes que A veja as suas.
- **A recusa é conferida pelo texto, não só pelo código.** `42501` é o SQLSTATE
  de uma linha recusada pela política **e** de um privilégio em falta. Um teste
  que aceitasse qualquer `42501` passava se alguém tirasse o `INSERT` a
  `kamba_app` — pela razão errada.

As excepções vivem em [`ci/rls_exceptions.yaml`](../ci/rls_exceptions.yaml) e em
[`ci/secdef_allowlist.yaml`](../ci/secdef_allowlist.yaml), os dois vazios. Ao
contrário de um *waiver*, **exigem um ADR** e não uma aprovação datada: uma
tabela com `tenant_id` sem RLS é uma decisão de arquitectura, não uma dispensa
com prazo. E uma excepção morta — para uma tabela que já tem RLS, ou que já não
existe — falha o *gate*.

**O estrato `critico` deixou de estar vazio.** Desde o KAM-002 que o limiar de
90% não tinha código sobre que morder (§3, *gate* 4). Os dois *helpers* de
`tenant_guard` — Python e TypeScript — caem nele, e estão a 100% (240 de 240
linhas no *run* do PR do KAM-004).

#### X-11 — *logs* sem identificadores (KAM-068)

O primeiro passo do `make ci-6` é `make x11`, que não precisa de base de dados.
Está neste *gate* porque é aqui que `docs/tecnica/08` o põe: a §14 mede «leituras
cruzadas» pela «suite X-01..X-11 em cada PR», e a §7.3 chama X-11 ao varrimento
dos *logs*. (A §3.7, que define os outros, não o define — `seguranca/lacunas.md`,
L-23.)

Mil chamadas com telefones, NIF, e-mails, texto, tokens, IBAN e referências
passam pelo *logger* em Python e em TypeScript. O alvo exige três coisas, por
esta ordem: que **os padrões vejam os identificadores na entrada** (controlo
positivo — sem ele o zero não dizia nada); que **a saída das duas linguagens
seja igual byte a byte**, e os contadores de rejeição também; e que o
varrimento dê **zero achados** em exactamente 1 030 linhas por linguagem (as
1 000 de canários e 30 de forma, que exercitam as regras que os canários não
tocam).

Três coisas a saber antes de mexer nele:

- **o varrimento conhece a forma da linha.** Um `tenant_id` é um UUID, e cerca
  de 0,6% dos UUID aleatórios têm a forma de um telemóvel angolano lá dentro;
  os campos de forma fechada são conferidos pela forma e não varridos;
- **o padrão do NIF é um parâmetro** (`make x11 X11_NIF='<regex>'`). Nenhum
  documento o define, e sem ele a saída diz que o NIF não é medido por padrão
  próprio;
- **não varre a suite cruzada ponta a ponta.** Desde o KAM-066 ela existe (ver
  logo abaixo) e tem oráculo próprio, com as cinco origens do critério 9 —
  corpo, cabeçalhos, erros, *logs* e *spans*. **Cada caso varre as que declara,
  e o corredor verifica-lhes só a forma**: os *logs* são varridos a sério em
  dois dos dezasseis casos (os do AGR) e nenhum caso alimenta *spans*, porque
  nada neste repositório emite *traces*. O X-11 continua a
  ser o varrimento do *logger* em si, com as suas 1 030 *fixtures*; são duas
  medições diferentes e nenhuma substitui a outra.

O desenho, os padrões e os limites estão em [`logs.md`](logs.md) §4.2 e §7.

#### A enumeração das superfícies e a cobertura de casos (KAM-066)

O segundo passo do `make ci-6` é `make isolamento-a-seco`, e também não precisa
de base de dados. **É o passo que torna este *gate* um portão e não uma
suite**, e o critério 2 do bloco diz porquê em cinco palavras: «não existe "sem
teste" silencioso».

Quatro verificações, por ordem de custo, e a primeira que falhar para:

| Passo | O que faz |
|---|---|
| enumeração | descobre, **na fonte**, as quatro superfícies que o bloco nomeia: rotas (`app.get/post` do Hono e `Route(...)` do Starlette), *tools* do REG (a lista `tools:` de cada `registry/*.yaml`), filas BullMQ (`new Queue`/`new Worker`) e consumidores EVT (um por `{tipo, versão}` de cada vertical) |
| cobertura | todo o item enumerado tem caso registado ou dispensa escrita; nenhum caso e nenhuma dispensa está morta |
| *lint* | nenhum `SET app.tenant_id` sobrevive à transacção — incluindo o `is_local` que vem por parâmetro, que é a regra que apanha o único sítio real deste conjunto |
| casos | os que não precisam de nada: os dois contratos de fila |

Lê ficheiros e **só** usa a biblioteca padrão, pela razão do `lint_arch`: um
verificador que precisasse de instalação chegava sempre tarde.

**A enumeração falha fechada.** O que ela não consegue resolver estaticamente —
o nome de uma fila calculado em execução — entra como item *indeciso*, com o
sítio por identificador em vez do nome, e exige caso como qualquer outro. E um
tipo de superfície que fique a zero é **erro** e não resultado, pelo padrão do
`canon_lint/superficies.py`: zero itens diz-se em vez de passar por conforme.

As dispensas vivem em [`../ci/isolamento-dispensas.yaml`](../ci/isolamento-dispensas.yaml)
e o ficheiro **nasceu vazio** — hoje nenhuma superfície está dispensada. Três
trincos impedem a válvula de virar porta: o credor tem de ser um `KAM-NNN` que
existe no §4 do backlog, a razão tem de ter 60 caracteres, e uma dispensa morta
falha o *gate*.

A lacuna **X-07** fica registada: a lista de `docs/tecnica/08` §3.7 salta do
X-06 para o X-08, e o `registar_caso` recusa um caso nessa bateria para que o
identificador não seja reutilizado.

#### Os casos cruzados contra a base (KAM-066)

O terceiro passo é a *suite* `db/tests_isolamento`, que já existia, com
`test_casos_cruzados.py` a correr os casos do *harness*. É a única *suite*
deste repositório onde há, ao mesmo tempo, PostgreSQL, o pacote do AGR
importável e `node` — e é a dependência de cada caso (`precisa`) que escolhe
onde ele corre, não a bateria.

As aplicações Hono respondem **em processo**, pelo `app.request()`, e o AGR
pelo ASGI conduzido directamente: não se levanta servidor nenhum. O condutor de
TypeScript usa o `node` do `PATH` quando existe e, sem ele, a imagem fixada por
*digest* na rede do contentor da base — o mesmo padrão de
`db/tests_identidade/node.py`.

**Num *gate*, saltar é falhar**: um caso cujo `precisa` não está satisfeito não
é saltado — devolve um achado que diz o que faltava. É a mesma regra que
`db/correr_suite.py` aplica à *suite* inteira.

O guia «como acrescentar um caso» está em
[`../tools/isolamento/README.md`](../tools/isolamento/README.md).

---

### Gate 8 — migrações

Entrou com o KAM-003, que é o primeiro ticket a ter o que este *gate* testa. O
critério é o do `specs/01` §4 — «aplicar e reverter; sem perda em dados de
teste» — e o do próprio ticket: `upgrade → downgrade → upgrade` contra um
PostgreSQL 18.6 vazio, com 0 objectos em `platform` depois do `downgrade`.

**O *gate* levanta o seu próprio PostgreSQL** (`db/gate_bd.py`), e não usa o do
compose de desenvolvimento. Não pode: a *suite* faz `downgrade base`, que apaga
o schema. Quatro coisas tornam isso seguro em vez de assustador:

- a imagem é a do compose, **fixada por *digest***. O critério diz 18.6, e uma
  etiqueta que flutue de *minor* deixava de o provar — há um teste que lê a
  versão do servidor. Desde o KAM-067 a fixação de *digests* é sistemática
  ([`supply-chain.md`](supply-chain.md) §3), e a constante deste *gate* está
  declarada no inventário de imagens;
- os dados vivem em `tmpfs` e o contentor é removido no fim, corra a *suite*
  bem ou mal;
- as palavras-passe são geradas em cada execução e passam pelo ambiente, nunca
  pela linha de comandos;
- **a *suite* recusa-se a correr se a base não se chamar `*_gate8`.** É o trinco
  contra um `.env` errado ou uma variável herdada da *shell*: sem ele, o *gate*
  estava a um esquecimento de apagar a base de desenvolvimento.

No *workflow* o *job* chama `make ci-8` e, antes dele, a regra da `fase` das revisões
novas (`python -m release migracoes --base <base>`, KAM-336): cada revisão que o PR
acrescenta declara `expand`, `contract` ou `expand-only` e tem um `downgrade()` com corpo,
porque o ciclo deste *gate* desce até `base`. Leva menos de um segundo, e o *checkout* do
*job* traz a história inteira para o `git diff` contra a base. É a escolha do fundador de
2026-12-10, «(a) passo no gate 8 (rec.)», e muda o critério deste *gate*. Não há `services:`, de
propósito: a imagem, o *digest* e as credenciais vivem num sítio só, e o *gate*
corre igual na máquina e no *runner* — verificado nos dois sentidos, num
contentor Linux e directamente em Windows, porque o `pg8000` é Python puro.

O que a *suite* cobre, além do ciclo: um caso negativo por `CHECK` e por
`UNIQUE`; os domínios fechados lidos **do catálogo** e não só testados por
inserção (sem isso, um sexto estado acrescentado por engano passava); um
**inventário fechado** de colunas, com tipo, nulidade, omissão e a resposta a
«guarda dados pessoais?»; a **matriz exacta** de privilégios por tabela e por
coluna, as pertenças e os privilégios por omissão — o que cada papel
*consegue*, e não só os atributos que tem; e a guarda de arranque do Fluxo B
contra linhas reais, incluindo um ensaio com a RLS que o KAM-004 vai ligar.

> **Os testes foram provados por mutação — duas vezes, e a primeira estava
> errada.** A *suite* passou à primeira, que é quando menos se sabe se morde.
> Seis mutações minhas foram apanhadas, e isso deu confiança a mais: a revisão
> adversarial fez outras cinco (`GRANT kamba_batch TO kamba_app`, `ON DELETE
> CASCADE`, treze `NOT NULL` retirados, privilégios por omissão, uma coluna de
> contacto em claro) e **as cinco deixavam os 75 testes verdes**. Uma prova por
> mutação vale o que valerem as mutações, e quem escreveu os testes é o pior
> autor possível delas.
>
> A prova está agora em `db/mutacoes.py`: uma alteração por execução, em cópia
> fora do repositório. No KAM-003 eram vinte, e as vinte apanhadas
> ([`ANALISE-03`](analises/ANALISE-03-KAM-003-schema-platform.md) §4). Não faz
> parte do *gate* e corre-se quando se mexe nos testes, na revisão ou no código
> que as mutações alteram.
>
> **A lista cresce com cada ticket de base de dados, e o tempo com ela.** No
> KAM-004 eram 48 alterações; com o KAM-008 passam de 90, e uma execução
> completa em série levou três horas e meia. Por isso corre em paralelo
> (`KAMBA_MUTACOES_PARALELO`, por omissão 8) e aceita um excerto do nome como
> filtro, para se repetirem só as novas; `python db/mutacoes.py --aplicaveis`
> confere em segundos, e sem Docker, que nenhuma mutação antiga deixou de se
> aplicar.
>
> Paralelismo tem um preço, e está pago: com a máquina a esgotar ligações ou à
> espera de um trinco, a *suite* falha por **carga** e não por a mutação ter
> sido apanhada — e isso contava como «apanhada». `SINAIS_DE_CARGA` nomeia
> essas falhas do servidor, cada uma conta como `PROVA INVALIDA`, e o corredor
> sai diferente de zero. Antes disso repete essa mutação **uma vez** e escreve no
> registo o teste e as linhas à volta do sinal: só conta o que a repetição disser,
> pelo mesmo critério. Ficam de fora o encravamento que um ensaio provoca de propósito e três
> mutações em que o sinal é o próprio defeito (`PROVADAS_PELO_SINAL`), cada uma só com o ensaio, o
> sinal e a instrução dela. **Subir o paralelismo não pode tornar a prova mais
> fácil**; a classificação da saída tem testes próprios
> (`db/tests/test_mutacoes.py`), porque um instrumento que mede testes também
> tem de ser medido.
>
> **E a lista inteira saiu do caminho dos PRs** (KAM-143). No PR correm-se as
> mutações novas, mais `--aplicaveis`: desde 2027-01-01 corre-as a tarefa
> [`mutacoes-novas.yaml`](../.github/workflows/mutacoes-novas.yaml) (`--novas <commit>`), que deixa um aviso e não bloqueia; a lista completa corre **uma vez por
> noite**, sobre `main`, repartida pelo tempo medido em vinte e duas fatias (`--fatia i/22`), onze de cada vez, na tarefa
> [`mutacoes.yaml`](../.github/workflows/mutacoes.yaml). Não é um *gate*: não
> corre em PRs, não entra nos `needs` do resumo nem no `esperados`, e não
> bloqueia merge nenhum.
>
> Numa mutação da `tests_entrada`, o módulo que a costuma apanhar corre primeiro
> (`MODULO_A_FRENTE`, em `db/mutacoes.py`), e a suite inteira a seguir se ele passar.
> Esse módulo tem linha de base própria, sozinho, e nessa ordem só conta uma falha dele:
> se cair outro, repete-se a suite pela ordem do costume, que é a que tem linha de base.
>
> **O que se perde, e foi decidido com isto escrito:** deixa de haver garantia
> de que a lista inteira estava verde **no momento do merge**. Uma mutação
> antiga que deixe de ser apanhada por causa de um PR aparece na manhã
> seguinte, não antes do merge, e a tarefa não diz qual PR a quebrou — diz o
> *commit* de `main` em que correu. Decisão do fundador (Outubro 2026), tomada
> enquanto o projecto não está em produção.
>
> **O que não se perde:** nada do que é novo deixa de ser provado antes do
> merge, e uma sobrevivente não fica calada — a tarefa abre um *issue* com a
> ligação para o registo e não abre um segundo enquanto esse estiver aberto. O
> corpo do *issue* é um ficheiro do repositório
> ([`mutacoes-alerta.md`](../.github/mutacoes-alerta.md)), para se rever em
> *diff*, e diz à cabeça que **não é um ticket do backlog**.
>
> O que **não** se fez, e porquê: reutilizar uma base de dados entre mutações
> poupava mais tempo do que tudo o resto — a maior parte dos minutos é a
> levantar e a derrubar PostgreSQL —, mas uma base que uma mutação deixe suja
> faz a seguinte falhar, e uma falha herdada conta como «apanhada». Seria
> trocar tempo por exactamente o defeito que esta prova existe para apanhar.

**O trinco protege a base, não a instância.** Os papéis de base de dados são
globais à instância: o `bootstrap` redefine-lhes a palavra-passe, e correr o
*gate* contra uma instância que outros serviços usam trocava-lhes as
credenciais. Por isso o modo `--bd-existente` exige as três palavras-passe dadas
no ambiente, e só é seguro contra uma instância descartável. O caminho por
omissão — o que o CI usa — cria a sua.

**A *suite* tem limite de tempo, e um teste saltado falha.** Um *gate* pendurado
é pior do que um vermelho; aconteceu uma vez, por um bloqueio entre ligações de
um teste, e durou dez minutos. E o `python -m unittest` sai com 0 quando todos
os testes são saltados — pelo que o *gate* usa um corredor próprio
(`db/correr_suite.py`) em que saltar é falhar.

**O que este *gate* não mede.** O código de `db/` está excluído da medição do
*gate* 4 (`ci/thresholds.yaml`): é exercitado aqui, contra uma base real, e
ninguém mede hoje que percentagem dele estes testes tocam. É limitação dita, não
dispensa.

#### Em quatro grupos paralelos (KAM-418)

**Antes:** um *job* só, de **22,0 min** na corrida `50923652340` — 21 suites
de `db/gate_bd.py` em série, 1 289 s no `make ci-8`. **Depois:** a *matrix* do
`gate-8-migracoes` corre `make ci-8 GRUPO8=<grupo>`, cada grupo no seu *runner*
e com os seus PostgreSQL. Os grupos equilibram-se pelos tempos daquela corrida:

| Grupo | Suites | Soma medida antes |
|---|---|---|
| `carga` | `tests_eventos_carga` (50/s durante 5 min), sozinha | 306 s |
| `migracoes` | `db/mutacoes.py --aplicaveis` e `tests`, `tests_identidade`, `tests_ten`, `tests_auditoria_carga`, `tests_chr`, `tests_outbound` | 330 s |
| `eventos` | `tests_eventos`, `tests_eventos_consumo`, `tests_entrada_carga`, `tests_modos`, `tests_avisos`, `tests_handoff` | 307 s |
| `dominio` | `tests_entrada`, `tests_pagamentos`, `tests_agr`, `tests_encomendas`, `tests_lote`, `tests_produtos`, `tests_servicos`, `tests_media` | 347 s |

**O grupo declara-se na linha da suite** (`@$(SUITE8) <grupo> --suite <nome>`):
a união dos grupos é o `ci-8` inteiro por construção, um grupo desconhecido é
erro e não «nada para correr», e o `make ci-8` sem `GRUPO8` corre as 21, em
série, como antes. O passo da fase das revisões novas (KAM-336) corre em todos
os grupos — leva menos de um segundo. O agregador espera pelo id do *job*, e o
`needs.gate-8-migracoes.result` de uma *matrix* só é `success` com os quatro
grupos verdes. Preso em `tools/lint_arch/tests/test_ci_gates_paralelos.py`, que
confere também que as 21 suites de antes continuam lá.

#### A medição da divisão (KAM-418)

Medida na corrida `51034331036` do PR #511 (2026-12-22), a primeira com a
divisão. **Do arranque ao agregador: 10,8 min, contra 22,3 min antes.**
Duração de cada *job*, do arranque ao fim (inclui o `preparar`, ~20 s):

| *Job* | Antes | Depois |
|---|---|---|
| gate 8 — `carga` | 22,0 min, um *job* | 5,9 min |
| gate 8 — `migracoes` | (idem) | 6,2 min |
| gate 8 — `eventos` | (idem) | 5,8 min |
| gate 8 — `dominio` | (idem) | 5,8 min |
| gate 4 — `curtas` | 16,9 min, um *job* | 4,7 min (vermelho, ver abaixo) |
| gate 4 — `longas` | (idem) | 3,9 min (`canon_lint` 196 s, `k3s_staging` 163 s) |
| gate 4 — `sozinhas` | (idem) | **10,3 min** (`supply_chain` 584 s) |
| gate 4 — `libs-agr` | (idem) | 9,1 min (as duas coberturas, 518 s) |
| gate 4 — `ordem` | (idem) | 8,1 min (o AGR nas duas ordens, 391 s) |

- **O gate 8 ficou onde se queria:** os quatro grupos entre 5,8 e 6,2 min.
- **O gate 4 tem a cauda na `supply_chain`, e ela não se parte por *job*.**
  Sozinha num *runner* frio levou 584 s. Na `main` levava 308 s, mas corria
  depois das outras suites, e o KAM-305 mediu 531 s sozinha. O grosso dela é
  **um** ensaio, o canário sobre a cópia do repositório (390 a 478 s no
  KAM-306). Encurtá-la é trabalho dentro da suite, não da divisão. Com ela,
  os ~8 min propostos e os ~7 min por *job* **não se cumprem**: a `sozinhas`,
  a `libs-agr` e a `ordem` passam deles. A `libs-agr` levou 518 s contra os
  307 s da `main`, e a razão não está medida (**NÃO VERIFICADO**).
- **A `curtas` ficou vermelha por uma razão que não é da divisão.** O ensaio
  `test_kam_cobre_o_backlog_inteiro_sem_buracos` do `lint_refs` recusa o
  buraco entre o KAM-381 e o KAM-418, enquanto os números dos #508 e #509 não
  fundirem. Por isso o `gate-4-unit` falhou no primeiro passo, como deve,
  e o `ci-4-limiar` ainda não correu no *runner*. A combinação foi provada à
  parte: os `dados-tools-*.cov` da `longas` e da `sozinhas`, vindos de dois
  *runners*, combinam-se num contentor com o caminho do *runner*, e o
  `coverage lcov` dá os mesmos caminhos relativos (`SF:backup_lint/...`) do
  `python-tools.lcov` de antes.

**A segunda corrida, `51058567265` (`a9c7bc9e`), já com o #508 e o #509
fundidos, ficou toda verde em 11,3 min.** As partes: `sozinhas` 10,2 min,
`ordem` 9,3, `libs-agr` 7,9, `longas` 3,6, `curtas` 3,3; os grupos do gate 8
entre 5,5 e 6,6 min. O `gate 4 — unit e cobertura` juntou as partes e conferiu
o limiar em 36 s, e o `coverage_gate` deu **1 408 ficheiros em 11 relatórios,
crítico 29 513/31 127 linhas, restante 159 186/170 854**: os mesmos números do
*job* único da `main` na corrida `51048851763` (`26d2914a`). A união das partes
é o total de antes, medida no *runner*.


#### A segunda metade: identidade de contacto (KAM-008)

O `make ci-8` corre uma *suite* por cada linha `@$(SUITE8)` do `Makefile`, cada
uma com a sua base descartável, e a lista inteira, por grupo, está na tabela de
«Em quatro grupos paralelos (KAM-418)». As que este §3 descreve são: `tests` (as migrações, acima), **`tests_identidade`** (esta
secção), **`tests_eventos`** e **`tests_eventos_carga`** (a secção seguinte,
KAM-005), `tests_eventos_consumo` (KAM-006), `tests_auditoria_carga` (KAM-012),
**`tests_ten`** (KAM-009), **`tests_entrada`** e **`tests_entrada_carga`**
(KAM-013), **`tests_chr`** (KAM-014), **`tests_outbound`** (KAM-015),
**`tests_handoff`** (KAM-019), **`tests_media`** (KAM-020), **`tests_modos`**
(KAM-018), **`tests_avisos`** (KAM-115) e **`tests_agr`** (KAM-025, a última
secção). Depois delas entraram a `tests_pagamentos`, a `tests_encomendas`, a
`tests_lote`, a `tests_produtos` e a `tests_servicos`, que não têm subsecção aqui.

> **Esta frase estava atrasada duas *suites*, e não uma.** Dizia «catorze» e
> listava catorze; o `Makefile` corria quinze desde o KAM-115, e a linha 1.52
> do §9 escreve «quinze» — a contagem em prosa e a linha de versão discordavam,
> e nenhum *gate* as compara. Fica corrigida para dezesseis, com a `tests_avisos`
> nomeada na lista onde faltava. Apagar o erro sem o nomear era o mesmo defeito
> ao contrário; a dívida está registada em
> [`dividas-documentais.md`](dividas-documentais.md).
>
> **E voltou a atrasar-se, cinco *suites*.** Dizia «dezesseis» desde o KAM-025,
> e o `ci-8` chegou às 21 sem que a frase mudasse; achou-se na revisão do
> KAM-418. Deixa de dizer um número, porque a contagem lê-se do `Makefile`, e as
> 21 estão fixadas por ensaio no `tools/lint_arch/tests/test_ci_gates_paralelos.py`.
A de identidade entrou com o KAM-008. Esta põe o módulo de identidade — TypeScript, em
`packages/core-ts/src/identity/` — a correr contra o PostgreSQL com o papel
`kamba_identity` verdadeiro e a RLS ligada. O desenho está em
[`identidade.md`](identidade.md); aqui fica o que o *gate* mede.

- **Os testes em Node correm uma vez**, por `db/tests_identidade/`: os três
  ficheiros unitários de identidade (os mesmos do *gate* 4) e
  `tests_bd/identity.bd.test.ts`, que só corre aqui. Um teste saltado falha, e a
  lista dos grupos e dos testes que dão a letra de cada critério está fechada
  na *suite* — um grupo que desapareça não passa por haver menos testes.
- **Os canários procuram-se de fora do processo que os semeou.** 1 000 contactos
  com BSUID e telefone canário; depois, o `pg_dump` da base inteira, o registo do
  servidor com `log_statement = 'all'` (instruções **e** parâmetros) e a saída
  dos testes. Cada canário procura-se **em claro e em hexadecimal** — é assim
  que o `pg_dump` e o registo escrevem um `bytea`, e um BSUID guardado em claro
  numa coluna `bytea` não aparecia como texto. A procura tem controlo positivo:
  um valor que **tem** de lá estar, e um canário posto de propósito que tem de
  ser encontrado.
- **A cobertura de `src/identity/` mede-se aqui, por ficheiro**, contra o
  limiar do estrato `critico` (90%), lido de `ci/thresholds.yaml`.
  `contactos.ts` está excluído da medição do *gate* 4 por essa razão, e só por
  essa: sem base de dados, o serviço não corre.

#### A terceira e a quarta: o publicador de eventos (KAM-005)

O KAM-005 acrescenta duas *suites*, e são as primeiras que precisam de **mais do
que uma base de dados**: o publicador entrega a filas BullMQ, e as garantias de
entrega do BullMQ estão `NÃO VERIFICADO` (`tecnica/evidencia/E4` §2.10). O
recuo, a republicação depois de um `kill -9`, a eleição de líder e o atraso sob
carga não se provam contra uma fila em memória — provar contra uma fila falsa era
provar o desenho do teste.

Por isso, para estas duas, o `db/gate_bd.py` levanta **uma rede Docker própria**
com o PostgreSQL e um Valkey 9.1.2 (`--appendonly yes --appendfsync everysec`, a
configuração que o desenho assume), os dois em `tmpfs` e apagados no fim. O
digest do Valkey está em `ci/supply-chain/imagens.yaml` e a constante
`IMAGEM_FILA` de `db/gate_bd.py` está declarada em `fontes_adicionais`, pelo que
o *gate* 11 falha se os dois divergirem.

Três detalhes que são decisões, e não acidentes:

- **O contentor da fila não leva `--rm`.** O critério 4 **pára** a fila (`docker
  stop`) e volta a arrancá-la; com `--rm`, o `stop` remove o contentor e não há
  `start` depois. E a porta publicada é **fixa**, escolhida pelo processo: uma
  porta efémera muda no `docker start`, e a *suite* ficava a falar com a antiga.
- **O `kill -9` é um `kill -9`.** O publicador corre como processo
  (`packages/core-ts/tests_bd/publicador_runner.ts`), parado de propósito entre
  o `add` e o `COMMIT`, e o sinal vai ao **contentor**: matar o `docker run`
  deixava o Node de dentro a publicar com o *lock* consultivo na mão.
- **A carga está em *suite* própria (`tests_eventos_carga`), e é por custo.** São
  cinco minutos — o número é do critério 8 — e uma *suite* custa isso **por cada
  mutação** que a escolha em `db/mutacoes.py`. Dentro de `tests_eventos`, cada
  mutação do publicador passava a custar oito minutos; separada, as do publicador
  correm em três e a carga corre uma vez. Não é opcional: o `make ci-8` corre-a.

O que estas duas medem, e o que **não** medem, está na secção de verificação do
bloco do KAM-005 em `../specs/EPIC-01_Fundacoes_Dados.md`. **Três caixas desse
bloco fecharam na primeira execução destas *suites* aqui**: no anfitrião de
desenvolvimento (Windows) a da fila parada não reproduzia e o p95 media 6,0 s,
acima do limiar *proposto* de 1 s; em `ubuntu-latest` a fila parada passa e o p95
é **0,195 s** ([execução 38881054356](https://github.com/albinoJimy/kamba-plataforma/actions/runs/38881054356)). Fica uma vazia, a dos dois revisores. O
desenho está em [`eventos.md`](eventos.md).

**Fica no *job* do *gate* 8, e não num *gate* novo.** Precisa do mesmo
PostgreSQL e das mesmas migrações, e não acrescenta um *job* aos `needs` do
resumo. O *gate* 5 («integração: serviços contra Postgres e Redis reais»)
era reservado; a decisão do bloco do KAM-008 era mudar isto para lá quando um
serviço tivesse integração para correr. O KAM-335 deu-lhe conteúdo e ligou-o
sem tirar nada do 8: mudar o critério de um *gate* que bloqueia é decisão do
fundador.

**Onde isto deixa de correr igual na máquina e no *runner*.** No *runner* há
`node` no `PATH`. Numa máquina sem ele, a *suite* corre a imagem oficial do Node
**na rede do contentor do PostgreSQL** (`--network container:…`), sem publicar
mais nada. Nos dois casos o `pg_dump` e o registo pedem-se ao contentor, cujo
nome o `gate_bd.py` passa em `KAMBA_GATE_CONTENTOR`; com `--bd-existente` e sem
essa variável, a *suite* **falha** em vez de saltar o *dump*.

**O Alembic deixou de ser um processo por chamada nos testes.** A *suite* `tests`
chamava `python -m alembic` dezenas de vezes; medido em Windows, oito a nove
segundos por chamada, e a *suite* a passar dos dez minutos com as migrações do
KAM-008. Agora os testes chamam a mesma classe da linha de comandos
(`alembic.config.CommandLine`) dentro do processo, e só se chama de todo quando
a base não está na revisão de cabeça. O ciclo `upgrade → downgrade → upgrade`
do critério 1 do KAM-003 continua a correr o executável, num processo novo, e há
um teste que confere que as duas vias dizem o mesmo.

#### A sétima: o consumo de limites (KAM-009)

`tests_ten` prova a **função** `platform.ten_consumir` da revisão `0007` — a
regra única que a biblioteca em TypeScript e o lado Python chamam, em vez de
cada um ter a sua aritmética de limites. É *suite* própria pela mesma razão
que a carga de eventos e a da cadeia de auditoria: o critério 3 pede **mil
chamadas paralelas**, e isso custa — dentro de `tests`, cada mutação da `0007`
pagava esse custo somado ao da *suite* inteira.

O que só aqui se mede:

- **as mil paralelas, a sério.** Mil chamadas de 1 unidade contra um tecto de
  100, em 32 ligações concorrentes com `commit`: **100 aceites, 900 negadas,
  contador final 100**. Um ciclo sequencial dava os mesmos cem e não provava
  nada da serialização no bloqueio da linha nem da reavaliação do `WHERE` do
  `ON CONFLICT DO UPDATE` sobre o valor já actualizado;
- **a chave que uma recusa não pode gastar.** A função regista a chave de
  idempotência **antes** de contar, e desfá-la com o *rollback* de uma
  subtransacção — não com um `DELETE`, que obrigaria a dar `DELETE` à
  aplicação. Os dois caminhos de recusa têm teste, e as 900 negadas acima
  deixam o livro com **100** linhas e não com mil;
- **a fronteira do mês com relógio fixo.** O `p_agora` existe na assinatura
  para isto. Os dois instantes do critério, e — porque os dois passariam com a
  função escrita em UTC — um instante que cai em **meses diferentes** nos dois
  fusos (`2026-11-30T23:30:00Z` é Dezembro em `Africa/Luanda`). E a resposta
  não pode depender do `TimeZone` da sessão;
- **o isolamento da função, que o *gate* 6 não prova.** O catálogo do *gate* 6
  descobre `tenant_usage` e `usage_ledger` sozinho e prova-lhes a política
  `tenant_iso`. Isso prova a política. Uma função SQL contorna a RLS inteira
  com um `SECURITY DEFINER`, e o isolamento passaria a depender do `p_tenant`
  que o chamador escolhe — que é o que o ADR-015 recusa. Aqui prova-se o facto
  estrutural (`prosecdef` falso) **e** o comportamento: com o contexto de B e
  o `p_tenant` de A, a função não vê o tecto de A, nega, e não escreve nada.

E o que não está no bloco do ticket e é decisão da revisão: o tecto vem de
`entitlements` e é o **mínimo** entre os módulos activos que declaram a chave;
sem linha activa que a declare, **nega** — e nega antes de olhar para o
`p_limite`, porque um argumento não substitui uma linha; o `p_limite` de quem
chama só **desce**; e uma quantidade que não seja positiva **levanta**.

---


#### A nona e a décima: a entrada de canal (KAM-013)

`tests_entrada` e `tests_entrada_carga` são as *suites* do webhook da Meta, e a
diferença face a todas as outras é **o que elas lançam**: os processos de
produção. `services/gwy/src/server.ts` e
`services/worker-canal/src/entrada.ts`, sem uma linha de código de teste pelo
meio. As outras *suites* lançam programas de ensaio escritos para elas
(`publicador_runner.ts`); aqui não se pode, porque o que há para provar é o
comportamento de um servidor HTTP a falar com uma fila a sério:

| O que só aqui se prova | Como |
|---|---|
| «o 200 só é devolvido depois de o *job* estar enfileirado» | A leitura da fila é imediatamente depois da resposta, sem espera nenhuma |
| «com Redis indisponível o GWY responde 503 e nunca 200» | `docker stop --timeout 0` no contentor da fila, cinco pedidos, e o conjunto de códigos tem de ser exactamente `{503}`. Depois `start`, e o **mesmo** processo volta a aceitar sem ser reiniciado |
| «a mesma mensagem em dois corpos distintos produz 1 linha» | Dois corpos com o mesmo `wamid` e `sha256` diferente: **dois** *jobs* na fila e **uma** linha em `inbound_events` |
| «JSON inválido: 200 e quarentena; nunca 5xx» | Um corpo que não faz `parse`, e a linha de `unrouted_events` com `motivo = json_invalido` e o corpo em base64 |
| Os privilégios da revisão `0008` bastam e não sobram | Com o papel `kamba_app` verdadeiro: o `RETURNING id` funciona, o `payload` da quarentena é recusado, `count(*)` é recusado, e nenhuma das duas tabelas aceita `DELETE` |

**A assinatura calcula-se em Python**, com `hmac`/`hashlib` da biblioteca
padrão, e não com o módulo TypeScript que está a ser testado. É uma segunda
implementação independente, e por isso o que se mede é **interoperabilidade** e
não auto-consistência — a diferença entre «o nosso código concorda consigo» e
«o nosso código concorda com quem calcula HMAC-SHA256 por outro caminho».

**Os domínios comparam-se com três fontes:** o `CHECK` que o PostgreSQL tem, o
dicionário exportado (`canon/dicionario.yaml`) e a lista do módulo TypeScript,
lida do ficheiro. Duas fontes a concordar é uma cópia; três é um contrato.

**A carga está em *suite* própria, e é por custo**, como a de eventos: 200
pedidos/s durante 60 s — 50 corpos de mensagem e 150 de estado por segundo, que
é a leitura de «3 estados por mensagem» —, com p99 < 500 ms, mediana ≤ 250 ms e
menos de 1% acima de 1 s. Uma *suite* paga esse minuto por cada mutação que a
escolha.

**Os processos arrancam por classe de teste e não por método**, e isso é uma
medição: com um `docker run` por método a *suite* levava 763 s. Os dois
processos não têm estado próprio — está na base e na fila, que se limpam entre
testes.


#### A décima primeira: o CHR (KAM-014)

`tests_chr` põe o módulo do CHR — TypeScript, em
`packages/core-ts/src/chr/` — a correr contra o PostgreSQL com os **três papéis
verdadeiros**: `kamba_resolver`, `kamba_identity` e `kamba_app`. É a primeira
*suite* que abre três ligações com três papéis, e isso não é arrumação: a
resposta à pergunta do CHR **depende do papel**, e é essa a propriedade que só
aqui se prova. O desenho está em [`chr.md`](chr.md).

| O que só aqui se prova | Como |
|---|---|
| «o `phone_number_id` de A nunca devolve o contexto de B» | Dois tenants, dois canais, o resolvedor **sem contexto de tenant**. A propriedade vem da `tenant_channels_phone_number_id_uq` e da política `resolver_leitura`, não do código: não há duas linhas onde escolher |
| «`kamba_app` não consegue responder à pergunta» | A mesma consulta com os dois papéis: `kamba_app` sem contexto devolve **zero linhas** (que o CHR leria como «canal desconhecido») e `kamba_resolver` devolve uma. É o que torna o papel necessário e não conveniente |
| «o `plano` está entre as colunas que o resolvedor lê» | Foi a revisão `0009` que lho concedeu; sem ele o `ChannelContext` do critério 1 ficava a sete campos |
| «uma conversa de B não se vê com o contexto de A» | O CHR abre a conversa de B; com `comTenant(A)`, a contagem é zero. É a RLS `FORCE` da `0009` |
| a convergência de identidade, e **o seu limite** | A sequência medida: só-telefone cria P, só-BSUID cria A (nada os liga), a primeira que traz os dois funde no mais antigo com `contact.merged` **uma** vez em dez repetições, e daí em diante os dois sentidos devolvem P. O critério 4 não se cumpre à letra, e é esta medição que o mostra |
| o gancho de fusão, nos dois casos | Sem colisão reaponta; com colisão no mesmo canal dobra os tempos e **não** viola a `UNIQUE`. E se o gancho lançar, a fusão inteira é desfeita — com a fotografia das conversas igual antes e depois |
| «repetição do mesmo `wamid` não cria 2 conversas» | O mesmo evento duas vezes: **uma** linha em `conversations`, com o mesmo `conversation_id` nos dois *jobs* |
| a guarda do ADR-011 no arranque | Uma linha de Fluxo B de cada um dos três tipos, e o arranque recusado nas três; com `kamba_app`, a guarda **recusa-se a correr** (`GuardaCega`) em vez de contar zero; com `kamba_batch`, que contorna a RLS, corre |
| «`kamba_app` não altera o `mode`» | O privilégio **não existe** (revisão `0009`): as transições são KAM-018. Provar pela ausência de privilégio é mais forte do que por política |
| a latência do critério 8 | p95 de 40 execuções, com e sem *cache*, impresso no registo do *gate*. O que estes números valem está em [`chr.md`](chr.md) §8 |

E a *suite* mede a **cobertura de `src/chr/` por ficheiro**, contra o limiar do
estrato `critico` lido de `ci/thresholds.yaml` — porque o *gate* 4 não tem base
de dados e o CHR sem base só corre as recusas à entrada. É a mesma solução do
`tests_identidade`, e pela mesma razão.

**Não precisa de fila**, ao contrário das do KAM-013: a porta do AGR é uma
interface, e o que se faz com o *job* é KAM-025. O `chr/fila.ts` — a casca sobre
o BullMQ — fica por isso fora da medição, declarado nos `excluidos` do
`ci/thresholds.yaml`.

#### A décima segunda: a saída de canal (KAM-015)

`tests_outbound` põe o módulo de saída — TypeScript, em
`packages/core-ts/src/outbound/` — a correr contra o PostgreSQL **e** contra o
servidor Graph falso do KAM-024. É a primeira *suite* que junta os dois, e a
razão é a letra do critério 2: «2 chamadas com a mesma `idempotency_key`
produzem **1 chamada à API** (servidor falso conta) e **1 linha** em
`outbound_messages`». Uma base prova a linha e não a chamada; um servidor falso
prova a chamada e não a linha. O desenho está em [`outbound.md`](outbound.md).

| O que só aqui se prova | Como |
|---|---|
| «1 chamada à API e 1 linha» | A mesma chave duas vezes, com o `GraphFalso` a contar: **uma** chamada e **uma** linha. O `ON CONFLICT (tenant_id, idempotency_key) DO NOTHING RETURNING` devolve vazio na segunda, e é disso — e não de uma verificação prévia — que o adapter conclui «não chamar» |
| «a unicidade é **por tenant**» | A mesma chave em dois *tenants* dá **duas** linhas. É a primeira divergência da emenda 1.21 face ao `../docs/tecnica/01` §8.4: com unicidade global, o segundo *tenant* era deduplicado em silêncio |
| «estados monótonos» sob concorrência | Dois `statuses` da mesma mensagem em **duas ligações**, em paralelo: o estado final é o maior dos dois e o custo conta **uma** vez. A monotonia está no predicado (`state = ANY($4)`), e é a base que serializa — com uma ligação só, o teste provava que o JavaScript é sequencial |
| a RLS sobre as duas tabelas novas | Com o contexto de A, as linhas de B não aparecem **e** uma escrita na linha de B não acontece. É o X-03 dos *Testes Requeridos*, e com `FORCE` vale até para o dono |
| o custo por *tenant* sai da **tabela** | O `SQL_CUSTO_DO_TENANT` soma o `pricing` das entregues, e o de A não inclui o de B. É isto que substitui a etiqueta `{tenant}` que as bibliotecas de métricas recusam — ver [`outbound.md`](outbound.md) §5 |
| o bloqueio de template recategorizado | Recategorizar para `marketing` bloqueia e é **idempotente** (a Meta reenvia o *webhook*), preservando o primeiro instante |
| o `downgrade` da `0010` | Em `db/tests/test_saida_schema.py`, na *suite* `tests`: vazio desce e sobe; com linhas e sem `KAMBA_DOWNGRADE_0010_COPIA` **recusa** e deixa o `FORCE` intacto; com a variável escreve a cópia das catorze colunas de cada envio e das dez de cada template, **com o `pricing`** |
| **a fronteira de mes e a de `Africa/Luanda`** (KAM-023; desenho em [`metering.md`](metering.md)) | Dois instantes a **uma hora** de distancia — `22:30Z` e `23:30Z` de 31 de Outubro — caem em meses **diferentes** em Luanda e no mesmo mes em UTC. O contador reinicia no segundo e nao no primeiro, e o fuso vem de `platform.ten_periodo` (revisao `0007`), onde ele vive num sitio so. Nenhuma base falsa pode fazer esta asserção |
| **o flanco do aviso sob concorrencia** (KAM-023) | Dois incrementos em paralelo na travessia dos 800, em **duas ligacoes**: o contador sobe dois e sai **um** aviso. E o `FOR UPDATE` do `SQL_CONTAR` que faz o segundo processo reler o que o primeiro escreveu — com uma leitura previa, os dois liam 799 e os dois concluiam «eu atravessei» |
| **o contador e idempotente por `wamid`** (KAM-023) | Tres `delivered` do mesmo `wamid`, com o adapter e o contador ligados: contador **+1**. A propriedade e da base — tres chegadas produzem **uma** transicao — e o adapter di-lo a quem conta pelo campo `entregou` |
| **os contadores de A nao se leem nem escrevem com o contexto de B** (KAM-023) | Nos dois sentidos, com a metade positiva primeiro. E o X-03 dos *Testes Requeridos* do KAM-023, aplicado a `tenant_channels` |
| **a reconciliacao le o `pricing` `jsonb` e nao erra o mes** (KAM-023) | Mede as **duas** divergencias que o criterio 7 admite (contagem contra contagem, facturavel contra facturavel) e uma entrega de outro mes **nao entra**: o periodo exprime-se pela funcao do fuso e nao por fronteiras em instantes, que vinham em UTC |
| **a marca de restricao e o `channel.updated`** (KAM-023, revisao `0013`) | A marca cai na coluna, o codigo de erro entra no conjunto **uma** vez, e o evento aparece no `events_outbox` — que e o que o publicador le. Uma segunda marca **nao** emite outro: um evento por mensagem falhada e o contrario de um alerta, e quem o decide e o `antes` sob `FOR UPDATE`. Duas marcas em paralelo, em duas ligacoes: **um** evento. E o X-03 sobre as duas colunas novas, nos dois sentidos |
| **a idempotencia da transicao de qualidade e da base** (KAM-021, revisao `0014`; desenho em [`qualidade.md`](qualidade.md)) | O mesmo `event_key` em **duas ligacoes**, em paralelo: **uma** linha em `channel_quality_log`, **uma** transicao, **um** `channel.updated`. Quem decide e o indice unico, e a chave e composta com o `tenant_id` — a mesma chave em dois *tenants* da **duas** linhas, pela razao da emenda 1.21. Em serie, a segunda chamada nem chega a tocar no estado |
| **o `UPDATE` no registo de qualidade nao existe** (KAM-021) | E o oposto de um teste de politica: a *suite* afirma o **`42501`** num `UPDATE` e noutro `DELETE` feitos como `kamba_app`, e afirma que o `SELECT` e o `INSERT` **funcionam** — sem essa metade positiva, uma concessao em falta por inteiro passava as duas negativas. Um teste do lado do codigo prova o que o codigo faz hoje; este prova o que nenhum codigo pode fazer |
| **cada ticket levanta apenas o motivo que poe** (KAM-021) | Um canal `restrito` com `motivo_restricao = 'payment_method'` **nao** se repoe com um `GREEN`: o predicado esta no `SQL_REPOR`. E o inverso — um canal `ativo` ja marcado por falta de pagamento que vai a `RED` fica `restrito` **com a marca original**, pelo `COALESCE`: o motivo que o KAM-115 conta ao dono e a causa e nao a consequencia |
| **a medicao do escalao e uma juncao, um `DISTINCT` e um intervalo movel** (KAM-021) | `count(DISTINCT contact_id)` sobre `outbound_messages` ligada a `tenant_channels` pelo numero, com `kind <> 'service'`, `state <> 'queued'` e **24 h moveis**: uma mensagem de ha 25 h cai fora, hora a hora, e nao «no dia anterior». E por isso que esta consulta **nao** chama a `platform.ten_periodo` — o mes do *free tier* reinicia num fuso, este vai andando. E a letra do criterio: 200 unicos com `TIER_250` dao `0,8` e avisam |
| **o criterio 9 de ponta a ponta: a saida honra o `restrito`** (KAM-021) | A `Saida` do KAM-015, com a porta de estado ligada a uma consulta real, recusa com `STATE_REFUSED` um template num canal que **a propria bateria** acabou de restringir — e deixa sair uma `service` dentro da janela, porque a linha `restrito` da matriz tem `responder_sessao: true` e um `if (estado === "restrito")` cortava-a. E o unico sitio onde os dois modulos se encontram sobre a mesma linha da base. **Com um teste de controlo**, sem o qual nao se distinguia uma recusa de um envio que nunca podia sair |
| **a prova de consentimento e idempotente pela propria prova** (KAM-022, revisao `0015`; desenho em [`consentimento.md`](consentimento.md)) | O mesmo botao em **duas ligacoes**, em paralelo: **uma** linha em `consent_event` e **um** `consent.recorded`. A unicidade e `(tenant_id, contact_id, purpose, evidence_hash)` e o que a torna suficiente e a composicao do resumo — o `wamid` e a hora sao **da Meta**, pelo que uma reentrega do mesmo *webhook* da o mesmo valor. Com a nossa hora, duas entregas davam duas linhas |
| **a vista `consent_actual` respeita a RLS de quem a consulta** (KAM-022) | **A primeira vista do esquema**, e o `security_invoker = true` e o que a faz correr como quem pergunta — sem ele, uma vista corre com os privilegios do **dono** e o isolamento passa a depender do `FORCE`, numa relacao onde ninguem iria procurar. Mede-se pelo caminho do modulo: o estado de B nao aparece com o contexto de A. O `verificar_vistas` do *gate* 6 exige-o a qualquer vista **sem lista de excepcoes**, e existe desde o KAM-004 sem nunca ter tido nada para ver |
| **o *append-only* da prova e um privilegio** (KAM-022) | **`42501`** num `UPDATE` e num `DELETE` em `consent_event`, e num `INSERT` em `consent_texts` — com a metade positiva a provar que o `SELECT` e o `INSERT` na prova funcionam. E o criterio 6 escrito em privilegios: uma prova de consentimento que se possa corrigir nao e prova, e quem publica uma versao do texto e operacao e nao o caminho que serve clientes |
| **a contagem de avisos sai do prefixo da chave de idempotencia** (KAM-022) | «Repete o aviso ate 2 vezes e depois encaminha a `humano`» precisa de uma contagem, e **nao ha coluna para ela no esquema**. O aviso sai com `aviso:{conversation_id}:{resumo do wamid}` (até ao KAM-466, um número) e a contagem e um `count(*)` com prefixo sobre `outbound_messages`: a mesma chave que impede o aviso de sair duas vezes diz quantas vezes saiu. So um planeador prova que ela conta isso e nada mais, e resolve-se pelo indice `(tenant_id, idempotency_key)` da `0010` |
| **a versao vigente do aviso e a que ja passou** (KAM-022) | Uma versao publicada com `vigente_desde` no futuro **nao vigora**, e e assim que um texto novo se publica antes de valer; subir a versao poe quem ja tinha consentido em `desactualizado` e obriga a re-avisar (criterio 7). E **sem versao nenhuma o gate falha fechada** — a `consent_texts` nasce vazia porque o texto esta a confirmar por parecer, e a loja fica muda em vez de tratar dados sem ter mostrado o aviso |
| **a idempotencia do onboarding sao duas unicidades, e «1 canal» sai de «1 linha»** (KAM-016, revisao `0017`; desenho em [`onboarding-canal.md`](onboarding-canal.md)) | O mesmo `(tenant_id, waba_id)` em **duas ligacoes**, em paralelo: **uma** linha em `channel_onboarding`. O `ON CONFLICT DO NOTHING` **sem alvo** e que decide, e e sem alvo de proposito — ha **duas** chaves (`(tenant_id, code_hash)` e `(tenant_id, waba_id)`) e o criterio 2 quer as duas a deduplicar; com um alvo nomeado, a repeticao do mesmo *code* noutro WABA levantava `23505` em vez de devolver a linha que la estava. E «1 canal» nao e uma propriedade do codigo: o canal cria-se na **mesma transaccao** que escreve o `channel_id` nessa linha, pelo que duas chamadas concorrentes nao podem ter as duas uma linha, logo nao podem ter as duas um canal. As duas chaves levam o `tenant_id`, pela razao da emenda 1.21 |
| **o 409 do `phone_number_id` e a unicidade a morder, e a transaccao a reverter** (KAM-016) | A `tenant_channels_phone_number_id_uq` da `0001` e **global** — sem `tenant_id` na chave — e e ela que levanta o `23505`; **nao ha `SELECT` antes do `INSERT`**, porque entre os dois cabe outro processo. O «nao altera nada» do criterio 4 nao se mede no codigo: mede-se na base **depois do `ROLLBACK`**, e a bateria conta os canais antes e depois, le o `tenant_id` da linha do dono e exige que a tentativa do outro *tenant* nao exista. O registo de auditoria escreve-se **a seguir**, numa transaccao propria — e **nao e o `audit_log`**: o dominio de `action` tem sete valores no `CHECK` da `0006`, fundida, e o *gate* 3b compara-o com o dicionario nos dois sentidos |
| **os 81 pares de transicao contra o `CHECK` e contra o *compare-and-set*** (KAM-016) | A matriz tem **dezesseis** arestas e o diagrama do `../docs/tecnica/01` §13.1 desenha onze: a diferenca e «de qualquer fase nao terminal vai-se a `falhado`», que o criterio 7 obriga — o passo 4 corre em `es_concluido` e uma saga cuja compensacao nao tem onde se registar nao compensa. A *suite* percorre os **dezesseis** pares legais contra um PostgreSQL real, poe a linha na fase de partida (o que exercita tambem o `channel_onboarding_canal_ck`, que exige `channel_id` nas seis fases do meio) e exige que a **segunda** passagem devolva **zero linhas** — e o `WHERE fase = <esperada>` do `SQL_TRANSITAR` que serializa duas transicoes concorrentes. O `desligado` do diagrama **nao** entra no dominio: e estado de `tenant_channels` e nao fase de onboarding |
| **a compensacao mede-se em tres sitios, e nao na coluna** (KAM-016) | Uma falha injectada no passo 4 — a subscricao, o que o criterio 7 nomeia — tem de deixar `0` linhas em `tenant_channels`, `0` segredos no cofre e `0` subscricoes **no WABA**, e o terceiro le-se no `GraphFalso` do KAM-024 e em mais sitio nenhum: e a razao de esta *suite* ser a unica do *gate* 8 que o monta. A coluna `recursos_criados` fica `[]`, mas uma lista vazia so prova que a lista esta vazia. A compensacao percorre a lista ao **contrario**, e isso nao e arbitrario: anular a subscricao exige o *token* em claro, pelo que revogar o *token* primeiro deixava a subscricao sem forma de ser desfeita. E **uma compensacao que falha nao esvazia a lista**: quem retomar tem de saber o que falta desfazer |
| **o *token* de cliente e o PIN nao estao em coluna nenhuma** (KAM-016) | O *dump grep* do criterio 3 e **literal**: a bateria junta `tenant_channels` e `channel_onboarding` em texto (`c.*::text`) e procura o *token*, o *code* e o PIN. O que esta na base e a referencia opaca; o que esta no cofre e o **criptograma**, e a bateria decifra-o com a KEK para provar que e o mesmo *token* — a cifra e nossa, com DEK **derivada** por *tenant* e `kid` dentro do criptograma, e e isso que a entrada `kek_token_cliente` do inventario existe para fazer. O `code` entra em `sha256` e nunca em claro: ele e trocavel por um *token*, logo e um segredo com o valor do *token* |
| **o contador `es_onboardings_7d` atravessa *tenants*, e so com `BYPASSRLS`** (KAM-016) | O tecto de dez clientes por sete dias e da **nossa app** perante a Meta e nao de uma loja (CONFIRMADO, `E1` §3), pelo que a contagem **nao leva `tenant_id`** — e com a politica `tenant_iso` o `kamba_app` contaria sempre as suas e contaria mal, o que e pior do que nao contar porque parece certo. Mede-se com dois *tenants*: duas linhas, `+2`. E mede-se a fronteira — oito dias atras nao conta, sete dias menos um minuto conta — e o lado **conservador**: o `abandonado` e o `falhado` contam, porque se um *popup* fechado consome um lugar na contagem **deles** e NAO VERIFICADO, e contar de menos custa um cliente |
| **o `kamba_app` le o onboarding e nao escreve nada** (KAM-016) | **`42501`** num `INSERT`, num `UPDATE` e num `DELETE` em `channel_onboarding` feitos como `kamba_app`, com a metade positiva a provar que o `SELECT` funciona — e e a **primeira** tabela deste esquema em que aquele papel le e nao escreve: a `message_templates` le e altera, a `events_dlq` escreve e nao le. A razao e que o onboarding e **provisionamento** e quem provisiona e o `kamba_batch` (dicionario §3.2), e as tres consequencias estao medidas: a contagem atravessa *tenants*, a compensacao **apaga** uma linha de `tenant_channels` (e `kamba_app` nao tem `DELETE` desde a `0001`), e o que protege a escrita passa a ser a falta de privilegio |

E a *suite* mede a **cobertura de `src/outbound/` por ficheiro**, contra o
limiar do estrato `restante` lido de `ci/thresholds.yaml` — e **não** o do
`critico`, por uma razão escrita na própria *suite*: o DoD do KAM-015 diz
«cobertura ≥ limiar» sem número, e alterar `ci/thresholds.yaml` pede dois
revisores. Não se alarga um ficheiro de limiares para marcar uma caixa que não
pede o número.

**Leva o `tools/meta-sim` montado**, que é a diferença face ao `tests_chr`: sem
a pasta de módulos do simulador o `import` do `GraphFalso` falha com
`ERR_MODULE_NOT_FOUND`. O `@kamba/meta-sim` é por isso uma `devDependency` do
`@kamba/core-ts`, o que fecha um **ciclo** — aceitável porque é de
desenvolvimento nos dois sentidos, e o oráculo do `pnpm list --prod` prova que
o fecho de produção de ambos é zero.

**A cobertura de `src/metering/` (KAM-023), de `src/qualidade/` (KAM-021) e de
`src/consentimento/` (KAM-022) nao se mede aqui**, e e deliberado: o
filtro da medicao e `/src/outbound/`, e o contador do *free tier* vive noutra
pasta. Mede-se no *gate* 4, onde a bateria de unidade dele corre — e essa
bateria **tambem** entra na lista desta *suite*, nao pela cobertura mas pela
**prova por mutacao**: as mutacoes em `custo.ts` e em `metricas.ts` so por ela
sao apanhadas, e declarar uma mutacao sem o seu oraculo era declarar prova que
nao existe.

**O `cliente.ts` fica fora da medição**, como o `chr/fila.ts`: a parte dele que
pode errar em silêncio — a forma do corpo, a leitura do `error.code`, o
`Retry-After` — tem bateria própria no *gate* 4 com o `fetch` por porta, e esta
*suite* usa o `GraphFalso` por porta e não passa pela chamada de rede. Medi-lo
aqui dava-lhe uma cobertura que diria só que o ensaio não abre socket.

#### A décima terceira: a passagem a humano (KAM-019)

`tests_handoff` põe o módulo da passagem — TypeScript, em
`packages/core-ts/src/hnd/` — a correr contra o PostgreSQL com a RLS ligada. O
desenho está em [`hnd.md`](hnd.md). **Os ordinais destes títulos correm um à
frente da lista desde o `tests_entrada`**, e esta secção segue a sequência deles
em vez de a corrigir a meio de outro ticket: pela lista, é a **décima segunda**.
O desvio está declarado em
[`dividas-documentais.md`](dividas-documentais.md).

A *suite* é de uma classe diferente das onze anteriores, e vale dizer qual: ela
**não corre os testes, corre a saída deles**. As cinco baterias do *gate* 4 e o
ensaio de base produzem TAP, e as cinco asserções Python lêem esse TAP —
confirmam que cada grupo apareceu, que cada teste obrigatório passou pelo nome,
e que a cobertura de cada um dos **dez** ficheiros de `src/hnd/` está acima do
limiar. É a mesma forma do `tests_outbound`, e a razão é a mesma: um *gate* que
conte testes não nota que um desapareceu.

**O que só esta *suite* prova**, porque pede um PostgreSQL verdadeiro:

- **A idempotência é da base e não do código.** Cinco `openHandoff`
  concorrentes, em **duas ligações**, deixam uma linha e fazem uma chamada ao
  provedor — e quem o garante é a chave primária `(handoff_id)` com o
  `handoff_id` **derivado** de `hash(thread_id, ordinal)`. O mesmo para a conta:
  `(tenant_id, provedor)`.
- **A mesma conta do provedor em dois *tenants* é recusada.** A
  `handoff_accounts_conta_uq UNIQUE (provedor, account_id)` devolve `23505`, e é
  o lado do isolamento que nenhuma verificação em código apanharia.
- **O `close` duplicado é *no-op* pela base.** Dois `close` em paralelo em duas
  ligações: o `WHERE status = ANY($3)` faz o segundo não casar, e as métricas
  dos dois somadas contam **uma** passagem fechada.
- **O X-03 sobre as duas tabelas novas**, incluindo a escrita: com `FORCE`, nem
  como dono da tabela se escreve na linha de outro *tenant*.
- **Uma passagem `degraded` conta no SLA.** Está tão longe de ser atendida como
  uma à espera, e esconder-lhe o atraso era mostrar um painel verde no pior caso.

A cobertura de `src/hnd/` mede-se aqui, contra o estrato **`restante`** e não o
`critico`, pela mesma razão do KAM-015: o DoD não dá número e alterar
`ci/thresholds.yaml` pede dois revisores.

**Uma bateria que o *gate* não corre é uma bateria que apodrece em silêncio**, e
isso aconteceu neste ticket: o `hnd.resposta.test.ts` nasceu, passou, e a
*suite* ficou verde **sem o correr** — o `node --test` apanhava-o pelo *glob*
`tests/hnd.*.test.ts`, e a lista de ficheiros que o CI usa, que é esta, não o
tinha. O `resposta.ts` também não estava na lista de módulos medidos, pelo que
nem a cobertura o denunciou. É por isso que as duas listas são explícitas e não
um *glob*: um *glob* nunca falha por esquecimento, e é isso que o torna pior.

#### A décima quarta: a mídia recebida (KAM-020)

`tests_media` põe o módulo da mídia — TypeScript, em
`packages/core-ts/src/med/` — a correr contra o PostgreSQL com a RLS ligada. O
desenho está em [`media.md`](media.md). Pelos ordinais destes títulos é a
décima quarta; **pela lista é a décima terceira**, e o desvio é o que a dívida
62 declara.

É da mesma classe do `tests_outbound` e do `tests_handoff` — não corre os
testes, corre a **saída** deles —, e a razão de haver um ensaio de base é a
lição mais cara do KAM-019:

> **Uma base falsa nunca lê o texto do SQL.** Ela despacha por identidade da
> constante e responde o que o ensaio quiser, pelo que **qualquer mutação do SQL
> sobrevive** — e uma mutação que nenhum teste pode matar conta como prova de
> uma garantia que não temos.

**O que só esta *suite* prova**, porque pede um PostgreSQL verdadeiro:

- **O `ON CONFLICT` da reserva sob concorrência.** Duas chamadas em **duas
  ligações**, e é a única forma de o provocar: em série a segunda nem chega ao
  `INSERT` — encontra a linha na leitura e sai pelo caminho rápido. Foi
  exactamente este o buraco que a prova por mutação encontrou no `ensureAccount`
  do KAM-019.
- **A monotonia do `WHERE estado = 'pendente'`.** Sem ele, uma segunda passagem
  reescrevia um `armazenado` já feito — com o `content_type`, o `size` e o
  `sha256` de outro objecto — ou ressuscitava um `rejeitado`.
- **A `media_assets_armazenado_ck` a recusar pelo caminho do código**, e não por
  um `INSERT` escrito à mão no teste.
- **O X-03 sobre a `media_assets`**, com o controlo positivo: com o contexto de
  A vê-se a de A, e as de B não aparecem; e uma escrita na linha de B não
  acontece, com `FORCE`, nem como dono.
- **Que nenhum URL da Meta chega à base**, percorrendo a tabela inteira
  convertida a texto, coluna a coluna (critério 3).

A cobertura de `src/med/` mede-se aqui, contra o estrato **`restante`** e não o
`critico`, pela mesma decisão escrita que a saída e o *handoff* tomaram: o DoD
do ticket diz «cobertura ≥ limiar», sem número, e alterar `ci/thresholds.yaml`
pede dois revisores.

**Não corre contra simulador nenhum, e isso é decisão e não falta.** A API de
mídia da Meta **não tem evidência nenhuma** no `E1` — nem tamanhos, nem
expiração do URL, nem o fluxo de duas etapas, nem códigos de erro —, pelo que o
`ClienteDeMidia` entra por porta e o cliente falso vive no próprio ensaio. Um
simulador dela seria uma invenção a fingir medição; e o simulador do KAM-024 não
a cobre, porque o `id` que ele põe no webhook não é servível pelos *endpoints*
de mídia.

#### A décima quinta: os modos da conversa (KAM-018)

`tests_modos` põe o módulo dos modos — TypeScript, em
`packages/core-ts/src/modos/` — a correr contra o PostgreSQL com a RLS ligada e
**cinco ligações**: três de `kamba_app`, uma de `kamba_resolver` e a do
administrador. O desenho está em [`modos-conversa.md`](modos-conversa.md). Pelos
ordinais destes títulos é a décima quinta; **pela lista é a décima quarta**, e o
desvio é o que a dívida 62 declara.

**As três ligações de `kamba_app` não são luxo**, e são a razão pela qual esta
*suite* existe: um `pg_advisory_xact_lock` só é exclusão mútua entre **sessões
diferentes**, e o `comTenant` do `tenant_guard` recusa dois usos concorrentes da
mesma ligação (`LigacaoEmUsoError`). Com uma, as duas transacções sairiam em
série pela mesma conexão e o ensaio provava que o JavaScript é sequencial.

**O que só esta *suite* prova**, porque o objecto da prova é o servidor:

- **O *lock* serializa de verdade.** A guarda pré-envio **bloqueia** à porta de
  uma transição em curso — mede-se que ela não resolveu depois de 150 ms com a
  transacção aberta — e, quando entra, vê o modo já mudado. É a metade do
  critério 8 do KAM-015 que esse ticket teve de deixar por cumprir («**Não há
  *lock***»), e é este ticket que a fecha.
- **Duas transições concorrentes deixam uma transição e um evento.** Quem decide
  é o predicado `AND antes.mode = ANY($4)` do `SQL_MUDAR_MODO` sob `FOR UPDATE`,
  não quem leu primeiro — e quem perde a corrida **não emite evento**, que é o
  que impede duas mudanças publicadas para uma transição. Em série, as duas
  chamadas davam o mesmo resultado pela razão errada.
- **As 100 intercalações do critério 3, com semente fixa e reproduzíveis.** A
  ordem de cada volta sai de um `mulberry32` com a semente escrita no ficheiro, e
  o ensaio corre as 100 **duas vezes** e compara as sequências: é essa segunda
  passagem que impede um `Math.random()` de voltar. Em todas as voltas em que o
  *echo* foi ordenado primeiro, **0 mensagens do bot saíram**.
- **O silenciamento é por conversa e não por canal.** Duas conversas do **mesmo**
  canal, uma em `dono` e outra em `bot`: a primeira suprime, a segunda passa. Com
  uma base falsa isto não prova nada; aqui prova que nada no caminho do envio
  olha para o canal.
- **0 invocações do AGR fora do modo `bot`**, com o `Chr` do KAM-014 e o
  `ResolvedorDeCanal` **verdadeiros** a ler o modo que esta bateria acabou de
  escrever, e com o controlo positivo primeiro: sem o *job* que sai em `bot`, o
  zero dos outros três não dizia nada.
- **O relógio das 24 h conta do `handoffs.opened_at` quando não houve actividade
  humana nenhuma.** É um `COALESCE` com subconsulta e um `max` sobre a tabela do
  KAM-019, e nada disso se prova sem planeador. E o caso de fronteira fica
  afirmado: sem actividade **e** sem *handoff*, a conversa **não** é pausada.
- **O privilégio da revisão `0016` existe e é por coluna.** O oposto de um teste
  de política: não se afirma que o código não escreve o modo por fora, afirma-se
  o que cada papel **consegue** — `kamba_app` escreve `mode` e
  `last_human_activity_at`, continua a não poder reescrever as quatro colunas da
  identidade da conversa, e o `kamba_resolver` não lê nem escreve conversas.
- **O X-03 sobre a `conversations`, pelo caminho deste módulo.** Com o contexto
  de A, o modo de B não se lê nem se muda — e a guarda de A sobre uma conversa de
  B **recusa** o envio em vez de o deixar passar, que é o lado seguro.
- **Que a emissão e a escrita confirmam juntas.** Com uma porta de emissão que
  levanta, a transição é desfeita: é a propriedade que o `chr/eventos.ts` **não**
  tem para o `contact.merged` e que aqui se tem, porque quem escreve o modo e
  quem emite são o mesmo papel na mesma transacção.

A cobertura de `src/modos/` mede-se aqui, contra o estrato **`critico`** e não o
`restante`, e a decisão diverge da que a saída, o *handoff* e a mídia tomaram: é
o único código que escreve `conversations.mode`, e um defeito nele não é um bug —
é o assistente a interromper uma pessoa (`docs/tecnica/01` §10.2) ou a responder
a um cliente que pediu para parar. `ci/thresholds.yaml` ganha `*/modos/*` no
`critico`, e **isso pede dois revisores que esta alteração não tem**: fica dito
aqui e na secção de verificação do ticket.

**Não corre contra simulador nenhum, e isso é desenho e não falta.** A guarda
recusa o envio **antes** de haver chamada à Meta — é o passo 3 dos sete do
`outbound/adapter.ts`, e o `SQL_ENFILEIRAR` é o passo 4 —, pelo que não há
chamada HTTP nenhuma a contar. A porta do AGR é uma interface (KAM-025) e não uma
fila.

**E o que esta *suite* não mede, por não existir:** a transição `bot→dono` por
*echo* real precisa de `smb_message_echoes`, que é coexistência (KAM-017), e a
métrica `echo_latency_ms` pede ≥ 30 *echoes* de *staging* com números +244
(R6/L6, KAM-100). Nesta bateria o gatilho `echo_do_dono` é **disparado** pelo
ensaio, que é o que a máquina expõe.

#### O AGR: a tranca por conversa e quem tem a palavra (KAM-025)

`tests_agr` é a primeira *suite* deste *gate* que é **Python puro** e que não
corre nem Node nem fila. Não é economia: o AGR é um processo Python
(`services/agr`), o consumidor da fila é um *shim* em TypeScript
([`ADR-L004`](adr/ADR-L004-fila-e-tranca-do-agr.md), Decisão 1) e a porta do AGR
é HTTP — uma fila aqui não acrescentava prova nenhuma.

O que **só aqui** se prova, e nada disto se mede com um duplo:

- **O `pg_advisory_lock` é exclusão mútua entre sessões.** Com uma ligação não
  há forma de o medir: o PostgreSQL conta as tomadas, e a segunda tomada do
  mesmo *lock* na mesma sessão é concedida de imediato. Um teste com uma ligação
  dizia «passou» sem ter medido exclusão nenhuma.
- **A tranca larga quando a ligação morre**, com um `SIGKILL` a sério num
  processo filho que a tomou. É o critério 4 do ticket e é a razão de peso da
  Decisão 2 do ADR: não há temporizador a calibrar, e um TTL em Redis expiraria
  com o dono vivo.
- **A chave desta tranca colide com a do `pg_advisory_xact_lock` dos modos**
  (KAM-018). Os dois textos são o mesmo — o `thread_id` **é**
  `tenant_id:contact_id` —, e é isso que faz uma transição de modo em curso
  travar a entrada de um turno. É uma afirmação sobre o `hashtextextended`, e só
  a base a confirma.
- **As quatro cadeias de `services/agr/src/kamba_agr/consultas.py` correm.** Uma
  base falsa compara-as por texto e nunca as interpreta, pelo que um
  `conversations.modo` em vez de `conversations.mode` passava o *gate* 4 inteiro
  e falhava no primeiro turno real.
- **O `EXISTS` sobre `handoffs` filtra pela conversa e não pelo *tenant***: se
  filtrasse só pelo *tenant*, um *handoff* aberto numa conversa fechava a porta
  a **todas** as conversas da loja, e a resposta continuava plausível.
- **O X-02:** a RLS esconde a conversa de A do contexto de B, e esconde-a também
  no `EXISTS` — um `EXISTS` que atravessasse a política dizia a B que A tem uma
  conversa com um humano. É o que justifica não haver `or 'bot'` no código:
  zero linhas e «contexto trocado» são indistinguíveis, e as duas têm de fechar
  a porta.
- **E o executor verdadeiro, duas vezes:** 20 mensagens da mesma `thread_id` em
  série, sem sobreposição e **pela ordem de chegada**, com a tranca da base; e a
  repetição de um turno com `idempotency_key = turn_id:seq` a dar 0 duplicados.

**Duas tensões entre critérios ficaram escritas em vez de resolvidas em
silêncio**, e as duas estão na *docstring* de
[`admissao.py`](../services/agr/src/kamba_agr/admissao.py): vinte mensagens
concorrentes distam muito menos de 1,5 s, pelo que a coalescência do critério 3
e as «20 em série» do critério 2 não podem valer ao mesmo tempo; e com o tecto
por *tenant* a 3 as vinte davam dezessete recusas. A leitura adoptada — que o
próprio critério 3 autoriza ao dizer «configurável» — é que os dois tectos se
desligam (`0`) para medir a propriedade da tranca, e cada um tem bateria própria.
Sem a janela a zero, um defeito na tranca ficava invisível: um turno a correr
sozinho passa o teste da serialização por não haver segundo turno nenhum.

A *suite* **não** mede «0 chamadas a `beacon.langchain.com`»: verifica que o
destino não está na *allowlist* de `services/agr/egress.yaml`, que é a
propriedade que existe hoje. A aplicação na rede é o KAM-076, e isso está dito
em [`agr.md`](agr.md) §5 em vez de ficar por dizer.

### Gate 13, a parte da pesquisa — o *eval* do `golden_search`, em aviso (KAM-199)

O alvo `make ci-13-pesquisa` corre os dois passos do critério 6 do KAM-064: o
`python db/golden_search.py ci/eval-pesquisa/relatorio.json --sem-afinacao`,
contra o PostgreSQL do *gate* (a mesma imagem por *digest*), e o
`python -m eval_search.gate verificar` contra `eval/search/baseline.json`. Sai com
1 se o nDCG@3 cair mais de 2 pontos, se o zero-result subir mais de 1, se houver
um produto citado inexistente ou um preço divergente, ou se o *dataset* ou o
fornecedor do modo híbrido não forem os da linha de base.

**Não bloqueia, e é uma decisão e não um esquecimento.** O fundador decidiu a
2026-11-16 ([ADR-L012](adr/ADR-L012-pesquisa-no-piloto.md)) que, enquanto o
*dataset* for 100% sintético, o *job* `gate-13-pesquisa` é de aviso: tem
`continue-on-error`, não entra no `needs` do agregador `gates do KAM-002` e não é
contexto exigido do *ruleset*. Não entra também no alvo `ci:`, pela mesma razão.
**A promoção a exigido volta ao fundador**, quando houver dados reais.

Três escolhas do *job*, cada uma com a razão:

- **Corre em todo o PR**, e não só nos que tocam no dicionário, nos pesos, no
  modelo, no limiar do `pg_trgm` ou no `idx.candidatos`. O critério nomeia essas
  alterações, e correr em todas é um superconjunto delas. Um filtro por caminhos
  num contexto que um dia será exigido deixa-o pendente nos PRs que não corre
  (a lacuna da opção B do anexo do KAM-064).
- **`needs: gate-6-isolamento` com `if: always()`.** O critério 6 do KAM-064 pede
  que o *job* falhe também quando falha um teste de isolamento. O *job* mede na
  mesma, e o último passo dá-lhe a falha do *gate* 6.
- **O relatório é arquivado** (`eval-pesquisa`, 90 dias), com o tempo, o custo e
  os *tokens* não resolvidos do *dataset*.

**É a parte da pesquisa do *gate* 13, e só essa.** O *eval* do agente (KAM-040),
que é o resto do *gate* 13 do §4, continua sem alvo `ci-13` e sem *job*.

**Soltar léxico de *dataset* não é este *job*.** Corre-se à mão, com o
léxico candidato: `python db/golden_search.py r.json --sem-afinacao --lexico
candidatos.jsonl`, e o `python -m eval_search.gate anexo` dá a linha do
`idx.eval_relatorio` com os termos que a corrida mediu. A revisão do KAM-199 só
deixa activar uma entrada `origem = 'dataset'` que esse relatório mediu.

### Gate G1 — as jornadas do cliente, em aviso (KAM-346)

O alvo `make ci-g1` levanta a base e a fila pelo `db/gate_bd.py` e corre a suite
`tests_jornadas`: o GWY, a entrada, o AGR (sem LLM), o HND, o *shim*, o publicador e
o consumidor de saída como processos, o Graph falso do `tools/meta-sim` e um
Chatwoot falso dentro do ensaio. Cada jornada é um contacto novo e afirma a **I1**
(cada mensagem do cliente tem saída útil — envio aceite pelo Graph ou espelho no
Chatwoot — em 60 s, *proposta*) e a **I3** (nenhuma resposta `suppressed_by_human`
fica sem substituta). A I2 e a I4 correm nas suites do código
(`modos.vivacidade.test.ts`, `test_invariantes_do_cliente.py`).

Uma jornada que falha por um defeito do produto leva `@defeito("<nome>")`: conta como
falha esperada só se falhar por uma invariante, e passa a `unexpected success` (vermelho)
quando o defeito se corrige. O *job* `gate-g1-jornadas` tem `continue-on-error`, fica
fora do `needs` do agregador, dos contextos exigidos e do `make ci`
([ADR-L016](adr/ADR-L016-jornadas-do-cliente-em-aviso.md)): uma semana a medir falsos
alarmes, e a promoção a bloqueante volta ao fundador com a medição.

#### As medições de `staging` dentro do G1 (KAM-473)

O G1 corre em **quatro partes ao mesmo tempo**, cada uma com a sua base e a sua pilha: a 1 leva as
jornadas e as medições de `COM_AS_JORNADAS` (`db/tests_jornadas/partes.py`), a 3 e a 4 as de
`NA_TERCEIRA` e `NA_QUARTA`, a 2 as outras. Só o `levantamento` corre em todas. O `make ci-g1` corre-as a seguir, e `PARTE_G1=1`, `2`, `3` ou `4` corre uma. O detalhe de
cada falha sai na hora, e não só no fim: uma suite cortada pelo limite de 1500 s guarda o que já tinha dito.

O `test_medicoes.py` corre os guiões de `tools/k3s_staging` contra uma segunda pilha
(`pilha_da_loja.py`): a loja de ensaio, o `com`, o `idx`, o `pay`, as pontes, os
consumidores de pagamentos e a volta dos lembretes. O texto dos guiões é o mesmo; o que
muda está todo no `guiao_de`, e o `kubectl` é o `kubectl_falso.py`. As flags lêem-se do
compose e do `jobs.yaml` de `staging`: ligar uma lá liga-a aqui.

**Uma medição nova de `k3s_staging` entra no mesmo PR** no `GUIOES` do `test_medicoes.py`,
ou no `SO_EM_STAGING` com a razão: as que param ou trocam um Pod, e a `conversa`, que mede o
modelo real. Sem nenhum dos dois, o primeiro ensaio falha. Entra na parte 2 sem mais nada; passa-se uma
para outra parte quando a 2 for a mais lenta.

Verde aqui **não prova** a entrega pela Meta, a resposta do modelo, o Chatwoot real, uma
instalação, a carga, o painel (só se usa o ambiente dele), nem as flags que estão nos Pods. O modelo falso barra
tudo menos uma saudação, uma pergunta por artigos e um pedido de compra, e a hora empurra-se na base, como em `staging`.

#### O que se mede em `staging`, e quando

O desenvolvimento não espera por uma medição: um ticket começa quando o código de que
depende está na `main`.

| O que o PR muda | Antes de fechar o ticket |
|---|---|
| O servidor, a instalação, os alertas, uma tarefa com hora, ou um terceiro (Meta, Chatwoot, modelo, pagamentos) | Mede-se em `staging`. Nada aqui o substitui |
| O fluxo do cliente (o `SUPERFICIES` de `tools/lint_backlog/staging.py`), ou outra coisa que o cliente lê | Funde sem esperar, e só fecha medido em `staging` (G3, decisão do fundador de 2026-12-14). A medição faz-se uma vez por lote (`k3s_staging lote`, KAM-470) |
| Só regras, painel ou base, sem nada que o cliente leia | Os testes automáticos, como até aqui: o G3 não abrange estes tickets. Uma caixa de `staging` que o ticket traga cumpre-se |

**Proposta, por decidir pelo fundador:** um ticket do fluxo do cliente cujos passos
estejam todos num guião do G1 fechava com esse guião verde no PR. O G3 fica como está
até ele responder, e a proposta leva-se com a comparação dos mesmos guiões, verdes e
vermelhos, no G1 e em `staging`.

### Gate G2 — a jornada do cliente contra o `staging` real, em aviso (KAM-351)

Não é um *job* do CI: corre contra a instalação, **no fim de cada `aplicar`** — e por isso de cada
release que o `puxar` instala —, com o `kubectl` do próprio `aplicar`; à mão, o `make jornada-staging`
manda o mesmo guião ao nó pelo `ssh`. O guião nunca lê um Secret (o *webhook* assina-se no Pod do GWY
e o HMAC do contacto calcula-se no da entrada, pelo lançador) e injecta no GWY de
`staging` *webhooks* assinados de dois contactos sintéticos e segue a conversa pela base: o
primeiro contacto com consentimento, o PARAR com «Continuar» e o pedido de humano, com a **I1** a
cada mensagem e a **I3** por contacto. A I1 de `staging` aceita a saída enviada pela Graph ou
recusada **pelo destino**, que é sintético (um número `999` e um BSUID `ZZ.` que a Meta não
atribui): nada sai para ninguém. Com esse destino o «aceite» da Graph e a reactivação do PARAR ficam **por medir** (o 100 da Graph é genérico), e o «podes testar» di-lo. No fim limpa o Chatwoot e a base, falhe ou passe. O traço leva só
identificadores. **Em aviso:** o `aplicar` diz «podes testar» só com a jornada verde e não muda o
código de saída; passá-lo a bloquear é do fundador, depois de uma semana a medir falsos alarmes.
O desenho, o limite do destino sintético e as propostas estão no bloco do
[KAM-351](../specs/EPIC-02_Canais_WhatsApp_Handoff.md).

---

## 4. Gates reservados (nenhum desde o KAM-335)

Existem no §4 e são implementados pelos tickets que criam o que eles testam.
Enquanto não têm conteúdo, ficam a **falhar**, de propósito. **Não sobra
nenhum:** o 5, o último, ganhou conteúdo com o KAM-335 (a lista fechada está no
[§2](#o-que-o-gate-5-corre-kam-335)) e foi ligado pelo fundador a 2026-12-10. O
que segue fica como regra para um *gate* futuro que o §4 nomeie antes de ter
ticket.

Não é teimosia: um *job* reservado que passasse em silêncio fazia o pipeline
parecer que cobre o que não cobre, e nada obrigaria ninguém a ligá-lo. Um *job*
vermelho com o ticket no nome é um lembrete que não se perde.

No *workflow* ficam com `continue-on-error: true` e **fora dos *required
checks***: aparecem vermelhos em cada PR e não bloqueiam o *merge*. O
registo é o [`ADR-L014`](adr/ADR-L014-gates-reservados-sem-bloquear.md), por
decisão do fundador de 2026-12-09: correm sem bloquear até o ticket que os cria os
ligar, e só os que a tabela do ADR lista.

**O 7 saiu desta lista com o KAM-007, e o 5 com o KAM-335, pelos mesmos três
passos.** Sair custa três alterações e não uma — é o detalhe em que um gate
«ligado» fica ligado a fingir:

1. o alvo `ci-7` passou a correr o `contract_diff` em vez do
   `ci_gate_reservado.py`, e entrou no alvo `ci:`;
2. ganhou **job próprio** no *workflow*, sem `continue-on-error` e com
   `fetch-depth: 0` — a comparação com o ramo principal precisa de histórico;
3. entrou no `needs:` do agregador «gates do KAM-002». Sem este terceiro passo,
   o *job* ficava verde e **ninguém o exigia**.

#### A parte dos webhooks da Meta (KAM-024)

O alvo `ci-7-meta`, que o `ci-7` chama. Três verificações, e a ordem não é
arbitrária: o *scan* primeiro, porque é o que protege um dado pessoal, e um PR
que o quebre não precisa de esperar pelos testes para o saber.

| Passo | Comando | Falha quando |
|---|---|---|
| *scan* de telefones | `meta-sim varrer $(ROOT)` | um número de forma real está num ficheiro sem entrada no inventário, **ou um a mais num ficheiro já declarado** |
| cobertura | `meta-sim cobertura` | algum dos 33 itens (16 tipos, 11 campos, 6 motivos) tem 0 *fixtures* ou 0 testes, ou há uma marca desconhecida |
| *suite* offline | `pnpm --filter @kamba/meta-sim run test` e a ida e volta no GWY | qualquer teste vermelho |

**Os códigos de saída são três e não dois**: `0` conforme, `2` há achados, `1` a
ferramenta não conseguiu correr. O terceiro existe de propósito — «0 ficheiros
lidos» **não** é «0 achados», e devolver `0` aí transformava o gate num enfeite.
É a mesma armadilha que o `lint_contagens` sob `.claude/` já mordeu uma vez
(`docs/dividas-documentais.md`, linha 44).

O *scan* confronta o repositório com o inventário de
`tools/meta-sim/src/inventario.ts`, e esse ficheiro explica porque é um
**raquete** e não uma isenção: isentar `tests/` deixava passar um número novo
dentro de um ficheiro já tolerado, que é exactamente o caso que importa. Medido
hoje: **1053 ficheiros, 86 ocorrências de forma real, 86 declaradas, 0
divergências**.

Tempo das duas suites: **24 s**, contra os ≤ 5 min que o critério 8 do KAM-024
põe como *proposta*.

A *suite* **online** — a nocturna contra o número de teste de *staging* — não
existe e não bloqueia este gate: depende de `ext:KAM-102` e do número de teste da
app Meta de *staging*. Quando existir, é de *release* (gate 15, KAM-078) e não de
PR, e uma falha da Meta ou das credenciais gera **alerta e não falso verde**.

#### A quinta verificação: os `enum` contra o dicionário (KAM-159)

O gate 7 tinha quatro verificações e passou a ter cinco. A nova,
`contract_diff dominios`, confronta o `enum` de um contrato com o **domínio
canónico** que lhe corresponde, e nasceu de um defeito que esteve dois tickets
de pé sem nenhum gate o dizer:

> O dicionário nomeava **cinco** finalidades de consentimento e os 38 contratos
> nomeavam **oito**. Cruzavam-se **numa só**, e duas que o canon declarava eram
> **impossíveis de emitir** — o `enum` era fechado e não as tinha.

Cada gate verificava o seu lado e ninguém verificava a costura: o **3b** lê os
contratos, mas o nível 1 só procura variantes **declaradas** e o nível 2 só
pergunta «este nome existe algures no §3?»; o `canon_lint/eventos.py` nunca
compara um `enum` com um domínio; e o gate 7 não consultava o dicionário.

Compara **nos dois sentidos**, e a assimetria é deliberada:

| Sentido | Alcance | Porquê |
|---|---|---|
| valor no contrato que o canon não declara | **todas** as versões | congelado não quer dizer dispensado |
| valor no canon que o contrato não tem | só a **última** versão de cada tipo | uma versão publicada está congelada (§6.6): exigir que uma `v1` cubra um domínio que cresceu depois dela seria exigir que se alterasse um contrato fundido |

Vive no gate 7 e não no 3b porque é aqui que os contratos já estão lidos e
indexados por tipo e versão. É **fail-closed** nos três sítios onde pode não
ver nada: sem dicionário, sem domínios, ou com um caminho vigiado que não bate
em contrato nenhum.

---

## 5. Excepções (*waivers*)

[`ci/waivers.yaml`](../ci/waivers.yaml) é **o** mecanismo das excepções com prazo.
Um *gate* que corre sem bloquear por decisão permanente regista-se num ADR, como os
reservados no `ADR-L014`. O KAM-067 diz
«excepção registada em ADR» e o KAM-078 diz «exige referência a ADR/aprovação»;
ambos consomem este esquema em vez de inventarem o seu.

| Campo | Obrigatório | Nota |
|---|---|---|
| `gate` | sim | **doze** aceitam: 3, **3b**, **3c**, 4, 5, 6, 7, 8, 9, 11, **14** e **18**. Os outros **oito** não (1, 2, 10, 12, 13, 15, 16 e 17), e a recusa diz a razão **desse** gate — ver abaixo. Os vinte são os dezoito do canon mais o 3b e o 3c |
| `alvo` | sim | o que exactamente se dispensa; nunca «tudo» |
| `adr_ou_aprovacao` | sim | `ADR-NNN`, `ADR-LNNN` ou `aprovacao:<quem>@<data>`. **A data é lida** (KAM-135): tem de ser real, não futura, e não pode preceder o `criado_em` em mais de 30 dias |
| `autor` | sim | a quem se pergunta |
| `razao` | sim | ≥ 40 caracteres: tem de sobreviver à saída do autor |
| `criado_em` | sim | data ISO, não futura. Obrigatório desde o **KAM-135** |
| `expira_em` | sim | data ISO, ≤ 30 dias **contados de `criado_em`** (*proposta* do KAM-002) |

Qualquer outra chave é **erro de configuração**, com código 2 (KAM-134).

**Um *waiver* expirado falha o pipeline.** Não avisa, não ignora. A alternativa
produz excepções que ninguém revisita, porque nada obriga a isso.

### Renovar não é empurrar uma data

Até ao KAM-135 o prazo contava-se de **hoje**, e não havia `criado_em`.
Consequência: bastava mexer um dígito no `expira_em` para a excepção durar mais
trinta dias — e depois mais trinta, para sempre. Era **o inverso exacto** da
propriedade que esta secção diz entregar.

Agora prolongar exige um `criado_em` novo — e, **na forma
`aprovacao:<quem>@<data>`, uma aprovação contemporânea dele**: uma aprovação
com mais de 30 dias do que a criação é recusada, pelo que renovar é pedir a
alguém que volte a aprovar.

**O que isto não verifica, e fica dito em vez de prometido.** Um `ADR-NNN` não
caduca — é uma decisão de arquitectura, e exigir um ADR novo de trinta em trinta
dias seria pedir arquitectura nova. E o `autor` não se verifica: não há estado
da versão anterior. Para a forma `ADR-NNN`, «decisão nova com dono novo» é
**convenção de revisão**, não propriedade imposta. Quem revê o *diff* é quem a
impõe.

### Os dezanove gates do canon, e a posição de cada um

Os gates que aceitam *waiver* deixaram de poder divergir do canon em silêncio.
O conjunto não se escreve à mão: o `tools/ci_waivers.py` **lê a tabela do
`specs/01` §4** e exige que cada um dos **dezanove** esteja classificado — ou
aceita, ou «não aceita, e eis porquê». Um gate novo no canon que ninguém
classificou falha o `make ci-waivers` **no dia em que nasce**, e não no dia em
que alguém precisar dele.

> **Dezanove, e não dezoito.** A primeira versão desta leitura procurava só
> dígitos, e com isso o **`3b`** — o lint de nomes canónicos, vivo desde o
> KAM-111, com *job* próprio — ficava invisível: nem aceitava *waiver* nem dizia
> porque não, e respondia a quem lho pedisse com a frase dos gates 1 e 2. Pior:
> o teste que devia detectar a divergência prendia-se a «dezoito», que era o
> número errado, e **cimentava a cegueira**. Hoje o número deriva da tabela.

| Não aceita | Porquê |
|---|---|
| 1, 2 | um *build* que não compila, ou um tipo que não verifica, corrige-se |
| 10 | SAST não tem ticket nem implementação (§7, lacuna 3): abrir-lhe a porta antes de ele existir é prometer uma excepção a um *gate* que ninguém pode correr |
| 12 | política de categorias: é lei e Termos da Meta, não qualidade de código |
| 13 | *eval golden*: o limiar **é** a baseline, e dispensá-la é movê-la sem o dizer |
| 15 | *smoke* em staging: é a última verificação antes de produção |
| 16 | aprovação humana — um *waiver* a uma aprovação humana é a aprovação a dispensar-se a si própria |
| 17 | *deploy* em produção não é uma verificação, é um acto |

**Os gates 14 e 18 entraram** porque o KAM-067 e o KAM-078 consomem este
esquema, como esta secção sempre disse — e o validador **recusava-os**. O
KAM-067 ia encontrar o mecanismo fechado, e a tentação de inventar o seu é
precisamente o que esta secção existe para evitar.

---

## 6. Autenticação

Por **OIDC** (`id-token: write`), como `docs/tecnica/08` §4.8 exige. Não há
chaves estáticas: um `grep` por referências ao cofre de segredos do GitHub nos
*workflows* devolve zero, e o gate 9 varre os próprios ficheiros do *workflow*.
Desde o KAM-067 esse `grep` deixou de ser uma frase deste documento: é a regra
`chave-estatica-no-ci`, que falha o gate 11 ([`supply-chain.md`](supply-chain.md) §7).

O `permissions` de topo é `contents: read` e cada *job* pede o mínimo que precisa.

**A verificação do *ruleset* (KAM-137) não está aqui, e é por causa desta
secção.** Comparar o *ruleset* efectivo com
[`.github/rulesets/main.json`](../.github/rulesets/main.json) exige a permissão
`administration` do GitHub, que o `GITHUB_TOKEN` das Actions não oferece; trazer
outro *token* obrigava a uma referência `secrets.*` num *workflow*, que é o que
a regra `chave-estatica-no-ci` recusa. Por isso a verificação é `make ruleset`,
corre fora deste CI, e a credencial é de **leitura**
(`administration: read`) — ver
[`adr/ADR-L003-verificacao-do-ruleset.md`](adr/ADR-L003-verificacao-do-ruleset.md).
**Nenhum ficheiro de `.github/workflows/` foi tocado por esse ticket**, e é essa
a razão pela qual o `grep` acima continua a devolver zero.

---

## 7. Lacunas do canon que este ticket encontrou

Ficam registadas porque são do canon e não deste ticket, e porque inventar-lhes
resposta seria pior do que nomeá-las:

1. **Os donos dos gates 1, 2, 3, 4 e 9 não existem em nenhum documento.**
   `specs/01` §4 não tem coluna de dono; `docs/tecnica/09` §7 só atribui seis. Os
   cinco da tabela §2 são **proposta**.
2. **O gate 5 (integração) não é reclamado por nenhum ticket.**
   `specs/EPIC-01` atribui os gates 5–8 a KAM-003, KAM-004, KAM-007 e KAM-024,
   mas nenhum dos quatro menciona o gate 5. **Fechada a 2026-12-09:** o fundador
   decidiu «Abrir ticket», e reclama-o o KAM-335.
3. **O gate 10 (SAST) não tem ticket.** O KAM-002 exclui-o explicitamente.
4. **A série `D` significa duas coisas** — decisão aberta e prazo em dias — e isso
   limita o que o gate 3 pode garantir (§3).
5. **`docs/evidencia/KAM-024.md` é citado em `specs/EPIC-02` e não existe.**
6. **Os anexos `E1`–`E5` não têm índice canónico** em nenhum dos três `INDICE.md`.
7. **O §4.1 fixa o limiar de cobertura e não a sua granularidade.** Agregado por
   estrato (o que está implementado, por ser a leitura literal) deixa passar um
   módulo pequeno sem testes; um piso por ficheiro apanha-o e fecha a porta a
   ficheiros gerados legítimos. A decisão é do canon, não deste ticket (§3,
   gate 4).
8. **O critério de *flags* de edição *enterprise*** que `docs/tecnica/09` §7
   atribui ao *gate* das licenças — `rbac`/`auth-oidc` Medusa, `enterprise/`
   Chatwoot, `ee/` Langfuse activos — não está implementado, e é dessa linha que
   a tabela §2 herda o dono do *gate* 11. Fica para o ticket que instalar esses
   componentes: hoje não há o que verificar. **Continua aberta depois do
   KAM-067**, pela mesma razão — o critério 7 desse ticket ficou por cumprir, e o
   que entrou foi o registo do que tem de ficar desligado (campo `ee` de
   `ci/supply-chain/licencas.yaml`).
9. ~~**O *gate* 9 varre a árvore, não a história do PR.**~~ **FECHADA pelo
   KAM-131.** Um segredo posto num *commit* e retirado no seguinte passava, e
   entrava no `main` com o *merge* — que é precisamente o cenário com que o §3
   justifica o *pre-commit*. O *gate* 9 corre agora **duas** passagens; o
   conjunto de *blobs* é o do intervalo do PR, as áreas permitidas aplicam-se
   com o caminho que o *blob* tinha nesse *commit*, e o `base` chega ao *gate*
   em bruto a partir do evento (§3, *gate* 9). **Fica aberta a parte que não era
   do ticket:** a decisão de subir a prioridade de P1 a P0 é do Responsável de
   Segurança com o Arquitecto de Plataforma, e não foi tomada.
10. ~~**A cobertura Node mede só os ficheiros carregados pelos testes.**~~
    **Fechada pelo KAM-132** (§3, *gate* 4): o `coverage_gate` lê do disco o
    âmbito de `ci/thresholds.yaml` e injecta a 0% o que nenhum relatório mediu,
    pelo que o denominador do lado Node cresce com TypeScript sem testes, como
    já crescia do lado Python. **A lacuna estava certa no defeito e errada na
    cura**: `--test-coverage-include` é um filtro sobre o que o V8 reportou e
    nunca vai ao disco, pelo que sozinho não move o denominador — medido no Node
    24.21.0 e confirmado no código do próprio Node. A *flag* entrou, mas para
    fazer o relatório ser igual ao âmbito — e nem para isso ficou, porque a
    inclusão retirava do relatório o ficheiro que nenhum estrato classifica. O
    que o `make coverage-node` passa é `--test-coverage-exclude`.
11. ~~**O SBOM por serviço não atravessa um `link:`.** Omite os pacotes do
    próprio *workspace* que o serviço carrega: o `services/gwy` declara
    `@kamba/core-ts`, os testes carregam-no, e não aparece no seu SBOM.~~
    **Fechada pelo KAM-133** (§3, *gate* 11). A travessia mapeia o caminho do
    `link:` de volta à chave do importador e continua dali, transitivamente e
    com visitado-é-visitado. O `services/gwy` passa de **3** para **25**
    componentes, com `@kamba/contracts`, `@kamba/core-ts` e os 22 terceiros
    instalados que o `core-ts` traz; o conjunto (`kamba.cdx.json`) fica nos
    mesmos **142**, que é a prova de que o fecho completo já estava certo — e é
    por isso que licenças e vulnerabilidades não mudaram.

    **Atravessar não chegava: a primeira versão trazia 14 componentes a mais a
    três serviços**, e a revisão adversarial independente mediu-os contra o
    próprio `pnpm`. O `pg` está resolvido como *peer* opcional no *snapshot* do
    `bullmq` **porque o `core-ts` o declara nas suas `devDependencies`** — o
    grupo excluído um nível acima a voltar a entrar um nível abaixo. A
    travessia passou a ler os *peers* opcionais de `packages:` e a não os
    seguir, e é agora confrontada com
    `pnpm --filter <alvo> list --prod --depth Infinity` nos sete importadores
    (`tools/sbom/tests/test_oraculo_pnpm.py`).

    **E a classe fica fechada, não só o caso npm.** Eram três formas da mesma
    ligação, e só uma estava no enunciado: (a) o `link:` de `importers:`; (b) um
    importador escrito `packages/contracts: {}`, que o leitor nem registava como
    importador — o `@kamba/contracts` não entrava no SBOM de nenhum dos quatro
    serviços que o declaram, e não se via porque, sem travessia de `link:`, nada
    procurava o destino; e (c) o lado **Python**, onde o
    `services/agr/pyproject.toml` nomeia `kamba-core` em
    `[project].dependencies` — não é instalação editável, que não existe neste
    repositório, mas é a mesma declaração e tinha o mesmo defeito. Varridos os
    outros leitores de `pnpm-lock.yaml`: o `tools/lint_arch/manifests.py` lê o
    `specifier` e não faz fecho por alvo, pelo que não tem esta forma.
12. ~~**Sete chaves de `ci/*.yaml` que nenhum código lê**~~ — **fechada pelo
    KAM-134**, e eram **oito**: a `desconhecidas.razao` não estava em lista
    nenhuma. Todas passaram a **comentário**, nenhuma a ser lida, e a escolha é
    a mesma oito vezes pela mesma razão: todas descrevem ou uma **regra de
    bloqueio** (o arredondamento da cobertura, a política de licenças não
    determinadas) ou uma **semântica** (as expressões SPDX, o intervalo da
    série `D`). Nenhuma é parâmetro de operação, e uma regra de bloqueio
    configurável deixa de ser uma regra. A razão de cada uma está escrita no
    `ci/*.yaml` respectivo.

    **E a classe fica fechada, não só as oito:** os **catorze** leitores de
    `ci/*.yaml` — e não os seis que o ticket nomeava — recusam agora uma chave
    que não conheçam, com **código 2**, por nível, com o conjunto aceite na
    mensagem. O mecanismo é um só, `kamba_yaml.exigir_chaves`; eram **quatro**
    implementações da mesma ideia (`canon_lint`, `supply_chain/imagens`,
    `supply_chain/licencas`, e a que o ticket mandava escrever de novo).
    Um teste confronta, por ficheiro, as chaves presentes com as que o leitor
    declara — é o que impede uma chave nova de nascer não lida.
13. ~~**O validador de *waivers* aceita o que não devia**~~ — **fechada por
    dois tickets.** As «chaves desconhecidas em silêncio» pelo **KAM-134**, com
    o mecanismo partilhado, que é o que o Contexto dele previa e a razão de ele
    bloquear o seguinte. As outras três pelo **KAM-135**: a data dentro de
    `adr_ou_aprovacao` passou a ser lida (um `@9999-99-99` satisfazia a
    exigência de «aprovação registada» do `specs/01` §4 sem registar nada); o
    `criado_em` é obrigatório e o prazo conta-se **dele**, pelo que renovar
    deixou de ser um *diff* de um caractere; e os *gates* **14** e **18**
    entraram, que esta secção sempre disse consumirem o esquema e que o
    validador recusava.

    **E a classe fica fechada, não só os quatro:** o conjunto de *gates*
    deriva agora da tabela do `specs/01` §4 e exige que os dezanove estejam
    classificados. Um *gate* novo no canon sem posição falha o
    `make ci-waivers` no dia em que nasce.
14. ~~**O `tools/kamba_yaml.py` tem dois erros de leitura silenciosos:** um `>-`
    como primeira chave de um item de lista engole as chaves seguintes, e um
    item de lista não citado que contenha `:` torna-se um mapa. O módulo
    argumenta que a recusa larga é o que o torna confiável, e estes dois casos
    são o contrário disso.~~ **Fechada pelo KAM-136.** O caso 1 passou a
    **ler-se correctamente** — o defeito era a indentação do pai passada à
    dobra, não uma regra em falta — e o caso 2 passou a **ler-se como cadeia**,
    porque o YAML exige `:` seguido de espaço ou fim de linha para separar
    chave de valor. A varredura classificou **101** construções contra o leitor
    anterior e fechou **56** leituras silenciosas, 46 delas por recusa: `>` e
    `>+` lidos como `>-`; `#` e linha vazia dentro de um escalar dobrado **em
    qualquer posição, incluindo antes da primeira linha de conteúdo**;
    indentação irregular dentro da dobra; aspa aberta e não fechada; escalares
    que parecem número e não são inteiro decimal (incluindo `017` e `0644`,
    octais em YAML 1.1 e decimais em 1.2, e `1:30`, sexagesimal em 1.1);
    escalares ambíguos como booleano ou nulo; caracteres de controlo; `NEL` e
    `U+2028` como quebras de linha; e um escalar não citado com `: `, que o
    YAML também recusa. Cinco recusas que recusavam **de mais** passaram a
    ler-se: o BOM UTF-8, o `---` de um documento único, um `---` indentado
    dentro de um escalar dobrado e `[ ]`. O *docstring* do módulo passa a listar
    o que recusa, e **cada linha da lista tem um teste** — duas estavam falsas
    na primeira versão. A estrutura lida dos 22 ficheiros reais é a mesma antes
    e depois, campo a campo (2 221 campos folha, 0 divergências), provado por um
    teste permanente que usa a cópia congelada do leitor anterior como oráculo
    (`tools/lint_arch/tests/leitor_antes_do_kam136.py`). O `ci_waivers` e o
    `supply_chain egress` — os dois únicos dos dez consumidores que reportavam
    uma recusa do leitor como achado, e portanto dispensável por *waiver* —
    passam a devolver 2. Evidência em
    [`evidencia/KAM-136.md`](evidencia/KAM-136.md); revisão adversarial em
    [`ANALISE-12`](analises/ANALISE-12-KAM-136-leitor-de-yaml.md), que
    encontrou um bloqueador da mesma família do caso 1 e outro no `egress` que
    a primeira versão da evidência dava por conforme. **Fica aberto o que o
    ticket deixou fora:** o repositório tem **três** leitores de subconjunto de
    YAML — este, `tools/canon_lint/yamlreg.py` e
    `tools/secrets_inventory/yamlsubset.py` — e só o primeiro foi varrido
    (lacuna 22).
15. ~~**O *ruleset* não tem quem o verifique.** Está espelhado em
    [`.github/rulesets/main.json`](../.github/rulesets/main.json), e o espelho
    não é aplicado por nada: fechar a volta precisa de um *token* com
    `administration: write`, que o CA deste ticket proíbe («sem chaves
    estáticas»).~~ **Fechada pelo KAM-137 na metade que se podia fechar — a
    detecção —, e a lacuna estava errada numa coisa: comparar não precisa de
    `administration: write`, precisa de `administration: read`.** É essa a
    decisão, registada em
    [`adr/ADR-L003-verificacao-do-ruleset.md`](adr/ADR-L003-verificacao-do-ruleset.md):
    só detecção, com um *token* de leitura, que compara e nunca aplica — e o
    módulo só faz `GET`, com uma guarda de máquina que varre todos os seus
    módulos e recusa verbos de escrita em literais, `--method`/`-X`, comandos
    do sistema, `subprocess` fora de `gh api` e pedidos com corpo (o que essa
    guarda **não** garante está escrito nela). O `make ruleset` compara os seis
    campos de política, com `bypass_actors` vazio e os sete contextos nomeados,
    e sai **2** quando não consegue ler — `403`, sem `gh`, API em baixo — pela
    mesma regra que o *gate* 11 aplica à OSV. Os campos voláteis ignorados
    estão nomeados um a um em `tools/ruleset_check/comparador.py`.

    **Corre sobre uma lista de alvos, e não sobre um repositório.** O espelho
    viaja na árvore que é empurrada para os **dois** repositórios, e a primeira
    versão nomeava só o privado: corrida de um clone do público, lia o
    *ruleset* do privado, imprimia «conforme» e saía 0 de dentro de um
    repositório sem protecção nenhuma. Agora [`../ci/ruleset.yaml`](../ci/ruleset.yaml)
    declara um alvo por repositório, resolve o *ruleset* pelo `name` do
    espelho, e **um repositório sem *ruleset* nenhum é vermelho** — saída 1,
    `repositorio-sem-ruleset`, porque a leitura correu e a resposta foi que a
    política não está aplicada ali.

    **O que fica por fechar, e é metade:** isto **não é um *gate* de PR** e não
    corre no CI deste repositório. A API dos *rulesets* exige a permissão
    `administration`, que o `GITHUB_TOKEN` das Actions não tem, e qualquer outro
    *token* obrigaria a uma referência `secrets.*` num *workflow* — que é
    exactamente o que a regra `chave-estatica-no-ci` deste documento recusa
    (§6). **A divergência é detectada quando alguém corre a verificação, e não
    quando acontece**, e montar a execução periódica exige um contexto fora
    destas Actions que não existe. Fica como **lacuna 28**. E uma segunda coisa
    ficou por fechar, nomeada ao medir: à data da entrega deste ticket, o
    `albinoJimy/kamba-plataforma`, onde os PR são abertos, **não tinha *ruleset*
    nenhum** — lacuna 29, com alvo declarado e com a verificação a dar vermelho
    por causa dela. **Deixou de ser verdade a 2026-10-18**, quando o fundador
    criou lá o *ruleset* (`id` 25359475): o vermelho daquele alvo é agora
    `[parametro-divergente]` e não `repositorio-sem-ruleset`, e a lacuna 29 tem
    a medição. Esta frase ficou em presente quase três semanas depois de caducar,
    **cinco linhas acima da lacuna que a corrigiu** — é a quarta superfície da
    mesma afirmação, e foi a revisão adversarial a apanhá-la.
16. **Nenhum PR tem revisão humana imposta por máquina.** O *ruleset* exigia uma
    aprovação, e com um só contribuidor a regra não podia ser satisfeita: o
    GitHub não deixa o autor aprovar o próprio PR. O fundador baixou-a para 0
    para fundir o KAM-002. O DoD continua a pedir revisor e as caixas ficam por
    marcar nos tickets, mas nada bloqueia o *merge* sem ela. **Volta a 1 com o
    segundo contribuidor** (`.github/rulesets/README.md`).
17. **O *gate* 3b bloqueia pelo *job* de resumo, não por nome próprio.** Está
    nos `needs` de `gates do KAM-002`, que é *required check*; o contexto
    `gate 3b — nomes canonicos` **não** foi acrescentado ao *ruleset*, porque
    isso é uma alteração de configuração do repositório que este ticket não
    fez. O efeito é o mesmo do *gate* 8, que também só bloqueia pelo resumo.
    Desde o KAM-137 o estado é **visível** — acrescentar o contexto só ao
    ficheiro põe o `make ruleset` vermelho com `contexto-so-no-ficheiro`, e foi
    assim que o caso (b) desse ticket se demonstrou —, mas visível não é
    aplicado: continua a ser o fundador a acrescentá-lo no GitHub, se o quiser.
    **O *gate* 3c (KAM-138) entrou pelo mesmo caminho e pela mesma razão**,
    embora o seu DoD peça o contexto próprio: escrevê-lo no `main.json` sem o
    aplicar tornaria o espelho **falso**, que é pior do que a lacuna. A caixa
    fica por marcar nesse ticket.
18. **Duas das doze divergências do KAM-111 não têm forma de nome** (D-07, o
    gatilho do *provisioning*; D-09, a retenção de `assistant_queries`) e o
    *gate* 3b não as vê. O critério de aceitação pede doze *fixtures*; há dez.
    Não se inventaram duas para a conta fechar; a decisão é do KAM-141.
19. **O dicionário tem uma contradição que o *gate* imprime em cada execução**
    (`manual_max_minor` nas duas colunas da mesma linha) e não lista `currency`
    no §3. Ver [`docs/nomes-canonicos.md`](nomes-canonicos.md) §7, com mais
    sete achados do mesmo género. Ticket: KAM-141.
20. **O nível 2 do *gate* 3b não sabe o tipo de um nome.** Tabelas, colunas,
    valores, campos e parâmetros partilham um conjunto: `estado` é aceite como
    coluna de qualquer tabela. Medido com 77 nomes plausivelmente errados: 37
    (48%) passam como coluna, 0 como evento, *tool* ou papel — eram 51 (66%) em
    qualquer posição antes da revisão adversarial. Fechar o resto pede que o
    dicionário diga o tipo de cada nome (KAM-141).
21. **O *gate* 3b tem um prazo dentro: a 2026-11-11 fica vermelho** em `main` e
    em todos os PR se as 19 dívidas de `ci/canon-allow.yaml` não tiverem sido
    pagas. É deliberado e tem dono: KAM-139.
22. ~~**Há três leitores de subconjunto de YAML, e o KAM-136 varreu um.** O
    `tools/kamba_yaml.py` (os `ci/*.yaml`, `canon/*.yaml`, `tools/blocklist.yaml`
    e os `egress.yaml`), o `tools/canon_lint/yamlreg.py` (estilo de fluxo, que o
    primeiro recusa de propósito) e o `tools/secrets_inventory/yamlsubset.py`
    (`ops/secrets-inventory.yaml`, que o primeiro também recusa). Cada um tem a
    sua razão escrita e nenhum é redundante, mas **a varredura de leituras
    silenciosas do KAM-136 cobriu só o primeiro** — e dos 101 casos que ela
    classificou, 56 liam mal sem o dizer. Os outros dois leem limiares,
    excepções e o inventário de segredos. O `yamlsubset.py` cita ainda
    `tools/lint_arch/yamlmini.py`, que já não existe (passou a
    `tools/kamba_yaml.py`). Precisa de ticket.~~ **Fechada pelo KAM-148.** Os
    outros dois leitores foram varridos com o método do KAM-136 — cada
    construção corrida contra uma cópia congelada do leitor anterior **e** contra
    o actual, e classificada pela diferença — e a mesma classe de defeito estava
    nos dois: **240 construções** classificadas (131 no `yamlreg`, 109 no
    `yamlsubset`) e **110 leituras silenciosas fechadas**, 96 por recusa e 14 por
    leitura correcta, mais duas recusas que recusavam de mais e passaram a ler. As piores eram uma **chave de topo repetida** no
    `yamlsubset`, que calava a primeira sem dizer nada — no inventário de
    segredos, uma entrada que desaparece — o `chave:valor` sem espaço, que
    virava um mapa (o caso 2 do KAM-136, vivo ali), o `split(",")` que partia
    `["x, y", z]` em três itens, e o `FALSE` lido como a cadeia `"FALSE"`, que é
    **verdadeira** em Python. O que se interpreta e o que se recusa está escrito
    caso a caso no bloco do ticket e em
    [`ANALISE-13`](analises/ANALISE-13-KAM-148-leitores-de-yaml.md); a decisão
    foi a mesma do KAM-136 em tudo menos onde o corpus a mudava, e essas
    divergências estão justificadas. O *docstring* de cada leitor passa a listar
    o que recusa, com um teste por linha, e o do `yamlsubset` deixa de citar o
    `tools/lint_arch/yamlmini.py` (linha 16 de
    [`dividas-documentais.md`](dividas-documentais.md), paga). A equivalência
    campo a campo está provada por teste permanente, com a cópia congelada como
    oráculo e o corpus descoberto por *glob*: **0 divergências** em 525 campos
    folha: 418 do `ops/secrets-inventory.yaml`, 50 nas quatro *fixtures* da
    superfície 3 e 57 nos dois manifestos de `docs/tecnica/02` §5.1, lidos do
    próprio documento — a forma que o EPIC-03 vai escrever, e a prova de que
    nenhuma recusa nova lhe toca.
    **O que ficou dito, e não fechado:** à data do KAM-148 o `registry/` não
    tinha ficheiro de produção nenhum — o conteúdo era do EPIC-03 — pelo que o
    corpus real do `yamlreg` eram quatro *fixtures*. O KAM-009 pôs lá o
    primeiro (`registry/plans.yaml`, a forma dos planos), e ele é lido por este
    leitor em cada execução do *gate*; o primeiro manifesto entra na equivalência
    sem se alterar uma linha, e é por isso que corrigir o leitor **antes** dele
    era o momento mais barato. Os três leitores continuam três: fundi-los, ou
    adoptar uma biblioteca de YAML, contraria a razão de existir dos três (o
    *gate* 9 e o *hook* de *pre-commit* correm antes de qualquer instalação).
23. **O `LF` do Node conta linhas de comentário e linhas vazias; o do
    `coverage.py` conta instruções.** São duas definições de «linha coberta» no
    mesmo número agregado, e a do Node **infla** a cobertura de código muito
    comentado — que é a norma deste repositório. Medido no KAM-132:
    `packages/core-ts/src/storage/motor.ts`, que é só tipos e comentários, sai
    `67/67` depois de ser carregado, e `src/identity/chaves.ts` sai `235/407`
    contando os 407 como linhas do ficheiro. O KAM-132 igualou o **universo**
    medido; igualar a **definição de linha** é outra coisa, obriga a escolher
    uma das duas para os dois lados, e não tem ticket.
24. **Um `.ts` que nenhum estrato classifica continua invisível.** A regra
    «medido e não classificado falha o *gate*» é sobre o que foi medido; um
    ficheiro fora de `services/*/src/**`, `packages/*/src/**` e `libs/*/src/**`
    — uma pasta `apps/` nova, por exemplo — não é medido nem injectado, e
    nenhum *gate* o diz. O KAM-132 não o fechou porque fechá-lo é decidir que
    todo o `.ts` do repositório tem cobertura exigida, que é a mesma classe de
    decisão da lacuna 7 e não é deste ticket.
25. ~~**Do lado Python, `services/agr/src/` não é medido por nenhum alvo.**~~
    **Fechada pelo KAM-151** (§3, *gate* 4): o `make coverage-python` ganhou um
    terceiro `coverage run --source=services/agr/src` que corre a *suite* de
    `services/agr/tests/` — a que já existia — e funde o LCOV com os outros. A
    lacuna estava certa no defeito e certa na cura: a via do KAM-132 (injectar
    do disco a 0%) não serve para `.py`, porque exigiria contar **instruções**,
    que é a régua do `coverage.py` e não o número de linhas do ficheiro.
    **O que faltava não eram os testes, era a medição**: os três ficheiros já
    estavam exercitados, e medi-los deu **93%** (29/31 instruções) — o estrato
    `restante` **não se moveu**, e o que conta é o delta, que não depende da
    árvore: **+29** no numerador, **+31** no denominador, **+3** ficheiros no
    estrato. Medido duas vezes, por o `main` ter andado entre uma e outra:
    91% → 91% (9652/10526 → 9681/10557) em `f4c7e3d`, e 92% → 92%
    (9880/10730 → 9909/10761) na árvore que funde. **As 31 são instruções e não
    linhas de ficheiro** (os três ficheiros têm 77 linhas): é a régua do
    `coverage.py`, e é a razão pela qual a lacuna 23 continua aberta.
    O que o ticket acrescentou de novo, e que a lacuna não pedia, é o **gate da
    própria cablagem**:
    `tools/lint_arch/tests/test_makefile.py::TestCoberturaPythonMedeOAmbito`
    lê o âmbito do `ci/thresholds.yaml` e falha quando uma pasta de `.py` do
    âmbito não tem `--source=` que a meça — sem isso, a próxima pasta repetia a
    lacuna em silêncio. **Fica aberto o que o ticket deixou fora:**
    as duas instruções não cobertas são o corpo de
    `kamba_agr.create_app()`, a fachada de importação tardia que existe para
    `meta` ser legível sem Starlette instalado e que nenhum teste chama —
    os testes importam `kamba_agr.app.create_app` directamente (nomeado em
    [`evidencia/KAM-151.md`](evidencia/KAM-151.md) §2 e §6). E **a lacuna 26**,
    que este ticket destapou ao fechar esta: o `.py` medido a 0% faz o número
    descer e não sai nomeado no relatório.

26. **Um `.py` medido a 0% não sai nomeado no relatório do *gate*.** Do lado
    Node, um ficheiro do âmbito que nenhum teste carrega entra por **injecção**,
    e o `coverage_gate` imprime-o pelo nome — é o que faz uma descida da
    percentagem ser accionável. Do lado Python o ficheiro entra por **medição**,
    não passa pela lista `injectados`, e o achado de estrato abaixo do limiar
    imprime a percentagem, a fracção e a contagem de ficheiros, nunca os nomes:
    quem vê o *gate* vermelho sabe que o estrato desceu e não sabe por causa de
    quê. Medido no KAM-151: um módulo de 840 instruções sem testes em
    `services/agr/src/` leva o `restante` de 91% para 84% e **não aparece** na
    saída, onde só os três `.ts` injectados saem nomeados. Destapada ao fechar a
    lacuna 25 — uma versão do KAM-151 afirmou o contrário, por ter copiado a
    frase do caso Node do §3. Não se fecha aí porque nomear o que foi medido é
    mexer no relatório para **todos** os estratos e nas duas linguagens, e é
    decisão do dono do *gate* 4, não cablagem de um alvo.
27. **Os diagramas Mermaid nao sao verificados por *gate* nenhum.** O KAM-140
    entregou o `make mermaid`, que corre `mermaid.parse` a serio sobre os **49**
    blocos de `docs/tecnica/`, `docs/` e `specs/` — e passa. Mas nao ha *job*
    que o corra: um diagrama partido entra em `main` na mesma. Nao se fechou ai
    por duas razoes medidas, e nenhuma delas e o tamanho. Primeira: os *jobs* do
    *gate* 3 e do 3b **nao tem Node**, de proposito (`docs/adr/ADR-L001-toolchain.md`),
    e e nesses que um lint de documentos cairia. Segunda: o `mermaid` nao e
    dependencia deste repositorio, e po-lo no `pnpm-lock.yaml` arrasta uma arvore
    grande de terceiros para o SBOM e para o veredicto de licencas do *gate* 11,
    para uma ferramenta que nao vai para producao — por isso corre num contentor
    com a imagem do `.node-version` fixada por *digest*. Pendurar o alvo num
    *job* que ja tenha `preparar` (o *gate* 2, por exemplo) e a via natural, e e
    decisao do dono do *gate*. Ate la, corre-se a mao.
28. **A verificação do *ruleset* não é um *gate* e não tem agendamento.** O
    KAM-137 entregou a detecção (`make ruleset`) e deixou-a a correr à mão: uma
    divergência aparece quando alguém olha, e não quando acontece. As duas
    razões estão medidas na lacuna 15 e em
    [`adr/ADR-L003-verificacao-do-ruleset.md`](adr/ADR-L003-verificacao-do-ruleset.md)
    — a permissão `administration` não existe no `GITHUB_TOKEN` das Actions, e
    trazer outro *token* para um *workflow* é a chave estática que o §6 proíbe.
    Fechá-la exige um contexto de execução fora destas Actions, que hoje não
    existe. É também a razão por que a **subida a uma GitHub App com escrita**
    continua escrita como caminho de evolução e não como rejeição: o §6 do ADR
    tem os três gatilhos. Precisa de ticket.
29. **O *ruleset* do `albinoJimy/kamba-plataforma` existe, e diverge num
    parâmetro.** A lacuna nasceu pior do que está. Medido a 2026-10-18,
    `gh api repos/albinoJimy/kamba-plataforma/rules/branches/main` devolvia
    `[]`, e o mesmo comando no `albinoJimy/kamba` devolvia
    `["pull_request","required_status_checks","deletion","non_fast_forward"]`:
    o repositório **público**, que é onde os PR são abertos, não tinha nenhuma
    das protecções que este documento descreve — nem PR obrigatório, nem
    *required checks*, nem protecção contra apagar ou reescrever `main`. **O
    fundador criou lá a cópia do *ruleset* do privado nesse mesmo dia** (`id`
    **25359475**, `created_at` 2026-10-18 22:51, `updated_at` 2026-10-19 09:27),
    e criá-lo era acto dele — o KAM-137 estava impedido de alterar *rulesets*.
    O que o KAM-137 fez foi pôr o repositório na lista de alvos de
    [`../ci/ruleset.yaml`](../ci/ruleset.yaml), para a lacuna deixar de depender
    de alguém se lembrar dela.

    **Medido de novo a 2026-11-07**, já com o `id` escrito na lista de alvos: os
    **sete** contextos exigidos, `bypass_actors` **vazio**, `enforcement:
    active`, `conditions`, `name`, `target` e as quatro regras são
    **exactamente** os do espelho nos dois repositórios. Fica **uma**
    divergência, e é por ela que o `make ruleset` sai **1**:
    `rules.pull_request.require_extra_approval_for_unattributed_changes` está a
    `true` no espelho e no privado, e a **`false`** no público. **O lado fraco
    está no repositório que importa** — e com `required_approving_review_count`
    a 0 nos dois (lacuna 16), é hoje o único parâmetro do bloco `pull_request`
    em que os dois alvos não dizem o mesmo. **Fechá-la é acto do fundador**, por
    um dos dois sentidos do [`README.md`](../.github/rulesets/README.md) do
    *ruleset*: repor o GitHub, ou actualizar o espelho se o `false` foi
    deliberado. **O que não se faz é baixar o espelho para calar o vermelho.**

    **E escrever o `id` não era arrumação.** Sem ele a verificação resolve o
    *ruleset* pelo `name`, e um `delete`+`create` ficava invisível — nome igual,
    `id` diferente, e `main` sem protecção entre as duas operações. Ficou escrito
    a 2026-11-07, e o `README.md` do *ruleset* passa a ter os **dois** `id`, com
    um teste a exigir que os dois conjuntos coincidam: um `id` escrito só num dos
    sítios põe o *gate* 4 vermelho.

    **Vale registar como esta lacuna quase se tornou pior do que era.** A
    primeira versão do KAM-137 nomeava um repositório só, e o espelho
    `.github/rulesets/main.json` descrevia o `kamba` enquanto viajava na árvore
    do `kamba-plataforma`. Corrida de um clone do público, a verificação dizia
    «conforme» — uma máquina a certificar a protecção de um repositório que não
    tinha nenhuma. Foi a revisão adversarial independente a apanhá-lo, e é o
    caso-tipo do que o §1 deste documento chama um *gate* que mente.
30. **A verificação do título do PR existe, corre, morde — e não bloqueia.** O
    KAM-164 acrescentou
    [`titulo-do-pr.yaml`](../.github/workflows/titulo-do-pr.yaml), que recusa um
    título de PR fora de `tipo(KAM-NNN): descrição` — a forma que fica no `main`
    como assunto do *squash* quando o PR traz mais do que um *commit*. O contexto
    chama-se **`titulo do PR — forma convencional`** e **não** está nos
    `required_status_checks` do *ruleset* nem no espelho
    [`main.json`](../.github/rulesets/main.json), pela razão da lacuna 17: um
    contexto escrito só no espelho põe o `make ruleset` vermelho com
    `contexto-so-no-ficheiro` e torna o espelho **falso**, que é pior do que a
    lacuna; e aplicá-lo no GitHub precisa de `administration: write`, que o
    `GITHUB_TOKEN` das Actions não tem (lacuna 28 e
    [`adr/ADR-L003`](adr/ADR-L003-verificacao-do-ruleset.md) §6). Ao contrário
    dos *gates* 3b, 3c, 6, 7 e 8, **não bloqueia pelo *job* de resumo**: vive em
    *workflow* próprio e não nos `needs` de `gates do KAM-002`, porque precisa de
    `types: [edited]` — o título muda sem o ramo mudar — e pôr esse `type` no
    `ci.yaml` faria os doze *jobs* bloqueantes correrem a cada emenda de título
    ou de descrição. O que fica em risco enquanto o contexto não for exigido é
    exactamente o que a `vigia` demonstra (e o *gate* 5 demonstrou até o KAM-335
    o ligar): um *job* vermelho que não impede fusão nenhuma. **Fechá-la é acto do fundador** —
    acrescentar o contexto aos dois alvos de
    [`../ci/ruleset.yaml`](../ci/ruleset.yaml) e ao espelho, no mesmo movimento.
    A caixa do critério 4 do KAM-164 fica por marcar.

31. **A coerência interna de um bloco de ticket não é verificada por nada, e o
    *lint* que a verifica entrega-se sem portão.** Um bloco diz **duas vezes** se
    um critério está cumprido — na lista de caixas (`- [ ]` / `- [x]`) e na
    coluna `Estado` da tabela de verificação — e as duas podem discordar. Medido
    duas vezes numa semana: o KAM-082 abriu com quatro linhas `marcada` e
    **zero** `- [x]` em doze, e antes dele um bloco **fundiu** com «1 erro de
    conteúdo» na caixa e «3» na prosa do mesmo bloco. O KAM-183 traz o
    `tools/lint_bloco` (alvo `make bloco-lint`), que as compara **par a par** —
    uma troca entre duas caixas deixa o total igual — e que dá **0 achados** na
    árvore com as oito dispensas declaradas em
    [`../ci/bloco-allow.yaml`](../ci/bloco-allow.yaml). **Não está em *job*
    nenhum**, pela razão da lacuna 29 e do `obs_lint` do KAM-080: um *job* novo
    acrescenta contexto exigido ao *ruleset* e ao agregador «gates do KAM-002»,
    e uma linha num alvo que já corre muda o **critério** de um portão que já
    bloqueia. Para ligar é **uma linha** no `ci-3`, escrita em
    [`lint-bloco.md`](lint-bloco.md) §7. **E não cobre o escape que custou a
    fusão:** a comparação dos **números** dentro de uma caixa com os da prosa
    alarma em **74%** dos pares com números (140 de 188, em 407 pares; o número sai de `python tools/lint_bloco/medir.py`, que está no repositório porque a primeira versão citava **25%** de um *script* que desapareceu), porque a caixa de um
    critério traz referências de secção e versões que a célula de evidência não
    repete — fica devolvida com a medição, e o que falta para a fazer é uma
    convenção declarada, que é canon. **Fechá-la é acto do fundador**, nas duas
    metades.

> As lacunas 9 a 14 vêm da revisão adversarial, e cada uma está reproduzida com
> um comando em [`ANALISE-02`](analises/ANALISE-02-KAM-002-pipeline-ci.md).
> Não se corrigiram no KAM-002 porque são trabalho com medição própria, não
> porque sejam pequenas — e deixá-las sem nome seria o defeito que este documento
> existe para não ter. A **9** está fechada (KAM-131); as outras cinco são
> KAM-132 a KAM-136.

---

## 8. Demonstração: 6 PRs vermelhos, 6 bloqueios

O critério de aceitação pede prova por execução, e não por leitura: «um PR sem
eles verdes não faz *merge* (verificado por um PR de teste deliberadamente
vermelho por *gate*: 6 PR, 6 bloqueios)». Correu-se sobre o *ruleset* `main:
gates fail-closed do KAM-002` (id 24879081), que exige os seis *gates* activos,
uma aprovação, e proíbe `deletion` e `non_fast_forward`. (A aprovação exigida passou a 0 depois desta demonstração — §7, lacuna 16.)

| PR | Quebra introduzida | *Gate* que falhou | Outros *gates* |
|---|---|---|---|
| #5 | `export const porta: number = "isto nao e um numero"` | 2 — lint e tipos | os cinco verdes |
| #6 | documento a citar `KAM-999`, que não existe no *backlog* | 3 — referências cruzadas | os cinco verdes |
| #7 | módulo de ~450 declarações sem teste nenhum | 4 — unit e cobertura (66%, mínimo 75%) | os cinco verdes |
| #8 | `export const apiKey = "K7mQ…"` com forma de chave de API | 9 — segredos | os cinco verdes |
| #9 | dependência `zod` no `package.json` e fora do *lockfile* | 1 — build | **2, 4 e 11 também** |
| #10 | `PSF-2.0` retirado da *allowlist* (torna `typing-extensions` proibida) | 11 — SCA, licenças, vulnerabilidades e SBOM | os cinco verdes |
| #4 | nenhuma (o próprio KAM-002) | nenhum | **os seis verdes** |

Três coisas que esta tabela diz e que vale a pena não deixar implícitas:

**O PR #9 arrasta três *gates*, e isso está correcto.** O *gate* 1 é
`pnpm install --frozen-lockfile`; quando falha não há `node_modules`, e os
*gates* 2 (`tsc`), 4 (`node --test`) e 11 (lê as licenças do disco) não têm com
que correr. Um *gate* que passasse sem dependências instaladas é que seria
defeito. A cascata é consequência da ordem de dependências do *workflow*, não
imprecisão da atribuição.

**O PR #7 passou à primeira tentativa, e o *gate* estava certo.** A primeira
versão acrescentou 21 linhas sem cobertura: o estrato `restante` foi de 79,4%
para 79,1% e o *gate* 4 passou, porque o limiar do §4.1 é agregado por estrato
(§3, *gate* 4). A demonstração estava fraca, não o *gate*; reforçada para ~450
declarações, o estrato caiu para 66% e o *gate* ficou vermelho. Fica escrito
porque é a parte da demonstração que ensina algo: **um *gate* pode passar pela
razão certa e ainda assim deixar uma demonstração sem valor.**

**Os *gates* 5–8 aparecem vermelhos nos sete PRs** (à data desta demonstração o 8 ainda era reservado; passou a activo com o KAM-003), por desenho (§4): são
`continue-on-error` e não estão nos *required checks*, pelo que não bloqueiam
nada — mas também não se deixam esquecer.

Medição local, no mesmo *commit*: `make ci` verde em **216 s** (168 s de
`bootstrap` + 48 s de *gates*). *Gate* 3: 6930 referências em 210 ficheiros.
*Gate* 9: 236 ficheiros varridos, 0 segredos. *Gate* 11: 99 componentes, 90 com
licença permitida, 9 nossos, e 90 de terceiros consultados na OSV sem nenhuma
`CRITICAL`. *Gate* 4: 78% sobre 2821 linhas, testes verdes.

Cada número acima reproduz-se com um comando, e é por isso que estão aqui em
vez de numa mensagem de *commit*:

```bash
python -c "import sys; sys.path.insert(0,'tools'); from lint_refs.cli import main; sys.exit(main(['--root','.','check']))"
python -c "import sys; sys.path.insert(0,'tools'); from scan_secrets.cli import main; sys.exit(main(['--root','.','tree']))"
cd tools && python -m sbom --root .. licenses
make ci-4
```

> **Os números do *gate* 11 mudam com o `node_modules`**, porque a contagem é do
> que está no disco e não do que o *lockfile* declara — e isso vale a pena
> contar como aconteceu. A revisão adversarial mediu 92 componentes e 83
> permitidas contra os 99 e 90 escritos aqui, e concluiu que o número não
> reproduzia. Reproduz: **num `pnpm install --frozen-lockfile` limpo, que é o
> que o CI faz,** são 99 e 90. Os 92 eram de uma árvore de trabalho com
> instalações parciais por cima.
>
> Os números desta secção são os do CI, que é a árvore que decide se um PR
> passa. Uma contagem feita na máquina de alguém pode divergir, e divergir não é
> defeito — é o que a guarda de instalação do *gate* 11 passou a dizer em voz
> alta em vez de deixar passar.

Os seis PRs de teste foram fechados e os seus ramos apagados depois desta
medição; os números acima são verificáveis nos *runs* do GitHub Actions, que
sobrevivem ao PR.

---

## 9. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Outubro 2026 | Emissão inicial (KAM-002): gates 1, 2, 3, 4, 9 e 11 activos; 5–8 reservados; *waivers*, limiares, *allowlist* de licenças e áreas de segredos; seis lacunas do canon registadas. | Equipa KAMBÁ |
| 1.1 | Outubro 2026 | Demonstração dos 6 bloqueios registada (§8); granularidade do limiar de cobertura documentada (§3) e acrescentada como sétima lacuna do canon (§7). | Equipa KAMBÁ |
| 1.2 | Outubro 2026 | Revisão adversarial ([`ANALISE-02`](analises/ANALISE-02-KAM-002-pipeline-ci.md)): varrimento de vulnerabilidades acrescentado ao gate 11 (§3); alcance do gate 3 passado a lista de exclusão; três evasões do gate 9 fechadas; guarda de instalação no gate 11; *ruleset* espelhado e o *job* de resumo nos *required checks*; números do gate 11 corrigidos (92/83, com comando ao lado); oito lacunas novas (§7, 8–15). | Equipa KAMBÁ |
| 1.3 | Outubro 2026 | O `make ci-9` passa a provar o canário fora da sua área (17 achados), em vez de a prova viver só num `unittest`. Números da §8 fixados nos do CI. | Equipa KAMBÁ |
| 1.4 | Outubro 2026 | **Gate 8 activo** (KAM-003): migrações contra um PostgreSQL 18.6 descartável, fixado por *digest*, com trinco `*_gate8`; reservados passam a 5–7; `make ci` corre sete. | Equipa KAMBÁ |
| 1.5 | Outubro 2026 | *Gate* 8 depois da revisão adversarial do KAM-003 ([`ANALISE-03`](analises/ANALISE-03-KAM-003-schema-platform.md)): prova por mutação refeita e posta no repositório (20/20); trinco por igualdade; `--bd-existente` exige as palavras-passe; limite de tempo; saltar é falhar. | Equipa KAMBÁ |
| 1.6 | Outubro 2026 | KAM-002 fundido em `main`. Aprovações exigidas pelo *ruleset* passam de 1 para 0, por decisão do fundador: com um só contribuidor a regra era insatisfazível. Registado como lacuna 16, com a condição de reversão. | Equipa KAMBÁ |
| 1.7 | Outubro 2026 | **Gate 6 activo** (KAM-004): isolamento de tenant na camada SQL, parametrizado sobre o catálogo; `ci/rls_exceptions.yaml` e `ci/secdef_allowlist.yaml`; reservados passam a 5 e 7; `make ci` corre oito; o estrato `critico` deixa de estar vazio. O orquestrador passa a `db/gate_bd.py`. | Equipa KAMBÁ |
| 1.8 | Outubro 2026 | **Gate 3b activo** (KAM-111): exportação do dicionário, quatro superfícies e canário; `make ci` corre nove; lacunas 17 a 21. Inclui o que a revisão adversarial ([`ANALISE-05`](analises/ANALISE-05-KAM-111-dicionario-canonico-e-lint.md)) mudou: canário fixado no código, leitura das revisões por avaliação estática (com os auxiliares do KAM-004), domínios fechados nas formas do `pg_dump`, variantes em cadeias, sentinelas mínimas no código. | Equipa KAMBÁ |
| 1.9 | Outubro 2026 | **Gate 11 alargado** (KAM-067): `make ci-11` passa a chamar `make supply-chain` — imagens por *digest* com inventário, sem instalação em *runtime*, serviços só de leitura, lista de saídas por serviço, registo de licenças por versão, quarentena e CI sem chaves, com canário de 59 mutações. Uma licença proibida só se dispensa com ADR. Sem gate novo: `esperados` continua em 9. Detalhe em [`supply-chain.md`](supply-chain.md). | Equipa KAMBÁ |
| 1.10 | Outubro 2026 | **KAM-068**: `make log-lint` como terceiro passo do *gate* 2 (nenhum serviço escreve fora do *logger*, com canário) e `make x11` como primeiro passo do *gate* 6 (1 000 *fixtures* pelos dois *loggers*, saída igual byte a byte, zero achados). Sem *job* novo: os `needs` e o `esperados` do resumo não mudam. O *logger* entra no estrato `critico` de `ci/thresholds.yaml`. | Equipa KAMBÁ |
| 1.11 | Outubro 2026 | KAM-011: o padrão `*/storage/*` entra no estrato `critico` (§3, *gate* 4). Nenhum *gate* novo: a prova contra um servidor S3 real é `make storage-contrato`, à mão ([`armazenamento.md`](armazenamento.md) §7). | Equipa KAMBÁ |
| 1.12 | Outubro 2026 | Prova por mutação dos *gates* de base de dados: paralelismo por omissão de 4 para 8, e uma falha por **carga** da máquina deixa de contar como «apanhada» (`SINAIS_DE_CARGA` → `PROVA INVALIDA`). A classificação da saída ganha testes próprios (`db/tests/test_mutacoes.py`). Seguimento do KAM-142. | Equipa KAMBÁ |
| 1.13 | Outubro 2026 | **KAM-143**: a prova por mutação completa sai do caminho dos PRs e passa a tarefa nocturna no GitHub, fatiada por seis *runners*, com *issue* automático em caso de sobrevivente. Não é um *gate*. O custo — deixar de haver garantia de que a lista estava verde no momento do merge — está escrito no §3, no gate 8. | Equipa KAMBÁ |
| 1.14 | Outubro 2026 | KAM-008: o *gate* 8 passa a correr duas *suites* — `tests` e **`tests_identidade`** (o módulo de identidade de contacto contra o PostgreSQL, com canários no `pg_dump` e no registo do servidor, e a cobertura de `src/identity/` medida por ficheiro); `contactos.ts` excluído da medição do *gate* 4 e `*/identity/*` no estrato `critico`; os testes de `db/` chamam o Alembic no processo. | Equipa KAMBÁ |
| 1.15 | Outubro 2026 | **KAM-136: lacuna 14 fechada.** O `tools/kamba_yaml.py` — o leitor de todos os `ci/*.yaml`, que corre antes de qualquer instalação — deixa de ter casos em que lê mal sem o dizer. Os dois do bloco passaram a ler-se correctamente (o `>-` como primeira chave de um item) e como cadeia (o item não citado com `:`); a varredura classificou **101** construções contra o leitor anterior e fechou **56** leituras silenciosas, 46 delas por recusa, e desfez 5 recusas que recusavam de mais (BOM, `---` de documento único, `[ ]`). A estrutura lida dos 22 ficheiros reais é a mesma antes e depois (2 221 campos folha, 0 divergências), com a cópia congelada do leitor anterior como oráculo permanente. O `ci_waivers` e o `supply_chain egress` passam a devolver 2 — e não 1 — quando o leitor recusa o ficheiro: eram os dois únicos dos dez consumidores a reportar uma recusa como achado, que o *gate* 11 dispensa por *waiver*. Nenhuma dependência nova e nenhum `ci/*.yaml` reescrito. **A primeira versão da correcção não cumpria o objectivo**: a revisão adversarial independente ([`ANALISE-12`](analises/ANALISE-12-KAM-136-leitor-de-yaml.md)) encontrou 2 bloqueadores e 26 achados, com disposição escrita para todos. **Lacuna 22 nova:** há três leitores de subconjunto de YAML e só um foi varrido. | Equipa KAMBÁ |
| 1.16 | Outubro 2026 | **KAM-131**: o *gate* 9 passa a correr duas passagens — a árvore (inalterada) **e** os *blobs* que o intervalo do PR acrescenta à história (`scan_secrets … history`). Fecha a lacuna 9 do §7. O conjunto de *blobs* sai de `git rev-list --objects base..head` e de `git log --raw -c`, deduplicado por SHA de objecto mas com as áreas de `ci/secrets-allow.yaml` aplicadas a **todos** os caminhos do *blob*; o que fazer sem intervalo está escrito por accionamento, e um clone raso, uma base irresolúvel, um intervalo de zero *commits* num PR ou um *blob* que o `git` não devolve são vermelhos. O relatório diz o que **não** varreu. O *job* ganha `fetch-depth: 0` e três variáveis em bruto, confrontadas linha a linha por `tools/lint_arch/tests/test_ci_gate9.py` — não há *lint* de *workflows*. O `-c`, o confronto por linha inteira e os contadores vieram da revisão adversarial ([`ANALISE-14`](analises/ANALISE-14-KAM-131-gate-9-na-historia.md)), que construiu três evasões à primeira versão. Sem *gate* novo: `esperados` continua em 9. | Equipa KAMBÁ |
| 1.17 | Outubro 2026 | **KAM-132**: o *gate* 4 passa a medir o mesmo **universo** nos dois lados — o `coverage_gate` lê do disco o âmbito de `ci/thresholds.yaml`, a partir das raízes dos próprios `padroes`, e injecta a 0% o código que nenhum relatório mediu. Medido com `make ci-4` nos dois estados: `restante` 91% → 91% (o estrato não tinha nada invisível) e `critico` 99% → 94%, com os três ficheiros que entraram a 0% nomeados; um módulo de 50 declarações sem teste, que deixava os três números iguais, leva o `restante` a 88%. O limiar **não** foi tocado. Lacuna 10 fechada, com duas correcções ao que ela propunha: a *flag* sozinha **não** move o denominador (é um filtro; medido no Node 24.21.0 e confirmado no código do próprio Node) e **a de inclusão não se usa** — retirava do relatório o ficheiro que nenhum estrato classifica, que tem de falhar o *gate*; o `make coverage-node` passa `--test-coverage-exclude`. A revisão independente ([`ANALISE-15`](analises/ANALISE-15-KAM-132-cobertura-de-todo-o-typescript.md)) devolveu 3 maiores, 9 menores e 1 suspeita. Lacunas 23 a 25 novas: o `LF` do Node conta comentários, um `.ts` sem estrato continua invisível, e `services/agr/src/` não é medido do lado Python. | Equipa KAMBÁ |
| 1.18 | Outubro 2026 | **KAM-148**: a lacuna 22 fecha. Os outros dois leitores de subconjunto de YAML — `tools/canon_lint/yamlreg.py` (os `registry/*.yaml`) e `tools/secrets_inventory/yamlsubset.py` (o `ops/secrets-inventory.yaml`) — passam pela varredura do KAM-136: 240 construções classificadas por execução contra a cópia congelada de cada leitor, 110 leituras silenciosas fechadas (96 por recusa, 14 por leitura correcta), equivalência campo a campo com 0 divergências e um *docstring* por leitor com um teste por linha da lista do que recusa. | Equipa KAMBÁ |
| 1.19 | Outubro 2026 | KAM-151: a lacuna 25 fecha. O `make coverage-python` mede `services/agr/src/`, que estava no âmbito do *gate* 4 e fora do denominador desde o KAM-002 — com a *suite* a exercitá-lo. O §3 deixa de dizer que falta um alvo do lado Python, e a falta de um `--source=` para uma pasta de `.py` do âmbito passa a falhar um teste. Medido: o **delta**, que é o que o ticket faz e não depende da árvore: **+29** no numerador, **+31** no denominador, **+3** ficheiros, com a percentagem a não se mover. Na árvore que funde: `restante` 92% → 92% (9880/10730 → 9909/10761), 100 → 103 ficheiros; em `f4c7e3d`, onde foi medido primeiro, era 91% → 91% (9652/10526 → 9681/10557). O absoluto subiu porque o KAM-148 acrescentou código testado a `tools/`, que está no estrato; `critico` intacto; limiar não tocado. A prova por mutação do *gate* 4 passa de 24 para 28 (28 apanhadas, 0 sobreviventes), com quatro `cablagem:` novas do lado Python. **Lacuna 26 nova**, destapada por este ticket e trazida pela revisão adversarial: um `.py` medido a 0% faz o número descer e não sai nomeado no relatório. | Equipa KAMBÁ |
| 1.20 | Outubro 2026 | **KAM-154**: o *gate* 2 passa a resolver cada regra do `CODEOWNERS` contra a árvore seguida pelo git. Uma regra que não case com nada reprova o PR — até aqui era ignorada pelo GitHub e deixava a área sem dono, em silêncio, que foi como três regras sobreviveram ao prefixo removido pelo KAM-128 e a dois tickets de medição de referências. Implementa a semântica de *glob* documentada e não `[ -e ]`, e é *fail-closed* no que o GitHub não suporta. Entrou neste *gate* pela razão do `log-lint`, e não como número novo de `specs/01` §4. Não valida se o dono existe: isso é o KAM-137 e a lacuna L-19. | Equipa KAMBÁ |
| 1.21 | Outubro 2026 | KAM-145: o *gate* 3 passa a ter um segundo passo, `lint_handoff`, que lê os **caminhos** dentro dos blocos `### Handoff para Claude Code` e exige que sejam relativos à raiz do repositório — que é onde o executor corre, agora declarado em `../specs/01_Engineering_Standards_e_Handoff.md` §5. Converteram-se **254** ocorrências nos onze epics (247 que apontavam para fora da árvore e 7 sem directório nenhum), entre elas as quatro instruções que mandam escrever um ficheiro de validação. Entra no `ci-3` e **não** como *gate* novo, para não acrescentar um contexto exigido ao *ruleset* de `main`: os sete mantêm-se. Fora dos blocos de *handoff* a regra continua a ser a do KAM-128. | Equipa KAMBÁ |
| 1.22 | Outubro 2026 | KAM-005: o *gate* 8 passa a correr **quatro** *suites* — `tests_eventos` e `tests_eventos_carga` juntam-se às duas, com uma rede Docker própria, PostgreSQL **e** Valkey (digest em `ci/supply-chain/imagens.yaml`), o contentor da fila sem `--rm` e porta fixa para o critério 4 a poder pará-la, e o `kill -9` mandado ao contentor. A carga fica em *suite* própria por custo das mutações. O *gate* 6 ganha `verificar_particoes`: a política de uma tabela particionada não cobre quem lê a partição directamente. | Equipa KAMBÁ |
| 1.23 | Outubro 2026 | KAM-005: as *suites* de eventos correm pela primeira vez num anfitrião Linux ([execução 38881054356](https://github.com/albinoJimy/kamba-plataforma/actions/runs/38881054356)) e fecham três caixas do bloco — a da fila parada, que no anfitrião Windows não reproduzia, e a do p95, que lá media 6,0 s e aqui mede **0,195 s**. | Equipa KAMBÁ |
| 1.24 | Outubro 2026 | KAM-155: o segundo passo do *gate* 3 passa a ler **dois** globos — `specs/EPIC-*.md` e `specs/tickets/*.md` —, porque o EPIC-01 passou a ter um ficheiro por ticket. Com um só, o *gate* ficava verde e deixava 39 blocos sem ser lidos. | Equipa KAMBÁ |
| 1.25 | Outubro 2026 | KAM-158: o *gate* 3 ganha um **terceiro** passo, `lint_contagens`, que confronta cada contagem escrita em prosa com a fonte que a conta. Fecha por máquina a classe «contagem que não acompanha», que já custou quatro correcções à mão. A dívida 30 fica paga; seis ficam declaradas com dono (KAM-130) e prazo. | Equipa KAMBÁ |
| 1.26 | Outubro 2026 | **Gate 7 activo** (KAM-007): contratos de evento — compatibilidade contra o ramo principal, *lint* de PII, exemplos validados e `versao_max` das subscrições. Sai da matriz dos reservados, ganha *job* próprio com `fetch-depth: 0` e entra no `needs:` do agregador; `make ci` corre dez. Reservado passa a ser só o 5. A parte dos *webhooks* do gate 7 continua por fazer (KAM-024). | Equipa KAMBÁ |
| 1.27 | Outubro 2026 | KAM-140: **lacuna 27** — os diagramas Mermaid passam a ter um verificador (`make mermaid`, 49 blocos, `mermaid.parse` a sério) e **não** a ter *gate*: os *jobs* do 3 e do 3b não têm Node de propósito (ADR-L001), e o `mermaid` não é dependência do repositório para não entrar no SBOM nem no veredicto de licenças do *gate* 11. Pendurá-lo num *job* com `preparar` é a via, e é decisão do dono do *gate*. | Equipa KAMBÁ |
| 1.28 | Outubro 2026 | KAM-134: a **lacuna 12** fecha. As oito chaves que nenhum código lia passam a comentário — e eram oito e não sete —, e os **catorze** leitores de `ci/*.yaml` passam a recusar uma chave desconhecida com código 2. O mecanismo e um só (`kamba_yaml.exigir_chaves`), onde eram quatro. O `ci_gate_reservado` devolvia **1 para tudo**, e com isso perdia o que o KAM-136 tinha construído. | Equipa KAMBÁ |
| 1.29 | Outubro 2026 | KAM-157: o §3 (*gate* 9) ganha a *push protection* do GitHub. Existe um `.github/secret_scanning.yml` com uma entrada — a pasta do canário —, por decisão do fundador de 2026-10-18. Não é área cega nova (o `ci/secrets-allow.yaml` já a declarava), não torna o canário invisível ao *gate* 9 (são dois *scanners*), e não pode crescer em silêncio: um teste exige que as duas listas coincidam exactamente. | Equipa KAMBÁ |
| 1.30 | Outubro 2026 | KAM-135: o §5 passa a descrever o que o validador exige. `criado_em` obrigatório e o prazo contado **dele** — renovar deixa de ser empurrar uma data; a data dentro de `adr_ou_aprovacao` é lida e não pode ser futura; e os gates **14** e **18** passam a aceitar *waiver*, que o KAM-067 e o KAM-078 precisam e o validador recusava. O conjunto de gates deriva agora da tabela do `specs/01` §4: os **dezanove** estão classificados — o `3b` incluído, que a primeira versão do *regex* não via e que o teste cimentava a 18 —, e um gate novo sem posição falha. A aprovação datada tem de ser contemporânea da criação, e o que **não** se verifica (o `ADR-NNN`, o `autor`) fica dito em vez de prometido. | Equipa KAMBÁ |
| 1.31 | Outubro 2026 | KAM-159: o *gate* 7 ganha a **quinta** verificação — `contract_diff dominios` —, que confronta o `enum` de um contrato com o domínio canónico, nos dois sentidos. Fecha a costura que nenhum dos dois *gates* via: o dicionário e os contratos nomeavam listas de finalidades que se cruzavam numa só, e duas do canon eram impossíveis de emitir. | Equipa KAMBÁ |
| 1.32 | Outubro 2026 | **KAM-133: a lacuna 11 fecha.** O SBOM por serviço do *gate* 11 passa a atravessar as dependências `link:` do *workspace*: o caminho mapeia-se de volta à chave do importador e a travessia continua dali, transitivamente e com visitado-é-visitado. O `services/gwy` passa de **3** para **25** componentes e o conjunto fica nos mesmos **142** — que é a prova de que o fecho completo já estava certo, e a razão por que licenças e vulnerabilidades não mudaram. **Atravessar não é copiar:** de um pacote ligado seguem-se só `dependencies` e `optionalDependencies`, não as `devDependencies`. **E excluir um grupo um nível acima não chega:** um *peer* opcional já resolvido escreve-se em `snapshots:` como uma `optionalDependencies` qualquer, e o `pg` do `bullmq` só está resolvido porque o `core-ts` o declara em `devDependencies` — a primeira versão deste ticket publicou-o, e a mais treze, em três serviços que o não têm. A travessia passou a ler os *peers* opcionais de `packages:`, e tem agora como oráculo o próprio `pnpm` (`pnpm list --prod --depth Infinity` nos sete importadores, com o `sha256` do *lockfile* a datar a medição). Decisão de desenho escrita no §3: o pacote do *workspace* entra **como componente, com `dependsOn`**, e não se promovem só os seus terceiros. Eram três formas da mesma ligação e só uma estava no enunciado: juntaram-se o importador escrito `packages/contracts: {}`, que o leitor nem registava, e o lado **Python** (`services/agr` declara `kamba-core` em `[project].dependencies`; instalação editável não existe neste repositório). | Equipa KAMBÁ |
| 1.33 | Outubro 2026 | **KAM-137: a lacuna 15 fecha na metade da detecção**, e fecha **corrigida** — comparar não precisa de `administration: write`, precisa de `read`. Decisão do fundador de 2026-10-18, em [`ADR-L003`](adr/ADR-L003-verificacao-do-ruleset.md): só detecção, com *token* de leitura, que compara e nunca aplica. O `make ruleset` (`tools/ruleset_check`) compara os seis campos de política — as quatro regras, os sete contextos, `enforcement`, `conditions`, `name`, `target` — com `bypass_actors` **vazio**, ignora oito campos voláteis nomeados um a um, e sai **2** quando não consegue ler, nunca 0. **Corre sobre uma lista de alvos, e não sobre um repositório:** a primeira versão nomeava só o privado, e como o espelho viaja na árvore dos dois, corrida de um clone do público dizia «conforme» de dentro de um repositório sem protecção nenhuma — foi a revisão adversarial a apanhá-lo, e é o caso-tipo do §1. Agora um repositório sem *ruleset* é **1**, nomeado, e o ramo funde **vermelho** até o `albinoJimy/kamba-plataforma` ter o seu (lacuna 29). **Não é *gate* e não entra no `make ci`**: a permissão `administration` não existe no `GITHUB_TOKEN` das Actions e qualquer outro *token* seria a chave estática que o §6 proíbe; nenhum ficheiro de `.github/workflows/` foi tocado. Executados a sério: contexto acrescentado só ao ficheiro (vermelho, revertido), ficheiro e API iguais no alvo que tem *ruleset* (verde), credencial inválida nos dois transportes, sem credencial e *endpoint* inalcançável (saída 2). Os dois casos que mexem no *ruleset* do GitHub ficam para o fundador, com o procedimento escrito em [`evidencia/KAM-137.md`](evidencia/KAM-137.md) §5. Lacunas **28** e **29** novas. | Equipa KAMBÁ |
| 1.34 | Outubro 2026 | KAM-138: entra o *gate* **3c**, coerência do backlog. O §2 ganha a linha com alvo e dono, e o §3 a secção que descreve as oito verificações — sincronia linha↔bloco nos seis campos, órfãos nos dois sentidos, a tabela-resumo do §3 de cada epic como terceira superfície, reciprocidade `Dependências`↔`Bloqueia`, ciclos com o caminho completo, inversões de prioridade e de fase, contagens derivadas do §4 e «Controlo de versões» sem buracos. O que o distingue de uma comparação de tabelas é a reciprocidade: o §4 não tem coluna `Bloqueia`, e na entrega havia **seis** arestas declaradas de um só lado, abertas pelos quatro tickets inscritos depois do KAM-144. A **lacuna 17** passa a nomear também o 3c: entra nos `needs` de `gates do KAM-002` e não no `main.json`, porque escrever no espelho o que o *ruleset* não tem tornava-o falso. | Equipa KAMBÁ |
| 1.35 | Outubro 2026 | **KAM-009: a superfície 3 passa a ler duas formas.** Um `registry/*.yaml` é uma **vertical** (chave de topo `id`) ou os **planos** (chave de topo `plans`), e a forma lê-se pela chave e nunca pelo nome do ficheiro; as chaves de topo de cada forma são listas fechadas, cada nome de limite é confrontado com as dez chaves do dicionário §3.2 nas duas, e um ficheiro que não seja **nenhuma** das duas falha. A superfície deixa de estar vazia (`registry/plans.yaml`, com `estado: hipotese_nao_validada` por entrada) e a frase «A SUPERFÍCIE AINDA NÃO EXISTE» deixa de aparecer para ela. Corrigido de passagem: `ManualProvider`, que a linha «Entitlement (chaves)» escreve em prosa e o exportador colhia, era aceite como nome de limite — o lint passa a exigir a forma `^[a-z][a-z0-9_]*$`, a mesma do `CHECK` de `tenant_usage.chave_limite`. | Equipa KAMBÁ |
| 1.36 | Outubro 2026 | **KAM-009: o *gate* 8 passa a correr sete *suites*.** A sétima é `tests_ten`, que prova a **função** `platform.ten_consumir` da revisão `0007` e não o esquema: mil chamadas paralelas de 1 unidade contra um tecto de 100 em 32 ligações — **100 aceites, 900 negadas, contador final 100, e o livro de idempotência com 100 linhas e não mil** —, as dez repetições do critério 4 mais o caso que o critério não pede (uma recusa não pode gastar a chave, nos dois caminhos de recusa), a fronteira do mês com relógio fixo nos dois instantes do critério **e** num instante que cai em meses diferentes em UTC e em `Africa/Luanda`, e o isolamento da função — que o *gate* 6 não prova, porque a política de uma tabela não diz o que uma função `SECURITY INVOKER` faz quando quem a chama é outro tenant. O *gate* 6 ganha as receitas de sementes das duas tabelas novas, sem as quais se recusava a correr, e `entitlements` passa a ser uma tabela que `kamba_app` **não altera** (a `0007` revogou-lhe o `UPDATE`). Quinze mutações novas. Sem *job* novo: o `esperados` do resumo não muda. | Equipa KAMBÁ |
| 1.37 | Outubro 2026 | **KAM-009 reprovou na revisão adversarial, e o *gate* 8 passa a morder onde ela mordeu.** Três críticos, nenhum apanhado pelos 47 testes nem pelas 15 mutações que havia: a chave de idempotência valia para **todas** as chaves de limite e não olhava à quantidade (repetir a chave de um consumo de uma mensagem autorizava um pedido de 999 999,99 Kz contra um tecto de 50 000, sem contar); `kamba_app` mantinha `INSERT` em `entitlements`, e com `WITH CHECK (tenant_id = app.tenant_id)` o tenant **criava** o próprio tecto; e `GRANT UPDATE (valor)` em `tenant_usage` deixava-o **zerar** o próprio contador. A revisão `0007` ganha a `chave_limite` na chave do livro, a comparação da quantidade (`KA002`), o `REVOKE INSERT`, e o *trigger* `tenant_usage_so_sobe` — o padrão do `audit_log_imutavel` da `0006`: o que o privilégio por coluna não sabe exprimir, exprime-o um `BEFORE UPDATE`. Mais o `UPDATE (tenants.estado)` revogado (um tenant `suspenso` reactivava-se e retirava a condição do critério 2), o `p_agora` fechado a quem não é `kamba_batch`, e quatro erros que escapavam aos tratadores (`22P02` de um limite não inteiro, `22003` de transbordo, chave de idempotência vazia, aviso de ordem das chaves no `COMMENT`). A *suite* `tests_ten` ganha o `test_escalada.py` — o atacante é o **próprio** tenant, que é o caso que a RLS nunca podia parar — e passa a correr o `SQL_CONSUMIR` e o `SQL_PERIODO` **das bibliotecas** em vez de uma cópia deles, o que destapou um defeito real: o `SQL_PERIODO` não tinha `coalesce` e devolvia `NULL` sem instante. Mutações: 256 → **270**. | Equipa KAMBÁ |
| 1.38 | Outubro 2026 | **KAM-013: o *gate* 8 passa a correr nove *suites*.** As duas novas são `tests_entrada` e `tests_entrada_carga`, e a diferença face a todas as outras é o que elas lançam: os **processos de produção** (`services/gwy/src/server.ts` e `services/worker-canal/src/entrada.ts`), sem programa de ensaio pelo meio — porque o que há para provar é o comportamento de um servidor HTTP com uma fila a sério. O que só aqui se mede: o 200 com o *job* **já** na fila, o 503 com o contentor da fila parado (e o mesmo processo a voltar a aceitar sem reinício), a mesma mensagem em dois corpos a deixar **uma** linha, e um corpo ilegível a dar 200 e quarentena em vez de começar sete dias de re-entregas. **A assinatura calcula-se em Python**, que é uma segunda implementação: mede-se interoperabilidade e não auto-consistência. E os domínios de `kind` e `motivo` comparam-se com **três** fontes — o `CHECK` do PostgreSQL, o dicionário exportado e a lista do módulo TypeScript. A *suite* apanhou **três defeitos que nenhum teste unitário apanhava**: o `backoffStrategy` que faltava no *worker* (todos os *jobs* levam `backoff: custom` do `addLote`, e um *worker* que o não registe lança ao calcular o atraso — o *job* ficava em `failed` sem passar pela quarentena); o `SELECT` por coluna que o `ON CONFLICT (kind, event_key)` exige em `unrouted_events` (a mesma lição que a `0005` já escrevera para o `events_dlq`); e um *job* falhado a não deixar **linha nenhuma** de registo, porque o BullMQ nada escreve quando ninguém ouve o acontecimento `failed`. Sem *job* novo: o `esperados` do resumo não muda. | Equipa KAMBÁ |
| 1.39 | Outubro 2026 | **KAM-014: o *gate* 8 passa a correr dez *suites*.** A décima é `tests_chr`, e é a primeira que abre **três ligações com três papéis** — `kamba_resolver`, `kamba_identity` e `kamba_app` —, porque a resposta à pergunta do CHR depende do papel: a mesma consulta devolve **zero linhas** com `kamba_app` sem contexto e uma com o resolvedor, e é isso que torna o papel necessário e não conveniente. O que só aqui se prova está no §3: o `phone_number_id` de A nunca devolve o contexto de B (propriedade da chave única e da política, não do código), a convergência de identidade **e o seu limite**, o gancho de fusão nos dois casos, a guarda do ADR-011 a recusar-se a correr com um papel que não vê tudo, e a ausência de `UPDATE (mode)` para a aplicação. O estrato `critico` ganha `*/chr/*` e o `chr/fila.ts` entra nos `excluidos`. O *gate* 6 ganha a receita de sementes da `conversations` — a primeira tabela isolada **sem coluna de texto livre**, com o canário na chave primária —, e a descoberta do X-05 passa de dezasseis tabelas a **dezassete**. Sem *job* novo: o `esperados` do resumo não muda. | Equipa KAMBÁ |
| 1.40 | Outubro 2026 | **KAM-024: a parte dos *webhooks* do *gate* 7 passa a existir.** O alvo `ci-7-meta` corre o *scan* de telefones, o relatório de cobertura dos 33 itens (16 tipos, 11 campos e 6 motivos) e a *suite* offline, incluindo a ida e volta das 32 *fixtures* assinadas contra o GWY do KAM-013. **24 s**, contra os ≤ 5 min da *proposta*. Três coisas que não são transcrição: os códigos de saída são **três** e não dois, porque «0 ficheiros lidos» não é «0 achados» — a armadilha que o `lint_contagens` já mordeu; o *scan* confronta o repositório com um **inventário** por ficheiro, com contagem exacta e razão, e não com uma pasta isenta, porque uma pasta isenta deixava passar um número novo dentro de um ficheiro já tolerado; e o `tools/meta-sim` entra em `PACOTES_NODE`, sem o que o `coverage_gate` injectava os seus dezasseis ficheiros a 0% — e o `base_do_nome` ganha a família `tools`, sem a qual os mesmos dezasseis saíam como «medidos e não classificados», que é o estado em que um ficheiro escapa ao limiar em silêncio. A *suite* **online** continua por fazer e depende de `ext:KAM-102`. | Equipa KAMBÁ |
| 1.41 | Outubro 2026 | **KAM-015: o *gate* 8 passa a correr onze *suites*.** A décima primeira é `tests_outbound`, e é a primeira que junta o PostgreSQL ao servidor Graph falso do KAM-024 — porque o critério 2 pede «1 chamada à API (servidor falso conta) **e** 1 linha em `outbound_messages`», e nenhum dos dois prova a metade do outro. O que só aqui se prova está no §3: a idempotência (é da base, pelo `ON CONFLICT ... RETURNING` vazio), a unicidade **por tenant** da chave, a monotonia sob concorrência **real** (duas ligações, que é o que torna a corrida verdadeira), o X-03 sobre as duas tabelas novas e o custo por *tenant* a sair da tabela em vez de uma etiqueta de métrica. A cobertura de `src/outbound/` mede-se aqui, contra o estrato **`restante`** e não o `critico`: o DoD não dá número e alterar `ci/thresholds.yaml` pede dois revisores. O *gate* 6 ganha as receitas de sementes da `outbound_messages` e da `message_templates`, e a descoberta do X-05 passa de dezassete tabelas a **dezanove**. **E o `pnpm-workspace.yaml` ganha `ignoreWorkspaceCycles: true`**, sem o que o `pnpm -r run typecheck` do *gate* 2 recusa correr: o `@kamba/core-ts` e o `@kamba/meta-sim` dependem um do outro em desenvolvimento — o simulador lê o vocabulário de campos do `core-ts` em vez de o reescrever, e os testes da saída usam o `GraphFalso` para contar as chamadas HTTP, que é metade do critério 2. O que a declaração troca é a **ordem** das tarefas, não uma garantia: o fecho de produção dos dois é zero e o oráculo do `pnpm list --prod` mede-o a cada PR. E o erro de ciclo abortava o passo **antes** do `tsc`, pelo que escondia um segundo defeito — um `bd.query` de ensaio sem parâmetro de tipo. Quatro defeitos que só uma máquina apanhou: o `set_config(..., true)` solto — «local à transacção», pelo que o contexto morria antes da instrução seguinte e o `kamba_app` com `FORCE` via zero linhas (a *suite* caiu de 421 s para 33 s); a `outbound_messages_entrega_ck` a matar um `failed` depois de um `delivered`; a limpeza do ensaio a apagar conversas antes das mensagens que lhes apontam; e a `outbound_rate_limited_total` a somar a nossa travagem com a da Meta sob uma ajuda escrita que dizia só a primeira. Sem *job* novo: o `esperados` do resumo não muda. | Equipa KAMBÁ |
| 1.42 | Outubro 2026 | **KAM-019: o *gate* 8 passa a correr doze *suites*.** A nova é `tests_handoff`, e é da mesma classe do `tests_outbound` — não corre os testes, corre a **saída** deles: as cinco baterias do *gate* 4 e o ensaio de base produzem TAP, e cinco asserções Python confirmam que cada grupo apareceu, que cada teste obrigatório passou **pelo nome**, e que a cobertura de cada um dos dez ficheiros de `src/hnd/` está acima do limiar, porque um *gate* que conte testes não nota que um desapareceu. O que só aqui se prova está no §3: a idempotência é da **chave primária** com o `handoff_id` derivado de `hash(thread_id, ordinal)` — cinco aberturas concorrentes em duas ligações, uma linha e uma chamada ao provedor; a `handoff_accounts_conta_uq` a recusar com `23505` a mesma conta do provedor em dois *tenants*, que é o lado do isolamento que nenhuma verificação em código apanha; o `close` duplicado como *no-op* da base, com as métricas dos dois a somar **uma** passagem fechada; o X-03 sobre as duas tabelas novas, escrita incluída, que com `FORCE` falha mesmo como dono; e uma passagem `degraded` a contar no SLA. O *gate* 6 ganha as receitas de sementes das duas tabelas, e a descoberta do X-05 passa de dezanove para **vinte e uma**. **Dois defeitos que só uma máquina apanhou, e o segundo é deste *gate*:** a bateria do critério 6 **pendurou** — dezasseis minutos a 99% de CPU, que nenhum relatório de testes mostrou porque nenhum chegou a sair, e que um `docker top` mostrou — porque montava o `Saida` verdadeiro com o relógio congelado e um `dormir` que não fazia nada, e o *token bucket* do KAM-015 espera pelo primeiro token comparando `agora()` com o instante em que começou, pelo que nem a espera nem a recusa por `ESPERA_MAXIMA_DE_DEBITO_MS` terminavam; e a *suite* ficou verde com essa bateria **sem a correr**, porque o `node --test` apanhava-a pelo *glob* e a lista de ficheiros que o CI usa não a tinha — o `resposta.ts` também não estava nos módulos medidos, pelo que nem a cobertura o denunciou. As duas listas continuam explícitas e não um *glob*: um *glob* nunca falha por esquecimento, e é isso que o torna pior. Sem *job* novo: o `esperados` do resumo não muda. | Equipa KAMBÁ |
| 1.43 | Outubro 2026 | **KAM-019: a `tests_handoff` ganha quatro grupos e quatro testes obrigatorios, e a razao e que o spike correu.** O veredicto foi `O TOKEN DO BOT CHEGA`, e no caminho ate la o spike mediu quatro coisas que a implementacao fazia de outra maneira — pelo que as baterias cresceram de 89 para **108** testes e a *suite* passa a exigir pelo nome, entre outros, «o inbox e criado com o token do UTILIZADOR e nao da plataforma» e «o set_agent_bot existe, e sem ele nada funciona». O `resposta.ts` entra nos modulos medidos (dez agora). **E a prova por mutacao do modulo correu pela primeira vez, com quatro sobreviventes que nao eram testes em falta:** duas mutacoes eram **imortais** (uma apagava uma linha redundante, outra trocava `timingSafeEqual` por `===` num ponto onde as duas dao o mesmo resultado — essa foi retirada, e a limitacao de tempo constante fica **dita** em vez de fingida); o `ON CONFLICT` da conta **nao era exercitado** por caminho nenhum, porque duas chamadas sequenciais usam o caminho rapido; e uma das duas unicidades passava por causa da outra, com a assercao a aceitar qualquer «duplicate key». Depois das correccoes: **26 corridas, 0 nao apanhadas**. O `supply_chain` pediu `read_only: true` nos quatro servicos do compose do spike e as quatro listas de saidas, todas **vazias** com `por_omissao: negar`. Sem *job* novo. | Equipa KAMBÁ |
| 1.44 | Outubro 2026 | **KAM-020: o *gate* 8 passa a correr treze *suites*.** A nova é `tests_media`, e é da classe do `tests_outbound` e do `tests_handoff` — não corre os testes, corre a **saída** deles: três baterias do *gate* 4 e um ensaio de base produzem TAP, e cinco asserções Python confirmam **dezasseis** grupos e vinte e dois testes obrigatórios **pelo nome** (a primeira versão desta entrada dizia treze grupos e os obrigatórios eram vinte e quatro; a revisão adversarial contou, e a lista de grupos tinha três em falta — dois deles do único ficheiro que fala com o PostgreSQL), e a cobertura de seis ficheiros de `src/med/` (89% a 100%, contra o limiar de 75% do estrato `restante`). **O ensaio de base existe pela lição do KAM-019:** uma base falsa nunca lê o texto do SQL, pelo que qualquer mutação dele sobrevive — e o que só aqui se prova é o `ON CONFLICT` da reserva **sob concorrência** (em série a segunda chamada nem chega ao `INSERT`), a monotonia do `WHERE estado = 'pendente'`, a `media_assets_armazenado_ck` a recusar pelo caminho do código, o X-03 sobre a tabela nova, e que nenhum URL da Meta chega à base. O *gate* 6 ganha a receita de sementes da `media_assets`, e a descoberta do X-05 passa de vinte e uma para **vinte e duas** tabelas. **Não corre contra simulador nenhum, e é decisão:** a API de mídia da Meta não tem evidência nenhuma no `E1`, e um simulador dela fingiria medição. Sem *job* novo: o `esperados` do resumo não muda. | Equipa KAMBÁ |
| 1.45 | Outubro 2026 | **KAM-023: o *gate* 8 nao ganha *suite* nova, ganha cinco propriedades na `tests_outbound`.** O contador do *free tier* vive em `packages/core-ts/src/metering/` e nao cria DDL — as duas colunas que mantem nascem na `0001` —, mas escreve `tenant_channels` e le `outbound_messages`, e as propriedades que **so** uma base prova nao tinham onde correr: a fronteira de mes a meia-noite de `Africa/Luanda` (dois instantes a uma hora de distancia que caem em meses diferentes em Luanda e no mesmo mes em UTC, com o fuso a vir da `platform.ten_periodo` da `0007`), o flanco do aviso sob concorrencia real em duas ligacoes (um aviso e nao dois, pelo `FOR UPDATE`), a idempotencia por `wamid` com o adapter ligado, o X-03 sobre `tenant_channels` nos dois sentidos, e a reconciliacao sobre o `pricing` `jsonb`. **Dois defeitos que so uma maquina apanhou:** o driver `pg` converte uma coluna `date` num `Date` a meia-noite **local do processo**, pelo que o mes voltava com um dia de erro em qualquer fuso a oeste de Greenwich e certo no CI, que corre em UTC (passou a `to_char`, que tambem nao depende do `DateStyle` da sessao); e a reconciliacao recebia o periodo em instantes, o que deixava comparar o contador do mes corrente com as entregas de outro e punha as fronteiras em UTC — o periodo passou a exprimir-se pela propria funcao do fuso. A bateria de unidade do modulo entra na lista da *suite* pela **prova por mutacao** e nao pela cobertura: as mutacoes nas funcoes puras so por ela sao apanhadas. A cobertura de `src/metering/` continua a medir-se no *gate* 4, porque o filtro desta *suite* e `/src/outbound/`. Sem *job* novo: o `esperados` do resumo nao muda. | Equipa KAMBA |
| 1.46 | Outubro 2026 | **KAM-023, a segunda metade: a `tests_outbound` ganha a sexta propriedade e a suite `tests` ganha o `downgrade` da `0013`.** A revisao deixou de estar bloqueada quando o KAM-020 fundiu a `0012` — as revisoes de base encaixam uma na anterior pelo `down_revision`, e duas a reclamar o mesmo pai nao sao colisao mecanica: o Alembic recusa. O que entra: a marca de `motivo_restricao`, o conjunto `meta_error_codes_seen`, e o `channel.updated` a cair no `events_outbox` por `platform.evt_emitir` (o envelope constroi-se em SQL, regra do KAM-005 e do ADR-009). **Uma mutacao foi escrita e descartada por ser imortal:** apagava o `REVOKE`/`GRANT` que o `downgrade` fazia antes do `DROP COLUMN`, e nenhum teste a podia matar — o PostgreSQL remove a concessao **com** a coluna. As duas instrucoes sairam da revisao, e o teste do `downgrade` continua a provar a propriedade. **E o `--aplicaveis` apanhou um defeito que o `git merge` produziu sem conflito nenhum:** o KAM-020 e este ticket escolheram ambos a constante `MED_SQL` em `db/mutacoes.py`, e a minha, por vir depois, sombreou a dele — duas mutacoes da midia passaram a apontar para o ficheiro do free tier, sem nenhum teste o ver. As minhas passaram a `FT_*`. Sem *job* novo: o `esperados` do resumo nao muda. | Equipa KAMBA |
| 1.47 | Outubro 2026 | **KAM-021: o *gate* 8 nao ganha *suite* nova, ganha cinco propriedades na `tests_outbound` e a revisao `0014` na `tests`.** A gestao de canal vive em `packages/core-ts/src/qualidade/` e entra nesta *suite* pelas mesmas razoes que o contador do KAM-023 — escreve `tenant_channels`, le `outbound_messages`, usa o mesmo `apoio.ts` — e por uma quarta que so vale para ela: **o criterio 9 prova-se de ponta a ponta**, com a `Saida` do KAM-015 a recusar um template num canal que a bateria da qualidade acabou de restringir, e isso precisa do `GraphFalso` do KAM-024, que **so esta *suite* monta**. O que so aqui se prova esta no §3: a idempotencia da transicao sob concorrencia real (o indice unico e que decide, e a chave e composta com o `tenant_id`), o **`42501`** de um `UPDATE` que nao existe na tabela nova — com a metade positiva a provar que o `SELECT` e o `INSERT` funcionam, sem a qual uma concessao em falta por inteiro passava as duas negativas —, a regra de que cada ticket levanta so o motivo que poe (nos **dois** sentidos, o `SQL_REPOR` e o `COALESCE` do `SQL_RESTRINGIR`), a medicao do escalao com `count(DISTINCT)` e 24 h **moveis**, e o criterio 9 de ponta a ponta. O *gate* 6 ganha a receita de sementes da `channel_quality_log`, e a descoberta do X-05 passa de vinte e duas para **vinte e tres** tabelas. **Dois defeitos que so uma maquina apanhou, e o segundo e do proprio teste:** o nome `max_phone_numbers_per_business` contem «phone» e dispara a lista fechada de colunas de telefone do `test_catalogo.py` (declarou-se, com a razao de que num `integer` nao cabe um E.164 — garantia mais forte do que a do `phone_number_id`, que e `text`), e descer de `head` para a `0011` passa agora pela `0014`, que compromete **antes** de a `0012` recusar, pelo que a assercao do `downgrade` da midia mudou de `TABELAS` para `TABELAS_ATE_0013`; e o grupo do criterio 9 passava **pela razao errada** — o `tenants.estado` nasce `onboarding`, que e mais restritivo do que `restrito`, pelo que as tres asserções de `STATE_REFUSED` teriam passado com o canal `ativo`. Ganhou um `before` que poe o *tenant* `ativo` e um teste de **controlo**. O `TEMPO_MAXIMO` da *suite* sobe de 900 para 1 200 s: ela ganhou quatro ficheiros em dois tickets e corre com `--test-concurrency=1`, pelo que os tempos somam. Sem *job* novo: o `esperados` do resumo nao muda. | Equipa KAMBA |
| 1.48 | Outubro 2026 | **KAM-022: o *gate* 6 ganha a primeira vista do esquema e a `tests_outbound` ganha cinco propriedades.** A revisao `0015` cria duas tabelas — a `consent_event` (prova *append-only*) e a `consent_texts` (o texto do aviso, **sem `tenant_id`**: e um texto juridico de plataforma e nao dado de *tenant*, pelo que nao entra no X-05 nem no `../ci/rls_exceptions.yaml`, que continua com uma entrada so) — e **a `consent_actual`, a primeira vista**. O `verificar_vistas` do catalogo do X-05 existe desde o KAM-004 a exigir `security_invoker = true` sem lista de excepcoes, e **nunca tinha tido nada para ver**: sem a opcao, uma vista corre com os privilegios do dono e a RLS passa a depender do `FORCE`. A descoberta do X-05 passa de vinte e tres para **vinte e quatro** tabelas e ganha receita de sementes para a prova. O que so a `tests_outbound` prova esta no §3: a idempotencia pela **propria prova** sob concorrencia real, a vista a respeitar a RLS pelo caminho do modulo, o **`42501`** de um `UPDATE` que nao existe (com a metade positiva), a contagem de avisos pelo prefixo da chave de idempotencia — que nao acrescentou DDL —, e a versao vigente a excluir as futuras. **Quatro ripples que a primeira vista do esquema produziu, e nenhum estava previsto:** o `test_tenant_id_e_not_null_e_vem_primeiro_num_indice` descobria pelo `information_schema.columns`, que inclui as colunas das vistas, e uma vista nao tem indice nem `NOT NULL` (passou a filtrar `table_type = 'BASE TABLE'`); o `_tabelas` do `test_media_schema.py` era o unico dos tres que nao filtrava e passou a devolver uma relacao a mais; o inventario ganhou a vista como entrada **derivada** da tabela, com as tres colunas que ela nao mostra declaradas e com a razao de cada uma; e o dominio de `consent_texts.purpose` precisou de ser declarado **outra vez** no dicionario, porque os dominios dele sao qualificados pela coluna (emenda 1.14) — nove achados `fora-do-dicionario` a primeira volta. **E dois defeitos que so uma maquina apanhou, os dois do ensaio e nao do esquema:** a bateria inventou um `excepcao.sqlstate` que o `pg8000` nao tem (o codigo vem no campo `C` da mensagem do servidor, e o `db/tests/base.py` ja tinha o ajudante e os nomes) — dezasseis erros —, e a metade positiva do *append-only* contava linhas que a sessao da aplicacao nao podia ver, porque a ligacao do `ComBase` nunca confirma. **E um terceiro que o CI apanhou e eu nao, e e a licao deste documento:** declarar `consent_event.canal ∈ {whatsapp}` no dicionario fez o *gate* 3b passar a **exigir** um `CHECK` fechado nessa coluna em qualquer revisao que a crie, e a *fixture* **positiva** do canario do `canon_lint` criava-a sem ele. Eu corri as duas primeiras linhas do alvo `ci-3b` — o `dict_export --check` e o `canon_lint check` — e nao a terceira, o `canon_lint canario`; e ela derruba tambem o *gate* 4, porque o `test_o_canario_esta_verde` corre o canario dentro dos testes de unidade. **Correr a funcao de um gate nao e correr os testes dele**, e e a terceira vez que este conjunto paga essa licao. Sem *job* novo: o `esperados` do resumo nao muda. | Equipa KAMBA |
| 1.49 | Outubro 2026 | **KAM-018: o *gate* 8 passa a correr catorze *suites*.** A nova é `tests_modos`, e é a primeira que abre **três** ligações do **mesmo** papel: um `pg_advisory_xact_lock` só é exclusão mútua entre sessões diferentes, e o `comTenant` do `tenant_guard` recusa dois usos concorrentes da mesma ligação — com uma, as duas transacções sairiam em série e o ensaio provava que o JavaScript é sequencial. O que só aqui se prova está no §3: a guarda a **bloquear** à porta de uma transição em curso (medido: não resolve depois de 150 ms com a transacção aberta); duas transições concorrentes a deixarem **uma** transição e **um** evento pelo predicado `antes.mode = ANY(...)` sob `FOR UPDATE`, e não por quem leu primeiro; as 100 intercalações do critério 3 com semente **fixa** e corridas **duas vezes** para o provar (46 com o *echo* primeiro, 0 enviadas); o relógio das 24 h a contar do `handoffs.opened_at` quando não houve actividade humana, que é um `COALESCE` com subconsulta e um `max` sobre a tabela do KAM-019; e o `GRANT UPDATE (mode, last_human_activity_at)` da revisão `0016` a existir e a ser **por coluna**, com as quatro da identidade da conversa ainda vedadas. O estrato `critico` ganha `*/modos/*` — **e isso pede dois revisores que esta alteração não tem**, o que fica dito aqui, no comentário do `ci/thresholds.yaml` e na verificação do ticket. **Três mutações foram escritas, corridas e removidas**, as três por apagarem código inalcançável: duas guardas do `transicoes.ts` que nenhuma célula da tabela podia accionar — e a resposta foi **apagar as guardas** e afirmar o invariante num teste, porque uma guarda inalcançável dá a ilusão de proteger — e o `validarPayload` do evento, cuja precondição nenhum caminho alcança hoje; a chamada fica (é a regra do KAM-007) e o que a protege é um teste de paridade entre o que se monta e o que o contrato exige. **E três mutações sobreviveram e viraram testes:** o `FOR UPDATE` da transição, que só se mata correndo o SQL **sem** o *advisory lock*, e as duas escritas monótonas de `last_human_activity_at`, que só se matam com um *echo* fora de ordem — o caso real, porque a Meta não garante ordem nos *webhooks*. Sem *job* novo: o `esperados` do resumo não muda. | Equipa KAMBÁ |
| 1.50 | Outubro 2026 | **KAM-016: o *gate* 8 ganha sete propriedades na `tests_outbound` e a revisao `0017` na `tests`.** A revisao e a **`0017`** e nao a `0016` porque o KAM-018 reclamou aquele numero e chegou primeiro ao remoto — e a dele **nao cria tabela nenhuma**, pelo que o `TABELAS_ATE_0016` do `db/tests/base.py` tem as mesmas tabelas que o `TABELAS_ATE_0015` teria. O onboarding de canal vive em `packages/core-ts/src/onboarding/` e entra nesta *suite* pelas razoes dos tres tickets anteriores — escreve `tenant_channels`, usa o mesmo `apoio.ts` e os mesmos papeis — e por uma que nao tinha alternativa: **«0 subscricoes no WABA» le-se no `GraphFalso` do KAM-024, e esta e a unica *suite* do *gate* 8 que o monta.** A descoberta do X-05 passa de vinte e quatro para **vinte e cinco** tabelas e ganha receita de sementes para a tentativa de onboarding, com o canario no `waba_id` (a unicidade dele leva o `tenant_id`, pelo que os dois *tenants* podem semear o mesmo valor; o `phone_number_id` nao servia, porque a unicidade **dele** e global). **Tres defeitos que a maquina apanhou e eu nao, e os tres antes de a base entrar:** o cliente da Graph mandava o *code* e o `client_secret` no corpo `form-urlencoded`, pela RFC 6749 §4.1.3, e o `#trocarCode` do `GraphFalso` le `pedido.consulta.code` e responde `400` a quem nao o ponha la — alargar o simulador era passar a provar o cliente contra uma superficie alargada para lhe servir, pelo que se seguiu o simulador e a exposicao ficou **declarada** no `graph.ts`, no dicionario §3.20 e no `onboarding-canal.md` §6; a procura por «v2/v3» do criterio 1 estava escrita como `["']?[^3"']` e dava achado em `sessionInfoVersion: "3"` — o `["']?` casava vazio e o `[^3"']` casava a propria aspa —, pelo que o teste media a ortografia do canon e nao o codigo; e um `graph.ouvir()` a mais num teste ficou sem `fechar()` e o `node --test` **nunca terminou**, porque o processo tinha um socket a escuta. **E dois que o *gate* 3b apanhou, os dois da emenda:** declarar o dominio como `channel_onboarding.recursos_criados[].recurso` fez o `dict_export` colhe-lo como dominio da **coluna** `jsonb` e o gate exigiu-lhe um `CHECK (recursos_criados IN (…))` que ela nao pode ter — passou a `RecursoCriado.recurso`, qualificado pelo tipo, que e a correccao que a emenda 1.22 ja fez duas vezes; e o `waac_id` passou a ser nome do §3.20 e a extensao `tenant_channels.waac_id` ficou **redundante**, como o `token_ref` na emenda 1.22 (25 extensoes, eram 26). O `ci/thresholds.yaml` ganha **um** padrao — `*/onboarding/cifra.ts` no estrato `critico`, medido a 94,8% —, e o resto do modulo fica no `restante`, como o `qualidade/` e o `consentimento/`. Sem *job* novo: o `esperados` do resumo nao muda. | Equipa KAMBA |
| 1.51 | Outubro 2026 | **KAM-017: o *gate* 8 não ganha *suite* nova, ganha três ficheiros e doze grupos na `tests_outbound`, e a revisão `0018` na `tests`.** A coexistência vive em `packages/core-ts/src/coexistencia/` e entra naquela *suite* por uma razão que não é a dos quatro tickets anteriores: **ela lê `outbound_messages`**, que é a tabela daquela *suite*, e é dessa leitura que sai a regra do critério 7 — «um *echo* cujo `wamid` consta de `outbound_messages` é ignorado como actividade humana». Não há onde provar isso sem as duas tabelas na mesma base. Uma *suite* própria custava um ficheiro de arranque, um alvo no `Makefile`, uma entrada em `db/gate_bd.py`, outra em `db/correr_suite.py` e uma entrada em `ci/supply-chain/imagens.yaml` para levantar o mesmo PostgreSQL. **Os dois ficheiros de unidade entram pela prova por mutação**, pela razão que o `metering.test.ts` escreveu: as mutações na tradução dos seis motivos, na decisão do 2593109, nos três desfechos do *echo* e no `COALESCE` do aviso só por eles são apanhadas. O *gate* 8 passa a correr **610** mutações (eram 570), **40** delas deste ticket — seis da revisão e 34 de código. **Oito nasceram da revisão adversarial**, e duas delas prendem defeitos que tornavam critérios **inexecutáveis**: o `prazo_em` que não mordia na instrução (o prazo das 24 h era duro só a partir do momento em que alguém chamasse a varredura, e não há agendador) e o `GRANT UPDATE` que faltava ao `kamba_batch` (as três varreduras respondiam `42501`, porque são `UPDATE` sem `tenant_id` e só correm com `BYPASSRLS`). **O *gate* 6 ganha a receita de sementes da `channel_coexistence`** e a tabela entra na descoberta do X-05, que passa a **vinte e seis** — e são **seis** as listas daquele ficheiro a precisarem dela, não uma: as duas últimas só caíram depois de as quatro primeiras passarem, que é a lição que o KAM-016 já tinha escrito e esta repete; o `apagarTenant` do `tests_bd/apoio.ts` aprende a oitava tabela, e a nota que a sétima deixou lá escrita previu-a por extenso. **O *gate* 2 e o 3b não mudam de forma**, mas este ticket pagou-lhes uma lição que vale para quem vier: um valor de lista fechada que vá ao `outcome` de um registo confronta-se com o `logger/politica.ts` **antes** — os seis motivos de `PARTNER_REMOVED` vão em minúsculas por isso, e o código 2593109 **não pode ser registado de todo**, porque tem sete dígitos e o `DIGITOS_MAXIMOS` é seis. | Equipa KAMBÁ |
| 1.52 | Outubro 2026 | **KAM-115: o *gate* 8 passa a correr quinze *suites*.** A nova é `tests_avisos`, e é a primeira que leva **as duas** baterias do módulo no mesmo corredor — as regras (`tests/avisos.test.ts`, que corre também no *gate* 4) e o ensaio contra a base (`tests_bd/avisos.bd.test.ts`) —, pelo que a cobertura de `src/avisos/` se mede ficheiro a ficheiro contra o estrato `critico` e uma mutação de regra e uma de SQL provam-se no mesmo sítio. Abre **duas** ligações de `kamba_app` pela razão que a `tests_modos` escreveu para o *advisory lock*: um `ON CONFLICT DO NOTHING` só é desempate entre sessões diferentes, e com uma ligação as duas escritas saem em série e o ensaio prova que o JavaScript é sequencial. O que só aqui se prova está no §3: que as onze cadeias de `src/avisos/consultas.ts` **correm** (uma base falsa compara-as por texto e nunca as interpreta, pelo que um erro de sintaxe passava o *gate* 4 inteiro e falhava no primeiro aviso real); que a idempotência do critério 2 desempata entre duas transacções e não por quem leu primeiro; que o `owner_notices_lembrete_ck` recusa o quarto lembrete com `23514`; que a confirmação do critério 6 é **atómica**, porque a comparação do resumo e o prazo estão na instrução; que as três varreduras correm com `BYPASSRLS` e **não** correm como `kamba_app` — as duas metades, e a segunda é a que prova que o predicado sem `tenant_id` não é um descuido; que o endereço do dono não aparece em claro em coluna nenhuma; e o X-03 sobre as duas tabelas novas. O *gate* 6 ganha **duas** receitas de sementes e a descoberta do X-05 passa de vinte e seis para **vinte e oito** tabelas — e as **quatro** listas do `test_x05_catalogo.py` precisaram delas, com a quarta a falhar depois de as três primeiras passarem, exactamente como a nota do KAM-017 avisava. O `ci/supply-chain/imagens.yaml` ganha o lançador novo, pela lição que o KAM-018 pagou: um lançador de Docker não declarado derruba o *gate* 11 **e** os testes de unidade do `supply_chain`. **Três defeitos que só uma máquina apanhou, e o terceiro é o mais sério.** (1) O ensaio contra a base mostrou que o `criado_at` não podia vir do `now()` do servidor: os dois limites e os lembretes medem-se dele, e com o servidor a escrevê-lo o relógio acelerado media uma coisa e a base registava outra — a varredura dos lembretes não via episódio nenhum. É um defeito de **desenho** que em produção nunca apareceria, porque lá os dois relógios coincidem. (2) O `apagarTenant` do `tests_bd/apoio.ts` não conhecia as duas tabelas novas, e o `DELETE` do *tenant* rebentava com `23503` **depois** de os testes passarem: o `after` que fecha as ligações nunca chegava ao fim e o `node --test` não acabava — trezentos segundos de silêncio, sem uma linha de saída. O lançador desta *suite* passou a devolver a **saída parcial** quando o tempo estoura, porque um ensaio pendurado sem saída não se investiga. (3) A prova por mutação foi a **primeira coisa a executar** a bateria de esquema deste ticket — o *gate* 8 correu antes de ela existir —, e encontrou quatro testes a falhar com `25P02` em vez de `23514`: cada caso negativo precisa do seu `SAVEPOINT`, e o `ComBase.assertErroSql` já fazia isso. A lição não é sobre `SAVEPOINT`: é que uma bateria nova tem de correr no seu *gate* **depois** de ser escrita, e não antes. Sem *job* novo: o `esperados` do resumo não muda. | Equipa KAMBÁ |
| 1.53 | Outubro 2026 | **KAM-025: o *gate* 8 passa a correr dezesseis *suites*.** A nova é `tests_agr`, e é a primeira que é **Python puro** e não corre nem Node nem fila — o AGR é um processo Python, o consumidor da fila é um *shim* em TypeScript (`ADR-L004`, Decisão 1) e a porta do AGR é HTTP. O que só aqui se prova está no §3: que o `pg_advisory_lock` de **sessão** é exclusão mútua entre sessões (com uma ligação não há forma de o medir — o PostgreSQL conta as tomadas, e a segunda na mesma sessão é concedida de imediato, pelo que um teste com uma ligação dizia «passou» sem medir nada); que a tranca **larga quando a ligação morre**, com um `SIGKILL` a sério num processo filho, que é o critério 4 e é o que dispensa um temporizador — um TTL expiraria com o dono vivo; que a chave desta tranca **colide** com a do `pg_advisory_xact_lock` dos modos (KAM-018), porque o `thread_id` **é** `tenant_id:contact_id` — uma afirmação sobre o `hashtextextended` que só a base confirma, e é ela que faz uma transição de modo em curso travar a entrada de um turno; que as quatro cadeias de `consultas.py` **correm**; que o `EXISTS` sobre `handoffs` filtra pela **conversa** e não pelo *tenant* (se filtrasse pelo *tenant*, um *handoff* fechava a porta a todas as conversas da loja e a resposta continuava plausível); e o X-02, incluindo dentro do `EXISTS`. Corre também o executor verdadeiro: 20 mensagens da mesma `thread_id` em série, sem sobreposição e pela ordem de chegada, e a repetição de um turno com `idempotency_key = turn_id:seq` a dar 0 duplicados. **Duas tensões entre critérios do próprio ticket ficaram escritas em vez de resolvidas em silêncio:** vinte mensagens concorrentes distam muito menos de 1,5 s, pelo que a coalescência do critério 3 e as «20 em série» do critério 2 não podem valer ao mesmo tempo, e com o tecto por *tenant* a 3 as vinte davam dezessete recusas — a leitura adoptada (que o critério 3 autoriza ao dizer «configurável») é desligar os tectos a `0` para medir a tranca, e cada tecto tem bateria própria. **E a contagem em prosa do §3 estava atrasada duas *suites* e não uma:** dizia «catorze» e listava catorze, o `Makefile` corria quinze desde o KAM-115 e a linha 1.52 escrevia «quinze» — a prosa e a linha de versão discordavam, e nenhum *gate* as compara. Fica corrigida, com a `tests_avisos` nomeada onde faltava; a dívida dos ordinais está em `dividas-documentais.md`. Sem *job* novo: o `esperados` do resumo não muda. | Equipa KAMBÁ |
| 1.54 | Outubro 2026 | **KAM-027: a superfície 3 passa a ler três formas.** A nova é a dos **gates** (chave de topo `gates`, `registry/gates.yaml`): o *modo* de cada uma das seis validações de arranque de `tecnica/02_Agent_Runtime_Verticais.md` §5.2, com o ticket que a desbloqueia. `bloqueio` é a omissão e não se escreve — uma validação que o ficheiro não nomeie falha fechada —, só o `aviso` se declara, e um `aviso` sem `credor` com a forma `KAM-NNN` é recusado: um atalho sem o ticket que o fecha não é atalho. A lista de nomes de validação é **fechada** nos dois lados (`tools/canon_lint/registo.py` e `kamba_agr/registo/validar.py`, com um teste a confrontá-las), porque um `tool` escrito por `tools` desligava a validação em silêncio. A superfície passa de 1 para 4 ficheiros, com as duas verticais do EPIC-03 (`vendedor.yaml`, `servicos.yaml`) — e nenhuma delas podia ser escrita à letra do §5.1: o `valor_max_pedido_kz` daquele exemplo é a variante que a emenda 1.13 substitui, e o lint trata-a como achado de nível 1. **Uma negativa por regra**, em `TestGates`, pela razão que o `TestPlanos` escreveu para a segunda forma. Corrigido de passagem: um `modo` fora dos dois dava **dois** achados — o do modo e o do `credor` «de quem espera» — para o mesmo defeito, e o segundo diria o contrário do que devia se o modo pretendido fosse um `aviso` mal escrito. Sem *gate* novo: o `esperados` do resumo não muda. | Equipa KAMBÁ |
| 1.55 | Outubro 2026 | **KAM-028: o `lint_arch` passa a correr três passos.** O novo é `tool-schema` (`tools/lint_arch/tool_schema.py`), e é o critério 3 do ticket — «falha o build» — mais a segunda metade do `tecnica/08` §3.2. Entra no *gate* 2 (e no 11, que já chamava o `lint_arch`) e **não abre *gate* novo**: `esperados` continua em 9 no *gate* 9 e o número de *jobs* não muda. Verifica a **fonte** com o `ast` e não os modelos importados, porque o `lint_arch` corre antes de qualquer instalação; a mesma regra é aplicada em execução pelo `tls/especificacoes.py`, e as duas listas de parâmetros proibidos são confrontadas por um teste para não divergirem. Das catorze baterias novas, **seis são canários** — sem elas, um `check` que devolvesse sempre `[]` passava. O *gate* 8 continua em dezesseis *suites*: as baterias do TLS contra a base entram na `tests_agr`, que já existia. | Equipa KAMBÁ |
| 1.56 | Outubro 2026 | **KAM-029: o *gate* 3b passa a saber que um domínio fechado pode crescer.** Não é regra nova nem *gate* novo — é um defeito do motor, e este ticket foi o primeiro a tropeçar nele. O `canon_lint` comparava o `CHECK` de **todas** as revisões com o dicionário de hoje, pelo que a revisão que criou um domínio ficava «em falta» no dia em que ele crescesse: `tool_audit.error_code` passou de dez para onze valores (a `0022` faz `DROP CONSTRAINT` + `ADD CONSTRAINT`) e a `0021` passou a dar achado de nível 2 por declarar os dez. **A consequência era geral e não deste ticket: nenhum domínio fechado deste repositório podia crescer**, e a única saída era editar uma revisão já fundida — coisa que aqui nunca se fez (cada uma das 22 revisões tem **um** *commit*, do seu próprio ticket; medido com `git log` por ficheiro). A dispensa é **nomeada e não inferida**: `ci/canon-lint.yaml` ganha `dominios_historicos`, uma entrada por declaração histórica com revisão, tabela, coluna, ticket, razão e data, e `falta` não se cobra só nessa revisão e nessa coluna. **A primeira versão inferia-a da ordem dos ficheiros e foi reprovada pela revisão adversarial, com três buracos demonstrados** (`analises/ANALISE-31`, achado 5): não exigia prova de `DROP CONSTRAINT` — pelo que um `ADD CONSTRAINT` com nome novo **ao lado** do antigo deixava a base a recusar e o *gate* a dizer conforme, que é o defeito que a `0022` existe para evitar —, o leitor de revisões lê o `downgrade` e uma declaração de lá amnistiava as anteriores, e a ordem era o `sorted()` do caminho e não a cadeia. Uma lista nomeada não infere nada, e os três fecham por construção. **O excesso continua a cobrar-se sempre**, histórica ou não, e é isso que o separa de uma dispensa: um valor que o dicionário já não tem é achado em qualquer revisão. O que a lista **não** verifica está escrito nela: não confere que a revisão exista nem que continue a declarar o domínio — a verificação de existência esteve lá e saiu, porque o arnês de canários do *gate* corre sobre cópias **parciais** da árvore e ela rebentava-o. **Duas baterias novas**, a primeira com quatro asserções: sem entrada a falta cobra-se, com a entrada certa passa, com uma entrada que nomeie **outra** revisão não passa, e o excesso cobra-se nos dois casos. Sem *gate* novo: o `esperados` do resumo não muda. | Equipa KAMBÁ |
| 1.57 | Outubro 2026 | **KAM-030: o `lint_arch` passa a correr quatro passos, e o leitor de Dockerfiles passa a ler os `RUN pip install`.** O passo novo é `aliases` (`tools/llm_config`), e é o critério 7 do ticket: o `llm/aliases.yaml` tem `versao` em SemVer e o conteúdo fixado por *hash* em `ci/llm-aliases.lock`, e mudar o conteúdo sem subir a versão **reprova**. O *hash* **exclui os comentários**, e isso não é detalhe: o cabeçalho gerado nomeia a `versao`, pelo que *hashear* o texto inteiro punha a versão dentro do *hash* e «mudou o conteúdo e não a versão» deixava de se distinguir de «mudou a versão» — o passo ficava a não verificar nada. Foi o defeito da primeira versão, e há uma bateria só para ele. Entra no *gate* 2 (e no 11, que já chamava o `lint_arch`) e **não abre *gate* novo**; o `esperados` do resumo não muda. **A segunda metade é um defeito de cobertura, não uma regra nova:** o `manifests.from_dockerfile` lia `FROM` e `ARG` e **não lia `RUN pip install`**, pelo que a quarta cláusula do critério 1 do KAM-030 — «`pip install litellm` na *build* reprova o lint» — era a única das quatro **sem máquina a impô-la**: a entrada `litellm` de `tools/blocklist.yaml` é `kind: any` e está lá desde o KAM-067, mas nenhuma declaração PyPI saía de um Dockerfile para ela se aplicar, e um `RUN pip install litellm==1.82.7` passava limpo. Vale para qualquer pacote bloqueado — o `langgraph-api` do ADR-002 corria o mesmo risco. **A primeira versão do leitor tinha dois defeitos, e os dois têm canário:** levava o resto da linha inteira, pelo que um `RUN pip install -r req.txt && pip3 install x` dava os nomes `&&`, `pip3` e `install` como pacotes **e perdia o segundo `pip install`**; segmenta-se pelo *shell* primeiro. **O *gate* 11 ganha um passo de instalação:** o inventário de imagens passou a ter uma entrada com `cosign: verificar` — a primeira imagem assinada que o repositório referencia —, e sem o binário o *gate* falha **fechado** com `cosign-sem-binario`, que é o comportamento certo e já era o dele. Instala-se o `cosign` 3.1.4 com `sha256` **lido da *release*** e conferido antes de correr; não se usa a acção oficial `sigstore/cosign-installer` porque era uma acção de terceiros com `contents: read` naquele *job*, e o `tecnica/08` §4.8 manda o mínimo de superfície. **E corrige-se uma suposição em código já fundido:** o `tools/supply_chain/cosign.py` montava sempre o comando do fluxo *keyless* (`--certificate-identity`, `--certificate-oidc-issuer`), com a própria nota dele a dizer que a forma era «lida de memória: NÃO VERIFICADO» e que «quem ligar a primeira imagem confirma-a nessa altura». É esta, e a suposição estava errada: o LiteLLM assina **com uma chave** (ECDSA P-256) e a assinatura **não tem certificado**, pelo que não existe identidade OIDC nem emissor para escrever. O comando passa a sair do material que a entrada declara — `--key` ou os dois `--certificate-*` —, o inventário ganha `cosign_chave_publica`, e uma entrada com as duas formas é **recusada**: não se saberia qual delas foi verificada. Três suites novas no corredor de mutações (`llm_config`, `lint_pip_na_build`, `cosign`). Sem *gate* novo. | Equipa KAMBÁ |
| 1.58 | Outubro 2026 | **KAM-030, revisão adversarial: o passo `aliases` passou a ser um *gate* de *bump*, e antes não era.** O `escrever` do `tools/llm_config` reescrevia o `ci/llm-aliases.lock` com a `versão` **actual** e o *hash* novo, pelo que o fluxo que a própria documentação manda seguir — «mude o alias, corra `escrever`» — deixava o `check` **conforme sem *bump* nenhum**: trocar `por_decidir` por um modelo a sério e correr `escrever` dava exit 0 com a versão em 1.0.0, e o proxy passava a servir um modelo que o artefacto versionado nunca nomeou. O que o passo apanhava era *staleness*, não SemVer. O `escrever` **recusa-se** agora (`BumpEmFalta`, exit 1) quando existe um *lock* cuja `versão` é igual à dos aliases e cujo *hash* difere — e isso não precisa do ramo base: se aquela versão foi fixada com outro conteúdo, o conteúdo mudou depois. **E o passo passou a ler o `llm/precos.yaml`**, que não passava por máquina nenhuma e é o ficheiro que decide o `custo_usd` de toda a linha de `dat.llm_call_log`: um `O.10` com a letra O passava todos os *gates* e punha o AGR a sair com **7** no arranque seguinte, em produção. Verifica-se que se lê, que as linhas estão completas, e que nenhuma tarifa **que um alias usa** está expirada — só as em uso, porque a tabela é um catálogo de candidatos (KAM-040) e varrê-la toda punha o arranque a falhar a 2027-01-01 por um modelo que ninguém escolheu. **O leitor de `RUN pip install` ganhou cinco formas** (`sh -c`, `bash -lc`, a forma exec `RUN ["pip", …]`, o tab depois do `RUN`, e uma opção antes do `install`); três continuam a escapar — `eval`, `xargs` e o *heredoc* do BuildKit — e isso é um limite aceite com a lacuna **medida por um teste** que falha quando alguém a fechar (dívida 119). **E a declaração passou a levar o especificador de versão**: saía vazia, pelo que uma entrada com `forbidden_below` dava achado mesmo correctamente fixada, a dizer «a versão não está fixada exactamente ('')» — que mente. Sem *gate* novo: o `esperados` do resumo não muda. | Equipa KAMBÁ |
| 1.59 | Outubro 2026 | **A prova por mutação nocturna nunca mediu nada, e passa a medir.** Correu todas as noites desde 2026-10-16 e falhou em todas — onze —, sem uma única das 783 mutações medida. O *job* das fatias instalava só `db/requirements/migrations.txt`, e a lista mede também a *suite* `agr_unit` e sete *suites* de `tools/`: sem o `langgraph`, o `pydantic` e o fecho de `tools/` a cópia sem mutação não carregava e o corredor **recusava-se a medir**, que é o comportamento certo. Passa a instalar os três fechos, nas duas chamadas do `$(VENV)/.stamp` do `Makefile`. Tirado esse obstáculo, apareceram mais quatro, cada um escondido pelo anterior: a cópia da *suite* `cosign` não levava o `lint_arch`, o `sbom` e o `ci_waivers`; a dos `contratos` não levava o `registry/`; o `tools/llm_config/cli.py` procurava o `kamba_agr` na árvore que *linta* e não na árvore onde a ferramenta vive; e o `test_aplicaveis_sai_com_zero_sobre_a_lista_real` — **anterior a tudo isto** — afirma coisas do repositório e corria dentro de uma cópia parcial, pondo a linha de base da própria *suite* `tests` vermelha e as suas 174 mutações fora de alcance. **A guarda nova** (`db/tests/test_mutacoes.py`) faz a cópia de cada uma das oito *suites* de `tools/` e corre-lhe a bateria com a árvore real fora do `sys.path`: mede num PR o que antes só se media às 02:10, e está medido que fica vermelha com qualquer das receitas antigas. Não usa `skipUnless` — «num gate, saltar é falhar» —, define-se só quando há `.git`. **A sexta falha era de ambiente outra vez:** a `tests_avisos` (69 mutações) corre uma bateria **Node** contra a base, e o *job* instalava só Python, por uma decisão escrita no ficheiro — «eram minutos de Node × seis *runners*, por noite». As fatias passam a usar a acção `preparar`, a mesma dos *gates* 4, 6 e 8, o que também tira de lá a segunda receita: foi uma segunda receita que divergiu da primeira sem ninguém notar durante onze noites. **E a vigia de `ci.yaml` passa a exigir `success`**: media só a **idade** da última noite concluída, e uma noite vermelha também conclui, pelo que passou verde onze vezes enquanto o alarme que abriu o *issue* #3 na primeira noite ficava aberto, sozinho e sem leitor. O alarme estava feito para a falha que se imaginou — a noite que deixa de correr — e a falha real foi a noite que corre e falha. Sem *gate* novo: o `esperados` do resumo não muda, e a vigia continua `continue-on-error`. **A primeira medição, a 2026-10-26: 783 mutações corridas, 35 não apanhadas** — 32 sobreviventes e 3 `PROVA INVALIDA`, 4,1% de sobrevivência. Uma das sobreviventes é do KAM-030 e fica corrigida; as outras 31 são trabalho dos seus tickets, e são o que onze noites de silêncio escondiam. **E o custo ficou medido**, que era a caixa vazia do DoD do KAM-143: 43, 46, 51, 52, 54 e **75** minutos nas seis fatias, contra um `timeout-minutes` de 90 — a pior ia a 83% do tecto, a uma noite mais lenta de morrer por tempo sem ninguém saber porquê. Recalibrado para 150, o dobro da pior fatia medida. | Equipa KAMBÁ |
| 1.60 | Outubro 2026 | **As listas de `../ci/backlog-allow.yaml` esvaziaram, e a descrição do *gate* 3c passa a dizê-lo.** O terceiro ponto das decisões do *gate* afirmava, no presente, que o estado conhecido está declarado naquele ficheiro; desde o KAM-167 não está — as três chaves estão ausentes e as duas verificações falham desde o primeiro dia, sem dispensa possível. É a promessa que o KAM-138 escreveu («quando as listas esvaziarem, as duas passam a falha sem ninguém mexer no código») a cumprir-se, pelo que a linha não se apaga: passa ao passado e ganha o registo de quem pagou o quê. As 26 declarações iniciais fecharam-se **todas** por pagamento, nenhuma por renovação. Nenhuma regra de bloqueio muda aqui. | Equipa KAMBÁ |
| 1.61 | Outubro 2026 | **KAM-042: o `lint_arch` passa a correr cinco passos.** O novo e `medusa` (`tools/lint_arch/medusa.py`), e sao os criterios 3 e 4 desse ticket — «o `medusa-config` com `rbac`, `auth-oidc` ou `policies` reprova o CI» e «nenhum import do SDK do Medusa nem acesso a BD `medusa` fora de `services/com/`». Entra no *gate* 2 (e no 11, que ja chamava o `lint_arch`) e **nao abre *gate* novo**: o `esperados` do resumo nao muda. Das 22 baterias novas, **dezenove sao canarios**, e metade deles prova que o *lint* **nao** morde onde nao deve — nomear uma *flag* EE num comentario e documentar o controlo, e o `medusa-config.ts` do spike fa-lo de proposito. **Tres precisoes que sairam de ler as fontes e nao de as supor:** o esquema do Medusa e o `public` e nao um esquema `medusa` (o proprio `medusa-config.ts` do spike di-lo), pelo que «acesso a BD medusa» e a **base** `kamba_medusa` — um *lint* que procurasse `medusa.` ficava verde sobre nada, para sempre; as *flags* em comentario nao falham, pela mesma razao que o `ee.py` do spike salta comentarios; e cobrem-se **cinco** *flags* onde o criterio nomeia tres, porque as outras duas sao as da correccao 3 do `tecnica/03` §3.4 (`MEDUSA_FF_RBAC` e `MEDUSA_FF_RBAC_FILTER_FIELDS`, a segunda «nao nomeada em nenhum criterio»). **E um canario pagou-se no primeiro minuto:** o despojador de comentarios aplicava `#`, `//` e `/* */` a tudo, e o `//` dentro de `postgresql://host/kamba_medusa` abria um «comentario» que comia o nome da base — o *lint* ficava verde sobre uma cadeia de ligacao ao Registo, que e exactamente o que ele existe para apanhar. Passou a ser por linguagem. **O que ele nao impoe esta escrito:** a metade do criterio 4 que e sobre **quem chama** (a TLS com o `tenant_id` em cabecalho), porque um *lint* sobre chamadores e um aviso; e as cadeias de ligacao do `infra/compose/`, porque um `DATABASE_URL` para o `kamba_medusa` e legitimo sob o bloco `com:` e nao o e sob o `agr:`, e um *lint* por linha nao sabe em que bloco esta. | Equipa KAMBÁ |
| 1.62 | Novembro 2026 | **KAM-170: o *gate* 3 passa a resolver as citações de secção (`§N`).** A descrição do §3 ganha o passo e, com ele, **o que o passo não apanha** — porque prometer cobertura a mais é pior do que não ter portão. A origem da lição é o achado **C-03** da `analises/ANALISE-44-KAM-169-origem-do-golden-set.md`, que fica como registo datado e não se reescreve. | Equipa KAMBÁ |
| 1.63 | Novembro 2026 | **KAM-164: o §7 ganha a lacuna 30 — uma verificação que existe e não bloqueia.** A verificação do título do PR (`../.github/workflows/titulo-do-pr.yaml`, contexto `titulo do PR — forma convencional`) corre em `pull_request` com `types: [opened, edited, reopened, synchronize]` e tem canário próprio, mas **não** entra nos `required_status_checks` nem no espelho: pelas razões das lacunas 17 e 28, escrevê-la só no espelho tornava-o falso e aplicá-la no GitHub precisa de `administration: write`. Também não bloqueia pelo *job* de resumo, ao contrário dos *gates* 3b, 3c, 6, 7 e 8 — vive em *workflow* próprio porque precisa do `edited`, e pô-lo no `ci.yaml` faria os doze *jobs* bloqueantes correrem a cada emenda de título. **Não é *gate* e não entra no §2:** a numeração do §2 é a do `../specs/01_Engineering_Standards_e_Handoff.md` §4, e esta verificação não tem número lá; o `esperados` do resumo também não muda. | Equipa KAMBÁ |
| 1.64 | Novembro 2026 | **KAM-002: a chave do cache do `.venv` passa a levar a versão de patch do interpretador, e o escape ganha portão.** A chave de [`../.github/actions/preparar/action.yaml`](../.github/actions/preparar/action.yaml) era `venv-<os>-<hash dos requirements>` e não dizia nada sobre o Python, enquanto o `python-version: "3.12"` flutua no patch de propósito. Um `.venv` leva o `bin/python3` como *symlink* para `/opt/hostedtoolcache/Python/<versão>/x64`, pelo que uma entrada construída com um patch fica pendurada em qualquer *runner* que sirva outro — e **não se cura**, porque o `actions/cache` só escreve quando há *miss*. **Medido a 2026-11-03, na corrida `41636240093`:** os sete *jobs* do `ci.yaml` que usam a acção apanharam a rolagem da imagem a meio — os *gates* 1, 4, 6, 7, 8 e 11 em CPython **3.12.15** passaram e o *gate* 2, em **3.12.16**, falhou com `[Errno 2] ... '.venv/bin/python3'` sobre um cache restaurado a 100%. **A acção tem oito consumidores e não sete** — o oitavo é o `fatias` do `mutacoes.yaml`, que é um bloco e uma matriz de seis —, pelo que são **13 *jobs*** a partilhar a entrada; a primeira versão desta linha dizia «os sete», e foi a revisão adversarial que o apanhou. Completada a rolagem, a entrada de 25 de Outubro partiria os treze em todos os PRs e na `main`; e **durante a rolagem** apagar a entrada não corrigia nada, porque enquanto há dois patches em serviço nenhuma entrada única serve os dois lados (completada a rolagem já bastaria, e a primeira versão afirmava-o sem esse âmbito). O portão é o [`../tools/lint_arch/tests/test_ci_preparar.py`](../tools/lint_arch/tests/test_ci_preparar.py), **seis** ensaios: a chave na forma inteira, com os ficheiros do `hashFiles` lidos dos pré-requisitos do `$(VENV)/.stamp` do `Makefile` em vez de escritos no ensaio; o `id` citado é mesmo o do passo do `setup-python` — uma expressão que não resolve rende **cadeia vazia** e degradaria a chave em silêncio; **a ausência de `restore-keys`**, que sustenta tudo o resto e cuja reintrodução passava 4/4 verde na primeira versão, com a linha pronta a copiar do `cache do pnpm` três linhas acima; a acção é o único sítio que define este cache, varrendo `*.yaml`, `*.yml` e outras acções compostas; e os consumidores contam ***jobs*** e não blocos de YAML, que era a mesma falha de denominador dentro do portão que a devia impedir. Verificado nos dois sentidos: 6/6 verdes com a correcção, e **oito variantes de regressão todas vermelhas** — incluindo as quatro que a primeira versão deixava passar. | Equipa KAMBÁ |
| 1.65 | Novembro 2026 | **KAM-173: o *gate* 4 ganha um passo e nao um *job*.** O `ci-4` passa a depender de `ordem-dos-ensaios`, que corre `libs/py-core/tests` e `services/agr/tests` outra vez na ordem inversa e exige verde — cada ordem no seu processo, porque duas no mesmo mediam a passagem anterior e nao a ordem. O `.github/workflows/ci.yaml` **nao** e tocado, pelo que nenhum contexto novo entra no *ruleset* de `main`. Medido antes: **um** teste de `libs/py-core` mudava de resultado com a ordem invertida (e **zero** em `services/agr`), e o escape que o motiva esta no KAM-163, onde o ensaio da correccao passava por acidente da ordem alfabetica das classes. Com canario de **duas** metades, uma a morder e uma a distinguir. **As suites de `tools/` ficam de fora**, com o custo medido — as **18** de antes deste alvo levam **1 911 s** numa passagem, **1 422** deles da `supply_chain` so — e com a medicao feita de qualquer modo: **as 18** sem mudanca de resultado, a `supply_chain` incluida. | Equipa KAMBÁ |
| 1.66 | Novembro 2026 | **KAM-174: o *gate* 2 passa a ler as mensagens dos *commits* que o PR acrescenta, e sem *job* novo.** O alvo `lint-arch` ganha dois passos — `commit-range` e `commit-range-canario` —, pelo caminho do `log-lint`, do `money-lint` e do `env-lint`: um *job* novo acrescentava um contexto exigido ao *ruleset* de `main`. O `esperados` continua em **11** e os `needs:` não mudam. Até aqui a forma do assunto era imposta só pelo *hook* local, que se dispensa com `--no-verify` e não existe antes de `make hooks` — e com `squash_merge_commit_title: COMMIT_OR_PR_TITLE` um PR de um só *commit* leva esse assunto para o `main` sem nada do lado do servidor o ler (dívida 173, **riscada aqui**). Reusa o `check_commit_message` e a fonte única `../tools/conventions.json`; nenhuma segunda cópia da expressão regular, e o `test_conventions.py::TestFonteUnicaDaForma` continua verde sobre os ficheiros novos. **O intervalo é do primeiro ao segundo pai do *merge ref***, medido em `refs/pull/112/merge` (pai 1 = base, pai 2 = cabeça) e **não** o do *gate* 9, cuja base cresce quando a `main` anda e avermelharia PRs alheios; o *merge* sintético fica fora **por construção** e o canário prova-o com as `exemptHeaderPatterns` retiradas. Os cinco accionamentos estão escritos numa função pura com testes, e um accionamento não escrito é vermelho; em `push` e em `workflow_dispatch` a passagem **não corre**, em modo declarado. O *job* ganha `fetch-depth: 0` — tinha a profundidade 1 por omissão —, e o custo está medido dos dois lados: o clone passa de **1 895 para 5 905 objectos** e de **8,2 para 16,5 MiB** de *pack*, e em tempo de relógio o passo `checkout` passa de **2 s para 4 s** enquanto o `make ci-2` fica nos **8 s** (os dois passos novos custam ~0,14 s, abaixo da resolução); o *job* inteiro vai de 29 s a 36 s, com os restantes 4 s no `preparar`, que este ticket não toca. Medido nas corridas `41649947908` e `41668266259`, uma observação de cada lado. **Critério 9 decidido:** o `commitlint` fica como via local, porque o `config-conventional` traz o seu próprio *parser* e ligá-lo ao CI punha lá uma segunda implementação da forma; a paridade das duas vias já tem portão (`TestFonteUnica`). As 22 a 30 linhas de `main` fora da forma ficam como estão e a dívida 170 **não** foi reescrita. | Equipa KAMBÁ |
| 1.67 | Novembro 2026 | **KAM-174, revisão adversarial: um assunto que começa por `#` passava o portão, e o *gate* 2 passa a recusá-lo.** Era o achado BLOQUEADOR A1, medido: `check_commit_message` descartava **todas** as linhas que começam por `#` antes de escolher o cabeçalho — certo para o *hook*, cuja entrada é o `COMMIT_EDITMSG` **antes** do *cleanup*; errado para uma mensagem **já guardada**, que passou pelo *cleanup* e onde um `#` sobrevivente é conteúdo. Com `-m` o *cleanup* é `whitespace`, que não tira comentários, pelo que `git commit -m '#123 arrumacoes' -m 'fix(KAM-174): …'` guarda `#123 arrumacoes` como `%s` e o portão dava **0 achados** — num PR de um só *commit*, esse assunto ia para o `main`. `check_commit_message` ganha `tirar_comentarios`, que distingue as duas **entradas** e não duas regras (a forma continua a vir toda de [`../tools/conventions.json`](../tools/conventions.json)), e o portão passa `False`. O que o *hook* continua a aceitar está escrito no §3. **Mais seis achados fechados por teste:** a metade do intervalo do canário era esvaziável sem nada ficar vermelho (A2); o `exigir_commits` era removível do `cli.py` (A3); o `specs/01` §5 contradizia-se na bala seguinte à corrigida (A4); a lista de dívidas foi alterada sem linha de versão (A5, agora 1.89); o comentário do [`../.github/workflows/titulo-do-pr.yaml`](../.github/workflows/titulo-do-pr.yaml) afirmava no presente o que deixou de ser verdade (A6); e um *merge ref* com mais de dois pais dava um intervalo parcial em silêncio, que passa a ser vermelho (A7). **Dois declarados e não corrigidos:** um ramo sem antepassado comum (A8), não alcançável por `pull_request`, escrito no «o que não cobre»; e a redundância da passagem sem isenções (A9), que a própria revisão mediu como redundância e não cobertura. Sete mutações aos achados, todas vermelhas. | Equipa KAMBÁ |
| 1.68 | Novembro 2026 | **KAM-174, seguimento: o *gate* 2 deixa de recusar dois rodapés seguidos.** O `_check_body_and_footer` exigia linha em branco antes de **cada** linha que batesse num *token* de rodapé, em vez de antes do **primeiro** do bloco — pelo que `Co-authored-by` duas vezes, ou `Refs:` seguido de `Signed-off-by:`, eram recusados. É a forma normal de os escrever e é a que o GitHub compõe no *squash*. **O defeito é anterior** (vem do KAM-164) **e o KAM-174 tornou-o bloqueante**: até ele nenhum portão lia mensagens de *commit*, pelo que só mordia a quem tivesse o *hook* instalado; desde a fusão do `c75d5234`, qualquer PR com dois co-autores ficava vermelho sobre uma mensagem correcta. **Era também divergência face ao `commitlint`** — o `footer-leading-blank` dele verifica a **secção** de rodapé, não cada linha —, que é a classe que o [`../tools/conventions.json`](../tools/conventions.json) existe para impedir. Encontrado a passar a mensagem do próprio *merge* do KAM-174 pelo portão que ele acabara de ligar. Quatro ensaios novos e dois positivos no canário, para ficar provado **no portão**; e duas mutações — voltar ao comportamento antigo e desligar a regra por inteiro — ficam **as duas** vermelhas, que é o que impede a correcção de ser «deixar de verificar». | Equipa KAMBÁ |
| 1.69 | Novembro 2026 | **KAM-183**: **lacuna 31** — a coerência interna de um bloco de ticket passa a ter instrumento (`tools/lint_bloco`, alvo `make bloco-lint`, 33 testes, canário de 4 negativas e 4 positivas) e **não** a ter *gate*, pela razão do `obs_lint` do KAM-080. A regra compara a caixa com a coluna `Estado` **par a par** e não em contagem. **A medição decidiu a forma:** a regra tal como pedida punha **121 dos 125** blocos a vermelho, porque a coluna de `Estado` usa **52** primeiras-palavras distintas e **19** tabelas não a têm. Devolvem-se três regras com a taxa de alarme de cada uma — a estrutural (23% dos blocos emparelhados) e a dos números (**25%** dos pares com números), que é a que teria apanhado o escape que custou uma fusão. | Equipa KAMBÁ |
| 1.70 | Novembro 2026 | **KAM-137: a lacuna 29 muda de natureza, e o `id` do público fica escrito.** O *ruleset* do `albinoJimy/kamba-plataforma` **existe** desde 2026-10-18 (`id` **25359475**), criado pelo fundador — e a lacuna 29 continuava a dizer que o repositório «não tem *ruleset* nenhum». Era o espelho de um facto a envelhecer em silêncio, que é o modo de falha que este ticket existe para fechar, desta vez na prosa e não no `main.json`. **Medido a 2026-11-07 em duas superfícies que se cruzam** — `gh api` cru e o `make ruleset`: os **sete** contextos exigidos, `bypass_actors` **vazio**, `enforcement: active`, `conditions`, `name`, `target` e as quatro regras são **exactamente** os do espelho nos dois alvos; diverge **um** parâmetro, `rules.pull_request.require_extra_approval_for_unattributed_changes`, a `true` no espelho e no privado e a **`false`** no público. **O lado fraco está no repositório onde os PR são abertos**, e com `required_approving_review_count` a 0 nos dois (lacuna 16) é **hoje** o único parâmetro do bloco `pull_request` em que os dois alvos não dizem o mesmo — frase datada de propósito, porque deixa de valer no instante em que o fundador repuser o GitHub. **Ninguém encenou esta divergência**, e o crédito do achado **não é deste ticket**: a revisão adversarial do KAM-164 mediu-a a 2026-11-03 e registou-a na **dívida 171** de [`dividas-documentais.md`](dividas-documentais.md), que nomeava o KAM-137 como dono do espelho e da lista de alvos. O que este ticket fez foi confirmá-la por execução, pagar os três passos que a dívida pedia e riscá-la. Fechar a divergência é **acto do fundador** nos dois sentidos possíveis, e **não se baixa o espelho para calar o vermelho**. O `ruleset_id` do público passa a estar declarado em [`../ci/ruleset.yaml`](../ci/ruleset.yaml): sem ele a resolução é só pelo `name` e um `delete`+`create` ficava invisível. O [`README.md`](../.github/rulesets/README.md) do *ruleset* leva agora os **dois** `id`, e **três** testes exigem que concordem com os declarados: os comandos de exportação (`/rulesets/NNN`), a **tabela** de cabeçalho e as **ligações de reposição** (`/rules/NNN`). **Um custo nos testes, medido e não previsto:** as *fixtures* tinham o `id` do público escrito à mão (`99`), e declarar o verdadeiro punha `tudo_conforme()` a valer como **recriação** do *ruleset* — os `id` passam a ser **lidos da configuração** e não copiados. **E a revisão adversarial deste ticket reprovou a primeira versão dessa emenda, com três achados que valem mais do que o ticket:** (1) o teste novo que dizia «prender as duas superfícies» era **tautológico** — os dois lados eram `config.ler(ROOT)` —, e foi substituído pelos dois que prendem a tabela e as ligações, cada um provado por mutação; (2) uma **isenção dirigida** ao único parâmetro divergente, no `_parametros` do comparador, **passava as 130 provas**, porque a bateria que havia prova a *ausência* de parâmetros iterando sobre `PARAMETROS_DE_POLITICA` — oráculo importado do alvo; fecha-a uma lista **escrita à mão** dos oito parâmetros de `pull_request` com um valor divergente para cada, mais a asserção de que a lista cobre o espelho inteiro; (3) a nota de fecho da **lacuna 15**, cinco linhas acima da 29, continuava a dizer em presente que o público «não tem *ruleset* nenhum» — a quarta superfície da mesma afirmação, e a dívida 171 tinha sido riscada como paga sem ela. **133** testes, de 129. As caixas 3 e 7 dos critérios e as quatro linhas de DoD do bloco continuam **abertas, com o credor nomeado**: dependem de actos do fundador, e nenhuma se marca por este trabalho. | Equipa KAMBÁ |
| 1.71 | Novembro 2026 | **KAM-069**: o *gate* 2 ganha **duas** verificações do *gate* de transferência do ADR-008, e **nenhuma é um *job* novo** — o inventário de clientes de saída, dentro do `structure.check` que o `lint-arch` já corria, e `make subprocessadores`, que recusa se a lista pública de subprocessadores ou o mapa de tratamentos divergirem de `../gov/subprocessadores.yaml`. **A leitura literal do critério 4 do ticket seria um portão que passa por vazio, e isso foi medido:** não há **nenhum** SDK de fornecedor no repositório, pelo que um *lint* que só recusasse esse *import* nascia verde e ficava verde — o que se entrega é um inventário fechado, nas duas direcções, e a que tem valor hoje é a que apanha a chamada **retirada** (sete entradas, **uma** a consultar o *gate*). O `esperados` continua em **11** e os `needs:` não mudam. O *gate* 8 ganha `db/tests/test_destinos_schema.py` (25 ensaios) na suite `tests` que já corria, e o `db/mutacoes.py` ganha **cinco** mutações da revisão `0036`. | Equipa KAMBÁ |
| 1.72 | Novembro 2026 | **KAM-199: o *eval* da pesquisa entra no CI como aviso.** *Job* `gate-13-pesquisa` e alvo `make ci-13-pesquisa`: o `golden_search` contra a linha de base, com `needs` no *gate* 6 para falhar também com o isolamento, e o relatório arquivado. **Não bloqueia** (decisão do fundador de 2026-11-16, [ADR-L012](adr/ADR-L012-pesquisa-no-piloto.md)): `continue-on-error`, fora do `needs` do agregador, fora dos contextos exigidos e fora do alvo `ci:`. A promoção a exigido volta ao fundador. Os onze activos do `make ci` não mudam. | Equipa KAMBÁ |
| 1.73 | Dezembro 2026 | **KAM-305: as suites de `tools/` do *gate* 4 correm em paralelo.** O `coverage-python` passa a dois lotes: 37 suites em paralelo, `$(JOBS_COBERTURA)` de cada vez, e depois a `supply_chain` sozinha. Cada suite corre com `coverage run --parallel-mode`, e o `coverage combine` vem antes do `lcov`. O registo de cada suite fica marcado antes de ela ser lançada, por isso uma suite que nunca corra fica vermelha. A cobertura é a mesma: estratos iguais no *runner* e LCOV igual byte a byte em contentor, sobre a mesma árvore. A `supply_chain` corre à parte por contenção, e não por estado partilhado: perde até 2,6 vezes ao lado das outras. Medido no §3. Sem *job* novo; o agregador e os limiares não mudam. | Equipa KAMBÁ |
| 1.74 | Dezembro 2026 | **KAM-306: o tempo de cada suite de `tools/` fica medido no *runner*, e as que relêem o repositório passam a lê-lo uma vez.** Tabela das 38 suites no §3, *gate* 4, ordenada pelo `Ran N tests in Xs` de cada uma; a causa nomeada nas cinco mais lentas, com o caso que a mostra. Em seis suites a leitura ou o canário sobre a árvore real passa a correr uma vez por módulo ou por classe, com cópia por chamador e a CLI exercida por um espião que exige a raiz: **menos 573 a 696 s por passagem** nas seis tocadas, medido no mesmo *job* antes e depois, sem nenhum ensaio a menos. **O `canon_lint` e o `k3s_staging` não desceram**: o custo deles é o *lint* inteiro corrido por mutante, e tirá-lo é dentro dos *lints*. Catorze mutações à mão mortas pelos ensaios tocados; uma das nove do `db/mutacoes.py` sobre o `isolamento` sobrevive, e sobrevive igual com os ensaios da base. | Equipa KAMBÁ |
| 1.75 | Dezembro 2026 | **KAM-311: o `ordem-dos-ensaios` corre ao lado do `coverage-python` no *gate* 4.** O `ci-4` lança-o em segundo plano, com o registo em `ci/coverage/ordem-dos-ensaios.log`, e o `wait` espera pelos dois; um vermelho de qualquer um falha o alvo, e o `coverage_gate` só corre com os dois verdes. Nenhuma passagem sai. A receita abre com um `trap` que manda TERM ao grupo num Ctrl-C, e fica presa por igualdade de texto. O `test_9` do `test_golden` muta uma cópia e não o `nos.py` real, e o `test_minimizacao` publica o `ci/pii/` com `os.replace`. O passo `make ci-4` desce de 1 671 s para 1 033 s pelas medianas, com quatro amostras antes e três depois. Medido no §3. | Equipa KAMBÁ |
| 1.76 | Dezembro 2026 | **KAM-320: as suites dos guiões da `software-factory` correm no *gate* 4.** O `ci-4` lança o alvo `suites-da-fabrica` em segundo plano, ao lado do `coverage-python`, com o registo em `ci/coverage/suites-da-fabrica.log`. Decisão do fundador de 2026-12-07, pela proposta do KAM-316. | Equipa KAMBÁ |
| 1.77 | Dezembro 2026 | **KAM-078: o registo dos *gates* reservados é o `ADR-L014`**, por decisão do fundador de 2026-12-09 (opção A do runbook de deploy §6.2), e não um *waiver*. O §1, os reservados e o §5 passam a dizer que um ADR citado no comentário do *job* também é registo, que é o que o *lint* do gate 18 já aceitava. | Equipa KAMBÁ |
| 1.78 | Dezembro 2026 | **O gate 5 ganha dono: o KAM-335**, aberto no PR do KAM-328 pela decisão do fundador de 2026-12-09 («Abrir ticket»). A linha do §2 deixa de dizer «lacuna» e a lacuna 2 do §7 fecha. A matriz `gates-reservados` e o `make ci-5` passam do rótulo velho `KAM-003` para o KAM-335. O critério do gate não muda: continua reservado, sem bloquear, pelo `ADR-L014` | Equipa KAMBÁ |
| 1.79 | Dezembro 2026 | **KAM-335: o gate 5 passa a ter conteúdo, e continua sem bloquear.** O `make ci-5` deixa de ser o `GATE_RESERVADO` e corre, por esta ordem: o ensaio negativo (`db/gate5_negativo.py`, cinco casos que têm de dar vermelho — sem variáveis de ligação, sem o contentor da fila, sem o do armazenamento); a suite nova `tests_integracao`, com cada serviço como **processo** contra a base e a fila do `db/gate_bd.py` (GWY e entrada, publicador, COM, PAY, onboarding-web, AGR — os três últimos sem nenhum ensaio que os lançasse até aqui); e a bateria de contrato do armazenamento (`infra/storage/contrato.py`), que só corria à mão. A lista fechada, com a razão de cada linha não estar no 8, está no §2. **Nenhuma suite sai do 8**, e o `test_toda_a_suite_de_base_de_dados_e_invocada_por_um_gate` passa a recusar uma suite invocada pelo `ci-5` **e** pelo `ci-8`. O *job* `gates-reservados` passa a arrancar pela acção `preparar` (a toolchain inteira, e não só o Python), pelo que o `test_ci_preparar.py` conta **quinze** *jobs*. Continua com `continue-on-error`, fora do `needs` do agregador e do *ruleset*: ligá-lo é decisão do fundador, e o `ADR-L014` ganha a versão 1.2 | Equipa KAMBÁ |
| 1.80 | Dezembro 2026 | **KAM-335: o gate 5 é ligado**, por decisão do fundador de 2026-12-10 («Ligar, PR a seguir»). Sai da matriz `gates-reservados` (o *job* sai do `ci.yaml`, porque a matriz ficava vazia) e ganha o *job* `gate-5-integracao`, sem `continue-on-error`, nos `needs` do agregador `gates do KAM-002`, com `esperados=12`, e **sem** contexto exigido novo no *ruleset* (decisão do fundador de 2026-12-10, «Só pelos needs», como o 3b, o 3c, o 6, o 7 e o 8); o `make ci` passa a correr o `ci-5`. Os três passos do §4 são os do gate 7 com o KAM-007. O cabeçalho, a linha 5 do §2, a contagem dos activos (**doze**), o §4 (nenhum reservado) e a lacuna 30 deixam de o dar por reservado; as duas frases que diziam «o `esperados` continua em 11» passam a dizer que não mudou com aqueles *gates*. A linha sai também do `ADR-L014` (1.3) | Equipa KAMBÁ |
| 1.81 | Dezembro 2026 | Escrita como 1.79, renumerada para 1.81 na integração do #393 e do #398. **KAM-336: o gate 8 passa a correr a regra da `fase` das migrações**, por decisão do fundador de 2026-12-10, «(a) passo no gate 8 (rec.)». Um passo `release migracoes --base` antes do `make ci-8`, com o *checkout* da história inteira: cada revisão que o PR acrescenta declara `expand`, `contract` ou `expand-only`, e as três têm um `downgrade()` com corpo («(i) downgrade com corpo (rec.)», a mesma data). Muda o critério do 8; nenhum contexto exigido novo, e o `needs` do agregador não muda. | Equipa KAMBÁ |
| 1.82 | Dezembro 2026 | **KAM-335: o ensaio da fila do KAM-332 entra no gate 5**, por decisão do fundador de 2026-12-10, «Vai para o gate 5». O `offboarding_fila.bd.test.ts` corre na suite `tests_integracao` pelo módulo novo `test_offboarding_fila.py`, que lhe passa a fila do *gate* e exige o teste como passado e sem salto. A lista fechada do §2 ganha a linha 8, e a do armazenamento passa a 9. Nenhuma suite sai do 8, o alvo `ci-5` não muda, e nenhum contexto exigido nem o `needs` do agregador mudam | Equipa KAMBÁ |
| 1.83 | Dezembro 2026 | **KAM-346: o gate G1 entra no CI como aviso.** *Job* `gate-g1-jornadas` e alvo `make ci-g1`: as jornadas do cliente pela pilha inteira (suite `tests_jornadas`), com as invariantes I1 e I3. **Não bloqueia** (decisão do fundador de 2026-12-14, [ADR-L016](adr/ADR-L016-jornadas-do-cliente-em-aviso.md)): `continue-on-error`, fora do `needs` do agregador, fora dos contextos exigidos e fora do alvo `ci:`, uma semana a medir falsos alarmes. Os doze activos do `make ci` e o `esperados` não mudam. | Equipa KAMBÁ |
| 1.84 | Dezembro 2026 | **KAM-348 e KAM-349: o gate 3c ganha dois passos em aviso**, o G3 (`lint_backlog.staging`, a caixa de `staging` dos tickets do fluxo do cliente) e o G4 (`lint_backlog.dividas`, dono e prazo nas dívidas de código), aprovados pelo fundador a 2026-12-14 com uma semana em aviso antes de bloquear. Os dois saem 0 com `--aviso`; nenhum contexto exigido nem o `needs` do agregador mudam | Equipa KAMBÁ |
| 1.85 | Dezembro 2026 | **KAM-351: o gate G2**, a jornada do cliente contra o `staging` real depois do `aplicar` (`make jornada-staging`), **em aviso**: não é *job* do CI, não entra em contexto exigido nem no `needs` do agregador, e não muda o código de saída do `aplicar`. Os doze activos do `make ci` e o `esperados` não mudam. | Equipa KAMBÁ |
| 1.86 | Dezembro 2026 | Escrita como 1.85 e renumerada para 1.86 na integração, depois do KAM-351. **KAM-352: o gate 3c ganha a E4**, o `lint_cliente` com quatro verificações do fluxo do cliente em aviso, aprovadas pelo fundador a 2026-12-14 com uma semana em aviso antes de bloquear, e o canário delas, que bloqueia. Nenhum contexto exigido nem o `needs` do agregador mudam | Equipa KAMBÁ |
| 1.87 | Dezembro 2026 | Escrita como 1.86 e renumerada para 1.87 na integração, depois do KAM-352. **KAM-351, a correcção do G2 no `puxar`:** o G2 pedia o `ssh` do nó (`--jornada-ssh`, `--jornada-chave`), que o `release staging` do `puxar` não tem, e a instalação automática dizia «G2 não correu» em cada release. Corre agora sempre, com o `kubectl` do `aplicar`, e o guião deixou de ler o Secret. O portão que o teria apanhado é o `test_o_staging_do_puxar_corre_o_g2` (gate 4). | Equipa KAMBÁ |
| 1.88 | Dezembro 2026 | **KAM-418: os gates 4 e 8 em *jobs* paralelos**, por decisão do fundador de 2026-12-22, com os mesmos ensaios, o mesmo limiar e o mesmo *ruleset*. O gate 8 passa a uma *matrix* de quatro grupos (`make ci-8 GRUPO8=<grupo>`); o gate 4 a cinco partes (`make ci-4-<parte>`) juntas no `gate-4-unit` (`make ci-4-limiar`), que confere o limiar sobre o total. O agregador espera pelas partes (`esperados=13`). Medição antes e depois no §3, gate 8: 22,3 min até ao agregador antes, 10,8 min na primeira corrida depois. | Equipa KAMBÁ (redigido por agente) |

> **Tabela congelada na 1.88.** Desde o KAM-419, cada alteração deste documento regista-se num fragmento de versão sem número, um ficheiro por alteração, em `specs/versoes/docs/ci/`; o cabeçalho fica nesta versão. A regra está em `.claude/rules/fabrica.md`.
