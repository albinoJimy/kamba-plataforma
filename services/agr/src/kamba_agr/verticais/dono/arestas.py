"""Os nos e as arestas do grafo do Assistente do Dono (KAM-118, ADR-020).

## Nao ha diagrama no documento: o esqueleto do Vendedor, com o meio trocado

O `docs/tecnica/02` §21 da a persona do dono, as tools do modulo `catalogo` e a
regra de reaproveitamento (§21.4: «um modulo que precise de uma excepcao no
core falha o criterio de reaproveitamento >= 70% e e recusado»), mas **nao**
desenha o grafo, ao contrario do §7.3 (Vendedor) e do §8.1 (Servicos). As
arestas derivam-se (KAM-374): o esqueleto partilhado (KAM-373) entra por
construcao, e este modulo declara so as saidas do `classify` (`HANDLES`) e o
tipo dos dois nos de trabalho (`TRABALHO`).

## Porque e que o concierge esta aqui, e nao estava no desenho

O desenho fixou **dez** nos reutilizados. Sao **doze**, e a diferenca e uma
correccao e nao uma escolha: o `send` do Vendedor e a porta do concierge, e com
a politica ligada para o tenant ele **nao envia** — escreve `a_aprovar` e o
`r_send` devolve `aprovar`. Sem o `draft_prepare` e o `draft_wait` no grafo,
essa chave nao tinha destino no `path_map`, e o turno do dono de um tenant no
Piloto concierge rebentava. A alternativa — dar ao dono umas `Dependencias` com
o concierge desligado — era um ramo no `grafos.compilar` pelo nome da persona,
que e exactamente a excepcao no core que o §21.4 recusa.

## O reaproveitamento, e porque e uma lista e nao uma frase

Doze dos dezassete nos vem do pacote `verticais/vendedor/` sem uma linha nova:
**70,6%**, acima dos 70% do criterio 10 do KAM-118 (eram 75% com dezasseis; o
`confirm` do KAM-211 e o quinto proprio). Os outros quatro proprios sao os que
escrevem **texto de persona** (o §5.4 poe «texto de persona e exemplos» na
coluna do que e proprio) ou decidem a intencao: o `classify`, o `compose`, o
`safe_reply` e o `ask_repeat`. A medida le-se do `NOS_REUTILIZADOS` e ha ensaio
a confronta-la com a tabela de nos do `nos.py`.
"""

from __future__ import annotations

from typing import Any, Final

from ...esqueleto import TipoDeNo, derivar_arestas

#: A versao do grafo do dono, SemVer. Vai na coluna `graph_version` da
#: `tool_audit` pelos nos proprios. Nasce em 1.0.0, pela regra do de Servicos:
#: duas linhas de versao, e nenhum no do dono e historia do Vendedor.
#:
#: **1.0.1:** o KAM-237 corrige o `classify` (um pedido de publicacao vai ao
#: social antes das palavras do catalogo) e os verbos e as redes do social. E
#: *patch*: nenhum no, aresta ou campo do estado muda, e a baseline do golden do
#: dono regista-se nesta versao, verde.
#: **1.0.2:** o KAM-318 muda o `classify` e o `confirm` — um valor com uma
#: confirmacao de pagamento manual pendente vai a `manual_confirmar` — por uma
#: aresta nova do `classify` ao `confirm`, que ja existia como par. *Patch*,
#: pela regra do 1.0.1: nenhum no nem campo do estado entra ou sai.
#: **1.0.3:** o KAM-432 junta a intencao `aprovar_pedido`, do `classify` ao `confirm`: o dono aceita
#: ou recusa um pedido. *Patch*, pela mesma regra.
#: **1.0.4:** o KAM-632: «menu» diz o que se faz neste canal, e o «Ver o menu» do cliente nao lhe chega. *Patch*.
VERSAO_DO_GRAFO: Final = "1.0.4"

#: O piso do criterio 10 do KAM-118: reutilizados / total.
REAPROVEITAMENTO_MINIMO: Final = 0.70

#: Os dezassete nos. Lista **fechada**. O `confirm` e do KAM-211.
NOS: Final = (
    "ingest",
    "stt",
    "guard_in",
    "classify",
    "confirm",
    "tools_info",
    "compose",
    "validate",
    "guard_out",
    "ask_repeat",
    "safe_reply",
    "send",
    "handoff_prepare",
    "handoff_wait",
    "handoff_close",
    "draft_prepare",
    "draft_wait",
)

#: Os que vem do pacote do Vendedor **sem uma linha nova**. Os dez do desenho e
#: os dois do concierge — ver a nota do modulo.
NOS_REUTILIZADOS: Final = (
    "ingest",
    "stt",
    "guard_in",
    "tools_info",
    "validate",
    "guard_out",
    "send",
    "handoff_prepare",
    "handoff_wait",
    "handoff_close",
    "draft_prepare",
    "draft_wait",
)

