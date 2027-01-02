"""O cliente diz se recebeu a encomenda, e essa palavra conta (KAM-675).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

Uma loja so sobe de nivel com entregas confirmadas pelo cliente (KAM-096), e o unico caminho de uma
encomenda a `entregue` e o painel, com o actor `dono`. Ninguem perguntava ao cliente: nenhuma loja
subia, e um «nao recebi» nao ficava escrito em lado nenhum.

## O que muda

```text
order_deliveries.recebeu        o que o cliente respondeu: sim, nao, ou nulo enquanto nao responde
order_deliveries.respondeu_at   quando, escrito pela base
order_delivery_log              as mesmas duas, no passo que apaga a resposta
```

**Duas colunas, e nao uma tabela nova.** A linha ja existe por encomenda, com a RLS, o prazo e a saida
da loja. Vale a ultima resposta: quem disse que nao e depois recebeu muda-a.

**A `entrega_confirmada_por` da encomenda fica como esta.** Diz quem marcou a entrega, e a base nao a
deixa reescrever (KAM-204). A resposta do cliente e outro facto.

## O que a base exige

So se responde a uma entrega `entregue`, so a resposta muda nessa escrita, e a conversa do contacto da
encomenda tem a janela de 24 horas aberta: o cliente escreveu agora, como na `0071`.

**A loja nao apaga um «nao recebi».** Se ela corrigir a entrega, a resposta deixa de valer, e o passo que a
desfez guarda-a no `order_delivery_log`, que so cresce. Entre duas respostas a mesma entrega fica a ultima.

## O `downgrade`

**Recusa** se ha respostas, em vigor ou no registo: sao a palavra dos clientes, e nada mais as guarda.
"""

from __future__ import annotations

from alembic import op

revision = "0230"
down_revision = "0229"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le as colunas nem as escreve.
fase = "expand"

ENTREGAS = "platform.order_deliveries"
REGISTO = "platform.order_delivery_log"
FUNCAO = "platform.order_deliveries_guardar()"
FUNCAO_DO_REGISTO = "platform.order_deliveries_registar()"

#: O passo que desfaz uma entrega leva a resposta que valia. Num `INSERT` o `OLD` e nulo.
NO_REGISTO = (
    ("novo_periodo, actor_kind, actor_id)", "novo_periodo, actor_kind, actor_id, recebeu, respondeu_at)"),
    ("NEW.actor_kind, NEW.actor_id);", "NEW.actor_kind, NEW.actor_id, OLD.recebeu, OLD.respondeu_at);"),
)

#: Onde a guarda da `0134` comeca, e o que passa a correr antes.
ANCORA = """          IF TG_OP = 'INSERT' OR NEW.estado <> OLD.estado THEN
            IF NEW.estado = 'em_transito' THEN"""
A_RESPOSTA = """          -- KAM-675: a resposta do cliente nao e um passo da entrega.
          IF TG_OP = 'INSERT' OR NEW.estado <> OLD.estado THEN
            NEW.recebeu := NULL;
            NEW.respondeu_at := NULL;
          ELSIF NEW.recebeu IS DISTINCT FROM OLD.recebeu THEN
            NEW.respondeu_at := OLD.respondeu_at;
            IF NEW.recebeu IS NULL OR NEW.estado <> 'entregue'
               OR to_jsonb(NEW) - 'recebeu' IS DISTINCT FROM to_jsonb(OLD) - 'recebeu' THEN
              RAISE EXCEPTION 'order_deliveries: so se responde a uma entrega feita, e so a resposta muda'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'order_deliveries_recebeu_ck';
            END IF;
            IF NOT EXISTS (
                 WITH RECURSIVE cadeia(contacto, passos) AS (
                     SELECT o.contact_id, 0 FROM platform.orders_mirror o
                      WHERE o.tenant_id = NEW.tenant_id AND o.id = NEW.order_id
                     UNION ALL
                     SELECT k.merged_into, c.passos + 1
                       FROM cadeia c
                       JOIN platform.contacts k ON k.tenant_id = NEW.tenant_id AND k.contact_id = c.contacto
                      WHERE k.merged_into IS NOT NULL AND c.passos < 8)
                 SELECT 1 FROM platform.conversations v
                   JOIN cadeia c ON v.contact_id = c.contacto
                  WHERE v.tenant_id = NEW.tenant_id AND v.window_expires_at > now()) THEN
              RAISE EXCEPTION 'order_deliveries: a resposta e do cliente, e a conversa dele nao tem a janela aberta'
                USING ERRCODE = 'check_violation', CONSTRAINT = 'order_deliveries_janela_ck';
            END IF;
            NEW.respondeu_at := now();
            RETURN NEW;
          ELSE
            NEW.respondeu_at := OLD.respondeu_at;
          END IF;
"""


