"""O que fazer com um `conversation.order_uncertain`: voltar a perguntar, e dizer como ficou (KAM-440).

O turno que criava a encomenda ficou sem resposta e deixou este evento. Daqui para a frente ninguem
depende de o cliente escrever:

    passou o degrau?     nao  -> volta mais tarde, sem gastar tentativa (`EntregaPorRepetir`)
    o COM diz que existe      -> o numero, se ainda ninguem lho disse
    diz que nao existe        -> passado o prazo do pedido, que nao ficou feita, com o «Confirmar»
    nao diz, ou esta a nascer -> o degrau seguinte; no ultimo, uma pessoa, com a chave da intencao

O modo e o de agora, lido sob a tranca: com um colega vai uma nota, e nao uma mensagem por cima dele.
Com o dono na conversa, ou em pausa, espera-se que ela volte. Passado o ultimo degrau, e quando a nota ao
colega nao entra, a resposta fica nos avisos guardados (`guardados.py`) e pergunta-se outra vez na volta.

**Uma confirmacao mais nova do mesmo rascunho cala as anteriores**: a duvida e a mesma, e o cliente
recebe uma so resposta.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from ..encomenda_incerta import (
    CRIADA,
    IDADE_DEFINITIVA_S,
    INEXISTENTE,
    PRAZO_DA_DUVIDA_S,
    TIPO_DA_INCERTA,
    Situacao,
)
from ..saida import PREFIXO_DE_CONFIRMACAO
from ..tls.preparacao import COLEGA, Passagem
from .envelope import Envelope
from .espera import Espera
from .guardados import ha_um_colega
from .notificacao import Notificacao
from .turnos import Conversa

#: Quando se pergunta outra vez, em segundos desde a falha. A primeira ja foi no proprio turno.
#: *Proposta*, por calibrar: o ultimo e o tempo que um cliente espera antes de ir uma pessoa.
DEGRAUS_S: Final = (10, 30, 90, 180, PRAZO_DA_DUVIDA_S)

#: Porque se chamou uma pessoa. O mesmo motivo da queda do COM no turno (`apoio.MOTIVO_UPSTREAM`).
MOTIVO: Final = "upstream"
#: O nome do *template* que a `Notificacao` exige; nunca sai, porque so se fala com a janela aberta.
TEMPLATE: Final = "encomenda_incerta"

#: Uma encomenda que ja acabou diz-se pelo aviso dela (`order.cancelled`, `order.expired`).
_JA_ACABOU: Final = ("cancelada", "expirada")

#: *Proposta* ao fundador. So ha destes eventos com a `KAMBA_ENCOMENDA_INCERTA` ligada.
TEXTOS_DA_INCERTA: Final = {
    "registado": "Já confirmei: o seu pedido ficou registado. O número é {numero_publico}.",
    "nao_registado": (
        "Já confirmei: o seu pedido não ficou registado, e nada foi cobrado. Se ainda o quiser, toque em "
        "«Confirmar»."
    ),
    "passa_ao_colega": (
        "Ainda não consegui confirmar se o seu pedido ficou registado. Um colega da loja vai ver isso e "
        "responde-lhe aqui. Não precisa de fazer o pedido outra vez."
    ),
}

#: Ao colega, na conversa que ja e dele. *Proposta*. So ele as ve.
NOTAS: Final = {
    "registado": (
        "O pedido que o cliente confirmou ficou registado, com o número {numero_publico}. O assistente "
        "tinha ficado de lho dizer: pode dizer-lho já."
    ),
    "nao_registado": (
        "O pedido que o cliente confirmou não ficou registado. O assistente tinha ficado de lho dizer: "
        "pode dizer-lho já."
    ),
    "por_saber": (
        "O cliente confirmou um pedido e não se sabe se ficou registado. Veja no painel antes de o fazer "
        "outra vez. {chave}"
    ),
}
_COM_CHAVE: Final = "intent_key={intent_key}"
#: Se o COM nunca respondeu ninguem sabe a chave, que so ele deriva: ficam as partes dela.
_SEM_CHAVE: Final = "intent_key=por_saber; draft_id={draft_id}; draft_version={draft_version}"

#: O numero ja foi dito nesta conversa, depois da falha: pela resposta a outro toque, ou pelos dados
#: para pagar.
SQL_NUMERO_DITO: Final = """
  SELECT EXISTS (
    SELECT 1 FROM platform.agent_replies r
     WHERE r.tenant_id = %s AND r.conversation_id = %s AND r.canal = 'whatsapp'
       AND r.criado_at >= %s::timestamptz AND position(%s in r.texto) > 0)
"""

#: O cliente confirmou o mesmo rascunho depois deste, e tambem ficou sem resposta. Tambem no `outbox`: com a
#: relay atrasada, o arquivo ainda nao a tem.
SQL_HA_MAIS_NOVA: Final = f"""
  SELECT EXISTS (
    SELECT 1
      FROM (SELECT envelope FROM platform.events_log
             WHERE tenant_id = %s AND ocorrido_em >= %s::timestamptz
               AND tipo = '{TIPO_DA_INCERTA}' AND agregado_id = %s AND agregado_seq > %s
            UNION ALL
            SELECT envelope FROM platform.events_outbox
             WHERE tenant_id = %s AND agregado_tipo = 'conversation' AND agregado_id = %s
               AND agregado_seq > %s AND tipo = '{TIPO_DA_INCERTA}') l
     WHERE l.envelope->'payload'->>'draft_id' = %s
       AND l.envelope->'payload'->>'draft_version' = %s)
