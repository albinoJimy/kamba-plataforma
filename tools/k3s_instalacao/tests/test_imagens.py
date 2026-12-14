"""O comando das imagens (KAM-271): a recusa, os digests e a segunda volta."""

from __future__ import annotations

import contextlib
import hashlib
import http.server
import io
import json
import os
import shutil
import ssl
import subprocess
import tarfile
import tempfile
import threading
import unittest
from email.message import Message
from pathlib import Path
from unittest import mock

from k3s_instalacao import imagens

RAIZ = Path(__file__).resolve().parents[3]


def _digest(conteudo: bytes) -> str:
    return "sha256:" + hashlib.sha256(conteudo).hexdigest()


def _pacote(destino: Path, *, plataforma_a_mais: bool = False, dentro_de_indice: bool = False) -> str:
    """Um pacote OCI minimo. Devolve o digest do manifesto."""
    camada, configuracao = b"camada " + destino.name.encode(), b"{}"
    manifesto = json.dumps({
        "config": {"digest": _digest(configuracao), "size": len(configuracao)},
        "layers": [{"digest": _digest(camada), "size": len(camada)}],
    }).encode()
    descritor = {"mediaType": imagens.MANIFESTO, "digest": _digest(manifesto), "size": len(manifesto),
                 "platform": {"os": "linux", "architecture": "amd64"}}
    descritores, partes = [descritor], [camada, configuracao, manifesto]
    if plataforma_a_mais:
        descritores.append({**descritor, "digest": _digest(b"arm"), "platform": {"os": "linux", "architecture": "arm64"}})
    if dentro_de_indice:
        indice = json.dumps({"manifests": descritores}).encode()
        partes.append(indice)
        descritores = [{"mediaType": imagens.INDICE, "digest": _digest(indice), "size": len(indice)}]
    with tarfile.open(destino, "w") as tar:
        for nome, conteudo in [("index.json", json.dumps({"manifests": descritores}).encode())] + [
            (f"blobs/sha256/{_digest(p)[7:]}", p) for p in partes
        ]:
            membro = tarfile.TarInfo(nome)
            membro.size = len(conteudo)
            tar.addfile(membro, io.BytesIO(conteudo))
    return _digest(manifesto)


class RegistoFalso(imagens.Registo):
    """Guarda por nome, e confere o digest do que recebe, como o verdadeiro."""

    def __init__(self) -> None:
        self.partes: dict[tuple[str, str], bytes] = {}
        self.manifestos: dict[tuple[str, str], bytes] = {}
        self.pedidos: list[tuple[str, str]] = []

    def _pedir(self, metodo: str, caminho: str, corpo=None, **_cabecalhos):
        self.pedidos.append((metodo, caminho))
        cabecalhos = Message()
        nome, _, resto = caminho.removeprefix("/v2/").partition("/manifests/" if "/manifests/" in caminho else "/blobs/")
        if "/manifests/" in caminho:
            if metodo == "PUT":
                self.manifestos[(nome, resto)] = corpo
            guardado = self.manifestos.get((nome, resto))
            if guardado is None:
                return 404, cabecalhos
            cabecalhos["Docker-Content-Digest"] = _digest(guardado)
            return (201 if metodo == "PUT" else 200), cabecalhos
        if metodo == "HEAD":
            return (200 if (nome, resto) in self.partes else 404), cabecalhos
        if metodo == "POST":
            cabecalhos["Location"] = f"https://outro.exemplo/v2/{nome}/blobs/uploads/1?estado=abc"
            return 202, cabecalhos
        conteudo = corpo.read()
        pedido = dict(p.split("=") for p in caminho.partition("?")[2].replace("%3A", ":").split("&"))
        if pedido.get("estado") != "abc" or pedido["digest"] != _digest(conteudo):
            return 400, cabecalhos
        self.partes[(nome, pedido["digest"])] = conteudo
        return 201, cabecalhos


