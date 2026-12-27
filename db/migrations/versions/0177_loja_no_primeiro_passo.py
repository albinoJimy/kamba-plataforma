"""A consola ve a loja que parou antes de existir (KAM-537).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

A `breakglass_ler` (`0142`) percorre as linhas de `tenants`. Uma loja que falha tres vezes no primeiro passo,
`tenant_e_caso`, ainda nao tem essa linha: dava alerta e abria caso, e ninguem conseguia ver qual era. A decisao
(`0171`) ja a aceitava, porque parte do caso; faltava quem a encontrasse.

## O que muda

So na leitura `por-nascer`, a funcao percorre tambem os registos aprovados sem linha em `tenants`. Le-os pela politica
`registo_busca` da `0084`, que ja existe: nao ha politica nem permissao nova. De cada um so sai o que a
`v_lojas_por_nascer` mostra, e ela so mostra os que pararam. O `p_o_que` e a `fase` repetem no ramo novo o que a variavel
e a vista ja garantem: sao a segunda barreira, e nao se tiram por parecerem a mais.

## O `downgrade`

Repoe o corpo da `0171`.
"""

from __future__ import annotations

from alembic import op

revision = "0177"
down_revision = "0171"
branch_labels = None
depends_on = None
# So acrescenta linhas a uma leitura: a assinatura e a forma do que devolve ficam iguais.
fase = "expand"

LER = "platform.breakglass_ler(text, text)"
LIGA = "PERFORM set_config('app.leitura_breakglass', 'on', true);"
LIGA_MAIS = """
          PERFORM set_config('app.registo_busca', CASE p_o_que WHEN 'por-nascer' THEN 'on' ELSE 'off' END, true);"""
DESLIGA = "PERFORM set_config('app.leitura_breakglass', 'off', true);"
DESLIGA_MAIS = """
          PERFORM set_config('app.registo_busca', 'off', true);"""
ORDEM = "ORDER BY t.nome, t.id"
ORDEM_NOVA = """UNION ALL
            SELECT c.tenant_id, c.nome_negocio, NULL FROM platform.onboarding_case c
             WHERE p_o_que = 'por-nascer' AND c.fase IN ('aprovado', 'provisionando')
               AND NOT EXISTS (SELECT 1 FROM platform.tenants x WHERE x.id = c.tenant_id)
             ORDER BY 2, 1"""


def upgrade() -> None:
    _trocar(LER, LIGA, LIGA + LIGA_MAIS)
    _trocar(LER, DESLIGA, DESLIGA + DESLIGA_MAIS)
    _trocar(LER, ORDEM, ORDEM_NOVA)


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


def downgrade() -> None:
    _trocar(LER, ORDEM_NOVA, ORDEM)
    _trocar(LER, DESLIGA + DESLIGA_MAIS, DESLIGA)
    _trocar(LER, LIGA + LIGA_MAIS, LIGA)
