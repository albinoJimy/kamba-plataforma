"""A intencao sem LLM, e o que o modo deterministico serve (criterios 2 e 4).

O criterio 4: «a intencao e decidida sem LLM (identificadores de botao/lista e
palavras-chave); texto livre nao reconhecido devolve o menu, **nao inventa
resposta**».

## Nao ha segundo classificador, e isso e a decisao que importa

A tentacao era escrever aqui um classificador por regras proprio do modo
degradado. Nao se escreve, por uma razao medida: o `intencao_por_regras` da
`leitura.py` **ja** e um classificador por regras sem LLM, com oito padroes afinados
pela revisao adversarial do KAM-031 (o `humano` que exige a pessoa como objecto
do pedido, o `comprar` antes do `encomenda`, o `entrega` que saiu do
`encomenda`). Uma segunda copia divergia dele no dia em que alguem corrigisse
uma — e cada divergencia e uma intencao decidida de duas maneiras no mesmo
produto.

O que **e** deste modulo, e so existe aqui:

1. **os identificadores de opcao** (`menu:*`) traduzidos em intencao — e a porta
   que o menu abre, e nao existia;
2. **a lista fechada do que o modo serve**, que e o que decide se o turno segue
   para um no de trabalho ou volta ao menu.

## O que o modo serve, e porque a pesquisa fica fora

O criterio 2 enumera: menu, lista, estado do pedido, horario/morada, referencia
de pagamento ja emitida, e «falar com humano». **A pesquisa de catalogo nao esta
na lista**, e a lista le-se como fechada.

E uma leitura, e tem custo: o IDX nao e o LLM e **nao** esta em baixo quando o
modelo esta, pelo que servir pesquisa aqui era tecnicamente possivel e mais util
ao cliente. O que o impede e a letra do criterio — e a regra da casa e que,
quando a leitura divergir da letra, se escreve a leitura e se **devolve** a
decisao a quem escreveu o criterio. Esta devolvida na secção de verificacao do
bloco; ate ela voltar, as intencoes `produto`, `preco_stock` e `comprar` **escritas**
caem no menu.

**Tocadas, nao** (KAM-458, decisao do fundador de 2026-12-24): um `opt:`, um `qty:`, um
`mais:` ou um `cart:` dizem no id o que o cliente escolheu, e o `r_intent` deixa-os seguir
como em modo normal. Quem o decide e o toque, e por isso a lista `SERVIDAS` nao muda.

**O `comprar` escrito tambem fica fora, e e a parte menos obvia.** Construir um carrinho
pede o `propose_cart` — uma tool de escrita com preco e stock a serem lidos no
mesmo turno — e o criterio 2 nao a nomeia; o que o criterio **3** nomeia e o
toque em `confirm:{cart_id}` de um carrinho **ja construido**, que e outra coisa.
Servir a compra sem servir a pesquisa dava um carrinho sobre um produto que o
cliente nao pode ter visto neste turno.

**Desde o KAM-290 o `confirmar` tambem chama o `propose_cart`**, e nao contradiz
o paragrafo de cima: propoe outra vez o carrinho **que ja existe**, com as linhas
dele, para o mostrar com um total deste turno depois de um botao velho ou de um
`PRICE_CHANGED`. Nao constroi carrinho de um produto novo.
"""

from __future__ import annotations

import re
from typing import Final

# **Este modulo importa o `apoio`, a `leitura` e os `textos` do Vendedor, e nenhum
# deles importa este no topo.** E a regra que mantem o pacote sem ciclo: quem precisa de uma
# peca do modo degradado (o `classify`, em `classificacao.py`; o `_opcao_do_turno`, em `apoio.py`) faz o *import* **no
# corpo da funcao**, que e o idioma da casa (ver o `_valores_derivados` do
# `metricas.py` e o `pediu_cancelamento` da `leitura.py`). Os nos do sub-grafo entram no grafo pelo `grafo.py`, que
# junta as duas tabelas — e nao pelo `NOS_DO_GRAFO`, que e do `nos.py`.
from ....escolhas import PREFIXO_DE_PAGO
from ....saida import (
    PREFIXO_DA_CATEGORIA,
    PREFIXO_DA_CORRECCAO,
    PREFIXO_DA_FALTA,
    PREFIXO_DO_NAO_RECEBI,
    PREFIXO_DO_NOVO_DIA,
    PREFIXO_DO_RECEBEU,
    RESPOSTAS_DA_CORRECCAO,
    dia_do_id,
    PREFIXO_DA_FORMA,
    PREFIXO_DE_COMPRAR,
    PREFIXO_DE_DESISTIR,
    PREFIXO_DE_DETALHES,
    PREFIXO_DE_REFAZER,
    PREFIXO_DE_RETOMAR,
    PREFIXO_DE_TENTAR,
    PREFIXO_DO_COMPROVATIVO,
    PREFIXO_DO_RESTO,
    PREFIXO_DE_OUTRO_MEIO,
    TITULO_DA_SAIDA,
    categoria_do_id,
    meio_e_referencia,
)
from ....validador.render import (
    MAXIMO_DE_LINHAS,
    FORMA_DO_SKU_NO_ID,
    PREFIXO_DE_ENCOMENDA,
    PREFIXO_DE_QUANTIDADE,
    PREFIXO_DE_RESULTADO,
    PREFIXO_DE_VARIANTE,
)
from ....tls.contexto import PREFIXO_DE_CONFIRMACAO
from ..apoio import numero_do_pedido
from ..leitura import intencao_por_regras
from ..textos import BOTAO_HUMANO
from .textos import OPCAO_HUMANO, OPCAO_LOJA, OPCAO_PEDIDO

