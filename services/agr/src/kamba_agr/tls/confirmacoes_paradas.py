"""As confirmacoes que a KAMBA parou, do lado de quem escreve a loja (KAM-495).

Quem para e quem levanta e a operacao, pelo acesso de excepcao (KAM-484), e **quem recusa e a base**: as portas da
confirmacao devolvem `rejeita` com o `MOTIVO`, sem mexer na cobranca. Aqui le-se so para nao pedir uma
confirmacao que se vai recusar: nem o aviso ao dono, nem o pedido a segunda pessoa, nem a pergunta pelo
valor. O que ficou por pedir sai com a mesma chave quando ele escrever depois de levantada.

**Nenhum texto diz porque**: pode estar a le-lo quem roubou o telefone.
"""

from __future__ import annotations

from typing import Any, Final

from kamba_core import tenant_guard

#: O `motivo` de uma `rejeita` da base (revisao das confirmacoes paradas).
MOTIVO: Final = "confirmacoes_suspensas"

#: Com `NULL`, so a loja; com um contacto, tambem essa pessoa.
SQL_PARADAS: Final = "SELECT platform.confirmacoes_suspensas(%s::uuid)"

# *Proposta*, os dois: por aprovar pelo Armando.
PARADAS: Final = (
    "A KAMBÁ parou as confirmações de pagamento desta loja, e nada mudou nos pedidos. Fale com a "
    "KAMBÁ para as voltar a ligar."
)
#: Ao dono, quando so a segunda pessoa esta parada.
SEGUNDA_PARADA: Final = (
    "Já tenho a sua confirmação do pedido {numero_publico}, e falta a da outra pessoa da loja. A "
    "KAMBÁ parou as confirmações dessa pessoa: fale com a KAMBÁ. O pedido ainda não está pago."
)


def paradas(cursor: Any, contact_id: str | None = None) -> bool:
    """Na transaccao de quem chama, com o tenant posto."""
    cursor.execute(SQL_PARADAS, (contact_id,))
    linha = cursor.fetchone()
    return bool(linha and linha[0])


def ler(ligacao: Any, tenant_id: str, contact_id: str) -> bool:
    with tenant_guard.tx(ligacao, tenant_id) as cursor:
        return paradas(cursor, contact_id)
