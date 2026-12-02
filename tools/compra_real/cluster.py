"""O que o guiao da compra real pede ao cluster: as travas, a conferencia, a saude e a base.

Nada aqui escreve no cluster a nao ser o `Job` das leituras (`base.py`), que a
`PilhaDoCluster` do KAM-294 cria e apaga. **Nunca se pede um Secret:** a API devolve-o
inteiro, valores incluidos, a quem o pede (achado da revisao do KAM-294). Os Deployments
e os ConfigMaps nao levam valores de segredo: os moldes leem-nos do Secret no Pod.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from urllib.parse import urlsplit

from k3s_staging import aplicar, fonte, gerar, lint
from k3s_staging import valores as valores_mod

#: O que o Job das leituras le do Secret do no: o nome da base e o dono dela.
DA_BASE = ("KAMBA_DB_NAME", "POSTGRES_USER", "POSTGRES_PASSWORD")

#: Os sinais de uma peca emulada, um por linha, com a peca do §6 do ADR-L013 que cada um
#: substitui. **Lista fechada:** uma emulacao nova que nenhum destes apanhe entra aqui, com
#: ensaio, antes da corrida seguinte.
#:
#: * o simulador da Meta (`tools/meta-sim`) e o Graph falso do *compose* de `dev` (peca 34);
#: * a variavel que troca a base da Graph (`KAMBA_META_GRAPH_BASE`, peca 27): o consumidor
#:   recusa-a fora de `dev`, e aqui procura-se em todo o lado, porque um Pod que nao arranca
#:   com ela tambem nao devia estar a correr;
#: * a base do facilitador diferente da *sandbox* que o `env.yaml` de `staging` declara
#:   (`facilitador.proxypay_base`, peca 17), ou o adaptador desligado (pecas 16 e 35).
SIMULADORES = ("meta-sim", "graph-falso")
VARIAVEL_DA_GRAPH = "KAMBA_META_GRAPH_BASE"
VARIAVEL_DO_FACILITADOR = "KAMBA_PAY_PROXYPAY_BASE"
VARIAVEL_DO_ADAPTADOR = "KAMBA_PAY_PROXYPAY_ENABLED"

#: Quanto tempo de pe a pilha tem de mostrar sem reiniciar (critério do bloco).
MINUTOS_DE_SAUDE = 10


class Recusado(ValueError):
    """Uma trava, ou o que falta para comecar. Saida 2, e nada se pediu ao cluster."""


@dataclasses.dataclass(frozen=True)
class Achado:
    """Uma peca que nao e a do produto. `peca` e o numero do §6 do ADR-L013."""

    peca: str
    onde: str
    razao: str

    def como_dict(self) -> dict:
        return dataclasses.asdict(self)


# ---------------------------------------------------------------- as travas


def abrir(raiz: Path, ambiente: str, kubeconfig: Path, contexto: str, espera: int,
          cluster_de: Callable[..., aplicar.Cluster] = aplicar.Cluster,
          processo: Mapping[str, str] = os.environ):
    """As duas travas do `aplicar`, pela mesma ordem, e so depois o cluster.

    1. o ambiente: `staging` no argumento, sem que o processo nem a configuracao versionada
       digam outro, e os dados sinteticos;
    2. o cluster: o `--kubeconfig` e um ficheiro proprio, e o `kube-system/kamba-ambiente`
       diz `staging` (KAM-271).
    """
    try:
        aplicar.exigir_staging(ambiente, dict(processo))
        configuracao = valores_mod.Configuracao(raiz)
        aplicar.exigir_staging(ambiente, configuracao.valores)
        aplicar.exigir_ficheiro_proprio(kubeconfig)
    except aplicar.Recusado as erro:
        raise Recusado(str(erro)) from None
    cluster = cluster_de(kubeconfig, contexto, espera)
    try:
        aplicar.exigir_cluster_de_staging(cluster)
    except aplicar.Recusado as erro:
        raise Recusado(str(erro)) from None
    return cluster, configuracao


# ---------------------------------------------------------- a conferencia


def esperado(raiz: Path, imagens: Mapping[str, str]) -> dict[str, list[str]]:
    """{Deployment: [imagem de cada contentor]}, como o `aplicar` os completa."""
    resultado: dict[str, list[str]] = {}
    for objectos in lint.ler(raiz).values():
        for o in objectos:
            if o.get("kind") != "Deployment":
                continue
            origem = o["metadata"].get("annotations", {}).get(gerar.ORIGEM)
            contentores = o["spec"]["template"]["spec"]["containers"]
            resultado[o["metadata"]["name"]] = [
                imagens[origem] if origem and i == 0 else c.get("image", "") for i, c in enumerate(contentores)
            ]
    return resultado


def _variaveis(objecto: dict) -> Iterable[tuple[str, str, str | None]]:
    """(contentor, nome, valor literal ou None) de cada variavel declarada no Pod."""
    spec = objecto.get("spec", {}).get("template", {}).get("spec", {})
    for c in [*spec.get("initContainers", []), *spec.get("containers", [])]:
        for v in c.get("env", []) or []:
            yield c.get("name", "?"), v.get("name", ""), v.get("value")


def _anfitriao(valor: str) -> str:
    texto = valor.strip()
    return ((urlsplit(texto).hostname if "//" in texto else texto.split("/")[0]) or "").lower().rstrip(".")


def conferir(deployments: list[dict], configmaps: list[dict], esperados: Mapping[str, list[str]],
             base_do_facilitador: str) -> list[Achado]:
    """As pecas emuladas ou substituidas. Vazio e «nenhuma»: so entao a corrida pode ser valida."""
    achados: list[Achado] = []
    vistos = {d["metadata"]["name"]: d for d in deployments}
    for nome, d in sorted(vistos.items()):
        imagens = [c.get("image", "") for c in d["spec"]["template"]["spec"].get("containers", [])]
        if any(s in nome or any(s in i for i in imagens) for s in SIMULADORES):
            achados.append(Achado("34", nome, "um simulador da Meta corre na pilha"))
            continue
        if nome not in esperados:
            achados.append(Achado("-", nome, "um Deployment fora dos manifestos versionados"))
            continue
        if imagens != list(esperados[nome]):
            achados.append(Achado("-", nome, "a imagem nao e a dos manifestos e do comando das imagens"))
        for contentor, variavel, valor in _variaveis(d):
            onde = f"{nome}/{contentor}"
            if variavel == VARIAVEL_DA_GRAPH:
                achados.append(Achado("27", onde, f"`{VARIAVEL_DA_GRAPH}` troca a Graph da Meta"))
            elif variavel == VARIAVEL_DO_FACILITADOR and _anfitriao(valor or "") != base_do_facilitador:
                achados.append(Achado("17", onde, "a base do facilitador nao e a sandbox declarada"))
            elif variavel == VARIAVEL_DO_ADAPTADOR and (valor or "").strip().lower() != "true":
                achados.append(Achado("16", onde, "o adaptador do facilitador nao esta ligado"))
    for nome in sorted(set(esperados) - set(vistos)):
        achados.append(Achado("-", nome, "um Deployment dos manifestos nao esta no cluster"))
    for mapa in configmaps:
        nome = mapa.get("metadata", {}).get("name", "?")
        if any(VARIAVEL_DA_GRAPH in str(texto) for texto in (mapa.get("data") or {}).values()):
            achados.append(Achado("27", f"configmap/{nome}", f"`{VARIAVEL_DA_GRAPH}` num molde ou ficheiro"))
    return achados


def base_do_facilitador(raiz: Path) -> str:
    """O FQDN da *sandbox* que o `env.yaml` de `staging` declara. Sem ele, nao se confere."""
    from kamba_yaml import load_file

    dados = load_file(raiz / "infra" / "envs" / "staging" / "env.yaml")
    valor = str((dados.get("facilitador") or {}).get("proxypay_base") or "")
    if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", valor):
        raise Recusado("infra/envs/staging/env.yaml sem `facilitador.proxypay_base`")
    return valor


def ler_do_cluster(cluster, tipo: str) -> list[dict]:
    if tipo not in ("deployments", "configmaps", "pods"):
        raise ValueError(tipo)
    return json.loads(cluster.exigir("get", tipo, "-o", "json"))["items"]


# --------------------------------------------------------------- a saude


@dataclasses.dataclass(frozen=True)
class Amostra:
    """Uma leitura dos Pods: so nomes de Deployment, contagens e identificadores de Pod."""

    prontos: dict[str, tuple[int, int]]
    reinicios: dict[str, int]
    pods: frozenset[str]
    sem_sonda: tuple[str, ...]


def amostrar(deployments: list[dict], pods: list[dict]) -> Amostra:
    """Os Pods dos passos (`Job`) nao contam: acabam, e nao sao a pilha."""
    prontos, sem_sonda = {}, []
    for d in deployments:
        nome = d["metadata"]["name"]
        prontos[nome] = (int(d.get("status", {}).get("readyReplicas") or 0), int(d["spec"].get("replicas", 1)))
        if not all(c.get("readinessProbe") for c in d["spec"]["template"]["spec"].get("containers", [])):
            sem_sonda.append(nome)
    reinicios: dict[str, int] = {}
    uids = set()
    for p in pods:
        dono = (p["metadata"].get("ownerReferences") or [{}])[0].get("kind")
        if dono != "ReplicaSet":
            continue
        servico = p["metadata"].get("labels", {}).get(gerar.NOME, "?")
        estados = p.get("status", {}).get("containerStatuses") or []
        reinicios[servico] = reinicios.get(servico, 0) + sum(int(s.get("restartCount", 0)) for s in estados)
        uids.add(p["metadata"]["uid"])
    return Amostra(prontos, reinicios, frozenset(uids), tuple(sorted(sem_sonda)))


def julgar_saude(primeira: Amostra, segunda: Amostra) -> list[str]:
    """Vazio e verde: todos prontos nas duas, zero reinicios, os mesmos Pods, e uma sonda cada."""
    falhas = []
    for nome, amostra in (("primeira", primeira), ("segunda", segunda)):
        for servico, (prontos, pedidos) in sorted(amostra.prontos.items()):
            if prontos < pedidos:
                falhas.append(f"{servico}: {prontos} de {pedidos} prontos na {nome} amostra")
    for servico, n in sorted(segunda.reinicios.items()):
        if n:
            falhas.append(f"{servico}: {n} reinicio(s)")
    if primeira.pods != segunda.pods:
        falhas.append(f"{len(primeira.pods ^ segunda.pods)} Pod(s) trocados entre as amostras")
    falhas += [f"{s}: sem sonda de prontidao, que e a prova de saude dele" for s in segunda.sem_sonda]
    if not segunda.prontos:
        falhas.append("nenhum Deployment no espaco da pilha")
    return falhas


def resumo_da_saude(primeira: Amostra, segunda: Amostra, minutos: float) -> dict:
    falhas = julgar_saude(primeira, segunda)
    return {
        "deployments": len(segunda.prontos),
        "replicas_prontas": sum(p for p, _ in segunda.prontos.values()),
        "replicas_pedidas": sum(q for _, q in segunda.prontos.values()),
        "reinicios": sum(segunda.reinicios.values()),
        "pods": len(segunda.pods),
        "minutos_entre_amostras": round(minutos, 1),
        "por_servico": {
            s: {"prontos": p, "pedidos": q, "reinicios": segunda.reinicios.get(s, 0)}
            for s, (p, q) in sorted(segunda.prontos.items())
        },
        "falhas": falhas,
        "estado": "verde" if not falhas and minutos >= MINUTOS_DE_SAUDE else "vermelho",
    }


# --------------------------------------------------------------- a base


class _Passo:
    """O que a `PilhaDoCluster` pede a quem a usa (como o do `db/loja_staging.py`)."""

    class Falha(RuntimeError):
        pass

    PERFIL_DO_STO: tuple[str, ...] = ()


FONTE = Path(__file__).with_name("base.py")


def ler_base(raiz: Path, cluster, configuracao, imagens_de: Path | None, passo: str, *args: str) -> dict:
    """`base.py` num Job na imagem da base, com o dono da base lido do Secret do no."""
    servicos = fonte.ler(raiz)
    classificacao = valores_mod.Classificacao(raiz, servicos, configuracao)
    try:
        imagens = aplicar.ler_imagens(raiz, imagens_de, servicos.values())
        aplicar.exigir_valores_no_cluster(cluster, classificacao)
    except aplicar.Recusado as erro:
        raise Recusado(str(erro)) from None
    resolvedor = cluster.exigir("get", "service", gerar.DNS, "-o", "jsonpath={.spec.clusterIP}").strip()
    pilha = aplicar.PilhaDoCluster(cluster, _Passo, classificacao, imagens, servicos, resolvedor)
    saida = pilha.na_base(DA_BASE, "python", "-c", FONTE.read_text(encoding="utf-8"), passo, *args)
    try:
        return json.loads(saida.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        raise _Passo.Falha("o trabalho da base nao devolveu o que se esperava") from None


def imagens_esperadas(raiz: Path, imagens_de: Path | None) -> dict[str, list[str]]:
    servicos = fonte.ler(raiz)
    try:
        return esperado(raiz, aplicar.ler_imagens(raiz, imagens_de, servicos.values()))
    except aplicar.Recusado as erro:
        raise Recusado(str(erro)) from None
