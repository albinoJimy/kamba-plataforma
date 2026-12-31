"""O detector local: regras, dicionarios e contexto. **Sem chamada externa.**

O bloco do KAM-112 di-lo pelo nome, e a razao e circular de um modo que vale
escrever: «um detector que chamasse um LLM externo seria ele proprio a
transferencia a evitar». Nao ha aqui rede, nao ha modelo, nao ha servico — ha
expressoes regulares, tres dicionarios e padroes de contexto.

## A ordem das estacoes, que e o desenho inteiro

```text
1. dobrar          minusculas, sem acentos, digitos Unicode -> ASCII
                   (comprimento preservado: os indices valem no original)
2. reclamar        os intervalos de numeros de negocio (negocio.py)
3. detectar        por tipo, do mais especifico para o menos
4. recusar         todo o achado que toque um intervalo reclamado
```

O passo 4 e o criterio 4, e e a unica razao por que «0 precos alterados» e uma
propriedade e nao um resultado. O passo 3 e o criterio 2.

**A ordem dentro do passo 3 importa, e e por especificidade:** o e-mail antes do
telefone (um e-mail pode conter nove digitos), o BSUID antes do `sku`, o telefone
antes da morada, e os nomes proprios **em ultimo**, porque sao o tipo com mais
falsos positivos e porque um nome que ja esta dentro de um achado anterior nao se
volta a contar. Cada achado aceite reclama o seu intervalo para os seguintes,
exactamente como o `negocio.py` reclama para todos.

## Os dois limiares nao sao do mesmo tamanho, e a assimetria e real

O criterio 3 pede recall >= 99% em telefone, BSUID, e-mail e NIF, e >= 90% em
moradas e nomes. Os quatro primeiros tem **forma**: um telefone angolano e nove
digitos que comecam por 9, um e-mail tem um `@`, um BSUID tem o prefixo. Os dois
ultimos tem **dicionario e contexto**, e um dicionario escrito a mao nao e uma
forma — um bairro que nao esteja na lista escapa, e um nome proprio sem contexto
de pessoa fica. Os dois limiares sao ***propostas*** do bloco e os dois se medem;
o que esta aqui explica porque e que nao se esperaria que fossem iguais.

## O NIF tem padrao desde o KAM-394, e e INDICIO

`docs/tecnica/08` nao define o formato, e ate ao KAM-394 o detector nascia sem ele. A
conversa passou a pedir o NIF a quem compra numa loja que o exige, e um numero que se pede
nao pode ir em claro para o modelo. As duas formas do `PADRAO_DE_NIF` vem de fontes
secundarias (ver `docs/minimizacao.md` §5). Falta a fonte primaria, a AGT; quem a tiver
corrige o padrao num sitio so. Continua a ser parametro: `None` desliga-o.
"""

from __future__ import annotations

import dataclasses
import re
from typing import Final

from . import formas as formas_mod
from . import negocio
from .dicionarios import (
    APELIDOS,
    CONTEXTO_DE_LOCAL,
    CONTEXTO_DE_PESSOA_FORTE,
    CONTEXTO_DE_PESSOA_FRACO,
    DIGITOS_POR_EXTENSO,
    LOCAIS,
    NOMES_PROPRIOS,
    dobrar,
)

#: Os tipos: os seis do criterio 2 e os quatro do KAM-600. O nome do tipo e a raiz do token
#: (`TELEFONE` -> `TELEFONE_1`) e e **etiqueta de `pii_masked_total`**, pelo que
#: cada um tem de casar a gramatica de etiqueta em minusculas
#: (`^[a-z][a-z0-9_]{1,62}$`). Ha um teste que o verifica.
TELEFONE: Final = "TELEFONE"
BSUID: Final = "BSUID"
EMAIL: Final = "EMAIL"
NIF: Final = "NIF"
MORADA: Final = "MORADA"
PESSOA: Final = "PESSOA"
#: Os quatro do KAM-600: o §8.4 pede minimizacao de dados pessoais e nao de seis
#: formas. `DOCUMENTO` e o passaporte, a cedula, a carta e a matricula.
DOCUMENTO: Final = "DOCUMENTO"
CONTA: Final = "CONTA"
NASCIMENTO: Final = "NASCIMENTO"
REDE: Final = "REDE"

