"""De quem e a encomenda **agora** (KAM-482).

Quando duas fichas do mesmo cliente se fundem (KAM-008), a `orders_mirror.contact_id` fica com o
contacto antigo, de proposito. Quem decide se ela e do cliente que escreve segue a cadeia do
`merged_into`, ate oito passos, como a revisao `0071` e o `contactoVigente` do COM.
"""

from __future__ import annotations


def contacto_vigente(alias: str) -> str:
    """O SQL do contacto que ficou, para o alias de uma tabela com `tenant_id` e `contact_id`."""
    return (
        "(WITH RECURSIVE cadeia(contacto, passos) AS ("
        f"SELECT {alias}.contact_id, 0 UNION ALL "
        "SELECT k.merged_into, f.passos + 1 FROM cadeia f JOIN platform.contacts k "
        f"ON k.tenant_id = {alias}.tenant_id AND k.contact_id = f.contacto "
        "WHERE k.merged_into IS NOT NULL AND f.passos < 8) "
        "SELECT contacto FROM cadeia ORDER BY passos DESC LIMIT 1)"
    )
