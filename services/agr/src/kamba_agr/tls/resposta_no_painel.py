"""O que o dono ja respondeu no painel, para o WhatsApp o saber (KAM-525).

A pergunta «Escreva o valor que viu na sua app do banco» fica na conversa do dono. Quando ele
responde no painel, ela continua a ser a ultima mensagem, e um valor escrito a seguir e a resposta a
essa pergunta. **Um valor solto respondia a unica cobranca a espera**: com outro cliente a espera do
mesmo total, a resposta a uma confirmava a outra.

    ao responder no painel    a conversa diz que a pergunta ja tem resposta
    um valor solto depois     nao confirma o que ja estava a espera: pede-se o numero do pedido
    sem nada a espera         diz-se que a resposta do painel ja conta

O que decide e a base, e nao o aviso: com a janela fechada ele nao sai, e o valor solto continua a
nao confirmar.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from kamba_core import tenant_guard

from . import orcamento

#: O `canal_msg_id` de uma confirmacao feita no painel.
PREFIXO_DO_PAINEL: Final = "painel.pagamento."

#: Sem nada a espera, durante quanto tempo um valor solto se le como resposta repetida. *Proposta*.
VALIDADE_DA_RESPOSTA: Final = datetime.timedelta(hours=24)

#: A ultima resposta no painel que pode ter deixado uma pergunta por fechar no WhatsApp. Com uma
#: cobranca a espera, so a de **outra**, e so se o dono nao recebeu a pergunta desta entre essa
#: resposta e a mensagem que agora escreveu: sem isso nao se sabe a qual das duas o valor responde.
#: Uma pergunta que esteve retida e sai neste mesmo turno ainda ele nao a leu, e por isso nao conta.
#: O valor errado no painel (`rejeita`) tambem deixa a pergunta da outra; sem nada a espera, nao.
SQL_RESPONDIDA_NO_PAINEL: Final = (
    "SELECT o.numero_publico, m.decisao FROM platform.manual_confirmations m "
    "JOIN platform.payment_charges c ON c.tenant_id = m.tenant_id AND c.id = m.charge_id "
    "JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    "WHERE m.tenant_id = %s AND starts_with(m.canal_msg_id, %s) "
    "AND m.decisao IN ('confirma', 'parcial', 'exige_segunda', 'retem', 'rejeita') "
    "AND ((%s::uuid IS NULL AND m.decisao <> 'rejeita' AND m.criado_at > %s) "
    "OR (m.charge_id <> %s::uuid AND m.criado_at >= COALESCE((SELECT max(r.criado_at) "
    "FROM platform.agent_replies r "
    "JOIN platform.conversations k ON k.tenant_id = r.tenant_id AND k.id = r.conversation_id "
    "WHERE r.tenant_id = m.tenant_id AND r.contact_id = %s AND r.criado_at < k.last_inbound_at "
    "AND starts_with(r.chave, %s) AND strpos(r.chave, ':aviso_ao_dono') > 0 "
    "AND strpos(r.chave, ':comprovativo:') = 0), '-infinity'))) "
    "ORDER BY m.criado_at DESC, m.id DESC LIMIT 1"
)

#: A pergunta desta cobranca saiu no WhatsApp do dono.
SQL_PERGUNTADA: Final = (
    "SELECT 1 FROM platform.agent_replies WHERE tenant_id = %s AND contact_id = %s "
    "AND starts_with(chave, %s) AND strpos(chave, ':aviso_ao_dono') > 0 "
    "AND strpos(chave, ':comprovativo:') = 0 LIMIT 1"
)

# --------------------------------------------------------------- os textos
#
# *Proposta*, todos. Nenhum diz o valor (KAM-403).

CONFIRMADO: Final = (
    "Confirmou no painel o pagamento do pedido {numero_publico}. Já não precisa de escrever o valor aqui."
)
PARTE: Final = (
    "Registou no painel uma parte do pagamento do pedido {numero_publico}. Quando receber o resto, "
    "escreva o número do pedido e o valor do resto."
)
POR_CONCLUIR: Final = (
    "Já tenho a sua confirmação do pedido {numero_publico}, feita no painel, e não precisa de escrever "
    "o valor aqui. O pedido ainda não está pago: veja no painel o que falta."
)
#: Em numerario, um pagamento retido confirma-se outra vez no dia seguinte.
RETIDO_EM_NUMERARIO: Final = (
    "O pagamento do pedido {numero_publico} ainda não ficou confirmado: passou o limite de confirmações "
    "da loja. Guarde o dinheiro e confirme outra vez amanhã, no painel ou aqui."
)
#: O que se diz na conversa depois de cada decisao. Uma `rejeita` deixa a pergunta por responder.
AO_RESPONDER: Final = {
    "confirma": CONFIRMADO,
    "parcial": PARTE,
    "exige_segunda": POR_CONCLUIR,
    "retem": POR_CONCLUIR,
}

NADA_MUDOU: Final = (
    "Já respondeu no painel ao pagamento do pedido {respondido}, e este valor não mudou nada."
)
DE_OUTRO_PEDIDO: Final = (
    "Se é do pedido {numero_publico}, escreva o número do pedido e o valor, assim: {numero_publico} <valor>."
)
#: A pergunta pelo valor, quando um valor solto ja nao chega.
PEDE_COM_O_NUMERO: Final = (
    "Para confirmar o pagamento do pedido {numero_publico}, escreva o número do pedido e o valor, "
    "assim: {numero_publico} <valor>. Uma resposta sem o valor não confirma o pagamento."
)
DE_QUALQUER_OUTRO: Final = "Se é de outro pedido, escreva o número do pedido e o valor."
DO_RESTO: Final = (
    "Se recebeu o resto, escreva o número do pedido e o valor do resto, assim: {respondido} <valor>."
)


@dataclass(frozen=True, slots=True)
class Respondida:
    numero_publico: str
    decisao: str


def ler(
    ligacao: Any, tenant_id: str, dono: str, charge_id: str | None, agora: datetime.datetime
) -> Respondida | None:
    """A resposta no painel a que um valor solto pode referir-se, em vez da cobranca `charge_id`."""
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(
            SQL_RESPONDIDA_NO_PAINEL,
            (tenant_id, PREFIXO_DO_PAINEL, charge_id, agora - VALIDADE_DA_RESPOSTA, charge_id, dono,
             f"pagamento:{charge_id}:"),
        )
        linha = cursor.fetchone()
    return None if linha is None else Respondida(str(linha[0]), str(linha[1]))


def frase(respondida: Respondida, a_espera: str | None) -> str:
    """O que o dono ouve a um valor solto. `a_espera`: o pedido que ele ainda nao confirmou."""
    if a_espera is not None:
        resto = DE_OUTRO_PEDIDO
    elif respondida.decisao == "parcial":
        resto = DO_RESTO
    else:
        resto = DE_QUALQUER_OUTRO
    return f"{NADA_MUDOU} {resto}".format(respondido=respondida.numero_publico, numero_publico=a_espera)


def dizer_na_conversa(
    ligacao: Any,
    tenant_id: str,
    dono: str,
    charge_id: str,
    numero_publico: str,
    decisao: str,
    numerario: bool,
    canal_msg_id: str,
    agora: datetime.datetime,
    suprimido: Callable[[str], None] | None = None,
) -> str | None:
    """Fecha na conversa a pergunta que la ficou. `None` se nunca se perguntou, ou se nao pode sair.

    A chave e a da resposta no painel: o mesmo pedido repetido nao o diz duas vezes.
    """
    modelo = RETIDO_EM_NUMERARIO if numerario and decisao == "retem" else AO_RESPONDER.get(decisao)
    if modelo is None:
        return None
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        cursor.execute(SQL_PERGUNTADA, (tenant_id, dono, f"pagamento:{charge_id}:"))
        if cursor.fetchone() is None:
            return None
        return orcamento.avisar_o_dono(
            cursor,
            tenant_id,
            modelo.format(numero_publico=numero_publico),
            f"pagamento:{charge_id}:{canal_msg_id}:respondido_no_painel",
            agora,
            suprimido,
        )
