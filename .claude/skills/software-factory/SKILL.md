---
name: software-factory
description: Fábrica de software agêntica para a KAMBÁ — admissão e triagem do pedido, seis linhas de produção (achado→ticket, ticket→PR, PR→merge, falha em execução→correcção, conhecimento→canon, fecho→ratificação), ciclo interno com estações que não se avaliam a si próprias, portões de CI roteados pelo eixo tocado, isolamento de escritores concorrentes em worktrees, revisão adversarial com verificação do achado, métricas e realimentação. Usa esta skill sempre que a tarefa implementar um ticket KAM-NNN, tocar em mais de um documento do conjunto, alterar um ADR, uma decisão aberta ou o dicionário canónico, mexer no backlog mestre, atravessar componentes (packages, services, libs, db, tools), mudar migrações, contratos de evento ou regras de bloqueio, ou quando houver risco de regressão ou de divergência documental — mesmo que o utilizador nunca diga "multiagente", "plano", "subagentes" ou "fábrica". Também quando várias tarefas relacionadas chegarem juntas, quando houver trabalho em paralelo em mais do que um worktree, quando fizer falta validação independente de trabalho já feito, quando for preciso decidir que gates correr, e quando se for abrir ticket, fundir PR, fechar um epic ou converter uma lição em portão. Não a uses para uma edição pequena e isolada num só ficheiro.
---

# Fábrica de software agêntica — KAMBÁ

> **Um agente produz evidências; não produz a verdade.**
> **Uma fábrica produz evidência repetível; não produz confiança por decreto.**

Nenhum agente — nem tu — declara sozinho que uma alteração está correcta, completa ou segura: a
conclusão assenta em evidência verificável e, quando o risco o justificar, em validação
independente de quem a produziu. O modo de falha dominante aqui é **declarar-se pronto cedo
demais** e deixar dois documentos a dizer coisas diferentes — o KAM-001, o KAM-002, o KAM-128 e o
KAM-129 foram entregues com PR verde e **62 caixas por marcar**. Um documento que contradiz o
vizinho é um defeito tão real como um teste vermelho; esta skill é o compilador que o apanha.

```text
1. PORTA DE ENTRADA   todo o pedido é classificado e roteado antes de começar
2. LINHAS             cada trabalho recorrente tem artefacto de entrada e de saída
3. SEPARAÇÃO          nenhuma estação avalia o seu próprio produto
4. INSTRUMENTAÇÃO     a fábrica mede-se; o que não se mede não melhora
5. REALIMENTAÇÃO      um escape vira portão, não vira nota
```

**As convenções da casa** (pt-PT, dicionário, `*_minor`, ramos, sem atribuição, quem decide um
gate) estão na *rule* `.claude/rules/fabrica.md`, sempre carregada. **A forense** — o caso e o
número medido por trás de cada regra — está em [`references/casos-medidos.md`](references/casos-medidos.md).

**Proporcionalidade, e o que ela não gradua.** Aplica as estações que o risco justifica e **diz
quais saltaste** — saltar em silêncio é o defeito que esta skill fecha. **Mas a proporcionalidade
vale para o que não é um ticket:** um `KAM-NNN` passa sempre por revisão adversarial e fecha sempre com evidência nomeada, seja qual for o tamanho —
decisão do fundador (Outubro de 2026), que recusou graduar o rigor por ticket e cortar o backlog
ao Piloto; onde esta regra e a letra de um ticket discordarem, prevalece o ticket. Precisas do
ciclo inteiro quando não consegues nomear todos os documentos que afirmam o que vais mudar, ou vais
lançar mais do que um agente a escrever no mesmo conjunto.

## 0. Admissão — a porta de entrada

A classe do pedido determina a linha, a linha os portões, e os portões o que conta como feito.

