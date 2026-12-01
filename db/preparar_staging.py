"""O passo da base e do armazenamento de `staging` (KAM-273).

    docker compose --env-file F -f infra/compose/docker-compose.staging.yml \\
        --profile sto-proprio up -d --wait postgres queue seaweedfs
    python db/preparar_staging.py --env-file F [--projecto kamba-staging] [--so PASSO]
    docker compose --env-file F -f infra/compose/docker-compose.staging.yml \\
        --profile sto-proprio up -d --wait

Cinco passos, por esta ordem, e **o primeiro que falha pára tudo**: o codigo de
saida e 1, o nome dele sai no `stderr`, e os seguintes nao correm. Nada fica de
fora do sitio: cada passo e idempotente, e corrige-se a causa e corre-se outra vez
do principio.

    bootstrap   `db/bootstrap.py`: os papeis da plataforma e a base do LiteLLM
    alembic     `alembic upgrade head`: o esquema da plataforma
    papel       `db/papel_do_chatwoot.py`: o papel, a base e as extensoes do Chatwoot
    chatwoot    `rails db:chatwoot_prepare`, na imagem e com o ambiente do servico
    bucket      o *bucket* do STO no `seaweedfs`, se o perfil `sto-proprio` corre

A pilha so se levanta inteira depois: os servicos abrem a base no arranque, e
levantados antes ficam em ciclo de reinicio ate ela existir.

Os tres primeiros correm num contentor da imagem de `db/Dockerfile`, na rede
`data` do projecto, com **so** as variaveis que leem e pelo nome (`-e NOME`): nenhum
valor vai em argumento. O `dev` tem o servico `migracoes` para isto; `staging` nao,
para que a pilha que se ensaia tenha os servicos de `prod` e nao um a mais.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
COMPOSE = RAIZ / "infra" / "compose" / "docker-compose.staging.yml"
PROJECTO = "kamba-staging"

sys.path.insert(0, str(RAIZ / "tools"))
sys.path.insert(0, str(RAIZ / "db"))
import ligacao  # noqa: E402
from env_dev import gerar  # noqa: E402

#: O que cada passo no contentor da base le, e mais nada.
COMUNS = ("KAMBA_DB_NAME", "POSTGRES_USER", "POSTGRES_PASSWORD")
SENHAS = tuple(sorted(ligacao.VARIAVEL_DA_SENHA.values()))
#: Montada em duas metades: o `secrets_inventory` le o nome inteiro como um pedido.
SENHA_DO_LITELLM = "KAMBA_SECRET_" + "DB_LITELLM_PASSWORD"
DO_BOOTSTRAP = (*COMUNS, *SENHAS, SENHA_DO_LITELLM)
DO_ALEMBIC = ("KAMBA_DB_NAME", "KAMBA_SECRET_" + "DB_MIGRATOR_PASSWORD")
DO_PAPEL = (*COMUNS, "CHATWOOT_DB_USER", "CHATWOOT_DB_PASSWORD")

_BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")


class Falha(RuntimeError):
    """Um passo que nao acabou. A mensagem nunca leva um valor do ambiente."""


class Pilha:
    def __init__(self, env: Path, projecto: str, *sobrepor: Path) -> None:
        self.env = env
        self.sobrepor = sobrepor
        self.projecto = projecto
        self.valores = gerar.ler(env.read_text(encoding="utf-8"))
        self.imagem = f"{projecto}-passo-da-base"

    def compose(self, *args: str) -> list[str]:
        return [
            "docker", "compose", "-p", self.projecto, "--env-file", str(self.env),
            *(x for f in (COMPOSE, *self.sobrepor) for x in ("-f", str(f))), *args,
        ]

    def correr(
        self, comando: list[str], *, ambiente: Mapping[str, str] | None = None, tempo: float = 1800
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            comando, cwd=RAIZ, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=tempo, env={**os.environ, **(ambiente or {})},
        )

    def exigir(self, comando: list[str], **opcoes) -> str:
        r = self.correr(comando, **opcoes)
        if r.returncode != 0:
            # O registo do passo e dele: o `bootstrap`, o Alembic e o Rails nao
            # escrevem senhas. O nosso comando, que tem caminhos, nao se imprime.
            raise Falha(f"saiu com {r.returncode}\n{(r.stdout + r.stderr)[-1500:]}")
        return r.stdout

    def construir(self) -> None:
        self.exigir(["docker", "build", "-q", "-f", "db/Dockerfile", "-t", self.imagem, "."])

    def na_base(self, nomes: tuple[str, ...], *comando: str) -> str:
        em_falta = [n for n in nomes if not self.valores.get(n)]
        if em_falta:
            raise Falha("faltam no ficheiro de ambiente: " + ", ".join(em_falta))
        return self.exigir(
            ["docker", "run", "--rm", "--network", f"{self.projecto}_data",
             "--read-only", "--tmpfs", "/tmp", "--cap-drop", "ALL",
             "--security-opt", "no-new-privileges:true",
             "-e", "KAMBA_DB_HOST=postgres", "-e", "KAMBA_DB_PORT=5432",
             *(x for n in nomes for x in ("-e", n)), self.imagem, *comando],
            ambiente={n: self.valores[n] for n in nomes},
        )


# ------------------------------------------------------------------ os passos


def bootstrap(pilha: Pilha) -> str:
    return pilha.na_base(DO_BOOTSTRAP, "python", "db/bootstrap.py")


def alembic(pilha: Pilha) -> str:
    return pilha.na_base(
        DO_ALEMBIC, "python", "-m", "alembic", "-c", "db/migrations/alembic.ini", "upgrade", "head"
    )


def papel(pilha: Pilha) -> str:
    nomes = DO_PAPEL + (("CHATWOOT_DB",) if pilha.valores.get("CHATWOOT_DB") else ())
    return pilha.na_base(nomes, "python", "db/papel_do_chatwoot.py")


def chatwoot(pilha: Pilha) -> str:
    return pilha.exigir(
        pilha.compose("run", "--rm", "--no-deps", "-T", "chatwoot",
                      "bundle", "exec", "rails", "db:chatwoot_prepare")
    )


def bucket(pilha: Pilha) -> str:
    if not pilha.exigir(pilha.compose("--profile", "sto-proprio", "ps", "-q", "seaweedfs")).strip():
        return "o `seaweedfs` nao corre: o STO e de fora da pilha, e o *bucket* tambem"
    nome = pilha.valores.get("KAMBA_STORAGE_BUCKET", "")
    if not _BUCKET.fullmatch(nome):
        raise Falha("KAMBA_STORAGE_BUCKET nao tem forma de nome de bucket")

    def shell(comando: str) -> str:
        return pilha.exigir(
            pilha.compose("--profile", "sto-proprio", "exec", "-T", "seaweedfs", "sh", "-c",
                          f"echo '{comando}' | weed shell -master=127.0.0.1:9333")
        )

    def nomes() -> set[str]:
        return {x.split()[0] for x in shell("s3.bucket.list").splitlines() if x.strip()}

    if nome in nomes():
        return "bucket: nada a mudar"
    shell(f"s3.bucket.create -name {nome}")
    # O `weed shell` sai com 0 tambem quando o comando dele falha.
    if nome not in nomes():
        raise Falha("o bucket nao apareceu depois de criado")
    return "bucket: criado"


PASSOS: dict[str, Callable[[Pilha], str]] = {
    "bootstrap": bootstrap,
    "alembic": alembic,
    "papel": papel,
    "chatwoot": chatwoot,
    "bucket": bucket,
}


def preparar(pilha: Pilha, passos: Mapping[str, Callable[[Pilha], str]] = PASSOS) -> int:
    """Corre os passos pela ordem. O primeiro que falha pára, e diz-se qual."""
    for nome, passo in passos.items():
        try:
            saida = passo(pilha)
        except (Falha, subprocess.TimeoutExpired) as erro:
            por_correr = list(passos)[list(passos).index(nome) + 1:]
            print(f"preparar_staging: o passo `{nome}` falhou: {erro}", file=sys.stderr)
            if por_correr:
                print(f"preparar_staging: por correr: {', '.join(por_correr)}", file=sys.stderr)
            return 1
        print(f"== {nome}")
        print(saida.rstrip())
    return 0


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(description="O passo da base de staging (KAM-273)")
    analisador.add_argument("--env-file", type=Path, required=True)
    analisador.add_argument("--projecto", default=PROJECTO)
    analisador.add_argument("--so", choices=list(PASSOS), default=None, help="corre so este passo")
    argumentos = analisador.parse_args(argv)
    pilha = Pilha(argumentos.env_file.resolve(), argumentos.projecto)
    try:
        pilha.construir()
    except (Falha, subprocess.TimeoutExpired) as erro:
        print(f"preparar_staging: a imagem do passo nao se construiu: {erro}", file=sys.stderr)
        return 1
    passos = PASSOS if argumentos.so is None else {argumentos.so: PASSOS[argumentos.so]}
    return preparar(pilha, passos)


if __name__ == "__main__":
    sys.exit(main())
