"""Soltar um numero errado em qualquer passo antes de a loja abrir (KAM-540).

A pagina ja deixa ligar outra vez em `aguarda_catalogo` e `aguarda_teste` (KAM-543), e a `revisao_caso_responder` da
`0181` continuava a recusar ai o `soltar`: a loja ficava presa sem comando nenhum que a tirasse. Muda so o corpo dela:

* `soltar` vale nas tres fases antes de abrir e em `activo`, e o aviso `ligar_numero` escreve-se nas tres;
* em `aguarda_teste`, **o teste feito com o numero solto deixa de contar**. Um teste `ok` nao se repete (KAM-442) e nao
  sabe com que numero passou: sem isto a loja abria com um numero que ninguem experimentou. Entra uma tentativa
  `falhou`, com o `levou_a_fila` para nao contar nas tres falhas seguidas, e o gate `e2e` volta a vermelho.

Sem nomes, permissoes nem politicas novas. O `downgrade` repoe as linhas da `0181`; os testes invalidados ficam.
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
AVISO_NOVO = """AND c.fase IN ('aguarda_es', 'aguarda_catalogo', 'aguarda_teste');
            -- O teste feito com o numero solto nao vale para o seguinte, e um `ok` nao se repetia.
            INSERT INTO platform.onboarding_smoke
                   (onboarding_id, tenant_id, iniciada_em, expira_em, resultado, causa, fechada_em, levou_a_fila)
            SELECT u.onboarding_id, u.tenant_id, u.em, u.em + interval '1 minute', 'falhou', 'sem_inbound', u.em, true
              FROM (SELECT s.onboarding_id, s.tenant_id, s.resultado,
                           greatest(clock_timestamp(), s.iniciada_em + interval '1 millisecond') AS em
                      FROM platform.onboarding_smoke s JOIN platform.onboarding_case c ON c.id = s.onboarding_id
                     WHERE s.onboarding_id = v_caso.onboarding_id AND s.tenant_id = v_caso.tenant_id AND c.fase = 'aguarda_teste'
                     ORDER BY s.iniciada_em DESC, s.id DESC LIMIT 1) u
             WHERE u.resultado <> 'falhou';
            UPDATE platform.onboarding_gate SET ok = false, evidencia_ref = 'smoke:numero_solto'
             WHERE onboarding_id = v_caso.onboarding_id AND tenant_id = v_caso.tenant_id AND gate = 'e2e' AND ok
               AND EXISTS (SELECT 1 FROM platform.onboarding_case c WHERE c.id = v_caso.onboarding_id AND c.fase = 'aguarda_teste');"""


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
