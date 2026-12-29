"""Repor a base a partir do destino, numa pasta vazia, e conferi-la (KAM-575).

A recuperacao acaba **aqui dentro**: o servidor que le os segmentos arquivados precisa do pgBackRest e das
credenciais, e o `postgres` da pilha nao tem nem um nem outras. O que fica na pasta e uma base fechada em
condicoes, que ele arranca como se a tivesse parado.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .repositorio import CopiaFalhou, Correr, copia_da_linha, executar, ler_guardado

#: Uma base de 20 GB com um dia de segmentos cabe em 2 horas, que e o alvo. *Proposta*.
PRAZO_S = 4 * 3600.0
PORTA = 5433

#: O tamanho de um segmento e o da omissao do PostgreSQL, que a nossa base usa.
_SEGMENTO = 16 << 20
#: O PostgreSQL recusa abrir a base se o arquivo acaba antes do instante que se pediu.
_ANTES_DO_INSTANTE = "recovery ended before configured recovery target was reached"
#: O que o PostgreSQL escreve quando um registo nao se le (`xlogreader.c`, versao 18). No fim verdadeiro do arquivo
#: nao escreve nada disto: so nao encontra o segmento seguinte. O pgBackRest entrega um segmento estragado sem
#: se queixar, se o que decifra ainda descomprime, e a base abre a meio dele.
_REGISTO_ESTRAGADO = re.compile(
    r"LOG:  (?:invalid |incorrect |record with |unexpected |there is no contrecord|out-of-sequence|could not (?:decompress|restore))"
)
_ULTIMA_TRANSACCAO = re.compile(r"last completed transaction was at log time (\S+ \S+)")


@dataclass(frozen=True)
class Reposta:
    copiar_s: float
    recuperar_s: float
    #: A hora da ultima transaccao que voltou, como o servidor a escreve.
    ate: str | None
    #: As linhas de cada tabela, se se conferiu.
    linhas: dict[str, int] | None = None
    #: A linha temporal que se seguiu. Depois de um restauro ha mais do que uma, e sem escolha segue-se a mais nova.
    linha: int | None = None


def argumentos(pasta: Path, ate: datetime | None, linha: int | None = None, copia: str | None = None) -> list[str]:
    base = [f"--pg1-path={pasta}", "--archive-mode=off"]
    if ate is not None:
        if ate.tzinfo is None:
            raise ValueError("o instante tem de trazer o fuso")
        base += ["--type=time", f"--target={ate.isoformat(sep=' ')}", "--target-action=promote"]
    if linha is not None:
        base += [f"--target-timeline={linha}", f"--set={copia}"]
    return [*base, "restore"]


@contextmanager
def servidor(pasta: Path, ambiente: Mapping[str, str], prazo: float = PRAZO_S) -> Iterator[Path]:
    """Um servidor so para este processo, em `127.0.0.1`. Da o registo dele depois de a recuperacao acabar."""
    with tempfile.TemporaryDirectory(prefix="kamba-repor-") as t:
        temporaria = Path(t)
        entrada = temporaria / "pg_hba.conf"
        entrada.write_text("local all all trust\nhost all all 127.0.0.1/32 trust\n", encoding="ascii")
        registo = temporaria / "registo"
        opcoes = {
            "listen_addresses": "127.0.0.1", "port": str(PORTA), "unix_socket_directories": t, "hba_file": str(entrada),
            "logging_collector": "off", "log_destination": "stderr", "archive_mode": "off",
            # O `_REGISTO_ESTRAGADO` le estas mensagens.
            "lc_messages": "C",
            # Sem isto o servidor aceitava ligacoes a meio da recuperacao, e exigia os limites do original.
            "hot_standby": "off", "shared_buffers": "128MB",
        }
        with registo.open("wb") as f:
            processo = subprocess.Popen(
                ["postgres", "-D", str(pasta), *(x for k, v in opcoes.items() for x in ("-c", f"{k}={v}"))],
                env=dict(ambiente), stdout=f, stderr=subprocess.STDOUT,
            )
        try:
            fim = time.monotonic() + prazo
            while subprocess.run(
                ["pg_isready", "-q", "-h", "127.0.0.1", "-p", str(PORTA)], env=dict(ambiente), check=False
            ).returncode != 0:
                if processo.poll() is not None:
                    texto = registo.read_text(errors="replace")
                    if _ANTES_DO_INSTANTE in texto:
                        raise CopiaFalhou("o arquivo guardado nao chega ao instante pedido", texto)
                    raise CopiaFalhou("o servidor nao chegou a arrancar sobre a base reposta", texto)
                if time.monotonic() > fim:
                    raise CopiaFalhou("a recuperacao passou do prazo")
                time.sleep(0.5)
            yield registo
        finally:
            if processo.poll() is None:
                processo.send_signal(signal.SIGINT)
                try:
                    processo.wait(300)
                except subprocess.TimeoutExpired:
                    processo.kill()
                    processo.wait()
    if processo.returncode != 0:
        raise CopiaFalhou("o servidor nao fechou em condicoes")


def _limpar_a_recuperacao(pasta: Path) -> None:
    """Tira o que o pgBackRest escreveu para recuperar: o servidor da pilha nao o tem."""
    auto = pasta / "postgresql.auto.conf"
    if auto.exists():
        chaves = ("restore_command", "recovery_target", "archive_mode")
        linhas = auto.read_text(encoding="utf-8").splitlines(keepends=True)
        auto.write_text("".join(x for x in linhas if not x.startswith(chaves)), encoding="utf-8")


def _onde_parou(pasta: Path) -> tuple[int, int]:
    """(linha temporal, posicao) onde a recuperacao acabou: a ultima linha da historia que a promocao escreveu."""
    historia = max((pasta / "pg_wal").glob("*.history"), key=lambda p: p.name, default=None)
    if historia is None:
        raise CopiaFalhou("a recuperacao nao acabou: falta a historia da linha temporal")
    linha, posicao = [x.split("\t") for x in historia.read_text(encoding="ascii").splitlines() if x.strip()][-1][:2]
    alto, baixo = posicao.split("/")
    return int(linha), (int(alto, 16) << 32) | int(baixo, 16)


def _inicio(segmento: str) -> tuple[int, int]:
    return int(segmento[:8], 16), (int(segmento[8:16], 16) << 32) + int(segmento[16:24], 16) * _SEGMENTO


def _exigir_o_fim(pasta: Path, segmento: str | None, registo: str) -> None:
    """Um segmento que falta, vem estragado ou nao chega pela rede e, para o PostgreSQL, o fim do arquivo: ele
    abre a base ali e nao se queixa. Quem se queixa e isto."""
    if "ERROR: [" in registo or _REGISTO_ESTRAGADO.search(registo):
        raise CopiaFalhou("um segmento do arquivo nao se conseguiu ler, e a base ficou por ai", registo)
    if segmento is not None:
        parou, ultimo = _onde_parou(pasta), _inicio(segmento)
        if parou[0] < ultimo[0] or parou[1] <= ultimo[1]:
            raise CopiaFalhou(f"a recuperacao parou antes do ultimo segmento guardado ({segmento})", registo)


def _por_de_lado(pasta: Path) -> None:
    """Muda o nome a base que la esta, e nao apaga nada: se afinal era precisa, volta-se atras com outro `mv`."""
    if (pasta / "postmaster.pid").exists():
        raise CopiaFalhou("a base que la esta ainda corre, ou nao fechou em condicoes: nao se lhe mexe")
    pasta.rename(pasta.with_name(f"{pasta.name}.antes-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"))


def repor(
    pasta: Path,
    *,
    correr: Correr,
    ambiente: Mapping[str, str],
    ate: datetime | None = None,
    conferir: Callable[[], dict[str, int]] | None = None,
    por_de_lado: bool = False,
    linha: int | None = None,
) -> Reposta:
    """Repoe em `pasta`, que tem de estar vazia. `conferir` corre com o servidor de pe.

    Com `por_de_lado`, a base que la estiver fica ao lado com outro nome, depois de se saber que ha copia para repor.

    Sem `ate`, tem de chegar ao ultimo segmento que o destino tinha no comeco. Se nao chega falha, e a base fica
    na pasta: quem decide se a quer assim e uma pessoa. Com `linha` segue-se essa linha temporal, e o destino so diz
    o ultimo segmento da mais nova: o fim confere-se pelo `ate`.
    """
    ocupada = pasta.exists() and any(pasta.iterdir())
    if ocupada and not por_de_lado:
        raise CopiaFalhou("a pasta nao esta vazia: nao se escreve por cima de uma base (--por-de-lado guarda-a ao lado)")
    saida = correr(["--output=json", "info"], 120)
    guardado = ler_guardado(saida)
    if ocupada:
        if guardado.ultima is None:
            raise CopiaFalhou("o destino nao tem nenhuma copia: a base que la esta fica onde estava")
        if shutil.disk_usage(pasta.parent).free < guardado.octetos * 1.3:
            raise CopiaFalhou("nao ha espaco para as duas bases: a que la esta fica onde estava")
    segmento = guardado.segmento if ate is None and linha is None else None
    pedido = argumentos(pasta, ate, linha, None if linha is None else copia_da_linha(saida, linha, ate))
    if ocupada:
        _por_de_lado(pasta)
    pasta.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(pasta, 0o700)
    inicio = time.monotonic()
    correr(pedido, PRAZO_S)
    copiada = time.monotonic()
    with servidor(pasta, ambiente) as registo:
        recuperada = time.monotonic()
        texto = registo.read_text(encoding="utf-8", errors="replace")
        horas = _ULTIMA_TRANSACCAO.findall(texto)
        linhas = conferir() if conferir is not None else None
    _limpar_a_recuperacao(pasta)
    if ate is None:
        _exigir_o_fim(pasta, segmento, texto)
    return Reposta(copiada - inicio, recuperada - copiada, horas[-1] if horas else None, linhas, _onde_parou(pasta)[0])


_CONTAR = """
SELECT table_schema || '.' || table_name || '=' || (xpath('/row/c/text()',
       query_to_xml(format('SELECT count(*) AS c FROM %I.%I', table_schema, table_name), false, true, '')))[1]
  FROM information_schema.tables
 WHERE table_type = 'BASE TABLE' AND table_schema NOT IN ('pg_catalog', 'information_schema')
 ORDER BY 1