#: Lista **fechada**, pela ordem de deteccao (ver a nota do modulo).
TIPOS: Final = (EMAIL, BSUID, NIF, TELEFONE, MORADA, PESSOA, DOCUMENTO, CONTA, NASCIMENTO, REDE)

#: Os tipos com limiar de 99% (criterio 3): tem **forma**, nao dicionario.
TIPOS_DE_FORMA: Final = (TELEFONE, BSUID, EMAIL, NIF, DOCUMENTO, CONTA, NASCIMENTO, REDE)
#: Os tipos com limiar de 90% (criterio 3): dependem de dicionario e contexto.
TIPOS_DE_DICIONARIO: Final = (MORADA, PESSOA)

#: Um e-mail. Deliberadamente **mais largo** do que a RFC: o que custa aqui e
#: nao apanhar um e-mail, e um falso positivo sobre algo com `@` no meio de
#: texto comercial e improvavel e inofensivo (vira `EMAIL_1`).
EMAIL_PADRAO: Final = re.compile(
    r"[a-z0-9!#$%&'*+/=?^_`{|}~.\-]+@[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9\-]*[a-z0-9])?)+"
)

#: Um BSUID na forma que a Meta **documenta**: duas letras, ponto, e
#: alfanumericos.
#:
#: **O codigo deste repositorio nao impoe essa forma, e a diferenca medi-la e
#: obrigatorio.** O `packages/core-ts/src/identity/cripto.ts` aceita
#: `^[\x21-\x7e]{1,256}$` — qualquer ASCII imprimivel — e di-lo por escrito
#: («nao se exige essa forma exacta, para que uma alteracao do formato pela Meta
#: nao se torne em mensagens recusadas»). Um detector com essa forma casava
#: **todo o texto** e era inutil.
#:
#: Logo detecta-se a forma documentada, que e a que um cliente poderia colar
#: numa mensagem. E detectam-se **duas letras quaisquer** e nao so `PT.`: o
#: criterio 2 escreve `PT.…` e as *fixtures* deste repositorio usam `AO.`
#: (`packages/core-ts/tests/identity.cripto.test.ts`), que e Angola. Fixar `PT.`
#: era nao detectar o prefixo que o proprio repositorio usa nos seus exemplos.
#:
#: Estado: INDICIO. A forma documentada vem de
#: `docs/tecnica/evidencia/E1_Meta_WhatsApp.md` §3 (CONFIRMADO para `PT.` + ate
#: 128 alfanumericos); que `AO.` seja a forma angolana e inferencia nossa a
#: partir das *fixtures*, nao fonte primaria.
BSUID_PADRAO: Final = re.compile(r"\b[a-z]{2}\.[a-z0-9]{6,128}\b")

#: O NIF de um cidadao angolano: o numero do bilhete de identidade, nove algarismos, duas letras e
#: tres algarismos. As letras no meio tornam-no inequivoco, e decide-se **antes** do
#: `negocio.reclamar`: «factura 005 417 032 LA 041» perdia os algarismos para o contexto da factura.
NIF_DE_PESSOA: Final = re.compile(
    r"(?<![0-9a-z])[0-9]{3}[ .\-]?[0-9]{3}[ .\-]?[0-9]{3}[ .\-]?[a-z]{2}[ .\-]?[0-9]{3}(?![0-9a-z])"
)

#: Dez algarismos, seguidos ou em grupos, com quem os nomeia antes e sem moeda depois. Tambem
#: antes do `reclamar`, pela mesma razao. Sem marcador, os grupos nao contam: «100 200 3000» sao tres
#: numeros.
_NIF_NOMEADO: Final = re.compile(
    r"(?<![a-z])(?:nif|contribuinte|fiscal|facturas?|faturas?)\b(?:(?!total|valor)[^0-9]){0,40}?"
    r"(?P<nif>[0-9]{10}|[0-9]{4}[ .\-][0-9]{3}[ .\-][0-9]{3}|[0-9]{3}[ .\-][0-9]{3}[ .\-][0-9]{4})"
    r"(?![0-9a-z])(?!\s*(?:kz|akz|aoa|kwanza|usd|eur|[$€]))"
)

#: O padrao do NIF: dez algarismos seguidos, ou a forma do bilhete. INDICIO
#: (`docs/minimizacao.md` §5). As mesmas formas do `services/com/src/clientes/contrato.ts`, que as
#: guarda.
PADRAO_DE_NIF: Final = re.compile(rf"(?<![0-9a-z])[0-9]{{10}}(?![0-9a-z])|{NIF_DE_PESSOA.pattern}")

