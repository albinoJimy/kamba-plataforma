"""Um `GRANT` ou `REVOKE` toma a tabela antes de lhe escrever a linha no catalogo (KAM-572).

O encravamento que isto fecha: o `REVOKE` escreve a linha da tabela na `pg_class` sem tomar a tabela; uma limpeza
(`VACUUM` ou `ANALYZE`, tambem a automatica) que comece a seguir toma a tabela e fica a espera dessa linha; e um
`DROP TRIGGER` ou `ALTER TABLE` da mesma transaccao fica a espera da tabela. O PostgreSQL desfaz uma das duas com
`40P01`, e pode ser a migracao.

**Num sitio so, e nao em cada revisao.** O `env.py` liga isto a ligacao, e vale para todas, nas subidas e nas descidas,
as que ja existem e as que vierem, venha o comando de uma funcao auxiliar ou nao. Quem confere que nenhuma escapa e o
`tests/test_trancas_das_migracoes.py`, pelo que o servidor diz e nao pelo texto.

**A tranca e a `SHARE UPDATE EXCLUSIVE`, e nao a `ACCESS EXCLUSIVE`.** E a mais fraca que a limpeza respeita, e nao
para quem le nem quem escreve: uma subida em producao continua a deixar vender enquanto corre.

**O limite.** Espera por outra igual: um `VACUUM` a mao, um `CREATE INDEX CONCURRENTLY`, ou a limpeza contra o fim dos
numeros de transaccao, que o PostgreSQL nao interrompe. A migracao fica a espera deles, com o que ja tiver tomado.
Um nome montado em execucao (`EXECUTE format(...)`) nao se le aqui: esse so o ve o ensaio.
"""

from __future__ import annotations

import re

from sqlalchemy import event

#: Os objectos que nao sao tabelas dizem-no depois do `ON`; numa tabela o `TABLE` e facultativo.
_PRIVILEGIOS = re.compile(
    r"\b(?:GRANT|REVOKE)\b[^;]*?\bON\s+(?:TABLE\s+)?"
    r"(?!(?:ALL|FUNCTIONS?|PROCEDURES?|ROUTINES?|SEQUENCES?|SCHEMA|DATABASE|LANGUAGE|TYPE|DOMAIN|LARGE|PARAMETER|"
    r"TABLESPACE|FOREIGN|TABLES|TYPES|SCHEMAS)\b)"
    r"([\w.\"]+(?:\s*,\s*[\w.\"]+)*)\s+(?:TO|FROM)\b",
    re.IGNORECASE,
)

#: So as tabelas: numa vista o `LOCK` ia as de baixo, e a uma materializada o PostgreSQL recusa-o.
_E_TABELA = "SELECT 1 FROM pg_catalog.pg_class WHERE oid = to_regclass(%s) AND relkind IN ('r', 'p')"


def tabelas_dos_privilegios(sql: str) -> list[str]:
    """As relacoes que os `GRANT` e `REVOKE` deste texto nomeiam, por ordem e sem repetir."""
    nomes = (n.strip() for achado in _PRIVILEGIOS.finditer(sql) for n in achado[1].split(","))
    return list(dict.fromkeys(nomes))


def _tomar(ligacao, cursor, comando, _parametros, _contexto, _varios) -> None:
    # Num `autocommit_block()` cada comando e a sua transaccao: nao ha encravamento, e o `LOCK TABLE` seria recusado.
    if ligacao.connection.dbapi_connection.autocommit:
        return
    for nome in tabelas_dos_privilegios(comando):
        cursor.execute(_E_TABELA, (nome,))
        if cursor.fetchone() is not None:
            cursor.execute(f"LOCK TABLE ONLY {nome} IN SHARE UPDATE EXCLUSIVE MODE")


def ligar(motor) -> None:
    """Daqui em diante, cada `GRANT` e `REVOKE` deste motor toma primeiro a tabela."""
    event.listen(motor, "before_cursor_execute", _tomar)
