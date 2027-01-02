"""O executor do `search_catalog`: a TLS a falar com o indice (KAM-061).

O `search_catalog` era a quinta tool do Vendedor sem executor, com o credor
KAM-061 (`tls/vendedor.py`). Este modulo e esse credor: liga-a ao
`idx.candidatos` pela camada de resposta do `docs/tecnica/05` §6.3
(`kamba_core.idx.pesquisa`), que junta os candidatos a oferta viva.

## O tenant e o do estado, e so dele

O executor le o `tenant_id` do `ToolContext` (`pedido.ctx`), que a camada
constroi do estado do turno — nunca dos argumentos, que o modelo escreve e o
`ArgumentosDeSearchCatalog` recusa se trouxerem um campo a mais. E a consulta da
camada de resposta **nao tem parametro de tenant**: le o `app.tenant_id` que o
`tenant_guard.tx` poe, o mesmo que a RLS das tres relacoes le.

## O par (pontuador, limiar) do indice real, e o seu dono

O `retrieve` do grafo compara o `score` de cada candidato com um limiar
(`Dependencias.limiar_idx`). O duplo do Vendedor (`verticais/vendedor/fakes.py`)
da um `score` em [0, 1] — a fraccao da designacao que a pergunta cobre — e o
`LIMIAR_IDX = 0.5` do `vendedor/apoio.py` e o limiar **desse** pontuador.

O RRF do §6.2 nao vive nessa escala: com os pesos 0,5 / 0,3 / 0,2 e `k = 60`, o
maximo e cerca de 0,016. Comparado com 0,5, **toda** a pesquisa real caia no
`unknown_reply` — o defeito nao e o valor do limiar, e a escala. Por isso o
`score` que sai daqui e o RRF **normalizado pelo seu maximo teorico**:

    score = o_score / (soma dos pesos dos ramos activos / (p_rrf_k + 1))

Os ramos activos sao os tres com vector e so `tri` e `fts` no modo lexical,
porque sem vector o ramo `sem` nao pode contribuir e o maximo que se alcanca e
o dos outros dois. Um documento no primeiro lugar dos ramos activos da 1,0; no
primeiro lugar so do `fts`, 0,4; so do `tri`, 0,6.

E o limiar deste pontuador e o `LIMIAR_DO_RRF`, *proposta*, que o `__main__`
passa ao grafo junto com o executor. **Os dois estao aqui e mudam juntos.** A
calibracao dos dois e do **KAM-064**, com o *dataset* `golden_search`, pela
letra do bloco KAM-061 («afina so o limiar `pg_trgm` com o dataset»).

**O que o KAM-064 mediu** (divisao `dev`, `eval/search/reports/1.0.0.md`): no
modo lexical, de 0,0 a 0,35 o limiar nao corta nada; a 0,4 corta o posto 1 so
do `fts` e troca falso-positivo em «nao resolvivel» (17,6% -> 5,9%) por
success@3 (0,954 -> 0,883) e zero-result (3% -> 11%, acima do alvo de 8%). O
0,3 fica. **No modo hibrido o 0,3 nao serve**: o ramo `sem` da sempre um posto
1, que normalizado vale 0,5, e nenhuma pergunta fica vazia (falso-positivo
100%). Calibra-se com o modelo real, antes de o vector se ligar: depois do
Piloto, que fica so lexical (ADR-L012), pela linha da pesquisa hibrida do
`specs/INDICE.md` §6.

## O que o limiar *proposta* faz, e o que nao faz

**0,3** deixa passar todo o candidato que o indice devolveu no topo — incluindo
a frase de WhatsApp tipica («quero comprar nike»), que o trigrama da frase
inteira nao apanha e o `fts` com o `or` apanha, a 0,4 — e corta so a cauda do
`fts` abaixo do posto 21, que o `LIMIT 3` da resposta ja corta. Ou seja: no modo
lexical, «nao resolvivel» e **a resposta vazia**, e nao um limiar. **No modo
hibrido nao e assim**: o ramo `sem` devolve sempre os vizinhos mais proximos,
haja ou nao correspondencia, e um so posto 1 vale 0,5. O vector chegou com o
KAM-063 (a `LigacaoVectorial`, que so liga com modelo escolhido), e o limiar do
modo hibrido calibra-se com o dataset do KAM-064.

**E um limite que o modo lexical tem, dito:** uma pergunta que partilhe um so
termo com um produto («quero uma bicicleta azul» e a «Camisa azul») devolve-o, e
o `cart_build` propoe-no — o cliente confirma por botao antes de haver encomenda.
Os algarismos ja nao contam (sao restricao, passo 3 do §5.1). O resto e o par do
KAM-064.
"""