class TestRecusa(unittest.TestCase):
    """Cada ambiente, pela opcao e pela variavel, antes do git, do docker e da rede."""

    def correr(self, opcao: list[str], variavel: str | None) -> tuple[int, str]:
        erro = io.StringIO()
        ambiente = {k: v for k, v in os.environ.items() if k != "KAMBA_ENV"}
        if variavel is not None:
            ambiente["KAMBA_ENV"] = variavel
        with (
            mock.patch.dict(os.environ, ambiente, clear=True),
            mock.patch.object(imagens.subprocess, "run", side_effect=AssertionError("correu um comando")),
            mock.patch.object(imagens, "contexto_tls", side_effect=AssertionError("leu a juncao")),
            mock.patch.object(imagens.http.client, "HTTPSConnection", side_effect=AssertionError("abriu ligacao")),
            contextlib.redirect_stderr(erro),
        ):
            codigo = imagens.main(["imagens", *opcao, "--ligar", "x:1", "--juncao", "/x"])
        return codigo, erro.getvalue()

    def test_pela_opcao(self) -> None:
        for outro in ("prod", "dev", "", "Staging"):
            with self.subTest(outro):
                codigo, erro = self.correr(["--ambiente", outro], "staging")
                self.assertEqual(codigo, 3)
                self.assertIn(f"'{outro or 'vazio'}' (--ambiente)", erro)

    def test_sem_opcao(self) -> None:
        self.assertEqual(self.correr([], "staging")[0], 3)

    def test_pela_variavel(self) -> None:
        for outro in ("prod", "dev", ""):
            with self.subTest(outro):
                codigo, erro = self.correr(["--ambiente", "staging"], outro)
                self.assertEqual(codigo, 3)
                self.assertIn(f"'{outro or 'vazio'}' (KAMBA_ENV)", erro)

    def test_staging_passa_a_recusa(self) -> None:
        for variavel in (None, "staging"):
            with self.subTest(variavel), self.assertRaisesRegex(AssertionError, "leu a juncao"):
                self.correr(["--ambiente", "staging"], variavel)


