"""Os nos e as arestas do grafo de Servicos (§8.1, e o concierge do ADR-L005).

## As arestas derivam-se, e nao se escrevem (KAM-374)

O criterio 1 do bloco do KAM-035 pede «a tabela de arestas **derivada** do
diagrama de §8.1 (guardada como `EDGES` em codigo) coincide com o grafo
compilado». Desde o KAM-374 a tabela `ARESTAS` e o que o
`esqueleto.derivar_arestas` gera a partir das saidas do `classify` (`HANDLES`) e
do tipo de cada no de trabalho (`TRABALHO`), com o esqueleto partilhado
(KAM-373) por construcao. Sao quarenta e sete: as trinta e nove transicoes do
diagrama, as tres da prosa ao lado dele, a do §6.2 e as quatro do concierge. A
linha do diagrama de cada uma ja nao vive em codigo (decisao do fundador de
2026-12-19): as contagens provam-se por banda e por tipo, e o conjunto
`(de, para, chave)` fica fixado nos ensaios.

**As nove intencoes do §8.2 saem do `classify` por sete chaves.** A
`classify --> slots_collect` carrega `marcar` e `remarcar`, e a
`disponibilidade` — que o diagrama nao desenha — vai ao mesmo no.

## O concierge entra sem decisao nova, e cita-se em vez de se redecidir

O `docs/adr/ADR-L005-degradacao-e-concierge.md` (2026-10-29) decide que, com a
politica `concierge` activa, **a resposta do modo deterministico tambem vai a
aprovacao humana** — os dois mecanismos somam-se. O `send` e o no partilhado
onde o KAM-114 intercepta, pelo que a decisao aplica-se a este grafo pela mesma
construcao: as quatro arestas estao no esqueleto, e os dois nos reutilizados.

**E nao e opcional.** Sem elas, o `send` deste grafo poe `concierge.estado` a
`a_aprovar` e nao enfileira — e o turno acabava com o cliente sem resposta e
sem ninguem a quem aprovar. Um no partilhado traz as arestas de que depende.

## O que `chave` e, e porque nao e decoracao

Numa aresta condicional o LangGraph nao liga `de` a `para`: liga `de` a um
encaminhador, e o encaminhador devolve uma **chave** que o `path_map` traduz num
no. A `chave` aqui e a desse mapa, e e ela que torna o teste de contrato capaz
de apanhar a troca mais facil de fazer e mais dificil de ver — dois destinos
trocados no mapa de um encaminhador, que no grafo compilado da o mesmo
**conjunto** de arestas.
"""

from __future__ import annotations

from typing import Any, Final

from langgraph.graph import END, START

from ...esqueleto import TipoDeNo, derivar_arestas
from ...tls.contexto import PREFIXO_DE_CONFIRMACAO as _PREFIXO_PARTILHADO

#: A versao do grafo de Servicos, SemVer. Vai na coluna `graph_version` da
#: `tool_audit` (§6.4) e do `llm_call_log` (KAM-030), e e metade do que o DoD
#: pede por «Eval-gate: SemVer do grafo e de `servicos.yaml`».
#:
#: **Nasce em 1.0.0 e nao herda o 1.2.0 do Vendedor.** Sao dois grafos e duas
#: linhas de versao: o `VERSAO_DO_GRAFO` do Vendedor esta em 1.2.0 porque o
#: KAM-114 e o KAM-037 lhe acrescentaram nos, e nenhum desses nos e historia
#: deste grafo. Partilhar a constante punha uma vertical a subir a versao da
#: outra — e o `graph_version` de uma linha de auditoria deixava de dizer que
#: grafo correu.
#:
#: A regra de subida e a do Vendedor: *minor* quando um no entra ou sai,
#: *major* quando o estado deixa de ser compativel com um `interrupt` pendente
#: (§12, linha do versionamento).
#:
#: **A outra metade do «Eval-gate» nao se entrega, e mede-se:** o gate 13 nao
#: existe (`grep -n "ci-13" Makefile` sai com 1 e zero linhas; os alvos sao
#: `ci-1` a `ci-11`) e nasce com o KAM-040, que o proprio bloco nomeia. A caixa
#: fica vazia, com a razao escrita na seccao de verificacao do bloco.
VERSAO_DO_GRAFO: Final = "1.0.0"

