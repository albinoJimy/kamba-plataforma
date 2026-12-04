"""A porta das lojas a reconciliar devolve tambem a conta suspensa (KAM-298).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## Porque

A `pay_lojas_a_reconciliar` da `0097` (decisao 2A do KAM-288) devolvia as lojas
com conta `pme` do facilitador em `ativo` ou `teste_sandbox_ok`. A expiracao do
KAM-289 percorre as lojas que ela devolve e, dentro de cada uma, reconcilia
todas as contas, a `suspenso` incluida (decisao 4A). Uma loja cuja **unica**
conta esta `suspenso` nao saia da porta, e as cobrancas `emitida` dela ficavam
`emitida` para sempre: a encomenda nao expirava, a reserva nao se libertava e o
`payment.expired` nao saia.

O fundador decidiu a 2026-12-04 (opcao a do bloco do KAM-298) **alargar a
porta**: os estados continuam fixos na funcao, e passam a ser os tres que se
reconciliam, `ativo`, `teste_sandbox_ok` e `suspenso`. A loja so com conta
suspensa passa a entrar na volta da expiracao; a cobranca vencida dela expira
quando a volta da conta e limpa, o que pede que o facilitador ainda responda pela
chave da conta suspensa (sem resposta adia, 4A). **O `revogado` fica de
fora**: nenhum escritor leva hoje uma conta a `revogado`, o estado e terminal, e
a cobranca viva de uma conta encerrada e da divida 152 e do `cancelCharge` do
KAM-297.

## O que muda, e o que fica

So a lista do `IN`. A assinatura, o `SECURITY DEFINER`, o `search_path`, a
variavel da politica `pay_lojas_busca` e o resto do corpo ficam iguais. O
`CREATE OR REPLACE` guarda a ACL, pelo que o `EXECUTE` continua so do
`kamba_pay_encomendas`, o `PUBLIC` continua sem ele, e a entrada da lista
fechada do KAM-286 (`EXECUTE_POR_FUNCAO`) nao muda.

A volta de reconciliacao de 5 min usa a mesma porta e nao muda de
comportamento: quem decide se uma conta se reconcilia la e o `Reconciliador`,
com o estado que a base diz (`podeCobrar`), e uma conta `suspenso` continua a
ser saltada.

## O `downgrade`

Repoe o corpo da `0097` exacto. A ACL fica, pela mesma razao. **Por extenso e
nao num modelo**: o gate 3b le a revisao sem a correr.

## Numero

`0098`, sobre a `0097` do KAM-288.
"""

from __future__ import annotations

from alembic import op

revision = "0098"
down_revision = "0097"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION platform.pay_lojas_a_reconciliar(p_provider text)
          RETURNS SETOF uuid
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        BEGIN
          PERFORM set_config('app.pay_lojas_busca', 'on', true);
          RETURN QUERY
            SELECT DISTINCT a.tenant_id FROM platform.payment_accounts a
             WHERE a.provider = p_provider AND a.estado IN ('ativo', 'teste_sandbox_ok', 'suspenso')
               AND a.beneficiary_kind = 'pme' AND a.tenant_id IS NOT NULL
             ORDER BY a.tenant_id;
          PERFORM set_config('app.pay_lojas_busca', 'off', true);
          RETURN;
        END
        $func$
        """
    )


def downgrade() -> None:
    # O corpo da `0097`, exacto.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION platform.pay_lojas_a_reconciliar(p_provider text)
          RETURNS SETOF uuid
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        BEGIN
          PERFORM set_config('app.pay_lojas_busca', 'on', true);
          RETURN QUERY
            SELECT DISTINCT a.tenant_id FROM platform.payment_accounts a
             WHERE a.provider = p_provider AND a.estado IN ('ativo', 'teste_sandbox_ok')
               AND a.beneficiary_kind = 'pme' AND a.tenant_id IS NOT NULL
             ORDER BY a.tenant_id;
          PERFORM set_config('app.pay_lojas_busca', 'off', true);
          RETURN;
        END
        $func$
        """
    )