#: O que vem antes de um numero de dez algarismos que nao e um NIF.
_NAO_E_NIF: Final = ("sku", "encomenda", "pedido", "codigo", "artigo", "ref")

#: Os prefixos internacionais de Angola que um cliente escreve.
#: `244` sozinho entra tambem: «244 912 345 678» aparece.
_PREFIXO: Final = r"(?:\+\s*244|00\s*244|\b244)"
#: Os separadores que um cliente poe entre os digitos: espaco, ponto, hifen.
_SEP: Final = r"[\s.\-]?"

#: Um movel angolano, em todas as formas do criterio 2.
#:
#: As formas que isto casa, e cada uma esta no corpus:
#:
#:     +244 912 345 678     00244912345678     244-912-345-678
#:     912345678            912 345 678        912.345.678
#:     912-345-678          +244912345678      ٩١٢٣٤٥٦٧٨ (pelo `dobrar`)
#:
#: **Exige-se que o numero local comece por `9`**, que e o movel angolano — e e o
#: que o `packages/core-ts/src/eventos/pii.ts` ja fixa (`\+?244 ?9[0-9]{8}`).
#: Um fixo `+244 222 …` **nao** e detectado: nao esta no criterio 2 e esta
#: declarado como LIMITE no corpus, com a sua linha.
#:
#: **As guardas dos extremos nao sao `\b`**, e tinham de nao ser: um `\b` depois
#: do ultimo digito nao impede que o achado comece a meio de um numero mais
#: longo. O que se exige e que nao haja digito **imediatamente** antes nem
#: depois, para que um numero de catorze digitos nao doe nove e sobre cinco.
TELEFONE_PADRAO: Final = re.compile(
    rf"(?<![0-9])(?:{_PREFIXO}{_SEP})?9(?:{_SEP}[0-9]){{8}}(?![0-9])"
)

#: Um movel ditado por extenso. O criterio 2 nomeia-o («por extenso»).
#:
#: Casa nove ou mais palavras de digito seguidas, separadas por espacos, virgulas
#: ou «e». **Nove e nao menos**, porque menos de nove palavras de digito nao e um
#: telefone e «dois tres» aparece em texto comercial a toda a hora.
_PALAVRA_DE_DIGITO: Final = "|".join(sorted(DIGITOS_POR_EXTENSO, key=len, reverse=True))
TELEFONE_POR_EXTENSO: Final = re.compile(
    rf"\b(?:{_PALAVRA_DE_DIGITO})(?:(?:[\s,]+(?:e[\s,]+)?)(?:{_PALAVRA_DE_DIGITO})){{8,}}\b"
)


@dataclasses.dataclass(frozen=True, slots=True)
class Achado:
    """Um pedaco de PII encontrado: onde esta, que tipo e, e o que diz.

    **O `valor` e o texto original do intervalo, e nunca sai deste processo.**
    Vai para o mapa (que vive no estado do *thread*) e e o que permite a
    re-identificacao do criterio 6. Nao entra em metrica, log, *trace* ou evento —
    o `pii_masked_total` leva **o tipo** e mais nada, e e o criterio
    «metricas sem valores» do bloco.
    """

    inicio: int
    fim: int
    tipo: str
    valor: str


def _aceitar(
    achados: list[Achado],
    reclamados: tuple[negocio.Intervalo, ...],
    inicio: int,
    fim: int,
) -> bool:
    """Este intervalo pode virar achado?

    Duas recusas, e as duas sao barreiras e nao optimizacoes:

    * toca um intervalo de negocio -> **criterio 4**, nunca se mascara;
    * toca um achado ja aceite -> o mesmo texto nao se mascara duas vezes, e um
      achado de um tipo mais especifico ganha ao de um tipo mais largo (e por
      isso que a ordem dos `TIPOS` e por especificidade).
    """
    if negocio.reclamado(reclamados, inicio, fim):
        return False
    return not any(inicio < a.fim and fim > a.inicio for a in achados)


