"""A soma das ligacoes a base cabe no `max_connections`? (KAM-494).

Le o `infra/ligacoes.yaml` contra os manifestos gerados dos dois ambientes e contra o codigo. A 2026-12-25 a base de
`staging` recusou ligacoes porque ninguem fazia esta conta: cada servico tinha o seu numero, ou nenhum.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

from . import yaml_estrito

FICHEIRO = Path("infra/ligacoes.yaml")
_CREDENCIAL = re.compile(r"^(?:\w*_DB_URL|KAMBA_DB_NAME|POSTGRES_DATABASE|DATABASE_PASSWORD|DATABASE_URL)=", re.M)
_ABERTURA = re.compile(r"^(?!\s*(?:\*|//|/\*)).*new (?:pg\.)?(?:Client|Pool)\(", re.M)
_ABERTURA_PY = re.compile(r"^[^#\n]*pg8000\.dbapi\.connect\(", re.M)
_CONSUMO = re.compile(r"\bcriar(?:Trabalhadores)?\(\{")
_MAXIMO_DO_CONSUMO = re.compile(r"^\s*maximoDeLigacoes: (\w+),$", re.M)
_CODIGO = ("services/*/src", "packages/core-ts/src", "libs/py-core/src")


def _objectos(raiz: Path, ambiente: str) -> list[dict]:
    objectos: list[dict] = []
    for ficheiro in sorted((raiz / "infra/k3s" / ambiente / "manifestos").glob("*.yaml")):
        lido = yaml_estrito.ler(ficheiro.read_text(encoding="utf-8"))
        objectos += lido.get("items", [lido])
    return objectos


def pods(raiz: Path, ambiente: str) -> dict[str, int]:
    """Quantos Pods de cada servico com credencial da base podem estar ligados ao mesmo tempo."""
    objectos = _objectos(raiz, ambiente)
    segredos = {
        o["metadata"]["name"]: "\n".join(map(str, o["data"].values())) for o in objectos if o["kind"] == "ConfigMap"
    }
    ligam: dict[str, int] = {}
    for o in objectos:
        nome, spec = o["metadata"]["name"], o.get("spec", {})
        if o["kind"] not in ("Deployment", "StatefulSet", "DaemonSet", "CronJob", "Job"):
            continue
        if nome == "postgres" or not _CREDENCIAL.search(segredos.get(f"{nome}-segredos", "")):
            continue
        replicas = spec.get("replicas", 1)
        # Por omissao o Kubernetes sobrepoe os Pods; so o `Recreate` espera que os antigos acabem.
        sobrepoe = o["kind"] == "Deployment" and spec.get("strategy", {}).get("type") != "Recreate"
        ligam[nome] = replicas * 2 if sobrepoe else replicas
    return ligam


def maximo(raiz: Path, parte: dict) -> int:
    """O numero que esta no codigo, no lugar do `#`; ou o escrito, quando o codigo o nao tem."""
    if "#" not in parte.get("texto", ""):
        return parte["maximo"]
    antes, depois = parte["texto"].split("#")
    lidos = re.findall(re.escape(antes) + r"(\d+)" + re.escape(depois), (raiz / parte["ficheiro"]).read_text(encoding="utf-8"))
    if len(lidos) != 1:
        raise ValueError(f"«{parte['texto']}» esta {len(lidos)} vezes em {parte['ficheiro']}")
    return int(lidos[0]) * parte.get("vezes", 1)


def soma(raiz: Path, conta: dict, ligam: dict[str, int]) -> int:
    por_pod = {nome: sum(maximo(raiz, x) for x in partes) for nome, partes in conta["servicos"].items()}
    fora = sum(x["maximo"] for x in conta["fora_dos_manifestos"])
    return fora + sum(por_pod.get(nome, 0) * quantos for nome, quantos in ligam.items())


def tecto(conta: dict) -> int:
    """O que a base da aos servicos, menos a folga."""
    da = conta["max_connections"] - conta["reserved_connections"] - conta["superuser_reserved_connections"]
    return da * (100 - conta["folga_por_cento"]) // 100


def _codigo(raiz: Path) -> Iterator[tuple[str, str]]:
    for pasta in _CODIGO:
        for base in sorted(raiz.glob(pasta)):
            for f in sorted(base.rglob("*.*")):
                if f.suffix in (".ts", ".py"):
                    yield f.relative_to(raiz).as_posix(), f.read_text(encoding="utf-8")


def aberturas(raiz: Path) -> dict[str, int]:
    """Quantas vezes cada ficheiro abre ligacoes, sem os comentarios."""
    return {
        nome: n
        for nome, texto in _codigo(raiz)
        if (n := len((_ABERTURA if nome.endswith(".ts") else _ABERTURA_PY).findall(texto)))
    }


def consumos(raiz: Path) -> list[tuple[str, str]]:
    """Cada consumidor de eventos, pelo ficheiro, e o nome do maximo dele."""
    achados = []
    for nome, texto in _codigo(raiz):
        if not nome.startswith("services/") or not (quantos := len(_CONSUMO.findall(texto))):
            continue
        ditos = _MAXIMO_DO_CONSUMO.findall(texto)
        achados += [(nome, m) for m in ditos + ["LIGACOES_POR_CONSUMIDOR"] * (quantos - len(ditos))]
    return sorted(achados)


def achados(raiz: Path, conta: dict, pods_por_ambiente: dict[str, dict[str, int]]) -> Iterator[str]:
    servicos = conta["servicos"]
    for ambiente, ligam in pods_por_ambiente.items():
        for nome in sorted(ligam.keys() - servicos.keys()):
            yield f"{ambiente}: o {nome} liga a base e nao esta no {FICHEIRO}"
        total, limite = soma(raiz, conta, ligam), tecto(conta)
        if total > limite:
            yield f"{ambiente}: os servicos podem abrir {total} ligacoes, e com a folga cabem {limite}"
        [postgres] = [
            o for o in _objectos(raiz, ambiente) if o["kind"] == "Deployment" and o["metadata"]["name"] == "postgres"
        ]
        argumentos = postgres["spec"]["template"]["spec"]["containers"][0]["args"]
        for parametro in ("max_connections", "reserved_connections"):
            if f"{parametro}={conta[parametro]}" not in argumentos:
                yield f"{ambiente}: a base nao arranca com {parametro}={conta[parametro]}"
    for nome in sorted(servicos.keys() - set().union(*pods_por_ambiente.values())):
        yield f"o {nome} esta no {FICHEIRO} e nao liga a base em nenhum ambiente"
    for nome, partes in servicos.items():
        for parte in partes:
            if "texto" in parte and "#" not in parte["texto"]:
                if parte["texto"] not in (raiz / parte["ficheiro"]).read_text(encoding="utf-8"):
                    yield f"{nome}, {parte['nome']}: «{parte['texto']}» nao esta em {parte['ficheiro']}"
    ha_consumos = consumos(raiz)
    ditos = sorted((x["ficheiro"], x["maximo"]) for x in conta["consumos"])
    if ha_consumos != ditos:
        trocas = sorted(set(map(str, ha_consumos)) ^ set(map(str, ditos))) or ["o numero deles"]
        yield f"os consumidores de eventos nao sao os do {FICHEIRO}: {', '.join(trocas)}"
    contadas = aberturas(raiz)
    escritas = {x["ficheiro"]: x["quantas"] for x in conta["aberturas"]}
    for ficheiro in sorted(contadas.keys() | escritas.keys()):
        ha, diz = contadas.get(ficheiro, 0), escritas.get(ficheiro, 0)
        if ha != diz:
            yield f"{ficheiro}: abre ligacoes em {ha} sitio(s), e o {FICHEIRO} conta {diz}"
