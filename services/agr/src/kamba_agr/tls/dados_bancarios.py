"""O dono confirma no WhatsApp dele a conta para onde os clientes transferem (KAM-402).

    o dono escreve o banco, o titular e o IBAN no painel -> o painel mostra-lhe um codigo
    o dono escreve «CONTA <codigo>» a loja, do telefone dele
    os dados passam a valer, e ele le os ultimos algarismos do IBAN que ficou

Uma sessao do painel aberta noutra mao nao chega para mudar para onde vai o dinheiro. Quem decide e a
`conta_bancaria_confirmar` (`0143`): o contacto tem de ser o dono, com o codigo no prazo e sem as
confirmacoes da loja paradas. **O mesmo codigo escrito no chat do painel nao conta**: era a mesma
sessao a confirmar-se.

A mensagem nunca chega ao modelo, certa ou errada: leva um codigo.
"""

from __future__ import annotations

import asyncio
import datetime
import re
from collections.abc import Awaitable, Callable
from typing import Any, Final

from kamba_core import tenant_guard

from ..contexto import PERSONA_DONO, PREFIXO_DO_WAMID_DO_PAINEL
from ..saida import CANAL_PAINEL, CANAL_WHATSAPP, INICIO_DO_TURNO, gravar_resposta
from .registo_da_segunda import resumo
from .segunda_pessoa import PRAZO_S, SQL_JA_RESPONDIDA

#: O alfabeto do painel, como no «EQUIPA» do KAM-433. O codigo leva sempre um algarismo, e e por ele
#: que «conta poupança» segue como conversa.
MENSAGEM_COM_CODIGO: Final = re.compile(
    r"\s*conta[\s:-]+(?=.*[2-9])([2-9A-HJKMNP-Z]{4})[\s-]?([2-9A-HJKMNP-Z]{4})[\s.]*", re.IGNORECASE
)

# *Proposta*, todos: o Armando ve-os antes de a flag se ligar em producao.
TEXTOS: Final = {
    "aplicado": (
        "Está feito. A partir de agora os clientes recebem o IBAN que acaba em {fim}, em nome de "
        "{titular}. Se não foi a sua loja que o escreveu, fale já com a KAMBÁ."
    ),
    "repetido": "Este código já foi aceite. Os clientes recebem o IBAN que acaba em {fim}.",
    "paradas": (
        "As confirmações de pagamento da sua loja estão paradas, e até serem retomadas a conta "
        "também não muda. Fale com a KAMBÁ."
    ),
    "dono_recente": (
        "O número do dono mudou há menos de 24 horas. Por segurança, a conta só se pode mudar depois "
        "disso: escreva o código amanhã, ou peça outro no painel."
    ),
    "sem_conta": "A sua loja ainda não recebe por transferência. Fale com a KAMBÁ para a activar.",
    "invalido": "Este código não serve ou já passou do prazo. Peça outro no painel, em «Conta bancária».",
    "no_painel": (
        "Este código escreve-se no WhatsApp, a partir do telefone do dono, na conversa com a loja. "
        "Aqui no painel não conta."
    ),
}

SQL_CONFIRMAR: Final = "SELECT platform.conta_bancaria_confirmar(%s, %s)"
SQL_CONTA: Final = (
    "SELECT iban, titular FROM platform.payment_accounts "
    "WHERE tenant_id = %s AND provider = 'manual' AND estado = 'ativo' AND iban IS NOT NULL"
)


def ler_codigo(texto: str) -> str | None:
    lido = MENSAGEM_COM_CODIGO.fullmatch(texto)
    return None if lido is None else (lido[1] + lido[2]).upper()


def confirmar(
    ligacao: Any, invocacao: Any, codigo: str, agora: datetime.datetime,
    inicio_do_turno: datetime.datetime | None = None,
) -> str | None:
    """A confirmacao e a resposta, numa transaccao. A mesma mensagem outra vez nao faz nada."""
    tenant_id, contact_id = str(invocacao.tenant_id), str(invocacao.contact_id).lower()
    chave = f"conta_bancaria:{invocacao.wamid}"
    no_painel = str(invocacao.wamid).startswith(PREFIXO_DO_WAMID_DO_PAINEL)
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(SQL_JA_RESPONDIDA, (tenant_id, chave))
        if cursor.fetchone() is not None:
            return None
        desfecho, iban, titular = "no_painel", "", ""
        if not no_painel:
            cursor.execute(SQL_CONFIRMAR, (resumo(codigo), contact_id))
            desfecho = str(cursor.fetchone()[0])
        if desfecho in ("aplicado", "repetido"):
            cursor.execute(SQL_CONTA, (tenant_id,))
            conta = cursor.fetchone()
            # «Repetido», numa loja que ja nao tem a conta activa.
            desfecho, iban, titular = ("sem_conta", "", "") if conta is None else (desfecho, *conta)
        gravar_resposta(
            cursor,
            {
                "tenant_id": tenant_id,
                "contact_id": contact_id,
                "conversation_id": str(invocacao.conversation_id).lower(),
                "thread_id": f"{tenant_id}:{contact_id}",
            },
            TEXTOS[desfecho].format(fim=iban[-4:], titular=titular),
            chave=chave,
            canal=CANAL_PAINEL if no_painel else CANAL_WHATSAPP,
            turno_iniciado_em=inicio_do_turno or agora,
        )
    return desfecho


class PortaDosDadosBancarios:
    """Entra na porta das mensagens com codigo do `ExecutorDeTurnos`, a frente da segunda pessoa."""

    __slots__ = ("_abrir", "_aviso", "_seguinte")

    def __init__(
        self,
        abrir_ligacao: Callable[[], Any],
        *,
        aviso: Callable[[str], None],
        seguinte: Callable[[Any, str], Awaitable[bool]] | None = None,
    ) -> None:
        self._abrir = abrir_ligacao
        self._aviso = aviso
        self._seguinte = seguinte

    def _confirmar(self, invocacao: Any, codigo: str, inicio: datetime.datetime | None) -> str | None:
        ligacao = self._abrir()
        try:
            return confirmar(ligacao, invocacao, codigo, datetime.datetime.now(datetime.UTC), inicio)
        finally:
            ligacao.close()

    async def escreveu(self, invocacao: Any, texto: str) -> bool:
        """Uma falha **levanta** e o turno repete-se: o codigo nao pode seguir para o modelo."""
        # «conta 45678923» de um cliente e conversa, e o codigo so serve ao dono.
        codigo = ler_codigo(texto) if invocacao.persona == PERSONA_DONO else None
        if codigo is None:
            return self._seguinte is not None and await self._seguinte(invocacao, texto)
        desfecho = await asyncio.wait_for(
            asyncio.to_thread(self._confirmar, invocacao, codigo, INICIO_DO_TURNO.get()), PRAZO_S
        )
        if desfecho is not None:
            self._aviso(desfecho)
        return True
