"""O Pod que repoe a base no cluster, feito do `copia-base` que la esta (KAM-575). O procedimento e o RB-K08 §3.3.

    kubectl -n kamba-prod get deploy copia-base postgres -o json \\
      | python infra/backup/repor_no_cluster.py [--ate T] [--destino-em T] [--por-de-lado] | kubectl create -f -

Recebe os dois para recusar enquanto um deles correr. Tira do `Deployment` do `copia-base` a imagem, os segredos,
a rede e os volumes, e muda so o que o restauro pede: escreve no volume da base, corre o `repor.py` uma vez, e nao
espera por base nenhuma. Os argumentos passam para ele.
"""

from __future__ import annotations

import json
import sys
from typing import Any

PASTA_DA_BASE = "/var/lib/postgresql/18/docker"


def pod(lista: dict[str, Any], argumentos: list[str]) -> dict[str, Any]:
    dos = {d["metadata"]["name"]: d for d in lista.get("items", [])}
    for nome in ("copia-base", "postgres"):
        if nome not in dos:
            raise SystemExit(f"falta o {nome}: pede os dois ao kubectl (RB-K08 §3.3)")
        if dos[nome]["spec"]["replicas"] != 0 or dos[nome].get("status", {}).get("replicas"):
            raise SystemExit(f"o {nome} ainda corre: para os dois primeiro (RB-K08 §3.3)")
    deployment = dos["copia-base"]
    modelo = deployment["spec"]["template"]
    spec = {**modelo["spec"], "restartPolicy": "Never"}
    # Espera pela base, que e o que falta.
    spec.pop("initContainers", None)
    [contentor] = spec["containers"]
    for nome in ("readinessProbe", "startupProbe", "livenessProbe"):
        contentor.pop(nome, None)
    contentor["args"] = ["python", "repor.py", "--para", PASTA_DA_BASE, *argumentos]
    for volume in spec["volumes"]:
        volume.get("persistentVolumeClaim", {}).pop("readOnly", None)
    for montagem in contentor["volumeMounts"]:
        if montagem["mountPath"] == "/var/lib/postgresql":
            montagem.pop("readOnly", None)
    # Sem o nome do servico: nada o procura.
    etiquetas = {k: v for k, v in modelo["metadata"]["labels"].items() if k != "app.kubernetes.io/name"}
    return {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"name": "repor-a-base", "namespace": deployment["metadata"]["namespace"], "labels": etiquetas},
        "spec": spec,
    }


if __name__ == "__main__":
    json.dump(pod(json.load(sys.stdin), sys.argv[1:]), sys.stdout)
