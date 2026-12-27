"""O que o assistente diz ao dono quando a Meta para, limita ou repoe o numero da loja (KAM-441).

O `channel.updated` diz so que alguma coisa mudou. O texto faz-se do que esta em vigor quando a mensagem sai: dois
eventos podem trocar-se na fila, e o dono nao pode ler «parou» de um numero que ja voltou.

A ordem e a do `avisoDoNumero` do core-ts, que escreve a pagina «Canal» do painel; um ensaio confere os codigos. Com o
numero parado, a mensagem nao sai mesmo que se escreva: o envio recusa-a, ela fica guardada, e o dono sabe-o por SMS.
"""

from __future__ import annotations

import datetime
import json
from collections.abc import Mapping
from typing import Any, Final

LUANDA: Final = datetime.timezone(datetime.timedelta(hours=1))

#: *Proposta*, por aprovar pelo fundador. `{ate}` e « até 05/01/2027 às 14:00», ou nada.
TEXTOS_DO_NUMERO: Final[Mapping[str, str]] = {
    "conta_desactivada": (
        "A Meta desactivou a conta de WhatsApp da sua loja. O assistente não recebe nem envia mensagens. Não volte a "
        "ligar o número: fale com a equipa KAMBÁ."
    ),
    "desligado": (
        "O número da sua loja deixou de estar ligado à KAMBÁ, e o assistente não recebe nem envia mensagens. Se o "
        "quer de volta, ligue-o outra vez no painel da loja, em «Canal»."
    ),
    "respostas_bloqueadas": (
        "A Meta não deixa a sua loja enviar mensagens pelo WhatsApp{ate}. As mensagens dos clientes chegam, mas o "
        "assistente não lhes consegue responder."
    ),
    "inicio_bloqueado": (
        "A Meta não deixa a sua loja começar conversas{ate}. O assistente continua a responder a quem lhe escreve, mas "
        "os lembretes e os avisos a quem não escreveu nas últimas 24 horas não saem."
    ),
    "qualidade": (
        "A Meta classificou o número da sua loja com qualidade baixa, porque alguns clientes o bloquearam ou se "
        "queixaram. O assistente responde a quem lhe escreve, mas não começa conversas até a qualidade subir."
    ),
    "pagamento": (
        "Falta um método de pagamento válido na sua conta da Meta. O assistente responde a quem lhe escreve, mas não "
        "começa conversas até o juntar."
    ),
    "conta_em_risco": (
        "A Meta avisou que a conta de WhatsApp da sua loja não cumpre uma regra dela, e pode vir a limitá-la ou a "
        "desactivá-la. Por agora tudo funciona. Fale com a equipa KAMBÁ."
    ),
    "normal": "O número de WhatsApp da sua loja está a funcionar sem limitações da Meta.",
}

SQL_CANAIS: Final = """
  SELECT phone_number_id, estado, motivo_restricao, avisos_meta
    FROM platform.tenant_channels
   WHERE tenant_id = %s AND phone_number_id = ANY(%s)
"""

#: Os assuntos do `avisos_meta` que tiram o numero do ar.
_DESLIGAM: Final = ("parceria", "ligacao", "conta")
#: Quanto vale um dos outros que a Meta deu sem prazo: o `SEM_PRAZO_MS` do core-ts (*proposta*).
SEM_PRAZO: Final = datetime.timedelta(days=7)


def _instante(valor: Any) -> datetime.datetime | None:
    try:
        return datetime.datetime.fromisoformat(str(valor))
    except ValueError:
        return None


def _em_vigor(avisos: Mapping[str, Any], assunto: str, agora: datetime.datetime) -> bool:
    aviso = avisos.get(assunto) or {}
    if aviso.get("activo") is not True:
        return False
    ate, em = _instante(aviso.get("ate")), _instante(aviso.get("em"))
    if ate is None and assunto not in _DESLIGAM and em is not None:
        ate = em + SEM_PRAZO
    return ate is None or ate > agora


def que_aviso(
    estado: str, motivo: str | None, avisos: Mapping[str, Any], agora: datetime.datetime
) -> tuple[str | None, datetime.datetime | None]:
    """O que mais importa dizer, e ate quando. `None` e um canal que a KAMBA parou, de que outros avisos falam."""
    if estado in ("suspenso", "encerrado"):
        return None, None
    if _em_vigor(avisos, "conta", agora) and avisos["conta"].get("motivo") == "account_disabled":
        return "conta_desactivada", None
    if estado == "desligado" or any(_em_vigor(avisos, a, agora) for a in _DESLIGAM):
        return "desligado", None
    if _em_vigor(avisos, "responder", agora):
        return "respostas_bloqueadas", _instante(avisos["responder"].get("ate"))
    if _em_vigor(avisos, "iniciar_conversas", agora):
        return "inicio_bloqueado", _instante(avisos["iniciar_conversas"].get("ate"))
    if estado == "restrito" and motivo in ("quality", "payment_method"):
        return ("qualidade" if motivo == "quality" else "pagamento"), None
    return ("conta_em_risco" if _em_vigor(avisos, "conta_em_risco", agora) else "normal"), None


def textos_dos_numeros(
    cursor: Any, tenant_id: str, numeros: list[str], agora: datetime.datetime
) -> dict[str, str]:
    """O texto de cada numero que tem o que dizer."""
    cursor.execute(SQL_CANAIS, (tenant_id, numeros))
    textos: dict[str, str] = {}
    for numero, estado, motivo, lido in cursor.fetchall():
        que, ate = que_aviso(str(estado), motivo, json.loads(lido) if isinstance(lido, str) else lido, agora)
        if que is not None:
            quando = "" if ate is None else ate.astimezone(LUANDA).strftime(" até %d/%m/%Y às %H:%M")
            textos[str(numero)] = TEXTOS_DO_NUMERO[que].format(ate=quando)
    return textos