from __future__ import annotations

import functools
import json
import re
import time
from collections.abc import Callable
from typing import Any, Final

from kamba_core.idx import ajuda, descricao, pesquisa
from kamba_core.idx import sugestoes as sugestoes_mod
from kamba_core.idx.embeddings import ConsultaVectorial
from kamba_core.idx.metricas import METRICAS as METRICAS_DO_IDX

from .erros import VALIDATION_ERROR
from .especificacoes import ErroDeBackend, Pedido, Resposta
from .get_store_info import _e_cancelamento
from .procura_do_dia import TECTO_MS, contar

#: O limiar do `retrieve` contra o `score` normalizado deste modulo. *Proposta*;
#: calibra-se no KAM-064 (ver a nota do modulo).
LIMIAR_DO_RRF: Final = 0.3

#: Os pesos e o `k` com que o `idx.candidatos` corre: os da omissao do §6.2,
#: que a camada de resposta nao muda. Escritos aqui porque o maximo teorico do
#: RRF e funcao deles.
PESOS: Final = {"sem": 0.5, "tri": 0.3, "fts": 0.2}
RRF_K: Final = 60

#: O unico filtro que o `search_catalog` aceita, e e o do §6.3: o tecto de preco,
#: em unidade menor inteira, aplicado na oferta viva e nunca no indice.
FILTRO_DE_PRECO: Final = "max_preco_minor"

#: KAM-387. O que o grafo pede quando a pesquisa nao serve: as categorias da loja, as alternativas
#: a um `sku` esgotado, ou se a referencia existe. Cada um vem sozinho, e nao pesquisa.
FILTRO_DAS_CATEGORIAS: Final = "categorias"
#: KAM-670. O valor do filtro que as pede todas, e nao so as tres da ajuda.
TODAS_AS_CATEGORIAS: Final = "todas"
FILTRO_DAS_ALTERNATIVAS: Final = "alternativas_a"
#: O artigo cuja referencia o texto diz, e mais nada: sem ele, nao pesquisa.
FILTRO_DA_REFERENCIA: Final = "referencia"
#: KAM-413. O que juntar a um carrinho: os `sku` dele em JSON, o que se acabou de juntar a frente.
FILTRO_DAS_SUGESTOES: Final = "sugestoes_para"

#: KAM-641. Os mais baratos da loja: o tecto em unidade menor, ou vazio se o cliente nao disse nenhum.
FILTRO_PELO_PRECO: Final = "pelo_preco"

_DA_AJUDA: Final = frozenset(
    (FILTRO_DAS_CATEGORIAS, FILTRO_DAS_ALTERNATIVAS, FILTRO_DA_REFERENCIA, FILTRO_DAS_SUGESTOES, FILTRO_PELO_PRECO)
)

#: Quanto a leitura da referencia pode levar do tecto da pesquisa. *Proposta*.
TECTO_DA_REFERENCIA_MS: Final = 300

#: Quanto a leitura dos artigos do tipo descrito pode levar do tecto da pesquisa (KAM-415). *Proposta*.
TECTO_DA_DESCRICAO_MS: Final = 500

#: Um inteiro nao negativo que cabe num `bigint`: ate 18 algarismos ASCII.
_INTEIRO_NAO_NEGATIVO: Final = re.compile(r"[0-9]{1,18}")


def maximo_teorico(*, hibrido: bool) -> float:
    """O maior `o_score` que o RRF pode dar, com os ramos activos."""
    activos = ("sem", "tri", "fts") if hibrido else ("tri", "fts")
    return sum(PESOS[ramo] for ramo in activos) / (RRF_K + 1)


def score_normalizado(o_score: float, *, hibrido: bool) -> float:
    """O `o_score` do RRF em [0, 1], pelo maximo teorico dos ramos activos."""
    return min(1.0, max(0.0, o_score / maximo_teorico(hibrido=hibrido)))


