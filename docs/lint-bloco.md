# Coerência interna de um bloco de ticket

| Campo | Valor |
|---|---|
| Ticket | KAM-183 |
| Âmbito | As duas superfícies que um bloco tem sobre o mesmo facto, e a sua comparação por máquina |
| Instrumento | `tools/lint_bloco` — `check`, `canario`, e os dois instrumentos de prova: `medir.py` e `mutacao.py` |
| Estado | **Entregue e sem portão.** Ver §7 |
| Não cobre | Os números de uma caixa contra os da prosa (§6, devolvido com a medição); a unificação do vocabulário de estados (§5, devolvido ao fundador) |

---

## 1. O escape, e porque é que ele não é um descuido

Um bloco de ticket diz **duas vezes** se um critério está cumprido:

```text
lista de caixas      ### Critérios de Aceitação      - [ ]  ou  - [x]
tabela de verificação | # | Critério | Estado | …    **satisfeito** / **parcial**
```

As duas podem discordar, e **nenhum dos onze *jobs* de gate as compara**.

Aconteceu duas vezes numa semana:

- o **KAM-082** abriu com as tabelas a dar quatro linhas como `marcada` e a lista
  de caixas com **zero** `- [x]` em doze. Apanhou-o quem verificou o PR, a olho,
  por ter cruzado os dois números;
- antes dessa, um bloco fundiu com «1 erro de conteúdo» na caixa e «3» na prosa
  do **mesmo** bloco. Apanhou-o uma revisão adversarial sobre **outro** ramo, um
  dia depois.

A regra desta casa é que «um escape que um portão podia ter apanhado vira
portão, não vira nota». Este documento é esse portão, e o que ele **não** cobre.

---

## 2. A regra que se entrega

Uma só, e chama-se `estado_contra_caixa`:

> Quando a tabela de verificação e a lista de caixas estão em correspondência
> um-a-um, a caixa e a célula de `Estado` têm de dizer o mesmo — **par a par**.

**Par a par e não em contagem**, e isso tem ensaio próprio: trocar duas caixas
entre si deixa o total de `- [x]` igual, e um *lint* que comparasse totais dizia
«conforme» sobre um bloco em que dois critérios estão com o estado do outro.

---

## 3. Os números têm comando, e o comando está no repositório

**Esta secção foi reescrita por inteiro.** A primeira versão citava dez números —
«121 dos 125 blocos», «52 primeiras-palavras», «646 células de `satisfeito`»,
«25% de alarme» — medidos por *scripts* que correram numa pasta temporária e
desapareceram. A revisão adversarial montou vinte receitas e **não reproduziu
nenhum deles**: a conclusão mantinha-se, os números não.

Um número reconstruído à mão é `INDÍCIO`, não `CONFIRMADO`. Por isso há agora
**`tools/lint_bloco/medir.py`**, que declara o predicado de cada número antes de
o contar, e esta secção **cita a saída dele** em vez de a parafrasear:

```text
$ python tools/lint_bloco/medir.py
A POPULACAO  (predicados 1, 2 e 3)
  blocos                                        183
  com seccao de verificacao                     123
  com tabela de coluna `Estado`                 103
  uniao dos dois                                129

O VOCABULARIO DA COLUNA `Estado`  (predicado 4)
  celulas de estado                             1471
  termos distintos                              76
  tabelas com coluna de assunto e sem `Estado`   41
  os dez termos mais frequentes:
        687  'satisfeito'
        176  'marcada'
        136  'parcial'
        113  'não satisfeito'
         90  'vazia'
         57  'não verificado'
         49  'confirmado'
         21  'marcado'
         11  'indício'
          7  'vazio'

A REGRA INGENUA, a que o pedido original descrevia  (predicado 5)
  blocos da uniao                               129
  que ela poria a vermelho                      109
  ou seja                                       84%

O QUE O *LINT* MEDE HOJE  (sem dispensas)
  blocos                                        183
  emparelhados                                  81
  achados                                       30
  em quantos blocos                             8
  nao medido ( 80)  sem tabela de verificacao com coluna `Estado`
  nao medido ( 16)  tabela sem correspondencia um-a-um com a lista
  nao medido (  8)  tabela com coluna `Estado` e sem coluna de assunto conhecida
  nao medido (  7)  o vocabulario nao classifica a celula de Estado

A REGRA DOS NUMEROS, que NAO se entrega  (predicado 6)
  pares comparaveis                             407
  sem numeros na caixa                          219
  com numeros, a concordar                       48
  com numeros, a divergir                       140
  taxa de alarme sobre os pares com numeros     74%
```

**E cita-se num sítio só, de propósito.** Integrar a `publico/main` a meio
deste ticket mudou nove destes números — os emparelhados de 79 para 81, as
células de estado de 1 432 para 1 471 — porque a base trouxe blocos novos. Um
número restatado em cinco sítios fica velho em cinco sítios; o resto deste
documento aponta para aqui em vez de repetir.

Os seis predicados estão escritos na *docstring* do `medir.py`, **antes** de
qualquer contagem — pela razão que o `tools/obs_lint/contar_metricas.py` já
escreveu: «uma contagem feita antes de se definir o que conta produz números
errados com a mesma firmeza com que produziria os certos».

### 3.1 O que estes números dizem, e o que mudou no desenho por causa deles

**A regra que o pedido descrevia — «o número de `- [x]` iguala o número de linhas
`marcada`» — poria 84% dos blocos a vermelho** (o predicado 5 do §3). E não por
estarem errados: a coluna de `Estado` usa dezenas de termos distintos, e
`marcada` é minoria por quase quatro para um contra `satisfeito`. Há dezenas de
tabelas com coluna de assunto e **sem** coluna `Estado` — nessas o estado vive na
prosa da evidência. Os valores exactos estão na saída acima.

Entregar a regra como pedida era entregar um *lint* que grita, e a seguir ninguém
o lê.

**Três renúncias de desenho, e cada uma é uma troca escrita:**

1. **Não se delimita a secção de verificação.** Ela não tem fronteira fiável —
   uns blocos põem-na antes dos «Detalhes Técnicos», outros depois do «Handoff»,
   e no KAM-013 as tabelas vivem sob um título irmão. Procuram-se **tabelas** em
   todo o bloco e identificam-se pelo **cabeçalho**.
2. **O emparelhamento é guiado pelos dados.** Há duas convenções: tabela de DoD
   própria, ou **uma** tabela que tabula os critérios **e** a DoD — o KAM-155 tem
   8 + 4 caixas e 12 linhas numa tabela só. Contra a lista dos critérios, aquilo
   lia-se como «quatro linhas a mais».
3. **O vocabulário é declarado em três listas**, e a terceira é a que torna as
   outras honestas (§5).

### 3.2 A regra estrutural, despromovida depois de medida

Havia uma segunda regra candidata, melhor em teoria: *cada caixa tem uma linha na
tabela, e cada linha tem uma caixa* — independente do vocabulário.

**Não se sabe distinguir os seus achados de um terceiro formato.** São os blocos
da categoria «tabela sem correspondência um-a-um com a lista» do §3, com tabelas
de 17 e 18 linhas para listas de 10 e 8 caixas que podem estar a tabular
sub-itens.

Ficou **despromovida a «não medido»**, que é o que ela é: o *lint* diz que não
conseguiu emparelhar aquele bloco, conta-o, e **não afirma que está errado**. Um
achado sobre o que não se sabe ensina a ignorar o *lint*, e aí ele deixa de valer
para o que sabe.

> **Uma correcção que a revisão adversarial obrigou.** A primeira versão desta
> secção dizia «12 em 53 blocos emparelhados, 23%», e o denominador **excluía os
> seus próprios numeradores**: nenhum bloco sem correspondência um-a-um está
> entre os emparelhados, por construção. A taxa não se refaz aqui — o número que
> conta é o **16** acima, e o denominador honesto são os blocos que têm tabela.

---

## 4. A cobertura é parte da saída

```text
$ python -m lint_bloco --root . check
lint_bloco: 183 bloco(s), 81 emparelhado(s), 0 achado(s), 111 nao medido(s),
            26 tabela(s) sem assunto, 8 dispensa(s)
lint_bloco:   nao medido (80): sem tabela de verificacao com coluna `Estado`
lint_bloco:   nao medido (16): tabela sem correspondencia um-a-um com a lista
lint_bloco:   nao medido (8): tabela com coluna `Estado` e sem coluna de assunto conhecida
lint_bloco:   nao medido (7): o vocabulario nao classifica a celula de Estado
```

