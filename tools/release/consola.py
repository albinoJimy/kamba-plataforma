"""A consola do servidor esta na versao desta release? (KAM-613)

O `kamba-breakglass` e um ficheiro do servidor, e nao um Pod: uma instalacao nao o troca, porque so root la chega. Uma
release podia trazer comandos novos e ninguem saber que a consola nao os tinha. Quem a poe
(`infra/k3s/instalacao/portao.sh`) escreve no cluster a soma do programa, e cada instalacao compara-a com a do que a
release traz. So avisa: nunca muda o desfecho, e nao le mais nada do servidor. Conta com uma consola so por cluster.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from k3s_staging import aplicar

PROGRAMA = Path("infra/modules/host-base/kamba_breakglass.py")
MAPA = "kamba-consola"
GUIAO = {"staging": "acesso-de-excepcao.sh", "prod": "consola-de-producao.sh"}


def dizer(arvore: Callable[[], Path], cluster: aplicar.Cluster) -> str:
    """Uma linha sobre a consola. Nunca levanta: a release ja esta no ar."""
    try:
        traz = hashlib.sha256((arvore() / PROGRAMA).read_bytes()).hexdigest()
        lido = cluster.exigir("get", "configmap", MAPA, "--ignore-not-found", "-o", "json", tempo=30).strip()
        tem = str((json.loads(lido).get("data") or {}).get("sha256", "")) if lido else ""
    except Exception as erro:  # noqa: BLE001 — um aviso que falha nao da a release por falhada
        return f"aviso: nao se sabe a versao da consola do servidor ({type(erro).__name__})"
    if tem == traz:
        return "consola do servidor: a desta release"
    porque = f"tem o programa {tem[:12]}, e a release traz o {traz[:12]}" if tem else "nao ha registo dela (por por, retirada, ou de antes do KAM-613)"
    return (f"AVISO: a consola do servidor nao e a desta release: {porque}. No servidor, como root, corra o "
            f"infra/k3s/instalacao/{GUIAO[cluster.amb.nome]} desta release, com a lista das chaves")
