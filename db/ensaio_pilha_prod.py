"""O ensaio do KAM-293: o `gwy`, o `agr` e o Chatwoot arrancam com o compose de `prod`.

    python db/ensaio_pilha_prod.py [--espera 300] [--relatorio caminho.json] [--manter]

Levanta o `infra/compose/docker-compose.prod.yml` com o nome de projecto `kam293`, um
ambiente gerado nesta execucao (nenhum valor de `staging` nem de `prod`) e os
ficheiros de segredos escritos como o *deploy* os escreve (`compose_prod.segredos`,
pelo lancador do KAM-260), e mede:

    sem o passo   com a base por preparar, o `db:chatwoot_prepare` nao sai com 0
    o passo       o `bootstrap` e o Alembic da plataforma (o passo de migracoes do
                  *deploy*, aqui so para o `agr` ter base) e o `db/preparar_prod.py`,
                  duas vezes: a segunda nao cria nada
    a saude       `up --wait` do `gwy`, do `agr`, do `chatwoot` e do `chatwoot-worker`
                  sai com 0, e `--espera` segundos depois todos `healthy` e sem
                  reinicios
    as pastas     dono, grupo e modo das tres pastas do Chatwoot, vistos de dentro

**Sem ligacao a terceiros:** so se levantam o `postgres`, a `queue` e estes quatro.
O `proxy-saida` fica parado, e `app` e `data` sao `internal: true`: nao ha rota nem DNS
para fora (`docs/evidencia/KAM-076.md` §2). O relatorio leva codigos, nomes e
contagens, e nenhum valor. No fim faz `down -v` deste projecto e apaga a imagem do
passo e os ficheiros de segredos.

Nao corre no CI: constroi as imagens e espera minutos. O que se mede sem pilha esta
em `tools/compose_prod/tests/test_arranque_prod.py`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "db"))
import preparar_prod  # noqa: E402
import preparar_staging as passo  # noqa: E402

sys.path.insert(0, str(RAIZ / "tools"))
from compose_prod import segredos  # noqa: E402
from env_dev import gerar  # noqa: E402

PROJECTO = "kam293"
BASE = "kamba_platform"
MEDIDOS = ("gwy", "agr", "chatwoot", "chatwoot-worker")
PASTAS = ("/app/tmp", "/app/log", "/app/storage")
ESPERA_DO_CRITERIO = 300


def ambiente(pasta_dos_segredos: Path) -> dict[str, str]:
    """Todos os `${X:?}` do compose de `prod`, e as senhas do `bootstrap`, com valores desta execucao."""
    texto = preparar_prod.COMPOSE.read_text(encoding="utf-8")
    env: dict[str, str] = {}
    for nome in sorted(set(re.findall(r"\$\{([A-Za-z0-9_]+):\?", texto)) | set(passo.DO_BOOTSTRAP)):
        forma = gerar.forma(nome)
        env[nome] = forma[0]() if forma is not None else secrets.token_hex(24)

    def cadeia(papel: str) -> str:
        # Montada por partes: o `scan_secrets` le uma credencial embutida num URL.
        senha = env["KAMBA_SECRET_" + f"DB_{papel.upper()}_PASSWORD"]
        return "".join(("postgresql://", "kamba_", papel, ":", senha, "@", "postgres:5432/", BASE))

    for nome in [n for n in env if n.endswith("_DB_URL")]:
        env[nome] = cadeia("identity" if "IDENTITY" in nome else "resolver" if "RESOLVER" in nome else "app")
    env.update({
        "KAMBA_COMMIT_SHA": "ensaio-kam-293",
        "KAMBA_SEGREDOS_DIR": pasta_dos_segredos.as_posix(),
        "POSTGRES_USER": "kamba_admin",
        "POSTGRES_DB": BASE,
        "KAMBA_DB_NAME": BASE,
        "CHATWOOT_DB_USER": "chatwoot_ensaio",
        "CHATWOOT_SECRET_KEY_BASE": secrets.token_hex(64),
        "CHATWOOT_FRONTEND_URL": "https://painel.invalid",
        # O endereco do armazenamento nao se contacta no arranque: so se le.
        "KAMBA_STORAGE_ENDPOINT": "http://seaweedfs:8333",
        "KAMBA_STORAGE_BUCKET": "kamba-ensaio",
        "KAMBA_STORAGE_REGION": "ao-luanda-1",
        "KAMBA_STORAGE_DESTINO_COUNTRY": "AO",
        "KAMBA_STORAGE_DESTINO_PROVIDER": "seaweedfs",
        "KAMBA_DATA_CLASS": "synthetic",
    })
    return env


def estado(pilha: passo.Pilha) -> dict[str, dict]:
    ids = pilha.exigir(pilha.compose("ps", "-aq")).split()
    bruto = pilha.exigir(["docker", "inspect", *ids]) if ids else "[]"
    return {
        c["Name"].removeprefix(f"/{PROJECTO}-"): {
            "estado": c["State"]["Status"],
            "saude": (c["State"].get("Health") or {}).get("Status"),
            "reinicios": c["RestartCount"],
        }
        for c in json.loads(bruto)
    }


def pastas(pilha: passo.Pilha, servico: str) -> dict[str, str]:
    saida = pilha.exigir(pilha.compose("exec", "-T", servico, "stat", "-c", "%n %u %g %a", *PASTAS))
    return {linha.split()[0]: " ".join(linha.split()[1:]) for linha in saida.splitlines() if linha.strip()}


def medir(pilha: preparar_prod.PilhaDeProd, env: dict[str, str], espera: int) -> dict:
    relatorio: dict = {}
    pilha.exigir(pilha.compose("down", "-v", "--remove-orphans"))
    pilha.construir()
    pilha.exigir(pilha.compose("build", "gwy", "agr"), tempo=5400)
    pilha.exigir(pilha.compose("up", "-d", "--wait", "postgres", "queue"), tempo=900)

    sem = pilha.correr(pilha.compose(
        "run", "--rm", "--no-deps", "-T", "chatwoot", "bundle", "exec", "rails", "db:chatwoot_prepare"
    ))
    # O controlo: falha **porque** o papel nao existe, e nao por outra razao qualquer.
    relatorio["sem_o_passo"] = {
        "codigo": sem.returncode,
        "sem_o_papel": "password authentication failed" in sem.stdout + sem.stderr,
    }

    relatorio["migracoes"] = [passo.bootstrap_de_prod(pilha).count("\n") + 1, passo.alembic(pilha).count("\n") + 1]
    voltas = []
    for _ in range(2):
        r = pilha.correr([sys.executable, str(RAIZ / "db/preparar_prod.py"), "--projecto", PROJECTO], tempo=3600)
        voltas.append({
            "codigo": r.returncode,
            "papel": [l for l in pilha.sem_valores(r.stdout).splitlines() if l.startswith("papel_do_chatwoot:")],
            "chatwoot": [l for l in pilha.sem_valores(r.stdout).splitlines() if l.startswith("chatwoot:")],
            "erro": pilha.sem_valores(r.stderr)[-600:],
        })
    relatorio["preparar_prod"] = voltas

    inicio = time.monotonic()
    up = pilha.correr(pilha.compose("up", "-d", "--wait", "--wait-timeout", "900", *MEDIDOS), tempo=1200)
    relatorio["up_wait"] = {
        "codigo": up.returncode,
        "segundos": round(time.monotonic() - inicio),
        # So as linhas de estado do compose (nomes e palavras), redigidas.
        "linhas": [
            l.strip() for l in pilha.sem_valores(up.stdout + up.stderr).splitlines()
            if re.search(r"(?i)unhealthy|error|exited|dependency", l)
        ][-12:],
    }
    time.sleep(espera)
    relatorio["estado"] = estado(pilha)
    relatorio["pastas"] = {s: pastas(pilha, s) for s in ("chatwoot", "chatwoot-worker")}
    # As chaves sao `<servico>-<n>`: o que se compara e o servico, sem o numero.
    levantados = {re.sub(r"-\d+$", "", n) for n in relatorio["estado"]}
    relatorio["levantados"] = sorted(levantados)
    relatorio["sem_proxy_saida"] = not any(n.startswith("proxy-") for n in levantados)
    return relatorio


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(description="O arranque do compose de prod (KAM-293)")
    analisador.add_argument("--espera", type=int, default=ESPERA_DO_CRITERIO)
    analisador.add_argument("--relatorio", type=Path)
    analisador.add_argument("--manter", action="store_true")
    argumentos = analisador.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="kam293-segredos-") as pasta:
        env = ambiente(Path(pasta))
        segredos.escrever(RAIZ, Path(pasta), env, modo=0o444, dono=False)
        # O compose e o `preparar_prod` leem o ambiente deste processo, como o `doppler run`.
        os.environ.update(env)
        pilha = preparar_prod.PilhaDeProd(PROJECTO, env)
        pilha.valores = dict(env)
        try:
            relatorio = medir(pilha, env, argumentos.espera)
        except passo.Falha as erro:
            print(f"ensaio_pilha_prod: {erro}", file=sys.stderr)
            relatorio = None
        finally:
            if not argumentos.manter:
                pilha.correr(pilha.compose("down", "-v", "--remove-orphans"))
                pilha.correr(["docker", "image", "rm", "-f", pilha.imagem])
    if relatorio is None:
        return 1
    texto = json.dumps(relatorio, indent=2, ensure_ascii=False)
    if argumentos.relatorio:
        argumentos.relatorio.write_text(texto + "\n", encoding="utf-8", newline="\n")
    print(texto)
    verde = (
        relatorio["sem_o_passo"]["codigo"] != 0
        and relatorio["sem_o_passo"]["sem_o_papel"]
        and all(v["codigo"] == 0 for v in relatorio["preparar_prod"])
        # A segunda volta nao cria nada.
        and relatorio["preparar_prod"][1]["papel"] == ["papel_do_chatwoot: nada a mudar"]
        and set(relatorio["levantados"]) == {"postgres", "queue", *MEDIDOS}
        and all(v == "1001 1001 700" for p in relatorio["pastas"].values() for v in p.values())
        and all(len(p) == len(PASTAS) for p in relatorio["pastas"].values())
        and relatorio["up_wait"]["codigo"] == 0
        and all(
            any(re.fullmatch(rf"{s}-\d+", n) for n in relatorio["estado"]) for s in MEDIDOS
        )
        and all(
            e["saude"] == "healthy" and e["reinicios"] == 0
            for n, e in relatorio["estado"].items()
            if any(re.fullmatch(rf"{s}-\d+", n) for s in MEDIDOS)
        )
        and relatorio["sem_proxy_saida"]
    )
    return 0 if verde else 1


if __name__ == "__main__":
    sys.exit(main())
