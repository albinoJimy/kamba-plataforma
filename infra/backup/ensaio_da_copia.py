#!/usr/bin/env python3
"""Ensaio da copia da base contra um destino descartavel (KAM-575).

    python infra/backup/ensaio_da_copia.py                  # falhas e recuperacao, uns 10 minutos
    python infra/backup/ensaio_da_copia.py --gib 20 --tempo  # so a perda do servidor, cronometrada

Levanta um PostgreSQL com o esquema da plataforma, o `copia-base` e um SeaweedFS com versoes e
retencao de 35 dias. Tudo dado inventado, em contentores e volumes com o prefixo deste ensaio, apagados no fim. O
destino corre na mesma maquina: o tempo do restauro nao inclui a rede ate ao fornecedor.

Precisa do Docker e das dependencias de `db/requirements/migrations.txt`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(RAIZ / "libs/py-core/src"), str(RAIZ / "db")]
import ligacao  # noqa: E402
from gate_bd import IMAGEM as POSTGRES  # noqa: E402
from kamba_core.storage.s3 import PedidoHttp, transporte_por_http  # noqa: E402
from kamba_core.storage.sigv4 import Credenciais, assinar_pedido  # noqa: E402

SEAWEEDFS = re.search(
    r"image: (chrislusf/seaweedfs:\S+)", (RAIZ / "infra/compose/docker-compose.storage.yml").read_text(encoding="utf-8")
)[1]
P = f"kamba-ensaio-copia-{os.getpid()}"
BUCKET = "copia"
SENHAS = {v: secrets.token_hex(16) for v in ligacao.VARIAVEL_DA_SENHA.values()}
CHAVES = {n: (secrets.token_hex(8), secrets.token_hex(16)) for n in ("dono", "copia")}
CIFRA = secrets.token_hex(24)
SENHA_DA_COPIA = secrets.token_hex(16)
#: Seis segmentos: chega para uma falha curta, e enche-se depressa numa longa.
FILA_MAX_KIB = 192 * 1024


def correr(*comando: str, falha: bool = True, **mais) -> subprocess.CompletedProcess:
    r = subprocess.run(comando, capture_output=True, text=True, check=False, **mais)
    if falha and r.returncode != 0:
        raise SystemExit(f"FALHOU {' '.join(comando[:4])}: {r.stderr[-1500:]}")
    return r


def docker(*args: str, **mais) -> str:
    return correr("docker", *args, **mais).stdout.strip()


def porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PG, S3, METRICAS = porta_livre(), porta_livre(), porta_livre()
AMBIENTE = {
    **os.environ, **SENHAS, "KAMBA_ENV": "dev", "KAMBA_DB_HOST": "127.0.0.1", "KAMBA_DB_PORT": str(PG),
    "KAMBA_DB_NAME": "kamba_platform", "POSTGRES_USER": "admin", "POSTGRES_DB": "kamba_platform",
    "KAMBA_SECRET_DB_COPIA_PASSWORD": SENHA_DA_COPIA, "PYTHONPATH": f"{RAIZ}/libs/py-core/src:{RAIZ}/db",
}


def s3(metodo: str, caminho: str, corpo: bytes = b"", *, quem: str = "dono", **cabecalhos: str) -> tuple[int, bytes]:
    url = f"http://127.0.0.1:{S3}/{caminho}"
    c = assinar_pedido(
        metodo=metodo, url=url, corpo=corpo, cabecalhos={k.replace("_", "-"): v for k, v in cabecalhos.items()}, credenciais=Credenciais(*CHAVES[quem]), regiao="us-east-1",
        agora=datetime.now(timezone.utc),
    )
    del c["host"]
    r = transporte_por_http(30)(PedidoHttp(metodo, url, c, corpo))
    return r.estado, b"".join(r.corpo)


def ate(o_que: str, condicao, prazo: float, passo: float = 1.0) -> float:
    inicio = time.monotonic()
    while True:
        try:
            if condicao():
                return time.monotonic() - inicio
        except OSError:
            pass
        if time.monotonic() - inicio > prazo:
            print(docker("logs", "--tail", "15", f"{P}-copia", falha=False))
            print(docker("exec", f"{P}-copia", "sh", "-c", "tail -n 20 /arquivo/falha-*", falha=False))
            raise SystemExit(f"FALHOU: {o_que}, ao fim de {prazo:.0f} s")
        time.sleep(passo)


def medidas() -> dict[str, float]:
    with urllib.request.urlopen(f"http://127.0.0.1:{METRICAS}/metrics", timeout=10) as r:
        linhas = [x for x in r.read().decode().splitlines() if x and not x.startswith("#")]
    return {nome: float(valor) for nome, valor in (x.rsplit(" ", 1) for x in linhas)}


def sql(consulta: str, contentor: str = f"{P}-pg") -> str:
    return docker("exec", contentor, "psql", "-X", "-q", "-A", "-t", "-U", "admin", "-d", "kamba_platform", "-c", consulta)


def disse(texto: str) -> None:
    print(f"[{datetime.now(timezone.utc):%H:%M:%S}] {texto}", flush=True)


class Marcas(threading.Thread):
    """Uma loja que escreve: dez marcas por segundo, e a hora da ultima confirmada."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.parar, self.ultima, self.pior = threading.Event(), 0, 0.0

    def run(self) -> None:
        c = ligacao.ligar("admin", AMBIENTE)
        c.autocommit = True
        k = c.cursor()
        while not self.parar.wait(0.1):
            antes = time.monotonic()
            try:
                k.execute("INSERT INTO ensaio.marcas DEFAULT VALUES RETURNING id")
                self.ultima = k.fetchone()[0]
            except Exception:  # noqa: BLE001 - o servidor caiu, que e o fim do ensaio
                return
            self.pior = max(self.pior, time.monotonic() - antes)


