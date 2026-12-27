"""O processo que abre **um** ficheiro de fora, e acaba (KAM-531).

    python -I filho.py paginas <pdf|jpeg|png> <paginas maximas>
    python -I filho.py tsv

Le o ficheiro da entrada padrao e escreve o resultado na saida. Corre pelo caminho, e nao como modulo do
`kamba_agr`, para nao trazer nada do servico atras.

**Fecha-se antes de ler o primeiro octeto.** Primeiro importa o que precisa, depois poe os limites do sistema
(memoria, processador, ficheiros) e o filtro das chamadas ao nucleo, e so entao le. Do filtro ficam de fora a
rede, os processos novos, os ficheiros novos, os sinais e a memoria de outros processos; numa maquina para que nao
ha filtro, recusa-se a correr. A memoria do servico fecha-a tambem ele, que se marca como nao inspecionavel.
O `tsv` guarda a troca de programa e a abertura de ficheiros, porque e o `tesseract` que corre a seguir, **com o mesmo filtro**: esse so
recebe um PNG feito por nos.

Codigos de saida: **0** feito; **3** o ficheiro nao se abre; **4** tem paginas a mais; **5** a maquina nao
deixou fechar o processo, e nada foi lido.
"""

from __future__ import annotations

import ctypes
import io
import json
import os
import platform
import re
import resource
import struct
import sys

#: O lado maior de uma pagina, em pixeis. Um A4 fica a perto de 257 pontos por polegada, que chega ao
#: `tesseract`, e tres paginas cabem em 20 MB. *Proposta*.
LADO_MAXIMO = 3000
#: Os pixeis de uma imagem antes de se descodificar: os do `pixeisMaximos` do `kyc/contrato.ts`.
PIXEIS_MAXIMOS = 40_000_000
#: A memoria de enderecos do processo, os segundos de processador e os ficheiros abertos. *Propostas*.
MEMORIA_MAXIMA = 768 * 1024 * 1024
SEGUNDOS_DE_PROCESSADOR = 20
FICHEIROS_ABERTOS = 64

TESSERACT = "/usr/bin/tesseract"
ARGUMENTOS_DO_TESSERACT = ("-", "-", "-l", "por", "--psm", "6", "tsv")

SAIDA_INVALIDO, SAIDA_PAGINAS, SAIDA_SEM_FECHO = 3, 4, 5

_PR_SET_SECCOMP, _PR_SET_NO_NEW_PRIVS, _MODO_FILTRO = 22, 38, 2
_CARREGAR, _SE_IGUAL, _SE_MAIOR_OU_IGUAL, _DEVOLVER = 0x20, 0x15, 0x35, 0x06
_DEIXAR, _RECUSAR, _MATAR = 0x7FFF0000, 0x00050001, 0x80000000  # RECUSAR devolve EPERM
#: Por arquitectura: o numero dela no nucleo, as chamadas fechadas sempre (rede, `ptrace`, memoria de outros
#: processos, sinais por todas as vias, `io_uring`, que faz rede sem as chamadas dela) e as que so o `tsv` precisa
#: (`execve`, fios, e abrir ficheiros: o `tesseract` le a lingua dele).
_CHAMADAS = {
    "x86_64": (0xC000003E, (41, 42, 43, 44, 46, 49, 50, 53, 62, 101, 129, 200, 234, 288, 297, 307, 310, 311, 322, 424,
                            425, 426, 427, 434, 438),
               (2, 56, 57, 58, 59, 85, 257, 435, 437)),
    "aarch64": (0xC00000B7, (117, 129, 130, 131, 138, 198, 199, 200, 201, 202, 203, 206, 211, 240, 242, 269, 270, 271,
                             281, 424, 425, 426, 427, 434, 438), (56, 220, 221, 435, 437)),
}


class _Filtro(ctypes.Structure):
    _fields_ = [("tamanho", ctypes.c_ushort), ("instrucoes", ctypes.c_void_p)]


