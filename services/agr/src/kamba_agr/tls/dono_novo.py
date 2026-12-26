"""O dono que trocou de numero ha pouco, e ainda nao confirma pagamentos (KAM-497).

A troca tira logo o anterior de quem confirma (revisao `0141`), e o lote escreve o novo passadas 24 horas (`0127`).
Entre as duas a base recusa o novo com `sem_confirmador`, e numa transferencia essa recusa devolvia a
cobranca a por pagar: o cliente ouvia que falhou. Por isso, nesse intervalo, nao se lhe pede nada e o que
ele escreve nao chega a base.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Final

from kamba_core import tenant_guard

MOTIVO: Final = "dono_em_espera"

#: Trocou de numero, e o lote ainda nao o escreveu como dono na `payment_confirmers`. O que alguem desactivou
#: a mao tem la a linha, e continua a ouvir a recusa da base.
SQL_EM_ESPERA: Final = (
    "SELECT k.papel_mudou_at + interval '24 hours' FROM platform.contacts k WHERE k.tenant_id = %s AND k.papel = 'dono' "
    "AND k.erased_at IS NULL AND k.merged_into IS NULL AND k.papel_mudou_at IS NOT NULL "
    "AND k.contact_id = coalesce(%s::uuid, k.contact_id) "
    "AND NOT EXISTS (SELECT 1 FROM platform.payment_confirmers p "
    "WHERE p.tenant_id = k.tenant_id AND p.contact_id = k.contact_id AND p.papel = 'dono')"
)

#: O lote passa de minuto a minuto; a hora que se diz traz esta folga, e passada outra hora ja e um atraso.
FOLGA: Final = timedelta(minutes=15)
ATRASO: Final = timedelta(hours=1)
LUANDA: Final = timezone(timedelta(hours=1))

# *Proposta*: os tres por aprovar pelo Armando.
_NADA_MUDOU: Final = "Ainda não pode confirmar pagamentos, e nada mudou nos pedidos."
EM_ESPERA: Final = (
    f"{_NADA_MUDOU} Por segurança, depois de mudar o número do dono a loja espera um dia. "
    "Escreva outra vez depois disso."
)
EM_ESPERA_ATE: Final = (
    f"{_NADA_MUDOU} Por segurança, depois de mudar o número do dono a loja espera um dia. "
    "Escreva outra vez a partir das {hora} de {dia}."
)
ATRASADO: Final = f"{_NADA_MUDOU} O registo do seu número está atrasado. Fale com a KAMBÁ."


def frase(desde: datetime, agora: datetime | None = None) -> str:
    """O que se responde a quem ainda nao confirma. `desde`: quando passam as 24 horas dele."""
    if (agora or datetime.now(timezone.utc)) > desde + ATRASO:
        return ATRASADO
    quando = (desde + FOLGA).astimezone(LUANDA)
    return EM_ESPERA_ATE.format(hora=f"{quando:%H:%M}", dia=f"{quando:%d/%m}")


def em_espera(cursor: Any, tenant_id: str, contact_id: str | None = None) -> datetime | None:
    """Quando passam as 24 horas dele, ou `None` se ja confirma. Na transaccao de quem chama, com o tenant posto.

    Com `contact_id`, so se for ele o dono.
    """
    cursor.execute(SQL_EM_ESPERA, (tenant_id, contact_id))
    linha = cursor.fetchone()
    return None if linha is None else linha[0]


def ler(ligacao: Any, tenant_id: str, contact_id: str) -> datetime | None:
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        return em_espera(cursor, tenant_id, contact_id)
