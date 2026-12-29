"""O pgBackRest visto daqui: o ambiente dele, o que ele guarda, e quando se deve uma copia (KAM-575)."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

STANZA = "kamba"
#: `ops/secrets-inventory.yaml`: o par do S3 num valor so, `<id da chave>:<chave secreta>`, uma instancia por perfil.
ESCRITA = "KAMBA_SECRET_BACKUP_REPO_CREDENCIAIS__escrita"
#: O `PGDATA` da imagem do PostgreSQL 18.
PASTA_DA_BASE = "/var/lib/postgresql/18/docker"
LEITURA = "KAMBA_SECRET_BACKUP_REPO_CREDENCIAIS__leitura"

#: A hora UTC da copia diaria e o dia da completa (segunda = 0). 02:00 UTC sao 03:00 em Luanda. *Proposta*.
HORA_DA_COPIA = 2
DIA_DO_COMPLETO = 6


class CopiaFalhou(RuntimeError):
    """A mensagem diz o passo e o codigo. O `texto` do programa tem caminhos e enderecos: nao vai para o registo."""

    def __init__(self, mensagem: str, texto: str = "") -> None:
        super().__init__(mensagem)
        self.texto = texto[-20_000:]


#: (argumentos, prazo em segundos) -> saida.
Correr = Callable[[list[str], float], str]


def ambiente_do_pgbackrest(fonte: Mapping[str, str], *, anfitriao: str, porta: int) -> dict[str, str]:
    """As variaveis que o pgBackRest le. As nossas chaves nao vao em argumentos: um `ps` mostrava-as."""

    def exigir(nome: str) -> str:
        # O compose da vazio o que falta: com destino e sem chave, recusa-se aqui e pelo nome.
        valor = fonte.get(nome, "")
        if not valor:
            raise ValueError(f"ha destino para a copia e falta {nome}")
        return valor

    # O restauro noutro servidor usa a de leitura, que nao escreve no destino.
    credencial = fonte.get(LEITURA) or exigir(ESCRITA)
    chave, separador, segredo = credencial.partition(":")
    if not (chave and separador and segredo):
        raise ValueError("a credencial da copia nao tem a forma <id da chave>:<chave secreta>")
    return {
        **{k: v for k, v in os.environ.items() if not k.startswith(("KAMBA_", "PG"))},
        "PGHOST": fonte.get("KAMBA_DB_HOST", "postgres"),
        "PGPASSWORD": fonte.get("KAMBA_SECRET_DB_COPIA_PASSWORD", ""),
        "PGBACKREST_PG1_USER": "kamba_copia",
        # A base onde o `db/bootstrap.py` da ao papel as funcoes da copia. A copia leva o servidor inteiro.
        "PGBACKREST_PG1_DATABASE": fonte["KAMBA_DB_NAME"],
        "PGBACKREST_PG1_PATH": PASTA_DA_BASE,
        "PGBACKREST_REPO1_TYPE": "s3",
        "PGBACKREST_REPO1_PATH": "/base",
        # O pedido leva o nome do fornecedor, que ha quem encaminhe por ele, e a ligacao vai para o tunel.
        "PGBACKREST_REPO1_S3_ENDPOINT": anfitriao,
        "PGBACKREST_REPO1_STORAGE_HOST": f"http://127.0.0.1:{porta}",
        "PGBACKREST_REPO1_S3_URI_STYLE": "path",
        "PGBACKREST_REPO1_S3_BUCKET": exigir("KAMBA_COPIA_BUCKET"),
        "PGBACKREST_REPO1_S3_REGION": exigir("KAMBA_COPIA_REGIAO"),
        "PGBACKREST_REPO1_S3_KEY": chave,
        "PGBACKREST_REPO1_S3_KEY_SECRET": segredo,
        "PGBACKREST_REPO1_CIPHER_PASS": exigir("KAMBA_SECRET_BACKUP_REPO_CIFRA_PASSPHRASE"),
    }


def executar(passo: str, comando: list[str], ambiente: Mapping[str, str], prazo: float) -> str:
    """O que o programa escreveu, ou `CopiaFalhou` com o passo e o texto dele."""
    with subprocess.Popen(
        comando, env=dict(ambiente), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        # Com a chave da cifra errada, o pgBackRest mostra os octetos que nao percebeu.
        text=True, encoding="utf-8", errors="replace",
    ) as processo:
        try:
            saida, erro = processo.communicate(timeout=prazo)
        except subprocess.TimeoutExpired as exc:
            raise CopiaFalhou(f"{passo}: passou de {prazo:.0f} s") from exc
        finally:
            if processo.poll() is None:
                processo.kill()
    if processo.returncode != 0:
        raise CopiaFalhou(f"{passo}: saiu com {processo.returncode}", saida + erro)
    return saida


def corredor(ambiente: Mapping[str, str], falhas: Path | None = None) -> Correr:
    """`falhas` e a pasta onde fica o texto do pgBackRest quando um comando falha."""

    def correr(argumentos: list[str], prazo: float) -> str:
        qual = next(a for a in argumentos if not a.startswith("--"))
        try:
            return executar(qual, ["pgbackrest", f"--stanza={STANZA}", *argumentos], ambiente, prazo)
        except CopiaFalhou as falha:
            if falhas is not None:
                (falhas / f"falha-{qual}.txt").write_text(f"{falha}\n{falha.texto}", encoding="utf-8")
            raise

    return correr


@dataclass(frozen=True)
class Guardado:
    """O que o destino tem: o fim da ultima copia, o da ultima completa, e o tamanho da base."""

    ultima: datetime | None = None
    completa: datetime | None = None
    octetos: int = 0
    no_destino: int = 0
    #: A linha temporal da ultima copia. Um restauro abre outra.
    linha: int | None = None
    #: O segmento mais avancado que la esta, para se saber se um restauro chegou ao fim.
    segmento: str | None = None


def ler_guardado(saida: str) -> Guardado:
    """O que o `pgbackrest info` diz que la esta.

    Com o destino em baixo ele sai a 0 na mesma, sem copias e com o estado 99: lido como «nao ha copias», pedia
    uma completa no meio da avaria. So conta o 0 (ha copias) e o 2 (ainda nenhuma).
    """
    [da_base] = [s for s in json.loads(saida, strict=False) if s.get("name") == STANZA] or [{}]
    codigo = da_base.get("status", {}).get("code")
    if codigo not in (0, 2):
        raise CopiaFalhou(f"o destino nao se deixou ler (estado {codigo})", saida)
    copias = da_base.get("backup", [])
    # Uma copia com paginas estragadas nao conta como copia.
    boas = [c for c in copias if not c.get("error")]
    if not boas:
        return Guardado()

    def fim(c: dict) -> datetime:
        return datetime.fromtimestamp(c["timestamp"]["stop"], timezone.utc)

    ultima = max(boas, key=fim)
    completas = [fim(c) for c in boas if c["type"] == "full"]
    info = ultima["info"]
    return Guardado(
        fim(ultima), max(completas, default=None), info["size"], info["repository"].get("size", 0),
        int(ultima["archive"]["start"][:8], 16),
        max((a["max"] for a in da_base.get("archive", []) if a.get("max")), default=None),
    )


def copia_da_linha(saida: str, linha: int, ate: datetime | None) -> str:
    """A ultima copia que serve para seguir a linha temporal `linha`: sem isto o pgBackRest escolhe a mais nova de todas."""
    boas = [
        c for s in json.loads(saida, strict=False) if s.get("name") == STANZA for c in s.get("backup", [])
        if not c.get("error") and int(c["archive"]["start"][:8], 16) <= linha
        and (ate is None or c["timestamp"]["stop"] <= ate.timestamp())
    ]
    if not boas:
        raise CopiaFalhou(f"o destino nao tem uma copia que sirva para a linha temporal {linha}")
    return max(boas, key=lambda c: c["timestamp"]["stop"])["label"]


def copia_devida(
    guardado: Guardado, agora: datetime, *, houve_perda: bool = False, linha: int | None = None
) -> str | None:
    """`full`, `diff`, `incr` ou nada. Uma hora marcada que passou sem copia fica em divida ate se fazer.

    `linha` e a linha temporal em que a base escreve. As copias de outra nao servem para voltar ao que se
    escreveu nesta.
    """
    diaria = agora.replace(hour=HORA_DA_COPIA, minute=0, second=0, microsecond=0)
    if diaria > agora:
        diaria -= timedelta(days=1)
    semanal = diaria - timedelta(days=(diaria.weekday() - DIA_DO_COMPLETO) % 7)
    if guardado.completa is None or guardado.completa < semanal:
        return "full"
    if linha is not None and linha != guardado.linha:
        return "full"
    if guardado.ultima is None or guardado.ultima < diaria:
        return "diff"
    # A retencao conta diferenciais: uma a mais por cada perda expulsava as diarias e encurtava os 7 dias.
    return "incr" if houve_perda else None