def ambiente_da_copia(cifra: str = CIFRA) -> list[str]:
    valores = {
        "KAMBA_ENV": "dev", "KAMBA_DATA_CLASS": "synthetic", "KAMBA_COPIA_ENDPOINT": "https://destino:8334",
        "KAMBA_COPIA_BUCKET": BUCKET, "KAMBA_COPIA_REGIAO": "us-east-1", "KAMBA_DB_HOST": "postgres",
        "KAMBA_DB_NAME": "kamba_platform", "POSTGRES_USER": "admin", "HOST": "0.0.0.0",
        "KAMBA_SECRET_DB_COPIA_PASSWORD": SENHA_DA_COPIA, "KAMBA_SECRET_BACKUP_REPO_CIFRA_PASSPHRASE": cifra,
        "KAMBA_SECRET_BACKUP_REPO_CREDENCIAIS__escrita": ":".join(CHAVES["copia"]),
    }
    return [*(x for k, v in valores.items() for x in ("-e", f"{k}={v}")), "-v", f"{P}-autoridades:/etc/ssl/certs:ro"]


def certificar_o_destino() -> tuple[str, str]:
    """A chave e o certificado do destino. Ele junta-se as autoridades que a imagem da copia ja traz."""
    with tempfile.TemporaryDirectory() as pasta:
        correr(
            "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2",
            "-subj", "/CN=destino", "-addext", "subjectAltName=DNS:destino", "-keyout", f"{pasta}/k", "-out", f"{pasta}/c",
        )
        chave, certificado = (Path(pasta, n).read_text(encoding="ascii") for n in "kc")
    docker(
        "run", "--rm", "-i", "--user", "0", "-v", f"{P}-autoridades:/novas", IMAGEM, "sh", "-c",
        'test -s "$SSL_CERT_FILE" && { cat "$SSL_CERT_FILE"; cat; } > "/novas/${SSL_CERT_FILE##*/}"', input=certificado,
    )
    return chave, certificado


