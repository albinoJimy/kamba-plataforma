"""Etapa **linhas**: o carrinho de varias linhas (KAM-392), atras de flag.

So corre com `Dependencias.varias_linhas` (`KAMBA_CARRINHO_DE_VARIAS_LINHAS`). Sem ela o
`carrinho.py` continua a propor um artigo de cada vez, e nada daqui se chama.

**Toda a alteracao e uma proposta ao COM**: o que esta no estado so muda com a resposta do
`propose_cart`, que confere o stock e o preco de cada linha. Uma linha recusada nunca fica
no carrinho com a quantidade que o COM recusou, e o carrinho que se mostra e sempre um que
o COM somou inteiro: depois de uma recusa propoe-se outra vez sem ela, para a
`draft_version`, o `cart_id` e o total falarem das mesmas linhas.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Final

from ...tls.erros import (
    Fact,
    OUT_OF_STOCK,
    PRICE_CHANGED,
    UPSTREAM_DOWN,
    UPSTREAM_TIMEOUT,
    VALIDATION_ERROR,
)
from ...saida import MODO_DE_LEVANTAMENTO
from ...tls import levantamento
from ...tls.entrega import ENTREGA, LEVANTAMENTO
from ...tls.vendedor import QUANTIDADE_MAXIMA
from ...validador.render import MAXIMO_DE_LINHAS, PREFIXO_DO_PONTO, Oferta
from .apoio import Dependencias, _aviso_do_erro, _avisos_com, _invocar, _mensagens_deste_turno, _oferta_crua
from .arestas import (
    ALTERAR_O_PEDIDO,
    ALTERAR_QUAL,
    ARTIGO_RETIRADO,
    ARTIGO_RETIRADO_SEM_STOCK,
    AVISOS,
    CARRINHO_CHEIO,
    CARRINHO_POR_ACTUALIZAR,
    CARRINHO_SUBSTITUIDO,
    CARRINHO_VAZIO,
    CARRINHO_VENCIDO,
    COMPRA_POR_REPETIR,
    FALTAM_ARTIGOS,
    FICAR_OU_JUNTAR,
    CONTINUAR_A_COMPRAR,
    LISTA_ANTIGA,
    LOJA_SEM_PONTOS,
    MUDAR_O_QUE,
    PEDIDO_POR_VERIFICAR,
    PONTO_INDISPONIVEL,
    PONTO_POR_ESCOLHER,
    PONTO_POR_LER,
    PONTO_SEM_STOCK,
    PONTO_UNICO,
    QUANTIDADE_ACIMA_DO_MAXIMO,
    QUANTIDADE_EM_FALTA,
    REMOVER_QUAL,
    STALE_CONFIRMATION,
    TIRAR_OU_MANTER,
)
from .carrinho import (
    _carrinho_da_proposta,
    _linhas_canonicas,
    _propor,
    _propor_o_carrinho,
    rascunho_do_turno,
)
from .entrega import em_falta, escolha_de, escolher_por_toque, ja_respondeu, propor
from .escolha import _por_dizer_a_quantidade, sem_numero_que_dizer
from .guardado import guardar, largar
from .leitura import _texto_do_turno, sem_acento_minusculo
from .quantidade import PALAVRAS_DE_QUANTIDADE, SEM_QUANTIDADE

#: Os artigos diferentes que um carrinho leva. ***Proposta***: e o tecto das linhas de uma
#: lista da Meta (`MAXIMO_DE_LINHAS`), porque e numa lista que o cliente escolhe a que
#: altera ou remove, e uma linha que nao cabe nela nao se podia tirar.
MAXIMO_DE_LINHAS_DO_CARRINHO: Final = MAXIMO_DE_LINHAS

#: As propostas de uma alteracao, no maximo: a pedida, a que repoe a quantidade anterior e
#: a que tira a linha. Mais do que isto e o stock a mudar a cada chamada.
_MAXIMO_DE_PROPOSTAS: Final = 3

#: Os ids das opcoes do carrinho (dicionario §3.35, *proposta* do KAM-392). A linha vai pelo
#: **indice** nas linhas ordenadas por `sku`, e nao pelo `sku`, que pode nao caber num id; e o
#: `cart_id` ao lado que diz de que versao do carrinho e o indice.
_TOQUE: Final = re.compile(
    r"cart:(?:(?P<mais>mais)"
    r"|(?P<accao>mudar|alterar|remover|ver|abrir|rever|ponto|nome|seguir):(?P<cart>[A-Za-z0-9_-]{1,64})(?::(?P<linha>[0-9]))?"
    r"|qtd:(?P<cart_qtd>[A-Za-z0-9_-]{1,64}):(?P<linha_qtd>[0-9]):(?P<n>[1-9][0-9]?)"
    # KAM-685: «Ficar com 4» e «Juntar mais 4». O total da linha vem antes das que se juntam.
    r"|(?:(?P<fica_so>ficar)|somar):(?P<cart_fica>[A-Za-z0-9_-]{1,64}):(?P<linha_fica>[0-9]):(?P<total>[1-9][0-9]{0,3})(?(fica_so)|:[1-9][0-9]{0,3}))"
)


#: O aviso de cada motivo do COM para um carrinho sem ponto (KAM-397).
AVISO_DO_PONTO: Final = {
    levantamento.PONTO_EM_FALTA: PONTO_POR_ESCOLHER,
    levantamento.PONTO_INDISPONIVEL: PONTO_INDISPONIVEL,
    levantamento.PONTO_SEM_STOCK: PONTO_SEM_STOCK,
    levantamento.LOJA_SEM_PONTOS: LOJA_SEM_PONTOS,
    levantamento.PRAZO: PONTO_POR_LER,
}


def toque_no_ponto(botao: str) -> str | None:
    """O ponto de um id `ponto:{id}` nosso, ou `None`. Valida a forma (KAM-397)."""
    ponto = botao.removeprefix(PREFIXO_DO_PONTO)
    return ponto if ponto != botao and levantamento.ponto_valido(ponto) else None


def toque_do_carrinho(botao: str) -> dict[str, Any] | None:
    """`{accao, cart_id, linha, n}` de um id `cart:*` nosso, ou `None`. Valida a forma."""
    lido = _TOQUE.fullmatch(botao)
    if lido is None:
        return None
    if lido["mais"]:
        return {"accao": "mais", "cart_id": None, "linha": None, "n": None}
    if lido["accao"]:
        linha = None if lido["linha"] is None else int(lido["linha"])
        if lido["accao"] not in ("alterar", "remover") and linha is not None:
            return None
        return {"accao": lido["accao"], "cart_id": lido["cart"], "linha": linha, "n": None}
    if lido["total"]:
        return {"accao": "qtd", "cart_id": lido["cart_fica"], "linha": int(lido["linha_fica"]), "n": int(lido["total"])}
    n = int(lido["n"])
    if n > MAXIMO_DE_LINHAS:
        return None
    return {"accao": "qtd", "cart_id": lido["cart_qtd"], "linha": int(lido["linha_qtd"]), "n": n}


def carrinho_vivo(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O carrinho a que se pode juntar, ou `None`.

    Um que ja virou encomenda, um vencido e um cuja criacao ficou incerta contam como
    ausentes, pela razao do `rascunho_do_turno` e do `_o_carrinho_outra_vez`.
    """
    carrinho = estado.get("cart")
    if (
        not isinstance(carrinho, Mapping)
        or not carrinho.get("linhas")
        or carrinho.get("draft_gasto")
        or carrinho.get("criacao_incerta")
        or float(carrinho.get("expira_at", 0)) <= deps.relogio()
        # Um carrinho de antes do KAM-426 nao traz os nomes, e uma linha sem nome nao se mostra.
        or {l["sku"] for l in carrinho["linhas"]}
        != {o["sku"] for o in carrinho.get("ofertas") or ()}
    ):
        return None
    return dict(carrinho)


