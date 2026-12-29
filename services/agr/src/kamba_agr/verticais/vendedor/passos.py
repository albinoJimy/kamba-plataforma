"""O que uma mensagem pode fazer a conversa, conforme quem a leu e o ponto em que ela esta (KAM-587).

    o modelo le a frase, com o ponto da conversa a frente -> uma palavra de uma lista fechada
    esta tabela diz se essa leitura pode ter efeito       -> senao, pergunta-se e nada muda

**O modelo interpreta e nunca decide.** Uma leitura dele mostra, ou poe um artigo num carrinho que ainda nao
existe, que o cliente ve e confirma. Largar, passar a uma pessoa, declarar um pagamento e registar um pedido
pedem as palavras do cliente ou um toque dele.

Uma regra tambem se engana: «não quero esta cor» casa com o «não quero» de quem larga tudo. Essas dizem-se
`VAGA`, e com um carrinho a frente perguntam.

## O que esta tabela nao substitui

O `confirm_gate` continua a recusar um botao de outro carrinho, e o COM uma transicao que o pedido nao tem.
Aqui decide-se antes, pelo que a frase quer dizer; la, pelo que esta na base.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from ...escolhas import Aberta, Opcao
from ...saida import PREFIXO_DE_ABRIR, PREFIXO_DO_MEIO, TITULO_DE_LARGAR, titulo_do_botao
from ...tls.contexto import PREFIXO_DE_CONFIRMACAO
from .apoio import Dependencias
from .leitura import _LARGA, _sem_a_negacao, largou_o_carrinho, quer_cancelar, sem_acento_minusculo
from .linhas import carrinho_vivo
from .pedido_visto import pedido_em_conversa
from .textos import BOTAO_CANCELAR, BOTAO_HUMANO

# ---------------------------------------------------------------- o ponto da conversa
# Le-se do carrinho e do `stage`, e nao do passo guardado do KAM-416: uma pesquisa muda esse passo com o carrinho
# ainda aberto. Os nomes sao provisorios, ate o ponto da compra se calcular pelo que falta no carrinho.

SEM_CARRINHO, POR_CONFIRMAR, POR_PAGAR = FASES = ("sem_carrinho", "por_confirmar", "por_pagar")

# ---------------------------------------------------------------- quem leu a mensagem

TOQUE, CLARA, VAGA, MODELO = FONTES = ("toque", "clara", "vaga", "modelo")

# ---------------------------------------------------------------- o que ela faz

MOSTRAR, JUNTAR, LARGAR, PASSAR, DECLARAR, REGISTAR = EFEITOS = (
    "mostrar",
    "juntar",
    "largar",
    "passar",
    "declarar",
    "registar",
)

_TODAS: Final = frozenset(FASES)
_NENHUMA: Final[frozenset[str]] = frozenset()

#: `PERMITIDOS[efeito][fonte]`: em que pontos da conversa. **Fechada**: um ensaio exige as quatro fontes em cada
#: efeito, e o que nao esta e recusado.
PERMITIDOS: Final[Mapping[str, Mapping[str, frozenset[str]]]] = {
    MOSTRAR: {TOQUE: _TODAS, CLARA: _TODAS, VAGA: _TODAS, MODELO: _TODAS},
    # Com um pedido por confirmar a frente, juntar muda o que se vai pagar.
    JUNTAR: {TOQUE: _TODAS, CLARA: _TODAS, VAGA: _TODAS, MODELO: frozenset((SEM_CARRINHO, POR_PAGAR))},
    # Sem carrinho nao ha o que perder, e a resposta e a de sempre.
    LARGAR: {TOQUE: _TODAS, CLARA: _TODAS, VAGA: frozenset((SEM_CARRINHO, POR_PAGAR)), MODELO: _NENHUMA},
    # Fora do assistente, os avisos do pedido ficam guardados (KAM-475).
    PASSAR: {TOQUE: _TODAS, CLARA: _TODAS, VAGA: _NENHUMA, MODELO: _NENHUMA},
    DECLARAR: {TOQUE: _TODAS, CLARA: _TODAS, VAGA: _NENHUMA, MODELO: _NENHUMA},
    REGISTAR: {TOQUE: _TODAS, CLARA: _NENHUMA, VAGA: _NENHUMA, MODELO: _NENHUMA},
}


def permitido(efeito: str, fonte: str, fase: str) -> bool:
    return fase in PERMITIDOS[efeito][fonte]


def fase_de(deps: Dependencias, estado: Mapping[str, Any]) -> str:
    """Pelo carrinho e nao so pelo `stage`: um carrinho que venceu ja nao esta por confirmar."""
    if estado.get("stage") == "awaiting_confirm" and carrinho_vivo(deps, estado) is not None:
        return POR_CONFIRMAR
    return POR_PAGAR if estado.get("stage") == "awaiting_payment" else SEM_CARRINHO


def larga_sem_o_dizer(texto: str) -> bool:
    """Se so o «não quero» ou o «deixa estar» faziam disto um cancelamento."""
    return (
        not quer_cancelar(texto) and not largou_o_carrinho(texto) and bool(_LARGA.search(_sem_a_negacao(texto)))
    )


# ---------------------------------------------------------------- as perguntas, quando nao se pode


def quer_esvaziar(deps: Dependencias, estado: Mapping[str, Any]) -> tuple[Opcao, ...]:
    """As duas saidas de «Quer esvaziar o carrinho?». O carrinho fica como esta ate ao toque."""
    vivo = carrinho_vivo(deps, estado) or {}
    return (
        Opcao(BOTAO_CANCELAR, TITULO_DE_LARGAR),  # «Cancelar» ao lado desta pergunta lia-se dos dois lados
        _opcao(f"{PREFIXO_DE_ABRIR}{vivo['cart_id']}"),
        _opcao(BOTAO_HUMANO),
    )


#: So a mensagem inteira: «sim, mas quero outra cor» e outra conversa.
_SIM: Final = re.compile(
    r"^\W*(?:(?:sim|quero|podes?(?: ser)?|claro|ok|esvazia\w*(?: o)?(?: carrinho)?|por favor)\W*)+$"
)
_NAO: Final = re.compile(r"^\W*(?:nao|nao quero|deixa(?:r)? estar|fica(?: assim)?|(?:ver )?(?:o )?carrinho)\W*$")


def respondeu_a_esvaziar(aberta: Aberta | None, texto: str) -> str | None:
    """O id que um «sim» ou um «não» escolhe, com a pergunta de esvaziar a vista."""
    if aberta is None or len(aberta.opcoes) != 3 or aberta.opcoes[0].id != BOTAO_CANCELAR:
        return None
    ver = aberta.opcoes[1].id
    if not ver.startswith(PREFIXO_DE_ABRIR):
        return None
    dito = sem_acento_minusculo(texto)
    if _NAO.match(dito):
        return ver
    return BOTAO_CANCELAR if _SIM.match(dito) else None


def um_colega(deps: Dependencias, estado: Mapping[str, Any]) -> tuple[Opcao, ...]:
    """As opcoes de «Prefere falar com um colega da loja?», quando foi o modelo que o leu."""
    return (_opcao(BOTAO_HUMANO), *(o for o in o_que_quer(deps, estado, None) if o.id != BOTAO_HUMANO))


#: Opcoes de um carrinho: sem ele, o toque so ouvia que ja nao vale.
_DO_CARRINHO: Final = (
    PREFIXO_DE_CONFIRMACAO, PREFIXO_DO_MEIO, "cart:", "modo:", "zona:", "bairro:", "ponto:", BOTAO_CANCELAR,
)  # fmt: skip


def serve_outra_vez(aberta: Aberta | None, ha_carrinho: bool) -> bool:
    """Se as opcoes que o cliente tem no ecra ainda se podem mostrar."""
    if aberta is None or not aberta.opcoes:
        return False
    return ha_carrinho or not any(o.id.startswith(_DO_CARRINHO) for o in aberta.opcoes)


def o_que_quer(deps: Dependencias, estado: Mapping[str, Any], aberta: Aberta | None) -> tuple[Opcao, ...]:
    """O que se oferece a quem nao se percebeu: as opcoes que ja tem no ecra, ou por onde comecar."""
    vivo = carrinho_vivo(deps, estado)
    if serve_outra_vez(aberta, vivo is not None):
        return aberta.opcoes  # type: ignore[union-attr]
    if vivo is not None:
        return (_opcao(f"{PREFIXO_DE_ABRIR}{vivo['cart_id']}"), _opcao("menu:procurar"), _opcao(BOTAO_HUMANO))
    return tuple(_opcao(i) for i in ("menu:procurar", "menu:pedido", BOTAO_HUMANO))


def _opcao(identificador: str) -> Opcao:
    return Opcao(identificador, titulo_do_botao(identificador))


# ---------------------------------------------------------------- o que o modelo ve


#: O que cada ponto da conversa quer dizer, escrito para o modelo. **Sem nomes, valores nem numeros.**
_DA_FASE: Final = {
    SEM_CARRINHO: "o cliente nao tem carrinho aberto",
    POR_CONFIRMAR: "o cliente tem um carrinho aberto, e o pedido ainda nao esta confirmado",
    POR_PAGAR: "o cliente ja fez um pedido e falta paga-lo",
}


#: A ultima pergunta, dita ao modelo. As que nao estao aqui nao lhe dizem nada, e calam-se.
_DA_PERGUNTA: Final = {
    "resultados": "que artigo quer, de uma lista",
    "artigo": "o que quer fazer com um artigo",
    "quantidades": "quantas unidades quer",
    "variante": "que cor ou tamanho quer",
    "sugestao": "se quer juntar mais algum artigo",
    "categorias": "que tipo de artigo procura",
    "carrinho_mudar": "o que quer mudar no carrinho",
    "tirar_ou_manter": "se quer tirar um artigo do carrinho ou mante-lo",
    "modalidade": "se quer levantar o pedido na loja ou recebe-lo em casa",
    "zona": "em que zona quer receber o pedido",
    "bairro": "em que bairro quer receber o pedido",
    "ponto": "em que ponto quer levantar o pedido",
    "meio": "como quer pagar",
    "mudar_de_meio": "como quer pagar",
    "confirmar": "se confirma o pedido",
    "pedidos": "que pedido quer ver",
    "pedido_accoes": "se quer pagar o pedido",
    "pedido_pago": "que pedido pagou",
    "pagamento_por_concluir": "se quer tentar outra vez o pagamento",
    "qual_cancelar": "que pedido quer cancelar",
    "cancelar_a_encomenda": "se quer mesmo cancelar um pedido",
    "refazer_pedido": "se quer refazer um pedido que expirou",
}


def situacao(deps: Dependencias, estado: Mapping[str, Any], pergunta: str | None) -> str:
    """O ponto da conversa em frases fixas. `pergunta` e o nome da ultima (`perguntas.py`), e nao o texto dela."""
    linhas = [_DA_FASE[fase_de(deps, estado)]]
    if (dita := _DA_PERGUNTA.get(pergunta or "")) is not None:
        linhas.append(f"a loja acabou de lhe perguntar {dita}")
    if pedido_em_conversa(deps, estado) is not None:
        linhas.append("estao a falar de um pedido que ele ja fez")
    if _artigo_em_conversa(deps, estado):
        linhas.append("a loja acabou de lhe mostrar um artigo")
    return "\n".join(linhas)


def _artigo_em_conversa(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    ultima = estado.get("ultima_oferta") or {}
    return bool(ultima.get("sku")) and deps.relogio() - float(ultima.get("em") or 0) <= deps.ttl_do_carrinho_s


__all__ = [
    "CLARA",
    "DECLARAR",
    "EFEITOS",
    "FASES",
    "FONTES",
    "JUNTAR",
    "LARGAR",
    "MODELO",
    "MOSTRAR",
    "PASSAR",
    "PERMITIDOS",
    "POR_CONFIRMAR",
    "POR_PAGAR",
    "REGISTAR",
    "SEM_CARRINHO",
    "TOQUE",
    "VAGA",
    "fase_de",
    "larga_sem_o_dizer",
    "respondeu_a_esvaziar",
    "um_colega",
    "o_que_quer",
    "permitido",
    "quer_esvaziar",
    "serve_outra_vez",
    "situacao",
]