#: Os **vinte e dois** nos, pela ordem do diagrama e depois pela do concierge.
#:
#: **Doze dos vinte e dois sao reutilizados sem uma linha nova**, e e isso que
#: este ticket existe para provar (ADR-012): o `ingest`, o `stt`, o `guard_in`,
#: o `tools_info`, o `validate`, o `guard_out`, o `send`, os tres `handoff_*` e
#: os dois do concierge vem do pacote `verticais/vendedor/` tal como estao. **A
#: medida e o KAM-039, nao este ticket** — o que aqui fica e a lista de onde ela
#: se le.
#:
#: **Eram catorze e passaram a doze, e a diferenca e uma correccao medida.** O
#: `ask_repeat` e o `safe_reply` estavam na lista e sairam: eles escrevem
#: **texto de persona** ao cliente, e o do Vendedor diz «so posso ajudar com os
#: produtos, os precos e os pedidos desta loja» — que a transicao 17 fazia sair
#: da Rececionista a toda a intencao `outro`, isto e, no caminho mais comum que
#: ha. Apanhado pela revisao adversarial (`ANALISE-40`, achado 10). O §5.4 poe
#: «Texto de persona e exemplos» na coluna do que e **proprio**, e um numero de
#: reuso que contasse estes dois contava um defeito como merito.
#:
#: Os dez proprios, e **tres deles sao uma correccao ao §5.4, nao uma escolha**:
#:
#: * o `classify`, o `slots_collect`, o `check_availability`, o `book_slot`, o
#:   `cancel_booking` e o `list_services` sao os que o §5.4 poe na coluna
#:   «Especifico da vertical», e sao os que o §8.1 nomeia depois do diagrama;
#: * o **`compose`** esta na coluna «Partilhado (core)» do §5.4 e **nao se
#:   consegue reutilizar tal como esta**: o do Vendedor explica cada aviso por um
#:   `FRASE_DO_AVISO` indexado pelo dominio **dele**, e um `SLOT_TAKEN` levantava
#:   `KeyError`. O que e partilhado e a *estrutura* — blocos por referencia, zero
#:   numeros em prosa —, e o §5.4 diz exactamente isso na linha «Persona /
#:   prompts»: «Estrutura de prompt e *compose* com placeholders» partilhada,
#:   «Texto de persona e exemplos» proprio. Fica registado nas dividas: a tabela
#:   do §5.4 poe o `compose` em «core» sem a ressalva que a linha de personas faz;
#: * o **`ask_repeat`** e o **`safe_reply`** pelo texto de persona, acima;
#: * o **`confirm_gate`** idem. O §8.1 escreve «a mesma logica, `cart_id` <->
#:   `slot_hold_id`», e e a mesma logica — as tres perguntas por `and` — sobre
#:   **outro campo do estado**: o do Vendedor le `cart["cart_id"]` e este le
#:   `slots["hold"]["hold_id"]`. Generalizar o do Vendedor por parametro era
#:   abrir um ficheiro com 1 161 ensaios por cima para poupar quinze linhas, e a
#:   extraccao do que e comum e o **KAM-039**, que mede o reuso.
#:
#: **Nao ha `unknown_reply` e nao e esquecimento:** o diagrama do §8.1 nao o tem,
#: porque nao ha pesquisa de catalogo nesta vertical — nao existe o par
#: `retrieve`/limiar que no Vendedor produz o «nao encontrei». Uma intencao que
#: nao se sirva vai a `safe_reply` pela transicao 17.
#:
#: Lista **fechada**: e por ela que o teste de contrato mede «nenhum no a mais,
#: nenhum a menos».
NOS: Final = (
    "ingest",
    "stt",
    "guard_in",
    "classify",
    "slots_collect",
    "check_availability",
    "cancel_booking",
    "list_services",
    "tools_info",
    "confirm_gate",
    "book_slot",
    "compose",
    "validate",
    "guard_out",
    "ask_repeat",
    "safe_reply",
    "send",
    "handoff_prepare",
    "handoff_wait",
    "handoff_close",
    # ADR-L005: os dois do concierge, reutilizados do KAM-114.
    "draft_prepare",
    "draft_wait",
)