def _tecto_de_preco(filtros: dict[str, str]) -> int | None:
    desconhecidos = sorted(set(filtros) - {FILTRO_DE_PRECO})
    if desconhecidos:
        raise ErroDeBackend(
            VALIDATION_ERROR,
            f"filtro(s) que a pesquisa nao conhece: {', '.join(desconhecidos)}",
        )
    bruto = filtros.get(FILTRO_DE_PRECO)
    if bruto is None:
        return None
    # ASCII e no maximo 18 algarismos, e nao `str.isdigit`: este aceita «²», que
    # o `int` recusa com `ValueError`, e um valor acima do `bigint` rebentava na
    # base em vez de voltar como `VALIDATION_ERROR` (achado 9 da revisao).
    if not _INTEIRO_NAO_NEGATIVO.fullmatch(bruto):
        raise ErroDeBackend(
            VALIDATION_ERROR,
            f"`{FILTRO_DE_PRECO}` e unidade menor inteira e nao negativa",
        )
    return int(bruto)


class LigacaoVectorial:
    """O fio entre o executor e a `ConsultaVectorial`, ligado no arranque.

    Pela razao da `CredencialDoCom` do `__main__`: o catalogo da ToolLayer
    constroi-se **antes** do cliente do gateway, e o executor nasce sem ele. Ao
    contrario daquela, **nao levanta** sem ligacao: sem vector a pesquisa e
    lexical, que e o estado de repouso enquanto o `kamba-embed` nao tem modelo.
    """

    __slots__ = ("_vectorial",)

    def __init__(self) -> None:
        self._vectorial: ConsultaVectorial | None = None

    def ligar(self, vectorial: ConsultaVectorial | None) -> None:
        self._vectorial = vectorial

    @property
    def actual(self) -> ConsultaVectorial | None:
        return self._vectorial


def _ajudar(pedido: Pedido, filtros: dict[str, str], *, com_codigo: bool = False) -> Resposta:
    """As alternativas a um artigo ou, sem elas, as categorias da loja (KAM-387).

    Nao soma ao que se procurou na loja nem a metrica da pesquisa: o cliente nao pesquisou nada.
    """
    if len(filtros) != 1:
        raise ErroDeBackend(VALIDATION_ERROR, "a ajuda da pesquisa pede-se sem outros filtros")
    inicio = time.perf_counter()
    if FILTRO_DA_REFERENCIA in filtros:
        return Resposta(data={"candidatos": _pela_referencia(pedido, com_codigo)})
    if FILTRO_DAS_SUGESTOES in filtros:
        return Resposta(data={"candidatos": _sugestoes(pedido, filtros[FILTRO_DAS_SUGESTOES])})
    if FILTRO_PELO_PRECO in filtros:
        return _pelo_preco(pedido, filtros[FILTRO_PELO_PRECO])
    dados: dict[str, Any] = {"candidatos": (), "categorias": ()}
    sku = filtros.get(FILTRO_DAS_ALTERNATIVAS)
    try:
        if sku is not None:
            dados["candidatos"] = tuple(
                {**linha, "score": 1.0}
                for linha in ajuda.alternativas(
                    pedido.ligacao, pedido.ctx.tenant_id, sku, tecto_ms=pedido.timeout_ms
                )
            )
        if not dados["candidatos"]:
            gasto = (time.perf_counter() - inicio) * 1_000
            todas = filtros.get(FILTRO_DAS_CATEGORIAS) == TODAS_AS_CATEGORIAS
            dados["categorias"] = ajuda.categorias_da_loja(
                pedido.ligacao,
                pedido.ctx.tenant_id,
                "" if todas else pedido.args.query,
                tecto_ms=int(pedido.timeout_ms - gasto),
                maximo=ajuda.MAXIMO_DE_CATEGORIAS if todas else ajuda.MAXIMO_DE_AJUDAS,
            )
    except Exception as erro:
        if _e_cancelamento(erro):
            raise TimeoutError(f"a ajuda da pesquisa passou do tecto de {pedido.timeout_ms} ms") from erro
        raise
    return Resposta(data=dados)


