"""Etapa **pesquisa**: procurar o artigo (`retrieve`, `tools_read`) e a loja
(`tools_info`).
"""

from __future__ import annotations

import asyncio
import datetime
from collections.abc import Mapping
from typing import Any

from kamba_core.catalogo.categorias import NOMES
from kamba_core.idx.ajuda import tipo_da_loja
from kamba_core.idx.pesquisa import LIMITE_DA_PAGINA, LIMITE_DO_TOTAL

from ...saida import OPCAO_O_QUE_VENDE, PREFIXO_DA_CATEGORIA, PREFIXO_DE_MAIS
from ...moradas_de_entrega import MoradaPorGuardar
from ...validador.normalizacao import kz_display
from ...validador.render import PREFIXO_DE_QUANTIDADE
from ...tls.erros import NOT_FOUND
from ...tls.idx import FILTRO_PELO_PRECO
from ...tls.levantamento import factos_das_linhas
from ...tls.vendedor import LIMITE_DA_QUERY
from .ajuda import categorias_a_venda, com_alternativas, com_categorias, pergunta_pela_loja
from .apoio import (
    Dependencias,
    _aviso_do_erro,
    _avisos_com,
    _botao_do_turno,
    _com_retry,
    _invocar,
    _oferta_crua,
    _opcao_do_turno,
)
from .arestas import (
    NADA_COM_TUDO,
    NADA_NESSE_PRECO,
    PELA_DESCRICAO,
    PERGUNTAS_DO_IDX,
    PESQUISA_EXPIRADA,
    QUAL_DAS_OPCOES,
    TERMO_DESCONHECIDO,
)
from .assuntos import TAXA, decidido
from .ficha import ler_ficha
from .foto import com_a_foto
from .leitura import _texto_a_tratar, e_saudacao, sem_o_rodeio, so_pelo_preco
from .perguntas import opcoes_abertas, pergunta_do_id
from .variantes import ao_comprar, com_a_escolha_de_agora


def _query_de(texto: str) -> str:
    """O que se procura numa mensagem, dentro do comprimento que a tool aceita.

    **Truncar e melhor do que recusar em silencio.** O `max_length` do modelo
    recusava uma pergunta de 280 caracteres no passo 3 do `invoke`, e o cliente
    recebia «nao encontrei nada no catalogo» — uma avaria nossa a responder como
    uma ausencia de catalogo (achado 14 da revisao adversarial). A extraccao a
    serio do que se procura numa frase e da normalizacao PT-AO (KAM-062); isto e o
    limite declarado, e corta pelo fim porque o inicio de uma pergunta e onde o
    produto costuma estar.

    Uma mensagem vazia continua a ser recusada pelo `min_length`, e isso esta
    certo: nao se pesquisa o nada.
    """
    # KAM-426: num lote, a saudacao nao se pesquisa, e o que se corta sao as mensagens mais
    # antigas: «quero a camisa azul» depois de um texto longo e que diz o produto.
    linhas = [sem_o_rodeio(linha) for linha in texto.split("\n") if linha.strip()]  # KAM-674
    linhas = [linha for linha in linhas if not e_saudacao(linha)] or linhas
    while len(linhas) > 1 and len(" ".join(linhas)) > LIMITE_DA_QUERY:
        linhas.pop(0)
    return " ".join(linhas)[:LIMITE_DA_QUERY] if linhas else texto[:LIMITE_DA_QUERY]