def _por_expressao(
    dobrado: str,
    original: str,
    expressao: re.Pattern[str],
    tipo: str,
    achados: list[Achado],
    reclamados: tuple[negocio.Intervalo, ...],
) -> None:
    for encontrado in expressao.finditer(dobrado):
        inicio, fim = encontrado.start(), encontrado.end()
        # Um achado que acabe em separador («912 345 678 ») apara-se: mascarar o
        # espaco a seguir mudava o texto sem necessidade e tornava a reposicao do
        # criterio «o mapa repoe o original» falsa por um caracter.
        while fim > inicio and dobrado[fim - 1] in " .-,":
            fim -= 1
        while inicio < fim and dobrado[inicio] in " .-,":
            inicio += 1
        if inicio < fim and _aceitar(achados, reclamados, inicio, fim):
            achados.append(Achado(inicio, fim, tipo, original[inicio:fim]))


def _contexto_antes(dobrado: str, inicio: int, gatilhos: tuple[str, ...]) -> bool:
    """Algum gatilho aparece imediatamente antes de `inicio`?

    Olha-se para uma janela curta a esquerda e nao para o texto inteiro: «fala
    com o Joao» tem o gatilho ao lado, e uma mensagem que diga «fala com o
    colega» no inicio e mencione «Benfica» no fim nao faz do Benfica uma pessoa.
    A janela e o comprimento do gatilho mais um pouco de folga para artigos («o»,
    «a», «no», «da») e pontuacao.
    """
    janela = dobrado[max(0, inicio - _JANELA_DE_CONTEXTO) : inicio]
    return any(gatilho in janela for gatilho in gatilhos)


#: Quantos caracteres a esquerda contam como «contexto imediato».
#:
#: 24 cobre o maior gatilho das duas listas mais um artigo e pontuacao. Uma
#: janela larga transformava qualquer «entregar em» no inicio da mensagem em
#: contexto de local para o resto dela — que e o modo de falha deste mecanismo.
_JANELA_DE_CONTEXTO: Final = 24


#: KAM-607. «Prenda» e um bairro de Luanda e e um presente. Mascarada, «preciso de uma prenda para a minha mae» chegava ao
#: modelo como «preciso de uma MORADA_1 para a minha mae», que parece alguem a pedir abrigo. So deixa de ser morada com o
#: feminino, um verbo de dar ou o destinatario a seguir; com «no», «do», «ao», «em», sozinha ou em duvida, continua a ser.
_PRENDA: Final = "prenda"
_OFERECE_SE_ANTES: Final = re.compile(
    r"\b(?:uma|essa|esta|aquela|alguma|outra|nenhuma|qualquer|boa|bonita|linda|comprar|oferecer|procuro)\s+\Z"
)
_SITIO_ANTES: Final = re.compile(r"(?:\b(?:no|na|do|da|ao|o|em|de|pelo|ate|bairro|zona)\s+|[,.:;(]\s*|\A\s*)\Z")
_OFERECE_SE_DEPOIS: Final = re.compile(
    r"\s+(?:(?:para|pra)\s+(?:o\s+|a\s+)?(?:meus?|minhas?|homem|mulher|crianca|bebe)|de\s+(?:anos|aniversario|natal|casamento))\b"
)


def _e_um_presente(dobrado: str, inicio: int, fim: int) -> bool:
    if dobrado[inicio:fim] != _PRENDA:
        return False
    if _OFERECE_SE_ANTES.search(dobrado, max(0, inicio - _JANELA_DE_CONTEXTO), inicio):
        return True
    return _OFERECE_SE_DEPOIS.match(dobrado, fim) is not None and not _SITIO_ANTES.search(dobrado, 0, inicio)