**«0 achados» sobre 81 blocos de 183 não é «está tudo bem»: é «olhei para 81».**
Um *lint* que não diga o que não mediu ensina exactamente a leitura errada, e é a
disciplina que o `log_policy` e o `obs_lint` desta casa já impõem — «passar sem
ter lido nada não é passar».

**E as quatro categorias são quatro e não uma, por correcção.** A revisão
adversarial mediu que **35 dos 118** blocos da categoria «sem tabela de
verificação com coluna `Estado`» **tinham** coluna `Estado` — a mensagem dizia que
ela não existia, tendo-a. Vinte e seis eram `| CA | Estado | Evidência |`, que o
*parser* descartava: reconhecê-las levou os blocos emparelhados de **53 para
79**, e fez aparecer um oitavo bloco com divergência.

Dois pisos: `MINIMO_DE_BLOCOS` (150) apanha um `glob` que deixe de casar;
`MINIMO_DE_BLOCOS_MEDIDOS` (**164**) apanha o modo de falha mais perigoso deste
*lint* — uma mudança na forma do cabeçalho põe o emparelhamento a zero e a saída
continua a dizer «0 achados». Abaixo de qualquer um deles o comando sai com **2**.

> **E o valor dos pisos passou a ter ensaio**, não só o mecanismo. A revisão
> adversarial mediu que `MINIMO_DE_BLOCOS_MEDIDOS = 0` passava — porque `0 <= 81`
> é verdade, e um piso a zero é o mesmo que não ter piso.

> **O piso de emparelhados sobe quando o corpus cresce.** O ensaio exige
> `piso >= medidos // 2`, pelo que cada **dois** blocos de verificação novos
> pedem uma emenda, medida na árvore de quem funde em segundo. **Quem a paga é
> um dado sobre a ordem de fusão e não sobre o corpus**, e é por isso que o
> `lint.py` não nomeia tickets na conta — o que vale é o número e como se mede.
> A conta de cada subida fica no `lint.py` e no §10; esta secção diz o valor de
> hoje **uma** vez, na frase «Dois pisos», na forma `` `NOME` (**N**) ``.
>
> Quem subir o piso mexe em **três** sítios: o `lint.py`, o `mutacao.py` e a
> frase «Dois pisos». **E desde o KAM-258 um ensaio compara-os:** o
> `test_mutacao.py` da suite do `lint_bloco`, que o gate 4 corre, fica vermelho
> se o literal do `mutacao.py` ou o número da frase «Dois pisos» divergirem da
> constante do `lint.py`, e se o `velho` de alguma mutação deixar de estar uma
> vez, em código, no seu ficheiro. Até ao KAM-258 nenhum portão fazia esta
> comparação, e as duas cópias ficaram atrás muitas vezes: o literal do
> `mutacao.py` pelo menos sete, e a frase «Dois pisos» dizia **50** com o
> código em 98 (o §10 regista as vezes em que esta secção foi acertada).

---

## 5. O vocabulário, devolvido ao fundador

O *lint* classifica a coluna `Estado` em três, e a terceira lista é a que o torna
honesto:

| Classe | Entradas | Termos |
|---|---|---|
| **cumprido** | 11 | `satisfeito`, `satisfeita`, `marcada`, `marcado`, `cumprido`, `cumprida`, `confirmado`, `confirmada`, `verde`, `já satisfeito` e a variante sem acento |
| **por cumprir** | 19 | `parcial`, `vazia`, `vazio`, `caixa vazia`, `não satisfeito`, `não cumprido`, `não verificado`, `por marcar`, `por cumprir`, `morto`, `não — caixa vazia`, e as variantes sem acento e femininas |
| **sem classe** | 21 | `não aplicável`, `não alterado`, `decisão aberta`, `decisão escrita`, `a confirmar por parecer`, `a confirmar na integração`, `divergência registada`, `observação de backlog`, `conflito documental`, `defeito do backlog`, `condicionado ao spike`, `devolvido`, `indício`, e variantes |

**A terceira lista não é uma lacuna, é uma recusa de julgar.** Nenhuma daquelas
palavras quer dizer «cumprido» nem «por cumprir»: dizem que a pergunta não se
aplica, que a resposta não é nossa, ou que há uma divergência registada. E foi um
achado falso a aparecer que o mostrou — `não aplicável` com a caixa **marcada**
lia-se como defeito, quando um critério que não se aplica pode legitimamente ter
a caixa marcada.

### 5.1 O casamento é por **termo** e não por prefixo, e isso era um defeito

A primeira versão casava por **prefixo nu**, e a revisão adversarial mediu o
preço: `verde` está em `ESTADOS_FEITO`, logo `verde-azulado` dava «cumprido»; e
`cumprido parcialmente`, `marcadamente insuficiente` e
`confirmado / não verificado` — esta última uma forma **real** da árvore — davam o
mesmo. Era palpite por prefixo, no próprio sítio em que o ticket afirma que nada
se classifica por palpite. **Uma fronteira de palavra não chega**: o `-` de
`verde-azulado` e o espaço de `cumprido parcialmente` são fronteiras.

O modelo é outro: **o estado é o termo, e o que vem depois de um separador é
justificação.** Prova-se a célula inteira por igualdade; se não casar, corta-se no
primeiro separador seguido de espaço (`, `, ` — `, ` (`, `: `) e prova-se a
cabeça. Uma célula sem separador que não seja um termo conhecido fica **não
medida** — e o preço está declarado: `satisfeito pelo que o repositório tem` deixa
de se classificar. Perde-se cobertura e não se ganha palpite.

### 5.2 E a ordem das três listas é precaução, não necessidade

A primeira versão afirmava que os «por fazer» tinham de ir primeiro «senão
`vazia, satisfeito` classificava-se ao contrário». **É falso:** o termo de
`vazia, satisfeito` é `vazia`, e nenhuma ordem o muda. A mutação que troca as
listas **sobrevivia** aos ensaios, e havia um ensaio a afirmar o contrário. Hoje
o ensaio diz o que de facto governa — o termo — e a ordem fica por ser a leitura
certa de uma célula composta.

### 5.3 O que se devolve

**A unificação.** Onze entradas para «cumprido» e dezanove para «por cumprir» não
são trinta maneiras de pensar: são a mesma decisão escrita de maneiras diferentes
por tickets diferentes, com dezenas de termos distintos na árvore (§3). Unificá-las é fixar
o que a secção de verificação de um bloco tem de parecer, o que é **canon** e não
implementação. Com uma convenção ratificada:

- as tabelas com coluna de assunto e sem `Estado` (§3) passam a poder tê-la;
- a terceira lista pode encolher;
- uma palavra nova deixa de ser «não medido» e passa a poder ser **achado**.

**Credor: o fundador.**

---

## 6. A regra dos números, devolvida **com a medição**

O pedido nomeava uma segunda comparação: **os números escritos dentro de uma
caixa contra os mesmos números na prosa da célula de evidência**. É a que teria
apanhado o escape de «1 erro de conteúdo» contra «3» — e **não se entrega**.

O predicado 6 do `medir.py` mede-a: todos os inteiros do texto da caixa têm de
aparecer na **célula de evidência** da sua linha.

O número está na saída do §3, no predicado 6: hoje **74%** dos pares com números
divergem.

**Três em cada quatro**, e a razão é a mesma que já se via com um número mais
pequeno: a caixa de um critério traz uma referência de secção, uma versão ou uma
contagem de outra coisa, que a célula de evidência não tem razão nenhuma para
repetir. Entregar isto era entregar um *lint* que grita em três de cada quatro pares.

> **A primeira versão desta secção dizia 25%**, medido contra a **linha** inteira
> da tabela em vez da célula de evidência, e com outra extracção de inteiros. A
> revisão adversarial não o reproduziu, e tinha razão: eram dois predicados
> diferentes com o mesmo nome. Hoje o predicado está escrito no `medir.py` e o
> número sai de lá — e a devolução ficou **mais** fundamentada, não menos.

**O que falta para a fazer:** uma convenção declarada de que a célula de evidência
**restabelece** o número do critério, ou um campo legível por máquina por
critério. Credor: **o fundador**, pela mesma razão do §5.

**Dito sem rodeios:** o *lint* que este ticket entrega apanha o escape do KAM-082
e **não** apanha o que custou a fusão de ontem. Metade do pedido, com a outra
metade medida e devolvida.

---

## 7. Porque é que não está ligado a portão, e onde se liga

