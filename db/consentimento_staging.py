"""O texto do aviso de consentimento de `staging` (KAM-333, criterio 6). Corre como o dono das tabelas.

    python db/consentimento_staging.py

Sem um texto vigente de `transacao`, o `ConsentGate` (KAM-329) falha fechado e a loja fica muda. So o
`db/loja_staging.py semear` o criava, e o `python -m k3s_staging aplicar` nao corre o `semear`: a 2026-12-10
uma base nova deixou a loja muda ate se semear o texto a mao. Por isso entra tambem aqui, pelo passo
`consentimento` do `db/preparar_staging.py`, que o `aplicar` corre sempre.

O texto e a versao sao os do `semear` (decisao C do fundador de 2026-12-10: so em `staging`, e nenhuma
migracao o leva a `prod`). Idempotente: so se insere se nao houver nenhum vigente para `transacao`.
"""

from __future__ import annotations

import sys

import ligacao
from loja_staging import TEXTO_DO_CONSENTIMENTO, VERSAO_DO_CONSENTIMENTO

SQL = (
    "INSERT INTO platform.consent_texts (version, purpose, texto, hash, vigente_desde) "
    "SELECT %s, 'transacao', %s, sha256(convert_to(%s, 'UTF8')), now() "
    " WHERE NOT EXISTS (SELECT 1 FROM platform.consent_texts "
    "                    WHERE purpose = 'transacao' AND vigente_desde <= now())"
)


def semear(conexao) -> int:
    cursor = conexao.cursor()
    cursor.execute(SQL, (VERSAO_DO_CONSENTIMENTO, TEXTO_DO_CONSENTIMENTO, TEXTO_DO_CONSENTIMENTO))
    conexao.commit()
    return cursor.rowcount


def main() -> int:
    conexao = ligacao.ligar("migrator")
    try:
        n = semear(conexao)
    finally:
        conexao.close()
    print("consentimento: " + ("texto `transacao` criado" if n else "ja havia um texto `transacao` vigente"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
