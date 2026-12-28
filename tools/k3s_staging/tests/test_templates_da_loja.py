"""As mensagens-modelo de uma loja em `staging` (KAM-550): o guiao sobre o do G2. O percurso contra a base esta em `db/tests_lote`."""

from __future__ import annotations

import re
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, templates_da_loja

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = templates_da_loja.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_templates_da_loja()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                templates_da_loja.guiao("staging", ["k"], CONFIGURACAO)

    def test_a_meta_le_se_num_servico_que_tem_o_token_da_loja_de_ensaio(self) -> None:
        """A 2026-12-28 lia-se no `onboarding-lote`, que nao o tem: `sem_segredo`, e so em `staging` se viu."""
        manifestos = Path(__file__).resolve().parents[3] / "infra/k3s/staging/manifestos"
        servico = re.search(r'no_servico\("([a-z-]+)", NODE_DA_META_DOS_TEMPLATES', templates_da_loja.MEDICAO).group(1)
        tem = {s: '"KAMBA_SECRET_META_CLIENT_TOKEN__STAGING"' in (manifestos / f"{s}.yaml").read_text(encoding="utf-8")
               for s in (servico, "onboarding-lote")}
        self.assertEqual(tem, {servico: True, "onboarding-lote": False})

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            templates_da_loja.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


if __name__ == "__main__":
    unittest.main()