#: Cada identificador de opcao, na intencao do §7.3 que ele abre. **Nenhuma
#: intencao nova**: ver o cabecalho do `textos.py`.
#:
#: **E consultado pelo `classify` em TODOS os turnos, degradado ou nao**, e a
#: primeira versao so o consultava em modo degradado — o que era o achado C1 da
#: revisao adversarial, e critico: o `degradado` e um campo **do turno** e o
#: botao **fica no ecra do WhatsApp**, pelo que o turno em que o menu sai
#: reconhecia os identificadores e o turno seguinte, com o modelo recuperado,
#: nao os reconhecia. Um `menu:humano` deixava de abrir *handoff* e o
#: identificador cru ia ao modelo como se fosse texto do cliente.
#:
#: E a mesma licao que o `_CANCELAMENTO` da `leitura.py` pagou, escrita no proprio
#: ficheiro: «o botao `confirm:{cart_id}` da mensagem anterior continua no ecra
#: do WhatsApp». Um identificador nosso nao depende da saude do modelo.
INTENCAO_DA_OPCAO: Final = {
    OPCAO_PEDIDO: "encomenda",
    OPCAO_LOJA: "info_loja",
    OPCAO_HUMANO: "humano",
}

#: KAM-375 (P13 *select-first*). Cada prefixo de conjunto dinamico, na intencao
#: do §7.3 que o toque abre. **Nenhuma intencao nova**, pela razao do mapa de
#: cima: um resultado ou uma variante escolhidos mostram esse artigo
#: (`produto`, aresta 11 -> `retrieve`, que le o `sku` do id e nao pesquisa), e
#: uma quantidade escolhida e a compra do artigo mostrado (`comprar`, aresta 12
#: -> `cart_build`, que le o `n` do id). Consultado em todos os turnos, como o
#: `INTENCAO_DA_OPCAO`: o id resolve-se aqui e **nunca chega ao modelo**.
INTENCAO_DO_PREFIXO: Final = {
    PREFIXO_DE_RESULTADO: "produto",
    PREFIXO_DE_VARIANTE: "produto",
    PREFIXO_DE_QUANTIDADE: "comprar",
    PREFIXO_DA_CATEGORIA: "produto",  # KAM-387: o `retrieve` mostra os artigos dela
    # KAM-388: os dois mostram o artigo; o «Comprar» com a quantidade, o outro com a ficha.
    PREFIXO_DE_COMPRAR: "produto",
    PREFIXO_DE_DETALHES: "produto",
    # KAM-409: os tres sao de um pedido, e o `r_intent` separa o de pagar.
    PREFIXO_DE_ENCOMENDA: "encomenda",
    PREFIXO_DE_PAGO: "encomenda",
    PREFIXO_DE_RETOMAR: "encomenda",
    PREFIXO_DE_TENTAR: "encomenda",  # KAM-403: estes tres vao tambem para o no de pagar
    PREFIXO_DO_RESTO: "encomenda",
    PREFIXO_DE_OUTRO_MEIO: "encomenda",
    PREFIXO_DA_FORMA: "encomenda",  # KAM-400, tambem para o no de pagar
    PREFIXO_DE_REFAZER: "comprar",  # KAM-398: o pedido que expirou volta como carrinho
    PREFIXO_DA_FALTA: "encomenda",  # KAM-406, para o mesmo no
    PREFIXO_DO_NOVO_DIA: "encomenda",  # KAM-408, para o mesmo no
    PREFIXO_DO_RECEBEU: "encomenda",  # KAM-675, para o mesmo no; o «Não recebi» e `humano`
    PREFIXO_DA_CORRECCAO: "encomenda",  # KAM-411, para o mesmo no
    PREFIXO_DE_DESISTIR: "encomenda",  # KAM-399, para o mesmo no: escolher, confirmar ou manter
    PREFIXO_DO_COMPROVATIVO: "encomenda",  # KAM-407, para o mesmo no
}