#: As intencoes do dono. **Lista fechada e curta**, e cada uma e uma saida:
#:
#: `modulos`    o catalogo — criar, completar, publicar, ver o estado. Vai ao
#:              `compose`, que diz que os modulos ainda nao estao activos: as
#:              quatro tools sao do KAM-119 e a ToolLayer recusa-as hoje;
#: `info_loja`  horario, morada — a `get_store_info`, a unica ligada;
#: `humano`     falar com uma pessoa;
#: `confirmar`  o botao `confirm:{action_id}` de uma accao sensivel (KAM-211).
#:              Vai ao `confirm`, que chama o `confirmar` do `dono/accoes.py`.
#:              **So o botao a decide**, e nunca uma palavra: nao ha regra de
#:              texto que de esta intencao;
#: `orcamento`  os pedidos de orcamento que esperam o dono (KAM-220). Vai ao
#:              `compose`, que os lista. Pelas palavras, ou sozinha na primeira
#:              mensagem do dono quando ha pendentes (criterio 2 do KAM-123);
#: `responder_orcamento`
#:              o dono escreve o valor de um pedido (KAM-220). Vai ao `confirm`,
#:              que chama o `submit_quote` e devolve o eco e o botao
#:              `confirm:{action_id}` **sem** passar pelo `validate`: a
#:              pre-visualizacao ja foi validada pelo validador do KAM-032 com o
#:              *fact* `quote_price`, e e o mesmo caminho directo ao `send` das
#:              frases do botao;
#: `social`     o modulo social (KAM-121): perfil de marca, ideias da semana e
#:              legendas. Vai ao `confirm`, como o `catalogo`;
#: `confirmar_pagamento`
#:              o dono escreve o valor que viu no banco, com uma accao
#:              `confirmar_pagamento` pendente (KAM-318, decisao 3 do fundador).
#:              Vai ao `confirm`, que chama a `manual_confirmar`. **So pela
#:              forma do texto e pela base**, nunca pelo modelo;
#: `aprovar_pedido`
#:              o dono aceita ou recusa um pedido (KAM-432), pelo botao do aviso ou por
#:              escrito com o numero. Vai ao `confirm`, que o leva ao COM;
#: `outro`      tudo o resto, ao `safe_reply`.
INTENCOES: Final = (
    "modulos",
    "info_loja",
    "humano",
    "confirmar",
    "orcamento",
    "responder_orcamento",
    "catalogo",
    "social",
    "confirmar_pagamento",
    "aprovar_pedido",
    "outro",
)


#: As saidas do `classify`: a chave que o encaminhador devolve -> o no. Sete
#: chaves vao ao `confirm`, cada uma do ticket que a trouxe: `modulos` e
#: `catalogo` (KAM-119), `confirm` (o botao `confirm:{action_id}`, KAM-211),
#: `resposta` (o valor de um orcamento, KAM-220), `social` (KAM-121),
#: `pagamento` (KAM-318) e `aprovacao` (KAM-432). A `orcamento` vai direita ao `compose`, que lista os
#: pedidos que esperam o dono (KAM-220): uma aresta e nenhum no, porque um no
#: proprio a mais punha o reaproveitamento abaixo do piso do §21.4.
HANDLES: Final = {
    "modulos": "confirm",
    "info": "tools_info",
    "human": "handoff_prepare",
    "other": "safe_reply",
    "orcamento": "compose",
    "resposta": "confirm",
    "confirm": "confirm",
    "catalogo": "confirm",
    "social": "confirm",
    "pagamento": "confirm",
    "aprovacao": "confirm",
}

#: Os dois nos de trabalho. O `confirm` e `reply`: devolve o eco e o botao
#: **sem** passar pelo `validate`, porque a pre-visualizacao ja foi validada (o
#: *fact* `quote_price` no orcamento), e e o caminho directo ao `send` das frases
#: do botao.
TRABALHO: Final = {
    "confirm": (TipoDeNo.REPLY, {}),
    "tools_info": (TipoDeNo.INFO, {}),
}

#: As quarenta arestas do grafo, derivadas.
ARESTAS: Final = derivar_arestas(HANDLES, TRABALHO)


def reaproveitamento() -> float:
    """Reutilizados / total. O numero do criterio 10, lido das duas listas."""
    return len(NOS_REUTILIZADOS) / len(NOS)


def pares() -> frozenset[tuple[str, str]]:
    """As arestas como pares `(de, para)` — o que se compara com o compilado."""
    return frozenset((a.de, a.para) for a in ARESTAS)


def pares_do_compilado(compilado: Any) -> frozenset[tuple[str, str]]:
    """As arestas do grafo **compilado**, lidas do LangGraph e nao da tabela."""
    desenho = compilado.get_graph()
    return frozenset((a.source, a.target) for a in desenho.edges)