"""


def conferente(fonte: Mapping[str, str], ambiente: Mapping[str, str]) -> Callable[[], dict[str, int]]:
    """O que se confere na base reposta: a forma de todas as tabelas e indices, as linhas, e a cadeia do `audit_log`."""
    admin, base = fonte["POSTGRES_USER"], fonte["KAMBA_DB_NAME"]
    onde = ["-h", "127.0.0.1", "-p", str(PORTA), "-U", admin]

    def correr(passo: str, comando: list[str], **mais: str) -> str:
        return executar(f"conferir: {passo}", comando, {**ambiente, **mais}, PRAZO_S)

    def conferir() -> dict[str, int]:
        correr("forma das tabelas e dos indices", ["pg_amcheck", *onde, "--all", "--install-missing", "--jobs=2"])
        saida = correr("linhas", ["psql", *onde, "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-d", base, "-c", _CONTAR])
        linhas = {nome: int(n) for nome, n in (x.rsplit("=", 1) for x in saida.split())}
        if not linhas:
            raise CopiaFalhou("a base reposta nao tem tabelas")
        correr(
            "cadeia do audit_log", ["python", "/app/db/auditoria.py", "verificar"], KAMBA_DB_HOST="127.0.0.1",
            # O servidor temporario nao pede senha; a `ligacao` exige que haja uma.
            KAMBA_DB_PORT=str(PORTA), KAMBA_DB_NAME=base, KAMBA_SECRET_DB_BATCH_PASSWORD="-",
        )
        return linhas

    return conferir


def esvaziar(pasta: Path) -> None:
    for filho in pasta.iterdir() if pasta.exists() else ():
        shutil.rmtree(filho) if filho.is_dir() and not filho.is_symlink() else filho.unlink()
