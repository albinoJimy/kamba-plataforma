"""O que uma resposta escrita quer dizer com a sugestao a vista (KAM-413): recusa, uma opcao, ou outra coisa.

**Uma recusa fala da sugestao, e nunca do carrinho.** Fora daqui, «não quero» e «deixa estar» largam a compra
(KAM-393); a quem acabou de ler «se quiser juntar mais alguma coisa», ou de abrir um dos sugeridos, querem dizer
«nao junto». So um cancelar com todas as letras («cancela», «já não quero», «esvazia o carrinho») continua a
cancelar.

O que vem ao lado da recusa, na mesma mensagem ou no mesmo lote, segue o caminho de sempre: os nos leem as
mensagens sem as clausulas recusadas (`apoio._mensagens_deste_turno`). No estado ficam so os indices delas, e
nunca o texto do cliente.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Final

from ...escolhas import Aberta, Opcao, frase_limpa
from ...moradas_de_entrega import MARCA_DA_MORADA
from ...saida import PREFIXO_DE_SEGUIR, titulo_do_botao
from .apoio import Dependencias, _mensagens_deste_turno, clausulas
from .leitura import e_saudacao, intencao_por_regras, largou_o_carrinho, pediu_cancelamento, quer_cancelar
from .linhas import carrinho_vivo
from .quantidade import nucleo_do_nome, palavras_soltas

#: O que se diz a volta de uma recusa: «ok, não, obrigado».
_CORTESIA: Final = (
    r"(?:muito obrigad[oa]|obrigad[oa]|por favor|por agora|por enquanto|agora|hoje|para ja|mesmo|tudo bem|eu|e)"
)
_ESSES: Final = r"(?:isso|isto|esse|essa|esses|essas|este|esta|estes|estas|nenhum[a]?|(?:mais )?nada|mais)"
_O_PEDIDO: Final = r"(?: (?:com )?(?:o |a )?(?:meu |minha )?(?:pedido|compra|encomenda|carrinho|tudo))?"
#: Nao quer mais nada, **e quer o que tem**. Sobre uma `frase_limpa`.
_SEGUIR: Final = re.compile(
    rf"^(?:(?:ok|ola|esta bem|{_CORTESIA}) )*(?:"
    rf"nao(?: (?:quero|preciso|e preciso|e necessario|vale a pena|gostei|gosto|e))?(?: (?:de |juntar |levar )*{_ESSES})*"
    rf"(?: (?:(?:os|as|esses|essas|estes|estas) )?(?:dois|duas|tres|2|3|outros|outras))?"
    r"(?: (?:produtos?|artigos?|sugestoes|sugestao|coisas?))?"
    rf"|(?:mais )?nada(?: mais)?|nenhum[a]?|(?:e )?so (?:isso|isto)|e (?:isso|tudo|so)|{_ESSES} nao"
    r"|deixa(?: (?:estar|assim))?|fica assim|dispenso|obrigad[oa]"
    r"|(?:tira|esquece|ignora) (?:isso|isto|esses|essas|estes|estas)"
    rf"|(?:quero |vamos |pode |podemos |vou )?(?:continuar|continua|seguir|segue|avancar|avanca|confirm\w+|finaliz\w+|fechar?|conclui\w*|pagar){_O_PEDIDO}"
    rf")(?: (?:desses|dessas|destes|destas|deles|delas|{_CORTESIA}))*$"
)
#: Destas, as que dizem que nao: um «obrigado» ao lado de outro pedido nao recusa nada.
_NEGA: Final = re.compile(r"\b(?:nao|nenhuma?|nada|so|deixa|dispenso|tira|esquece|ignora)\b")
_SIM: Final = re.compile(
    rf"^(?:sim|ok|ya|quero|pode ser|esta bem|ta bom|ta bem|esse|essa|este|esta|gostei)(?: (?:quero|ver|esse|essa|este|esta|{_CORTESIA}))*$"
)
#: Varios de uma vez: abre-se um de cada vez, e pergunta-se por qual comecar. Lido como quantidade, mudava
#: a do artigo que ja la esta.
_VARIOS: Final = re.compile(
    rf"^(?:(?:sim|ok|quero|levo|junta|mete|poe|{_CORTESIA}) )*"
    r"(?:(?:(?:os|as|esses|essas|estes|estas) )?(?:todos|todas|ambos|ambas|esses|essas|estes|estas)"
    r"|(?:os|as|esses|essas|estes|estas) (?:dois|duas|tres|2|3)"
    r"|(?:\d{1,3}|um|uma|dois|duas|tres) (?:desses|dessas|destes|destas|deles|delas|de cada))"
    rf"(?: {_CORTESIA})*$"
)
#: «só a camisa», com o nome do que ja esta no carrinho.
_SO_O_QUE_TENHO: Final = re.compile(r"^(?:(?:quero|levo|e|fico com) )*(?:so|apenas|somente) (?:quero |levo |com )?(?=\w)")
_A_VOLTA: Final = frozenset("so apenas somente quero levo fico com e o a os as um uma mesmo por favor isso obrigado obrigada".split())


def seguir_no_ecra(deps: Dependencias, estado: Mapping[str, Any], aberta: Aberta | None) -> Opcao | None:
    """O «Não, obrigado» da lista que esta no ecra, ou `None` se a pergunta e outra ou ja nao ha carrinho."""
    vivo = carrinho_vivo(deps, estado)
    marca = (vivo or {}).get("sugestao") or {}
    if vivo is None or not marca.get("skus"):
        return None
    if aberta is not None:
        return next((o for o in aberta.opcoes if o.id.startswith(PREFIXO_DE_SEGUIR)), None)
    # Sem as opcoes, que se leem na base, vale a marca do turno anterior.
    if int(estado.get("turn_seq") or 0) - int(marca["turno"]) != 1:
        return None
    return _seguir_de(vivo)


def _seguir_de(vivo: Mapping[str, Any]) -> Opcao:
    identificador = f"{PREFIXO_DE_SEGUIR}{vivo['cart_id']}"
    return Opcao(identificador, titulo_do_botao(identificador))


def _sugerido_a_vista(deps: Dependencias, estado: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """O produto sugerido que o cliente abriu e ainda nao juntou."""
    vivo = carrinho_vivo(deps, estado)
    sugeridos = ((vivo or {}).get("sugestao") or {}).get("skus") or ()
    no_carrinho = {str(l["sku"]) for l in (vivo or {}).get("linhas") or ()}
    for mostrado in (estado.get("ultima_oferta"), estado.get("variante")):
        if isinstance(mostrado, Mapping) and mostrado.get("sku") in sugeridos and mostrado["sku"] not in no_carrinho:
            return mostrado
    return None


def ler_a_recusa(
    deps: Dependencias, estado: Mapping[str, Any], aberta: Aberta | None
) -> tuple[Opcao | None, tuple[tuple[int, int], ...]]:
    """`(seguir, recusas)`: o «Não, obrigado», se nada mais ha a tratar, ou as clausulas que so recusam."""
    if not deps.sugestoes or estado.get("input_kind") == "interactive":
        return None, ()
    na_lista = seguir_no_ecra(deps, estado, aberta)
    mostrado = None if na_lista else _sugerido_a_vista(deps, estado)
    if na_lista is None and mostrado is None:
        return None, ()
    from .variantes import respondeu_ao_eixo

    textos = _mensagens_deste_turno(estado)
    if any(quer_cancelar(t) or largou_o_carrinho(t) for t in textos):
        return None, ()
    lido = respondeu_ao_eixo(deps, estado, "\n".join(textos)) if mostrado else None
    if lido is not None and (lido.escolhas or lido.por_dizer):
        return None, ()  # KAM-389: «não quero azul» responde ao «Que cor quer?»
    vivo = carrinho_vivo(deps, estado) or {}
    do_carrinho = [nucleo_do_nome(str(o["nome"])) for o in vivo["ofertas"]]
    sugeridos = [nucleo_do_nome(o.rotulo) for o in (aberta.opcoes if na_lista and aberta else ()) if o != na_lista]
    if mostrado:
        sugeridos.append(nucleo_do_nome(str(mostrado.get("nome") or "")))
    recusas: list[tuple[int, int]] = []
    nega = resta = False
    for i, texto in enumerate(textos):
        for j, (de, ate) in enumerate(clausulas(texto)):
            dito = texto[de:ate]
            if _so_recusa(dito, do_carrinho, sugeridos):
                recusas.append((i, j))
                nega = nega or bool(_NEGA.search(frase_limpa(dito)))
            elif not (e_saudacao(dito) or dito.strip() == MARCA_DA_MORADA or _ACUSA.match(frase_limpa(dito))):
                resta = True
    if not recusas or (resta and not nega):
        return None, ()
    return (None, tuple(recusas)) if resta else (na_lista or _seguir_de(vivo), ())


_ACUSA: Final = re.compile(rf"^(?:(?:ok|esta bem|ta bom|ta bem|ya|{_CORTESIA})(?: |$))*$")


def _so_recusa(dito: str, do_carrinho: Sequence[frozenset[str]], sugeridos: Sequence[frozenset[str]]) -> bool:
    """Se a clausula so diz que nao se junta nada."""
    frase = frase_limpa(dito)
    if _SEGUIR.match(frase):
        return True
    palavras = {p for p in palavras_soltas(dito)}
    no_carrinho = max((len(n & palavras) for n in do_carrinho), default=0)
    na_sugestao = max((len(n & palavras) for n in sugeridos), default=0)
    if _SO_O_QUE_TENHO.match(frase):
        return no_carrinho > 0 and any(palavras <= n | _A_VOLTA for n in do_carrinho)
    if not pediu_cancelamento(dito) or intencao_por_regras(dito) == "humano":
        return False
    # «não quero a camisa», ou «não quero 2», e do carrinho: segue para quem o altera.
    return na_sugestao >= no_carrinho if no_carrinho or na_sugestao else not re.search(r"\d", frase)


def o_que_a_resposta_escolhe(
    deps: Dependencias, estado: Mapping[str, Any], aberta: Aberta | None
) -> tuple[Opcao, ...]:
    """A opcao que uma resposta escrita escolhe, ou as que ficam em duvida: o que o KAM-458 nao le no rotulo."""
    seguir = ler_a_recusa(deps, estado, aberta)[0]
    if seguir is not None:
        return (seguir,)
    na_lista = seguir_no_ecra(deps, estado, aberta) if deps.sugestoes and aberta is not None else None
    ditos = [frase_limpa(t) for t in _mensagens_deste_turno(estado)] if na_lista else []
    if aberta is None or not ditos:
        return ()
    if all(_VARIOS.match(d) for d in ditos):
        return aberta.opcoes
    if all(_SIM.match(d) for d in ditos):
        produtos = tuple(o for o in aberta.opcoes if o != na_lista)
        return produtos if len(produtos) == 1 else aberta.opcoes
    return ()


def com_a_saida(achadas: tuple[Opcao, ...], aberta: Aberta | None) -> tuple[Opcao, ...]:
    """As opcoes que casam com o que o cliente escreveu, com o «Não, obrigado» se estava no ecra."""
    seguir = next((o for o in (aberta.opcoes if aberta else ()) if o.id.startswith(PREFIXO_DE_SEGUIR)), None)
    return achadas if seguir is None or seguir in achadas else (*achadas, seguir)


__all__ = ["com_a_saida", "ler_a_recusa", "o_que_a_resposta_escolhe", "seguir_no_ecra"]