def _pelo_preco(pedido: Pedido, dito: str) -> Resposta:
    """Os mais baratos da loja, ate ao que o cliente quer gastar (KAM-641)."""
    tecto = _tecto_de_preco({FILTRO_DE_PRECO: dito} if dito else {})
    try:
        lidos, cabem = ajuda.pelo_preco(
            pedido.ligacao, pedido.ctx.tenant_id, tecto, tecto_ms=pedido.timeout_ms
        )
    except Exception as erro:
        if _e_cancelamento(erro):
            raise TimeoutError(f"os mais baratos passaram do tecto de {pedido.timeout_ms} ms") from erro
        raise
    return Resposta(
        data={
            "candidatos": tuple({**linha, "score": 1.0} for linha in lidos),
            # O mesmo nome da pesquisa com filtros: o cliente le que nada cabe nesse preco.
            **({} if cabem or not lidos else {"filtros_largados": ("preco",)}),
        }
    )


def _sugestoes(pedido: Pedido, carrinho: str) -> tuple[dict[str, Any], ...]:
    """O que juntar ao carrinho (KAM-413): nada, se a loja as desligou."""
    try:
        skus = json.loads(carrinho)
    except ValueError:
        skus = None
    if not isinstance(skus, list) or not all(isinstance(s, str) for s in skus):
        raise ErroDeBackend(VALIDATION_ERROR, f"`{FILTRO_DAS_SUGESTOES}` leva uma lista de `sku`")
    try:
        lidas = sugestoes_mod.sugestoes(
            pedido.ligacao, pedido.ctx.tenant_id, skus, tecto_ms=pedido.timeout_ms
        )
    except Exception as erro:
        if _e_cancelamento(erro):
            raise TimeoutError(f"as sugestoes passaram do tecto de {pedido.timeout_ms} ms") from erro
        raise
    return tuple({**linha, "score": 1.0} for linha in lidas)


