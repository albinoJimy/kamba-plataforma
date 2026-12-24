"""Segunda pessoa da loja: o pedido com codigo e 72 h de espera (KAM-433).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que se decidiu

O fundador escolheu a 2026-12-24: o dono pede no painel, a pessoa prova o telefone com um codigo,
e so conta 72 h depois, com aviso ao dono. O limite aceite: um dono com dois numeros contorna.

A `0032` nega o `INSERT` em `payment_confirmers` a `kamba_app` («um tenant acrescentava-se a si
proprio a lista de quem pode confirmar»), e continua a negar. **Nenhum processo regista sozinho**:

```text
kamba_identity   o painel     abre o pedido e cancela-o; nao diz de quem e o telefone
kamba_app        o AGR        diz que contacto escreveu o codigo; nao ve nem abre pedidos
kamba_batch      o lote       passadas as 72 h, manda registar (`confirmador_registar`)
```

## O codigo escreve-se no WhatsApp da loja

O painel mostra-o ao dono, e a pessoa escreve-o a loja, do telefone dela. Prova-se o telefone que
vai confirmar, e nao outro, e nao se paga nem se espera por um SMS. A base guarda so o resumo dele.

## Os estados

```text
pedido      o codigo espera por quem o escreva, ate ao `prazo`
provado     escreveu-o um contacto da loja; falta avisar o dono
em_espera   o dono foi avisado, e o `prazo` e a hora em que passa a contar
activo      o lote escreveu a `payment_confirmers`
cancelado   o dono desistiu, ou o contacto deixou de servir
expirado    ninguem escreveu o codigo a tempo
```

**As 72 h contam do aviso, e nao do codigo.** Com a conversa do dono fechada o aviso nao sai, e uma
espera que ele nao soube que comecou nao protegia ninguem.

## Retirar

`confirmador_retirar` so desactiva. Recusa enquanto a loja tiver uma cobranca manual acima do limiar
por fechar e nenhuma outra segunda pessoa: ficava presa sem ninguem que a confirmasse.

Registar e retirar deixam uma linha `settings.update` no `audit_log`, com a entidade
`payment_confirmers` e o `contact_id`, escrita pelas duas funcoes.

## O `downgrade`

Larga as funcoes e a tabela, com os pedidos que la estiverem. Quem ja foi registado fica na
`payment_confirmers`.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0120"
down_revision = "0119"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le a tabela nem chama as funcoes.
fase = "expand"

PEDIDOS = "platform.payment_confirmer_requests"
CONFIRMADORES = "platform.payment_confirmers"
PROVAR = "platform.confirmador_provar(text, uuid)"
POR_AVISAR = "platform.confirmador_por_avisar()"
AVISADO = "platform.confirmador_avisado(uuid)"
REGISTAR = "platform.confirmador_registar(uuid)"
RETIRAR = "platform.confirmador_retirar(uuid, text)"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {PEDIDOS} (
          id            uuid CONSTRAINT payment_confirmer_requests_pkey PRIMARY KEY
                        DEFAULT gen_random_uuid(),
          tenant_id     uuid NOT NULL,
          codigo_resumo text NOT NULL
                        CONSTRAINT payment_confirmer_requests_codigo_ck
                        CHECK (codigo_resumo ~ '^[0-9a-f]{{64}}$'),
          estado        text NOT NULL DEFAULT 'pedido'
                        CONSTRAINT payment_confirmer_requests_estado_ck
                        CHECK (estado IN ('pedido', 'provado', 'em_espera', 'activo', 'cancelado', 'expirado')),
          prazo         timestamptz NOT NULL,
          contact_id    uuid,
          criado_at     timestamptz NOT NULL DEFAULT now(),
          decidido_at   timestamptz,
          -- Quem esta a espera, ou ja conta, e alguem.
          CONSTRAINT payment_confirmer_requests_contacto_ck CHECK (
            estado NOT IN ('provado', 'em_espera', 'activo') OR contact_id IS NOT NULL
          ),
          CONSTRAINT payment_confirmer_requests_tenant_fk FOREIGN KEY (tenant_id)
            REFERENCES platform.tenants (id),
          CONSTRAINT payment_confirmer_requests_contact_fk FOREIGN KEY (tenant_id, contact_id)
            REFERENCES platform.contacts (tenant_id, contact_id)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX payment_confirmer_requests_vivo_uq ON {PEDIDOS} (tenant_id) "
        "WHERE estado IN ('pedido', 'provado', 'em_espera')"
    )
    op.execute(
        f"COMMENT ON TABLE {PEDIDOS} IS "
        "'O pedido para alguem dar a segunda confirmacao dos pagamentos da loja (KAM-433): o codigo "
        "escrito do telefone da pessoa, o aviso ao dono e 72 h de espera. So o resumo do codigo; um "
        "pedido vivo por tenant. Quem escreve a payment_confirmers e o lote.'"
    )
    rls.enable_tenant_rls("payment_confirmer_requests")
    op.execute(f"REVOKE ALL ON {PEDIDOS} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT (id, tenant_id, estado, prazo, contact_id, criado_at, decidido_at), "
        f"INSERT (tenant_id, codigo_resumo, prazo), UPDATE (estado, decidido_at) ON {PEDIDOS} TO kamba_identity"
    )
    op.execute(
        f"GRANT SELECT (id, tenant_id, estado, prazo), UPDATE (estado, decidido_at), DELETE "
        f"ON {PEDIDOS} TO kamba_batch"
    )
    # O painel mostra quem da a segunda confirmacao. So le.
    op.execute(
        "GRANT SELECT (tenant_id, contact_id, papel, pode_segunda_aprovacao, ativo, criado_at) "
        f"ON {CONFIRMADORES} TO kamba_identity"
    )
    _provar()
    _avisar()
    _registar()
    _retirar()


def _provar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.confirmador_provar(p_codigo_resumo text, p_contact_id uuid)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_papel text;
          v_id    uuid;
        BEGIN
          SELECT k.papel INTO v_papel FROM platform.contacts k
           WHERE k.contact_id = p_contact_id AND k.erased_at IS NULL AND k.merged_into IS NULL;
          IF NOT FOUND THEN
            RETURN 'invalido';
          END IF;
          SELECT r.id INTO v_id FROM {PEDIDOS} r
           WHERE r.estado = 'pedido' AND r.prazo > now() AND r.codigo_resumo = p_codigo_resumo
           FOR UPDATE;
          IF NOT FOUND THEN
            RETURN 'invalido';
          END IF;
          -- Com o codigo certo: antes disso, nada se diz sobre a loja a quem escreve.
          IF v_papel = 'dono' THEN
            RETURN 'e_o_dono';
          END IF;
          IF EXISTS (SELECT 1 FROM {CONFIRMADORES} p WHERE p.contact_id = p_contact_id
                        AND p.ativo AND p.pode_segunda_aprovacao) THEN
            RETURN 'ja_confirma';
          END IF;
          UPDATE {PEDIDOS} SET estado = 'provado', contact_id = p_contact_id WHERE id = v_id;
          RETURN 'provado';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PROVAR} IS "
        "'O contacto que escreveu o codigo do pedido vivo da loja (KAM-433). Devolve provado, "
        "e_o_dono, ja_confirma ou invalido. SECURITY DEFINER: a kamba_app nao le nem abre pedidos, e "
        "a prova e o resumo do codigo que o painel mostrou.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {PROVAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {PROVAR} TO kamba_app")


def _avisar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.confirmador_por_avisar() RETURNS uuid
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog AS $func$
          SELECT r.id FROM {PEDIDOS} r WHERE r.estado = 'provado'
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {POR_AVISAR} IS "
        "'O pedido provado de que o dono ainda nao foi avisado, ou NULL (KAM-433). SECURITY DEFINER "
        "para devolver so o id a kamba_app, que nao le a tabela.'"
    )
    # A prazo e da base: quem avisa nao o encurta.
    op.execute(
        f"""
        CREATE FUNCTION platform.confirmador_avisado(p_id uuid) RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
          UPDATE {PEDIDOS} SET estado = 'em_espera', prazo = now() + interval '72 hours'
           WHERE id = p_id AND estado = 'provado';
          RETURN FOUND;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {AVISADO} IS "
        "'O dono foi avisado: comecam as 72 h (KAM-433; o numero e do fundador, 2026-12-24). SECURITY "
        "DEFINER para a kamba_app nao ter UPDATE na tabela nem escolher o prazo.'"
    )
    for funcao in (POR_AVISAR, AVISADO):
        op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO kamba_app")


