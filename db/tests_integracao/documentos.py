"""As pecas de fora do ensaio dos documentos (KAM-531): os papeis ficticios, o antivirus, o armazenamento e o conversor.

O conversor e o verdadeiro (`python -m kamba_agr.conversor`). O antivirus fala o protocolo do `clamd` e o
armazenamento o do S3, porque o gate 5 nao baixa 1 GiB de assinaturas; os dois verdadeiros medem-se em `staging`.
**A leitura das letras e do `tesseract` onde ele existe.** O runner nao o tem (vive na imagem do AGR): ai, quem
responde ao `/tsv` e este ficheiro, com o texto do papel que mandou, e o resto do caminho e o mesmo.
"""

from __future__ import annotations

import io
import random
import re
import shutil
import socketserver
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-" + b"ANTIVIRUS-TEST-FILE!$H+H*"


#: O resumo visual do padrao de cada semente, e a tentativa que o deu: a mesma semente da sempre a mesma folha.
_PADROES: dict[int, tuple[int, int]] = {}
#: A regra `imagem_reutilizada` acende ate 6 bits de distancia (`hammingMaximo`); aqui fica folga para o JPEG.
AFASTADOS = 10


def _padrao_da(semente: int, pincel, folha) -> None:
    """Desenha o padrao da semente, longe do de todas as outras.

    Ao acaso, duas folhas ficavam a 6 bits ou menos umas 2 vezes em 100 000 pares (medido em 719 400), e a suite faz
    milhares de pares: o caso subia a prioridade 1, passava a pedir duas pessoas, e o ensaio falhava sem defeito.
    """
    from PIL import Image

    for tentativa in [_PADROES[semente][0]] if semente in _PADROES else range(1000):
        tons = random.Random(f"{semente}:{tentativa}")
        for y in range(7):
            for x in range(9):
                pincel.rectangle((x * 138, 700 + y * 150, x * 138 + 137, 849 + y * 150), fill=tons.choice((60, 120, 180, 240)))
        # So o padrao, sem as linhas de texto por cima: as que o texto muda nao contam para a distancia.
        meios = folha.crop((0, 657, folha.width, folha.height)).resize((9, 5), Image.Resampling.BOX).tobytes()
        resumo = sum(1 << (8 * y + x) for y in range(5) for x in range(8) if meios[9 * y + x] < meios[9 * y + x + 1])
        if semente in _PADROES or all((resumo ^ outro).bit_count() > AFASTADOS for _, outro in _PADROES.values()):
            _PADROES[semente] = (tentativa, resumo)
            return
    raise AssertionError("mil padroes, e nenhum longe dos que ja sairam")


def papel(linhas: list[str], semente: int, formato: str = "JPEG", paginas: int = 1) -> bytes:
    """Uma folha com `linhas` e um padrao proprio por baixo: a «fotografia», que da a cada uma o seu resumo visual."""
    from PIL import Image, ImageDraw, ImageFont

    folha = Image.new("L", (1240, 1754), 255)
    pincel = ImageDraw.Draw(folha)
    try:
        letra = ImageFont.truetype("DejaVuSans.ttf", 44)
    except OSError:
        letra = ImageFont.load_default(size=44)
    for i, linha in enumerate(linhas):
        pincel.text((90, 90 + 95 * i), linha, font=letra, fill=0)
    _padrao_da(semente, pincel, folha)
    saida = io.BytesIO()
    extra = {"save_all": True, "append_images": [folha] * (paginas - 1), "resolution": 150.0} if formato == "PDF" else {}
    folha.save(saida, formato, **extra)
    return saida.getvalue()


def digital(linhas: list[str], semente: int) -> bytes:
    """Um PDF com texto, como o que o banco manda: o mesmo modelo para toda a gente, e so as letras mudam."""
    texto = b"".join(b"(%s) Tj 0 -60 Td " % x.encode("ascii") for x in linhas)
    corpo = b"BT /F 30 Tf 60 780 Td " + texto + b"ET"
    return (b"%%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F 5 0 R>>>>>>endobj\n"
            b"4 0 obj<</Length %d>>stream\n%s\nendstream endobj\n5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n"
            b"6 0 obj<</Title(%d)>>endobj\ntrailer<</Root 1 0 R/Info 6 0 R/Size 7>>\n%%%%EOF\n" % (len(corpo), corpo, semente))