#: Os nos que vem do pacote do Vendedor **sem uma linha nova**. Afirma-se para
#: que o reuso seja uma lista que alguem possa contar, e nao uma frase: ha
#: ensaio a confrontar isto com a tabela de nos do `nos.py` deste pacote.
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

#: As nove intencoes de Servicos (§8.2, primeira linha; dicionario §3.36).
#: **Nove intencoes e sete arestas** a sair do `classify` — ver a nota do
#: modulo.
INTENCOES: Final = (
    "marcar",
    "remarcar",
    "cancelar",
    "disponibilidade",
    "servicos_precos",
    "info_loja",
    "confirmar",
    "humano",
    "outro",
)

#: As intencoes que o `slots_collect` serve. **A `disponibilidade` esta aqui e o
#: diagrama nao a encaminha**, e isso e uma lacuna do §8.1 e nao uma escolha
#: nossa: o §8.2 fixa as nove intencoes e o diagrama desenha saida para oito. A
#: derivacao e a unica que o grafo admite — perguntar «quando tem vaga?» precisa
#: de servico e de data antes de se poder consultar a agenda, que e exactamente
#: o que o `slots_collect` recolhe. Fica em `docs/dividas-documentais.md`, numa
#: linha, com o §8.1 como credor.
#:
#: **Nao abre aresta nova.** As tres tomam a transicao 11 com a mesma chave, e
#: duplicar o destino com chave propria dava duas arestas para o mesmo par
#: `(de, para)` — isto e, uma aresta a mais na tabela que o grafo compilado nao
#: pode desmentir, porque o conjunto que o teste compara e o mesmo. E a licao
#: que o KAM-037 escreveu na tabela do Vendedor.
INTENCOES_DE_SLOTS: Final = ("marcar", "remarcar", "disponibilidade")

#: As intencoes em que a hora dita e uma **escolha**, e por isso se prende com o
#: `hold_slot`. A `disponibilidade` fica de fora por decisao do fundador
#: (2026-12-23, KAM-436): consultar horas nunca altera a agenda.
INTENCOES_QUE_PRENDEM: Final = ("marcar", "remarcar")

#: Os quatro slots do §8.2, **pela ordem em que se perguntam**. A ordem e
#: decisao e nao arrumacao: o `servico` decide a duracao e por isso decide que
#: horas existem, pelo que perguntar a hora antes do servico era perguntar sobre
#: uma grelha que ainda nao se conhece.
#:
#: O `profissional` leva `?` no §8.2 — e **opcional**, e o `slots_collect` nunca
#: o pergunta: pergunta-se o que falta para consultar a agenda, e a agenda
#: consulta-se sem ele. Esta na lista porque o estado o guarda quando o cliente
#: o disser por iniciativa propria.
SLOTS: Final = ("servico", "data", "hora", "profissional")

#: Os slots **obrigatorios**, e sao dois conjuntos e nao um — **por intencao**.
#:
#: **Medido, e nao previsto:** com `hora` obrigatoria para as tres intencoes, o
#: `check_availability` so era alcancavel com uma hora exacta, pelo que
#: devolvia sempre **uma** opcao e as «ate 10» do criterio 4 eram inalcancaveis
#: — codigo morto onde o criterio pede uma proposta. E, do lado do cliente,
#: «quando tem vaga?» recebia «a que horas lhe da jeito?», que e a pergunta
#: trocada: quem pergunta pela agenda e porque **nao** sabe a hora.
#:
#: Logo: `marcar` e `remarcar` precisam de hora, porque marcam um instante;
#: `disponibilidade` precisa do servico e do dia, porque pergunta **quais** sao
#: os instantes. O `profissional` nunca entra, pela nota do `SLOTS`.
SLOTS_PARA_MARCAR: Final = ("servico", "data", "hora")
SLOTS_PARA_DISPONIBILIDADE: Final = ("servico", "data")

#: A uniao dos dois, para quem precise de saber o universo. **Nao e o que o
#: `r_slots` consulta** — ele escolhe o conjunto pela intencao.
SLOTS_OBRIGATORIOS: Final = SLOTS_PARA_MARCAR