def _trocar(funcao: str, antes: str, depois: str) -> None:
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $antes${antes}$antes$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION '{funcao}: o corpo nao e o que a {revision} espera';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $depois${depois}$depois$);
        END
        $troca$
        """
    )


def upgrade() -> None:
    op.execute(f"ALTER TABLE {ENTREGAS} ADD COLUMN recebeu boolean, ADD COLUMN respondeu_at timestamptz")
    op.execute(
        f"ALTER TABLE {ENTREGAS} ADD CONSTRAINT order_deliveries_resposta_ck "
        "CHECK ((recebeu IS NULL) = (respondeu_at IS NULL) AND (recebeu IS NULL OR estado = 'entregue'))"
    )
    op.execute(
        f"COMMENT ON COLUMN {ENTREGAS}.recebeu IS "
        "'O que o cliente respondeu quando se lhe perguntou se recebeu (KAM-675). Nulo enquanto nao responde. "
        "Vale a ultima resposta. A loja nao a escreve.'"
    )
    op.execute(f"COMMENT ON COLUMN {ENTREGAS}.respondeu_at IS 'Quando o cliente respondeu. Escreve-o a base.'")
    op.execute(f"GRANT UPDATE (recebeu) ON {ENTREGAS} TO kamba_app")
    _trocar(FUNCAO, ANCORA, A_RESPOSTA + ANCORA)
    op.execute(f"ALTER TABLE {REGISTO} ADD COLUMN recebeu boolean, ADD COLUMN respondeu_at timestamptz")
    op.execute(
        f"ALTER TABLE {REGISTO} ADD CONSTRAINT order_delivery_log_resposta_ck "
        "CHECK ((recebeu IS NULL) = (respondeu_at IS NULL) AND (recebeu IS NULL OR de = 'entregue'))"
    )
    op.execute(
        f"COMMENT ON COLUMN {REGISTO}.recebeu IS "
        "'O que o cliente tinha respondido a entrega que este passo desfez (KAM-675). Nulo se nao respondeu.'"
    )
    op.execute(f"COMMENT ON COLUMN {REGISTO}.respondeu_at IS 'Quando o cliente tinha respondido.'")
    op.execute(f"GRANT INSERT (recebeu, respondeu_at) ON {REGISTO} TO kamba_app")
    for antes, depois in NO_REGISTO:
        _trocar(FUNCAO_DO_REGISTO, antes, depois)


def downgrade() -> None:
    """Desce, e **recusa** se algum cliente ja respondeu."""
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    linhas = 0
    for tabela in (ENTREGAS, REGISTO):
        op.execute(f"ALTER TABLE {tabela} NO FORCE ROW LEVEL SECURITY")
        linhas += op.get_bind().exec_driver_sql(
            f"SELECT count(*) FROM {tabela} WHERE recebeu IS NOT NULL").scalar_one()
        op.execute(f"ALTER TABLE {tabela} FORCE ROW LEVEL SECURITY")
    if linhas:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {linhas} resposta(s) de clientes que so esta revisao guarda. "
            "Exporte-as e decida antes de descer."
        )
    for antes, depois in NO_REGISTO:
        _trocar(FUNCAO_DO_REGISTO, depois, antes)
    op.execute(f"REVOKE INSERT (recebeu, respondeu_at) ON {REGISTO} FROM kamba_app")
    op.execute(f"ALTER TABLE {REGISTO} DROP COLUMN recebeu, DROP COLUMN respondeu_at")
    _trocar(FUNCAO, A_RESPOSTA + ANCORA, ANCORA)
    op.execute(f"REVOKE UPDATE (recebeu) ON {ENTREGAS} FROM kamba_app")
    op.execute(f"ALTER TABLE {ENTREGAS} DROP COLUMN recebeu, DROP COLUMN respondeu_at")