class Antivirus(socketserver.ThreadingTCPServer):
    """`zINSTREAM`, como o `clamd`: um ficheiro por ligacao, em pedacos com o tamanho a cabeca."""

    allow_reuse_address = True
    daemon_threads = True
    ligado = True

    def __init__(self, porta: int = 0) -> None:
        super().__init__(("127.0.0.1", porta), _LigacaoDoAntivirus)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def parar(self) -> int:
        """Fecha a porta, como um `clamd` que ainda nao arrancou: a ligacao e recusada. Devolve a porta, para voltar."""
        self.shutdown()
        self.server_close()
        return self.server_address[1]


class _LigacaoDoAntivirus(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        if not self.server.ligado:
            return
        pedido = b""
        while not pedido.endswith(b"\0"):
            pedido += self.rfile.read(1)
        if pedido == b"zVERSION\0":
            self.wfile.write(time.strftime("ClamAV 1.4.7/28210/%a %b %d %H:%M:%S %Y", time.gmtime(time.time() - 3600)).encode() + b"\0")
            return
        assert pedido == b"zINSTREAM\0"
        visto = b""
        while n := int.from_bytes(self.rfile.read(4), "big"):
            visto += self.rfile.read(n)
        self.wfile.write(b"stream: Eicar-Signature FOUND\0" if EICAR in visto else b"stream: OK\0")


class Armazenamento(ThreadingHTTPServer):
    """O que o `MotorS3` pede para um objecto pequeno: escrever, ler, perguntar e apagar. O resto e 501."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _PedidoDeArmazenamento)
        self.objectos: dict[str, tuple[bytes, dict[str, str]]] = {}
        threading.Thread(target=self.serve_forever, daemon=True).start()


class _PedidoDeArmazenamento(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_: object) -> None: ...

    def _dizer(self, codigo: int, corpo: bytes = b"", cabecalhos: dict[str, str] | None = None) -> None:
        self.send_response(codigo)
        for nome, valor in (cabecalhos or {}).items():
            self.send_header(nome, valor)
        self.send_header("content-length", str(len(corpo)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(corpo)

    def do_PUT(self) -> None:
        corpo = self.rfile.read(int(self.headers["content-length"]))
        if "?" in self.path:
            return self._dizer(501)
        guardar = {n.lower(): v for n, v in self.headers.items() if n.lower().startswith("x-amz-meta-") or n.lower() == "content-type"}
        self.server.objectos[self.path] = (corpo, guardar)
        self._dizer(200, cabecalhos={
            "etag": '"ensaio"',
            # KAM-566: o motor recusa uma escrita que o servidor nao diga ter cifrado.
            "x-amz-server-side-encryption": self.headers.get("x-amz-server-side-encryption", ""),
        })

    def do_GET(self) -> None:
        if "?" in self.path:
            return self._dizer(501)
        if self.path not in self.server.objectos:
            return self._dizer(404, b"<Error><Code>NoSuchKey</Code></Error>")
        self._dizer(200, *self.server.objectos[self.path])

    do_HEAD = do_GET

    def do_DELETE(self) -> None:
        self.server.objectos.pop(self.path, None)
        self._dizer(204)


class Leitor(ThreadingHTTPServer):
    """Entre o lote e o conversor verdadeiro. So existe para o `/tsv`: diz o texto dos nossos papeis.

    O `tesseract` da-lhes 0,6 a 0,95 de confianca conforme a semente, e a regra pede 0,90: a mesma loja aprovava-se
    sozinha umas vezes e outras nao. O leitor verdadeiro mede-se em `services/agr/tests/test_conversor.py`.
    """

    daemon_threads = True

    def __init__(self, conversor: int) -> None:
        super().__init__(("127.0.0.1", 0), _PedidoAoLeitor)
        self.conversor = conversor
        #: O texto de cada papel, pelo tom do primeiro bloco do padrao: e o que se sabe de uma pagina sem a ler.
        self.textos: list[tuple[bytes, list[str]]] = []
        threading.Thread(target=self.serve_forever, daemon=True).start()


def _padrao(png: bytes) -> bytes:
    from PIL import Image

    folha = Image.open(io.BytesIO(png)).convert("L")
    x, y = folha.width / 1240, folha.height / 1754
    return bytes(round(folha.getpixel((int((c * 138 + 69) * x), int((775 + l * 150) * y))) / 60) for l in range(7) for c in range(9))


def _tsv(linhas: list[str]) -> bytes:
    cabeca = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
    palavras = [f"5\t1\t1\t1\t{i}\t{j}\t0\t0\t9\t9\t96.0\t{p}" for i, l in enumerate(linhas, 1) for j, p in enumerate(l.split(), 1)]
    return "\n".join([cabeca, *palavras, ""]).encode()


class _PedidoAoLeitor(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_: object) -> None: ...

    def do_POST(self) -> None:
        corpo = self.rfile.read(int(self.headers.get("content-length", 0)))
        nosso = None
        if self.path == "/tsv":
            padrao = _padrao(corpo)
            nosso = next((t for p, t in self.server.textos if p == padrao), None)
        if self.path.startswith("/paginas?"):
            # Um PDF com texto nao tem padrao: sem `tesseract`, as letras tiram-se dele (o guiao da `registo-da-loja`).
            self.server.do_pdf = [x.decode("ascii") for x in re.findall(rb"\((.*?)\) Tj", corpo)]
        if nosso is None and self.path == "/tsv" and shutil.which("tesseract") is None:
            nosso = self.server.do_pdf
        if nosso is not None:
            codigo, lido, tipo = 200, _tsv(nosso), "text/tab-separated-values"
        else:
            pedido = urllib.request.Request(
                f"http://127.0.0.1:{self.server.conversor}{self.path}", data=corpo, method="POST",
                headers={"content-type": self.headers.get("content-type", "application/octet-stream")})
            try:
                with urllib.request.urlopen(pedido, timeout=60) as r:
                    codigo, lido, tipo = r.status, r.read(), r.headers["content-type"]
            except urllib.error.HTTPError as erro:
                codigo, lido, tipo = erro.code, erro.read(), erro.headers["content-type"]
        self.send_response(codigo)
        self.send_header("content-type", tipo)
        self.send_header("content-length", str(len(lido)))
        self.end_headers()
        self.wfile.write(lido)


class Papeis:
    """Os quatro documentos ficticios de um negocio. Muda-se um campo para fazer um caso dificil."""

    def __init__(self, leitor: Leitor, nif: str, semente: int) -> None:
        self.leitor, self.nif, self.semente = leitor, nif, semente

    def __call__(self, tipo: str, formato: str = "JPEG", **trocas: str) -> bytes:
        campos = {
            "nif": {"NIF": self.nif, "NOME": "RITA MANUEL DOS SANTOS"},
            "alvara": {"FIRMA": "LOJA DA RITA", "TITULAR": "RITA MANUEL DOS SANTOS", "NIF": self.nif,
                       "ACTIVIDADE": "COMERCIO GERAL", "VALIDADE": "31/12/2099"},
            "bi": {"NOME": "RITA MANUEL DOS SANTOS", "BILHETE DE IDENTIDADE": "004512876LA041"},
            "banco": {"TITULAR": "RITA MANUEL DOS SANTOS", "IBAN": iban("AO", "004400006729503010102")},
        }[tipo] | trocas
        linhas = [f"{k}: {v}" for k, v in campos.items()]
        semente = self.semente * 10 + ("nif", "alvara", "bi", "banco").index(tipo)
        png = papel(linhas, semente, "PNG")
        self.leitor.textos.append((_padrao(png), linhas))
        return papel(linhas, semente, formato)


def iban(pais: str, conta: str) -> str:
    """Um IBAN ficticio com os algarismos de controlo certos (mod-97), em grupos de quatro, como se imprime."""
    numero = int("".join(str(int(c, 36)) for c in conta + pais + "00"))
    return " ".join(re.findall(".{1,4}", f"{pais}{98 - numero % 97:02d}{conta}"))
