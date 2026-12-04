"""As subscricoes dos consumidores de `staging` (KAM-279). Corre como o dono das tabelas.

    python db/subscricoes_staging.py

O dicionario §3.48 diz que a linha de `evt_subscricoes` de um consumidor e
**configuracao de implantacao e nao migracao**: uma revisao subscrevia tambem
`prod`, onde o processo nao corre, e o publicador enchia filas sem leitor. Por isso
entra aqui, pelo passo `subscricoes` do `db/preparar_staging.py`.

    com_pagamentos   os dois eventos que pagam, a referencia emitida (1A do
                     KAM-277) e a cobranca expirada (1A do KAM-289), activos e com
                     ordem. Sem eles o consumidor do COM recusa arrancar
                     (`exigirSubscricaoComOrdem`).
    pay              o `order.created` (KAM-278), que o servico de pagamentos le
                     para emitir a referencia. Sem ordem: o `order.created` nao e
                     de `payment.%`, e a ordem por encomenda que a 1A pede e a do
                     consumidor do COM, nao esta. O `pay` tambem so corre aqui
                     (ADR-L013, linha (m)). E o `order.cancelled` e o
                     `order.expired` (KAM-297), para cancelar a referencia ainda
                     pagavel; sem ordem, pela mesma razao.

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
