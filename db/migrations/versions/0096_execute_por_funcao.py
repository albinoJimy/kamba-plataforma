"""Lista fechada de EXECUTE por funcao da base (KAM-286).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## A regra

**Cada funcao da plataforma tem uma lista fechada de quem a executa.** Nenhuma
fica com a omissao do PostgreSQL, que da o `EXECUTE` a `PUBLIC` — logo a todos os
papeis da instancia, presentes e futuros. Quem a chama tem-no por `GRANT` com
nome; mais ninguem, alem do dono.

A lista vive em `db/tests/test_privilegios.py` (`EXECUTE_POR_FUNCAO`), e o
`TestExecutePorFuncao` le o catalogo e compara-o com ela: uma funcao a mais, a
menos ou com outro papel avermelha o gate 8.

A lista, para as funcoes que esta revisao trata:

* as de **escrita e leitura**, `SECURITY INVOKER`, ficam com os papeis que tem
  os privilegios de tabela por baixo e que as chamam: `evt_emitir`, `ten_consumir`,
  `ten_tecto` e `ten_periodo` com o `kamba_app` e o `kamba_batch`;
  `evt_limpar_consumidos` e `evt_limpar_dlq` com o `kamba_batch`;
* a `order_numero_publico`, que e a omissao de `orders.numero_publico`, fica
  com os dois papeis que inserem encomendas, o `kamba_app` e o `kamba_batch`;
* a `contrato_evidencia`, que entra no `CHECK` e no *trigger* do aceite
  contratual, fica com o unico papel que escreve aceites, o `kamba_app`;
* as funcoes de *trigger* ficam so com o dono: o PostgreSQL nao verifica o
  `EXECUTE` quando um *trigger* dispara, e uma funcao de *trigger* nao se chama
  directamente.

**Por extenso e nao num `for`**: o gate 3b le a revisao sem a correr.

Uma revisao que crie uma funcao faz o mesmo na propria revisao e acrescenta a
entrada a lista — ver `db/migrations/README.md`.

## O `downgrade`

Repoe os privilegios da `0095`, instrucao a instrucao, na ordem inversa: uma base
descida tem, papel a papel, o `EXECUTE` de uma base subida de raiz ate a `0095`
(mede-o o `test_a_descida_da_0096_repoe_a_0095_e_a_subida_volta_a_fechar`). A
descida so se usa em base de ensaio e a par do codigo.

## Numero

`0096`, sobre a `0095` do KAM-284.
"""

from __future__ import annotations

from alembic import op

revision = "0096"
down_revision = "0095"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Escrita e leitura: so os papeis com `GRANT` proprio.
    op.execute(
        "REVOKE ALL ON FUNCTION platform.evt_emitir(text, smallint, uuid, text, text, "
        "jsonb, text, text[], uuid, uuid, text, text, timestamptz) FROM PUBLIC"
    )
    op.execute("REVOKE ALL ON FUNCTION platform.evt_limpar_consumidos(integer) FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION platform.evt_limpar_dlq(integer) FROM PUBLIC")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.ten_consumir(uuid, text, bigint, text, bigint, "
        "timestamptz) FROM PUBLIC"
    )
    op.execute("REVOKE ALL ON FUNCTION platform.ten_tecto(uuid, text) FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION platform.ten_periodo(timestamptz) FROM PUBLIC")

    # A omissao do numero publico: os dois papeis que inserem encomendas.
    op.execute("REVOKE ALL ON FUNCTION platform.order_numero_publico() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.order_numero_publico() TO kamba_batch")

    # O resumo do aceite: o unico papel que escreve aceites.
    op.execute(
        "REVOKE ALL ON FUNCTION platform.contrato_evidencia(bytea, uuid, timestamptz, uuid) "
        "FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.contrato_evidencia(bytea, uuid, timestamptz, "
        "uuid) TO kamba_app"
    )

    # Funcoes de *trigger*: so o dono.
    op.execute("REVOKE ALL ON FUNCTION platform.onboarding_case_fase_at() FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION platform.order_entrega_exige_papel() FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION platform.order_entrega_presa() FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION platform.order_estado_exige_log() FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION platform.order_nasce_criada() FROM PUBLIC")
    op.execute("REVOKE ALL ON FUNCTION platform.order_transicao_valida() FROM PUBLIC")
    op.execute(
        "REVOKE ALL ON FUNCTION platform.stock_reserva_transicao_valida() FROM PUBLIC"
    )
    op.execute("REVOKE ALL ON FUNCTION platform.ten_usage_so_sobe() FROM PUBLIC")


def downgrade() -> None:
    op.execute("GRANT EXECUTE ON FUNCTION platform.ten_usage_so_sobe() TO PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.stock_reserva_transicao_valida() TO PUBLIC"
    )
    op.execute("GRANT EXECUTE ON FUNCTION platform.order_transicao_valida() TO PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.order_nasce_criada() TO PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.order_estado_exige_log() TO PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.order_entrega_presa() TO PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.order_entrega_exige_papel() TO PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.onboarding_case_fase_at() TO PUBLIC")

    op.execute(
        "REVOKE EXECUTE ON FUNCTION platform.contrato_evidencia(bytea, uuid, timestamptz, "
        "uuid) FROM kamba_app"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.contrato_evidencia(bytea, uuid, timestamptz, "
        "uuid) TO PUBLIC"
    )

    op.execute(
        "REVOKE EXECUTE ON FUNCTION platform.order_numero_publico() FROM kamba_batch"
    )
    op.execute("GRANT EXECUTE ON FUNCTION platform.order_numero_publico() TO PUBLIC")

    op.execute("GRANT EXECUTE ON FUNCTION platform.ten_periodo(timestamptz) TO PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.ten_tecto(uuid, text) TO PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.ten_consumir(uuid, text, bigint, text, bigint, "
        "timestamptz) TO PUBLIC"
    )
    op.execute("GRANT EXECUTE ON FUNCTION platform.evt_limpar_dlq(integer) TO PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION platform.evt_limpar_consumidos(integer) TO PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION platform.evt_emitir(text, smallint, uuid, text, text, "
        "jsonb, text, text[], uuid, uuid, text, text, timestamptz) TO PUBLIC"
    )
