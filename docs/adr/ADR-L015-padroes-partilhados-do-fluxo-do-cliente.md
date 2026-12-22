# ADR-L015 — Treze padrões partilhados para o fluxo do cliente

| Campo | Valor |
|---|---|
| Estado | **Aceite** — o fundador aprovou o ADR a 2026-12-15 («ADR aprovado»), depois de ter aprovado a E8 a 2026-12-14 («Aprovo a E8»): os dez padrões (P1–P10) aprovados na forma e com as regras aqui escritas. A 2026-12-18 aprovou a extensão «verticais como configuração» («Adr aprovado»): a direcção e o catálogo do P11 ao P13, com a forma de cada um decidida no ticket que o constrói; a parte de contrato do P13 ficou decidida no mesmo dia (opções A da [ANALISE-55](../analises/ANALISE-55-proposta-p13-blocos-selecao-sem-llm.md)). **Continuam por decidir** as ligações a *gates* (§«Consequências»), que são decisões de *gate* à parte |
| Data | 2026-12-14 |
| Ticket | [KAM-345](../../specs/tickets/KAM-345.md) — os treze padrões, os *hooks* de edição (P8) e a skill de domínio (P9) |
| Âmbito | Local (ver [`README.md`](README.md)): o código que fala com o cliente de WhatsApp — `packages/core-ts/src/{chr,consentimento,modos,hnd,outbound,resposta}/`, `services/agr/src/kamba_agr/` (os nós, o concierge, o *handoff*) e `services/worker-canal/src/`. Não muda nenhum *gate*, nenhum contrato de evento e nenhuma tabela, **excepto o P13**, que muda o contrato dos blocos §9.1 e o gate 7 (`lint-bloco`): decidido pelo fundador a 2026-12-18 e construído no KAM-375 |
| Decisores | **O fundador, a 2026-12-15** («ADR aprovado»: P1–P10), **a 2026-12-18** («Adr aprovado»: a extensão P11–P13; e a parte de contrato do P13, opções A da ANALISE-55) e **a 2026-12-19** (a forma do P11 no KAM-373 e a do P12 no KAM-374) |
| ADRs canónicos aplicáveis | — |
| Documentos aplicáveis | [`../../.claude/skills/conversa-do-cliente/SKILL.md`](../../.claude/skills/conversa-do-cliente/SKILL.md) (P9, com as invariantes I1–I4 e a tabela acontecimento → comportamento); [`../../.claude/hooks/padroes_e8.py`](../../.claude/hooks/padroes_e8.py) (P8); a estação «jornada do cliente» da `software-factory` (E5, por fundir a 2026-12-14) |
| Substitui | — |

## Contexto

A 2026-12-14 o fundador ficou travado no WhatsApp de `staging` por seis defeitos que tinham
passado todos os *gates* e todas as revisões:

| # | Defeito | Classe | Padrão que a fecha |
|---|---|---|---|
| D1 | O `handoff_id` derivava de um contador do *checkpoint* (`sha256(thread_id:handoff_seq)`, `services/agr/src/kamba_agr/verticais/vendedor/nos.py:2939`; hoje o `_handoff_id` de `passagem.py`, KAM-427) e colidiu com uma passagem antiga | id de contador mutável | P1 |
| D2 | O modo `pausada` não tinha saída nem instrução ao cliente | estado sem saída | P2 |
| D3 | Uma resposta do bot ficou suprimida para sempre pelo guarda | falha muda | P3, P4 |
| D4 | A pergunta do primeiro contacto perdeu-se | estado que engole a mensagem | P2 |
| D5 | «cancelar» estava na lista de palavras do PARAR | palavra com dois sentidos | P6 |
| D6 | A confirmação do PARAR dizia ao cliente uma coisa que não acontecia | texto que promete sem prova | P3, P10 |

