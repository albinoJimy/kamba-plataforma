"""O aviso a quem passa das 20 mensagens num minuto (KAM-603).

O AGR descarta o que passa do ritmo (`admissao.py`), e isso nao muda. O que mudou: o cliente sabe-o. Antes
tocava em «Confirmar», a mensagem perdia-se, e nada lho dizia.

**Um aviso por cada vez que passa do limite.** Quem decide e o `Admissao.novo_excesso`: enquanto o cliente continuar
a passar, nao sai outro. Uma reaccao ou um autocolante nao pediam resposta, e nao contam. Um aviso por mensagem dava a quem abusa uma maneira de nos fazer escrever.

**O AGR corre em duas replicas, e a memoria do ritmo e de cada uma.** As duas passam do limite quase ao mesmo tempo,
e por isso quem grava o aviso ve primeiro, sob uma tranca da conversa, se a outra ja o gravou no ultimo minuto.

shortcut: numa conversa que se mantenha perto do limite varios minutos, uma replica pode passar um minuto sem
descartes enquanto a outra descarta, e volta a avisar. Nunca mais de um por minuto. Revê-se se o ritmo passar a
contar-se num sitio so.

**So sai quando era o assistente a responder**: a um cliente, com a conversa no assistente, sem uma pessoa da loja a
caminho e sem o contacto bloqueado. O dono fica de fora, porque o limite dele tambem e de uma hora e a frase mentia.

**Sem botoes**, de proposito: um toque dentro do mesmo minuto perdia-se outra vez.

Uma falha nao sobe: a mensagem ja estava descartada, e um 500 aqui punha a fila a repeti-la. O descarte seguinte
tenta outra vez.
"""

from __future__ import annotations

import asyncio
import datetime
from collections.abc import Callable
from typing import Any, Final

from kamba_core import tenant_guard

from .admissao import JANELA_DO_RITMO_S
from .contexto import PERSONA_DONO, InvocacaoDoAgente
from .conversa import contacto_bloqueado_sincrono, ler_palavra_sincrono
from .saida import gravar_resposta
from .turno import TIPOS_IGNORADOS

#: *Proposta*, por aprovar. O minuto e a `JANELA_DO_RITMO_S`, e um ensaio prende os dois.
MSG_MUITAS_MENSAGENS = (
    "Recebi muitas mensagens seguidas e não consegui ler todas. "
    "Espere um minuto e envie outra vez o que falta."
)
_FIM_DA_CHAVE: Final = ":ritmo"
#: Uma replica de cada vez, por conversa, ate ao fim da transaccao.
SQL_TRANCAR: Final = "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))"
SQL_JA_AVISADO: Final = (
    "SELECT 1 FROM platform.agent_replies WHERE tenant_id = %s AND conversation_id = %s "
    f"AND criado_at > now() - make_interval(secs => %s) AND right(chave, {len(_FIM_DA_CHAVE)}) = '{_FIM_DA_CHAVE}' LIMIT 1"
)


def pede_aviso(invocacao: InvocacaoDoAgente) -> bool:
    """A mensagem descartada era de um cliente, e esperava resposta."""
    return invocacao.persona != PERSONA_DONO and invocacao.type not in TIPOS_IGNORADOS


def avisar_sincrono(abrir_ligacao: Callable[[], Any], invocacao: InvocacaoDoAgente) -> bool:
    """Grava o aviso, se for o assistente a ter a palavra. `False` se nao saiu."""
    # Antes de ler a palavra, como no turno: uma pessoa que fale depois disto suprime o aviso no envio.
    inicio = datetime.datetime.now(datetime.UTC)
    ligacao = abrir_ligacao()
    try:
        palavra = ler_palavra_sincrono(ligacao, invocacao)
        if palavra is None or palavra.do_humano or contacto_bloqueado_sincrono(ligacao, invocacao):
            return False
        estado = {
            "tenant_id": invocacao.tenant_id,
            "contact_id": invocacao.contact_id,
            "conversation_id": invocacao.conversation_id,
            "thread_id": invocacao.thread_id,
        }
        with tenant_guard.tx(ligacao, invocacao.tenant_id) as cursor:
            cursor.execute(SQL_TRANCAR, (f"ritmo:{invocacao.conversation_id}",))
            cursor.fetchone()
            cursor.execute(SQL_JA_AVISADO, (invocacao.tenant_id, invocacao.conversation_id, JANELA_DO_RITMO_S))
            if cursor.fetchone() is not None:
                return False
            # A chave nasce do `wamid`: a mesma mensagem entregue duas vezes nao avisa duas.
            chave = f"{invocacao.turn_id}{_FIM_DA_CHAVE}"
            return gravar_resposta(cursor, estado, MSG_MUITAS_MENSAGENS, chave=chave, turno_iniciado_em=inicio) is not None
    finally:
        try:
            ligacao.close()
        except Exception:  # noqa: BLE001 — o aviso ja ficou ou ja falhou
            pass


def avisador(
    abrir_ligacao: Callable[[], Any], *, aviso: Callable[[str], None]
) -> Callable[[InvocacaoDoAgente], Any]:
    """A porta `avisar_o_cliente` da rota do turno: `False` se falhou, e so nesse caso."""

    async def avisar(invocacao: InvocacaoDoAgente) -> bool:
        try:
            saiu = await asyncio.to_thread(avisar_sincrono, abrir_ligacao, invocacao)
        except Exception:  # noqa: BLE001 — ver a nota do modulo
            aviso("ritmo_aviso_falhou")
            return False
        aviso("ritmo_cliente_avisado" if saiu else "ritmo_sem_aviso")
        return True

    return avisar


__all__ = ["MSG_MUITAS_MENSAGENS", "avisador", "avisar_sincrono", "pede_aviso"]
