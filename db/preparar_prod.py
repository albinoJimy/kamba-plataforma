"""O papel e a base do Chatwoot em `prod` (KAM-293). Corre-o o *deploy*, antes do `up`.

    doppler run -- python db/preparar_prod.py [--projecto kamba-prod]

Decisao do fundador de 2026-12-03 (D1, opcao A): em `prod` o Chatwoot fica com o
passo de `staging`, ja medido no KAM-273, e nao com o `bootstrap`, um procedimento a
mao ou um servico de uma so corrida. Dois passos, por esta ordem, e **o primeiro que
falha para tudo** (codigo 1, com o nome dele e os que ficaram por correr):

    papel     `db/papel_do_chatwoot.py`, como admin: o papel (LOGIN e mais nada), a
              base dele e as quatro extensoes que o esquema pede. `vector` e
              `pg_stat_statements` nao sao *trusted*: e o admin que as cria, e o
              papel nao pode
    chatwoot  `rails db:chatwoot_prepare`, na imagem e com o ambiente do servico,
              pelo lancador do KAM-260; e a semente conferida

Os dois sao os do `db/preparar_staging.py`, com o compose de `prod`. **A diferenca
e de onde vem os valores:** em `staging` de um ficheiro de ambiente; aqui do
ambiente deste processo, que o `doppler run` do anfitriao enche, como o do `python -m
compose_prod segredos`. O compose le o mesmo ambiente; nada vai num argumento, e o
que se imprime sai sem os valores.

O `bootstrap` e o Alembic da plataforma **nao** estao aqui: sao o passo de migracoes
do *deploy* (KAM-078). Antes deste passo tem de estar o `postgres` de pe (`up -d --wait
postgres`: o papel liga-se a ele, e a semente confere-se por `exec` nele) e os ficheiros
de segredos escritos, porque o `db:chatwoot_prepare` corre pelo lancador.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "db"))
import preparar_staging as passo  # noqa: E402

COMPOSE = RAIZ / "infra" / "compose" / "docker-compose.prod.yml"
PROJECTO = "kamba-prod"

#: As variaveis que o compose de `prod` interpola: so os valores delas se escondem.
_NOMES = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)")


class PilhaDeProd(passo.Pilha):
    """A `Pilha` do passo de `staging`, com o compose de `prod` e o ambiente do processo."""

    def __init__(self, projecto: str, ambiente: Mapping[str, str]) -> None:
        self.projecto = projecto
        self.sobrepor = ()
        nomes = set(_NOMES.findall(COMPOSE.read_text(encoding="utf-8"))) | set(passo.DO_PAPEL)
        self.valores = {n: ambiente[n] for n in nomes if ambiente.get(n)}
        self.imagem = f"{projecto}-passo-da-base"

    def compose(self, *args: str) -> list[str]:
        return ["docker", "compose", "-p", self.projecto, "-f", str(COMPOSE), *args]


PASSOS: dict[str, Callable[[passo.Pilha], str]] = {"papel": passo.papel, "chatwoot": passo.chatwoot}


def main(argv: list[str] | None = None, ambiente: Mapping[str, str] | None = None) -> int:
    analisador = argparse.ArgumentParser(description="O papel e a base do Chatwoot em prod (KAM-293)")
    analisador.add_argument("--projecto", default=PROJECTO)
    argumentos = analisador.parse_args(argv)
    pilha = PilhaDeProd(argumentos.projecto, os.environ if ambiente is None else ambiente)
    try:
        pilha.construir()
    except passo.Falha as erro:
        print(f"preparar_prod: a imagem do passo nao se construiu: {erro}", file=sys.stderr)
        return 1
    return passo.preparar(pilha, PASSOS, "preparar_prod")


if __name__ == "__main__":
    sys.exit(main())