def _locais(
    dobrado: str,
    original: str,
    achados: list[Achado],
    reclamados: tuple[negocio.Intervalo, ...],
    artigos: tuple[negocio.Intervalo, ...] = (),
) -> None:
    """Moradas e referencias de local: dicionario **ou** contexto.

    Duas vias, e sao ou-exclusivo nenhum — basta uma:

    1. o toponimo esta no dicionario (`LOCAIS`), e entao e morada onde aparecer:
       «Maianga» nao e outra coisa;
    2. ha um gatilho de local imediatamente antes de uma palavra capitalizada
       («entregar em Nova Esperanca»), e entao mascara-se a palavra mesmo que o
       toponimo nao esteja no dicionario — que e o unico mecanismo que apanha os
       bairros que a lista nao tem, e e por isso que o limiar e 90% e nao 99%.

    `artigos` sao os intervalos do nome inteiro de um artigo da loja: «Cerveja Luanda» nao e uma morada (KAM-604).
    """

    def do_artigo(inicio: int, fim: int) -> bool:
        return any(i <= inicio and fim <= f for i, f in artigos)

    for nome in LOCAIS:
        inicio = 0
        while (achado := dobrado.find(nome, inicio)) != -1:
            fim = achado + len(nome)
            inicio = achado + 1
            # Fronteiras de palavra a mao: o toponimo pode ter espacos («nova
            # vida»), e um `\b` numa expressao construida por concatenacao de
            # 40 nomes e mais caro e menos legivel do que duas comparacoes.
            if achado > 0 and (dobrado[achado - 1].isalnum() or dobrado[achado - 1] == "_"):
                continue
            if fim < len(dobrado) and (dobrado[fim].isalnum() or dobrado[fim] == "_"):
                continue
            if do_artigo(achado, fim) or _e_um_presente(dobrado, achado, fim):
                continue
            if _aceitar(achados, reclamados, achado, fim):
                achados.append(Achado(achado, fim, MORADA, original[achado:fim]))

    for encontrado in _SEQUENCIA_CAPITALIZADA.finditer(original):
        inicio, fim = encontrado.start(), encontrado.end()
        if not _contexto_antes(dobrado, inicio, CONTEXTO_DE_LOCAL):
            continue
        if not do_artigo(inicio, fim) and _aceitar(achados, reclamados, inicio, fim):
            achados.append(Achado(inicio, fim, MORADA, original[inicio:fim]))


#: Uma palavra capitalizada no texto **original** (a forma dobrada perdeu a
#: caixa, que e precisamente o sinal de nome proprio). Aceita acentos e o hifen
#: de «Van-Dunem».
_PALAVRA_CAPITALIZADA: Final = re.compile(
    r"\b[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]{2,}(?:-[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+)?\b"
)

#: Uma **sequencia** de palavras capitalizadas, que e o que um toponimo e.
#:
#: E a correccao de um defeito que os meus proprios casos mostraram antes de
#: existir bateria: «entregar em Nova Esperanca» dava **dois** achados —
#: `MORADA_2 MORADA_3` — porque a regra de contexto corria palavra a palavra e a
#: janela de 24 caracteres cobria as duas. Um toponimo de duas palavras e **um**
#: local, e dois tokens para ele nao e so feio: faz a re-identificacao devolver
#: duas cadeias onde havia uma, e faz o modelo pensar que sao dois sitios.
#:
#: As ligacoes aceitas sao as de um toponimo portugues («de», «da», «dos»), que
#: sao as mesmas do `_LIGACAO_DE_NOME` — e sao duas constantes e nao uma porque
#: aqui a ligacao esta **dentro** do que se mascara e ali esta **entre** dois
#: candidatos.
_SEQUENCIA_CAPITALIZADA: Final = re.compile(
    r"\b[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]{2,}(?:-[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+)?"
    r"(?:\s(?:d[eao]s?\s)?[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]{2,})*\b"
)