def carrinho_de_partida(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any] | None:
    """O carrinho sobre que este turno trabalha: o vivo, ou o de **antes** dele se se repete.

    O *job* volta a fila quando o envio falha, e corre sobre o *checkpoint* que ja leva a
    alteracao: sem isto, «mais uma camisa» repetido juntava duas. **So as linhas voltam
    atras.** A identidade (`draft_id`, `draft_version`, total) compara-se sempre com o que
    esta no *checkpoint*, porque a primeira volta pode ter chegado ao cliente: se a segunda
    der outras linhas ou outro total, o `cart_id` muda, e o botao que ele viu recusa-se.
    """
    carrinho = estado.get("cart")
    if not _deste_turno(estado):
        return carrinho_vivo(deps, estado)
    antes = carrinho.get("antes")  # type: ignore[union-attr]
    return dict(antes) if antes else None


def _deste_turno(estado: Mapping[str, Any]) -> bool:
    carrinho = estado.get("cart")
    return isinstance(carrinho, Mapping) and carrinho.get("mudado_em") == estado["turn_id"]


def _ja_encomendado(estado: Mapping[str, Any]) -> bool:
    """Este turno ja correu, e o carrinho que ele deixou foi confirmado entretanto.

    Repor o de antes ressuscitava linhas que o cliente ja comprou.
    """
    carrinho = estado.get("cart") or {}
    return _deste_turno(estado) and bool(
        carrinho.get("draft_gasto") or carrinho.get("criacao_incerta")
    )


def _perdeu_se(deps: Dependencias, estado: Mapping[str, Any], salvo: str | None = None) -> bool:
    """Se ha linhas de um carrinho vencido que este turno deixa cair (alem do `salvo`)."""
    carrinho = estado.get("cart")
    return (
        isinstance(carrinho, Mapping)
        and not (carrinho.get("draft_gasto") or carrinho.get("criacao_incerta"))
        and float(carrinho.get("expira_at", 0)) <= deps.relogio()
        and any(l["sku"] != salvo for l in carrinho.get("linhas") or ())
    )


