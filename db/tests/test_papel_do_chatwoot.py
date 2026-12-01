"""Gate 8: o papel e a base do Chatwoot de `staging` (KAM-273).

Contra um PostgreSQL de verdade, com um papel e uma base so deste ensaio, que no fim
se apagam: os dois sao da instancia e nao da base, e ficavam para as outras suites.

As recusas, que nao tocam em base nenhuma, estao em
`tools/compose_prod/tests/test_staging.py`.
"""

from __future__ import annotations

import os
import unittest

import bootstrap
import ligacao
import papel_do_chatwoot as alvo
from tests.base import PRIVILEGIO_INSUFICIENTE, exigir_base_descartavel, sqlstate

PAPEL = "ensaio_chatwoot_273"
BASE = "ensaio_chatwoot_273"
SENHA = "ensaio-273"


class TestPapelDoChatwoot(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        # O `bootstrap` tira o CONNECT da base da plataforma ao PUBLIC, e e isso que
        # deixa o papel do Chatwoot de fora dela.
        bootstrap.aplicar()
        cls.ambiente = {
            **os.environ, alvo.VAR_PAPEL: PAPEL, alvo.VAR_ENTRADA: SENHA, alvo.VAR_BASE: BASE,
        }
        cls.addClassCleanup(cls._apagar)
        cls._apagar()
        cls.primeira = alvo.aplicar(cls.ambiente)

    @classmethod
    def _apagar(cls) -> None:
        admin = ligacao.ligar("admin")
        admin.autocommit = True
        cursor = admin.cursor()
        cursor.execute(f"DROP DATABASE IF EXISTS {BASE} WITH (FORCE)")
        cursor.execute(f"DROP ROLE IF EXISTS {PAPEL}")
        admin.close()

    def _admin(self, sql: str, *parametros):
        conexao = ligacao.ligar("admin")
        conexao.autocommit = True
        try:
            cursor = conexao.cursor()
            cursor.execute(sql, parametros)
            return cursor.fetchone() if cursor.description else None
        finally:
            conexao.close()

    def _como(self, base: str, senha: str = SENHA):
        import pg8000.dbapi

        destino = ligacao.alvo()
        return pg8000.dbapi.connect(
            user=PAPEL, password=senha, host=destino.host, port=destino.porta, database=base
        )

    def _verificador(self) -> str:
        return self._admin("SELECT rolpassword FROM pg_authid WHERE rolname = %s", PAPEL)[0]

    def test_a_primeira_cria_e_a_segunda_nao_escreve_nada(self) -> None:
        self.assertEqual(
            self.primeira,
            [
                "papel criado", "palavra-passe do papel posta a do ambiente", "base criada",
                "base fechada ao PUBLIC", *(f"extensao {x} criada" for x in alvo.EXTENSOES),
            ],
        )
        antes = self._verificador()
        self.assertEqual(alvo.aplicar(self.ambiente), [])
        self.assertEqual(self._verificador(), antes)

    def test_o_papel_entra_na_base_dele_e_cria_la_tabelas(self) -> None:
        """O controlo positivo da recusa abaixo, e o que as migracoes do Chatwoot pedem."""
        conexao = self._como(BASE)
        conexao.autocommit = True
        try:
            cursor = conexao.cursor()
            for extensao in alvo.EXTENSOES:
                cursor.execute(f"CREATE EXTENSION IF NOT EXISTS {extensao}")
            cursor.execute("CREATE TABLE public.ensaio_kam273 (x integer)")
            cursor.execute("DROP TABLE public.ensaio_kam273")
        finally:
            conexao.close()

    def test_o_papel_nao_entra_na_base_da_plataforma(self) -> None:
        with self.assertRaises(Exception) as capturado:
            self._como(ligacao.alvo().base).close()
        self.assertEqual(sqlstate(capturado.exception), PRIVILEGIO_INSUFICIENTE)

    def test_nenhum_papel_da_plataforma_entra_na_base_dele(self) -> None:
        for papel in ligacao.PAPEIS.values():
            with self.subTest(papel):
                self.assertFalse(self._admin("SELECT has_database_privilege(%s, %s, 'CONNECT')", papel, BASE)[0])

    def test_repoe_o_que_alguem_mudou_a_mao(self) -> None:
        self._admin(f"ALTER ROLE {PAPEL} CREATEROLE BYPASSRLS")
        self._admin(f"ALTER ROLE {PAPEL} PASSWORD 'outra'")
        self._admin(f"GRANT CONNECT ON DATABASE {BASE} TO PUBLIC")
        self._admin(f"ALTER DATABASE {BASE} OWNER TO {os.environ['POSTGRES_USER']}")
        self.assertEqual(
            alvo.aplicar(self.ambiente),
            [
                "atributos do papel repostos", "palavra-passe do papel posta a do ambiente",
                "base passada ao papel", "base fechada ao PUBLIC",
            ],
        )
        self.assertEqual(
            tuple(self._admin(
                "SELECT rolcreaterole, rolbypassrls, rolsuper FROM pg_roles WHERE rolname = %s", PAPEL
            )),
            (False, False, False),
        )
        self._como(BASE).close()


if __name__ == "__main__":
    unittest.main()
