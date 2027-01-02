"""Etapa **escolha**: que artigo da ultima oferta o cliente quer, e quantos."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from ...escolhas import Aberta, Opcao, resolver
from ...validador.render import PREFIXO_DE_PAGO
from .apoio import Dependencias, _oferta_crua, com_codigos
from .leitura import _COMPRA_DA_OFERTA, _SEM_ARTIGO, sem_acento_minusculo
from .meios import escreveu_um_meio
from .perguntas import opcoes_abertas
from .quantidade import (
    corrige_a_quantidade, POR_PERGUNTAR,
    SEM_QUANTIDADE,
    UNIDADES_DE_VENDA,
    Leitura,
    ler_quantidade,
    nucleo_do_nome,
    palavras_soltas,
)


def _pergunta_da_quantidade(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, str] | None:
    """O artigo de que perguntamos «quantas unidades?», se a pergunta ainda valer (KAM-426).

    **Nao depende da flag da jornada**: a pergunta sai em todos os ambientes, e uma
    pergunta cuja resposta («200») nao se percebe era pior do que nao perguntar.
    """
    ultima = estado.get("ultima_oferta")
    if not isinstance(ultima, Mapping) or not ultima.get("quantidade_por_dizer"):
        return None
    return _ultima_oferta_valida(deps, estado)


def _por_dizer_a_quantidade(deps: Dependencias, oferta: Mapping[str, Any]) -> dict[str, Any]:
    """A `ultima_oferta` de um artigo que espera pela quantidade."""
    lembrada: dict[str, Any] = dict(_oferta_crua(oferta))
    lembrada.pop("media_ref", None)
    return dict(lembrada, em=deps.relogio(), quantidade_por_dizer=True)


def sem_numero_que_dizer(facts: Sequence[Any], sku: str) -> bool:
    """KAM-679: o COM leu o preco do artigo e nao deu o numero que ha (`indicativo`, `confirmar_dono`).

    Sem o preco nao se leu o artigo, e um esgotado traz o *fact* `stock` a zero: nenhum dos dois conta.
    """
    do_artigo = {f.kind for f in facts if f.sku == sku}
    return "price" in do_artigo and "stock" not in do_artigo


#: As palavras de uma resposta a «quantas unidades?», alem das do `_SEM_ARTIGO`.
_DE_RESPOSTA: Final = frozenset(
    "obrigado obrigada ola oi bom boa dia tarde noite somente acho que disse vou eram era "
    "seja aí ai entao bem certo muito fica afinal alias digo melhor".split()
) | UNIDADES_DE_VENDA


def _so_fala_do_artigo(texto: str, nome: str) -> bool:
    """Se o texto nao nomeia outro artigo: «5 camisas, obrigado» sobre a «Camisa Azul»."""
    nucleo = nucleo_do_nome(nome)
    return all(
        p in _SEM_ARTIGO or p in _DE_RESPOSTA or p in nucleo or p + "s" in _SEM_ARTIGO | _DE_RESPOSTA
        for p in palavras_soltas(texto)
    )


def respondeu_a_quantidade(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> bool:
    """Se o texto responde ao «quantas unidades?», com um numero ou com um «sim» sem ele."""
    perguntado = _pergunta_da_quantidade(deps, estado)
    texto = com_codigos(deps, texto)
    return (
        perguntado is not None
        and _so_fala_do_artigo(texto, perguntado["nome"])
        and (
            ler_quantidade(texto, perguntado["nome"], resposta=True) != SEM_QUANTIDADE
            or bool(_COMPRA_DA_OFERTA.match(sem_acento_minusculo(texto)))
        )
    )


#: «mais 2» com um carrinho a espera: sao duas, ou as que ja la estao e mais duas?
_ACRESCENTA: Final = re.compile(r"\bmais\b")
#: O «nao,» que corrige («nao, 2 unidades») nao nega a quantidade que vem a seguir.
_NAO_QUE_CORRIGE: Final = re.compile(r"^\W*n[aã]o\s*[,.;:]\s*", re.IGNORECASE)


def quantidade_do_artigo_mostrado(
    deps: Dependencias, estado: Mapping[str, Any], texto: str
) -> tuple[dict[str, str], Leitura] | None:
    """O artigo mostrado e a quantidade que o texto lhe da, se **so** disser a quantidade (KAM-426).

    «quero comprar carregador» mostra o carrinho de uma unidade, e «2 unidades» um minuto
    depois corrige-o. Ate aqui ia a pesquisa, que nao encontrava «2 unidades», e o cliente
    confirmava a que la estava (medido em `staging` a 2026-12-23).

    **Uma palavra do nome do artigo ja o manda a pesquisa**: «quero 2 galaxy» sobre a «Capa
    Galaxy», ou «perfume 212» sobre o «Perfume 100», sao outro artigo. So com a jornada, que e
    quem guarda o que se mostrou por ultimo: sem ela, a quantidade ia para um carrinho que o
    cliente ja deixou para tras. **Um rascunho gasto ou de criacao incerta nao conta**: a
    encomenda ja nasceu, ou pode ter nascido.
    """
    artigo = _ultima_oferta_valida(deps, estado) if deps.jornada else None
    if artigo is None:
        return None
    dito = _NAO_QUE_CORRIGE.sub("", com_codigos(deps, texto))
    if not _so_fala_do_artigo(dito, ""):
        return None
    if "?" in dito and not UNIDADES_DE_VENDA.intersection(sem_acento_minusculo(dito).replace("?", " ").split()):
        return None  # «pode ser 400?» tanto pode ser o preco
    carrinho = estado.get("cart") or {}
    linhas = tuple(carrinho.get("linhas") or ())
    no_carrinho = (deps.varias_linhas or len(linhas) == 1) and any(
        linha.get("sku") == artigo["sku"] for linha in linhas
    )
    if no_carrinho and (carrinho.get("draft_gasto") or carrinho.get("criacao_incerta")):
        return None
    leitura = corrige_a_quantidade(dito) or ler_quantidade(dito, artigo["nome"])  # KAM-674: «são 3»
    if leitura == SEM_QUANTIDADE:
        return None
    if (
        no_carrinho
        and estado.get("stage") == "awaiting_confirm"
        and _ACRESCENTA.search(sem_acento_minusculo(dito))
    ):
        leitura = POR_PERGUNTAR
    return artigo, leitura


def _ultima_oferta_valida(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, str] | None:
    """A oferta do turno anterior, se ainda estiver no prazo (KAM-358).

    O prazo e o do carrinho (`ttl_do_carrinho_s`): uma oferta mais velha do que um
    carrinho ja nao e «essa» para o cliente.
    """
    ultima = estado.get("ultima_oferta")
    if not isinstance(ultima, Mapping) or not ultima.get("sku"):
        return None
    if ultima.get("preco_tipo") == "sob_consulta":
        # Um `sob_consulta` nao vai a carrinho (o `propose_cart` recusa-o): o
        # caminho dele e o orcamento (achado 7 da revisao).
        return None
    if deps.relogio() - float(ultima.get("em") or 0) > deps.ttl_do_carrinho_s:
        return None
    return _oferta_crua(ultima)


def opcoes_que_o_texto_escolhe(
    deps: Dependencias, estado: Mapping[str, Any], texto: str, aberta: Aberta | None
) -> tuple[Opcao, ...]:
    """As opcoes da ultima pergunta que a frase escolhe, por regras (KAM-458).

    Um numero solto so e uma posicao sem artigo a vista: «2» depois de um artigo mostrado, ou de
    um «quantas unidades?», sao duas unidades. A lista dos pontos de levantamento e a excepcao, como a das
    zonas: «2» e o segundo ponto, e um numero que ela nao tem continua a ser a quantidade (KAM-597).
    """
    if aberta is None:
        return ()
    if not estado.get("pedido_por_escolher"):
        # KAM-409: respondido o «qual deles pagou?», «o segundo» ja nao declara outro pagamento.
        aberta = Aberta(
            tuple(o for o in aberta.opcoes if not o.id.startswith(PREFIXO_DE_PAGO)), aberta.em_lista
        )
    ha_artigo = (
        _pergunta_da_quantidade(deps, estado) is not None
        or _ultima_oferta_valida(deps, estado) is not None
    )
    ponto = _um_dos_pontos(texto, aberta)
    return resolver(ponto or texto, aberta, numero_e_posicao=not ha_artigo or ponto is not None)


#: Um algarismo, so com cortesias a volta. «dois» e «duas» ficam de fora: tanto dizem unidades como o ponto.
_SO_O_NUMERO: Final = re.compile(
    r"^\W*(?:(?:sim|ok|okay|por favor|obrigad[oa])\W+)*0?(\d{1,2})(?:\W+(?:por favor|obrigad[oa]))*\W*$"
)


def _um_dos_pontos(texto: str, aberta: Aberta) -> str | None:
    """O numero, se a lista a vista e a dos pontos de levantamento e ela o tem."""
    pontos = sum(o.id.startswith("ponto:") for o in aberta.opcoes)
    dito = _SO_O_NUMERO.match(sem_acento_minusculo(texto))
    return dito[1] if dito is not None and 1 <= int(dito[1]) <= pontos else None


#: «sim», «ok», «2»: respondem ao que se perguntou, e nao dizem que se quer o artigo. «sim, quero» ja o diz.
_SO_RESPONDE: Final = re.compile(
    r"^\W*(?:(?:sim|ok|okay|pode ser|claro|certo|isso|entao|por favor|\d{1,4}"
    r"|uma?|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez)\b\W*)+$"
)


def oferta_largada(estado: Mapping[str, Any]) -> dict[str, Any]:
    """O delta de quem cancelou: o artigo fica lembrado, e so volta se o cliente falar dele (KAM-597)."""
    ultima = estado.get("ultima_oferta")
    if not isinstance(ultima, Mapping):
        return {}
    return {"ultima_oferta": {**{c: v for c, v in ultima.items() if c != "quantidade_por_dizer"}, "largada": True}}


def _largada(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    """Se o ultimo artigo foi largado e nao voltou ao carrinho. **A marca nao se apaga**: quem manda e o carrinho."""
    from .linhas import carrinho_vivo  # o `linhas.py` chega aqui pelo `carrinho.py`

    ultima = estado.get("ultima_oferta") or {}
    linhas = (carrinho_vivo(deps, estado) or {}).get("linhas") or ()
    return bool(ultima.get("largada")) and all(linha.get("sku") != ultima.get("sku") for linha in linhas)


def so_responde_ao_que_largou(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> bool:
    """Um «sim» ou um «2» depois de «cancelar»: punha no carrinho o artigo que o cliente acabou de recusar."""
    return _largada(deps, estado) and _SO_RESPONDE.match(sem_acento_minusculo(texto)) is not None


async def escolheu_por_escrito(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> bool:
    """Se a frase escolhe uma opcao do ecra: a guarda, que a ve sem a conversa, cede."""
    from .variantes import respondeu_ao_eixo

    if respondeu_ao_eixo(deps, estado, texto) is not None:
        return True
    from .leitura_da_sugestao import o_que_a_resposta_escolhe
    from .passos import respondeu_a_esvaziar

    aberta = await opcoes_abertas(deps, estado)
    if deps.tradutor and o_que_a_resposta_escolhe(deps, estado, aberta):
        return True
    if deps.estado_da_conversa and respondeu_a_esvaziar(aberta, texto) is not None:
        return True  # KAM-639: «afinal não»
    return escreveu_um_meio(deps, estado, aberta, texto) or bool(
        opcoes_que_o_texto_escolhe(deps, estado, texto, aberta)
    )
