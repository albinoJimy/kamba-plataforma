"""O dono aceita ou recusa um pedido, na conversa dele (KAM-432).

Os botoes vem no aviso do pedido (`eventos/ao_dono.py`). Aqui le-se o toque, ou o «aceitar K7PX2QA9»
escrito, e quem decide e o COM. **Um «sim» sem numero mostra os pedidos que esperam, e nunca escolhe um.**
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from typing import Any, Final

from ... import aprovacao_da_loja as loja
from ..vendedor.apoio import Dependencias, _resposta_estatica

INTENCAO: Final = "aprovar_pedido"

#: As palavras soltas de quem responde ao aviso sem dizer a que pedido. Comparam-se sem acentos.
_RESPOSTA_SOLTA: Final = re.compile(r"\W*(?:sim|nao|ok|pode ser|certo|confirmo|esta bem|combinado)\W*")


async def _pendentes(deps: Dependencias, estado: Mapping[str, Any]) -> tuple[loja.PorAprovar, ...]:
    """Levanta `AprovacaoIndisponivel` sem COM."""
    if deps.aprovacoes is None:
        raise loja.AprovacaoIndisponivel("por_ligar")
    return await asyncio.to_thread(
        deps.aprovacoes.pendentes,
        tenant_id=str(estado["tenant_id"]),
        contact_id=str(estado["contact_id"]),
        turn_id=str(estado["turn_id"]),
    )


async def ha_pendentes(deps: Dependencias, estado: Mapping[str, Any]) -> bool:
    try:
        return bool(await _pendentes(deps, estado))
    except loja.AprovacaoIndisponivel:
        return False


async def e_resposta(deps: Dependencias, estado: Mapping[str, Any], botao: str, texto: str) -> bool:
    """Um botao destes, ou um «aceitar» escrito com pedidos a espera ou com o numero de um."""
    if loja.do_botao(botao) is not None:
        return True
    escrita = loja.ler_escrita(texto)
    if escrita is None or deps.aprovacoes is None:
        return False
    return escrita.numero is not None or await ha_pendentes(deps, estado)


async def fala_dos_pendentes(deps: Dependencias, estado: Mapping[str, Any], texto: str) -> bool:
    """`texto` sem acentos: um «sim» solto com pedidos a espera. Pergunta-se de que pedido fala."""
    return _RESPOSTA_SOLTA.fullmatch(texto) is not None and await ha_pendentes(deps, estado)


def _com_lista(texto: str, lista: tuple[dict[str, str], ...], botoes: tuple[str, ...] = ()) -> dict[str, Any]:
    delta = _resposta_estatica(texto)
    delta["draft"].update(botoes=botoes, lista=lista)
    return delta


async def _decidir(
    deps: Dependencias, estado: Mapping[str, Any], order_id: str, motivo: str | None
) -> dict[str, Any]:
    if deps.aprovacoes is None:
        raise loja.AprovacaoIndisponivel("por_ligar")
    resposta = await asyncio.to_thread(
        deps.aprovacoes.decidir,
        tenant_id=str(estado["tenant_id"]),
        contact_id=str(estado["contact_id"]),
        order_id=order_id,
        motivo=motivo,
        turn_id=str(estado["turn_id"]),
    )
    return _resposta_estatica(loja.frase_da_resposta(resposta))


def _porque(pedido: loja.PorAprovar | None) -> dict[str, Any]:
    if pedido is None:
        return _resposta_estatica(loja.TEXTOS_AO_DONO["nao_encontrado"])
    texto = loja.TEXTOS_AO_DONO["porque"].format(numero=pedido.numero)
    return _com_lista(texto, loja.lista_dos_motivos(pedido))


async def tratar(deps: Dependencias, estado: Mapping[str, Any], botao: str, texto: str) -> dict[str, Any]:
    """A resposta ao dono. Sem o COM nada se decide, e di-lo."""
    try:
        return await _tratar(deps, estado, botao, texto)
    except loja.AprovacaoIndisponivel:
        return _resposta_estatica(loja.TEXTOS_AO_DONO["indisponivel"])


async def _tratar(deps: Dependencias, estado: Mapping[str, Any], botao: str, texto: str) -> dict[str, Any]:
    tocado = loja.do_botao(botao)
    if tocado is not None and tocado[0] != loja.RECUSAR:
        return await _decidir(deps, estado, tocado[1], None if tocado[0] == loja.ACEITAR else tocado[0])
    pendentes = await _pendentes(deps, estado)
    if tocado is not None:
        return _porque(next((p for p in pendentes if p.order_id == tocado[1]), None))
    escrita = loja.ler_escrita(texto)
    if escrita is not None and escrita.numero is not None:
        pedido = next((p for p in pendentes if p.numero == escrita.numero), None)
        if pedido is None or not escrita.aceita:
            return _porque(pedido)
        return await _decidir(deps, estado, pedido.order_id, None)
    if not pendentes:
        return _resposta_estatica(loja.TEXTOS_AO_DONO["nao_encontrado"])
    botoes, lista = loja.opcoes([(p.order_id, p.numero) for p in pendentes])
    return _com_lista(loja.TEXTOS_AO_DONO["qual"].format(numero=pendentes[0].numero), lista, botoes)