def fechar(*, com_programa: bool) -> None:
    """Os limites e o filtro. Levanta se algum nao pegar."""
    for limite, valor in (
        (resource.RLIMIT_AS, MEMORIA_MAXIMA), (resource.RLIMIT_CPU, SEGUNDOS_DE_PROCESSADOR),
        (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_NOFILE, FICHEIROS_ABERTOS), (resource.RLIMIT_CORE, 0),
    ):
        resource.setrlimit(limite, (valor, valor))
    numero, sempre, de_programa = _CHAMADAS[platform.machine()]
    fechadas = sempre if com_programa else sempre + de_programa
    programa = [
        (_CARREGAR, 0, 0, 4), (_SE_IGUAL, 1, 0, numero), (_DEVOLVER, 0, 0, _MATAR),
        (_CARREGAR, 0, 0, 0),
        # As chamadas de 32 bits do x86_64 (x32) tem outros numeros, e nenhuma e precisa.
        (_SE_MAIOR_OU_IGUAL, 0, 1, 0x40000000), (_DEVOLVER, 0, 0, _MATAR),
    ]
    for chamada in fechadas:
        programa += [(_SE_IGUAL, 0, 1, chamada), (_DEVOLVER, 0, 0, _RECUSAR)]
    programa.append((_DEVOLVER, 0, 0, _DEIXAR))
    codigo = ctypes.create_string_buffer(b"".join(struct.pack("HBBI", *i) for i in programa))
    filtro = _Filtro(len(programa), ctypes.addressof(codigo))
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    zero = ctypes.c_ulong(0)
    if prctl(_PR_SET_NO_NEW_PRIVS, ctypes.c_ulong(1), zero, zero, zero) != 0:
        raise OSError(ctypes.get_errno(), "no_new_privs")
    if prctl(_PR_SET_SECCOMP, ctypes.c_ulong(_MODO_FILTRO), ctypes.byref(filtro), zero, zero) != 0:
        raise OSError(ctypes.get_errno(), "seccomp")


def _textos(*valores: object) -> list[str]:
    return [str(v)[:200] for v in valores if v][:5]


#: As letras a partir das quais um PDF e um documento digital, e nao a fotografia de um. *Proposta*.
LETRAS_DE_UM_DIGITAL = 20


def _de_um_pdf(dados: bytes, maximo: int) -> tuple[list, list[str], bool]:
    import pypdfium2

    documento = pypdfium2.PdfDocument(dados)
    if len(documento) > maximo:
        raise SystemExit(SAIDA_PAGINAS)
    paginas, letras = [], 0
    for pagina in documento:
        letras += pagina.get_textpage().count_chars()
        largura, altura = pagina.get_size()
        if not (largura > 0 and altura > 0):
            raise ValueError("pagina sem tamanho")
        paginas.append(pagina.render(scale=LADO_MAXIMO / max(largura, altura), grayscale=True).to_pil())
    meta = documento.get_metadata_dict()
    return paginas, _textos(meta.get("Producer"), meta.get("Creator")), letras >= LETRAS_DE_UM_DIGITAL


def _de_uma_imagem(dados: bytes, formato: str) -> tuple[list, list[str], bool]:
    from PIL import Image, ImageOps

    imagem = Image.open(io.BytesIO(dados), formats=[formato.upper()])
    if imagem.width * imagem.height > PIXEIS_MAXIMOS:
        raise ValueError("imagem grande demais")
    exif = imagem.getexif()
    xmp = imagem.info.get("xmp") or imagem.info.get("XML:com.adobe.xmp") or b""
    xmp = xmp.decode("utf-8", "replace") if isinstance(xmp, bytes) else str(xmp)
    software = _textos(exif.get(305), imagem.info.get("Software"), *re.findall(r"CreatorTool(?:>|=\")([^<\"]+)", xmp[:65536]))
    if formato == "jpeg":
        imagem.draft("L", (LADO_MAXIMO, LADO_MAXIMO))
    imagem.load()
    imagem = ImageOps.exif_transpose(imagem)
    if "A" in imagem.getbands() or "transparency" in imagem.info:
        fundo = Image.new("RGBA", imagem.size, "white")
        fundo.alpha_composite(imagem.convert("RGBA"))
        imagem = fundo
    return [imagem], software, False