def _pessoas(
    dobrado: str,
    original: str,
    achados: list[Achado],
    reclamados: tuple[negocio.Intervalo, ...],
    do_catalogo: frozenset[str],
) -> None:
    """Nomes de terceiros -> `PESSOA_n`, com as tres barreiras do criterio 5.

    Um candidato e uma palavra **capitalizada** no texto original. Vira
    `PESSOA_n` quando:

    * esta em `NOMES_PROPRIOS` **e** tem um gatilho de pessoa por perto; ou
    * forma par nome + apelido («Maria Gourgel»), que dispensa o gatilho porque
      um nome completo nao e ambiguo; ou
    * tem um gatilho de pessoa por perto e esta em `APELIDOS` («fala com o
      Gourgel»).

    E **nunca**, em nenhuma das tres vias, quando o nome esta no catalogo do
    *tenant* (criterio 5) — a barreira corre primeiro, antes das outras, porque e
    a unica que protege um *fact*.

    **Uma palavra capitalizada sozinha e sem gatilho nao e pessoa**, e e a
    decisao que faz este detector utilizavel: sem ela, «Tenho Interesse Naquele
    Produto» dava quatro `PESSOA_n`, e o primeiro cliente que escrevesse em
    maiusculas perdia a mensagem inteira.
    """
    palavras_do_catalogo = palavras_de(do_catalogo)
    candidatos = list(_PALAVRA_CAPITALIZADA.finditer(original))
    for indice, encontrado in enumerate(candidatos):
        inicio, fim = encontrado.start(), encontrado.end()
        palavra = dobrado[inicio:fim]

        # **Criterio 5, e corre antes de tudo.** Um nome do catalogo nao e
        # candidato, e nao e so «nao se mascara»: nem sequer se considera, para
        # que um «Rosa» do catalogo nao entre em par com o apelido seguinte.
        #
        # **A comparacao e por PALAVRA do catalogo e nao pelo nome inteiro, e e
        # a correccao do achado 8 da revisao adversarial.** A primeira versao
        # perguntava `palavra in do_catalogo` contra os nomes **inteiros e
        # dobrados** (`"maria gourgel"`), pelo que um nome de catalogo com mais
        # do que uma palavra **nao protegia nada** — nem o nome composto, nem os
        # seus componentes. E um `servicos.resources.nome` e, tipicamente, nome e
        # apelido: «Maria Gourgel». Pior, e precisamente a forma que a regra do
        # **par** mascara sem precisar de gatilho, pelo que o profissional do
        # catalogo virava `PESSOA_1` — o *fact* perdido, que e o dano que o
        # criterio 5 existe para impedir.
        if palavra in do_catalogo or palavra in palavras_do_catalogo:
            continue

        proximo = candidatos[indice + 1] if indice + 1 < len(candidatos) else None
        par = (
            proximo is not None
            and dobrado[proximo.start() : proximo.end()] in APELIDOS
            # Contiguos: so um espaco (ou «de», «da», «dos») entre os dois. Sem
            # isto, «Maria» no inicio e «Santos» no fim da mensagem formavam par.
            and _LIGACAO_DE_NOME.fullmatch(original[fim : proximo.start()]) is not None
        )
        forte = _contexto_antes(dobrado, inicio, CONTEXTO_DE_PESSOA_FORTE)
        tem_gatilho = forte or _contexto_antes(
            dobrado, inicio, CONTEXTO_DE_PESSOA_FRACO
        )

        e_nome = palavra in NOMES_PROPRIOS
        e_apelido = palavra in APELIDOS

        # **Um gatilho forte basta, esteja o nome no dicionario ou nao**, e e a
        # via simetrica da que o `_locais` tem para os toponimos. Sem ela, o
        # recall de `PESSOA` media so se o dicionario contem as suas proprias
        # entradas — o achado 9 da revisao adversarial.
        #
        # **E o par entra aqui tambem**, para que «fala com a Lueji Kiluanje»
        # mascare os dois nomes num token so e nao deixe o apelido de fora.
        if forte and not (e_nome or e_apelido):
            fim_do_achado = fim
            if par:
                assert proximo is not None
                fim_do_achado = proximo.end()
            if _aceitar(achados, reclamados, inicio, fim_do_achado):
                achados.append(
                    Achado(inicio, fim_do_achado, PESSOA, original[inicio:fim_do_achado])
                )
            continue

        if e_nome and par:
            # O par inteiro, num achado so: «Maria Gourgel» e **uma** pessoa, e
            # dois achados davam `PESSOA_1 PESSOA_2` para a mesma.
            assert proximo is not None
            if _aceitar(achados, reclamados, inicio, proximo.end()):
                achados.append(
                    Achado(inicio, proximo.end(), PESSOA, original[inicio : proximo.end()])
                )
            continue
        if (e_nome or e_apelido) and tem_gatilho and _aceitar(achados, reclamados, inicio, fim):
            achados.append(Achado(inicio, fim, PESSOA, original[inicio:fim]))


#: O que pode estar **entre** um nome e um apelido para eles serem o mesmo nome.
_LIGACAO_DE_NOME: Final = re.compile(r"\s(?:d[eao]s?\s)?")

#: As ligacoes que **nao** contam como palavra de um nome de catalogo. Sem isto,
#: um «Salao da Rosa» punha o `da` na lista de nao mascarar — inofensivo, mas
#: tambem o `de` de qualquer outro nome, e a lista deixava de dizer nada.
_LIGACOES: Final = frozenset({"de", "da", "do", "das", "dos", "e"})


