"""Quantas unidades o cliente pediu (KAM-426). Puro: texto a entrada, leitura a saida.

## Tres respostas, e a terceira e a que faltava

* **sem quantidade** (`valor` nulo, `duvida` falsa) — «quero a camisa azul». Quem compra
  toma **uma**, e o resumo que o cliente confirma mostra-a;
* **percebida** — «200 camisas», «duas», «3 dúzias», «vinte e cinco»;
* **duvida** — ha um numero, e nao se sabe se e a quantidade («camisa azul 5»), ha dois
  que discordam («2 ou 3»), ou nao e um inteiro que se venda («0», «1,5»).
  **Pergunta-se.** Ate aqui voltava-se a uma, e o carrinho saia com o total certo para a
  quantidade errada: nenhuma barreira do ADR-007 o ve, porque o erro esta no argumento e
  nao no numero que se afirma.

## Um numero so e quantidade quando algo o reclama

E a regra que o achado 2 da `ANALISE-34` pagou («numero 5» dava cinco camisas). Reclamam-no
um verbo de compra antes, uma unidade de venda ou o nome do artigo depois, ou abrir a
mensagem. **Depois de uma virgula ou de um ponto, nao**: «camisa azul, 38» tanto pode ser
o tamanho, e pergunta-se. Um numero que sobra ao lado do reclamado tambem. Uma medida
(«500 ml»), um rotulo («tamanho 38», «n.º 5»), uma hora, um preco e um atributo («de 2
bolsos») **nao sao quantidade nem duvida**: saem antes. Os digitos do nome do artigo («iPhone 13») tambem.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from ...validador.normalizacao import (
    MULTIPLICADORES,
    PALAVRAS_DE_NUMERO,
    NaoEDinheiroError,
    extenso_para_int,
    sem_acento,
)
from ...tls.vendedor import QUANTIDADE_MAXIMA


@dataclass(frozen=True, slots=True)
class Leitura:
    """O que o texto diz da quantidade. `duvida` e `valor` nunca vem juntos.

    `acima`: percebeu-se, e passa do que o carrinho leva. E uma duvida com outra resposta:
    repetir «quantas unidades?» a quem disse «20000» era um ciclo.
    """

    valor: int | None = None
    duvida: bool = False
    acima: bool = False


SEM_QUANTIDADE: Final = Leitura()
POR_PERGUNTAR: Final = Leitura(duvida=True)
ACIMA_DO_MAXIMO: Final = Leitura(duvida=True, acima=True)

#: Quanto vale cada palavra de grupo. A `caixa` e o `par` **nao** estao aqui: o artigo
#: vende-se a caixa ou ao par, e «2 pares» sao duas unidades do que a loja vende.
_GRUPOS: Final = {
    "duzia": 12, "duzias": 12, "dezena": 10, "dezenas": 10,
    "centena": 100, "centenas": 100, "cento": 100, "centos": 100, "dz": 12, "dzs": 12,
    "dusia": 12, "dusias": 12,
}

#: As gralhas de um numero que se veem, para nao virarem «sem quantidade», que e uma.
_GRALHAS: Final = {"trez": "tres", "sinco": "cinco", "seiz": "seis", "nov": "nove"}

#: As palavras de que um numero por extenso se faz: quem le «quero duas» sem reconhecer
#: o «duas» toma-o por um artigo.
PALAVRAS_DE_QUANTIDADE: Final = PALAVRAS_DE_NUMERO | frozenset(_GRUPOS) | {"meia"}

#: As palavras que, **depois** de um numero, fazem dele uma quantidade.
UNIDADES_DE_VENDA: Final = frozenset(
    "unidade unidades unid uni un caixa caixas par pares garrafa garrafas pacote pacotes "
    "saco sacos metro metros quilo quilos kg peca pecas embalagem embalagens lata latas "
    "grade grades fardo fardos exemplar exemplares conjunto conjuntos kit kits "
    "dessas desses destas destes delas deles".split()
)

#: Os verbos que, **antes** de um numero, o reclamam, e o que pode vir pelo meio.
_PEDE: Final = frozenset(
    "quero queria queriamos queremos levar levo levamos comprar compro compramos "
    "encomendar encomendo encomendamos pedir da-me dame dem preciso "
    "precisamos adiciona adicionar adicione reserva reservar quantidade".split()
)
_PELO_MEIO: Final = frozenset("so apenas somente de umas uns mais cerca as os me la ai entao".split())

#: O que, antes de um numero, diz que ele e outra coisa: rotulo ou atributo.
_NAO_E_QUANTIDADE_ANTES: Final = frozenset(
    "numero num nr n no na tamanho tam talla calco modelo ref referencia porta rua casa "
    "apartamento dia dias as ate serie versao geracao de do da com para em ha faz bloco "
    "andar pedido encomenda predio lote idade bairro zona quarteirao setor sector tel "
    "telefone tlm whatsapp iban entrega troco".split()
)
#: As mesmas palavras que um verbo antes delas nao salva: «compro no 12», «levo as 18».
_ROTULOS: Final = _NAO_E_QUANTIDADE_ANTES - {"de", "as", "ate"}

#: O que, depois de um numero, o torna medida, tempo ou dinheiro. Os `metros` e os `kg`
#: vendem-se a unidade e nao estao aqui; «de 25 kg» sai pelo `de`.
_MEDIDAS: Final = frozenset(
    "ml cl l litro litros gb tb mb g gr grama gramas mg cm mm km pol polegada polegadas w "
    "watts v volts mah kzs akz paus pau kz aoa kwanza kwanzas usd h hora horas minuto minutos dia dias "
    "semana semanas mes meses ano anos janeiro fevereiro marco abril maio junho julho "
    "agosto setembro outubro novembro dezembro".split()
)

#: As medidas a que tambem se vende: «5 kg de arroz» pede, «arroz de 5 kg» descreve.
_VENDE_SE_A_MEDIDA: Final = frozenset("kg quilo quilos metro metros".split())

#: O que se conta e nao sao unidades do artigo: «2 cores da camisa azul». Pergunta-se.
_VARIANTES: Final = frozenset(
    "cor cores modelo modelos tipo tipos tamanhos opcao opcoes marca marcas foto fotos "
    "fotografia fotografias imagem imagens video videos vezes prestacao prestacoes".split()
)

#: Quantidades que o cliente pede e nao diz: «umas camisas», «varias». So se le depois de
#: nenhum numero ter sido reclamado: «umas vinte camisas» sao vinte.
_VAGAS: Final = re.compile(r"\b(?:varias|varios|algumas|alguns|muitas|muitos|bastantes)\b|\b(?:umas|uns)\s+(?!\d)[a-z]")

#: Horas, datas, decimais e percentagens, antes de partir em palavras.
_RUIDO: Final = re.compile(
    r"\b\d{1,2}\s*[:h]\s*\d{2}\b|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\b\d{1,2}-\d{1,2}-\d{2,4}\b|"
    r"\d+(?:[.,]\d+)?\s*%|"
    r"(?:kz|\$|€)\s*\d[\d.,]*|\b\d[\d., ]*(?:\s*mil)?\s*(?:kz|kwanzas?|aoa)\b"
)
#: A pontuacao entre um rotulo e o numero dele: «tam: 38», «nr. 5», «n.º 5».
_ROTULO_PONTUADO: Final = re.compile(
    rf"\b({'|'.join(sorted(_ROTULOS, key=len, reverse=True))})\s*[.:,º]+\s*(?=\d)"
)
#: «5 da tarde», «4 de fevereiro».
_HORA_OU_DATA: Final = re.compile(
    r"\b[\w]+\s+(?:da (?:manha|tarde|noite|madrugada)|de (?:janeiro|fevereiro|marco|abril|"
    r"maio|junho|julho|agosto|setembro|outubro|novembro|dezembro))\b"
)
#: «2camisas», «200unid»: o numero colado a palavra. Um «500ml» nao, que e uma medida.
_COLADO: Final = re.compile(r"\b(\d{1,4})(?=[a-z]{3,})")
#: Uma medida com decimais: «1,5 litros».
_MEDIDA_DECIMAL: Final = re.compile(rf"\b\d+[.,]\d+\s*(?:{'|'.join(sorted(_MEDIDAS))})\b")

_TOKEN: Final = re.compile(
    r"(?P<vezes>\bx\s?\d{1,4}\b|\b\d{1,4}\s?x\b)"
    r"|(?P<milhares>\b\d{1,3}(?:[. ]\d{3})+\b(?![.,]\d))"
    r"|(?P<decimal>\b\d+[.,]\d+\b)"
    # «sku-100» e uma palavra so; «2-3 camisas» sao dois numeros, e pergunta-se.
    r"|(?P<palavra>[a-z][a-z0-9]*(?:-[a-z0-9]+)+|[a-z0-9]+(?:-[a-z]+)*)"
    r"|(?P<fim>[.,;:!?\n()]+)"
)

#: As palavras de cortesia que podem vir antes do numero que abre a frase.
_ABERTURA: Final = frozenset(
    "sim ok okay ola oi bom boa dia tarde noite pode ser entao afinal alias melhor por "
    "favor desculpa desculpe digo".split()
)
#: KAM-639. Quem acrescenta ao carrinho: «e 1 cabo usb», «mais 2 camisas», «também um perfume».
_JUNTA: Final = frozenset("e mais tambem ainda".split())
#: «mais uma vez», «e um colega», «e uma factura»: o que se conta com um «um» e nao e do catalogo.
_UM_QUE_NAO_E_ARTIGO: Final = frozenset(
    "vez momento bocado bocadinho pouco instante abraco beijo bom boa feliz favor colega pessoa funcionario atendente "
    "ajuda desconto factura fatura recibo comprovativo morada endereco encomenda pedido nota "
    "entrega contacto numero conselho cor tamanho coisa pergunta duvida problema reembolso reclamacao informacao foto fotografia "
    "saco embrulho cartao mensagem observacao troca devolucao data dia hora semana prazo opcao sugestao outra outro".split()
)


@dataclass(slots=True)
class _Numero:
    valor: int | None
    inicio: int
    fim: int
    artigo: bool = False  # um «um»/«uma» sozinho


def _normalizar(texto: str) -> str:
    limpo = sem_acento(texto.lower()).replace("º", " ").replace("ª", " ").replace("°", " ")
    limpo = _COLADO.sub(r"\1 ", _ROTULO_PONTUADO.sub(r"\1 ", limpo))
    return re.sub(r"[a-z]+", lambda m: _GRALHAS.get(m.group(), m.group()), limpo)


def _palavras(texto: str) -> list[str]:
    """Os *tokens* do texto. A pontuacao fica como `|`, que separa oracoes."""
    saida: list[str] = []
    for achado in _TOKEN.finditer(texto):
        if achado.lastgroup == "fim":
            saida.append("\n" if "\n" in achado.group() else "|")
        elif achado.lastgroup == "vezes":
            saida.append("x" + re.sub(r"\D", "", achado.group()))
        elif achado.lastgroup == "milhares":
            saida.append(re.sub(r"\D", "", achado.group()))
        elif achado.lastgroup == "decimal":
            saida.append("?")
        else:
            saida.append(achado.group())
    return saida


def _numero_do_nome(palavras: list[str], i: int, nome: list[str]) -> bool:
    """Se o numero em `i` e o do nome do artigo: o mesmo, com o mesmo vizinho.

    Pelo vizinho e nao so pelo valor: em «13 iphone 13» so o segundo e o do nome.
    """
    for j, palavra in enumerate(nome):
        if palavra != palavras[i]:
            continue
        antes = i > 0 and j > 0 and palavras[i - 1] == nome[j - 1]
        depois = i + 1 < len(palavras) and j + 1 < len(nome) and palavras[i + 1] == nome[j + 1]
        if antes or depois:
            return True
    return False


def _numeros(palavras: list[str]) -> list[_Numero]:
    """Os numeros do texto, com os grupos («3 duzias», «meia duzia e meia») ja feitos."""
    achados: list[_Numero] = []
    i = 0
    while i < len(palavras):
        palavra = palavras[i]
        valor: int | None = None
        fim = i
        artigo = False
        if palavra == "?":
            achados.append(_Numero(None, i, i))
            i += 1
            continue
        if palavra.isdigit():
            valor = int(palavra)
        elif re.fullmatch(r"x\d+", palavra):
            achados.append(_Numero(int(palavra[1:]), i, i))
            i += 1
            continue
        elif palavra in PALAVRAS_DE_NUMERO and palavra != "e":
            while fim + 1 < len(palavras) and (
                palavras[fim + 1] in PALAVRAS_DE_NUMERO
                # O `e` so liga se a seguir vier outra palavra de numero, e uma das
                # dezenas ou centenas ficou para tras: «duas e tres» sao dois numeros.
                and (
                    palavras[fim + 1] != "e"
                    or (fim + 2 < len(palavras) and _liga(palavras[fim], palavras[fim + 2]))
                )
                and (palavras[fim + 1] == "e" or palavras[fim] == "e" or _liga(palavras[fim], palavras[fim + 1]))
            ):
                fim += 1
            valor = extenso_para_int(" ".join(palavras[i : fim + 1]))
            artigo = i == fim and palavra in ("um", "uma")
        elif palavra in _GRUPOS and palavra != "cento":
            valor, fim = 1, i - 1
        elif palavra == "meia" and i + 1 < len(palavras) and palavras[i + 1] in _GRUPOS:
            achados.append(_Numero(_GRUPOS[palavras[i + 1]] // 2, i, i + 1))
            i += 2
            continue
        else:
            i += 1
            continue
        if fim + 1 < len(palavras) and palavras[fim + 1] in MULTIPLICADORES and palavra.isdigit():
            valor *= MULTIPLICADORES[palavras[fim + 1]]
            fim += 1
        if fim + 1 < len(palavras) and palavras[fim + 1] in _GRUPOS:
            grupo = _GRUPOS[palavras[fim + 1]]
            valor, fim, artigo = valor * grupo, fim + 1, False
            if palavras[fim + 1 : fim + 3] == ["e", "meia"]:
                valor, fim = valor + grupo // 2, fim + 2
        achados.append(_Numero(valor, i, fim, artigo))
        i = max(fim, i) + 1
    return achados


def _liga(antes: str, depois: str) -> bool:
    """Se duas palavras de numero seguidas sao **um** numero: a segunda e de ordem menor,
    ou um multiplicador. «vinte cinco» e um; «dois tres» sao dois."""
    if depois in MULTIPLICADORES or antes in MULTIPLICADORES:
        return True
    try:
        maior, menor = extenso_para_int(antes), extenso_para_int(depois)
    except NaoEDinheiroError:
        return False
    return maior >= 20 and 0 < menor < (10 if maior < 100 else 100)


def _singular(palavra: str) -> str:
    return palavra[:-1] if len(palavra) > 3 and palavra.endswith("s") else palavra


def palavras_soltas(texto: str) -> list[str]:
    """As palavras do texto no singular, sem numeros nem pontuacao."""
    return [
        _singular(p)
        for p in _palavras(_normalizar(texto))
        if p not in ("|", "\n", "?") and p not in PALAVRAS_DE_QUANTIDADE and not re.fullmatch(r"x?\d+", p)
    ]


def nucleo_do_nome(nome_do_artigo: str) -> frozenset[str]:
    """As palavras do nome do artigo, no singular, sem os numeros: «camisa», «azul».

    KAM-684. O `_singular` so tira o «s», e de «carregadores» fica «carregadore»: o nome leva as duas formas.
    """
    nucleo = {_singular(p) for p in _palavras(_normalizar(nome_do_artigo)) if len(p) > 2 and not p.isdigit()}
    return frozenset(nucleo | {f"{p}e" for p in nucleo if p.endswith(("r", "z"))})


def ler_quantidade(texto: str, nome_do_artigo: str = "", *, resposta: bool = False) -> Leitura:
    """A quantidade pedida em `texto`, do artigo `nome_do_artigo` se ja se souber qual.

    `resposta`: o texto responde ao nosso «quantas unidades?», e um numero sozinho nele e a
    quantidade, com ou sem verbo («so 2», «acho que 5»).
    """
    normalizado = _normalizar(texto)
    for ruido in (_RUIDO, _MEDIDA_DECIMAL, _HORA_OU_DATA):
        normalizado = ruido.sub(" ", normalizado)
    palavras = _palavras(normalizado)
    nome = _palavras(_normalizar(nome_do_artigo))
    nucleo = nucleo_do_nome(nome_do_artigo)

    reclamados: set[int | None] = set()
    soltos: set[int | None] = set()
    artigo = False
    for numero in _numeros(palavras):
        if numero.inicio == numero.fim and _numero_do_nome(palavras, numero.inicio, nome):
            continue
        antes = palavras[numero.inicio - 1] if numero.inicio > 0 else "\n"
        depois = palavras[numero.fim + 1] if numero.fim + 1 < len(palavras) else "\n"
        em_grupo = palavras[numero.fim] in _GRUPOS or palavras[numero.fim] == "meia"
        # «duas M e 1 L»: o L ai e um tamanho, e nao litros.
        if depois in _MEDIDAS and not em_grupo and not (depois == "l" and antes in ("e", "|")):
            continue
        if antes == "de" and depois in _VENDE_SE_A_MEDIDA:
            continue  # «sacos de 25 kg»: o tamanho do saco
        # O verbo de compra, com as palavras que podem vir pelo meio.
        k = numero.inicio - 1
        while k >= 0 and palavras[k] in _PELO_MEIO:
            k -= 1
        pedido = k >= 0 and palavras[k] in _PEDE and antes not in _ROTULOS
        negado = "nao" in palavras[max(0, numero.inicio - 2) : numero.inicio]
        # O inicio da **mensagem**, com a cortesia que o pode preceder. Em algarismos so o
        # da primeira: «camisa azul» e, a seguir, «38» tanto pode ser o tamanho.
        k = numero.inicio - 1
        while k >= 0 and (palavras[k] in _ABERTURA or palavras[k] == "|"):
            k -= 1
        por_extenso = not palavras[numero.inicio].isdigit()
        while not por_extenso and k >= 0 and (palavras[k] in _ABERTURA or palavras[k] in "|\n"):
            k -= 1
        abre = k < 0 or (por_extenso and palavras[k] == "\n")
        vende_se = (
            depois in UNIDADES_DE_VENDA or em_grupo or palavras[numero.inicio].startswith("x")
        )
        do_artigo = _singular(depois) in nucleo
        if numero.valor is not None and numero.valor >= 10**6 and not (vende_se or do_artigo):
            continue  # um telefone, uma referencia: nao e quantidade nem duvida
        if antes in _NAO_E_QUANTIDADE_ANTES and not (pedido or vende_se or do_artigo or resposta):
            continue
        if antes in _ROTULOS:
            continue
        reclamado = pedido or vende_se or abre or do_artigo or resposta
        if numero.artigo:
            # «um»/«uma» e quase sempre artigo, e nunca sobra.
            if reclamado:
                artigo = True
            continue
        if negado or depois in _VARIANTES:
            return POR_PERGUNTAR
        (reclamados if reclamado else soltos).add(numero.valor)

    if reclamados:
        # Um «uma» ao lado de um numero reclamado: «quero uma camisa azul e duas calcas».
        if len(reclamados | soltos) > 1 or (artigo and reclamados != {1} and not resposta):
            return POR_PERGUNTAR
        valor = next(iter(reclamados))
        if valor is None or valor < 1:
            return POR_PERGUNTAR
        if valor > QUANTIDADE_MAXIMA:
            return ACIMA_DO_MAXIMO
        return Leitura(valor)
    if soltos or _VAGAS.search(normalizado):
        return POR_PERGUNTAR
    return Leitura(1) if artigo else SEM_QUANTIDADE


#: KAM-674. As partes de uma frase que **so** corrige o numero de antes. A frase casa inteira: um numero solto numa frase
#: pode ser a posicao de uma lista («a 2, por favor»), uma hora («passa às 3»), um preco («faz a 8000») ou um tamanho.
_N: Final = r"(\d{1,5}|(?:" + "|".join(sorted(PALAVRAS_DE_NUMERO - {"e", "mil"}, key=len, reverse=True)) + r")(?: e [a-z]+)?)"
_SEP: Final = r"[\s,.;:!]+"
_ANTES_DE_CORRIGIR: Final = (
    r"^\W*(?:(?:nao(?= ?[,.;])|afinal|alias|desculpa|desculpe|olha|entao|melhor|ah|digo|mas|ok|sim|na verdade|mano|mana|chefe|kota|"
    rf"enganei(?:-| )me|me enganei|nao (?:e|sao|era|eram|quero) {_N.replace('(', '(?:', 1)})(?:{_SEP}))*"
)
_UNIDADE: Final = rf"(?:\s+(?:{'|'.join(sorted(UNIDADES_DE_VENDA - {'dessas', 'desses', 'delas', 'deles'}, key=len, reverse=True))}))?"
_DEPOIS_DE_CORRIGIR: Final = (
    rf"{_UNIDADE}(?:{_SEP}(?:so|apenas|afinal|entao|por favor|pf|pfv|faz favor|obrigad[oa]|mano|mana|chefe|kota))*\W*$"
)
_E_O_TOTAL: Final = r"(?:sao|eram?|vao ser|vai ser|ficam?|e (?:so|apenas))(?: (?:so|apenas|antes))*"
_MUDA_PARA: Final = (
    r"(?:(?:muda|mude|mudar|altera|altere|alterar|passa|passe|corrige|corrija|aumenta|aumente|diminui|baixa|reduz)"
    r"(?: (?:isso|isto|a quantidade))? (?:para|pra)|(?:poe|ponha|mete|meta|coloca|coloque)(?: (?:antes|so))?)"
)
_QUER_ANTES: Final = (
    r"(?:(?:quero|queria|levo|prefiro|fico com|vou querer) (?:antes|so|apenas|afinal)|(?:antes|so|apenas)(?: (?:quero|queria|levo))?)"
)
_CORRIGE_TUDO: Final = re.compile(rf"{_ANTES_DE_CORRIGIR}(?:{_E_O_TOTAL}|(?P<muda>{_MUDA_PARA})) (?P<n>{_N[1:]}{_DEPOIS_DE_CORRIGIR}")
#: «Quero só 2», «afinal quero 2».
_CORRIGE_O_QUE_QUER: Final = re.compile(
    rf"(?:{_ANTES_DE_CORRIGIR}{_QUER_ANTES}|^\W*afinal{_SEP}(?:quero|queria|levo)) (?P<n>{_N[1:]}{_DEPOIS_DE_CORRIGIR}"
)
#: Com dois numeros nao se adivinha qual: pergunta-se.
_CORRIGE_COM_DOIS: Final = re.compile(
    rf"{_ANTES_DE_CORRIGIR}(?:(?:{_E_O_TOTAL}|{_MUDA_PARA}|{_QUER_ANTES}) {_N} ou {_N}"
    rf"|em vez d[aeo]s? {_N}{_SEP}(?:(?:quero|queria|sao|poe|muda para|antes){_SEP})*{_N}"
    rf"|(?:quero|queria|sao|poe) {_N} em vez d[aeo]s? {_N}){_DEPOIS_DE_CORRIGIR}"
)
#: «Muda para 42» tanto pode ser o tamanho. *Proposta*.
_MUITAS_PARA_MUDAR: Final = 20


def corrige_a_quantidade(texto: str) -> Leitura | None:
    """O novo numero de unidades, se a mensagem **so** corrige o de antes, sem dizer o artigo; `None` se nao (KAM-674).

    >>> [corrige_a_quantidade(t) for t in ("afinal são 3", "muda para três", "quero 3", "passa às 3")]
    [Leitura(valor=3, duvida=False, acima=False), Leitura(valor=3, duvida=False, acima=False), None, None]
    """
    if "?" in texto:
        return None
    dito = re.sub(r"\s+", " ", _normalizar(texto))
    if _CORRIGE_COM_DOIS.match(dito):
        return POR_PERGUNTAR
    casa = _CORRIGE_TUDO.match(dito) or _CORRIGE_O_QUE_QUER.match(dito)
    if casa is None:
        return None
    lida = ler_quantidade(casa["n"], resposta=True)
    if lida.valor is not None and lida.valor > _MUITAS_PARA_MUDAR and casa.groupdict().get("muda"):
        return POR_PERGUNTAR
    return None if lida == SEM_QUANTIDADE else lida


def comeca_por_quantidade(texto: str, *, com_carrinho: bool = False) -> bool:
    """Se uma das mensagens **abre** com a quantidade: «200 camisas», «duas da azul».

    O «uma» nao conta: «uma pergunta» nao e um pedido, e «uma camisa» le-se pelo verbo. Conta
    depois de um «e» ou de um «mais», com um carrinho aberto (KAM-639): «e um cabo usb» junta-se ao que ja se pediu.
    """
    for linha in texto.split("\n"):
        palavras = [p for p in _palavras(_normalizar(linha)) if p not in ("|", "\n")]
        junta = False
        while palavras and palavras[0] in (_ABERTURA | _JUNTA if com_carrinho else _ABERTURA):
            junta = palavras.pop(0) in _JUNTA and com_carrinho
        abre = bool(palavras) and (
            palavras[0].isdigit()
            or re.fullmatch(r"x\d+", palavras[0]) is not None
            or (palavras[0] in PALAVRAS_DE_QUANTIDADE - {"um", "uma", "e"})
            or (palavras[0] in ("um", "uma") and palavras[1:2] and (junta or palavras[1] in _GRUPOS))
        )
        # Curta: «200 camisas azuis para amanha» pede; uma frase mais longa conta outra coisa.
        if abre and len(palavras) <= 8:
            if junta and palavras[0] in ("um", "uma"):
                if palavras[1] not in _UM_QUE_NAO_E_ARTIGO:
                    return True
                continue
            leitura = ler_quantidade(" ".join(palavras) if junta else linha)
            if leitura.valor is not None or leitura.acima:
                return True
    return False


__all__ = [
    "ACIMA_DO_MAXIMO",
    "Leitura",
    "PALAVRAS_DE_QUANTIDADE",
    "POR_PERGUNTAR",
    "SEM_QUANTIDADE",
    "comeca_por_quantidade",
    "corrige_a_quantidade",
    "UNIDADES_DE_VENDA",
    "ler_quantidade",
    "nucleo_do_nome",
    "palavras_soltas",
]
