"""A API interna do COM exige o tenant (KAM-042, criterio 4): que o *lint* **morde**.

O que esta bateria prova nao e que o repositorio esta conforme, que e uma linha,
mas que **um canario falha**. Um `check` que devolvesse sempre `[]` passava o
primeiro teste e falhava os outros. Ate ao KAM-417 vivia em `test_medusa.py`, com
os canarios das tres regras do Medusa, que sairam com elas.
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from lint_arch import api_interna

ROOT = Path(__file__).resolve().parents[3]


class TestRepositorio(unittest.TestCase):
    def test_o_repositorio_esta_conforme(self) -> None:
        self.assertEqual(api_interna.check(ROOT), [])

    def test_o_repositorio_tem_rotas_para_verificar(self) -> None:
        """Sem rotas, o verde de cima era sobre nada."""
        fonte = (ROOT / "services/com/src/api/interna.ts").read_text(encoding="utf-8")
        self.assertRegex(api_interna._sem_comentarios(fonte, "x.ts"), api_interna._ROTA_INTERNA)

    def test_o_cabecalho_do_tenant_segue_a_forma_da_casa(self) -> None:
        # Minusculas, como o `x-kamba-interno` do dicionario §3.24 e o
        # `x-kamba-hnd-bot` do §3.32: os cabecalhos ASGI chegam em minusculas, e
        # um `X-Kamba-Tenant` escrito no codigo nunca casava.
        self.assertEqual(api_interna.CABECALHO_TENANT, "x-kamba-tenant")
        self.assertEqual(api_interna.CABECALHO_TENANT, api_interna.CABECALHO_TENANT.lower())


class _ComArvore(unittest.TestCase):
    """Uma arvore temporaria com um repositorio git, porque o lint le o git.

    Os ficheiros ficam por seguir, que e o que o `--others` ve.
    """

    def correr(self, ficheiros: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp)
            subprocess.run(
                ["git", "init", "-q"], cwd=raiz, check=True, capture_output=True
            )
            for relativo, conteudo in ficheiros.items():
                destino = raiz / relativo
                destino.parent.mkdir(parents=True, exist_ok=True)
                destino.write_text(conteudo, encoding="utf-8")
            return api_interna.check(raiz)


class TestSentinelaDasRotasInternas(_ComArvore):
    def test_uma_rota_interna_do_com_sem_o_cabecalho_falha(self) -> None:
        achados = self.correr(
            {
                "services/com/src/api.ts": (
                    'app.post("/internal/order", (c) => c.json({ ok: true }));\n'
                )
            }
        )
        self.assertEqual(len(achados), 1, achados)
        self.assertIn("/internal/order", achados[0])
        self.assertIn(api_interna.CABECALHO_TENANT, achados[0])

    def test_a_mesma_rota_com_o_cabecalho_passa(self) -> None:
        achados = self.correr(
            {
                "services/com/src/api.ts": (
                    'const TENANT = "x-kamba-tenant";\n'
                    'app.post("/internal/order", (c) => {\n'
                    "  const t = c.req.header(TENANT);\n"
                    '  if (!t) return c.json({ error: "tenant" }, 400);\n'
                    "  return c.json({ ok: true });\n"
                    "});\n"
                )
            }
        )
        self.assertEqual(achados, [])

    def test_uma_rota_interna_de_outro_servico_nao_entra_nesta_regra(self) -> None:
        # A sentinela e sobre a API interna **do COM**. O `/internal/turn` e o
        # `/internal/resume` do AGR tem as suas credenciais no dicionario §3.24
        # e §3.32, e nao e este lint que as impoe.
        achados = self.correr(
            {"services/agr/src/api_interna.py": 'ROTA = "/internal/turn"\n'}
        )
        self.assertEqual(achados, [])

    def test_a_rota_num_teste_do_com_nao_dispara_a_sentinela(self) -> None:
        achados = self.correr(
            {"services/com/tests/api.test.ts": 'const r = "/internal/order";\n'}
        )
        self.assertEqual(achados, [])

    def test_a_rota_em_comentario_nao_e_uma_rota(self) -> None:
        achados = self.correr(
            {"services/com/src/nota.ts": '// a rota "/internal/order" vive noutro ficheiro\n'}
        )
        self.assertEqual(achados, [])

    def test_o_cabecalho_so_em_comentario_nao_chega(self) -> None:
        # Documentar a regra nao e cumpri-la.
        achados = self.correr(
            {
                "services/com/src/api.ts": (
                    "/* exige x-kamba-tenant */\n"
                    "// x-kamba-tenant\n"
                    'app.post("/internal/order", (c) => c.json({ ok: true }));\n'
                )
            }
        )
        self.assertEqual(len(achados), 1, achados)

    def test_um_endereco_na_mesma_linha_nao_esconde_a_rota(self) -> None:
        # O `//` de um endereco nao abre comentario.
        achados = self.correr(
            {
                "services/com/src/api.ts": (
                    'const u = "http://com:8080"; app.post("/internal/order", f);\n'
                )
            }
        )
        self.assertEqual(len(achados), 1, achados)


if __name__ == "__main__":
    unittest.main()
