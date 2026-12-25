"""Pagamentos retidos: a operacao liberta com duas pessoas, ou recusa (KAM-433).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

Acima do limite diario, ou das confirmacoes por contacto (M-3, `0032`), a confirmacao da loja fica
com `decisao = 'retem'`. O texto diz ao dono que a KAMBA verifica, e nao havia por onde: a cobranca
ficava em `pendente_confirmacao` ate alguem escrever na base.

## O que muda, e o que nao

```text
pagamentos_retidos()   os que estao retidos agora: a lista, a decisao e o alerta leem todos daqui
retido_decidir()       liberta (duas pessoas) ou recusa (uma), sempre com motivo
```

**Os limites e a regra das duas pessoas da loja ficam como estao.** Libertar levanta so o M-3, e so
daquela confirmacao. Quem confirmou continua a ser a pessoa da loja: escreve-se a fase que a
`manual_confirmar` escreveria se o limite nao tivesse sido atingido, com o mesmo actor e o mesmo
valor, e o pagamento segue pela `append_payment_event` e pelo G8 (ADR-013). Acima do limiar, e sem a
primeira aprovacao dada, fica a faltar a segunda pessoa.

**Duas pessoas da KAMBA para libertar** (`docs/tecnica/04` §9: «confirmacoes de ops exigem motivo e
dupla aprovacao»), como na `billing_confirmar_ops` (`0055`) e no descarte da fila de mortos. **O
limite, o mesmo dos dois:** o nome e o que quem opera escreve; contra quem tenha a credencial do
lote, a barreira e a credencial.

Recusar devolve a cobranca a `emitida`, com `recusado_pela_kamba`: o cliente pode dizer outra vez que
pagou, e se ninguem fizer nada ela expira pelo prazo. O `payment.not_completed` sai na mesma transaccao,
e o cliente ouve o mesmo que quando e a loja a dizer que nao recebeu (KAM-403).

**O valor e o que falta pagar**, e nao o total: a loja pode ja ter registado uma parte, e o que
chega a mais abre o caso de devolucao da `pagamento_manual_receber` (`0128`).

**Uma cobranca que expirou e ficou retida** ainda se decide durante os sete dias da `0128`. Acima do
limiar das duas pessoas so se pode recusar: ja nao ha onde espere pela segunda.

## A `numerario_receber` e a `cobranca_situacao`

Numa cobranca em numerario, a primeira aprovacao so deixava de valer com o silencio do dono. Depois
de uma recusa, o dono ficava preso em `mesmo_confirmador`. A recusa passa a fechar tambem essa ronda,
e a contar como `recusado` na situacao que o cliente ouve; troca-se em cada uma a linha dos motivos e
mais nenhuma, sobre o corpo que a base tem.

## Quem comprou com outra ficha

As tres portas da confirmacao comparavam quem confirma com o contacto exacto da encomenda. Quem comprou
com uma ficha que depois se fundiu na sua confirmava o proprio pagamento. Passam a ler a cadeia de
`merged_into`, como a `0071`, e a `retido_decidir` tambem.

## O `downgrade`

Larga as duas funcoes e a tabela, com as decisoes que la estiverem; o que elas produziram fica na
`manual_confirmations` e no ledger.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0129"
down_revision = "0128"
branch_labels = None
depends_on = None
# So acrescenta: a versao anterior da aplicacao nao le a tabela nem chama as funcoes.
fase = "expand"

DECISOES = "platform.retained_payment_reviews"
RETIDOS = "platform.pagamentos_retidos()"
DECIDIR = "platform.retido_decidir(uuid, text, text, text)"
#: Quem comprou, ou disse que pagou, com uma ficha que depois se fundiu noutra: a cadeia de
#: `merged_into`, ate oito passos, como na `0071`. Falta-lhe o fim: quem quer confirmar, e o parentese.
COMPROU_COM_OUTRA_FICHA = """EXISTS (
               WITH RECURSIVE cadeia(contacto, passos) AS (
                 SELECT b.contacto, 0 FROM (
                   SELECT v_cliente
                   UNION ALL
                   SELECT q.actor_contact_id FROM platform.manual_confirmations q
                    WHERE q.charge_id = v_charge.id AND q.fase = 'declaracao_cliente') b(contacto)
                 UNION ALL
                 SELECT k.merged_into, c.passos + 1 FROM cadeia c
                   JOIN platform.contacts k
                     ON k.tenant_id = v_charge.tenant_id AND k.contact_id = c.contacto
                  WHERE k.merged_into IS NOT NULL AND c.passos < 8)
               SELECT 1 FROM cadeia c WHERE c.contacto = """

#: A comparacao com o contacto exacto: a da `0032`, e a da `0117` e da `0128`.
O_CLIENTE_DA_0032 = "IF p_actor_contact_id = v_cliente THEN"
O_CLIENTE = "IF p_actor_contact_id = v_cliente OR EXISTS ("

MANUAL_CONFIRMAR = "platform.manual_confirmar(uuid, uuid, text, bigint)"
NUMERARIO_RECEBER = "platform.numerario_receber(uuid, uuid, text, bigint)"
PAGAMENTO_RECEBER = "platform.pagamento_manual_receber(uuid, uuid, text, bigint)"

#: O que se troca em cada funcao que ja existia: `(assinatura, antes, depois)`.
TROCAS = (
    (
        "platform.numerario_receber(uuid, uuid, text, bigint)",
        "r.motivo = 'silencio_do_dono'",
        "r.motivo IN ('silencio_do_dono', 'recusado_pela_kamba')",
    ),
    (
        "platform.cobranca_situacao(uuid)",
        "WHEN u.motivo = 'nao_recebido' THEN 'recusado'",
        "WHEN u.motivo IN ('nao_recebido', 'recusado_pela_kamba') THEN 'recusado'",
    ),
    (
        "platform.cobranca_situacao(uuid)",
        "OR m.motivo IN ('nao_recebido', 'silencio_do_dono')",
        "OR m.motivo IN ('nao_recebido', 'recusado_pela_kamba', 'silencio_do_dono')",
    ),
)


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {DECISOES} (
          id             uuid CONSTRAINT retained_payment_reviews_pkey PRIMARY KEY
                         DEFAULT gen_random_uuid(),
          tenant_id      uuid NOT NULL,
          confirmacao_id uuid NOT NULL,
          decisao        text NOT NULL
                         CONSTRAINT retained_payment_reviews_decisao_ck
                         CHECK (decisao IN ('liberta', 'recusa')),
          operador       text NOT NULL
                         CONSTRAINT retained_payment_reviews_operador_ck
                         CHECK (operador <> '' AND operador = lower(btrim(operador))),
          -- Nem telefone nem IBAN: nove algarismos seguidos, mesmo com espacos, pontos ou hifenes.
          motivo         text NOT NULL
                         CONSTRAINT retained_payment_reviews_motivo_ck
                         CHECK (length(btrim(motivo)) BETWEEN 5 AND 300
                                AND motivo !~ '([0-9][ .-]*){{9}}'),
          criado_at      timestamptz NOT NULL DEFAULT now(),
          -- A mesma pessoa nao aprova duas vezes.
          CONSTRAINT retained_payment_reviews_pessoa_uq UNIQUE (confirmacao_id, decisao, operador),
          CONSTRAINT retained_payment_reviews_tenant_fk FOREIGN KEY (tenant_id)
            REFERENCES platform.tenants (id),
          CONSTRAINT retained_payment_reviews_confirmacao_fk FOREIGN KEY (confirmacao_id)
            REFERENCES platform.manual_confirmations (id)
        )
        """
    )
    op.execute(f"CREATE INDEX retained_payment_reviews_tenant_idx ON {DECISOES} (tenant_id, criado_at)")
    op.execute(
        f"COMMENT ON TABLE {DECISOES} IS "
        "'O que a operacao da KAMBA decidiu de cada confirmacao retida por um limite (KAM-433): quem, "
        "o que e porque. Libertar pede duas linhas de pessoas diferentes. So se acrescenta, e so pela "
        "retido_decidir.'"
    )
    rls.enable_tenant_rls("retained_payment_reviews")
    op.execute(f"REVOKE ALL ON {DECISOES} FROM PUBLIC")
    op.execute(f"GRANT SELECT ON {DECISOES} TO kamba_batch, kamba_audit")
    _retidos()
    _decidir()
    for funcao, antes, depois in TROCAS:
        _trocar(funcao, antes, depois)
    _trocar(MANUAL_CONFIRMAR, O_CLIENTE_DA_0032, f"IF {COMPROU_COM_OUTRA_FICHA}p_actor_contact_id) OR p_actor_contact_id = v_cliente THEN")
    _trocar(NUMERARIO_RECEBER, O_CLIENTE, f"IF {COMPROU_COM_OUTRA_FICHA}p_actor_contact_id) OR p_actor_contact_id = v_cliente OR EXISTS (")
    _trocar(PAGAMENTO_RECEBER, O_CLIENTE, f"IF {COMPROU_COM_OUTRA_FICHA}p_actor_contact_id) OR p_actor_contact_id = v_cliente OR EXISTS (")


