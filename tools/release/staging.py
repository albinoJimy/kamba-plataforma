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
(`gerar.py`): param, e uma release partida deixa-os em baixo ate a reversao. O `com` e o
`proxy-tls` sao a excepcao (KAM-459, KAM-490): uma replica, mas o novo fica pronto antes de o antigo parar. Servicos
diferentes rolam ao mesmo tempo; as duas replicas do mesmo servico nunca. O `rolling.rolar`
fica para um anfitriao sem controlador (o *compose*).

## A reversao

Antes da primeira escrita guarda-se, de cada Deployment, a revisao e o modelo do Pod, e de
cada `CronJob` o modelo. Se o `aplicar` falha, levanta, ou a verificacao pos-deploy falha,
cada Deployment cujo **modelo** mudou volta a **revisao de antes** (`rollout undo
--to-revision`); cada `CronJob` que mudou recebe o modelo de antes por inteiro, e cada
`CronJob` novo sai. Depois espera-se que os Deployments fiquem prontos. Um Deployment que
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

from .rolling import PRAZO_DE_REVERSAO_S

#: Segundos que cada servico tem para ficar pronto, **por replica** (KAM-424, decisao do
#: fundador de 2026-12-22, «ESPERA_S por replica»). *Proposta*: com dois servicos de uma
#: replica que falham, a deteccao e a reversao cabem nos 300 s do criterio; com os de duas
#: replicas, a espera dobra e uma so que falhe ja passa do tecto (o `dentro_do_prazo` di-lo).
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
        {c["metadata"]["name"]: c["spec"]["jobTemplate"] for c in cronjobs},
    )


#: KAM-490: o `ConfigMap` das rotas da entrada publica.
ROTAS = f"{gerar.BORDA_SERVICO}-ficheiros"


def rotas(cluster: aplicar.Cluster) -> dict | None:
    """As rotas da entrada que estao no cluster; `None` se nao as ha ou nao se leram."""
    feito = cluster.tentar("get", "configmap", ROTAS, "-o", "json")
    return json.loads(feito.stdout).get("data") if _correu(feito) else None


class PrepullFalhou(RuntimeError):
    """O `Job` do pre-pull nao acabou bem no prazo: nada da release se escreveu (KAM-422)."""


def trabalho_de_prepull(imagens: tuple[str, ...], prazo: int = PRAZO_DO_PREPULL_S) -> dict:
    """Um `Job` com um contentor por imagem, cada um a fazer `exit 0`; o pull e o que conta."""
    contentores = [{
        "name": f"imagem-{n}", "image": imagem, "imagePullPolicy": "IfNotPresent",
        "command": ["/bin/sh", "-c", "exit 0"], "resources": RECURSOS_DO_PREPULL,
        "securityContext": gerar.endurecimento(NINGUEM, NINGUEM),
    } for n, imagem in enumerate(imagens)]
    return {
        "apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": TRABALHO_DO_PREPULL, "namespace": gerar.ESPACO, "labels": {gerar.NOME: TRABALHO_DO_PREPULL}},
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
        aplicar.Cluster.aplicar(cluster, [trabalho_de_prepull(imagens, prazo)])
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
        self.rotas_de_antes: dict | None = None
        self.no_ar: float | None = None
        self.prepull: float | None = None

    def aplicar(self, objectos: list[dict]) -> None:
        # Depois das travas do `aplicar`, que leem e nunca escrevem: o que estava a correr.
        if self.antes is None:
            if self.imagens_da_release:
                self.prepull = prepuxar(self, self.imagens_da_release, self.relogio, self.sono)
            self.antes = fotografia(self)
            self.rotas_de_antes = rotas(self)
        if self.no_ar is None and any(
            o["kind"] == "Deployment" and o["metadata"]["name"] not in (*gerar.ESTADO, gerar.DNS) for o in objectos
        ):
            self.no_ar = self.relogio()
        super().aplicar(objectos)


def _correu(resultado) -> bool:
    return resultado is not None and resultado.returncode == 0


def reverter(cluster: ClusterMedido, antes: Fotografia, registo: list[str]) -> str:
    """Repoe o que mudou. Devolve `revertido`, `reversao_falhou` ou `falhou_antes_dos_servicos`.

    As rotas da entrada publica repoem-se primeiro (KAM-490): a entrada antiga continua de pe com um
    `Caddyfile` errado, e sem isto o reinicio seguinte dela lia-o e caia, ja depois de um `revertido`.

    shortcut: nao repoe os outros ConfigMaps (moldes, `lancador`, `*-ficheiros`) nem a base, que
    a release pode ter mudado no lugar; um ficheiro que a versao anterior nao le aparece
    como reposicao que nao fica pronta. Rever quando houver lock com os ConfigMaps.
    """
    deployments, modelos = antes
    ok = True
    if cluster.rotas_de_antes is not None and rotas(cluster) != cluster.rotas_de_antes:
        registo.append(f"repor configmap/{ROTAS}")
        try:
            # O `aplicar` da classe de base, com o nosso gestor: um `patch` deixava o campo a outro.
            aplicar.Cluster.aplicar(cluster, [{
                "apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": ROTAS, "namespace": gerar.ESPACO},
                "data": cluster.rotas_de_antes,
            }])
        except aplicar.Falhou:
            registo.append(f"reposicao-falhou configmap/{ROTAS}")
            ok = False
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
        # Um JSON patch `replace` troca o modelo inteiro; um merge patch deixava as chaves novas.
        registo.append(f"repor cronjob/{nome}")
        troca = [{"op": "replace", "path": "/spec/jobTemplate", "value": modelos[nome]}]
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


def argumentos(analisador: argparse.ArgumentParser) -> None:
    aplicar.argumentos(analisador)
    analisador.set_defaults(espera=ESPERA_S)
    analisador.add_argument("--sonda", help="um URL de fora, que tem de responder 200 depois do deploy")
