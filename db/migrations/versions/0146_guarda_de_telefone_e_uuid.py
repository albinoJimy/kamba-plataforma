"""A guarda de telefone dos eventos deixa de recusar um UUID (KAM-450).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a mensagem que o
`alembic history` imprime.

## O que faltava

O padrao do telefone angolano sao doze algarismos seguidos a comecar em `2449`, e o ultimo bloco de um
UUID tem doze. Quando calha, a `evt_emitir` recusa o evento e a transaccao de quem o emitia desfaz-se com
ele: a encomenda, o pagamento ou a resposta ao cliente. Repetir com os mesmos identificadores falha outra vez.

## O que muda

Antes de procurar o telefone, tira-se **so o `2449`** com que comeca o ultimo bloco de um UUID escrito por
inteiro. O resto do texto, incluindo o resto do UUID, continua a ser lido: um telefone ao lado, antes ou depois,
e recusado como era. Em duas funcoes: a `evt_emitir` (`0004`) e a `append_payment_event` (`0035`), nesta
tambem no motivo. A regra e a mesma do `packages/core-ts/src/eventos/pii.ts`.

Na duvida recusa-se: um UUID sem hifenes, cortado, ou colado a mais letras ou algarismos nao e a forma, e
continua sujeito a guarda.

## O `downgrade`

Repoe os dois corpos. Nao toca em linhas: as que entretanto entraram ficam, e nenhuma tem telefone.
"""

from __future__ import annotations

from alembic import op

revision = "0146"
down_revision = "0145"
branch_labels = None
depends_on = None
# So muda corpos de funcoes: a versao anterior da aplicacao chama-as da mesma forma, e so ve menos recusas.
fase = "expand"

#: As assinaturas por extenso: o canon_lint so resolve um tuplo de literais.
LEEM_O_CONTEUDO = (
    "platform.evt_emitir(text, smallint, uuid, text, text, jsonb, text, text[], uuid, uuid, text, text, timestamptz)",
    "platform.append_payment_event(uuid,text,uuid,bigint,text,boolean,text,text,text,uuid,text,jsonb,timestamptz)",
)
LEEM_O_MOTIVO = (
    "platform.append_payment_event(uuid, text, uuid, bigint, text, boolean, text, text, text, uuid, text, jsonb, timestamptz)",
)

TELEFONE = r"~ '\+?244 ?9[0-9]{8}'"
#: O mesmo que o `FIM_DE_UUID` do `pii.ts`. Sai so o `2449`: os oito algarismos ficam, porque um `244` no fim
#: deles, um espaco e um numero nacional continuam a ser um telefone.
SEM_O_2449 = (
    r"'((?<![0-9A-Fa-f])[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-)2449([0-9]{8})(?![0-9A-Za-z])', '\1u\2', 'g'"
)

CONTEUDO = "p_payload::text"
MOTIVO = "coalesce(p_motivo, '')"


def upgrade() -> None:
    for funcao in LEEM_O_CONTEUDO:
        _trocar(funcao, f"{CONTEUDO} {TELEFONE}", f"regexp_replace({CONTEUDO}, {SEM_O_2449}) {TELEFONE}")
    for com_motivo in LEEM_O_MOTIVO:
        _trocar(com_motivo, f"{MOTIVO} {TELEFONE}", f"regexp_replace({MOTIVO}, {SEM_O_2449}) {TELEFONE}")


def downgrade() -> None:
    for com_motivo in LEEM_O_MOTIVO:
        _trocar(com_motivo, f"regexp_replace({MOTIVO}, {SEM_O_2449}) {TELEFONE}", f"{MOTIVO} {TELEFONE}")
    for funcao in LEEM_O_CONTEUDO:
        _trocar(funcao, f"regexp_replace({CONTEUDO}, {SEM_O_2449}) {TELEFONE}", f"{CONTEUDO} {TELEFONE}")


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
