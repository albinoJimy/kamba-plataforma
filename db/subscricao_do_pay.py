"""A subscricao do servico de pagamentos ao `order.created`, so em `staging` (KAM-278).

E um passo do `db/preparar_staging.py`, depois do `alembic`, e corre com o papel que
corre as revisoes (`kamba_migrator`): so o dono da base escreve na `evt_subscricoes`
(`0004`: o `kamba_batch` so le).

## Porque nao e uma revisao Alembic

Decisao tecnica reversivel do KAM-278. As revisoes correm em todos os ambientes, e o
servico de pagamentos so corre em `staging` (ADR-L013, linha (m)): uma revisao
subscrevia tambem `prod`, e o publicador enchia dezasseis filas `evt.pay.p<n>` que
ninguem le. Por ambiente, a subscricao existe onde o consumidor existe. Desfaz-se com
um `DELETE` da linha, e o codigo do servico fica.

A linha e a da forma do `0052`: `exige_ordem` falso (o `order.created` nao e de
`payment.%`, e a ordem por encomenda que a decisao 1A do KAM-277 pede e a do
consumidor do COM, nao esta), a `finalidade` `transacao`, a versao 1 que o COM emite.

Repetir nao estraga: `ON CONFLICT` sobre a chave `(consumer, tipo)` nao duplica a
linha, e **reactiva-a** se alguem a desligou a mao (`activo = false`): correr o
passo e pedir a subscricao. Para a desligar de vez, apaga-se a linha.

    python db/subscricao_do_pay.py      # com KAMBA_DB_NAME e a senha do migrator
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ligacao  # noqa: E402

#: `(consumer, tipo, versao_max, finalidade, exige_ordem)`.
LINHA = ("pay", "order.created", 1, "transacao", False)

SQL = """
    INSERT INTO platform.evt_subscricoes
           (consumer, tipo, versao_max, finalidade, exige_ordem, activo)
    VALUES (%s, %s, %s, %s, %s, true)
    ON CONFLICT (consumer, tipo) DO UPDATE SET activo = true
"""


def subscrever(cursor) -> None:
    cursor.execute(SQL, LINHA)


def main() -> int:
    conn = ligacao.ligar("migrator")
    try:
        cursor = conn.cursor()
        subscrever(cursor)
        conn.commit()
    finally:
        conn.close()
    print(f"subscricao: {LINHA[0]} <- {LINHA[1]} v{LINHA[2]} ({LINHA[3]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
