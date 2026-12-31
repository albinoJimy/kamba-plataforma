"""KAM-616: quem tem o numero da loja confirma a conta bancaria com um codigo por SMS.

A conta so muda com um codigo que o dono escreve a loja no WhatsApp (`0143`). Numa loja nova o numero do dono e o da
loja, e uma mensagem dela para ela nao serve. O fundador decidiu a 2026-12-31: nesse caso, e so nesse, o codigo vai por SMS.

    dono_no_numero_da_loja()               o caso e esse? Le-o o painel, e as duas de baixo perguntam-no outra vez
    conta_bancaria_sms_guardar(id, hmac)   prende um codigo a um pedido vivo; um so por pedido, cinco minutos
    conta_bancaria_confirmar_por_sms(...)  conta a tentativa, compara, e chama a `conta_bancaria_confirmar`

**O que nao muda.** Quem aplica continua a ser a `conta_bancaria_confirmar`: as confirmacoes paradas, as 24 horas
depois de o dono mudar de numero, a auditoria e o sinal da `0156` sao os mesmos. O `kamba_identity` continua sem a
executar. Um dono com outro numero confirma pelo WhatsApp, como ate aqui.

**O numero da loja so conta depois de conferido** com o que a Meta diz (`onboarding_guia.numero_confirmado`), e
compara-se com o da ultima troca de telefone. Na duvida a resposta e nao.

O codigo prende-se ao pedido, e por isso ao IBAN: outro pedido, outro codigo. O caso e o telefone entram no HMAC, que
e do painel. Quem confirma diz que pedido viu: sem isso, o dono confirmava o que outra sessao pedisse a seguir.
"""

from __future__ import annotations

from alembic import op

revision = "0216"
down_revision = "0212"
branch_labels = None
depends_on = None
# So acrescenta: o painel anterior nao le as colunas novas nem chama as funcoes.
fase = "expand"

PEDIDOS = "platform.payment_account_changes"
NO_NUMERO = "platform.dono_no_numero_da_loja()"
GUARDAR = "platform.conta_bancaria_sms_guardar(uuid, text)"
CONFIRMAR = "platform.conta_bancaria_confirmar_por_sms(uuid, text)"

