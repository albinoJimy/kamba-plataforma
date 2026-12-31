"""Gate 17 em `staging`: o deploy pelo `aplicar`, e a reversao automatica (KAM-078).

    python -m release --root .. staging --ambiente staging --kubeconfig F --contexto C [--imagens F]
        [--espera S] [--sonda URL]

O deploy e o do `k3s_staging aplicar`, sem copia: as mesmas travas (so `staging`, um
`--kubeconfig` proprio, o cluster a dizer que e `staging`, nunca ler um Secret), a base
primeiro e a pilha depois, cada imagem nossa por *digest*. O que este modulo acrescenta e o
que o `aplicar` nao faz quando um servico nao fica pronto no prazo: **reverte**, sem ninguem.

## O *rolling* e do cluster, e a unidade aqui e o Deployment

O criterio pede «esvaziar, actualizar, verificar `/healthz`, passar a outra», uma replica
de cada vez. No k3s isso e o `RollingUpdate` dos Deployments de **duas** replicas: o
`maxSurge` de 25% da uma replica nova e o `maxUnavailable` de 25% da zero, pelo que o
controlador sobe uma, espera pela sonda de prontidao (o `/healthz`), e so entao manda
`SIGTERM` a uma antiga. Nesses, uma replica nova que nunca fica pronta **nunca recebe
trafego** e as antigas continuam a servir. Os de **uma** replica sao `Recreate`
(`gerar.py`): param, e uma release partida deixa-os em baixo ate a reversao. Os do
`SOBREPOEM` (`gerar.py`) sao a excepcao: uma replica, mas o novo fica pronto antes de o antigo parar. Servicos
diferentes rolam ao mesmo tempo; as duas replicas do mesmo servico nunca. O `rolling.rolar`
fica para um anfitriao sem controlador (o *compose*).

## A reversao

Antes da primeira escrita guarda-se, de cada Deployment, a revisao e o modelo do Pod, e de
cada `CronJob` o modelo; e, antes de escrever cada `ConfigMap`, o que la estava (KAM-560). Se o `aplicar` falha, levanta, ou a verificacao pos-deploy falha,
cada Deployment cujo **modelo** mudou volta a **revisao de antes** (`rollout undo
--to-revision`); cada `CronJob` que mudou recebe o modelo de antes por inteiro, e cada
`CronJob` novo sai. Os `ConfigMap` repoem-se primeiro: o molde dos segredos e os ficheiros vivem
neles, e nao na revisao, e uma versao anterior com o molde da nova nao arranca. Depois espera-se que os Deployments fiquem prontos. Um Deployment que
nao existia antes nao tem para onde voltar, e a reversao diz `reversao_falhou`.

Compara-se o modelo, e nao a anotacao `deployment.kubernetes.io/revision`: a anotacao
escreve-a o controlador depois, e um `apply` que falha a meio pode ser fotografado antes
de ela mudar (achado da revisao adversarial).

## O pre-pull (KAM-422)

Antes da primeira escrita, e depois das travas do `aplicar`, um `Job` descartavel traz ao no
as nossas imagens desta release, cada uma num contentor que so faz `exit 0`, e espera que
acabe; apaga-se no fim, passe ou falhe. Sem isto, o pull entrava no prazo de cada Deployment:
a 2026-12-22 o `agr` gastou 1 min 57 s so a puxar a imagem nova, e a release reverteu sem
defeito nenhum. Se o `Job` nao acaba em `PRAZO_DO_PREPULL_S`, nada se escreveu e a release
nao avanca: o desfecho e `prepull_falhou`, e nao `revertido`. Decisao do fundador de
2026-12-22 («Pre-puxar (Recomendado)»), que muda o que o gate 17 corre e nao o criterio.

O tempo mede-se **do momento em que o `aplicar` escreveu os servicos** (a release ficou
no ar) ate ao fim da reversao; o tecto e o do criterio, 300 s (*proposta*). Por isso o
`--espera` por omissao e 120 s por replica, e nao os 900 do `aplicar` (KAM-424).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from k3s_staging import aplicar, gerar

from . import consola, puxar
from .rolling import PRAZO_DE_REVERSAO_S

#: Segundos que cada servico tem para ficar pronto, **por replica** (KAM-424, decisao do
#: fundador de 2026-12-22, «ESPERA_S por replica»). *Proposta*: com dois servicos de uma
#: replica que falham, a deteccao e a reversao cabem nos 300 s do criterio; com os de duas
#: replicas, a espera dobra e uma so que falhe ja passa do tecto (o `dentro_do_prazo` di-lo). O `litellm`
#: tem tres (`gerar.ESPERAS`, KAM-567), com o antigo a servir.
ESPERA_S = 120

#: Tecto do pre-pull (KAM-422). *Proposta*: 15 min, decisao do fundador de 2026-12-22.
PRAZO_DO_PREPULL_S = 900
#: O `Job` descartavel do pre-pull, no espaco da pilha.
TRABALHO_DO_PREPULL = "pre-puxar"
#: Recursos de cada contentor do pre-pull: so faz `exit 0`, o pull e do `kubelet`.
RECURSOS_DO_PREPULL = {"requests": {"cpu": "10m", "memory": "16Mi"}, "limits": {"cpu": "100m", "memory": "64Mi"}}
#: O utilizador sem privilegios com que corre o `exit 0`.
NINGUEM = 65534

#: {Deployment: (revisao, modelo do Pod)}, {CronJob: modelo do Job}.
Fotografia = tuple[dict[str, tuple[str, str]], dict[str, dict]]


@dataclasses.dataclass
class Desfecho:
    #: `implantado`, `revertido`, `reversao_falhou`, `falhou_antes_dos_servicos` ou `prepull_falhou`.
    estado: str
    registo: list[str]
    #: Da escrita dos servicos ao fim da reversao; `None` sem reversao.
    segundos_de_reversao: float | None = None

    @property
    def dentro_do_prazo(self) -> bool | None:
        if self.segundos_de_reversao is None:
            return None
        return self.segundos_de_reversao <= PRAZO_DE_REVERSAO_S

    def como_json(self) -> str:
        return json.dumps(
            {**dataclasses.asdict(self), "dentro_do_prazo": self.dentro_do_prazo}, ensure_ascii=False, sort_keys=True
        )


#: O que a reversao repoe num `CronJob`.
DO_CRONJOB = ("jobTemplate", "schedule", "suspend")


def fotografia(cluster: aplicar.Cluster) -> Fotografia:
    deployments = json.loads(cluster.exigir("get", "deployments", "-o", "json"))["items"]
    cronjobs = json.loads(cluster.exigir("get", "cronjobs", "-o", "json"))["items"]
    return (
        {
            d["metadata"]["name"]: (
                d["metadata"].get("annotations", {}).get("deployment.kubernetes.io/revision", ""),
                json.dumps(d["spec"]["template"], sort_keys=True),
            )
            for d in deployments
        },
        # Com a hora e a paragem: uma release que ligasse a purga e falhasse deixava-a ligada (KAM-574).
        {c["metadata"]["name"]: {campo: c["spec"].get(campo) for campo in DO_CRONJOB} for c in cronjobs},
    )


def ler_mapas(cluster: aplicar.Cluster, nomes: list[str]) -> dict[str, dict]:
    """{nome: {data, labels}} dos `ConfigMap` que existem. Pelos nomes: a conta do *job* so tem `get`, e nao `list`."""
    saida = cluster.exigir("get", "configmap", *nomes, "--ignore-not-found", "-o", "json").strip() if nomes else ""
    lido = json.loads(saida) if saida else {"items": []}
    # Com um nome so, ou com um so que exista, o `kubectl` devolve o objecto e nao a lista.
    return {
        o["metadata"]["name"]: {"data": o.get("data", {}), "labels": o["metadata"].get("labels", {})}
        for o in (lido["items"] if "items" in lido else [lido])
    }


def a_repor(objectos: list[dict]) -> list[str]:
    """Os `ConfigMap` da release que a reversao repoe: todos, menos os dos passos da base e a marca dela."""
    if any(o["kind"] == "Job" for o in objectos):
        return []  # o molde de um passo, que sai com ele
    return sorted(o["metadata"]["name"] for o in objectos
                  if o["kind"] == "ConfigMap" and o["metadata"]["name"] != gerar.MARCA)


class PrepullFalhou(RuntimeError):
    """O `Job` do pre-pull nao acabou bem no prazo: nada da release se escreveu (KAM-422)."""


def trabalho_de_prepull(imagens: tuple[str, ...], prazo: int = PRAZO_DO_PREPULL_S, espaco: str = gerar.ESPACO) -> dict:
    """Um `Job` com um contentor por imagem, cada um a fazer `exit 0`; o pull e o que conta."""
    contentores = [{
        "name": f"imagem-{n}", "image": imagem, "imagePullPolicy": "IfNotPresent",
        "command": ["/bin/sh", "-c", "exit 0"], "resources": RECURSOS_DO_PREPULL,
        "securityContext": gerar.endurecimento(NINGUEM, NINGUEM),
    } for n, imagem in enumerate(imagens)]
    return {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": TRABALHO_DO_PREPULL, "namespace": espaco, "labels": {gerar.NOME: TRABALHO_DO_PREPULL}},
        "spec": {
            "backoffLimit": 0, "activeDeadlineSeconds": prazo, "ttlSecondsAfterFinished": 300,
            "template": {
                "metadata": {"labels": {gerar.NOME: TRABALHO_DO_PREPULL}},
                "spec": {
                    "automountServiceAccountToken": False, "enableServiceLinks": False, "restartPolicy": "Never",
                    "securityContext": gerar.do_pod(NINGUEM), "containers": contentores,
                },
            },
        },
    }


def prepuxar(cluster: aplicar.Cluster, imagens: tuple[str, ...], relogio: Callable[[], float],
             sono: Callable[[float], None], prazo: int = PRAZO_DO_PREPULL_S) -> float:
    """Cria o `Job`, espera que acabe, e apaga-o sempre. Devolve os segundos; levanta `PrepullFalhou`."""
    apagar = ("delete", "job", TRABALHO_DO_PREPULL, "--ignore-not-found", "--cascade=background")
    cluster.tentar(*apagar)  # o de uma corrida que morreu a meio
    inicio = relogio()
    try:
        # O `aplicar` da classe de base: o do `ClusterMedido` fotografava antes de tempo.
        aplicar.Cluster.aplicar(cluster, [trabalho_de_prepull(imagens, prazo, cluster.amb.espaco)])
        while True:
            estado = json.loads(cluster.exigir("get", "job", TRABALHO_DO_PREPULL, "-o", "json")).get("status", {})
            if estado.get("succeeded"):
                return relogio() - inicio
            if estado.get("failed") or any(c.get("type") == "Failed" and c.get("status") == "True"
                                           for c in estado.get("conditions", [])):
                raise PrepullFalhou("o Job do pre-pull falhou (imagem que nao se puxa, ou o prazo dele)")
            if relogio() - inicio > prazo:
                raise PrepullFalhou(f"o Job do pre-pull nao acabou em {prazo} s")
            sono(5)
    except aplicar.Falhou as erro:
        raise PrepullFalhou(f"o Job do pre-pull: {erro}") from None
    finally:
        cluster.tentar(*apagar)


class ClusterMedido(aplicar.Cluster):
    """O `Cluster` do `aplicar`, que fotografa antes da primeira escrita e anota quando a release foi para o ar."""

    def __init__(self, *args, **opcoes) -> None:
        super().__init__(*args, **opcoes)
        self.relogio: Callable[[], float] = time.monotonic
        self.sono: Callable[[float], None] = time.sleep
        self.antes: Fotografia | None = None
        #: Os `ConfigMap` que a release escreveu, como estavam; `None` nos que nao existiam (KAM-560).
        self.mapas_de_antes: dict[str, dict | None] = {}
        self.no_ar: float | None = None
        self.prepull: float | None = None

    def aplicar(self, objectos: list[dict]) -> None:
        # Depois das travas do `aplicar`, que leem e nunca escrevem: o que estava a correr.
        if self.antes is None:
            if self.imagens_da_release:
                self.prepull = prepuxar(self, self.imagens_da_release, self.relogio, self.sono)
            self.antes = fotografia(self)
        por_ler = [n for n in a_repor(objectos) if n not in self.mapas_de_antes]
        if por_ler:
            # Uma leitura que falha levanta antes desta escrita: sem fotografia nao havia para onde voltar.
            lidos = ler_mapas(self, por_ler)
            self.mapas_de_antes |= {n: lidos.get(n) for n in por_ler}
        if self.no_ar is None and any(
            o["kind"] == "Deployment" and o["metadata"]["name"] not in (*gerar.ESTADO, gerar.DNS) for o in objectos
        ):
            self.no_ar = self.relogio()
        super().aplicar(objectos)


def _correu(resultado) -> bool:
    return resultado is not None and resultado.returncode == 0


def repor_mapas(cluster: ClusterMedido, registo: list[str]) -> bool:
    """Repoe os `ConfigMap` que a release mudou. Os que ela trouxe ficam: nenhuma versao anterior os monta."""
    antes = {n: m for n, m in cluster.mapas_de_antes.items() if m is not None}
    try:
        agora = ler_mapas(cluster, sorted(antes))
    except aplicar.Falhou:
        agora = {}  # sem saber o que mudou, repoem-se todos
    mudaram = sorted(n for n, m in antes.items() if agora.get(n) != m)
    if not mudaram:
        return True
    registo.append("repor " + " ".join(f"configmap/{n}" for n in mudaram))
    try:
        # O `aplicar` da classe de base, com o nosso gestor: um `patch` deixava o campo a outro.
        aplicar.Cluster.aplicar(cluster, [{
            "apiVersion": "v1", "kind": "ConfigMap",
            "metadata": {"name": n, "namespace": cluster.amb.espaco, "labels": antes[n]["labels"]}, "data": antes[n]["data"],
        } for n in mudaram])
    except aplicar.Falhou:
        registo.append("reposicao-falhou " + " ".join(f"configmap/{n}" for n in mudaram))
        return False
    return True


def reverter(cluster: ClusterMedido, antes: Fotografia, registo: list[str]) -> str:
    """Repoe o que mudou. Devolve `revertido`, `reversao_falhou` ou `falhou_antes_dos_servicos`.

    Os `ConfigMap` vem primeiro (KAM-490, KAM-560): o Pod que o `rollout undo` cria le o molde ao
    arrancar, e a entrada antiga, que continua de pe, lia o `Caddyfile` errado no reinicio seguinte.

    shortcut: nao repoe os `Service`, as politicas de rede nem a base, que a release pode ter mudado no
    lugar. Rever quando uma release mudar um deles de forma que a versao anterior nao aceite.
    """
    deployments, modelos = antes
    ok = repor_mapas(cluster, registo)
    agora_dep, agora_mod = fotografia(cluster)
    mudaram = sorted(n for n, (_, m) in agora_dep.items() if n in deployments and m != deployments[n][1])
    novos = sorted(set(agora_dep) - set(deployments))
    jobs = sorted(n for n, m in agora_mod.items() if n in modelos and m != modelos[n])
    jobs_novos = sorted(set(agora_mod) - set(modelos))
    if not (mudaram or novos or jobs or jobs_novos):
        # O `aplicar` pode ter corrido passos da base e tirado a marca `base-preparada`: isso nao se desfaz aqui.
        registo.append("nenhum Deployment nem CronJob mudou: a falha foi antes dos servicos (ver o registo do aplicar)")
        return "falhou_antes_dos_servicos" if ok else "reversao_falhou"
    for nome in mudaram:
        revisao = deployments[nome][0]
        registo.append(f"repor deployment/{nome} na revisao {revisao}")
        if not _correu(cluster.tentar("rollout", "undo", f"deployment/{nome}", f"--to-revision={revisao}")):
            registo.append(f"reposicao-falhou deployment/{nome}")
            ok = False
    for nome in jobs:
        # Um JSON patch troca o modelo inteiro; um merge patch deixava as chaves novas. O `add` escreve por cima.
        registo.append(f"repor cronjob/{nome}")
        troca = [{"op": "add", "path": f"/spec/{campo}", "value": valor} for campo, valor in modelos[nome].items()
                 if valor is not None and valor != agora_mod[nome][campo]]
        if not _correu(cluster.tentar("patch", "cronjob", nome, "--type", "json", "-p", json.dumps(troca))):
            registo.append(f"reposicao-falhou cronjob/{nome}")
            ok = False
    for nome in jobs_novos:
        registo.append(f"retirar cronjob/{nome}, que a release trouxe")
        if not _correu(cluster.tentar("delete", "cronjob", nome, "--ignore-not-found")):
            registo.append(f"reposicao-falhou cronjob/{nome}")
            ok = False
    for nome in novos:
        registo.append(f"sem-anterior deployment/{nome}")
        ok = False
    try:
        cluster.prontos(mudaram)
    except aplicar.Falhou as erro:
        registo.append(f"reposto e nao pronto: {erro}")
        ok = False
    return "revertido" if ok else "reversao_falhou"


def sondar(url: str, tempo: float = 10) -> str | None:
    """`None` se o URL responde 200; senao, o que respondeu."""
    try:
        with urllib.request.urlopen(url, timeout=tempo) as resposta:  # noqa: S310 — o URL e do operador
            return None if resposta.status == 200 else f"HTTP {resposta.status}"
    except urllib.error.HTTPError as erro:
        return f"HTTP {erro.code}"
    except (urllib.error.URLError, OSError) as erro:
        return type(erro).__name__


def verificar(cluster: aplicar.Cluster, sonda: str | None, registo: list[str]) -> bool:
    """A verificacao pos-deploy que se mede daqui: todos prontos e actualizados, e a sonda de fora, se a houver."""
    deployments = json.loads(cluster.exigir("get", "deployments", "-o", "json"))["items"]
    por_pronto = sorted(
        d["metadata"]["name"] for d in deployments
        if d.get("status", {}).get("readyReplicas", 0) != d["spec"].get("replicas", 1)
        or d.get("status", {}).get("updatedReplicas", 0) != d["spec"].get("replicas", 1)
    )
    for nome in por_pronto:
        registo.append(f"nao pronto depois do deploy: deployment/{nome}")
    falha = sondar(sonda) if sonda else None
    if falha:
        registo.append(f"sonda externa: {falha}")
    return not por_pronto and falha is None


def implantar(
    raiz: Path,
    opcoes: argparse.Namespace,
    correr: Callable[..., int] = aplicar.correr,
    cluster_de: Callable[..., ClusterMedido] = ClusterMedido,
    relogio: Callable[[], float] = time.monotonic,
) -> Desfecho:
    """O `aplicar`, com a fotografia antes e a reversao depois.

    `Recusado` sobe sem reverter: as recusas vem todas antes da primeira escrita. Qualquer
    outra excepcao, depois de escrever, reverte como uma falha.
    """
    criados: list[ClusterMedido] = []

    def de(*args) -> ClusterMedido:
        cluster = cluster_de(*args)
        cluster.relogio = relogio
        criados.append(cluster)
        return cluster

    registo: list[str] = []
    try:
        codigo = correr(raiz, opcoes, cluster_de=de)
        if criados and criados[0].prepull is not None:
            registo.append(f"pre-pull: {len(criados[0].imagens_da_release)} imagens em {criados[0].prepull:.0f} s")
        if codigo == 0 and criados and criados[0].antes is not None:
            registo.append("aplicado: todos os servicos prontos")
            if verificar(criados[0], getattr(opcoes, "sonda", None), registo):
                registo.append(consola.dizer(lambda: raiz, criados[0]))
                return Desfecho("implantado", registo)
            registo.append("a verificacao pos-deploy falhou: reverte-se")
        else:
            registo.append(f"o aplicar saiu com {codigo}: reverte-se")
    except PrepullFalhou as erro:
        return Desfecho("prepull_falhou", registo + [f"{erro}: a release nao avanca, nada se escreveu"])
    except aplicar.Recusado as erro:
        if not criados or criados[0].antes is None:
            raise
        registo.append(f"recusa depois de escrever: {erro}")
    except Exception as erro:  # noqa: BLE001 — depois de escrever, tudo o que sobe e uma falha a reverter
        registo.append(f"excepcao: {type(erro).__name__}: {erro}")
    if not criados or criados[0].antes is None:
        return Desfecho("falhou_antes_dos_servicos", registo + ["nada se escreveu no cluster"])
    cluster = criados[0]
    try:
        estado = reverter(cluster, cluster.antes, registo)
    except Exception as erro:  # noqa: BLE001 — uma reversao que rebenta nao e uma reversao
        registo.append(f"excepcao na reversao: {type(erro).__name__}: {erro}")
        estado = "reversao_falhou"
    segundos = relogio() - cluster.no_ar if cluster.no_ar is not None else None
    return Desfecho(estado, registo, segundos)


def fechar_alerta(registo: list[str]) -> None:
    """Depois de um `implantado`: apaga o `reversao_falhou` que uma release anterior deixou aceso (KAM-562).

    Corre aqui, e nao no `puxar`: este codigo e o da release, e o do `puxar` so muda quando o operador
    o instala. Nunca muda o desfecho: fora do cluster o Alertmanager nem se resolve, e um alerta que
    fique aceso apaga-se na instalacao boa seguinte, ou ao fim da duracao dele.
    """
    try:
        puxar.alertar(puxar.ALERTMANAGER, puxar.fecho(puxar._agora()))
        registo.append("alerta reversao_falhou: fechado, se estava aceso")
    except Exception as erro:  # noqa: BLE001 — a release ja esta no ar: nada daqui a pode dar por falhada
        registo.append(f"aviso: o alerta reversao_falhou nao se fechou ({type(erro).__name__}: {erro})")


def argumentos(analisador: argparse.ArgumentParser) -> None:
    aplicar.argumentos(analisador)
    analisador.set_defaults(espera=ESPERA_S)
    analisador.add_argument("--sonda", help="um URL de fora, que tem de responder 200 depois do deploy")
