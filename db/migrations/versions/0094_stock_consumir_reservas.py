"""O consumo das reservas desce o stock (KAM-279, 6B do KAM-277).

Revisao **provisoria**: renumera-se na integracao para o maior da `main` + 1.

Decisao do fundador de 2026-12-01 (6B do KAM-277), com a lista de privilegios e a
descida aceites pela coordenacao a 2026-12-02: **uma funcao da base que so subtrai**
a quantidade e os reservados, na mesma transaccao que consome as reservas, com
`EXECUTE` para a aplicacao e sem escrita livre da coluna.

    platform.stock_consumir_reservas(p_order_id uuid)

Numa chamada, e por esta ordem:

1. le o tenant do contexto (`app.tenant_id`); sem ele levanta, e nao recebe tenant
   por argumento;
2. passa a `consumida` as reservas `ativa` da encomenda — o `SQL_CONSUMIR` que a
   aplicacao corria, e que sai dela;
3. por cada uma, desce a `stock_quantidade` e a `stock_reservada` da oferta **do
   mesmo numero**, com `stock_reservada >= qty` no predicado; zero linhas levanta, e
   a transaccao do consumidor reverte (o contador e as reservas ja divergiam);
4. devolve as reservas consumidas.

**So subtrai**: nao recebe quantidade e so toca nos SKU das reservas que ela propria
acabou de consumir. **Idempotente**: a segunda chamada casa zero reservas `ativa`,
desce zero e devolve vazio (o *trigger* `stock_reserva_transicao` da `0033` ja
recusa `consumida -> *`). O disponivel (`quantidade - reservada`) nao mexe; com a
quantidade nula (`indicativo`) fica nula, e so os reservados descem.

## Porque `SECURITY DEFINER`, e porque isso nao alarga o isolamento

O `kamba_app` tem `UPDATE (stock_reservada)` na `offer_terms` desde a `0033` e
**nao** tem `UPDATE (stock_quantidade)`, e continua sem ele (o `INSERT` de tabela da
`0028` deixa-o declarar a quantidade de uma oferta **nova**; nenhum codigo o faz, e
fecha-lo e outra mudanca de privilegios, devolvida a coordenacao): com `SECURITY INVOKER`
a funcao precisava dele, e com ele qualquer codigo da aplicacao subia ou descia o
stock (a 6C, recusada). O `DEFINER` da o privilegio da coluna ao dono so dentro
deste corpo. **Nao da isolamento**: o dono e `NOBYPASSRLS` e o `FORCE` aplica-se a
ele (nota da `0029`), pelo que a funcao so ve e so escreve linhas do tenant do
contexto; sem contexto levanta, e com o de outro tenant nao encontra a reserva.
Nenhuma politica nova.

## A descida

Revoga e apaga a funcao. **O que ja desceu nao se repoe**: as quantidades descidas
por encomendas pagas ficam descidas, porque o stock saiu de facto. O codigo do COM
que a chama nao corre sobre uma base na `0093` (`42883`); a descida so se usa a par
do codigo.
"""

from __future__ import annotations

from alembic import op

revision = "0094"
down_revision = "0093"
branch_labels = None
depends_on = None

#: A funcao, com a assinatura completa, para o `GRANT` e o `REVOKE`.
FUNCAO = "platform.stock_consumir_reservas(uuid)"

#: O papel da aplicacao, o unico com `EXECUTE`.
PAPEL_DA_APP = "kamba_app"


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION platform.stock_consumir_reservas(p_order_id uuid)
          RETURNS SETOF platform.stock_reservations
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        DECLARE
          v_tenant uuid;
          v_reserva platform.stock_reservations;
        BEGIN
          v_tenant := nullif(current_setting('app.tenant_id', true), '')::uuid;
          IF v_tenant IS NULL THEN
            RAISE EXCEPTION
              'stock_consumir_reservas: sem app.tenant_id; a funcao so consome '
              'reservas do tenant do contexto (KAM-279)'
              USING ERRCODE = 'insufficient_privilege';
          END IF;
          IF p_order_id IS NULL THEN
            RAISE EXCEPTION 'stock_consumir_reservas: encomenda nula'
              USING ERRCODE = 'null_value_not_allowed';
          END IF;
          -- As ofertas trancam-se primeiro, por SKU: o `createOrder` reserva pela
          -- mesma ordem, e duas transaccoes que trancam pela mesma ordem nao
          -- fazem *deadlock*. A ordem do `UPDATE ... RETURNING` nao e definida.
          PERFORM 1 FROM platform.offer_terms o
           WHERE o.tenant_id = v_tenant
             AND o.sku IN (SELECT r.sku FROM platform.stock_reservations r
                            WHERE r.tenant_id = v_tenant AND r.order_id = p_order_id
                              AND r.estado = 'ativa')
           ORDER BY o.sku
             FOR UPDATE;
          FOR v_reserva IN
            UPDATE platform.stock_reservations
               SET estado = 'consumida',
                   consumida_at = now(),
                   version = version + 1,
                   atualizado_at = now()
             WHERE tenant_id = v_tenant AND order_id = p_order_id AND estado = 'ativa'
            RETURNING *
          LOOP
            UPDATE platform.offer_terms
               SET stock_quantidade = stock_quantidade - v_reserva.qty,
                   stock_reservada = stock_reservada - v_reserva.qty,
                   atualizado_at = clock_timestamp()
             WHERE tenant_id = v_tenant AND sku = v_reserva.sku
               AND stock_reservada >= v_reserva.qty;
            IF NOT FOUND THEN
              RAISE EXCEPTION
                'stock_consumir_reservas: a oferta % tem menos reservados do que a '
                'reserva % consome; o contador e as reservas divergem (KAM-279)',
                v_reserva.sku, v_reserva.id
                USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEXT v_reserva;
          END LOOP;
          RETURN;
        END
        $func$
        """
    )
    op.execute(
        f"""
        COMMENT ON FUNCTION {FUNCAO} IS
        'Consome as reservas ativa da encomenda e desce stock_quantidade e
         stock_reservada do mesmo numero, so no tenant do contexto. So subtrai e e
         idempotente. SECURITY DEFINER porque o kamba_app nao tem UPDATE na
         stock_quantidade; o FORCE prende o dono ao tenant do contexto (KAM-279,
         6B do KAM-277).'
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCAO} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCAO} TO {PAPEL_DA_APP}")


def downgrade() -> None:
    # O que ja desceu nao se repoe: ver a nota do modulo.
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCAO} FROM {PAPEL_DA_APP}")
    op.execute(f"DROP FUNCTION {FUNCAO}")