def _renovado(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    """O carrinho com o prazo de agora: quem esta a escolher nas listas ainda o quer."""
    return dict(estado["cart"], expira_at=deps.relogio() + deps.ttl_do_carrinho_s)


def _ordenadas(carrinho: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """As linhas pela ordem dos indices dos ids: a do `sku`, que nao muda com as alteracoes."""
    return sorted(carrinho["linhas"], key=lambda l: str(l["sku"]))


def esta_no_carrinho(deps: Dependencias, estado: Mapping[str, Any], sku: str) -> bool:
    vivo = carrinho_vivo(deps, estado)
    return vivo is not None and any(l["sku"] == sku for l in vivo["linhas"])


def _por_alterar(deps: Dependencias, oferta: Mapping[str, Any]) -> dict[str, Any]:
    """A `ultima_oferta` de um artigo do carrinho: o numero seguinte **substitui** o dele."""
    lembrada = _por_dizer_a_quantidade(deps, oferta)
    lembrada.pop("quantidade_por_dizer")
    return dict(lembrada, alterar=True)


def altera_o_mostrado(estado: Mapping[str, Any], sku: str) -> bool:
    """Se o ultimo artigo falado e uma linha do carrinho, e nao um resultado da pesquisa.

    «2 unidades» depois do resumo corrige a linha; «quero 2» depois de procurar o artigo
    outra vez junta duas.
    """
    ultima = estado.get("ultima_oferta")
    return isinstance(ultima, Mapping) and bool(ultima.get("alterar")) and ultima.get("sku") == sku


_N: Final = rf"(?:\d+|{'|'.join(sorted(PALAVRAS_DE_QUANTIDADE - {'e'}, key=len, reverse=True))})\b"
#: KAM-685. Quem diz que o numero e para juntar ao que ja la esta. So ao pe do numero: «quero 4, o mais rapido
#: possivel» e «quero 4 para outra pessoa» nao o dizem, e perguntar custa um toque.
_JUNTA_SE: Final = re.compile(
    rf"(?:\b(?:mais|outr[ao]s?) |\+ ?)(?:de )?{_N}|\b{_N} (?:\w+ ){{0,4}}a mais\b"
    rf"|\btambem (?:\w+ ){{0,2}}{_N}|\b{_N} (?:\w+ ){{1,5}}tambem\W*$"
)
#: Os verbos de juntar, que um «nao» ou um «sem» a frente viram ao contrario.
VERBO_DE_JUNTAR: Final = re.compile(r"\b(?:junt(?:a|ar|e|em)|som(?:a|ar|e|em)|acrescent\w+|adicion\w+)\b")
NEGA: Final = re.compile(r"\b(?:nao|nem|sem|nunca)\b")
AO_TODO: Final = re.compile(rf"\b(?:ao todo|no total)\b|\bem vez d(?:e|as|os) {_N}")


def _diz_para_juntar(estado: Mapping[str, Any]) -> bool:
    """Se a mensagem que da o numero diz que e para juntar."""
    for texto in _mensagens_deste_turno(estado):
        dito = sem_acento_minusculo(texto)
        verbo = VERBO_DE_JUNTAR.search(dito)
        if re.search(rf"\b{_N}", dito) and not AO_TODO.search(dito) and (_JUNTA_SE.search(dito) or verbo and not NEGA.search(dito)):
            return True
    return False


def _diz_ao_todo(estado: Mapping[str, Any]) -> bool:
    """«quero 4 ao todo», «quero 4 em vez de 3»: ja disse que e o total."""
    return any(AO_TODO.search(sem_acento_minusculo(t)) and "?" not in t for t in _mensagens_deste_turno(estado))


def diz_o_total(estado: Mapping[str, Any], partida: Mapping[str, Any] | None, sku: str) -> bool:
    """KAM-682. Com o pedido acima do maximo, «quero 3 camisas» e quantas quer ao todo, e nao mais tres.

    O pedido ainda nao se pode fazer: quem repete a frase, ou pede menos, esta a corrigi-lo. So «mais 1» junta.
    """
    if partida is None or not partida.get("acima_do_maximo") or _diz_para_juntar(estado):
        return False
    return any(str(l["sku"]) == sku for l in partida["linhas"])


async def juntar(
    deps: Dependencias,
    estado: Mapping[str, Any],
    escolhido: Mapping[str, Any],
    quantidade: int | None,
    *,
    substituir: bool,
    ja_disse: bool = False,
) -> dict[str, Any]:
    """Junta `quantidade` do artigo ao carrinho, ou (`substituir`) da-lhe essa quantidade.

    Sem quantidade: uma unidade ao juntar; ao substituir («sim, quero» depois do resumo),
    o carrinho como esta. KAM-685: um numero para um artigo que ja la esta tanto pode ser o total como mais
    unidades, e pergunta-se; `ja_disse` e de quem ja respondeu que e para juntar.
    """
    oferta = _sem_imagem(escolhido)
    try:
        Oferta(sku=oferta["sku"], nome=oferta["nome"], preco_tipo=oferta["preco_tipo"])
    except ValueError:
        # Um nome que o *renderer* recusa (KAM-032) prendia todas as respostas do carrinho.
        # Fica de fora, e o turno segue como hoje: o `validate` recusa-o e vai a uma pessoa.
        return {"ofertas": (oferta,), "avisos": _avisos_com(estado, VALIDATION_ERROR)}
    if _ja_encomendado(estado):
        return {"avisos": _avisos_com(estado, STALE_CONFIRMATION)}
    vivo = carrinho_de_partida(deps, estado)
    linhas = {str(l["sku"]): int(l["qty"]) for l in vivo["linhas"]} if vivo else {}
    ofertas = {o["sku"]: dict(o) for o in vivo["ofertas"]} if vivo else {}
    sku = oferta["sku"]
    if sku not in linhas and len(linhas) >= MAXIMO_DE_LINHAS_DO_CARRINHO:
        return await propor_linhas(deps, estado, vivo, linhas, ofertas, None, avisos=(CARRINHO_CHEIO,))
    if (substituir or (quantidade is not None and (diz_o_total(estado, vivo, sku) or _diz_ao_todo(estado)))) and sku in linhas:
        linhas[sku] = linhas[sku] if quantidade is None else quantidade
    elif (
        vivo is not None
        and sku in linhas
        and quantidade is not None
        and linhas[sku] + quantidade <= QUANTIDADE_MAXIMA
        and not (ja_disse or _diz_para_juntar(estado))
    ):
        if not _deste_turno(estado):
            return _ficar_ou_juntar(deps, estado, vivo, sku, quantidade)
        # O turno repetido ja leu esta frase como a resposta: fica o que ela deu da primeira vez.
        linhas[sku] = next((int(l["qty"]) for l in estado["cart"]["linhas"] if l["sku"] == sku), linhas[sku])
    else:
        linhas[sku] = linhas.get(sku, 0) + (quantidade or 1)
    if linhas[sku] > QUANTIDADE_MAXIMA:
        return {
            "ofertas": (oferta,),
            "avisos": _avisos_com(estado, QUANTIDADE_ACIMA_DO_MAXIMO),
            "ultima_oferta": dict(_por_dizer_a_quantidade(deps, oferta), alterar=True),
        }
    ofertas[sku] = oferta
    # As linhas de um carrinho vencido nao somem caladas (I3).
    avisos = (CARRINHO_VENCIDO,) if vivo is None and _perdeu_se(deps, estado, sku) else ()
    return await propor_linhas(deps, estado, vivo, linhas, ofertas, sku, avisos=avisos)


def _ficar_ou_juntar(
    deps: Dependencias, estado: Mapping[str, Any], vivo: Mapping[str, Any], sku: str, n: int
) -> dict[str, Any]:
    """KAM-685: «Ficar com `n`» ou «Juntar mais `n`». O carrinho fica como esta ate a resposta."""
    linhas = _ordenadas(vivo)
    indice = [str(l["sku"]) for l in linhas].index(sku)
    tem = int(linhas[indice]["qty"])
    return {
        "ofertas": tuple(dict(o) for o in vivo["ofertas"] if o["sku"] == sku),
        "facts": (Fact(f"carrinho:{sku}", "qty", tem, datetime.now(UTC).isoformat(), sku=sku),),
        "avisos": _avisos_com(estado, FICAR_OU_JUNTAR),
        # Com o turno da pergunta: repetido, a mesma frase nao e a resposta a ela.
        "ultima_oferta": {"escolher": "ficar_ou_juntar", "alvo": sku, "n": n, "turn_id": estado["turn_id"], "em": deps.relogio()},
        "cart": _renovado(deps, estado),
        # A resposta escrita so se le com o carrinho a frente, e quem pesquisou entretanto saiu de la.
        "stage": "awaiting_confirm",
        "carrinho_do_turno": {
            "recusadas": (),
            "escolha": {"opcoes": "ficar_ou_juntar", "cart_id": vivo["cart_id"], "linha": indice, "n": n, "total": tem + n},
        },
    }


async def juntar_varios(
    deps: Dependencias, estado: Mapping[str, Any], achados: Sequence[tuple[Mapping[str, Any], int]], *, faltam: bool
) -> dict[str, Any] | None:
    """Junta os artigos de uma so frase numa so proposta (KAM-598). `None` se nenhum cabe.

    O que nao cabe (o nome que o *renderer* recusa, o carrinho cheio, unidades a mais) fica por juntar, e di-lo o aviso.
    """
    if _ja_encomendado(estado):
        return {"avisos": _avisos_com(estado, STALE_CONFIRMATION)}
    vivo = carrinho_de_partida(deps, estado)
    linhas = {str(l["sku"]): int(l["qty"]) for l in vivo["linhas"]} if vivo else {}
    ofertas = {o["sku"]: dict(o) for o in vivo["ofertas"]} if vivo else {}
    juntos: list[str] = []
    for escolhido, quantidade in achados:
        oferta = _sem_imagem(escolhido)
        sku = oferta["sku"]
        total = quantidade if diz_o_total(estado, vivo, sku) else linhas.get(sku, 0) + quantidade
        try:
            Oferta(sku=sku, nome=oferta["nome"], preco_tipo=oferta["preco_tipo"])
        except ValueError:
            faltam = True
            continue
        if total > QUANTIDADE_MAXIMA or (sku not in linhas and len(linhas) >= MAXIMO_DE_LINHAS_DO_CARRINHO):
            faltam = True
            continue
        linhas[sku], ofertas[sku] = total, oferta
        juntos.append(sku)
    if not juntos:
        return None
    vencido = vivo is None and _perdeu_se(deps, estado, juntos[0])
    avisos = (*((CARRINHO_VENCIDO,) if vencido else ()), *((FALTAM_ARTIGOS,) if faltam else ()))
    alvo = juntos[0] if len(juntos) == 1 else None
    return await propor_linhas(deps, estado, vivo, linhas, ofertas, alvo, avisos=avisos)


async def propor_linhas(
    deps: Dependencias,
    estado: Mapping[str, Any],
    vivo: Mapping[str, Any] | None,
    linhas: Mapping[str, int],
    ofertas: Mapping[str, Mapping[str, Any]],
    alvo: str | None,
    *,
    avisos: tuple[str, ...] = (),
    ponto: str | None = None,
    entrega: Mapping[str, Any] | None = None,
    pergunta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Propoe as `linhas` e devolve o delta: o carrinho novo, ou o anterior e o porque.

    `alvo` e o artigo de que o cliente falou neste turno, e `ponto` o que ele escolheu; sem
    escolha, o do carrinho (KAM-397). `entrega` e a escolha dela, pela mesma regra (KAM-395), e
    `pergunta`, que so vem num turno da entrega, diz como se mostra o passo seguinte.
    """
    linhas = dict(linhas)
    if deps.entrega and entrega is None:
        # Sem carrinho a que juntar, a compra e outra: a escolha e a morada da anterior nao passam para ela.
        herda = vivo is not None or _deste_turno(estado)
        entrega = (escolha_de(estado) if herda else None) or {"modo": None}
    if deps.pontos:
        ponto = ponto or (vivo or {}).get("levantamento_ponto_id")
    if deps.pontos and ponto is None and _deste_turno(estado):
        # O turno repetido: o ponto unico que o COM deu da primeira vez e o do botao que o
        # cliente ja pode ter no ecra.
        ponto = estado["cart"].get("levantamento_ponto_id")
    antes = {str(l["sku"]): int(l["qty"]) for l in vivo["linhas"]} if vivo else {}
    recusadas: list[dict[str, Any]] = []
    proposta: Any = None
    rascunho: dict[str, Any] = {}
    da_entrega: tuple[str, ...] = ()
    for _ in range(_MAXIMO_DE_PROPOSTAS):
        if not linhas:
            break
        itens = tuple({"sku": s, "qty": q} for s, q in sorted(linhas.items()))

        async def chamar(
            escolha: Mapping[str, Any] | None, itens: tuple[dict[str, Any], ...] = itens
        ) -> tuple[Any, dict[str, Any]]:
            levanta = escolha is None or escolha.get("modo") == LEVANTAMENTO
            return await _propor_o_carrinho(
                deps, estado, itens, por_linha=True, ponto=ponto if levanta else None, entrega=escolha
            )

        if entrega is None:
            proposta, rascunho = await chamar(None)
        else:
            proposta, rascunho, entrega, ditos = await propor(deps, estado, entrega, chamar)
            da_entrega = (*da_entrega, *ditos)
        if not proposta.ok:
            return _sem_proposta(deps, estado, vivo, proposta, linhas, ofertas, alvo, avisos)
        fora = tuple(proposta.data.get("recusadas") or ())
        if not fora:
            break
        for sku, qty, erro in fora:
            if sku not in linhas:
                continue
            repoe = erro == OUT_OF_STOCK and sku in antes and antes[sku] != qty
            if repoe:
                linhas[sku] = antes[sku]
            else:
                del linhas[sku]
            recusadas = [r for r in recusadas if r["sku"] != sku]
            recusadas.append(
                {
                    "sku": sku,
                    "qty": int(qty),
                    # Ficar como estava ou nunca ter entrado diz-se com a frase do erro; sair
                    # do carrinho diz-se como saida, que e o que o cliente nao pediu.
                    "aviso": _porque_saiu(erro) if sku in antes and not repoe else _do_erro(erro),
                }
            )
    else:
        return _por_actualizar(deps, estado, vivo, ofertas, alvo, avisos)

    nomes = [ofertas[r["sku"]] for r in recusadas if r["sku"] not in linhas]
    if not linhas:
        # Tudo recusado. Com carrinho, ficou vazio; sem ele, nunca chegou a haver.
        delta: dict[str, Any] = {
            "ofertas": tuple(nomes),
            "avisos": _avisos_com(estado, *avisos, *((CARRINHO_VAZIO,) if vivo else ())),
            "carrinho_do_turno": {"recusadas": tuple(recusadas)},
            "ultima_oferta": _depois_da_recusa(deps, recusadas, ofertas, alvo, linhas),
        }
        if vivo:
            if not vivo.get("refeito_de") or vivo.get("guardado_id"):
                # O pedido refeito (KAM-398) ainda nao se guardou: sem id largava-se outro.
                await largar(deps, estado, vivo.get("guardado_id"))
            delta.update(cart=None, stage="browsing")
        return delta

    do_carrinho = tuple(ofertas[s] for s in sorted(linhas))
    novo = _carrinho_da_proposta(deps, proposta, rascunho, do_carrinho)
    if novo is None:
        return _por_actualizar(deps, estado, vivo, ofertas, alvo, avisos)
    carrinho = novo["cart"]
    precos = {f.sku: f.value for f in proposta.facts if f.kind == "price"}
    carrinho["precos"] = precos
    carrinho["mudado_em"] = estado["turn_id"]
    if vivo and vivo.get("refeito_de"):
        carrinho["refeito_de"] = vivo["refeito_de"]
    if vivo and vivo.get("sugestao"):
        carrinho["sugestao"] = vivo["sugestao"]
    carrinho["antes"] = (
        {c: v for c, v in vivo.items() if c not in ("antes", "mudado_em")} if vivo else None
    )
    no_estado = estado.get("cart") or {}
    if all(rascunho[c] == no_estado.get(c) for c in ("draft_id", "draft_version")):
        # O mesmo carrinho guarda o `cart_id` do botao que o cliente tem (KAM-290), e a marca
        # de uma criacao incerta: a encomenda dele pode ja ter nascido no COM.
        carrinho["cart_id"] = no_estado["cart_id"]
        if no_estado.get("criacao_incerta"):
            carrinho["criacao_incerta"] = True
            if no_estado.get("incerta"):
                carrinho["incerta"] = no_estado["incerta"]
    carrinho.update(await guardar(deps, estado, carrinho, vivo))
    if carrinho.get("substituiu"):
        # O que o cliente deixou ainda estava guardado, e e este que passa a contar (I3).
        avisos = (*(a for a in avisos if a != CARRINHO_VENCIDO), CARRINHO_SUBSTITUIDO)
    lida = proposta.data.get("entrega")
    if entrega is not None:
        carrinho["entrega"] = {
            **{c: v for c, v in entrega.items() if c not in ("avisos", "feito_em", "pergunta")},
            # O turno em que se fez a pergunta: a resposta escrita e a mensagem a seguir.
            # Acima do valor maximo nao se perguntou nada (KAM-682), e «e muito caro» nao e uma morada.
            "turno": -1 if carrinho.get("acima_do_maximo") else int(estado.get("turn_seq") or 0),
            "em": deps.relogio(),
        }
        if ja_respondeu(estado):
            carrinho["entrega"]["feito_em"] = estado["turn_id"]
        carrinho["entrega_esperada_minor"] = lida["taxa_minor"] if lida else 0
        carrinho["morada_id"] = entrega.get("morada_id")
        # A zona de que o total leva a taxa. A da `entrega` muda antes da proposta seguinte.
        carrinho["zona_cotada"] = lida["zona_id"] if lida else None
    mudou_o_preco = bool(vivo) and _mudou_o_preco(vivo, carrinho)
    if mudou_o_preco:
        avisos = (*avisos, PRICE_CHANGED)
    avisos = (*avisos, *dict.fromkeys(da_entrega))
    if carrinho.get("ponto_em_falta"):
        avisos = (*avisos, AVISO_DO_PONTO[carrinho["ponto_em_falta"]])
    return {
        **novo,
        "ofertas": (*do_carrinho, *nomes),
        "avisos": _avisos_com(estado, *avisos),
        "carrinho_do_turno": {
            "recusadas": tuple(recusadas),
            **(
                {}
                if lida is None
                else {
                    "entrega": {
                        **lida,
                        **(pergunta or {}),
                        # A meio das perguntas so sai a pergunta; o resumo volta com a ultima.
                        "so_a_pergunta": pergunta is not None
                        and em_falta(entrega) is not None
                        and not recusadas
                        and not mudou_o_preco,
                    }
                }
            ),
        },
        "ultima_oferta": _depois_da_recusa(deps, recusadas, ofertas, alvo, linhas),
    }


def _mudou_o_preco(vivo: Mapping[str, Any], novo: Mapping[str, Any]) -> bool:
    """Se uma linha que ja la estava tem outro preco (KAM-290).

    O preco de uma cotacao nao vem em *fact*; para esse serve o total, quando as linhas sao
    as mesmas.
    """
    antigos = vivo.get("precos") or {}
    if any(antigos.get(sku, valor) != valor for sku, valor in novo["precos"].items()):
        return True
    mesmas = _linhas_canonicas(tuple(vivo["linhas"])) == _linhas_canonicas(tuple(novo["linhas"]))
    # Sem total: o guardado voltou com linhas a menos, e o dele somava outras.
    if vivo.get("total_minor") is None or not mesmas:
        return False
    if vivo.get("zona_cotada") == novo.get("zona_cotada"):
        return vivo["total_minor"] != novo["total_minor"]
    # KAM-395. Com outra zona o total muda porque o cliente a escolheu: comparam-se os artigos.
    return _so_os_artigos(vivo) != _so_os_artigos(novo)


def _so_os_artigos(carrinho: Mapping[str, Any]) -> int:
    return int(carrinho["total_minor"]) - int(carrinho.get("entrega_esperada_minor") or 0)


def _depois_da_recusa(
    deps: Dependencias,
    recusadas: list[dict[str, Any]],
    ofertas: Mapping[str, Mapping[str, Any]],
    alvo: str | None,
    linhas: Mapping[str, int],
) -> dict[str, Any] | None:
    """A `ultima_oferta`: o artigo de que um numero solto fala no turno seguinte."""
    faltou = [r for r in recusadas if r["sku"] == alvo] or recusadas
    if faltou:
        unica = faltou[0]
        sem_stock = unica["aviso"] in (OUT_OF_STOCK, ARTIGO_RETIRADO_SEM_STOCK)
        if len(faltou) > 1 or not sem_stock or unica["qty"] == 1:
            # Se nem uma ha, ou foram varias, um numero solto nao tem resposta certa.
            return None
        # KAM-426: quem pediu 200 e nao ha responde com outro numero.
        lembrada = _por_dizer_a_quantidade(deps, ofertas[unica["sku"]])
        return dict(lembrada, alterar=True) if unica["sku"] in linhas else lembrada
    if alvo in linhas:
        return _por_alterar(deps, ofertas[str(alvo)])
    if len(linhas) == 1:
        return _por_alterar(deps, ofertas[next(iter(linhas))])
    # Com varias linhas e nenhuma falada, «2 unidades» nao diz de qual.
    return None


def _sem_proposta(
    deps: Dependencias,
    estado: Mapping[str, Any],
    vivo: Mapping[str, Any] | None,
    proposta: Any,
    linhas: Mapping[str, int],
    ofertas: Mapping[str, Mapping[str, Any]],
    alvo: str | None,
    avisos: tuple[str, ...],
) -> dict[str, Any]:
    """O COM nao respondeu, ou recusou a proposta inteira."""
    aviso = _aviso_do_erro(proposta)
    if aviso in (UPSTREAM_TIMEOUT, UPSTREAM_DOWN):
        if vivo is not None:
            return _por_actualizar(deps, estado, vivo, ofertas, alvo, avisos)
        # Sem carrinho, o `cart_build` decide pelo tempo da queda (KAM-459), como sem a flag.
        delta: dict[str, Any] = {
            "ofertas": (ofertas[alvo],) if alvo is not None else (),
            "avisos": _avisos_com(estado, *avisos, aviso),
        }
        if alvo is not None and linhas.get(alvo, 1) > 1:
            delta["ultima_oferta"] = _por_dizer_a_quantidade(deps, ofertas[alvo])
        return delta
    return {
        "ofertas": (ofertas[alvo],) if alvo is not None else (),
        "avisos": _avisos_com(estado, *avisos, aviso),
        "carrinho_do_turno": {"recusadas": ()},
        "ultima_oferta": None,
    }


def _por_actualizar(
    deps: Dependencias,
    estado: Mapping[str, Any],
    vivo: Mapping[str, Any] | None,
    ofertas: Mapping[str, Mapping[str, Any]],
    alvo: str | None,
    avisos: tuple[str, ...],
) -> dict[str, Any]:
    """O carrinho fica como estava, e diz-se. **Nao e um `UPSTREAM_*`**: esse levava a venda
    a uma pessoa, e aqui ha um carrinho valido com o botao dele no ecra."""
    if vivo is None:
        return {"avisos": _avisos_com(estado, *avisos, VALIDATION_ERROR)}
    delta: dict[str, Any] = {
        "avisos": _avisos_com(estado, *avisos, CARRINHO_POR_ACTUALIZAR),
        "carrinho_do_turno": {"recusadas": ()},
    }
    if alvo is not None:
        # «Pode tentar outra vez»: «2 unidades» a seguir fala do artigo que falhou.
        delta["ultima_oferta"] = dict(
            _por_dizer_a_quantidade(deps, ofertas[alvo]),
            alterar=any(l["sku"] == alvo for l in vivo["linhas"]),
        )
    return delta


def _do_erro(erro: str) -> str:
    return erro if erro in AVISOS else VALIDATION_ERROR


def _porque_saiu(erro: str) -> str:
    return ARTIGO_RETIRADO_SEM_STOCK if erro == OUT_OF_STOCK else ARTIGO_RETIRADO


def _sem_imagem(oferta: Mapping[str, Any]) -> dict[str, Any]:
    crua: dict[str, Any] = dict(_oferta_crua(oferta))
    crua.pop("media_ref", None)
    return crua


async def mostrar_outra_vez(
    deps: Dependencias,
    estado: Mapping[str, Any],
    *avisos: str,
    ponto: str | None = None,
    entrega: Mapping[str, Any] | None = None,
    pergunta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """O carrinho a espera, revalidado no COM linha a linha, com os `avisos` antes."""
    vivo = None if _ja_encomendado(estado) else carrinho_de_partida(deps, estado)
    if vivo is None:
        return {"avisos": _avisos_com(estado, *(avisos or (CARRINHO_VAZIO,)))}
    linhas = {str(l["sku"]): int(l["qty"]) for l in vivo["linhas"]}
    ofertas = {o["sku"]: dict(o) for o in vivo["ofertas"]}
    return await propor_linhas(
        deps, estado, vivo, linhas, ofertas, None, avisos=avisos, ponto=ponto, entrega=entrega, pergunta=pergunta
    )


async def tratar_toque(
    deps: Dependencias, estado: Mapping[str, Any], toque: Mapping[str, Any]
) -> dict[str, Any]:
    """Um toque do carrinho: mudar, continuar, manter, alterar, remover ou a quantidade."""
    vencido = _perdeu_se(deps, estado)
    largar = {"cart": None, "stage": "browsing"} if vencido else {}
    if toque["accao"] == "mais":
        # O carrinho fica como esta; o artigo seguinte junta-se a ele.
        if carrinho_vivo(deps, estado) is not None:
            largar = {"cart": _renovado(deps, estado)}
        return {
            "avisos": _avisos_com(
                estado, *((CARRINHO_VENCIDO,) if vencido else ()), CONTINUAR_A_COMPRAR
            ),
            "ultima_oferta": None,
            "carrinho_do_turno": {"recusadas": ()},
            **largar,
        }
    vivo = None if _ja_encomendado(estado) else carrinho_de_partida(deps, estado)
    if vivo is None:
        return _toque_sem_carrinho(deps, estado)
    if toque["accao"] == "seguir":
        # KAM-413. Quer o carrinho que tem, seja de que versao for a lista: nada nela se altera.
        return await mostrar_outra_vez(deps, estado)
    linhas = _ordenadas(vivo)
    indice = toque["linha"]
    if toque["cart_id"] != vivo["cart_id"] or (indice is not None and indice >= len(linhas)):
        # A lista e de uma versao anterior (KAM-290): o indice dela podia ser outro artigo.
        return await mostrar_outra_vez(deps, estado, LISTA_ANTIGA)
    if toque["accao"] in ("ver", "abrir"):
        return await mostrar_outra_vez(deps, estado)
    if toque["accao"] == "mudar":
        return {
            "avisos": _avisos_com(estado, MUDAR_O_QUE),
            "ultima_oferta": {"escolher": "rever", "em": deps.relogio()} if deps.revisao else None,
            "cart": _renovado(deps, estado),
            "carrinho_do_turno": {
                "recusadas": (),
                "escolha": {
                    "opcoes": "carrinho",
                    "cart_id": vivo["cart_id"],
                    # Com a revisao, a entrega muda-se na lista do «Alterar», e nao aqui.
                    **({} if deps.revisao else _da_para_mudar_a_entrega(deps, estado)),
                },
            },
        }
    if toque["accao"] == "rever":
        return _alterar_o_pedido(deps, estado, vivo)
    if toque["accao"] == "nome":
        return await perguntar_o_nome(deps, estado, vivo)
    if toque["accao"] == "ponto":
        return await _mudar_de_ponto(deps, estado, vivo)
    if indice is None and len(linhas) == 1:
        indice = 0
    sku = None if indice is None else str(linhas[indice]["sku"])
    if toque["accao"] == "alterar" and sku is not None:
        from .frases_do_carrinho import ao_dizer_qual, numero_por_atribuir  # la importa-se este modulo

        if (n := numero_por_atribuir(estado)) is not None:
            # KAM-674: ja disse quantas.
            accao, n = ao_dizer_qual(n, SEM_QUANTIDADE, int(linhas[indice or 0]["qty"]))
            return await _fazer(deps, estado, vivo, accao, sku, n)
    return await _fazer(deps, estado, vivo, toque["accao"], sku, toque["n"])


def _alterar_o_pedido(
    deps: Dependencias, estado: Mapping[str, Any], vivo: Mapping[str, Any]
) -> dict[str, Any]:
    """KAM-398. A lista do que se altera; o carrinho fica como esta.

    shortcut: so o nome, a modalidade e a morada, o ponto de levantamento, o carrinho e o colega;
    reve-se quando houver outra coisa para mudar, com uma linha em `_lista_do_carrinho`.
    """
    return {
        "avisos": _avisos_com(estado, ALTERAR_O_PEDIDO),
        "ultima_oferta": {"escolher": "rever", "em": deps.relogio()},
        "cart": _renovado(deps, estado),
        "carrinho_do_turno": {
            "recusadas": (),
            "escolha": {
                "opcoes": "rever",
                "cart_id": vivo["cart_id"],
                "com_nome": deps.dados_do_cliente is not None,
                "com_ponto": deps.pontos and bool(vivo.get("levantamento_ponto_id")),
                **_da_para_mudar_a_entrega(deps, estado),
            },
        },
    }


async def perguntar_o_nome(
    deps: Dependencias, estado: Mapping[str, Any], vivo: Mapping[str, Any]
) -> dict[str, Any]:
    """KAM-398. Outro nome no pedido: a pergunta do KAM-394, com volta ao carrinho."""
    if deps.dados_do_cliente is None:
        # Uma lista enviada antes de a flag se desligar.
        return await mostrar_outra_vez(deps, estado)
    from .identificacao import mudar_o_nome  # la importa-se este modulo

    return {**mudar_o_nome(deps, estado, str(vivo["cart_id"])), "ultima_oferta": None, "cart": _renovado(deps, estado)}


def _da_para_mudar_a_entrega(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, bool]:
    """KAM-395. A linha que volta a perguntar como se recebe, so onde ha o que mudar."""
    return {"entrega": True} if deps.entrega and escolha_de(estado).get("pode_mudar") else {}


async def _mudar_de_ponto(
    deps: Dependencias, estado: Mapping[str, Any], vivo: Mapping[str, Any]
) -> dict[str, Any]:
    """KAM-398. Os pontos da loja outra vez. O carrinho guarda o que tinha ate ao toque.

    A lista vem do COM, proposta **sem** ponto; nada dessa proposta fica no estado, e o
    «Confirmar» de antes continua a valer o que dizia.
    """
    itens = tuple({"sku": str(l["sku"]), "qty": int(l["qty"])} for l in _ordenadas(vivo))
    rascunho = rascunho_do_turno(estado, itens, deps.relogio())
    proposta = await _propor(deps, estado, itens, rascunho, por_linha=True)
    lido = (proposta.data.get("levantamento") if proposta.ok else None) or {}
    pontos = tuple(lido.get("pontos") or ())
    if not pontos:
        if "id" in lido:
            # Se o unico ja nao e o do carrinho, quem o diz e a proposta com o ponto antigo.
            mesmo = lido["id"] == vivo.get("levantamento_ponto_id")
            return await mostrar_outra_vez(deps, estado, *((PONTO_UNICO,) if mesmo else ()))
        if lido.get("motivo") == levantamento.PONTO_SEM_STOCK:
            return await mostrar_outra_vez(deps, estado)
        ofertas = {o["sku"]: dict(o) for o in vivo["ofertas"]}
        return _por_actualizar(deps, estado, vivo, ofertas, None, ())
    dos_pontos = {p["fact_id"] for p in pontos}
    return {
        "avisos": _avisos_com(estado, PONTO_POR_ESCOLHER),
        "facts": tuple(f for f in proposta.facts if f.fact_id in dos_pontos),
        "ultima_oferta": {"escolher": "rever", "em": deps.relogio()},
        "cart": _renovado(deps, estado),
        "carrinho_do_turno": {"recusadas": (), "escolha": {"opcoes": "ponto", "pontos": pontos}},
    }


def _toque_sem_carrinho(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    """Um toque numa lista do carrinho, quando ja nao ha carrinho a que ele se aplique."""
    vencido = _perdeu_se(deps, estado)
    no_estado = estado.get("cart") or {}
    if no_estado.get("criacao_incerta"):
        # A encomenda pode ter nascido: convidar a comprar outra vez era pedir a segunda.
        avisos = (PEDIDO_POR_VERIFICAR,)
    elif vencido:
        avisos = (CARRINHO_VENCIDO, CARRINHO_VAZIO)
    else:
        avisos = (STALE_CONFIRMATION if no_estado else CARRINHO_VAZIO,)
    return {
        "avisos": _avisos_com(estado, *avisos),
        **({"cart": None, "stage": "browsing"} if vencido else {}),
    }


async def escolher_ponto(
    deps: Dependencias, estado: Mapping[str, Any], ponto: str
) -> dict[str, Any]:
    """O carrinho, proposto outra vez para levantar no `ponto` tocado (KAM-397).

    Vale tambem numa lista antiga: e como o cliente troca de ponto, e quem diz se o ponto ainda
    serve e o COM. O carrinho e sempre o de agora.
    """
    vivo = None if _ja_encomendado(estado) else carrinho_de_partida(deps, estado)
    if vivo is None:
        return _toque_sem_carrinho(deps, estado)
    linhas = {str(l["sku"]): int(l["qty"]) for l in vivo["linhas"]}
    ofertas = {o["sku"]: dict(o) for o in vivo["ofertas"]}
    entrega = None
    if deps.entrega and escolha_de(estado).get("modo") == ENTREGA:
        # KAM-395: quem toca num ponto da loja quer levantar, e o que ia receber em casa muda.
        entrega, _ditos, _pergunta = await escolher_por_toque(deps, estado, MODO_DE_LEVANTAMENTO)
    return await propor_linhas(deps, estado, vivo, linhas, ofertas, None, ponto=ponto, entrega=entrega)


async def tratar_a_entrega(
    deps: Dependencias, estado: Mapping[str, Any], toque: str, *avisos: str
) -> dict[str, Any]:
    """Um toque na modalidade, na zona ou no bairro (KAM-395). Vale tambem numa lista antiga."""
    vivo = None if _ja_encomendado(estado) else carrinho_de_partida(deps, estado)
    if vivo is None:
        return _toque_sem_carrinho(deps, estado)
    escolha, ditos, pergunta = await escolher_por_toque(deps, estado, toque)
    return await mostrar_outra_vez(
        deps, estado, *avisos, *ditos, entrega=escolha, pergunta=pergunta
    )


async def mostrar_a_entrega(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, Any]:
    """O passo seguinte ao que o cliente escreveu, ou a localizacao que mandou (KAM-395)."""
    escolha = escolha_de(estado)
    return await mostrar_outra_vez(
        deps, estado, *(escolha.get("avisos") or ()), entrega=escolha, pergunta=escolha.get("pergunta") or {}
    )


async def tratar_escrito(
    deps: Dependencias, estado: Mapping[str, Any], pedido: Mapping[str, Any]
) -> dict[str, Any]:
    """Um pedido sobre o carrinho lido por regras (`frases_do_carrinho.py`)."""
    if pedido["accao"] == "ver":
        delta = await mostrar_outra_vez(deps, estado)
    else:
        vivo = carrinho_de_partida(deps, estado)
        if vivo is None:
            return {"avisos": _avisos_com(estado, CARRINHO_VAZIO)}
        if pedido["accao"] == "rever":
            delta = _alterar_o_pedido(deps, estado, vivo)
        elif pedido["accao"] == "nome":
            delta = await perguntar_o_nome(deps, estado, vivo)
        elif pedido["accao"] == "ponto":
            delta = await _mudar_de_ponto(deps, estado, vivo)
        elif pedido["accao"] == "juntar":
            oferta = next(o for o in vivo["ofertas"] if o["sku"] == pedido["sku"])
            delta = await juntar(deps, estado, oferta, pedido["n"], substituir=False, ja_disse=True)
        else:
            delta = await _fazer(deps, estado, vivo, pedido["accao"], pedido["sku"], pedido["n"])
    if pedido["repetir"]:
        # A mensagem trazia tambem outro pedido, e nao se perde calado (I3).
        delta["avisos"] = (*delta["avisos"], COMPRA_POR_REPETIR)
    return delta


async def _fazer(
    deps: Dependencias,
    estado: Mapping[str, Any],
    vivo: Mapping[str, Any],
    accao: str,
    sku: str | None,
    n: int | None,
) -> dict[str, Any]:
    """Alterar, remover ou dar `n` unidades a uma linha; sem `sku`, pergunta qual."""
    linhas = _ordenadas(vivo)
    ofertas = {o["sku"]: dict(o) for o in vivo["ofertas"]}
    if sku is None:
        # Que artigo? A escolha e uma lista, sem modelo (KAM-375).
        alterar = accao == "alterar"
        return {
            "ofertas": tuple(ofertas[str(l["sku"])] for l in linhas),
            "avisos": _avisos_com(estado, ALTERAR_QUAL if alterar else REMOVER_QUAL),
            # Sem `sku`: nenhum artigo e «esse», e o nome escrito a seguir responde a isto.
            "ultima_oferta": {"escolher": accao, "n": n, "turno": int(estado.get("turn_seq") or 0), "em": deps.relogio()},
            "cart": _renovado(deps, estado),
            "carrinho_do_turno": {
                "recusadas": (),
                "escolha": {
                    "opcoes": "cart_alterar" if alterar else "cart_remover",
                    "cart_id": vivo["cart_id"],
                    "skus": tuple(str(l["sku"]) for l in linhas),
                },
            },
        }
    if accao == "ficar_ou_juntar":
        return _ficar_ou_juntar(deps, estado, vivo, sku, int(n or 1))  # a resposta nao disse qual
    if accao == "duvidar":
        # KAM-461: a frase nao diz que e para tirar. O carrinho fica como esta ate ao toque.
        return {
            "ofertas": (ofertas[sku],),
            "avisos": _avisos_com(estado, TIRAR_OU_MANTER),
            "ultima_oferta": {"escolher": "duvidar", "alvo": sku, "em": deps.relogio()},
            "cart": _renovado(deps, estado),
            "carrinho_do_turno": {
                "recusadas": (),
                "escolha": {
                    "opcoes": "tirar_ou_manter",
                    "cart_id": vivo["cart_id"],
                    "linha": [str(l["sku"]) for l in linhas].index(sku),
                },
            },
        }
    quantidades = {str(l["sku"]): int(l["qty"]) for l in linhas}
    if accao == "remover":
        del quantidades[sku]
        if not quantidades:
            await largar(deps, estado, vivo.get("guardado_id"))
            return {
                "avisos": _avisos_com(estado, CARRINHO_VAZIO),
                "cart": None,
                "stage": "browsing",
                "ultima_oferta": None,
                "carrinho_do_turno": {"recusadas": ()},
            }
        return await propor_linhas(deps, estado, vivo, quantidades, ofertas, None)
    if accao == "qtd":
        quantidades[sku] = int(n or 1)
        return await propor_linhas(deps, estado, vivo, quantidades, ofertas, sku)
    indice = [str(l["sku"]) for l in linhas].index(sku)
    return await _perguntar_quantas(deps, estado, vivo, indice, ofertas[sku])


async def com_menos_unidades(
    deps: Dependencias, estado: Mapping[str, Any], delta: dict[str, Any]
) -> dict[str, Any]:
    """KAM-679: o `delta` de quem pediu mais do que ha de um artigo, com o que ele pode escolher a seguir.

    So com o artigo ainda a espera de um numero (`_depois_da_recusa`). Se o COM ja nao tem nenhum, nao se
    pergunta outra vez; se nao respondeu, fica a frase da recusa.
    """
    # shortcut: sem as `varias_linhas` nao ha `carrinho_do_turno`, e fica so a frase da recusa; rever se
    # uma loja usar o tradutor sem elas.
    do_turno = delta.get("carrinho_do_turno") or {}
    recusadas = do_turno.get("recusadas") or ()
    ultima = delta.get("ultima_oferta") or {}
    if not (deps.jornada and deps.tradutor) or len(recusadas) != 1 or (delta.get("draft") or {}).get("ajuda"):
        return delta
    sku, pedidas = recusadas[0]["sku"], int(recusadas[0]["qty"])
    if recusadas[0]["aviso"] != OUT_OF_STOCK or pedidas < 2 or ultima.get("sku") != sku:
        return delta
    lido = await _invocar(deps, estado, "get_price_stock", {"skus": (sku,)})
    if not lido.ok:
        return delta
    stock = tuple(f for f in lido.facts if f.kind == "stock" and f.sku == sku)
    if any(not f.value for f in stock):
        return delta if ultima.get("alterar") else dict(delta, ultima_oferta=None)
    return {
        **delta,
        "facts": (*(delta.get("facts") or ()), *stock),
        "carrinho_do_turno": dict(do_turno, menos={"sku": sku, "ate": pedidas - 1}),
    }


async def _perguntar_quantas(
    deps: Dependencias,
    estado: Mapping[str, Any],
    vivo: Mapping[str, Any],
    indice: int,
    oferta: Mapping[str, Any],
) -> dict[str, Any]:
    """«Quantas unidades?» de uma linha: a lista ate ao stock, a fixa, ou o numero escrito.

    Um produto que o COM leu sem dizer quantos ha leva a lista fixa (KAM-679). Se o COM nao
    respondeu, ou esta esgotado, nao ha lista, e a pergunta escrita chega: a resposta e lida na
    mesma (KAM-426).
    """
    lido = await _invocar(deps, estado, "get_price_stock", {"skus": (oferta["sku"],)})
    stock = tuple(
        f
        for f in (lido.facts if lido.ok else ())
        if f.kind == "stock" and f.sku == oferta["sku"] and (f.value or 0) > 0
    )
    sem_numero = deps.tradutor and lido.ok and sem_numero_que_dizer(lido.facts, oferta["sku"])
    delta: dict[str, Any] = {
        "ofertas": (oferta,),
        "facts": stock,
        "avisos": _avisos_com(estado, QUANTIDADE_EM_FALTA),
        "ultima_oferta": dict(_por_dizer_a_quantidade(deps, oferta), alterar=True),
        "cart": _renovado(deps, estado),
        "carrinho_do_turno": {"recusadas": ()},
    }
    if stock or sem_numero:
        delta["carrinho_do_turno"]["escolha"] = {
            "opcoes": "cart_qtd",
            "cart_id": vivo["cart_id"],
            "sku": oferta["sku"],
            "linha": indice,
            **({"stock_por_confirmar": True} if sem_numero else {}),
        }
    return delta