def retrieve(deps: Dependencias):
    """Linhas 18 e 19: a pesquisa, confrontada com o limiar do IDX.

    Com a jornada e a paginacao ligadas a resposta e paginada (KAM-356): cada pagina tem cinco
    ofertas, ate quinze no total, e o `search_catalog` leva o cursor pelo canal
    `paginacao` (fora dos args). Um `mais:{cursor}` continua a pagina; um cursor
    velho responde «a pesquisa expirou».
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        a_repetir = (estado.get("escolha_do_turno") or {}).get("repetir")
        if a_repetir:
            # KAM-458: a resposta casa com mais do que uma. Lidas outra vez, com o preco de agora.
            lido = await _artigos(deps, estado, a_repetir)
            if not lido.ok:
                return {"ofertas": (), "avisos": _avisos_com(estado, _aviso_do_erro(lido))}
            return {
                "ofertas": tuple(_oferta_crua(l) for l in lido.data.get("linhas") or ()),
                "avisos": _avisos_com(estado, QUAL_DAS_OPCOES),
            }
        escolhida, da_loja = _opcao_do_turno(estado), None
        categoria = escolhida[1] if escolhida and escolhida[0] == PREFIXO_DA_CATEGORIA else None
        if deps.ajuda_na_pesquisa and _botao_do_turno(estado) == OPCAO_O_QUE_VENDE:
            # KAM-670. Com uma so categoria, uma lista de uma linha era um toque a mais: abrem-se os artigos dela.
            categorias = await categorias_a_venda(deps, estado)
            if len(categorias) != 1:
                return pergunta_pela_loja(categorias)
            da_loja = categoria = categorias[0]
        if escolhida is not None and categoria is None and escolhida[0] != PREFIXO_DE_QUANTIDADE:
            # KAM-375 (*select-first*): um resultado ou uma variante tocados numa
            # `lista` sao **esse** `sku`, e nao se pesquisa o rotulo. A leitura
            # confirma que o `sku` existe no catalogo deste *tenant*: o id volta
            # do canal, e um que o COM nao conhece sai pela aresta 19.
            lido = await _invocar(deps, estado, "get_price_stock", {"skus": (escolhida[1],)})
            if not lido.ok:
                aviso = _aviso_do_erro(lido)
                restam = ()
                if aviso == NOT_FOUND:
                    # KAM-458: o artigo ja nao existe. Mostram-se os outros da mesma lista.
                    aberta = await opcoes_abertas(deps, estado)
                    tocado = _botao_do_turno(estado)
                    if aberta is not None and any(o.id == tocado for o in aberta.opcoes):
                        outros = [{"id": o.id} for o in aberta.opcoes if o.id != tocado]
                        lidos = await _artigos(deps, estado, outros)
                        restam = tuple(lidos.data.get("linhas") or ()) if lidos and lidos.ok else ()
                return {
                    "ofertas": tuple(_oferta_crua(l) for l in restam),
                    "avisos": _avisos_com(estado, aviso),
                }
            return {"ofertas": tuple(_oferta_crua(l) for l in (lido.data.get("linhas") or ())[:1])}
        paginar = deps.jornada and deps.paginacao
        e_ver_mais = paginar and _botao_do_turno(estado).startswith(PREFIXO_DE_MAIS)
        continuacao = _continuacao_valida(deps, estado) if e_ver_mais else None
        if e_ver_mais and continuacao is None:
            # KAM-356: «ver mais» velho ou expirado — nao reabre a pagina antiga.
            return {
                "ofertas": (),
                "avisos": _avisos_com(estado, PESQUISA_EXPIRADA),
                "paginacao": None,
            }
        if continuacao is not None:
            query = continuacao["query"]
            paginacao = {"cursor": continuacao["cursor"], "limite": LIMITE_DA_PAGINA}
            total_anterior = int(continuacao.get("total") or 0)
        else:
            # KAM-387: uma categoria tocada pesquisa-se pelo nome que a pede inteira (KAM-386), e um tipo
            # pelo texto da loja (KAM-668).
            query = (tipo_da_loja(categoria) or NOMES[categoria][0]) if categoria else _query_de(_texto_a_tratar(estado))
            paginacao = {"cursor": None, "limite": LIMITE_DA_PAGINA} if paginar else None
            total_anterior = 0
        pelo_preco = None
        if deps.ajuda_na_pesquisa and continuacao is None and not categoria:
            pelo_preco = so_pelo_preco(_texto_a_tratar(estado))
        if pelo_preco is not None:
            # KAM-641. «o mais barato» a frente de uma lista e o mais barato dela.
            da_lista = await _o_mais_barato_da_lista(deps, estado) if pelo_preco[0] is None else None
            if da_lista is not None:
                return da_lista
            paginar, paginacao = False, None
            tecto = "" if pelo_preco[0] is None else str(pelo_preco[0])
            pedido = {"query": query, "filtros": {FILTRO_PELO_PRECO: tecto}}
        else:
            pedido = {"query": query}
        resultado = await _invocar(deps, estado, "search_catalog", pedido, paginacao=paginacao)
        anterior = estado.get("orcamento")
        if (
            isinstance(anterior, Mapping)
            and anterior.get("negociacao")
            and not _ha_candidatos(deps, resultado)
        ):
            # KAM-220: «e com dez por cento de desconto?» nao nomeia produto. O
            # do ultimo orcamento volta como oferta, e o `tools_read` completa-o
            # pelo `get_price_stock` — o modo **e o nome** vem do catalogo, e nao
            # daqui: a `OfferView` do COM traz o nome desde o KAM-331.
            return {
                "ofertas": (
                    {"sku": str(anterior["sku"]), "nome": "", "preco_tipo": "sob_consulta"},
                )
            }
        pergunta = resultado.data.get("pergunta") if resultado.ok else None
        acima = [
            candidato
            for candidato in (resultado.data.get("candidatos") or () if resultado.ok else ())
            if float(candidato.get("score", 0)) >= deps.limiar_idx
        ]
        # KAM-062: a normalizacao pede uma pergunta. O termo ambiguo e a moeda
        # estrangeira perguntam **sempre** — mostrar candidatos era escolher um
        # sentido, ou ignorar um tecto, em silencio. A palavra desconhecida so
        # pergunta se nada passou o limiar: com o lexico vazio, «quero comprar
        # arroz» tem duas palavras que a loja nao conhece, e a pesquisa
        # encontrou o arroz. O limiar decide aqui, e nao no executor, porque e
        # aqui que ele vive (achado 6 da revisao adversarial).
        if pergunta in PERGUNTAS_DO_IDX and not (pergunta == TERMO_DESCONHECIDO and acima):
            # Sem ofertas, o turno sai pela aresta 19 e o `unknown_reply` faz
            # **uma** pergunta.
            return {"ofertas": (), "avisos": _avisos_com(estado, pergunta)}
        if not resultado.ok:
            # O §7.3 da ao `retrieve` **duas** arestas e nenhuma e `handoff`:
            # uma falha do IDX sai pelo `unknown_reply`, com o texto de «nao
            # encontrei». Fica dito porque e uma avaria a parecer-se com uma
            # ausencia; esta registado nas dividas documentais, com credor.
            return {
                "ofertas": (),
                "avisos": _avisos_com(estado, _aviso_do_erro(resultado)),
            }
        if da_loja is not None and not acima:
            return pergunta_pela_loja(())  # esgotou entretanto: nao procurou nada, e nao se lhe diz que nao ha
        delta: dict[str, Any] = {"ofertas": tuple(_oferta_crua(c) for c in acima)}
        aviso = aviso_dos_filtros(resultado)
        if aviso is not None and acima and continuacao is None:
            # KAM-386. O «ver mais» continua a mesma lista, e o cliente ja leu o aviso.
            delta["avisos"] = _avisos_com(estado, aviso)
        if paginar:
            # KAM-356: o cursor da pagina seguinte (ou `None` no fim) — e o que o
            # `compose` le para mostrar, ou nao, o botao «ver mais».
            delta["paginacao"] = _proxima_continuacao(deps, query, resultado, total_anterior)
        return delta

    async def com_a_jornada(estado: dict[str, Any]) -> dict[str, Any]:
        delta = await com_categorias(deps, estado, await no(estado))
        delta = com_a_escolha_de_agora(estado, delta)
        if deps.jornada:
            if "paginacao" not in delta:
                # KAM-356: um turno que nao listou (pergunta, falha, negociacao)
                # encerra a continuacao — um «ver mais» posterior ja nao e desta.
                delta = dict(delta, paginacao=None)
            if not delta.get("ofertas"):
                # KAM-358 (achado 4): uma pesquisa sem artigo larga o «esse»
                # anterior — o cliente mudou de assunto, e o «quero 2» seguinte
                # nao e da camisa.
                delta = dict(delta, ultima_oferta=None)
        return delta

    return com_a_jornada


async def _o_mais_barato_da_lista(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O delta com o mais barato dos artigos que o cliente tem no ecra, ou `None` se la nao ha dois com preco."""
    aberta = await opcoes_abertas(deps, estado)
    mostrados = [{"id": o.id} for o in aberta.opcoes if pergunta_do_id(o.id) == "resultados"] if aberta else []
    if len(mostrados) < 2:
        return None
    lido = await _artigos(deps, estado, mostrados)
    precos = {f.sku: f.value for f in lido.facts if f.kind == "price"} if lido is not None and lido.ok else {}
    linhas = [l for l in lido.data.get("linhas") or () if str(l["sku"]) in precos] if precos else []
    if len(linhas) < 2:
        return None
    esgotados = {f.sku for f in lido.facts if f.kind == "stock" and f.value == 0}
    linhas = [l for l in linhas if str(l["sku"]) not in esgotados]
    if not linhas:
        return None  # tudo esgotado: mostram-se os mais baratos da loja
    return {"ofertas": (_oferta_crua(min(linhas, key=lambda l: int(precos[str(l["sku"])]))),)}