| O pedido é… | Linha | Autoridade |
|---|---|---|
| Hipótese, auditoria, «vê se isto está certo», defeito avistado de passagem | **L1** achado → ticket | eu |
| Ticket `KAM-NNN` com critérios de aceitação | **L2** ticket → PR | eu |
| PR aberto à espera de CI, conflito ou comentário | **L3** PR → merge | eu, com CI verde |
| Sintoma observado a correr a pilha, um gate ou uma suite | **L4** falha em execução → correcção | eu |
| Decisão, nome, contrato, evidência ou risco novo a registar | **L5** conhecimento → canon | eu |
| Fechar um epic, ratificar a Carta, fechar um `D#`, assinar um limite | **L6** fecho → ratificação | **o fundador** |
| Uma edição isolada num só ficheiro | nenhuma — não uses esta skill | eu |

Artefactos, portões e a tabela de autoridade de cada linha:
[`references/admissao-e-linhas.md`](references/admissao-e-linhas.md). **À entrada, por esta
ordem** (os independentes numa só mensagem):

```bash
# 1. A base: um worktree pode nascer na linha errada (o f344990), e só o comando o diz
git fetch publico main:refs/remotes/publico/main --force && PYTHONPATH=tools python -m lint_arch base  # 0/1/2
# 2. Quem já trabalha nisto: o git NÃO vê uma sessão a trabalhar; o título dela leva o KAM-NNN
mcp__ccd_session_mgmt__list_sessions          # título, cwd, ramo, isRunning, PR
# 3. A vaga e o lote, lidos da publico/main e não do teu checkout
python .claude/skills/software-factory/scripts/vagas.py
python .claude/skills/software-factory/scripts/lote.py -n 5 --ocupados KAM-NNN,KAM-MMM
# 4. Ticket novo: o menor número livre nas quatro fontes (§4 da main, PRs, ramos, worktrees)
python .claude/skills/software-factory/scripts/numero_livre.py
git checkout -b feature/KAM-NNN-<slug> refs/remotes/publico/main
```

- **Um recusado do `lint_arch base` pára a admissão**: repara a base antes da primeira edição. O código de saída é 0 conforme, 1 recusado, 2 não sei, e um «não sei» decide-se pelos passos que o próprio comando imprime. Não apagues o ramo `claude/<slug>` que o `EnterWorktree` deixa antes de fundir: é o sinal que sobrevive à reparação. Um worktree na base errada nem tem a *rule* da casa (`git show f344990:.claude` só tem `skills/`). Ligar isto a um portão é decisão do fundador.
- **Uma sessão com `isRunning: true` sobre o teu ticket é colisão.** Sem a lista de sessões não há instrumento: a receita manual está em [`references/isolamento.md`](references/isolamento.md).
- O `lote.py` tira os reclamados, põe à parte os que já têm *commit* na `main`, e aplica **uma migração prevista por lote, e zero se já houver PR aberto com revisão nova**. A previsão é INDÍCIO: o *briefing* diz «se precisares de esquema novo e não levas a vaga, pára e diz-me». «Um ticket por epic» não é critério de paralelismo.
- **Contagens, a próxima linha de «Controlo de versões» e a dispensa a pagar** lêem-se da base, não do teu ficheiro.
- **Números:** `RECLAMAR` toma o menor livre (`numero_livre.py`); `FUNDIR` vai pela ordem dos números — quem tem o mais alto espera pelo mais baixo.

O porquê de cada passo — o KAM-038 que a admissão não viu, o KAM-163→165, os 38 de 51 ramos em
`f344990`, o reflog podado, o `merge-base` mudo — está em
[`references/casos-medidos.md`](references/casos-medidos.md) §0.

## 1. O ciclo interno

Cada linha corre este ciclo; entre linhas muda onde entra, onde sai e que portões se aplicam —
não o rigor. Cada estação tem um papel **e uma proibição**, e é a proibição que produz o valor.

```text
DISCOVERY → IMPACTO → DECOMPOSIÇÃO → PARALELISMO → PRODUÇÃO
   → SELF-VALIDATION → REVISÃO ADVERSARIAL → INTEGRAÇÃO
   → VERIFICAÇÃO DO CONJUNTO → AUDITORIA DE COMPLETUDE → CONHECIMENTO → RELATÓRIO
```

