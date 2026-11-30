"""O que o AGR le do disco no arranque esta na imagem dele (KAM-264).

A suite corre com `tools/` e a raiz do repositorio a vista, e por isso nao via que a
imagem nao trazia o `kamba_yaml` nem os dois ficheiros de `llm/`: o processo saia com
`ModuleNotFoundError` em qualquer ambiente. Aqui le-se o `Dockerfile`.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from kamba_agr.llm import aliases, precos

RAIZ = Path(__file__).resolve().parents[3]
DOCKERFILE = (RAIZ / "services/agr/Dockerfile").read_text(encoding="utf-8")
CODIGO = (RAIZ / "services/agr/src", RAIZ / "libs/py-core/src")


def copiado(caminho: str) -> bool:
    """O caminho, ou uma pasta que o contem, e a origem de um `COPY` do contexto."""
    origens = [
        origem
        for linha in re.findall(r"(?m)^COPY (?!--from)(.+)$", DOCKERFILE)
        for origem in linha.split()[:-1]
    ]
    return any(caminho == o or caminho.startswith(o.rstrip("/") + "/") for o in origens)


class TestImagem(unittest.TestCase):
    def test_os_ficheiros_do_llm_estao_na_imagem(self) -> None:
        for nome in (aliases.FICHEIRO, precos.FICHEIRO):
            self.assertTrue((RAIZ / "llm" / nome).is_file(), nome)
            self.assertTrue(copiado(f"llm/{nome}"), nome)

    def test_os_modulos_de_tools_que_o_codigo_importa_estao_na_imagem(self) -> None:
        # `CODIGO` com separadores: um ficheiro por modulo de `tools/` e o que ha.
        modulos = {p.stem for p in (RAIZ / "tools").glob("*.py")} | {
            p.name for p in (RAIZ / "tools").iterdir() if (p / "__init__.py").is_file()
        }
        importados = {
            nome
            for raiz in CODIGO
            for ficheiro in raiz.rglob("*.py")
            for nome in re.findall(
                r"(?m)^\s*(?:from|import) (\w+)", ficheiro.read_text(encoding="utf-8")
            )
        } & modulos
        self.assertIn("kamba_yaml", importados)
        for nome in sorted(importados):
            self.assertTrue(copiado(f"tools/{nome}.py") or copiado(f"tools/{nome}"), nome)
        self.assertRegex(DOCKERFILE, r"PYTHONPATH=\S*:/app/tools\b")


if __name__ == "__main__":
    unittest.main()