def um_certificado_desconhecido_recusa() -> None:
    """A imagem como e, sem a autoridade do ensaio."""
    disse_ela = docker(
        "run", "--rm", "--network", P, IMAGEM, "python", "-c",
        "import ssl; from kamba_core.backup import tunel\n"
        "try: tunel.ligar(tunel.ler_destino('https://destino:8334', ambiente='prod'), None)\n"
        "except ssl.SSLCertVerificationError: print('recusado')",
    )
    assert disse_ela == "recusado", disse_ela


def versoes(prefixo: str) -> list[tuple[str, str]]:
    raiz = ET.fromstring(s3("GET", f"{BUCKET}?versions=&prefix={prefixo}&max-keys=1000")[1])  # noqa: S314 - servidor nosso
    ns = raiz.tag.split("}")[0] + "}"
    return [(v.findtext(f"{ns}Key"), v.findtext(f"{ns}VersionId")) for v in raiz.findall(f"{ns}Version")]


def levantar_o_destino() -> None:
    """O que se pede ao fornecedor: versoes, e uma retencao que nem o dono da conta encurta."""
    politica = json.dumps({"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow",
         "Action": ["s3:PutObject", "s3:GetObject", "s3:GetObjectVersion", "s3:DeleteObject", "s3:ListBucket",
                    "s3:ListBucketVersions", "s3:ListMultipartUploadParts", "s3:AbortMultipartUpload"],
         "Resource": [f"arn:aws:s3:::{BUCKET}", f"arn:aws:s3:::{BUCKET}/*"]},
    ]})
    identidades = {
        "identities": [
            {"name": "dono", "credentials": [dict(zip(("accessKey", "secretKey"), CHAVES["dono"]))], "actions": ["Admin"]},
            {"name": "copia", "credentials": [dict(zip(("accessKey", "secretKey"), CHAVES["copia"]))], "policy_names": ["copia"]},
        ],
        "policies": [{"name": "copia", "content": politica}],
    }
    chave, certificado = certificar_o_destino()
    docker(
        "run", "-d", "--name", f"{P}-destino", "--network", P, "--network-alias", "destino", "-p", f"127.0.0.1:{S3}:8333",
        "-e", f"I={json.dumps(identidades)}", "-e", f"K={chave}", "-e", f"C={certificado}", "-v", f"{P}-destino:/data", "--user", "0", "--entrypoint", "/bin/sh", SEAWEEDFS,
        "-c", 'printf %s "$I" > /tmp/i.json; echo "$K" > /tmp/k; echo "$C" > /tmp/c; exec weed server -s3 -dir=/data -volume.max=100 '
        "-master.volumeSizeLimitMB=1024 -s3.config=/tmp/i.json -s3.port.https=8334 -s3.cert.file=/tmp/c -s3.key.file=/tmp/k",
    )
    ate("o destino aceitar pedidos", lambda: s3("PUT", BUCKET, x_amz_bucket_object_lock_enabled="true")[0] in (200, 409), 90)
    regra = (b"<ObjectLockConfiguration><ObjectLockEnabled>Enabled</ObjectLockEnabled><Rule><DefaultRetention>"
             b"<Mode>COMPLIANCE</Mode><Days>35</Days></DefaultRetention></Rule></ObjectLockConfiguration>")
    estado, corpo = s3("PUT", f"{BUCKET}?object-lock=", regra)
    assert estado == 200, corpo
    # O controlo do proprio destino: guarda a versao, e nem o dono a apaga.
    assert s3("PUT", f"{BUCKET}/controlo", b"x", quem="copia")[0] == 200
    assert s3("DELETE", f"{BUCKET}/controlo", quem="copia")[0] == 204
    [(_, versao)] = versoes("controlo")
    for quem in ("copia", "dono"):
        estado, _ = s3("DELETE", f"{BUCKET}/controlo?versionId={versao}", quem=quem)
        assert estado == 403, f"{quem} apagou uma versao guardada: {estado}"
    um_certificado_desconhecido_recusa()


