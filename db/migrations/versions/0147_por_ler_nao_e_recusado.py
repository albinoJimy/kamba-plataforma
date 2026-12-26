"""O que ninguem leu nao e uma recusa: platform.oferta_publicavel passa a dizer por_ler (KAM-500).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O que muda

Uma linha da `screening_decision` com a regra `classificador_indisponivel` diz que
o classificador nao respondeu. Ate aqui pesava como uma decisao por rever, e um
produto novo ficava recusado para sempre, mesmo depois de alguem ler o nome e o
aprovar. Deixa de contar, como no `assertPublishable` do `motor.ts`. Se for tudo o
que ha, o motivo e `por_ler`, que tambem nao publica.

**A versao continua a ser a da ultima linha do motor, com as sem leitura
incluidas.** Um nome aprovado pela politica antiga e por ler na nova nao se publica
com a decisao velha.

Os produtos que ja ficaram presos soltam-se com a funcao nova: as linhas sao
append-only e ficam como estao.

## A descida

Volta ao corpo da `0080`. Nao recusa: nao ha dados novos, e o que muda e so o que
as mesmas linhas querem dizer.
"""

from __future__ import annotations

from alembic import op

revision = "0147"
down_revision = "0148"
branch_labels = None
depends_on = None
# So troca o corpo de uma funcao: os Pods anteriores perguntam-lhe apenas se o resultado e nulo.
fase = "expand"

ANTES = """
CREATE OR REPLACE FUNCTION platform.oferta_publicavel(p_tenant_id uuid, p_sku text, p_nome text)
  RETURNS text
  LANGUAGE plpgsql
  STABLE
  SET search_path = pg_catalog, platform
AS $$
DECLARE
  v_categoria text;
  v_sha       bytea;
  v_versao    text;
  v_humana    text;
BEGIN
  SELECT c.sujeito_ref INTO v_categoria
    FROM platform.screening_decision c
   WHERE c.tenant_id = p_tenant_id AND c.sujeito_tipo = 'categoria'
   ORDER BY c.criado_at DESC, c.id DESC
   LIMIT 1;
  v_sha := platform.conteudo_sha256_do_produto(coalesce(v_categoria, ''), p_nome);

  -- A versao corrente e a da decisao mais recente **do motor**: uma
  -- humana copia a versao do caso de revisao, que pode ser anterior.
  SELECT d.versao_politica INTO v_versao
    FROM platform.screening_decision d
   WHERE d.tenant_id = p_tenant_id AND d.sujeito_tipo = 'produto'
     AND d.sujeito_ref = p_sku AND d.conteudo_sha256 = v_sha
   ORDER BY (d.origem = 'humano'), d.criado_at DESC, d.id DESC
   LIMIT 1;
  IF NOT FOUND THEN
    RETURN 'sem_decisao';
  END IF;

  SELECT d.decisao INTO v_humana
    FROM platform.screening_decision d
   WHERE d.tenant_id = p_tenant_id AND d.sujeito_tipo = 'produto'
     AND d.sujeito_ref = p_sku AND d.conteudo_sha256 = v_sha
     AND d.versao_politica = v_versao AND d.origem = 'humano'
   ORDER BY d.criado_at DESC, d.id DESC
   LIMIT 1;
  IF FOUND THEN
    RETURN CASE v_humana WHEN 'permitida' THEN NULL
                         WHEN 'bloqueada' THEN 'bloqueada'
                         ELSE 'por_rever' END;
  END IF;

  IF EXISTS (SELECT 1 FROM platform.screening_decision d
              WHERE d.tenant_id = p_tenant_id AND d.sujeito_tipo = 'produto'
                AND d.sujeito_ref = p_sku AND d.conteudo_sha256 = v_sha
                AND d.versao_politica = v_versao AND d.decisao = 'bloqueada') THEN
    RETURN 'bloqueada';
  END IF;
"""

POR_REVER_COM_TUDO = """
  IF EXISTS (SELECT 1 FROM platform.screening_decision d
              WHERE d.tenant_id = p_tenant_id AND d.sujeito_tipo = 'produto'
                AND d.sujeito_ref = p_sku AND d.conteudo_sha256 = v_sha
                AND d.versao_politica = v_versao AND d.decisao <> 'permitida') THEN
    RETURN 'por_rever';
  END IF;
  RETURN NULL;
"""

POR_REVER_SEM_AS_POR_LER = """
  IF EXISTS (SELECT 1 FROM platform.screening_decision d
              WHERE d.tenant_id = p_tenant_id AND d.sujeito_tipo = 'produto'
                AND d.sujeito_ref = p_sku AND d.conteudo_sha256 = v_sha
                AND d.versao_politica = v_versao AND d.decisao <> 'permitida'
                AND NOT 'classificador_indisponivel' = ANY (d.regras)) THEN
    RETURN 'por_rever';
  END IF;
  -- Uma linha sem leitura do classificador nao e uma decisao (KAM-500).
  IF NOT EXISTS (SELECT 1 FROM platform.screening_decision d
                  WHERE d.tenant_id = p_tenant_id AND d.sujeito_tipo = 'produto'
                    AND d.sujeito_ref = p_sku AND d.conteudo_sha256 = v_sha
                    AND d.versao_politica = v_versao
                    AND NOT 'classificador_indisponivel' = ANY (d.regras)) THEN
    RETURN 'por_ler';
  END IF;
  RETURN NULL;
"""

DEPOIS = """END
$$
"""


def upgrade() -> None:
    op.execute(ANTES + POR_REVER_SEM_AS_POR_LER + DEPOIS)


def downgrade() -> None:
    op.execute(ANTES + POR_REVER_COM_TUDO + DEPOIS)
