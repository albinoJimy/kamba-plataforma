"""A mudanca de uma encomenda que a loja propoe ao cliente, e o prazo que ela prolonga (KAM-411).

A loja corrige uma encomenda por pagar no painel, e a versao nova so vale quando o cliente a aceita.
O COM da-a no campo `correccao` da leitura da encomenda, enquanto espera por ele. Daqui saem a
pergunta (`order.exception` com `correccao_proposta`), o aviso do prazo (`prazo_prolongado`), a
resposta ao toque e o que a consulta da encomenda mostra.

**Aceitar faz outra encomenda**, com outro numero, e cancela a de antes: e o COM que o faz, numa
transaccao so. O preco mostra-se antes do toque, e o cliente aceita esse.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from ..escolhas import Opcao, diz_uma_posicao
from ..saida import PREFIXO_DA_CORRECCAO, PREFIXO_DE_RETOMAR, RESPOSTAS_DA_CORRECCAO, titulo_do_botao
from .erros import Fact
from .levantamento import factos_das_linhas
from .preparacao import COLEGA, TextoRecusado

#: As duas `excepcao` do `order.exception` que saem daqui.
CORRECCAO_PROPOSTA: Final = "correccao_proposta"
PRAZO_PROLONGADO: Final = "prazo_prolongado"
EXCEPCOES: Final = (CORRECCAO_PROPOSTA, PRAZO_PROLONGADO)

#: Os estados da encomenda em que ainda se muda, e aquele em que se paga.
POR_PAGAR: Final = ("criada", "aguarda_pagamento")
A_PAGAR: Final = "aguarda_pagamento"

ACEITAR: Final = "aceitar"

#: *Proposta* ao fundador (KAM-411).
TEXTOS_DA_CORRECCAO: Final = {
    "proposta": "A loja propõe uma mudança no seu pedido. Ficaria assim:",
    "pergunta": (
        "Se aceitar, o pedido passa a ter um número novo e envio-lhe como o pagar. Se não aceitar, "
        "fica como está. Se já pagou este pedido, não aceite, e escreva «já paguei». Aceita a mudança?"
    ),
    "aceite": (
        "Está feito. Este é o seu pedido novo, e envio-lhe noutra mensagem como o pagar. Não use os "
        "dados de pagamento do pedido anterior."
    ),
    "recusada": "O seu pedido fica como estava. Pode também falar com um colega da loja.",
    "sem_stock": (
        "Um dos artigos esgotou-se entretanto, e a mudança já não é possível. O seu pedido fica como "
        "estava. Prefere falar com um colega da loja?"
    ),
    "ja_nao_vale": (
        "Esta mudança já não está disponível. Pode perguntar pelo seu pedido aqui, ou falar com um "
        "colega da loja."
    ),
    "por_registar": (
        "Não consegui registar agora a sua resposta. Toque outra vez daqui a pouco. Pode também falar "
        "com um colega da loja."
    ),
    "prazo": "A loja deu-lhe mais tempo para pagar o seu pedido.",
}


@dataclass(frozen=True, slots=True)
class Correccao:
    """A versao nova, com as linhas ja escritas: os artigos, a entrega se muda, e o total."""

    correccao_id: str
    linhas: tuple[str, ...]


def _linha(linha: Any) -> str | None:
    if not isinstance(linha, Mapping):
        return None
    nome, qty = " ".join(str(linha.get("nome") or "").split()), linha.get("qty")
    if not nome or not isinstance(qty, int) or isinstance(qty, bool) or qty < 1:
        return None
    return f"{qty} x {nome}"


def _entrega(corpo: Mapping[str, Any]) -> str | None:
    """Como se recebe, so quando muda. `None` se devia dizer-se e nao se percebe onde."""
    entrega = corpo.get("entregaModo") == "entrega"
    onde = " ".join(str(corpo.get("zona" if entrega else "ponto") or "").split())
    if not onde:
        return None if entrega else "Levantar na loja"
    return f"Entrega ao domicílio: {onde}" if entrega else f"Levantar em: {onde}"


def ler_correccao(corpo: Any) -> Correccao | None:
    """O campo `correccao` da leitura. `None` sem ele, ou se nao se percebe inteiro.

    **Inteiro ou nada**: aceitar uma proposta a que falta um artigo ou o total era aceitar outra. A
    leitura da encomenda nao se parte por isso, porque ela serve tambem para cobrar.
    """
    from ..validador.normalizacao import kz_display

    if not isinstance(corpo, Mapping) or not isinstance(corpo.get("id"), str):
        return None
    total = corpo.get("totalMinor")
    if corpo.get("currency") != "AOA" or not (isinstance(total, str) and total.isascii() and total.isdigit()):
        return None
    linhas = [_linha(linha) for linha in corpo.get("linhas") or ()]
    if not linhas:
        return None
    if corpo.get("entregaMuda") is True:
        linhas.append(_entrega(corpo))
    if None in linhas:
        return None
    return Correccao(corpo["id"].lower(), (*(str(x) for x in linhas), f"Novo total: {kz_display(int(total))}"))


def opcoes_da_correccao(correccao: Correccao) -> tuple[Opcao, ...]:
    ids = [f"{PREFIXO_DA_CORRECCAO}{r}:{correccao.correccao_id}" for r in RESPOSTAS_DA_CORRECCAO]
    return tuple(Opcao(i, titulo_do_botao(i)) for i in (*ids, COLEGA))


def _conferido(texto: str, facts: Iterable[Fact]) -> str:
    """O texto, conferido pela camada 2. Levanta se um numero nao bate com o que o COM leu."""
    from ..validador.veredicto import validar

    if not validar(texto, tuple(facts)).ok:
        raise TextoRecusado("numero_sem_fact")
    return texto


@dataclass(frozen=True, slots=True)
class AvisoDaGestao:
    texto: str
    opcoes: tuple[Opcao, ...]


def aviso_da_gestao(encomenda: Any, excepcao: Any, correccao_id: Any, *, ainda_paga: bool) -> AvisoDaGestao | None:
    """A pergunta ou o aviso do prazo, ou `None` se a leitura ja nao o confirma.

    Uma proposta retirada, ou trocada por outra, cala-se: a outra traz o aviso dela. O prazo le-se
    agora: se a loja o prolongou duas vezes, os dois avisos dizem o ultimo.
    """
    numero, lido_em = encomenda.numero_publico, encomenda.lido_em
    if not numero:
        return None
    dizer, pedido = TEXTOS_DA_CORRECCAO, f"Pedido: {numero}"
    do_pedido = Fact(encomenda.order_id, "order_number", numero, lido_em)
    if excepcao == PRAZO_PROLONGADO:
        from ..validador.render import datahora_display

        cobranca = encomenda.cobranca
        if encomenda.estado != A_PAGAR or cobranca is None or not ainda_paga:
            return None
        partes = (dizer["prazo"], pedido, f"Pode pagar até: {datahora_display(cobranca.valida_ate)}")
        prazo = Fact(encomenda.order_id, "datetime", cobranca.valida_ate, lido_em)
        ids = (f"{PREFIXO_DE_RETOMAR}{numero}", COLEGA)
        return AvisoDaGestao(
            _conferido("\n".join(partes), (do_pedido, prazo)), tuple(Opcao(i, titulo_do_botao(i)) for i in ids)
        )
    correccao: Correccao | None = encomenda.correccao
    if (
        correccao is None
        or encomenda.estado not in POR_PAGAR
        or correccao.correccao_id != str(correccao_id).lower()
    ):
        return None
    contador = iter(range(len(correccao.linhas)))
    facts = (do_pedido, *factos_das_linhas(correccao.linhas, lambda: f"linha-{next(contador)}", lido_em))
    texto = "\n".join((dizer["proposta"], *correccao.linhas, pedido, "", dizer["pergunta"]))
    return AvisoDaGestao(_conferido(texto, facts), opcoes_da_correccao(correccao))


@dataclass(frozen=True, slots=True)
class RespostaDaCorreccao:
    """O que o COM respondeu ao toque. `motivo` a `None`: ficou feito."""

    numero_publico: str
    motivo: str | None
    aceite: bool = False


def ler_resposta_da_correccao(corpo: Mapping[str, Any]) -> RespostaDaCorreccao | None:
    """`None` numa resposta que nao diz o que aconteceu: nunca se diz «esta feito» sem o numero."""
    numero, feito, motivo = corpo.get("numeroPublico"), corpo.get("feito") is True, corpo.get("motivo")
    if not isinstance(numero, str) or not numero:
        return None
    if feito:
        aceite = corpo.get("aceite")
        return RespostaDaCorreccao(numero, None, aceite) if isinstance(aceite, bool) else None
    return RespostaDaCorreccao(numero, motivo) if isinstance(motivo, str) else None


def texto_da_resposta(resposta: RespostaDaCorreccao, lido_em: str) -> str:
    if resposta.motivo is None:
        frase = TEXTOS_DA_CORRECCAO["aceite" if resposta.aceite else "recusada"]
    else:
        # A de outra pessoa responde como uma que ja nao se oferece.
        frase = TEXTOS_DA_CORRECCAO["sem_stock" if resposta.motivo == "sem_stock" else "ja_nao_vale"]
    pedido = f"Pedido: {resposta.numero_publico}"
    # Uma pergunta fica no fim, para o «sim» ser a resposta a ela.
    texto = f"{pedido}\n{frase}" if frase.endswith("?") else f"{frase}\n{pedido}"
    return _conferido(texto, (Fact("pedido", "order_number", resposta.numero_publico, lido_em),))


def correccao_do_toque(valor: str) -> tuple[bool, str]:
    """`(aceite, correccao_id)` do que vem a seguir ao prefixo. A forma ja foi validada."""
    resposta, _, correccao_id = valor.partition(":")
    return resposta == ACEITAR, correccao_id


#: Por escrito, **so** a resposta a pergunta, e o que se poe a volta dela. Os titulos dos botoes contam.
_DIZ_QUE_SIM_OU_NAO: Final = re.compile(
    r"(?:(?:ola|ok|entao|eu|sim|nao|ja|a|o|pode ser|por mim) )*"
    r"(?:sim|nao|ok|ya|claro|certo|esta bem|ta bem|ta bom|aceito|aceitar|aceite|pode ser|concordo|"
    r"recuso|recusar|rejeito|manter|deixa estar|deixe estar|nao (?:aceito|quero|concordo)|"
    r"(?:quero |prefiro )?(?:manter|deixar?|fica|fique|deixe)(?: tudo| o pedido)? como esta(?:va)?)"
    r"(?: (?:sim|(?:com )?(?:a |esta |essa )?(?:mudanca|alteracao|proposta)|mesmo|por favor|pf|se faz favor|obrigad[oa]))*"
)


def respondeu_a_correccao(ids: Iterable[str], frase: str) -> bool:
    """Se respondeu por escrito a mudanca. Mostra-se outra vez: so o toque escolhe."""
    return any(i.startswith(PREFIXO_DA_CORRECCAO) for i in ids) and (
        diz_uma_posicao(frase) or _DIZ_QUE_SIM_OU_NAO.fullmatch(frase) is not None
    )


__all__ = [
    "CORRECCAO_PROPOSTA",
    "Correccao",
    "EXCEPCOES",
    "PRAZO_PROLONGADO",
    "RespostaDaCorreccao",
    "TEXTOS_DA_CORRECCAO",
    "aviso_da_gestao",
    "correccao_do_toque",
    "ler_correccao",
    "ler_resposta_da_correccao",
    "opcoes_da_correccao",
    "respondeu_a_correccao",
    "texto_da_resposta",
]
