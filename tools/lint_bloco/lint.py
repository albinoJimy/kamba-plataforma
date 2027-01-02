"""As regras que comparam as duas superficies de um bloco, e a sua cobertura.

**Uma regra**, e e a que apanha o escape que deu origem a este *lint*:

    estado_contra_caixa a caixa `- [x]` e a celula de `Estado` tem de dizer o
                        mesmo, **par a par** e nao em contagem. Uma troca entre
                        duas linhas da a mesma contagem e e um defeito.

**Esta *docstring* dizia «duas regras» e documentava uma `tabela_sem_par` que nao
existe em codigo nenhum.** Ela existiu, foi despromovida a «nao medido» por
gritar em blocos limpos (ver o §3.2 do `docs/lint-bloco.md`), e o topo deste
modulo ficou a descrever a versao anterior — canon a mentir sobre codigo que uma
revisao matou. Apanhou-o a revisao adversarial do proprio ticket, com um `grep`:
a cadeia `tabela_sem_par` tinha **uma** ocorrencia em toda a arvore, e era esta
linha.

## O ESCAPE QUE ISTO FECHA, MEDIDO E NAO SUPOSTO

O KAM-082 abriu com as tabelas a dar **quatro** linhas como `marcada` e a lista
de caixas com **zero** `- [x]` em doze — as quatro provas escritas na coluna de
evidencia e as quatro caixas por marcar. Nenhum dos onze *jobs* de gate o leu;
apanhou-o quem verificou o PR, a olho, e **por ter cruzado os dois numeros**.

E custou uma fusao antes dessa: um bloco com «1 erro de conteudo» na caixa e «3»
na prosa do mesmo bloco, apanhado um dia depois por uma revisao adversarial
sobre outro ramo.

A regra desta casa e que «um escape que um portao podia ter apanhado vira
portao». Este e o portao — **entregue sem estar ligado**, porque ligar uma
verificacao que trava fusoes e alteracao de regra de bloqueio.

## O EMPARELHAMENTO E GUIADO PELOS DADOS, E A PRIMEIRA VERSAO NAO ERA

A primeira versao emparelhava a tabela de `Critério` com a lista de critérios, e
ponto. Deu **13 achados falsos**, e a causa mediu-se: ha blocos que tabulam os
critérios **e** a DoD numa **so** tabela com cabecalho `| # | Critério | Estado |
Evidência |` — o KAM-155 tem 8 caixas de critérios, 4 de DoD e **12** linhas.
Contra a lista dos critérios sozinha, aquilo lia-se como «quatro linhas a mais».

Por isso o emparelhamento prova as duas convencoes e **nao escolhe por palpite**:

    uma tabela de DoD propria   ->  critérios↔critérios e DoD↔DoD
    so a tabela de critérios    ->  tenta `len(linhas) == len(CA)`;
                                    senao tenta `len(CA) + len(DoD)`;
                                    se nenhuma casar, **ai** e achado

O que isto renuncia, dito: uma tabela combinada cujo numero de linhas por
coincidencia iguale o das caixas de critérios e emparelhada com a lista errada.
Nao ha daqui como as distinguir, e preferiu-se a convencao mais comum.

## O QUE ESTE *LINT* NAO MEDE, E PORQUE

A terceira comparacao que o pedido original nomeava — **os numeros escritos
dentro de uma caixa contra os mesmos numeros na prosa da celula de evidencia** —
**nao se implementou**. A razao esta em `docs/lint-bloco.md` §6, com a medicao:
nao se encontrou predicado que a meca sem gritar sobre blocos limpos. Fica
devolvida com a medicao, em vez de entregue a gritar.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lint_bloco import modelo

#: As regras, pelo nome com que aparecem num achado. Fixa no codigo e **nao**
#: lida das *fixtures*: um manifesto vazio nao pode dar «tudo verde».
REGRAS_OBRIGATORIAS = ("estado_contra_caixa",)

#: Quantos blocos, no minimo, tem de ser medidos para a saida valer algo.
#:
#: Sao **parametros** do `verificar` e nao constantes fechadas, pela razao do
#: `minimo` do `lint_backlog.ler_blocos`: as *fixtures* do canario sao arvores de
#: dois ou tres blocos, e um piso fechado tornava-as impossiveis de escrever —
#: o que empurrava o canario para fora da arvore real, que e onde ele vale menos.
#:
#: **Nao e enfeite.** Um `glob` que deixe de casar, um titulo de seccao que mude,
#: ou uma mudanca na forma do cabecalho das tabelas poem este *lint* a medir
#: **zero** blocos e a dizer «0 achados» — que se le como «esta tudo bem» e e a
#: falha que o `log_policy` e o `obs_lint` desta casa ja recusam. Medido a
#: 2026-11-06: **81** blocos emparelhados, com este ticket dentro. (Eram 53
#: antes de a revisao adversarial mostrar que o cabecalho `| CA | Estado |
#: Evidência |` — 26 tabelas — estava a ser descartado.) O piso fica
#: abaixo com folga, para nao exigir emenda a cada bloco novo, e acima de zero
#: com muita.
#:
#: **Subiu de 40 para 41 com o KAM-108**, e a razao e mecanica e nao de
#: desenho: a seccao de verificacao que aquele ticket acrescentou ao seu bloco
#: fez o emparelhamento passar de **81 para 82**, e o
#: `test_os_pisos_valem_alguma_coisa` exige `piso >= medidos // 2` — `82 // 2`
#: sao 41. Medido nas duas pontas: a `main` em `52d8000a` da 81 e o ensaio
#: passa; com o bloco do KAM-108 da 82 e o ensaio falha com `40 not greater
#: than or equal to 41`. (O `42` que esta linha dizia era o piso **deste**
#: ticket e nao o da ponta que o KAM-108 mediu; apanhado pela revisao
#: adversarial do KAM-069, que o mediu em vez de o ler.)
#:
#: **Subir o piso torna este *lint* mais estrito e nao menos**, que e o que
#: distingue esta emenda de um esvaziamento: o piso e um **minimo** de blocos
#: medidos, e o ensaio existe precisamente para forcar a emenda quando o corpus
#: cresce. O que fica dito, porque e limite do desenho e nao deste ticket: com o
#: piso em metade do medido, a **folga sao dois blocos** — ao 86.º volta a pedir
#: emenda. Mexer nisso e do KAM-183, que escreveu a regra.
#:
#: **E ao 84.º chegou, exactamente como a nota acima previa.** O piso ficou em
#: **42** e quem o pos la foi o **KAM-182**, que fundiu primeiro; o KAM-079 tinha
#: medido o mesmo valor no seu ramo e chegaria ao mesmo numero. **Qual dos dois
#: o subiu e um dado sobre a ordem de fusao e nao sobre o corpus**, pelo que nao
#: vale a pena escreve-lo de outra forma: o que vale e o numero e como se mede.
#:
#: As duas restricoes que o `test_os_pisos_valem_alguma_coisa` e o
#: `test_os_pisos_da_arvore_real_ficam_abaixo_do_medido` impoem juntas:
#:
#:     medidos // 2  <=  MINIMO_DE_BLOCOS_MEDIDOS  <=  medidos
#:
#: Medido na arvore desta fusao — a `publico/main` em `b974dda4` com o bloco do
#: KAM-079 dentro: **86 medidos**, e `86 // 2` sao 43, pelo que o piso **sobe
#: para 43**.
#:
#: Uma versao anterior desta nota dizia «85 medidos, e o piso fica em 42», e era
#: verdadeira enquanto a `main` estava em `b79d1e8c`. Deixou de o ser sem
#: ninguem tocar numa linha deste ficheiro: o **KAM-069** (#156) fundiu primeiro
#: e trouxe o 86.º bloco. **A emenda e de quem funde em segundo e faz-se na
#: integracao**, nunca em antecipacao — um piso acima do medido avermelha o
#: portao sem defeito nenhum, e um piso copiado de outra ponta nao mede a arvore
#: em que esta.
#:
#: **Dizer «folga» aqui nao chega, porque as duas leituras dao numeros
#: diferentes e as duas estao certas:** `piso - exigido` e **zero** (o piso fica
#: colado ao minimo), e **faltam dois blocos** para a proxima emenda — o 43
#: serve ate aos **87** medidos, e ao 88.º `88 // 2` sao 44. A integracao deste
#: ticket viu a mesma palavra usada nos dois sentidos na mesma conversa, uma vez
#: por cada leitura, pelo que o que fica escrito e a **conta**. Nao se nomeia
#: aqui quem pagara essa emenda — ha ramos abertos com seccoes de verificacao
#: por fundir, e qual deles aterra em segundo decide-se na fusao e nao aqui.
#:
#: **Cinco blocos a pagar esta linha e um dado sobre o desenho, e nao sobre
#: nenhum dos tickets.** Desde os 81: a seccao do KAM-108, a do KAM-055, a do
#: KAM-182, a do KAM-069 e a do KAM-079. O limite nao e a regra — o piso e que a
#: torna util —, e sim a **cadencia**: cada dois blocos de verificacao novos
#: exigem uma emenda a uma constante que vive no ticket de outra pessoa, e a
#: emenda e sempre uma medicao na arvore de quem funde. Fica registado para o
#: **KAM-183**, que e quem governa esta regra.
#:
#: **E o 87.o bloco chegou com o KAM-051, e o 88.o com o KAM-070: o piso sobe
#: para 44.** Vale a pena guardar a sequencia porque ela mostra a cadencia a
#: funcionar, e **as duas fusoes mediram-se na arvore de quem integrou**:
#:
#:     main 0e3541d3   86 medidos   piso 43   (o KAM-079 subiu-o de 42)
#:     main 2669c6f8   87 medidos   piso 43   (o KAM-051 entrou, e **nao** pagou
#:                                             emenda: o 43 servia ate aos 87)
#:     esta arvore     88 medidos   piso 44   (o KAM-070 entrou e paga)
#:
#: A linha do meio e a que vale mais: **uma seccao nova nem sempre custa uma
#: emenda**, e a nota do KAM-079 previa-o («o 43 serve ate aos 87») sem ter visto
#: acontecer. Logo nao se sobe por haver seccao nova — sobe-se por a conta o
#: pedir, e a conta le-se da arvore.
#:
#: Medido na arvore desta integracao, com a `publico/main` em `2669c6f8` dentro:
#: `medidos 88 | exigido 44 | piso 43` antes desta linha subir. Com o piso em 43,
#: o `test_os_pisos_valem_alguma_coisa` falha com
#: `43 not greater than or equal to 44`.
#:
#: Quem acrescentar o **90.o** paga a emenda seguinte: o 44 serve ate aos 89.
#: **E o 89.o bloco e o do KAM-086 — mas o piso que ele escreve e 45, e nao 44.**
#: Esta e a primeira vez que a emenda nao sai da arvore de quem a escreve, e vale
#: a pena dizer porque, que e a razao de a casa ter a regra «mede na arvore da
#: fusao»:
#:
#:     esta arvore                       89 medidos   exigido 44   (o 44 da main
#:                                                                  ainda servia)
#:     esta arvore + o bloco do #157     90 medidos   exigido 45
#:
#: As duas linhas sao **medidas**, e a segunda mediu-se trocando o
#: `specs/EPIC-03_Agent_Runtime_Verticais.md` desta arvore pela versao da ponta
#: do #157 (KAM-184) e voltando a correr o `check`. O #157 esta na fila a frente
#: e nao toca neste ficheiro, pelo que **a ordem de fusao decidia o valor**: com
#: o KAM-086 primeiro, 44 chegava; com o #157 primeiro, 44 avermelhava o portao
#: num ramo onde ninguem mexeu numa linha.
#:
#: O 45 e o unico valor que as duas restricoes aceitam nas **duas** arvores —
#: `44 <= 45 <= 89` e `45 <= 45 <= 90` — pelo que escrever 45 e o que torna o
#: piso independente da ordem de fusao. **Nao e antecipacao:** um piso acima do
#: medido avermelha o portao, e 45 nao esta acima de 89. A regra que a nota do
#: KAM-079 fixou («a emenda e de quem funde em segundo») fica intacta; o que esta
#: nota acrescenta e que, quando a emenda **depende de quem funde primeiro**, o
#: valor a escrever e o que vale para os dois, e nao o que vale para o caso que
#: der mais sorte.
#:
#: Sao **oito** blocos desde os 81: KAM-108, KAM-055, KAM-182, KAM-069, KAM-079,
#: KAM-051, KAM-070 e este. E **mexer neste piso sao duas edicoes**: o par fixado
#: do `mutacao.py` cita o literal, e um par que nao casa deixa a prova por
#: mutacao a medir nada.
#:
#: **E o #157 fundiu, pelo que as duas linhas acima deixaram de ser uma
#: simulacao e a de baixo passou a ser a arvore.** Medido depois de integrar a
#: `publico/main` em `5941a11f`: **90 medidos, exigido 45**, e o 45 que este
#: ficheiro ja tinha e agora o valor que a conta pede e nao um que a antecipa.
#: Fica registado que a ordem de fusao confirmou a medicao e nao a contrariou —
#: se tivesse fundido ao contrario, o 45 continuava a servir, que era a razao de
#: o escrever.
#:
#: **E o KAM-060 mediu-o tres vezes no mesmo ramo, com tres resultados** — 86 na
#: base de corte (onde escreveu a emenda para 43), 89 com a `77a579bd` dentro
#: (onde o 44 servia e **reverteu** a emenda) e 90 com a `5941a11f` (onde ela se
#: paga). A seccao dele nao pagou e pagou sem uma linha dela mudar, e e a mesma
#: licao do paragrafo de cima vista do outro lado: a de cima diz que o **valor**
#: nao depende da ordem de fusao se se escolher o que vale nas duas arvores, e
#: esta diz que a **divida** depende dela sempre. As duas juntas fecham a regra:
#: mede-se na arvore da fusao, e escreve-se o valor que sobrevive a ordem.
#:
#: Quem acrescentar o **92.o** paga a emenda seguinte: o 45 serve ate aos 91.
#:
#: **O 92.o e o do KAM-185, e a emenda veio dada por um instrumento.** O
#: `.claude/skills/software-factory/scripts/fila.py` mede o piso na arvore do
#: `merge-tree` de cada PR aberto com a `main` e da a cada um o valor que lhe
#: cabe pela ordem da fila. Com o #162 (KAM-060) na cabeca, disse a este PR
#: «92 medidos -> sobe para 46, e o literal par em `tools/lint_bloco/mutacao.py`»
#: antes de ele integrar a `35111c35`; medido depois: **92 medidos, exigido 46**.
#:
#: Quem acrescentar o **94.o** paga a emenda seguinte: o 46 serve ate aos 93.
#:
#: **O 94.o e o do KAM-033**, e o valor veio da fila outra vez: medido na arvore
#: integrada com a `publico/main` em `fc6d91bd` (o KAM-137 e o KAM-057 dentro),
#: **94 medidos, exigido 47**. Quem acrescentar o **96.o** paga a seguinte: o 47
#: serve ate aos 95.
#:
#: **O 96.o e o do KAM-083**, medido na arvore do ramo sobre a `publico/main` em
#: `6583930f`: **96 medidos, exigido 48**. Se outro ramo do mesmo lote fundir
#: antes com um bloco medido, o numero re-mede-se na integracao, e nao se soma de
#: cabeca. Quem acrescentar o **98.o** paga a seguinte: o 48 serve ate aos 97.
#:
#: **O 97.o e o do KAM-090**, medido na arvore integrada com a `publico/main` em
#: `c1c45644`: **97 medidos, exigido 48** — nao custou emenda.
#:
#: **O 98.o e o do KAM-073**, medido na arvore integrada com a `publico/main` em
#: `06ad9ef4`: **98 medidos, exigido 49**. Quem acrescentar o **100.o** paga a
#: seguinte: o 49 serve ate aos 99.
#:
#: **O 99.o e o do KAM-186**, medido na arvore integrada com a `publico/main` em
#: `3a1b19f8`: **99 medidos**, e `99 // 2` sao 49. **Fica 50 e nao 49**, e e
#: escolha medida: o #168 e o #172 estao a frente dele na fila, cada um pode
#: trazer um bloco medido, e o 50 e o unico valor que cumpre
#: `medidos // 2 <= piso <= medidos` nas duas ordens de fusao possiveis
#: (`49 <= 50 <= 99` sem eles, `50 <= 50 <= 101` com os dois). Com 49, quem
#: fundisse depois deles avermelhava. O 50 serve ate aos 101.
#:
#: **O 102.o e o do KAM-081**, medido na arvore integrada com a `publico/main` em
#: `baf579bb` (o #168 e o #172 ja fundidos): **102 medidos**, e `102 // 2` sao
#: 51. Sobe para 51, que serve ate aos 103.
#:
#: **O 104.o e o do KAM-040**, medido na arvore integrada com a `publico/main`
#: em `7acab4ed` (o #176 do KAM-189 ja fundido): **104 medidos**, e `104 // 2`
#: sao 52. Sobe para 52, que serve ate aos 105.
#:
#: **O 106.o e o do KAM-071**, medido na arvore integrada com a `publico/main`
#: em `b55d2a84` (o #175 do KAM-093 ja fundido): **106 medidos**, e `106 // 2`
#: sao 53. Sobe para 53, que serve ate aos 107.
#:
#: **O 107.o e o do KAM-099**, medido na arvore integrada com a `publico/main`
#: em `baef17ea` (o #178 do KAM-071 ja fundido): **107 medidos**, e `107 // 2`
#: sao 53. **Fica em 53**, que serve ate aos 107 — o 108.o pede a emenda.
#:
#: **O 108.o e o do KAM-087**, medido na arvore integrada com a `publico/main`
#: em `af404aef` (o #180 do KAM-099 ja fundido): **108 medidos**, e `108 // 2`
#: sao 54. Sobe para 54, que serve ate aos 109.
#:
#: **O 109.o e o do KAM-088**, medido na arvore integrada com a `publico/main`
#: em `c4fbbb0c` (o #181 do KAM-087 ja fundido): **109 medidos**, e `109 // 2`
#: sao 54. **Fica em 54**, que serve ate aos 109 — o 110.o pede a emenda.
#:
#: **O 110.o e o do KAM-061**, medido na arvore integrada com a `publico/main`
#: em `9b68d6b5` (o #179 do KAM-088 ja fundido): **110 medidos**, e `110 // 2`
#: sao 55. **Sobe para 55**, que serve ate aos 111.
#:
#: **O 112.o e o do KAM-050**, medido na arvore integrada com a `publico/main`
#: em `8c5158d4` (o #183 do KAM-193 ja fundido): **112 medidos**, e `112 // 2`
#: sao 56. Sobe para 56, que serve ate aos 113.
#:
#: **O 114.o e o do KAM-192**, contado com o do KAM-191 (#184), que funde antes:
#: **114 medidos** na arvore integrada, e `114 // 2` sao 57. Sobe para 57, que
#: serve ate aos 115.
#:
#: **O 116.o e o do KAM-062**, medido na arvore integrada com a `publico/main`
#: em `32092f45` (o #187 do KAM-089 ja fundido): **116 medidos**, e `116 // 2`
#: sao 58. Sobe para 58, que serve ate aos 117.
#:
#: **O 118.o e o do KAM-049**, medido na arvore integrada com a `publico/main`
#: em `c63c3c01` (o #190 do KAM-063 ja fundido): **118 medidos**, e `118 // 2`
#: sao 59. Sobe para 59, que serve ate aos 119.
#:
#: **O 120.o e o do KAM-196**, medido na arvore integrada com a `publico/main`
#: em `c085a8a6` (o #192 do KAM-197 ja fundido): **120 medidos**, e `120 // 2`
#: sao 60. Sobe para 60, que serve ate aos 121.
#:
#: **O 122.o e o do KAM-198**, medido na arvore integrada com a `publico/main`
#: em `be3e6eba` (o #193 do KAM-194 ja fundido): **122 medidos**, e `122 // 2`
#: sao 61. Sobe para 61, que serve ate aos 123.
#:
#: **O 124.o e o do KAM-064**, medido na arvore integrada com a `publico/main`
#: em `cd696baf` (o #194 do KAM-120 ja fundido): **124 medidos**, e `124 // 2`
#: sao 62. Sobe para 62, que serve ate aos 125.
#:
#: **O 126.o e o do KAM-097**, medido na arvore integrada com a `publico/main`
#: em `970ea958` (o #196 do KAM-059 ja fundido): **126 medidos**, e `126 // 2`
#: sao 63. Sobe para 63, que serve ate aos 127.
#:
#: **O 128.o e o do KAM-124**, que funde depois do #200 (KAM-056): na arvore
#: integrada com a `publico/main` em `e1fe2ee8` (o #197 do KAM-097 ja fundido)
#: mede **127**, e com o bloco do KAM-056 por baixo **128** — `128 // 2` sao 64.
#: Sobe para 64, que serve ate aos 129 e vale ja para os 127.
#:
#: **O 130.o e o do KAM-095**, medido na arvore integrada com a `publico/main`
#: em `ec22756c` (o #202 do KAM-092 ja fundido): **130 medidos**, e `130 // 2`
#: sao 65. Sobe para 65, que serve ate aos 131.
#:
#: **O 132.o e o do KAM-201**, medido na arvore integrada com a `publico/main`
#: em `23b54a3e` (o #201 do KAM-095 e o #203 do KAM-199 ja fundidos): **132
#: medidos**, e `132 // 2` sao 66. Sobe para 66, que serve ate aos 133.
#:
#: **O 133.o e o do KAM-058**, medido na arvore integrada com a `publico/main`
#: em `8d507a9d` (o #204 do KAM-201 ja fundido): **133 medidos**, e `133 // 2`
#: sao 66. Fica em 66, e o 134.o sobe-o para 67.
#:
#: **O 134.o e o do KAM-117**, medido na arvore integrada com a `publico/main`
#: em `8b8f2057` (o #206 do KAM-058 ja fundido): **134 medidos**, e `134 // 2`
#: sao 67. Sobe para 67, que serve ate aos 135.
#:
#: **O 136.o e o do KAM-096**, medido na arvore integrada com a `publico/main`
#: em `7382be01` (o #207 do KAM-094 ja fundido): **136 medidos**, e `136 // 2`
#: sao 68. Sobe para 68, que serve ate aos 137.
#:
#: **O 137.o e o do KAM-072**, medido na arvore integrada com a `publico/main`
#: em `1869a0c2` (o #209 do KAM-096 ja fundido): **137 medidos**, e `137 // 2`
#: sao 68. Fica em 68, e o 138.o sobe-o para 69.
#:
#: **O 138.o e o do KAM-190**, medido no ramo dele sobre a `publico/main` em
#: `234e4739`: **138 medidos**, e `138 // 2` sao 69. Sobe para 69, que serve ate
#: aos 139. *Provisorio*: o KAM-098, o KAM-118, o KAM-195 e o KAM-200 correm ao
#: lado, e quem fundir em segundo remede na arvore integrada.
#:
#: **O 139.o e o do KAM-200**, medido na arvore integrada com a `publico/main`
#: em `b2f2a108` (o #210 do KAM-190 ja fundido): **139 medidos**, e `139 // 2`
#: sao 69. Fica em 69, e o 140.o sobe-o para 70.
#:
#: **O 140.o e o do KAM-098**, medido na arvore integrada com a `publico/main`
#: em `4dbe709a` (o #212 do KAM-200 ja fundido): **140 medidos**, e `140 // 2`
#: sao 70. Sobe para 70, que serve ate aos 141.
#:
#: **O 141.o e o do KAM-195**, medido na arvore integrada com a `publico/main`
#: em `7ae41e27` (o #211 do KAM-098 ja fundido): **141 medidos**, e `141 // 2`
#: sao 70. Fica em 70, e o 142.o sobe-o para 71.
#:
#: **O 142.o e o do KAM-118**, medido na arvore integrada com a `publico/main`
#: em `5ef99f83` (o #213 do KAM-195 ja fundido): **142 medidos**, e `142 // 2`
#: sao 71. Sobe para 71, que serve ate aos 143.
#:
#: **O 144.o e o do KAM-214**, medido na arvore integrada com a `publico/main`
#: em `7d56e48f` (o #217 do KAM-213 ja fundido, com **143 medidos** na `main`
#: pristina): **144 medidos**, e `144 // 2` sao 72. Sobe para 72, que serve ate
#: aos 145.
#:
#: **O 146.o e o do KAM-204**, medido na arvore integrada com a `publico/main`
#: em `7245e5e3` (o #218 do KAM-205 ja fundido, com **145 medidos** na `main`):
#: **146 medidos**, e `146 // 2` sao 73. Sobe para 73, que serve ate aos 147.
#:
#: **O 147.o e o do KAM-211**, medido na arvore integrada com a `publico/main`
#: em `0ee34a38` (o #220 do KAM-204 ja fundido, com **146 medidos** na `main`):
#: **147 medidos**, e `147 // 2` sao 73. Fica em 73, e o 148.o sobe-o para 74.
#:
#: **O 148.o e o do KAM-210**, medido na arvore integrada com a `publico/main`
#: em `795f393c` (o #221 do KAM-211 ja fundido, com **147 medidos** na `main`):
#: **148 medidos**, e `148 // 2` sao 74. Sobe para 74, que serve ate aos 149.
#:
#: **O 150.o e o do KAM-207**, medido sobre a `publico/main` em `f0a31b54`
#: (**149 medidos** na `main` pristina): **150 medidos**, e `150 // 2` sao 75.
#: Sobe para 75, que serve ate aos 151. Ha tres PRs ao lado no lote 12, e quem
#: fundir em segundo remede na arvore integrada.
#:
#: **O 151.o e o do KAM-123**, medido na arvore integrada com a `publico/main`
#: em `d6c427fa` (o #225 do KAM-207 ja fundido, com **150 medidos** na `main`):
#: **151 medidos**, e `151 // 2` sao 75. Fica em 75, e o 152.o sobe-o para 76.
#:
#: **O 152.o e o do KAM-217**, medido na arvore integrada com a `publico/main`
#: em `1fb4694b` (o #227 do KAM-123 ja fundido, com **151 medidos** na `main`):
#: **152 medidos**, e `152 // 2` sao 76. Sobe para 76, que serve ate aos 153.
#:
#: **O 153.o e o do KAM-219**, medido na arvore integrada com a `publico/main`
#: em `f933984f` (o #224 do KAM-217 ja fundido, com **152 medidos** na `main`):
#: **153 medidos**, e `153 // 2` sao 76. Fica em 76, e o 154.o sobe-o para 77.
#:
#: **O 154.o e o do KAM-220**, medido no ramo sobre a `publico/main` em `57446ec0`
#: (com **153 medidos** na `main`): o bloco do KAM-220 ganha a verificacao, e o
#: do KAM-226 nasce sem ela. **154 medidos**, e `154 // 2` sao 77. Sobe para 77,
#: que serve ate aos 155. Ha quatro PRs ao lado no lote 13, e quem fundir em
#: segundo remede na arvore integrada.
#:
#: **O 155.o e o do KAM-224**, medido na arvore integrada com a `publico/main`
#: em `3d5f4857` (o #229 do KAM-220 ja fundido, com **154 medidos** na `main`):
#: **155 medidos**, e `155 // 2` sao 77. Fica em 77, e o 156.o sobe-o para 78.
#:
#: **O 156.o e o do KAM-222**, medido na arvore integrada com a `publico/main`
#: em `e273d74c` (o #230 do KAM-224 ja fundido, com **155 medidos** na `main`):
#: o bloco do KAM-222 ganha a verificacao, e o do KAM-228 nasce sem ela. **156
#: medidos**, e `156 // 2` sao 78. Sobe para 78, que serve ate aos 157.
#:
#: **O 158.o e o do KAM-216**, medido na arvore integrada com a `publico/main`
#: em `5f8a17b8` (o #233 do KAM-229 ja fundido, com **157 medidos** na `main`):
#: **158 medidos**, e `158 // 2` sao 79. Sobe para 79, que serve ate aos 159.
#: **O 160.o e o do KAM-221**, medido na arvore integrada com a `publico/main`
#: em `4b2f00ab` (o #234 do KAM-228 ja fundido, com o bloco dele medido):
#: **160 medidos**, e `160 // 2` sao 80. Sobe para 80, que serve ate aos 161.
#:
#: **O 161.o e o do KAM-119**, medido na arvore integrada com a `publico/main`
#: em `19247ace` (o #228 do KAM-221 ja fundido, com **160 medidos** na `main`):
#: o bloco do KAM-119 ganha a verificacao, e o do KAM-231 nasce sem ela. **161
#: medidos**, e `161 // 2` sao 80. Fica em 80; o 162.o sobe-o para 81.
#:
#: **O 162.o e o do KAM-223**, medido na arvore integrada com a `publico/main`
#: em `fd1157ed` (o #236 do KAM-119 ja fundido, com **161 medidos** na `main`):
#: o bloco do KAM-223 ganha a verificacao, e o do KAM-232 nasce sem ela. **162
#: medidos**, e `162 // 2` sao 81. Sobe para 81, que serve ate aos 163.
#:
#: **O 163.o e o do KAM-226**, medido na arvore integrada com a `publico/main`
#: em `82e9aa11` (o #238 do KAM-223 ja fundido, com **162 medidos** na `main`):
#: **163 medidos**, e `163 // 2` sao 81. Fica em 81, e o 164.o sobe-o para 82.
#:
#: **O 164.o e o do KAM-218**, medido na arvore integrada com a `publico/main`
#: em `1250ba45` (o #239 do KAM-226 ja fundido, com **163 medidos** na `main`):
#: o bloco do KAM-218 ganha a verificacao, e o do KAM-233 nasce sem ela. **164
#: medidos**, e `164 // 2` sao 82. Sobe para 82, que serve ate aos 165.
#:
#: **O 165.o e o do KAM-227** e **o 166.o e o do KAM-230**, medidos na arvore
#: integrada com a `publico/main` em `54a45e9c` (o #235 do KAM-227 ja fundido,
#: com **165 medidos** na `main`): **166 medidos**, e `166 // 2` sao 83. Sobe
#: para 83, que serve ate aos 167.
#:
#: **O 167.o e o do KAM-234** e **o 168.o e o do KAM-121**, medidos na arvore
#: integrada com a `publico/main` em `12f23918` (o #237 do KAM-234 ja fundido,
#: com **167 medidos** na `main`): o bloco do KAM-121 ganha a verificacao.
#: **168 medidos**, e `168 // 2` sao 84. Sobe para 84, que serve ate aos 169.
#:
#: **O 169.o e o do KAM-202**, medido na arvore integrada com a `publico/main`
#: em `d9472c40` (o #243 do KAM-121 ja fundido, com **168 medidos** na `main`):
#: o bloco do KAM-202 ganha a verificacao, e os do KAM-235 e do KAM-236 nascem
#: sem ela. **169 medidos**, e `169 // 2` sao 84. Fica em 84; o 170.o sobe-o
#: para 85.
#:
#: **O 170.o e o do KAM-215**, medido na arvore integrada com a `publico/main`
#: em `d790a9be` (o #244 do KAM-202 ja fundido, com **169 medidos** na `main`):
#: **170 medidos**, e `170 // 2` sao 85. Sobe para 85, que serve ate aos 171.
#:
#: **O 171.o e o do KAM-206**, ja na `main` em `28bb7e88`. **O 172.o e o do
#: KAM-232**, medido na arvore integrada com a `publico/main` em `28bb7e88` (o
#: #245 do KAM-206 ja fundido, com **171 medidos** na `main`): o bloco do
#: KAM-232 ganha a verificacao. **172 medidos**, e `172 // 2` sao 86. Sobe para
#: 86, que serve ate aos 173.
#:
#: **O 173.o e o do KAM-235**, medido na arvore integrada com a `publico/main`
#: em `b37d1ffe` (o #246 do KAM-232 ja fundido, com **172 medidos** na `main`):
#: o bloco do KAM-235 ganha a verificacao. **173 medidos**, e `173 // 2` sao 86.
#: Fica em 86, e o 174.o sobe-o para 87.
#:
#: **O 174.o e o do KAM-125**, medido na arvore integrada com a `publico/main`
#: em `96411555` (o #248 do KAM-235 ja fundido, com **173 medidos** na `main`):
#: o bloco do KAM-125 ganha a verificacao, e o do KAM-237 nasce sem ela.
#: **174 medidos**, e `174 // 2` sao 87. Sobe para 87, que serve ate aos 175.
#:
#: **O 175.o e o do KAM-236**, medido na arvore integrada com a `publico/main`
#: em `600952bd` (o #247 do KAM-125 ja fundido, com **174 medidos** na `main`):
#: o bloco do KAM-236 ganha a verificacao, e os do KAM-238 ao KAM-240 nascem
#: sem ela. **175 medidos**, e `175 // 2` sao 87. Fica em 87, que serve ate aos 175.
#:
#: **O 176.o e o do KAM-237**, medido na arvore com a `publico/main` em
#: `95826f19` (o #249 do KAM-236 ja fundido, com **175 medidos** na `main`): o
#: bloco do KAM-237 ganha a verificacao. **176 medidos**, e `176 // 2` sao 88.
#: Sobe para 88, que serve ate aos 177.
#:
#: **O 177.o e o do KAM-238**, medido na arvore da integracao com a
#: `publico/main` em `18cfdf69` (o #252 do KAM-237 ja fundido, com **176
#: medidos** na `main`): o bloco do KAM-238 ganha a verificacao, e os do
#: KAM-241 e do KAM-242 nascem sem ela. **177 medidos**, e `177 // 2` sao 88.
#: O piso fica em 88, que serve ate aos 177: o bloco seguinte a ganhar a
#: verificacao sobe-o para 89.
#:
#: **O 178.o e o do KAM-231**, medido na arvore da integracao com a
#: `publico/main` em `44b8c4b0` (o #253 do KAM-238 ja fundido, com **177
#: medidos** na `main`): o bloco do KAM-231 ganha a verificacao, e o do KAM-243
#: nasce sem ela. **178 medidos**, e `178 // 2` sao 89. Sobe para 89, que serve
#: ate aos 179.
#:
#: **O 179.o e o do KAM-122**, medido na arvore da integracao com a
#: `publico/main` em `f5da45da` (o #250 do KAM-231 ja fundido, com **178
#: medidos** na `main`): o bloco do KAM-122 ganha a verificacao, e o do KAM-246
#: nasce sem ela. **179 medidos**, e `179 // 2` sao 89. O piso fica em 89, que
#: serve ate aos 179: o bloco seguinte a ganhar a verificacao sobe-o para 90.
#:
#: **O 180.o e o do KAM-225**, medido na arvore da integracao com a
#: `publico/main` em `25babeca` (o #255 do KAM-122 ja fundido, com **179
#: medidos** na `main`): o bloco do KAM-225 ganha a verificacao. **180
#: medidos**, e `180 // 2` sao 90. Sobe para 90, que serve ate aos 181.
#:
#: **O 181.o e o do KAM-233**, medido na arvore da integracao com a
#: `publico/main` em `fec6fdce` (o #251 do KAM-225 ja fundido, com **180
#: medidos** na `main`): o bloco do KAM-233 ganha a verificacao, e os do KAM-247
#: e do KAM-248 nascem sem ela. **181 medidos**, e `181 // 2` sao 90. O piso
#: fica em 90, que serve ate aos 181: o bloco seguinte sobe-o para 91.
#:
#: **O 182.o e o do KAM-208**, medido na arvore da integracao com a
#: `publico/main` em `4e9909b9` (o #256 do KAM-233 ja fundido, com **181
#: medidos** na `main`): o bloco do KAM-208 ganha a verificacao. **182
#: medidos**, e `182 // 2` sao 91. Sobe para 91, que serve ate aos 183.
#:
#: **O 183.o e o do KAM-244**, medido na arvore da integracao com a
#: `publico/main` em `3054739c` (o #257 do KAM-208 ja fundido, com **182
#: medidos** na `main`): o bloco do KAM-244 ganha a verificacao. **183
#: medidos**, e `183 // 2` sao 91. O piso fica em 91, que serve ate aos 183:
#: o bloco seguinte sobe-o para 92.
#:
#: **O 184.o e o do KAM-247**, medido na arvore da integracao com a
#: `publico/main` em `b5529017` (o #260 do KAM-244 ja fundido, com **183
#: medidos** na `main`): o bloco do KAM-247 ganha a verificacao. **184
#: medidos**, e `184 // 2` sao 92. Sobe para 92, que serve ate aos 185.
#:
#: **O 185.o e o do KAM-242**, medido na arvore da integracao com a
#: `publico/main` em `a87c2e72` (o #259 do KAM-247 ja fundido, com **184
#: medidos** na `main`): o bloco do KAM-242 ganha a verificacao. **185
#: medidos**, e `185 // 2` sao 92. O piso fica em 92, que serve ate aos 185:
#: o bloco seguinte sobe-o para 93.
#:
#: **O 186.o e o do KAM-241**, medido na arvore da integracao com a
#: `publico/main` em `97c5ce4e` (o #258 do KAM-242 ja fundido, com **185
#: medidos** na `main`): o bloco do KAM-241 ganha a verificacao. **186
#: medidos**, e `186 // 2` sao 93. Sobe para 93, que serve ate aos 187.
#:
#: **O 187.o e o do KAM-209**, medido na arvore da integracao com a
#: `publico/main` em `d7445570` (o #262 do KAM-241 ja fundido, com **186
#: medidos** na `main`): o bloco do KAM-209 ganha a verificacao. **187
#: medidos**, e `187 // 2` sao 93. O piso fica em 93, que serve ate aos 187:
#: o bloco seguinte sobe-o para 94.
#:
#: **O 188.o e o do KAM-243**, medido na arvore da integracao com a
#: `publico/main` em `b3697872` (o #264 do KAM-209 ja fundido, com **187
#: medidos** na `main`): o bloco do KAM-243 ganha a verificacao, e o do KAM-252
#: nasce sem ela. **188 medidos**, e `188 // 2` sao 94. Sobe para 94, que serve
#: ate aos 189.
#:
#: **O 189.o e o do KAM-245**, medido na arvore da integracao com a
#: `publico/main` em `fbb909d0` (o #261 do KAM-243 ja fundido, com **188
#: medidos** na `main`): o bloco do KAM-245 ganha a verificacao, e o do KAM-253
#: nasce sem ela. **189 medidos**, e `189 // 2` sao 94. O piso fica em 94, que
#: serve ate aos 189: o bloco seguinte sobe-o para 95.
#:
#: **O 190.o e o do KAM-240**, medido na arvore da integracao com a
#: `publico/main` em `dbab7bca` (o #263 do KAM-245 ja fundido, com **189
#: medidos** na `main`): o bloco do KAM-240 ganha a verificacao. **190
#: medidos**, e `190 // 2` sao 95. Sobe para 95, que serve ate aos 191.
#:
#: **O 191.o e o do KAM-239**, medido na arvore da integracao com a
#: `publico/main` em `a399191c` (o #265 do KAM-240 ja fundido, com **190
#: medidos** na `main`): o bloco do KAM-239 ganha a verificacao. **191
#: medidos**, e `191 // 2` sao 95. O piso fica em 95, que serve ate aos 191:
#: o bloco seguinte sobe-o para 96.
#:
#: **O 192.o e o do KAM-127**, medido na arvore da integracao com a
#: `publico/main` em `6398ed6f` (o KAM-239 ja fundido, com **191 medidos** na
#: `main`): o bloco do KAM-127 ganha a verificacao. **192 medidos**, e
#: `192 // 2` sao 96. Sobe para 96, que serve ate aos 193.
#:
#: **O 193.o e o do KAM-251**, medido na arvore do ramo sobre a `publico/main`
#: em `cf5a563f` (o KAM-127 ja fundido, com **192 medidos** na `main`): o bloco
#: do KAM-251 ganha a verificacao. **193 medidos**, e `193 // 2` sao 96. O piso
#: fica em 96, que serve ate aos 193: o bloco seguinte sobe-o para 97.
#:
#: **O 194.o e o do KAM-246**, medido na arvore da integracao com a
#: `publico/main` em `fd5e5d1a` (o KAM-251 ja fundido, com **193 medidos** na
#: `main`): o bloco do KAM-246 ganha a verificacao, e os do KAM-255 e do
#: KAM-256 nascem sem ela. **194 medidos**, e `194 // 2` sao 97. Sobe para 97,
#: que serve ate aos 195.
#:
#: **O 195.o e o do KAM-249**, medido na arvore da integracao com a
#: `publico/main` em `e17b72d4` (o KAM-246 ja fundido, com **194 medidos** na
#: `main`): o bloco do KAM-249 ganha a verificacao, e o do KAM-257 nasce sem
#: ela. **195 medidos**, e `195 // 2` sao 97. O piso fica em 97, que serve ate
#: aos 195: o bloco seguinte sobe-o para 98.
#:
#: **O 196.o e o do KAM-250**, medido na arvore da integracao com a
#: `publico/main` em `41103bc0` (o KAM-249 ja fundido, com **195 medidos** na
#: `main`): o bloco do KAM-250 ganha a verificacao. **196 medidos**, e
#: `196 // 2` sao 98. Sobe para 98, que serve ate aos 197.
#:
#: **O 197.o e o do KAM-253**, medido na arvore da integracao com a
#: `publico/main` em `e6a6ea97` (o KAM-250 ja fundido, com **196 medidos** na
#: `main`): o bloco do KAM-253 ganha a verificacao. **197 medidos**, e
#: `197 // 2` sao 98. O piso fica em 98, que serve ate aos 197: o bloco seguinte
#: sobe-o para 99.
#:
#: **O 198.o e o do KAM-258**, medido na arvore da integracao com a
#: `publico/main` em `944c4b5f` (o KAM-253 ja fundido, com **197 medidos** na
#: `main`): o bloco do KAM-258 nasce com a verificacao. **198 medidos**, e
#: `198 // 2` sao 99. Sobe para 99, que serve ate aos 199. Desde o KAM-258 o
#: `tests/test_mutacao.py` fica vermelho se o literal do `mutacao.py` ou a frase
#: «Dois pisos» do §4 de `docs/lint-bloco.md` nao disserem este numero.
#:
#: **O 200.o e o do KAM-254**, medido na arvore da integracao com a
#: `publico/main` em `ee545cc9` (o KAM-256 ja fundido, com **199 medidos** na
#: `main`): o bloco do KAM-254 ganha a verificacao. **200 medidos**, e
#: `200 // 2` sao 100. Sobe para 100, que serve ate aos 201.
#:
#: **O 202.o e o do KAM-259**, medido na arvore da integracao com a
#: `publico/main` em `cedfb1e4` (o KAM-260 ja fundido, com **201 medidos** na
#: `main`): o bloco do KAM-259 ganha a verificacao. **202 medidos**, e
#: `202 // 2` sao 101. Sobe para 101, que serve ate aos 203.
#:
#: **O 204.o e o do KAM-264**, medido na arvore do ramo sobre a `publico/main` em
#: `4a12fad5` (**203 medidos** na `main`): o bloco do KAM-264 ganha a verificacao.
#: **204 medidos**, e `204 // 2` sao 102. Sobe para 102, que serve ate aos 205.
#:
#: **O 206.o e o do KAM-266**, medido na arvore da integracao com a `publico/main`
#: em `cf14541e` (o KAM-265 ja fundido, com **205 medidos** na `main`): o bloco do
#: KAM-266 ganha a verificacao. **206 medidos**, e `206 // 2` sao 103. Sobe para 103,
#: que serve ate aos 207.
#:
#: **O 208.o e o do KAM-283**, medido na arvore do ramo sobre a `publico/main` em
#: `f9c789c7` (**207 medidos** na `main`): o bloco do KAM-283 ganha a verificacao.
#: **208 medidos**, e `208 // 2` sao 104. Sobe para 104, que serve ate aos 209.
#:
#: **O 209.o e o do KAM-282**, medido na arvore da integracao com a `publico/main` em
#: `80d5dde9` (**208 medidos** na `main`, depois do KAM-283): o bloco do KAM-282 ganha a
#: verificacao. **209 medidos**, e `209 // 2` sao 104. Fica em 104.
#:
#: **O 210.o e o do KAM-270**, medido na arvore da integracao com a `publico/main` em
#: `b6f75876` (**209 medidos** na `main`, depois do KAM-282): o bloco do KAM-270 ganha a
#: verificacao. **210 medidos**, e `210 // 2` sao 105. Sobe para 105, que serve ate aos 211.
#:
#: **O 211.o e o do KAM-273**, medido na arvore da integracao com a `publico/main` em
#: `0b47a606` (**210 medidos** na `main`, depois do KAM-270): o bloco do KAM-273 ganha a
#: verificacao. **211 medidos**, e `211 // 2` sao 105. Fica em 105.
#:
#: **O 212.o e o do KAM-274**, medido na arvore da integracao com a `publico/main` em
#: `f07aa5bb` (**211 medidos** na `main`, depois do KAM-273): o bloco do KAM-274 ganha a
#: verificacao. **212 medidos**, e `212 // 2` sao 106. Sobe para 106, que serve ate aos 213.
#:
#: **O 213.o e o do KAM-277**, medido na arvore da integracao com a `publico/main` em
#: `6f66b274` (**212 medidos** na `main`, depois do KAM-274): o bloco do KAM-277 ganha a
#: verificacao. **213 medidos**, e `213 // 2` sao 106. Fica em 106.
#:
#: **O 214.o e o do KAM-272**, medido na arvore da integracao com a `publico/main` em
#: `1e3a339e` (**213 medidos** na `main`, depois do KAM-277 e dos tickets do #303): o bloco do KAM-272 ganha a
#: verificacao. **214 medidos**, e `214 // 2` sao 107. Sobe para 107, que serve ate aos 215.
#:
#: **O 215.o e o do KAM-275**, medido na arvore da integracao com a `publico/main` em
#: `a9871831` (**214 medidos** na `main`, depois do KAM-272): o bloco do KAM-275 ganha a
#: verificacao. **215 medidos**, e `215 // 2` sao 107. Fica em 107.
#:
#: **O 216.o e o do KAM-276**, medido na arvore do ramo sobre a `publico/main` em
#: `790417e3` (**215 medidos** na `main`, depois do KAM-275): o bloco do KAM-276 ganha a
#: verificacao. **216 medidos**, e `216 // 2` sao 108. Sobe para 108.
#:
#: **O 217.o e o do KAM-271**, medido na arvore da integracao com a `publico/main` em
#: `70eb0c14` (**216 medidos** na `main`, depois do KAM-276): o bloco do KAM-271 ganha a
#: verificacao. **217 medidos**, e `217 // 2` sao 108. Fica em 108.
#:
#: **O 218.o e o do KAM-294**, medido na arvore da integracao com a `publico/main` em
#: `f6a4a617` (**217 medidos** na `main`, depois do KAM-271): o bloco do KAM-294 ganha a
#: verificacao. **218 medidos**, e `218 // 2` sao 109. Sobe para 109, que serve ate aos 219.
#:
#: **O 220.o e o do KAM-280**, medido na arvore da integracao com a `publico/main` em
#: `a662890c` e a cabeca do KAM-279 (`bc5436ca`, **219 medidos**, com o bloco do KAM-279):
#: o bloco do KAM-280 ganha a verificacao. **220 medidos**, e `220 // 2` sao 110. Sobe
#: para 110, que serve ate aos 221.
#:
#: **O 221.o e o do KAM-278**, escrito como 219.o e depois 220.o, e renumerado na
#: integracao, depois do KAM-279 e do KAM-280. Medido na arvore da integracao com a
#: `publico/main` em `c805e1d2` (**220 medidos**, depois do KAM-280): o bloco do KAM-278
#: ganha a verificacao. **221 medidos**, e `221 // 2` sao 110. Fica em 110.
#:
#: **O 222.o e o do KAM-281**, medido na arvore da integracao com a `publico/main` em
#: `c8fe47ef` (**221 medidos**, depois do KAM-278): o bloco do KAM-281 ganha a
#: verificacao. **222 medidos**, e `222 // 2` sao 111. Sobe para 111, que serve ate aos 223.
#:
#: **O 224.o e o do KAM-290**, escrito como 223.o e renumerado na integracao, depois
#: do KAM-287. Medido na arvore da integracao com a `publico/main` em `9848a59e` e a
#: cabeca do KAM-287 (`683f7f21`, **223 medidos**, com o bloco do KAM-287): o bloco
#: do KAM-290 ganha a verificacao. **224 medidos**, e `224 // 2` sao 112. Sobe para
#: 112, que serve ate aos 225.
#:
#: **O 225.o e o do KAM-285**, medido na arvore da integracao com a `publico/main` em
#: `9848a59e` e a cabeca do KAM-290 (`611cfce3`, **224 medidos**, com o KAM-287): o
#: bloco do KAM-285 ganha a verificacao. **225 medidos**, e `225 // 2` sao 112. Fica
#: em 112; o 226.o pede 113.
#:
#: **O 226.o e o do KAM-286**, medido na arvore da integracao com a `publico/main`
#: em `83733fd4` (o KAM-287, o KAM-290 e o KAM-285 fundidos): o bloco do KAM-286
#: ganha a verificacao. **226 medidos**, e `226 // 2` sao 113. Sobe para 113, que
#: serve ate aos 227.
#:
#: **O 227.o e o do KAM-291**, escrito como 226.o e renumerado na integracao, depois do
#: KAM-286. Medido na arvore da integracao com a `publico/main` em `b2de6516` (**226
#: medidos**, com o KAM-286): o bloco do KAM-291 ganha a verificacao. **227 medidos**, e
#: `227 // 2` sao 113. Fica em 113; o 228.o pede 114.
#:
#: **O 228.o e o do KAM-289**, escrito como 226.o e renumerado na integracao, depois do
#: KAM-286 e do KAM-291. Medido na arvore da integracao com a `publico/main` em
#: `83601a65` (**227 medidos**, com os dois): o bloco do KAM-289 ganha a verificacao.
#: **228 medidos**, e `228 // 2` sao 114. Sobe para 114, que serve ate aos 229.
#:
#: **O 229.o e o do KAM-288**, escrito como 227.o e renumerado na integracao, depois
#: do KAM-291 e do KAM-289. Medido na arvore da integracao com a `publico/main` em
#: `af5bea6d` (o KAM-291 e o KAM-289 fundidos): o bloco do KAM-288 ganha a
#: verificacao. **229 medidos**, e `229 // 2` sao 114. Fica em 114; o 230.o pede 115.
#:
#: **O 230.o e o do KAM-293**, escrito como 226.o e renumerado na integracao, depois do
#: KAM-286, do KAM-291, do KAM-289 e do KAM-288. Medido na arvore da integracao com a
#: `publico/main` em `d85d4735` (**229 medidos**, com o KAM-288): o bloco do KAM-293
#: ganha a verificacao. **230 medidos**, e `230 // 2` sao 115. Sobe para 115, que
#: serve ate aos 231.
#:
#: **O 231.o e o do KAM-292**, escrito como 229.o e renumerado na integracao, depois
#: do KAM-288 e do KAM-293. Medido na arvore da integracao com a `publico/main` em
#: `f73f991a` e a cabeca do KAM-293 (`9e76bc39`): o bloco do KAM-292 ganha a
#: verificacao. **231 medidos**, e `231 // 2` sao 115. Fica em 115; o 232.o pede 116.
#:
#: **O 232.o e o do KAM-296.** Medido na arvore da integracao com a `publico/main` em
#: `e0cc5eb2` (o KAM-292 fundido): o bloco do KAM-296 ganha a verificacao. **232
#: medidos**, e `232 // 2` sao 116. Sobe para 116, que serve ate aos 233.
#:
#: **O 233.o e o do KAM-300**, escrito como 231.o e renumerado na integracao, depois
#: do KAM-292 e do KAM-296. Medido na arvore da integracao com a `publico/main` em
#: `85b604fa` (o KAM-296 fundido): o bloco do KAM-300 ganha a verificacao. **233
#: medidos**, e `233 // 2` sao 116. Fica em 116; o 234.o pede 117.
#:
#: **O 234.o e o do KAM-295**, escrito como 232.o e renumerado na integracao, depois
#: do KAM-296 e do KAM-300. Medido na arvore da integracao com a `publico/main` em
#: `a5a8a1c1` (o KAM-300 fundido): o bloco do KAM-295 ganha a verificacao. **234
#: medidos**, e `234 // 2` sao 117. Sobe para 117, que serve ate aos 235.
#:
#: **O 235.o e o do KAM-297**, escrito como 231.o e renumerado tres vezes na
#: integracao, depois do KAM-292, do KAM-296, do KAM-300 e do KAM-295. Medido na
#: arvore da integracao com a `publico/main` em `184a1049` (o KAM-295 fundido): o
#: bloco do KAM-297 ganha a verificacao. **235 medidos**, e
#: `235 // 2` sao 117. Fica em 117; o 236.o pede 118.
#:
#: **O 236.o e o do KAM-298**, escrito como 232.o e renumerado na integracao, depois
#: do KAM-296, do KAM-300, do KAM-295 e do KAM-297. Medido na arvore da integracao
#: com a `publico/main` em `3a276c67` (o KAM-297 fundido): o bloco do KAM-298
#: ganha a verificacao. **236 medidos**, e `236 // 2` sao 118. Sobe para 118, que
#: serve ate aos 237.
#:
#: **O 237.o e o do KAM-301**, renumerado na integracao, depois do KAM-297 e do
#: KAM-298. Medido na arvore da integracao com a `publico/main` em `e9a3f36a` (o
#: KAM-298 fundido): o bloco do KAM-301 ganha a verificacao. **237 medidos**, e
#: `237 // 2` sao 118. Fica em 118; o 238.o pede 119.
#:
#: **O 238.o e o do KAM-299**, escrito como 235.o e renumerado na integracao, depois
#: do KAM-297, do KAM-298 e do KAM-301. Medido na arvore da integracao com a
#: `publico/main` em `b1d7adc8` (o KAM-301 fundido): o bloco do KAM-299 ganha a
#: verificacao. **238 medidos**, e `238 // 2` sao 119. Sobe para 119, que serve
#: ate aos 239.
#:
#: **O 239.o e o do KAM-257** e **o 240.o e o do KAM-284**, fundidos por esta
#: ordem. Medido na `publico/main` em `12cbecec` (o #339 e o #337 fundidos): os
#: dois blocos ganham a verificacao. **240 medidos**, e `240 // 2` sao 120. Sobe
#: para 120, que serve ate aos 241. O #337 fundiu com o 119; este acerto vem a
#: seguir, num ramo proprio.
#:
#: **O 241.o e o do KAM-252**, depois do KAM-257 e do KAM-284. Medido na arvore
#: da integracao com a `publico/main` em `72ec81a7` (o #340 fundido): o bloco do
#: KAM-252 ganha a verificacao. **241 medidos**, e `241 // 2` sao 120. Fica em
#: 120; o 242.o pede 121.
#:
#: **O 242.o e o do KAM-255**, depois do KAM-252. Medido na arvore da integracao
#: com a `publico/main` em `cf58669b` (o #346 fundido): o bloco do KAM-255 ganha a
#: verificacao. **242 medidos**, e `242 // 2` sao 121. Sobe para 121, que serve
#: ate aos 243.
#:
#: **O 243.o e o do KAM-303**, depois do KAM-255. Medido na arvore da integracao
#: com a `publico/main` em `f55d73b7` (o #348 fundido): o bloco do KAM-303 ganha a
#: verificacao. **243 medidos**, e `243 // 2` sao 121. Fica em 121, que serve
#: ate aos 243; o 244.o pede 122.
#:
#: **O 244.o e o do KAM-305**, depois do KAM-303. Medido na arvore da
#: integracao com a `publico/main` em `c9902425` (o #349 fundido): o bloco do
#: KAM-305 ganha a verificacao. **244 medidos**, e `244 // 2` sao 122. Sobe
#: para 122, que serve ate aos 245.
#:
#: **O 245.o e o do KAM-308, e o 246.o o do KAM-309**, depois do KAM-305.
#: Medido na arvore da integracao com a `publico/main` em `e4596f41` (o #338
#: fundido): o bloco do KAM-309 ganha a verificacao. **246 medidos**, e
#: `246 // 2` sao 123. Sobe para 123, que serve ate aos 247.
#:
#: **O 247.o e o do KAM-306**, depois do KAM-309. Medido na arvore da
#: integracao com a `publico/main` em `2afc17a9` (o #343 fundido): o bloco do
#: KAM-306 ganha a verificacao. **247 medidos**, e `247 // 2` sao 123. Fica em
#: 123; o 248.o pede 124.
#:
#: **O 248.o e o do KAM-302**, depois do KAM-306. Medido na arvore da
#: integracao com a `publico/main` em `e9447823` (o #344 fundido): o bloco do
#: KAM-302 ganha a verificacao. **248 medidos**, e `248 // 2` sao 124. Sobe
#: para 124, que serve ate aos 249.
#:
#: **O 249.o e o do KAM-310**, depois do KAM-302. Medido na arvore da
#: integracao com a `publico/main` em `36db6133` (o #347 fundido): o bloco do
#: KAM-310 ganha a verificacao. **249 medidos**, e `249 // 2` sao 124. Fica
#: em 124, que serve ate aos 249; o 250.o pede 125.
#:
#: **O 250.o e o do KAM-307**, depois do KAM-310. Medido na arvore da
#: integracao com a `publico/main` em `36ffdb1d` (o #350 fundido): o bloco do
#: KAM-307 ganha a verificacao. **250 medidos**, e `250 // 2` sao 125. Sobe
#: para 125, que serve ate aos 251.
#:
#: **O 251.o e o do KAM-304**, depois do KAM-307. Medido na arvore da
#: integracao com a `publico/main` em `3725694a` (o #345 fundido): o bloco do
#: KAM-304 ganha a verificacao. **251 medidos**, e `251 // 2` sao 125. Fica
#: em 125, que serve ate aos 251; o 252.o pede 126.
#:
#: **O 252.o e o do KAM-311**, depois do KAM-304. Medido na arvore da
#: integracao com a `publico/main` em `880e388d` (o #352 fundido): o bloco do
#: KAM-311 ganha a verificacao. **252 medidos**, e `252 // 2` sao 126. Sobe
#: para 126, que serve ate aos 253.
#:
#: **O 253.o e o do KAM-308**, depois do KAM-311. Medido na arvore da
#: integracao com a `publico/main` em `ddde0ed2` (o #356 fundido): o bloco do
#: KAM-308 ganha a verificacao. **253 medidos**, e `253 // 2` sao 126. Fica
#: em 126, que serve ate aos 253; o 254.o pede 127.
#:
#: **O 254.o e o do KAM-267**, depois do KAM-308. Medido na arvore da
#: integracao com a `publico/main` em `9f9c87e6` (o #353 fundido): o bloco do
#: KAM-267 ganha a verificacao, fechado como substituido e com as nove celulas
#: em `nao aplicavel`. **254 medidos**, e `254 // 2` sao 127. Sobe para 127,
#: que serve ate aos 255.
#:
#: **O 255.o e o do KAM-312**, depois do KAM-267. Medido na arvore da
#: integracao com a `publico/main` em `d892f3fe` (o #358 fundido): o bloco do
#: KAM-312 ganha a verificacao. **255 medidos**, e `255 // 2` sao 127. Fica
#: em 127, que serve ate aos 255; o 256.o pede 128.
#:
#: **O 256.o e o do KAM-313**, depois do KAM-312. Medido na arvore da
#: integracao com a `publico/main` em `85d80c16` (o #351 fundido): o bloco do
#: KAM-313 ganha a verificacao. **256 medidos**, e `256 // 2` sao 128. Sobe
#: para 128, que serve ate aos 257.
#:
#: **O 257.o, o 258.o e o 259.o sao os do KAM-314, do KAM-315 e do KAM-316**,
#: que fundem num so PR depois do KAM-313. Medido na arvore da integracao com
#: a `publico/main` em `4613d221` (o #361 fundido): os tres blocos ganham a
#: verificacao. **259 medidos**, e `259 // 2` sao 129. Sobe para 129, que
#: serve ate aos 259.
#:
#: **O 260.o e o do KAM-317**, depois do KAM-316. Medido na arvore da
#: integracao com a `publico/main` em `540068bf` (o #362 fundido): o bloco
#: ganha a verificacao. **260 medidos**, e `260 // 2` sao 130. Sobe para 130,
#: que serve ate aos 261.
#:
#: **O 261.o e o do KAM-318**, no PR da implementacao. Medido na arvore da
#: integracao com a `publico/main` em `5b069737` (o #365 fundido): o bloco do
#: KAM-318 ganha a verificacao. **261 medidos**, e `261 // 2` sao 130. Fica em
#: 130; o 262.o pede 131.
#:
#: **O 262.o e o do KAM-320**, depois do KAM-318. Medido na arvore da
#: integracao com a `publico/main` em `449763e9` (o #366 fundido): o bloco
#: ganha a verificacao. **262 medidos**, e `262 // 2` sao 131. Sobe para 131,
#: que serve ate aos 263.
#:
#: **O 264.o e o do KAM-322**, depois do KAM-321 (o 263.o, que o deixou em 131).
#: Medido na arvore do ramo sobre a `publico/main` em `0c6c54b7` (o #369
#: fundido): o bloco ganha a verificacao. **264 medidos**, e `264 // 2` sao 132.
#: Sobe para 132, que serve ate aos 265.
#:
#: **O 267.o e o 268.o sao os do KAM-323 e do KAM-324**, que fundiram sem a
#: seccao de verificacao. Medido na arvore do ramo sobre a `publico/main` em
#: `868cecb1`: os dois blocos ganham a verificacao. **268 medidos**, e
#: `268 // 2` sao 134. Sobe para 134, que serve ate aos 269.
#:
#: **O 270.o e o do KAM-327**, depois do KAM-102 que o #380 fez emparelhar (o
#: 269.o). Medido na arvore do ramo sobre a `publico/main` em `dff2c92b`: o
#: bloco ganha a verificacao. **270 medidos**, e `270 // 2` sao 135. Sobe para
#: 135, que serve ate aos 271.
#:
#: **O 272.o e o do KAM-331.** Medido na arvore do ramo sobre a `publico/main`
#: em `bf45d3af`: **272 medidos**, e `272 // 2` sao 136. Sobe para 136, que
#: serve ate aos 273.
#: **O 274.o e o do KAM-329.** Medido sobre a `publico/main` em `1bbd8726`:
#: **274 medidos**, e `274 // 2` sao 137.
#:
#: **O 276.o e o do KAM-328**, que ganha a verificacao. Medido na arvore da
#: integracao com a `publico/main` em `15567b49` (com o KAM-329 e o KAM-334):
#: **276 medidos**, e `276 // 2` sao 138. Sobe para 138, que serve ate aos 277.
#:
#: **O 278.o e o do KAM-336**, que ganha a verificacao. Medido na arvore da
#: fusao com a `publico/main` em `4990d38f` (com o #389): **278 medidos**, e
#: `278 // 2` sao 139. Sobe para 139, que serve ate aos 279.
#:
#: **O 280.o e o do KAM-332**, que ganha a verificacao. Medido na arvore da
#: integracao com a `publico/main` em `de457ef5` (com o KAM-338): **280
#: medidos**, e `280 // 2` sao 140. Sobe para 140, que serve ate aos 281.
#:
#: **O 282.o e o do KAM-341.** Medido na arvore da integracao com a
#: `publico/main` em `1602f248` (com o KAM-340): **282 medidos**, e `282 // 2`
#: sao 141. Sobe para 141, que serve ate aos 283.
#:
#: **O 284.o chega com o KAM-344**, integrado com a `publico/main` em
#: `83fa5846` (com o KAM-343): **284 medidos**, e `284 // 2` sao 142.
#: Sobe para 142, que serve ate aos 285.
#:
#: **O 286.o chega com o KAM-345**, sobre a `publico/main` em `2399874a`:
#: **286 medidos**, e `286 // 2` sao 143. Sobe para 143, que serve ate aos 287.
#:
#: **Do 287.o ao 290.o chegam com o KAM-347 a KAM-350**, sobre a fusao com a
#: `publico/main` em `2a421e87`: **290 medidos**, e `290 // 2` sao 145. Sobe para
#: 145, que serve ate aos 291.
#:
#: **O 291.o e o 292.o chegam com o KAM-268 e o KAM-333**, sobre a fusao com a
#: `publico/main` em `f3aa364a`: **292 medidos**, e `292 // 2` sao 146. Sobe para
#: 146, que serve ate aos 293.
#:
#: **O 293.o chega com o KAM-351**, sobre a fusao com a `publico/main` em
#: `097e9c43` (com o KAM-333): **293 medidos**, e `293 // 2` sao 146. O piso
#: fica, e serve ate aos 293.
#:
#: **O 294.o chega com o KAM-352**, sobre a fusao com a `publico/main` em
#: `3da19f2d` (com o KAM-351): **294 medidos**, e `294 // 2` sao 147. Sobe para
#: 147, que serve ate aos 295.
#:
#: **O 296.o chega com o KAM-358**, sobre a `publico/main` em `4e2bc007` (com o
#: KAM-353): **296 medidos**, e `296 // 2` sao 148. Sobe para 148, que serve ate
#: aos 297.
#:
#: **O 300.o chega com o KAM-365**, sobre a `publico/main` em `cd7f4a4c` (com o
#: KAM-363 e o KAM-365 abertos): **300 medidos**, e `300 // 2` sao 150. Sobe para
#: 150, que serve ate aos 301.
#:
#: **O 302.o chega com o KAM-372**, com a secção de verificação dele: **302 medidos**,
#: e `302 // 2` sao 151. Sobe para 151, que serve ate aos 303.
#:
#: **O 304.o chega com o KAM-376**, com a secção de verificação dele: **304 medidos**,
#: e `304 // 2` sao 152. Sobe para 152, que serve ate aos 305.
#:
#: **O 306.o chega com o KAM-378**, com a secção de verificação dele: **306 medidos**,
#: e `306 // 2` sao 153. Sobe para 153, que serve ate aos 307.
#:
#: **O 312.o chega com o KAM-380**, com a secção de verificação dele: **312 medidos**,
#: e `312 // 2` sao 156. Sobe para 156, que serve ate aos 313.
#:
#: **O 314.o chega com o KAM-363 e o KAM-364**, com as secções de verificação deles:
#: **314 medidos**, e `314 // 2` sao 157. Sobe para 157, que serve ate aos 315.
#:
#: **O 316.o chega com o KAM-381**, com a seccao de verificacao dele: **316 medidos**,
#: e `316 // 2` sao 158. Sobe para 158, que serve ate aos 317.
#:
#: **O 318.o chega com o KAM-418**, com a seccao de verificacao dele: **318 medidos**,
#: e `318 // 2` sao 159. Sobe para 159, que serve ate aos 319.
#:
#: **O 324.o chega com o KAM-428 e o KAM-429**, com as seccoes de verificacao deles, e
#: `324 // 2` sao 162. Sobe para 162, que serve ate aos 325 e as duas ordens de fusao.
#: Com o do KAM-426 sao **326**, e sobe para 163, que serve ate aos 327; o do
#: KAM-425 e o 327.o e nao o move.
#:
#: **O 328.o chega com o KAM-390**, com a seccao de verificacao dele, e `328 // 2` sao
#: 164. Sobe para 164, que serve ate aos 329.
#: **O 330.o e o do KAM-451.** Sobe para 165, que serve ate aos 331.
#: **O 332.o e o do KAM-431.** Sobe para 166, que serve ate aos 333.
#: **O 334.o e o do KAM-409.** Sobe para 167, que serve ate aos 335.
#: **O 336.o e o do KAM-404.** Sobe para 168, que serve ate aos 337.
#: **O 338.o entra com o KAM-464.** Sobe para 169, que serve ate aos 339.
#: **O 340.o entra com o KAM-400.** Sobe para 170, que serve ate aos 341.
#: **O 342.o entra com o KAM-464.** Sobe para 171, que serve ate aos 343.
#: **O 348.o entra com o quinto lote do KAM-464.** Sobe para 174, que serve ate aos 349.
#: **O 350.o entra com o sexto lote do KAM-464.** Sobe para 175, que serve ate aos 351.
#: **O 352.o entra com o KAM-395.** Sobe para 176, que serve ate aos 353.
#: **O 354.o entra com o setimo lote do KAM-464.** Sobe para 177, que serve ate aos 355.
#: **O 356.o entra com o KAM-434.** Sobe para 178, que serve ate aos 357.
#: **O 358.o entra com o oitavo lote do KAM-464.** Sobe para 179, que serve ate aos 359.
#: **O 360.o entra com o KAM-485**, com o fecho do KAM-469 na `main`. Sobe para 180, que serve ate aos 361.
#: **O 362.o entra com o KAM-486 e o KAM-487**, no lote 8. Sobe para 181, que serve ate aos 363.
#: **O 364.o entra com o KAM-488 e o KAM-489.** Sobe para 182, que serve ate aos 365.
#: **O 368.o entra com o lote 9** (KAM-383, KAM-399, KAM-407, KAM-408, KAM-410, KAM-483). Sobe para 184, que serve ate aos 369.
#: **O 370.o entra com o lote 10** (KAM-384, KAM-386). Sobe para 185, que serve ate aos 371.
#: **O 372.o entra com os fechos do KAM-398, KAM-403, KAM-433, KAM-478 e KAM-481.** Sobe para 186, que serve ate aos 373.
#: **O 374.o entra com o KAM-490 e o KAM-491.** Sobe para 187, que serve ate aos 375.
#: **O 376.o entra com o KAM-412.** Sobe para 188, que serve ate aos 377.
#: **O 378.o entra com o KAM-402, o KAM-484 e o KAM-495.** Sobe para 189, que serve ate aos 379.
#: **O 380.o entra com o KAM-450.** Sobe para 190, que serve ate aos 381.
#: **O 382.o entra com o KAM-387 e o KAM-479.** Sobe para 191, que serve ate aos 383.
#: **O 384.o entra com os fechos do KAM-477, do KAM-480 e do KAM-489.** Sobe para 192, que serve ate aos 385.
#: **O 388.o entra com o KAM-385, o KAM-391, o KAM-500, o KAM-501 e o KAM-502.** Sobe para 194, que serve ate aos 389.
#: **O 390.o entra com o KAM-503.** Sobe para 195, que serve ate aos 391.
#: **O 392.o entra com o lote 16** (KAM-506 a KAM-512). Sobe para 196, que serve ate aos 393.
#: **O 394.o entra com o KAM-442.** Sobe para 197, que serve ate aos 395.
#: **O 396.o entra com o lote 18** (KAM-512, KAM-515 a KAM-518). Sobe para 198, que serve ate aos 397.
#: **O 398.o entra com o lote 20** (KAM-413 e KAM-504). Sobe para 199, que serve ate aos 399.
#: **O 400.o entra com o lote 21** (KAM-411 e KAM-520). Sobe para 200, que serve ate aos 401.
#: **O 402.o entra com o KAM-514.** Sobe para 201, que serve ate aos 403.
#: **O 404.o entra com o lote 26** (KAM-535). Sobe para 202, que serve ate aos 405.
#: **O 407.o entra com o lote 27** (KAM-415, KAM-432, KAM-448, KAM-476 e KAM-533). Sobe para 203, que serve ate aos 407.
#: **O 410.o entra com o lote 30** (KAM-446, KAM-453, KAM-524 e KAM-539). Sobe para 205, que serve ate aos 411.
#: **O 412.o entra com o lote 31** (KAM-454, KAM-530 e KAM-537). Sobe para 206, que serve ate aos 413.
#: **O 414.o entra com o lote 33** (KAM-545 e KAM-547). Sobe para 207, que serve ate aos 415.
#: **O 416.o entra com o lote 34** (KAM-546, 550, 551, 552, 553 e 554). Sobe para 208, que serve ate aos 417.
#: **O 418.o entra com o lote 37** (KAM-553). Sobe para 209, que serve ate aos 419.
#: **O 420.o entra com os fechos dos lotes 68 e 69.** Sobe para 210, que serve ate aos 421.
#: **O 422.o entra com os fechos do lote 73.** Sobe para 211, que serve ate aos 423.
#: **O 424.o entra com o lote 82** (KAM-445). Sobe para 212, que serve ate aos 425.
#: **O 426.o entra com o lote 104.** Sobe para 213, que serve ate aos 427.
MINIMO_DE_BLOCOS_MEDIDOS = 213

#: Quantos blocos existem, no minimo. O mesmo argumento, para a camada de baixo:
#: se o `ler_blocos` deixar de ver a populacao, o piso de cima podia continuar a
#: ser atingido por acidente. Medido: 184 (KAM-184).
MINIMO_DE_BLOCOS = 150


class ConfiguracaoInvalida(RuntimeError):
    """Nao se conseguiu medir o suficiente para a saida valer algo."""


@dataclass(frozen=True)
class Achado:
    regra: str
    onde: str
    detalhe: str

    def __str__(self) -> str:
        return f"{self.onde}: {self.regra} — {self.detalhe}"


@dataclass(frozen=True)
class NaoMedido:
    """Um bloco, ou metade de um bloco, que o *lint* nao conseguiu medir.

    **Nao e um achado**, e a diferenca importa: um achado diz «isto esta
    errado», isto diz «isto nao foi olhado». Contam-se e nomeiam-se, porque um
    *lint* que nao diga o que nao mediu ensina a ler «0 achados» como «esta tudo
    bem».
    """

    bloco: str
    onde: str
    #: A categoria, para a saida agrupar. Um campo e nao um prefixo do texto:
    #: agrupar pelo inicio da frase dava «critérios 7» como categoria.
    categoria: str
    porque: str


@dataclass(frozen=True)
class Par:
    """Uma tabela emparelhada com a lista de caixas que ela tabula."""

    rotulo: str
    caixas: tuple[modelo.Caixa, ...]
    estados: tuple[str, ...]
    onde_tabela: str


def emparelhar(bloco: modelo.Bloco) -> tuple[list[Par], list[NaoMedido]]:
    """Que lista de caixas cada tabela do bloco tabula.

    Ver a secao «O emparelhamento e guiado pelos dados» no topo do modulo.

    **Nao devolve achados, e devolvia uma lista sempre vazia.** Ela sobrou da
    regra `tabela_sem_par`, despromovida a «nao medido»; o `verificar` filtrava
    essa lista por dispensas e somava-a, sobre nada. Encanamento morto que um
    leitor tem de percorrer para descobrir que nao faz nada — apanhado pela
    revisao adversarial do proprio ticket.
    """
    pares: list[Par] = []
    nao_medidos: list[NaoMedido] = []

    tab_ca = bloco.tabela("criterios")
    tab_dod = bloco.tabela("dod")

    if tab_ca is None and tab_dod is None:
        # **A mensagem distingue tres casos, e a primeira versao dava um so.**
        # A revisao adversarial mediu que **35 dos 118** blocos daquela categoria
        # tinham coluna `Estado` — a mensagem dizia que ela nao existia, tendo-a.
        # Vinte e seis eram `| CA | Estado | Evidência |`, hoje reconhecidas; as
        # que sobram tem a coluna e um assunto que este *lint* nao sabe ler, e e
        # isso que a categoria passa a dizer.
        sem_assunto = [t for t in bloco.tabelas if t.especie == "sem_assunto"]
        if sem_assunto:
            nao_medidos.append(NaoMedido(
                bloco.id, f"{bloco.ficheiro}:{sem_assunto[0].numero}",
                "tabela com coluna `Estado` e sem coluna de assunto conhecida",
                "tem coluna `Estado` e o cabecalho "
                f"{' | '.join(sem_assunto[0].cabecalho)!r} nao diz se tabula os "
                "critérios ou a DoD"))
        else:
            nao_medidos.append(NaoMedido(
                bloco.id, bloco.onde,
                "sem tabela de verificacao com coluna `Estado`",
                "o bloco nao tem tabela de verificacao com coluna `Estado`"))
        return pares, nao_medidos

    def exigir(tabela: modelo.Tabela, caixas: list[modelo.Caixa],
               rotulo: str) -> None:
        onde = f"{bloco.ficheiro}:{tabela.numero}"
        if not caixas:
            nao_medidos.append(NaoMedido(
                bloco.id, onde, "tabela sem lista de caixas",
                f"tem tabela de {rotulo} e nao tem lista de caixas de {rotulo}"))
            return
        if len(tabela.estados) != len(caixas):
            nao_medidos.append(NaoMedido(
                bloco.id, onde, "tabela sem correspondencia um-a-um com a lista",
                f"a tabela de {rotulo} tem {len(tabela.estados)} linha(s) e a "
                f"lista tem {len(caixas)} caixa(s): sem correspondencia um-a-um "
                "nao se emparelha"))
            return
        pares.append(Par(rotulo, tuple(caixas), tabela.estados, onde))

    if tab_dod is not None:
        # Ha tabela de DoD propria: cada lista contra a sua.
        if tab_ca is not None:
            exigir(tab_ca, bloco.criterios, "critérios")
        exigir(tab_dod, bloco.dod, "DoD")
        return pares, nao_medidos

    # So a tabela de critérios: ela tabula os critérios, ou os critérios **e** a
    # DoD. Prova-se a primeira convencao e depois a segunda.
    onde = f"{bloco.ficheiro}:{tab_ca.numero}"
    linhas = len(tab_ca.estados)
    if linhas == len(bloco.criterios) and bloco.criterios:
        pares.append(Par("critérios", tuple(bloco.criterios), tab_ca.estados, onde))
    elif linhas == len(bloco.criterios) + len(bloco.dod) and bloco.criterios:
        pares.append(Par("critérios e DoD",
                         tuple(bloco.criterios) + tuple(bloco.dod),
                         tab_ca.estados, onde))
    elif not bloco.criterios:
        nao_medidos.append(NaoMedido(
            bloco.id, onde, "tabela sem lista de caixas",
            "tem tabela de verificacao e nao tem lista de caixas"))
    else:
        nao_medidos.append(NaoMedido(
            bloco.id, onde, "tabela sem correspondencia um-a-um com a lista",
            f"a tabela tem {linhas} linha(s) e nao casa nem com as "
            f"{len(bloco.criterios)} caixa(s) de critérios nem com as "
            f"{len(bloco.criterios) + len(bloco.dod)} de critérios mais DoD"))
    return pares, nao_medidos


def _comparar(bloco: modelo.Bloco, par: Par, dispensas: frozenset[str]
              ) -> tuple[list[Achado], list[NaoMedido]]:
    """A regra `estado_contra_caixa`, par a par."""
    achados: list[Achado] = []
    nao_medidos: list[NaoMedido] = []
    for indice, (caixa, estado) in enumerate(zip(par.caixas, par.estados), start=1):
        classe = modelo.classificar_estado(estado)
        if classe is None:
            nao_medidos.append(NaoMedido(
                bloco.id, f"{bloco.ficheiro}:{caixa.numero}",
                "o vocabulario nao classifica a celula de Estado",
                f"{par.rotulo} {indice}: a celula de Estado e "
                f"{modelo.limpo(estado)[:40]!r}, que o vocabulario nao classifica"))
            continue
        if classe != caixa.marcada and bloco.id not in dispensas:
            achados.append(Achado(
                "estado_contra_caixa", f"{bloco.ficheiro}:{caixa.numero}",
                f"{par.rotulo} {indice}: a caixa esta "
                f"{'marcada' if caixa.marcada else 'por marcar'} e a tabela diz "
                f"{modelo.limpo(estado)[:40]!r} "
                f"({'cumprido' if classe else 'por cumprir'})"))
    return achados, nao_medidos


def verificar(raiz: Path, dispensas: frozenset[str] = frozenset(),
              minimo_blocos: int = MINIMO_DE_BLOCOS,
              minimo_medidos: int = MINIMO_DE_BLOCOS_MEDIDOS
              ) -> tuple[list[Achado], list[NaoMedido], dict[str, int]]:
    """Corre as duas regras sobre todos os blocos.

    `dispensas` sao os `KAM-NNN` declarados em `ci/bloco-allow.yaml`: blocos que
    **ja divergiam antes deste *lint* existir**. Nao se corrigem aqui, e a razao
    esta escrita no ficheiro — a caixa segue a tabela, e a tabela e a evidencia
    daquele ticket e nao deste.
    """
    blocos = modelo.ler_blocos(raiz)
    if len(blocos) < minimo_blocos:
        raise ConfiguracaoInvalida(
            f"li {len(blocos)} bloco(s) e esperam-se pelo menos "
            f"{minimo_blocos}. Ou um glob ou a forma do titulo deixaram de "
            "ver a populacao — e «0 achados» sobre o vazio e a falha que este "
            "lint existe para recusar")

    achados: list[Achado] = []
    nao_medidos: list[NaoMedido] = []
    medidos = 0
    sem_assunto = 0
    for bloco in blocos:
        sem_assunto += sum(1 for t in bloco.tabelas
                           if t.especie == "sem_assunto")
        pares, n = emparelhar(bloco)
        nao_medidos += n
        for par in pares:
            a2, n2 = _comparar(bloco, par, dispensas)
            achados += a2
            nao_medidos += n2
        if pares:
            medidos += 1

    if medidos < minimo_medidos:
        raise ConfiguracaoInvalida(
            f"emparelharam-se {medidos} bloco(s) e esperam-se pelo menos "
            f"{minimo_medidos}. Uma mudanca na forma do cabecalho das "
            "tabelas poe este lint a medir quase nada e a dizer «0 achados»")

    numeros = {
        "blocos": len(blocos),
        "medidos": medidos,
        "achados": len(achados),
        "nao_medidos": len(nao_medidos),
        "tabelas_sem_assunto": sem_assunto,
        "dispensas": len(dispensas),
    }
    return achados, nao_medidos, numeros