def levantar_o_postgres(volume: str) -> None:
    # A pasta de entrega nasce da imagem da copia, que lhe da o dono.
    docker("run", "--rm", "-v", f"{P}-arquivo:/arquivo", IMAGEM, "true")
    docker(
        "run", "-d", "--name", f"{P}-pg", "--network", P, "--network-alias", "postgres", "--user", "999:999",
        "-p", f"127.0.0.1:{PG}:5432", "-e", f"POSTGRES_PASSWORD={SENHAS['POSTGRES_PASSWORD']}", "-e", "POSTGRES_USER=admin",
        "-e", "POSTGRES_DB=kamba_platform", "-e", f"KAMBA_COPIA_FILA_MAX_KIB={FILA_MAX_KIB if not TEMPO else 8 << 20}",
        "-v", f"{P}-{volume}:/var/lib/postgresql", "-v", f"{P}-arquivo:/arquivo",
        "-v", f"{RAIZ}/infra/backup/entregar-ao-pgbackrest.sh:/etc/kamba/entregar-ao-pgbackrest.sh:ro", POSTGRES,
        "postgres", "-c", "archive_mode=on", "-c", "archive_timeout=60",
        "-c", 'archive_command=/etc/kamba/entregar-ao-pgbackrest.sh --stanza=kamba archive-push %p', "-c", "max_wal_size=2GB",
        # Uma copia espera pelo fim de um `checkpoint`: aqui encurta-se, para o ensaio nao esperar minutos.
        # Esconde por isso o `archive_timeout` parado depois de um arranque: prova-o o `db/tests/test_papel_da_copia.py`.
        "-c", "checkpoint_timeout=30s",
    )
    ate("a base arrancar", lambda: "accepting" in docker("exec", f"{P}-pg", "pg_isready", "-h", "127.0.0.1", falha=False), 90)


def levantar_a_base(gib: float) -> None:
    levantar_o_postgres("base")
    correr(sys.executable, str(RAIZ / "db/bootstrap.py"), env=AMBIENTE)
    correr(sys.executable, "-m", "alembic", "upgrade", "head", env=AMBIENTE, cwd=RAIZ / "db/migrations")
    sql("CREATE SCHEMA ensaio; CREATE TABLE ensaio.marcas (id bigserial PRIMARY KEY, em timestamptz DEFAULT clock_timestamp());"
        "CREATE TABLE ensaio.peso (id bigserial PRIMARY KEY, texto text)")
    # Metade repete-se e metade nao: comprime como texto, e nao como zeros. Cada linha pesa 1,07 KiB.
    linhas = int(gib * 1024 * 1024 / 1.1)
    for k in range(0, linhas, 2_000_000):
        sql("INSERT INTO ensaio.peso (texto) SELECT (SELECT string_agg(md5((g * 17 + i)::text), '') FROM generate_series(1, 16) i)"
            f" || repeat(md5(g::text), 16) FROM generate_series({k + 1}, {min(k + 2_000_000, linhas)}) g")
    sql("CHECKPOINT")


def levantar_a_copia(volume: str = "base") -> None:
    docker(
        "run", "-d", "--name", f"{P}-copia", "--network", P, "-p", f"127.0.0.1:{METRICAS}:8226", *ambiente_da_copia(),
        "-v", f"{P}-{volume}:/var/lib/postgresql:ro", "-v", f"{P}-arquivo:/arquivo", "-v", f"{P}-descartavel:/descartavel",
        "--memory", "768m", "--cpus", "1", "--read-only", "--tmpfs", "/tmp", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges", IMAGEM,
    )


def repor(nome: str, *args: str, cifra: str = CIFRA) -> subprocess.CompletedProcess:
    """Um servidor limpo: um contentor novo e um volume novo, so com as credenciais e o destino."""
    return correr(
        "docker", "run", "--rm", "--network", P, *ambiente_da_copia(cifra), "-v", f"{P}-{nome}:/descartavel",
        "--memory", "768m", "--cpus", "2", IMAGEM, "python", "repor.py", "--para",
        "/descartavel/18/docker", *args, falha=False,
    )


