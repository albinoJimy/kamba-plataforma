"""O que uma mensagem diz sobre a entrega, por regras e sem estado (KAM-395).

Le **uma mensagem de cada vez**: num lote, a morada vai para o COM e a pergunta ao lado nao. Quem
sabe a que pergunta a mensagem responde, e o que fazer com ela, e o `entrega.py`.

A ordem das regras e a decisao. O que manda noutro sitio (cancelar, um colega, o carrinho) vem antes
da morada, e a morada antes das perguntas e das compras: «ao lado da farmácia» tem de sair da
conversa, e «quanto é a entrega?» nao e um ponto de referencia.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from ...escolhas import diz_uma_posicao, frase_limpa
from .guardado import pede_o_carrinho
from .leitura import (
    _CORTESIA,
    compra_pela_quantidade,
    e_saudacao,
    intencao_por_regras,
    nao_quer_cancelar,
    pede_o_menu,
    pediu_cancelamento,
    quer_voltar,
    sem_acento_minusculo,
)

#: Os tipos. `ORDEM` e `FORA` sao dos outros nos, e a `ORDEM` leva o turno consigo.
NADA, ORDEM, FORA = "nada", "ordem", "fora"
LEVANTAR, ENTREGAR, MUDAR, NOUTRO_SITIO = "levantar", "entregar", "mudar", "noutro_sitio"
#: `MORADA` so se diz de um sitio; `FRACO` e um texto que so responde se a pergunta foi agora.
MORADA, FRACO = "morada", "fraco"
#: `ESPERA` ainda nao responde; `PRECO` pergunta pela taxa; `SERVE` pergunta se a loja vai a um sitio.
ESPERA, PRECO, SERVE = "espera", "preco", "serve"
#: Quer dar outra morada e ainda nao a disse: a frase nao e um ponto de referencia (KAM-583).
OUTRA_MORADA = "outra_morada"


@dataclass(frozen=True, slots=True)
class Dito:
    """`texto` e o que interessa ao `tipo`. `resto`: a mensagem trazia tambem outro pedido."""

    tipo: str
    texto: str = ""
    resto: bool = False


#: O que so se diz de um sitio. E o que distingue a morada de outra conversa quando a pergunta ja nao
#: foi a ultima coisa que se disse, ou quando as regras leem outra intencao na frase.
_DE_MORADA: Final = re.compile(
    r"\b(?:rua|avenida|av|travessa|largo|beco|estrada|quarteirao|bairro|casa|predio|edificio|bloco|"
    r"apartamento|apto|andar|porta|portao|muro|esquina|rotunda|paragem|condominio|perto|proximo|"
    r"junto (?:a|ao|da|do)|ao lado|do outro lado|em frente|atras|a seguir|depois d[aoe]s?|antes d[aoe]s?|ao pe|"
    r"morada|escola|farmacia|igreja|mercado|bomba|hospital|clinica|padaria|posto|praca|quintal|vivenda|"
    r"cantina|armazem|kero|banco|hotel|universidade|colegio|estadio|administracao|esquadra)\b"
)
#: O que comeca uma morada mesmo numa frase com «?».
_VIA: Final = re.compile(
    r"\b(?:rua|avenida|av|travessa|largo|beco|quarteirao|predio|edificio|bloco|ao lado d|em frente|perto d)\w*"
)
#: «quero 2 perfumes para a minha casa» nao diz onde ela fica, e a morada da loja e dela.
_SEM_SITIO: Final = re.compile(
    r"\b(?:(?:minha|nossa|em|de) casa|(?:vossa|sua) morada|morada (?:da loja|de voces)|depois disso|"
    r"(?:perfume|sapatos?|roupa|artigos?) (?:de|para) (?:casa|escola|hotel))\b"
)

_ENTREGA: Final = re.compile(
    r"\b(?:entreg\w*|domicilio|(?:em|na minha|a minha) casa|receber|envi\w+|mand\w+|trag\w+|traz\w*)\b"
)
#: Um verbo de levantar vale a qualquer altura; «na loja», so quando nao se fala de um sitio.
_LEVANTA: Final = re.compile(
    r"\b(?:levantar|levanto|levantamento|(?:vou|ir|irei|prefiro|quero|posso|passo a) buscar|busco|buscar (?:a|na|ai)|"
    r"recolher|recolho|passo (?:ai|na loja|pela loja)|vou (?:ai|a loja))\b"
)
_NA_LOJA: Final = re.compile(r"\b(?:na|a|ir a) (?:vossa )?loja\b")
#: As clausulas negadas tiram-se antes de ler o resto: «não quero ir à loja, quero receber em casa».
_NAO_LEVANTA: Final = re.compile(
    r"\bnao (?:quero|vou|posso|consigo|gosto de|pretendo|da(?: para)?|tenho como)(?: (?:ir|a|de|para|passar|ai))*"
    r" (?:levantar|buscar|recolher|loja|ai)(?: (?:a|na) loja)?\b"
)
_NAO_ENTREGA: Final = re.compile(
    r"\bnao (?:quero|preciso(?: de| que)?|e preciso|precisam?(?: de)?|vale a pena)(?: (?:a|que|me|em|na|ser|por))*"
    r" (?:entreg\w*|receber|domicilio|envi\w+|mandem|mandar)(?: (?:em|na|ao)(?: minha)? (?:casa|domicilio))?\b"
)
_NOUTRO_SITIO: Final = re.compile(
    r"\b(?:noutr[oa]|em outr[oa]|outr[oa]) (?:sitio|lugar|zona|bairro|local|municipio|provincia)\b"
    r"|\bnao (?:e|fica|moro|vivo|estou) (?:ai|nessa zona|nesse sitio|la)\b"
)
_MUDA: Final = re.compile(
    r"\b(?:mud(?:ar|o|a|ei)|troc(?:ar|o|a)|alter(?:ar|o|a)) (?:de |a |o )?(?:modo de )?(?:entrega|modalidade|levantamento)\b"
)
#: A frase **inteira**: com a rua ao lado, e a morada nova.
_MUDA_A_MORADA: Final = re.compile(
    r"^\W*(?:(?:quero|queria|preciso(?: de)?|posso|gostava de|ola|sim|nao|afinal)\W+)*(?:"
    r"(?:mud|troc|alter|corrig|corrij|actualiz|atualiz)\w* (?:de |a |o )?(?:minha |meu )?(?:morada|endereco)|"
    r"(?:a |o )?(?:minha |meu )?(?:morada|endereco) (?:esta|ficou|foi|e) (?:mal|errad[oa]|outr[oa])|"
    r"(?:enganei-me|errei) (?:n?[ao] )(?:minha |meu )?(?:morada|endereco))"
    r"(?: (?:de entrega|da entrega|do pedido|por favor))*\W*$"
)
_MUDOU_DE_IDEIAS: Final = re.compile(r"\bmudei de (?:ideias?|opiniao)\b")

_ESPERA: Final = re.compile(
    r"^\W*(?:(?:ok|obrigad[oa]|sim|desculpe?|nao)\W+)?(?:nao (?:percebi|entendi|compreendi)|como assim|esper\w+|aguard\w+|"
    r"ver (?:mais|outras?|(?:a )?lista|(?:as )?zonas)|um momento|um instante|so um (?:momento|minuto|instante)|deixa(?:-me)? ver|vou ver|"
    r"(?:eu )?ja (?:te |lhe |vos )?(?:mando|envio|digo|escrevo|dou)|vou (?:mandar|enviar|escrever|perguntar))\b"
)
#: «não sei o nome da rua, mas é ao lado da escola»: so conta o que vem depois.
_NAO_SABE: Final = re.compile(r"^\W*(?:eu )?nao (?:sei|tenho|lembro|me lembro|conheco)\b[^,.;\n]*?(?:[,.;\n]| mas |$)(?:\s*mas )?")

_PERGUNTA: Final = re.compile(
    r"^\W*(?:e |mas |entao |ola |bom dia |boa tarde )*(?:o )?(?:qual|quais|quem|quando|como|quant\w+|onde|porque|por que|sera|"
    r"posso|podem?|podemos|consegue\w*|entregam|fazem|trabalham|abrem|fecham|aceitam|levam|chegam|cobram|tem|teem|ha|vendem|vao)\b"
)
_DE_PRECO: Final = re.compile(r"\b(?:quanto|preco|valor|taxa|custa\w*|custo|cobram|gratis|paga-se|pago)\b")
_DE_ENTREGA: Final = re.compile(r"\b(?:entreg\w*|taxa|domicilio|envio|frete|transporte|levar|trazer)\b")
_DE_TEMPO: Final = re.compile(
    r"\b(?:tempo|prazo|horas?|quando|dias?|demora\w*|domingo|sabado|segunda|terca|quarta|quinta|sexta|feriados?|"
    r"amanha|hoje|manha|tarde|noite|semana|fim de semana|maos|ano|natal)\b"
)
#: «entregam em Viana?», «fazem entregas no Kilamba?».
_VAO_A: Final = re.compile(
    r"\b(?:entregam|entrega|entregas|entregar|levam|levar|chegam|vao|mandam|enviam)\b(?: \w+){0,2}? (?:em|no|na|nos|nas|para|ate|ao|a) (?P<sitio>[^?]+)"
)

#: Mexer no carrinho, dito sem «comprar». So a mensagem que nao fala de um sitio.
_MEXE_NO_CARRINHO: Final = re.compile(
    r"\b(?:junt\w+|acrescent\w+|adicion\w+|poe|ponha|por mais|inclu\w+|tira|tire|tirar|retir\w+|remov\w+|troc\w+|"
    r"muda|mudar|altera|alterar|mais (?:um|uma|\d+)|(?:so|apenas) \d+)\b"
)
#: A morada, e depois outra compra: «Rua 5, casa azul, e quero mais um perfume».
_E_TAMBEM_COMPRA: Final = re.compile(
    r"[\s,.;]+(?:e |mas )?(?:tambem )?(?:quero|queria|junt\w+|acrescent\w+|adicion\w+|poe|ponha) (?:mais|tambem|um|uma|\d+)\b"
)
_SO_ACUSA: Final = re.compile(
    r"^\W*(?:ok\w*|sim|nao|certo|esta bem|ta bom|combinado|pode ser|claro|perfeito|entendi|percebi)\W*$"
)
#: «pode mandar para a minha casa»: pede a entrega, e nao pergunta nada.
_PEDE_EM_CASA: Final = re.compile(r"^\W*(?:posso|podem?|podemos) (?:me )?(?:receber|entreg\w+|mand\w+|envi\w+|lev\w+|trazer)\b.*\b(?:casa|domicilio)\b")
#: Outra conversa sem intencao que as regras conhecam.
_OUTRA_CONVERSA: Final = re.compile(
    r"\b(?:preciso|ajud\w+|gostava|gostaria|queria|problema\w*|reclam\w+|fotos?|cor|cores|tamanhos?|desconto)\b"
)
#: «não consigo ver a mensagem», «estou no computador»: a frase **inteira** fala do ecra (KAM-505). Com uma
#: virgula ou um numero pode trazer a morada, e segue como as outras.
_APARELHO: Final = r"(?:mensagem|branco|erro|computador|pc|portatil|laptop|tablet|telemovel|whatsapp)"
_DO_ECRA: Final = re.compile(
    r"(?:(?:ola|desculp\w+|mas|eu|aqui|ainda|e que|a mim) )*(?:"
    r"(?:nao|n) (?:consigo|consegui|da|deu|foi possivel)(?: (?:para )?(?:ver|ler|abrir|carregar)\b[^,;\d]*)?"
    r"|(?:nao|n) (?:se )?(?:vejo|vi|ve|recebi|mostra|chegou|aparec\w+|abr\w+|carreg\w+|esta a (?:aparecer|abrir|carregar|dar))\b[^,;\d]*"
    r"|(?:so )?(?:esta|aparec\w+|diz|mostra|veio|vejo|da|deu)\b[^,;\d]*\b" + _APARELHO + r"|"
    r"estou (?:a (?:ver|falar|escrever|usar) )?(?:no|num|pelo|do|com o) (?:meu )?" + _APARELHO + r"(?: (?:do trabalho|da empresa|agora))?"
    r"|(?:(?:a|o|esta|essa|esse|sua|vossa) )*(?:mensagem|botao|pergunta)\b[^,;\d]*"
    r")\W*"
)
_SO_ALGARISMOS: Final = re.compile(r"^\W*\d+\W*$")

#: O que se diz antes do nome de um sitio, e a cortesia depois dele.
_ANTES_DO_SITIO: Final = re.compile(
    r"^\W*(?:(?:e|ah|sim|entao|afinal|eu|a entrega|a zona|a morada|o bairro|a minha (?:casa|morada))\b\W*)*"
    r"(?:(?:e|fica|ficam|moro|vivo|estou|mora|para|sou|pode ser|quero|receber|entreg\w+|mand\w+)\b\W*)*"
    r"(?:(?:perto de|em|no|na|nos|nas|para|de|do|da|o|a|ca|aqui|la)\b\W*)*"
    r"(?:(?:zona|bairro)\b\W*(?:de |do |da |e )?)?"
)
_DEPOIS_DO_SITIO: Final = re.compile(r"\W*\b(?:por favor|pfv|se faz favor|mesmo|obrigad[oa]|ai|aqui)\W*$")
#: Diz onde e, e nao so um nome: «é no Benfica», «moro em Viana».
_DIZ_ONDE: Final = re.compile(
    r"^\W*(?:(?:afinal|sim|eu|nao)\W+)*(?:(?:e|fica|moro|vivo|estou|sou|a entrega e|e para)(?: (?:ca|aqui|mesmo))? (?:em|no|na|nos|nas|para|do|da|de|o|a)\b|(?:em|para)\b)"
)


def e_de_morada(texto: str) -> bool:
    """Se a frase tem uma palavra que so se diz de um sitio."""
    return _DE_MORADA.search(_SEM_SITIO.sub(" ", sem_acento_minusculo(texto))) is not None


def diz_onde(texto: str) -> bool:
    return _DIZ_ONDE.search(sem_acento_minusculo(texto)) is not None


def sitio_de(texto: str) -> str:
    """O nome do sitio, sem o que se diz a volta dele: «é para o Golf2, por favor» e «Golf 2»."""
    limpo = " ".join(texto.split())
    # Os acentos tiram-se letra a letra, e as posicoes sao as mesmas.
    dito = sem_acento_minusculo(limpo)
    if len(dito) == len(limpo):
        fim = _DEPOIS_DO_SITIO.search(dito)
        limpo, dito = (limpo[: fim.start()], dito[: fim.start()]) if fim else (limpo, dito)
        limpo = limpo[_ANTES_DO_SITIO.match(dito).end() :] or limpo  # type: ignore[union-attr]
    return re.sub(r"(?<=[^\W\d_]{3})(?=\d)", " ", limpo).strip(" .,;:!?")


def bairro_e_resto(texto: str, conhecidos: tuple[str, ...]) -> tuple[str, str]:
    """`(bairro, referencia)` do que se escreveu a pergunta do bairro. Qualquer um pode vir vazio.

    «Cassenda, rua 5, casa azul» da os dois; «rua da farmácia» e so a referencia, e o bairro continua
    por dizer.
    """
    for sitio in (texto.strip(), sitio_de(texto)):  # ha bairros que se chamam «Bairro Azul»
        dito = sem_acento_minusculo(sitio)
        for nome in sorted(conhecidos, key=len, reverse=True):
            lido = re.match(rf"{re.escape(sem_acento_minusculo(nome))}(?!\w)\W*", dito)
            if lido is not None and len(dito) == len(sitio):
                return nome, sitio[lido.end() :].strip()
    corte = re.search(r"[,;\n]| - ", texto)
    primeiro, resto = (texto[: corte.start()], texto[corte.end() :]) if corte else (texto, "")
    primeiro = sitio_de(primeiro)
    via = _DE_MORADA.search(sem_acento_minusculo(primeiro))
    if via is None:
        return primeiro, resto.strip()
    if via.start() == 0 or len(sem_acento_minusculo(primeiro)) != len(primeiro):
        return "", texto.strip()
    return primeiro[: via.start()].strip(" ,.;-"), " ".join((primeiro[via.start() :], resto)).strip()


def _pergunta(texto: str, dito: str) -> Dito:
    if _DE_PRECO.search(dito) and _DE_ENTREGA.search(dito) and not _DE_TEMPO.search(dito):
        return Dito(PRECO)
    vai = None if _DE_TEMPO.search(dito) or _DE_PRECO.search(dito) else _VAO_A.search(dito)
    if vai is not None:
        inteiro = " ".join(texto.split())
        sitio = inteiro[vai.start("sitio") :] if len(inteiro) == len(dito) else vai["sitio"]
        return Dito(SERVE, sitio_de(sitio))
    if _PERGUNTA.match(dito) is None and len(dito.split()) <= 4 and intencao_por_regras(texto) is None:
        return Dito(SERVE, sitio_de(texto))  # «Viana?»
    return Dito(FORA)


def ler(texto: str) -> Dito:
    """O que a mensagem diz sobre a entrega."""
    dito = " ".join(sem_acento_minusculo(texto).split())
    if not dito or e_saudacao(texto) or _CORTESIA.match(dito) or _SO_ACUSA.match(dito):
        return Dito(NADA)
    # KAM-587: um comando nao e um bairro nem um ponto de referencia. O menu abre-se, e a pergunta repete-se.
    if pede_o_menu(texto):
        return Dito(FORA)
    if quer_voltar(texto):
        return Dito(ESPERA)
    nega_levantar, nega_entrega = _NAO_LEVANTA.search(dito), _NAO_ENTREGA.search(dito)
    # O que sobra sem a clausula negada: «não quero ir à loja» nao larga o carrinho.
    resto = _NAO_ENTREGA.sub(" ", _NAO_LEVANTA.sub(" ", dito))
    if pediu_cancelamento(resto) or nao_quer_cancelar(texto) or pede_o_carrinho(texto):
        return Dito(ORDEM)
    de_morada = e_de_morada(texto)
    if intencao_por_regras(texto) == "humano" and not de_morada:
        return Dito(ORDEM)
    if nega_entrega is not None and not _VIA.search(resto):
        return Dito(LEVANTAR)
    pergunta = "?" in texto or (
        _PERGUNTA.match(dito) is not None and not (de_morada and re.match(r"\W*(?:tem|ha)\b", dito))
    )
    if _PEDE_EM_CASA.match(resto) and not _DE_TEMPO.search(resto):
        return Dito(ENTREGAR)
    if _MUDA.search(resto) and not pergunta:
        return Dito(MUDAR)
    if _MUDA_A_MORADA.match(dito):
        return Dito(OUTRA_MORADA)
    sem_duvida = _NAO_SABE.sub("", resto, count=1)
    if sem_duvida != resto:
        if not sem_duvida.strip(" .,;!"):
            return Dito(ESPERA)
        de_morada = e_de_morada(sem_duvida)
    elif (_ESPERA.match(resto) and not _VIA.search(resto)) or ("?" not in texto and _DO_ECRA.fullmatch(dito)):
        return Dito(ESPERA)
    if pergunta and not _VIA.search(resto):
        return _pergunta(texto, dito)
    if _LEVANTA.search(resto) and not _VIA.search(resto):
        return Dito(LEVANTAR)
    if _NOUTRO_SITIO.search(resto) and not _VIA.search(resto):
        return Dito(NOUTRO_SITIO, _sitio_novo(texto))
    if de_morada:
        corte = _E_TAMBEM_COMPRA.search(sem_acento_minusculo(texto))
        if corte is not None and corte.start() > 0 and e_de_morada(texto[: corte.start()]):
            return Dito(MORADA, texto[: corte.start()].strip(), resto=True)
        return Dito(MORADA, texto.strip(), resto=pergunta)
    if intencao_por_regras(resto) == "comprar" or _MEXE_NO_CARRINHO.search(resto) or compra_pela_quantidade(texto):
        return Dito(FORA)
    intencao = intencao_por_regras(resto)
    if intencao in ("encomenda", "pagamento_estado", "preco_stock", "info_loja"):
        return Dito(FORA)
    if _NA_LOJA.search(resto):
        return Dito(LEVANTAR)
    if _ENTREGA.search(resto) and not diz_onde(texto):
        return Dito(ENTREGAR)
    if nega_levantar is not None:
        return Dito(ENTREGAR)
    if _MUDOU_DE_IDEIAS.search(resto):
        return Dito(MUDAR, "ideias")  # de que, so quem sabe a pergunta o diz
    if (
        intencao not in (None, "outro")
        or _SO_ALGARISMOS.match(dito)
        or _OUTRA_CONVERSA.search(dito)
        or diz_uma_posicao(frase_limpa(texto))
    ):
        return Dito(FORA)
    if len(re.sub(r"\W", "", dito)) < 4:
        return Dito(ESPERA)
    return Dito(FRACO, texto.strip())


def juntas(lidas: Sequence[tuple[str, Dito]]) -> list[tuple[tuple[str, ...], Dito]]:
    """As mensagens de um lote, com as que sao a mesma morada numa so: «Rua 5» e «casa azul»."""
    grupos: list[tuple[tuple[str, ...], Dito]] = []
    for quem, dito in lidas:
        if grupos and dito.tipo in (MORADA, FRACO) and grupos[-1][1].tipo in (MORADA, FRACO):
            ids, antes = grupos[-1]
            if MORADA in (dito.tipo, antes.tipo):
                junto = Dito(MORADA, f"{antes.texto}\n{dito.texto}", antes.resto or dito.resto)
                grupos[-1] = ((*ids, quem), junto)
                continue
        grupos.append(((quem,), dito))
    return grupos


def _sitio_novo(texto: str) -> str:
    """O sitio de «não é aí, é no Lobito». Vazio se a frase so diz que e noutro."""
    dito = sem_acento_minusculo(texto)
    if len(dito) != len(texto):
        return ""
    achado = _NOUTRO_SITIO.search(dito)
    assert achado is not None
    sitio = sitio_de(texto[achado.end() :])
    return sitio if re.search(r"[^\W\d_]{3}", sitio) else ""


__all__ = [
    "Dito",
    "ENTREGAR",
    "ESPERA",
    "FORA",
    "FRACO",
    "LEVANTAR",
    "MORADA",
    "MUDAR",
    "NADA",
    "NOUTRO_SITIO",
    "ORDEM",
    "OUTRA_MORADA",
    "PRECO",
    "SERVE",
    "bairro_e_resto",
    "diz_onde",
    "e_de_morada",
    "juntas",
    "ler",
    "sitio_de",
]