| Estação | Papel | Proibido | Saída verificável |
|---|---|---|---|
| Discovery | `Explore` | alterar o que lê | as lacunas, listadas |
| Impacto e desenho | `Plan` | editar ficheiros para testar hipóteses | contratos, riscos, trade-offs |
| Produção | `general-purpose` | alargar o escopo em silêncio | diff dentro de `FILES_IN_SCOPE` |
| Testes | agente distinto do autor | derivar os casos do diff | o nome da função de teste |
| Revisão adversarial | agente que não vê o meu raciocínio | concordar sem ter procurado | achados `CONFIRMADO` / `PLAUSÍVEL` / `MORTO` |
| Integração | eu | aceitar alteração inesperada | changeset auditado |

> **Nenhuma estação avalia o seu próprio produto.** Quando o risco não justificar um revisor
> separado, diz que a revisão foi própria — não finjas que houve independência.

### 1.1 Discovery — antes de escrever

Não alteres nada. Delega a varredura a um subagente **`Explore`**, que devolve o `RESULTADO DA
DISCOVERY` de [`references/contratos-de-agente.md`](references/contratos-de-agente.md#o-que-a-discovery-devolve).
**As lacunas são a parte que importa** — uma discovery sem nada em falta não procurou, ou esconde
incerteza. **Medições independentes vão numa só mensagem**, em todas as estações: o ciclo é
sequencial nas estações, não nos comandos. Código que ninguém da sessão conhece:
`Skill(skill: "ponytail:ponytail-audit", args: "services/<nome>")`, cuja saída entra como
**riscos e hipóteses**, nunca como trabalho ([`references/ponytail.md`](references/ponytail.md)).

**CodeGraph.** Onde houver `.codegraph/` (indexado desde 2026-10-30, decisão do fundador),
**uma chamada a `mcp__codegraph__codegraph_explore` (com `projectPath`; pela shell,
`codegraph explore "<…>"`) vem antes do `grep`, do `find` e de abrir ficheiros**; quem a faz é quem
conduz a estação, e o `Explore` leva no contrato o que ela devolveu. `codegraph sync` depois de o
código mudar. Indexa código, **não os `.md`**; a fonte que devolve conta como lida, a
selecção é que envelhece — confirma o que ele **não** mostrou, e uma negativa dele com comando
próprio. O contexto do `prompt-hook` é sugestão, não consulta. É o nível 14 das fontes, nunca o
15 ([`references/casos-medidos.md`](references/casos-medidos.md) §1.1).

**Fontes de verdade.** Quando duas discordam, não escolhas em silêncio: resolve pelos quinze níveis
de [`references/decomposicao.md`](references/decomposicao.md#fontes-de-verdade-por-ordem), da Carta à evidência em execução.

### 1.2 Análise de impacto

**Uma linha no dicionário ou num ADR é maior do que trezentas linhas num epic.** Mede-se nas
seis dimensões de [`references/decomposicao.md`](references/decomposicao.md#as-seis-dimensões-do-impacto)
(directo, indirecto, canónico, comportamental, verificação, fase). Os cinco sítios que escapam:

- **`specs/INDICE.md` §4.** Dependências, prioridades e fases; um ticket ou dependência nova muda o `Bloqueia` de outros, replicado na tabela-resumo do epic. **Nunca edites um só lado** — o gate 3c lê as três superfícies.
- **O dicionário §3.** Um nome novo pertence-lhe antes de pertencer a um ticket; `canon/dicionario.yaml` regenera-se (`make dict-export`). Um nome fora dele avermelha o 3b.
- **`docs/tecnica/00` §8 e §13.3.** Um ADR canónico novo actualiza a contagem **e** o mapeamento em `docs/tecnica/INDICE.md` §5. Decisão de execução vai para `docs/adr/ADR-L<NNN>-<slug>.md`.
- **Contagens e tabelas-resumo** — «20 ADRs», totais, «11 epics», linhas de versões. Uma contagem desactualizada é a assinatura de uma alteração a meio (o `lint_contagens` apanha-a).
- **`ci/thresholds.yaml` e o `Makefile`.** Pacote Node novo entra no `PACOTES_NODE` **e** no `ci/thresholds.yaml`; um ficheiro sem estrato falha o gate 4 de propósito, e o `coverage_gate` injecta a 0% o que nenhum relatório mediu.

O INDIRECTO de código mede-se melhor com o raio de alcance do `codegraph_explore` do que com
`grep`, sem substituir as cinco superfícies. O eixo que identificas aqui escolhe os portões (1.5).

### 1.3 Decomposição e paralelismo

Tasks pequenas o bastante para um agente compreender, completas o bastante para um resultado
**verificável por si só** ([`references/decomposicao.md`](references/decomposicao.md)). A
`VALIDACAO` de cada task é **um comando** — um gate, um teste nomeado, um `make ci-<n>`.
Paralelismo é permitido pela **independência**, não pela conveniência — as sete condições estão em
[`references/decomposicao.md`](references/decomposicao.md#a-lista-de-paralelismo).
Em dúvida, sequencial. **Agentes a escrever em paralelo divergem nos nomes** (cinco redactores,
três esquemas de `contacts`, `valor_kz` contra `valor_minor`): **antes de lançar escritores,
fixa o vocabulário** — cada contrato leva o dicionário e a linha do backlog e proíbe inventar
nomes sem os marcar como proposta; se o vocabulário não existe, criá-lo é a primeira task. Os
ficheiros de registo (`Makefile`, `.github/workflows/ci.yaml`, `docs/ci.md`, `specs/INDICE.md`,
tabelas de versões) são a **excepção consentida** à primeira caixa: resolve-os quem integra,
**com os números que a fila de fecho dá** (§1.7), não com o «seguinte» de cabeça (o caso de
2026-11-08 em [`references/casos-medidos.md`](references/casos-medidos.md)). A cadeia do
alembic **não** é excepção: uma revisão nova por fundir de cada vez. Com mais do que um escritor,
lê [`references/isolamento.md`](references/isolamento.md) antes de os lançar.

### 1.4 Produção (redacção ou implementação)

- **Cada agente recebe um contrato explícito** ([`references/contratos-de-agente.md`](references/contratos-de-agente.md)).
- **Não inventes.** Sem confirmação é `NÃO VERIFICADO`; um valor de que precisas para avançar é **proposta**, no formato `HIPÓTESE` de [`references/evidencia-e-verificacao.md`](references/evidencia-e-verificacao.md#o-formato-da-hipótese). Uma negativa de um subagente — «isso não existe no repositório» — confirma-se com comando próprio antes de decidir escopo.
- **Não alargues o escopo em silêncio.** Nada de reescrita oportunista, harmonização não pedida ou limpeza não relacionada. Fora de `FILES_IN_SCOPE` só o tecnicamente necessário, justificado e registado. Um defeito fora de escopo abre ticket novo (**L1**); um **resíduo textual** vai, numa linha, para `docs/dividas-documentais.md`.
- **Respeita o canon.** Não contradigas um ADR em vigor sem o substituir; não feches uma decisão aberta sem o gatilho que a Carta nomeia; não marques fase `P` sobre um ticket de fase 1.
- **Escreve pelo mínimo que resolve** (`Skill(skill: "ponytail:ponytail", args: "full")`): a alteração mais pequena que fecha a tarefa **inteira**, com chamadores, testes e fixtures. *Mínimo* nunca é retirar uma barreira — RLS, fail-closed, canário, assinatura são o produto ([`references/ponytail.md`](references/ponytail.md)).

### 1.5 Self-validation

Não substitui a revisão independente; poupa o revisor de defeitos que apanharias sozinho. **Que
gates correr, e com que comando nesta máquina, diz-to o guião, não a memória:**

```bash
python .claude/skills/software-factory/scripts/gates_do_diff.py   # imprime, não corre; 2 = não leu
cd tools && python -m lint_backlog --root .. check   # e os quatro que pagam sempre: 3c,
cd tools && python -m lint_refs --root .. check      # 3 (identificadores),
cd tools && python -m lint_handoff --root .. check   # 3 (caminhos dos handoffs),
cd tools && python -m lint_contagens --root .. check # 3 (contagens; corre de dentro de um worktree)
```

Aqui não há `make`, `node` nem `pnpm` no `PATH`: um `make ci-2` com `command not found` é «não
correu», não «passa». As armadilhas que fazem um lint parecer verde estão em
[`references/evidencia-e-verificacao.md`](references/evidencia-e-verificacao.md) — lê-as **antes**
de dizer que verificaste. A lista de onze caixas da self-validation
([`references/evidencia-e-verificacao.md`](references/evidencia-e-verificacao.md#a-lista-da-self-validation))
corre-se inteira antes de lançar o revisor.

> **As caixas são o controlo, não decoração — e foram ignoradas quatro vezes.** Marcam-se com
> evidência nomeada, nunca por memória, e **à letra, não em espírito**: «p95 de 20 execuções» com
> 17 não está cumprido, mesmo com margem de doze vezes. A que não se cumpre fica vazia, com o
> estado `parcial` ou `não satisfeito` e a razão; quando a leitura divergir da letra, escreve-se
> a leitura e devolve-se a decisão a quem escreveu o critério — não se marca a caixa.

**O lint corre-se depois da última edição** (e, num ticket que cria ficheiros, depois do
`git add`). Mermaid passa pelo parser (`make mermaid`); SQL e DDL que nunca correram contra um
PostgreSQL são **propostas**, e diz-se onde aparecem.

### 1.6 Revisão adversarial, com verificação

A revisão **procura razões para o resultado estar errado**; um revisor que relê e concorda não
produziu evidência. **Uma revisão adversarial por ticket** — decisão do fundador de Outubro de
2026: sem segundas leituras nem configuração nova por ticket; os instrumentos correm na mesma
passagem, os achados corrigem-se de uma vez, e o PR funde. **Lança-a assim que o diff existir**,
em paralelo com a self-validation; não se funde antes de ela responder, e se a árvore mudou
entretanto cada `CONFIRMADO` re-verifica-se contra a árvore que vai fundir. Em código:
`Skill(skill: "code-review", args: "high")`, `Skill(skill: "ponytail:ponytail-review")` (o eixo
do que não devia existir) e `Skill(skill: "security-review")` quando o diff toca RLS, segredos,
identidade ou egress; e o revisor do ECC do eixo do diff, pelo nome (`ecc:python-reviewer` e mais
quatro: [«Os revisores do ECC»](references/revisao-adversarial.md#os-revisores-do-ecc)). **Se o diff toca no
fluxo do cliente** (`chr`, `consentimento`, `modos`, `hnd`, `outbound`, `resposta`, os nós e o
estado do AGR, o `worker-canal` — a lista é o `SUPERFICIES` do `lint_backlog.staging`, e o
`gates_do_diff.py` di-lo), corre também a **estação jornada do cliente**: um revisor que recebe o
diagrama do fluxo, as invariantes I1–I4 e o diff
([«A estação jornada do cliente»](references/revisao-adversarial.md#a-estação-jornada-do-cliente)). Em trabalho documental, um subagente `general-purpose` que recebe **o documento e os requisitos, nunca as tuas justificações**
([`references/revisao-adversarial.md`](references/revisao-adversarial.md)). Nenhum achado gera
trabalho antes de ser verificado: `ACHADO → verificar contra o código e o canon → CONFIRMADO |
PLAUSÍVEL | MORTO`. Só o `CONFIRMADO` entra no portão; o `PLAUSÍVEL` vai ao relatório com o que falta para o decidir;
o `MORTO` regista-se com a evidência que o matou. As análises vivem em
`docs/analises/ANALISE-NN-<slug>.md`. **Uma caixa por marcar pode ser trabalho feito** cuja caixa
ninguém marcou: confirma antes de abrir ticket.

### 1.7 Integração e verificação do conjunto

Audita o changeset contra o que **era suposto** mudar (`git status --short && git diff --stat`);
um ficheiro inesperado investiga-se. Os suspeitos reais são os que o `git` mostra sem avisar — um
índice com contagem antiga, uma tabela-resumo dessincronizada, uma linha de versões a meio; o que
está no `.gitignore` (`ci/coverage/`, `.venv/`, `ci/x11/`, `ci/prova-canario/`, `packages/*/dist/`)
nunca aparece. Portão de
integração: [`references/encerramento.md`](references/encerramento.md).

Depois corre **os portões do eixo que tocaste**: o `gates_do_diff.py` outra vez, sobre o diff
final (o roteamento vive em `scripts/roteamento.json`); custo e ordem fail-fast em
[`references/portoes-e-velocidade.md`](references/portoes-e-velocidade.md). A verificação que
atravessa documentos é **por máquina e não por leitura** — 3c (backlog), 3 (referências,
contagens), 3b (nomes), Mermaid no parser, e os portões do eixo com o comando e o resultado
registados — e corre até estabilizar: uma segunda passagem que muda alguma coisa é uma edição.

**E corre o sistema, não só as verificações:** `make up && make smoke` (o `/healthz` dos cinco
serviços, validado contra o contrato). Para *wiring* de um serviço — porta, variável, ordem de
arranque, superfície HTTP, `infra/compose/` — **é a única evidência que conta**: o `ci-1`, o
`ci-2` e o `ci-4` compilam e cobrem, e nenhum levanta nada. Num worktree, confirma que não medes a pilha de outra sessão
([`references/isolamento.md`](references/isolamento.md)).

**A fila de fecho.** Com mais do que um PR aberto, a ordem e os números leem-se de um comando,
antes de cada fusão e depois dela:

```bash
python .claude/skills/software-factory/scripts/fila.py            # mede e diz
python .claude/skills/software-factory/scripts/fila.py --fundir   # e funde a cabeça, se PRONTO
```

O `MERGEABLE` não diz que a `main` fica verde: a fila mede cada PR na árvore do `merge-tree` com a
`main` de agora (conflitos, alembic, versões, piso do `lint_bloco`) e dá o que cada um tem de
tomar contando com os que fundem antes. O `--fundir` funde **só a cabeça** e não liga
*auto-merge*; as instruções de cada PR são o texto a mandar à sessão que o tem. Um conflito num
gerado (`canon/dicionario.yaml`) resolve-se na fonte e regenera-se. **Depois de fundir, não
perguntes ao `git` se fundiu** (*squash*, e dois remotos sem antepassado comum): a prova é o estado
do PR no GitHub — receita e limpeza em [`references/encerramento.md`](references/encerramento.md).

### 1.8 Auditoria de completude e encerramento

Compara o **pedido original** com o que existe agora e procura o que se perdeu
([`references/encerramento.md`](references/encerramento.md)). Toda a afirmação relevante leva
evidência nomeada — `AFIRMAÇÃO: "O backlog está consistente."` com `EVIDÊNCIA: python -m
lint_backlog --root .. check → N tickets, 0 divergências` (ciclos, prioridade e fase invertidas,
reciprocidade; segunda passagem a 0). Sem ela, `NÃO VERIFICADO`, que é informação útil;
«provavelmente está bem» não é. Antes de fechar, `Skill(skill: "ponytail:ponytail-debt")`: um
`shortcut:` que saia `no-trigger` emenda-se no próprio comentário, no mesmo PR. **Um ticket do
fluxo do cliente só conta como feito com a caixa de `staging` medida** (G3): uma caixa «por medir»
deixa-o aberto, e o `python -m lint_backlog.staging` di-lo por máquina — no gate 3c **em aviso**
desde 2026-12-14; passa a bloquear só com a decisão do fundador, depois da medição.

## 2. Velocidade

Seis regras para fazer o mesmo trabalho em menos tempo de relógio — nenhuma para fazer menos. **O
que não se acelera:** o portão do fundador, a revisão adversarial e a prova de que o lint morde
(os canários dos gates 3b, 9, 11 e do `log-lint`).

1. **Fail-fast, e por eixo.** Linters de segundos primeiro, depois `typecheck`, testes do componente, portões do eixo. Nunca `make ci` inteiro primeiro.
2. **O lint corre-se no fim**, depois da última edição.
3. **Portões lentos em background** (`ci-8`, `ci-6` levantam PostgreSQL em Docker). Sem polling — a notificação chega.
4. **Vagas, não fila.** Em paralelo os tickets com dependências fechadas (`vagas.py`), cada escritor no seu worktree, subagentes lançados na mesma mensagem.
5. **Não refaças a discovery.** `KNOWN_FACTS` no contrato do agente é o campo que mais poupa.
6. **Decide e avança.** Não re-derives factos, não reabras decisões, não enumeres opções que não vais seguir; só uma decisão do fundador justifica parar.

## 3. Métricas e realimentação

Seis indicadores, três deles sem instrumento e por isso INDÍCIO: [`references/metricas-e-realimentacao.md`](references/metricas-e-realimentacao.md).

> **Um escape que um portão podia ter apanhado vira portão.** Não vira nota nem «ter cuidado».

**E cada incidente fecha com o portão que o teria apanhado, nomeado na evidência** (E7,
2026-12-14): o comando, o achado que ele dá na árvore com o defeito, e o PR que o liga. Sem portão
nomeado o incidente fica aberto — a dívida 134 esperou do KAM-114 ao KAM-333 por não o ter.
Forma em [`references/metricas-e-realimentacao.md`](references/metricas-e-realimentacao.md#cada-incidente-fecha-com-o-seu-portão).

Não contradiz «sem gates novos»: um portão mecânico **entra num gate que já existe** (o
`log-lint` no 2, o X-11 no 6), porque um *job* novo é contexto exigido novo no *ruleset* — regra
de bloqueio, logo do fundador. Os doze princípios que resumem a fábrica estão no fim de
[`references/admissao-e-linhas.md`](references/admissao-e-linhas.md#os-doze-princípios).

## Referências

| Ficheiro | Lê quando… |
|---|---|
| [`references/admissao-e-linhas.md`](references/admissao-e-linhas.md) | Classificas o pedido, escolhes a linha, ou precisas de saber onde parar e pedir ao fundador |
| [`references/casos-medidos.md`](references/casos-medidos.md) | Uma regra do roteiro parece excessiva, ou um comando responde o que não percebes |
| [`references/portoes-e-velocidade.md`](references/portoes-e-velocidade.md) | Decides que portões correr, em que ordem, e o que mandar para background |
| [`references/evidencia-e-verificacao.md`](references/evidencia-e-verificacao.md) | Afirmas um facto, atribuis-lhe estado, ou **corres** a verificação (o `make` não corre aqui) |
| [`references/isolamento.md`](references/isolamento.md) | Vai haver mais do que um agente a escrever, ou trabalhas num worktree |
| [`references/decomposicao.md`](references/decomposicao.md) | Partes a tarefa, modelas dependências, ordenas as fontes de verdade ou manténs estado |
| [`references/contratos-de-agente.md`](references/contratos-de-agente.md) | Lanças um subagente ou defines o que ele devolve |
| [`references/revisao-adversarial.md`](references/revisao-adversarial.md) | Revês — o teu trabalho ou o de outro agente — e verificas achados |
| [`references/ponytail.md`](references/ponytail.md) | Usas as skills do `ponytail` numa estação, ou recebeste um achado de «cortar» |
| [`references/encerramento.md`](references/encerramento.md) | Integras, auditas completude, escreves o relatório final, ou limpas depois de um merge |
| [`references/metricas-e-realimentacao.md`](references/metricas-e-realimentacao.md) | Fechaste uma linha e vais converter o que aprendeste em portão |
