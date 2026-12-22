"""Se o nome de um artigo deixa a linha de artigo sair (KAM-301).

Com o KAM-295, a guarda de saida recusa uma resposta que leve um numero de nove
ou mais digitos sem moeda nem *fact*. A linha de artigo que o *renderer* escreve
leva o nome que a loja deu ao artigo, pelo que um nome nessas condicoes faz com
que nenhuma resposta sobre esse artigo saia. Este modulo **pergunta a guarda**
se o deixaria, para que a loja seja avisada ao registar ou editar o artigo, em
vez de o descobrir pelo silencio do assistente.

## Pergunta-se a guarda, e nao a uma copia da regra

A linha escreve-se pelo proprio `renderizar` (bloco `item`), e o veredicto e o do
proprio `veredicto_de_saida`, com os mesmos `skus` e `designacoes` que o Vendedor
lhe passa (`vendedor/envio.py`, `guard_out`). Os `dominios_permitidos` ficam na
omissao, que e o que o Vendedor corre hoje: ninguem os preenche. Nenhuma regra
da guarda se repete aqui; se a guarda mudar, o aviso muda com ela.

**Todas as formas da linha que o Vendedor pode escrever** (`_mostrar_de`): so o
nome, o nome com o preco, o nome com o stock, e os tres. O preco e o stock sao os
do artigo quando os ha; o que falta nao se inventa, e a forma que o pede nao se
escreve, como no Vendedor. Um nome que alguma delas recusa leva aviso. O stock
muda com o tempo, e o aviso e sobre os valores do registo.

## E o nome que a `Oferta` recusa

Um nome que a propria `Oferta` recusa (`NomeComPrecoError`: moeda, quatro ou
mais digitos seguidos, um nome que acaba em digito) nao chega a ter linha, e o
Vendedor segue pelo bloco invalido antes da guarda: o artigo tambem nao sai.
**Leva aviso**, por decisao do fundador de 2026-12-04, que vai alem da letra do
criterio 1. A pergunta faz-se a `Oferta`, e nao a uma copia do padrao dela.
"""

from __future__ import annotations

from typing import Final

from ..guardas import veredicto_de_saida
from ..tls.erros import Fact
from ..validador.render import PRECO_SOB_CONSULTA, NomeComPrecoError, Oferta, renderizar

#: O instante dos *facts* da sonda. Nao entra na linha: o `item` nao o escreve.
_INSTANTE: Final = "2026-01-01T00:00:00+00:00"


def _formas(oferta: Oferta, preco_minor: int | None, stock: int | None) -> list[list[str]]:
    """Os `show` que o `_mostrar_de` do Vendedor pode pedir para esta oferta."""
    tem_preco = oferta.preco_tipo == PRECO_SOB_CONSULTA or preco_minor is not None
    formas = [["name"]]
    if tem_preco:
        formas.append(["name", "price"])
    if stock is not None:
        formas.append(["name", "stock"])
        if tem_preco:
            formas.append(["name", "price", "stock"])
    return formas


def nome_nao_sai(
    sku: str,
    nome: str,
    preco_tipo: str,
    *,
    preco_minor: int | None = None,
    stock: int | None = None,
) -> bool:
    """Se a linha de artigo com este nome nao sairia.

    `True` quando a `Oferta` recusa o nome, ou quando alguma das formas da linha
    que o *renderer* escreveria para o artigo tem um veredicto da guarda de
    saida que nao e `ok`. O texto do aviso e de quem chama, e nao repete o nome
    nem o numero.
    """
    try:
        oferta = Oferta(sku=sku, nome=nome, preco_tipo=preco_tipo)
    except NomeComPrecoError:
        # Decisao do fundador de 2026-12-04 (KAM-301, escolha 3): o nome que a
        # `Oferta` recusa tambem nao sai, e tambem leva aviso.
        return True
    facts: list[Fact] = []
    if preco_minor is not None and preco_tipo != PRECO_SOB_CONSULTA:
        facts.append(Fact("sonda-preco", "price", preco_minor, _INSTANTE, sku))
    if stock is not None:
        facts.append(Fact("sonda-stock", "stock", stock, _INSTANTE, sku))
    for mostrar in _formas(oferta, preco_minor, stock):
        linha = renderizar([{"type": "item", "sku": sku, "show": mostrar}], tuple(facts), (oferta,)).texto
        if veredicto_de_saida(linha, skus=(sku,), designacoes=(nome,)) != "ok":
            return True
    return False
