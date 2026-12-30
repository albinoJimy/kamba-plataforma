"""A fotografia do artigo (KAM-362): quando se mostra, e quando cabe na mensagem."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any, Final

from ...saida import MAXIMO_DO_TEXTO_COM_BOTOES, RespostaInvalidaError, depois_do_envio, media_da_resposta
from ...validador.render import e_foto_de_produto
from .apoio import Dependencias, _opcao_do_turno

#: O toque numa linha dos resultados: o artigo que o cliente acabou de escolher.
_ESCOLHEU_NA_LISTA = "opt:"
#: De quantos artigos se lembra a conversa. *Proposta*.
_VISTAS: Final = 10


def _primeira_vez(deps: Dependencias, estado: Mapping[str, Any], sku: str) -> bool:
    """A fotografia sai quando o artigo aparece, e nao em cada mensagem sobre ele.

    Os outros toques («Comprar», «Ver detalhes», a quantidade) sao de um artigo que ja esta a vista.
    """
    opcao = _opcao_do_turno(estado)
    if opcao is not None and opcao[0] != _ESCOLHEU_NA_LISTA:
        return False
    return sku not in _vistas(deps, estado)


def _vistas(deps: Dependencias, estado: Mapping[str, Any]) -> dict[str, float]:
    """Os artigos de que a conversa ja levou a fotografia, no prazo do carrinho: passado ele, volta a sair."""
    agora = deps.relogio()
    return {s: em for s, em in (estado.get("fotos_vistas") or {}).items() if 0 <= agora - em <= deps.ttl_do_carrinho_s}


def viu_a_foto(deps: Dependencias, estado: Mapping[str, Any], ref: str | None) -> dict[str, Any]:
    """O delta de quem acabou de enviar a fotografia `ref`, ou nada."""
    skus = [o["sku"] for o in estado.get("ofertas") or () if ref and o.get("media_ref") == ref]
    if not skus:
        return {}
    vistas = {**_vistas(deps, estado), skus[0]: deps.relogio()}
    return {"fotos_vistas": dict(sorted(vistas.items(), key=lambda v: v[1])[-_VISTAS:])}


async def com_a_foto(
    deps: Dependencias, estado: Mapping[str, Any], ofertas: Sequence[dict[str, Any]]
) -> tuple[dict[str, Any], ...]:
    """As ofertas do turno, com a fotografia so no artigo unico que se mostra pela primeira vez.

    A da pesquisa vale; a de um artigo escolhido na lista le-se. Uma leitura que falha so tira a imagem.
    """
    sem = tuple({c: v for c, v in o.items() if c != "media_ref"} for o in ofertas)
    if deps.fotos is None or len(ofertas) != 1 or not _primeira_vez(deps, estado, ofertas[0]["sku"]):
        return sem
    ref = ofertas[0].get("media_ref")
    if not ref:
        try:
            ref = await asyncio.to_thread(deps.fotos.ler, tenant_id=estado["tenant_id"], sku=ofertas[0]["sku"])
        except Exception:  # noqa: BLE001 — sem a imagem, o artigo mostra-se na mesma
            return sem
    return ({**sem[0], "media_ref": ref},) if e_foto_de_produto(ref) else sem


def foto_que_cabe(
    deps: Dependencias,
    estado: Mapping[str, Any],
    ref: str | None,
    texto: str,
    *,
    botoes: Sequence[Any],
    lista: Sequence[Any],
) -> str | None:
    """A chave da fotografia a enviar, ou nada. **Nunca levanta**: a imagem e um extra da resposta.

    Uma lista nao leva imagem, e com botoes o texto tem 1024 caracteres: nos dois casos sai a resposta sem ela. Uma
    resposta que uma pessoa aprovou no concierge tambem sai sem ela, porque o rascunho nao lha mostrou.
    """
    if not ref or deps.fotos is None or lista or (estado.get("concierge") or {}).get("decisao") is not None:
        return None
    if botoes and depois_do_envio(texto) > MAXIMO_DO_TEXTO_COM_BOTOES:
        return None
    try:
        return media_da_resposta(ref, estado["tenant_id"])
    except RespostaInvalidaError:
        return None