def _retidos() -> None:
    op.execute(
        f"""
        CREATE FUNCTION {RETIDOS}
        RETURNS TABLE (
          confirmacao_id uuid, tenant_id uuid, charge_id uuid, numero_publico text, metodo text,
          amount_minor bigint, currency text, motivo text, retido_at timestamptz)
        LANGUAGE sql STABLE SECURITY INVOKER
        SET search_path = pg_catalog, platform AS $func$
          -- Repetir a mesma confirmacao nao e outra: fica a primeira, com a idade e a aprovacao dela.
          SELECT DISTINCT ON (m.charge_id)
                 m.id, m.tenant_id, m.charge_id, o.numero_publico, c.metodo,
                 c.amount_minor, c.currency::text, m.motivo, m.criado_at
            FROM platform.manual_confirmations m
            JOIN platform.payment_charges c ON c.tenant_id = m.tenant_id AND c.id = m.charge_id
            LEFT JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id
           WHERE m.decisao = 'retem'
             -- A que expirou so se confirma nas condicoes da pagamento_manual_receber (`0128`).
             AND (c.estado = 'pendente_confirmacao'
                  OR (c.estado = 'expirada' AND c.valid_until >= now() - interval '7 days'
                      AND NOT EXISTS (
                        SELECT 1 FROM platform.payment_charges o2
                         WHERE o2.tenant_id = c.tenant_id AND o2.order_id = c.order_id
                           AND o2.id <> c.id AND o2.estado NOT IN ('expirada', 'cancelada'))
                      -- Retida antes de expirar, so expirou porque um valor errado a devolveu a `emitida`.
                      AND NOT EXISTS (
                        SELECT 1 FROM platform.payment_events e
                         WHERE e.tenant_id = c.tenant_id AND e.charge_id = c.id
                           AND e.tipo_evento = 'cobranca_expirada' AND e.recebido_at > m.criado_at)))
             -- Um valor errado escrito depois nao a tira daqui; estes tiram.
             AND NOT EXISTS (
               SELECT 1 FROM platform.manual_confirmations r
                WHERE r.charge_id = m.charge_id AND r.criado_at > m.criado_at
                  AND (r.fase = 'declaracao_cliente'
                       OR r.decisao IN ('confirma', 'exige_segunda', 'parcial')
                       OR (r.decisao = 'retem'
                           AND (r.actor_contact_id, r.valor_declarado_minor)
                               IS DISTINCT FROM (m.actor_contact_id, m.valor_declarado_minor))
                       OR r.motivo IN ('silencio_do_dono', 'nao_recebido', 'recusado_pela_kamba')))
           ORDER BY m.charge_id, m.criado_at, m.id
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {RETIDOS} IS "
        "'As confirmacoes que um limite do M-3 reteve e que ainda esperam decisao (KAM-433). SECURITY "
        "INVOKER: a kamba_batch ve as de todas as lojas, e dentro da retido_decidir so a do contexto.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {RETIDOS} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {RETIDOS} TO kamba_batch")


def _decidir() -> None:
    op.execute(
        f"""
        CREATE FUNCTION platform.retido_decidir(
          p_confirmacao_id uuid, p_decisao text, p_motivo text, p_operador text)
        RETURNS text
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_retida   platform.manual_confirmations;
          v_charge   platform.payment_charges;
          v_cliente  uuid;
          v_conf     platform.payment_confirmers;
          v_primeira uuid;
          v_falta    bigint;
          v_expirada boolean;
          v_tecto    bigint;
          v_decisao  text;
          v_fase     text;
          v_id       uuid;
        BEGIN
          SELECT * INTO v_retida FROM platform.manual_confirmations m WHERE m.id = p_confirmacao_id;
          IF NOT FOUND THEN
            RETURN 'nao_retido';
          END IF;
          -- A tranca das outras portas: a loja a confirmar, ou outra pessoa a decidir, esperam.
          SELECT * INTO v_charge FROM platform.payment_charges c WHERE c.id = v_retida.charge_id FOR UPDATE;
          IF NOT EXISTS (SELECT 1 FROM platform.pagamentos_retidos() r
                          WHERE r.confirmacao_id = p_confirmacao_id) THEN
            RETURN 'nao_retido';
          END IF;
          v_expirada := v_charge.estado = 'expirada';
          SELECT v_charge.amount_minor - coalesce(sum(m.valor_declarado_minor), 0) INTO v_falta
            FROM platform.manual_confirmations m
           WHERE m.charge_id = v_charge.id AND m.decisao = 'parcial';
          SELECT o.contact_id INTO v_cliente FROM platform.orders_mirror o
           WHERE o.tenant_id = v_charge.tenant_id AND o.id = v_charge.order_id;

          IF p_decisao = 'liberta' THEN
            -- A primeira aprovacao da ronda, como a le a pagamento_manual_receber.
            SELECT m.actor_contact_id INTO v_primeira FROM platform.manual_confirmations m
             WHERE m.charge_id = v_charge.id AND m.fase = 'confirmacao'
               AND m.decisao = 'exige_segunda' AND m.valor_bate
               AND NOT EXISTS (
                 SELECT 1 FROM platform.manual_confirmations r
                  WHERE r.charge_id = m.charge_id AND r.criado_at >= m.criado_at AND r.id <> m.id
                    AND (r.fase = 'declaracao_cliente'
                         OR r.decisao = 'parcial'
                         OR r.motivo IN ('silencio_do_dono', 'nao_recebido', 'recusado_pela_kamba')))
             ORDER BY m.criado_at DESC, m.id DESC LIMIT 1;
            -- Quem deu a primeira e corrigiu o valor: a dele e a retida, e nao ha outra.
            IF v_primeira = v_retida.actor_contact_id THEN
              v_primeira := NULL;
            END IF;
            -- Desde que ficou retida, a pessoa pode ter saido da loja: o M-1 e o M-5 conferem-se outra vez.
            SELECT * INTO v_conf FROM platform.payment_confirmers p
             WHERE p.tenant_id = v_charge.tenant_id AND p.contact_id = v_retida.actor_contact_id
               FOR SHARE;
            IF v_conf.ativo IS NOT TRUE
               OR v_retida.actor_contact_id IS NOT DISTINCT FROM v_cliente
               OR {COMPROU_COM_OUTRA_FICHA}v_retida.actor_contact_id)
               -- A ficha de quem confirmou fundiu-se noutra: ja nao se sabe se e outra pessoa.
               OR EXISTS (SELECT 1 FROM platform.contacts k
                           WHERE k.tenant_id = v_charge.tenant_id
                             AND k.contact_id = v_retida.actor_contact_id AND k.merged_into IS NOT NULL)
               OR (v_primeira IS NOT NULL AND NOT v_conf.pode_segunda_aprovacao)
               OR v_retida.valor_bate IS NOT TRUE
               OR (v_retida.valor_declarado_minor >= v_falta) IS NOT TRUE THEN
              RETURN 'sem_confirmador';
            END IF;
            v_tecto := platform.ten_tecto(v_charge.tenant_id, 'manual_dupla_acima_minor');
            -- `NULL` exige a segunda, como na 0032.
            v_decisao := CASE
              WHEN v_primeira IS NULL AND (v_tecto IS NULL OR v_charge.amount_minor > v_tecto)
                THEN 'exige_segunda'
              ELSE 'confirma' END;
            v_fase := CASE WHEN v_primeira IS NULL THEN 'confirmacao' ELSE 'segunda_aprovacao' END;
            IF v_expirada AND v_decisao = 'exige_segunda' THEN
              RETURN 'fora_do_prazo';
            END IF;
          ELSIF p_decisao IS DISTINCT FROM 'recusa' THEN
            RAISE EXCEPTION 'retido_decidir: a decisao % nao existe', p_decisao
              USING ERRCODE = 'check_violation';
          END IF;

          INSERT INTO platform.retained_payment_reviews (
              tenant_id, confirmacao_id, decisao, operador, motivo)
            VALUES (
              v_charge.tenant_id, p_confirmacao_id, p_decisao, lower(btrim(p_operador)), btrim(p_motivo))
            ON CONFLICT ON CONSTRAINT retained_payment_reviews_pessoa_uq DO NOTHING;

          IF p_decisao = 'recusa' THEN
            v_decisao := 'rejeita'; v_fase := 'rejeicao';
          ELSIF (SELECT count(*) FROM platform.retained_payment_reviews d
                  WHERE d.confirmacao_id = p_confirmacao_id AND d.decisao = 'liberta') < 2 THEN
            RETURN 'falta_outra_pessoa';
          END IF;

          INSERT INTO platform.manual_confirmations (
              tenant_id, charge_id, fase, actor_contact_id, canal_msg_id,
              valor_declarado_minor, valor_bate, motivo, decisao, criado_at)
            VALUES (
              v_charge.tenant_id, v_charge.id, v_fase, v_retida.actor_contact_id,
              'retido' || ':' || p_confirmacao_id::text,
              v_retida.valor_declarado_minor, v_retida.valor_bate,
              CASE p_decisao WHEN 'recusa' THEN 'recusado_pela_kamba' ELSE 'libertado_pela_kamba' END,
              v_decisao,
              -- A ordem das fases e a de quem teve a tranca, como na 0128.
              clock_timestamp())
            RETURNING id INTO v_id;

          PERFORM platform.append_payment_event(
            p_charge_id => v_charge.id,
            -- Uma cobranca que expirou nao volta atras: a recusa dela so fica escrita.
            p_tipo_evento => CASE
              WHEN v_decisao = 'confirma' THEN 'pagamento_confirmado'
              WHEN v_decisao = 'rejeita' AND NOT v_expirada THEN 'confirmacao_manual_rejeitada'
              ELSE 'confirmacao_manual_registada' END,
            p_account_id => v_charge.account_id,
            p_valor_minor => v_charge.amount_minor,
            p_authn_method => 'manual',
            p_authn_ok => true,
            p_decisao => CASE v_decisao
              WHEN 'confirma' THEN 'aceite' WHEN 'rejeita' THEN 'rejeitada' ELSE 'informativo' END,
            p_motivo => CASE p_decisao WHEN 'recusa' THEN 'recusado_pela_kamba' ELSE 'libertado_pela_kamba' END,
            -- Quem confirma e a pessoa da loja; quem recusa e a operacao.
            p_actor_kind => CASE p_decisao WHEN 'recusa' THEN 'ops' ELSE 'dono' END,
            p_actor_id => v_retida.actor_contact_id,
            p_payload => jsonb_build_object(
              'confirmacao_id', v_id, 'fase', v_fase, 'retida_id', p_confirmacao_id));

          IF v_decisao = 'confirma' AND v_retida.valor_declarado_minor > v_falta THEN
            PERFORM platform.evt_emitir(
              'order.refund_requested', 1::smallint, v_charge.tenant_id, 'order', v_charge.order_id::text,
              jsonb_build_object(
                'order_id', v_charge.order_id, 'motivo', 'pagamento_duplicado',
                'valor_minor', v_retida.valor_declarado_minor - v_falta, 'currency', v_charge.currency));
          ELSIF v_decisao = 'rejeita' AND NOT v_expirada THEN
            PERFORM platform.evt_emitir(
              'payment.not_completed', 1::smallint, v_charge.tenant_id, 'order', v_charge.order_id::text,
              jsonb_build_object('order_id', v_charge.order_id, 'desfecho', 'recusado'));
          END IF;

          RETURN CASE
            WHEN v_decisao = 'confirma' THEN 'pago'
            WHEN v_decisao = 'exige_segunda' THEN 'falta_a_segunda_pessoa'
            WHEN v_expirada THEN 'recusado_expirada'
            ELSE 'recusado' END;
        END $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {DECIDIR} IS "
        "'A operacao liberta, com duas pessoas, ou recusa uma confirmacao retida (KAM-433). Devolve pago, "
        "falta_a_segunda_pessoa, recusado, recusado_expirada, falta_outra_pessoa, sem_confirmador, fora_do_prazo ou nao_retido. SECURITY "
        "DEFINER porque escreve em manual_confirmations, onde nenhum papel tem INSERT; so a kamba_batch a "
        "executa, e so no tenant do contexto.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {DECIDIR} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {DECIDIR} TO kamba_batch")


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """Troca uma linha no corpo de uma funcao que ja existe, e falha se nao a encontrar uma so vez."""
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


def downgrade() -> None:
    for funcao, antes, depois in TROCAS:
        _trocar(funcao, depois, antes)
    _trocar(MANUAL_CONFIRMAR, f"IF {COMPROU_COM_OUTRA_FICHA}p_actor_contact_id) OR p_actor_contact_id = v_cliente THEN", O_CLIENTE_DA_0032)
    _trocar(NUMERARIO_RECEBER, f"IF {COMPROU_COM_OUTRA_FICHA}p_actor_contact_id) OR p_actor_contact_id = v_cliente OR EXISTS (", O_CLIENTE)
    _trocar(PAGAMENTO_RECEBER, f"IF {COMPROU_COM_OUTRA_FICHA}p_actor_contact_id) OR p_actor_contact_id = v_cliente OR EXISTS (", O_CLIENTE)
    op.execute(f"DROP FUNCTION {DECIDIR}")
    op.execute(f"DROP FUNCTION {RETIDOS}")
    rls.disable_tenant_rls("retained_payment_reviews")
    op.execute(f"DROP TABLE {DECISOES}")
