"""A consola diz o que mudou na conta de uma loja, e o que esta em jogo (KAM-650).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

A lista `casos` da consola dizia «a conta que recebe o dinheiro, ou o NIF dela, mudou», e mais nada. O fundador viu-a a
2027-01-01 e respondeu que nao saberia se devia suspender a loja.

## O que muda

```text
caso_da_conta        nova: as mudancas de um caso destes, uma a uma, as transferencias desde a primeira, a ultima resposta da
                     KAMBA a uma mudanca desta loja, e desde quando ha uma suspensao por aplicar
breakglass_ler       os `casos` passam a trazer o prazo de cada um e, num caso destes, a `caso_da_conta`
ts_mudanca_de_conta  o sinal por confirmar passa a dizer se o que mudou foi o `nif` ou a `conta`, na chave `fonte`
```

**Da conta so saem os quatro ultimos algarismos e o banco, do NIF os quatro ultimos, e do titular so se mudou.** O nome e o
telefone nao saem.

Uma mudanca casa com o pedido do dono pela hora: o sinal e o `aplicado_at` nascem na mesma transaccao (`0156`). Uma que nao
tem pedido nao passou pelo codigo do dono.

**Ninguem passa a poder mais do que podia.** A funcao nao se chama de fora: so a `breakglass_ler` a usa.
"""

from __future__ import annotations

from alembic import op

revision = "0223"
down_revision = "0222"
branch_labels = None
depends_on = None
# So acrescenta chaves a um JSON: a consola anterior nao as le.
fase = "expand"

CASO = "platform.caso_da_conta(uuid)"
LER = "platform.breakglass_ler(text, text)"
MUDANCA = "platform.ts_mudanca_de_conta()"

LINHA = "'tipo', r.tipo, 'causa', r.causa, 'versao', r.versao))"
LINHA_NOVA = (
    "'tipo', r.tipo, 'causa', r.causa, 'versao', r.versao,\n"
    "                       'prazo', (SELECT c.sla_due_at FROM platform.review_case c WHERE c.id = r.caso_id),\n"
    "                       'conta', CASE WHEN r.especie IN ('conta_por_confirmar', 'conta_confirmada')"
    " THEN platform.caso_da_conta(r.caso_id) END))"
)

POR_CONFIRMAR = """VALUES (v_tenant, 'mudanca_de_conta', 'alta', gen_random_uuid(),
                      '{}'::jsonb, now());"""
