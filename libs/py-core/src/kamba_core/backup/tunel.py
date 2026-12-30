"""Do pgBackRest ao fornecedor, pelo proxy de saida (KAM-575).

O pgBackRest nao sabe usar um proxy HTTP, e deste lado nada sai sem passar pelo `proxy-saida`. Este
tunel escuta so em `127.0.0.1`: recebe o pedido em claro, pede um CONNECT ao proxy, e e ele que faz o TLS
e confere o certificado do fornecedor. O que passa no troco em claro nao sai do contentor, e as copias ja
vao cifradas pelo pgBackRest.
"""

from __future__ import annotations

import select
import socket
import ssl
import threading
from dataclasses import dataclass
from urllib.parse import urlsplit

ESPERA_S = 60.0
_BLOCO = 1 << 16


@dataclass(frozen=True)
class Destino:
    anfitriao: str
    porta: int
    tls: bool


def ler_destino(url: str, *, ambiente: str) -> Destino:
    """`https://anfitriao[:porta]`. Em claro so em `dev`, para os ensaios."""
    partes = urlsplit(url)
    if partes.scheme not in ("https", "http") or not partes.hostname or partes.path.strip("/") or partes.username:
        raise ValueError("o destino da copia e so https://anfitriao[:porta]")
    if partes.scheme == "http" and ambiente != "dev":
        raise ValueError("fora de dev, o destino da copia e https")
    tls = partes.scheme == "https"
    return Destino(partes.hostname, partes.port or (443 if tls else 80), tls)


def ligar(destino: Destino, proxy: str | None, contexto: ssl.SSLContext | None = None) -> socket.socket:
    """Uma ligacao ao destino, ja com o TLS conferido."""
    if proxy:
        p = urlsplit(proxy)
        if p.scheme != "http" or not p.hostname:
            raise ValueError("o proxy de saida e http://anfitriao:porta")
        s = socket.create_connection((p.hostname, p.port or 80), ESPERA_S)
        try:
            alvo = f"{destino.anfitriao}:{destino.porta}"
            s.sendall(f"CONNECT {alvo} HTTP/1.1\r\nHost: {alvo}\r\n\r\n".encode("ascii"))
            resposta = b""
            # Byte a byte: o que vem depois dos cabecalhos ja e do destino.
            while not resposta.endswith(b"\r\n\r\n"):
                octeto = s.recv(1)
                if not octeto or len(resposta) > 8192:
                    raise ConnectionError("o proxy de saida fechou a meio")
                resposta += octeto
            if resposta.split(b" ", 2)[1:2] != [b"200"]:
                raise ConnectionError("o proxy de saida recusou o destino da copia")
        except BaseException:
            s.close()
            raise
    else:
        s = socket.create_connection((destino.anfitriao, destino.porta), ESPERA_S)
    if not destino.tls:
        return s
    try:
        return (contexto or ssl.create_default_context()).wrap_socket(s, server_hostname=destino.anfitriao)
    except BaseException:
        s.close()
        raise


class Tunel:
    """Escuta numa porta livre de `127.0.0.1` e leva cada ligacao ao destino."""

    def __init__(self, destino: Destino, proxy: str | None = None, contexto: ssl.SSLContext | None = None) -> None:
        self._destino, self._proxy, self._contexto = destino, proxy, contexto
        self._escuta = socket.create_server(("127.0.0.1", 0))
        self.porta: int = self._escuta.getsockname()[1]
        threading.Thread(target=self._aceitar, name="copia-tunel", daemon=True).start()

    def _aceitar(self) -> None:
        while True:
            try:
                cliente, _ = self._escuta.accept()
            except OSError:
                return
            threading.Thread(target=self._levar, args=(cliente,), daemon=True).start()

    def _levar(self, cliente: socket.socket) -> None:
        with cliente:
            try:
                remoto = ligar(self._destino, self._proxy, self._contexto)
            except (OSError, ValueError):
                return  # O pgBackRest ve a ligacao fechada, repete, e da ele o erro.
            with remoto:
                try:
                    _levar_e_trazer(cliente, remoto)
                except OSError:
                    pass  # Idem.

    def fechar(self) -> None:
        self._escuta.close()


def _levar_e_trazer(cliente: socket.socket, remoto: socket.socket) -> None:
    """Um fio so para os dois sentidos: ler e escrever ao mesmo tempo no mesmo TLS nao e seguro em Python.

    Le sem esperar, porque um socket TLS pronto a ler pode so trazer uma mensagem do proprio TLS. Escreve com
    prazo: um destino que deixou de receber larga a ligacao, e o pgBackRest repete.
    """
    outro = {cliente: remoto, remoto: cliente}
    while True:
        pendente = isinstance(remoto, ssl.SSLSocket) and remoto.pending() > 0
        for de in [remoto] if pendente else select.select([cliente, remoto], [], [])[0]:
            de.settimeout(0)
            try:
                bloco = de.recv(_BLOCO)
            except (BlockingIOError, ssl.SSLWantReadError):
                continue
            if not bloco:
                return
            outro[de].settimeout(ESPERA_S)
            outro[de].sendall(bloco)
