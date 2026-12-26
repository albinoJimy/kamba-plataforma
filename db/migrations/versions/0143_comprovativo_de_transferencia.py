"""O comprovativo do cliente junto da cobranca, e os dados bancarios da loja (KAM-402).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O comprovativo nao prova

O fundador decidiu a 2026-12-22 (ANALISE-56, decisao 6a): evidencia auxiliar, **na coluna da `0032`**,
sem mudar o ADR-013. A `manual_anexar` escreve uma linha com a fase `comprovativo_cliente` e a
`evidencia_ref` em `nao_prova:<asset_id>`. **Nao escreve no ledger e nao mexe no estado da cobranca**: a
paga so se chega pela confirmacao da loja, com o valor.

Uma linha por ficheiro, e nao uma coluna que se reescreve: dois comprovativos da mesma cobranca ficam
os dois. O `canal_msg_id` e `comprovativo:<asset_id>`, e o `UNIQUE` da `0032` faz do mesmo ficheiro outra
vez a mesma linha.

**O ficheiro pode ainda nao ter chegado.** Liga-se pelo `asset_id`, que existe desde a reserva do MED: a
descarga repete-se em fundo, e a ligacao ja esta feita.

## Quem lia «a ultima linha da cobranca»

A `confirmador_retirar` (`0127`) lia a decisao da ultima linha, e um comprovativo, que nao decide nada,
tapava um pagamento retido. Passa a ler a ultima que decidiu. A `cobranca_manual_em_conversa` (`0134`) e a
`cobranca_situacao` (`0128`) contam qualquer linha, e fica assim: quem mandou um comprovativo tem conversa, e
a cobranca dele expira mais tarde. As outras filtram pela fase, pela decisao ou pelo motivo.

## Os dados bancarios

`banco`, `titular` e `iban` na `payment_accounts`: os tres ou nenhum. O IBAN e o angolano (`AO` e 23
algarismos) com o mod 97 da ISO 13616, aqui e no painel.

**Dizem para onde vai o dinheiro dos clientes**, e a `0027` nega a escrita ao papel da aplicacao. Uma
sessao do painel aberta nao chega para os mudar:

```text
kamba_identity   o painel   `conta_bancaria_pedir`: guarda o pedido e o resumo de um codigo
kamba_app        o AGR      `conta_bancaria_confirmar`: o dono escreveu o codigo no WhatsApp dele
```

So a segunda escreve na conta, so para o contacto `dono`, e com o codigo que o painel mostrou. Depois da
activacao, a mudanca grava o sinal `mudanca_de_conta` da `0067`, e a KAMBA ve-a. **O limite**: quem tiver
o telefone do dono passa pelas duas; por isso nada se aceita com as confirmacoes da loja paradas
(KAM-495).

## O `downgrade`

Recusa se houver comprovativos ou dados bancarios: os primeiros sao registo de auditoria, e sem os
segundos uma loja sem `manual_instrucoes` ficava sem onde receber.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0143"
down_revision = "0142"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior nao le as colunas nem a tabela, e nao escreve a fase nova.
fase = "expand"

CONTAS = "platform.payment_accounts"
CONFIRMACOES = "platform.manual_confirmations"
PEDIDOS = "platform.payment_account_changes"
ANEXAR = "platform.manual_anexar(uuid, uuid, uuid)"
PEDIR = "platform.conta_bancaria_pedir(text, text, text, text)"
CANCELAR = "platform.conta_bancaria_cancelar()"
CONFIRMAR = "platform.conta_bancaria_confirmar(text, uuid)"
VALIDO = "platform.iban_angolano(text)"
RETIRAR = "platform.confirmador_retirar(uuid, text)"

FASES_DA_0032 = (
    "'declaracao_cliente'",
    "'confirmacao'",
    "'segunda_aprovacao'",
    "'rejeicao'",
    "'reversao'",
)
FASES = (
    "'declaracao_cliente'",
    "'confirmacao'",
    "'segunda_aprovacao'",
    "'rejeicao'",
    "'reversao'",
    "'comprovativo_cliente'",
)

#: Quantos comprovativos uma cobranca guarda (*proposta*): chega para as partes de um pagamento, e um
#: cliente que mande cem imagens nao enche a pagina do dono.
MAXIMO_POR_COBRANCA = 10

FUNCAO_DA_MUDANCA = "platform.ts_mudanca_de_conta()"
TRIGGER_DA_CONTA = "payment_accounts_mudanca_de_conta"
CAMPOS_DA_0067 = "entidade, pos_id, iec, liquidacao_destino, manual_instrucoes, credenciais_ref"
CREDENCIAIS = "NEW.credenciais_ref IS DISTINCT FROM OLD.credenciais_ref"
CREDENCIAIS_E_BANCO = (
    "NEW.credenciais_ref IS DISTINCT FROM OLD.credenciais_ref"
    " OR NEW.banco IS DISTINCT FROM OLD.banco"
    " OR NEW.titular IS DISTINCT FROM OLD.titular OR NEW.iban IS DISTINCT FROM OLD.iban"
)

ULTIMA_LINHA = """WHERE m.charge_id = x.charge_id
                    ORDER BY m.criado_at DESC, m.id DESC LIMIT 1) = 'retem')"""
ULTIMA_QUE_DECIDIU = """WHERE m.charge_id = x.charge_id AND m.decisao IS NOT NULL
                    ORDER BY m.criado_at DESC, m.id DESC LIMIT 1) = 'retem')"""


def upgrade() -> None:
    _fase(FASES)
    _anexar()
    _trocar(RETIRAR, ULTIMA_LINHA, ULTIMA_QUE_DECIDIU)
    _dados_bancarios()
    _pedidos()
    _pedir()
    _confirmar()


def _fase(fases: tuple[str, ...]) -> None:
    op.execute(f"ALTER TABLE {CONFIRMACOES} DROP CONSTRAINT manual_confirmations_fase_ck")
    op.execute(
        f"ALTER TABLE {CONFIRMACOES} ADD CONSTRAINT manual_confirmations_fase_ck "
        f"CHECK (fase IN ({', '.join(fases)}))"
    )


def _anexar() -> None:
    op.execute(
        f"""
        ALTER TABLE {CONFIRMACOES} ADD CONSTRAINT manual_confirmations_comprovativo_ck
          CHECK (fase <> 'comprovativo_cliente' OR evidencia_ref IS NOT NULL)
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION platform.manual_anexar(
          p_charge_id uuid, p_actor_contact_id uuid, p_asset_id uuid)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_charge  platform.payment_charges;
          v_cliente uuid;
          v_msg     text := 'comprovativo:' || p_asset_id::text;
        BEGIN
          SELECT * INTO v_charge FROM platform.payment_charges WHERE id = p_charge_id FOR UPDATE;
          -- A cobranca segue a ficha que ficou, se duas se juntaram (KAM-482).
          WITH RECURSIVE cadeia(contacto, passos) AS (
            SELECT o.contact_id, 0 FROM platform.orders_mirror o
             WHERE o.tenant_id = v_charge.tenant_id AND o.id = v_charge.order_id
            UNION ALL
            SELECT k.merged_into, c.passos + 1 FROM cadeia c
              JOIN platform.contacts k ON k.tenant_id = v_charge.tenant_id AND k.contact_id = c.contacto
             WHERE k.merged_into IS NOT NULL AND c.passos < 8)
          SELECT c.contacto INTO v_cliente FROM cadeia c ORDER BY c.passos DESC LIMIT 1;
          IF v_cliente IS NULL OR v_cliente IS DISTINCT FROM p_actor_contact_id
             OR v_charge.provider <> 'manual' OR v_charge.metodo = 'cod'
             OR NOT EXISTS (
               SELECT 1 FROM platform.media_assets a
                WHERE a.tenant_id = v_charge.tenant_id AND a.asset_id = p_asset_id
                  AND a.contact_id = p_actor_contact_id
                  AND a.classe IN ('media_imagem', 'media_documento')
                  AND a.estado IN ('pendente', 'armazenado')) THEN
            RETURN 'desconhecido';
          END IF;
          IF EXISTS (SELECT 1 FROM {CONFIRMACOES} m
                      WHERE m.charge_id = p_charge_id AND m.canal_msg_id = v_msg) THEN
            RETURN 'repetido';
          END IF;
          IF v_charge.estado NOT IN ('emitida', 'pendente_confirmacao') THEN
            RETURN 'fechada';
          END IF;
          IF (SELECT count(*) FROM {CONFIRMACOES} m
               WHERE m.charge_id = p_charge_id AND m.fase = 'comprovativo_cliente') >= {MAXIMO_POR_COBRANCA} THEN
            RETURN 'cheio';
          END IF;
          INSERT INTO {CONFIRMACOES} (tenant_id, charge_id, fase, actor_contact_id, canal_msg_id, evidencia_ref)
          VALUES (v_charge.tenant_id, p_charge_id, 'comprovativo_cliente', p_actor_contact_id, v_msg,
                  'nao_prova:' || p_asset_id::text);
          RETURN 'associado';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {ANEXAR} IS "
        "'Junta a cobranca um ficheiro que o cliente mandou, com o rotulo nao_prova (KAM-402). Devolve "
        "associado, repetido, cheio, fechada ou desconhecido. Nao mexe no estado da cobranca nem no "
        "ledger. SECURITY DEFINER porque escreve em manual_confirmations, onde nenhum papel de aplicacao "
        "tem INSERT; confere que a cobranca e o ficheiro sao do mesmo contacto.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {ANEXAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {ANEXAR} TO kamba_app")


