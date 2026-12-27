"""Etapa **ficha**: depois de escolher um artigo, «Comprar», «Ver detalhes» e «Outro produto» (KAM-388)."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from ... import guardas
from ...saida import BOTAO_OUTRO_PRODUTO, BOTAO_PROCURAR, PREFIXO_DE_ABRIR, PREFIXO_DE_COMPRAR, PREFIXO_DE_DETALHES
from ...tls.erros import Fact
from ...validador.render import sku_cabe_no_id
from .apoio import Dependencias, _botao_do_turno, _opcao_do_turno
from .perguntas import perguntar
from .textos import BOTAO_HUMANO, TEXTOS_DA_FICHA


def tocou_em(estado: Mapping[str, Any], prefixo: str) -> bool:
    opcao = _opcao_do_turno(estado)
    return opcao is not None and opcao[0] == prefixo


async def ler_ficha(
    deps: Dependencias, estado: Mapping[str, Any], ofertas: Sequence[Mapping[str, Any]]
) -> tuple[Fact, ...]:
    """A ficha do artigo unico deste turno, uma linha por *fact*; vazio e «nao ha ficha».

    Os *facts* sao `store_line` com o `sku`, que e o que as separa das linhas da loja: estas
    foram escritas por quem vende, e passam pela guarda de saida como o resto do texto. **Uma
    linha que ela recusava cai aqui**: na guarda, calava a resposta inteira. Uma que leve o
    `sku` tambem cai, que e um codigo da loja. Uma leitura que falha so tira a opcao.
    """
    if deps.fichas is None or len(ofertas) != 1 or tocou_em(estado, PREFIXO_DE_COMPRAR):
        return ()
    sku, nome = ofertas[0]["sku"], ofertas[0]["nome"]
    if not sku_cabe_no_id(sku):
        return ()
    try:
        linhas = await asyncio.to_thread(
            deps.fichas.ler, tenant_id=estado["tenant_id"], sku=sku, turn_id=estado["turn_id"]
        )
    except Exception:  # noqa: BLE001 — sem a ficha, o artigo vende-se na mesma
        return ()
    e_codigo = re.search(r"[\W\d_]", sku) is not None
    aceites: list[str] = []
    for linha in linhas:
        # Com as que ja entraram: duas linhas boas podem fazer juntas o que a guarda recusa.
        junto = "\n".join((nome, *aceites, linha))
        if not (e_codigo and sku.lower() in linha.lower()) and (
            guardas.veredicto_de_saida(
                junto, dominios_permitidos=deps.dominios_permitidos, designacoes=(nome,)
            )
            == "ok"
        ):
            aceites.append(linha)
    lido_em = datetime.now(UTC).isoformat()
    return tuple(
        Fact(f"ficha:{n}", "store_line", linha, lido_em, sku=sku) for n, linha in enumerate(aceites)
    )


def _da_ficha(facts: Sequence[Any]) -> list[str]:
    return [f.fact_id for f in facts if f.kind == "store_line" and f.sku is not None]


def linhas_da_ficha(estado: Mapping[str, Any], facts: Sequence[Any]) -> list[dict[str, Any]]:
    """O que o «Ver detalhes» mostra. Um toque antigo pode ja nao ter ficha, e diz-se."""
    if not tocou_em(estado, PREFIXO_DE_DETALHES):
        return []
    ids = _da_ficha(facts)
    if ids:
        return [{"type": "linhas_da_loja", "fact_ids": ids}]
    return [{"type": "text", "text": TEXTOS_DA_FICHA["sem_detalhes"]}]


def ver_detalhes(estado: Mapping[str, Any], sku: str, facts: Sequence[Any]) -> tuple[str, ...]:
    """O botao da ficha, so quando a ha e ainda nao esta a vista."""
    ha = _da_ficha(facts) and not tocou_em(estado, PREFIXO_DE_DETALHES)
    return (f"{PREFIXO_DE_DETALHES}{sku}",) if ha else ()


def perguntar_pelo_artigo(
    estado: Mapping[str, Any],
    oferta: Mapping[str, Any],
    facts: Sequence[Any],
    *,
    compravel: bool,
    carrinho: str | None = None,
) -> list[dict[str, Any]]:
    """Os botoes do artigo mostrado. A quantidade pergunta-se depois do «Comprar».

    `carrinho`: o de quem abriu um produto sugerido (KAM-413), que volta a ele em vez de procurar outro.
    """
    sku = oferta["sku"]
    comprar = (f"{PREFIXO_DE_COMPRAR}{sku}",) if compravel else ()
    # Um preco sob consulta sem a loja a responder a orcamentos: so um colega o diz.
    colega = (BOTAO_HUMANO,) if oferta.get("preco_tipo") == "sob_consulta" else ()
    outro = f"{PREFIXO_DE_ABRIR}{carrinho}" if carrinho else BOTAO_OUTRO_PRODUTO
    ids = (*comprar, *ver_detalhes(estado, sku, facts), outro)
    return [
        {"type": "text", "text": TEXTOS_DA_FICHA["o_que_fazer"]},
        perguntar("artigo", ids=ids, saidas=colega),
    ]


def quer_outro_produto(estado: Mapping[str, Any]) -> bool:
    return _botao_do_turno(estado) in (BOTAO_OUTRO_PRODUTO, BOTAO_PROCURAR)