def razao(r: subprocess.CompletedProcess) -> str:
    linhas = [x for x in r.stderr.splitlines() if "ERROR" in x or "NAO REPOS" in x]
    return " | ".join([linhas[0][-140:], linhas[-1]]) if linhas else (r.stdout + r.stderr)[-300:]


def arrancar(nome: str) -> str:
    """O PostgreSQL da pilha, sem nada nosso, sobre o que se repos."""
    contentor = f"{P}-{nome}"
    docker("run", "-d", "--name", contentor, "--user", "999:999", "-v", f"{P}-{nome}:/var/lib/postgresql", POSTGRES)
    ate("a base reposta aceitar ligacoes", lambda: "accepting" in docker("exec", contentor, "pg_isready", falha=False), 120)
    return contentor


def com_um_objecto_estragado(chave: str, nome: str) -> subprocess.CompletedProcess:
    boa = s3("GET", f"{BUCKET}/{chave}")[1]
    meio = len(boa) // 2
    assert s3("PUT", f"{BUCKET}/{chave}", boa[:meio] + bytes(b ^ 0xFF for b in boa[meio:meio + 64]) + boa[meio + 64:])[0] == 200
    try:
        return repor(nome)
    finally:
        assert s3("PUT", f"{BUCKET}/{chave}", boa)[0] == 200


def lista(prefixo: str) -> list[tuple[str, int]]:
    texto = s3("GET", f"{BUCKET}?list-type=2&prefix={prefixo}&max-keys=1000")[1].decode()
    return [(x.split("<Key>")[1].split("<")[0], int(x.split("<Size>")[1].split("<")[0])) for x in texto.split("<Contents>")[1:]]


def ensaiar_falhas(marcas: Marcas) -> None:
    disse("destino em baixo durante 2 minutos")
    completa_antes = medidas()["backup_completa_idade_segundos"]
    docker("stop", "-t", "1", f"{P}-destino")
    antes = marcas.ultima
    time.sleep(120)
    m = medidas()
    assert m["backup_wal_idade_segundos"] > 100 and m["backup_fila_octetos"] > 0, m
    assert m["backup_completa_idade_segundos"] > completa_antes, "o destino em baixo leu-se como sem copias"
    assert marcas.ultima > antes + 600, "a base deixou de escrever"
    disse(f"  idade do arquivo {m['backup_wal_idade_segundos']:.0f} s, e a base escreveu {marcas.ultima - antes} marcas")

    disse("mais escrita do que a fila leva")
    sql("INSERT INTO ensaio.peso (texto) SELECT repeat(md5(g::text), 32) FROM generate_series(1, 400000) g")
    ate("o limite da fila deitar fora", lambda: docker("exec", f"{P}-copia", "ls", "/arquivo").count("perdido"), 60)
    ate("a base continuar", lambda: marcas.is_alive() and sql("SELECT 1") == "1", 10)
    fila = medidas()["backup_fila_octetos"]
    assert fila <= FILA_MAX_KIB * 1024 + (16 << 20), fila
    docker("start", f"{P}-destino")
    demorou = ate(
        "o arquivo recuperar, com copia nova por causa da perda",
        lambda: medidas()["backup_wal_idade_segundos"] < 90 and medidas()["backup_copia_idade_segundos"] < 60
        and "perdido" not in docker("exec", f"{P}-copia", "ls", "/arquivo"), 900, 3,
    )
    disse(f"  fila parou em {fila / 2**20:.0f} MiB; recuperou em {demorou:.0f} s; pior escrita {marcas.pior:.2f} s")

    disse("alguem apaga tudo, e volta-se ao segundo anterior")
    time.sleep(3)
    momento, ate_a_marca = sql("SELECT now(), max(id) FROM ensaio.marcas").split("|")
    time.sleep(3)
    sql("DELETE FROM ensaio.marcas WHERE id < (SELECT max(id) FROM ensaio.marcas)")
    apagado = datetime.now(timezone.utc)
    ate("o arquivo passar do acidente",
        lambda: datetime.now(timezone.utc) - timedelta(seconds=medidas()["backup_wal_idade_segundos"]) > apagado, 240, 3)
    r = repor("instante", "--ate", momento if ":" in momento[-3:] else momento + ":00")
    assert r.returncode == 0, r.stderr
    volta = int(sql("SELECT max(id) FROM ensaio.marcas", arrancar("instante")))
    assert int(ate_a_marca) - 10 <= volta <= int(ate_a_marca) + 1, (volta, ate_a_marca)
    disse(f"  a ultima marca antes do instante era a {ate_a_marca}, e voltou ate a {volta}")

    disse("chave da cifra errada, e copia estragada")
    r = repor("errada", cifra="outra")
    assert r.returncode != 0
    disse(f"  chave errada: codigo {r.returncode}, {razao(r)}")
    r = com_um_objecto_estragado(max(lista("base/backup/kamba/"), key=lambda x: x[1])[0], "estragada")
    assert r.returncode != 0, "uma copia estragada restaurou-se sem erro"
    disse(f"  copia estragada: codigo {r.returncode}, {razao(r)}")
    # O PostgreSQL toma um segmento que nao se le por fim do arquivo, e abre a base ali sem se queixar.
    segmento = max((k for k, _ in lista("base/archive/kamba/") if re.search(r"/[0-9A-F]{24}-", k)), key=lambda k: k.rsplit("/", 1)[1])
    r = com_um_objecto_estragado(segmento, "segmento")
    assert r.returncode != 0 and "NAO REPOS" in r.stderr, (r.returncode, r.stderr, r.stdout)
    disse(f"  segmento estragado: codigo {r.returncode}, {razao(r)}")
    visto = docker("exec", f"{P}-copia", "python", "repor.py", "--ver")
    assert "check: um segmento" in visto and "status: ok" in visto, visto
    disse("  `check` e `info` verdes")