def paginas(dados: bytes, formato: str, maximo: int) -> bytes:
    """`<tamanho do cabecalho, 4 octetos><cabecalho JSON><paginas, uma a seguir a outra, um octeto por pixel>`."""
    lidas, software, digital = _de_um_pdf(dados, maximo) if formato == "pdf" else _de_uma_imagem(dados, formato)
    cinzentas = []
    for imagem in lidas:
        imagem = imagem.convert("L")
        imagem.thumbnail((LADO_MAXIMO, LADO_MAXIMO))
        cinzentas.append(imagem)
    cabecalho = json.dumps({
        "paginas": [{"largura": i.width, "altura": i.height} for i in cinzentas], "software": software,
        "digital": digital}).encode()
    return struct.pack(">I", len(cabecalho)) + cabecalho + b"".join(i.tobytes() for i in cinzentas)


#: Uma folha nossa, com uma palavra e o programa que a fez. Sem tabela de posicoes: o PDFium reconstroi-a.
_FOLHA_NOSSA = b"""%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 60 60]/Contents 4 0 R/Resources<</Font<</F 5 0 R>>>>>>endobj
4 0 obj<</Length 33>>stream
BT /F 9 Tf 5 20 Td (KAMBA) Tj ET 
endstream endobj
5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj
6 0 obj<</Producer(KAMBA)>>endobj
trailer<</Root 1 0 R/Info 6 0 R/Size 7>>
%%EOF
"""


def _aquecer(formato: str) -> None:
    """Faz com uma folha nossa o caminho inteiro. O interprete e as bibliotecas so abrem certos ficheiros quando os
    usam pela primeira vez, e depois do fecho ja nao se abre nenhum."""
    from PIL import Image

    if formato == "pdf":
        paginas(_FOLHA_NOSSA, formato, 1)
        return
    folha, exif, saida = Image.new("LA" if formato == "png" else "RGB", (16, 24)), Image.Exif(), io.BytesIO()
    exif[274], exif[305] = 6, "KAMBA"
    folha.save(saida, formato.upper(), exif=exif)
    paginas(saida.getvalue(), formato, 1)


def _escrever(dados: bytes) -> None:
    vista = memoryview(dados)
    while vista:
        vista = vista[os.write(1, vista):]


def main(argumentos: list[str]) -> int:
    modo = argumentos[0]
    try:
        if modo == "paginas":
            # Antes do fecho: carregar uma biblioteca pede memoria e ficheiros, e nada disto e de fora.
            import pypdfium2  # noqa: F401
            from PIL import Image, ImageOps, JpegImagePlugin, PngImagePlugin  # noqa: F401

            Image.preinit()
            _aquecer(argumentos[1])
        fechar(com_programa=modo == "tsv")
    except Exception:  # noqa: BLE001 - sem o fecho, nada se le
        return SAIDA_SEM_FECHO
    if modo == "tsv":
        # Um fio so: dois numa pagina sao mais lentos do que um neste tamanho, e gastam o dobro do processador.
        os.execve(TESSERACT, [TESSERACT, *ARGUMENTOS_DO_TESSERACT], {"OMP_THREAD_LIMIT": "1", "LC_ALL": "C.UTF-8"})
    try:
        _escrever(paginas(sys.stdin.buffer.read(), argumentos[1], int(argumentos[2])))
    except Exception:  # noqa: BLE001 - o porque e do ficheiro de fora, e nao vai a registo nenhum
        return SAIDA_INVALIDO
    return 0


if __name__ == "__main__":
    codigo = main(sys.argv[1:])
    # Sem a arrumacao do interprete: uma biblioteca que ficou mal com o ficheiro nao tem segunda oportunidade.
    os._exit(codigo)