**Não está, e é deliberado.** Ligar uma verificação que trava fusões é alteração
de regra de bloqueio, pelos **dois** caminhos que esta casa já conhece:

- um ***job*** novo acrescenta um contexto exigido ao *ruleset* da `main` e ao
  agregador «gates do KAM-002», que hoje tem doze `needs`;
- uma **linha num alvo que já corre** muda o **critério** de um portão que já
  bloqueia: a partir desse momento o gate reprova árvores que antes aprovava.

É a fronteira que o KAM-080 respeitou ao entregar o `tools/obs_lint` sem portão.

**Para ligar, quando essa decisão for tomada, é uma linha** no alvo `ci-3`:

```make
	@$(PYTHON) -m lint_bloco --root $(ROOT) check
```

Nada mais: o alvo `bloco-lint` já corre o *lint* e o canário, pela ordem certa.
Registado como **lacuna 31** de [`ci.md`](ci.md). **Credor: o fundador.**

---

## 8. As dispensas, e porque não se corrigem aqui

As **30** divergências medidas estão em **oito** blocos, declaradas em
[`../ci/bloco-allow.yaml`](../ci/bloco-allow.yaml): KAM-031 (6), KAM-035 (6),
KAM-037 (4), KAM-075 (4), KAM-076 (3), KAM-171 (5), KAM-143 (1) e KAM-042 (1). *(2026-12-22: a do KAM-143 está paga — a caixa foi marcada com evidência e a dispensa saiu do `ci/bloco-allow.yaml`; ficam sete blocos declarados. A do KAM-171 desce de 5 para 1: quatro critérios foram marcados com evidência, e fica o critério 1.)* *(2026-12-22, KAM-031: saem as do KAM-035 e do KAM-075, pagas por inteiro; a do KAM-031 desce para 4, a do KAM-037 para 1 e a do KAM-076 para 1. Ficam cinco blocos declarados.)*

**Isto é dívida e não conformidade**, na mesma leitura que o
`ci/backlog-allow.yaml` escreve para si próprio.

**Não se corrigem neste PR** porque a caixa segue a tabela, e **a tabela é a
evidência daquele ticket e não deste**. Marcar as 30 caixas seria este ticket a
decidir, por oito outros, que a coluna de `Estado` deles está certa — e a
convenção que o manda fazer não está ratificada: é exactamente o que o §5 devolve.

A dispensa é por **bloco** e não por linha, de propósito. E cada entrada exige
`bloco`, `razao` e `credor` — uma dispensa sem credor é trabalho que ninguém
reclama.

**E há ensaios a prender as duas pontas:**
`test_sem_as_dispensas_a_arvore_real_da_achados` exige que, **sem** o ficheiro, a
árvore real dê achados; `test_nenhuma_dispensa_a_mais` recusa uma que já não seja
precisa; `test_cada_dispensa_e_de_um_bloco_que_existe` recusa um nome inventado.

---

## 9. Como se corre, e como se prova

```bash
export PYTHONPATH='tools;libs/py-core/src'      # `;` — Python do Windows
python -m lint_bloco --root . check              # 0 conforme, 1 achados, 2 nao verificou
python -m lint_bloco --root . canario            # as negativas mordem?
python tools/lint_bloco/medir.py                 # todos os numeros deste documento
python tools/lint_bloco/mutacao.py               # os ensaios mordem?
```

Pelo `Makefile`, quando houver `make`: `make bloco-lint`, que corre os dois
primeiros pela ordem certa.

**Os dois últimos são os instrumentos de prova, e estão no repositório porque a
primeira versão deste ticket os não tinha.** O `medir.py` produz os números; o
`mutacao.py` responde se os ensaios mordem, **com controlo** — corre a cópia sem
mutação primeiro, e para se ela não for verde, porque sem isso N vermelhos a
seguir podiam ser o mesmo defeito N vezes. (E não é hipotético: o controlo ficou
vermelho duas vezes a construí-lo, com `ModuleNotFoundError`, porque a cadeia de
importações é mais longa do que parece.)

---