def _registar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.confirmador_registar(p_id uuid) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_tenant   uuid;
          v_contacto uuid;
        BEGIN
          SELECT r.tenant_id, r.contact_id INTO v_tenant, v_contacto FROM {PEDIDOS} r
           WHERE r.id = p_id AND r.estado = 'em_espera' AND r.prazo <= now()
           FOR UPDATE;
          IF NOT FOUND THEN
            RETURN NULL;
          END IF;
          -- Em tres dias, o contacto pode ter sido apagado, fundido noutro ou passado a dono.
          PERFORM 1 FROM platform.contacts k
           WHERE k.tenant_id = v_tenant AND k.contact_id = v_contacto AND k.papel <> 'dono'
             AND k.erased_at IS NULL AND k.merged_into IS NULL
             FOR SHARE;
          IF NOT FOUND THEN
            UPDATE {PEDIDOS} SET estado = 'cancelado', decidido_at = now() WHERE id = p_id;
            RETURN 'cancelado';
          END IF;
          INSERT INTO {CONFIRMADORES} (tenant_id, contact_id, papel, pode_segunda_aprovacao, ativo)
          VALUES (v_tenant, v_contacto, 'funcionario', true, true)
          ON CONFLICT (tenant_id, contact_id)
          DO UPDATE SET papel = EXCLUDED.papel, pode_segunda_aprovacao = true, ativo = true;
          PERFORM platform.audit_append(
            v_tenant, 'system', 'kamba_batch:segunda_pessoa', 'settings.update', 'payment_confirmers',
            v_contacto::text || ':' || 'registado', NULL,
            sha256(convert_to(v_contacto::text || chr(31) || 'registado', 'UTF8')));
          UPDATE {PEDIDOS} SET estado = 'activo', decidido_at = now() WHERE id = p_id;
          RETURN 'activo';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {REGISTAR} IS "
        "'Passadas as 72 h, escreve quem da a segunda confirmacao (KAM-433). Devolve activo, "
        "cancelado, ou NULL se o pedido nao esta vencido. SECURITY DEFINER para ler o papel do "
        "contacto, que a kamba_batch nao le; so ela a executa.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {REGISTAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {REGISTAR} TO kamba_batch")


