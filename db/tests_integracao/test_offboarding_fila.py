"""A purga da fila do off-boarding contra a fila do gate (KAM-332, criterio 6).

O ensaio e TypeScript e vive em `packages/core-ts/tests_bd/offboarding_fila.bd.test.ts`:
o `filaPelaValkey` remove os trabalhos de um *tenant* de cada fila, em todos os
estados, e deixa os de outro. Precisa de uma fila real e de nenhuma base, e
nenhuma suite do gate 8 levanta fila para ele (a `tests_lote`, onde vive o resto
da purga, nao a tem). Entra no 5 por decisao do fundador de 2026-12-10, «Vai
para o gate 5».

Corre-se o ficheiro com `node`, pelo `tests_entrada/node.py`, como os servicos
da suite. **Saltar e falhar:** o ensaio salta-se a si proprio sem a
`KAMBA_QUEUE_URL`, e por isso a suite exige o nome do teste como passado e
nenhum salto, e nao so o codigo de saida.
"""

from __future__ import annotations

import re
import subprocess
import unittest

from tests_entrada import node
from tests_integracao.base import exigir_ambiente

ENSAIO = "tests_bd/offboarding_fila.bd.test.ts"
TESTE = "remove os trabalhos do tenant de cada fila, em todos os estados, e deixa os de outro"

#: Segundos. O ensaio enche e esvazia duas filas; sem `node` no `PATH`, o
#: arranque e um `docker run` que monta o repositorio.
TEMPO_MAXIMO = 300

#: O resumo do `node:test`, no reporter `tap` (`# pass 1`) e no `spec`
#: (`\u2139 pass 1`, o simbolo de informacao): o que o Node escolhe depende da
#: versao e de haver terminal.
RESUMO = re.compile(
    r"^\s*(?:#|\u2139) (tests|pass|fail|skipped|skip|todo|cancelled) (\d+)\s*$", re.M
)


class TestAPurgaDaFilaContraAFilaDoGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        exigir_ambiente()
        processo = node.lancar(
            "packages/core-ts",
            ENSAIO,
            {"KAMBA_QUEUE_URL": node.url_da_fila()},
            "offboarding-fila",
        )
        try:
            cls.codigo = processo.popen.wait(timeout=TEMPO_MAXIMO)
        except subprocess.TimeoutExpired:
            processo.parar()
            raise AssertionError(
                f"{ENSAIO}: passou de {TEMPO_MAXIMO}s{processo.diagnostico()}"
            ) from None
        cls.saida = processo.parar()
        cls.diagnostico = processo.diagnostico()
        cls.contas = {nome: int(n) for nome, n in RESUMO.findall(cls.saida)}

    def test_o_ensaio_passa_contra_a_fila_do_gate(self) -> None:
        self.assertEqual(self.codigo, 0, f"o ensaio falhou{self.diagnostico}")
        self.assertIn(TESTE, self.saida, f"o teste nao correu{self.diagnostico}")
        self.assertEqual(self.contas.get("fail"), 0, self.diagnostico)
        self.assertGreaterEqual(self.contas.get("pass", 0), 1, self.diagnostico)

    def test_o_ensaio_nao_se_salta(self) -> None:
        # Medido com a URL vazia: o `describe` saltado da `tests 0` e
        # `skipped 0`, e sai com 0. A conta dos saltos sozinha nao morde; o que
        # morde e haver testes, e a razao do salto nao estar na saida.
        self.assertNotIn("sem fila nesta suite", self.saida, f"saltou-se{self.diagnostico}")
        self.assertGreaterEqual(self.contas.get("tests", 0), 1, self.diagnostico)
        saltos = self.contas.get("skipped", self.contas.get("skip"))
        self.assertEqual(saltos, 0, self.diagnostico)


if __name__ == "__main__":
    unittest.main()