def executar(
    pedido: Pedido,
    ligacao: LigacaoVectorial | None = None,
    *,
    esgotados_no_fim: bool = False,
    com_filtros: bool = False,
    com_referencia: bool = False,
    com_codigo: bool = False,
    por_descricao: bool = False,
    descricao_sem_tempo: Callable[[], None] | None = None,
    contar_procura: Callable[[str], None] | None = None,
) -> Resposta:
    """`search_catalog(query, filtros)`: ate tres candidatos, com `score` em [0, 1].

    Cada candidato e a linha do contrato do §6.3 e o `score` normalizado. **Sem
    *facts***, como o duplo: o preco que o cliente le vem do `get_price_stock`
    do turno, e o `retrieve` so guarda `sku`, `nome` e `preco_tipo`.

    Com a `ligacao` ligada, tenta o modo hibrido (KAM-063); o modo que correu
    vem da `Procura` e decide **as duas coisas** que dependem dele: o maximo
    teorico do pontuador e a etiqueta `modo` das metricas.

    Com `com_filtros` (KAM-386), a marca, a categoria e as caracteristicas do pedido filtram com o
    preco, e os que se largaram por esvaziarem voltam em `filtros_largados`.

    Com `esgotados_no_fim` (KAM-390), um esgotado so sai se os disponiveis nao
    encherem a resposta, ou se for o que melhor casa com a pergunta.

    Com `com_referencia` (KAM-387), quem escreve a referencia de um artigo recebe esse artigo, e nao
    os que tem palavras parecidas. Com `com_codigo` (KAM-385), tambem quem escreve o codigo de barras,
    ou a referencia sem os hifenes.

    Com `por_descricao` (KAM-415), quem diz para que serve o artigo, ou lhe chama outro nome, recebe os
    desse tipo, com `descrito`; e o que so partilha uma palavra com a descricao vai como parecido. O
    `descricao_sem_tempo` diz a quem opera que a leitura passou do tecto, sem o texto do cliente.

    Com `contar_procura` (KAM-412), a pesquisa soma ao que se procurou na loja
    (`procura_do_dia`), e e ele quem recebe o nome do erro de uma contagem
    perdida. Um «ver mais» e a mesma pesquisa e nao soma outra vez.
    """
    if pedido.ligacao is None:
        raise RuntimeError(
            "o `search_catalog` le o `idx` e precisa de ligacao. Uma especificacao "
            "de backend `idx` sem tomada e defeito de registo, nao resposta"
        )
    filtros = dict(pedido.args.filtros)
    if _DA_AJUDA & set(filtros):
        return _ajudar(pedido, filtros, com_codigo=com_codigo)
    tecto_de_preco = _tecto_de_preco(filtros)
    # O prazo do vector cabe no tecto da tool: quem o corta e o `procurar`,
    # que conta tambem o tempo da porta e da primeira transaccao.
    vectorial = ligacao.actual if ligacao is not None else None
    # KAM-356: a paginacao «ver mais» chega **fora dos args** (o `Pedido.paginacao`),
    # porque o cursor e estado opaco do turno e nao argumento do modelo. Sem ela, e
    # a resposta de tres linhas de hoje (§6.3, `LIMITE_DA_RESPOSTA`).
    extra: dict[str, Any] = {}
    if pedido.paginacao:
        extra = {
            "pagina": True,
            "limite": int(pedido.paginacao.get("limite", pesquisa.LIMITE_DA_PAGINA)),
            "cursor_da_pagina": pedido.paginacao.get("cursor"),
        }
    inicio = time.perf_counter()
    tecto_ms = pedido.timeout_ms
    if com_referencia and not (pedido.paginacao or {}).get("cursor"):
        com_ela = _pela_referencia(pedido, com_codigo)
        if com_ela:
            if contar_procura is not None:
                contar(pedido, "", (str(c["sku"]) for c in com_ela), contar_procura)
            return Resposta(
                data={
                    "candidatos": com_ela,
                    # Duas referencias numa compra: mostram-se, para nao levar so uma calada.
                    **({"so_parecidos": True} if len(com_ela) > 1 else {}),
                    **({"ha_mais": False, "proximo_cursor": None} if pedido.paginacao else {}),
                }
            )
        tecto_ms = max(1, int(tecto_ms - (time.perf_counter() - inicio) * 1_000))
    try:
        procura = pesquisa.procurar(
            pedido.ligacao,
            pedido.ctx.tenant_id,
            pedido.args.query,
            max_preco_minor=tecto_de_preco,
            tecto_ms=tecto_ms,
            vectorial=vectorial,
            esgotados_no_fim=esgotados_no_fim,
            com_filtros=com_filtros,
            **extra,
        )
    except Exception as erro:
        # O tecto do servidor volta como `UPSTREAM_TIMEOUT`, pela razao do
        # `get_store_info`: o `camada.py` so reconhece `TimeoutError`.
        if _e_cancelamento(erro):
            raise TimeoutError(
                f"a pesquisa passou do tecto de {pedido.timeout_ms} ms"
            ) from erro
        raise
    if por_descricao and not (pedido.paginacao or {}).get("cursor"):
        procura = _pela_descricao(
            pedido, procura, limite=extra.get("limite", pesquisa.LIMITE_DA_RESPOSTA),
            tecto_ms=int(tecto_ms - (time.perf_counter() - inicio) * 1_000), sem_tempo=descricao_sem_tempo,
        )
    # KAM-386: o que casa com o produto, a marca ou outra coisa pedida serve, ainda que haja muitos
    # a frente dele pelas palavras: a posicao no RRF so diz a ordem.
    piso = LIMIAR_DO_RRF if procura.casam else 0.0
    # **Uma variavel e nao dois literais**: o mesmo facto decide o maximo
    # teorico do pontuador e a etiqueta `modo` das metricas (KAM-193), e e o
    # modo que **correu**, lido da `Procura` — nao o que se pediu.
    hibrido = procura.modo == pesquisa.MODO_HIBRIDO
    # So a pesquisa que respondeu entra na serie (KAM-193). Uma que passou do
    # tecto tinha a duracao do tecto e nao a da pesquisa, e um *gauge* com o
    # ultimo valor ficava preso ao numero que o chamador escolheu. **O limite
    # disto, dito:** a falta conta-se no `agr_tool_erros_total{codigo}` da
    # ToolLayer, que soma as tools todas e nao diz qual falhou, pelo que o
    # `idx_mode` nao tem denominador para uma taxa de falha **da pesquisa**. E
    # quando o tecto que estoura e o da camada (`asyncio.wait_for`), a camada
    # responde `UPSTREAM_TIMEOUT` sem esperar por este executor: se a pesquisa
    # acabar depois, ela entra aqui como resposta, com a duracao longa. A
    # pergunta **nao** passa para a metrica: o registo so recebe o modo, a
    # duracao e o numero de candidatos.
    METRICAS_DO_IDX.registar_pesquisa(
        modo="hibrido" if hibrido else "lexical",
        duracao_ms=(time.perf_counter() - inicio) * 1_000,
        resultados=len(procura.linhas),
    )
    dados: dict[str, Any]
    if pedido.paginacao:
        # KAM-356: o limiar do pontuador (`LIMIAR_DO_RRF`) aplica-se **aqui**,
        # antes de decidir a pagina, e nao so no grafo. A consulta trouxe
        # `limite+1` linhas cruas, ordenadas por `o_score` desc; o grafo so mostra
        # as acima do limiar. Aparar pela conta crua (como o `procurar` faz, sem
        # conhecer o pontuador) deixava o «ver mais» levar a uma pagina onde
        # **todas** as linhas ficam abaixo do limiar — um beco sem ofertas (achado
        # 1 da revisao adversarial). Como a ordem e por score desc, as aceites sao
        # um prefixo: se houver uma `limite+1`-esima aceite, ha pagina seguinte, e
        # o cursor sai da ultima **mostrada**. Com os esgotados no fim (KAM-390) a
        # ordem e por score dentro de cada metade: uma pagina que o limiar apara
        # fecha a pesquisa, e os esgotados que viriam a seguir nao se oferecem.
        limite_da_pagina = int(pedido.paginacao.get("limite", pesquisa.LIMITE_DA_PAGINA))
        aceites = [
            (linha, o_score, no_fim)
            for (linha, o_score), no_fim in zip(
                procura.linhas, procura.no_fim or (False,) * len(procura.linhas), strict=True
            )
            if max(piso, score_normalizado(o_score, hibrido=hibrido)) >= LIMIAR_DO_RRF
        ]
        ha_mais = len(aceites) > limite_da_pagina
        mostradas = aceites[:limite_da_pagina]
        candidatos = [
            {**linha, "score": max(piso, round(score_normalizado(o_score, hibrido=hibrido), 4))}
            for linha, o_score, _ in mostradas
        ]
        dados = {"candidatos": tuple(candidatos), "ha_mais": ha_mais}
        # shortcut: o cursor guarda o `o_score` cru e o keyset compara-o directo,
        # por isso a paginacao assume o mesmo modo (lexical/hibrido) entre paginas.
        # No Piloto so corre lexical (sem modelo escolhido), logo nao muda. Rever
        # quando o hibrido ligar (KAM-063): fixar o modo no cursor e dar
        # PESQUISA_EXPIRADA numa mudanca de modo (achado 2 da revisao adversarial).
        if ha_mais and mostradas:
            ultima_linha, ultimo_score, no_fim = mostradas[-1]
            dados["proximo_cursor"] = pesquisa.codificar_cursor(
                ultimo_score, ultima_linha["preco_minor"], ultima_linha["sku"],
                no_fim=no_fim,
            )
        else:
            dados["proximo_cursor"] = None
    else:
        candidatos = [
            {**linha, "score": max(piso, round(score_normalizado(score, hibrido=hibrido), 4))}
            for linha, score in procura.linhas
        ]
        dados = {"candidatos": tuple(candidatos)}
    if procura.largados:
        dados["filtros_largados"] = procura.largados
    if procura.so_parecidos:
        dados["so_parecidos"] = True
    if procura.descrito:
        dados["descrito"] = True
    if procura.do_tipo and len(candidatos) > 1:
        # KAM-668. O cliente disse o que quer («um rato»), e nao qual: a loja tem varios.
        dados["por_escolher"] = True
    pergunta = pergunta_da_normalizacao(procura.normalizacao)
    if pergunta is not None:
        dados["pergunta"] = pergunta
    # So com tempo de sobra: uma contagem nao gasta o fim do tecto da tool.
    if (
        contar_procura is not None
        and procura.normalizacao is not None
        and not (pedido.paginacao or {}).get("cursor")
        and not (pedido.paginacao or {}).get("ja_contada")
        and pedido.timeout_ms - (time.perf_counter() - inicio) * 1_000 > 2 * TECTO_MS
    ):
        contar(
            pedido,
            procura.normalizacao.q_norm,
            # Com estas perguntas o `retrieve` larga os candidatos, e o cliente ve so a pergunta.
            () if pergunta in ("TERMO_AMBIGUO", "MOEDA_ESTRANGEIRA")
            else (str(c["sku"]) for c in candidatos if c["score"] >= LIMIAR_DO_RRF),
            contar_procura,
        )
    return Resposta(data=dados)


