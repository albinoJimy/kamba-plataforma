"""KAM-595: o `pay` sabe se a conta manual de uma loja diz ao cliente para onde transferir.

Uma loja nova passa a nascer com a conta manual **vazia**: quem escreve o IBAN e o dono, depois. O `pay` so via que
a conta existia, e emitia uma cobranca sem instrucoes nenhumas: a encomenda ficava a espera de um pagamento que
ninguem sabia fazer, e o cliente sem resposta.

O `pay` continua sem ler o IBAN nem o texto do dono (a `0100` e o KAM-402 dizem porque). Le so este sim ou nao, que
a base calcula. O painel do dono (`kamba_identity`) le o mesmo, para lhe dizer o que falta. Com uma coluna gerada nao ha quem a escreva ao contrario, e a regra da loja (a RLS) nao muda.
"""

from __future__ import annotations

from alembic import op

revision = "0206"
down_revision = "0205"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior nao le a coluna.
fase = "expand"


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE platform.payment_accounts
          ADD COLUMN com_instrucoes boolean NOT NULL
          GENERATED ALWAYS AS (iban IS NOT NULL OR btrim(coalesce(manual_instrucoes, '')) <> '') STORED
        """
    )
    op.execute("GRANT SELECT (com_instrucoes) ON platform.payment_accounts TO kamba_pay_encomendas, kamba_identity")


def downgrade() -> None:
    op.execute("ALTER TABLE platform.payment_accounts DROP COLUMN com_instrucoes")
