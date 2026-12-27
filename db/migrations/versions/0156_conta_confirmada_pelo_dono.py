"""A mudanca de conta confirmada pelo dono distingue-se das outras (KAM-504).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a mensagem que o
`alembic history` imprime.

## O que faltava

O *trigger* da `0067` grava o mesmo sinal alto para tudo o que muda o destino do dinheiro. Desde a `0143`, a
loja escreve a conta no painel e confirma-a com um codigo no WhatsApp do dono: preencher ou corrigir o IBAN
contava como risco, descia a loja de nivel e, a terceira vez, limitava-a.

## O que muda

* **`ts_signal.tipo`** ganha `mudanca_de_conta_confirmada`, de severidade baixa. Um tipo, e nao uma coluna: o
  risco e o nivel leem o tipo e a severidade, e nenhuma consulta que os le tem de saber da excepcao.
* **`ts_mudanca_de_conta`** grava-o so quando as duas coisas se provam na base:
  1. ha um pedido da `payment_account_changes` aplicado **nesta transaccao**, com a conta que ficou, e nenhum
     outro campo do destino do dinheiro mudou;
  2. o dono da loja nao mudou nos 30 dias anteriores (*proposta*).
  Tudo o resto, o NIF incluido, grava `mudanca_de_conta`, como ate aqui.
* **`conta_bancaria_confirmar`** marca o pedido como aplicado **antes** de escrever a conta, porque e essa linha
  que o *trigger* procura. Nada muda para quem a chama.
* **`detalhe`** ganha a chave `primeira_conta`: se a loja nao tinha IBAN **nem** instrucoes escritas antes da `0143`,
  que tambem dizem para onde transferir. O IBAN, o titular e o codigo nao entram.

## Quem o pode forjar

Ninguem fora destas funcoes. O `kamba_app` e o `kamba_batch` tem `INSERT` na `ts_signal`, e o *trigger*
`ts_signal_confirmada` recusa-lhes o tipo novo (`42501`): so o dono da tabela o grava, que e quem corre a
`ts_mudanca_de_conta`. A prova que ela procura tambem nao se escreve por fora: na `payment_account_changes`
nenhum papel tem `INSERT` nem `UPDATE`. **Uma variavel de sessao dispensava a consulta, e qualquer papel a punha.**

## O `downgrade`

Recusa se ja houver sinais do tipo novo: a `ts_signal` e *append-only* e o dominio de antes nao os aceita.
"""

from __future__ import annotations

from alembic import op

revision = "0156"
down_revision = "0153"
branch_labels = None
depends_on = None
# So acrescenta. **Com o lote anterior a correr** (entre a migracao e o arranque dele, ou depois de o reverter), o
# peso do tipo novo e desconhecido e o risco da `NaN`: numa loja com um sinal destes, os outros sinais tambem nao dao
# passo automatico ate correr a versao nova. Com a flag da conta desligada nao ha sinais destes.
fase = "expand"

SINAIS = "platform.ts_signal"
MUDANCA = "platform.ts_mudanca_de_conta()"
CONFIRMAR = "platform.conta_bancaria_confirmar(text, uuid)"
GUARDA = "platform.ts_signal_confirmada()"

TIPOS_0087 = (
    "'auto_compra', 'burla_provavel', 'confirmacao_suspeita', "
    "'foto_repetida', 'preco_anomalo', 'queixa_recorrente', 'nao_entrega', "
    "'mudanca_de_conta', 'violacao_de_categoria', "
    "'comprador_noutra_loja_do_dono'"
)
TIPOS = (
    "'auto_compra', 'burla_provavel', 'confirmacao_suspeita', "
    "'foto_repetida', 'preco_anomalo', 'queixa_recorrente', 'nao_entrega', "
    "'mudanca_de_conta', 'violacao_de_categoria', "
    "'comprador_noutra_loja_do_dono', 'mudanca_de_conta_confirmada'"
)
SEVERIDADE_0087 = """
               (tipo IN ('auto_compra', 'burla_provavel', 'mudanca_de_conta',
                         'violacao_de_categoria') AND severidade = 'alta')
            OR (tipo IN ('confirmacao_suspeita', 'queixa_recorrente', 'nao_entrega')
                AND severidade = 'media')
            OR (tipo IN ('foto_repetida', 'preco_anomalo',
                         'comprador_noutra_loja_do_dono') AND severidade = 'baixa')
"""
SEVERIDADE = """
               (tipo IN ('auto_compra', 'burla_provavel', 'mudanca_de_conta',
                         'violacao_de_categoria') AND severidade = 'alta')
            OR (tipo IN ('confirmacao_suspeita', 'queixa_recorrente', 'nao_entrega')
                AND severidade = 'media')
            OR (tipo IN ('foto_repetida', 'preco_anomalo', 'comprador_noutra_loja_do_dono',
                         'mudanca_de_conta_confirmada') AND severidade = 'baixa')
"""
DETALHE_0088 = (
    "jsonb_typeof(detalhe) = 'object' AND (detalhe - ARRAY['order_id', 'coincidencia', "
    "'contagem', 'sku', 'versao_politica', 'pedidos', 'fonte']) = '{}'::jsonb"
)
DETALHE = (
    "jsonb_typeof(detalhe) = 'object' AND (detalhe - ARRAY['order_id', 'coincidencia', "
    "'contagem', 'sku', 'versao_politica', 'pedidos', 'fonte', 'primeira_conta']) = '{}'::jsonb"
)

