"""Ensaio do gerador do FILEMAP (KAM-345). Corre-se de `scripts/`:
python -m unittest discover -s tests
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import filemap  # noqa: E402


class TestResumo(unittest.TestCase):
    def test_jsdoc_docstring_e_cardinal(self):
        self.assertEqual(filemap.resumo("/**\n * O CHR: entrada.\n */\nimport x"), "O CHR: entrada.")
        self.assertEqual(filemap.resumo('"""Correr um turno (KAM-025)."""\nimport x'), "Correr um turno (KAM-025).")
        self.assertEqual(filemap.resumo("# o guarda\nx = 1"), "o guarda")

    def test_codigo_primeiro_da_vazio(self):
        self.assertEqual(filemap.resumo("import x\n# depois"), "")

    def test_a_barra_vertical_nao_parte_a_tabela(self):
        self.assertEqual(filemap.resumo("// a | b"), "a \\| b")


class TestArvore(unittest.TestCase):
    def test_o_filemap_esta_em_dia(self):
        self.assertEqual(filemap.main(["--check"]), 0, "regenera com scripts/filemap.py")

    def test_ensaios_ficam_de_fora(self):
        self.assertFalse([f for f in filemap.ficheiros() if filemap._e_ensaio(f)])
        self.assertIn("packages/core-ts/src/modos/transicoes.ts", filemap.ficheiros())


class TestReferencias(unittest.TestCase):
    """P10: cada `caminho:linha` completo das referencias existe na arvore.

    So apanha o ficheiro apagado ou encurtado; a linha que deslizou dentro do
    ficheiro continua por conferir a mao.
    """

    def test_os_caminhos_e_as_linhas_existem(self):
        import re

        pasta = Path(filemap.__file__).resolve().parents[1]
        alvo = re.compile(r"`((?:packages|services|libs)/[\w./-]+\.(?:py|ts)):(\d+)")
        partidos, vistos = [], 0
        for md in [pasta / "SKILL.md", *sorted((pasta / "references").glob("*.md"))]:
            for caminho, linha in alvo.findall(md.read_text(encoding="utf-8")):
                vistos += 1
                f = filemap.RAIZ / caminho
                if not f.is_file() or len(f.read_text(encoding="utf-8").splitlines()) < int(linha):
                    partidos.append(f"{md.name}: {caminho}:{linha}")
        self.assertGreater(vistos, 20)
        self.assertEqual(partidos, [])


if __name__ == "__main__":
    unittest.main()
