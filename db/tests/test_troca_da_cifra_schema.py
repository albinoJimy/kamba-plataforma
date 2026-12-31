"""KAM-577 e KAM-618 (revisoes 0205 e 0219): so o `kamba_identity` passa a cifra e a pesquisa do registo, e o `kamba_app` fica como estava."""

from __future__ import annotations

import unittest

import ligacao

from .base import BASE_DESCARTAVEL, ComBase, alembic_ok

DO_APP = {"fase", "flags", "owner_active_seconds", "preflight"}
CIFRAS = {"phone_enc", "nif_enc", "email_enc"}
PESQUISAS = {"nif_hmac", "phone_hmac"}


class TestTrocaDaCifra(ComBase):
    base = BASE_DESCARTAVEL

    def _pode(self, papel: str, direito: str, tabela: str = "onboarding_case") -> set[str]:
        conexao = ligacao.ligar("admin")
        try:
            c = conexao.cursor()
            c.execute(
                "SELECT column_name::text FROM information_schema.columns WHERE table_schema = 'platform' AND table_name = %s "
                "AND has_column_privilege(%s, 'platform.' || table_name, column_name, %s)", (tabela, papel, direito))
            return {linha[0] for linha in c.fetchall()}
        finally:
            conexao.close()

    def _conferir(self, cifras: set[str]) -> None:
        self.assertEqual(self._pode("kamba_identity", "UPDATE"), cifras)
        self.assertEqual(self._pode("kamba_identity", "SELECT"), cifras | {"id", "tenant_id"} if cifras else set())
        self.assertEqual(self._pode("kamba_app", "UPDATE"), DO_APP)
        self.assertEqual(self._pode("kamba_app", "UPDATE", "owner_phone_changes"), set())

    def _troca(self) -> set[str]:
        return self._pode("kamba_identity", "UPDATE", "owner_phone_changes") & {"telefone_hmac"}

    def test_so_quem_troca_o_numero_passa_a_cifra_e_desce_e_volta(self) -> None:
        self._conferir(CIFRAS | PESQUISAS)
        self.assertEqual(self._troca(), {"telefone_hmac"})
        try:
            alembic_ok("downgrade", "0217")
            self._conferir(CIFRAS)
            self.assertEqual(self._troca(), set())
            alembic_ok("downgrade", "0204")
            self._conferir(set())
        finally:
            alembic_ok("upgrade", "head")
        self._conferir(CIFRAS | PESQUISAS)


if __name__ == "__main__":
    unittest.main()