DECLARA = "v_activo  boolean;"
DECLARA_A_CONFIRMADA = "v_activo  boolean;\n          v_confirmada boolean := false;"
GRAVA = """INSERT INTO platform.ts_signal
                   (tenant_id, tipo, severidade, ref_evento, detalhe, ocorrido_em)
            VALUES (v_tenant, 'mudanca_de_conta', 'alta', gen_random_uuid(),
                    '{}'::jsonb, now());"""
GRAVA_CONFORME_O_CAMINHO = """IF TG_TABLE_NAME = 'payment_accounts' AND TG_OP = 'UPDATE' THEN
              v_confirmada :=
                (NEW.entidade, NEW.pos_id, NEW.iec, NEW.liquidacao_destino, NEW.manual_instrucoes, NEW.credenciais_ref)
                  IS NOT DISTINCT FROM
                (OLD.entidade, OLD.pos_id, OLD.iec, OLD.liquidacao_destino, OLD.manual_instrucoes, OLD.credenciais_ref)
                -- O now() e o inicio da transaccao: o pedido foi aplicado nesta.
                AND EXISTS (SELECT 1 FROM platform.payment_account_changes r
                             WHERE r.tenant_id = v_tenant AND r.aplicado_at = now()
                               AND (r.banco, r.titular, r.iban) = (NEW.banco, NEW.titular, NEW.iban))
                AND NOT EXISTS (SELECT 1 FROM platform.contacts k
                                 WHERE k.tenant_id = v_tenant
                                   AND k.papel_mudou_at > now() - interval '30 days');
            END IF;
            IF v_confirmada THEN
              INSERT INTO platform.ts_signal
                     (tenant_id, tipo, severidade, ref_evento, detalhe, ocorrido_em)
              VALUES (v_tenant, 'mudanca_de_conta_confirmada', 'baixa', gen_random_uuid(),
                      jsonb_build_object('primeira_conta',
                        OLD.iban IS NULL AND coalesce(btrim(OLD.manual_instrucoes), '') = ''), now());
            ELSE
              INSERT INTO platform.ts_signal
                     (tenant_id, tipo, severidade, ref_evento, detalhe, ocorrido_em)
              VALUES (v_tenant, 'mudanca_de_conta', 'alta', gen_random_uuid(),
                      '{}'::jsonb, now());
            END IF;"""

CONTA_E_DEPOIS_PEDIDO = """UPDATE platform.payment_accounts a
             SET banco = v_pedido.banco, titular = v_pedido.titular, iban = v_pedido.iban
           WHERE a.tenant_id = v_tenant AND a.provider = 'manual' AND a.estado = 'ativo'
          RETURNING a.id INTO v_conta;
          IF NOT FOUND THEN
            RETURN 'sem_conta';
          END IF;
          UPDATE platform.payment_account_changes SET aplicado_at = now(), contact_id = p_contact_id WHERE id = v_pedido.id;"""
PEDIDO_E_DEPOIS_CONTA = """SELECT a.id INTO v_conta FROM platform.payment_accounts a
           WHERE a.tenant_id = v_tenant AND a.provider = 'manual' AND a.estado = 'ativo'
             FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'sem_conta';
          END IF;
          -- Antes da conta: e esta linha que diz ao sinal que a mudanca veio por aqui (KAM-504).
          UPDATE platform.payment_account_changes SET aplicado_at = now(), contact_id = p_contact_id WHERE id = v_pedido.id;
          UPDATE platform.payment_accounts a
             SET banco = v_pedido.banco, titular = v_pedido.titular, iban = v_pedido.iban
           WHERE a.tenant_id = v_tenant AND a.provider = 'manual' AND a.estado = 'ativo';"""


