"""O gerador do `.env` de dev (KAM-264): o que escreve, o que nao altera, o que nomeia."""

from __future__ import annotations

import contextlib
import io
import os
import re
import stat
import tempfile
import unittest
from pathlib import Path

from env_dev import gerar

RAIZ = Path(__file__).resolve().parents[3]
#: Em duas metades, para o `secrets_inventory` nao o ler como um pedido.
NOVO = "KAMBA_SECRET_" + "NOVO"
EXEMPLO = (RAIZ / ".env.example").read_text(encoding="utf-8")


class ComRaiz(unittest.TestCase):
    """Uma raiz de ensaio com o `.env.example` de verdade."""

    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        self.env = self.raiz / ".env"
        (self.raiz / ".env.example").write_text(EXEMPLO, encoding="utf-8", newline="\n")

    def correr(self, *argumentos: str) -> tuple[int, str]:
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            codigo = gerar.main(["--root", str(self.raiz), *argumentos])
        return codigo, saida.getvalue()

    def valores(self) -> dict[str, str]:
        return gerar.ler(self.env.read_text(encoding="utf-8"))


class TestPrimeiraCorrida(ComRaiz):
    def test_cada_placeholder_sai_com_um_valor_que_passa_a_conferencia(self):
        codigo, _ = self.correr()
        self.assertEqual(codigo, 0)
        valores = self.valores()
        modelo = gerar.ler(EXEMPLO)
        self.assertEqual(set(valores), set(modelo))
        for nome, valor in modelo.items():
            with self.subTest(nome):
                if valor == gerar.PLACEHOLDER:
                    self.assertNotIn(valores[nome], ("", gerar.PLACEHOLDER))
                else:
                    # Uma linha sem placeholder (o digest da fila, as portas, as
                    # opcionais vazias) copia-se como esta.
                    self.assertEqual(valores[nome], valor)
        self.assertEqual(gerar.conferir(gerar.linhas(self.env.read_text(encoding="utf-8"))), [])
        # A base da plataforma e a que o POSTGRES_DB cria.
        self.assertEqual(modelo["KAMBA_DB_NAME"], modelo["POSTGRES_DB"])

    @unittest.skipIf(os.name == "nt", "o modo POSIX nao se ve no Windows")
    def test_o_env_novo_so_o_le_quem_o_escreveu(self):
        self.correr()
        self.assertEqual(stat.S_IMODE(self.env.stat().st_mode), 0o600)

    def test_o_app_secret_comeca_por_ensaio(self):
        self.correr()
        # O literal do `tools/meta-sim/src/assinatura.ts`, e nao a constante daqui.
        fonte = (RAIZ / "tools/meta-sim/src/assinatura.ts").read_text(encoding="utf-8")
        prefixo = re.search(r'PREFIXO_DO_SEGREDO = "([^"]+)"', fonte).group(1)
        self.assertTrue(self.valores()["KAMBA_SECRET_META_APP_SECRET"].startswith(prefixo))

    def test_duas_execucoes_de_raiz_dao_valores_diferentes(self):
        self.correr()
        primeiros = self.valores()
        self.env.unlink()
        self.correr()
        segundos = self.valores()
        gerados = [n for n, v in gerar.ler(EXEMPLO).items() if v == gerar.PLACEHOLDER]
        self.assertGreater(len(gerados), 20)
        for nome in gerados:
            self.assertNotEqual(primeiros[nome], segundos[nome], nome)
        # E dentro de uma execucao nenhum valor se repete.
        self.assertEqual(len({primeiros[n] for n in gerados}), len(gerados))

    def test_nenhum_valor_sai_na_saida(self):
        _, saida = self.correr()
        for nome, valor in self.valores().items():
            if gerar.forma(nome) is not None and valor:
                self.assertNotIn(valor, saida, nome)