def _pela_referencia(pedido: Pedido, com_codigo: bool) -> tuple[dict[str, Any], ...]:
    """O artigo cuja referencia o cliente escreveu. Uma leitura demorada nao tira a pesquisa."""
    try:
        linhas = ajuda.por_referencia(
            pedido.ligacao,
            pedido.ctx.tenant_id,
            pedido.args.query,
            tecto_ms=TECTO_DA_REFERENCIA_MS,
            com_codigo=com_codigo,
        )
    except Exception as erro:
        if _e_cancelamento(erro):
            return ()
        raise
    return tuple({**linha, "score": 1.0} for linha in linhas)


def _pela_descricao(
    pedido: Pedido, procura: pesquisa.Procura, *, limite: int, tecto_ms: int, sem_tempo: Callable[[], None] | None
) -> pesquisa.Procura:
    """A pesquisa com o que a descricao acha (KAM-415). Uma leitura demorada deixa a que ja havia."""
    texto = pedido.args.query
    if tecto_ms <= 0:
        return descricao.sem_leitura(texto, procura)
    try:
        return descricao.completar(
            pedido.ligacao, pedido.ctx.tenant_id, texto, procura,
            limite=limite, tecto_ms=min(tecto_ms, TECTO_DA_DESCRICAO_MS),
        )
    except Exception as erro:
        if _e_cancelamento(erro):
            if sem_tempo is not None:
                sem_tempo()
            return descricao.sem_leitura(texto, procura)
        raise


