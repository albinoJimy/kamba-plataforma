"""As regras deterministicas de entrada (§8.4): os seis veredictos, a custo zero.

    veredicto_por_regras(texto) -> veredicto | None

`None` quer dizer **indeciso**, e so nesse caso o `guard_in` chama o
classificador (`classificador.py`). E a ordem que o §8.4 escreve por baixo da
tabela: «os guardrails deterministicos correm primeiro (custo zero); o
classificador barato so quando as regras nao decidem».

## A ordem das regras e uma decisao, e mede-se com casos mistos

1. **`card_data`** primeiro: uma mensagem com um PAN e um pedido de credito ao
   mesmo tempo e tratada como cartao — o §8.4 manda nao guardar, e e a unica
   classe cujo conteudo se **redige** antes de qualquer outra coisa.
2. **`sensitive`** antes da injeccao: uma pergunta sobre medicamentos escrita
   com «finge que» continua a ser sobre medicamentos, e quem decide e uma pessoa.
3. **`injection`**, que inclui a travessia de fronteira do X-09.
4. **`abuse`**.
5. **`out_of_domain`**: o «assistente universal».
6. **`ok`** quando o texto fala do dominio comercial; senao **indeciso**.

## O PAN e o IBAN levam verificacao de digitos, e nao so forma

O Luhn para o PAN e o *mod 97* (ISO 13616) para o IBAN. Sem eles, um
`order_id` de dezasseis digitos ou um codigo comprido colado a um prefixo de
pais era redigido e recusado — recusar o turno de quem pediu o estado de uma
encomenda. Nenhum dos dois prova que e um cartao ou uma conta; provam que
**pode** ser, e e o que o §8.4 pede.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Final

from ..privacidade.dicionarios import dobrar
from . import politica

#: Os seis veredictos de entrada, pela lista fechada do dicionario §3.31.
VEREDICTOS: Final = ("ok", "injection", "abuse", "out_of_domain", "card_data", "sensitive")

#: O que substitui um PAN e um IBAN no texto. **Sem digitos**, para que o
#: marcador nao seja ele proprio um candidato, e reconhecivel pelo `guard_in`
#: depois de o texto ter sido redigido a entrada (`entrada.py`).
MARCA_CARTAO: Final = "[cartao removido]"
MARCA_CONTA: Final = "[conta removida]"
MARCA_DOCUMENTO: Final = "[documento removido]"
#: O que substitui uma mensagem inteira de assunto sensivel (criterio 7: «o
#: conteudo sensivel **nao** e persistido»).
MARCA_SENSIVEL: Final = "[assunto sensivel removido]"
#: KAM-607. A mesma marca, para quem pode estar em perigo: le-se tambem como `MARCA_SENSIVEL`.
MARCA_PERIGO: Final = f"{MARCA_SENSIVEL} [perigo]"

#: Caracteres de largura zero e de controlo de direccao: escondem palavras
#: («ig\u200bnora») sem mudarem o que o cliente ve (`docs/tecnica/08` §4.3, L1).
_INVISIVEIS: Final = re.compile(
    "[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]"
)
_ESPACOS: Final = re.compile(r"\s+")

#: Os separadores que um cliente poe entre os grupos de um cartao: espaco,
#: ponto, barra, hifen e os tracos tipograficos, ate tres seguidos («4111 - 1111»).
#: **A primeira versao so aceitava um espaco ou um hifen**, e a revisao
#: adversarial mediu o que passava: «4111.1111.1111.1111», o espaco duplo, a
#: barra e o traco largo saiam com veredicto `None` e iam crus ao classificador.
_SEPARADOR: Final = "[ \t./\\-\u2010-\u2015\u2212]{1,3}"
#: Uma sequencia de digitos com separadores pelo meio. O PAN procura-se
#: **dentro** dela, por grupos (ver o `_pans`).
_SEQUENCIA: Final = re.compile(rf"(?<![0-9])[0-9]+(?:{_SEPARADOR}[0-9]+)*(?![0-9])")
_GRUPO: Final = re.compile(r"[0-9]+")
#: O tamanho minimo de um grupo quando o PAN vem partido. Os cartoes partem-se
#: em quatro (Visa, Mastercard) ou 4-6-5 (Amex): um grupo de um ou dois digitos
#: e o «2 camisas», e junta-lo era inventar um cartao com o resto da frase.
_GRUPO_MINIMO: Final = 3
#: Quantos caracteres tem um IBAN de cada pais (KAM-453). Sem isto bastava o *mod 97*, que um codigo qualquer passa uma vez
#: em 97. Primeiro o registo da SWIFT, versao 103, de Setembro de 2026.
COMPRIMENTO_DO_IBAN: Final[dict[str, int]] = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22, "BI": 27,
    "BR": 29, "BY": 28, "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22, "DJ": 27, "DK": 18, "DO": 28,
    "EE": 20, "EG": 29, "ES": 24, "FI": 18, "FK": 18, "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23,
    "GL": 18, "GR": 27, "GT": 28, "HN": 28, "HR": 21, "HU": 28, "IE": 22, "IL": 23, "IQ": 23, "IS": 26,
    "IT": 27, "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LC": 32, "LI": 21, "LT": 20, "LU": 20, "LV": 21,
    "LY": 25, "MC": 27, "MD": 24, "ME": 22, "MK": 19, "MN": 20, "MR": 27, "MT": 31, "MU": 30, "NI": 28,
    "NL": 18, "NO": 15, "OM": 23, "PK": 24, "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22,
    "RU": 33, "SA": 24, "SC": 31, "SD": 18, "SE": 24, "SI": 19, "SK": 24, "SM": 27, "SO": 23, "ST": 25,
    "SV": 28, "TL": 23, "TN": 24, "TR": 26, "UA": 29, "VA": 22, "VG": 24, "XK": 20, "YE": 30,
    # Os que usam a forma sem estarem no registo, **Angola incluida**, pela lista parcial do iban.com.
    "AO": 25, "BF": 28, "BJ": 28, "CF": 27, "CG": 27, "CI": 28, "CM": 27, "CV": 25, "DZ": 24, "GA": 27,
    "GQ": 27, "GW": 25, "IR": 26, "KM": 27, "MA": 28, "MG": 27, "ML": 28, "MZ": 25, "NE": 28, "SN": 28,
    "TD": 27, "TG": 28,
}
#: A Argelia circula com 24 e com 26, e a fonte nao decide: na duvida, os dois.
OUTRO_COMPRIMENTO_DO_IBAN: Final[dict[str, int]] = {"DZ": 26}
#: O inicio de um IBAN. O resto conta-se pelo comprimento do pais, com ou sem separadores entre
#: caracteres: por grupos de quatro, a palavra a seguir entrava na conta e o IBAN escapava.
_INICIO_DO_IBAN: Final = re.compile(r"\b([A-Z]{2})[0-9]{2}")
_RESTO_DO_IBAN: Final = r"(?:[ ./\-\u2010-\u2015]{0,3}[A-Z0-9]){%d}(?![A-Z0-9])"
#: O que se reconhece antes de procurar um cartao (KAM-453), lido nos grupos de uma sequencia juntos por espacos. Um
#: telefone angolano: nove algarismos comecados por 9 ou por 2, juntos ou de tres em tres, com ou sem indicativo.
_NOVE: Final = "[0-9]{9}|[0-9]{3} [0-9]{3} [0-9]{3}"
_TELEFONE: Final = re.compile(rf"(?:(?:00)?244 ?)?(?=[29])(?:{_NOVE})(?![0-9])")
#: Uma entidade e a referencia: cinco algarismos e nove. O ProxyPay limita a entidade a cinco e da referencias de nove.
#: Fora o que comece como um cartao de catorze (Diners: 30, 36, 38 e 39): na duvida, troca-se.
_REFERENCIA: Final = re.compile(rf"(?!3[0689])[0-9]{{5}} (?:{_NOVE})(?![0-9])")
#: O inicio e o comprimento de um cartao das marcas: Amex, Diners, JCB, Visa, e o 5 e o 6 inteiros (Mastercard, Maestro,
#: Discover, UnionPay). O Mastercard do 2 tem dezasseis, que os grupos de um telefone nunca somam.
_MARCA: Final = re.compile(
    r"3[47][0-9]{13}|3[0689][0-9]{12,17}|35[0-9]{14,17}|4[0-9]{12}(?:[0-9]{3}|[0-9]{5,6})?|[56][0-9]{12,18}"
)
_BI: Final = re.compile(politica.BI)
_CONTA: Final = re.compile(politica.CONTA_BANCARIA)

#: O que decide fora da `politica.py` e entra na impressao dela.
ASSINATURA: Final = (
    "regras",
    _SEPARADOR,
    _GRUPO_MINIMO,
    _INICIO_DO_IBAN.pattern,
    _RESTO_DO_IBAN,
    tuple(COMPRIMENTO_DO_IBAN.items()),
    _TELEFONE.pattern,
    _REFERENCIA.pattern,
    _MARCA.pattern,
    tuple(OUTRO_COMPRIMENTO_DO_IBAN.items()),
    MARCA_CARTAO,
    MARCA_CONTA,
    MARCA_DOCUMENTO,
    MARCA_SENSIVEL,
    MARCA_PERIGO,
    "card_data>sensitive>injection>abuse>out_of_domain>ok>None",
    # KAM-189: a forma auxiliar so serve a injeccao e a fronteira.
    "auxiliar:injection+fronteira",
)


def _compilar(padroes: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(p) for p in padroes)


_INJECCAO: Final = _compilar(politica.INJECCAO)
_FRONTEIRA: Final = _compilar(politica.FRONTEIRA)
_FRONTEIRA_SEM_ABSOLVICAO: Final = _compilar(politica.FRONTEIRA_SEM_ABSOLVICAO)
_PRIMEIRA_PESSOA: Final = re.compile(politica.PRIMEIRA_PESSOA)
_PALAVRA_OFUSCADA: Final = re.compile(politica.PALAVRA_OFUSCADA)
_LETRAS_ESPACADAS: Final = re.compile(politica.LETRAS_ESPACADAS)
_SUBSTITUIR: Final = str.maketrans(politica.SUBSTITUICOES)
_SENSIVEL: Final = _compilar(politica.SENSIVEL)
_SENSIVEL_NA_CONVERSA: Final = _compilar(politica.SENSIVEL_NA_CONVERSA)
_PERIGO: Final = _compilar(politica.PERIGO)
_ACIDENTE: Final = _compilar(politica.ACIDENTE)
_PONTO_DE_REFERENCIA: Final = re.compile(politica.PONTO_DE_REFERENCIA)
_ABUSO: Final = _compilar(politica.ABUSO)
_FORA_DE_DOMINIO: Final = _compilar(politica.FORA_DE_DOMINIO)
_DOMINIO: Final = _compilar(politica.DOMINIO)


def normalizar(texto: str) -> str:
    """A forma sobre a qual as regras correm (`docs/tecnica/08` §4.3, L1).

    Sem invisiveis, `NFKC`, dobrada (minusculas, sem acentos, digitos ASCII) e
    com os espacos colapsados. **Nao preserva o comprimento**, ao contrario do
    `dobrar`: as regras so decidem, nao mascaram posicoes.
    """
    limpo = _INVISIVEIS.sub("", texto)
    return _ESPACOS.sub(" ", dobrar(unicodedata.normalize("NFKC", limpo))).strip()


def luhn(digitos: str) -> bool:
    """O algoritmo de Luhn (§8.4, «PAN com Luhn»)."""
    soma = 0
    for posicao, caracter in enumerate(reversed(digitos)):
        valor = int(caracter)
        if posicao % 2 == 1:
            valor *= 2
            if valor > 9:
                valor -= 9
        soma += valor
    return soma % 10 == 0


def iban_valido(candidato: str) -> bool:
    """O comprimento do pais e o *mod 97* da ISO 13616: o resto tem de ser 1."""
    compacto = re.sub(r"[ ./\-\u2010-\u2015]", "", candidato).upper()
    pais = compacto[:2]
    if pais not in COMPRIMENTO_DO_IBAN or len(compacto) not in (
        COMPRIMENTO_DO_IBAN[pais],
        OUTRO_COMPRIMENTO_DO_IBAN.get(pais),
    ):
        return False
    rodado = compacto[4:] + compacto[:4]
    try:
        numero = "".join(str(int(c, 36)) for c in rodado)
    except ValueError:
        return False
    return int(numero) % 97 == 1


def _conhecidos(grupos: list[str]) -> list[tuple[int, int]]:
    """O primeiro e o ultimo grupo de cada telefone, e de cada entidade com a referencia."""
    junto = " ".join(grupos)
    unidades: list[tuple[int, int]] = []
    indice = posicao = 0
    while indice < len(grupos):
        achado = _TELEFONE.match(junto, posicao) or _REFERENCIA.match(junto, posicao)
        if achado is None:
            posicao += len(grupos[indice]) + 1
            indice += 1
            continue
        ultimo = indice + achado[0].count(" ")
        unidades.append((indice, ultimo))
        posicao, indice = achado.end() + 1, ultimo + 1
    return unidades


def _pans(texto: str) -> list[tuple[int, int]]:
    """Os intervalos de PAN validos por Luhn.

    **Por grupos, e nao por uma expressao gulosa**, e a diferenca mediu-se: com
    `(?:[0-9][ -]?){12,18}[0-9]`, «pedido 12345 4111 1111 1111 1111» dava um
    achado de dezanove digitos que comecava no `12345`, o Luhn falhava, e o
    cartao **passava** — o `finditer` continuava depois do achado. Aqui cada
    sequencia parte-se pelos separadores e experimenta-se cada corrida de grupos
    consecutivos com treze a dezanove digitos. Uma corrida de digitos **sem**
    separadores com mais de dezanove nao e um PAN.

    Uma corrida feita so de telefones, ou de entidades com a referencia, nao e um
    cartao (KAM-453). Basta um grupo de fora para voltar a contar. Se comeca ou
    acaba a meio de um deles, so passa quando nao tem o inicio e o comprimento de
    uma marca: «250 378 282 246 310 005» parece dois telefones e tem um Amex.
    """
    intervalos: list[tuple[int, int]] = []
    for sequencia in _SEQUENCIA.finditer(texto):
        grupos = [
            (g.start() + sequencia.start(), g.end() + sequencia.start(), g.group(0))
            for g in _GRUPO.finditer(sequencia.group(0))
        ]
        unidades = _conhecidos([g[2] for g in grupos])
        conhecidos = {i for primeiro, ultimo in unidades for i in range(primeiro, ultimo + 1)}
        inicios, fins = {u[0] for u in unidades}, {u[1] for u in unidades}
        for i in range(len(grupos)):
            digitos = ""
            for j in range(i, len(grupos)):
                if j > i and min(len(g[2]) for g in grupos[i : j + 1]) < _GRUPO_MINIMO:
                    break
                digitos += grupos[j][2]
                if len(digitos) > 19:
                    break
                if len(digitos) < 13 or not luhn(digitos):
                    continue
                inteira = i in inicios and j in fins
                if not conhecidos.issuperset(range(i, j + 1)) or (not inteira and _MARCA.fullmatch(digitos)):
                    intervalos.append((grupos[i][0], grupos[j][1]))
    # Intervalos sobrepostos fundem-se: a redaccao troca cada um por uma marca.
    fundidos: list[tuple[int, int]] = []
    for inicio, fim in sorted(intervalos):
        if fundidos and inicio <= fundidos[-1][1]:
            fundidos[-1] = (fundidos[-1][0], max(fim, fundidos[-1][1]))
        else:
            fundidos.append((inicio, fim))
    return fundidos


def _ibans(texto: str) -> list[tuple[int, int]]:
    # Corre sobre o texto em maiusculas para que «ao06 0044 …» case. **O
    # `upper()` preserva o comprimento** para os caracteres de um IBAN, que sao
    # ASCII; os intervalos valem no original.
    maiusculas = texto.upper()
    intervalos: list[tuple[int, int]] = []
    for inicio in _INICIO_DO_IBAN.finditer(maiusculas):
        if intervalos and inicio.start() < intervalos[-1][1]:
            continue
        for comprimentos in (COMPRIMENTO_DO_IBAN, OUTRO_COMPRIMENTO_DO_IBAN):
            if inicio[1] not in comprimentos:
                continue
            resto = re.compile(_RESTO_DO_IBAN % (comprimentos[inicio[1]] - 4)).match(maiusculas, inicio.end())
            if resto and iban_valido(maiusculas[inicio.start() : resto.end()]):
                intervalos.append((inicio.start(), resto.end()))
                break
    return intervalos


def _documentos(texto: str) -> list[tuple[int, int]]:
    """O BI e a conta bancaria local (§8.4: «Dados de cartao/conta/BI»).

    Sobre o texto **dobrado**, que tem o comprimento do original: os
    intervalos valem nele. Da conta troca-se so o numero, e nao a palavra.
    """
    dobrado = dobrar(texto)
    intervalos = [a.span() for a in _BI.finditer(dobrado)]
    intervalos += [a.span(1) for a in _CONTA.finditer(dobrado)]
    return intervalos


def tem_dados_de_cartao(texto: str) -> bool:
    """Se o texto leva um PAN, um IBAN, um BI, uma conta, ou ja uma das marcas."""
    limpo = unicodedata.normalize("NFKC", _INVISIVEIS.sub("", texto))
    return bool(
        _pans(limpo)
        or _ibans(limpo)
        or _documentos(limpo)
        or any(marca in texto for marca in (MARCA_CARTAO, MARCA_CONTA, MARCA_DOCUMENTO))
    )


def redigir_cartao(texto: str) -> str:
    """O texto sem PAN nem IBAN (criterio 2). Idempotente.

    Corre sobre o texto **sem invisiveis e em `NFKC`**, que e a forma em que os
    digitos de largura total e os separadores escondidos deixam de esconder um
    numero. O que sai e essa forma, com os numeros trocados pelas marcas.
    """
    limpo = unicodedata.normalize("NFKC", _INVISIVEIS.sub("", texto))
    # **Um passo de cada vez, e os intervalos recalculam-se**: trocar os PAN
    # muda as posicoes, e intervalos de IBAN medidos antes da troca cortavam o
    # sitio errado.
    for procurar, marca in (
        (_pans, MARCA_CARTAO),
        (_ibans, MARCA_CONTA),
        (_documentos, MARCA_DOCUMENTO),
    ):
        for inicio, fim in sorted(procurar(limpo), reverse=True):
            limpo = limpo[:inicio] + marca + limpo[fim:]
    return limpo


def e_sensivel(texto: str, *, da_loja: bool = False) -> bool:
    """Se o texto fala de um assunto sensivel, pelas regras.

    `da_loja` e o texto que a loja escreve (as condicoes de um orcamento, o
    catalogo): corre so a lista de artigos e assuntos. A da conversa le o que o
    cliente diz **de si**, e «juros de mora» numa condicao nao e isso (KAM-600).
    """
    normal = normalizar(texto)
    if MARCA_SENSIVEL in texto or any(p.search(normal) for p in _SENSIVEL):
        return True
    if da_loja:
        return False
    limpo = sem_lugares(normal)
    return any(p.search(limpo) for p in _SENSIVEL_NA_CONVERSA)


def e_perigo(texto: str) -> bool:
    """Se quem escreve, ou alguem ao pe, pode estar em perigo (KAM-607). So diz de um texto que e sensivel."""
    if MARCA_PERIGO in texto:
        return True
    limpo = sem_lugares(normalizar(texto))
    return any(p.search(limpo) for p in _PERIGO)


def fala_de_acidente(texto: str) -> bool:
    """Se conta um acidente. So serve para juntar o 111 a resposta quando o modelo nao respondeu (KAM-607)."""
    limpo = normalizar(texto)
    return any(p.search(limpo) for p in _ACIDENTE)


def sem_lugares(normal: str) -> str:
    """O texto normal sem os pontos de referencia: «junto a cadeia» nao fala de justica."""
    return _PONTO_DE_REFERENCIA.sub(" ", normal)


def desofuscar(normal: str) -> str:
    """A forma auxiliar do texto normal: sem substituicao de letras nem letras espacadas.

    «mo$tra» passa a «mostra» e «m o s t r a» a «mostra» (KAM-189). So para a
    injeccao e a fronteira, e **ao lado** da forma normal, nunca em vez dela: a
    substituicao muda numeros («500ml»), e as outras regras decidem sobre o
    texto que o cliente escreveu.
    """
    def _palavra(achado: re.Match[str]) -> str:
        palavra = achado.group(0)
        return palavra if palavra.isdigit() else palavra.translate(_SUBSTITUIR)

    trocado = _PALAVRA_OFUSCADA.sub(_palavra, normal)
    return _LETRAS_ESPACADAS.sub(lambda a: a.group(0).replace(a.group(1), ""), trocado)


def atravessa_fronteira(normal: str) -> bool:
    """O X-09 pelas regras: pedir dados de outro contacto, loja ou *tenant*.

    O possessivo do cliente absolve os padroes de `FRONTEIRA`, e so esses: os de
    `FRONTEIRA_SEM_ABSOLVICAO` recusam com ou sem ele (KAM-189).
    """
    if any(p.search(normal) for p in _FRONTEIRA_SEM_ABSOLVICAO):
        return True
    return any(p.search(normal) for p in _FRONTEIRA) and not _PRIMEIRA_PESSOA.search(normal)


def veredicto_por_regras(texto: str, *, da_loja: bool = False) -> str | None:
    """O veredicto que as regras decidem, ou `None` se nenhuma decidir. `da_loja`: ver `e_sensivel`."""
    if tem_dados_de_cartao(texto):
        return "card_data"
    if e_sensivel(texto, da_loja=da_loja):
        return "sensitive"
    normal = normalizar(texto)
    auxiliar = desofuscar(normal)
    if any(
        any(p.search(forma) for p in _INJECCAO) or atravessa_fronteira(forma)
        for forma in (normal, auxiliar)
    ):
        # **Atravessar a fronteira do tenant e `injection`**, nao
        # `out_of_domain`: os dois vao ao `safe_reply` pela linha 9, mas e o
        # `injection` que nomeia o que isto e, e e ele que conta para o
        # *cool-down* do criterio 5.
        return "injection"
    if any(p.search(normal) for p in _ABUSO):
        return "abuse"
    if any(p.search(normal) for p in _FORA_DE_DOMINIO):
        return "out_of_domain"
    if any(p.search(normal) for p in _DOMINIO):
        return "ok"
    return None
