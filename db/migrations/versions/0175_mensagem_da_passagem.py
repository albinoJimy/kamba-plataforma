"""O texto que o cliente devia ler espera com a passagem que degradou (KAM-476).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

Uma passagem que o Chatwoot nao aceita ia para a fila sem o texto com que foi pedida, e o cliente lia
depois o generico. O texto passa a ficar na linha dela, sob a RLS, e nunca na fila.

* `mensagem` e o texto; `event_id` e o evento que a pediu, com que o AGR confirma se ainda e verdade. Sem
  `event_id` (o cliente pediu um colega) nao ha nada a confirmar.
* **O texto so existe enquanto a passagem espera.** Quem a tira de `degraded` sao quatro processos, e por isso
  e um gatilho que o larga. A purga da classe `conversas` ainda nao apaga a `handoffs` (`politica.py`), e sem
  isto o texto ficava la.

## O `downgrade`

Tira o gatilho, a funcao e as duas colunas. O texto de uma passagem por abrir perde-se, e ela volta ao generico.
"""

from __future__ import annotations

from alembic import op

revision = "0175"
down_revision = "0166"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior do HND nao escreve as colunas nem as le.
fase = "expand"

#: O tecto de uma mensagem de texto da Graph (`TECTO_DA_MENSAGEM`, `worker-canal/src/hnd.ts`).
TECTO = 4096
FUNCAO = "platform.handoffs_largar_mensagem()"
GATILHO = "handoffs_largar_mensagem"
COLUNAS = ("mensagem", "event_id")


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE platform.handoffs
          ADD COLUMN mensagem text,
          ADD COLUMN event_id uuid,
          ADD CONSTRAINT handoffs_mensagem_ck
              CHECK (mensagem IS NULL OR char_length(mensagem) BETWEEN 1 AND {TECTO})
        """
    )
    op.execute(
        "COMMENT ON COLUMN platform.handoffs.mensagem IS "
        "'O texto ao cliente de uma passagem que degradou, a espera de a conversa abrir (KAM-476). NULL quando nao "
        "tem texto proprio, quando ja saiu, ou quando a passagem deixou de estar degraded.'"
    )
    op.execute(
        "COMMENT ON COLUMN platform.handoffs.event_id IS "
        "'O evento que pediu a passagem: com ele o AGR confirma se a mensagem ainda e verdade (KAM-476). NULL quando "
        "foi o cliente a pedir.'"
    )
    # Sem `SECURITY DEFINER`: so mexe na linha que ja se esta a escrever.
    op.execute(
        f"""
        CREATE FUNCTION {FUNCAO} RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
          NEW.mensagem := NULL;
          NEW.event_id := NULL;
          RETURN NEW;
        END
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {FUNCAO} IS "
        "'Uma passagem que deixou de estar degraded ja nao tem mensagem por dar (KAM-476).'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCAO} FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER {GATILHO}
          BEFORE UPDATE ON platform.handoffs
          FOR EACH ROW
          WHEN (NEW.status <> 'degraded' AND (NEW.mensagem IS NOT NULL OR NEW.event_id IS NOT NULL))
          EXECUTE FUNCTION {FUNCAO}
        """
    )
    op.execute(f"GRANT UPDATE ({', '.join(COLUNAS)}) ON platform.handoffs TO kamba_app")


def downgrade() -> None:
    op.execute(f"DROP TRIGGER {GATILHO} ON platform.handoffs")
    op.execute(f"DROP FUNCTION {FUNCAO}")
    op.execute("ALTER TABLE platform.handoffs DROP COLUMN mensagem, DROP COLUMN event_id")
