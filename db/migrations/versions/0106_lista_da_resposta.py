"""Lista da resposta do AGR: lista e lista_titulo na agent_replies (KAM-375).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

## O numero

A `0106`, sobre a `0105` do KAM-372. Vaga confirmada pela coordenacao
(decisao do fundador de 2026-12-20, opcao A): nenhum PR aberto levava
migracao, e esta e a unica revisao por fundir.

## Porque

O padrao P13 do ADR-L015 (*select-first*) poe os nos de trabalho a apresentar
opcoes. O §9.1 ganhou o bloco `lista` (ate dez linhas `{id, titulo}`, com
`descricao` opcional), e o `CorpoDeLista` do Outbound (KAM-015) ja existia. O
que faltava era o caminho: o consumidor `outbound` le a resposta **pela
linha** (o `agent.replied` nao leva conteudo), e por isso a lista e colunas da
linha, como a imagem do KAM-246.

## O que esta revisao escreve

| Coluna | Para que serve |
|---|---|
| `lista` | as linhas da lista, `[{id, titulo, descricao?}]`, de uma a dez; nula numa resposta sem lista |
| `lista_titulo` | o texto do botao que abre a lista (o `action.button` da Meta); nulo sem lista |

## As restricoes

- `agent_replies_lista_ck`: a lista e um *array* de uma a dez linhas — o tecto
  da Meta e o `MAXIMO_DE_LINHAS` do Outbound. A forma de cada linha confere-a
  o AGR antes de gravar (`linhas_da_lista`) e o consumidor outra vez ao ler.
- `agent_replies_lista_titulo_ck`: o titulo do botao tem de uma a vinte
  letras, o tecto da Meta para o `action.button`.
- `agent_replies_lista_par_ck`: a lista e o titulo andam juntos.
- `agent_replies_lista_sozinha_ck`: uma lista nao sai com botoes, *template*
  nem imagem. Sao quatro corpos diferentes do Outbound, e o consumidor nao
  sabia qual mandar.

## Privilegios

O `kamba_app` (o AGR) **insere** as duas colunas, ao lado do resto do conteudo.
**Nao as muda**: o `UPDATE` da aplicacao continua so o `entregue_at`.

## Retencao

As colunas saem com a linha, pela classe `conversas` da retencao. Os ids sao
de opcoes (`opt:{sku}`, `var:{sku}`, `qty:{n}`, dicionario §3.35) e os titulos
sao nomes de artigos do catalogo do tenant: nada do cliente.

## O `downgrade`

Retira o `INSERT` das duas colunas e larga-as, com as quatro restricoes. **Sem
recusa**: uma resposta com lista por entregar passa a resposta de texto, que
sai sem as opcoes. O cliente pode escrever o que queria; nao sai nada que nao
devesse sair.
"""

from __future__ import annotations

from alembic import op

revision = "0106"
down_revision = "0105"
branch_labels = None
depends_on = None
# A versao anterior grava sem lista (as quatro restricoes aceitam o NULL) e o
# consumidor anterior nao le as colunas novas.
fase = "expand"

TABELA = "platform.agent_replies"

#: As colunas que o `kamba_app` passa a inserir.
INSERT_DESTA = ("lista", "lista_titulo")


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE {TABELA}
          ADD COLUMN lista jsonb
              CONSTRAINT agent_replies_lista_ck
              -- O `CASE` e a ordem: um `AND` nao garante que o tipo se
              -- confere antes do comprimento, e um objecto levantava erro.
              -- O `IS NULL` vem antes porque o `ELSE false` recusava a
              -- resposta sem lista, que e quase todas.
              CHECK (lista IS NULL
                     OR CASE WHEN jsonb_typeof(lista) = 'array'
                             THEN jsonb_array_length(lista) BETWEEN 1 AND 10
                             ELSE false END),
          ADD COLUMN lista_titulo text
              CONSTRAINT agent_replies_lista_titulo_ck
              CHECK (char_length(lista_titulo) BETWEEN 1 AND 20),
          ADD CONSTRAINT agent_replies_lista_par_ck
              CHECK ((lista IS NULL) = (lista_titulo IS NULL)),
          ADD CONSTRAINT agent_replies_lista_sozinha_ck
              CHECK (lista IS NULL
                     OR (jsonb_array_length(botoes) = 0 AND template_nome IS NULL AND media_ref IS NULL))
        """
    )
    op.execute(
        f"COMMENT ON COLUMN {TABELA}.lista IS "
        "'As linhas da lista seleccionavel da resposta (KAM-375): [{id, titulo, descricao?}], "
        "de uma a dez. Ids de opcao do AGR, nunca do cliente. Nula sem lista.'"
    )
    op.execute(
        f"COMMENT ON COLUMN {TABELA}.lista_titulo IS "
        "'O texto do botao que abre a lista (KAM-375), ate vinte letras. Nulo sem lista.'"
    )
    op.execute(f"GRANT INSERT ({', '.join(INSERT_DESTA)}) ON {TABELA} TO kamba_app")


def downgrade() -> None:
    op.execute(f"REVOKE INSERT ({', '.join(INSERT_DESTA)}) ON {TABELA} FROM kamba_app")
    op.execute(
        f"""
        ALTER TABLE {TABELA}
          DROP CONSTRAINT agent_replies_lista_sozinha_ck,
          DROP CONSTRAINT agent_replies_lista_par_ck,
          DROP COLUMN lista_titulo,
          DROP COLUMN lista
        """
    )
