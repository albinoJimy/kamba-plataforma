"""O Pod que repete os apagamentos depois de repor a base, feito do `onboarding-lote` que la esta (KAM-576). RB-K08, anexo B.

    kubectl -n kamba-prod get deploy -o json \\
      | python infra/backup/repetir_apagamentos_no_cluster.py --copia-de 2027-01-10T03:00:00Z | kubectl create -f -

Tira do `Deployment` a imagem, os segredos e a rede, e muda so o comando: corre o `reaplicar_apagamentos.ts` uma vez.
Recebe todos para recusar enquanto alguem puder escrever na base, ou faltar quem ele chama: apagar com os servicos ligados
deixava um pedaco de conversa por apagar, e sem o Chatwoot ou o armazem o apagamento ficava por acabar.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from typing import Any

LOTE = "onboarding-lote"
#: Quem o comando chama. O proxy, porque o registo dos apagamentos esta fora do servidor.
PRECISOS = ("postgres", "seaweedfs", "chatwoot", "chatwoot-worker", "proxy-saida", "dns")
#: Os que o RB-K08 §3.3 deixa de pe. Um servico novo recusa-se ate alguem o por aqui.
PODEM_CORRER = {*PRECISOS, "copia-base", "queue", "prometheus", "alertmanager"}


def pod(lista: dict[str, Any], copia_de: datetime) -> dict[str, Any]:
    dos = {d["metadata"]["name"]: d for d in lista.get("items", [])}
    for nome in (LOTE, *PRECISOS):
        if nome not in dos:
            raise SystemExit(f"falta o {nome}: pede todos ao kubectl (RB-K08, anexo B)")
    a_correr = sorted(n for n, d in dos.items() if d["spec"]["replicas"] != 0 or d.get("status", {}).get("replicas"))
    if a_mais := [n for n in a_correr if n not in PODEM_CORRER]:
        raise SystemExit(f"ainda correm: {', '.join(a_mais)}. Para-os primeiro (RB-K08 §3.3, passo 3)")
    if parados := [n for n in PRECISOS if not dos[n].get("status", {}).get("readyReplicas")]:
        raise SystemExit(f"nao estao prontos: {', '.join(parados)}. Liga-os e espera (RB-K08, anexo B)")
    deployment = dos[LOTE]
    modelo = deployment["spec"]["template"]
    spec = {**modelo["spec"], "restartPolicy": "Never"}
    [contentor] = spec["containers"]
    for nome in ("readinessProbe", "startupProbe", "livenessProbe"):
        contentor.pop(nome, None)
    instante = copia_de.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    contentor["args"] = ["node", "services/onboarding-web/src/reaplicar_apagamentos.ts", "--copia-de", instante]
    # Sem o nome do servico: nada o procura.
    etiquetas = {k: v for k, v in modelo["metadata"]["labels"].items() if k != "app.kubernetes.io/name"}
    return {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"name": "repetir-apagamentos", "namespace": deployment["metadata"]["namespace"], "labels": etiquetas},
        "spec": spec,
    }


def instante_da_copia(texto: str) -> datetime:
    """Com fuso: sem ele, uma hora de Luanda lida como UTC saltava os apagamentos dessa hora, e a pessoa voltava."""
    hora = datetime.fromisoformat(texto)
    if hora.tzinfo is None:
        raise argparse.ArgumentTypeError("falta o fuso: 2027-01-10T03:00:00Z")
    if hora > datetime.now(timezone.utc):
        raise argparse.ArgumentTypeError("esse instante ainda nao chegou")
    return hora


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--copia-de", type=instante_da_copia, required=True, help="o instante ate que a base reposta vai, ou um mais antigo")
    op = a.parse_args()
    json.dump(pod(json.load(sys.stdin), op.copia_de), sys.stdout)
