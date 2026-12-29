"""KAM-577 (revisao 0205): o `kamba_app` passa a cifra do registo para a chave actual, e nada mais do registo."""

from __future__ import annotations

import unittest

import ligacao

from .base import BASE_DESCARTAVEL, ComBase, alembic_ok

ANTES = {"fase", "flags", "owner_active_seconds", "preflight"}
CIFRAS = {"phone_enc", "nif_enc", "email_enc"}


class TestTrocaDaCifra(ComBase):
    base = BASE_DESCARTAVEL

    def _pode_mudar(self, tabela: str) -> set[str]:
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            c.execute(
                "SELECT column_name::text FROM information_schema.columns WHERE table_schema = 'platform' AND table_name = %s "
                "AND has_column_privilege('kamba_app', 'platform.' || table_name, column_name, 'UPDATE')", (tabela,))
            return {linha[0] for linha in c.fetchall()}
        finally:
            conexao.close()

    def test_so_as_colunas_cifradas_e_desce_e_volta(self) -> None:
        self.assertEqual(self._pode_mudar("onboarding_case"), ANTES | CIFRAS)
        self.assertEqual(self._pode_mudar("owner_phone_changes"), {"telefone_enc"})
        alembic_ok("downgrade", "0204")
        try:
            self.assertEqual(self._pode_mudar("onboarding_case"), ANTES)
            self.assertEqual(self._pode_mudar("owner_phone_changes"), set())
        finally:
            alembic_ok("upgrade", "head")
        self.assertEqual(self._pode_mudar("onboarding_case"), ANTES | CIFRAS)


if __name__ == "__main__":
    unittest.main()
