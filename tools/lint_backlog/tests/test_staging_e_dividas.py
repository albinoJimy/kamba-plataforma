"""G3 e G4 (KAM-348, KAM-349): os achados, o modo aviso e o que nao se consegue ler."""

from __future__ import annotations

import contextlib
import datetime
import io
import tempfile
import unittest
from pathlib import Path

from lint_backlog import dividas, staging

RAIZ = Path(__file__).resolve().parents[3]
FLUXO = "Toca em `../../packages/core-ts/src/hnd/estados.ts`."


def bloco(numero: int, *linhas: str, feito: bool = True) -> str:
    verificacao = ["### Verificação dos Critérios de Aceitação", "", "| Critério | Estado |"] if feito else []
    return "\n".join([f"## KAM-{numero:03d} — Ticket {numero}", "", *linhas, "", *verificacao, ""])


class TestStaging(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        (self.raiz / "specs" / "tickets").mkdir(parents=True)

    def epic(self, *blocos: str) -> None:
        texto = "# EPIC-02\n\n" + "\n".join(blocos) + "\n## Controlo de versões\n\n- [ ] staging fora de bloco\n"
        (self.raiz / "specs" / "EPIC-02_X.md").write_text(texto, encoding="utf-8")

    def achados(self, piso: int = staging.PISO) -> list[str]:
        return staging.achados(self.raiz, piso)

    def test_fluxo_feito_com_a_caixa_de_staging_por_marcar(self):
        self.epic(bloco(341, FLUXO, "- [x] Ensaio", "- [ ] **Em *staging*:** o percurso"))
        (achado,) = self.achados()
        self.assertIn("KAM-341", achado)
        self.assertIn("staging_por_medir", achado)

    def test_o_que_nao_conta(self):
        self.epic(
            bloco(341, FLUXO, "- [x] **Em *staging*:** medido"),            # medido
            bloco(342, FLUXO, "- [ ] Em staging", feito=False),             # por fazer: nao conta como feito
            bloco(343, "Sem fluxo.", "- [ ] Em staging, um dia"),           # fora do fluxo do cliente
            bloco(344, FLUXO, "- [x] Ensaio"),                              # abaixo do piso
        )
        self.assertEqual(self.achados(piso=346), [])

    def test_fluxo_sem_caixa_de_staging_a_partir_do_piso(self):
        self.epic(bloco(346, "Toca no `kamba_agr/verticais/vendedor/envio.py`.", "- [x] Ensaio"))
        (achado,) = self.achados(piso=346)
        self.assertIn("fluxo_sem_staging", achado)

    def test_um_bloco_em_specs_tickets(self):
        (self.raiz / "specs" / "tickets" / "KAM-347.md").write_text(
            bloco(347, FLUXO, "- [ ] Em staging"), encoding="utf-8")
        self.epic()
        self.assertEqual(len(self.achados()), 1)

    def test_aviso_sai_0_e_sem_aviso_sai_1(self):
        self.epic(bloco(341, FLUXO, "- [ ] Em staging"))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(staging.main(["--root", str(self.raiz), "--aviso"]), 0)
            self.assertEqual(staging.main(["--root", str(self.raiz)]), 1)

    def test_sem_blocos_sai_2(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(staging.main(["--root", str(self.raiz)]), 2)
            self.assertEqual(staging.main(["--root", str(self.raiz), "--aviso"]), 0)

    def test_o_repositorio_le_se(self):
        # `achados` e nao `main --aviso`, que sai 0 ate quando nao le (revisao, M5).
        self.assertIsInstance(staging.achados(RAIZ, staging.PISO), list)

    def test_a_citacao_tem_fronteira(self):
        self.assertTrue(staging._CITADO.search("toca em `src/hnd/x.ts`"))
        self.assertTrue(staging._CITADO.search("o `kamba_agr/turno.py`."))
        for falso in ("src/hndx/y.ts", "kamba_agr/turno.pyc", "outsrc/hnd/z"):
            with self.subTest(falso):
                self.assertIsNone(staging._CITADO.search(falso))


LISTA = """# Dividas

## Lista

| # | Onde | O que | Fonte | Encontrado |
|---|---|---|---|---|
| 1 | `docs/x.md` | prosa | x | KAM-001 |
| ~~2~~ | ~~`services/agr/src/x.py`~~ | paga | x | KAM-002 |
| 3 | `services/agr/src/kamba_agr/estado.py` | codigo | x | KAM-003 |
| 4 | `docs/y.md` | prosa que exige codigo | x | KAM-004 |

## Dívidas que exigem código

| # | Dono | Prazo | Ticket |
|---|---|---|---|
{linhas}
## Controlo de versões
"""


class TestDividas(unittest.TestCase):
    HOJE = datetime.date(2026, 12, 14)

    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        (self.raiz / "docs").mkdir()

    def achados(self, *linhas: str) -> list[str]:
        (self.raiz / dividas.REGISTO).write_text(LISTA.format(linhas="\n".join(linhas) + "\n"), encoding="utf-8")
        return dividas.achados(self.raiz, self.HOJE)

    def test_src_sem_linha_na_tabela(self):
        self.assertEqual(
            [a.split(" — ")[0] for a in self.achados()],
            ["divida 3: sem_dono_ou_prazo", "divida 3: src_sem_ticket"],
        )

    def test_conforme(self):
        self.assertEqual(self.achados("| 3 | fundador | 2026-12-31 | KAM-343 |", "| 4 | fundador | 2026-12-14 | — |"), [])

    def test_prazo_vencido_dono_vazio_e_linha_paga(self):
        achados = self.achados(
            "| 2 | fundador | 2026-12-31 | KAM-343 |",
            "| 3 | fundador | 2026-12-13 | KAM-343 |",
            "| 4 | — | 2026-12-31 | — |",
        )
        self.assertEqual(
            [a.split(" — ")[0] for a in achados],
            ["divida 2: linha_sem_divida", "divida 3: prazo_vencido", "divida 4: sem_dono_ou_prazo"],
        )

    def test_prazo_que_nao_e_data(self):
        (achado,) = self.achados("| 3 | fundador | em breve | KAM-343 |")
        self.assertIn("sem_dono_ou_prazo", achado)
        # A forma de data sem ser data e achado da linha, nao ficheiro ilegivel (revisao, L12).
        (achado,) = self.achados("| 3 | fundador | 2026-13-45 | KAM-343 |")
        self.assertIn("sem_dono_ou_prazo", achado)

    def test_src_so_conta_na_coluna_onde(self):
        (self.raiz / dividas.REGISTO).write_text(
            LISTA.replace("| prosa | x | KAM-001 |", "| ver `services/agr/src/x.py` | x | KAM-001 |").format(
                linhas="| 3 | fundador | 2026-12-31 | KAM-343 |\n"),
            encoding="utf-8",
        )
        self.assertEqual(dividas.achados(self.raiz, self.HOJE), [])

    def test_sem_a_seccao_sai_2(self):
        (self.raiz / dividas.REGISTO).write_text("# Dividas\n\n## Lista\n", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(dividas.main(["--root", str(self.raiz)]), 2)
            self.assertEqual(dividas.main(["--root", str(self.raiz), "--aviso"]), 0)

    def test_aviso_sai_0_e_sem_aviso_sai_1(self):
        self.achados()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(dividas.main(["--root", str(self.raiz), "--aviso", "--hoje", "2026-12-14"]), 0)
            self.assertEqual(dividas.main(["--root", str(self.raiz), "--hoje", "2026-12-14"]), 1)

    def test_o_repositorio_le_se(self):
        self.assertIsInstance(dividas.achados(RAIZ, datetime.date(2026, 12, 14)), list)


if __name__ == "__main__":
    unittest.main()