POR_CONFIRMAR_COM_FONTE = """VALUES (v_tenant, 'mudanca_de_conta', 'alta', gen_random_uuid(),
                      jsonb_build_object('fonte', CASE TG_TABLE_NAME WHEN 'tenants' THEN 'nif' ELSE 'conta' END), now());"""


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.caso_da_conta(p_caso uuid) RETURNS jsonb
        LANGUAGE sql STABLE
        SET search_path = pg_catalog, platform AS $func$
          WITH caso AS (
            SELECT r.tenant_id, r.evidencias FROM platform.review_case r WHERE r.id = p_caso
          ), mudancas AS (
            SELECT s.tenant_id, s.ocorrido_em AS em, s.tipo = 'mudanca_de_conta_confirmada' AS confirmada,
                   s.detalhe ->> 'fonte' AS fonte, d.id IS NOT NULL AS com_codigo, d.sms_hmac IS NOT NULL AS por_sms,
                   d.banco, right(d.iban, 4) AS depois, a.banco AS banco_antes, right(a.iban, 4) AS antes,
                   d.titular <> a.titular AS titular_mudou,
                   EXISTS (SELECT 1 FROM platform.contacts k WHERE k.tenant_id = s.tenant_id
                              AND k.papel_mudou_at BETWEEN s.ocorrido_em - interval '30 days' AND s.ocorrido_em) AS dono_novo
              FROM caso c
              JOIN platform.ts_signal s ON s.tenant_id = c.tenant_id AND s.tipo IN ('mudanca_de_conta', 'mudanca_de_conta_confirmada')
               AND c.evidencias @> jsonb_build_array(jsonb_build_object('tipo', 'ts_signal', 'ref', s.id::text))
              LEFT JOIN platform.payment_account_changes d ON d.tenant_id = s.tenant_id AND d.aplicado_at = s.ocorrido_em
              LEFT JOIN LATERAL (
                SELECT p.banco, p.titular, p.iban, p.aplicado_at FROM platform.payment_account_changes p
                 WHERE p.tenant_id = s.tenant_id AND p.aplicado_at < d.aplicado_at ORDER BY p.aplicado_at DESC LIMIT 1) a
                -- Com uma mudanca sem codigo pelo meio, a conta de antes ja nao era a do pedido anterior, e nao se sabe qual era.
                ON NOT EXISTS (SELECT 1 FROM platform.ts_signal x
                                WHERE x.tenant_id = s.tenant_id AND x.tipo = 'mudanca_de_conta' AND x.ocorrido_em > a.aplicado_at
                                  AND x.ocorrido_em < d.aplicado_at AND x.detalhe ->> 'fonte' IS DISTINCT FROM 'nif'
                                  AND NOT EXISTS (SELECT 1 FROM platform.payment_account_changes y
                                                   WHERE y.tenant_id = x.tenant_id AND y.aplicado_at = x.ocorrido_em))
          )
          SELECT jsonb_build_object(
                   'mudancas', (SELECT jsonb_agg(to_jsonb(m) - 'tenant_id' ORDER BY m.em DESC) FROM mudancas m),
                   'agora', (SELECT jsonb_build_object('banco', a.banco, 'fim', right(a.iban, 4),
                                                       'instrucoes', a.manual_instrucoes IS NOT NULL) FROM platform.payment_accounts a
                              WHERE a.tenant_id = (SELECT c.tenant_id FROM caso c) AND a.provider = 'manual' AND a.estado = 'ativo'
                                AND (a.iban IS NOT NULL OR a.manual_instrucoes IS NOT NULL) LIMIT 1),
                   'resposta', (SELECT jsonb_build_object('em', l.em, 'decisao', l.decisao, 'instancia', l.instancia)
                                  FROM platform.review_case k JOIN platform.review_decision_log l ON l.case_id = k.id AND l.tenant_id = k.tenant_id
                                 WHERE k.tenant_id = (SELECT c.tenant_id FROM caso c) AND k.tipo = 'trust'
                                   AND starts_with(k.motivo_codigo, 'sancao_suspensao:conta') ORDER BY l.em DESC LIMIT 1),
                   'a_suspender', (SELECT min(k.efeito_pendente_at) FROM platform.review_case k
                                    WHERE k.tenant_id = (SELECT c.tenant_id FROM caso c) AND k.tipo = 'trust' AND k.estado = 'decidido'
                                      AND starts_with(k.motivo_codigo, 'sancao_suspensao:')),
                   'nif', (SELECT right(t.nif, 4) FROM platform.tenants t WHERE t.id = (SELECT c.tenant_id FROM caso c)),
                   'pagas', (SELECT jsonb_build_object('n', count(*), 'minor', coalesce(sum(o.total_minor), 0))
                               FROM platform.orders_mirror o
                              WHERE o.tenant_id = (SELECT c.tenant_id FROM caso c) AND o.paga_at >= (SELECT min(m.em) FROM mudancas m)
                                AND EXISTS (SELECT 1 FROM platform.payment_charges p WHERE p.tenant_id = o.tenant_id
                                               AND p.order_id = o.id AND p.metodo = 'manual' AND p.estado = 'paga')),
                   'por_pagar', (SELECT jsonb_build_object('n', count(*), 'minor', coalesce(sum(p.amount_minor), 0))
                                   FROM platform.payment_charges p
                                  WHERE p.tenant_id = (SELECT c.tenant_id FROM caso c) AND p.metodo = 'manual' AND p.order_id IS NOT NULL
                                    AND p.estado IN ('iniciada', 'emitida', 'aguarda_cliente', 'pendente_confirmacao')))
        $func$
        """
    )
    op.execute(
        f"COMMENT ON FUNCTION {CASO} IS "
        "'O que mudou num caso da conta ou do NIF de uma loja (KAM-650): cada mudanca, com os quatro ultimos algarismos e sem nomes, "
        "e as transferencias desde a primeira. So a breakglass_ler a chama, no tenant do contexto.'"
    )
    op.execute(f"REVOKE ALL ON FUNCTION {CASO} FROM PUBLIC")
    _trocar(LER, LINHA, LINHA_NOVA)
    _trocar(MUDANCA, POR_CONFIRMAR, POR_CONFIRMAR_COM_FONTE)


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0129`: troca um trecho no corpo que a base tem, e falha se nao o encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION 'a {funcao} nao tem um, e um so, trecho para trocar';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )


def downgrade() -> None:
    # Os sinais ja gravados ficam com a `fonte`: a tabela so cresce, e a `0156` ja a aceita.
    _trocar(MUDANCA, POR_CONFIRMAR_COM_FONTE, POR_CONFIRMAR)
    _trocar(LER, LINHA_NOVA, LINHA)
    op.execute(f"DROP FUNCTION {CASO}")