def perder_o_servidor(marcas: Marcas) -> dict:
    disse("o servidor perde-se: a base, a fila e a copia, sem aviso")
    ultima = marcas.ultima
    docker("kill", f"{P}-pg", f"{P}-copia")
    marcas.join(30)
    # Nada do servidor antigo fica: o restauro so tem o destino.
    docker("rm", "-v", f"{P}-pg", f"{P}-copia")
    docker("volume", "rm", f"{P}-base", f"{P}-arquivo", f"{P}-descartavel")
    inicio = time.monotonic()
    r = repor("novo")
    assert r.returncode == 0, r.stderr
    contentor = arrancar("novo")
    total = time.monotonic() - inicio
    reposta = json.loads(r.stdout.splitlines()[-1])
    volta = int(sql("SELECT max(id) FROM ensaio.marcas", contentor))
    tamanho = int(sql("SELECT sum(pg_database_size(oid)) FROM pg_database", contentor))
    linhas = reposta.pop("linhas")
    resultado = {
        **reposta, "total_s": round(total), "octetos": tamanho, "tabelas": len(linhas), "linhas_do_peso": linhas["ensaio.peso"],
        "marcas_perdidas": max(0, ultima - volta), "perda_s": round((ultima - volta) / 10, 1),
    }
    assert resultado["perda_s"] <= 300, resultado
    return resultado


