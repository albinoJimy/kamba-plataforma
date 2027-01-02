"""Em que ponto da venda ficou a conversa, a partir do que o turno deixou (KAM-416).

Le o estado com que o grafo acabou e nao muda nada nele: nenhum no conhece este ficheiro, e a
resposta ao cliente e a mesma com a flag ligada ou desligada. O que se guarda, e onde, esta em
`tls/estado_da_venda.py`; quem le o resultado chama a `platform.estado_da_venda` (revisao da
base), que lhe junta a encomenda e quem tem a palavra.

Um turno que nao move a venda (o horario da loja, o estado de um pedido, uma avaria, uma passagem
a um colega) devolve `None`, e fica o que estava. Um carrinho que expirou tambem nao move nada.

**Um passo novo** e uma linha no `PASSO_DO_AVISO`, se um aviso o diz, ou nada aqui, se e a
encomenda que o diz: a preparacao e a saida (KAM-406, KAM-408) so existem na funcao da base. A entrega (KAM-395) le-se na escolha do carrinho e nao nos
avisos: perguntar a modalidade ou a zona nao traz aviso, e um aviso dela pode sair com tudo escolhido.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from ...escolhas import PREFIXO_DE_PAGO
from ...saida import (
    PREFIXO_DA_FORMA,
    PREFIXO_DE_COMPRAR,
    PREFIXO_DE_DETALHES,
    PREFIXO_DE_RETOMAR,
    PREFIXO_DO_MEIO,
    meio_e_referencia,
)
from ...tls.estado_da_venda import PassoDaVenda
from ...validador.render import PREFIXO_DE_RESULTADO, PREFIXO_DE_VARIANTE
from . import ponto_da_compra
from .apoio import _botao_do_turno, _mensagens_deste_turno, _opcao_do_turno
from .arestas import (
    ARTIGO_EM_FALTA,
    CARRINHO_POR_ACTUALIZAR,
    CARRINHO_VAZIO,
    CARRINHO_VENCIDO,
    DADOS_EM_FALTA,
    DADOS_INDISPONIVEIS,
    MEIO_INDISPONIVEL,
    MEIO_POR_ESCOLHER,
    PAGAMENTO_DECLARADO,
    PESQUISA_EXPIRADA,
    QUAL_DAS_OPCOES,
    QUANTIDADE_ACIMA_DO_MAXIMO,
    QUANTIDADE_EM_FALTA,
)
from .cancelar_encomenda import numero_do_toque
from .entrega import em_falta
from .identificacao import passo_aberto
from .leitura import e_saudacao
from .sugestoes import sugeridos_no_turno

ATENDIMENTO_INICIAL: Final = "atendimento_inicial"
IDENTIFICACAO_DA_INTENCAO: Final = "identificacao_da_intencao"
PESQUISA_DE_PRODUTOS: Final = "pesquisa_de_produtos"
APRESENTACAO_DE_RESULTADOS: Final = "apresentacao_de_resultados"
SELECCAO_DE_PRODUTO: Final = "seleccao_de_produto"
CONFIGURACAO_DE_PRODUTO: Final = "configuracao_de_produto"
CARRINHO: Final = "carrinho"
IDENTIFICACAO_DO_CLIENTE: Final = "identificacao_do_cliente"
ESCOLHA_DA_ENTREGA: Final = "escolha_da_entrega"
REVISAO_DA_ENCOMENDA: Final = "revisao_da_encomenda"
CONFIRMACAO_DA_ENCOMENDA: Final = "confirmacao_da_encomenda"
SELECCAO_DO_PAGAMENTO: Final = "seleccao_do_pagamento"
PAGAMENTO_PENDENTE: Final = "pagamento_pendente"
PAGAMENTO_EM_VERIFICACAO: Final = "pagamento_em_verificacao"
CANCELAMENTO: Final = "cancelamento"

#: So a leitura o diz, quando a encomenda foi entregue. Uma saudacao a seguir comeca outra venda.
VENDA_CONCLUIDA: Final = "venda_concluida"

#: O que um aviso do turno diz por si so, **pela ordem em que decide**: o que falta para encomendar
#: vale mais do que o artigo de que se fala na mesma resposta.
PASSO_DO_AVISO: Final = {
    DADOS_EM_FALTA: IDENTIFICACAO_DO_CLIENTE,
    DADOS_INDISPONIVEIS: IDENTIFICACAO_DO_CLIENTE,
    MEIO_POR_ESCOLHER: SELECCAO_DO_PAGAMENTO,
    MEIO_INDISPONIVEL: SELECCAO_DO_PAGAMENTO,
    QUANTIDADE_EM_FALTA: CONFIGURACAO_DE_PRODUTO,
    QUANTIDADE_ACIMA_DO_MAXIMO: CONFIGURACAO_DE_PRODUTO,
    ARTIGO_EM_FALTA: SELECCAO_DE_PRODUTO,
    QUAL_DAS_OPCOES: SELECCAO_DE_PRODUTO,
}

#: Uma saudacao so volta ao inicio a partir daqui: quem ja escolheu um artigo ou tem uma encomenda
#: a andar e diz «ola» continua onde estava. O `None` e a conversa sem passo nenhum.
_ANTES_DE_ESCOLHER: Final = (
    None,
    ATENDIMENTO_INICIAL,
    IDENTIFICACAO_DA_INTENCAO,
    PESQUISA_DE_PRODUTOS,
    APRESENTACAO_DE_RESULTADOS,
    CANCELAMENTO,
    VENDA_CONCLUIDA,
)
#: Com o carrinho aberto. Sem artigos volta a perguntar-se o que procura; um toque antigo num carrinho
#: que ja nao ha tambem o diz, e nao pode apagar a encomenda que entretanto se fez.
_COM_CARRINHO: Final = (
    SELECCAO_DE_PRODUTO,
    CONFIGURACAO_DE_PRODUTO,
    CARRINHO,
    IDENTIFICACAO_DO_CLIENTE,
    ESCOLHA_DA_ENTREGA,
    REVISAO_DA_ENCOMENDA,
    SELECCAO_DO_PAGAMENTO,
)
_SEM_NADA_COMECADO: Final = (None, ATENDIMENTO_INICIAL)
#: «Quero pagar» e «tem garantia?», escritos por quem ja encomendou, chegam ao catalogo e nao encontram
#: nada: so um artigo mostrado ou escolhido comeca outra venda e larga a encomenda.
_SEM_ENCOMENDA: Final = (*_ANTES_DE_ESCOLHER, *_COM_CARRINHO)


def passo_do_turno(fim: Any, agora: float) -> PassoDaVenda | None:
    """O passo em que o turno deixou a venda, ou `None` se nao a moveu."""
    if not isinstance(fim, Mapping) or fim.get("vertical") != "vendedor":
        return None
    if fim.get("persona") != "cliente" or fim.get("admissao"):
        return None
    avisos = tuple(fim.get("avisos") or ())
    dados = (fim.get("draft") or {}).get("dados")
    if isinstance(dados, Mapping) and dados.get("pedido_criado") and dados.get("order_id"):
        return PassoDaVenda(CONFIRMACAO_DA_ENCOMENDA, encomenda=str(dados["order_id"]))
    if fim.get("handoff"):
        return None
    if PAGAMENTO_DECLARADO in avisos:
        botao = _botao_do_turno(fim)
        if botao.startswith(PREFIXO_DE_PAGO):
            return PassoDaVenda(PAGAMENTO_EM_VERIFICACAO, encomenda=botao.removeprefix(PREFIXO_DE_PAGO))
        return PassoDaVenda(PAGAMENTO_EM_VERIFICACAO, declarada=True)
    ha_carrinho = _ha_carrinho(fim, agora)
    desistir = numero_do_toque(_botao_do_turno(fim))
    if desistir is not None:
        # KAM-399. Ligada a encomenda, o passo e o que ela disser: cancelada, ou como estava.
        return None if ha_carrinho else PassoDaVenda(CANCELAMENTO, encomenda=desistir)
    a_pagar = _encomenda_a_pagar(fim)
    if a_pagar is not None:
        # Um pedido antigo, com outro carrinho por confirmar: a venda em curso e a do carrinho.
        return None if ha_carrinho else PassoDaVenda(PAGAMENTO_PENDENTE, encomenda=a_pagar)
    cancelar = fim.get("cancelamento_pedido") or {}
    if cancelar.get("turn_id") == fim.get("turn_id") and cancelar.get("carrinho") and not ha_carrinho:
        # Largou o carrinho, e pode ter ficado uma encomenda por pagar: a conversa volta a falar dela.
        abertas = tuple(cancelar.get("pedidos") or ())
        return PassoDaVenda(CANCELAMENTO, encomenda=abertas[0] if abertas else None)
    a_perguntar = tuple(cancelar.get("por_cancelar") or ())
    if cancelar.get("turn_id") == fim.get("turn_id") and len(a_perguntar) == 1 and not ha_carrinho:
        # Perguntou-se se quer cancelar esta: e dela que a conversa fala agora.
        return PassoDaVenda(CANCELAMENTO, encomenda=a_perguntar[0]["numero"])
    for aviso, passo in PASSO_DO_AVISO.items():
        if aviso in avisos:
            if aviso == QUAL_DAS_OPCOES and ha_carrinho and _mostrou_o_resumo(fim):
                break  # A duvida e entre zonas ou bairros, e nao entre artigos.
            return PassoDaVenda(passo, so_a_partir_de=_SEM_ENCOMENDA if aviso == ARTIGO_EM_FALTA else None)
    if (fim.get("draft") or {}).get("variante"):  # KAM-389: a cor, o tamanho, ou quantas dessa
        return PassoDaVenda(CONFIGURACAO_DE_PRODUTO)
    passo = _do_carrinho(fim, avisos) if ha_carrinho else None
    if passo is None and CARRINHO_VENCIDO not in avisos:
        passo = _da_pesquisa(fim, avisos)
    if passo is not None:
        return PassoDaVenda(passo, so_a_partir_de=_SEM_ENCOMENDA if passo == PESQUISA_DE_PRODUTOS else None)
    if CARRINHO_VAZIO in avisos and CARRINHO_VENCIDO not in avisos:
        return PassoDaVenda(IDENTIFICACAO_DA_INTENCAO, so_a_partir_de=_COM_CARRINHO)
    # Um toque nao traz texto, e a janela devolvia o da mensagem anterior.
    textos = () if fim.get("input_kind") == "interactive" else _mensagens_deste_turno(fim)
    if textos and all(e_saudacao(t) for t in textos) and not ha_carrinho:
        return PassoDaVenda(ATENDIMENTO_INICIAL, so_a_partir_de=_ANTES_DE_ESCOLHER)
    return PassoDaVenda(IDENTIFICACAO_DA_INTENCAO, so_a_partir_de=_SEM_NADA_COMECADO)


def passo_com_o_detalhe(fim: Any, agora: float) -> PassoDaVenda | None:
    """O `passo_do_turno`, com o que se perguntou na entrega e nos dados (KAM-663).

    Sao os dois passos com varias perguntas: sem isto nao se sabe se a compra parou na zona ou na morada.
    """
    passo = passo_do_turno(fim, agora)
    if passo is None:
        return None
    detalhe = None
    if passo.estado == IDENTIFICACAO_DO_CLIENTE:
        aberto = passo_aberto(fim, agora)
        detalhe = None if aberto is None else ponto_da_compra.dos_dados(aberto)
    elif passo.estado == ESCOLHA_DA_ENTREGA:
        falta = em_falta((fim.get("cart") or {}).get("entrega"))
        detalhe = ponto_da_compra.PONTO_DE_LEVANTAMENTO if falta is None else ponto_da_compra.da_entrega(falta)
    # Por extenso: o arranque recusa um `replace` nas verticais, por causa do `MinimisedText`.
    return PassoDaVenda(passo.estado, passo.encomenda, passo.declarada, passo.so_a_partir_de, detalhe)


def _encomenda_a_pagar(fim: Mapping[str, Any]) -> str | None:
    """A encomenda de um toque em «Ver como pagar» ou noutro meio de pagamento."""
    botao = _botao_do_turno(fim)
    if botao.startswith(PREFIXO_DE_RETOMAR):
        return botao.removeprefix(PREFIXO_DE_RETOMAR)
    if botao.startswith(PREFIXO_DA_FORMA):
        escolhido = meio_e_referencia(PREFIXO_DA_FORMA, botao)
        return escolhido[1] if escolhido else botao.removeprefix(PREFIXO_DA_FORMA)
    # A pergunta «como quer pagar?» fica no ecra depois de a encomenda nascer.
    escolhido = meio_e_referencia(PREFIXO_DO_MEIO, botao)
    carrinho = fim.get("cart") or {}
    if escolhido and carrinho.get("cart_id") == escolhido[1]:
        return carrinho.get("encomenda_id") or None
    return None


def _ha_carrinho(fim: Mapping[str, Any], agora: float) -> bool:
    """Um carrinho por confirmar e no prazo. Um gasto ou vencido fica no estado, e nao conta."""
    carrinho = fim.get("cart")
    return (
        isinstance(carrinho, Mapping)
        and bool(carrinho.get("cart_id"))
        and not (carrinho.get("draft_gasto") or carrinho.get("criacao_incerta"))
        and float(carrinho.get("expira_at") or 0) > agora
    )


def _mostrou_o_resumo(fim: Mapping[str, Any]) -> bool:
    """O turno propos o carrinho outra vez: com o total, ou so com a pergunta da entrega."""
    total = fim["cart"].get("total_fact_id")
    return fim.get("stage") == "awaiting_confirm" and any(
        getattr(f, "kind", None) == "total" and f.fact_id == total for f in fim.get("facts") or ()
    )


def _do_carrinho(fim: Mapping[str, Any], avisos: tuple[str, ...]) -> str | None:
    """O que o turno fez ao carrinho que esta a espera, ou `None` se falou de outra coisa."""
    carrinho = fim["cart"]
    do_turno = fim.get("carrinho_do_turno") or {}
    if sugeridos_no_turno(fim):
        return CARRINHO  # KAM-413: mostrou-se o carrinho, e nao se perguntou nada para o fechar
    if carrinho.get("acima_do_maximo") and _mostrou_o_resumo(fim):
        return CARRINHO  # KAM-682: idem, ate o pedido caber
    falta_a_entrega = em_falta(carrinho.get("entrega")) is not None
    if _mostrou_o_resumo(fim):
        por_escolher = carrinho.get("ponto_em_falta") or falta_a_entrega
        return ESCOLHA_DA_ENTREGA if por_escolher else REVISAO_DA_ENCOMENDA
    if (do_turno.get("escolha") or {}).get("opcoes") == "ponto":
        return ESCOLHA_DA_ENTREGA
    if falta_a_entrega and CARRINHO_POR_ACTUALIZAR in avisos:
        return ESCOLHA_DA_ENTREGA  # A mudanca falhou, e a mensagem seguinte ainda responde a pergunta.
    return CARRINHO if do_turno or fim.get("intent") in ("comprar", "confirmar") else None


def _da_pesquisa(fim: Mapping[str, Any], avisos: tuple[str, ...]) -> str | None:
    """O que o turno mostrou do catalogo."""
    intencao = fim.get("intent")
    if intencao not in ("produto", "preco_stock", "comprar") or PESQUISA_EXPIRADA in avisos:
        return None
    ofertas = tuple(fim.get("ofertas") or ())
    botao = _botao_do_turno(fim)
    if ofertas and botao.startswith((PREFIXO_DE_COMPRAR, PREFIXO_DE_DETALHES)):
        # «Comprar» pergunta a quantidade (KAM-388), se o artigo nao esgotou entretanto.
        esgotado = any(getattr(f, "kind", None) == "stock" and not f.value for f in fim.get("facts") or ())
        compra = botao.startswith(PREFIXO_DE_COMPRAR) and not esgotado
        return CONFIGURACAO_DE_PRODUTO if compra else SELECCAO_DE_PRODUTO
    tocada = _opcao_do_turno(fim)
    if tocada is not None and tocada[0] in (PREFIXO_DE_RESULTADO, PREFIXO_DE_VARIANTE) and ofertas:
        return SELECCAO_DE_PRODUTO
    if ofertas:
        return APRESENTACAO_DE_RESULTADOS
    # Uma compra sem artigo nenhum so e uma pesquisa se o que faltou foi encontra-lo.
    return PESQUISA_DE_PRODUTOS if intencao != "comprar" or "NOT_FOUND" in avisos else None
