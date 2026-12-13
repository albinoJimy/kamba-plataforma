"""A marca de acerto nas provas do encerramento (KAM-339).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## Porque

O lote abre o pedido de encerramento do titular so se as duas provas do tenant
foram consumidas na janela (`provasConferidasNaBase`, KAM-332), e conferia-o
pelo `usado_at`. O `kamba_app` escreve essa coluna de qualquer tenant (tem o
`UPDATE` dela, e poe o `app.tenant_id` que quiser), e o OTP tambem a grava
quando expira ou esgota. A revisao de seguranca do KAM-332 mediu-o; o fundador
abriu este ticket a 2026-12-10.

## O que muda

* **A coluna `acertado_at`** na `platform.offboarding_prova`, sem valor por
  omissao. O `kamba_app` nao a insere nem a muda: as concessoes da `0101` sao
  por coluna, e esta nao entra nelas (`42501`).
* **A funcao `platform.offboarding_acertar(p_tenant, p_resumo, p_agora)`**, a
  unica que escreve a coluna. Consome a ligacao do e-mail (as condicoes do
  `SQL_CONSUMIR_LIGACAO` que substitui: por usar, dentro da validade contra o
  relogio de quem chama, com o resumo certo) **so** se o OTP do mesmo tenant ja
  estiver consumido, e marca as duas linhas no mesmo passo. A marca e o `now()`
  da base. **A funcao nao distingue o OTP acertado do esgotado ou expirado** (os
  tres gravam o `usado_at`): quem so a chama depois do acerto e o painel
  (`provasEmFalta`).
* **`EXECUTE` so para o `kamba_app`**, que e quem consome a ligacao.

A funcao e `SECURITY DEFINER` do `kamba_migrator`, o dono da tabela, que e
`NOBYPASSRLS` com `FORCE` (nota da `0070`): **corre sob a RLS do tenant do
contexto** de quem a chama, e nao ve nem marca outro tenant. Um `p_tenant`
diferente do contexto nao encontra linha e devolve `false`. O
`search_path` e sem `public`, pela razao da `0029`.

## O que isto nao fecha

O `kamba_app` continua a emitir as provas (insere e muda o `segredo_hmac`), e
por isso pode reemitir a ligacao com um resumo a sua escolha e chamar a funcao.
A marca prova que a ligacao se consumiu pela funcao, com o OTP consumido, e
que o `usado_at` escrito a mao ou gravado pelo esgotamento ja nao abre sozinho o
pedido; nao prova que o dono recebeu o codigo. A reemissao pela aplicacao poe o
`usado_at` a `NULL` e nao apaga a marca: o lote so a conta com a prova
consumida. Fecha-lo pede que quem emite as provas nao seja o
`kamba_app` (um papel proprio do painel), o que e decisao do fundador.

## Decisao

Do fundador, a 2026-12-13: «A, com o limite escrito». A revisao entra como
esta, na forma da `0084`; um papel proprio do painel (B) nao se abre agora.

## O `downgrade`

Larga a funcao e a coluna, por esta ordem (a funcao le a coluna). As marcas
perdem-se: um pedido por abrir volta a precisar das provas, e o lote da
revisao anterior confere o `usado_at`, que a funcao tambem gravou.

## Numero

`0102`, sobre a `0101` do KAM-248. Livre na `main` (`f0a24261`) e nos PR
abertos a 2026-12-13; renumera-se na integracao se outro a tomar.
"""

from __future__ import annotations

from alembic import op

revision = "0102"
down_revision = "0101"
branch_labels = None
depends_on = None
# A versao anterior continua a funcionar: a coluna e anulavel, a funcao e nova, e o
# painel antigo escreve o `usado_at` a mao, que continua concedido.
fase = "expand"

PROVAS = "platform.offboarding_prova"
FUNCAO = "platform.offboarding_acertar"


def upgrade() -> None:
    op.execute(f"ALTER TABLE {PROVAS} ADD COLUMN acertado_at timestamptz")
    op.execute(
        f"COMMENT ON COLUMN {PROVAS}.acertado_at IS "
        "'Quando o painel consumiu a ligacao com o OTP do tenant ja consumido (KAM-339). "
        "So a funcao offboarding_acertar a escreve; o lote confere-a.'"
    )
    op.execute(
        f"""
        CREATE FUNCTION {FUNCAO}(p_tenant uuid, p_resumo text, p_agora timestamptz)
          RETURNS boolean
          LANGUAGE plpgsql SECURITY DEFINER
          SET search_path = pg_catalog, platform AS $func$
        BEGIN
          UPDATE {PROVAS} e SET usado_at = p_agora, acertado_at = now()
           WHERE e.tenant_id = p_tenant AND e.prova = 'email' AND e.usado_at IS NULL
             AND e.expira_at > p_agora AND e.segredo_hmac = p_resumo
             AND EXISTS (SELECT 1 FROM {PROVAS} o
                          WHERE o.tenant_id = p_tenant AND o.prova = 'otp'
                            AND o.usado_at IS NOT NULL);
          IF NOT FOUND THEN
            RETURN false;
          END IF;
          UPDATE {PROVAS} SET acertado_at = now()
           WHERE tenant_id = p_tenant AND prova = 'otp' AND usado_at IS NOT NULL;
          RETURN true;
        END
        $func$
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCAO}(uuid, text, timestamptz) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCAO}(uuid, text, timestamptz) TO kamba_app")


def downgrade() -> None:
    op.execute(f"DROP FUNCTION {FUNCAO}(uuid, text, timestamptz)")
    op.execute(f"ALTER TABLE {PROVAS} DROP COLUMN acertado_at")
