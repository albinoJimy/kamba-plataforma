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
#: O processo da copia da base (KAM-575), que o assistente nao importa.
COPIA_DA_BASE = RAIZ / "libs/py-core/src/kamba_core/backup"




def na_imagem(dockerfile: str) -> dict[str, str]:
    """`origem no contexto -> destino`, so dos `COPY` da ultima fase."""
    ultima = re.split(r"(?m)^FROM ", dockerfile)[-1]
    destinos: dict[str, str] = {}
    for linha in re.findall(r"(?m)^COPY (?!--)(.+)$", ultima):
        *origens, destino = linha.split()
        for origem in origens:
            if destino.endswith("/"):
                destinos[origem] = destino + Path(origem).name
            else:
                destinos[origem] = destino
    return destinos


class TestImagem(unittest.TestCase):
    def test_os_ficheiros_do_llm_estao_na_imagem(self) -> None:
        for nome in (aliases.FICHEIRO, precos.FICHEIRO):
            self.assertTrue((RAIZ / "llm" / nome).is_file(), nome)
            self.assertEqual(na_imagem(DOCKERFILE).get(f"llm/{nome}"), f"llm/{nome}")

    def test_as_pastas_que_o_arranque_e_o_turno_leem_estao_na_imagem(self) -> None:
        for pasta in ("registry", "policy/lexico", "policy/alegacoes"):
            self.assertEqual(na_imagem(DOCKERFILE).get(pasta), pasta)

    def test_canario(self) -> None:
        """Um `COPY` para outro sitio, ou noutra fase, nao conta."""
        for velho, novo in (
            ("COPY tools/kamba_yaml.py tools/kamba_yaml.py", "COPY tools/kamba_yaml.py kamba_yaml.py"),
            ("COPY llm/aliases.yaml llm/precos.yaml llm/", "COPY llm/aliases.yaml llm/precos.yaml config/"),
            ("COPY registry registry\n", ""),
        ):
            self.assertEqual(DOCKERFILE.count(velho), 1)
            self.assertNotEqual(na_imagem(DOCKERFILE.replace(velho, novo)), na_imagem(DOCKERFILE))
        mudada = DOCKERFILE.replace("COPY registry registry\n", "").replace(
            "FROM ${PYTHON_IMAGE} AS runtime", "COPY registry registry\nFROM ${PYTHON_IMAGE} AS runtime"
        )
        self.assertNotIn("registry", na_imagem(mudada))

    def test_os_modulos_de_tools_que_o_codigo_importa_estao_na_imagem(self) -> None:
        modulos = {p.stem for p in (RAIZ / "tools").glob("*.py")} | {
            p.name for p in (RAIZ / "tools").iterdir() if (p / "__init__.py").is_file()
        }
        importados = {
            nome
            for raiz in CODIGO
            for ficheiro in raiz.rglob("*.py")
            if COPIA_DA_BASE not in ficheiro.parents
            for nome in re.findall(
                r"(?m)^\s*(?:from|import) (\w+)", ficheiro.read_text(encoding="utf-8")
            )
        } & modulos
        self.assertIn("kamba_yaml", importados)
        for nome in sorted(importados):
            caminho = f"tools/{nome}.py" if (RAIZ / f"tools/{nome}.py").is_file() else f"tools/{nome}"
            self.assertEqual(na_imagem(DOCKERFILE).get(caminho), caminho)
        # A copia da base corre noutra imagem (infra/backup/Dockerfile). Se alguem de fora a importar, deixa de ser verdade.
        for raiz in CODIGO:
            for ficheiro in raiz.rglob("*.py"):
                if COPIA_DA_BASE not in ficheiro.parents:
                    self.assertNotRegex(
                        ficheiro.read_text(encoding="utf-8"),
                        r"(?m)^\s*(?:(?:from|import) (?:kamba_core)?\.*backup\b|from (?:kamba_core|\.+) import .*\bbackup\b)",
                    )
        self.assertRegex(DOCKERFILE, r"PYTHONPATH=\S*:/app/tools\b")


if __name__ == "__main__":
    unittest.main()