def _dados_bancarios() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.iban_angolano(p_iban text) RETURNS boolean
        LANGUAGE sql IMMUTABLE PARALLEL SAFE
        SET search_path = pg_catalog AS $func$
          -- `AO` passa a `1024` no fim (ISO 13616).
          SELECT CASE WHEN p_iban ~ '^AO[0-9]{23}$'
                 THEN (substr(p_iban, 5) || '1024' || substr(p_iban, 3, 2))::numeric % 97 = 1
                 ELSE false END
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {VALIDO} IS "
        "'Se o texto e um IBAN angolano sem espacos, com o mod 97 certo (KAM-402). Nao diz se a conta "
        "existe nem de quem e.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {VALIDO} FROM PUBLIC")
    # O `CHECK` corre com os privilegios de quem escreve, e a `payment_accounts` escreve-a o lote.
    op.execute(f"GRANT EXECUTE ON FUNCTION {VALIDO} TO kamba_batch")
    op.execute(
        f"""
        ALTER TABLE {CONTAS}
          ADD COLUMN banco text,
          ADD COLUMN titular text,
          ADD COLUMN iban text,
          ADD CONSTRAINT payment_accounts_dados_bancarios_ck CHECK (
            (banco IS NULL AND titular IS NULL AND iban IS NULL)
            OR (banco IS NOT NULL AND titular IS NOT NULL AND iban IS NOT NULL
                AND length(btrim(banco)) BETWEEN 2 AND 60
                AND length(btrim(titular)) BETWEEN 2 AND 120
                AND platform.iban_angolano(iban)))
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {CONTAS}.iban IS "
        "'A conta para onde o cliente transfere, com o banco e o titular (KAM-402). Os tres ou nenhum. "
        "Escreve-a a conta_bancaria_confirmar, com o codigo que o dono escreveu no WhatsApp dele.'"
    )
    op.execute(
        f"GRANT SELECT (tenant_id, provider, estado, banco, titular, iban) ON {CONTAS} TO kamba_identity"
    )
    # O sinal de confianca da `0067` passa a ver a conta nova.
    _trocar(FUNCAO_DA_MUDANCA, CREDENCIAIS, CREDENCIAIS_E_BANCO)
    _trigger_da_conta(f"{CAMPOS_DA_0067}, banco, titular, iban")


def _trigger_da_conta(campos: str) -> None:
    op.execute(f"DROP TRIGGER {TRIGGER_DA_CONTA} ON {CONTAS}")
    op.execute(
        f"CREATE TRIGGER {TRIGGER_DA_CONTA} AFTER INSERT OR UPDATE OF {campos} ON {CONTAS} "
        f"FOR EACH ROW EXECUTE FUNCTION {FUNCAO_DA_MUDANCA}"
    )


def _pedidos() -> None:
    op.execute(
        f"""
        CREATE TABLE {PEDIDOS} (
          id            uuid CONSTRAINT payment_account_changes_pkey PRIMARY KEY
                        DEFAULT gen_random_uuid(),
          tenant_id     uuid NOT NULL,
          banco         text NOT NULL,
          titular       text NOT NULL,
          iban          text NOT NULL,
          codigo_resumo text NOT NULL
                        CONSTRAINT payment_account_changes_codigo_ck
                        CHECK (codigo_resumo ~ '^[0-9a-f]{{64}}$'),
          prazo         timestamptz NOT NULL,
          contact_id    uuid,
          criado_at     timestamptz NOT NULL DEFAULT now(),
          aplicado_at   timestamptz,
          -- O que aqui entra ja serve para a conta: nao falha depois de o dono escrever o codigo.
          CONSTRAINT payment_account_changes_dados_ck CHECK (
            length(btrim(banco)) BETWEEN 2 AND 60 AND length(btrim(titular)) BETWEEN 2 AND 120
            AND platform.iban_angolano(iban)),
          CONSTRAINT payment_account_changes_aplicado_ck CHECK (
            (aplicado_at IS NULL) = (contact_id IS NULL)),
          CONSTRAINT payment_account_changes_tenant_fk FOREIGN KEY (tenant_id)
            REFERENCES platform.tenants (id),
          CONSTRAINT payment_account_changes_contact_fk FOREIGN KEY (tenant_id, contact_id)
            REFERENCES platform.contacts (tenant_id, contact_id)
        )
        """
    )
    op.execute(
        f"CREATE UNIQUE INDEX payment_account_changes_vivo_uq ON {PEDIDOS} (tenant_id) "
        "WHERE aplicado_at IS NULL"
    )
    op.execute(f"CREATE INDEX payment_account_changes_tenant_idx ON {PEDIDOS} (tenant_id, criado_at)")
    op.execute(
        f"COMMENT ON TABLE {PEDIDOS} IS "
        "'Os dados bancarios que o dono escreveu no painel, a espera do codigo no WhatsApp dele "
        "(KAM-402). So o resumo do codigo; um pedido vivo por tenant, e um cancelado apaga-se. Os "
        "aplicados ficam: dizem para que conta mudou, quando e por que contacto.'"
    )
    rls.enable_tenant_rls("payment_account_changes")
    op.execute(f"REVOKE ALL ON {PEDIDOS} FROM PUBLIC")
    op.execute(f"GRANT SELECT (tenant_id, iban, prazo, aplicado_at) ON {PEDIDOS} TO kamba_identity")
    op.execute(f"GRANT SELECT (id, tenant_id), DELETE ON {PEDIDOS} TO kamba_batch")


def _pedir() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.conta_bancaria_pedir(
          p_banco text, p_titular text, p_iban text, p_codigo_resumo text) RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_tenant uuid := NULLIF(current_setting('app.tenant_id', true), '')::uuid;
        BEGIN
          -- Dois cliques ao mesmo tempo: o segundo espera, e e o codigo dele que vale.
          PERFORM 1 FROM platform.tenants t WHERE t.id = v_tenant FOR UPDATE;
          IF NOT FOUND THEN
            RAISE EXCEPTION 'conta_bancaria_pedir: o tenant do contexto nao existe'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF platform.confirmacoes_suspensas(NULL) THEN
            RETURN 'paradas';
          END IF;
          IF NOT EXISTS (SELECT 1 FROM {CONTAS} a
                          WHERE a.tenant_id = v_tenant AND a.provider = 'manual' AND a.estado = 'ativo') THEN
            RETURN 'sem_conta';
          END IF;
          DELETE FROM {PEDIDOS} r WHERE r.tenant_id = v_tenant AND r.aplicado_at IS NULL;
          INSERT INTO {PEDIDOS} (tenant_id, banco, titular, iban, codigo_resumo, prazo)
          VALUES (v_tenant, btrim(p_banco), btrim(p_titular), p_iban, p_codigo_resumo, now() + interval '1 hour');
          RETURN 'pedido';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {PEDIR} IS "
        "'Guarda os dados bancarios novos e o resumo de um codigo, por uma hora (proposta, KAM-402). "
        "Nao mexe na conta. Devolve pedido, paradas ou sem_conta. SECURITY DEFINER: com INSERT, o papel "
        "do painel escolhia o prazo e dava um pedido por aplicado.'"
    )
    op.execute(
        f"""
        CREATE FUNCTION platform.conta_bancaria_cancelar() RETURNS boolean
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        BEGIN
          DELETE FROM {PEDIDOS} r WHERE r.aplicado_at IS NULL;
          RETURN FOUND;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {CANCELAR} IS "
        "'O dono desiste da mudanca de conta que pediu (KAM-402): o codigo deixa de servir. SECURITY "
        "DEFINER para o painel nao ter DELETE na tabela, que guarda tambem as mudancas feitas.'"
    )
    for funcao in (PEDIR, CANCELAR):
        op.execute(f"REVOKE ALL ON FUNCTION {funcao} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {funcao} TO kamba_identity")


