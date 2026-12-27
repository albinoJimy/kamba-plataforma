"""A loja aceita ou recusa um pedido antes de o cliente o pagar (KAM-432), do lado do AGR.

    o COM         decide, reserva e cancela (`services/com/src/aprovacao/`)
    `ao_dono`     pede a resposta ao dono, com os botoes
    `verticais/dono/aprovacao.py`   leva a resposta dele ao COM
    este ficheiro   a porta, os ids e os textos dos dois lados

**Nao ha flag deste lado**: um pedido so espera pela loja se o COM lhe deu um prazo
(`aprovacaoAte`), e isso so acontece com a `COM_APROVACAO_DO_DONO`.

**Uma resposta diz sempre de que pedido e.** O botao leva o `order_id`, e um «aceito» escrito so vale
com o numero: um «sim» solto podia aceitar o pedido de outro cliente (a licao do KAM-525).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from .encomendas_abertas import TECTO_MS, _Ctx
from .saida import PREFIXO_DE_ACEITAR, PREFIXO_DE_RECUSAR, PREFIXO_DA_APROVACAO
from .tls.erros import NOT_FOUND
from .validador.render import datahora_display

ROTA_DAS_PENDENTES: Final = "/internal/pending-approvals"
ROTA_DA_RESPOSTA: Final = "/internal/decide-order"

ACEITAR: Final = "sim"
#: Abre a lista dos motivos, e nao recusa nada.
RECUSAR: Final = "nao"
#: Os `MOTIVOS_DA_RECUSA` do COM, com o que o dono le na lista. A entrega so se oferece quando ha uma.
MOTIVOS: Final[Mapping[str, str]] = {
    "sem_stock": "Já não há stock",
    "loja_fechada": "A loja está fechada",
    "entrega": "Não dá para entregar",
    "outro": "Outra razão",
}

ACEITE: Final = "aceite"
SEM_STOCK: Final = "sem_stock"
RECUSADA: Final = "recusada"
EXPIRADA: Final = "expirada"
CANCELADA: Final = "cancelada"
DESFECHOS: Final = (ACEITE, SEM_STOCK, RECUSADA, EXPIRADA, CANCELADA)

#: Quantos pedidos cabem numa lista com «Aceitar» e «Recusar»: a Meta leva dez linhas.
PEDIDOS_NA_LISTA: Final = 5

#: Os textos ao dono, *proposta*. O valor nunca se diz: decisao do fundador de 2026-12-25 (`ao_dono`).
TEXTOS_AO_DONO: Final[Mapping[str, str]] = {
    "pedido": "Novo pedido por aceitar: {numero}",
    "pedido_curto": "Pedido {numero}: responda até {ate}.",
    "ate": "Responda até {ate}. O cliente só recebe como pagar depois de a loja aceitar.",
    "como": (
        "Toque numa opção, ou escreva «aceitar» ou «recusar» com o número do pedido, assim: aceitar {numero}"
    ),
    "aceite": "Pedido {numero} aceite. O cliente vai receber agora como o pagar.",
    "ja_aceite": "O pedido {numero} já tinha sido aceite, e nada mudou.",
    "sem_stock": (
        "O pedido {numero} foi cancelado: já não há stock que chegue para ele. O cliente fica a saber. "
        "Reveja o stock no painel da loja."
    ),
    "recusada": "Pedido {numero} recusado. O cliente fica a saber.",
    "ja_recusada": "O pedido {numero} já tinha sido recusado, e nada mudou.",
    "expirada": (
        "O prazo para responder ao pedido {numero} já passou, e ele foi cancelado. O cliente foi avisado, "
        "e pode fazer outro."
    ),
    "cancelada": "O pedido {numero} já tinha sido cancelado, e nada mudou.",
    "porque": "Porque é que a loja recusa o pedido {numero}? O cliente lê a razão que escolher.",
    "qual": "A que pedido responde? Toque numa opção, ou escreva o número dele, assim: aceitar {numero}",
    "nao_encontrado": "Não encontrei esse pedido entre os que esperam pela resposta da loja. Veja-o no painel.",
    "indisponivel": (
        "Não consegui registar a sua resposta agora, e o pedido continua à espera. Tente outra vez daqui a "
        "pouco, ou responda no painel da loja."
    ),
}

#: Os textos ao cliente, *proposta*.
TEXTOS_AO_CLIENTE: Final[Mapping[str, str]] = {
    "registado": (
        "O seu pedido ficou registado. Falta a loja aceitá-lo, e só depois se paga: aviso aqui da resposta "
        "e digo-lhe como pagar. Se a loja não responder a tempo, o pedido é cancelado."
    ),
    "ate": "Resposta da loja até: {ate}",
    "a_espera": (
        "A loja ainda não respondeu ao seu pedido. Por agora não tem nada a pagar: aviso aqui da resposta "
        "e digo-lhe como pagar."
    ),
    "aceite": "A loja aceitou o seu pedido.",
}

#: O texto ao cliente de cada `motivo` do `order.cancelled` que nasce aqui, *proposta*. Quem recusa sem
#: dizer porque (`dono_recusa`) e quem nao responde (`ttl`) ficam com o texto geral, ja aprovado.
TEXTO_DO_MOTIVO: Final[Mapping[str, str]] = {
    "dono_recusa_sem_stock": (
        "A loja não aceitou o seu pedido, porque já não tem tudo o que pediu. Não tem nada a pagar. Se "
        "quiser, escreva o nome de outro produto."
    ),
    "aceite_sem_stock": (
        "A loja já não tem tudo o que pediu, e o seu pedido foi cancelado. Não tem nada a pagar. Se quiser, "
        "escreva o nome de outro produto."
    ),
    "dono_recusa_loja_fechada": (
        "A loja está fechada, e não aceitou o seu pedido. Não tem nada a pagar. Se ainda o quiser, peça-o "
        "outra vez quando a loja abrir."
    ),
    "dono_recusa_entrega": (
        "A loja não consegue fazer esta entrega, e não aceitou o seu pedido. Não tem nada a pagar. Pode "
        "também falar com um colega da loja."
    ),
}

#: O que a lista e a nota do colega dizem de um pedido assim.
ROTULO: Final = "À espera da loja"


@dataclass(frozen=True, slots=True)
class PorAprovar:
    order_id: str
    numero: str
    ate: str
    com_entrega: bool = False


@dataclass(frozen=True, slots=True)
class Resposta:
    numero: str
    desfecho: str
    #: `False` quando ja estava decidido: o mesmo botao outra vez, ou o painel antes.
    mudou: bool


class AprovacaoIndisponivel(RuntimeError):
    """O COM nao deu uma resposta utilizavel. Repetir o toque nao decide duas vezes."""


class AprovacoesPeloCom:
    """A porta pela API interna do COM. **Nao e uma tool**: nenhum modelo a ve. Sincrona."""

    __slots__ = ("_cliente",)

    def __init__(self, cliente: Any) -> None:
        self._cliente = cliente

    def _chamar(self, rota: str, tenant_id: str, turn_id: str, corpo: Mapping[str, Any]) -> Mapping[str, Any]:
        return self._cliente.chamar(rota, _Ctx(tenant_id, "dono", turn_id), corpo, TECTO_MS)

    def pendentes(self, *, tenant_id: str, contact_id: str, turn_id: str) -> tuple[PorAprovar, ...]:
        """Os que esperam pela loja, do que acaba primeiro para o ultimo. Levanta sem resposta."""
        try:
            lido = self._chamar(ROTA_DAS_PENDENTES, tenant_id, turn_id, {"contact_id": contact_id})
            return tuple(
                PorAprovar(str(p["orderId"]), str(p["numeroPublico"]), str(p["ate"]), p.get("entregaModo") == "entrega")
                for p in lido["itens"]
            )
        except Exception as erro:  # noqa: BLE001 — a flag desligada, a rede, um JSON partido
            raise AprovacaoIndisponivel("pendentes") from erro

    def decidir(
        self, *, tenant_id: str, contact_id: str, order_id: str, motivo: str | None, turn_id: str
    ) -> Resposta | None:
        """`motivo` a `None` aceita. `None` se o pedido nao existe, ou quem responde ja nao e o dono."""
        corpo: dict[str, Any] = {"order_id": order_id, "contact_id": contact_id, "aceite": motivo is None}
        if motivo is not None:
            corpo["motivo"] = motivo
        try:
            lido = self._chamar(ROTA_DA_RESPOSTA, tenant_id, turn_id, corpo)
        except Exception as erro:  # noqa: BLE001 — idem
            if getattr(erro, "codigo", None) == NOT_FOUND:
                return None
            raise AprovacaoIndisponivel("decidir") from erro
        numero, desfecho, mudou = (lido.get(c) for c in ("numeroPublico", "desfecho", "mudou"))
        if not isinstance(numero, str) or desfecho not in DESFECHOS or not isinstance(mudou, bool):
            raise AprovacaoIndisponivel("resposta_ilegivel")
        return Resposta(numero, desfecho, mudou)


def ler_ate(valor: Any) -> str | None:
    """O `aprovacaoAte` do COM, ja escrito para se ler. `None` se a encomenda nao espera pela loja."""
    if not isinstance(valor, str) or not valor:
        return None
    try:
        return datahora_display(valor)
    except ValueError:
        return None


# ------------------------------------------------------------ os ids e as opcoes

_UUID: Final = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_DO_BOTAO: Final = re.compile(rf"{PREFIXO_DA_APROVACAO}({ACEITAR}|{RECUSAR}|{'|'.join(MOTIVOS)}):({_UUID})")


def do_botao(identificador: str) -> tuple[str, str] | None:
    """`(resposta, order_id)` de um botao nosso, ou `None`."""
    achado = _DO_BOTAO.fullmatch(identificador)
    return None if achado is None else (achado.group(1), achado.group(2))


def opcoes(pedidos: Sequence[tuple[str, str]]) -> tuple[tuple[str, ...], tuple[dict[str, str], ...]]:
    """`(botoes, lista)` para responder a estes `(order_id, numero)`: um leva botoes, varios uma lista."""
    if len(pedidos) == 1:
        order_id = pedidos[0][0]
        return (f"{PREFIXO_DE_ACEITAR}{order_id}", f"{PREFIXO_DE_RECUSAR}{order_id}"), ()
    return (), tuple(
        {"id": f"{prefixo}{order_id}", "titulo": f"{verbo} {numero}"}
        for order_id, numero in pedidos[:PEDIDOS_NA_LISTA]
        for prefixo, verbo in ((PREFIXO_DE_ACEITAR, "Aceitar"), (PREFIXO_DE_RECUSAR, "Recusar"))
    )


def lista_dos_motivos(pedido: PorAprovar) -> tuple[dict[str, str], ...]:
    return tuple(
        {"id": f"{PREFIXO_DA_APROVACAO}{motivo}:{pedido.order_id}", "titulo": titulo}
        for motivo, titulo in MOTIVOS.items()
        if motivo != "entrega" or pedido.com_entrega
    )


# ----------------------------------------------------------- o que o dono escreve

_NUMERO: Final = r"(?P<numero>[0-9A-TV-Z]{8})"
#: Os numeros nao tem O, I nem L, porque se confundem: quem os escreve leu um 0 ou um 1.
_COMO_SE_LE: Final = str.maketrans("OIL", "011")
#: O numero sozinho, ou com um «sim» ou um «nao»: fala de um pedido, e nao diz com que verbo.
_SO_O_NUMERO: Final = re.compile(rf"(?:(?:SIM|NAO|OK|CERTO|CONFIRMO) )?(?:(?:O|AO) )?(?:PEDIDO )?{_NUMERO}")
_VERBO: Final = re.compile(r"\b(?:ACEIT|APROV|RECUS|REJEIT)")
_ESCRITA: Final = re.compile(
    rf"(?:(?P<sim>ACEIT\w*|APROV\w*)|(?P<nao>RECUS\w*|REJEIT\w*))(?: (?:O|A|ESTE|ESSE))?(?: (?:PEDIDO|ENCOMENDA))?(?: {_NUMERO})?"
)


@dataclass(frozen=True, slots=True)
class Escrita:
    aceita: bool
    numero: str | None


def _limpo(texto: str) -> str:
    """Sem acentos, pontuacao nem emojis. O «?» fica: uma pergunta nao decide nada."""
    sem_acentos = "".join(c for c in unicodedata.normalize("NFD", texto) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w\s?]", " ", sem_acentos).split()).upper()


def ler_escrita(texto: str) -> Escrita | None:
    """«aceitar K7PX2QA9», e so isso. Uma frase com mais alguma coisa nao responde por ninguem."""
    achada = _ESCRITA.fullmatch(_limpo(texto))
    if achada is None:
        return None
    numero = achada["numero"]
    return Escrita(achada["sim"] is not None, None if numero is None else numero.translate(_COMO_SE_LE))


def tem_o_verbo(texto: str) -> bool:
    return _VERBO.search(_limpo(texto)) is not None


def so_o_numero(texto: str) -> bool:
    return _SO_O_NUMERO.fullmatch(_limpo(texto)) is not None


def numeros_ditos(texto: str) -> frozenset[str]:
    """O que na frase tem a forma de um numero de pedido. So vale o que tambem esteja a espera."""
    return frozenset(p.translate(_COMO_SE_LE) for p in re.findall(r"\w+", _limpo(texto)) if re.fullmatch(_NUMERO, p))


def frase_da_resposta(resposta: Resposta | None) -> str:
    if resposta is None:
        return TEXTOS_AO_DONO["nao_encontrado"]
    repetida = {ACEITE: "ja_aceite", RECUSADA: "ja_recusada"}
    chave = resposta.desfecho if resposta.mudou else repetida.get(resposta.desfecho, resposta.desfecho)
    return TEXTOS_AO_DONO[chave].format(numero=resposta.numero)