#: As do codigo de entrada (`TENTATIVAS_MAXIMAS` e `TTL_MINUTOS` do `otp.ts`): um ensaio prende os dois lados.
TENTATIVAS = 5
MINUTOS = 5


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE {PEDIDOS}
          ADD COLUMN sms_hmac text
            CONSTRAINT payment_account_changes_sms_hmac_ck CHECK (sms_hmac ~ '^[0-9a-f]{{64}}$'),
          ADD COLUMN sms_prazo timestamptz,
          ADD COLUMN sms_tentativas smallint NOT NULL DEFAULT 0,
          ADD CONSTRAINT payment_account_changes_sms_ck CHECK ((sms_hmac IS NULL) = (sms_prazo IS NULL))
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {PEDIDOS}.sms_hmac IS "
        "'O HMAC do codigo mandado por SMS, quando o numero do dono e o da loja (KAM-616). Nulo: o codigo escreve-se no "
        "WhatsApp. Fica depois de aplicado, e diz por onde a mudanca se confirmou.'"
    )
    op.execute(f"GRANT SELECT (id, sms_prazo) ON {PEDIDOS} TO kamba_identity")
    op.execute(
        f"""
        CREATE FUNCTION {NO_NUMERO} RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
          SELECT EXISTS (
            SELECT 1 FROM platform.onboarding_case c
              JOIN platform.onboarding_guia g ON g.tenant_id = c.tenant_id AND g.onboarding_id = c.id
             WHERE c.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
               AND c.fase = 'activo' AND g.numero_confirmado
               -- Sem troca nenhuma, o numero do dono e o do registo, que e o da loja.
               AND coalesce((SELECT t.telefone_hmac FROM platform.owner_phone_changes t
                              WHERE t.tenant_id = c.tenant_id AND t.estado = 'feita'
                              ORDER BY t.decidido_at DESC, t.change_id DESC LIMIT 1),
                            encode(c.phone_hmac, 'hex')) = encode(c.phone_hmac, 'hex'))
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {NO_NUMERO} IS "
        "'Se o numero do dono de hoje e o numero da loja, ja conferido com a Meta (KAM-616). Na duvida, nao: quem voltou ao numero da loja depois de se trocar o pepper do registo confirma pelo WhatsApp. SECURITY "
        "DEFINER: o papel do painel nao le o caso de registo nem o guia, e daqui so sai um booleano.'"
    )
    op.execute(
        f"""
        CREATE FUNCTION platform.conta_bancaria_sms_guardar(p_id uuid, p_hmac text) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
          IF NOT platform.dono_no_numero_da_loja() THEN
            RETURN false;
          END IF;
          UPDATE {PEDIDOS} r
             SET sms_hmac = p_hmac, sms_prazo = now() + interval '{MINUTOS} minutes'
           WHERE r.tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid AND r.id = p_id
             AND r.aplicado_at IS NULL AND r.prazo > now() AND r.sms_hmac IS NULL;
          RETURN FOUND;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {GUARDAR} IS "
        "'Prende o HMAC de um codigo por SMS a um pedido vivo, por cinco minutos e uma so vez (KAM-616). Falso se o numero do "
        "dono nao e o da loja. SECURITY DEFINER: com UPDATE, o papel do painel escolhia o prazo e as tentativas.'"
    )
    op.execute(
        f"""
        CREATE FUNCTION platform.conta_bancaria_confirmar_por_sms(p_id uuid, p_hmac text) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_tenant uuid := NULLIF(current_setting('app.tenant_id', true), '')::uuid;
          v_pedido {PEDIDOS};
          v_dono   uuid;
        BEGIN
          -- Pela ordem da `conta_bancaria_confirmar` (KAM-519), que as volta a pedir la dentro.
          PERFORM pg_advisory_xact_lock_shared(hashtextextended('confirmacoes' || ':' || v_tenant::text, 0));
          PERFORM 1 FROM platform.tenants t WHERE t.id = v_tenant FOR UPDATE;
          -- Outra vez, com a loja presa: o dono pode ter mudado de numero depois de o SMS sair.
          IF NOT platform.dono_no_numero_da_loja() THEN
            RETURN 'invalido';
          END IF;
          -- Conta-se antes de comparar, e a tentativa fica gravada tambem quando o codigo nao serve.
          UPDATE {PEDIDOS} r SET sms_tentativas = r.sms_tentativas + 1
           WHERE r.tenant_id = v_tenant AND r.id = p_id AND r.aplicado_at IS NULL
             AND r.sms_prazo > now() AND r.sms_tentativas < {TENTATIVAS}
          RETURNING * INTO v_pedido;
          IF NOT FOUND THEN
            RETURN 'invalido';
          END IF;
          IF v_pedido.sms_hmac IS DISTINCT FROM p_hmac THEN
            IF v_pedido.sms_tentativas < {TENTATIVAS} THEN
              RETURN 'errado';
            END IF;
            -- Gasto: o prazo acaba aqui, e a pagina deixa de o pedir.
            UPDATE {PEDIDOS} r SET sms_prazo = now() WHERE r.tenant_id = v_tenant AND r.id = p_id;
            RETURN 'invalido';
          END IF;
          SELECT k.contact_id INTO v_dono FROM platform.contacts k
           WHERE k.tenant_id = v_tenant AND k.papel = 'dono' AND k.erased_at IS NULL AND k.merged_into IS NULL;
          RETURN platform.conta_bancaria_confirmar(v_pedido.codigo_resumo, v_dono);
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {CONFIRMAR} IS "
        "'O dono, com o numero da loja, escreveu no painel o codigo que recebeu por SMS (KAM-616). Devolve errado, ou o que "
        "a conta_bancaria_confirmar disser. SECURITY DEFINER: o papel do painel continua sem executar essa funcao.'"
    )
    for funcao in (NO_NUMERO, GUARDAR, CONFIRMAR):
        op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO kamba_identity")


def downgrade() -> None:
    for funcao in (CONFIRMAR, GUARDAR, NO_NUMERO):
        op.execute(f"DROP FUNCTION {funcao}")
    op.execute(f"REVOKE SELECT (id, sms_prazo) ON {PEDIDOS} FROM kamba_identity")
    op.execute(
        f"ALTER TABLE {PEDIDOS} DROP CONSTRAINT payment_account_changes_sms_ck, "
        "DROP COLUMN sms_tentativas, DROP COLUMN sms_prazo, DROP COLUMN sms_hmac"
    )