def obrigatorios_de(intencao: str | None) -> tuple[str, ...]:
    """Os slots que uma intencao exige antes de se consultar a agenda.

    A omissao e o conjunto **maior** (`SLOTS_PARA_MARCAR`), e isso e o lado
    seguro: uma intencao desconhecida nao chega aqui — o `r_intent` manda-a a
    `safe_reply` —, e se chegasse, pedir mais do que o necessario faz uma
    pergunta a mais, enquanto pedir menos consulta a agenda com um campo vazio.
    """
    if intencao == "disponibilidade":
        return SLOTS_PARA_DISPONIBILIDADE
    return SLOTS_PARA_MARCAR

#: A confirmacao antiga ou invalida. **O mesmo valor do Vendedor**, e de
#: proposito: nasce no `confirm_gate`, que e o **mesmo no** nas duas verticais
#: (§8.1: «`confirm_gate` (a mesma logica, `cart_id` <-> `slot_hold_id`)»), e
#: dois valores diferentes para o aviso que um no partilhado escreve era pedir
#: ao no para saber em que vertical esta.
STALE_CONFIRMATION: Final = "STALE_CONFIRMATION"

#: O cancelamento pedido sem o cliente dizer **qual** marcacao. Nao e
#: `NOT_FOUND`, e a distincao e a licao que o KAM-037 pagou (achado C2 da
#: `ANALISE-39`): «nao me disse qual» nao e «nao existe», e confundir os dois
#: dizia «nao encontrei essa marcacao» a quem nunca deu referencia nenhuma. O
#: cliente ouve a pergunta em vez de uma negativa.
#:
#: **O mesmo valor do Vendedor**, pela razao do `STALE_CONFIRMATION`: e o mesmo
#: aviso com o mesmo significado, e nasce num no nosso.
REFERENCIA_EM_FALTA: Final = "REFERENCIA_EM_FALTA"

#: A agenda nao tem vaga no intervalo pedido (criterio 4, segunda metade).
#: Nasce no `check_availability` e nao e um erro da tool: a tool respondeu, e a
#: resposta foi «zero opcoes». Tratar isso como `NOT_FOUND` dizia «esse servico
#: nao existe» a quem perguntou por uma terca-feira cheia.
SEM_DISPONIBILIDADE: Final = "SEM_DISPONIBILIDADE"

#: A agenda nao tem vaga nenhuma no dia pedido — **nem alternativas**. E um
#: aviso proprio e nao o `SEM_DISPONIBILIDADE`, e a distincao foi medida pela
#: revisao adversarial (`ANALISE-40`, achado 14): a frase daquele diz «veja se
#: alguma destas lhe serve» e, com zero opcoes, apontava para uma lista **vazia**
#: — o cliente ouvia «veja estas» e nao via nenhuma. Sao dois estados
#: diferentes («nao a essa hora, mas ha outras» e «nao nesse dia»), e o §6.5
#: manda o `compose` explicar: duas explicacoes diferentes precisam de dois
#: valores.
SEM_VAGA_NENHUMA: Final = "SEM_VAGA_NENHUMA"

#: A hora que o cliente escreveu admite mais do que uma leitura (criterio 3,
#: «as 5»). Nasce no `slots_collect`, e o que ele faz com ela e **perguntar**:
#: o criterio escreve «gera pergunta de desambiguacao, **nunca palpite**».
HORA_AMBIGUA: Final = "HORA_AMBIGUA"