def palavras_de(do_catalogo: frozenset[str]) -> frozenset[str]:
    """As palavras individuais dos nomes do catalogo (criterio 5).

    Um nome de catalogo com mais do que uma palavra — «Maria Gourgel», «Salao da
    Rosa» — tem de proteger os seus **componentes**, porque o detector decide
    palavra a palavra. Ver a nota no `_pessoas`: sem isto, um profissional de
    `servicos.resources.nome` virava `PESSOA_1`.

    Descartam-se as ligacoes (`de`, `da`, `dos`) e as palavras abaixo do
    comprimento minimo, pela razao do `catalogo.COMPRIMENTO_MINIMO`: uma palavra
    de uma ou duas letras na lista de nao mascarar e uma dispensa geral.

    **O efeito colateral e real e e o que o criterio pede:** um *tenant* com um
    servico chamado «Corte da Maria» deixa de mascarar «Maria» nas mensagens
    dele. Os nomes do catalogo sao *facts* (ADR-007) e e isso que o criterio 5
    diz; o que se perde e recall de `PESSOA` **nesse tenant**, e o que se ganha e
    o modelo poder citar o servico.
    """
    from .catalogo import COMPRIMENTO_MINIMO

    return frozenset(
        palavra
        for nome in do_catalogo
        for palavra in nome.split()
        if len(palavra) >= COMPRIMENTO_MINIMO and palavra not in _LIGACOES
    )


#: O bloco que o `guardas/prompt.py` abre para o que o cliente escreveu. O texto dele nao o consegue fechar.
_DO_CLIENTE: Final = re.compile(r'<dados origem="mensagem_do_cliente">\n(.*?)\n</dados>', re.DOTALL)


def _sem_as_da_loja(
    dobrado: str, inicio: int, fim: int, protegidas: frozenset[str]
) -> list[tuple[int, int]]:
    """O que sobra de um nome sem as palavras do catalogo: «Tio Kiala», numa loja com «Arroz Tio Lucas», da «Kiala»."""
    sobras: list[tuple[int, int]] = []
    seguida = False
    for palavra in re.finditer(r"\S+", dobrado[inicio:fim]):
        if palavra[0] in protegidas:
            seguida = False
            continue
        de, ate = inicio + palavra.start(), inicio + palavra.end()
        if seguida:
            sobras[-1] = (sobras[-1][0], ate)
        else:
            sobras.append((de, ate))
        seguida = True
    return sobras


