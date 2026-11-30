"""O gerador do `.env` de dev (KAM-264): o que escreve, o que nao altera, o que nomeia."""

from __future__ import annotations

import contextlib
import io
import re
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
        self.assertEqual(gerar.conferir(valores), [])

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
        codigo, saida = self.correr()
        self.assertEqual(codigo, 0, saida)
        texto = self.env.read_bytes().decode("utf-8")
        self.assertTrue(texto.startswith("# meu\r\nPOSTGRES_PASSWORD=uma-senha-minha\r\n"))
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
        codigo, _ = self.correr()
        self.assertEqual(codigo, 2)
        self.assertEqual(self.env.read_bytes(), b"POSTGRES_PASSWORD=\xff\xfe\n")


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

    def test_o_anterior_com_o_kid_da_actual_e_nomeado(self):
        valores = {
            "KAMBA_SECRET_SEGREDO_INTENTS": f"dev1:{self.CHAVE}",
            "KAMBA_SECRET_SEGREDO_INTENTS_ANTERIOR": f"dev1:{self.CHAVE}",
        }
        self.assertEqual(
            gerar.conferir(valores),
            ["KAMBA_SECRET_SEGREDO_INTENTS_ANTERIOR: tem o mesmo kid da versao actual"],
        )
        valores["KAMBA_SECRET_SEGREDO_INTENTS_ANTERIOR"] = f"dev0:{self.CHAVE}"
        self.assertEqual(gerar.conferir(valores), [])
        valores["KAMBA_SECRET_SEGREDO_INTENTS_ANTERIOR"] = ""
        self.assertEqual(gerar.conferir(valores), [])

    def test_le_como_o_compose(self):
        self.assertEqual(
            gerar.ler("export A=1\nB='x # y' # z\nC=\"q\"\nD=v # nota\nE=v#w\n#F=1\nA=2\n"),
            {"A": "2", "B": "x # y", "C": "q", "D": "v", "E": "v#w"},
        )


if __name__ == "__main__":
    unittest.main()
