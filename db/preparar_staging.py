"""O passo da base e do armazenamento de `staging` (KAM-273).

    docker compose --env-file F -f infra/compose/docker-compose.staging.yml \\
        --profile sto-proprio up -d --wait postgres queue seaweedfs
    python db/preparar_staging.py --env-file F [--projecto kamba-staging]
    docker compose --env-file F -f infra/compose/docker-compose.staging.yml \\
        --profile sto-proprio up -d --wait

Sete passos, por esta ordem, e **o primeiro que falha para tudo**: o codigo de
saida e 1, o nome dele sai no `stderr` com os que ficaram por correr, e a pilha nao
se levanta. Cada passo repete-se sem estragar o que esta feito: corrige-se a causa e
corre-se outra vez do principio.

    bootstrap   `db/bootstrap.py`: os papeis da plataforma e a base do LiteLLM
    alembic     `alembic upgrade head`: o esquema da plataforma
    subscricoes `db/subscricoes.py`: as linhas de `evt_subscricoes` dos
                consumidores de pagamentos (KAM-279); a lista e a mesma em `prod`
    consentimento `db/consentimento_staging.py`: o texto do aviso de `transacao`, se
                nao ha nenhum vigente (KAM-333); sem ele a loja fica muda
    papel       `db/papel_do_chatwoot.py`: o papel, a base e as extensoes do Chatwoot
    chatwoot    `rails db:chatwoot_prepare`, na imagem e com o ambiente do servico;
                e a semente dele conferida, porque uma segunda corrida nao a repoe
    bucket      o *bucket* do STO no `seaweedfs`, se o endpoint for o dele

**So serve um ficheiro de ambiente que o compose leia igual.** Um valor que o compose
interpole (`$`) ou desescape, e uma variavel que ja esteja no ambiente deste processo
com outro valor (o ambiente ganha ao `--env-file` no compose), recusam-se com 2: a
base ficava com uma senha e os servicos com outra.

Os cinco primeiros correm num contentor da imagem de `db/Dockerfile`, na rede
`data` do projecto, com **so** as variaveis que leem e pelo nome (`-e NOME`): nenhum
valor vai em argumento, e o que se imprime sai sem os valores do ficheiro. O `dev`
tem o servico `migracoes` para isto; `staging` nao, para que a pilha que se ensaia
tenha os servicos de `prod` e nao um a mais.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import urllib.parse
from collections.abc import Callable, Mapping
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
COMPOSE = RAIZ / "infra" / "compose" / "docker-compose.staging.yml"
PROJECTO = "kamba-staging"
STO = "seaweedfs"
PERFIL_DO_STO = ("--profile", "sto-proprio")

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
#: So em producao: `staging` nao tem copia (ADR-L013). Sem ela o papel nao nasce, e a base nunca se copia (KAM-575).
DO_BOOTSTRAP_DE_PROD = (*DO_BOOTSTRAP, "KAMBA_SECRET_" + "DB_COPIA_PASSWORD")
#: As que o bootstrap usa se la estiverem. Sem as da pagina dos gestores, os papeis dela ficam sem entrar (KAM-652, KAM-654).
DO_BOOTSTRAP_SE_HOUVER = ("KAMBA_SECRET_" + "DB_GESTAO_PASSWORD", "KAMBA_SECRET_" + "DB_GESTAO_PORTEIRO_PASSWORD")
DO_ALEMBIC = ("KAMBA_DB_NAME", "KAMBA_SECRET_" + "DB_MIGRATOR_PASSWORD")
DO_PAPEL = (*COMUNS, "CHATWOOT_DB_USER", "CHATWOOT_DB_PASSWORD")
#: As que o papel le se la estiverem.
DO_PAPEL_SE_HOUVER = ("CHATWOOT_DB", "POSTGRES_DB")

_BUCKET = re.compile(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")


class Falha(RuntimeError):
    """Um passo que nao acabou. A mensagem nunca leva um valor do ambiente."""


class AmbienteRecusado(RuntimeError):
    """Um ficheiro de ambiente que o compose leria de outra forma. So nomes."""


def ler_ambiente(texto: str, processo: Mapping[str, str]) -> dict[str, str]:
    """`nome -> valor`, ou recusa pelo nome o que o compose nao leria igual."""
    linhas = gerar.linhas(texto)
    mudados = sorted({x.nome for x in linhas if x.mudado})
    if mudados:
        raise AmbienteRecusado("o compose muda o valor (`$` ou `\\`): " + ", ".join(mudados))
    valores = {x.nome: x.valor for x in linhas}
    outros = sorted(n for n, v in valores.items() if processo.get(n, v) != v)
    if outros:
        raise AmbienteRecusado("estao no ambiente deste processo com outro valor: " + ", ".join(outros))
    return valores


class Pilha:
    def __init__(self, env: Path, projecto: str, *sobrepor: Path) -> None:
        self.env = env
        self.projecto = projecto
        self.sobrepor = sobrepor
        self.valores = ler_ambiente(env.read_text(encoding="utf-8"), os.environ)
        self.imagem = f"{projecto}-passo-da-base"

    def compose(self, *args: str) -> list[str]:
        return [
            "docker", "compose", "-p", self.projecto, "--env-file", str(self.env),
            *(x for f in (COMPOSE, *self.sobrepor) for x in ("-f", str(f))), *args,
        ]

    def correr(
        self, comando: list[str], *, ambiente: Mapping[str, str] | None = None, tempo: float = 3600
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            comando, cwd=RAIZ, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=tempo, env={**os.environ, **(ambiente or {})},
        )

    def sem_valores(self, texto: str) -> str:
        """O texto sem os valores do ficheiro: um erro do Rails pode repetir um URL."""
        for valor in sorted(set(self.valores.values()), key=len, reverse=True):
            if len(valor) >= 8:
                texto = texto.replace(valor, "***")
        return texto

    def exigir(self, comando: list[str], **opcoes) -> str:
        try:
            r = self.correr(comando, **opcoes)
        except subprocess.TimeoutExpired:
            raise Falha("passou do tempo") from None
        if r.returncode != 0:
            raise Falha(f"saiu com {r.returncode}\n{self.sem_valores(r.stdout + r.stderr)[-1500:]}")
        return r.stdout

    def construir(self) -> None:
        self.exigir(["docker", "build", "-q", "-f", "db/Dockerfile", "-t", self.imagem, "."])

    def tem(self, nome: str) -> bool:
        """Ha valor para este nome? A pilha do cluster responde sem o ler."""
        return bool(self.valores.get(nome))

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


def _com_as_que_houver(pilha: Pilha, nomes: tuple[str, ...]) -> tuple[str, ...]:
    return nomes + tuple(n for n in DO_BOOTSTRAP_SE_HOUVER if pilha.tem(n))


def bootstrap(pilha: Pilha) -> str:
    return pilha.na_base(_com_as_que_houver(pilha, DO_BOOTSTRAP), "python", "db/bootstrap.py")


def bootstrap_de_prod(pilha: Pilha) -> str:
    return pilha.na_base(_com_as_que_houver(pilha, DO_BOOTSTRAP_DE_PROD), "python", "db/bootstrap.py")


def alembic(pilha: Pilha) -> str:
    return pilha.na_base(
        DO_ALEMBIC, "python", "-m", "alembic", "-c", "db/migrations/alembic.ini", "upgrade", "head"
    )


def subscricoes(pilha: Pilha) -> str:
    return pilha.na_base(DO_ALEMBIC, "python", "db/subscricoes.py")


def consentimento(pilha: Pilha) -> str:
    return pilha.na_base(DO_ALEMBIC, "python", "db/consentimento_staging.py")


def papel(pilha: Pilha) -> str:
    nomes = DO_PAPEL + tuple(n for n in DO_PAPEL_SE_HOUVER if pilha.valores.get(n))
    return pilha.na_base(nomes, "python", "db/papel_do_chatwoot.py")


#: A semente do Chatwoot, conferida. O `db:chatwoot_prepare` so a corre quando a
#: `ar_internal_metadata` ainda nao existe: falhada a meio, uma segunda corrida dava
#: o passo por acabado sem ela.
SEMENTE = "SELECT count(*) FROM installation_configs"


def chatwoot(pilha: Pilha) -> str:
    pilha.exigir(
        pilha.compose("run", "--rm", "--no-deps", "-T", "chatwoot",
                      "bundle", "exec", "rails", "db:chatwoot_prepare")
    )
    base = pilha.valores.get("CHATWOOT_DB") or "kamba_chatwoot"
    linhas = pilha.exigir(pilha.compose(
        "exec", "-T", "postgres", "psql", "-U", pilha.valores["POSTGRES_USER"], "-d", base, "-Atc", SEMENTE,
    )).strip()
    if linhas == "0":
        raise Falha(
            "o esquema esta la e a semente nao: uma corrida anterior falhou a meio. "
            f"Apague a base do Chatwoot ({base}) e corra outra vez"
        )
    return f"chatwoot: preparado, {linhas} configuracoes de instalacao"


def bucket(pilha: Pilha) -> str:
    anfitriao = urllib.parse.urlsplit(pilha.valores.get("KAMBA_STORAGE_ENDPOINT", "")).hostname
    if anfitriao != STO:
        return "bucket: o endpoint nao e o `seaweedfs` desta pilha, e o *bucket* e de quem o tem"
    if not pilha.exigir(pilha.compose(*PERFIL_DO_STO, "ps", "-q", "--status", "running", STO)).strip():
        raise Falha("o endpoint e o `seaweedfs` desta pilha, e ele nao corre (`--profile sto-proprio`)")
    nome = pilha.valores.get("KAMBA_STORAGE_BUCKET", "")
    if not _BUCKET.fullmatch(nome):
        raise Falha("KAMBA_STORAGE_BUCKET nao tem forma de nome de bucket")
    if nome in buckets(pilha):
        return "bucket: nada a mudar"
    _weed(pilha, f"s3.bucket.create -name {nome}")
    # O `weed shell` sai com 0 tambem quando o comando dele falha.
    if nome not in buckets(pilha):
        raise Falha("o bucket nao apareceu depois de criado")
    return "bucket: criado"


#: KAM-257: o gRPC do `seaweedfs` exige certificado de cliente, e um `exec` nao herda as `WEED_GRPC_*`
#: que a `entrypoint` exporta so para o processo dela. Sem elas o `weed shell` nao sai nem escreve
#: (medido: 91 s parado). O ficheiro e o que a `entrypoint` escreve no `tmpfs` do contentor.
CLIENTE_DO_GRPC = " ".join(
    f"WEED_GRPC_{x}=/tmp/grpc/tls.pem" for x in ("CA", "CLIENT_CERT", "CLIENT_KEY")
)
#: E um `timeout`, para que outra forma de pendurar seja uma falha e nao a hora inteira do passo.
TEMPO_DO_WEED_SHELL = 120


def _weed(pilha: Pilha, comando: str) -> str:
    return pilha.exigir(
        pilha.compose(*PERFIL_DO_STO, "exec", "-T", STO, "sh", "-c",
                      f"echo '{comando}' | {CLIENTE_DO_GRPC} timeout {TEMPO_DO_WEED_SHELL} "
                      "weed shell -master=127.0.0.1:9333")
    )


def buckets(pilha: Pilha) -> set[str]:
    return {x.split()[0] for x in _weed(pilha, "s3.bucket.list").splitlines() if x.strip()}


PASSOS: dict[str, Callable[[Pilha], str]] = {
    "bootstrap": bootstrap,
    "alembic": alembic,
    "subscricoes": subscricoes,
    "consentimento": consentimento,
    "papel": papel,
    "chatwoot": chatwoot,
    "bucket": bucket,
}


def particoes(pilha: Pilha) -> str:
    return pilha.na_base(DO_ALEMBIC, "python", "db/particoes.py", "criar")


#: Os de producao (KAM-574). Sem o `consentimento`, que escreve um texto de ensaio, e com as particoes dos meses
#: seguintes ja no primeiro dia: uma instalacao no fim do mes nao espera pela volta diaria.
PASSOS_DE_PROD: dict[str, Callable[[Pilha], str]] = {
    "bootstrap": bootstrap_de_prod,
    "alembic": alembic,
    "particoes": particoes,
    **{n: p for n, p in PASSOS.items() if n not in ("bootstrap", "alembic", "consentimento")},
}


def preparar(
    pilha: Pilha, passos: Mapping[str, Callable[[Pilha], str]] = PASSOS, quem: str = "preparar_staging"
) -> int:
    """Corre os passos pela ordem. O primeiro que falha para, e diz-se qual."""
    for nome, passo in passos.items():
        try:
            saida = passo(pilha)
        except Falha as erro:
            por_correr = list(passos)[list(passos).index(nome) + 1:]
            print(f"{quem}: o passo `{nome}` falhou: {erro}", file=sys.stderr)
            if por_correr:
                print(f"{quem}: por correr: {', '.join(por_correr)}", file=sys.stderr)
            return 1
        print(f"== {nome}")
        print(saida.rstrip())
    return 0


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(description="O passo da base de staging (KAM-273)")
    analisador.add_argument("--env-file", type=Path, required=True)
    analisador.add_argument("--projecto", default=PROJECTO)
    argumentos = analisador.parse_args(argv)
    try:
        pilha = Pilha(argumentos.env_file.resolve(), argumentos.projecto)
    except (AmbienteRecusado, gerar.ConfiguracaoInvalida) as erro:
        print(f"preparar_staging: o ficheiro de ambiente nao serve: {erro}", file=sys.stderr)
        return 2
    try:
        pilha.construir()
    except Falha as erro:
        print(f"preparar_staging: a imagem do passo nao se construiu: {erro}", file=sys.stderr)
        return 1
    return preparar(pilha)


if __name__ == "__main__":
    sys.exit(main())
