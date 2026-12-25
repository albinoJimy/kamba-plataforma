"""A pessoa que vai dar a segunda confirmacao prova o telefone dela (KAM-433).

    o dono pede no painel -> o painel mostra-lhe um codigo
    a pessoa escreve «EQUIPA <codigo>» a loja, do telefone dela
    o dono e avisado, e 72 h depois o lote regista-a

O que cada processo pode fazer esta na revisao `0127`: aqui so se diz que contacto escreveu o
codigo, e que o dono foi avisado. **As 72 h contam do aviso.** Com a janela do dono fechada ele nao
sai, e entrega-se quando ele escrever (`avisar`), como os outros avisos (KAM-368).

A mensagem nunca chega ao modelo, certa ou errada: leva um codigo.
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import re
from collections.abc import Callable
from typing import Any, Final

from kamba_core import tenant_guard

from ..contexto import PERSONA_DONO
from ..saida import INICIO_DO_TURNO, gravar_resposta
from . import orcamento
from .segunda_pessoa import PRAZO_S, SQL_JA_RESPONDIDA, PortaComSegundaPessoa

#: O alfabeto e o do painel (`painel/segunda_pessoa.ts`): sem 0, 1, I, L e O. O codigo leva sempre um
#: algarismo, e e por ele que «equipa bermudas» segue como conversa.
MENSAGEM_COM_CODIGO: Final = re.compile(
    r"\s*equipa[\s:-]+(?=.*[2-9])([2-9A-HJKMNP-Z]{4})[\s-]?([2-9A-HJKMNP-Z]{4})[\s.]*", re.IGNORECASE
)

# *Proposta*, todos: o Armando aprova-os antes de a flag se ligar em producao.
TEXTOS: Final = {
    "provado": (
        "Obrigado, o código está certo. O dono da loja é avisado, e 72 horas depois desse aviso já "
        "pode dar a segunda confirmação dos pagamentos. Até lá não tem de fazer nada."
    ),
    "ja_provado": (
        "Este código já foi aceite, não tem de o escrever outra vez. Pode dar a segunda confirmação dos "
        "pagamentos 72 horas depois de o dono da loja ser avisado."
    ),
    "e_o_dono": (
        "Este código é para a outra pessoa escrever, do telefone dela. O seu número já é o do dono "
        "da loja."
    ),
    "ja_confirma": "O seu número já pode dar a segunda confirmação dos pagamentos desta loja.",
    "invalido": (
        "Este código não serve ou já passou do prazo. Peça ao dono da loja um código novo, no painel."
    ),
}
AVISO_AO_DONO: Final = (
    "Uma pessoa escreveu o código para dar a segunda confirmação dos pagamentos da sua loja. Começa "
    "a contar daqui a 72 horas. Se não foi a loja que a escolheu, cancele já no painel, em «Segunda "
    "pessoa»."
)

#: A `confirmador_registar` procura o envio pelo principio desta chave. O dia, porque um aviso que o
#: WhatsApp recusou volta a sair, tres dias depois.
CHAVE_DO_AVISO: Final = "segunda_pessoa:{pedido}:aviso_ao_dono:{dia}"

SQL_PROVAR: Final = "SELECT platform.confirmador_provar(%s, %s)"
SQL_POR_AVISAR: Final = "SELECT platform.confirmador_por_avisar()"
SQL_AVISADO: Final = "SELECT platform.confirmador_avisado(%s)"


def ler_codigo(texto: str) -> str | None:
    lido = MENSAGEM_COM_CODIGO.fullmatch(texto)
    return None if lido is None else (lido[1] + lido[2]).upper()


def resumo(codigo: str) -> str:
    """O que a base guarda do codigo. Iguais ao do painel."""
    return hashlib.sha256(codigo.encode()).hexdigest()


def _avisar(
    cursor: Any, tenant_id: str, agora: datetime.datetime, suprimido: Callable[[str], None] | None
) -> bool:
    cursor.execute(SQL_POR_AVISAR)
    linha = cursor.fetchone()
    if linha is None or linha[0] is None:
        return False
    pedido = str(linha[0])
    if orcamento.avisar_o_dono(
        cursor, tenant_id, AVISO_AO_DONO, CHAVE_DO_AVISO.format(pedido=pedido, dia=agora.date()), agora, suprimido
    ) is None:
        return False
    cursor.execute(SQL_AVISADO, (pedido,))
    return True


def avisar(
    ligacao: Any, tenant_id: str, agora: datetime.datetime, suprimido: Callable[[str], None] | None = None
) -> bool:
    """O aviso que ficou por entregar, quando o dono escreve."""
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        return _avisar(cursor, tenant_id, agora, suprimido)


def provar(
    ligacao: Any,
    invocacao: Any,
    codigo: str,
    agora: datetime.datetime,
    *,
    inicio_do_turno: datetime.datetime | None = None,
    suprimido: Callable[[str], None] | None = None,
) -> None:
    """A prova, a resposta e o aviso ao dono, numa transaccao. A mesma mensagem outra vez nao faz nada."""
    tenant_id, contact_id = invocacao.tenant_id, str(invocacao.contact_id).lower()
    chave = f"registo_da_segunda:{invocacao.turn_id}"
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(SQL_JA_RESPONDIDA, (tenant_id, chave))
        if cursor.fetchone() is not None:
            return
        cursor.execute(SQL_PROVAR, (resumo(codigo), contact_id))
        desfecho = cursor.fetchone()[0]
        gravar_resposta(
            cursor,
            {
                "tenant_id": tenant_id,
                "contact_id": contact_id,
                "conversation_id": str(invocacao.conversation_id).lower(),
                "thread_id": f"{tenant_id}:{contact_id}",
            },
            TEXTOS[desfecho],
            chave=chave,
            turno_iniciado_em=inicio_do_turno or agora,
        )
        if desfecho == "provado":
            _avisar(cursor, tenant_id, agora, suprimido)


class PortaComRegisto:
    """A `PortaComSegundaPessoa`, e o registo dela."""

    __slots__ = ("_porta",)

    def __init__(self, porta: PortaComSegundaPessoa) -> None:
        self._porta = porta

    def __getattr__(self, nome: str) -> Any:
        return getattr(self._porta, nome)

    async def segunda_pessoa_escreveu(self, invocacao: Any, texto: str) -> bool:
        """Uma falha **levanta** e o turno repete-se: o codigo nao pode seguir para o modelo."""
        codigo = ler_codigo(texto)
        if codigo is None:
            return await self._porta.segunda_pessoa_escreveu(invocacao, texto)
        await asyncio.wait_for(
            asyncio.to_thread(
                self._com_ligacao,
                provar,
                invocacao,
                codigo,
                self._relogio(),
                inicio_do_turno=INICIO_DO_TURNO.get(),
                suprimido=self._aviso_ao_dono,
            ),
            PRAZO_S,
        )
        return True

    async def ao_dono_escrever(self, invocacao: Any) -> int:
        entregues = await self._porta.ao_dono_escrever(invocacao)
        if getattr(invocacao, "persona", None) != PERSONA_DONO:
            return entregues
        try:
            return entregues + await asyncio.to_thread(
                self._com_ligacao, avisar, invocacao.tenant_id, self._relogio(), self._aviso_ao_dono
            )
        except Exception:  # noqa: BLE001 — a mensagem do dono segue; o registo e o rasto
            self._aviso("registo_da_segunda_aviso_falhou")
            return entregues
