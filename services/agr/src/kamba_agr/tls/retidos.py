"""O que a KAMBA decidiu de um pagamento retido, dito ao dono (KAM-433).

Um limite da loja reteve a confirmacao, e a operacao libertou-a ou recusou-a pelo acesso de excepcao
(`platform.retido_decidir`, `0129`), que grava a fase com o `canal_msg_id` a comecar por `retido:`.
Ninguem lhe escreve nessa altura: a decisao e da base, e nao ha *template* ao dono fora da janela
(KAM-118, KAM-368). Sai quando ele escreve a loja, e so se entretanto nada mudou na cobranca.

Libertado e a faltar a segunda pessoa, o pedido a ela sai tambem aqui.
"""

from __future__ import annotations

import asyncio
import datetime
from collections.abc import Callable
from typing import Any, Final

from kamba_core import tenant_guard

from ..contexto import PERSONA_DONO
from . import confirmacoes_paradas, orcamento
from . import pagamento_manual as pm
from . import segunda_pessoa as sp

# *Proposta*, os tres: o Armando aprova-os antes de a flag se ligar em producao.
LIBERTADO: Final = (
    "A KAMBÁ já verificou o pagamento do pedido {numero_publico}. O pedido está pago."
)
RECUSADO: Final = (
    "A KAMBÁ verificou o pagamento do pedido {numero_publico} e não o confirmou. O pedido não "
    "está pago. Se o dinheiro estiver na conta da loja, fale com a KAMBÁ."
)
RECUSADO_EM_NUMERARIO: Final = (
    "A KAMBÁ verificou o pagamento do pedido {numero_publico} e não o confirmou. O pedido não "
    "está pago. Se a loja tiver o dinheiro, fale com a KAMBÁ."
)

#: O ultimo passo de cada cobranca, quando foi da operacao.
SQL_DECIDIDOS: Final = (
    "SELECT m.charge_id, o.numero_publico, c.metodo, m.canal_msg_id, m.decisao "
    "FROM platform.manual_confirmations m "
    "JOIN platform.payment_charges c ON c.tenant_id = m.tenant_id AND c.id = m.charge_id "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    "WHERE m.tenant_id = %s AND m.criado_at > %s AND m.canal_msg_id LIKE 'retido:%%' "
    "AND NOT EXISTS (SELECT 1 FROM platform.manual_confirmations s WHERE s.tenant_id = m.tenant_id "
    "AND s.charge_id = m.charge_id AND s.fase <> 'comprovativo_cliente' AND s.criado_at > m.criado_at) "
    f"{sp.POR_DIZER_AO_DONO}"
    "ORDER BY m.criado_at, m.id LIMIT 10"
)


def entregar(
    ligacao: Any,
    tenant_id: str,
    agora: datetime.datetime,
    suprimido: Callable[[str], None],
) -> int:
    """Diz ao dono o que a KAMBA decidiu, uma vez por decisao. Devolve quantos avisos sairam."""
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(SQL_DECIDIDOS, (tenant_id, agora - sp.VALIDADE_DO_DESFECHO))
        entregues = 0
        for cobranca, numero, metodo, mensagem, decisao in cursor.fetchall():
            pendente = pm.Pendente(
                None, str(cobranca).lower(), str(numero), metodo == pm.METODO_EM_NUMERARIO
            )
            # A chave do `entregar_desfechos`: um pagamento da segunda pessoa que foi libertado
            # tambem e um desfecho dela, e o dono ouve-o uma vez.
            chave = f"pagamento:{pendente.charge_id}:{mensagem}:segunda_ao_dono"
            modelo = _modelo(cursor, tenant_id, decisao, pendente, agora, suprimido)
            if modelo is not None and orcamento.avisar_o_dono(
                cursor, tenant_id, modelo.format(numero_publico=numero), chave, agora, suprimido
            ):
                entregues += 1
        return entregues


def _modelo(
    cursor: Any,
    tenant_id: str,
    decisao: str,
    pendente: pm.Pendente,
    agora: datetime.datetime,
    suprimido: Callable[[str], None],
) -> str | None:
    if decisao == "confirma":
        return LIBERTADO
    if decisao == "rejeita":
        return RECUSADO_EM_NUMERARIO if pendente.numerario else RECUSADO
    if confirmacoes_paradas.paradas(cursor):
        # Fica por dizer: pedir agora a segunda confirmacao era pedir o que se vai recusar.
        return None
    cursor.execute(sp.SQL_PRIMEIRA, (tenant_id, pendente.charge_id))
    primeira = cursor.fetchone()
    if primeira is None:
        return None
    return sp.AO_DONO[
        sp.pedir_a_segunda(
            cursor, tenant_id, pendente, (str(primeira[0]).lower(), str(primeira[1]).lower()), agora, suprimido
        )
    ]


class PortaComRetidos:
    """A porta dos pagamentos com a `KAMBA_SEGUNDA_PESSOA` ligada, e o que a KAMBA decidiu."""

    __slots__ = ("_porta",)

    def __init__(self, porta: Any) -> None:
        self._porta = porta

    def __getattr__(self, nome: str) -> Any:
        return getattr(self._porta, nome)

    async def ao_dono_escrever(self, invocacao: Any) -> int:
        entregues = await self._porta.ao_dono_escrever(invocacao)
        if getattr(invocacao, "persona", None) != PERSONA_DONO:
            return entregues
        try:
            return entregues + await asyncio.to_thread(
                self._com_ligacao, entregar, invocacao.tenant_id, self._relogio(), self._aviso_ao_dono
            )
        except Exception:  # noqa: BLE001 — a mensagem do dono segue; o registo e o rasto
            self._aviso("retidos_aviso_falhou")
            return entregues
