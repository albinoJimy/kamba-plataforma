"""O apagamento a pedido do cliente, aplicado pelo lote (KAM-576).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

**O motivo da espera fica no pedido.** Um pedido por fechar tem de dizer porque: uma retencao legal, uma encomenda por
acabar, uma conversa a decorrer, uma pessoa da loja, ou um sitio que falhou. `NULL` e «ainda ninguem lhe pegou», ou
«esta a andar».

**As leituras.** O `kamba_batch` ja apaga nestas tabelas (0001 e seguintes); para apagar so as linhas de um cliente
precisa de ler de quem elas sao. Sao identificadores, nunca o texto.
"""

from __future__ import annotations

from alembic import op

revision = "0202"
down_revision = "0201"
branch_labels = None
depends_on = None

fase = "expand"

#: tabela -> colunas que o lote passa a ler.
LEITURAS = {
    "platform.agent_messages": "conversation_id",
    "platform.agent_replies": "contact_id, conversation_id",
    "platform.held_notices": "contact_id, conversation_id",
    "platform.reminders": "contact_id",
    "platform.quote_requests": "contact_id, conversation_id",
}


def upgrade() -> None:
    op.execute("ALTER TABLE platform.dsar_requests ADD COLUMN espera_motivo text")
    op.execute(
        "ALTER TABLE platform.dsar_requests ADD CONSTRAINT dsar_requests_espera_motivo_ck "
        "CHECK (espera_motivo IN ('retencao_legal', 'pessoa_da_loja', 'em_conversa', 'encomenda_por_acabar', 'falha')) NOT VALID"
    )
    op.execute(
        "ALTER TABLE platform.dsar_requests ADD CONSTRAINT dsar_requests_espera_fechada_ck "
        "CHECK (espera_motivo IS NULL OR estado <> 'concluido') NOT VALID"
    )
    op.execute("ALTER TABLE platform.dsar_requests VALIDATE CONSTRAINT dsar_requests_espera_motivo_ck")
    op.execute("ALTER TABLE platform.dsar_requests VALIDATE CONSTRAINT dsar_requests_espera_fechada_ck")
    op.execute("GRANT UPDATE (espera_motivo) ON platform.dsar_requests TO kamba_batch")
    op.execute(
        "COMMENT ON COLUMN platform.dsar_requests.espera_motivo IS "
        "'Porque e que um pedido de eliminacao ainda nao fechou (KAM-576). Escreve-o o onboarding-lote.'"
    )
    for tabela, colunas in LEITURAS.items():
        op.execute(f"GRANT SELECT ({colunas}) ON {tabela} TO kamba_batch")


def downgrade() -> None:
    for tabela, colunas in LEITURAS.items():
        op.execute(f"REVOKE SELECT ({colunas}) ON {tabela} FROM kamba_batch")
    op.execute("ALTER TABLE platform.dsar_requests DROP COLUMN espera_motivo")
