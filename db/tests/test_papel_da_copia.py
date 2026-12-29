"""Gate 8: o papel de quem copia a base (KAM-575).

Tem o que o pgBackRest chama, e por SQL nao le uma linha de loja nenhuma. Cada recusa tem ao lado o que o mesmo
papel, com a mesma palavra-passe, consegue.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

import bootstrap
import ligacao
import pg8000.dbapi
from tests.base import PRIVILEGIO_INSUFICIENTE, alembic_ok, em_head, exigir_base_descartavel, sqlstate

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "libs/py-core/src"))
from kamba_core.backup.copia import _BATIDA  # noqa: E402


class TestPapelDaCopia(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        senha = os.environ.get(bootstrap.VARIAVEL_DO_PAPEL_DA_COPIA, "")
        if not senha:
            raise AssertionError("falta a palavra-passe do papel da copia; o `db/gate_bd.py` gera-a")
        # Duas vezes: a segunda encontra o papel feito e a pertenca dele, que o `_revogar_pertencas` deixa.
        bootstrap.aplicar()
        bootstrap.aplicar()
        if not em_head():
            alembic_ok("upgrade", "head")
        destino = ligacao.alvo()
        cls.conexao = pg8000.dbapi.connect(
            user=bootstrap.PAPEL_DA_COPIA, password=senha, host=destino.host, port=destino.porta, database=destino.base,
            application_name="kamba-db:ensaio-copia",
        )
        cls.conexao.autocommit = True
        cls.addClassCleanup(cls.conexao.close)

    def _uma(self, sql: str):
        cursor = self.conexao.cursor()
        cursor.execute(sql)
        return cursor.fetchone()[0]

    def test_o_papel_nao_administra_nada(self) -> None:
        cursor = self.conexao.cursor()
        cursor.execute(
            "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls "
            "FROM pg_roles WHERE rolname = current_user"
        )
        self.assertEqual(list(cursor.fetchone()), [True, False, False, False, False, False])

    def test_faz_o_que_uma_copia_pede(self) -> None:
        self.assertTrue(self._uma("SHOW data_directory"))
        self.assertTrue(self._uma("SELECT pg_backup_start('ensaio', true)::text"))
        self.assertTrue(self._uma("SELECT lsn::text FROM pg_backup_stop(false)"))
        self.assertTrue(self._uma("SELECT pg_switch_wal()::text"))
        self.assertTrue(self._uma("SELECT pg_current_xact_id()::text"))

    def test_a_batida_fecha_o_segmento_quando_nada_se_arquiva(self) -> None:
        """Depois de um arranque, o `archive_timeout` fica ate 5 minutos sem contar (medido num cluster)."""
        cursor = self.conexao.cursor()
        cursor.execute("SELECT last_archived_time FROM pg_stat_archiver")
        self.assertIsNone(cursor.fetchone()[0], "esta base nao arquiva: e o caso de nada se fechar")
        cursor.execute(_BATIDA)
        linha, fechado = cursor.fetchone()
        self.assertEqual(int(linha, 16), 1)
        self.assertTrue(fechado)
        # A mesma consulta com as horas que esta base, que nao arquiva, nao pode dar.
        for arquivou, falhou, fecha in ((89, None, False), (95, None, True), (95, 96, True), (95, 10, False), (None, 10, False)):
            with self.subTest(arquivou=arquivou, falhou=falhou):
                horas = ", ".join(
                    f"now() - interval '{h} s' AS {nome}" if h is not None else f"NULL::timestamptz AS {nome}"
                    for nome, h in (("last_archived_time", arquivou), ("last_failed_time", falhou))
                )
                self.assertEqual(_BATIDA.count("pg_stat_archiver"), 1)
                cursor.execute(_BATIDA.replace("pg_stat_archiver", f"(SELECT {horas}) x"))
                self.assertEqual(cursor.fetchone()[1] is not None, fecha)

    def test_nao_le_nem_escreve_nas_tabelas(self) -> None:
        with self.assertRaises(Exception) as capturado:
            self._uma("SELECT count(*) FROM platform.tenants")
        self.assertEqual(sqlstate(capturado.exception), PRIVILEGIO_INSUFICIENTE)
        self.assertGreater(self._uma("SELECT count(*) FROM pg_class WHERE relnamespace = 'platform'::regnamespace"), 0)
        self.assertEqual(
            self._uma(
                "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname IN ('platform', 'lg', 'dat', 'idx') AND c.relkind IN ('r', 'p', 'v', 'm') "
                "AND has_table_privilege(c.oid, 'SELECT, INSERT, UPDATE, DELETE')"
            ),
            0,
        )

    def test_so_pertence_ao_grupo_das_definicoes(self) -> None:
        self.assertEqual(
            self._uma(
                "SELECT string_agg(g.rolname, ',') FROM pg_auth_members a JOIN pg_roles g ON g.oid = a.roleid "
                "JOIN pg_roles m ON m.oid = a.member WHERE m.rolname = current_user"
            ),
            "pg_read_all_settings",
        )


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