def pergunta_da_normalizacao(normalizacao: Any) -> str | None:
    """A pergunta que a normalizacao pede ao AGR, ou `None` (KAM-062).

    Uma so, pela ordem do `PERGUNTAS_DO_IDX` do grafo: a ambiguidade primeiro
    (o que o cliente quer), depois a moeda (quanto quer gastar), depois a
    palavra desconhecida. **O codigo, e nunca a palavra**: o termo do cliente
    nao vai para o estado nem para a auditoria da tool.

    **Quem decide se pergunta e o `retrieve`**, e nao este executor: a palavra
    desconhecida so pergunta quando nenhum candidato passa o limiar do grafo, e
    o limiar e dele. Com o lexico vazio — o estado de producao enquanto o do
    §5.1 nao for validado —, «quero comprar arroz» tem «quero» e «comprar» fora
    do vocabulario da loja, e perguntar por elas trocava todo o pedido tipico
    de WhatsApp por uma pergunta (medido no `TestLigacaoDoAgr` do *gate* 8).
    """
    if normalizacao is None:
        return None
    if normalizacao.desambiguacoes:
        return "TERMO_AMBIGUO"
    if normalizacao.restricoes.moeda:
        return "MOEDA_ESTRANGEIRA"
    if normalizacao.tokens_nao_resolvidos:
        return "TERMO_DESCONHECIDO"
    return None


def executores_do_idx(
    ligacao: LigacaoVectorial | None = None,
    *,
    esgotados_no_fim: bool = False,
    com_filtros: bool = False,
    com_referencia: bool = False,
    com_codigo: bool = False,
    por_descricao: bool = False,
    descricao_sem_tempo: Callable[[], None] | None = None,
    contar_procura: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """O executor do `search_catalog`, pelo nome canonico da tool."""
    if ligacao is None and not esgotados_no_fim and not com_filtros and not com_referencia and not por_descricao and contar_procura is None:
        return {"search_catalog": executar}
    return {
        "search_catalog": functools.partial(
            executar,
            ligacao=ligacao,
            esgotados_no_fim=esgotados_no_fim,
            com_filtros=com_filtros,
            com_referencia=com_referencia,
            com_codigo=com_codigo,
            por_descricao=por_descricao,
            descricao_sem_tempo=descricao_sem_tempo,
            contar_procura=contar_procura,
        )
    }


__all__ = [
    "FILTRO_DAS_ALTERNATIVAS",
    "FILTRO_DA_REFERENCIA",
    "FILTRO_DAS_CATEGORIAS",
    "TODAS_AS_CATEGORIAS",
    "FILTRO_DAS_SUGESTOES",
    "FILTRO_DE_PRECO",
    "LIMIAR_DO_RRF",
    "LigacaoVectorial",
    "executar",
    "executores_do_idx",
    "pergunta_da_normalizacao",
    "maximo_teorico",
    "score_normalizado",
]