def continuar_no_servidor_novo() -> None:
    """A base reposta esta noutra linha temporal: o que se escreve nela, desde o primeiro minuto, tem de voltar num
    segundo restauro."""
    disse("o servidor novo volta a fazer copias")
    docker("rm", "-f", f"{P}-novo")
    levantar_o_postgres("novo")
    # Antes de o `copia-base` arrancar: este segmento fecha-se sem ninguem para o levar.
    cedo = sql("INSERT INTO ensaio.marcas DEFAULT VALUES RETURNING id")
    sql("SELECT pg_switch_wal()")
    time.sleep(3)
    levantar_a_copia("novo")
    ate("um restauro conferido do que o servidor novo escreveu",
        lambda: medidas()["backup_restauro_idade_segundos"] < 1e9 and medidas()["backup_wal_idade_segundos"] < 90, 900, 3)
    tarde = sql("INSERT INTO ensaio.marcas DEFAULT VALUES RETURNING id")
    escrita = datetime.now(timezone.utc)
    ate("o arquivo passar da ultima marca",
        lambda: datetime.now(timezone.utc) - timedelta(seconds=medidas()["backup_wal_idade_segundos"]) > escrita, 240, 3)
    docker("rm", "-f", f"{P}-copia", f"{P}-pg")
    r = repor("segundo")
    assert r.returncode == 0, r.stderr
    contentor = arrancar("segundo")
    voltaram = sql(f"SELECT count(*) FROM ensaio.marcas WHERE id IN ({cedo}, {tarde})", contentor)
    linha = sql("SELECT timeline_id FROM pg_control_checkpoint()", contentor)
    assert (voltaram, linha) == ("2", "3"), (voltaram, linha)
    disse("  segundo restauro: voltou o que o servidor novo escreveu antes e depois de ter copias")


def roubar_a_credencial() -> None:
    disse("quem roubou a credencial da copia apaga tudo o que ela alcanca, e estraga o indice")
    antes = datetime.now(timezone.utc)
    time.sleep(2)
    chaves = {c for c, _ in versoes("base/")}
    for chave in chaves:
        assert s3("DELETE", f"{BUCKET}/{chave}", quem="copia")[0] == 204
    for nome in ("backup.info", "backup.info.copy"):
        assert s3("PUT", f"{BUCKET}/base/backup/kamba/{nome}", b"nada", quem="copia")[0] == 200
    assert repor("apagada").returncode != 0
    r = repor("versoes", "--destino-em", antes.isoformat(timespec="seconds"))
    assert r.returncode == 0, r.stderr
    disse(f"  apagadas {len(chaves)}; com o destino como estava antes, voltaram {json.loads(r.stdout.splitlines()[-1])['ate']}")


def main() -> int:
    global IMAGEM, TEMPO  # noqa: PLW0603
    a = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    a.add_argument("--gib", type=float, default=0.3)
    a.add_argument("--tempo", action="store_true", help="so a perda do servidor")
    a.add_argument("--imagem", help="uma imagem ja construida")
    op = a.parse_args()
    TEMPO = op.tempo
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    IMAGEM = op.imagem or P
    if not op.imagem:
        correr("docker", "build", "-q", "-f", str(RAIZ / "infra/backup/Dockerfile"), "-t", P, str(RAIZ))
    docker("network", "create", P)
    try:
        levantar_o_destino()
        levantar_a_base(op.gib)
        disse(f"base de pe, {int(sql('SELECT sum(pg_database_size(oid)) FROM pg_database')) / 2**30:.1f} GiB")
        marcas = Marcas()
        marcas.start()
        levantar_a_copia()
        t = ate("a primeira copia completa", lambda: medidas()["backup_completa_idade_segundos"] < 1e9, 3600 if TEMPO else 300, 3)
        disse(f"primeira copia completa em {t:.0f} s")
        if not TEMPO:
            t = ate("o restauro conferido", lambda: medidas()["backup_restauro_idade_segundos"] < 1e9, 900, 3)
            disse(f"ensaio mensal do restauro conferido em {t:.0f} s")
            ensaiar_falhas(marcas)
        else:
            ate("o arquivo estar em dia", lambda: medidas()["backup_wal_idade_segundos"] < 90, 3600, 5)
        print(json.dumps(perder_o_servidor(marcas), indent=2))
        if not TEMPO:
            continuar_no_servidor_novo()
            roubar_a_credencial()
        disse("tudo passou")
        return 0
    finally:
        nomes = docker("ps", "-aq", "--filter", f"name={P}").split()
        if nomes:
            docker("rm", "-fv", *nomes)
        volumes = docker("volume", "ls", "-q", "--filter", f"name={P}").split()
        if volumes:
            docker("volume", "rm", *volumes)
        docker("network", "rm", P, falha=False)
        if not op.imagem:
            docker("rmi", P, falha=False)


if __name__ == "__main__":
    sys.exit(main())