class TestSegundaCorrida(ComRaiz):
    def test_nao_altera_um_octeto(self):
        self.correr()
        antes = self.env.read_bytes()
        codigo, saida = self.correr()
        self.assertEqual(codigo, 0)
        self.assertEqual(self.env.read_bytes(), antes)
        self.assertIn("nada a acrescentar", saida)

    def test_um_valor_que_la_esta_fica_mesmo_mal_formado_e_e_nomeado(self):
        self.correr()
        texto = self.env.read_text(encoding="utf-8")
        estragado = re.sub(
            r"(?m)^KAMBA_SECRET_SEGREDO_INTENTS=.*$", "KAMBA_SECRET_SEGREDO_INTENTS=nao-serve-xyz", texto
        )
        self.env.write_text(estragado, encoding="utf-8", newline="\n")
        antes = self.env.read_bytes()
        codigo, saida = self.correr()
        self.assertEqual(codigo, 1)
        self.assertEqual(self.env.read_bytes(), antes)
        self.assertIn("KAMBA_SECRET_SEGREDO_INTENTS", saida)
        self.assertNotIn("nao-serve-xyz", saida)

    def test_so_acrescenta_o_que_falta_e_o_vazio_conta_como_ausente(self):
        self.env.write_text(
            "# meu\r\nPOSTGRES_PASSWORD=uma-senha-minha\r\nKAMBA_SECRET_KEK_CONTACT_DEK=\r\n"
            "KAMBA_COM_IDENTITY_DB_URL=\r\nMINHA=1",
            encoding="utf-8", newline="",
        )
        antes = self.env.read_bytes()
        codigo, saida = self.correr()
        self.assertEqual(codigo, 0, saida)
        self.assertTrue(self.env.read_bytes().startswith(antes + b"\r\n"))
        texto = self.env.read_bytes().decode("utf-8")
        valores = self.valores()
        self.assertEqual(valores["MINHA"], "1")
        self.assertEqual(valores["KAMBA_COM_IDENTITY_DB_URL"], "")
        self.assertTrue(valores["KAMBA_SECRET_KEK_CONTACT_DEK"].startswith("dev1:"))
        self.assertEqual(set(gerar.ler(EXEMPLO)) - set(valores), set())
        self.assertNotIn("\n", texto.replace("\r\n", ""))

    def test_a_copia_crua_do_exemplo_nao_muda_e_cada_placeholder_e_nomeado(self):
        self.env.write_text(EXEMPLO, encoding="utf-8", newline="\n")
        antes = self.env.read_bytes()
        codigo, saida = self.correr()
        self.assertEqual(codigo, 1)
        self.assertEqual(self.env.read_bytes(), antes)
        for nome, valor in gerar.ler(EXEMPLO).items():
            if valor == gerar.PLACEHOLDER:
                self.assertIn(f"{nome}:", saida)

    def test_conferir_nao_escreve(self):
        self.env.write_text("POSTGRES_USER=kamba\n", encoding="utf-8", newline="\n")
        antes = self.env.read_bytes()
        codigo, saida = self.correr("--conferir")
        self.assertEqual(codigo, 1)
        self.assertIn("POSTGRES_PASSWORD: em falta", saida)
        self.assertNotIn("POSTGRES_USER: em falta", saida)
        self.assertEqual(self.env.read_bytes(), antes)

    def test_conferir_sem_ficheiro_e_erro_de_configuracao(self):
        codigo, _ = self.correr("--conferir")
        self.assertEqual(codigo, 2)

    def test_um_segredo_do_exemplo_sem_forma_e_erro_de_configuracao(self):
        (self.raiz / ".env.example").write_text(
            EXEMPLO + f"{NOVO}=mude-me-localmente\n", encoding="utf-8", newline="\n"
        )
        codigo, saida = self.correr()
        self.assertEqual(codigo, 2)
        self.assertIn(NOVO, saida)
        self.assertFalse(self.env.exists())

    def test_um_env_que_nao_e_utf8_nao_se_toca(self):
        self.env.write_bytes(b"POSTGRES_PASSWORD=\xff\xfe\n")
        codigo, saida = self.correr()
        self.assertEqual(codigo, 2)
        self.assertEqual(saida, "env_dev: UnicodeDecodeError\n")
        self.assertEqual(self.env.read_bytes(), b"POSTGRES_PASSWORD=\xff\xfe\n")

    def _so_cresce(self, texto: str) -> tuple[int, str, str]:
        """Corre sobre `texto` e exige que o que la estava fique. Devolve o acrescento."""
        self.env.write_bytes(texto.encode("utf-8"))
        codigo, saida = self.correr()
        depois = self.env.read_bytes().decode("utf-8")
        self.assertTrue(depois.startswith(texto))
        return codigo, saida, depois[len(texto):]

    def test_uma_repetida_com_uma_cheia_nao_se_acrescenta_e_e_nomeada(self):
        for texto in ("POSTGRES_PASSWORD=do-volume\nPOSTGRES_PASSWORD=\n",
                      "POSTGRES_PASSWORD=\nPOSTGRES_PASSWORD=do-volume\nPOSTGRES_PASSWORD=outra\n"):
            with self.subTest(texto):
                codigo, saida, novo = self._so_cresce(texto)
                self.assertEqual(codigo, 1)
                self.assertNotIn("POSTGRES_PASSWORD=", novo)
                self.assertIn("POSTGRES_PASSWORD: esta mais do que uma vez", saida)

    def test_o_que_o_compose_le_como_presente_nao_se_acrescenta(self):
        for texto in ("\ufeffPOSTGRES_PASSWORD=do-volume\n", "POSTGRES_PASSWORD: do-volume\n",
                      "export POSTGRES_PASSWORD='do-volume'\n"):
            with self.subTest(texto):
                codigo, saida, novo = self._so_cresce(texto)
                self.assertEqual(codigo, 0, saida)
                self.assertNotIn("POSTGRES_PASSWORD", novo)

    def test_uma_linha_que_nao_se_segue_deixa_o_ficheiro_como_esta(self):
        for texto in ('X="em varias\nPOSTGRES_PASSWORD=\nlinhas"\n', "SEM_VALOR\n", "X='a' b\n"):
            with self.subTest(texto):
                codigo, saida, novo = self._so_cresce(texto)
                self.assertEqual((codigo, novo), (2, ""))
                self.assertRegex(saida, r"linha 1: ")

    def test_o_fim_de_linha_unicode_nao_e_fim_de_linha(self):
        codigo, _, novo = self._so_cresce("X=ab\u2028POSTGRES_PASSWORD=\n")
        self.assertEqual(codigo, 0)
        self.assertIn("\nPOSTGRES_PASSWORD=", novo)

    def test_so_leitura_falha_sem_deixar_nada(self):
        self.env.write_text("POSTGRES_USER=kamba\n", encoding="utf-8", newline="\n")
        os.chmod(self.env, stat.S_IREAD)
        self.addCleanup(os.chmod, self.env, stat.S_IREAD | stat.S_IWRITE)
        if os.access(self.env, os.W_OK):
            self.skipTest("quem corre escreve num ficheiro so de leitura (root)")
        codigo, _ = self.correr()
        self.assertEqual(codigo, 2)
        self.assertEqual(sorted(p.name for p in self.raiz.iterdir()), [".env", ".env.example"])
        self.assertEqual(self.env.read_bytes(), b"POSTGRES_USER=kamba\n")

    def test_a_senha_do_volume_avisa_sempre_que_se_escreve(self):
        self.assertIn("make nuke", self.correr()[1])
        self.assertNotIn("make nuke", self.correr()[1])
        self.env.write_text(
            re.sub(r"(?m)^POSTGRES_PASSWORD=.*\n", "", self.env.read_text(encoding="utf-8")),
            encoding="utf-8", newline="\n",
        )
        codigo, saida = self.correr()
        self.assertEqual(codigo, 0)
        self.assertIn("a POSTGRES_PASSWORD e nova", saida)

    def test_a_base_que_falta_e_a_do_postgres_db(self):
        codigo, saida, _ = self._so_cresce("POSTGRES_DB=minha_base\n")
        self.assertEqual(codigo, 0, saida)
        self.assertEqual(self.valores()["KAMBA_DB_NAME"], "minha_base")
        codigo, saida, _ = self._so_cresce("POSTGRES_DB=minha_base\nKAMBA_DB_NAME=outra\n")
        self.assertEqual(codigo, 1)
        self.assertIn("KAMBA_DB_NAME: nao e a base do POSTGRES_DB", saida)