#: O `numero_publico` num id: o alfabeto do `numero_do_pedido` (`apoio.py`).
_NUMERO_DO_ID: Final = re.compile(r"[0-9A-HJKMNP-TV-Z]{8}")

_UUID_DO_ID: Final = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
#: O id de um artigo em falta, a seguir a saida escolhida (KAM-406).
_FALTA_DO_ID: Final = re.compile(rf"(?:{'|'.join(TITULO_DA_SAIDA)}):{_UUID_DO_ID}")
#: O de uma mudanca que a loja propos, a seguir a resposta (KAM-411).
_CORRECCAO_DO_ID: Final = re.compile(rf"(?:{'|'.join(RESPOSTAS_DA_CORRECCAO)}):{_UUID_DO_ID}")

#: Um `sku` num id de opcao: a mesma forma que o *renderer* exige para o montar
#: (`render.FORMA_DO_SKU_NO_ID`). O id volta do cliente, e o que nao tiver a
#: forma nao e nosso.
_SKU_DO_ID: Final = FORMA_DO_SKU_NO_ID

#: O que vem depois do `sku` num valor de um eixo (KAM-389): o eixo e o valor na forma simples, ou a
#: pagina a seguir a um valor.
_VALOR_DO_ID: Final = re.compile(r"[a-z0-9-]{1,40}:\+?[a-z0-9-]{1,40}")


def opcao_seleccionada(botao: str) -> tuple[str, str] | None:
    """`(prefixo, valor)` de um id de conjunto dinamico, ou `None` (KAM-375).

    **Valida-se a forma**, porque o id chega pelo canal: um `qty:` e um inteiro
    de 1 ao tecto de linhas da lista, com o `sku` antes quando a lista o leva (KAM-458,
    `qty:{sku}:{n}`), um `opt:`/`var:` leva um `sku`, e um `enc:`/`pago:`/`pagar:`/`refazer:` o numero
    publico de um pedido (KAM-409). Um id com
    o prefixo e sem a forma nao e um id nosso e devolve `None` — o `classify`
    trata-o como um botao que nao conhece (`outro`), sem o mandar ao modelo.
    """
    for prefixo in INTENCAO_DO_PREFIXO:
        if not botao.startswith(prefixo):
            continue
        valor = botao[len(prefixo) :]
        if prefixo == PREFIXO_DE_QUANTIDADE:
            sku, _, n = valor.rpartition(":")
            if (
                n.isascii()
                and n.isdigit()
                and 1 <= int(n) <= MAXIMO_DE_LINHAS
                and (_SKU_DO_ID.fullmatch(sku) if ":" in valor else True)
            ):
                return prefixo, f"{sku}:{int(n)}" if sku else str(int(n))
            return None
        if prefixo == PREFIXO_DE_VARIANTE and ":" in valor:
            sku, _, resto = valor.partition(":")
            return (prefixo, valor) if _SKU_DO_ID.fullmatch(sku) and _VALOR_DO_ID.fullmatch(resto) else None
        if prefixo == PREFIXO_DA_CATEGORIA:
            categoria = categoria_do_id(botao)
            return (prefixo, categoria) if categoria is not None else None
        if prefixo == PREFIXO_DA_FALTA:
            return (prefixo, valor) if _FALTA_DO_ID.fullmatch(valor) else None
        if prefixo == PREFIXO_DA_CORRECCAO:
            return (prefixo, valor) if _CORRECCAO_DO_ID.fullmatch(valor) else None
        if prefixo == PREFIXO_DO_NOVO_DIA:
            return (prefixo, valor) if dia_do_id(botao) is not None else None
        if prefixo == PREFIXO_DO_RECEBEU:
            return (prefixo, valor) if re.fullmatch(rf"(?:sim|nao):{_NUMERO_DO_ID.pattern}", valor) else None
        if prefixo == PREFIXO_DE_DESISTIR:
            return (prefixo, valor) if re.fullmatch(rf"(?:sim:|nao:)?{_NUMERO_DO_ID.pattern}", valor) else None
        if prefixo == PREFIXO_DE_REFAZER or INTENCAO_DO_PREFIXO[prefixo] == "encomenda":
            # `forma:{meio}:{numero}` escolhe, e `forma:{numero}` pergunta.
            com_meio = meio_e_referencia(prefixo, botao) if prefixo == PREFIXO_DA_FORMA else None
            numero = com_meio[1] if com_meio else valor
            return (prefixo, valor) if _NUMERO_DO_ID.fullmatch(numero) else None
        return (prefixo, valor) if _SKU_DO_ID.fullmatch(valor) else None
    return None


