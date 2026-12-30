"""O vigia das medições (KAM-608): avisa quando um relatório falta ou a chave acaba, uma vez, e só acredita no dono."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from release import cli, medir, vigia
from release.tests.apoio import RAIZ

AGORA = dt.datetime(2026, 12, 30, 12, 0, tzinfo=dt.timezone.utc)
ONTEM = AGORA - dt.timedelta(hours=24)


def comentario(corpo: str, quem: str = "albinoJimy") -> dict:
    return {"body": corpo, "user": {"login": quem}}


def relatorio(pedido: str, dia: str = "2027-03-30", quem: str = "albinoJimy") -> dict:
    return comentario(f"{medir.TITULO.format(pedido=pedido)}, no commit `abc`\n\nTodas.\n{medir.LINHA_DA_CHAVE.format(dia=dia)}", quem)


class TestVigia(unittest.TestCase):
    def avisos(self, comentarios: list[dict], pedidos: tuple[str, ...] = ("lote-66",), mudou: dt.datetime = ONTEM) -> list[str]:
        return [m for m, _ in vigia.avisos(list(pedidos), mudou, comentarios, "AlbinoJimy", AGORA)]

    def test_um_pedido_sem_relatorio_avisa_so_depois_da_espera(self) -> None:
        self.assertEqual(self.avisos([]), ["pedido lote-66"])
        self.assertEqual(self.avisos([], mudou=AGORA - vigia.ESPERA), [])
        self.assertEqual(self.avisos([relatorio("lote-66")]), [])
        self.assertEqual(self.avisos([relatorio("lote-66")], ("lote-66", "lote-67")), ["pedido lote-67"])
        self.assertEqual(self.avisos([], ()), [])

    def test_so_conta_o_que_o_dono_escreveu(self) -> None:
        self.assertEqual(self.avisos([relatorio("lote-66", quem="outro")]), ["pedido lote-66"])
        self.assertEqual(self.avisos([comentario("<!-- vigia: pedido lote-66 -->", "outro")]), ["pedido lote-66"])

    def test_cada_motivo_avisa_uma_vez(self) -> None:
        self.assertEqual(self.avisos([comentario("<!-- vigia: pedido lote-66 -->\nx", vigia.QUEM_AVISA)]), [])

    def test_a_chave_a_caducar_pela_data_do_ultimo_relatorio(self) -> None:
        self.assertEqual(self.avisos([relatorio("lote-66", "2027-01-05")]), ["chave 2027-01-05"])
        self.assertEqual(self.avisos([relatorio("lote-66", "2026-12-01")]), ["chave 2026-12-01"])
        self.assertEqual(self.avisos([relatorio("lote-65", "2027-01-05"), relatorio("lote-66")]), [])

    def test_a_volta_inteira_com_um_git_verdadeiro(self) -> None:
        with tempfile.TemporaryDirectory() as pasta:
            raiz = Path(pasta)
            ficheiro = raiz / medir.PEDIDO
            ficheiro.parent.mkdir(parents=True)
            ficheiro.write_text(json.dumps([{"pedido": "lote-66", "medicoes": ["menu"]}]), encoding="utf-8")
            for comando in (["init", "-q"], ["add", "."], ["-c", "user.name=x", "-c", "user.email=x@x", "-c", "commit.gpgsign=false",
                                                         "commit", "-qm", "x"]):
                subprocess.run(["git", "-C", pasta, *comando], check=True)
            postos: list[dict] = []
            paginas = [[comentario("olá")], []]

            def pedir(caminho: str, corpo: dict | None = None):
                self.assertTrue(caminho.startswith("repos/albinoJimy/x/issues/819/comments"))
                return paginas.pop(0) if corpo is None else postos.append(corpo)

            depois = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=13)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(vigia.vigiar(raiz, "albinoJimy/x", 819, depois, pedir), 0)
            self.assertIn("O pedido `lote-66` não tem relatório", postos[0]["body"])

            def falha(*_):
                raise OSError("segredo")

            with contextlib.redirect_stderr(io.StringIO()) as erros:
                self.assertEqual(vigia.vigiar(raiz, "albinoJimy/x", 819, depois, falha), 2)
            self.assertNotIn("segredo", erros.getvalue())

    def test_o_workflow_chama_o_comando_e_a_mesma_issue_que_o_job(self) -> None:
        texto = (RAIZ / ".github/workflows/vigia-das-medicoes.yaml").read_text(encoding="utf-8")
        self.assertIn('vigia-das-medicoes --repositorio "$GITHUB_REPOSITORY" --assunto 819', texto)
        self.assertIn('- "819"', (RAIZ / "infra/k3s/release/medir.yaml").read_text(encoding="utf-8"))
        self.assertIn("vigia-das-medicoes", cli._COMANDOS)


if __name__ == "__main__":
    unittest.main()