class TestFormas(unittest.TestCase):
    CHAVE = "A" * 43 + "="

    def test_o_que_cada_forma_recusa(self):
        casos = {
            gerar.VERSIONADA: [
                self.CHAVE, f":{self.CHAVE}", f"V1:{self.CHAVE}", f"actual:{self.CHAVE}",
                "dev1:", "dev1:QUJD", "dev1:nao-e-base64", f"dev1:{self.CHAVE[:-1]}",
            ],
            gerar.BASE64_32: ["", "QUJD", f"dev1:{self.CHAVE}", self.CHAVE + "\n", "A" * 44],
            gerar.SENHA: ["", "com@arroba", "com:dois", "com/barra", "com espaco", "com%20"],
            gerar.OPACO: ["", "com espaco", "acentuação", "linha\n"],
            gerar.ENSAIO: ["", "ensaio-", "segredo", "ensaio-com espaco"],
            gerar.LONGA: ["", "a" * 31],
        }
        for (gera, confere), maus in casos.items():
            self.assertIsNone(confere(gera()))
            for mau in maus:
                with self.subTest(confere.__name__, mau=mau):
                    self.assertIsNotNone(confere(mau))
        self.assertIsNone(gerar.LONGA[1]("a" * 32))

    def test_o_que_o_compose_muda_nao_passa(self):
        nome = "KAMBA_SECRET_META_APP_SECRET"
        for texto in ("ensaio-$x", "ensaio-${OUTRA}", '"ensaio-$x"', '"ensaio-\\n"'):
            with self.subTest(texto):
                achados = gerar.conferir(gerar.linhas(f"{nome}={texto}\n"))
                self.assertEqual(len(achados), 1)
                self.assertIn("o compose muda", achados[0])
        self.assertEqual(gerar.conferir(gerar.linhas(f"{nome}='ensaio-$x'\n")), [])

    def test_o_anterior_com_o_kid_da_actual_e_nomeado(self):
        nome = "KAMBA_SECRET_SEGREDO_INTENTS"
        actual = f"{nome}=dev1:{self.CHAVE}\n"

        def conferir(anterior: str) -> list[str]:
            return gerar.conferir(gerar.linhas(f"{actual}{nome}_ANTERIOR={anterior}\n"))

        self.assertEqual(
            conferir(f"dev1:{self.CHAVE}"), [f"{nome}_ANTERIOR: tem o mesmo kid da versao actual"]
        )
        self.assertEqual(conferir(f"dev0:{self.CHAVE}"), [])
        self.assertEqual(conferir(""), [])

    def test_um_segredo_vazio_e_nomeado(self):
        self.assertEqual(
            gerar.conferir(gerar.linhas("KAMBA_SECRET_SEGREDO_INTENTS=\n")),
            ["KAMBA_SECRET_SEGREDO_INTENTS: esta vazia"],
        )

    def test_le_como_o_compose(self):
        self.assertEqual(
            gerar.ler("export A=1\nB='x # y' # z\nC=\"q\"\nD=v # nota\nE=v#w\n#F=1\nA=2\nG: g\nH= # c\r\n"),
            {"A": "2", "B": "x # y", "C": "q", "D": "v", "E": "v#w", "G": "g", "H": ""},
        )


if __name__ == "__main__":
    unittest.main()
