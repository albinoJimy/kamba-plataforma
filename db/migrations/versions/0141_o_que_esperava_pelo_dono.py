"""O que esperava pelo dono anterior passa para o dono novo (KAM-497).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a mensagem que o
`alembic history` imprime.

## O que faltava

A troca do dono muda o papel do contacto, e so a volta seguinte do lote tirava o anterior da
`payment_confirmers`: ate la a base aceitava a confirmacao dele. E a primeira de duas aprovacoes que ele
tivesse dado continuava a contar: a segunda pessoa fechava o pagamento com ela, que num roubo e a do
ladrao, e a do dono novo era recusada por ja haver uma.

## O que muda

* **`definir_dono`**: tira o anterior de quem confirma, na transaccao da troca. O novo entra pelo lote
  passadas as 24 horas de sempre (`0127`).
* **`primeira_anulada`**: a primeira aprovacao deixa de contar se o papel de quem a deu mudou depois dela.
  Vale nos dois sentidos: quem volta a ser dono da outra.

**A tranca.** A troca pede a exclusiva da `0139`, antes da do tenant para nao se cruzar com quem confirma: uma
confirmacao do anterior entra inteira antes, ou ja o encontra de fora. A hora da troca e a do relogio, depois
de a ter; com a do inicio da transaccao, a que entrou entretanto parecia posterior e contava.

Os pagamentos que ja estavam a espera nao se tocam: e o AGR que passa a le-los pelo dono vigente.

## O `downgrade`

Repoe os dois corpos. O anterior que saiu da `payment_confirmers` fica de fora, que e o que o lote da
`0127` tambem fazia.
"""

from __future__ import annotations

from alembic import op

revision = "0141"
down_revision = "0139"
branch_labels = None
depends_on = None

DEFINIR = "platform.definir_dono(uuid, text, boolean)"
ANULADA = "platform.primeira_anulada(uuid, timestamptz)"

ANTES_DO_TENANT = "PERFORM 1 FROM platform.tenants t WHERE t.id = v_tenant FOR UPDATE;"
A_TRANCA = """PERFORM pg_advisory_xact_lock(hashtextextended('confirmacoes' || ':' || v_tenant::text, 0));
          """
O_ANTERIOR = "UPDATE platform.contacts SET papel = 'cliente', papel_mudou_at = now()"
DE_FORA = "UPDATE platform.contacts SET papel = 'cliente', papel_mudou_at = clock_timestamp()"
DEIXA_DE_CONFIRMAR = """UPDATE platform.payment_confirmers SET papel = 'funcionario', pode_segunda_aprovacao = false, ativo = false
             WHERE tenant_id = v_tenant AND contact_id = v_anterior;
            """

QUEM_PAROU = "WHERE s.contact_id = p_contact_id AND s.criado_at >= p_dada_at)"
OU_MUDOU_DE_PAPEL = """
              OR EXISTS (SELECT 1 FROM platform.contacts k
                          WHERE k.contact_id = p_contact_id AND k.papel_mudou_at >= p_dada_at)"""


def upgrade() -> None:
    _trocar(DEFINIR, ANTES_DO_TENANT, f"{A_TRANCA}{ANTES_DO_TENANT}")
    _trocar(DEFINIR, O_ANTERIOR, f"{DEIXA_DE_CONFIRMAR}{DE_FORA}")
    _trocar(ANULADA, QUEM_PAROU, f"{QUEM_PAROU}{OU_MUDOU_DE_PAPEL}")


def downgrade() -> None:
    _trocar(ANULADA, f"{QUEM_PAROU}{OU_MUDOU_DE_PAPEL}", QUEM_PAROU)
    _trocar(DEFINIR, f"{DEIXA_DE_CONFIRMAR}{DE_FORA}", O_ANTERIOR)
    _trocar(DEFINIR, f"{A_TRANCA}{ANTES_DO_TENANT}", ANTES_DO_TENANT)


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