def upgrade() -> None:
    _dominio(TIPOS, SEVERIDADE, DETALHE)
    op.execute(
        f"""
        CREATE FUNCTION {GUARDA}
          RETURNS trigger
          LANGUAGE plpgsql
          SET search_path = pg_catalog, platform
        AS $func$
        BEGIN
          IF NEW.tipo = 'mudanca_de_conta_confirmada'
             AND current_user <> (SELECT pg_get_userbyid(c.relowner) FROM pg_class c WHERE c.oid = TG_RELID) THEN
            RAISE EXCEPTION 'ts_signal: uma mudanca de conta confirmada so a grava a ts_mudanca_de_conta'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          RETURN NEW;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {GUARDA} IS "
        "'KAM-504: recusa (42501) um sinal mudanca_de_conta_confirmada a quem nao e o dono da tabela. "
        "So a ts_mudanca_de_conta o grava, depois de encontrar o pedido que o dono confirmou.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {GUARDA} FROM PUBLIC")
    op.execute(
        f"""
        CREATE TRIGGER ts_signal_confirmada
          BEFORE INSERT ON {SINAIS}
          FOR EACH ROW EXECUTE FUNCTION {GUARDA}
        """
    )
    op.execute(f"ALTER TABLE {SINAIS} ENABLE ALWAYS TRIGGER ts_signal_confirmada")
    _trocar(MUDANCA, DECLARA, DECLARA_A_CONFIRMADA)
    _trocar(MUDANCA, GRAVA, GRAVA_CONFORME_O_CAMINHO)
    _trocar(CONFIRMAR, CONTA_E_DEPOIS_PEDIDO, PEDIDO_E_DEPOIS_CONTA)


def _dominio(tipos: str, severidade: str, detalhe: str) -> None:
    """Troca os tres `CHECK`, com `NO FORCE` a volta (a armadilha da `0038`)."""
    op.execute(f"ALTER TABLE {SINAIS} NO FORCE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {SINAIS} DROP CONSTRAINT ts_signal_severidade_ck")
    op.execute(f"ALTER TABLE {SINAIS} DROP CONSTRAINT ts_signal_tipo_ck")
    op.execute(f"ALTER TABLE {SINAIS} DROP CONSTRAINT ts_signal_detalhe_ck")
    op.execute(f"ALTER TABLE {SINAIS} ADD CONSTRAINT ts_signal_tipo_ck CHECK (tipo IN ({tipos}))")
    op.execute(f"ALTER TABLE {SINAIS} ADD CONSTRAINT ts_signal_severidade_ck CHECK ({severidade})")
    op.execute(f"ALTER TABLE {SINAIS} ADD CONSTRAINT ts_signal_detalhe_ck CHECK ({detalhe})")
    op.execute(f"ALTER TABLE {SINAIS} FORCE ROW LEVEL SECURITY")


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0129`: troca um troco no corpo que a base tem, e falha se nao o encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION 'a {funcao} nao tem um, e um so, troco para trocar';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )


def downgrade() -> None:
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {SINAIS} NO FORCE ROW LEVEL SECURITY")
    quantos = op.get_bind().exec_driver_sql(
        f"SELECT count(*) FROM {SINAIS} WHERE tipo = 'mudanca_de_conta_confirmada' OR jsonb_exists(detalhe, 'primeira_conta')"
    ).scalar_one()
    op.execute(f"ALTER TABLE {SINAIS} FORCE ROW LEVEL SECURITY")
    if quantos:
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {quantos} sinal(is) de conta confirmada, e a ts_signal e "
            "append-only. Exporte-os antes de descer."
        )
    _trocar(CONFIRMAR, PEDIDO_E_DEPOIS_CONTA, CONTA_E_DEPOIS_PEDIDO)
    _trocar(MUDANCA, GRAVA_CONFORME_O_CAMINHO, GRAVA)
    _trocar(MUDANCA, DECLARA_A_CONFIRMADA, DECLARA)
    op.execute(f"DROP TRIGGER ts_signal_confirmada ON {SINAIS}")
    op.execute(f"DROP FUNCTION {GUARDA}")
    _dominio(TIPOS_0087, SEVERIDADE_0087, DETALHE_0088)
