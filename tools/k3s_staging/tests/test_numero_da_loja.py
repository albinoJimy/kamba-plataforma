"""O numero da loja em `staging` (KAM-541): o guiao sobre o do G2. O percurso contra a base esta em `db/tests_lote`."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import yaml

from k3s_staging import aplicar, conversa, jornada, numero_da_loja

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = numero_da_loja.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_numero_da_loja()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                numero_da_loja.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            numero_da_loja.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    def test_o_lote_de_staging_tem_o_token_que_as_medicoes_leem(self) -> None:
        """A 2026-12-28 o `onboarding-lote` nao o tinha, e a medicao parou em `sem_segredo`."""
        raiz = Path(__file__).resolve().parents[3]
        leem = [f.stem for f in sorted((raiz / "tools/k3s_staging").glob("*.py"))
                if "tokenDoWabaPeloCofre(" in (t := f.read_text(encoding="utf-8")) and 'no_pod("onboarding-lote"' in t]
        self.assertIn("numero_da_loja", leem)
        compose = yaml.safe_load((raiz / "infra/compose/docker-compose.staging.yml").read_text(encoding="utf-8"))
        nome = "KAMBA_SECRET_" + "META_CLIENT_TOKEN__STAGING"
        for servico in ("worker-canal-consumidor", "onboarding-lote"):
            with self.subTest(servico=servico, leem=leem):
                self.assertIn(nome, compose["services"][servico]["environment"])


if __name__ == "__main__":
    unittest.main()
