"""Etapa **carrinho**: o no `cart_build` e o que propoe, refaz e guarda o carrinho."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from ...concierge.maquina import draft_id as derivar_draft_id
from ...tls.erros import (
    NOT_FOUND,
    OUT_OF_STOCK,
    PRICE_CHANGED,
    UPSTREAM_DOWN,
    UPSTREAM_TIMEOUT,
    VALIDATION_ERROR,
)
from ...saida import PREFIXO_DE_REFAZER
from ...validador.render import PREFIXO_DE_QUANTIDADE
from .ajuda import na_compra
from .apoio import (
    MOTIVO_UPSTREAM,
    Dependencias,
    _aviso_do_erro,
    _avisos_com,
    _botao_do_turno,
    _com_retry,
    _invocar,
    _oferta_crua,
    _opcao_do_turno,
    com_codigos,
)
from .arestas import (
    ARTIGO_EM_FALTA,
    FALHA_DE_MOMENTO,
    FALTAM_ARTIGOS,
    QUANTIDADE_ACIMA_DO_MAXIMO,
    QUANTIDADE_EM_FALTA,
    PEDIDO_POR_VERIFICAR,
)
from .entrega import do_rascunho, identidade, ja_respondeu, toque_na_entrega
from .escolha import (
    _pergunta_da_quantidade,
    _por_dizer_a_quantidade,
    _so_fala_do_artigo,
    _ultima_oferta_valida,
    quantidade_do_artigo_mostrado,
)
from .incerta import por_esclarecer
from .leitura import _texto_a_tratar, nomeia_artigo
from .pesquisa import _query_de, aviso_dos_filtros, os_do_tipo, os_parecidos
from .quantidade import Leitura, ler_quantidade
from .variantes import (
    a_combinacao,
    com_a_escolha_de_agora,
    e_um_valor,
    outra_combinacao,
    responder_ao_eixo,
    respondeu_ao_eixo,
    tocar_no_valor,
)
from .varios_artigos import diz_o_artigo, pedidos_da_frase, procurar_os_artigos, talvez_varios

#: KAM-459. Quanto tempo, desde a primeira queda do `cart_build` numa conversa, se pede ao
#: cliente que tente outra vez antes de o passar a uma pessoa. ***Proposta***: cerca do dobro
#: dos 92 s que o `com` esteve parado na instalacao de 2026-12-24, a unica medicao que ha.
TOLERANCIA_DA_QUEDA_S: Final = 180.0


def rascunho_do_turno(
    estado: Mapping[str, Any],
    linhas: tuple[Mapping[str, Any], ...],
    agora: float,
    ponto: str | None = None,
    entrega: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """O rascunho `{draft_id, draft_version, linhas, entrega}` do §6.3, e o ponto (KAM-397).

    ## O `draft_id` nasce **uma vez por rascunho** e sobrevive ao *checkpoint*

    E a letra do §6.3 do `docs/tecnica/03`: «`draft_id` e gerado uma vez, num no
    anterior ao de confirmacao, e persiste no checkpoint; `draft_version`
    incrementa em qualquer alteracao de linhas, quantidades, variantes ou
    entrega». Daí vir do `cart` que ja esta no estado, e so se gerar quando nao
    ha nenhum: um `draft_id` novo por turno dava **duas** encomendas a um duplo
    toque, porque a confirmacao chega num turno depois do carrinho.

    ## E morre quando a encomenda nasce, senao **bloqueia a recompra**

    «Uma vez» e por **rascunho**, e um rascunho que ja virou encomenda esta
    gasto: o §6.3 escreve, na mesma frase das propriedades, «recompra ⇒ novo
    `draft_id` ⇒ nova encomenda». Sem isto, uma recompra **identica** na mesma
    conversa reusava o `draft_id` **e** a `draft_version` — porque as linhas nao
    mudaram —, derivava a mesma `intent_key`, e o COM devolvia o recibo da
    primeira: o cliente confirmava e recebia o numero da encomenda anterior, sem
    encomenda nova e sem recusa.

    **Medido, e e defeito do caminho feliz de uma tool `money`:** «quero comprar
    uma camisa azul» → `confirm:` → encomenda; a mesma frase outra vez →
    `confirm:` → **nenhuma** encomenda nova, com duas chamadas ao backend e a
    mesma identidade nas duas. Achado da revisao adversarial, e a reciproca que
    este ticket tinha escrito nao o apanhava: ela mede um carrinho **editado** (a
    quantidade muda, e a `draft_version` sobe), e o caso que fecha e o do
    conteudo **igual**.

    Por isso o `create_order` marca o carrinho como `draft_gasto` quando a
    encomenda nasce, e esta funcao trata um rascunho gasto como **ausente**: o
    `draft_id` novo sai do `turn_seq`, que e outro no turno da recompra. O que
    **nao** muda e o duplo toque: ali o `create_order` nao corre segunda vez (o
    `stage` barra-o) e, quando corre, e sobre o mesmo *checkpoint* — o carrinho
    que ele le ainda nao esta gasto.

    **E um carrinho vencido tambem conta como ausente** (KAM-283): desde que o
    `cart` atravessa turnos, repropor o mesmo artigo dias depois reusava o
    rascunho, e o botao da mensagem vencida voltava a valer com o `cart_id` de
    antes.

    ## A forma e a canonica, e **nao se reescreve aqui**

    `draft_id = sha256(thread_id:turn_seq)` (§3.34), e quem o deriva e o
    `draft_id` do `concierge/maquina.py` — a mesma funcao que o KAM-114 usa, e
    nao uma segunda com o mesmo resumo. Os dois valores vem do estado: o
    `thread_id` e das dezanove chaves do §5.3 e o `turn_seq` sobe uma vez por
    turno no `ingest`, que e o que o torna estavel entre re-execucoes do no.

    A `draft_version` sobe quando as linhas mudam e **fica** quando nao mudam:
    duas propostas do mesmo carrinho tem de dar a mesma `intent_key`, senao a
    idempotencia do §6.3 nao e idempotencia nenhuma.
    """
    anterior = estado.get("cart") or {}
    anteriores = tuple(anterior.get("linhas") or ())
    morto = bool(anterior.get("draft_gasto")) or (
        float(anterior.get("expira_at", 0)) <= agora
    )
    if not morto and isinstance(anterior.get("draft_id"), str) and anterior["draft_id"]:
        draft_id = str(anterior["draft_id"])
        versao = int(anterior.get("draft_version") or 1)
        # KAM-397: outro ponto e outro carrinho. Sem isto, o botao da mensagem que dizia um
        # ponto confirmava o outro.
        if _linhas_canonicas(anteriores) != _linhas_canonicas(linhas) or (
            anterior.get("levantamento_ponto_id") != ponto
            # KAM-395: outra modalidade, outra zona ou outra morada tambem.
            or identidade(anterior) != identidade({"entrega": entrega})
        ):
            versao += 1
    else:
        draft_id = derivar_draft_id(
            str(estado["thread_id"]), int(estado.get("turn_seq") or 0)
        )
        versao = 1
    return {
        "draft_id": draft_id,
        "draft_version": versao,
        **do_rascunho(entrega),
        "linhas": linhas,
        **({"levantamento_ponto_id": ponto} if ponto else {}),
    }


def _linhas_canonicas(
    linhas: tuple[Mapping[str, Any], ...],
) -> tuple[tuple[str, int], ...]:
    """As linhas por `(sku, qty)` e **ordenadas**, para as comparar.

    Ordenadas porque a ordem em que o no as monta nao e conteudo: duas listas
    com as mesmas linhas noutra ordem sao o mesmo carrinho, e tratar a ordem como
    alteracao subia a `draft_version` sem o cliente ter mudado nada — isto e,
    criava uma encomenda nova num segundo toque. E a mesma razao do
    `linhasCanonicas` do `orders/intents.ts`, que e quem alimenta o `draft_hash`
    do outro lado.
    """
    return tuple(
        sorted((str(linha["sku"]), int(linha["qty"])) for linha in linhas)
    )


def cart_build(deps: Dependencias):
    """Linhas 21 e 22: o carrinho do primeiro turno da compra.

    KAM-426: uma quantidade que nao se percebe **pergunta-se**, e o turno nao leva
    carrinho; sem quantidade nenhuma e uma unidade, e o resumo mostra-a.
    """

    async def no(estado: dict[str, Any]) -> dict[str, Any]:
        if por_esclarecer(deps, estado):
            # KAM-440. Pode ja haver uma encomenda, e outro carrinho dava a segunda.
            return {"avisos": _avisos_com(estado, PEDIDO_POR_VERIFICAR)}
        delta = await _carrinho(estado)
        if (
            not deps.jornada
            and "ultima_oferta" not in delta
            and _pergunta_da_quantidade(deps, estado) is not None
        ):
            # A pergunta ficou respondida, ou o cliente nomeou outro artigo.
            delta = dict(delta, ultima_oferta=None)
        delta = await outra_combinacao(deps, estado, _com_a_queda(deps, estado, delta))
        if not (delta.get("draft") or {}).get("variante"):
            from .linhas import com_menos_unidades

            # KAM-389: com outras combinacoes do mesmo produto, nao se oferecem outros produtos.
            delta = await com_menos_unidades(deps, estado, await na_compra(deps, estado, delta))
        from .antes_do_resumo import com_o_que_falta_saber
        from .sugestoes import com_sugestoes

        delta = await com_sugestoes(deps, estado, com_a_escolha_de_agora(estado, delta))
        return await com_o_que_falta_saber(deps, estado, delta)

    async def _carrinho(estado: dict[str, Any]) -> dict[str, Any]:
        tocada = _opcao_do_turno(estado)
        if tocada is not None and tocada[0] == PREFIXO_DE_REFAZER:
            from .refazer import refazer

            return await refazer(deps, estado, tocada[1])
        if deps.varias_linhas:
            from .frases_do_carrinho import pedido_escrito
            from .guardado import tratar_o_guardado
            from .linhas import (
                escolher_ponto,
                juntar_varios,
                mostrar_a_entrega,
                tratar_a_entrega,
                toque_do_carrinho,
                toque_no_ponto,
                tratar_escrito,
                tratar_toque,
            )

            guardado = await tratar_o_guardado(deps, estado)
            if guardado is not None:
                return guardado
            if deps.entrega and ja_respondeu(estado):
                return await mostrar_a_entrega(deps, estado)
            da_entrega = toque_na_entrega(_botao_do_turno(estado)) if deps.entrega else None
            if da_entrega is not None:
                return await tratar_a_entrega(deps, estado, da_entrega)
            ponto = toque_no_ponto(_botao_do_turno(estado)) if deps.pontos else None
            if ponto is not None:
                return await escolher_ponto(deps, estado, ponto)
            toque = toque_do_carrinho(_botao_do_turno(estado))
            if toque is not None:
                return await tratar_toque(deps, estado, toque)
            pedido = pedido_escrito(deps, estado)
            if pedido is not None:
                return await tratar_escrito(deps, estado, pedido)
        escolhida = _opcao_do_turno(estado)
        if escolhida is not None and e_um_valor(*escolhida):
            return await tocar_no_valor(deps, estado, escolhida[1])
        if escolhida is not None and escolhida[0] == PREFIXO_DE_QUANTIDADE:
            # KAM-375 (*select-first*): uma quantidade tocada numa `lista` e a
            # compra do artigo mostrado, com o `n` do id — nem pesquisa, nem
            # quantidade lida do rotulo.
            # KAM-458: a lista leva o `sku` no id, e um toque numa lista antiga compra o
            # artigo dela, e nunca o que se mostrou depois.
            sku, _, n = escolhida[1].rpartition(":")
            anterior = _ultima_oferta_valida(deps, estado)
            if sku and (anterior is None or anterior["sku"] != sku):
                lido = await _com_retry(
                    lambda: _invocar(deps, estado, "get_price_stock", {"skus": (sku,)})
                )
                if not lido.ok:
                    return {"avisos": _avisos_com(estado, _aviso_do_erro(lido))}
                anterior = _oferta_crua(lido.data["linhas"][0])
            elif not sku and deps.tradutor:
                # Um id de antes da flag, que nao diz o artigo. O `classify` ja o trocou pelo
                # artigo a vista; aqui so chega quando nao ha nenhum.
                anterior = None
            if anterior is None:
                return {"avisos": _avisos_com(estado, ARTIGO_EM_FALTA)}
            # KAM-392: um numero tocado e sempre o total da linha, e um duplo toque na mesma
            # lista nao soma duas vezes.
            return await _carrinho_de(
                deps, estado, anterior, int(n), do_mostrado=True, total=True
            )
        escrito = _texto_a_tratar(estado)
        texto = com_codigos(deps, escrito)
        resposta = respondeu_ao_eixo(deps, estado, texto)
        if resposta is not None:
            # KAM-389. Antes de qualquer quantidade: «42» responde ao «Que tamanho quer?».
            delta, combinacao, variante = await responder_ao_eixo(deps, estado, resposta)
            if combinacao is None:
                return delta or {}
            leitura = ler_quantidade(resposta.resto, combinacao["nome"], resposta=True)
            return {**variante, **await _carrinho_de(deps, estado, combinacao, leitura.valor)}
        perguntado = _pergunta_da_quantidade(deps, estado)
        if perguntado is not None and _so_fala_do_artigo(texto, perguntado["nome"]):
            # A resposta ao «quantas unidades?». **Nao se pesquisa**: «200» encontrava o
            # «Caderno 200 folhas».
            leitura = ler_quantidade(texto, perguntado["nome"], resposta=True)
            return await _comprar(estado, perguntado, texto, leitura, do_mostrado=True, perguntar=True)
        mostrado = quantidade_do_artigo_mostrado(deps, estado, texto)
        if mostrado is not None:
            # KAM-426: «2 unidades» depois do carrinho. Tambem nao se pesquisa.
            artigo, leitura = mostrado
            return await _comprar(estado, artigo, texto, leitura, do_mostrado=True, perguntar=True)
        pesquisa = await _com_retry(
            lambda: _invocar(deps, estado, "search_catalog", {"query": _query_de(escrito)})
        )
        if not pesquisa.ok:
            return {"avisos": _avisos_com(estado, _aviso_do_erro(pesquisa))}
        candidatos = [
            c
            for c in pesquisa.data.get("candidatos") or ()
            if float(c.get("score", 0)) >= deps.limiar_idx
        ]
        if (
            deps.varias_linhas
            and deps.estado_da_conversa
            and not any(diz_o_artigo(escrito, str(c.get("nome") or "")) for c in candidatos[:1])
        ):
            # KAM-598. A pesquisa da frase inteira acha os dois, e daqui so seguia o primeiro.
            pedidos = pedidos_da_frase(escrito)
            certos = len(pedidos) > 1
            pedidos = pedidos if certos else talvez_varios(escrito)
            achados, por_achar = await procurar_os_artigos(deps, estado, pedidos) if len(pedidos) > 1 else ([], 0)
            if certos or (len(achados) > 1 and not por_achar):
                juntos = await juntar_varios(deps, estado, achados, faltam=por_achar > 0) if achados else None
                if juntos is not None:
                    return juntos
                delta = await _de_uma_pesquisa(estado, escrito, texto, pesquisa, candidatos)
                if not delta.get("ofertas"):
                    return delta  # nada se achou, e e isso que se diz
                return {**delta, "avisos": (*(delta.get("avisos") or estado.get("avisos") or ()), FALTAM_ARTIGOS)}
        return await _de_uma_pesquisa(estado, escrito, texto, pesquisa, candidatos)

    async def _de_uma_pesquisa(
        estado: dict[str, Any], escrito: str, texto: str, pesquisa: Any, candidatos: list[Any]
    ) -> dict[str, Any]:
        """A compra do artigo que a pesquisa da frase inteira achou."""
        aviso = aviso_dos_filtros(pesquisa)
        if candidatos and pesquisa.data.get("so_parecidos"):
            return await os_parecidos(deps, estado, candidatos, aviso)
        if len(candidatos) > 1 and pesquisa.data.get("por_escolher"):
            return await os_do_tipo(deps, estado, _query_de(escrito), candidatos)
        do_mostrado = False
        if not candidatos and deps.jornada and not nomeia_artigo(texto):
            # KAM-358: «quero comprar 1» pesquisava a frase inteira e dizia que o
            # artigo nao existia. Sem artigo nomeado, e o da oferta anterior; sem
            # ela, pergunta-se qual — «nao me disse qual» nao e «nao existe».
            anterior = _ultima_oferta_valida(deps, estado)
            if anterior is None:
                return {"avisos": _avisos_com(estado, ARTIGO_EM_FALTA)}
            candidatos = [anterior]
            do_mostrado = True
        if not candidatos:
            delta = {"avisos": _avisos_com(estado, NOT_FOUND)}
            if deps.jornada:
                # Achado 4: o cliente nomeou outro artigo; «esse» ja nao e o de antes.
                delta["ultima_oferta"] = None
            return delta
        escolhido = candidatos[0]
        # Com o nome do artigo: o «13» de «quero o iPhone 13» e dele, e nao unidades.
        leitura = ler_quantidade(texto, str(escolhido.get("nome") or ""))
        return await _comprar(estado, escolhido, texto, leitura, do_mostrado=do_mostrado)

    async def _comprar(
        estado: dict[str, Any],
        escolhido: Mapping[str, Any],
        texto: str,
        leitura: Leitura,
        *,
        do_mostrado: bool,
        perguntar: bool = False,
    ) -> dict[str, Any]:
        """O carrinho do artigo, ou o que falta saber: a combinacao (KAM-389) e depois a quantidade.

        `perguntar`: sem numero nenhum a quantidade pergunta-se, em vez de ser uma.
        """
        artigo, variante, falta, resto = await a_combinacao(deps, estado, escolhido, texto)
        if falta is not None:
            return falta
        if artigo is not escolhido and texto:
            # Sem os valores: o «42» de «quero 2 do tamanho 42» nao e uma quantidade.
            leitura = ler_quantidade(resto, str(artigo["nome"]))
        if (leitura.duvida and artigo.get("preco_tipo") != "sob_consulta") or (perguntar and leitura.valor is None):
            # Um `sob_consulta` nao vai a carrinho, e perguntar era prometer que ia.
            return {**variante, **_perguntar_a_quantidade(deps, estado, artigo, leitura)}
        quantidade = leitura.valor
        if quantidade is None and do_mostrado and not deps.varias_linhas:
            # KAM-471: «sim, quero pedir» com tres no carrinho confirma as tres, e nao uma.
            quantidade = _unidades_no_carrinho(deps, estado, str(artigo.get("sku")))
        carrinho = await _carrinho_de(deps, estado, artigo, quantidade, do_mostrado=do_mostrado)
        return {**variante, **carrinho}

    return no


def _unidades_no_carrinho(deps: Dependencias, estado: Mapping[str, Any], sku: str) -> int | None:
    """Quantas unidades deste artigo o carrinho a espera ja leva, ou `None`."""
    from .linhas import carrinho_vivo

    linhas = (carrinho_vivo(deps, estado) or {}).get("linhas") or ()
    return next((int(l["qty"]) for l in linhas if l["sku"] == sku), None)


def _com_a_queda(
    deps: Dependencias, estado: Mapping[str, Any], delta: dict[str, Any]
) -> dict[str, Any]:
    """KAM-459: uma queda curta do COM ou do IDX diz-se, e a conversa fica no assistente.

    Uma instalacao para o `com` minuto e meio, e a aresta 22 entregava a uma pessoa quem
    escrevesse nesse intervalo. O `UPSTREAM_*` troca-se pelo `FALHA_DE_MOMENTO`, que segue
    para o `compose`. Uma queda que passe a `TOLERANCIA_DA_QUEDA_S` fica como estava: leva a
    conversa a uma pessoa, e agora com o motivo dela.

    **Conta o tempo e nao as quedas**: tres mensagens seguidas em dez segundos sao a mesma
    queda. Acaba quando o COM responde a uma proposta, quando a conversa vai a uma pessoa, ou no
    prazo do carrinho. A pesquisa que responde nao a acaba: e do IDX, e o COM pode continuar
    em baixo.
    """
    avisos = tuple(delta.get("avisos") or ())
    queda = estado.get("queda_do_carrinho")
    if not {UPSTREAM_DOWN, UPSTREAM_TIMEOUT} & set(avisos):
        return dict(delta, queda_do_carrinho=None) if queda and _o_com_respondeu(delta) else delta
    agora = deps.relogio()
    if queda and queda.get("entregue_em") not in (None, estado["turn_id"]):
        queda = None
    desde = float(queda["desde"]) if queda else agora
    if agora - desde > deps.ttl_do_carrinho_s:
        desde = agora
    if agora - desde >= TOLERANCIA_DA_QUEDA_S:
        return dict(delta, handoff_motivo=MOTIVO_UPSTREAM)
    novo = {
        "avisos": tuple(
            FALHA_DE_MOMENTO if a in (UPSTREAM_DOWN, UPSTREAM_TIMEOUT) else a for a in avisos
        ),
        "queda_do_carrinho": {"desde": desde},
    }
    if "ultima_oferta" in delta:
        # Quem pediu tres nao fica com uma: a quantidade pergunta-se outra vez.
        novo["ultima_oferta"] = delta["ultima_oferta"]
        return novo
    # O artigo nao se mostra: sem preco nem carrinho, parecia que o pedido tinha entrado.
    # Lembra-se, para o «quero esse» de daqui a pouco nao comprar o anterior.
    escolhida = next(iter(delta.get("ofertas") or ()), None)
    if escolhida is None:
        if nomeia_artigo(com_codigos(deps, _texto_a_tratar(estado))):
            novo["ultima_oferta"] = None
        return novo
    anterior = _ultima_oferta_valida(deps, estado)
    if anterior is None or anterior["sku"] != escolhida["sku"]:
        lembrada = {c: escolhida[c] for c in ("sku", "nome", "preco_tipo")}
        novo["ultima_oferta"] = dict(lembrada, em=agora) if deps.jornada else None
    return novo


def _o_com_respondeu(delta: Mapping[str, Any]) -> bool:
    """Se o `propose_cart` deste turno teve resposta: um total, ou uma recusa que so ele da.

    O `cart` nao chega: um toque na lista do carrinho renova-lhe o prazo sem falar com o COM.
    """
    return (
        any(f.kind == "total" for f in delta.get("facts") or ())
        or bool({OUT_OF_STOCK, PRICE_CHANGED} & set(delta.get("avisos") or ()))
        or bool((delta.get("carrinho_do_turno") or {}).get("recusadas"))
    )


#: Os avisos que se dizem **depois** do artigo, porque esperam um numero.
_PERGUNTAS_DA_QUANTIDADE: Final = (QUANTIDADE_EM_FALTA, QUANTIDADE_ACIMA_DO_MAXIMO)


def _perguntar_a_quantidade(
    deps: Dependencias,
    estado: Mapping[str, Any],
    escolhido: Mapping[str, Any],
    leitura: Leitura,
) -> dict[str, Any]:
    """O artigo e a pergunta, sem carrinho (KAM-426).

    O carrinho anterior, se o houver, fica como estava: o botao dele diz o que ele leva.
    """
    lembrada = _por_dizer_a_quantidade(deps, escolhido)
    if deps.varias_linhas:
        from .linhas import esta_no_carrinho

        if esta_no_carrinho(deps, estado, lembrada["sku"]):
            # «Quantas unidades quer deste artigo?»: a resposta e o total da linha.
            lembrada["alterar"] = True
    return {
        "ofertas": (_oferta_crua(escolhido),),
        "avisos": _avisos_com(
            estado, QUANTIDADE_ACIMA_DO_MAXIMO if leitura.acima else QUANTIDADE_EM_FALTA
        ),
        "ultima_oferta": lembrada,
    }


async def _carrinho_de(
    deps: Dependencias,
    estado: Mapping[str, Any],
    escolhido: Mapping[str, Any],
    quantidade: int | None,
    *,
    do_mostrado: bool = False,
    total: bool = False,
) -> dict[str, Any]:
    """O carrinho de `quantidade` do artigo `escolhido` (linha 21), ou o aviso.

    `do_mostrado`: o cliente deu so a quantidade, e o artigo e o ultimo falado. Com o
    carrinho de varias linhas (KAM-392) e isso que distingue corrigir de juntar.
    """
    if deps.varias_linhas:
        from .linhas import altera_o_mostrado, juntar

        return await juntar(
            deps,
            estado,
            escolhido,
            quantidade,
            substituir=total or (do_mostrado and altera_o_mostrado(estado, str(escolhido["sku"]))),
        )
    quantidade = quantidade or 1
    itens = ({"sku": escolhido["sku"], "qty": quantidade},)
    proposta, rascunho = await _propor_o_carrinho(deps, estado, itens)
    if not proposta.ok:
        # Um `OUT_OF_STOCK` ou um `PRICE_CHANGED` **nao** e um carrinho: a
        # oferta fica no estado para o `compose` poder nomear o artigo e o
        # aviso diz o que aconteceu. E a linha 21 — «carrinho criado, **ou**
        # item sem stock/preco alterado (explicacao)».
        aviso = _aviso_do_erro(proposta)
        delta = {
            "ofertas": (_oferta_crua(escolhido),),
            "avisos": _avisos_com(estado, aviso),
        }
        if aviso in (OUT_OF_STOCK, UPSTREAM_DOWN, UPSTREAM_TIMEOUT) and quantidade > 1:
            # KAM-426: quem pediu 200 e nao ha responde com outro numero. Se nem uma ha,
            # perguntar outra vez era um ciclo.
            delta["ultima_oferta"] = _por_dizer_a_quantidade(deps, escolhido)
        return delta
    carrinho = _carrinho_da_proposta(deps, proposta, rascunho, (_oferta_crua(escolhido),))
    if carrinho is None:
        # Um carrinho sem *fact* `total` nao se pode citar e o `compose` nao
        # tem como mostrar o valor. Trata-se como recusa do backend, em vez
        # de se inventar um total.
        return {"avisos": _avisos_com(estado, VALIDATION_ERROR)}
    return {"ofertas": (_oferta_crua(escolhido),), **carrinho}


async def _propor_o_carrinho(
    deps: Dependencias,
    estado: Mapping[str, Any],
    itens: tuple[Mapping[str, Any], ...],
    *,
    por_linha: bool = False,
    ponto: str | None = None,
    entrega: Mapping[str, Any] | None = None,
) -> tuple[Any, dict[str, Any]]:
    """O `propose_cart` dos `itens`, e o rascunho com que se propos.

    Partilhado pelo `cart_build` e pelos dois sitios que o KAM-290 faz mostrar
    o carrinho outra vez (`_o_carrinho_outra_vez`): a regra do preco que mudou
    e uma so, e duas copias dela eram dois botoes a divergir.
    """
    # O rascunho do §6.3 **antes** da chamada, e nao depois: e dele que o COM
    # deriva a `intent_key`, e o executor recebe-o pelo canal do
    # `Pedido.rascunho` em vez de pelos argumentos. Ver o `rascunho_do_turno`.
    agora = deps.relogio()
    por_escolher = entrega is not None and entrega.get("modo") is None
    rascunho = rascunho_do_turno(estado, itens, agora, ponto, entrega)
    proposta = await _propor(
        deps, estado, itens, rascunho, por_linha=por_linha, por_escolher=por_escolher
    )
    if _mudou_o_total(estado, rascunho, proposta):
        # KAM-283. O mesmo rascunho com outro total: o `cart_id` deriva da
        # identidade e nao do preco, e sem isto o botao da mensagem antiga
        # confirmava ao preco novo. Larga-se o rascunho e propoe-se um novo. A
        # `draft_version` nao sobe por preco: o §6.3 nao o escreve.
        rascunho = rascunho_do_turno(dict(estado, cart=None), itens, agora, ponto, entrega)
        proposta = await _propor(
            deps, estado, itens, rascunho, por_linha=por_linha, por_escolher=por_escolher
        )
    return proposta, rascunho


def _carrinho_da_proposta(
    deps: Dependencias,
    proposta: Any,
    rascunho: Mapping[str, Any],
    ofertas: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """O `cart`, os *facts* e o `stage` de uma proposta aceite; `None` sem `total`."""
    total = next((f for f in proposta.facts if f.kind == "total"), None)
    if total is None:
        return None
    return {
        "facts": tuple(proposta.facts),
        "cart": {
            "cart_id": proposta.data["cart_id"],
            "items": tuple(proposta.data.get("items") or ()),
            "total_fact_id": total.fact_id,
            # **O numero do backend, guardado, e nao um que o no some.** O
            # `createOrder` do §6.3 precisa do total que o cliente
            # confirmou para medir o `PRICE_CHANGED`, e o que o botao cita e
            # este. Guardar o valor do *fact* nao e o modelo a somar (ADR-007):
            # e o no a lembrar-se do que o backend devolveu.
            "total_minor": int(total.value),
            "expira_at": deps.relogio() + deps.ttl_do_carrinho_s,
            # KAM-426: o que o carrinho leva, para o `_o_carrinho_outra_vez` o dizer com
            # o nome e a quantidade. Sem a imagem, que nao volta.
            "ofertas": tuple(
                {chave: o[chave] for chave in ("sku", "nome", "preco_tipo")} for o in ofertas
            ),
            # O rascunho do §6.3, para o `create_order` do turno seguinte o
            # reenviar **igual**: mesma `intent_key`, uma encomenda.
            **rascunho,
            **_ponto_do_carrinho(proposta),
            # KAM-400: os que se podem escolher. Sem a chave, o COM nao trata de meios.
            **({"meios": proposta.data["meios"]} if "meios" in proposta.data else {}),
            # KAM-398: que linhas da loja sao o subtotal e a taxa, e quais as condicoes.
            **{c: tuple(proposta.data[c]) for c in ("valores", "condicoes") if c in proposta.data},
            # KAM-682: o pedido passa o valor maximo de um. O carrinho fica a espera, e nao se confirma.
            **({"acima_do_maximo": proposta.data["acima_do_maximo"]} if proposta.data.get("acima_do_maximo") else {}),
        },
        # Tambem sem ponto (KAM-397): o carrinho esta a espera, e «ver carrinho» ou «tira a
        # camisa» continuam a ser sobre ele. O `confirm_gate` e que nao o deixa confirmar.
        "stage": "awaiting_confirm",
    }


def _ponto_do_carrinho(proposta: Any) -> dict[str, Any]:
    """O ponto que o COM deu, ou o que falta para o ter, com os que se podem escolher (KAM-397).

    Quando falta, o `levantamento_ponto_id` fica o do rascunho: se era um ponto que se desligou, a
    proposta seguinte volta a dizer que ele nao serve, e nao passa calada para outro.
    """
    lido = proposta.data.get("levantamento")
    if lido is None:
        return {"levantamento_ponto_id": None}  # o COM ja nao trata de pontos
    if "motivo" not in lido:
        return {"levantamento_ponto_id": lido["id"]}
    return {"ponto_em_falta": lido["motivo"], "pontos": lido["pontos"]}


async def _o_carrinho_outra_vez(
    deps: Dependencias, estado: Mapping[str, Any], *aviso: str
) -> dict[str, Any]:
    """KAM-290. O `aviso`, e o carrinho do estado proposto outra vez no COM.

    **Proposto outra vez, e nao lido do *checkpoint*.** O `total` do turno em
    que nasceu nao tem *fact* neste turno (§5.3: «so deste turno»), e mostra-lo
    era citar um numero sem proveniencia (ADR-007). A proposta devolve um *fact*
    novo, e e o `_propor_o_carrinho` que decide o botao: ao mesmo preco, o
    mesmo rascunho e o mesmo `cart_id`; a outro, rascunho novo e `cart_id` novo
    — e o botao da mensagem antiga deixa de citar o carrinho.

    Se a proposta falha, o turno diz o aviso e o erro dela, e nao mostra
    carrinho nenhum: o `compose` escolhe entao a frase que nao o promete. O
    `cart` e o `stage` do estado ficam como estavam.

    **Um carrinho com a criacao incerta nao se propoe outra vez.** Se o
    `criar_pedido` caiu por `UPSTREAM_*`, a encomenda pode ter nascido no COM
    sem o AGR o saber. O `createOrder` devolve a que ja existe a quem repete o
    **mesmo** rascunho (KAM-451); repropor a outro preco da um rascunho novo, que
    o recibo nao conhece, e o botao dele criava a segunda. Achado P1 da revisao
    adversarial.
    """
    carrinho = estado.get("cart") or {}
    itens = tuple(carrinho.get("linhas") or ())
    if not itens or carrinho.get("criacao_incerta"):
        return {"avisos": _avisos_com(estado, *aviso)}
    if deps.varias_linhas:
        from .linhas import mostrar_outra_vez

        return await mostrar_outra_vez(deps, estado, *aviso)
    proposta, rascunho = await _propor_o_carrinho(deps, estado, itens)
    if not proposta.ok:
        return {"avisos": _avisos_com(estado, *aviso, _aviso_do_erro(proposta))}
    # Um carrinho de antes do KAM-426 nao as traz, e mostra-se so com o total.
    ofertas = tuple(carrinho.get("ofertas") or ())
    novo = _carrinho_da_proposta(deps, proposta, rascunho, ofertas)
    if novo is None:
        return {"avisos": _avisos_com(estado, *aviso, VALIDATION_ERROR)}
    if all(rascunho[c] == carrinho.get(c) for c in ("draft_id", "draft_version")):
        # **O mesmo rascunho guarda o `cart_id` que ja tinha**, e e o do botao que
        # o cliente tem na mensagem. O COM deriva-o por HMAC com um anel de dois
        # segredos (`orders/intents.ts`): depois de uma rotacao, a mesma proposta
        # da outro `cart_id`, e o botao do carrinho a espera deixava de o citar.
        # O COM continua a aceitar o antigo pelo `cartIdValido`.
        novo["cart"]["cart_id"] = carrinho["cart_id"]
    # A outro preco, o turno diz tambem que o preco mudou: a frase do
    # `STALE_CONFIRMATION` sozinha mostrava um valor novo sem o dizer.
    mudou = novo["cart"]["total_minor"] != carrinho.get("total_minor")
    return {"avisos": _avisos_com(estado, *aviso, *((PRICE_CHANGED,) if mudou else ())), "ofertas": ofertas, **novo}


async def _propor(
    deps: Dependencias,
    estado: Mapping[str, Any],
    itens: tuple[Mapping[str, Any], ...],
    rascunho: Mapping[str, Any],
    *,
    por_linha: bool = False,
    por_escolher: bool = False,
) -> Any:
    """O `propose_cart` com o rascunho dado e a repeticao do §6.5.

    Com `por_linha` (KAM-392), pede ao COM que confira o stock e recuse a linha em vez do
    carrinho. Vai no canal do rascunho e nao no que se guarda: e do pedido. `por_escolher`
    (KAM-395): sem modalidade ainda nao ha ponto de levantamento que perguntar.
    """
    if por_linha:
        rascunho = dict(rascunho, recusa_por_linha=True)
    if deps.pontos and por_escolher is not True:
        rascunho = dict(rascunho, com_ponto=True)
    if deps.entrega:
        rascunho = dict(rascunho, com_opcoes_de_entrega=True)
    if deps.meios:
        rascunho = dict(rascunho, com_meios=True)
    if deps.revisao:
        rascunho = dict(rascunho, com_prazos=True)
    rascunho = dict(rascunho, com_maximo=True)  # KAM-682
    return await _com_retry(
        lambda: _invocar(
            deps, estado, "propose_cart", {"items": itens}, rascunho=rascunho
        )
    )


def _mudou_o_total(
    estado: Mapping[str, Any], rascunho: Mapping[str, Any], proposta: Any
) -> bool:
    """Se a proposta repete o rascunho do carrinho anterior com outro total."""
    anterior = estado.get("cart") or {}
    if not proposta.ok or proposta.data.get("recusadas") or any(
        anterior.get(campo) != rascunho[campo] for campo in ("draft_id", "draft_version")
    ):
        return False
    total = next((f for f in proposta.facts if f.kind == "total"), None)
    return total is not None and int(total.value) != anterior.get("total_minor")
