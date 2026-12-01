"""A instalacao do k3s (KAM-271): a recusa do ambiente, as somas e o que nao se versiona.

A instalacao inteira ensaia-se em tres nos, fora do CI, pelo
`infra/k3s/instalacao/ensaio/ensaio.py`.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[3]
INSTALACAO = RAIZ / "infra" / "k3s" / "instalacao"
#: O que nao e `staging`, e o que a recusa tem de nomear.
OUTROS = {"prod": "prod", "dev": "dev", "": "vazio", "Staging": "Staging", "staging ": "staging ", "stagingx": "stagingx"}


def _obter():
    especificacao = importlib.util.spec_from_file_location("obter", INSTALACAO / "obter.py")
    modulo = importlib.util.module_from_spec(especificacao)
    especificacao.loader.exec_module(modulo)
    return modulo


@unittest.skipIf(os.name == "nt", "o `instalar.sh` corre em Linux; no Windows corre-se em contentor")
class TestRecusa(unittest.TestCase):
    """Cada ambiente recusado em cada um dos tres sitios, antes de qualquer comando."""

    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        self.registo = self.pasta / "chamados"
        falsos = self.pasta / "bin"
        falsos.mkdir()
        for nome in ("ip", "nft", "ss", "openssl", "sha256sum", "systemctl", "mkdir", "mktemp", "id", "uname"):
            falso = falsos / nome
            falso.write_text(f"#!/bin/sh\necho {nome} >> {self.registo}\nexit 1\n", encoding="utf-8")
            falso.chmod(0o755)
        self.ambiente = {**os.environ, "PATH": f"{falsos}:{os.environ['PATH']}", "KAMBA_RAIZ_DE_ENSAIO": str(self.pasta)}

    def correr(self, opcao: str, config: str, marca: str | None = None) -> subprocess.CompletedProcess:
        ficheiro = self.pasta / "no.env"
        ficheiro.write_text(f"KAMBA_ENV={config}\n", encoding="utf-8")
        if marca is not None:
            (self.pasta / "etc" / "kamba").mkdir(parents=True, exist_ok=True)
            (self.pasta / "etc" / "kamba" / "ambiente").write_text(f"KAMBA_ENV={marca}\nOUTRA=1\n", encoding="utf-8")
        return subprocess.run(
            ["bash", str(INSTALACAO / "instalar.sh"), "--ambiente", opcao, "--config", str(ficheiro),
             "--artefactos", str(self.pasta)],
            capture_output=True, text=True, env=self.ambiente,
        )

    def recusou(self, feito: subprocess.CompletedProcess, nome: str) -> None:
        self.assertEqual(feito.returncode, 3, feito.stderr)
        self.assertIn(f"ambiente recusado: '{nome}'", feito.stderr)
        self.assertFalse(self.registo.exists(), "correu um comando antes de recusar")

    def test_pela_opcao(self) -> None:
        for outro, nome in OUTROS.items():
            with self.subTest(outro):
                self.recusou(self.correr(outro, "staging"), nome)

    def test_pela_configuracao(self) -> None:
        for outro, nome in OUTROS.items():
            with self.subTest(outro):
                self.recusou(self.correr("staging", outro), nome)

    def test_pela_marca_do_servidor(self) -> None:
        for outro, nome in OUTROS.items():
            with self.subTest(outro):
                self.recusou(self.correr("staging", "staging", outro), nome)

    def test_staging_nos_tres_passa_a_recusa(self) -> None:
        """O controlo: sem ele, um guiao que recusasse tudo passava os de cima."""
        for marca in (None, "staging"):
            with self.subTest(marca):
                feito = self.correr("staging", "staging", marca)
                self.assertEqual(feito.returncode, 4, feito.stderr)

    def test_configuracao_que_nao_se_executa(self) -> None:
        ficheiro = self.pasta / "no.env"
        for linha in ("KAMBA_ENV=staging; touch x", "OUTRA=1", "KAMBA_ENV=staging\nKAMBA_ENV=staging", "sem igual"):
            with self.subTest(linha):
                ficheiro.write_text(linha + "\n", encoding="utf-8")
                feito = subprocess.run(
                    ["bash", str(INSTALACAO / "instalar.sh"), "--ambiente", "staging", "--config", str(ficheiro),
                     "--artefactos", "."],
                    capture_output=True, text=True, env=self.ambiente, cwd=self.pasta,
                )
                self.assertIn(feito.returncode, (2, 3), feito.stderr)
                self.assertFalse((self.pasta / "x").exists())


class _Corpo(io.BytesIO):
    status = 200


class TestObter(unittest.TestCase):
    """O que nao tem a soma fixada nao fica na pasta."""

    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        self.obter = _obter()
        self.pedidos: list[str] = []
        certa = hashlib.sha256(b"certo").hexdigest()
        self.fixadas = {"K3S_VERSAO": "v1+k3s1", "K3S_SHA256": certa, "K3S_IMAGENS_SHA256": certa}

    def abrir(self, conteudo: bytes):
        def responder(pedido):
            self.pedidos.append(pedido.full_url)
            inicio = pedido.get_header("Range")
            corpo = _Corpo(conteudo[int(inicio[6:-1]):] if inicio else conteudo)
            corpo.status = 206 if inicio else 200
            return corpo

        return responder

    def test_guarda_o_que_confere_e_nao_o_pede_outra_vez(self) -> None:
        self.assertEqual(len(self.obter.obter(self.pasta, self.fixadas, self.abrir(b"certo"))), 2)
        self.assertEqual(self.obter.obter(self.pasta, self.fixadas, self.abrir(b"certo")), [])
        self.assertEqual(len(self.pedidos), 2)
        self.assertIn("/v1%2Bk3s1/k3s", self.pedidos[0])

    def test_recusa_a_soma_divergente(self) -> None:
        with self.assertRaises(self.obter.SomaDivergenteError):
            self.obter.obter(self.pasta, self.fixadas, self.abrir(b"outro"))
        self.assertEqual(list(self.pasta.iterdir()), [])

    def test_continua_uma_descarga_a_meio(self) -> None:
        (self.pasta / "k3s.parcial").write_bytes(b"cer")
        self.assertEqual(len(self.obter.obter(self.pasta, self.fixadas, self.abrir(b"certo"))), 2)
        self.assertEqual((self.pasta / "k3s").read_bytes(), b"certo")

    def test_uma_metade_estragada_nao_passa(self) -> None:
        (self.pasta / "k3s.parcial").write_bytes(b"XXX")
        with self.assertRaises(self.obter.SomaDivergenteError):
            self.obter.obter(self.pasta, self.fixadas, self.abrir(b"certo"))
        self.assertEqual(list(self.pasta.iterdir()), [])

    def test_as_somas_versionadas_tem_forma_de_soma(self) -> None:
        fixadas = self.obter.versoes()
        self.assertRegex(fixadas["K3S_VERSAO"], r"^v\d+\.\d+\.\d+\+k3s\d+$")
        for chave in self.obter.ARTEFACTOS.values():
            self.assertRegex(fixadas[chave], r"^[0-9a-f]{64}$")


class TestOQueSeVersiona(unittest.TestCase):
    def textos(self) -> dict[str, str]:
        return {
            str(f.relative_to(RAIZ)): f.read_text(encoding="utf-8")
            for f in sorted((RAIZ / "infra" / "k3s" / "instalacao").rglob("*"))
            if f.is_file() and "__pycache__" not in f.parts
        }

    def test_todas_as_imagens_por_digest(self) -> None:
        """Inclui a do Pod auxiliar dos discos, que vai num ConfigMap e o `supply_chain` nao le."""
        vistas = 0
        for nome, texto in self.textos().items():
            if not nome.endswith(".yaml"):
                continue
            for imagem in re.findall(r"^\s*(?:- )?image:\s*(\S+)\s*$", texto, flags=re.M):
                vistas += 1
                self.assertRegex(imagem, r":[\w.-]+@sha256:[0-9a-f]{64}$", nome)
        self.assertGreaterEqual(vistas, 6)

    def test_a_imagem_do_pod_auxiliar_esta_no_inventario(self) -> None:
        texto = (INSTALACAO / "manifestos" / "discos.yaml").read_text(encoding="utf-8")
        digest = re.search(r"python:\S+@(sha256:[0-9a-f]{64})", texto).group(1)
        self.assertIn(digest, (RAIZ / "ci" / "supply-chain" / "imagens.yaml").read_text(encoding="utf-8"))

    def test_nenhum_endereco_na_instalacao(self) -> None:
        # `0.0.0.0`, o laco local e a rede de documentacao do ensaio nao sao de ninguem.
        permitidos = {"0.0.0.0", "127.0.0.1", "192.0.2.9"}
        for nome, texto in self.textos().items():
            vistos = set(re.findall(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])", texto))
            self.assertLessEqual(vistos, permitidos, nome)

    def test_a_configuracao_de_exemplo_nao_traz_valores(self) -> None:
        linhas = (INSTALACAO / "no.env.exemplo").read_text(encoding="utf-8").splitlines()
        com_valor = {li for li in linhas if "=" in li and not li.startswith("#") and not li.endswith("=")}
        self.assertEqual(com_valor, {"KAMBA_ENV=staging", "KAMBA_ENTRADA=nao"})

    def test_os_componentes_que_se_desligam(self) -> None:
        texto = (INSTALACAO / "instalar.sh").read_text(encoding="utf-8")
        desligados = re.search(r"^disable:\n((?:  - .+\n)+)", texto, flags=re.M).group(1)
        self.assertEqual(
            set(re.findall(r"- (\S+)", desligados)), {"traefik", "servicelb", "metrics-server", "local-storage"}
        )

    def test_so_uma_porta_publica_em_todos_os_enderecos(self) -> None:
        """Um `hostPort` sem `hostIP` so pode ser o 443 da entrada."""
        for manifesto in sorted((INSTALACAO / "manifestos").glob("*.yaml")):
            texto = manifesto.read_text(encoding="utf-8")
            for porta, resto in re.findall(r"hostPort: (\d+)\n(.*)\n", texto):
                if "hostIP" not in resto:
                    self.assertEqual((manifesto.name, porta), ("entrada.yaml", "443"))
            self.assertNotRegex(texto, r"hostNetwork|NodePort|LoadBalancer|privileged: true")


class TestProdNaoUsaOK3s(unittest.TestCase):
    """O compose de `prod`, e o que ele monta, nao nomeia nada de `infra/k3s`."""

    COMPOSE = RAIZ / "infra" / "compose" / "docker-compose.prod.yml"

    @staticmethod
    def refere(texto: str) -> bool:
        return re.search(r"(?<![\w-])k3s(?![\w-])", texto) is not None

    def test_o_compose_e_os_ficheiros_dele(self) -> None:
        texto = self.COMPOSE.read_text(encoding="utf-8")
        self.assertFalse(self.refere(texto))
        montados = re.findall(r"^\s+- (\.{1,2}/[^:]+):", texto, flags=re.M)
        self.assertGreater(len(montados), 3)
        for montado in montados:
            caminho = (self.COMPOSE.parent / montado).resolve()
            self.assertNotIn("k3s", caminho.parts)
            if caminho.is_file():
                self.assertFalse(self.refere(caminho.read_text(encoding="utf-8", errors="replace")), montado)

    def test_canario(self) -> None:
        texto = self.COMPOSE.read_text(encoding="utf-8")
        for linha in ("      - ../k3s/instalacao/manifestos/entrada.yaml:/x:ro", "  # ver infra/k3s/staging"):
            self.assertTrue(self.refere(texto + "\n" + linha + "\n"), linha)


if __name__ == "__main__":
    unittest.main()