class TestPacote(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pacote = Path(pasta.name) / "i.tar"

    def test_envia_as_partes_e_da_o_digest_do_manifesto(self) -> None:
        for formas in ({}, {"plataforma_a_mais": True}, {"dentro_de_indice": True, "plataforma_a_mais": True}):
            with self.subTest(formas):
                esperado, registo = _pacote(self.pacote, **formas), RegistoFalso()
                self.assertEqual(registo.enviar("kamba/x", "arvore-1", self.pacote), esperado)
                self.assertEqual(len(registo.partes), 2)
                self.assertEqual(registo.digest("kamba/x", "arvore-1"), esperado)

    def test_nao_reenvia_a_parte_que_la_esta(self) -> None:
        _pacote(self.pacote)
        registo = RegistoFalso()
        registo.enviar("kamba/x", "a", self.pacote)
        registo.pedidos.clear()
        registo.enviar("kamba/x", "b", self.pacote)
        self.assertNotIn("POST", {metodo for metodo, _ in registo.pedidos})

    def test_recusa_o_registo_que_muda_o_digest(self) -> None:
        _pacote(self.pacote)

        class Mentiroso(RegistoFalso):
            def _pedir(self, metodo, caminho, corpo=None, **c):
                estado, cabecalhos = super()._pedir(metodo, caminho, corpo, **c)
                if metodo == "PUT" and "/manifests/" in caminho:
                    cabecalhos.replace_header("Docker-Content-Digest", "sha256:" + "0" * 64)
                return estado, cabecalhos

        with self.assertRaises(imagens.RegistoError):
            Mentiroso().enviar("kamba/x", "a", self.pacote)

    def test_recusa_o_que_o_registo_nao_aceitou(self) -> None:
        _pacote(self.pacote)
        for metodo, parte in (("POST", "/uploads/"), ("PUT", "/uploads/"), ("PUT", "/manifests/")):

            class Recusa(RegistoFalso):
                def _pedir(self, m, caminho, corpo=None, _metodo=metodo, _parte=parte, **c):
                    estado, cabecalhos = super()._pedir(m, caminho, corpo, **c)
                    return (500 if m == _metodo and _parte in caminho else estado), cabecalhos

            with self.subTest(metodo=metodo, parte=parte), self.assertRaises(imagens.RegistoError):
                Recusa().enviar("kamba/x", "a", self.pacote)

    def test_um_digest_com_outra_forma_nao_passa(self) -> None:
        class SemDigest(RegistoFalso):
            def _pedir(self, metodo, caminho, corpo=None, **c):
                return 200, Message()

        with self.assertRaises(imagens.RegistoError):
            SemDigest().digest("kamba/x", "a")


class TestConstruir(unittest.TestCase):
    def test_o_comando(self) -> None:
        with mock.patch.object(imagens.subprocess, "run") as correr:
            imagens.construir(Path("c"), "services/gwy/Dockerfile", "abc", Path("d.tar"))
        comando = correr.call_args.args[0]
        self.assertTrue(correr.call_args.kwargs["check"])
        for pedaco in ("--platform linux/amd64", "--provenance=false", "--sbom=false",
                       "--build-arg KAMBA_COMMIT_SHA=abc", f"-f {Path('c') / 'services/gwy/Dockerfile'}",
                       "--output type=oci,dest=d.tar"):
            self.assertIn(pedaco, " ".join(comando))


@unittest.skipUnless(shutil.which("openssl"), "precisa do openssl para fazer certificados")
class TestTls(unittest.TestCase):
    """A ligacao prova o nome do registo, pela CA da juncao, e mostra o certificado de cliente."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._pasta = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._pasta.cleanup)
        cls.pasta = Path(cls._pasta.name)

        def openssl(*argumentos: str) -> None:
            subprocess.run(
                ["openssl", *argumentos], check=True, capture_output=True, cwd=cls.pasta,
                env={**os.environ, "MSYS_NO_PATHCONV": "1"},
            )

        for ca in ("ca", "outra"):
            openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{ca}.key", "-out", f"{ca}.crt",
                    "-days", "2", "-subj", "/CN=ca", "-addext", "keyUsage=critical,keyCertSign")
        cls.openssl = staticmethod(openssl)
        for nome, ca, san in (("certo", "ca", imagens.NOME_TLS), ("nome", "ca", "outro.kamba.internal"),
                              ("ca-errada", "outra", imagens.NOME_TLS), ("cliente", "ca", "no"),
                              ("alheio", "outra", "no")):
            (cls.pasta / "ext").write_text(
                f"subjectAltName=DNS:{san}\nauthorityKeyIdentifier=keyid,issuer\nsubjectKeyIdentifier=hash\n",
                encoding="utf-8",
            )
            openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{nome}.key", "-out", f"{nome}.csr", "-subj", "/CN=x")
            openssl("x509", "-req", "-in", f"{nome}.csr", "-CA", f"{ca}.crt", "-CAkey", f"{ca}.key", "-CAcreateserial",
                    "-days", "2", "-extfile", "ext", "-out", f"{nome}.crt")

    def pedir(self, servidor: str, cliente: str = "cliente"):
        juncao = self.pasta / f"j-{servidor}-{cliente}"
        juncao.mkdir()
        shutil.copy(self.pasta / "ca.crt", juncao / "ca.crt")
        for extensao in ("crt", "key"):
            shutil.copy(self.pasta / f"{cliente}.{extensao}", juncao / f"cliente.{extensao}")

        class Responde(http.server.BaseHTTPRequestHandler):
            def do_HEAD(self) -> None:
                self.send_response(404)
                self.end_headers()

            def log_message(self, *_: object) -> None:
                pass

        contexto = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=str(self.pasta / "ca.crt"))
        contexto.load_cert_chain(str(self.pasta / f"{servidor}.crt"), str(self.pasta / f"{servidor}.key"))
        contexto.verify_mode = ssl.CERT_REQUIRED

        class Servidor(http.server.ThreadingHTTPServer):
            def handle_error(self, *_: object) -> None:
                pass

        with Servidor(("127.0.0.1", 0), Responde) as servico:
            servico.socket = contexto.wrap_socket(servico.socket, server_side=True)
            threading.Thread(target=servico.serve_forever, daemon=True).start()
            try:
                registo = imagens.Registo(f"127.0.0.1:{servico.server_address[1]}", imagens.contexto_tls(juncao))
                return registo.digest("kamba/x", "a")
            finally:
                servico.shutdown()

    def test_o_caso_certo(self) -> None:
        self.assertIsNone(self.pedir("certo"))

    def test_o_modo_estrito_vale_em_qualquer_python(self) -> None:
        """Sem o identificador da chave de quem assina, recusa-se, como o Python 3.13 recusa."""
        # O OpenSSL 3 junta-o sozinho; o 1.1.1 do primeiro servidor nao o juntava.
        (self.pasta / "ext").write_text(
            f"subjectAltName=DNS:{imagens.NOME_TLS}\nauthorityKeyIdentifier=none\nsubjectKeyIdentifier=none\n",
            encoding="utf-8",
        )
        self.openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "sem-aki.key", "-out", "sem-aki.csr",
                     "-subj", "/CN=x")
        self.openssl("x509", "-req", "-in", "sem-aki.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial",
                     "-days", "2", "-extfile", "ext", "-out", "sem-aki.crt")
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.pedir("sem-aki")

    def test_recusa_outro_nome(self) -> None:
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.pedir("nome")

    def test_recusa_outra_ca(self) -> None:
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.pedir("ca-errada")

    def test_o_servidor_recusa_outro_cliente(self) -> None:
        with self.assertRaises(OSError):
            self.pedir("certo", "alheio")


class TestPublicar(unittest.TestCase):
    """Um repositorio de verdade, com um registo e um construtor falsos."""

    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.raiz = Path(pasta.name)
        compose = self.raiz / imagens.COMPOSE
        compose.parent.mkdir(parents=True)
        compose.write_text("services:\n  a:\n    build:\n      dockerfile: services/gwy/Dockerfile\n", encoding="utf-8")
        (self.raiz / "db").mkdir()
        (self.raiz / "db" / "Dockerfile").write_text("x", encoding="utf-8")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "um")
        self.construidos: list[str] = []
        self.visto: list[bool] = []

    def git(self, *argumentos: str) -> None:
        subprocess.run(
            ["git", "-C", str(self.raiz), "-c", "user.name=x", "-c", "user.email=x@x.test",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *argumentos],
            check=True, capture_output=True,
        )

    def construir(self, contexto: Path, dockerfile: str, sha: str, destino: Path) -> None:
        self.construidos.append(dockerfile)
        self.visto.append((contexto / "por-versionar").exists())
        self.assertTrue((contexto / "db" / "Dockerfile").is_file())
        self.assertTrue((contexto / imagens.COMPOSE).is_file())
        self.assertRegex(sha, r"^[0-9a-f]{40}$")
        destino.parent.mkdir(exist_ok=True)
        _pacote(destino)

    def publicar(self, registo: imagens.Registo) -> dict[str, str]:
        with contextlib.redirect_stdout(io.StringIO()):
            lidos = imagens.publicar(self.raiz, registo, self.construir)
        # KAM-349: o commit escrito e o mesmo com que se construiu, sem segunda leitura do HEAD.
        self.assertEqual(lidos.pop("commit"), imagens.arvore(self.raiz)[1])
        return lidos

    def test_a_segunda_volta_da_os_mesmos_e_nao_constroi(self) -> None:
        registo = RegistoFalso()
        primeira = self.publicar(registo)
        self.assertEqual(sorted(primeira), ["db/Dockerfile", "services/gwy/Dockerfile"])
        for valor in primeira.values():
            self.assertRegex(valor, r"^registo\.kamba\.internal:5000/kamba/\w+@sha256:[0-9a-f]{64}$")
        self.assertEqual(self.publicar(registo), primeira)
        self.assertEqual(len(self.construidos), 2)

    def test_um_commit_com_a_mesma_arvore_nao_reconstroi(self) -> None:
        registo = RegistoFalso()
        primeira = self.publicar(registo)
        self.git("commit", "-q", "--allow-empty", "-m", "dois")
        self.assertEqual(self.publicar(registo), primeira)
        self.assertEqual(len(self.construidos), 2)

    def test_outra_arvore_constroi(self) -> None:
        registo = RegistoFalso()
        self.publicar(registo)
        (self.raiz / "novo").write_text("x", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "dois")
        self.publicar(registo)
        self.assertEqual(len(self.construidos), 4)

    def test_constroi_o_commit_e_nao_a_pasta(self) -> None:
        (self.raiz / "por-versionar").write_text("x", encoding="utf-8")
        self.publicar(RegistoFalso())
        self.assertEqual(self.visto, [False, False])

    def test_o_comando_escreve_o_que_publicou(self) -> None:
        (self.raiz / imagens.SAIDA).parent.mkdir(parents=True)
        ambiente = {k: v for k, v in os.environ.items() if k != "KAMBA_ENV"}
        with (
            mock.patch.dict(os.environ, ambiente, clear=True),
            mock.patch.object(imagens, "contexto_tls"),
            mock.patch.object(imagens, "publicar", return_value={"db/Dockerfile": "x", "commit": "c" * 40}),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            codigo = imagens.main(
                ["imagens", "--ambiente", "staging", "--ligar", "x:1", "--juncao", "/x", "--raiz", str(self.raiz)])
        self.assertEqual(codigo, 0)
        # KAM-349: com o commit de que sao, que o `aplicar` confere contra a principal.
        self.assertEqual(
            json.loads((self.raiz / imagens.SAIDA).read_text(encoding="utf-8")),
            {"db/Dockerfile": "x", "commit": "c" * 40})

    def test_escreve_o_ficheiro_dos_digests(self) -> None:
        (self.raiz / imagens.SAIDA).parent.mkdir(parents=True)
        imagens.escrever(self.raiz, {"b": "2", "a": "1"})
        self.assertEqual(json.loads((self.raiz / imagens.SAIDA).read_text(encoding="utf-8")), {"a": "1", "b": "2"})


class TestRepositorio(unittest.TestCase):
    def test_as_imagens_do_staging_mais_a_da_base(self) -> None:
        lidos = imagens.dockerfiles(RAIZ)
        self.assertIn("db/Dockerfile", lidos)
        self.assertIn("services/worker-canal/Dockerfile", lidos)
        for dockerfile in lidos:
            self.assertTrue((RAIZ / dockerfile).is_file(), dockerfile)
        nomes = [imagens.nome_da_imagem(d) for d in lidos]
        self.assertEqual(len(nomes), len(set(nomes)))

    def test_o_ficheiro_dos_digests_nao_se_versiona(self) -> None:
        ignorados = (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn(imagens.SAIDA, ignorados)


if __name__ == "__main__":
    unittest.main()
