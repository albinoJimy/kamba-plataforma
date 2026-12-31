"""KAM-593: produção só mostra um texto aprovado, e é o mesmo que o painel mostra ao dono."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

import pagina_publica as pp
from pagina_publica.__main__ import main

RAIZ = Path(__file__).resolve().parents[3]
A_SERIO = "# Aviso <de> ensaio\n\nVersão 1.0.0\n\n## Quem\n- um\n- **dois** {host} & três\n"
APROVADA = {"versao": "1.0.0", "vigente_desde": "2027-01-15", "aprovado_por": "fundador", "parecer": "P-1"}


class Caso(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        (self.raiz / pp.PAGINA).parent.mkdir(parents=True)
        (self.raiz / "gov/contratos").mkdir(parents=True)

    def por(self, versao: str = "1.0.0", texto: str = A_SERIO, aprovacoes: tuple = (APROVADA,), sha: str | None = None) -> None:
        (self.raiz / "gov/contratos/p.md").write_text(texto, encoding="utf-8")
        resumo = sha or hashlib.sha256(pp.canonizar(texto).encode()).hexdigest()
        velha = {"tipo": "privacidade", "versao": "0.1.0", "ficheiro": "gov/contratos/p.md", "sha256": "0" * 64}
        (self.raiz / pp.MANIFESTO).write_text(json.dumps({"documentos": [
            velha, {**velha, "versao": versao, "sha256": resumo}, {**velha, "tipo": "tos", "versao": "9.0.0"}]}))
        (self.raiz / pp.APROVACOES).write_text(json.dumps({"aprovacoes": list(aprovacoes)}))

    def correr(self, comando: str) -> tuple[int, str]:
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            codigo = main(["--root", str(self.raiz), comando])
        return codigo, saida.getvalue()

    @property
    def ficheiro(self) -> Path:
        return self.raiz / pp.PAGINA

    def test_o_texto_aprovado_sai_com_a_versao_a_data_e_o_resumo(self) -> None:
        self.por()
        self.assertEqual(self.correr("check")[0], 1, "falta gerar")
        self.assertEqual(self.correr("gerar"), (0, "pagina_publica: /privacidade serve em produção a versão 1.0.0, em vigor a partir de 2027-01-15\n"))
        self.assertEqual(self.correr("check")[0], 0)
        pagina = self.ficheiro.read_text(encoding="utf-8")
        self.assertIn("Versão 1.0.0, em vigor a partir de 15/01/2027.", pagina)
        self.assertIn(hashlib.sha256(A_SERIO.encode()).hexdigest(), pagina)
        self.assertIn("<h1>Aviso &lt;de&gt; ensaio</h1>", pagina)
        self.assertIn("<h2>Quem</h2>\n<p>- um", pagina)
        self.assertIn("- **dois** {host} &amp; três", pagina)
        self.assertNotIn("fundador", pagina)

    def test_um_texto_de_ensaio_nunca_se_serve(self) -> None:
        for versao, texto in (("0.9.0", A_SERIO), ("1.0.0", A_SERIO + "\n[A CONFIRMAR POR PARECER]\n")):
            for aprovacoes, codigo in (((), 0), (({**APROVADA, "versao": versao},), 1)):
                with self.subTest(versao=versao, aprovada=bool(aprovacoes)):
                    self.por(versao, texto, aprovacoes)
                    self.ficheiro.write_text("a que lá estava")
                    self.assertEqual(self.correr("check")[0], 1, "uma página que ninguém devia servir")
                    obtido, dito = self.correr("gerar")
                    self.assertEqual(obtido, codigo, dito)
                    self.assertIn("responde 404", dito)
                    self.assertFalse(self.ficheiro.exists())

    def test_a_versao_da_pagina_e_a_do_painel(self) -> None:
        self.por()
        self.correr("gerar")
        novo = A_SERIO + "\nMais.\n"
        self.por("1.1.0", novo)
        codigo, dito = self.correr("check")
        self.assertEqual(codigo, 1)
        self.assertIn("falta quem aprovou a 1.1.0", dito)
        self.por("1.1.0", novo, (APROVADA, {**APROVADA, "versao": "1.1.0"}))
        self.assertIn("não é a da versão 1.1.0", self.correr("check")[1])
        self.assertEqual(self.correr("gerar")[0], 0)

    def test_um_rascunho_novo_nao_tira_da_pagina_o_texto_aprovado(self) -> None:
        self.por()
        self.correr("gerar")
        antes = self.ficheiro.read_text(encoding="utf-8")
        rascunho = "Novo. [a confirmar por parecer]\n"
        manifesto = json.loads((self.raiz / pp.MANIFESTO).read_text())
        novo = {"tipo": "privacidade", "versao": "1.1.0", "ficheiro": "gov/contratos/novo.md",
                "sha256": hashlib.sha256(rascunho.encode()).hexdigest()}
        manifesto["documentos"].append(novo)
        (self.raiz / "gov/contratos/novo.md").write_text(rascunho)
        (self.raiz / pp.MANIFESTO).write_text(json.dumps(manifesto))
        self.assertEqual(self.correr("gerar")[0], 0)
        self.assertEqual(self.ficheiro.read_text(encoding="utf-8"), antes)
        # Por cima do ficheiro do aprovado, perdia-se o texto em vigor: falha, e não passa a 404 calado.
        novo["ficheiro"] = "gov/contratos/p.md"
        (self.raiz / "gov/contratos/p.md").write_text(rascunho)
        (self.raiz / pp.MANIFESTO).write_text(json.dumps(manifesto))
        codigo, dito = self.correr("check")
        self.assertEqual(codigo, 1)
        self.assertIn("leva um ficheiro próprio", dito)

    def test_recusas(self) -> None:
        for nome, dados, esperado in (
            ("outro texto", {"sha": "a" * 64}, "não é o texto da versão 1.0.0"),
            ("sem o parecer", {"aprovacoes": ({k: v for k, v in APROVADA.items() if k != "parecer"},)}, "cada aprovação leva"),
            ("vazio", {"aprovacoes": ({**APROVADA, "aprovado_por": " "},)}, "cada aprovação leva"),
            ("a data", {"aprovacoes": ({**APROVADA, "vigente_desde": "15/01/2027"},)}, "não é AAAA-MM-DD"),
            ("duas vezes", {"aprovacoes": (APROVADA, APROVADA)}, "duas vezes"),
        ):
            with self.subTest(nome):
                self.por(**dados)
                codigo, dito = self.correr("gerar")
                self.assertEqual(codigo, 1)
                self.assertIn(esperado, dito)
                self.assertFalse(self.ficheiro.exists())
        (self.raiz / pp.MANIFESTO).write_text("{")
        self.assertEqual(self.correr("check")[0], 2)


class DoRepositorio(unittest.TestCase):
    def test_a_pagina_do_repositorio_e_a_do_texto_em_vigor(self) -> None:
        """O critério: se a página e os contratos do painel discordarem, isto falha."""
        self.assertEqual(pp.conferir(RAIZ)[1], [])

    def test_a_regra_do_ensaio_e_a_do_painel(self) -> None:
        versoes = (RAIZ / "packages/core-ts/src/contratos/versoes.ts").read_text(encoding="utf-8")
        self.assertEqual(re.search(r'MARCADOR_DE_ENSAIO = "([^"]+)"', versoes)[1], pp.MARCADOR_DE_ENSAIO)
        sql = (RAIZ / "packages/core-ts/src/contratos/sql.ts").read_text(encoding="utf-8")
        self.assertIn("(versao LIKE '0.%' OR conteudo ILIKE '%${MARCADOR_DE_ENSAIO}%') AS ensaio", sql)


if __name__ == "__main__":
    unittest.main()