def _confirmar() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.conta_bancaria_confirmar(p_codigo_resumo text, p_contact_id uuid)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_tenant uuid := NULLIF(current_setting('app.tenant_id', true), '')::uuid;
          v_dono   platform.contacts;
          v_pedido {PEDIDOS};
          v_conta  uuid;
        BEGIN
          -- A tranca da `definir_dono` e a da `conta_bancaria_pedir`.
          PERFORM 1 FROM platform.tenants t WHERE t.id = v_tenant FOR UPDATE;
          SELECT * INTO v_dono FROM platform.contacts k
           WHERE k.tenant_id = v_tenant AND k.contact_id = p_contact_id AND k.papel = 'dono'
             AND k.erased_at IS NULL AND k.merged_into IS NULL;
          -- A quem nao e o dono nao se diz se o codigo existe.
          IF NOT FOUND THEN
            RETURN 'invalido';
          END IF;
          SELECT * INTO v_pedido FROM {PEDIDOS} r
           WHERE r.tenant_id = v_tenant AND r.codigo_resumo = p_codigo_resumo
           ORDER BY r.criado_at DESC LIMIT 1;
          IF NOT FOUND THEN
            RETURN 'invalido';
          END IF;
          IF v_pedido.aplicado_at IS NOT NULL THEN
            RETURN 'repetido';
          END IF;
          IF v_pedido.prazo <= now() THEN
            RETURN 'invalido';
          END IF;
          IF platform.confirmacoes_suspensas_trancar(p_contact_id) THEN
            RETURN 'paradas';
          END IF;
          -- O bloqueio das accoes do dono depois de trocar de telefone (KAM-118).
          IF v_dono.papel_mudou_at > now() - interval '24 hours' THEN
            RETURN 'dono_recente';
          END IF;
          UPDATE {CONTAS} a
             SET banco = v_pedido.banco, titular = v_pedido.titular, iban = v_pedido.iban
           WHERE a.tenant_id = v_tenant AND a.provider = 'manual' AND a.estado = 'ativo'
          RETURNING a.id INTO v_conta;
          IF NOT FOUND THEN
            RETURN 'sem_conta';
          END IF;
          UPDATE {PEDIDOS} SET aplicado_at = now(), contact_id = p_contact_id WHERE id = v_pedido.id;
          PERFORM platform.audit_append(
            v_tenant, 'owner', p_contact_id::text, 'settings.update', 'payment_accounts',
            v_conta::text, NULL,
            sha256(convert_to(v_pedido.banco || chr(31) || v_pedido.titular || chr(31) || v_pedido.iban, 'UTF8')));
          RETURN 'aplicado';
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {CONFIRMAR} IS "
        "'O dono escreveu no WhatsApp dele o codigo que o painel mostrou: os dados bancarios passam a "
        "valer (KAM-402). Devolve aplicado, repetido, paradas, dono_recente, sem_conta ou invalido. "
        "SECURITY DEFINER: a 0027 nega a escrita na payment_accounts a kamba_app, e continua a negar.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {CONFIRMAR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {CONFIRMAR} TO kamba_app")


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0129`: troca uma linha no corpo que a base tem, e falha se nao a encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION 'a {funcao} nao tem uma, e uma so, linha para trocar';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )


def _ha(tabela: str, condicao: str) -> int:
    # Com o `FORCE`, o dono ve zero linhas e a guarda passava sempre (KAM-050).
    op.execute(f"ALTER TABLE {tabela} NO FORCE ROW LEVEL SECURITY")
    quantas = op.get_bind().exec_driver_sql(f"SELECT count(*) FROM {tabela} WHERE {condicao}").scalar_one()
    op.execute(f"ALTER TABLE {tabela} FORCE ROW LEVEL SECURITY")
    return quantas


def downgrade() -> None:
    if comprovativos := _ha(CONFIRMACOES, "fase = 'comprovativo_cliente'"):
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {comprovativos} comprovativo(s) ligados a cobrancas, e "
            "sao registo de auditoria. Exporte-os antes de descer."
        )
    if contas := _ha(CONTAS, "iban IS NOT NULL"):
        raise RuntimeError(
            f"downgrade da {revision} recusado: ha {contas} conta(s) com IBAN, e sem ele a loja ficava sem "
            "onde receber. Passe-o para as `manual_instrucoes` antes de descer."
        )
    for funcao in (CONFIRMAR, CANCELAR, PEDIR):
        op.execute(f"DROP FUNCTION {funcao}")
    rls.disable_tenant_rls("payment_account_changes")
    op.execute(f"DROP TABLE {PEDIDOS}")
    _trigger_da_conta(CAMPOS_DA_0067)
    _trocar(FUNCAO_DA_MUDANCA, CREDENCIAIS_E_BANCO, CREDENCIAIS)
    op.execute(
        f"REVOKE SELECT (tenant_id, provider, estado, banco, titular, iban) ON {CONTAS} FROM kamba_identity"
    )
    op.execute(
        f"ALTER TABLE {CONTAS} DROP CONSTRAINT payment_accounts_dados_bancarios_ck, "
        "DROP COLUMN iban, DROP COLUMN titular, DROP COLUMN banco"
    )
    op.execute(f"DROP FUNCTION {VALIDO}")
    _trocar(RETIRAR, ULTIMA_QUE_DECIDIU, ULTIMA_LINHA)
    op.execute(f"DROP FUNCTION {ANEXAR}")
    op.execute(f"ALTER TABLE {CONFIRMACOES} DROP CONSTRAINT manual_confirmations_comprovativo_ck")
    _fase(FASES_DA_0032)
