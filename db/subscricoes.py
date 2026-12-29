"""As subscricoes dos consumidores de pagamentos, para qualquer ambiente (KAM-279). Corre como o dono das tabelas.

    python db/subscricoes.py

O dicionario §3.48 diz que a linha de `evt_subscricoes` de um consumidor e
**configuracao de implantacao e nao migracao**: uma revisao subscrevia tambem um
ambiente onde o processo nao corre, e o publicador enchia filas sem leitor. Por isso
entra aqui, por um passo da instalacao, depois de o `alembic` acabar.

**Uma lista so, para `staging` e para `prod` (KAM-428):** o ficheiro nao pergunta em
que ambiente esta. Em `staging` corre-o o passo `subscricoes` do
`db/preparar_staging.py`; em `prod` corre-o o mesmo passo quando houver instalacao, e
ate la nada o chama. **Numa loja sem conta de pagamento activa**, o `order.created` do
`pay` acaba numa recusa `sem_conta`, e o cliente recebe essa mensagem.

    com_pagamentos   os dois eventos que pagam, a referencia emitida (1A do
                     KAM-277) e a cobranca expirada (1A do KAM-289), activos e com
                     ordem. Sem eles o consumidor do COM recusa arrancar
                     (`exigirSubscricaoComOrdem`).
    pay              o `order.created` (KAM-278), que o servico de pagamentos le
                     para emitir a referencia. Sem ordem: o `order.created` nao e
                     de `payment.%`, e a ordem por encomenda que a 1A pede e a do
                     consumidor do COM, nao esta. E o `order.cancelled` e o
                     `order.expired` (KAM-297), para cancelar a referencia ainda
                     pagavel; sem ordem, pela mesma razao. E o
                     `order.payment_method_changed` (KAM-400), que anula a cobranca e
                     emite a do meio novo: o consumidor le o meio da encomenda, e por
                     isso a ordem entre duas mudancas nao conta. E o
                     `order.owner_confirmed` (KAM-432), a encomenda que a loja
                     aceitou e so entao se cobra. E o `order.paid` (KAM-555), que
                     anula a cobranca do meio novo quando o cliente pagou a antiga.
    com_reembolsos   o pedido de reembolso, que abre o caso, e a decisao do dono, que
                     o fecha (KAM-404). Sem ordem: o dono so decide sobre um caso que
                     ja esta aberto. Em `prod` o processo corre desligado (KAM-592) e os
                     eventos esperam por ele: trata-os no arranque em que se ligar.

Idempotente: uma linha que ja existe fica activa, com ordem e com a versao daqui. O
dono (`kamba_migrator`) e o unico papel que escreve a tabela: o `kamba_batch` so a le
(revisao `0004`), e o `kamba_app` nem isso.
"""

from __future__ import annotations

import sys

import ligacao

#: `(consumer, tipo, versao_max, finalidade, exige_ordem)`, como a `0052`.
LINHAS = (
    ("com_pagamentos", "payment.confirmed", 1, "transacao", True),
    ("com_pagamentos", "payment.manual_confirmed", 1, "transacao", True),
    ("com_pagamentos", "payment.reference_issued", 2, "transacao", True),
    ("com_pagamentos", "payment.expired", 1, "transacao", True),
    ("pay", "order.created", 1, "transacao", False),
    ("pay", "order.cancelled", 1, "transacao", False),
    ("pay", "order.expired", 1, "transacao", False),
    ("pay", "order.payment_method_changed", 1, "transacao", False),
    ("pay", "order.owner_confirmed", 1, "transacao", False),
    ("pay", "order.paid", 1, "transacao", False),
    ("com_reembolsos", "order.refund_requested", 3, "transacao", False),
    ("com_reembolsos", "order.refund_resolved", 1, "transacao", False),
)

SQL = (
    "INSERT INTO platform.evt_subscricoes "
    "(consumer, tipo, versao_max, finalidade, exige_ordem, activo) "
    "VALUES (%s, %s, %s, %s, %s, true) "
    "ON CONFLICT (consumer, tipo) DO UPDATE SET versao_max = EXCLUDED.versao_max, "
    "finalidade = EXCLUDED.finalidade, exige_ordem = EXCLUDED.exige_ordem, activo = true"
)


def semear(conexao) -> int:
    cursor = conexao.cursor()
    for linha in LINHAS:
        cursor.execute(SQL, linha)
    conexao.commit()
    return len(LINHAS)


def main() -> int:
    conexao = ligacao.ligar("migrator")
    try:
        n = semear(conexao)
    finally:
        conexao.close()
    print(f"subscricoes: {n} linhas activas, com ordem")
    return 0


if __name__ == "__main__":
    sys.exit(main())