def _retirar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.confirmador_retirar(p_contact_id uuid, p_actor text) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_tenant uuid;
          v_tecto  bigint;
        BEGIN
          -- Todas as da loja: duas retiradas ao mesmo tempo nao se contam uma a outra como «a outra».
          PERFORM 1 FROM {CONFIRMADORES} p WHERE p.ativo ORDER BY p.contact_id FOR UPDATE;
          SELECT p.tenant_id INTO v_tenant FROM {CONFIRMADORES} p
            JOIN platform.contacts k ON k.tenant_id = p.tenant_id AND k.contact_id = p.contact_id
           WHERE p.contact_id = p_contact_id AND p.ativo AND p.pode_segunda_aprovacao
             AND k.papel <> 'dono';
          IF NOT FOUND THEN
            RETURN 'nao_existe';
          END IF;
          IF NOT EXISTS (
               SELECT 1 FROM {CONFIRMADORES} p
                 JOIN platform.contacts k ON k.tenant_id = p.tenant_id AND k.contact_id = p.contact_id
                WHERE p.contact_id <> p_contact_id AND p.ativo AND p.pode_segunda_aprovacao
                  AND k.papel <> 'dono' AND k.erased_at IS NULL AND k.merged_into IS NULL) THEN
            v_tecto := platform.ten_tecto(v_tenant, 'manual_dupla_acima_minor');
            IF EXISTS (
                 SELECT 1 FROM platform.payment_charges c
                  WHERE c.tenant_id = v_tenant AND c.provider = 'manual'
                    AND c.estado IN ('emitida', 'pendente_confirmacao')
                    AND (v_tecto IS NULL OR c.amount_minor > v_tecto)) THEN
              RETURN 'com_pagamentos';
            END IF;
          END IF;
          UPDATE {CONFIRMADORES} SET ativo = false
           WHERE tenant_id = v_tenant AND contact_id = p_contact_id;
          PERFORM platform.audit_append(
            v_tenant, 'owner', p_actor, 'settings.update', 'payment_confirmers',
            p_contact_id::text || ':' || 'retirado', NULL,
            sha256(convert_to(p_contact_id::text || chr(31) || 'retirado', 'UTF8')));
          RETURN 'retirado';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {RETIRAR} IS "
        "'Desactiva quem dava a segunda confirmacao (KAM-433). Devolve retirado, nao_existe ou "
        "com_pagamentos: ha uma cobranca manual acima do limiar por fechar e mais ninguem que a "
        "confirme. SECURITY DEFINER para o painel desactivar sem ter UPDATE: nao acrescenta ninguem, "
        "e nao toca no dono.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {RETIRAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {RETIRAR} TO kamba_identity")


def downgrade() -> None:
    for funcao in (RETIRAR, REGISTAR, AVISADO, POR_AVISAR, PROVAR):
        op.execute(f"DROP FUNCTION {funcao}")
    op.execute(
        "REVOKE SELECT (tenant_id, contact_id, papel, pode_segunda_aprovacao, ativo, criado_at) "
        f"ON {CONFIRMADORES} FROM kamba_identity"
    )
    rls.disable_tenant_rls("payment_confirmer_requests")
    op.execute(f"DROP TABLE {PEDIDOS}")
