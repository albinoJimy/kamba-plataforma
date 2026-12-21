"""A revisao da lista da resposta do AGR: a descida e a volta (KAM-375).

O comportamento das duas colunas — o AGR a gravar a lista e o titulo, as
quatro restricoes e o `INSERT` por coluna exercidos pelo SQL do AGR — esta em
`../tests_agr/test_lista_da_resposta.py`. As listas fechadas (colunas,
restricoes, privilegios) estao nas suites de inventario e de privilegios. Aqui
fica o que e da revisao: desce, larga as duas colunas e as quatro restricoes
**e so essas**, e volta.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import bootstrap
import ligacao
from tests.base import alembic_ok, em_head, exigir_base_descartavel

RAIZ = Path(__file__).resolve().parents[2]
#: Por *glob* e nao pelo numero: o numero da-se na integracao.
REVISAO = next((RAIZ / "db" / "migrations" / "versions").glob("*_lista_da_resposta.py"))

NOVAS = {"lista", "lista_titulo"}
QUATRO = {
    "agent_replies_lista_ck",
    "agent_replies_lista_par_ck",
    "agent_replies_lista_sozinha_ck",
    "agent_replies_lista_titulo_ck",
}


def _anterior() -> str:
    """O `down_revision` da revisao, lido dela: muda na integracao, e o ensaio segue-o."""
    achado = re.search(r'^down_revision = "(\d{4})"$', REVISAO.read_text(encoding="utf-8"), re.M)
    assert achado is not None
    return achado.group(1)


def _propria() -> str:
    return REVISAO.name[:4]


class TestDowngradeDaListaDaResposta(unittest.TestCase):
    """Desce pelo numero da revisao anterior, lido da revisao, e volta.

    Compara na propria revisao e nao na cabeca, pela licao do KAM-246: uma
    revisao por cima mexeria na mesma tabela e contava como desta.
    """

    @classmethod
    def setUpClass(cls) -> None:
        exigir_base_descartavel()
        bootstrap.aplicar()
        if not em_head():
            alembic_ok("upgrade", "head")

    @classmethod
    def tearDownClass(cls) -> None:
        if not em_head():
            alembic_ok("upgrade", "head")

    def _estado(self) -> tuple[list[str], list[str], list[str]]:
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            c.execute(
                "SELECT attname FROM pg_attribute "
                "WHERE attrelid = 'platform.agent_replies'::regclass AND attnum > 0 "
                "AND NOT attisdropped ORDER BY attname"
            )
            colunas = [l[0] for l in c.fetchall()]
            c.execute(
                "SELECT conname FROM pg_constraint "
                "WHERE conrelid = 'platform.agent_replies'::regclass ORDER BY conname"
            )
            restricoes = [l[0] for l in c.fetchall()]
            c.execute(
                "SELECT column_name FROM information_schema.column_privileges "
                "WHERE table_schema = 'platform' AND table_name = 'agent_replies' "
                "AND grantee = 'kamba_app' AND privilege_type = 'INSERT' ORDER BY 1"
            )
            insert = [l[0] for l in c.fetchall()]
            return colunas, restricoes, insert
        finally:
            conexao.close()

    def test_desce_e_volta(self) -> None:
        alembic_ok("downgrade", _propria())
        colunas, restricoes, insert = self._estado()
        self.assertTrue(NOVAS <= set(colunas))
        self.assertTrue(QUATRO <= set(restricoes))
        self.assertTrue(NOVAS <= set(insert))
        alembic_ok("downgrade", _anterior())
        depois = self._estado()
        # **So estas**: o resto da tabela fica como a `0105` o deixou.
        self.assertEqual(depois[0], sorted(set(colunas) - NOVAS))
        self.assertEqual(depois[1], sorted(set(restricoes) - QUATRO))
        self.assertEqual(depois[2], sorted(set(insert) - NOVAS))
        alembic_ok("upgrade", _propria())
        self.assertEqual(self._estado(), (colunas, restricoes, insert))


if __name__ == "__main__":
    unittest.main()
