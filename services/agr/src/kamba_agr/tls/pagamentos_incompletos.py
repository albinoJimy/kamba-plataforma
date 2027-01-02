"""O pagamento que nao fecha a primeira, do lado da loja (KAM-403).

Com a `KAMBA_PAGAMENTOS_INCOMPLETOS` ligada, o dono confirma qualquer pagamento da conta manual
pela `pagamento_manual_receber`, e ganha uma resposta que nao tinha: «nao recebi».

    «<numero do pedido> <valor>»       o que falta fecha o pedido
    outro valor, uma vez               engano: nada muda, e diz-se como repetir
    o mesmo valor outra vez            recebeu-se uma parte, ou a mais
    «<numero do pedido> nao recebi»    a cobranca volta a por pagar, e o cliente sabe

**O dono nunca ouve o total nem o que falta**: o valor escrito e a prova de que ele o viu, e uma
frase com o numero certo fazia dele uma copia. Quem ouve o que falta e o cliente. Do que ele proprio ja
registou, ouve o valor e a soma (KAM-645): nao lhe dizem nada que ele nao tenha escrito, e um engano ve-se logo.

A recusa le-se por regras, sem LLM, e e uma mensagem **so** disso: «nao recebi 25000 do pedido
X» pode ser o contrario, e pergunta-se. «Ainda nao recebi» tambem nao recusa: uma transferencia
entre bancos demora, e o cliente ouvia que o pagamento dele falhou.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Final

from kamba_core import tenant_guard

from ..validador.normalizacao import kz_display

SQL_RECUSAR: Final = (
    "SELECT recusada, repetida FROM platform.pagamento_manual_recusar("
    "p_charge_id => %s::uuid, p_actor_contact_id => %s::uuid, p_canal_msg_id => %s::text)"
)

_NUMERO: Final = r"[0-9A-HJKMNP-TV-Z]{8}"
_RECUSA: Final = re.compile(
    rf"(?:NAO )?(?:(?:O )?(?:PEDIDO )?(?:N ?[ºO]? )?(?P<antes>{_NUMERO}) |(?:O )?PEDIDO )?"
    r"(?:EU )?NAO (?:RECEBI|ENTROU|CAIU)"
    r"(?: (?:NADA|(?:O |A |ESSE |ESSA |ESTE |ESTA |NENHUM |NENHUMA )?"
    r"(?:DINHEIRO|VALOR|PAGAMENTO|TRANSFERENCIA)(?: NENHUMA?)?))?"
    rf"(?: (?:DO |DESSE |NO )?(?:PEDIDO )?(?P<depois>{_NUMERO}))?(?: OBRIGAD[OA])?",
    re.IGNORECASE,
)

# --------------------------------------------------------------- os textos
#
# *Proposta*, todos: o Armando aprova-os antes de a flag se ligar em producao.

#: No fim da pergunta pelo valor: quem nao recebeu nao tem valor para escrever.
OU_NAO_RECEBEU: Final = "Se não recebeu nada, escreva: não recebi."

#: No fim do aviso ao dono de que o cliente diz que pagou.
SE_NAO_RECEBEU: Final = "Se não recebeu nada, escreva: {numero_publico} não recebi."

PARTE: Final = (
    "Registei essa parte do pagamento do pedido {numero_publico}, e o pedido ainda não está pago. "
    "Digo ao cliente quanto falta, se a conversa dele comigo ainda estiver aberta. Quando receber "
    "o resto, escreva o número do pedido e o valor do resto."
)
#: KAM-645. O mesmo, com o que a base guardou desta vez e ao todo.
PARTE_COM_VALORES: Final = (
    "Registei {registado} do pagamento do pedido {{numero_publico}}. Ao todo já recebeu {recebido}, e o "
    "pedido ainda não está pago. Digo ao cliente quanto falta, se a conversa dele comigo ainda "
    "estiver aberta. Quando receber o resto, escreva o número do pedido e o valor do resto."
)
#: O que se registou com esta mensagem, e a soma das partes. Da base, e nunca de uma conta nossa.
SQL_PARTE_REGISTADA: Final = (
    "SELECT m.valor_declarado_minor, (SELECT sum(t.valor_declarado_minor)::bigint "
    "FROM platform.manual_confirmations t WHERE t.tenant_id = m.tenant_id AND t.charge_id = m.charge_id "
    "AND t.decisao = 'parcial') FROM platform.manual_confirmations m WHERE m.tenant_id = %s AND m.id = %s"
)
VALOR_NAO_BATE: Final = (
    "O valor não bate com o que falta pagar no pedido {numero_publico}, e nada mudou. Veja outra "
    "vez quanto recebeu.\n"
    "Se foi mesmo esse valor, escreva outra vez o número do pedido e o mesmo valor. Se não "
    "recebeu nada, escreva: {numero_publico} não recebi."
)
#: Acima do dobro do pedido nunca se aceita, e repetir nao muda nada.
VALOR_ACIMA: Final = (
    "O valor está muito acima do pedido {numero_publico}, e nada mudou. Se o cliente pagou mais "
    "de um pedido junto, escreva o número de cada um com o valor dele."
)
#: Uma cobranca que ja fechou so se confirma pelo valor inteiro: insistir nao muda nada.
VALOR_NAO_BATE_FORA_DO_PRAZO: Final = (
    "O pedido {numero_publico} já fechou por prazo, e só se confirma pelo valor inteiro. O que "
    "escreveu não bate. Se recebeu outro valor, devolva-o ao cliente ou combine com ele um "
    "pedido novo."
)
FORA_DO_PRAZO: Final = (
    "O pedido {numero_publico} já fechou por prazo, e um valor destes precisa de duas pessoas "
    "antes de fechar. Se recebeu o dinheiro, devolva-o ao cliente ou combine com ele um pedido "
    "novo."
)
RECUSADO: Final = (
    "Registei que não recebeu o pagamento do pedido {numero_publico}. Digo-o ao cliente, se a "
    "conversa dele comigo ainda estiver aberta, e ele pode tentar outra vez. Se o dinheiro "
    "aparecer, escreva o número do pedido e o valor."
)
NADA_A_RECUSAR: Final = (
    "O pedido {numero_publico} não está à espera da sua confirmação, e nada mudou."
)
QUAL_RECUSA: Final = (
    "Tem mais de um pagamento a confirmar. Escreva o número do pedido que não recebeu, assim: "
    "<número do pedido> não recebi."
)
RECUSA_SEM_PAGAMENTO: Final = "Não tem nenhum pagamento à espera da sua confirmação."

#: O valor da segunda pessoa nao e o que a primeira disse: a confirmacao da primeira fica.
SEGUNDA_NAO_BATE: Final = (
    "O valor não é o mesmo que o dono da loja confirmou no pedido {numero_publico}, e o "
    "pagamento ainda não ficou confirmado. Veja outra vez quanto entrou e escreva o número do "
    "pedido e o valor."
)
SEGUNDA_NAO_BATE_AO_DONO: Final = (
    "A outra pessoa da loja escreveu um valor diferente do seu no pedido {numero_publico}, e o "
    "pagamento ainda não ficou confirmado. Pedi-lhe que veja outra vez. Confirme com ela quanto "
    "entrou."
)


@dataclass(frozen=True, slots=True)
class Recusa:
    """A mensagem «nao recebi». `numero` e `None` quando nao diz de que pedido."""

    numero: str | None


def ler_recusa(texto: str) -> Recusa | None:
    """A recusa, ou `None` se a mensagem disser mais alguma coisa."""
    sem_acentos = "".join(
        c for c in unicodedata.normalize("NFD", texto) if not unicodedata.combining(c)
    )
    limpo = " ".join(re.sub(r"[.,:;!?=»«<>\"-]", " ", sem_acentos).split())
    achada = _RECUSA.fullmatch(limpo)
    if achada is None:
        return None
    numeros = {n.upper() for n in (achada["antes"], achada["depois"]) if n}
    return Recusa(numeros.pop() if numeros else None) if len(numeros) < 2 else None


def recusar(
    ligacao: Any, tenant_id: str, contact_id: str, charge_id: str, canal_msg_id: str
) -> bool:
    """`True` se a cobranca voltou a por pagar, agora ou da primeira vez que esta mensagem chegou.

    A accao do dono fica `pendente`: so conta com a cobranca a espera de confirmacao, e serve a
    proxima declaracao do cliente.
    """
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(SQL_RECUSAR, (charge_id, contact_id, canal_msg_id))
        recusada, _repetida = cursor.fetchone()
    return bool(recusada)


def frase(
    decisao: str, motivo: str | None, estado: str | None, parte: tuple[int, int] | None = None
) -> str | None:
    """O que o dono ouve, ou `None` para a frase de sempre (confirmado, segunda pessoa, retido).

    `parte`: o que se registou agora e o que ja se recebeu ao todo, em centimos.
    """
    if decisao == "parcial":
        if parte is None:
            return PARTE
        return PARTE_COM_VALORES.format(registado=kz_display(parte[0]), recebido=kz_display(parte[1]))
    if motivo == "fora_do_prazo":
        return FORA_DO_PRAZO
    if motivo == "valor_acima_do_dobro":
        return VALOR_ACIMA
    if motivo == "valor_nao_bate":
        return VALOR_NAO_BATE_FORA_DO_PRAZO if estado == "expirada" else VALOR_NAO_BATE
    return None