"""

ESPERAR: Final = "esperar"
REGISTADO: Final = "registado"
NAO_REGISTADO: Final = "nao_registado"
POR_SABER: Final = "por_saber"
CALADO: Final = "calado"
#: Ninguem a quem o dizer agora: fica guardado para quando a conversa voltar.
GUARDADO: Final = "guardado"


@dataclass(frozen=True, slots=True)
class Plano:
    """O que sai, decidido antes da transaccao. Vazio: ja esta dito, ou nao ha a quem."""

    motivo: str = CALADO
    cliente: Notificacao | None = None
    nota: str | None = None
    passagem: Passagem | None = None
    guarda: bool = False


def e_da_incerta(tipo: str) -> bool:
    return tipo == TIPO_DA_INCERTA


def proxima_volta(inicio: float, agora: float) -> Espera | None:
    """O degrau seguinte, ou `None` se ja passaram todos."""
    for ate in DEGRAUS_S:
        falta_ms = math.ceil((inicio + ate - agora) * 1_000)
        if falta_ms > 0:
            return Espera(atraso_ms=falta_ms, desde=str(int(inicio * 1_000)))
    return None


def desfecho(lida: Situacao | None, *, idade_s: float, ha_volta: bool) -> str:
    """O que se sabe agora. `lida` e `None` quando o COM nao respondeu."""
    if lida is not None and lida.situacao == CRIADA:
        return CALADO if lida.estado in _JA_ACABOU else REGISTADO
    if lida is not None and lida.situacao == INEXISTENTE and idade_s >= IDADE_DEFINITIVA_S:
        return NAO_REGISTADO
    return ESPERAR if ha_volta else POR_SABER


def _chave(lida: Situacao | None, payload: Mapping[str, Any]) -> str:
    if lida is not None:
        return _COM_CHAVE.format(intent_key=lida.intent_key)
    return _SEM_CHAVE.format(draft_id=payload["draft_id"], draft_version=payload["draft_version"])


def planear(
    que: str, *, envelope: Envelope, lida: Situacao | None, conversa: Conversa, contact_id: str
) -> Plano:
    """A mensagem, a nota ou a passagem de um desfecho que ja nao espera."""
    if que == CALADO:
        return Plano()
    numero = None if lida is None else lida.numero_publico
    chave = _chave(lida, envelope.payload)
    if ha_um_colega(conversa):
        return Plano(que, nota=NOTAS[que].format(numero_publico=numero, chave=chave))
    if conversa.do_humano:
        return Plano(GUARDADO, guarda=True)
    return ao_cliente(que, envelope=envelope, lida=lida, conversation_id=conversa.id, contact_id=contact_id)


def ao_cliente(
    que: str, *, envelope: Envelope, lida: Situacao | None, conversation_id: str, contact_id: str
) -> Plano:
    """O que se diz ao cliente, ou a passagem quando ninguem sabe."""
    if que == CALADO:
        return Plano()
    if que == POR_SABER:
        return Plano(
            que,
            passagem=Passagem(
                contact_id=contact_id,
                conversation_id=conversation_id,
                motivo=MOTIVO,
                resumo=f"motivo={MOTIVO}; pedido=por_confirmar; {_chave(lida, envelope.payload)}",
                mensagem=TEXTOS_DA_INCERTA["passa_ao_colega"],
            ),
        )
    botoes = (
        (f"{PREFIXO_DE_CONFIRMACAO}{envelope.payload['cart_id']}", COLEGA) if que == NAO_REGISTADO else ()
    )
    return Plano(
        que,
        cliente=Notificacao(
            contact_id=contact_id,
            conversation_id=conversation_id,
            texto=TEXTOS_DA_INCERTA[que].format(numero_publico=None if lida is None else lida.numero_publico),
            template=TEMPLATE,
            botoes=botoes,
            so_na_janela=True,
        ),
    )


def numero_dito(cursor: Any, *, tenant_id: str, conversation_id: str, desde: str, numero: str) -> bool:
    cursor.execute(SQL_NUMERO_DITO, (tenant_id, conversation_id, desde, numero))
    return bool(cursor.fetchone()[0])


def ha_mais_nova(cursor: Any, envelope: Envelope) -> bool:
    cursor.execute(
        SQL_HA_MAIS_NOVA,
        (
            envelope.tenant_id, envelope.ocorrido_em, envelope.agregado.id, envelope.agregado.seq,
            envelope.tenant_id, envelope.agregado.id, envelope.agregado.seq,
            envelope.payload["draft_id"], str(envelope.payload["draft_version"]),
        ),
    )
    return bool(cursor.fetchone()[0])
