"""As provas do encerramento: o OTP e a ligacao ao e-mail do titular (KAM-248).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## Porque

O criterio 1 do KAM-098 pede a dupla confirmacao do pedido de encerramento: o
OTP ao telefone provado e a ligacao ao e-mail registado. A `ProvasDoTitular`
existia sem adaptador (o credor era o KAM-233, e depois o KAM-248): nao havia
onde guardar o desafio entre o envio e a resposta. Esta revisao da-lhe uma
tabela, do tenant que pede o encerramento.

## O que muda

Uma tabela, `platform.offboarding_prova`, **um desafio vivo por prova e por
tenant** (a chave e `(tenant_id, prova)`): emitir de novo substitui.

| Coluna | O que guarda |
|---|---|
| `prova` | `otp` ou `email` |
| `segredo_hmac` | para o OTP, o HMAC do codigo preso ao tenant (o `hmacDoCodigo` de `packages/core-ts/src/inscricao/otp.ts`); para o e-mail, o `sha256` do *token* de 32 octetos. **Nunca** o codigo nem o *token* |
| `expira_at`, `tentativas`, `usado_at` | o prazo, as tentativas falhadas e o uso unico |

O uso unico e o do desafio do OTP da `0084`: no acerto e no esgotamento marca-se
o `usado_at`, e o `kamba_app` **nao apaga** (dicionario §2: «estado, nunca
`DELETE`»). RLS do tenant (`tenant_iso`, `FORCE`). O `kamba_app` le, insere e
muda por coluna.

**Quem apaga e a purga do encerramento**, como `kamba_batch`: `DELETE` e a
leitura so do `tenant_id`, a forma das operacionais da `0086`. E a licao do
KAM-233: uma tabela nova sem caminho de eliminacao e um defeito.

## As tres que nao tinham caminho (decisao do fundador de 2026-12-09, P4 = A)

«A purga apaga.» O desafio do OTP e as revogacoes do painel (`0084`) e o estado
do guia (`0090`) nao tinham caminho de eliminacao para ninguem, e o certificado
declarava-os retidos. O `kamba_batch` ganha o `DELETE` nas tres, e o `SELECT
(tenant_id)` do predicado da purga nas duas onde nao lia nada (o desafio e as
revogacoes); no guia ja le a tabela inteira (`0090`), e nao ganha mais leitura.
O desafio e o guia apontam ao caso, que fica `sem_caminho` pelas outras tres FK:
apaga-los nao liberta o caso, e esta certo.

## O `downgrade`

Revoga **exactamente** o que esta revisao concedeu nas tres (o precedente da
`0086`: um `REVOKE` largo tirava uma concessao alheia — o `SELECT` do lote no
guia e da `0090`, e fica). Depois desliga a RLS e larga a tabela nova, sem
`CASCADE`. As provas pendentes perdem-se: um pedido de encerramento por
confirmar volta a pedir o codigo.

## Numero

`0101`, sobre a `0100` do KAM-318. Livre na `main` e nos PR abertos a
2026-12-09; renumera-se na integracao se outro a tomar.
"""

from __future__ import annotations

from alembic import op

import rls

revision = "0101"
down_revision = "0100"
branch_labels = None
depends_on = None

PROVAS = "platform.offboarding_prova"
OTP = "platform.onboarding_otp"
REVOGACOES = "platform.painel_revogacao"
GUIA = "platform.onboarding_guia"

#: A forma de um HMAC ou de um `sha256` em hexadecimal.
FORMA_DO_HMAC = "'^[0-9a-f]{64}$'"

#: O que o `kamba_app` insere num desafio.
INSERT_DA_PROVA = ("tenant_id", "prova", "segredo_hmac", "expira_at", "tentativas")
#: O que muda num desafio: emitir de novo substitui, a resposta errada soma uma
#: tentativa, e o acerto ou o esgotamento marcam o `usado_at`.
UPDATE_DA_PROVA = ("segredo_hmac", "expira_at", "tentativas", "usado_at")


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE {PROVAS} (
          tenant_id     uuid NOT NULL,
          prova         text NOT NULL
                        CONSTRAINT offboarding_prova_prova_ck
                        CHECK (prova IN ('otp', 'email')),
          segredo_hmac  text NOT NULL
                        CONSTRAINT offboarding_prova_segredo_hmac_ck
                        CHECK (segredo_hmac ~ {FORMA_DO_HMAC}),
          expira_at     timestamptz NOT NULL,
          tentativas    integer NOT NULL DEFAULT 0
                        CONSTRAINT offboarding_prova_tentativas_ck
                        CHECK (tentativas >= 0),
          usado_at      timestamptz,
          criado_at     timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT offboarding_prova_pkey PRIMARY KEY (tenant_id, prova),
          CONSTRAINT offboarding_prova_tenant_fk FOREIGN KEY (tenant_id)
            REFERENCES platform.tenants (id)
        )
        """
    )
    op.execute(
        f"COMMENT ON TABLE {PROVAS} IS "
        "'Os desafios das duas provas do titular no pedido de encerramento (KAM-248): o OTP e "
        "a ligacao ao e-mail, um por prova e por tenant, so o HMAC. Sai pela purga.'"
    )
    rls.enable_tenant_rls("offboarding_prova")
    op.execute(f"REVOKE ALL ON {PROVAS} FROM PUBLIC")
    op.execute(
        f"GRANT SELECT, INSERT ({', '.join(INSERT_DA_PROVA)}), "
        f"UPDATE ({', '.join(UPDATE_DA_PROVA)}) ON {PROVAS} TO kamba_app"
    )
    # A purga do encerramento apaga-a por tenant, e so le o `tenant_id`.
    op.execute(f"GRANT SELECT (tenant_id), DELETE ON {PROVAS} TO kamba_batch")
    # KAM-248 (decisao do fundador de 2026-12-09, P4 = A): a purga apaga as tres.
    op.execute(f"GRANT SELECT (tenant_id), DELETE ON {OTP} TO kamba_batch")
    op.execute(f"GRANT SELECT (tenant_id), DELETE ON {REVOGACOES} TO kamba_batch")
    op.execute(f"GRANT DELETE ON {GUIA} TO kamba_batch")


def downgrade() -> None:
    op.execute(f"REVOKE DELETE ON {GUIA} FROM kamba_batch")
    op.execute(f"REVOKE DELETE ON {REVOGACOES} FROM kamba_batch")
    op.execute(f"REVOKE SELECT (tenant_id) ON {REVOGACOES} FROM kamba_batch")
    op.execute(f"REVOKE DELETE ON {OTP} FROM kamba_batch")
    op.execute(f"REVOKE SELECT (tenant_id) ON {OTP} FROM kamba_batch")
    rls.disable_tenant_rls("offboarding_prova")
    op.execute(f"DROP TABLE {PROVAS}")