A análise mostrou que **cada ticket reinventa o seu mecanismo** — um contador, uma pausa, um
texto, uma chamada entre serviços — e que os bloqueios nascem nas costuras entre eles. As
invariantes e as revisões (E1–E7: KAM-346, #429, e KAM-347 a KAM-350, #430) apanham o defeito depois de escrito. Este
ADR propõe a outra metade: **componentes partilhados com a regra dentro**, para que um agente
novo nem consiga escrever o defeito.

Três padrões vêm da análise dos repositórios da Kapso (`github.com/gokapso`), relatada pela
sessão que conduziu a E8 e **não verificada neste ticket**: *hooks* que impõem invariantes por
código e não por *prompt* (P8), uma skill curta que encaminha para as referências com uma tabela
acontecimento → comportamento (P9) e documentação executável (P10). O que a Kapso não resolve —
a saída por prazo, o aviso imposto pelo sistema e a resposta composta antes de o modo mudar —
resolvem-no o P2, o P3 e o P4.

## Decisão

Treze padrões. Os dez primeiros (P1–P10), aprovados pelo fundador a 2026-12-15, nascem da análise
do fluxo do cliente de 2026-12-14; o **P11 ao P13**, aprovados a 2026-12-18 na direcção e no catálogo (a forma de cada um decide-se
no ticket que o constrói), são a extensão
«verticais como configuração» do mesmo KAM-345, e dizem como a vertical se monta a partir de
tabelas em vez de código remontado à mão. Cada um diz o defeito que fecha, a forma do componente
e a regra que o impõe. Os caminhos são os que o P8 lê, no P1 e no P3, para saber quando passa de
aviso a recusa: quem construir o componente põe-no lá.

### P1 — `id_estavel(dominio, semente)`

- **Fecha:** a classe do `turn_seq` e do `handoff_seq` (D1; a dívida 134, do KAM-114 ao KAM-333).
  Um contador do *checkpoint* reinicia com o *thread*, com a re-execução ou com a migração do
  estado, e o id derivado dele repete-se.
- **Forma:** uma função, igual nas duas linguagens, em `libs/py-core/src/kamba_core/id_estavel.py`
  e `packages/core-ts/src/id_estavel/index.ts`. `id_estavel(dominio, semente)` devolve
  `sha256(dominio + ":" + semente)` em hexadecimal. O `dominio` separa os espaços (`handoff`,
  `draft`, `oferta`), e a **semente é imutável**: o `wamid` da mensagem que causou o acto, ou o
  `turn_id`. Nunca um contador do *checkpoint*, nunca um valor lido de `estado.get(...)` que o
  estado possa reescrever. Um ensaio partilhado fixa o mesmo resultado nas duas linguagens.
- **Regra:** o *hook* do P8 recusa um hash que derive um id — `hashlib.*(`, `sha256(` importado,
  `createHash(` com qualquer aspa e algoritmo, `uuid5(` — com um `*_seq` (ou `*Seq`) ou um
  `estado.get(` a cinco linhas, fora do `id_estavel`. Hoje avisa, porque o componente não existe.
  Medido sobre a árvore a 2026-12-14 (`python .claude/hooks/padroes_e8.py --medir`): **cinco**
  sítios, dos quais **três** derivam de um contador — `concierge/maquina.py:97` (`draft_id`, de
  `turn_seq`), `verticais/vendedor/nos.py:2559` (a oferta, de `turn_seq`; hoje o `_id_da_oferta` de `orcamento.py`) e `:2942` (`handoff_id`,
  de `handoff_seq`) — e **dois** são falsos alarmes que já usam a semente imutável:
  `concierge/maquina.py:133` (o literal `"turn_seq:"` com o `turn_id`) e
  `guardas/classificador.py:92` (o `turn_id` lido do estado). Migrar um id que já está gravado
  muda a chave de idempotência: cada sítio é decisão do ticket do vendedor que o corrigir, não
  deste.

### P2 — Molde único de máquinas de estados

- **Fecha:** o modo `pausada` sem saída (D2) e o primeiro contacto que engole a pergunta (D4).
  Cada máquina — os modos da conversa, a passagem a humano, a encomenda, o *onboarding* — foi
  escrita à mão, e nenhuma obrigava a dizer como se sai.
- **Forma:** uma tabela declarativa por máquina, carregada por um validador comum. Cada estado
  diz as transições, com o gatilho. **Cada estado não-normal** (tudo o que não é o bot a
  responder) declara três campos obrigatórios: a **saída por prazo** (a duração e o estado de
  destino), o **texto ao cliente** (um id do catálogo do P3) e o **destino da mensagem que chega
  nesse estado** (respondida, guardada e reprocessada à saída, ou entregue a um humano). A tabela
  dos modos de hoje está em `packages/core-ts/src/modos/transicoes.ts`.
- **Regra:** a máquina **valida-se ao carregar**. Um estado não-normal sem prazo, sem texto ou
  sem destino da mensagem faz o serviço recusar o arranque, e um ensaio do molde carrega todas
  as máquinas registadas. A invariante I2 da skill do P9 é a mesma regra, lida pelo revisor.

### P3 — Caminho único de envio e catálogo de textos de fonte única

- **Fecha:** a resposta suprimida sem nada no lugar (D3) e o texto que promete o que não
  acontece (D6). Os textos ao cliente vivem hoje em constantes `MSG_*` e `TEXTO_*` espalhadas
  pelos serviços.
- **Forma:** um catálogo, `canon/textos-ao-cliente.yaml`, de onde um gerador escreve
  `libs/py-core/src/kamba_core/textos/catalogo.py` e `packages/core-ts/src/textos/catalogo.ts`.
  Cada texto tem `id`, `texto`, `botoes` (ids de intenção do P6) e **`accao_seguinte`,
  obrigatório**: o que o cliente pode fazer a seguir, dito no próprio texto. Um só caminho envia
  ao cliente, e recebe um id do catálogo, não uma *string*. **Uma supressão envia a substituta**
  que o catálogo associa ao caso — nunca nada.
- **Regra:** o *hook* do P8 recusa uma constante `MSG_*` ou `TEXTO_*` nova em código quando o
  catálogo existir; hoje avisa. O gerador corre num ensaio que falha se o gerado divergir da
  fonte. **36** constantes `MSG_*`/`TEXTO_*` com valor de texto no código do produto, fora dos
  textos ao lojista (`verticais/dono/`, `kamba_agr/dono/`), a 2026-12-14
  (`python .claude/hooks/padroes_e8.py --medir`): a migração é por ticket, a começar pelos textos
  do PARAR e da pausa. Os textos ao lojista ficam fora deste catálogo até o fundador dizer se
  entram.

### P4 — A resposta leva a versão do modo da composição

- **Fecha:** o guarda que suprime para sempre (D3): compara a resposta com o modo **actual**, e
  uma resposta composta antes de uma mudança de modo, ou depois de uma pausa já desfeita, fica
  calada sem razão. A análise do guarda está em `packages/core-ts/src/modos/guarda.ts`.
- **Forma:** o modo da conversa tem uma **versão** que sobe a cada transição. A resposta leva a
  versão do momento em que foi composta, e o guarda compara versões: entrega se for a mesma,
  suprime **com substituta** (P3) se for anterior. As pausas passam a **eventos ordenados no
  *outbox***, com a versão, em vez de chamadas *fire-and-forget* entre serviços.
- **Regra:** o guarda não aceita uma resposta sem versão (erro de tipo em TS, recusa em Python),
  e um ensaio cobre a resposta composta antes da pausa e entregue depois dela.

### P5 — Contrato único entre serviços

- **Fecha:** a recusa entre serviços que o chamador lê como sucesso, ou repete sem fim — a mesma
  costura onde o HND recusou passagens sem rasto (KAM-333).
- **Forma:** todo o erro de uma rota interna tem a forma `{codigo, repetivel, motivo}`. **Toda a
  recusa fica registada** no *log* de quem recusa, com o `codigo`. O cliente da rota decide por
  `repetivel`, não pelo estado HTTP nem pelo texto do `motivo`.
- **Regra:** um ensaio de contrato por rota interna (a forma do erro), e o cliente partilhado é
  o único que as chama: quem chama `fetch` ou `httpx` a uma rota interna à mão sai no P7.

### P6 — Catálogo de intenções e de palavras

- **Fecha:** «cancelar» no PARAR (D5) — a mesma palavra a querer dizer «não quero mais
  mensagens» e «não quero esta encomenda».
- **Forma:** um catálogo de intenções. Os botões enviam **ids de intenção**, nunca o texto do
  botão. As listas de palavras (o PARAR, os botões, as intenções do Vendedor) declaram-se lá, e
  uma **verificação de colisões** recusa a mesma palavra, normalizada, em duas intenções.
  Junta-se a **tabela dos erros da Graph** com a acção de cada código — `repetir`, `corrigir` ou
  `desistir` —, com o **131030** lá escrito (destinatário fora da lista permitida: `corrigir`,
  não `repetir`), e com a regra de que um `retry_after` **não se sobrepõe** a «não repetir».
- **Regra:** a verificação de colisões e a tabela da Graph correm num ensaio; um código da Graph
  sem linha na tabela cai em `desistir` com registo, nunca em `repetir`.

### P7 — Moldes para o que se cria muitas vezes

- **Fecha:** a reinvenção. Cada rota interna, estado, texto ou nó novo do AGR começa de uma
  página em branco, e é aí que o contador, a pausa sem saída e o texto solto entram.
- **Forma:** moldes, ou um gerador, para **rota interna nova** (com o contrato do P5), **estado
  novo** (com os três campos do P2), **texto novo** (uma entrada do catálogo do P3, com
  `accao_seguinte`) e **nó novo do AGR** (com o `id_estavel` do P1 e o envio pelo caminho do P3).
- **Regra:** a skill do P9 manda usar o molde; o *hook* do P8 apanha o que se escreve à mão.

### P8 — *Hooks* de edição

- **Fecha:** a regra que vive só no *prompt* e que um agente novo não leu.
- **Forma:** *hooks* `PreToolUse` do Claude Code sobre `Edit`, `Write` e `MultiEdit`, declarados
  em `.claude/settings.json` e escritos em `.claude/hooks/padroes_e8.py`. Olham só para o texto
  que a edição **acrescenta**, em código fora dos ensaios, e respondem com a mensagem que aponta
  para o padrão. **Construído neste ticket** para o P1 e o P3, no código do produto (`packages/`,
  `services/`, `libs/`; um worktree em `.claude/worktrees/` lê-se como a sua própria árvore):
  avisam enquanto o componente não existir e recusam quando existir. Nunca autorizam nada (não
  devolvem `allow`), e uma entrada ilegível deixa passar com aviso no *stderr*.
- **Limite:** o *hook* só vê o `Edit`, o `Write` e o `MultiEdit`. **Uma escrita pelo `Bash`**
  (heredoc, `sed`, um guião Python) **ou pelo `NotebookEdit` passa-lhe ao lado**, e é a prática
  corrente nesta máquina. O que fecha esse caminho são os ensaios e os *lints* que entram com
  cada componente (o do P1, o gerador do P3), no CI, por decisão do fundador. Até lá, «nem
  consiga escrever» é verdade para as ferramentas de edição, não para a *shell*.
- **Regra:** o próprio *hook*, com o ensaio `.claude/hooks/tests/test_padroes_e8.py`. Ligar o
  ensaio a um *gate* (por exemplo, ao lado das `suites-da-fabrica`) é decisão do fundador.

### P9 — Skill de domínio

- **Fecha:** o agente que mexe no fluxo sem saber o que o resto do fluxo promete ao cliente.
- **Forma:** `.claude/skills/conversa-do-cliente/` — um `SKILL.md` curto que encaminha («vais
  mexer em X, lê Y»), as invariantes I1–I4, a tabela acontecimento → comportamento obrigatório,
  uma referência por superfície com o ficheiro e a linha da peça principal, e um `FILEMAP.md`
  gerado por guião. **Construída neste ticket.**
- **Regra:** a `description` faz a skill disparar sempre que o trabalho toca numa das
  superfícies; o FILEMAP regenera-se e um ensaio falha se divergir da árvore.

### P10 — Documentação executável, e não afirmar sem evidência

- **Fecha:** o texto que promete o que não acontece (D6) e a referência que envelhece calada.
- **Forma:** cada promessa de um texto ao cliente («deixa de receber mensagens», «a loja
  responde até amanhã») nomeia, no catálogo, o ensaio que a prova. Cada exemplo de uma referência
  da skill é um ensaio ou um comando que corre. Uma afirmação sobre o comportamento do fluxo,
  num ticket ou numa referência, cita o ensaio, o comando ou o `ficheiro:linha`; sem isso é
  `NÃO VERIFICADO`.
- **Regra:** um ensaio que lê o catálogo e falha num texto com promessa sem ensaio nomeado; o
  FILEMAP do P9 é o primeiro documento gerado.

### P11 — `montar_grafo` parametrizado pelas tabelas da vertical

- **Fecha:** os três `grafo.py` quase idênticos — `services/agr/src/kamba_agr/verticais/{vendedor,servicos,dono}/grafo.py` —, cada um a remontar o mesmo esqueleto à mão e a levar o seu `_conferir_coerencia`. Qualquer correcção ao esqueleto reescreve-se três vezes, e é aí que uma vertical fica para trás.
- **Forma:** uma função partilhada em `kamba_agr` que recebe as três tabelas da vertical (`nos`, `arestas`, `encaminhadores`) e os `deps`, e monta o esqueleto fixo (`ingest→[stt]→guard_in→classify→{trabalho}→compose→validate→guard_out→send`, mais `handoff_*` e `draft_*`) **uma só vez**. O `_conferir_coerencia` passa a ser do construtor, não de cada vertical. Nenhum nome de vertical no corpo do construtor.
- **Regra:** a função **valida ao construir** (como o P2) — tabelas que não casam com o esqueleto recusam o arranque. O `tools/reuse_metric` (§5.4(d)) e o KAM-039 (a regra de dois, ≥70% de reuso) continuam a provar que o núcleo não despacha por vertical.
- **Construído** no KAM-373 (#479), com o nome `montar_grafo`: `construir_grafo` colidia com um parâmetro de `registo/validar.py`. Por decisão do fundador de 2026-12-19, o `degraded_menu` fica fora do esqueleto, porque só uma vertical o tem.

### P12 — Catálogo fechado dos tipos de nó de trabalho, arestas derivadas

- **Fecha:** a tabela `ARESTAS` do vendedor, que até ao KAM-374 tinha 42 arestas escritas à mão em `services/agr/src/kamba_agr/verticais/vendedor/arestas.py` («as quarenta e duas do §7.3»), e a banda dos nós de trabalho reescrita por vertical. Cada vertical desenhava e ligava à mão os seus nós de trabalho (`slots_collect`, `confirm_gate`, `book_slot`, `list_services`, `tools_info`…, nos três `arestas.py`). A análise de desenho propunha reduzi-los a **seis formas** — read, collect, propose, confirm, commit, info —; a medição do KAM-374 deu sete (ver «Construído»).
- **Forma:** um enum fechado dos tipos, cada um com parâmetros **só identificadores** — os nós de destino e o `handle`, a chave do `classify` (decisão D2 de 2026-12-19) —, nenhuma expressão sobre o estado dentro da configuração. As arestas **derivam-se** (o esqueleto do P11 mais a banda gerada dos tipos), mantendo o teste de contrato `pares_do_compilado` (as `EDGES` contra o grafo compilado). É o P2 estendido das máquinas de modos e de *handoff* para o grafo LangGraph da vertical.
- **Regra:** um tipo fora do catálogo, ou um parâmetro que não seja identificador nem enum, **recusa ao carregar**; o teste de contrato exige que as arestas derivadas batam com o grafo compilado.
- **Construído** no KAM-374 (#484), com **sete** tipos medidos e não seis (decisão D1 do fundador, 2026-12-19): `info`, `commit`, `confirm`, `collect`, `read`, `reply` e `menu` (CONFIRMADO no `TipoDeNo` de `services/agr/src/kamba_agr/esqueleto.py`). O `propose` sai, porque não se distingue do `commit` pelas arestas. O `tool` e o `fact` não entram nos parâmetros (D2), e o parâmetro da forma de resposta do P13 é do KAM-375. A prova é o conjunto `(de, para, chave)` de antes, fixado por um ensaio, e as contagens passam a ser por tipo e por banda (D3).

### P13 — *Select-first*: os nós de trabalho apresentam opções, não pedem texto

- **Fecha:** o que o fundador mediu no WhatsApp sem LLM — obrigar o cliente a escrever gera erros. Estende o P3 (textos com `botoes`) e o P6 (ids de intenção) dos textos fixos para os **conjuntos dinâmicos** dos nós de trabalho.
- **Forma:** cada tipo de nó declara a sua forma de resposta — `texto|botoes|lista`. O nome de trabalho do parâmetro é `apresentacao`, mas **o nome e os valores fixam-se no KAM-375** e entram no §3 como proposta, porque `apresentacao` já é, no dicionário, a apresentação da persona do vendedor (decisão do fundador de 2026-12-20). Os conjuntos — resultados (≤10), variantes, quantidades, modos de entrega, vias de pagamento, acções do carrinho — saem como lista ou botões com **ids deterministas** (`opt:{sku}`, `var:…`, `qty:{n}`, além dos já existentes `menu:*` e `confirm:*`), resolvidos **antes do LLM**; logo o *select-first* é, por construção, o caminho sem-LLM. Os tectos da Meta já estão impostos (`MAXIMO_DE_BOTOES=3`, `MAXIMO_DE_LINHAS=10`, gate 7 no `packages/core-ts/src/outbound/decisao.ts`). A pesquisa inicial, o nome e a morada ficam texto.
- **Regra:** pede uma **alteração de contrato** aos blocos §9.1 (um bloco de lista seleccionável e a resolução id-de-opção → intenção) e a **reabertura do critério 2 do KAM-037** (servir a descoberta e a selecção sem LLM). Tocava contrato, logo era decisão do fundador — **decidida a 2026-12-18 (opções A da [ANALISE-55](../analises/ANALISE-55-proposta-p13-blocos-selecao-sem-llm.md)): um tipo novo `lista` no §9.1 distinto de `buttons`, todos os ids sem LLM no Piloto (`opt:`/`var:`/`qty:`…), e a construção no ticket próprio KAM-375**, que reabre e fecha o critério 2 do KAM-037. Os nomes `lista`/`opt:`/`var:`/`qty:` ficam proposta no dicionário. Sem isto os blocos não carregam opções seleccionáveis: a forma de lista está em dívida (credor **KAM-015**; o critério 2 do KAM-037 lê-se «parcial» no EPIC-03), e a dívida 124 (credor KAM-032) é o caso adjacente das cadeias opacas com dígitos.

## Consequências

- **O que o KAM-345 entrega:** o P8 (os *hooks*, em aviso) e o P9 (a skill). O P1 a P7 e o P10
  estão aprovados como desenho e **entram com as correcções do vendedor**, cada um no ticket que
  o constrói.
- **Os padrões da vertical (P11–P13) entram cada um no ticket que os constrói:** o P11 no
  **KAM-373** (o `montar_grafo` de `kamba_agr/esqueleto.py`, #479), o P12 no **KAM-374** (o
  `TipoDeNo` e o `derivar_arestas`, #484) e o P13 no **KAM-375**, que reabre e fecha o critério 2
  do KAM-037, com a parte de contrato decidida a 2026-12-18 (opções A da ANALISE-55).
- **Quando o `id_estavel` ou o catálogo aparecerem, o *hook* passa a recusar sozinho**, sem PR
  ao *hook*. **O de Python apareceu com o KAM-333** (#432,
  `libs/py-core/src/kamba_core/id_estavel.py`), que migrou o `handoff_id`: desde então o P1
  **recusa** em Python e avisa em TS. A 2026-12-15, o `--medir` dá **quatro** sítios: os três
  antigos que ficam (`maquina.py:97` e `:133`, `classificador.py:92`) e a oferta do vendedor
  (`nos.py:2560`, hoje o `_id_da_oferta` de `orcamento.py`). É uma mudança de comportamento do ambiente de todos os agentes que nasce de um
  ficheiro novo: quem o criar diz no PR que liga a recusa.
- **Falsos alarmes do P1:** a janela de cinco linhas apanha também uma semente imutável ao pé de
  um contador ou lida do estado (`classificador.py:92` usa o `turn_id`; `maquina.py:133` tem o
  literal `"turn_seq:"`). Com o `id_estavel` a existir, isso é o pretendido: o id passa pelo
  `id_estavel` de qualquer forma.
- **O que fica por decidir pelo fundador**, por ser decisão de *gate* e não de desenho: ligar o
  ensaio dos *hooks* e o da skill a um *gate*; e ligar a validação das máquinas, do catálogo e
  das colisões aos *gates* que já existem. Também fica por decidir se os textos ao lojista entram
  no catálogo do P3 (até lá, ficam fora).
  A alteração de contrato dos blocos §9.1 e a reabertura do critério 2 do KAM-037 que o P13
  pedia ficaram **decididas a 2026-12-18** (ver o P13 e a ANALISE-55).

## Alternativas consideradas

- **Só invariantes e revisão (E1–E7).** Apanham o defeito depois de escrito, numa revisão que
  depende de quem a faz; os seis defeitos de 2026-12-14 passaram por revisões. Mantêm-se, e este
  ADR acrescenta-lhes os componentes.
- **Lints no CI em vez de *hooks*.** Apanham no PR, depois de o agente construir em cima do
  defeito. Os *hooks* apanham na edição; os lints entram com os componentes, por decisão do
  fundador.
- **Uma regra na `software-factory`.** É *prompt*: um agente que não a carrega não a vê. A
  skill do P9 dispara pela `description`, e o P8 não depende de nenhum *prompt* — dentro do
  limite das ferramentas que vê (§P8).