#: O dominio fechado de `state.avisos` nesta vertical (dicionario §3.36).
#:
#: Os cinco primeiros sao erros tipados que o §6.5 manda o `compose` explicar;
#: o `SLOT_TAKEN` e o `HOLD_EXPIRED` sao os dois codigos novos do modulo
#: `servicos` (KAM-047), que a revisao `0026` poe no `CHECK` da
#: `tool_audit.error_code`; os quatro ultimos nascem em nos nossos.
#:
#: **Nao ha `OUT_OF_STOCK` nem `PRICE_CHANGED`**: sao estados de negocio do
#: catalogo e nao da agenda, e uma entrada sem caminho para a produzir e uma
#: frase que ninguem ve. **Nem as tres violacoes** (`ENTITLEMENT_DENIED`,
#: `TOOL_NOT_ALLOWED`, `TENANT_MISMATCH`): o §6.5 manda bloquear e alertar, e
#: explicar ao cliente que o `tenant_id` nao bateu era dizer-lhe que a fronteira
#: existe e onde ela esta.
#:
#: **Fechado** porque o `compose` decide por valor conhecido: um aviso que ele
#: nao conheca nao tem frase, e ha ensaio a exigir uma frase por valor.
AVISOS: Final = (
    "NOT_FOUND",
    "LIMIT_EXCEEDED",
    "VALIDATION_ERROR",
    "UPSTREAM_TIMEOUT",
    "UPSTREAM_DOWN",
    "SLOT_TAKEN",
    "HOLD_EXPIRED",
    STALE_CONFIRMATION,
    REFERENCIA_EM_FALTA,
    SEM_DISPONIBILIDADE,
    SEM_VAGA_NENHUMA,
    HORA_AMBIGUA,
)

#: As perguntas que o `slots_collect` pode fazer, uma por slot em falta.
#:
#: **Dominio fechado, e e isso que torna «uma pergunta por mensagem»
#: estrutural.** O estado guarda **uma** destas em `slots["pergunta"]` — um
#: campo, nao uma lista —, pelo que duas perguntas no mesmo turno nao sao uma
#: regra que alguem tenha de respeitar: nao ha onde as escrever. O criterio 3
#: pede «pergunta **uma** coisa por mensagem», e um campo singular cumpre-o por
#: construcao enquanto uma lista cumpria-o por disciplina.
PERGUNTAS: Final = (
    "PEDIR_SERVICO",
    "PEDIR_DATA",
    "PEDIR_HORA",
    "DESAMBIGUAR_HORA",
)

#: A pergunta que corresponde a cada slot obrigatorio em falta.
PERGUNTA_DO_SLOT: Final = {
    "servico": "PEDIR_SERVICO",
    "data": "PEDIR_DATA",
    "hora": "PEDIR_HORA",
}

#: Os desfechos da transicao 4 — porque e que um turno nao corre. **Os mesmos
#: tres do Vendedor**: a admissao e do `ingest`, que e partilhado.
RECUSAS: Final = ("turno_repetido", "contacto_bloqueado", "ritmo")

#: Os seis veredictos da guarda de entrada (§8.4). **Os mesmos do Vendedor**: o
#: `guard_in` e o mesmo no.
VEREDICTOS_DE_GUARDA: Final = (
    "ok",
    "injection",
    "abuse",
    "out_of_domain",
    "card_data",
    "sensitive",
)

#: O prefixo do botao de confirmacao desta vertical.
#:
#: **`hold_id` e nao `cart_id`, e e uma normalizacao com decisao escrita.** O
#: `docs/tecnica/02` §6.2 escreve `confirm:{cart_id}` na tabela de tools e o
#: §8.2 escreve `confirm:{hold_id}` na linha «Confirmacao»; os *Detalhes
#: Tecnicos* do bloco mandam «normalizar para `hold_id`». O §6.3 do mesmo
#: documento ja escrevia as duas formas lado a lado — «`confirm:{cart_id}`
#: (Vendedor) | `confirm:{hold_id}` (Servicos)» —, pelo que a tabela do §6.2 e
#: que esta em atraso. Entra no dicionario como nome canonico (emenda 1.47) e a
#: linha do §6.2 fica em `docs/dividas-documentais.md`.
#:
#: **Nao se redeclara o prefixo: importa-se.** O `tls/contexto.py` ja o fixa, e a
#: *docstring* do `Confirmation.referencia` ja escreve «o `cart_id` **ou** o
#: `hold_id`» — a normalizacao estava antecipada no codigo partilhado, e o que
#: faltava era o lado da vertical. Uma segunda constante com o mesmo literal era
#: a forma de as duas divergirem no dia em que o prefixo mudasse.
PREFIXO_DE_CONFIRMACAO: Final = _PREFIXO_PARTILHADO