async def _artigos(deps: Dependencias, estado: Mapping[str, Any], opcoes: Any) -> Any:
    """O preco e o stock de agora dos artigos de uma lista, ou `None` sem nenhum (KAM-458)."""
    from .degradado.intencoes import opcao_seleccionada

    escolhidas = (opcao_seleccionada(str(o["id"])) for o in opcoes)
    skus = tuple(e[1] for e in escolhidas if e is not None and e[0] != PREFIXO_DE_QUANTIDADE)
    if not skus:
        return None
    return await _invocar(deps, estado, "get_price_stock", {"skus": skus})


def _continuacao_valida(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """A continuacao da paginacao, se o «ver mais» ainda vale (KAM-356).

    Vale quando o cursor do botao e **o mesmo** que a continuacao guardada espera
    (um «ver mais» de uma pagina ja passada, ou de uma pesquisa substituida, traz
    outro) e dentro do prazo do carrinho. Senao `None`, e o `retrieve` responde «a
    pesquisa expirou» sem reabrir a pagina antiga — a frescura do checkpointer
    presa ao thread que a calibracao assinada pede.
    """
    cont = estado.get("paginacao")
    if not isinstance(cont, Mapping) or not cont.get("cursor") or not cont.get("query"):
        return None
    botao = _botao_do_turno(estado)
    if cont["cursor"] != botao[len(PREFIXO_DE_MAIS) :]:
        return None
    if deps.relogio() - float(cont.get("em") or 0) > deps.ttl_do_carrinho_s:
        return None
    return dict(cont)


def _proxima_continuacao(
    deps: Dependencias, query: str, resultado: Any, total_anterior: int
) -> dict[str, Any] | None:
    """A continuacao a guardar depois de uma pagina, ou `None` (KAM-356).

    `None` quando nao ha pagina seguinte ou o total ja chegou ao tecto de quinze
    (tres paginas de cinco): e o que faz o `compose` nao mostrar «ver mais».
    """
    if not resultado.ok:
        return None
    n = len(resultado.data.get("candidatos") or ())
    novo_total = total_anterior + n
    proximo = resultado.data.get("proximo_cursor")
    if not (resultado.data.get("ha_mais") and proximo and novo_total < LIMITE_DO_TOTAL):
        return None
    return {"query": query, "cursor": proximo, "total": novo_total, "em": deps.relogio()}


def aviso_dos_filtros(resultado: Any) -> str | None:
    """O aviso de uma pesquisa que largou filtros do pedido (KAM-386), ou que achou pela descricao (KAM-415)."""
    largados = resultado.data.get("filtros_largados")
    if not largados:
        return PELA_DESCRICAO if resultado.data.get("descrito") else None
    return NADA_NESSE_PRECO if tuple(largados) == ("preco",) else NADA_COM_TUDO


async def os_parecidos(
    deps: Dependencias, estado: Mapping[str, Any], candidatos: Any, aviso: str | None, continuacao: dict[str, Any] | None = None
) -> dict[str, Any]:
    """O delta de uma compra em que o cliente ainda nao disse qual e o artigo (KAM-386).

    Mostram-se os parecidos com o preco de agora, e **nenhum vai ao carrinho**: quem pede o azul nao
    escolheu o branco, e quem pede um iPhone nao pediu a capa «para iPhone». A lista de uma pesquisa anterior acaba aqui, senao o «ver mais» dela saia
    colado a esta. A `continuacao` e o «ver mais» desta.
    """
    fim = {"paginacao": None} if estado.get("paginacao") else {}
    delta = {
        "ofertas": tuple(_oferta_crua(c) for c in candidatos),
        **({"avisos": _avisos_com(estado, aviso)} if aviso else {}),
    }
    lido = await _ler_as_ofertas(deps, {**estado, "ofertas": delta["ofertas"]})
    if "ofertas" not in lido:
        # A loja nao respondeu: sem lista, nao se anuncia uma, e nao se lembra o que nao se mostrou.
        return {**lido, "ultima_oferta": None, **fim}
    esgotados = {f.sku for f in lido["facts"] if f.kind == "stock" and f.value == 0}
    if all(o["sku"] in esgotados for o in lido["ofertas"]):
        # Parecidos e esgotados nao servem a quem quer comprar.
        return {"avisos": _avisos_com(estado, NOT_FOUND), "ultima_oferta": None, **fim}
    return {**delta, **lido, **(fim if continuacao is None else {"paginacao": continuacao})}


async def os_do_tipo(deps: Dependencias, estado: Mapping[str, Any], query: str, tres: Any) -> dict[str, Any]:
    """«Quero comprar um rato» numa loja com varios: a mesma lista de quem so pergunta, com o «ver mais» (KAM-668).

    Ate aqui levava-se o primeiro. A compra pesquisa so tres; se a pagina inteira nao vier, mostram-se os `tres`.
    """
    if not (deps.jornada and deps.paginacao):
        return await os_parecidos(deps, estado, tres, None)
    # A compra ja contou esta procura (KAM-412).
    pagina = {"cursor": None, "limite": LIMITE_DA_PAGINA, "ja_contada": True}
    lida = await _invocar(deps, estado, "search_catalog", {"query": query}, paginacao=pagina)
    todos = [c for c in (lida.data.get("candidatos") or () if lida.ok else ()) if float(c.get("score", 0)) >= deps.limiar_idx]
    if not todos:
        return await os_parecidos(deps, estado, tres, None)
    return await os_parecidos(deps, estado, todos, None, _proxima_continuacao(deps, query, lida, 0))


def _ha_candidatos(deps: Dependencias, resultado: Any) -> bool:
    if not resultado.ok:
        return False
    return any(
        float(c.get("score", 0)) >= deps.limiar_idx
        for c in resultado.data.get("candidatos") or ()
    )


def _sem_vazios(linha: Mapping[str, Any]) -> dict[str, Any]:
    """Os campos da linha que dizem alguma coisa: um nome vazio nao apaga o da pesquisa."""
    return {chave: valor for chave, valor in linha.items() if valor not in (None, "")}


async def _ler_as_ofertas(deps: Dependencias, estado: dict[str, Any]) -> dict[str, Any]:
    skus = tuple(o["sku"] for o in estado.get("ofertas") or ())
    if not skus:
        return {}
    resultado = await _com_retry(
        lambda: _invocar(deps, estado, "get_price_stock", {"skus": skus})
    )
    if not resultado.ok:
        return {"avisos": _avisos_com(estado, _aviso_do_erro(resultado))}
    por_sku = {linha["sku"]: linha for linha in resultado.data.get("linhas") or ()}
    # KAM-330: a linha **completa** a oferta e nao a substitui. Um campo vazio
    # da linha (um COM anterior ao KAM-331 nao trazia nome) deixava a oferta
    # com o nome vazio: a resposta saia «stg-carregador - » em staging.
    # KAM-357: a imagem e a da pesquisa; a linha do preco nao a substitui.
    ofertas = tuple(
        _oferta_crua(
            {**o, **_sem_vazios(por_sku.get(o["sku"], {})), "media_ref": o.get("media_ref")}
        )
        for o in estado.get("ofertas") or ()
    )
    ofertas = await com_a_foto(deps, estado, ofertas)
    ficha = await ler_ficha(deps, estado, ofertas)
    return {"facts": (*resultado.facts, *ficha), "ofertas": ofertas}


def tools_read(deps: Dependencias):
    """Linha 20: preco e stock das ofertas do turno, como *facts*; e, esgotadas todas, o que ha em vez delas."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        delta = await com_alternativas(deps, estado, await _ler_as_ofertas(deps, estado))
        return await ao_comprar(deps, estado, delta)

    return no


async def _taxas_de_entrega(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    """KAM-583: a taxa de cada zona, a quem a pergunta sem carrinho. Cada linha e um *fact*, como as da loja."""
    zonas: tuple[tuple[str, int], ...] = ()
    if deps.entrega and deps.moradas is not None:
        try:
            zonas = await asyncio.to_thread(
                deps.moradas.taxas, tenant_id=str(estado["tenant_id"]), turn_id=str(estado["turn_id"])
            )
        except MoradaPorGuardar:
            return {"draft": {"dados": {"taxas": "por_ler"}}}
    if not zonas:
        return {"draft": {"dados": {"taxas": "so_levantamento"}}}
    lido_em = datetime.datetime.fromtimestamp(deps.relogio(), datetime.UTC).isoformat()
    ids = iter(range(1, len(zonas) + 1))
    linhas = [f"{nome}: {kz_display(taxa)}" for nome, taxa in zonas]
    return {
        "draft": {"dados": {"taxas": "por_zona"}},
        "facts": factos_das_linhas(linhas, lambda: f"taxa{next(ids)}", lido_em),
    }


def tools_info(deps: Dependencias):
    """Linha 27: o nome e a zona da loja, e onde ela se encontra (§6.2)."""

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        taxas: dict[str, Any] = {}
        if decidido(estado) == TAXA:
            pelas_zonas = await _taxas_de_entrega(deps, estado)
            if "facts" in pelas_zonas or pelas_zonas["draft"]["dados"]["taxas"] == "por_ler":
                return pelas_zonas
            taxas = {"taxas": "so_levantamento"}  # e a seguir onde se levanta
        resultado = await _com_retry(lambda: _invocar(deps, estado, "get_store_info", {}))
        if not resultado.ok:
            return {"avisos": _avisos_com(estado, _aviso_do_erro(resultado))}
        # KAM-397: a morada, o horario e o contacto de cada ponto vem em *facts* `store_line`.
        return {
            "draft": {"dados": {**resultado.data, **taxas}},
            **({"facts": tuple(resultado.facts)} if resultado.facts else {}),
        }

    return no
