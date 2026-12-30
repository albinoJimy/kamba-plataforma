"""`python -m kamba_core.backup` — a copia da base (KAM-575).

    python -m kamba_core.backup    o processo: arquivo, copias, ensaio mensal, /metrics

O comando que repoe a base noutro servidor e o `infra/backup/repor.py`. So ligacoes; a decisao esta em `copia.py`, `repositorio.py`, `reposicao.py` e `tunel.py`.

**Sem destino, ou com dados reais sem referencia da APD, nada sai.** O processo fica de pe com as idades
infinitas, que e o alerta: sair com erro reiniciava-o para sempre sem dizer porque.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
from collections.abc import Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from backup_lint.politica import pode_enviar
from kamba_core.health import healthz
from kamba_core.logger import instalar

from .copia import Copia, batida, restaurador
from .metricas import METRICAS
from .reposicao import conferente
from .repositorio import PASTA_DA_BASE, ambiente_do_pgbackrest, corredor
from .tunel import Tunel, ler_destino

SERVICO = "copia-base"
ENTREGA = Path("/arquivo")
DESCARTAVEL = Path("/descartavel")
PORTA = 8226


def _servir(porta: int, anfitriao: str, medir: Any) -> ThreadingHTTPServer:
    class Tratador(BaseHTTPRequestHandler):
        def log_message(self, formato: str, *args: Any) -> None:  # noqa: ARG002
            return

        def do_GET(self) -> None:  # noqa: N802
            estado, tipo = 200, "application/json"
            if self.path == "/healthz":
                corpo = json.dumps(healthz(SERVICO, "0.1.0"))
            elif self.path == "/metrics":
                medir()
                corpo, tipo = METRICAS.exposicao(), "text/plain; version=0.0.4"
            else:
                estado, corpo = 404, json.dumps({"outcome": "rota_desconhecida"})
            dados = corpo.encode("utf-8")
            self.send_response(estado)
            self.send_header("content-type", tipo)
            self.send_header("content-length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)

    http = ThreadingHTTPServer((anfitriao, porta), Tratador)
    threading.Thread(target=http.serve_forever, name="copia-http", daemon=True).start()
    return http


def ligar_ao_destino(fonte: Mapping[str, str]) -> dict[str, str] | None:
    """O ambiente do pgBackRest, com o tunel de pe. `None` se nao ha para onde copiar."""
    url = fonte.get("KAMBA_COPIA_ENDPOINT", "").strip()
    if not url:
        return None
    destino = ler_destino(url, ambiente=fonte["KAMBA_ENV"])
    # Em producao nao se pergunta: um `synthetic` que ficou da configuracao punha dados reais fora sem referencia.
    classe = "real" if fonte["KAMBA_ENV"] == "prod" else fonte.get("KAMBA_DATA_CLASS", "")
    veredicto = pode_enviar(
        classe_de_dados=classe, apd_ref=fonte.get("KAMBA_COPIA_APD_REF"), destino=destino.anfitriao
    )
    if not veredicto.permitido:
        raise PermissionError("dados que nao podem sair para este destino")
    tunel = Tunel(destino, fonte.get("HTTPS_PROXY") or None)
    return ambiente_do_pgbackrest(fonte, anfitriao=destino.anfitriao, porta=tunel.porta)


def main() -> int:
    fonte = os.environ
    log = instalar(SERVICO)
    try:
        ambiente = ligar_ao_destino(fonte)
    except PermissionError as exc:
        log.excepcao(exc, "copia_recusada")
        ambiente = None
    except (KeyError, ValueError) as exc:
        log.excepcao(exc, "arranque_invalido")
        return 2

    parar = threading.Event()
    for sinal in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sinal, lambda *_: parar.set())
    ligado = ENTREGA / "ligado"
    if ambiente is None:
        # A base deixa de entregar segmentos que ninguem levava.
        ligado.unlink(missing_ok=True)
        medir = METRICAS.sem_destino
    else:
        correr = corredor(ambiente, ENTREGA)
        copia = Copia(
            entrega=ENTREGA, descartavel=DESCARTAVEL, correr=correr, bater=batida(ambiente, fonte["KAMBA_DB_NAME"]),
            pg_wal=Path(PASTA_DA_BASE) / "pg_wal",
            restaurar=restaurador(correr, ambiente, conferente(fonte, ambiente)), metricas=METRICAS,
            registar=lambda o_que, erro: log.info(outcome=o_que) if erro is None else log.excepcao(erro, o_que),
        )
        medir = copia.medir
        for nome, volta in (("arquivo", copia.arquivar_ate), ("trabalho", copia.trabalhar_ate)):
            threading.Thread(target=volta, args=(parar,), name=f"copia-{nome}", daemon=True).start()
    http = _servir(int(fonte.get("COPIA_BASE_PORT", str(PORTA))), fonte.get("HOST", "127.0.0.1"), medir)
    log.info(outcome="service_started" if ambiente else "sem_destino")
    parar.wait()
    http.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