## 10. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Novembro 2026 | Documento criado pelo **KAM-183**. O `tools/lint_bloco` com a regra `estado_contra_caixa` (par a par, não em contagem), canário com negativas e positivas, dois pisos de cobertura, e a cobertura na própria saída. **Entregue sem portão** (§7). Devolve com a medição: a regra do pedido tal como escrita, a regra estrutural e a regra dos números; e a unificação do vocabulário, que é canon. | Equipa KAMBÁ |
| 1.1 | Novembro 2026 | **A revisão adversarial deu 17 achados e todos se confirmaram contra a árvore.** Esta versão é a resposta. **Defeitos de código:** a coluna de assunto casava por sub-cadeia e a tabela `## Riscos do Epic` era lida como tabela de critérios em quatro blocos; o `\|` escapado deslocava a coluna de `Estado`; o casamento por prefixo nu dava `verde-azulado` como cumprido; e faltava `por cumprir` na lista que tem esse nome. **Cobertura:** reconhecer `\| CA \| Estado \| Evidência \|` levou os emparelhados de **53 para 81**, e a categoria «sem tabela com coluna `Estado`» deixou de ser falsa para 35 blocos. **Provas:** metade das mutações sobrevivia — entre elas o salto de cercas, a ordem das listas e o **valor** dos dois pisos —, uma assertiva estava desactivada com `if False` a esconder um defeito real, e a positiva da cerca não podia morder porque as caixas cercadas estavam fora das duas listas. **Números:** dez não se reproduziam, e a resposta não foi reescrevê-los mas **embarcar o instrumento** — `medir.py`, com os seis predicados escritos antes das contagens, e este documento passa a citar a saída dele; o `mutacao.py` entra pela mesma razão, com controlo. **E a espécie `ambigua` saiu**, porque a justificação dela não se verificava na medição. | Equipa KAMBÁ |
| 1.2 | Novembro 2026 | **KAM-182: o piso de emparelhados sobe de 41 para 42, e as três superfícies dele passam a dizer o mesmo.** O ensaio `test_os_pisos_valem_alguma_coisa` exige `piso >= medidos // 2`; duas secções de verificação fundiram entre o corte do ramo do KAM-182 e a medição dele — a do KAM-055 (PR `#146`) e a dele —, o `medidos` passou a **84** e `84 // 2` são 42. Medido nas duas pontas: com a `main` em `ca5cac55` são 83 e 41 bastava; com a `main` em `06b8aba2` são 84 e o ensaio falha com `41 not greater than or equal to 42`. **E emenda duas superfícies que estavam atrasadas desde o KAM-108:** este documento dizia `40` e o literal do `mutacao.py` também, pelo que a mutação do piso **não casava** e ficava verde por não ter mudado nada. Achado da revisão adversarial do KAM-182. O número não se sobe em antecipação — um piso acima do medido avermelha o portão sem defeito nenhum —, pelo que a folga volta a ser dois blocos. | Equipa KAMBÁ |
| 1.3 | Novembro 2026 | **KAM-184: o piso não sobe, e a terceira superfície dele ficou atrás duas vezes seguidas.** O 42 → 43 e o 43 → 44 foram pagos nas integrações do KAM-079 e do KAM-070, e **as duas** mexeram o `lint.py` e o `mutacao.py` e deixaram o §4 deste documento em **42** — o documento que manda mexer em três sítios ficou a ser o sítio esquecido, e a terceira vez que esta linha fica atrás do código (a primeira esteve em 40 desde o KAM-108). Medido na árvore desta integração, com a `main` em `77a579bd` e a secção de verificação do KAM-184 dentro: **89** emparelhados contra 88 na `main`, e `89 // 2` são 44 — pelo que o piso **fica** em 44 e o que faltava era só a prosa, dois valores atrás. O §4 passa a contar as quatro subidas **sem nomear quem as pagou**, como o `lint.py` já faz: quem paga a emenda é um dado sobre a ordem de fusão e não sobre o corpus. **E fica escrito porque é que ela volta a ficar atrás:** nenhum portão compara este número com a constante que ele cita, e ligar essa comparação é do KAM-183. | Equipa KAMBÁ |
| 1.4 | Novembro 2026 | **KAM-186: esta linha volta a dizer o que o código diz, e o piso fica em 50.** O §4 estava em **44** com o código em **49** (o KAM-083, o KAM-090 e o KAM-073 mexeram o `lint.py` e o `mutacao.py` e deixaram esta linha atrás): a terceira superfície ficou atrás outra vez. O KAM-186 funde depois deles, e o número que leva é o da fila — **50**, contando com quem funde antes. | Equipa KAMBÁ |
| 1.5 | Novembro 2026 | **KAM-233: esta linha volta a dizer o que o código diz, e o piso fica em 90.** Medido na árvore da integração com a `main` em `fec6fdce`: **181** emparelhados (180 na `main`, mais a secção de verificação do KAM-233), e `181 // 2` são 90 — o 89 → 90 já o pagou a integração anterior a esta. O §4 estava em **50** desde o KAM-186, com o código já em 89: a terceira superfície ficou atrás outra vez, pela razão escrita na 1.3. | Equipa KAMBÁ |
| 1.6 | Novembro 2026 | **KAM-244: o piso fica em 91, e esta linha volta a dizer o que o código diz.** Medido na árvore da integração com a `main` em `3054739c`: **183** emparelhados (182 na `main`, mais a secção de verificação do KAM-244), e `183 // 2` são 91 — o 90 → 91 já o pagou o KAM-208 no `lint.py` e no `mutacao.py`, e deixou o §4 em 90: a terceira superfície ficou atrás outra vez, pela razão escrita na 1.3. O bloco seguinte sobe-o para 92. | Equipa KAMBÁ |
| 1.7 | Novembro 2026 | **KAM-247: o piso sobe para 92, nas três superfícies.** Medido na árvore da integração com a `main` em `b5529017`: **184** emparelhados (183 na `main`, mais a secção de verificação do KAM-247), e `184 // 2` são 92. | Equipa KAMBÁ |
| 1.8 | Novembro 2026 | **KAM-242: o piso fica em 92, e as três superfícies dizem-no.** Medido na árvore da integração com a `main` em `a87c2e72`: **185** emparelhados (184 na `main`, mais a secção de verificação do KAM-242), e `185 // 2` são 92 — o 91 → 92 já o pagou o KAM-247 no `lint.py`, no `mutacao.py` e no §4. O bloco seguinte sobe-o para 93. Número **provisório**: renumera-se na integração. | Equipa KAMBÁ |
| 1.9 | Novembro 2026 | **KAM-209: o piso fica em 93, e as três superfícies dizem-no.** Medido na árvore da integração com a `main` em `d7445570`: **187** emparelhados (186 na `main`, mais a secção de verificação do KAM-209), e `187 // 2` são 93 — o 92 → 93 já o pagou o KAM-241 no `lint.py` e no `mutacao.py`, e deixou o §4 em 92: a terceira superfície ficou atrás outra vez, e esta linha repõe-na. Escrita como 1.7 e renumerada na integração, depois do KAM-247 e do KAM-242. O bloco seguinte sobe-o para 94. | Equipa KAMBÁ |
| 1.10 | Novembro 2026 | **KAM-243: o piso sobe para 94, nas três superfícies.** Medido na árvore da integração com a `main` em `b3697872`: **188** emparelhados (187 na `main`, mais a secção de verificação do KAM-243; o bloco do KAM-252 nasce sem ela), e `188 // 2` são 94. Sobe no `lint.py`, no literal do `mutacao.py` e no §4 desta nota, e serve até aos 189. Escrita como 1.7 e renumerada na integração, depois do KAM-247, do KAM-242 e do KAM-209. Número **provisório**: renumera-se na integração. | Equipa KAMBÁ |
| 1.11 | Novembro 2026 | **KAM-245: o piso fica em 94, e as três superfícies dizem-no.** Escrita como 1.7 e renumerada na integração, depois do KAM-247, do KAM-242, do KAM-209 e do KAM-243. Medido na árvore da integração com a `main` em `fbb909d0`: **189** emparelhados (188 na `main`, mais a secção de verificação do KAM-245), e `189 // 2` são 94 — o 93 → 94 já o pagou o KAM-243. O bloco seguinte sobe-o para 95. | Equipa KAMBÁ |
| 1.12 | Novembro 2026 | **KAM-240: o piso sobe para 95, nas três superfícies.** Escrita como 1.10 e renumerada na integração, depois do KAM-243 e do KAM-245. Medido na árvore da integração com a `main` em `dbab7bca`: **190** emparelhados (189 na `main`, mais a secção de verificação do KAM-240), e `190 // 2` são 95. Número **provisório**: renumera-se na integração. | Equipa KAMBÁ |
| 1.13 | Novembro 2026 | **KAM-239: o piso fica em 95, e as três superfícies dizem-no.** Medido na árvore da integração com a `main` em `a399191c`: **191** emparelhados (190 na `main`, mais a secção de verificação do KAM-239; o bloco do KAM-254 nasce sem ela), e `191 // 2` são 95 — o 94 → 95 já o pagou o KAM-240. O `lint.py` e o `mutacao.py` ganham a nota, e o §4 desta nota o número medido. O bloco seguinte a ganhar a verificação sobe-o para 96. | Equipa KAMBÁ |
| 1.14 | Novembro 2026 | **KAM-246: o piso sobe para 97, e as três superfícies voltam a dizê-lo.** Escrita como 1.7 e renumerada na integração, depois do KAM-247 ao KAM-127 e do KAM-251. Medido na árvore da integração com a `main` em `fd5e5d1a`: **194** emparelhados (193 na `main`, com o KAM-251; mais a secção de verificação do KAM-246; os blocos do KAM-255 e do KAM-256 nascem sem ela), e `194 // 2` são 97. O 95 → 96 pagou-o o KAM-127 só no `lint.py`: o literal do `mutacao.py` e o §4 desta nota ficaram em 95, e a mutação do piso não se aplicava. Os três passam a 97 aqui. Serve até aos 195. | Equipa KAMBÁ |
| 1.15 | Novembro 2026 | **KAM-249: o piso fica em 97, e as três superfícies dizem-no.** Medido na árvore da integração com a `main` em `e17b72d4`: **195** emparelhados (194 na `main`, depois do KAM-246, mais a secção de verificação do KAM-249; o bloco do KAM-257 nasce sem ela), e `195 // 2` são 97. O `lint.py` ganha a nota, e o §4 desta nota o número medido; o `mutacao.py` já dizia 97. O bloco seguinte a ganhar a verificação sobe-o para 98. | Equipa KAMBÁ |
| 1.16 | Novembro 2026 | **KAM-250: o piso sobe para 98, nas três superfícies.** Escrita como 1.14 e renumerada na integração, depois do KAM-246 e do KAM-249. Medido na árvore da integração com a `main` em `41103bc0`: **196** emparelhados (195 na `main`, mais a secção de verificação do KAM-250), e `196 // 2` são 98. | Equipa KAMBÁ |
| 1.17 | Novembro 2026 | **KAM-253: o piso fica em 98, e as três superfícies dizem-no.** Escrita como 1.14 e renumerada na integração, depois do KAM-246, do KAM-249 e do KAM-250. Medido na árvore da integração com a `main` em `e6a6ea97`: **197** emparelhados (196 na `main`, mais a secção de verificação do KAM-253), e `197 // 2` são 98 — o 97 → 98 já o pagou o KAM-250. O `lint.py` e o `mutacao.py` ganham a nota, e o §4 desta nota o número medido. O bloco seguinte a ganhar a verificação sobe-o para 99. | Equipa KAMBÁ |
| 1.18 | Novembro 2026 | **KAM-258: um ensaio compara as três superfícies do piso, e o piso sobe para 99.** Escrita como 1.15 e renumerada na integração, depois do KAM-249, do KAM-250 e do KAM-253; o ticket abriu como KAM-257. O `tools/lint_bloco/tests/test_mutacao.py`, na suite que o gate 4 já corre, fica vermelho se o literal do `mutacao.py` ou a frase «Dois pisos» do §4 divergirem das constantes do `lint.py`, se o `velho` de uma mutação deixar de estar **uma** vez, e em código, no seu ficheiro, e se um piso novo do `lint.py` não tiver mutação. As cópias da varredura deixam esse ensaio de fora (`FORA_DAS_COPIAS`): com ele lá dentro, matava as vinte mutações por construção, e medido assim o M10 e o M11 apareciam como «morta». O §4 passa a dizer o piso **uma** vez, na forma que o ensaio lê, e a frase «Dois pisos» deixa os **50** que dizia com o código em 98. Medido na árvore da integração com a `main` em `944c4b5f`: **198** emparelhados (197 na `main`, depois do KAM-253, mais a secção de verificação do KAM-258), e `198 // 2` são 99. Sobe no `lint.py`, no literal do `mutacao.py` e na frase «Dois pisos», e serve até aos 199. Nenhum *job*, alvo do `Makefile` nem ficheiro do `.github/` muda: a suite do `lint_bloco` ganha um ensaio, como qualquer ticket que acrescenta ensaios à sua. | Equipa KAMBÁ |
| 1.19 | Novembro 2026 | **KAM-254: o piso sobe para 100, nas três superfícies.** Escrita como 1.14 e renumerada na integração, depois do KAM-246, do KAM-249, do KAM-250, do KAM-253 e do KAM-258. Medido na árvore da integração com a `main` em `ee545cc9`: **200** emparelhados (199 na `main`, depois do KAM-256, mais a secção de verificação do KAM-254), e `200 // 2` são 100. O `lint.py` e o `mutacao.py` ganham a nota, e a frase «Dois pisos» o número novo. | Equipa KAMBÁ |
| 1.20 | Novembro 2026 | **KAM-259: o piso sobe para 101, nas três superfícies.** Medido na árvore da integração com a `main` em `cedfb1e4`: **202** emparelhados (201 na `main`, depois do KAM-260, mais a secção de verificação do KAM-259), e `202 // 2` são 101. O `lint.py` ganha a nota, o `mutacao.py` o literal, e a frase «Dois pisos» o número novo. | Equipa KAMBÁ |
| 1.21 | Novembro 2026 | **KAM-264: o piso sobe para 102, nas três superfícies.** Medido na árvore do ramo sobre a `main` em `4a12fad5`: **204** emparelhados (203 na `main`, mais a secção de verificação do KAM-264), e `204 // 2` são 102. O `lint.py` ganha a nota, o `mutacao.py` o literal, e a frase «Dois pisos» o número novo. | Equipa KAMBÁ |
| 1.22 | Novembro 2026 | **KAM-266: o piso sobe para 103, nas três superfícies.** Medido na árvore da integração com a `main` em `cf14541e`: **206** emparelhados (205 na `main`, depois do KAM-265, mais a secção de verificação do KAM-266), e `206 // 2` são 103. O `lint.py` ganha a nota, o `mutacao.py` o literal, e a frase «Dois pisos» o número novo. | Equipa KAMBÁ |
| 1.23 | Dezembro 2026 | **KAM-283: o piso sobe para 104, nas três superfícies.** Medido na árvore do ramo sobre a `main` em `f9c789c7`: **208** emparelhados (207 na `main`, mais a secção de verificação do KAM-283), e `208 // 2` são 104. O `lint.py` ganha a nota, o `mutacao.py` o literal, e a frase «Dois pisos» o número novo. | Equipa KAMBÁ |
| 1.24 | Dezembro 2026 | **KAM-282: o piso fica em 104.** Medido na árvore da integração com a `main` em `80d5dde9`: **209** emparelhados (208 na `main`, depois do KAM-283, mais a secção de verificação do KAM-282), e `209 // 2` são 104. O `lint.py` ganha a nota; o literal e a frase «Dois pisos» não mudam. | Equipa KAMBÁ |
| 1.25 | Dezembro 2026 | **KAM-270: o piso sobe para 105, nas três superfícies.** Medido na árvore da integração com a `main` em `b6f75876`: **210** emparelhados (209 na `main`, depois do KAM-282, mais a secção de verificação do KAM-270), e `210 // 2` são 105. O `lint.py` ganha a nota, o `mutacao.py` o literal, e a frase «Dois pisos» o número novo. | Equipa KAMBÁ |
| 1.26 | Dezembro 2026 | **KAM-273: o piso fica em 105.** Medido na árvore da integração com a `main` em `0b47a606`: **211** emparelhados (210 na `main`, depois do KAM-270, mais a secção de verificação do KAM-273), e `211 // 2` são 105. O `lint.py` ganha a nota; o literal e a frase «Dois pisos» não mudam. | Equipa KAMBÁ |
| 1.27 | Dezembro 2026 | **KAM-274: o piso sobe para 106, nas três superfícies.** Medido na árvore da integração com a `main` em `f07aa5bb`: **212** emparelhados (211 na `main`, depois do KAM-273, mais a secção de verificação do KAM-274), e `212 // 2` são 106. O `lint.py` ganha a nota, o `mutacao.py` o literal, e a frase «Dois pisos» o número novo. | Equipa KAMBÁ |
| 1.28 | Dezembro 2026 | **KAM-277: o piso fica em 106.** Medido na árvore da integração com a `main` em `6f66b274`: **213** emparelhados (212 na `main`, depois do KAM-274, mais a secção de verificação do KAM-277), e `213 // 2` são 106. O `lint.py` ganha a nota; o literal e a frase «Dois pisos» não mudam. | Equipa KAMBÁ |
| 1.29 | Dezembro 2026 | **KAM-272: o piso sobe para 107, nas três superfícies.** Medido na árvore da integração com a `main` em `1e3a339e`: **214** emparelhados (213 na `main`, depois do KAM-277 e dos tickets do #303, que não trazem verificação, mais a secção de verificação do KAM-272), e `214 // 2` são 107. O `lint.py` ganha a nota, o `mutacao.py` o literal, e a frase «Dois pisos» o número novo. | Equipa KAMBÁ |
| 1.30 | Dezembro 2026 | **KAM-275: o piso fica em 107.** Medido na árvore da integração com a `main` em `a9871831`: **215** emparelhados (214 na `main`, depois do KAM-272, mais a secção de verificação do KAM-275), e `215 // 2` são 107. O `lint.py` ganha a nota; o literal e a frase «Dois pisos» não mudam. | Equipa KAMBÁ |
| 1.31 | Dezembro 2026 | **KAM-276: o piso sobe para 108, nas três superfícies.** Medido na árvore do ramo sobre a `main` em `790417e3`: **216** emparelhados (215 na `main`, depois do KAM-275, mais a secção de verificação do KAM-276), e `216 // 2` são 108. O `lint.py` ganha a nota, o `mutacao.py` o literal, e a frase «Dois pisos» o número novo. Renumera-se na integração se outro PR com verificação fundir antes. | Equipa KAMBÁ |
| 1.32 | Dezembro 2026 | **KAM-271: o piso fica em 108.** Medido na árvore da integração com a `main` em `70eb0c14`: **217** emparelhados (216 na `main`, depois do KAM-276, mais a secção de verificação do KAM-271), e `217 // 2` são 108. O `lint.py` ganha a nota; o literal e a frase «Dois pisos» não mudam. | Equipa KAMBÁ |
| 1.33 | Dezembro 2026 | **KAM-294: o piso sobe para 109, nas três superfícies.** Medido na árvore da integração com a `main` em `f6a4a617`: **218** emparelhados (217 na `main`, depois do KAM-271, mais a secção de verificação do KAM-294), e `218 // 2` são 109. O `lint.py` ganha a nota, o `mutacao.py` o literal, e a frase «Dois pisos» o número novo. | Equipa KAMBÁ |
| 1.34 | Dezembro 2026 | **KAM-280: o piso sobe para 110, nas três superfícies.** Medido na árvore da integração com a `main` em `a662890c` e a cabeça do KAM-279 (`bc5436ca`): **220** emparelhados (219 com a secção de verificação do KAM-279, mais a do KAM-280), e `220 // 2` são 110. O `lint.py` ganha a nota; a frase «Dois pisos» e o literal do `mutacao.py` passam a 110. | Equipa KAMBÁ |
| 1.35 | Dezembro 2026 | **KAM-278: o piso fica em 110.** Escrita como 1.34 e renumerada na integração, depois do KAM-279 e do KAM-280. Medido na árvore da integração com a `main` em `c805e1d2`: **221** emparelhados (220 na `main`, depois do KAM-280, mais a secção de verificação do KAM-278), e `221 // 2` são 110. O `lint.py` ganha a nota; o literal e a frase «Dois pisos» não mudam. | Equipa KAMBÁ |
| 1.36 | Dezembro 2026 | **KAM-281: o piso sobe para 111, nas três superfícies.** Medido na árvore da integração com a `main` em `c8fe47ef`: **222** emparelhados (221 na `main`, depois do KAM-278, mais a secção de verificação do KAM-281), e `222 // 2` são 111. O `lint.py` ganha a nota; a frase «Dois pisos» e o literal do `mutacao.py` passam a 111. | Equipa KAMBÁ |
| 1.37 | Dezembro 2026 | **KAM-290: o piso sobe para 112, nas três superfícies.** Medido na árvore da integração com a `main` em `9848a59e` e a cabeça do KAM-287 (`683f7f21`): **224** emparelhados (223 com o KAM-287, mais a secção de verificação do KAM-290), e `224 // 2` são 112. O `lint.py` ganha a nota; a frase «Dois pisos» e o literal do `mutacao.py` passam a 112. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.38 | Dezembro 2026 | **KAM-285: o piso fica em 112.** Medido na árvore da integração com a `main` em `9848a59e` e a cabeça do KAM-290 (`611cfce3`, com o KAM-287): **225** emparelhados (224 com o KAM-287 e o KAM-290, mais a secção de verificação do KAM-285), e `225 // 2` são 112. O `lint.py` ganha a nota; o literal e a frase «Dois pisos» não mudam. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.39 | Dezembro 2026 | **KAM-286: o piso sobe para 113, nas três superfícies.** Medido na árvore da integração com a `main` em `83733fd4` (o KAM-287, o KAM-290 e o KAM-285 fundidos): **226** emparelhados (225 na `main`, mais a secção de verificação do KAM-286), e `226 // 2` são 113. O `lint.py` ganha a nota, o `mutacao.py` o literal, e a frase «Dois pisos» o número novo. | Equipa KAMBÁ |
| 1.40 | Dezembro 2026 | **KAM-291: o piso fica em 113.** Medido na árvore da integração com a `main` em `b2de6516` (o KAM-286 fundido): **227** emparelhados (226 na `main`, mais a secção de verificação do KAM-291), e `227 // 2` são 113. O `lint.py` ganha a nota; o literal e a frase «Dois pisos» não mudam. | Equipa KAMBÁ |
| 1.41 | Dezembro 2026 | **KAM-289: o piso sobe para 114, nas três superfícies.** Medido na árvore da integração com a `main` em `83601a65` (com o KAM-286 e o KAM-291): **228** emparelhados (227 na `main`, mais a secção de verificação do KAM-289), e `228 // 2` são 114. O `lint.py` ganha a nota; a frase «Dois pisos» e o literal do `mutacao.py` passam a 114. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.42 | Dezembro 2026 | **KAM-288: o piso fica em 114.** Escrita como 1.40 e renumerada na integração, depois do KAM-291 e do KAM-289. Medido na árvore da integração com a `main` em `af5bea6d` (o KAM-291 e o KAM-289 fundidos): **229** emparelhados (228 na `main`, mais a secção de verificação do KAM-288), e `229 // 2` são 114. O `lint.py` ganha a nota; o literal e a frase «Dois pisos» não mudam. | Equipa KAMBÁ |
| 1.43 | Dezembro 2026 | **KAM-293: o piso sobe para 115, nas três superfícies.** Escrita como 1.39 e renumerada na integração, depois do KAM-286, do KAM-291, do KAM-289 e do KAM-288. Medido na árvore da integração com a `main` em `d85d4735` (o KAM-288 fundido): **230** emparelhados (229 na `main`, mais a secção de verificação do KAM-293), e `230 // 2` são 115. O `lint.py` ganha a nota; a frase «Dois pisos» e o literal do `mutacao.py` passam a 115. | Equipa KAMBÁ |
| 1.44 | Dezembro 2026 | **KAM-292: o piso fica em 115.** Escrita como 1.42 e renumerada na integração, depois do KAM-288 e do KAM-293. Medido na árvore da integração com a `main` em `f73f991a` e a cabeça do KAM-293 (`9e76bc39`): **231** emparelhados (230 com o KAM-288 e o KAM-293, mais a secção de verificação do KAM-292), e `231 // 2` são 115. O `lint.py` e o `mutacao.py` ganham a nota; o literal e a frase «Dois pisos» não mudam. | Equipa KAMBÁ |
| 1.45 | Dezembro 2026 | **KAM-296: o piso sobe para 116, nas três superfícies.** Medido na árvore da integração com a `main` em `e0cc5eb2` (o KAM-292 fundido): **232** emparelhados (231 na `main`, mais a secção de verificação do KAM-296), e `232 // 2` são 116. O `lint.py` ganha a nota; a frase «Dois pisos» e o literal do `mutacao.py` passam a 116. Número provisório: renumera-se na integração. | Equipa KAMBÁ |
| 1.46 | Dezembro 2026 | **KAM-300: o piso fica em 116.** Escrita como 1.45 e renumerada na integração, depois do KAM-296. Medido na árvore da integração com a `main` em `85b604fa` (o KAM-296 fundido): **233** emparelhados (232 na `main`, mais a secção de verificação do KAM-300), e `233 // 2` são 116. O `lint.py` e o `mutacao.py` ganham a nota; o valor não muda, e o 234.º pede 117. | Equipa KAMBÁ |
| 1.47 | Dezembro 2026 | **KAM-295: o piso sobe para 117, nas três superfícies.** Escrita como 1.45 e renumerada na integração, depois do KAM-296 e do KAM-300. Medido na árvore da integração com a `main` em `a5a8a1c1` (o KAM-300 fundido): **234** emparelhados (233 na `main`, mais a secção de verificação do KAM-295), e `234 // 2` são 117. O `lint.py` ganha a nota; a frase «Dois pisos» e o literal do `mutacao.py` passam a 117. | Equipa KAMBÁ |
| 1.48 | Dezembro 2026 | **KAM-297: o piso fica em 117.** Escrita como 1.45 e renumerada na integração, depois do KAM-296, do KAM-300 e do KAM-295. Medido na árvore da integração com a `main` em `184a1049` (o KAM-295 fundido): **235** emparelhados (234 na `main`, mais a secção de verificação do KAM-297), e `235 // 2` são 117. O `lint.py` e o `mutacao.py` ganham a nota; o literal e a frase «Dois pisos» não mudam, e o 236.º pede 118. | Equipa KAMBÁ |
| 1.49 | Dezembro 2026 | **KAM-298: o piso sobe para 118, nas três superfícies.** Escrita como 1.45 e renumerada na integração, depois do KAM-296, do KAM-300, do KAM-295 e do KAM-297. Medido na árvore da integração com a `main` em `3a276c67` (o KAM-297 fundido): **236** emparelhados (235 na `main`, mais a secção de verificação do KAM-298), e `236 // 2` são 118. O `lint.py` ganha a nota; a frase «Dois pisos» e o literal do `mutacao.py` passam a 118. | Equipa KAMBÁ |
| 1.50 | Dezembro 2026 | **KAM-301: o piso fica em 118.** Escrita como 1.48 e renumerada na integração, depois do KAM-297 e do KAM-298. Medido na árvore da integração com a `main` em `e9a3f36a` (o KAM-298 fundido): **237** emparelhados (236 na `main`, mais a secção de verificação do KAM-301), e `237 // 2` são 118. O `lint.py` e o `mutacao.py` ganham a nota; o literal e a frase «Dois pisos» não mudam, e o 238.º pede 119. | Equipa KAMBÁ |
| 1.51 | Dezembro 2026 | **KAM-299: o piso sobe para 119, nas três superfícies.** Escrita como 1.48 e renumerada na integração, depois do KAM-297, do KAM-298 e do KAM-301. Medido na árvore da integração com a `main` em `b1d7adc8` (o KAM-301 fundido): **238** emparelhados (237 na `main`, mais a secção de verificação do KAM-299), e `238 // 2` são 119. O `lint.py` ganha a nota; a frase «Dois pisos» e o literal do `mutacao.py` passam a 119. | Equipa KAMBÁ |
| 1.52 | Dezembro 2026 | **KAM-284: o piso sobe para 120, nas três superfícies.** Medido na `main` em `12cbecec` (o #339 do KAM-257 e o #337 do KAM-284 fundidos, por esta ordem): **240** emparelhados, um por cada secção de verificação nova, e `240 // 2` são 120. O #337 fundiu com o piso em 119, e o `test_os_pisos_valem_alguma_coisa` ficou vermelho na `main`; este acerto vem a seguir. O `lint.py` ganha a nota; a frase «Dois pisos» e o literal do `mutacao.py` passam a 120. | Equipa KAMBÁ |
| 1.53 | Dezembro 2026 | **KAM-252: o piso fica em 120.** Escrita como 1.52 e renumerada na integração, depois do KAM-284. Medido na árvore da integração com a `main` em `72ec81a7` (o #340 fundido): **241** emparelhados (240 na `main`, mais a secção de verificação do KAM-252), e `241 // 2` são 120. O `lint.py` e o `mutacao.py` ganham a nota; o literal e a frase «Dois pisos» não mudam, e o 242.º pede 121. | Equipa KAMBÁ |
| 1.54 | Dezembro 2026 | **KAM-255: o piso sobe para 121, nas três superfícies.** Escrita como 1.53 e renumerada na integração, depois do KAM-252. Medido na árvore da integração com a `main` em `cf58669b` (o #346 do KAM-252 fundido): **242** emparelhados (241 na `main`, mais a secção de verificação do KAM-255), e `242 // 2` são 121. O `lint.py`, o `mutacao.py` e este §4 sobem juntos; serve até aos 243. | Equipa KAMBÁ |
| 1.55 | Dezembro 2026 | **KAM-303: o piso fica em 121.** Escrita como 1.53, renumerada para 1.54 depois do KAM-252 e para 1.55 na integração, depois do KAM-255. Medido na árvore da integração com a `main` em `f55d73b7` (o #348 do KAM-255 fundido): **243** emparelhados (242 na `main`, mais a secção de verificação do KAM-303), e `243 // 2` são 121. O `lint.py` e o `mutacao.py` ganham a nota; o literal e a frase «Dois pisos» não mudam. O 121 serve até aos 243, e o 244.º pede 122. | Equipa KAMBÁ |
| 1.56 | Dezembro 2026 | **KAM-305: o piso sobe para 122, nas três superfícies.** Escrita como 1.54, renumerada para 1.55 depois do KAM-255 e para 1.56 na integração, depois do KAM-303. Medido na árvore da integração com a `main` em `c9902425` (o #349 do KAM-303 fundido): **244** emparelhados (243 na `main`, mais a secção de verificação do KAM-305), e `244 // 2` são 122. O `lint.py`, o `mutacao.py` e este §4 sobem juntos; serve até aos 245. | Equipa KAMBÁ |
| 1.57 | Dezembro 2026 | **KAM-306: o piso fica em 123.** O KAM-309 (#343) já o subiu para 123, com 246 emparelhados. Medido na árvore da integração com a `main` em `2afc17a9`: **247** emparelhados (246 na `main`, mais a secção de verificação do KAM-306), e `247 // 2` são 123. O `lint.py` e o `mutacao.py` ganham a nota; o literal e a frase «Dois pisos» não mudam, e o 248.º pede 124. | Equipa KAMBÁ |
| 1.58 | Dezembro 2026 | **KAM-302: o piso sobe para 124, nas três superfícies.** Escrita como 1.52 e renumerada na integração, depois do KAM-252, do KAM-255, do KAM-303, do KAM-305, do KAM-263, do KAM-309 e do KAM-306. Medido na árvore da integração com a `main` em `e9447823` (o #344 do KAM-306 fundido): **248** emparelhados (247 na `main`, mais a secção de verificação do KAM-302), e `248 // 2` são 124. O `lint.py` ganha a nota; a frase «Dois pisos» e o literal do `mutacao.py` passam a 124. | Equipa KAMBÁ |
| 1.59 | Dezembro 2026 | **KAM-307: o piso sobe para 125, nas três superfícies.** Medido na árvore da integração com a `main` em `36ffdb1d` (o #350 do KAM-310 fundido): **250** emparelhados (249 na `main`, mais a secção de verificação do KAM-307), e `250 // 2` são 125. O `lint.py`, o `mutacao.py` e este §4 sobem juntos; serve até aos 251. | Equipa KAMBÁ |
| 1.60 | Dezembro 2026 | **KAM-304: o piso fica em 125.** O KAM-307 (#345) já o subiu para 125, com 250 emparelhados. Escrita como 1.59 e renumerada na integração, depois do KAM-307. Medido na árvore da integração com a `main` em `3725694a`: **251** emparelhados (250 na `main`, mais a secção de verificação do KAM-304), e `251 // 2` são 125. O `lint.py` e o `mutacao.py` ganham a nota; o literal e a frase «Dois pisos» não mudam, e o 252.º pede 126. | Equipa KAMBÁ |
| 1.61 | Dezembro 2026 | **KAM-311: o piso sobe para 126, nas três superfícies.** Medido na árvore da integração com a `main` em `880e388d` (o #352 do KAM-304 fundido): **252** emparelhados (251 na `main`, mais a secção de verificação do KAM-311), e `252 // 2` são 126. O `lint.py`, o `mutacao.py` e este §4 sobem juntos; serve até aos 253. | Equipa KAMBÁ |
| 1.62 | Dezembro 2026 | **KAM-308: o piso fica em 126.** O KAM-311 (#356) já o subiu para 126, com 252 emparelhados. Escrita como 1.58 e renumerada na integração, depois do KAM-302, do KAM-310, do KAM-307, do KAM-304 e do KAM-311. Medido na árvore da integração com a `main` em `ddde0ed2`: **253** emparelhados (252 na `main`, mais a secção de verificação do KAM-308), e `253 // 2` são 126. O `lint.py` ganha a nota; o literal do `mutacao.py` e a frase «Dois pisos» não mudam, e o 254.º pede 127. | Equipa KAMBÁ |
| 1.63 | Dezembro 2026 | **KAM-267: o piso sobe para 127, nas três superfícies.** Escrita como 1.62 e renumerada na integração, depois do KAM-308. Medido na árvore da integração com a `main` em `9f9c87e6` (o #353 do KAM-308 fundido): **254** emparelhados (253 na `main`, mais a secção de verificação do KAM-267, fechado como substituído e com as nove células em `não aplicável`), e `254 // 2` são 127. O `lint.py`, o `mutacao.py` e este §4 sobem juntos; serve até aos 255. | Equipa KAMBÁ |
| 1.64 | Dezembro 2026 | **KAM-312: o piso fica em 127.** O KAM-267 (#358) já o subiu para 127, com 254 emparelhados. Medido na árvore da integração com a `main` em `d892f3fe`: **255** emparelhados (254 na `main`, mais a secção de verificação do KAM-312), e `255 // 2` são 127. Só a nota no `lint.py` e no `mutacao.py`; serve até aos 255. | Equipa KAMBÁ |
| 1.65 | Dezembro 2026 | **KAM-313: o piso sobe para 128, nas três superfícies.** Medido na árvore da integração com a `main` em `85d80c16` (o #351 fundido): **256** emparelhados (255 na `main`, mais a secção de verificação do KAM-313), e `256 // 2` são 128. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ |
| 1.66 | Dezembro 2026 | **KAM-314, KAM-315 e KAM-316: o piso sobe para 129, nas três superfícies.** Os três fundem num só PR. Medido na árvore da integração com a `main` em `4613d221` (o #361 do KAM-313 fundido): **259** emparelhados (256 na `main`, mais as três secções de verificação), e `259 // 2` são 129. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ |
| 1.67 | Dezembro 2026 | **KAM-317: o piso sobe para 130, nas três superfícies.** Medido na árvore da integração com a `main` em `540068bf` (o #362 do KAM-314 ao KAM-316 fundido): **260** emparelhados (259 na `main`, mais a secção de verificação do KAM-317), e `260 // 2` são 130. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ |
| 1.68 | Dezembro 2026 | **KAM-318: o piso fica em 130, nas três superfícies.** Medido na árvore da integração com a `main` em `5b069737` (o #365 do KAM-317 fundido): **261** emparelhados (260 na `main`, mais a secção de verificação do KAM-318), e `261 // 2` são 130. O literal não muda; o 262.º pede 131. | Equipa KAMBÁ |
| 1.69 | Dezembro 2026 | **KAM-320: o piso sobe para 131, nas três superfícies.** Medido na árvore da integração com a `main` em `449763e9` (o #366 do KAM-318 fundido): **262** emparelhados (261 na `main`, mais a secção de verificação do KAM-320), e `262 // 2` são 131. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ |
| 1.70 | Dezembro 2026 | **KAM-322: o piso sobe para 132, nas três superfícies.** Medido na árvore do ramo sobre a `main` em `0c6c54b7` (o #369 fundido): **264** emparelhados (263 na `main`, com a secção de verificação do KAM-321, mais a do KAM-322), e `264 // 2` são 132. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. Renumera-se na integração se outro PR com verificação fundir antes. | Equipa KAMBÁ |
| 1.71 | Dezembro 2026 | **KAM-319: o piso sobe para 133, nas três superfícies.** Medido na árvore do ramo sobre a `main` em `95d8c373`: **266** emparelhados (265 na `main`, mais a secção de verificação do KAM-319), e `266 // 2` são 133. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. Renumera-se na integração se outro PR com verificação fundir antes. | Equipa KAMBÁ |
| 1.72 | Dezembro 2026 | **KAM-323 e KAM-324: o piso sobe para 134, nas três superfícies.** Medido na árvore do ramo sobre a `main` em `868cecb1`: **268** emparelhados (266 na `main`, mais as secções de verificação dos dois blocos, que fundiram sem ela); `268 // 2` são 134. | Equipa KAMBÁ |
| 1.73 | Dezembro 2026 | **KAM-327: o piso sobe para 135, nas três superfícies.** Medido na árvore do ramo sobre a `main` em `dff2c92b`: **270** emparelhados (269 na `main`, com o KAM-102 do #380, mais a secção de verificação do KAM-327); `270 // 2` são 135. | Equipa KAMBÁ |
| 1.74 | Dezembro 2026 | **KAM-331: o piso sobe para 136, nas três superfícies.** Medido na árvore do ramo sobre a `main` em `bf45d3af`: **272** emparelhados (271 na `main`, mais o bloco do KAM-331), e `272 // 2` são 136. | Equipa KAMBÁ |
| 1.75 | Dezembro 2026 | **KAM-329: o piso sobe para 137, nas três superfícies.** Medido na árvore do ramo sobre a `main` em `1bbd8726`: **274** emparelhados, e `274 // 2` são 137. | Equipa KAMBÁ |
| 1.76 | Dezembro 2026 | **KAM-328: o piso sobe para 138, nas três superfícies.** Medido na árvore da integração com a `main` em `15567b49`: **276** emparelhados (a `main`, com o KAM-329 e o KAM-334, mais o bloco do KAM-328, que ganha a secção de verificação), e `276 // 2` são 138. | Equipa KAMBÁ |
| 1.77 | Dezembro 2026 | Escrita como 1.77; renumera-se na integração se outra fundir antes. **KAM-336: o piso sobe para 139, nas três superfícies.** Medido na árvore da fusão com a `main` em `4990d38f`: **278** emparelhados (277 na `main`, com o #389, mais o bloco do KAM-336, que ganha a secção de verificação), e `278 // 2` são 139. | Equipa KAMBÁ |
| 1.78 | Dezembro 2026 | KAM-335: o agregador «gates do KAM-002» passa a ter **doze** `needs`, com o gate 5 ligado por decisão do fundador de 2026-12-10. Só a contagem do §«o que ligar custa» muda; o piso não | Equipa KAMBÁ |
| 1.79 | Dezembro 2026 | Escrita como 1.79; renumera-se na integração se outra fundir antes. **KAM-332: o piso sobe para 140, nas três superfícies, com o bloco do KAM-332**, que ganha a secção de verificação. Medido na árvore da integração com a `main` em `de457ef5`: **280** emparelhados, e `280 // 2` são 140. | Equipa KAMBÁ |
| 1.80 | Dezembro 2026 | **KAM-341: o piso sobe para 141, nas três superfícies, com o bloco do KAM-341**, que tem a secção de verificação. Medido na árvore da integração com a `main` em `1602f248` (com o KAM-340): **282** emparelhados, e `282 // 2` são 141. | Equipa KAMBÁ |
| 1.81 | Dezembro 2026 | **KAM-344: o piso sobe para 142, nas três superfícies.** Medido na árvore da integração com a `main` em `83fa5846` (com o KAM-343): **284** emparelhados, e `284 // 2` são 142. | Equipa KAMBÁ |
| 1.82 | Dezembro 2026 | **KAM-345: o piso sobe para 143, nas três superfícies.** Escrita como 1.82; renumera-se na integração se outra fundir antes. Medido sobre a `publico/main` em `2399874a`: **286** emparelhados, com a secção de verificação do KAM-345, e `286 // 2` são 143. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ |
| 1.83 | Dezembro 2026 | **KAM-347 a KAM-350: o piso sobe para 145, nas três superfícies.** Medido sobre a fusão com a `publico/main` em `2a421e87`: **290** emparelhados (286 na `main`, mais as quatro secções de verificação), e `290 // 2` são 145. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ |
| 1.84 | Dezembro 2026 | **KAM-268 e KAM-333: o piso sobe para 146, nas três superfícies.** Medido sobre a fusão com a `publico/main` em `f3aa364a`: **292** emparelhados (291 na `main`, com a secção do KAM-268, mais a do KAM-333), e `292 // 2` são 146. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |
| 1.85 | Dezembro 2026 | **KAM-351: o piso fica em 146.** Escrita como 1.84 e renumerada na integração, depois do KAM-268 e do KAM-333, que já o subiram a 146. Medido sobre a fusão com a `publico/main` em `097e9c43`: **293** emparelhados com a secção de verificação do KAM-351, e `293 // 2` são 146, que serve até aos 293: o 294.º sobe-o. | Equipa KAMBÁ |
| 1.86 | Dezembro 2026 | **KAM-352: o piso sobe para 147, nas três superfícies.** Medido sobre a fusão com a `publico/main` em `3da19f2d`: **294** emparelhados (293 na `main`, com a secção do KAM-351, mais a do KAM-352), e `294 // 2` são 147. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |
| 1.87 | Dezembro 2026 | **KAM-358: o piso sobe para 148, nas três superfícies.** Medido sobre a `publico/main` em `4e2bc007`: **296** emparelhados (295 na `main`, com a secção do KAM-353, mais a do KAM-358), e `296 // 2` são 148. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |
| 1.88 | Dezembro 2026 | **KAM-361: o piso sobe para 149, nas três superfícies.** Medido na árvore da integração com a `publico/main` em `75364533` (o #449 do KAM-360 fundido): **299** emparelhados, com a secção de verificação do KAM-361, e `299 // 2` são 149. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |
| 1.89 | Dezembro 2026 | **KAM-365: o piso sobe para 150, nas três superfícies.** Medido na árvore da integração com a `publico/main` em `cd7f4a4c` (o #461 do KAM-365 fundido): **300** emparelhados, com a secção de verificação do KAM-365, e `300 // 2` são 150. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |
| 1.90 | Dezembro 2026 | **KAM-372: o piso sobe para 151, nas três superfícies.** Com a secção de verificação do KAM-372, **302** emparelhados, e `302 // 2` são 151. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |
| 1.91 | Dezembro 2026 | **KAM-376: o piso sobe para 152, nas três superfícies.** Com a secção de verificação do KAM-376, **304** emparelhados, e `304 // 2` são 152. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |
| 1.92 | Dezembro 2026 | **KAM-378: o piso sobe para 153, nas três superfícies.** Com a secção de verificação do KAM-378, **306** emparelhados, e `306 // 2` são 153. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |
| 1.93 | Dezembro 2026 | **KAM-377: o piso sobe para 154, nas três superfícies.** Com a secção de verificação do KAM-377, **308** emparelhados, e `308 // 2` são 154. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |
| 1.94 | Dezembro 2026 | **KAM-379: o piso sobe para 155, nas três superfícies.** Com a secção de verificação do KAM-379, **310** emparelhados, e `310 // 2` são 155. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |
| 1.95 | Dezembro 2026 | **KAM-380: o piso sobe para 156, nas três superfícies.** Com a secção de verificação do KAM-380, **312** emparelhados, e `312 // 2` são 156. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |
| 1.96 | Dezembro 2026 | **KAM-363 e KAM-364: o piso sobe para 157, nas três superfícies.** Com as secções de verificação dos dois, **314** emparelhados, e `314 // 2` são 157. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e a frase «Dois pisos» do §4. | Equipa KAMBÁ (redigido por agente) |
| 1.97 | Dezembro 2026 | **KAM-381: o piso sobe para 158, nas três superfícies.** Com a secção de verificação do KAM-381, **316** emparelhados, e `316 // 2` são 158. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |
| 1.98 | Dezembro 2026 | **KAM-418: o piso sobe para 159, nas três superfícies.** Com a secção de verificação do KAM-418, **318** emparelhados, e `318 // 2` são 159. Sobem o `MINIMO_DE_BLOCOS_MEDIDOS` do `lint.py`, o literal do inventário do `mutacao.py` e este §4. | Equipa KAMBÁ (redigido por agente) |

> **Tabela congelada na 1.98.** Desde o KAM-419, cada alteração deste documento regista-se num fragmento de versão sem número, um ficheiro por alteração, em `specs/versoes/docs/lint-bloco/`; o cabeçalho fica nesta versão. A regra está em `.claude/rules/fabrica.md`.
