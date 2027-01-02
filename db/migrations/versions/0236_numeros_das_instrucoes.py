"""A consola diz em que acabam os numeros das instrucoes escritas a mao (KAM-688).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que faltava

Uma loja pode dizer aos clientes para onde pagar num texto livre, e a consola so dizia que esse texto existia. Quem decidia se a
conta mudada era a do dono nao tinha o que comparar com o que ele diz ao telefone.

## O que muda

`caso_da_conta` passa a trazer, na chave `fins` da conta de agora, os quatro ultimos algarismos de cada numero que esteja nesse
texto. Procuram-se primeiro os IBAN (`AO` e 23 algarismos), depois os telefones de Angola, e no que sobra qualquer numero com oito
algarismos ou mais. Por esta ordem porque um IBAN e um telefone separados so por um espaco liam-se como um numero so, e o primeiro
desaparecia. Dois numeros de conta separados so por um espaco ainda se juntam: a consola manda pedir todos ao dono.

**O texto nao sai**, pela regra da `0223`: pode trazer o nome e o telefone do dono.
"""

from __future__ import annotations

from alembic import op

revision = "0236"
down_revision = "0235"
branch_labels = None
depends_on = None
# So acrescenta uma chave a um JSON: a consola e a pagina anteriores nao a leem.
fase = "expand"

CASO = "platform.caso_da_conta(uuid)"
ANTES = "'instrucoes', a.manual_instrucoes IS NOT NULL)"
# Por extenso, e nao por pedacos: o gate 3b le o SQL sem correr a revisao. Entre algarismos cabem ate tres sinais, tambem o espaco que
# nao parte; nunca uma letra, uma linha nova, uma virgula ou ponto e virgula. O que ja se leu da lugar a um x, para os vizinhos nao se
# juntarem.
DEPOIS = """'instrucoes', a.manual_instrucoes IS NOT NULL,
  'fins', (WITH um AS (SELECT regexp_replace(a.manual_instrucoes, '(AO(?:[^0-9A-Za-z\\n,;]{0,3}[0-9]){23})', ' x ', 'gi') AS resto),
                dois AS (SELECT regexp_replace(um.resto, '(?<![0-9])((?:(?:[0]{2})?244[^0-9A-Za-z\\n,;]{0,3})?9(?:[^0-9A-Za-z\\n,;]{0,3}[0-9]){8})(?![0-9])', ' x ', 'g') AS resto FROM um)
           SELECT coalesce(jsonb_agg(right(regexp_replace(n.achado[1], '[^0-9]', '', 'g'), 4) ORDER BY n.passo, n.ordem), '[]')
             FROM (SELECT 1 AS passo, r.achado, r.ordem FROM regexp_matches(a.manual_instrucoes, '(AO(?:[^0-9A-Za-z\\n,;]{0,3}[0-9]){23})', 'gi') WITH ORDINALITY AS r(achado, ordem)
                   UNION ALL
                   SELECT 2, r.achado, r.ordem FROM um, regexp_matches(um.resto, '(?<![0-9])((?:(?:[0]{2})?244[^0-9A-Za-z\\n,;]{0,3})?9(?:[^0-9A-Za-z\\n,;]{0,3}[0-9]){8})(?![0-9])', 'g') WITH ORDINALITY AS r(achado, ordem)
                   UNION ALL
                   SELECT 3, r.achado, r.ordem FROM dois, regexp_matches(dois.resto, '([0-9](?:[^0-9A-Za-z\\n,;]{0,3}[0-9]){7,})', 'g') WITH ORDINALITY AS r(achado, ordem)) AS n))"""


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
    _trocar(CASO, ANTES, DEPOIS)


def downgrade() -> None:
    _trocar(CASO, DEPOIS, ANTES)
