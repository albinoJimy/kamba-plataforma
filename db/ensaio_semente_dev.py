"""O ensaio do KAM-266: a semente numa pilha de dev levantada, e medida.

    python db/ensaio_semente_dev.py --projecto nome [--env .env] [--relatorio r.json]

Com a pilha de pe, com o perfil `consumidores` e a base **sem semente** (volumes
limpos). Mede o que o `db/tests/test_semente_dev.py` nao pode:

    a corrida      o comando sai com 0 e imprime so o JSON de identificadores e
                   contagens: nenhum valor do `.env` sai
    a repeticao    a segunda corrida sai com 0, com os mesmos identificadores, as
                   mesmas contagens e o mesmo criptograma, sem um evento a mais
    o token        o `clienteDaGraphPorCanal` abre a credencial no contentor do
                   consumidor, e outro tenant nao; com a credencial tirada do
                   ambiente dele, deixa de abrir (o controlo)
    o indice       cada oferta publicada tem a linha visivel, e cada linha tem o
                   evento consumido pelo `idx`; nada vai a DLQ, nada fica bloqueado
    o Piloto       o `worker-canal-entrada`, que corre a guarda do ADR-011 com
                   `KAMBA_FASE=piloto`, reinicia-se e fica saudavel com a semente
    sem LLM        o `dat.llm_call_log` fica vazio
    as recusas     com `KAMBA_ENV` trocada, ausente, ou sem a pilha, o comando sai
                   com 2

Nao corre no CI: precisa da pilha. O relatorio leva codigos, nomes e contagens.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import semente_dev as semente  # noqa: E402

sys.path.insert(0, str(semente.RAIZ / "tools"))
from env_dev import gerar  # noqa: E402

#: Um valor mais curto do que isto (uma porta, um nome) aparece em texto qualquer.
SEGREDO_MINIMO = 12


def _comando(*args: str, ambiente: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(Path(semente.__file__)), *args], cwd=semente.RAIZ, capture_output=True,
        text=True, encoding="utf-8", timeout=1800, env=ambiente,
    )


def _sql(pilha: semente.Pilha, admin: dict[str, str], consulta: str) -> list[str]:
    r = pilha.correr(
        "exec", "-T", "postgres", "psql", "-U", admin["POSTGRES_USER"], "-d", admin["KAMBA_DB_NAME"],
        "-v", "ON_ERROR_STOP=1", "-At", "-c", consulta,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-500:])
    return r.stdout.split()


def _um(pilha: semente.Pilha, admin: dict[str, str], consulta: str) -> int:
    return int(_sql(pilha, admin, consulta)[0])


DO_TENANT = f"tenant_id = '{semente.TENANT}'"
#: Um evento esta no *outbox*, no arquivo, ou nos dois: conta-se uma vez.
EVENTOS = (
    f"SELECT count(*) FROM (SELECT event_id FROM platform.events_outbox WHERE {DO_TENANT} "
    f" UNION SELECT event_id FROM platform.events_log WHERE {DO_TENANT}) AS e"
)


def medir(pilha: semente.Pilha, env: Path, base: list[str]) -> dict:
    admin = gerar.ler(env.read_text(encoding="utf-8"))
    r: dict[str, object] = {
        "tenants_antes": _um(pilha, admin, f"SELECT count(*) FROM platform.tenants WHERE id = '{semente.TENANT}'")
    }
    primeira = _comando(*base)
    valores = gerar.ler(env.read_text(encoding="utf-8"))
    segredos = [v for n, v in valores.items() if n.startswith(("KAMBA_SECRET_", "POSTGRES_PASSWORD")) and len(v) >= SEGREDO_MINIMO]
    r["primeira"] = {
        "saida": primeira.returncode,
        "stderr": primeira.stderr[-300:],
        "segredos_procurados": len(segredos),
        "segredos_na_saida": sum(s in primeira.stdout + primeira.stderr for s in segredos),
        **(json.loads(primeira.stdout) if primeira.returncode == 0 else {}),
    }
    eventos = _um(pilha, admin, EVENTOS)
    segunda = _comando(*base)
    depois = gerar.ler(env.read_text(encoding="utf-8"))
    r["segunda"] = {
        "saida": segunda.returncode,
        "igual": segunda.returncode == 0
        and {**json.loads(segunda.stdout), "credencial": None} == {**json.loads(primeira.stdout), "credencial": None},
        "credencial": json.loads(segunda.stdout)["credencial"] if segunda.returncode == 0 else None,
        "env_igual": depois == valores,
        "eventos_a_mais": _um(pilha, admin, EVENTOS) - eventos,
    }
    r["indice"] = {
        "publicadas": _um(pilha, admin, f"SELECT count(*) FROM platform.offer_terms WHERE {DO_TENANT} AND estado = 'publicado'"),
        "visiveis": _um(pilha, admin, f"SELECT count(*) FROM idx.search_doc WHERE {DO_TENANT} AND visivel"),
        "com_stock": _um(
            pilha, admin, f"SELECT count(*) FROM platform.offer_terms WHERE {DO_TENANT} AND stock_quantidade > 0"
        ),
        # Cada publicada, com o `catalog.product_changed` dela consumido pelo `idx`.
        "com_evento_consumido": _um(
            pilha, admin,
            "SELECT count(DISTINCT l.envelope->'payload'->>'sku') FROM platform.events_log l "
            "  JOIN platform.events_consumed c ON c.event_id = l.event_id AND c.consumer = 'idx' "
            f" WHERE l.{DO_TENANT} AND l.tipo = 'catalog.product_changed' "
            "   AND l.envelope->'payload'->>'estado' = 'publicado'",
        ),
        "dlq": _um(pilha, admin, f"SELECT count(*) FROM platform.events_dlq WHERE {DO_TENANT}"),
        "por_publicar": _um(pilha, admin, f"SELECT count(*) FROM platform.events_outbox WHERE {DO_TENANT} AND publicado_at IS NULL"),
    }
    # O controlo do *token*: o mesmo codigo, com a credencial tirada do ambiente.
    r["token"] = {
        "com": pilha.json_de(
            "exec", "-T", "-w", "/app/services/worker-canal", semente.CONSUMIDOR, "node",
            "--input-type=module", "-e", semente.ABRIR,
            semente.TENANT, semente.CANAL, semente.PHONE_NUMBER_ID, semente.OUTRO_TENANT,
        ),
        "sem": pilha.json_de(
            "exec", "-T", "-e", f"{semente.VARIAVEL_DO_CANAL}=", "-w", "/app/services/worker-canal",
            semente.CONSUMIDOR, "node", "--input-type=module", "-e", semente.ABRIR,
            semente.TENANT, semente.CANAL, semente.PHONE_NUMBER_ID, semente.OUTRO_TENANT,
        ),
    }
    r["piloto"] = {
        "restart": pilha.correr("restart", "worker-canal-entrada").returncode,
        "up": pilha.correr("up", "--detach", "--wait", "--no-deps", "worker-canal-entrada").returncode,
    }
    r["llm_call_log"] = _um(pilha, admin, "SELECT count(*) FROM dat.llm_call_log")
    sem_variavel = env.with_name("sem-kamba-env.env")
    sem_variavel.write_text(
        "".join(f"{n}={v}\n" for n, v in valores.items() if n != "KAMBA_ENV"), encoding="utf-8", newline="\n"
    )
    try:
        limpo = {k: v for k, v in os.environ.items() if k != "KAMBA_ENV"}
        # O que cada recusa tem de nomear: um 2 de outra recusa nao prova esta.
        corridas = {
            "prod": ("'prod'", _comando(*base, ambiente={**limpo, "KAMBA_ENV": "prod"})),
            "ausente": ("nao esta definida", _comando("--env", str(sem_variavel), *base[2:], ambiente=limpo)),
            "sem_pilha": (
                "nao esta de pe", _comando("--env", str(env), "--projecto", "kam266-nao-existe", ambiente=limpo),
            ),
            # E a de dentro, no contentor: a base que nao e a da pilha.
            "outra_base": ("KAMBA_DB_HOST", pilha.correr(
                "run", "--rm", "--no-deps", "-T", "-v",
                f"{Path(semente.__file__).resolve().as_posix()}:/app/db/semente_dev.py:ro",
                "-e", "KAMBA_ENV=dev", "-e", "KAMBA_DB_HOST=base.example.test",
                "-e", "KAMBA_SECRET_COM_INTERNAL_TOKEN=x", "--entrypoint", "python",
                semente.PASSO_DA_BASE, "db/semente_dev.py", "--dentro", "semear", "--kid", "dev1",
            )),
        }
        r["recusas"] = {n: [c.returncode, texto in c.stderr] for n, (texto, c) in corridas.items()}
    finally:
        sem_variavel.unlink()
    return r


def avaliar(r: dict) -> dict[str, bool]:
    ofertas = len(semente.OFERTAS)
    return {
        "base_limpa": r["tenants_antes"] == 0,
        "primeira": r["primeira"]["saida"] == 0
        and r["primeira"]["segredos_procurados"] >= 30
        and r["primeira"]["segredos_na_saida"] == 0
        and r["primeira"]["credencial"] == "cifrada"
        and all(v > 0 for v in r["primeira"]["contagens"].values()),
        "segunda": r["segunda"]
        == {"saida": 0, "igual": True, "credencial": "ja abria", "env_igual": True, "eventos_a_mais": 0},
        "indice": r["indice"]
        == {
            "publicadas": ofertas, "visiveis": ofertas, "com_stock": ofertas,
            "com_evento_consumido": ofertas, "dlq": 0, "por_publicar": 0,
        },
        "token": r["token"] == {"com": semente.ABRIU, "sem": {**semente.ABRIU, "canal": "sem_segredo"}},
        "piloto": r["piloto"] == {"restart": 0, "up": 0},
        "sem_llm": r["llm_call_log"] == 0,
        "recusas": len(r["recusas"]) == 4 and all(v == [2, True] for v in r["recusas"].values()),
    }


def main() -> int:
    analisador = argparse.ArgumentParser(description="O ensaio da semente de dev (KAM-266)")
    analisador.add_argument("--projecto", required=True)
    analisador.add_argument("--env", type=Path, default=semente.RAIZ / ".env")
    analisador.add_argument("--relatorio", type=Path, default=None)
    argumentos = analisador.parse_args()
    env = argumentos.env.resolve()
    pilha = semente.Pilha(env, semente._valores(env), argumentos.projecto)
    relatorio = medir(pilha, env, ["--env", str(env), "--projecto", argumentos.projecto])
    criterios = avaliar(relatorio)
    relatorio["criterios"] = criterios
    texto = json.dumps(relatorio, indent=2, ensure_ascii=False)
    print(texto)
    if argumentos.relatorio:
        argumentos.relatorio.write_text(texto + "\n", encoding="utf-8", newline="\n")
    return 0 if all(criterios.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