#: O maximo de opcoes de disponibilidade que se propoem (criterio 4).
#:
#: **Dez, CONFIRMADO e nao *proposta*:** e o limite de linhas de uma lista
#: interactiva da Meta (`docs/tecnica/evidencia/E1_Meta_WhatsApp.md` §7), e
#: muda-lo nao e uma calibracao nossa — e mudar o que a Meta aceita. O mesmo
#: valor esta no `MAXIMO_DE_OPCOES` do modulo `servicos` (KAM-047) e no
#: `MAX_BOTOES` do *renderer* (KAM-032); **le-se daqui para este grafo** e ha
#: ensaio a confrontar os tres, porque tres copias de um limite de terceiro
#: divergem no dia em que alguem corrigir uma.
MAXIMO_DE_OPCOES: Final = 10


#: As saidas do `classify`: a chave que o encaminhador devolve -> o no.
#: **Uma chave para tres intencoes**: `marcar`, `remarcar` e, pela lacuna do
#: §8.1 que o `INTENCOES_DE_SLOTS` documenta, `disponibilidade`.
HANDLES: Final = {
    "slots": "slots_collect",
    "cancel": "cancel_booking",
    "confirm": "confirm_gate",
    "services": "list_services",
    "info": "tools_info",
    "human": "handoff_prepare",
    "other": "safe_reply",
}

#: Os nos de trabalho e o tipo de cada um (`esqueleto.TipoDeNo`).
#:
#: * Os tres `commit` levam o `down -> handoff_prepare` da prosa depois do
#:   diagrama («a tabela de arestas segue a mesma regra `UPSTREAM_*`»). **O
#:   `list_services` nao o leva, e nao e esquecimento**: nem a prosa nem o
#:   criterio 8 o nomeiam, e uma lista de precos que nao chegue explica-se em
#:   `compose`, como o `tools_info`.
#: * O `extras` do `confirm_gate` e o portao do cancelamento que o §6.2 exige
#:   (classe `write`, com botao) e o diagrama nao desenha: o `cancel_booking`
#:   pergunta no primeiro turno e executa quando o botao lho manda. Sem ele,
#:   nenhum cancelamento era possivel nesta vertical (medido no KAM-035). A
#:   lacuna do §8.1 esta em `docs/dividas-documentais.md`.
TRABALHO: Final = {
    "slots_collect": (TipoDeNo.COLLECT, {"segue": "check_availability"}),
    "check_availability": (TipoDeNo.COMMIT, {}),
    "list_services": (TipoDeNo.INFO, {}),
    "tools_info": (TipoDeNo.INFO, {}),
    "cancel_booking": (TipoDeNo.COMMIT, {}),
    "confirm_gate": (TipoDeNo.CONFIRM, {"segue": "book_slot", "extras": {"cancel": "cancel_booking"}}),
    "book_slot": (TipoDeNo.COMMIT, {}),
}

#: As quarenta e sete arestas do grafo, derivadas. Recusa ao carregar o modulo
#: uma declaracao fora do catalogo.
ARESTAS: Final = derivar_arestas(HANDLES, TRABALHO)


def pares() -> frozenset[tuple[str, str]]:
    """As arestas como pares `(de, para)` — o que se compara com o compilado."""
    return frozenset((a.de, a.para) for a in ARESTAS)


def pares_do_compilado(compilado: Any) -> frozenset[tuple[str, str]]:
    """As arestas do grafo **compilado**, lidas do LangGraph.

    E o `get_graph()` do `CompiledStateGraph` e nao a nossa tabela: um teste que
    comparasse a tabela consigo mesma nao prova nada sobre o grafo que vai
    correr. E a licao que o criterio 3 do KAM-027 pagou.
    """
    desenho = compilado.get_graph()
    return frozenset((a.source, a.target) for a in desenho.edges)


def nos_do_compilado(compilado: Any) -> frozenset[str]:
    """Os nos do grafo compilado, **sem** os sentinelas do LangGraph.

    O `__start__` e o `__end__` que o `get_graph()` devolve nao sao nos nossos:
    conta-los dava vinte e quatro onde esta tabela fixa vinte e dois.
    """
    return frozenset(compilado.get_graph().nodes) - {START, END}
