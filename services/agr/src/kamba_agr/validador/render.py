"""O *renderer* por referencia — camada 1 do §9.1 (proposta 02-A).

O modelo **nao escreve numeros**: devolve blocos e este modulo preenche-os a
partir dos *facts*. E a camada que torna «0 numeros divergentes» verificavel por
construcao, em vez de verificavel por inspeccao; o validador do `veredicto.py` e
a rede de seguranca que vem depois.

Os cinco blocos sao os do §3.30 do dicionario (emenda 1.39): `text`, `item`,
`total`, `buttons` e `datetime`. O exemplo do §9.1 tem quatro; o quinto vem do
§8.2, que estende o validador a «datas, horas e duracoes».

**O sexto e o `referencia_pagamento`** (KAM-284, opcao 1A, aprovada pelo
fundador a 2026-12-02):
a entidade e a referencia de uma cobranca emitida, uma linha cada, dos *facts*
`payment_entity` e `payment_reference` com o mesmo `fact_id` (o `id` da
cobranca). Nenhum dos cinco escrevia um identificador: o `text` recusa digitos,
o `total` escreve dinheiro e o `datetime` datas. O valor e o prazo da mesma
cobranca saem pelo `total` e pelo `datetime`, que ja existem. **Cada linha leva o
seu rotulo**, e e por ele que a camada 2 vincula o numero ao `kind`: a entidade
so se sustenta num `payment_entity` e a referencia num `payment_reference`
(`ROTULOS_DE_PAGAMENTO`), pela razao do vinculo `sku`<->preco.

**O setimo e o `media`** (KAM-357, calibracao do fundador de 2026-12-16): cita um
`sku` como o `item`, e e **este modulo** que poe o `media_ref` da oferta
(a chave do STO da fotografia ou nulo, dicionario §3.219) — o modelo nunca a escreve
(ADR-007). **Nao escreve linha nenhuma**: a imagem sai no cabecalho dos botoes, ou antes do
texto se nao os houver; sem imagem (`media_ref` nulo) **nao ha bloco**, e
degrada a so-texto. A regra de citacao e a do `item`: so um `sku` que esta no *output*.
**Quem a entrega** e o `send` do Vendedor (KAM-362), so com a `KAMBA_FOTO_DO_PRODUTO` ligada.

**O oitavo e a `lista`** (KAM-375, P13 *select-first* do ADR-L015; decisao do
fundador de 2026-12-18, opcoes A da ANALISE-55): uma lista seleccionavel de ate
dez linhas `{id, titulo}` com `descricao` opcional, distinta do `buttons`. **O
modelo nao escreve ids nem rotulos**: o bloco diz o conjunto (`opcoes`) e os
`sku` que cita, e este modulo monta cada linha a partir das ofertas e dos
*facts* — o id e o prefixo mais o `sku` (`opt:{sku}`, `var:{sku}`), ou a
quantidade (`qty:{n}`), que so vai ate ao *fact* `stock` desse `sku`. Numa
lista de resultados, o `mais` poe o «ver mais» da paginacao (KAM-356) como
ultima linha. Um rotulo
com digitos so sai por *fact* citado (ADR-007): o preco da `descricao` e o do
*fact* `price`, e a quantidade e limitada pelo `stock`; sem ele, a lista e fixa e nao diz quantos ha (KAM-679). Como os botoes, as linhas
saem ao lado do texto (`Renderizacao.lista`) e nao dentro dele.

## Tres decisoes que o exemplo do §9.1 nao escreve

**1. Os `buttons` saiem ao lado do texto, e nao dentro dele.** Um id de botao e
`confirm:c_77`, e o `77` e estrutura e nao um numero citado: posto no corpo da
mensagem, o extractor le-o e da `number_unbacked` — o *renderer* a falhar o seu
proprio validador. Alem disso e o que o canal faz: numa mensagem interactiva os
botoes sao payload proprio e nao texto (`docs/tecnica/01` §8).

**2. Um bloco `item` leva **sempre** o `sku` — no bloco, e nao no texto.**
Decisao do fundador de 2026-12-15 (KAM-358, «Esconder os dois»): o cliente ve o
nome e o preco, e nao o `sku` nem o stock exacto. O risco que a versao anterior
fechava com o `sku` visivel continua fechado, **pela estrutura**: a linha de um
`item` sai na `Renderizacao.vinculos` com o `sku` do bloco, e a camada 2 liga
essa linha a esse `sku` (`validar(..., vinculos=...)`). O «produto errado com
preco certo» precisa de que o preco de outro `sku` saia na linha, e a camada 2
so o aceita com um *fact* `price` **deste** `sku`; e o nome de outro produto na
linha da `name_sku_mismatch`, porque o nome tem de resolver para um `sku` do
vinculo. O §6.3 do `docs/tecnica/05` ficou emendado no mesmo PR.

**3. Um bloco `text` com digitos **levanta**.** E a regra do §9.1 («o modelo nao
escreve numeros em prosa») imposta no sitio onde e barata. Degradar em silencio —
renderizar o texto e deixar a camada 2 recusar — gastava uma repeticao do modelo
para descobrir o que esta funcao sabe de imediato.

## O fuso: `Africa/Luanda` por desvio fixo, e nao por `ZoneInfo`

A apresentacao e em `Africa/Luanda` e o armazenamento em UTC (convencao do
conjunto). O `zoneinfo.ZoneInfo("Africa/Luanda")` **levanta** nesta maquina
(`ZoneInfoNotFoundError`: nao ha `tzdata`), e por-lo a funcionar era uma
dependencia nova para resolver um fuso que nunca teve horario de verao: Angola
esta em WAT (UTC+1) sem transicoes. O desvio fixo e **exacto** para este fuso e
nao arrasta dependencia nenhuma.
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from collections.abc import Mapping
from typing import Any, Final

from kamba_core.storage import ChaveInvalidaError
from kamba_core.storage.chave import partes_da_chave

from ..saida import (
    MODO_POR_MUDAR,
    PREFIXO_DA_ZONA,
    PREFIXO_DE_MAIS,
    TITULO_DE_ALTERAR,
    TITULO_DE_CONTINUAR,
    TITULO_DE_MUDAR_O_PONTO,
    TITULO_DO_CARRINHO,
    TITULO_DO_NOME,
    TITULO_DE_MAIS,
    TITULO_DE_REMOVER,
    TITULOS,
    detalhe_da_categoria,
    titulo_do_botao,
)
from ..escolhas import PREFIXO_DE_PAGO, Opcao, Pergunta, traduzir
from .normalizacao import kz_display

#: Os dez blocos do dicionario §3.30. Lista **fechada**. O `media` (KAM-357) e o
#: setimo: cita um `sku` como o `item` e nao escreve texto (ver o cabecalho). A
#: `lista` (KAM-375) e o oitavo, a `pergunta` (KAM-458) o nono, e a
#: `encomenda` (KAM-409) o decimo: «Pedido {numero publico}», do *fact* `order_number`. As
#: `linhas_da_loja` (KAM-397) sao o undecimo: a morada, o horario e o contacto do ponto de
#: levantamento, de *facts* `store_line`.
BLOCOS: Final = (
    "text", "item", "total", "buttons", "datetime", "referencia_pagamento", "media", "lista",
    "pergunta", "encomenda", "linhas_da_loja",
)

#: Os prefixos dos ids de opcao de um conjunto dinamico (dicionario §3.35, emenda
#: 1.192, KAM-375): um resultado da pesquisa, uma variante, uma quantidade. Sao
#: deste modulo, que os escreve; quem os le de volta e a resolucao sem LLM.
PREFIXO_DE_RESULTADO: Final = "opt:"
PREFIXO_DE_VARIANTE: Final = "var:"
PREFIXO_DE_QUANTIDADE: Final = "qty:"

#: Os conjuntos de uma `lista` (`opcoes`), no prefixo do id de cada linha.
OPCOES_DE_LISTA: Final = {
    "opt": PREFIXO_DE_RESULTADO,
    "var": PREFIXO_DE_VARIANTE,
    "qty": PREFIXO_DE_QUANTIDADE,
}

#: Os conjuntos do carrinho de varias linhas (KAM-392, *proposta*): o que mudar, que
#: artigo alterar, que artigo remover, e quantas unidades. O id leva o `cart_id` e o **indice**
#: da linha, e nao o `sku`: o `cart_id` muda quando o carrinho muda, e um toque antigo recusa-se.
OPCOES_DO_CARRINHO: Final = ("carrinho", "rever", "cart_alterar", "cart_remover", "cart_qtd")
PREFIXO_DO_CARRINHO: Final = "cart:"

#: O que um bloco `total` diz que o valor e (KAM-403, *proposta*). Fechada: um rotulo livre deixava
#: chamar «Total» ao que falta.
ROTULOS_DO_TOTAL: Final = ("Total", "Valor recebido", "Valor em falta", "Valor por confirmar")
#: As encomendas do contacto numa `lista` (KAM-409, *proposta*), pela accao do toque: ver o
#: pedido, ou dizer que foi esse que se pagou. O id leva o numero publico.
PREFIXO_DE_ENCOMENDA: Final = "enc:"
OPCOES_DE_ENCOMENDAS: Final = {"enc": PREFIXO_DE_ENCOMENDA, "pago": PREFIXO_DE_PAGO}
ROTULO_DA_ENCOMENDA: Final = "Pedido"
#: Os pontos de levantamento da loja (KAM-397, *proposta*): `ponto:{id}`, com o `id` da
#: `platform.pickup_points`.
OPCOES_DO_LEVANTAMENTO: Final = "ponto"
PREFIXO_DO_PONTO: Final = "ponto:"
#: As zonas de entrega e os bairros de uma (KAM-395, *proposta*). O id da zona e `zona:{id}`; o do
#: bairro ja vem feito de quem pergunta.
OPCOES_DA_ENTREGA: Final = ("zona", "bairro")
#: Os valores de um eixo das variantes (KAM-389, *proposta*), com o id ja feito de quem pergunta.
OPCOES_DAS_VARIANTES: Final = "variante"

#: Os tectos da *interactive list* da Meta (CONFIRMADO, `E1` §5; o
#: `MAXIMO_DE_LINHAS` de `packages/core-ts/src/outbound/contrato.ts`): dez linhas,
#: titulo de linha ate 24 caracteres, descricao ate 72, id ate 200.
MAXIMO_DE_LINHAS: Final = 10
#: As linhas da lista de quantidades de um artigo sem numero que dizer (KAM-679, *proposta*). **Fixas**:
#: uma lista que parasse no que ha dizia ao cliente quantos ha (KAM-334, decisao A do fundador).
QUANTIDADES_SEM_NUMERO: Final = 5
MAXIMO_DO_TITULO_DE_LINHA: Final = 24
MAXIMO_DA_DESCRICAO: Final = 72
MAXIMO_DO_ID_DE_LINHA: Final = 200

#: A forma de um `sku` dentro de um id de opcao: um identificador, sem espacos,
#: acentos nem controlo. **Uma so regra para os dois lados**: o *renderer* nao
#: monta um id que o `classify` nao resolva (um `sku` como «CAMISA AZUL M» dava
#: uma linha que, tocada, caia em `outro`), e o resolvedor recusa o resto.
FORMA_DO_SKU_NO_ID: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def sku_cabe_no_id(sku: object) -> bool:
    """Se o `sku` pode ir num id `opt:`/`var:` e voltar resolvido sem LLM."""
    return isinstance(sku, str) and FORMA_DO_SKU_NO_ID.fullmatch(sku) is not None

#: O rotulo de cada linha do `referencia_pagamento`, pelo `kind` que a sustenta,
#: e pela ordem em que saem (KAM-284). Com acentos, como os textos fixos do AGR
#: (KAM-323, que revoga a opcao 1A); a camada 2 compara-os sem acento.
#: E a mesma tabela que a camada 2 le para vincular cada numero ao seu `kind`.
ROTULOS_DE_PAGAMENTO: Final = (
    ("payment_entity", "Entidade"),
    ("payment_reference", "Referência"),
)

#: Um identificador de pagamento: so digitos, e pelo menos um.
_IDENTIFICADOR_DE_PAGAMENTO: Final = re.compile(r"[0-9]+")

#: Os campos que um `item` pode mostrar (§9.1, `show`). **Nao tem
#: `description`**, e e isso que torna o criterio 5 estrutural em vez de uma
#: regra: nao ha bloco por onde um digito de uma descricao escrita pela PME
#: possa chegar ao cliente.
#: O `qty` (KAM-426) sao as unidades da linha do carrinho, do *fact* `qty` do `sku`.
CAMPOS_DE_ITEM: Final = ("name", "price", "stock", "qty")

#: O que um `item` mostra quando o bloco nao o diz. **Sem o `qty`**: so um carrinho o tem.
CAMPOS_POR_OMISSAO: Final = ("name", "price", "stock")

#: O maximo de opcoes numa lista interactiva (`docs/tecnica/02` §8.2, limite da
#: Meta, CONFIRMADO).
MAX_BOTOES: Final = 10

#: `Africa/Luanda` = WAT = UTC+1, sem horario de verao (ver o cabecalho).
LUANDA: Final = datetime.timezone(datetime.timedelta(hours=1), "WAT")

#: Os tres modos de preco (`specs/02` §3.3; `docs/tecnica/03` §7.1).
PRECO_FIXO: Final = "fixo"
PRECO_A_PARTIR_DE: Final = "a_partir_de"
PRECO_SOB_CONSULTA: Final = "sob_consulta"
MODOS_DE_PRECO: Final = (PRECO_FIXO, PRECO_A_PARTIR_DE, PRECO_SOB_CONSULTA)

#: O que se mostra quando nao ha preco publicado (EPIC-04, criterio 2).
SOB_CONSULTA_DISPLAY: Final = "preço sob consulta"

#: A classe do STO da fotografia que o cliente ve (KAM-362, dicionario §3.219).
CLASSE_DA_FOTO: Final = "produto"


def e_foto_de_produto(ref: object) -> bool:
    """Se `ref` e a chave do STO de uma fotografia de produto: nunca um URL, nem a foto que o dono enviou."""
    try:
        return partes_da_chave(ref).classe == CLASSE_DA_FOTO  # type: ignore[arg-type]
    except ChaveInvalidaError:
        return False


_DIGITO: Final = re.compile(r"\d")

#: Um nome de produto que traz preco dentro. O `extraccao.py` reserva o
#: intervalo de um nome — senao «Vestido 2 pecas» dava `qty_unbacked` —, e e
#: **aqui** que se fecha o que isso abriria: um nome escrito pela PME como
#: «Camisa 99 999 Kz» citaria um preco sem *fact*. Recusa-se a renderizar, no
#: sitio onde o dado entra, em vez de confiar que a camada 2 o apanha (nao
#: apanha: o intervalo esta reservado).
#: **Os algarismos de um modelo ou de uma medida nao sao preco** (KAM-667): «HP
#: Pavilion 15», «OptiPlex 7020», «Galaxy A15 128GB» ou «Powerbank 20000 mAh» sao nomes
#: de loja, e recusa-los calava a resposta inteira. Recusa-se a moeda, e o que se le como
#: valor sem ela: milhares agrupados («12.500»), cinco ou mais algarismos («Promo50000»),
#: centimos («2500,00»), um numero a seguir a uma palavra de preco («Camisa a 2500»), um
#: telefone, e um nome sem letra nenhuma. Seguido de uma medida, ou colado a uma sigla
#: («i5-12400», «10400F»), e modelo.
#:
#: **Um nome que acaba em digitos** recusava-se aqui por um falso aceite: com a oferta
#: «Camisa 12» e um *fact* de 500 Kz, «Camisa 12 500 Kz» era aceite, porque o intervalo
#: do nome engolia o `12`. Esse buraco fecha-se agora onde nasce, no `extraccao.py`
#: (`_DEPOIS_DE_UM_NOME_EM_DIGITOS`).
#:
#: shortcut: quatro algarismos soltos sem palavra de preco passam («Camisa 2500» nao se
#: distingue de «OptiPlex 7020»), e dois numeros que se leem como milhares («Poco X6 12 512»)
#: ou cinco soltos («Powerbank 10000») continuam recusados, com o aviso do KAM-301 a loja;
#: rever com o catalogo da primeira loja.
_MEDIDA: Final = (
    r"(?:[KMGT]B|m?Ah|k?W|watts?|kVA|VA|BTUs?|lm|l[uú]mens?|[KMG]?Hz|DPI|PPP|rpm|PSI|Pa|"
    r"ml|cl|lt?|litros?|mm|cm|metros?|mc?g|k?g|gr|UI|p[aá]ginas?|folhas?|rolos?|pe[cç]as?|unidades)"
)
_MILHARES: Final = r"\d{1,3}(?:[ .,'’\u00a0\u202f]\d{3})++"
_PRECO_NO_NOME: Final = re.compile(
    r"Kz|AOA|kwanzas?|[$€£]|\b(?:USD|EUR)\b|\d\s*paus\b"
    r"|\d{3}-\d{3}-\d{3}"
    r"|\d{3,}[.,]\d{2}(?!\d)"
    r"|^[^A-Za-zÀ-ÿ]*\d[^A-Za-zÀ-ÿ]*$"
    rf"|(?:(?:(?<![A-Za-zÀ-ÿ\d.,/-])|(?<=[A-Za-zÀ-ÿ]{{4}})[-/:]?|(?<=\s)-)(?:{_MILHARES}|\d{{5,}}+)"
    r"|\b(?:(?-i:a)|por|s[oó]|desde|apenas|agora|antes|oferta|valor|cust[ao]|pre[cç]o|promo[a-zçã]*)"
    r"(?:\s+de\b)?\s*[:=-]?\s*\d{3,4}+)"
    rf"(?!\d|[A-Za-z]{{1,2}}\b|\s?{_MEDIDA}\b)",
    re.IGNORECASE,
)


class NomeComPrecoError(ValueError):
    """Um nome de produto com moeda ou valor monetario dentro (ver `_PRECO_NO_NOME`).

    Levanta na `Oferta` e nao no `renderizar`: o `veredicto.py` tambem recebe
    ofertas, e uma que so rebentasse no *renderer* deixava a camada 2 a reservar
    o intervalo de um nome que traz preco. Recusa-se a construir o objecto.
    """


class BlocoInvalidoError(ValueError):
    """Um bloco que o §3.30 nao admite, ou que nao se consegue preencher.

    Levanta em vez de degradar: um *renderer* que omite em silencio o que nao
    sabe preencher produz uma mensagem **mais curta e plausivel** do que a que
    se pediu, e e a classe de defeito que ninguem ve ao ler o resultado.
    """


@dataclass(frozen=True, slots=True)
class Oferta:
    """O que a tool devolveu sobre um produto (`docs/tecnica/05` §6.3).

    **Tres campos e nao o contrato inteiro**, e a ausencia e o desenho: nao ha
    `descricao` aqui. O criterio 5 do KAM-032 diz «digitos de descricoes de
    produto escritas pela PME nao contam como *facts*; o modelo nao os pode
    repetir», e a forma de o garantir nao e uma regra que alguem tem de lembrar:
    e nao haver campo. O preco **nao** esta aqui tambem — vem de um `Fact`.
    """

    sku: str
    nome: str
    preco_tipo: str
    #: KAM-357 e KAM-362. A chave do STO da fotografia da oferta, ou `None`, vinda do *output* do §6.3 (`docs/tecnica/05`). **Nao e texto da PME**:
    #: e uma referencia do servidor, pelo que nao abre o buraco que o campo de
    #: descricao fecharia. A forma e conferida no `__post_init__`; o tenant confere-o a saida.
    media_ref: str | None = None

    def __post_init__(self) -> None:
        if self.preco_tipo not in MODOS_DE_PRECO:
            raise ValueError(
                f"{self.preco_tipo!r} nao e um modo de preco: {list(MODOS_DE_PRECO)}"
            )
        if _PRECO_NO_NOME.search(self.nome):
            raise NomeComPrecoError(
                f"o nome {self.nome!r} traz marca de moeda ou valor monetario: um "
                "nome e texto da PME e o seu intervalo nao e validado (ADR-007)"
            )
        if self.media_ref is not None and not e_foto_de_produto(self.media_ref):
            # Fail-closed na fronteira do COM: so a chave de uma fotografia do
            # servidor pode seguir para o envio, nunca um URL arbitrario (ADR-007).
            raise ValueError(
                f"um `media_ref` e a chave de uma fotografia de produto ou None, "
                f"nao {self.media_ref!r} (dicionario §3.219)"
            )


@dataclass(frozen=True, slots=True)
class Renderizacao:
    """O que o *renderer* produziu: o corpo da mensagem e os botoes, ao lado."""

    texto: str
    botoes: tuple[str, ...] = ()
    #: KAM-358. `(linha, sku)` de cada linha de `item`: o vinculo que o texto ja
    #: nao mostra, e que a camada 2 recebe (ver a decisao 2 do cabecalho).
    vinculos: tuple[tuple[str, str], ...] = ()
    #: KAM-357. O `media_ref` da imagem a enviar (a chave do STO), ou `None`
    #: quando nenhum bloco `media` o pediu. Preenchido aqui, nunca pelo modelo.
    media: str | None = None
    #: KAM-375. As linhas da `lista`, cada uma `{id, titulo}` e `descricao`
    #: opcional — a forma do `CorpoDeLista` do Outbound. Vazia sem bloco `lista`.
    lista: tuple[dict[str, str], ...] = ()


def em_luanda(iso_utc: str) -> datetime.datetime:
    """Um instante UTC do armazenamento, no fuso da apresentacao."""
    texto = iso_utc.strip().replace("Z", "+00:00")
    quando = datetime.datetime.fromisoformat(texto)
    if quando.tzinfo is None:
        quando = quando.replace(tzinfo=datetime.timezone.utc)
    return quando.astimezone(LUANDA)


def datahora_display(iso_utc: str) -> str:
    """«14/11/2026 às 14h30» — a forma que o *renderer* escreve."""
    quando = em_luanda(iso_utc)
    return f"{quando:%d/%m/%Y} às {quando:%H}h{quando:%M}"


def formas_de_datahora(iso_utc: str) -> tuple[str, ...]:
    """As formas que a camada 2 aceita para o mesmo instante.

    O extractor parte «14/11/2026 às 14h30» em **dois** achados — uma data e uma
    hora —, pelo que o validador tem de reconhecer cada um por si. Sem isto, o
    texto do proprio *renderer* dava `datetime_unbacked` duas vezes.
    """
    quando = em_luanda(iso_utc)
    return (
        datahora_display(iso_utc),
        f"{quando:%d/%m/%Y}",
        f"{quando:%d/%m}",
        f"{quando:%H}h{quando:%M}",
        f"{quando:%H}:{quando:%M}",
    )


def _fact(facts: tuple[Any, ...], *, kind: str, sku: str | None = None, fact_id: str | None = None):
    for f in facts:
        if f.kind != kind:
            continue
        if fact_id is not None and f.fact_id != fact_id:
            continue
        if sku is not None and f.sku != sku:
            continue
        return f
    return None


def inteiro_do_fact(valor: Any) -> int | None:
    """O `value` de um *fact*, se for um inteiro. `None` fecha a porta.

    Publica porque o `veredicto.py` precisa da mesma leitura, e tinha uma copia
    identica: duas funcoes com o mesmo nome e o mesmo corpo divergem no dia em
    que alguem corrigir uma (achado *Lean* da `ANALISE-33`).
    """
    return valor if isinstance(valor, int) and not isinstance(valor, bool) else None


#: O nome curto, para quem le este ficheiro.
_inteiro = inteiro_do_fact


def _exigir_fact_id(bloco: dict) -> str:
    """O `fact_id` de um bloco `total` ou `datetime`. **Obrigatorio.**

    Sem isto, um `fact_id` ausente dava `None` no `_fact`, que casava **qualquer**
    *fact* daquele `kind` — e a revisao adversarial mediu o resultado: com dois
    *facts* `total` na mesa, `{"type": "total"}` escolhia o primeiro e escrevia
    «Total: 5 000 Kz» quando o carrinho era de 21 500 Kz. A camada 1 a produzir o
    numero errado em silencio e precisamente a divergencia que o ADR-007 proibe,
    e a *docstring* do `BlocoInvalidoError` diz que aqui se levanta em vez de
    degradar.
    """
    fact_id = bloco.get("fact_id")
    if not isinstance(fact_id, str) or not fact_id:
        raise BlocoInvalidoError(
            f"um bloco `{bloco.get('type')}` precisa de `fact_id`: sem ele, qualquer "
            "*fact* do mesmo `kind` serviria"
        )
    return fact_id


def referencia_display(digitos: str) -> str:
    """«999000123» -> «999 000 123»: grupos de tres, como o Multicaixa a mostra.

    Os grupos contam-se **da esquerda**, e um resto curto fica no fim: um numero
    de dez digitos sai «999 000 123 4». A entidade nao passa por aqui — sai como
    esta, zeros a esquerda incluidos.
    """
    return " ".join(digitos[i : i + 3] for i in range(0, len(digitos), 3))


def _referencia_pagamento(bloco: dict, facts: tuple[Any, ...]) -> list[str]:
    """As duas linhas do bloco: a entidade e a referencia, com o rotulo.

    **Levanta** sem os dois *facts* ou com um valor que nao seja so digitos, pela
    razao do `BlocoInvalidoError`: uma referencia de pagamento a que falte um
    digito e uma referencia que paga outra coisa, ou nada.
    """
    fact_id = _exigir_fact_id(bloco)
    linhas: list[str] = []
    for kind, rotulo in ROTULOS_DE_PAGAMENTO:
        fact = _fact(facts, kind=kind, fact_id=fact_id)
        valor = fact.value if fact is not None else None
        if not isinstance(valor, str) or not _IDENTIFICADOR_DE_PAGAMENTO.fullmatch(valor):
            raise BlocoInvalidoError(
                f"sem *fact* `{kind}` so de digitos com `fact_id` {fact_id!r}"
            )
        mostrado = valor if kind == "payment_entity" else referencia_display(valor)
        linhas.append(f"{rotulo}: {mostrado}")
    return linhas


def preco_display(centimos: int, preco_tipo: str) -> str:
    """O `precoDisplay` do `docs/tecnica/03` §7.1, **com o modo**."""
    if preco_tipo == PRECO_SOB_CONSULTA:
        return SOB_CONSULTA_DISPLAY
    valor = kz_display(centimos)
    return f"a partir de {valor}" if preco_tipo == PRECO_A_PARTIR_DE else valor


def quantidade_display(unidades: int) -> str:
    """«1 unidade», «36 unidades», «1 000 unidades» (KAM-426)."""
    grupos = f"{unidades:,}".replace(",", " ")
    return f"{grupos} unidade" if unidades == 1 else f"{grupos} unidades"


def _item(bloco: dict, facts: tuple[Any, ...], por_sku: dict[str, Oferta]) -> str:
    sku = bloco.get("sku")
    if not isinstance(sku, str) or not sku:
        raise BlocoInvalidoError("um bloco `item` sem `sku` nao se pode citar")
    oferta = por_sku.get(sku)
    if oferta is None:
        raise BlocoInvalidoError(f"o `sku` {sku!r} nao esta no *output* da tool")

    mostrar = bloco.get("show", list(CAMPOS_POR_OMISSAO))
    if not isinstance(mostrar, (list, tuple)):
        raise BlocoInvalidoError("`show` tem de ser uma lista")
    desconhecidos = [c for c in mostrar if c not in CAMPOS_DE_ITEM]
    if desconhecidos:
        raise BlocoInvalidoError(
            f"{desconhecidos} nao sao campos de `item`: {list(CAMPOS_DE_ITEM)}"
        )

    # O `sku` fica no vinculo e nao no texto (decisao 2 do cabecalho, KAM-358).
    partes: list[str] = []
    # KAM-392: o preco logo a seguir as unidades e o de cada uma, e le-se como conta.
    por_unidade = any(a == "qty" and b == "price" for a, b in zip(mostrar, mostrar[1:]))
    for campo in mostrar:
        if campo == "name":
            partes.append(oferta.nome)
        elif campo == "price":
            if oferta.preco_tipo == PRECO_SOB_CONSULTA:
                partes.append(SOB_CONSULTA_DISPLAY)
                continue
            fact = _fact(facts, kind="price", sku=sku)
            centimos = _inteiro(fact.value) if fact is not None else None
            if centimos is None:
                raise BlocoInvalidoError(f"sem *fact* `price` inteiro para {sku!r}")
            partes.append(preco_display(centimos, oferta.preco_tipo))
        elif campo == "stock":
            fact = _fact(facts, kind="stock", sku=sku)
            quantos = _inteiro(fact.value) if fact is not None else None
            if quantos is None:
                raise BlocoInvalidoError(f"sem *fact* `stock` inteiro para {sku!r}")
            # KAM-358 («Esconder os dois»): o numero exacto nao sai; so a falta.
            partes.append("sem stock" if quantos <= 0 else "em stock")
        elif campo == "qty":
            fact = _fact(facts, kind="qty", sku=sku)
            unidades = _inteiro(fact.value) if fact is not None else None
            if unidades is None or unidades <= 0:
                raise BlocoInvalidoError(f"sem *fact* `qty` positivo para {sku!r}")
            partes.append(quantidade_display(unidades))
    if not partes:
        # `show: []` e a lista dos pendentes ao dono (KAM-220): o lojista
        # responde pelo `sku`, e a decisao do KAM-358 e sobre o que o cliente ve.
        return sku
    if por_unidade:
        i = list(mostrar).index("qty")
        partes[i : i + 2] = [f"{partes[i]} × {partes[i + 1]}"]
    return " - ".join(partes)


def _media(bloco: dict, por_sku: dict[str, Oferta]) -> str:
    """O `media_ref` da oferta que o bloco `media` cita (KAM-357).

    **Mesma regra do `item`**: so um `sku` que esta no *output* da tool, e e o
    *render* que poe o `media_ref` (o modelo nunca o escreve, ADR-007). Levanta
    sem `sku`, com um `sku` fora do *output*, ou com uma oferta sem `media_ref` —
    um bloco `media` so se emite quando a oferta tem imagem, e um `media_ref` nulo
    e a degradacao a so-texto (nao emitir o bloco), nao um bloco meio-preenchido.
    """
    sku = bloco.get("sku")
    if not isinstance(sku, str) or not sku:
        raise BlocoInvalidoError("um bloco `media` sem `sku` nao se pode citar")
    oferta = por_sku.get(sku)
    if oferta is None:
        raise BlocoInvalidoError(f"o `sku` {sku!r} nao esta no *output* da tool")
    if not oferta.media_ref:
        raise BlocoInvalidoError(
            f"a oferta {sku!r} nao tem `media_ref`: um bloco `media` so se emite "
            "com imagem (sem ela nao ha bloco, e degrada a so-texto)"
        )
    return oferta.media_ref


def _titulo_de_linha(nome: str, sku: str, maximo: int = MAXIMO_DO_TITULO_DE_LINHA) -> str:
    """O nome da oferta no tecto da Meta, cortado com reticencias.

    **Cortado e nao recusado**: o nome e um rotulo e o `sku` vai no id, pelo que
    um nome longo nao muda o que o toque escolhe. **O corte nunca parte um
    numero**: «1500ml» cortado no meio dizia «15…», um numero que nenhum *fact*
    sustenta (ADR-007); a sequencia de digitos partida sai inteira do rotulo.
    Um nome vazio (a oferta da negociacao nasce assim) da o `sku`, porque a Meta
    recusa uma linha sem titulo.
    """
    nome = nome.strip() or sku
    if len(nome) <= maximo:
        return nome
    corte = nome[: maximo - 1]
    if nome[maximo - 1].isdigit():
        corte = corte.rstrip("0123456789")
    return (corte.rstrip() or nome[: maximo - 1]) + "…"


def _lista_do_carrinho(
    bloco: dict, facts: tuple[Any, ...], por_sku: dict[str, Oferta]
) -> list[dict[str, str]]:
    """As linhas de uma lista do carrinho de varias linhas (KAM-392)."""
    cart_id = bloco.get("cart_id")
    if not isinstance(cart_id, str) or not cart_id:
        raise BlocoInvalidoError("uma `lista` do carrinho cita o `cart_id`")
    opcoes = bloco["opcoes"]
    p = PREFIXO_DO_CARRINHO
    da_entrega = (
        [{"id": MODO_POR_MUDAR, "titulo": titulo_do_botao(MODO_POR_MUDAR)}] if bloco.get("entrega") else []
    )
    if opcoes == "carrinho":
        return [
            {"id": f"{p}mais", "titulo": TITULO_DE_CONTINUAR},
            {"id": f"{p}alterar:{cart_id}", "titulo": TITULO_DE_ALTERAR},
            {"id": f"{p}remover:{cart_id}", "titulo": TITULO_DE_REMOVER},
            *da_entrega,
            {"id": "falar_com_humano", "titulo": TITULOS["falar_com_humano"]},
        ]
    if opcoes == "rever":
        # KAM-398: o que se altera antes de confirmar.
        nome = {"id": f"{p}nome:{cart_id}", "titulo": TITULO_DO_NOME}
        ponto = {"id": f"{p}ponto:{cart_id}", "titulo": TITULO_DE_MUDAR_O_PONTO}
        return [
            *([nome] if bloco.get("com_nome") else []),
            *da_entrega,
            *([ponto] if bloco.get("com_ponto") else []),
            {"id": f"{p}mudar:{cart_id}", "titulo": TITULO_DO_CARRINHO},
            {"id": "falar_com_humano", "titulo": TITULOS["falar_com_humano"]},
        ]
    if opcoes == "cart_qtd":
        sku, linha = bloco.get("sku"), bloco.get("linha")
        if sku not in por_sku or not isinstance(linha, int):
            raise BlocoInvalidoError("as quantidades do carrinho citam um `sku` e a sua linha")
        return [
            {"id": f"{p}qtd:{cart_id}:{linha}:{n}", "titulo": str(n)}
            for n in _quantidades(bloco, facts)
        ]
    linhas: list[dict[str, str]] = []
    accao = "alterar" if opcoes == "cart_alterar" else "remover"
    for i, sku in enumerate(bloco.get("skus") or ()):
        oferta = por_sku.get(sku)
        if oferta is None:
            raise BlocoInvalidoError(f"o `sku` {sku!r} nao esta no *output* da tool")
        titulo = _titulo_de_linha(oferta.nome, sku)
        linha_da_lista = {"id": f"{p}{accao}:{cart_id}:{i}", "titulo": titulo}
        if titulo != oferta.nome.strip():
            # Dois nomes longos iguais ate ao corte nao se distinguiam na lista.
            linha_da_lista["descricao"] = _titulo_de_linha(oferta.nome, sku, MAXIMO_DA_DESCRICAO)
        linhas.append(linha_da_lista)
    return linhas


def _linha_da_loja(facts: tuple[Any, ...], fact_id: object) -> str:
    """O texto de um *fact* `store_line`, tal e qual. Levanta sem ele, como o `total`."""
    fact = _fact(facts, kind="store_line", fact_id=_exigir_fact_id({"type": "store_line", "fact_id": fact_id}))
    if fact is None or not isinstance(fact.value, str) or not fact.value or "\n" in fact.value:
        raise BlocoInvalidoError(f"sem *fact* `store_line` de uma linha com `fact_id` {fact_id!r}")
    return fact.value


def _lista_dos_pontos(bloco: dict, facts: tuple[Any, ...]) -> list[dict[str, str]]:
    """Os pontos de levantamento: o nome, e por baixo a morada e as horas de hoje (KAM-397)."""
    return [
        {
            "id": f"{PREFIXO_DO_PONTO}{ponto['id']}",
            "titulo": _titulo_de_linha(ponto["nome"], ponto["id"]),
            "descricao": _linha_da_loja(facts, ponto["fact_id"]),
        }
        for ponto in bloco.get("pontos") or ()
    ]


def _lista_da_entrega(bloco: dict, facts: tuple[Any, ...]) -> list[dict[str, str]]:
    """As zonas com o preco de cada uma, ou os bairros de uma (KAM-395)."""
    if bloco["opcoes"] == "zona":
        return [
            {
                "id": f"{PREFIXO_DA_ZONA}{zona['id']}",
                "titulo": _titulo_de_linha(zona["nome"], zona["id"]),
                "descricao": _linha_da_loja(facts, zona["fact_id"]),
            }
            for zona in bloco.get("zonas") or ()
        ]
    return [
        {"id": bairro["id"], "titulo": _titulo_de_linha(bairro["nome"], bairro["id"])}
        for bairro in bloco.get("bairros") or ()
    ]


def _quantidades(bloco: Mapping[str, Any], facts: tuple[Any, ...]) -> range:
    """De um ate ao *fact* `stock`, no maximo dez: nenhum numero sem *fact* (ADR-007).

    Com `stock_por_confirmar` (KAM-679) a loja vende sem garantir quantos ha: as linhas sao sempre as
    mesmas, e por isso nao afirmam nada sobre o stock. So sem o *fact*: havendo-o, manda ele. O `ate`
    encurta-as depois de uma recusa, com o numero que o cliente pediu e nunca com o que ha.
    """
    sku = bloco["sku"]
    fact = _fact(facts, kind="stock", sku=sku)
    if fact is None and bloco.get("stock_por_confirmar") is True:
        ate = bloco.get("ate", QUANTIDADES_SEM_NUMERO)
        if not isinstance(ate, int) or ate < 1:
            raise BlocoInvalidoError("o `ate` de uma lista de quantidades e um inteiro positivo")
        return range(1, min(ate, QUANTIDADES_SEM_NUMERO) + 1)
    quantos = _inteiro(fact.value) if fact is not None else None
    if quantos is None or quantos <= 0:
        raise BlocoInvalidoError(f"sem *fact* `stock` positivo para {sku!r}")
    return range(1, min(quantos, MAXIMO_DE_LINHAS) + 1)


def _numero_do_pedido(fact_id: Any, facts: tuple[Any, ...]) -> str:
    """O numero publico de uma encomenda, do *fact* `order_number` dela (KAM-409)."""
    fact = _fact(facts, kind="order_number", fact_id=_exigir_fact_id({"fact_id": fact_id}))
    if fact is None or not isinstance(fact.value, str) or not fact.value:
        raise BlocoInvalidoError(f"sem *fact* `order_number` com `fact_id` {fact_id!r}")
    return fact.value


def _lista_de_encomendas(bloco: dict, facts: tuple[Any, ...]) -> list[dict[str, str]]:
    """Uma linha por encomenda: o numero no titulo, o estado e o total no detalhe (KAM-409).

    O estado e um rotulo de quem pergunta e nao leva digitos; o numero e o total saem dos
    *facts* com o mesmo `fact_id`, e por isso nao se trocam entre linhas.
    """
    linhas: list[dict[str, str]] = []
    for linha in bloco.get("linhas") or ():
        numero = _numero_do_pedido(linha.get("fact_id"), facts)
        rotulo = linha.get("estado")
        if not isinstance(rotulo, str) or not rotulo or _DIGITO.search(rotulo):
            raise BlocoInvalidoError("o estado de uma encomenda e um rotulo sem digitos")
        total = _fact(facts, kind="total", fact_id=linha["fact_id"])
        centimos = _inteiro(total.value) if total is not None else None
        linhas.append(
            {
                "id": f"{OPCOES_DE_ENCOMENDAS[bloco['opcoes']]}{numero}",
                "titulo": f"{ROTULO_DA_ENCOMENDA} {numero}",
                "descricao": rotulo if centimos is None else f"{rotulo} · {kz_display(centimos)}",
            }
        )
    return linhas


def _lista(bloco: dict, facts: tuple[Any, ...], por_sku: dict[str, Oferta]) -> list[dict[str, str]]:
    """As linhas de um bloco `lista`, montadas das ofertas e dos *facts* (KAM-375).

    Levanta, pela razao do `BlocoInvalidoError`, com um conjunto desconhecido,
    um `sku` fora do *output* da tool, sem o *fact* que sustenta o rotulo, com
    zero linhas ou acima dos tectos da Meta.
    """
    opcoes = bloco.get("opcoes")
    prefixo = OPCOES_DE_LISTA.get(opcoes) if isinstance(opcoes, str) else None
    linhas: list[dict[str, str]] = []
    if opcoes in OPCOES_DO_CARRINHO:
        linhas = _lista_do_carrinho(bloco, facts, por_sku)
    elif opcoes == OPCOES_DO_LEVANTAMENTO:
        linhas = _lista_dos_pontos(bloco, facts)
    elif opcoes in OPCOES_DA_ENTREGA:
        linhas = _lista_da_entrega(bloco, facts)
    elif opcoes == OPCOES_DAS_VARIANTES:
        linhas = [
            {"id": v["id"], "titulo": _titulo_de_linha(v["nome"], v["id"])} for v in bloco.get("valores") or ()
        ]
    elif opcoes in OPCOES_DE_ENCOMENDAS:
        linhas = _lista_de_encomendas(bloco, facts)
    elif prefixo is None:
        raise BlocoInvalidoError(
            f"`opcoes` de uma `lista` e um de "
            f"{[*OPCOES_DE_LISTA, *OPCOES_DO_CARRINHO, *OPCOES_DE_ENCOMENDAS, OPCOES_DO_LEVANTAMENTO, *OPCOES_DA_ENTREGA, OPCOES_DAS_VARIANTES]}"
        )
    elif prefixo == PREFIXO_DE_QUANTIDADE:
        sku = bloco.get("sku")
        if not isinstance(sku, str) or sku not in por_sku:
            raise BlocoInvalidoError("uma `lista` de quantidades cita um `sku` do *output* da tool")
        for n in _quantidades(bloco, facts):
            # KAM-458: com o `sku` no id, uma lista antiga nao compra o artigo mostrado depois.
            de = f"{sku}:" if bloco.get("com_sku") else ""
            linhas.append({"id": f"{prefixo}{de}{n}", "titulo": str(n)})
    else:
        skus = bloco.get("skus")
        if not isinstance(skus, (list, tuple)) or not all(isinstance(s, str) and s for s in skus):
            raise BlocoInvalidoError("`skus` de uma `lista` e uma lista de cadeias")
        for sku in skus:
            if not sku_cabe_no_id(sku):
                raise BlocoInvalidoError(f"o `sku` {sku!r} nao cabe num id de opcao")
            oferta = por_sku.get(sku)
            if oferta is None:
                raise BlocoInvalidoError(f"o `sku` {sku!r} nao esta no *output* da tool")
            if oferta.preco_tipo == PRECO_SOB_CONSULTA:
                descricao = SOB_CONSULTA_DISPLAY
            else:
                fact = _fact(facts, kind="price", sku=sku)
                centimos = _inteiro(fact.value) if fact is not None else None
                if centimos is None:
                    raise BlocoInvalidoError(f"sem *fact* `price` inteiro para {sku!r}")
                descricao = preco_display(centimos, oferta.preco_tipo)
            linhas.append(
                {"id": f"{prefixo}{sku}", "titulo": _titulo_de_linha(oferta.nome, sku), "descricao": descricao}
            )
        mais = bloco.get("mais")
        if mais is not None:
            # KAM-356 dentro da lista: o «ver mais» da paginacao e a ultima linha,
            # com o cursor opaco no id, e nao um botao — uma mensagem nao leva os dois.
            if not isinstance(mais, str) or not mais:
                raise BlocoInvalidoError("o `mais` de uma `lista` e o cursor da pagina seguinte")
            linhas.append({"id": f"{PREFIXO_DE_MAIS}{mais}", "titulo": TITULO_DE_MAIS})
    ids = [linha["id"] for linha in linhas]
    if not linhas:
        raise BlocoInvalidoError("uma `lista` sem linhas nao e um bloco")
    if len(linhas) > MAXIMO_DE_LINHAS:
        raise BlocoInvalidoError(
            f"{len(linhas)} linhas passa o limite de {MAXIMO_DE_LINHAS} da Meta (§8.2)"
        )
    if len(set(ids)) != len(ids):
        raise BlocoInvalidoError("uma `lista` com dois ids iguais: o toque nao decidia qual")
    if any(len(i) > MAXIMO_DO_ID_DE_LINHA for i in ids):
        raise BlocoInvalidoError(f"um id de linha passa os {MAXIMO_DO_ID_DE_LINHA} caracteres da Meta")
    if any(len(linha.get("descricao", "")) > MAXIMO_DA_DESCRICAO for linha in linhas):
        raise BlocoInvalidoError(f"uma descricao passa os {MAXIMO_DA_DESCRICAO} caracteres da Meta")
    return linhas


def _pergunta(
    bloco: dict, facts: tuple[Any, ...], por_sku: dict[str, Oferta]
) -> tuple[tuple[dict[str, str], ...], tuple[dict[str, str], ...]]:
    """`(botoes, lista)` de um bloco `pergunta`: quem escolhe e o tradutor (KAM-458).

    O bloco traz a declaracao (o nome, a `forma` fixa se a houver, e o `efeito`), as opcoes
    (`ids` de titulo fixo, ou o conjunto de um bloco `lista`) e as `saidas`, por id. **Os
    rotulos montam-se aqui**, da tabela dos titulos, das ofertas e dos *facts*.
    """
    nome, forma = bloco.get("pergunta"), bloco.get("forma")
    if not isinstance(nome, str) or not nome:
        raise BlocoInvalidoError("um bloco `pergunta` diz o nome da pergunta declarada")
    do_conjunto = _lista(bloco, facts, por_sku) if bloco.get("opcoes") is not None else ()
    try:
        opcoes = tuple(Opcao(i, titulo_do_botao(i), detalhe_da_categoria(i)) for i in bloco.get("ids") or ())
        opcoes += tuple(Opcao(l["id"], l["titulo"], l.get("descricao", "")) for l in do_conjunto)
        saidas = tuple(Opcao(i, titulo_do_botao(i)) for i in bloco.get("saidas") or ())
        declaracao = Pergunta(
            nome, forma, razao="a da declaracao" if forma else "", efeito=bool(bloco.get("efeito"))
        )
        return traduzir(declaracao, opcoes, saidas)
    except ValueError as erro:
        raise BlocoInvalidoError(str(erro)) from erro


def renderizar(
    blocos: list[dict],
    facts: tuple[Any, ...] = (),
    ofertas: tuple[Oferta, ...] = (),
) -> Renderizacao:
    """Os blocos do `compose`, preenchidos com *facts*. Uma linha por bloco."""
    por_sku = {o.sku: o for o in ofertas}
    linhas: list[str] = []
    botoes: list[Any] = []
    vinculos: list[tuple[str, str]] = []
    media: str | None = None
    lista: list[dict[str, str]] = []

    for bloco in blocos:
        if not isinstance(bloco, dict):
            raise BlocoInvalidoError("cada bloco e um objecto")
        tipo = bloco.get("type")
        if tipo not in BLOCOS:
            raise BlocoInvalidoError(f"{tipo!r} nao e um bloco: {list(BLOCOS)}")

        if tipo == "text":
            texto = bloco.get("text", "")
            if not isinstance(texto, str):
                raise BlocoInvalidoError("`text` tem de ser uma cadeia")
            # **Nao basta procurar digitos.** A revisao adversarial mediu-o: um
            # bloco `text` com «A camisa custa doze mil Kz» renderizava sem
            # erro, e com um *fact* `total` de 12 000 Kz passava a camada 2 —
            # prosa monetaria escrita pelo modelo a chegar ao cliente, no sitio
            # onde esta regra existe para o impedir. Pergunta-se ao extractor,
            # que e quem sabe o que e um numero.
            from .extraccao import extrair

            if _DIGITO.search(texto) or any(
                linha.numeros for linha in extrair(texto)
            ):
                raise BlocoInvalidoError(
                    "um bloco `text` nao leva numeros, nem em digitos nem por "
                    "extenso: citam-se por referencia (§9.1, proposta 02-A)"
                )
            linhas.append(texto)
        elif tipo == "item":
            linhas.append(_item(bloco, facts, por_sku))
            vinculos.append((linhas[-1], bloco["sku"]))
        elif tipo == "total":
            fact = _fact(facts, kind="total", fact_id=_exigir_fact_id(bloco))
            centimos = _inteiro(fact.value) if fact is not None else None
            if centimos is None:
                raise BlocoInvalidoError(
                    f"sem *fact* `total` inteiro com `fact_id` {bloco.get('fact_id')!r}"
                )
            rotulo = bloco.get("rotulo", ROTULOS_DO_TOTAL[0])
            if rotulo not in ROTULOS_DO_TOTAL:
                raise BlocoInvalidoError(f"o `rotulo` de um `total` e um de {list(ROTULOS_DO_TOTAL)}")
            linhas.append(f"{rotulo}: {kz_display(centimos)}")
        elif tipo == "encomenda":
            numero = _numero_do_pedido(bloco.get("fact_id"), facts)
            linhas.append(f"{ROTULO_DA_ENCOMENDA} {numero}")
        elif tipo == "datetime":
            fact = _fact(facts, kind="datetime", fact_id=_exigir_fact_id(bloco))
            if fact is None or not isinstance(fact.value, str):
                raise BlocoInvalidoError(
                    f"sem *fact* `datetime` com `fact_id` {bloco.get('fact_id')!r}"
                )
            linhas.append(datahora_display(fact.value))
        elif tipo == "linhas_da_loja":
            linhas.extend(_linha_da_loja(facts, fact_id) for fact_id in bloco.get("fact_ids") or ())
        elif tipo == "referencia_pagamento":
            linhas.extend(_referencia_pagamento(bloco, facts))
        elif tipo == "media":
            # Nao escreve linha: a imagem sai a parte, com o texto por legenda.
            if media is not None:
                raise BlocoInvalidoError("so uma imagem por mensagem (um bloco `media`)")
            media = _media(bloco, por_sku)
        elif tipo == "lista":
            # Nao escreve linha: as opcoes saem ao lado do texto, como os botoes.
            if lista:
                raise BlocoInvalidoError("so uma `lista` por mensagem")
            lista = _lista(bloco, facts, por_sku)
        elif tipo == "pergunta":
            em_botoes, em_lista = _pergunta(bloco, facts, por_sku)
            if em_lista and lista:
                raise BlocoInvalidoError("so uma `lista` por mensagem")
            lista = [*lista, *em_lista]
            # Um id de titulo fixo sai so pelo id, como no bloco `buttons`.
            fixos = {*(bloco.get("ids") or ()), *(bloco.get("saidas") or ())}
            botoes.extend(b["id"] if b["id"] in fixos else b for b in em_botoes)
        else:  # buttons
            ids = bloco.get("ids", [])
            if not isinstance(ids, (list, tuple)) or not all(isinstance(i, str) for i in ids):
                raise BlocoInvalidoError("`ids` tem de ser uma lista de cadeias")
            if not ids:
                raise BlocoInvalidoError("um bloco `buttons` sem `ids` nao e um bloco")
            if len(ids) > MAX_BOTOES:
                raise BlocoInvalidoError(
                    f"{len(ids)} botoes passa o limite de {MAX_BOTOES} da Meta (§8.2)"
                )
            botoes.extend(ids)

    if lista and botoes:
        # A Meta manda **uma** accao interactiva por mensagem: botoes ou lista.
        raise BlocoInvalidoError("uma mensagem leva botoes ou uma `lista`, nao os dois")
    return Renderizacao(
        texto="\n".join(linhas),
        botoes=tuple(botoes),
        vinculos=tuple(vinculos),
        media=media,
        lista=tuple(lista),
    )