def detectar(
    texto: str,
    *,
    do_catalogo: frozenset[str] = frozenset(),
    artigos: frozenset[str] = frozenset(),
    padrao_de_nif: re.Pattern[str] | None = PADRAO_DE_NIF,
    contexto: bool = True,
    formas: bool = True,
) -> tuple[Achado, ...]:
    """Os achados de PII em `texto`, por ordem de posicao.

    `do_catalogo` sao os nomes que nao se mascaram (criterio 5), na forma
    dobrada; `artigos`, os que o cliente disse por inteiro, em que nem um lugar se
    mascara (KAM-604); `padrao_de_nif` e o padrao do NIF, e `None` desliga-o (ver a nota do
    modulo); `contexto` vai ao `negocio.reclamar` (ver la). `formas` junta o que o
    `formas.py` reconhece (KAM-600): a guarda de saida desliga-o, porque o texto
    dela e o da loja e nao o do cliente.

    Levanta `negocio.ReclamouDemais` quando os intervalos de negocio cobrem quase
    tudo — que e o sinal de uma expressao errada, e sobe para falhar fechado.
    """
    dobrado = dobrar(texto)

    # **Duas fases, e a primeira e a correccao do achado 1 da revisao
    # adversarial.** O e-mail e o BSUID tem **marcador proprio** — um `@`, um
    # `XX.` — e por isso nao sao ambiguos: decidem-se **antes** de os numeros de
    # negocio reclamarem o que quer que seja, e os seus intervalos entram no
    # `reclamar` como protegidos.
    #
    # Sem isto, o `SKU` reclamava o `joao123` de `joao123@exemplo.co.ao`
    # (letras e digitos num lance), o `_aceitar` via sobreposicao e **recusava o
    # achado do e-mail** — que saia em claro para o modelo. A guarda do
    # `_sem_digitos_colados` nao o apanha, porque `joao123` tem tres digitos e
    # nao nove.
    #
    # A ordem **nao** se inverte para o telefone: um telefone sem prefixo e
    # nove digitos, que e exactamente a forma de um total, e dar-lhe prioridade
    # sobre os numeros de negocio era quebrar o criterio 4 — que e o mais duro
    # do bloco. O e-mail e o BSUID podem vir primeiro **porque tem marcador**.
    inequivocos: list[Achado] = []
    _por_expressao(dobrado, texto, EMAIL_PADRAO, EMAIL, inequivocos, ())
    _por_expressao(dobrado, texto, BSUID_PADRAO, BSUID, inequivocos, ())
    if padrao_de_nif is not None:
        _por_expressao(dobrado, texto, NIF_DE_PESSOA, NIF, inequivocos, ())
        for nomeado in _NIF_NOMEADO.finditer(dobrado):
            inicio, fim = nomeado.span("nif")
            if _aceitar(inequivocos, (), inicio, fim):
                inequivocos.append(Achado(inicio, fim, NIF, texto[inicio:fim]))
    if formas:
        # O que esta **dentro** de um nome do catalogo e o artigo, e nao se mascara (criterio 5):
        # «Tapete Rua Grande» e um produto. Uma morada que contem um nome de la continua a ser morada.
        do_nome = [m.span() for nome in do_catalogo if nome in dobrado for m in re.finditer(rf"(?<![a-z0-9]){re.escape(nome)}(?![a-z0-9])", dobrado)]
        for tipo, inicio, fim in formas_mod.com_marcador(dobrado, texto):
            if any(i <= inicio and fim <= f for i, f in do_nome):
                continue
            if _aceitar(inequivocos, (), inicio, fim):
                inequivocos.append(Achado(inicio, fim, tipo, texto[inicio:fim]))
    protegidos = tuple((a.inicio, a.fim) for a in inequivocos)

    reclamados = negocio.reclamar(texto, protegidos, contexto=contexto)
    achados: list[Achado] = list(inequivocos)

    if padrao_de_nif is not None:
        soltos: list[Achado] = []
        _por_expressao(dobrado, texto, padrao_de_nif, NIF, soltos, reclamados)
        achados += [
            a
            for a in soltos
            if _aceitar(achados, (), a.inicio, a.fim) and not _contexto_antes(dobrado, a.inicio, _NAO_E_NIF)
        ]
    _por_expressao(dobrado, texto, TELEFONE_PADRAO, TELEFONE, achados, reclamados)
    _por_expressao(dobrado, texto, TELEFONE_POR_EXTENSO, TELEFONE, achados, reclamados)
    if formas:
        for inicio, fim in formas_mod.telefones(dobrado):
            if _aceitar(achados, reclamados, inicio, fim):
                achados.append(Achado(inicio, fim, TELEFONE, texto[inicio:fim]))
        protegidas = do_catalogo | palavras_de(do_catalogo)
        for inicio, fim in formas_mod.pessoas(dobrado, texto, protegidas):
            if _aceitar(achados, reclamados, inicio, fim):
                achados.append(Achado(inicio, fim, PESSOA, texto[inicio:fim]))
    # So letras, algarismos e o que os separa: «T-Shirt Luanda» le-se tambem como «t shirt luanda».
    ditos = tuple(
        m.span()
        for nome in artigos
        if (palavras := re.findall(r"\w+", nome))
        for m in re.finditer(rf"\b{r'\W+'.join(map(re.escape, palavras))}\b", dobrado)
    )
    _locais(dobrado, texto, achados, reclamados, ditos)
    _pessoas(dobrado, texto, achados, reclamados, do_catalogo)
    if formas:
        # KAM-604: so na mensagem do cliente. O pedido ao modelo e o catalogo passam por aqui tambem,
        # e neles uma palavra com maiuscula nao e uma pessoa.
        from ..guardas.aprendido import nomes_de_pessoa

        protegidas = do_catalogo | palavras_de(do_catalogo)
        for bloco in _DO_CLIENTE.finditer(texto):
            for inicio, fim in nomes_de_pessoa(bloco[1]):
                inicio, fim = inicio + bloco.start(1), fim + bloco.start(1)
                for de, ate in _sem_as_da_loja(dobrado, inicio, fim, protegidas):
                    if _aceitar(achados, reclamados, de, ate):
                        achados.append(Achado(de, ate, PESSOA, texto[de:ate]))

    return tuple(sorted(achados, key=lambda a: (a.inicio, a.fim)))
