"""O `kubectl` que os guioes de `tools/k3s_staging` chamam, contra a pilha do G1 (KAM-473).

Um guiao so fala com o cluster por aqui. Assim corre no G1 **o mesmo texto** que mede `staging`, e nao uma
copia dele. Responde so aos pedidos que as medicoes fazem; um pedido novo sai com 64 e diz qual foi.

O estado vem em `KAMBA_PILHA_DA_LOJA` (`PilhaDaLoja.estado`): leva segredos desta corrida, e por isso vai no
ambiente e nunca num ficheiro nem na linha de comandos.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
VARIAVEL = "KAMBA_PILHA_DA_LOJA"
#: O que o lancador dos segredos ocupa num `exec` do cluster; aqui o ambiente ja vem completo.
LANCADOR = ("/bin/sh", "/run/kamba/lancador.sh")
#: As marcas dos guioes em Ruby das medicoes `avisos-guardados` e `resposta-da-pessoa`.
MARCAS_DO_ENSAIO = ("# medicao avisos-guardados", "# medicao resposta-da-pessoa")
SEM_RESPOSTA = 64


def servico(alvo: str) -> str:
    """`deployment/agr` e `pod/agr` sao o mesmo processo: a pilha tem um de cada."""
    return alvo.split("/", 1)[1]


def executar(estado: dict, alvo: str, comando: list[str]) -> int:
    if alvo == "deployment/postgres":
        return subprocess.run(["docker", "exec", "-i", estado["contentor"], *comando]).returncode
    if alvo == "deployment/chatwoot":
        if any(marca in comando[-1] for marca in MARCAS_DO_ENSAIO):
            # As notas, o «resolvido» e a resposta de uma passagem: responde o Chatwoot falso da pilha (`PilhaDaLoja`).
            pedido = urllib.request.Request(estado["chatwoot"] + "/ensaio", data=sys.stdin.buffer.read(), method="POST")
            with urllib.request.urlopen(pedido, timeout=30) as resposta:  # noqa: S310 - e o 127.0.0.1 da pilha
                print(resposta.read().decode())
            return 0
        # So a limpeza lhe pede mais alguma coisa, e o Chatwoot falso morre com a pilha.
        print(json.dumps({"conversas": 0, "mensagens_do_cliente": 0, "contactos": 0}))
        return 0
    nome = servico(alvo)
    if nome not in estado["servicos"]:
        print(f"kubectl falso: a pilha nao tem o servico {nome}", file=sys.stderr)
        return SEM_RESPOSTA
    if tuple(comando[:2]) == LANCADOR:
        comando = comando[2:]
    if comando[:1] == ["python"]:
        # O `python` do Pod tem as bibliotecas do servico; o do `PATH` daqui pode nao ser o que as tem.
        comando = [sys.executable, *comando[1:]]
    return subprocess.run(comando, cwd=RAIZ, env={**os.environ, **estado["servicos"][nome]}).returncode


def main(argumentos: list[str]) -> int:
    estado = json.loads(os.environ.pop(VARIAVEL))
    if argumentos[:2] == ["-n", "kube-system"] and "kamba-ambiente" in argumentos:
        # A trava do guiao pergunta que cluster e este. A pilha e descartavel e faz de `staging`.
        print("staging", end="")
        return 0
    pedido = argumentos[2:]
    if pedido[:1] == ["exec"]:
        separador = pedido.index("--")
        alvo = next(a for a in pedido[1:separador] if "/" in a)
        return executar(estado, alvo, pedido[separador + 1:])
    if pedido[:2] == ["get", "pods"]:
        nome = next(a for a in pedido if a.startswith("app.kubernetes.io/name=")).split("=", 1)[1]
        if nome in estado["servicos"]:
            print(f"pod/{nome}")
        return 0
    if pedido[:1] == ["logs"]:
        # O registo inteiro, seja qual for o `--since`: e mais do que se pediu, nunca menos.
        registo = estado["registos"].get(servico(pedido[1]))
        texto = Path(registo).read_text(encoding="utf-8", errors="replace") if registo else ""
        if not texto:
            print(f"kubectl falso: nao ha registo de {pedido[1]}", file=sys.stderr)
            return SEM_RESPOSTA
        print(texto, end="")
        return 0
    # O registo do dono desviado (KAM-608), o unico ConfigMap que uma medicao escreve: vive no `HOME` da corrida.
    registo = Path.home() / "kamba-dono-desviado.json"
    if pedido[:3] == ["get", "configmap", "kamba-dono-desviado"]:
        print(registo.read_text(encoding="utf-8") if registo.exists() else "", end="")
        return 0
    if pedido[:2] == ["apply", "--server-side"]:
        objecto = json.load(sys.stdin)
        if (objecto["kind"], objecto["metadata"]["name"]) == ("ConfigMap", "kamba-dono-desviado"):
            registo.write_text(json.dumps(objecto), encoding="utf-8")
            return 0
    print("kubectl falso: pedido por responder: " + " ".join(pedido[:3]), file=sys.stderr)
    return SEM_RESPOSTA


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