def intencao_da_opcao(botao: str) -> str | None:
    """A intencao de um id de opcao nosso — `menu:*` ou de conjunto dinamico —, ou `None`."""
    if botao in INTENCAO_DA_OPCAO:
        return INTENCAO_DA_OPCAO[botao]
    escolhida = opcao_seleccionada(botao)
    if escolhida and escolhida[0] == PREFIXO_DE_VARIANTE and ":" in escolhida[1]:
        return "comprar"  # KAM-389: escolher a cor e um passo da compra, e trata-o o `cart_build`
    if escolhida and botao.startswith(PREFIXO_DO_NAO_RECEBI):
        return "humano"  # KAM-675: regista-se e passa a uma pessoa, no `handoff_prepare`
    return INTENCAO_DO_PREFIXO[escolhida[0]] if escolhida else None


#: As intencoes que o modo deterministico **serve**, pela lista do criterio 2.
#: Lista **fechada**: o que ficar fora e for escrito vai ao menu, que e *fail-closed* — o
#: lado seguro de errar e nao inventar resposta. Os toques decide-os o `r_intent` (KAM-458).
SERVIDAS: Final = (
    "confirmar",
    "pagamento_estado",
    "encomenda",
    "info_loja",
    "humano",
)

#: A referencia de um pedido, sozinha num turno. **E a segunda metade do achado
#: C2**: sem ela, um cliente que respondesse `ABC-123` a pergunta do
#: `REFERENCIA_EM_FALTA` caia em `outro` e voltava ao menu — a capacidade «estado
#: do pedido» ficava inalcancavel pelo menu, em ciclo.
#:
#: **Vive aqui e nao no `_REGRAS_DE_INTENCAO` da `leitura.py`**, e e deliberado: no
#: modo normal o modelo trata um turno destes, e acrescentar o padrao as regras
#: do §15.1 era «um caso que o modelo deixa de ver, e tambem um caso que ninguem
#: reve» — a razao que a lista de regras tem escrita.
#:
#: O padrao e **ancorado** e exige um digito: sem a ancora, qualquer frase com
#: uma palavra curta seguida de numero virava consulta de pedido.
_SO_REFERENCIA: Final = re.compile(r"^\s*([A-Za-z]{1,4}-?\d{1,12})\s*[?.!]?\s*$")

#: As intencoes que o modo **nao** serve e que pedem explicacao propria: o
#: cliente perguntou pelo catalogo, e tem de saber que o pedido nao se perdeu.
#: As outras (`outro`) recebem a lista de opcoes.
DE_CATALOGO: Final = ("produto", "preco_stock", "comprar")


def serve(intencao: str | None) -> bool:
    """Se o modo deterministico tem no de trabalho para esta intencao."""
    return intencao in SERVIDAS


def so_uma_referencia(texto: str) -> bool:
    """Se o turno e **so** a referencia de um pedido. Ver o `_SO_REFERENCIA`.

    Ou o numero publico, com algarismos (KAM-426): e o que o cliente tem na mensagem.
    """
    if _SO_REFERENCIA.match(texto):
        return True
    so_ela = re.fullmatch(r"\W*(\w{8})\W*", texto)
    return so_ela is not None and numero_do_pedido(so_ela.group(1)) is not None


def intencao_sem_llm(botao: str, texto: str) -> str:
    """A intencao de um turno degradado. **Nunca chama o modelo.**

    A ordem e a decisao, e e a mesma do `classify` do grafo normal:

    1. um `confirm:{cart_id}` e `confirmar` — e dinheiro, e a intencao esta no
       identificador do botao e nao no texto;
    2. um `menu:*`, ou um id de conjunto dinamico (`opt:`, `var:`, `qty:`,
       KAM-375), e a intencao que ele abre;
    3. o `falar_com_humano`, que ja existia;
    4. as palavras-chave do `intencao_por_regras`;
    5. e, se nada decidir, `outro` — que o `r_intent` manda ao menu.

    **O botao vem antes do texto**, e nao e indiferente: uma mensagem
    interactiva do WhatsApp traz o identificador **e** o rotulo do botao como
    texto, pelo que ler o texto primeiro fazia o rotulo «Falar com um colega»
    casar o padrao `humano` por acidente — e dava a resposta certa pela razao
    errada, que e a classe de defeito que deixa de dar a resposta certa no dia
    em que alguem mudar o rotulo.
    """
    if botao.startswith(PREFIXO_DE_CONFIRMACAO):
        return "confirmar"
    opcao = intencao_da_opcao(botao)
    if opcao is not None:
        return opcao
    if botao == BOTAO_HUMANO:
        return "humano"
    decidida = intencao_por_regras(texto)
    if decidida is None and so_uma_referencia(texto):
        return "encomenda"
    return decidida or "outro"


__all__ = [
    "DE_CATALOGO",
    "INTENCAO_DA_OPCAO",
    "INTENCAO_DO_PREFIXO",
    "SERVIDAS",
    "intencao_da_opcao",
    "intencao_sem_llm",
    "opcao_seleccionada",
    "serve",
    "so_uma_referencia",
]
