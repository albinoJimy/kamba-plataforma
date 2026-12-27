"""Soltar um numero errado em qualquer passo antes de a loja abrir (KAM-540).

A pagina ja deixa ligar outra vez em `aguarda_catalogo` e `aguarda_teste` (KAM-543), e a `revisao_caso_responder` da
`0181` continuava a recusar ai o `soltar`: a loja ficava presa sem comando nenhum que a tirasse. Muda so o corpo dela:
`soltar` vale nas tres fases antes de abrir e em `activo`, e o aviso `ligar_numero` escreve-se nas tres.

O teste feito com o numero solto nao se mexe aqui: quem o le (`activacao/sql.ts`) so conta os posteriores a ligacao do
numero de agora, tenha ele mudado por esta funcao ou pela mao do dono.

Sem nomes, permissoes nem politicas novas. O `downgrade` repoe as linhas da `0181`.
"""

from __future__ import annotations

from alembic import op

revision = "0195"
down_revision = "0184"
branch_labels = None
depends_on = None
# So alarga: a versao anterior da consola continua a ler as mesmas respostas.
fase = "expand"

RESPONDER = "platform.revisao_caso_responder(uuid, text, text, text, text)"

RECUSA = """c.fase IN ('aguarda_es', 'activo')) THEN
            -- Fora destas duas fases a pagina nao deixa ligar um numero: soltava-se um dono que ficava na mesma."""
RECUSA_NOVA = """c.fase IN ('aguarda_es', 'aguarda_catalogo', 'aguarda_teste', 'activo')) THEN
            -- Fora destas fases a pagina nao deixa ligar um numero: soltava-se um dono que ficava na mesma."""

AVISO = "AND c.fase = 'aguarda_es';"
AVISO_NOVO = """AND c.fase IN ('aguarda_es', 'aguarda_catalogo', 'aguarda_teste');"""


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


def upgrade() -> None:
    _trocar(RESPONDER, RECUSA, RECUSA_NOVA)
    _trocar(RESPONDER, AVISO, AVISO_NOVO)


def downgrade() -> None:
    _trocar(RESPONDER, AVISO_NOVO, AVISO)
    _trocar(RESPONDER, RECUSA_NOVA, RECUSA)
