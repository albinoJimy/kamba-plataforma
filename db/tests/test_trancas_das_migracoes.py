"""Nenhuma revisao encrava com a limpeza automatica da base (KAM-572).

O que se conta sai do servidor e nao do texto das revisoes: depois de cada instrucao, que linhas da `pg_class` esta
transaccao escreveu, e que tabelas tem tomadas. Uma funcao auxiliar, um nome montado em execucao ou um bloco `DO` veem-se
na mesma. **O limite:** a unidade e a instrucao. Um `DO` que faca o `REVOKE` e o `ALTER TABLE` la dentro ja acabou com a
tabela tomada quando se olha, e nao se aponta. A 2026-12-30 nenhuma revisao tem um `GRANT` ou `REVOKE` num `DO`.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
import unittest
from unittest import mock

from sqlalchemy import create_engine, event, pool
from sqlalchemy.engine import Engine

import gate_bd
import trancas
from tests import base
from tests.base import alembic, alembic_ok, exigir_base_descartavel

#: As trancas que a limpeza respeita: a dela (`SHARE UPDATE EXCLUSIVE`) e as que a excluem.
FORTES = "'ShareUpdateExclusiveLock', 'ShareLock', 'ShareRowExclusiveLock', 'ExclusiveLock', 'AccessExclusiveLock'"
TABELAS = f"""
SELECT c.oid::regclass::text, c.oid, c.xmin::text,
       EXISTS (SELECT 1 FROM pg_locks l WHERE l.pid = pg_backend_pid() AND l.locktype = 'relation'
                AND l.relation = c.oid AND l.mode IN ({FORTES}))
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind IN ('r', 'p', 'm') AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
"""
BASE_PROPRIA = "kamba_trancas"
#: A revisao em que a descida encravou na CI.
CASO = "0080"
TABELA_DO_CASO = "platform.screening_decision"


class Vigia:
    """Anota cada tabela cuja linha se escreveu sem a tomar, e que a mesma transaccao tomou depois."""

    def __init__(self) -> None:
        self.achados: list[tuple[str, str, str]] = []
        self.instrucoes = 0
        self._transaccao = ""
        self._a_descoberto: dict[str, str] = {}
        # O `xmin` que cada tabela tinha: muda com qualquer escrita, tambem a de uma subtransaccao.
        self._antes: dict[int, str] = {}

    def __call__(self, ligacao, _cursor, comando, *_resto) -> None:
        self.instrucoes += 1
        cursor = ligacao.connection.cursor()
        cursor.execute("SELECT pg_current_xact_id()::text")
        [transaccao] = cursor.fetchone()
        if transaccao != self._transaccao:
            self._transaccao, self._a_descoberto = transaccao, {}
        cursor.execute(TABELAS)
        antes, self._antes = self._antes, {}
        for tabela, oid, xmin, tomada in cursor.fetchall():
            self._antes[oid] = xmin
            escrita = antes.get(oid, xmin) != xmin
            if tomada:
                if tabela in self._a_descoberto:
                    self.achados.append((tabela, self._a_descoberto.pop(tabela), comando.strip()[:120]))
            elif escrita:
                self._a_descoberto.setdefault(tabela, comando.strip()[:120])

    def __enter__(self) -> "Vigia":
        event.listen(Engine, "after_cursor_execute", self)
        return self

    def __exit__(self, *_erro) -> None:
        event.remove(Engine, "after_cursor_execute", self)


def _sem_tomar(*_argumentos) -> None:
    """O que o Alembic fazia antes do KAM-572."""


class TestNomes(unittest.TestCase):
    def test_le_as_tabelas_e_deixa_o_resto(self) -> None:
        for comando, nomes in (
            ("REVOKE INSERT ON platform.a FROM kamba_app", ["platform.a"]),
            ("GRANT SELECT, UPDATE (x, y) ON TABLE platform.a, platform.b TO kamba_app", ["platform.a", "platform.b"]),
            ("\n  GRANT SELECT\n  ON platform.a\n  TO kamba_app, kamba_batch\n", ["platform.a"]),
            ("GRANT EXECUTE ON FUNCTION platform.f(uuid) TO kamba_app", []),
            ("GRANT USAGE ON SCHEMA platform TO kamba_app", []),
            ("GRANT USAGE ON SEQUENCE platform.s TO kamba_app", []),
            ("GRANT kamba_app TO kamba_batch", []),
            ("ALTER TABLE platform.a ENABLE ROW LEVEL SECURITY", []),
        ):
            with self.subTest(comando=comando):
                self.assertEqual(trancas.tabelas_dos_privilegios(comando), nomes)


class TestRegistoDoGate(unittest.TestCase):
    def test_guarda_quem_eram_os_dois_processos(self) -> None:
        registo = (
            "2026-12-28 10:00:00 UTC [70] ERROR:  deadlock detected\n"
            "2026-12-28 10:00:00 UTC [70] DETAIL:  Process 70 waits for AccessExclusiveLock; blocked by process 91.\n"
            "\tProcess 91: autovacuum: ANALYZE platform.screening_decision\n"
            "2026-12-28 10:00:00 UTC [70] STATEMENT:  DROP TRIGGER x ON y\n"
            "2026-12-28 10:00:01 UTC [71] ERROR:  outra coisa\n"
        )
        [achado] = gate_bd.encravamentos(registo)
        self.assertIn("autovacuum: ANALYZE", achado)
        self.assertIn("DROP TRIGGER", achado)
        self.assertNotIn("outra coisa", achado)
        self.assertEqual(gate_bd.encravamentos("nada\n"), [])


class TestTrancasDasMigracoes(unittest.TestCase):
    """Numa base so deste ensaio, no mesmo servidor.

    Desce ate a `base`, e a descida recusa-se, e bem, com linhas de outros ensaios la dentro.
    """

    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        cls._administrar(f"CREATE DATABASE {BASE_PROPRIA}")
        cls.addClassCleanup(cls._administrar, f"DROP DATABASE {BASE_PROPRIA} WITH (FORCE)")
        ambiente = mock.patch.dict(os.environ, {"KAMBA_DB_NAME": BASE_PROPRIA})
        ambiente.start()
        cls.addClassCleanup(ambiente.stop)
        base.bootstrap.aplicar()
        alembic_ok("upgrade", "head")

    @staticmethod
    def _administrar(*comandos: str) -> None:
        conexao = base.ligacao.ligar("admin")
        try:
            conexao.autocommit = True
            for comando in comandos:
                conexao.cursor().execute(comando)
        finally:
            conexao.close()

    def tearDown(self) -> None:
        alembic_ok("upgrade", "head")

    def test_a_descer_e_a_subir_nenhuma_revisao_escreve_a_tabela_antes_de_a_tomar(self) -> None:
        with Vigia() as vigia:
            alembic_ok("downgrade", "base")
            alembic_ok("upgrade", "head")
        self.assertGreater(vigia.instrucoes, 3000, "o vigia deixou de ver as instrucoes")
        self.assertEqual(vigia.achados, [])

    def test_o_vigia_aponta_as_quatro_que_o_faziam(self) -> None:
        """O canario: sem a tranca do `env.py`, o de cima tem de falhar, e nestas."""
        # Mede a ordem das trancas, e nao a corrida: a limpeza verdadeira podia encravar aqui, que e o que se corrige.
        self._limpeza_automatica("off")
        self.addCleanup(self._limpeza_automatica, "on")
        with mock.patch.object(trancas, "_tomar", _sem_tomar), Vigia() as vigia:
            alembic_ok("downgrade", "base")
            alembic_ok("upgrade", "head")
        # Contido, e nao igual: uma revisao nova com a mesma ordem fica protegida pelo `env.py`, e entra aqui sem mal.
        conhecidas = {"platform.contacts", "platform.events_outbox", "platform.evt_agregado_seq", "platform.payment_events"}
        conhecidas |= {TABELA_DO_CASO}
        self.assertLessEqual(conhecidas, {tabela for tabela, _, _ in vigia.achados})
        for tabela, escreveu, tomou in vigia.achados:
            if tabela not in conhecidas:
                print(f"KAM-572: {tabela} e escrita e so depois tomada, e protege-a o env.py: {escreveu} | {tomou}", file=sys.stderr)

    def _limpeza_automatica(self, valor: str) -> None:
        self._administrar(f"ALTER SYSTEM SET autovacuum = {valor}", "SELECT pg_reload_conf()")

    def _motor(self):
        motor = create_engine(base.ligacao.url_sqlalchemy("migrator"), poolclass=pool.NullPool)
        trancas.ligar(motor)
        return motor

    def test_um_nome_montado_em_execucao_e_apontado(self) -> None:
        revogar = f"EXECUTE format('REVOKE SELECT ON %s FROM kamba_audit', '{TABELA_DO_CASO}');"
        for nome, bloco in (
            ("simples", f"DO $$ BEGIN {revogar} END $$"),
            ("subtransaccao", f"DO $$ BEGIN {revogar} EXCEPTION WHEN undefined_table THEN NULL; END $$"),
        ):
            with self.subTest(nome), Vigia() as vigia, self._motor().connect() as ligacao:
                ligacao.exec_driver_sql("SELECT 1")
                ligacao.exec_driver_sql(bloco)
                ligacao.exec_driver_sql(f"ALTER TABLE {TABELA_DO_CASO} SET (fillfactor = 90)")
                ligacao.rollback()
                self.assertEqual([achado[0] for achado in vigia.achados], [TABELA_DO_CASO])

    def test_fora_de_transaccao_nao_se_tranca(self) -> None:
        with self._motor().connect().execution_options(isolation_level="AUTOCOMMIT") as ligacao:
            ligacao.exec_driver_sql(f"GRANT SELECT ON {TABELA_DO_CASO} TO kamba_audit")

    def _descer_com_uma_limpeza_pelo_meio(self) -> tuple[int, str, list[BaseException]]:
        """A descida da 0080, com um `ANALYZE` da tabela a comecar logo depois do `REVOKE`."""
        alembic_ok("downgrade", CASO)
        erros: list[BaseException] = []
        limpezas: list[threading.Thread] = []

        def limpar() -> None:
            conexao = base.ligacao.ligar("admin")
            try:
                conexao.autocommit = True
                conexao.cursor().execute(f"ANALYZE {TABELA_DO_CASO}")
            except Exception as erro:  # noqa: BLE001 - o erro e o resultado
                erros.append(erro)
            finally:
                conexao.close()

        def depois(_ligacao, _cursor, comando, *_resto) -> None:
            if limpezas or not re.match(rf"\s*REVOKE INSERT ON {re.escape(TABELA_DO_CASO)} ", comando):
                return
            limpezas.append(threading.Thread(target=limpar))
            limpezas[0].start()
            self._esperar_que_pare()

        event.listen(Engine, "after_cursor_execute", depois)
        try:
            resultado = alembic("downgrade", "-1")
        finally:
            event.remove(Engine, "after_cursor_execute", depois)
        self.assertEqual(len(limpezas), 1, "a limpeza nao comecou entre os dois comandos")
        limpezas[0].join(30)
        self.assertFalse(limpezas[0].is_alive(), "a limpeza ficou presa")
        return resultado.returncode, resultado.stderr, erros

    def _esperar_que_pare(self) -> None:
        """Ate o `ANALYZE` estar a espera, e mais do que o `deadlock_timeout` (1 s): quem o detecta passa a ser a descida."""
        conexao = base.ligacao.ligar("admin")
        try:
            conexao.autocommit = True
            cursor = conexao.cursor()
            limite = time.monotonic() + 10
            while time.monotonic() < limite:
                cursor.execute(
                    "SELECT count(*) FROM pg_stat_activity WHERE query LIKE 'ANALYZE platform.%' AND wait_event_type = 'Lock'"
                )
                if cursor.fetchone()[0] == 1:
                    time.sleep(1.5)
                    return
                time.sleep(0.05)
            self.fail("o ANALYZE nunca ficou a espera")
        finally:
            conexao.close()

    def test_uma_limpeza_entre_o_revoke_e_o_drop_trigger_nao_encrava(self) -> None:
        codigo, erros_da_descida, da_limpeza = self._descer_com_uma_limpeza_pelo_meio()
        self.assertEqual((codigo, da_limpeza), (0, []), erros_da_descida)

    def test_sem_a_tranca_encrava(self) -> None:
        with mock.patch.object(trancas, "_tomar", _sem_tomar):
            codigo, erros_da_descida, _ = self._descer_com_uma_limpeza_pelo_meio()
        self.assertNotEqual(codigo, 0)
        self.assertIn("40P01", erros_da_descida)


if __name__ == "__main__":
    unittest.main()
