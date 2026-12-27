"""O conversor de documentos (KAM-531): o que se abre, o que se recusa, e o que o processo filho nao consegue fazer."""

from __future__ import annotations

import asyncio
import io
import json
import re
import shutil
import struct
import subprocess
import sys
import textwrap
import unittest
import zlib

from PIL import Image, ImageDraw
from starlette.testclient import TestClient

from kamba_agr.conversor import __main__ as conversor
from kamba_agr.conversor import filho


def imagem(largura: int = 1200, altura: int = 800) -> Image.Image:
    feita = Image.new("RGB", (largura, altura), "white")
    ImageDraw.Draw(feita).rectangle((0, 0, largura // 2, altura // 4), fill="black")
    return feita


def em(formato: str, feita: Image.Image | None = None, **opcoes) -> bytes:
    saida = io.BytesIO()
    (feita or imagem()).save(saida, formato, **opcoes)
    return saida.getvalue()


def pdf(paginas: int, **opcoes) -> bytes:
    return em("PDF", save_all=True, append_images=[imagem() for _ in range(paginas - 1)], **opcoes)


def pdf_com_imagem_gigante(lado: int) -> bytes:
    """Um PDF de poucos KB com uma imagem que, aberta, pede `lado`x`lado`x3 octetos."""
    compressor, partes = zlib.compressobj(9), []
    for _ in range(lado):
        partes.append(compressor.compress(b"\0" * (lado * 3)))
    dados = b"".join(partes) + compressor.flush()
    desenho = b"q 595 0 0 842 0 0 cm /I Do Q"
    objectos = [
        b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</XObject<</I 5 0 R>>>>>>",
        b"<</Length %d>>stream\n%s\nendstream" % (len(desenho), desenho),
        b"<</Type/XObject/Subtype/Image/Width %d/Height %d/BitsPerComponent 8/ColorSpace/DeviceRGB/Filter/FlateDecode"
        b"/Length %d>>stream\n%s\nendstream" % (lado, lado, len(dados), dados),
    ]
    corpo, onde = b"%PDF-1.7\n", []
    for numero, objecto in enumerate(objectos, 1):
        onde.append(len(corpo))
        corpo += b"%d 0 obj\n%s\nendobj\n" % (numero, objecto)
    tabela = len(corpo)
    corpo += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in onde)
    return corpo + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % tabela


def ler(corpo: bytes) -> tuple[list[dict], list[str], bytes]:
    [tamanho] = struct.unpack(">I", corpo[:4])
    cabecalho = json.loads(corpo[4:4 + tamanho])
    return cabecalho["paginas"], cabecalho["software"], corpo[4 + tamanho:]


class _Registo:
    def __init__(self) -> None:
        self.linhas: list[dict] = []

    def _anotar(self, **campos) -> None:
        self.linhas.append(campos)

    info = warn = error = _anotar


class TestConversor(unittest.TestCase):
    def setUp(self) -> None:
        self.registo = _Registo()
        self.cliente = TestClient(conversor.criar_app(self.registo))

    def pedir(self, dados: bytes, formato: str, maximo: int = 3):
        return self.cliente.post(f"/paginas?formato={formato}&maximo={maximo}", content=dados)

    def test_os_tres_formatos_dao_paginas_cinzentas(self) -> None:
        for formato, dados, quantas in (("pdf", pdf(3), 3), ("jpeg", em("JPEG"), 1), ("png", em("PNG"), 1)):
            with self.subTest(formato=formato):
                resposta = self.pedir(dados, formato)
                self.assertEqual(resposta.status_code, 200)
                paginas, _, pixeis = ler(resposta.content)
                self.assertEqual(len(paginas), quantas)
                self.assertEqual(len(pixeis), sum(p["largura"] * p["altura"] for p in paginas))
                self.assertLess(pixeis[0], 40)
                self.assertGreater(pixeis[paginas[0]["largura"] - 1], 215)

    def test_uma_fotografia_de_telemovel_fica_direita_e_mais_pequena(self) -> None:
        exif = Image.Exif()
        exif[274] = 6  # tirada com o telefone ao alto
        exif[305] = "Adobe Photoshop 25"
        resposta = self.pedir(em("JPEG", imagem(4000, 3000), exif=exif), "jpeg")
        [pagina], software, _ = ler(resposta.content)
        self.assertEqual((pagina["largura"], pagina["altura"]), (2250, filho.LADO_MAXIMO))
        self.assertEqual(software, ["Adobe Photoshop 25"])

    def test_o_programa_que_fez_um_pdf_chega_as_regras(self) -> None:
        self.assertIn("Canva", ler(self.pedir(pdf(1, creator="Canva"), "pdf").content)[1])

    def test_paginas_a_mais_e_ficheiros_que_nao_se_abrem(self) -> None:
        self.assertEqual(self.pedir(pdf(3), "pdf").status_code, 200)
        self.assertEqual(self.pedir(pdf(4), "pdf").json(), {"erro": "paginas"})
        inteiro = em("JPEG")
        for formato, dados in (("pdf", b"%PDF-1.7 nada"), ("jpeg", inteiro[: len(inteiro) // 2]), ("jpeg", em("PNG")),
                               ("png", em("JPEG")), ("pdf", b"")):
            with self.subTest(formato=formato, dados=dados[:12]):
                resposta = self.pedir(dados, formato)
                self.assertEqual((resposta.status_code, resposta.json()), (422, {"erro": "formato"}))
        for consulta in ("formato=gif&maximo=3", "formato=pdf&maximo=0", "formato=pdf&maximo=99", "formato=pdf"):
            with self.subTest(consulta=consulta):
                self.assertEqual(self.cliente.post(f"/paginas?{consulta}", content=b"x").status_code, 400)
        self.assertEqual(self.pedir(b"\0" * (conversor.ENTRADA_MAXIMA + 1), "pdf").status_code, 413)

    def test_uma_imagem_com_pixeis_a_mais_recusa_antes_de_a_abrir(self) -> None:
        lado = int(filho.PIXEIS_MAXIMOS ** 0.5) + 1
        self.assertEqual(self.pedir(em("PNG", Image.new("L", (lado, lado))), "png").status_code, 422)

    def test_um_pdf_que_gasta_a_memoria_nao_para_o_seguinte(self) -> None:
        bomba = pdf_com_imagem_gigante(20_000)  # 1,2 GB depois de aberta
        self.assertLess(len(bomba), 2 * 1024 * 1024)
        # O leitor pode recusar o ficheiro ou desenhar a pagina sem a imagem. O que conta e que o processo fica
        # dentro do limite, e que o pedido seguinte passa.
        self.assertIn(self.pedir(bomba, "pdf").status_code, (200, 422))
        self.assertEqual(self.pedir(pdf(1), "pdf").status_code, 200)

    def test_um_ficheiro_que_nao_acaba_perde_a_vez(self) -> None:
        codigo, lido = asyncio.run(conversor.correr(("paginas", "pdf", "3"), pdf(3), segundos=0.01))
        self.assertEqual((codigo, lido), (-9, b""))

    def test_o_registo_so_diz_o_desfecho(self) -> None:
        self.pedir(b"%PDF-1.7 RITA MANUEL 005417623LA041", "pdf")
        self.assertEqual(self.registo.linhas, [{"outcome": "rejected", "error_code": "documento_invalido"}])

    def test_sem_isolamento_nao_se_le_nada(self) -> None:
        antes = conversor.correr

        async def sem_fecho(*_):
            return filho.SAIDA_SEM_FECHO, b""

        conversor.correr = sem_fecho
        self.addCleanup(setattr, conversor, "correr", antes)
        self.assertEqual(self.pedir(pdf(1), "pdf").status_code, 503)

    @unittest.skipUnless(shutil.which("tesseract"), "o tesseract vive na imagem do AGR")
    def test_o_tesseract_le_a_pagina_com_o_mesmo_fecho(self) -> None:
        from PIL import ImageFont

        folha = Image.new("L", (1200, 200), "white")
        ImageDraw.Draw(folha).text((40, 60), "NIF 5417", fill="black", font=ImageFont.load_default(80))
        resposta = self.cliente.post("/tsv", content=em("PNG", folha))
        self.assertEqual(resposta.status_code, 200)
        self.assertRegex(resposta.text, r"\t5417")

    def test_a_sonda(self) -> None:
        self.assertEqual(self.cliente.get("/healthz").json()["status"], "ok")


class TestFecho(unittest.TestCase):
    """O que o processo que le o ficheiro ja nao consegue fazer, tentado de dentro dele."""

    def dentro(self, codigo: str, *, com_programa: bool = False) -> str:
        texto = textwrap.dedent(f"""
            import runpy, os, socket, subprocess
            filho = runpy.run_path({str(conversor.FILHO)!r})
            filho['fechar'](com_programa={com_programa})
            try:
                {codigo}
            except BaseException as erro:
                os.write(1, type(erro).__name__.encode())
            else:
                os.write(1, b'passou')
            os._exit(0)
        """)
        feito = subprocess.run([sys.executable, "-c", texto], capture_output=True, timeout=30)
        return feito.stdout.decode()

    def test_sem_rede_sem_processos_e_sem_escrita(self) -> None:
        for codigo in ("socket.socket()", "socket.socketpair()", "os.fork()", "subprocess.run(['/bin/true'])",
                       "os.execv('/bin/true', ['true'])", "os.kill(os.getppid(), 15)"):
            with self.subTest(codigo=codigo):
                self.assertEqual(self.dentro(codigo), "PermissionError")
        # Escrever num ficheiro acaba com o processo (`SIGXFSZ`), ou da erro.
        self.assertNotEqual(self.dentro("f = open('/tmp/kam531', 'wb', 0); f.write(b'x')"), "passou")

    def test_a_memoria_tem_tecto(self) -> None:
        self.assertEqual(self.dentro(f"bytearray({filho.MEMORIA_MAXIMA})"), "MemoryError")

    def test_o_tesseract_tambem_nao_tem_rede(self) -> None:
        self.assertEqual(self.dentro("socket.socket()", com_programa=True), "PermissionError")

    def test_as_duas_arquitecturas_fecham_o_mesmo(self) -> None:
        self.assertEqual(set(filho._CHAMADAS), {"x86_64", "aarch64"})
        for numero, sempre, de_programa in filho._CHAMADAS.values():
            self.assertFalse(set(sempre) & set(de_programa))
            self.assertGreater(numero, 0xC0000000)

    def test_o_filho_nao_importa_nada_do_servico(self) -> None:
        texto = conversor.FILHO.read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"^\s*(?:from|import) (?:kamba|\.)", texto, re.M), [])


if __name__ == "__main__":
    unittest.main()
