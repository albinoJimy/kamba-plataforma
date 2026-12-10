"""O passo do *job* `aprovacao-medida` do `release.yaml` sai 0 mesmo quando o `release aprovacao` recusa.

O GitHub corre um `run:` com `bash -e {0}`, e o `set -uo pipefail` do passo nao desliga o `-e`.
Na primeira corrida em `main` (48614437068), a recusa do `release aprovacao` abortou o passo
antes do resumo, e o *job* saiu 1 (KAM-328). O ensaio corre o texto real do passo, tirado do
`release.yaml`, sob `bash -e`, com um `gh` e um `python` falsos no `PATH`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from release.tests.apoio import RAIZ

WORKFLOW = RAIZ / ".github/workflows/release.yaml"
PASSO = "- name: o token le as revisoes? e a decisao de cada PR"

#: O `gh` falso: o commit tem o PR 386, e o PR tem 0 revisoes.
GH = """#!/usr/bin/env bash
case "$1" in
  api) echo 386 ;;
  pr) echo 0 ;;
  *) exit 9 ;;
esac
"""


def _run_do_passo(texto: str) -> str:
    """O bloco `run: |` do passo, sem a indentacao, com as expressoes do GitHub resolvidas."""
    linhas = texto.splitlines()
    inicio = next(i for i, linha in enumerate(linhas) if linha.strip() == PASSO)
    run = next(i for i in range(inicio, len(linhas)) if linhas[i].strip() == "run: |")
    margem = len(linhas[run]) - len(linhas[run].lstrip()) + 2
    corpo = []
    for linha in linhas[run + 1:]:
        if linha.strip() and len(linha) - len(linha.lstrip()) < margem:
            break
        corpo.append(linha[margem:])
    script = "\n".join(corpo) + "\n"
    return (script.replace("${{ github.repository }}", "dono/repo")
                  .replace("${{ github.sha }}", "0" * 40))


class TestPassoDaAprovacao(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        cls.bash = shutil.which("bash")
        if cls.bash is None:
            raise AssertionError("o ensaio precisa do bash, que e o shell do passo no GitHub")
        cls.script = _run_do_passo(WORKFLOW.read_text(encoding="utf-8"))

    def _correr(self, script: str, codigo_do_python: int) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as pasta:
            base = Path(pasta)
            falsos = base / "bin"
            falsos.mkdir()
            (base / "tools").mkdir()
            for nome, corpo in (("gh", GH),
                                ("python", f"#!/usr/bin/env bash\nexit {codigo_do_python}\n")):
                ficheiro = falsos / nome
                ficheiro.write_bytes(corpo.encode("utf-8"))
                ficheiro.chmod(0o755)
            resumo = base / "resumo.md"
            ambiente = dict(os.environ)
            ambiente.update(GITHUB_STEP_SUMMARY=resumo.as_posix(), GITHUB_REPOSITORY="dono/repo",
                            PATH=falsos.as_posix() + ":" + ambiente.get("PATH", ""))
            (base / "passo.sh").write_bytes(script.encode("utf-8"))
            corrida = subprocess.run([self.bash, "-e", "passo.sh"], cwd=base, env=ambiente,
                                     capture_output=True, text=True, timeout=60)
            texto = resumo.read_text(encoding="utf-8") if resumo.exists() else ""
            return corrida.returncode, texto

    def test_uma_recusa_do_aprovacao_nao_aborta_o_passo(self) -> None:
        codigo, resumo = self._correr(self.script, 1)
        self.assertEqual(codigo, 0, resumo)
        self.assertIn("| #386 | sim, 0 revisoes | 1 |", resumo)

    def test_uma_aprovacao_fica_com_o_codigo_zero(self) -> None:
        codigo, resumo = self._correr(self.script, 0)
        self.assertEqual(codigo, 0, resumo)
        self.assertIn("| #386 | sim, 0 revisoes | 0 |", resumo)

    def test_o_passo_sem_o_ou_aborta_sob_bash_e(self) -> None:
        """O ensaio mede o `-e`: a forma da primeira corrida aborta e nao escreve a linha."""
        velho = self.script.replace(") || codigo=$?", ")\ncodigo=$?")
        self.assertNotEqual(velho, self.script)
        codigo, resumo = self._correr(velho, 1)
        self.assertNotEqual(codigo, 0)
        self.assertNotIn("| #386 |", resumo)


if __name__ == "__main__":
    unittest.main()
