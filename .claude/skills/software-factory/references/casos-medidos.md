# Casos medidos — a forense que fundou as regras do roteiro

O `SKILL.md` diz **o que fazer**; este ficheiro guarda **porquê**, com o número
medido de cada caso, tal como estava no `SKILL.md` antes do KAM-316. Lê-o quando
uma regra do roteiro parecer excessiva, ou quando um comando do roteiro der uma
resposta que não percebes. Os números são da data em que se mediram: **re-medem-se
em vez de se citarem**.

- [§0 — Quem já está a trabalhar nisto](#0--quem-já-está-a-trabalhar-nisto)
- [§0 — O lote, a `main` e o número livre](#0--o-lote-a-main-e-o-número-livre)
- [§0 — A base do worktree e o `f344990`](#0--a-base-do-worktree-e-o-f344990)
- [§1.1 — O CodeGraph, medido](#11--o-codegraph-medido)
- [§1.2 e §1.3 — O que o roteiro resume](#12-e-13--o-que-o-roteiro-resume)
- [§1.5 — O `lint_contagens` corre de dentro de um worktree](#15--o-lint_contagens-corre-de-dentro-de-um-worktree)
- [§1.6 — A revisão lançada cedo](#16--a-revisão-lançada-cedo)
- [§1.7 — Verificação por máquina, a fila e depois de fundir](#17--verificação-por-máquina-a-fila-e-depois-de-fundir)

---

## §0 — Quem já está a trabalhar nisto

**Antes de arrancar, procura quem já está a trabalhar nisto — e não procures no `git`.** O
repositório é trabalhado em vários worktrees ao mesmo tempo (`git worktree list` dá 8 além do
checkout principal), em ramos que não se vêem uns aos outros.

**O `git` não vê uma sessão a trabalhar.** Uma sessão desta app abre ramo com nome gerado —
`claude/frosty-benz-177ecd` — e não committa nada até ter algo que preste. `git branch | grep
KAM-NNN`, `git log --all --grep KAM-NNN` e `git worktree list` devolvem **zero** sobre um
ticket que está a ser implementado neste momento. Medido: a admissão desta skill declarou «não
há colisão» sobre o KAM-038 enquanto uma sessão o implementava, com o worktree e o ramo à
vista nas três buscas.

**O instrumento é a lista de sessões**, e corre-se primeiro:

```
mcp__ccd_session_mgmt__list_sessions   # título, cwd, ramo, isRunning, PR
```

O **título** da sessão é que leva o `KAM-NNN`; o ramo não. Uma sessão com `isRunning: true`
sobre o teu ticket é uma colisão, e nenhuma das duas sabe da outra. Depois disto, as buscas do
`git` servem para o que já está committado.

Sem a lista — noutra máquina, ou fora desta app — **não há instrumento**, e a colisão
descobre-se a olho ou ao abrir o PR. A receita manual, e o que ela não cobre, estão em
[`references/isolamento.md`](isolamento.md).

## §0 — O lote, a `main` e o número livre

O `vagas.py` devolve os tickets cujas dependências já estão fechadas. O `lote.py` parte dessa
vaga e faz o resto do que esta secção pede (KAM-185): tira os reclamados (título de PR aberto,
ramo empurrado, e o `--ocupados`, que é onde entram as sessões a correr — o guião não vê a lista
de sessões), põe **à parte, para ler**, os que já têm *commit* na `main` com o ID no assunto, e
aplica o limite da estação 1.3 — **uma migração prevista por lote, e zero se já houver PR
aberto com revisão nova**. A previsão é INDÍCIO e está medida no próprio guião: fora da amostra
em que foi escolhida, apanhou 6 das 8 migrações. Por isso o *briefing* continua a dizer «se
precisares de esquema novo e não levas a vaga, pára e diz-me», e a fila de fecho (§1.7) apanha
o resto.

**«Um ticket por epic» não é critério de paralelismo.** Medido a 2026-11-08: cinco tickets
em cinco epics colidiram nas três superfícies que atravessam os epics — duas `0037` em dois
PRs, três PRs a escrever a 1.68 do dicionário, e o piso do `lint_bloco` a subir de dois em
dois — e fundiram um de cada vez, cada fusão a obrigar os outros a integrar outra vez.

**Os dois guiões leem a `publico/main`, e não o teu checkout** (o `vagas.py` desde o
KAM-185; `--disco` mede o teu ramo antes de o empurrares). O `main` funde por *squash* várias
vezes ao dia, e um ID livre ou um ticket aberto no teu checkout pode já estar fundido. **Medido:** o ticket que fechou
as dispensas do *gate* 3c abriu como KAM-163, passou a KAM-164 e ficou **KAM-165** — os dois
primeiros foram tomados enquanto se escrevia, e a alteração mecânica fez-se **três vezes**.

São **três** medidas antes da primeira edição, e nenhuma substitui as outras:

```bash
git fetch publico main:refs/remotes/publico/main --force   # sem refspec só move o FETCH_HEAD
git show refs/remotes/publico/main:specs/INDICE.md \
  | grep -oE '^\| KAM-[0-9]{3} \|' | grep -oE '[0-9]{3}' | sort -n | tail -1
gh pr list --repo albinoJimy/kamba-plataforma --state open --json number,title,headRefName
git ls-remote --heads publico | grep -oE 'KAM-[0-9]{3}' | sort -u | tail -5
git checkout -b fix/KAM-NNN-<slug> refs/remotes/publico/main
```

**O `sort -n` não é enfeite.** O §4 está agrupado por epic, pelo que um `tail -1` sem ordenar
devolve o último ticket do EPIC-11 — `KAM-127` no dia em que o maior era o 165. A primeira
versão desta receita tinha esse defeito e mandou duas sessões para o mesmo número.

**E a base não mostra um ID reclamado por um PR aberto**, que foi como nasceu a segunda
colisão do mesmo dia: dois PRs com o mesmo `KAM-165`, e o segundo em `CONFLICTING` quando o
primeiro fundiu. Daí o `gh pr list` e o `ls-remote`, que vêem o que a `main` ainda não tem.

**E lê o `title` do PR, não o `headRefName`.** O nome de um ramo mente no instante em que o
ticket dentro dele é renumerado, porque ninguém renomeia o ramo. Medido: um PR cujo título já
dizia o número novo e cujo ramo continuava a dizer o antigo — o `ls-remote` não via o número
reclamado, e foi preciso o título para o ver. O `ls-remote` fica para os ramos empurrados
**sem** PR, que é o único caso que só ele vê. O mesmo vale localmente: o nome da
pasta de um *worktree* e o `git worktree list` guardam o nome antigo — quem diz a verdade é o
`.git/worktrees/<nome>/HEAD`.

O mesmo vale para o número da próxima linha de «Controlo de versões» de um documento que
ainda não congelou e para a dispensa que vais pagar: lêem-se da base, não do teu ficheiro (as
contagens do backlog geram-se com `make backlog-sync`, e os documentos congelados levam
fragmentos sem número, desde o KAM-419). Uma delas pode já ter
sido paga por outro ticket, e então a tua correcção é uma declaração morta.

**E o número mais alto espera pelo mais baixo.** A numeração do §4 tem de ser contígua em
`main`: o `lint_backlog` exige que as pontas da gama do §1 sejam o **mínimo e o máximo** do
§4 (`tools/lint_backlog/cli.py`), e o `lint_refs` expande essa gama e exige que cada número
dela exista. Logo um ticket novo **não pode ficar verde** enquanto um número abaixo dele
estiver num PR por fundir — medido: um 168 escrito sobre um 167 ainda aberto deu três achados
do token em falta. E não se dispensa: o `ci/refs-allow.yaml` diz por escrito que não é
mecanismo de dispensa genérico.

Daí a regra, em duas metades que não se confundem:

```text
RECLAMAR   toma o menor número livre, medido pelas três fontes
FUNDIR     pela ordem dos números; quem tem o mais alto espera pelo mais baixo
```

Quem já tem um número empurrado e verde fica com ele, e quem chega depois toma o seguinte:
isso decide o **número**, e nada mais. A ordem de fusão não se negocia, porque é mecânica —
e quem a tentar contrariar está a pedir a alguém para deixar vermelho um PR que **não pode**
ficar verde. Foi o erro que esta regra corrige: trocar dois números entre duas sessões sem
ver que a troca não muda quem pode fundir primeiro.

## §0 — A base do worktree e o `f344990`

**E se entrares num worktree, confirma a base lá dentro.** O `EnterWorktree` ramifica de
`origin/<default-branch>`, e aqui o `origin` é o espelho privado, sem antepassado comum com o
`publico`: numa entrada medida, pôs a sessão em `f344990` — o merge de um PR dezenas de
commits atrás. **É sistemático, e não intermitente:** medido a 2026-11-05, **38 dos 51** ramos
`claude/*` estão parados nesse commit — **75%**, contra 33 de 45 (**73%**) no dia anterior, pelo
que a proporção não está a cair. Uma das sessões trabalhou **1339 ficheiros atrás** da base antes
de reparar. **E a lista cresce enquanto se trabalha:** na mesma tarde mediu-se 37 de 50 e, uma
hora depois, 38 de 51 — o ramo novo nasceu em `f344990` como os outros. Por isso os números
medem-se assim, e **re-medem-se em vez de se citarem**:

```bash
git branch --list 'claude/*' | wc -l                                    # 51
git for-each-ref --format='%(objectname:short) %(refname:short)' \
    'refs/heads/claude/*' | grep -c '^f344990'                          # 38
python -m lint_arch base      # com tools/ no PYTHONPATH; 0 conforme, 1 recusado, 2 nao sei
```

Passado pelos 51 ramos, o `lint_arch base` dá **50 recusados e 1 conforme**, sem nenhum «não
sei»: o conforme é o único ramo que nasceu da linha certa.

**Mas o instrumento que escolhes decide a pergunta que respondes**, e trocar as duas produziu
as duas leituras erradas de 2026-11-04 — nenhuma delas descuido de quem mediu:

| Instrumento | A pergunta a que responde |
|---|---|
| A pasta `.claude/skills/` (`agentic-engineering` ou `software-factory`) | **«Onde estou agora?»** |
| O `HEAD` do worktree, comparado com a `publico/main` | **«Onde estou agora?»** |
| A **ponta** do ramo, por **não ter antepassado comum nenhum** com a `publico/main` | **«Fui cortado?»** — e responde **sem reflog** |
| A coluna do valor **antigo** do reflog cru, e o ramo `claude/<slug>` abandonado | **«Fui cortado, e depois reparado?»** |

A pasta e o `HEAD` **mudam sozinhos quando se ramifica**, pelo que um ramo já **reparado** fica
indistinguível de um que nunca foi cortado. Foi assim que uma sessão correu o `ls` depois de se
ter reparado, viu `software-factory` e concluiu que o sinal estava errado; e assim que a
coordenação mediu os `HEAD` dos três worktrees **depois** das reparações, viu-os todos em
`c3b1fe2` e registou «uma de três, logo é intermitente» — uma conclusão sobre a **origem**
tirada de uma medição do **presente**.

**Os dois sinais que respondem «fui cortado» não são intercambiáveis, e o primeiro é o que
serve no caso normal.** Os 37 ramos parados em `f344990` **não têm ficheiro de reflog nenhum** —
a aplicação cria o ramo sem o escrever — pelo que quem só souber ler reflogs responde «não sei»
a 37 de 37 dos ramos em que o defeito está vivo. Quem responde a esses é a **ponta**:

```bash
git merge-base <ramo> refs/remotes/publico/main   # sai 1 e SEM saida = outra historia
```

Não ter antepassado comum **nenhum** é conclusivo: um ramo nascido na linha certa não consegue
chegar a uma ponta que nunca tocou essa linha. Mas repara que **a reparação apaga este sinal** —
dá à ponta um antepassado comum — e é aí que entra o reflog.

**O que sobrevive à reparação** é o ramo `claude/<slug>` que o `EnterWorktree` deixa parado em
`f344990` mesmo depois de o `feature/…` nascer por cima — não o apagues antes de fundir — e a
**coluna do valor antigo** do reflog cru (`logs/refs/heads/<ramo>` dentro do `--git-common-dir`,
e **não** do `--git-dir`, que num worktree é `.git/worktrees/<nome>` e não tem logs de ramos).
**Não é o `git reflog show` nu**, que imprime o valor **novo**: num ramo já reparado dá
`branch: Reset to refs/remotes/publico/main` com o commit de **depois** da reparação, e a
resposta sai «conforme». O `lint_arch base` lê a coluna certa; o KAM-180 tem o caso de ensaio.

**E um reflog podado não prova nada.** O `gc.reflogExpireUnreachable` são 30 dias por omissão, e
as entradas que apontam para `f344990` são inalcançáveis a partir da `publico/main`: são as
primeiras a cair. Num ramo reparado a quem caia **só** a entrada mais antiga, a seguinte tem na
coluna antiga o commit de **depois** da reparação. Por isso o `lint_arch base` só diz «conforme»
com uma **entrada de criação** (`branch: Created from …`), que é a única que prova onde o ramo
nasceu; sem ela diz «não sei», que é o que é.

**E duas formas de medir isto respondem sem dar erro.** O `git merge-base` entre as duas linhas
sai com código **1 e sem saída** — um script que capture a saída sem ler o código fica com a
variável vazia, e `git diff $BASE $ramo` **sem aspas** colapsa em `git diff $ramo` e devolve uma
resposta plausível (com aspas falha alto, que é o que se quer). E o
`git rev-list --left-right --count f344990...HEAD` **responde** entre linhas sem antepassado
comum — `231 164`, medido a 2026-11-05 — porque `...` em `rev-list` é diferença simétrica: o 231
é a linha antiga inteira e fica fixo. Quem diz a verdade é o `git diff A...HEAD`, com
`fatal: no merge base`.

Ligar isto a um portão que trave fusões é **regra de bloqueio, logo decisão do fundador**: o
KAM-180 entrega o instrumento e a medição, e não a ligação.

## §1.1 — O CodeGraph, medido

A regra de ordem, que é a parte que não depende de medição nenhuma:

Onde houver `.codegraph/`, **uma chamada ao `explore` vem antes do `grep`, do `find` e de
abrir ficheiros.** Quem o chama é quem conduz a estação; um subagente `Explore` continua a
servir para o que o índice não vê, e leva no contrato o que a chamada já devolveu, para não
redescobrir o mesmo (§2, regra 5).

```text
mcp__codegraph__codegraph_explore   query + projectPath   (obrigatório: o servidor não tem
                                                           projecto por omissão)
codegraph explore "<símbolos ou pergunta>"                 a mesma saída, pela shell
codegraph sync                                             depois de o código mudar
```

**Este repositório está indexado desde 2026-10-30**, por decisão do fundador — indexar é dele,
e não gesto de sessão. O que o índice cobre, medido no `codegraph status` do dia: **1027 dos
1515 ficheiros versionados**, 24 289 nós e 71 578 arestas, construído em 11,7 s, 84 MB em
`.codegraph/` (ignorado pelo `git`, porque é derivado e reconstrói-se com `codegraph index`).

**Há uma terceira via, e não é uma escolha tua:** está instalado um `prompt-hook` que corre a
cada *prompt* e injecta contexto estrutural. **Contexto injectado por um hook não é uma consulta
que alguém fez** — medido a 2026-10-30, ele disparou sobre uma nota de sistema e devolveu 58
símbolos e um raio de alcance sobre ficheiros sem relação nenhuma com o assunto. Lê-se como
sugestão, nunca como «estes são os símbolos em risco».

Três limites. Os dois primeiros são medidos; o terceiro é a doutrina que já existia:

1. **Indexa código, não o conjunto documental.** Dos 1515 ficheiros versionados, **238 são
   `.md`** — e nenhum entra no índice. É nesses que vivem o §4 do backlog, o dicionário, as
   tabelas-resumo e as linhas de «Controlo de versões», que é o modo de falha dominante desta
   casa. O CodeGraph ajuda no eixo de **código** e não vê o outro. (A primeira versão desta
   secção sustentava isto com um *ranking* de portões; duas contagens honestas deram ordens
   diferentes, pelo que a afirmação saiu e ficou o número de ficheiros, que não se discute.)
2. **A fonte é fresca; o grafo é que pode estar atrasado.** A saída diz, no rodapé, que a fonte
   é relida do disco na própria chamada — por isso **conta como lida** e não se reabrem esses
   ficheiros. O que envelhece é a **selecção**: que símbolos ele julga relevantes e que arestas
   os ligam, lidos de um índice que só acompanha a árvore depois de um `sync`. Logo confirma-se
   o que ele **não** mostrou, não o que mostrou.
3. **Uma negativa dele é uma afirmação como as outras.** «Isso não existe no repositório»
   confirma-se com comando próprio, pela razão do ponto 2.

**O que ele é, na ordem das fontes de verdade: o nível 14.** Mostra o código que existe, e o
código é fonte sobre o que **acontece**, não sobre o que devia acontecer. **O que ele não é é o
nível 15** — a verdade sobre comportamento continua a vir da execução, e um caminho de chamada
não é um teste.

**O que vale e o que está por medir.** As capacidades acima vêm da auto-descrição da ferramenta
e são **INDÍCIO**. O que medi em uso próprio, e é **CONFIRMADO**: uma chamada sobre o
`lint_backlog` devolveu `cli.py:561`, o corpo inteiro do `verificar` e os ficheiros de teste de
cada símbolo — o que no dia anterior me custou três buscas separadas — e trouxe de passagem um
defeito que eu tinha avistado e deixado passar: o `fechados()` do `vagas.py` conta um ticket como
fechado quando o bloco tem secção de «Verificação dos Critérios de Aceitação», e não quando o PR
funde, o que explica um ticket entregue continuar a aparecer como vaga. **Por medir:** o ganho
agregado por ticket, e onde a selecção se engana. Como validar: correr a estação 1.1 de um
ticket de código com e sem a ferramenta, e comparar idas e voltas e achados.

## §1.2 e §1.3 — O que o roteiro resume

- **Contagens e tabelas-resumo.** «20 ADRs», o total de tickets, «11 epics», os totais por
  epic e as linhas de controlo de versões. Uma contagem desactualizada é a assinatura típica de
  uma alteração feita a meio — e desde o KAM-158 há um linter que a apanha. Desde o KAM-419 as
  do backlog reescrevem-se com `make backlog-sync`, e as emendas dos documentos congelados são
  fragmentos sem número, que não colidem.
- **`ci/thresholds.yaml` e o `Makefile`.** Um pacote Node novo entra no `PACOTES_NODE` **e** no
  `ci/thresholds.yaml`; um ficheiro que nenhum estrato classifique falha o gate 4 de propósito,
  e o `coverage_gate` injecta a 0% o que nenhum relatório mediu.

Os ficheiros de registo (`Makefile`, `.github/workflows/ci.yaml`, `docs/ci.md`,
`specs/INDICE.md`, tabelas de versões dos documentos que ainda não congelaram) são a
**excepção consentida** à primeira caixa: colidem sempre, as colisões são mecânicas, e resolve-as quem integra — **com os números que a fila de
fecho dá** (§1.7), e não com o «seguinte» de cabeça: a 2026-11-08 dois PRs foram mandados para
a «versão seguinte» do dicionário, e a seguinte de um era a do outro. A cadeia do alembic **não**
é desta excepção: uma revisão nova por fundir de cada vez, que é o limite que o `lote.py` aplica. Quando houver mais do que um
agente a **escrever**, lê [`references/isolamento.md`](isolamento.md) antes de os
lançar — worktree por escritor, e os recursos que são partilhados sem o parecerem.

## §1.5 — O `lint_contagens` corre de dentro de um worktree

**E o `lint_contagens` corre de dentro de um worktree.** Esta skill dizia o contrário — que o
filtro do corpus excluía tudo o que tivesse `.claude` no caminho e que o passo saía com código 2
—, e deixou de ser verdade a 2026-10-20, quando o `f4f63a6` (KAM-158) passou o filtro a correr
sobre o caminho **relativo à raiz**, que é o remédio que a própria dívida prescrevia. Medido:
`ficheiros()` com a raiz dentro de `.claude/worktrees/` devolve entre 62 e 142 ficheiros, nunca
zero. A dívida 44 foi paga no dia seguinte a ser escrita, e esta página citou-a durante dez
dias: **mandar desconfiar de um passo que funciona é pior do que não avisar nada**, porque
ensina a ler um verde como inconclusivo.

## §1.6 — A revisão lançada cedo

**Lança-a assim que o diff existir, não no fim.** É read-only e não depende da tua
self-validation, pelo que as duas correm ao mesmo tempo. Lançada no fim, é tempo de relógio
somado em vez de sobreposto: **medido**, vinte minutos de revisão contra dois de
self-validation, no ticket das dispensas do *gate* 3c. O que não se antecipa é a conclusão — não
se funde antes de ela responder. E se a árvore mudou desde o lançamento, cada achado
`CONFIRMADO` verifica-se outra vez contra a árvore que vai fundir: aconteceu, e cinco dos dez
achados dessa revisão já estavam mortos quando ela respondeu.

## §1.7 — Verificação por máquina, a fila e depois de fundir

Uma verificação que corre duas vezes e muda alguma coisa na segunda passagem não é uma
verificação: é uma edição. Corre até estabilizar. Nesta sessão, a leitura dos relatórios dos
redactores não apanhou nenhuma das ~60 dependências em falta; o script apanhou todas, mais dois
ciclos e doze inversões de prioridade.

**O `MERGEABLE` do GitHub não diz que a `main` fica verde depois de fundir**, porque as três
superfícies que serializam um lote são restrições **semânticas**: duas `0037` fundem-se sem
conflito de texto e partem a cadeia; um piso certo no ramo fica errado na árvore da fusão; um
cabeçalho de dicionário pode ficar atrás da própria emenda. A fila mede cada PR aberto **na
árvore do `merge-tree` com a `main` de agora** — conflitos, cadeia do alembic, tabelas de
versões que o PR toca, e o piso do `lint_bloco` *daquela árvore* — e dá, pela ordem da fila,
o número de revisão, as versões e o piso que cada um tem de tomar **contando com os que fundem
antes dele**. Os prontos vão à frente; quem funde depois renumera.

**E depois de fundir, não perguntes ao `git` se fundiu.** A `main` funde por *squash* e há
dois remotos sem antepassado comum (`origin` privado, `publico` activo): o
`merge-base --is-ancestor` diz «não fundido» para um ramo que acabou de fundir, e para um
ramo da outra linha o `merge-base` **falha** — e quem não verificar o código de saída lê o
silêncio como «este ramo não tem nada a mais». Custou chegar a um passo de apagar sete
worktrees com 164 a 254 commits cada. A prova é o estado do PR no GitHub; a receita e a
limpeza estão em [`references/encerramento.md`](encerramento.md).
