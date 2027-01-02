"""O tradutor de escolhas: uma pergunta e as suas opcoes, no componente do WhatsApp (KAM-458).

E a metade do P13 (*select-first*, ADR-L015) que faltava: um no diz **o que pergunta** e **que
opcoes ha**, e e aqui, e so aqui, que se decide se saem em texto, em botoes ou numa lista. A
resposta escrita volta a mesma opcao pelo `resolver`, sem modelo.

Nao leva nomes de vertical nenhuma: as perguntas de cada uma declaram-se na vertical
(`verticais/vendedor/perguntas.py`).

## A regra (*proposta*: afina-se com a medicao)

| Situacao | O que sai |
|---|---|
| nenhuma opcao | texto, ou os botoes das saidas |
| uma so opcao | nao se pergunta (`SEGUIR`), salvo se ela cria, cancela ou paga |
| ate tres, com rotulo ate vinte caracteres e sem detalhe | botoes |
| ate dez, ou com detalhe | lista |
| mais de dez | `AGRUPAR`: quem pergunta agrupa, ou pagina com «Ver mais» |

As saidas («Falar com um colega», «Ver mais») contam para os tectos.

## O que o texto nunca faz

Um id que cria ou aceita dinheiro (`SO_POR_TOQUE`) nunca sai do `resolver`: «confirmar»
escrito nao confirma, e nem o modelo nem as regras o podem escolher. O «Cancelar» tambem nao
sai daqui: escrito, tem as regras dele, que sabem se ainda ha o que cancelar. E remover um
artigo, dizer que pedido se pagou, ou qual se cancela, nunca se da ao modelo.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from .saida import (
    BAIRRO_OUTRO,
    BOTAO_OUTRO_PRODUTO,
    MAXIMO_DE_BOTOES,
    MAXIMO_DO_TITULO,
    OPCAO_COMPRAR,
    OPCAO_PROCURAR,
    OPCAO_VER_O_MENU,
    PREFIXO_DE_COMPRAR,
    PREFIXO_DE_CONFIRMACAO,
    PREFIXO_DA_CORRECCAO,
    PREFIXO_DA_FALTA,
    PREFIXO_DE_DETALHES,
    PREFIXO_DA_FORMA,
    PREFIXO_DE_DESISTIR,
    PREFIXO_DE_MAIS,
    PREFIXO_DE_MANTER_ENCOMENDA,
    PREFIXO_DE_PAGO,
    PREFIXO_DE_PAGUEI,
    PREFIXO_DE_REFAZER,
    PREFIXO_DE_ABRIR,
    PREFIXO_DE_SEGUIR,
    PREFIXO_DO_ACEITO,
    PREFIXO_DO_ANEXO,
    PREFIXO_DO_SIM,
    PREFIXO_DO_MEIO,
    PREFIXO_DOS_DADOS,
    PREFIXO_DO_NOVO_DIA,
    PREFIXO_DO_RECEBEU,
    ZONA_MAIS,
    ZONA_OUTRA,
)

#: As formas de uma resposta (dicionario §3.89, `forma_de_resposta`).
TEXTO, BOTOES, LISTA = FORMAS = ("texto", "botoes", "lista")
#: Nao se pergunta: ha uma so opcao, e quem pergunta di-la e segue.
SEGUIR: Final = "seguir"
#: Nao cabe: quem pergunta agrupa, ou pagina.
AGRUPAR: Final = "agrupar"

#: O tecto de linhas de uma lista da Meta. O `MAXIMO_DE_LINHAS` do *renderer*, que importa este
#: modulo; um ensaio confronta os dois.
MAXIMO_DE_OPCOES: Final = 10

#: Os ids que so um toque escolhe: criam a encomenda, aceitam um preco, trocam a cobranca ou
#: decidem um artigo em falta (KAM-406), cancelam uma encomenda (KAM-399)
#: marcam o novo dia de uma entrega (KAM-408) ou trocam a encomenda por outra (KAM-411). O «Já paguei» e o «É um comprovativo» escritos
#: tem o caminho deles (KAM-402), e o «recebi» e o «não recebi» tambem (KAM-675). Os dos dados do cliente (KAM-394) tem a leitura escrita
#: deles, que corre antes.
SO_POR_TOQUE: Final = (
    PREFIXO_DE_CONFIRMACAO,
    PREFIXO_DO_ACEITO,
    PREFIXO_DO_MEIO,
    PREFIXO_DA_FORMA,
    PREFIXO_DOS_DADOS,
    PREFIXO_DA_FALTA,
    PREFIXO_DA_CORRECCAO,
    PREFIXO_DO_SIM,
    PREFIXO_DE_MANTER_ENCOMENDA,
    PREFIXO_DO_NOVO_DIA,
    PREFIXO_DO_RECEBEU,
    PREFIXO_DE_PAGUEI,
    PREFIXO_DO_ANEXO,
)
#: O «Cancelar», e as opcoes que tiram um artigo do carrinho.
CANCELAR: Final = "cancelar"
PREFIXO_DE_RETIRAR: Final = "cart:remover:"
PREFIXO_DE_ENCOMENDA: Final = "enc:"
#: As saidas: nao contam como opcao nem como posicao («o segundo»).
SAIDAS: Final = (
    PREFIXO_DE_MAIS,
    "falar_com_humano",
    "cart:mais",
    CANCELAR,
    ZONA_MAIS,
    ZONA_OUTRA,
    BAIRRO_OUTRO,
    PREFIXO_DE_SEGUIR,
    PREFIXO_DE_ABRIR,
)


@dataclass(frozen=True, slots=True)
class Opcao:
    """Uma opcao: o `id` que volta no toque, o rotulo e o detalhe (o preco, por exemplo)."""

    id: str
    rotulo: str
    detalhe: str = ""


@dataclass(frozen=True, slots=True)
class Pergunta:
    """A declaracao de uma pergunta.

    `forma` so se fixa com a `razao` escrita, e so em lista ou em texto: botoes fixos partiam-se
    na quarta opcao. `efeito`: a opcao cria, cancela ou paga, e pergunta-se mesmo que seja uma.
    `textos` nomeia as frases que a fazem, para o ensaio apanhar uma pergunta sem declaracao.
    """

    nome: str
    forma: str | None = None
    razao: str = ""
    efeito: bool = False
    textos: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.forma not in (None, TEXTO, LISTA):
            raise ValueError(f"{self.nome}: a forma fixa e `texto` ou `lista`, e nao {self.forma!r}")
        if self.forma is not None and not self.razao:
            raise ValueError(f"{self.nome}: uma forma fixa leva a razao escrita")


def componente(
    pergunta: Pergunta, opcoes: Sequence[Opcao], saidas: Sequence[Opcao] = ()
) -> str:
    """A forma em que a pergunta sai: uma das `FORMAS`, `SEGUIR` ou `AGRUPAR`."""
    todas = (*opcoes, *saidas)
    if pergunta.forma == TEXTO or not todas:
        return TEXTO
    if len(todas) > MAXIMO_DE_OPCOES:
        return AGRUPAR
    if pergunta.forma is not None:
        return pergunta.forma
    if len(opcoes) == 1 and not pergunta.efeito:
        return SEGUIR
    cabe = len(todas) <= MAXIMO_DE_BOTOES and all(
        len(o.rotulo) <= MAXIMO_DO_TITULO and not o.detalhe for o in todas
    )
    return BOTOES if cabe else LISTA


def traduzir(
    pergunta: Pergunta, opcoes: Sequence[Opcao], saidas: Sequence[Opcao] = ()
) -> tuple[tuple[dict[str, str], ...], tuple[dict[str, str], ...]]:
    """`(botoes, lista)`, com um dos dois sempre vazio, prontos para a `emitir_resposta`.

    Levanta com `SEGUIR` ou `AGRUPAR`: sao defeitos de quem perguntou, e nao se escondem num
    componente que a Meta recusa.
    """
    forma = componente(pergunta, opcoes, saidas)
    if forma in (SEGUIR, AGRUPAR):
        raise ValueError(f"{pergunta.nome}: {len(opcoes)} opcoes nao se perguntam assim ({forma})")
    linhas = tuple(
        {"id": o.id, "titulo": o.rotulo, **({"descricao": o.detalhe} if o.detalhe else {})}
        for o in (*opcoes, *saidas)
    )
    if forma == TEXTO:
        return (), ()
    return (linhas, ()) if forma == BOTOES else ((), linhas)


#: KAM-383. As opcoes que so o menu de entrada e a retoma levam: dizem que o ecra e um dos dois.
_DO_MENU: Final = (OPCAO_COMPRAR, OPCAO_VER_O_MENU)


@dataclass(frozen=True, slots=True)
class Aberta:
    """As opcoes da ultima pergunta que o cliente recebeu, como sairam."""

    opcoes: tuple[Opcao, ...]
    em_lista: bool

    @property
    def de_numeros(self) -> bool:
        """Se se escolhe um numero: ai «2» e a quantidade, e quem a le e a etapa dela.

        Um tamanho («42») e uma opcao como as outras (KAM-389).
        """
        return any(o.rotulo.isdigit() and not o.id.startswith("var:") for o in self.opcoes)

    @property
    def por_escrito(self) -> tuple[Opcao, ...]:
        """As que uma frase pode escolher."""
        if self.de_numeros:
            return ()
        return tuple(o for o in self.opcoes if not so_por_toque(o.id) and o.id != CANCELAR)

    @property
    def para_o_modelo(self) -> tuple[Opcao, ...]:
        """As que o modelo pode escolher. Com menos de duas nao ha o que desempatar."""
        if any(o.id in _DO_MENU for o in self.opcoes):
            return ()  # KAM-383: um produto escrito a frente do menu e uma pesquisa, e nao uma opcao
        opcoes = tuple(
            o
            for o in self.por_escrito
            if not o.id.startswith((PREFIXO_DE_RETIRAR, PREFIXO_DE_PAGO, PREFIXO_DE_DESISTIR))
        )
        if all(o.id == "falar_com_humano" or o.id.startswith(PREFIXO_DE_ABRIR) for o in opcoes):
            return ()  # KAM-599: so saidas, e nao ha pergunta que o modelo desempate
        return opcoes if len(opcoes) > 1 else ()


def so_por_toque(identificador: str) -> bool:
    return identificador.startswith(SO_POR_TOQUE)


def aberta_de(
    botoes: Sequence[Mapping[str, Any]], lista: Sequence[Mapping[str, Any]] | None
) -> Aberta | None:
    """A `Aberta` de uma linha da `agent_replies`, ou `None` sem opcoes."""
    linhas = lista or botoes
    if not linhas:
        return None
    return Aberta(
        opcoes=tuple(
            Opcao(str(l["id"]), str(l["titulo"]), str(l.get("descricao") or "")) for l in linhas
        ),
        em_lista=bool(lista),
    )


#: As palavras a volta da escolha: «quero o segundo, por favor».
_ANTES: Final = re.compile(
    r"^(?:(?:ola|sim|entao|ok|afinal|eu|quero|queria|prefiro|escolho|fico com|pode ser|comprar|levo)\s+)+"
)
#: Quer o artigo, ou guarda-o: nunca o tira do carrinho.
_QUERER: Final = re.compile(r"\b(?:quero|queria|prefiro|escolho|fico|levo|comprar)\b")
#: «ja paguei o segundo», em resposta a «qual deles pagou?».
_PAGUEI: Final = re.compile(r"^(?:ja )?(?:paguei|transferi|depositei) ")
#: Compra ja: «quero comprar camisa azul» segue para o carrinho, como sem lista nenhuma.
_COMPRAR: Final = re.compile(r"\b(?:comprar|levo)\b")
_DEPOIS: Final = re.compile(
    r"\s+(?:por favor|pfv?|se faz favor|obrigad[oa]|da lista|dessa lista|opcao|artigo|produto)$"
)
_DETERMINANTE: Final = re.compile(
    r"^(?:o|a|os|as|esse|essa|este|esta|aquele|aquela)\s+(?=\S)"
)
#: KAM-388: como tambem se pedem os botoes de um artigo, e as opcoes do menu. So com o botao a vista.
_TAMBEM_SE_DIZ: Final = {
    PREFIXO_DE_DETALHES: frozenset(
        ("detalhes", "mais detalhes", "ver os detalhes", "ver mais detalhes", "saber mais")
    ),
    BOTAO_OUTRO_PRODUTO: frozenset(
        ("outro", "outra", "outra coisa", "outro artigo", "ver outro", "ver outro produto", "ver outro artigo")
    ),
    # KAM-383, com o menu a vista.
    OPCAO_COMPRAR: frozenset(("comprar",)),
    OPCAO_PROCURAR: frozenset(("procurar", "procurar produto", "procurar produtos")),
    OPCAO_VER_O_MENU: frozenset(("menu", "o menu")),
}
_ORDINAIS: Final = {
    raiz + fim: n
    for n, raiz in enumerate(
        ("primeir", "segund", "terceir", "quart", "quint", "sext", "setim", "oitav", "non", "decim"), 1
    )
    for fim in "oa"
}
#: «opção 2», «2.º», «2ª»: dizem que sao uma posicao.
_POSICAO: Final = re.compile(r"(?:(?:opcao|numero|n|linha|artigo|produto) (\d{1,2})|(\d{1,2}) ?[oa])")


#: «refazer o pedido», «quero refazer a encomenda», «refaz». So o verbo: «ainda quero o pedido»
#: tanto pode ser o que expirou como o que esta por pagar.
REFAZER: Final = re.compile(
    r"^\W*(?:(?:quero|queria|gostava de|pode|podem|podes|posso|sim|ola|por favor|entao)\W+)*"
    r"refa(?:zer|z|ca|cam|zem)(?:-o|-me)?(?:\W+(?:o|a|esse|essa|este|esta|meu|minha|me|mesmo|mesma|ultimo|ultima"
    r"|pedido|encomenda|compra|que|expirou|por|favor|pfv|outra|vez))*\W*$"
)


def _limpo(texto: str) -> str:
    """O texto sem acentos, sem pontuacao e com um espaco entre palavras."""
    from .validador.normalizacao import sem_acento

    texto = re.sub(r"(\d)\s*\.?\s*º", r"\1o", re.sub(r"(\d)\s*\.?\s*ª", r"\1a", texto))
    return " ".join(re.findall(r"[a-z0-9]+", sem_acento(texto)))


def _posicao(nucleo: str, *, numero_e_posicao: bool) -> int | None:
    """A posicao que o texto diz (a ultima e -1), ou `None`."""
    if nucleo in ("ultimo", "ultima"):
        return -1
    if nucleo in _ORDINAIS:
        return _ORDINAIS[nucleo]
    lido = _POSICAO.fullmatch(nucleo)
    if lido is not None:
        return int(lido[1] or lido[2])
    return int(nucleo) if numero_e_posicao and re.fullmatch(r"\d{1,2}", nucleo) else None


def frase_limpa(texto: str) -> str:
    """O texto como as regras de escolha o leem: minusculas, sem acentos nem pontuacao."""
    return _limpo(texto.lower())


def diz_uma_posicao(frase: str) -> bool:
    """«o segundo», «opcao 2», numa `frase_limpa`: diz qual, por uma posicao. Um numero solto nao."""
    nucleo = _DETERMINANTE.sub("", _DEPOIS.sub("", _ANTES.sub("", frase)))
    return _posicao(nucleo, numero_e_posicao=False) is not None


def resolver(texto: str, aberta: Aberta, *, numero_e_posicao: bool) -> tuple[Opcao, ...]:
    """As opcoes que o texto escolhe: nenhuma, uma, ou as que casam por igual.

    Tres leituras, por ordem: o rotulo inteiro; a posicao («o segundo», «opção 2»); e, com um
    determinante, uma parte do rotulo («a azul»). Sem determinante a parte nao chega: «camisa»
    depois de uma lista de camisas e uma pesquisa nova.

    `numero_e_posicao`: se um numero solto pode ser a posicao. Quem chama sabe se ha um artigo
    a vista de que ele fosse a quantidade. Mesmo entao, so se a frase e o numero ou o leva com
    determinante («o 2»): «quero 2» e uma quantidade.
    """
    elegiveis = aberta.por_escrito
    frase = _limpo(texto)
    if _QUERER.search(frase):
        elegiveis = tuple(o for o in elegiveis if not o.id.startswith(PREFIXO_DE_RETIRAR))
    if not elegiveis or not frase:
        return ()
    de_pedidos = elegiveis[0].id.startswith((PREFIXO_DE_ENCOMENDA, PREFIXO_DE_PAGO, PREFIXO_DE_DESISTIR))
    if elegiveis[0].id.startswith(PREFIXO_DE_PAGO) and "?" not in texto:
        frase = _PAGUEI.sub("", frase)
    inteiros = [(o, _limpo(o.rotulo)) for o in elegiveis]
    nucleo = _DEPOIS.sub("", _DEPOIS.sub("", _ANTES.sub("", frase)))
    sem_det = _DETERMINANTE.sub("", nucleo)
    # «quero outro produto»: o `_DEPOIS` tirava o «produto», que faz parte do botao.
    for dito in dict.fromkeys((frase, _ANTES.sub("", frase), nucleo, sem_det)):
        iguais = tuple(
            o
            for o, rotulo in inteiros
            if dito == rotulo
            or (de_pedidos and dito == o.id.partition(":")[2].lower())
            # Um nome cortado ao tecto da linha casa pelo que se ve dele.
            or any(o.id.startswith(p) and dito in ditos for p, ditos in _TAMBEM_SE_DIZ.items())
            or (o.rotulo.endswith("…") and len(rotulo) >= 8 and dito.startswith(rotulo))
        )
        if iguais:
            if iguais[0].id.startswith((PREFIXO_DE_COMPRAR, BOTAO_OUTRO_PRODUTO, OPCAO_COMPRAR)):
                return iguais  # KAM-388: «quero comprar», com o botao a vista
            return () if _COMPRAR.search(frase) else iguais
    if REFAZER.match(frase):
        # «Refazer pedido» com varios no ecra: mostram-se esses, para ele dizer qual (KAM-477).
        return tuple(o for o in elegiveis if o.id.startswith(PREFIXO_DE_REFAZER))
    if not aberta.em_lista and (sem_det.isdigit() or not all(o.id.startswith("var:") for o in elegiveis)):
        return ()  # os botoes nao tem ordem a vista: «o primeiro» do resumo era o «Confirmar»
    # KAM-389: o `var:{sku}:{eixo}:+{valor}` e o «Ver mais» dos valores.
    ordenadas = tuple(o for o in elegiveis if not o.id.startswith(SAIDAS) and ":+" not in o.id)
    posicao = _posicao(
        sem_det, numero_e_posicao=numero_e_posicao and (nucleo == frase or sem_det != nucleo)
    )
    if posicao is not None and ordenadas:
        if sem_det.isdigit():
            # «o 3» e a terceira linha, ou o «Arroz de 3 kg»: se forem duas, mostram-se as duas.
            # Um algarismo da referencia de um pedido nao o nomeia: ai so conta a posicao.
            com_ele = re.compile(rf"(?<!\d){sem_det}(?!\d)")
            ditas_por_numero = tuple(
                o
                for n, o in enumerate(ordenadas, 1)
                if n == posicao or (not de_pedidos and com_ele.search(_limpo(o.rotulo)))
            )
            return ditas_por_numero or ordenadas
        if posicao == -1:
            return ordenadas[-1:]
        # Uma posicao que a lista nao tem e uma escolha falhada, e nao uma pesquisa.
        return ordenadas[posicao - 1 : posicao] or ordenadas
    if sem_det != nucleo and "?" not in texto:
        ditas = set(sem_det.split())
        return tuple(o for o, rotulo in inteiros if o in ordenadas and ditas <= set(rotulo.split()))
    return ()


__all__ = [
    "AGRUPAR",
    "Aberta",
    "BOTOES",
    "FORMAS",
    "LISTA",
    "MAXIMO_DE_OPCOES",
    "Opcao",
    "Pergunta",
    "REFAZER",
    "SAIDAS",
    "SEGUIR",
    "SO_POR_TOQUE",
    "TEXTO",
    "aberta_de",
    "componente",
    "resolver",
    "so_por_toque",
    "traduzir",
]
