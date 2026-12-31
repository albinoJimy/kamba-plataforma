# O que o PAY deixa quando confirma: o `pagamento_confirmado` de uma encomenda, que o `order_paga_exige_prova` da 0221
# le no COMMIT (KAM-044). So para sementes que nao correm o PAY, em Python e em TypeScript, como administrador.
#
# Escreve a linha a mao e NAO chama a `append_payment_event`, de proposito: essa muda a cobranca e emite o evento para
# o outbox, e quem semeia quer so a prova. A cadeia fica certa, com o hash da funcao de producao.
# O `tests_bd/apoio.ts` le este texto daqui: nao se escreve duas vezes.
SQL = """DO $semente$
DECLARE
  v_tenant    uuid := '__TENANT__';
  v_encomenda uuid := '__ENCOMENDA__';
  v_metodo    text := '__METODO__';
  c           platform.payment_charges;
  v_conta     platform.payment_accounts;
  v_ref       text;
  v_seq       integer;
  v_prev      bytea;
  v_quem      uuid := gen_random_uuid();
  v_vazio     bytea := sha256(convert_to('{}', 'UTF8'));
BEGIN
  SELECT * INTO c FROM platform.payment_charges
   WHERE tenant_id = v_tenant AND order_id = v_encomenda ORDER BY tentativa DESC LIMIT 1;
  IF NOT FOUND THEN
    SELECT * INTO v_conta FROM platform.payment_accounts WHERE tenant_id = v_tenant ORDER BY estado = 'ativo' DESC LIMIT 1;
    IF NOT FOUND THEN
      -- Nem o sinal de conta nova, que muda a confianca da loja (KAM-097).
      ALTER TABLE platform.payment_accounts DISABLE TRIGGER payment_accounts_mudanca_de_conta;
      INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, entidade, estado, webhook_token)
      VALUES ('pme', v_tenant, 'proxypay', '00123', 'ativo', gen_random_uuid()::text) RETURNING * INTO v_conta;
      ALTER TABLE platform.payment_accounts ENABLE TRIGGER payment_accounts_mudanca_de_conta;
    END IF;
    -- Nem o tecto da confianca, que e de quem cobra (KAM-096): a loja da semente pode nao ter nivel.
    ALTER TABLE platform.payment_charges DISABLE TRIGGER payment_charges_dentro_do_tecto;
    INSERT INTO platform.payment_charges (tenant_id, account_id, provider, metodo, referencia, amount_minor, valid_until, order_id)
    SELECT v_tenant, v_conta.id, v_conta.provider, 'referencia', 'ENSAIO' || left(v_encomenda::text, 8), greatest(o.total_minor, 1),
           now() + interval '24 hours', o.id
      FROM platform.orders_mirror o WHERE o.tenant_id = v_tenant AND o.id = v_encomenda
    RETURNING * INTO STRICT c;
    ALTER TABLE platform.payment_charges ENABLE ALWAYS TRIGGER payment_charges_dentro_do_tecto;
  END IF;
  v_ref := coalesce(c.referencia, c.id::text || '#' || c.tentativa::text);
  SELECT 1 + count(*) INTO v_seq FROM platform.payment_events
   WHERE provider = c.provider AND account_id = c.account_id AND referencia = v_ref AND tipo_evento = 'pagamento_confirmado';
  SELECT row_hash INTO v_prev FROM platform.payment_events WHERE charge_id = c.id ORDER BY id DESC LIMIT 1;
  v_prev := coalesce(v_prev, decode(repeat('00', 32), 'hex'));
  -- As duas pessoas do G8 nao sao desta semente. Volta a ficar ligado na mesma transaccao.
  IF v_metodo = 'manual' THEN
    ALTER TABLE platform.payment_events DISABLE TRIGGER payment_events_g8_humano;
  END IF;
  INSERT INTO platform.payment_events (tenant_id, charge_id, order_id, provider, account_id, referencia, tipo_evento, sequencia,
      valor_minor, currency, authn_method, authn_ok, decisao, actor_kind, actor_id, payload_hash, recebido_at, prev_hash, row_hash)
  VALUES (v_tenant, c.id, v_encomenda, c.provider, c.account_id, v_ref, 'pagamento_confirmado', v_seq, c.amount_minor, c.currency,
      v_metodo, true, 'aceite', CASE v_metodo WHEN 'manual' THEN 'dono' ELSE 'provider' END,
      CASE v_metodo WHEN 'manual' THEN v_quem END, v_vazio, now(), v_prev,
      platform.payment_event_row_hash(v_prev, v_tenant, c.id, v_encomenda, NULL, c.provider, c.account_id, v_ref,
        'pagamento_confirmado', v_seq, '', c.amount_minor, c.currency, v_metodo, true, 'aceite', NULL,
        CASE v_metodo WHEN 'manual' THEN 'dono' ELSE 'provider' END, CASE v_metodo WHEN 'manual' THEN v_quem END,
        v_vazio, NULL, now()));
  IF v_metodo = 'manual' THEN
    ALTER TABLE platform.payment_events ENABLE ALWAYS TRIGGER payment_events_g8_humano;
  END IF;
END $semente$
"""
