"""O pagamento manual nos servicos: o tecto manual no pay e a accao do dono (KAM-318).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## Porque

O fundador decidiu a 2026-12-07 (opcao A) que a fase 1 da demo de `staging` paga
pelo `ManualProvider` (KAM-054), sem a *sandbox* da ProxyPay. O adaptador e a
`0032` existiam, e nada os chamava. Esta revisao da a base as duas coisas que os
servicos precisam e que ainda nao tinham.

## O que muda

* **O `kamba_pay_encomendas` le o tecto manual.** A emissao do `pay` passa a
  chamar o `ManualProvider.createCharge` quando a loja so tem conta `manual`, e o
  adaptador le o `manual_max_minor` (M-2) pela `platform.ten_tecto` — a mesma
  funcao que o `checkCeiling` chama, e nao uma copia da regra. A funcao e
  `SECURITY INVOKER` e le `entitlements`, pelo que o papel precisa das duas: o
  `EXECUTE` nela e o `SELECT` das **tres** colunas que ela le (`tenant_id`,
  `ativo`, `limites`), sob a RLS do tenant da `0002`. Nada mais da tabela.
* **A `owner_actions` aceita `confirmar_pagamento`.** A declaracao do cliente
  abre a accao do dono (decisao 3 do fundador), e a mensagem seguinte do dono
  que seja so um valor responde-lhe. O `CHECK` da `0070` tinha tres tipos.

## O que fica de fora, e porque

**O `pay` nao le as `manual_instrucoes`.** Sao o IBAN ou a carteira que o dono
escreveu, e ficaram fora de todos os papeis do `pay` de proposito (ver as notas
do `db/tests/test_privilegios.py`). Quem as manda ao cliente e o agente, lidas
pelo COM como `kamba_app` (decisao 2 do fundador).

## O `downgrade`

Repoe o `CHECK` com os tres tipos da `0070` e retira as duas concessoes. Falha se
houver accoes `confirmar_pagamento` na tabela, e e de proposito: apagar accoes do
dono para descer era perder o registo de um pagamento por confirmar.

## Numero

`0100`, sobre a `0099` do KAM-308.
"""

from __future__ import annotations

from alembic import op

revision = "0100"
down_revision = "0099"
branch_labels = None
depends_on = None

ACCOES = "platform.owner_actions"
PAPEL_DO_PAY = "kamba_pay_encomendas"
TECTO = "platform.ten_tecto(uuid, text)"

TIPOS_DA_0070 = ("'preco_stock_em_massa'", "'aprovar_conteudo'", "'enviar_proposta'")
#: Literal, e nao `(*TIPOS_DA_0070, ...)`: o gate 3b le a revisao sem a correr.
TIPOS = ("'preco_stock_em_massa'", "'aprovar_conteudo'", "'enviar_proposta'", "'confirmar_pagamento'")


def _tipos(tipos: tuple[str, ...]) -> None:
    op.execute(f"ALTER TABLE {ACCOES} DROP CONSTRAINT owner_actions_tipo_ck")
    op.execute(
        f"ALTER TABLE {ACCOES} ADD CONSTRAINT owner_actions_tipo_ck "
        f"CHECK (tipo IN ({', '.join(tipos)}))"
    )


def upgrade() -> None:
    _tipos(TIPOS)
    op.execute(
        f"GRANT SELECT (tenant_id, ativo, limites) ON platform.entitlements TO {PAPEL_DO_PAY}"
    )
    op.execute(f"GRANT EXECUTE ON FUNCTION {TECTO} TO {PAPEL_DO_PAY}")


def downgrade() -> None:
    op.execute(f"REVOKE EXECUTE ON FUNCTION {TECTO} FROM {PAPEL_DO_PAY}")
    op.execute(f"REVOKE ALL ON platform.entitlements FROM {PAPEL_DO_PAY}")
    _tipos(TIPOS_DA_0070)
