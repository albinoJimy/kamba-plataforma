"""A preparacao da encomenda, dita ao cliente (KAM-406).

O COM diz em que ponto esta a preparacao, a parte do pagamento, na leitura da encomenda. Daqui
saem o aviso de cada passo (`order.preparation_changed`), a pergunta do artigo em falta
(`order.exception` com `artigo_em_falta`) e as linhas que a consulta da encomenda mostra.

As linhas com algarismos (a morada, o horario, «2 x Pilhas AA») sao *facts* `store_line`: a
camada 2 so aceita a que for igual ao que o COM leu.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Final

from ..escolhas import Opcao, diz_uma_posicao
from ..saida import PREFIXO_DA_FALTA, TITULO_DA_SAIDA, titulo_do_botao
from .erros import Fact
from .levantamento import factos_das_linhas, linhas_do_ponto

#: Os dois tipos cujo texto sai daqui.
TIPO_DA_PREPARACAO: Final = "order.preparation_changed"
TIPO_DA_FALTA: Final = "order.exception"
TIPOS: Final = (TIPO_DA_PREPARACAO, TIPO_DA_FALTA)

EM_PREPARACAO: Final = "em_preparacao"
EM_CONFERENCIA: Final = "em_conferencia"
PRONTA: Final = "pronta"
ESTADOS: Final = (EM_PREPARACAO, EM_CONFERENCIA, PRONTA)
#: Os estados da encomenda em que a preparacao ainda interessa ao cliente. A caminho, entregue ou
#: cancelada, a frase da encomenda diz tudo.
ESTADOS_QUE_PREPARAM: Final = ("aguarda_pagamento", "pendente_confirmacao", "paga")
_POR_PAGAR: Final = ("aguarda_pagamento", "pendente_confirmacao")

#: O motivo da passagem a um colega, e o botao dele.
MOTIVO_DA_FALTA: Final = "artigo_em_falta"
COLEGA: Final = "falar_com_humano"

#: Aprovados pelo fundador a 2026-12-25 (KAM-480).
TEXTOS_DA_PREPARACAO: Final = {
    "a_ser_preparado": (
        "O seu pedido está a ser preparado. Pode perguntar por ele aqui quando quiser."
    ),
    "em_preparacao": "O seu pedido está a ser preparado.",
    "pronto": "O seu pedido está pronto. Pode também falar com um colega da loja.",
    "pronto_para_levantar": "O seu pedido está pronto para levantar.",
    "pronto_sem_ponto": (
        "O seu pedido está pronto para levantar. Para saber onde e quando, fale com um colega da loja."
    ),
    "pronto_para_entrega": "O seu pedido está pronto. A loja trata agora da entrega.",
    "paga_ao_levantar": "O pagamento faz-se em numerário, quando o for levantar.",
    "paga_ao_receber": "O pagamento faz-se em numerário, quando o receber.",
    "falta": "Ao preparar o seu pedido, a loja viu que falta isto:",
    "falta_escolher": "Como prefere fazer?",
    "falta_colega": "Vou passar a conversa a um colega da loja, que resolve isto consigo aqui.",
    "falta_em_curso": "A loja ainda está a resolver isto. Pode também falar com um colega da loja.",
    "segue_sem_ele": (
        "Fica combinado: o seu pedido segue sem o que falta. A diferença trata-se com a loja. Pode "
        "também falar com um colega da loja."
    ),
    "reembolso_pedido": (
        "O seu pedido de reembolso ficou registado, e é a loja que decide. Pode também falar com "
        "um colega da loja."
    ),
    "ja_resolvida": (
        "Isto já ficou resolvido antes. Se alguma coisa não estiver certa, fale com um colega da loja."
    ),
    "saida_indisponivel": "Essa opção já não está disponível. Prefere falar com um colega da loja?",
    "por_registar": (
        "Não consegui registar agora a sua escolha. Toque outra vez daqui a pouco. Pode também "
        "falar com um colega da loja."
    ),
}


@dataclass(frozen=True, slots=True)
class Falta:
    """O artigo em falta que prende a encomenda: as linhas ja escritas, e o que o cliente pode escolher."""

    falta_id: str
    linhas: tuple[str, ...]
    saidas: tuple[str, ...]
    #: O cliente ja pediu o reembolso, e a loja ainda nao decidiu.
    pede_reembolso: bool = False


@dataclass(frozen=True, slots=True)
class LeituraDaPreparacao:
    estado: str
    entrega_modo: str
    #: Os dados do ponto, como o COM os da (`levantamento.py`). `None` numa entrega.
    ponto: Mapping[str, Any] | None = None
    falta: Falta | None = None


@dataclass(frozen=True, slots=True)
class Passagem:
    """O que passa a conversa a um colega. A `mensagem` envia-a o HND, depois de a aceitar."""

    contact_id: str
    conversation_id: str
    motivo: str
    resumo: str
    mensagem: str


def _linha(linha: Any) -> str | None:
    if not isinstance(linha, Mapping):
        return None
    nome = " ".join(str(linha.get("nome") or linha.get("sku") or "").split())
    qty = linha.get("qty")
    if not nome or not isinstance(qty, int) or isinstance(qty, bool) or qty < 1:
        return None
    return f"{qty} x {nome}"


def ler_preparacao(corpo: Any) -> LeituraDaPreparacao | None:
    """O campo `preparacao` da leitura. `None` sem ele, ou num estado que nao se conhece.

    Um campo que nao se percebe nao parte a leitura: ela serve tambem para cobrar.
    """
    if not isinstance(corpo, Mapping) or corpo.get("estado") not in ESTADOS:
        return None
    ponto, falta = corpo.get("ponto"), corpo.get("falta")
    lida = None
    if isinstance(falta, Mapping) and isinstance(falta.get("id"), str):
        linhas = tuple(_linha(linha) for linha in falta.get("linhas") or ())
        if linhas and None not in linhas:
            saidas = tuple(s for s in falta.get("saidas") or () if s in TITULO_DA_SAIDA)
            lida = Falta(falta["id"], linhas, saidas, falta.get("pedeReembolso") is True)
    return LeituraDaPreparacao(
        estado=corpo["estado"],
        entrega_modo=str(corpo.get("entregaModo") or ""),
        ponto=ponto if isinstance(ponto, Mapping) and ponto.get("nome") else None,
        falta=lida,
    )


def ainda_prepara(estado_da_encomenda: str) -> bool:
    return estado_da_encomenda in ESTADOS_QUE_PREPARAM


def frase_da_preparacao(preparacao: str, entrega_modo: str, *, com_ponto: bool) -> str:
    """A frase do passo em que esta. A conferencia e da loja: para o cliente, ainda se prepara."""
    if preparacao != PRONTA:
        return TEXTOS_DA_PREPARACAO["em_preparacao"]
    if entrega_modo != "levantamento":
        return TEXTOS_DA_PREPARACAO["pronto_para_entrega"]
    return TEXTOS_DA_PREPARACAO["pronto_para_levantar" if com_ponto else "pronto_sem_ponto"]


def linhas_do_levantamento(lida: LeituraDaPreparacao) -> tuple[str, ...]:
    """O ponto, a morada, o horario com os dias marcados (KAM-474) e o contacto.

    Pronta, a previsao ja nao se diz.
    """
    if lida.ponto is None or lida.estado != PRONTA or lida.entrega_modo != "levantamento":
        return ()
    ponto = {**lida.ponto, "prontoDesde": None}
    # Um horario ou uma morada com quebra de linha nao se escreve numa linha so.
    linhas = linhas_do_ponto(ponto, datetime.now(timezone.utc), com_contacto=True)
    return tuple(" ".join(linha.split()) for linha in linhas)


def nota_do_numerario(estado_da_encomenda: str, meio: str | None) -> str | None:
    """Pronta e ainda por pagar: o cliente paga em mao, e tem de o saber antes de ir."""
    if estado_da_encomenda not in _POR_PAGAR:
        return None
    return {
        "numerario_loja": TEXTOS_DA_PREPARACAO["paga_ao_levantar"],
        "numerario_entrega": TEXTOS_DA_PREPARACAO["paga_ao_receber"],
    }.get(meio or "")


def opcoes_da_falta(falta: Falta) -> tuple[Opcao, ...]:
    """As saidas que a loja activou, mais o colega."""
    ids = [f"{PREFIXO_DA_FALTA}{saida}:{falta.falta_id}" for saida in falta.saidas]
    return tuple(Opcao(i, titulo_do_botao(i)) for i in (*ids, COLEGA))


def _com_facts(encomenda: Any, partes: tuple[str, ...], da_loja: tuple[str, ...]) -> str:
    """O texto, conferido pela camada 2 contra o pedido e as linhas lidas. Levanta se nao bater."""
    from ..validador.veredicto import validar

    contador = iter(range(len(da_loja)))
    facts = (
        Fact(encomenda.order_id, "order_number", encomenda.numero_publico, encomenda.lido_em),
        *factos_das_linhas(da_loja, lambda: f"linha-{next(contador)}", encomenda.lido_em),
    )
    texto = "\n".join(partes)
    if not validar(texto, facts).ok:
        raise TextoRecusado("numero_sem_fact")
    return texto


class TextoRecusado(RuntimeError):
    """Um numero do texto nao bate com o que o COM leu: nao sai, e a entrega segue a escada."""


def texto_do_passo(encomenda: Any, preparacao: str) -> str | None:
    """O aviso de um passo, ou `None` se ja nao vale.

    **Le-se outra vez e compara-se**: entre o evento e agora a loja pode ter dado outro passo, que
    tem o aviso dele, ou a encomenda pode ter sido cancelada. A conferencia nao tem aviso: para o
    cliente ainda se prepara, e o «esta a ser preparado» continua a valer.
    """
    lida: LeituraDaPreparacao | None = encomenda.preparacao
    if (
        lida is None
        or encomenda.saida is not None  # KAM-408: ja saiu, e o aviso da entrega diz o resto
        or (EM_PREPARACAO if lida.estado == EM_CONFERENCIA else lida.estado) != preparacao
        or not ainda_prepara(encomenda.estado)
        or not encomenda.numero_publico
    ):
        return None
    pedido = f"Pedido: {encomenda.numero_publico}"
    if preparacao != PRONTA:
        return _com_facts(encomenda, (TEXTOS_DA_PREPARACAO["a_ser_preparado"], pedido), ())
    ponto = linhas_do_levantamento(lida)
    frase = frase_da_preparacao(preparacao, lida.entrega_modo, com_ponto=bool(ponto))
    nota = nota_do_numerario(encomenda.estado, encomenda.meio_pagamento)
    partes = (frase, pedido, *ponto, *(() if nota is None else (nota,)))
    return _com_facts(encomenda, partes, ponto)


def texto_da_falta(encomenda: Any, falta: Falta) -> str:
    fim = TEXTOS_DA_PREPARACAO["falta_escolher" if falta.saidas else "falta_colega"]
    partes = (TEXTOS_DA_PREPARACAO["falta"], *falta.linhas, f"Pedido: {encomenda.numero_publico}", "", fim)
    return _com_facts(encomenda, partes, falta.linhas)


#: O cliente escreveu a saida em vez de tocar: **so** a saida, e o que se poe a volta dela.
_DIZ_UMA_SAIDA: Final = re.compile(
    r"(?:(?:ola|ok|sim|entao|afinal|eu|quero|queria|prefiro|escolho|vou|pode|podem|pode ser|"
    r"a loja|o|a|os|as|me|so|la) )*"
    r"(?:(?:seguir|segue|siga|sigam|mandar?|mandem|levo|levar|fico) )?(?:(?:tudo|o resto) )?"
    r"(?:sem (?:ele|ela|eles|elas|isso|esse|essa)|"
    r"(?:pedir |receber |devolvam |devolver )?(?:(?:o|um|meu|o meu) )*"
    r"(?:reembolso|devolucao|dinheiro(?: de volta)?))"
    r"(?: (?:mesmo|por favor|pf|se faz favor|obrigad[oa]))*"
)


def escreveu_uma_saida(ids: Iterable[str], frase: str) -> bool:
    """Se respondeu por escrito ao artigo em falta. Mostra-se outra vez: so o toque escolhe.

    A `frase` ja vem limpa (`frase_limpa`). Uma frase com mais alguma coisa e outro assunto.
    """
    return (
        any(i.startswith(PREFIXO_DA_FALTA) for i in ids)
        and (diz_uma_posicao(frase) or _DIZ_UMA_SAIDA.fullmatch(frase) is not None)
    )


def texto_da_escolha(frase: str, falta_id: str, numero_publico: str | None) -> str:
    """A resposta a um toque, com o pedido de que fala: o cliente pode ter mais do que um."""
    if not numero_publico:
        return frase
    from ..validador.veredicto import validar

    # Uma pergunta fica no fim, para o «sim» ser a resposta a ela.
    pedido = f"Pedido: {numero_publico}"
    texto = f"{pedido}\n{frase}" if frase.endswith("?") else f"{frase}\n{pedido}"
    return texto if validar(texto, (Fact(falta_id, "order_number", numero_publico, ""),)).ok else frase


def saida_do_toque(valor: str) -> tuple[str, str]:
    """`(saida, falta_id)` do que vem a seguir ao prefixo. A forma ja foi validada."""
    saida, _, falta_id = valor.partition(":")
    return saida, falta_id


__all__ = [
    "Falta",
    "LeituraDaPreparacao",
    "Passagem",
    "TEXTOS_DA_PREPARACAO",
    "TIPOS",
    "TextoRecusado",
    "ainda_prepara",
    "escreveu_uma_saida",
    "frase_da_preparacao",
    "ler_preparacao",
    "linhas_do_levantamento",
    "nota_do_numerario",
    "opcoes_da_falta",
    "saida_do_toque",
    "texto_da_escolha",
    "texto_da_falta",
    "texto_do_passo",
]
