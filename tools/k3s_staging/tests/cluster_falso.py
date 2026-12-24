"""Os ConfigMaps de um cluster, como o `kubectl` os serve a `reserva.py` (KAM-468).

As duas recusas que contam, `AlreadyExists` e `Conflict`, mediram-se contra um kube-apiserver verdadeiro
(`docs/evidencia/KAM-468.md` §2); aqui repetem-se com o mesmo texto.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable


class Cluster:
    def __init__(self) -> None:
        self.objectos: dict[str, dict] = {}
        self.versao = 0
        self.pedidos: list[tuple[str, ...]] = []
        #: Corre-se uma vez, logo antes da proxima escrita: e o outro a chegar entre a leitura e a escrita.
        self.antes_de_escrever: Callable[[], None] | None = None
        #: O mesmo, logo depois da proxima leitura da reserva.
        self.depois_de_ler: Callable[[], None] | None = None
        self.recusa = ""
        self.imagens = {"com": "com@sha256:1"}

    def por(self, nome: str, dados: dict) -> None:
        self.versao += 1
        self.objectos[nome] = {"metadata": {"name": nome, "resourceVersion": str(self.versao)}, "data": dict(dados)}

    def dados(self, nome: str) -> dict:
        return self.objectos.get(nome, {}).get("data", {})

    def kubectl(self, *args: str, entrada: str | None = None) -> subprocess.CompletedProcess:
        self.pedidos.append(args)
        if args == ("get", "deployments", "-o", "json"):
            return self._r(0, json.dumps({"items": [
                {"metadata": {"name": n}, "spec": {"template": {"spec": {"containers": [{"name": n, "image": i}]}}}}
                for n, i in self.imagens.items()]}))
        if args[0] == "get":
            assert args[1] == "configmap" and args[3:] == ("--ignore-not-found", "-o", "json"), args
            lido = json.dumps(self.objectos.get(args[2])) if args[2] in self.objectos else ""
            if self.depois_de_ler:
                outro, self.depois_de_ler = self.depois_de_ler, None
                outro()
            return self._r(0, lido)
        if self.antes_de_escrever:
            outro, self.antes_de_escrever = self.antes_de_escrever, None
            outro()
        if self.recusa:
            return self._r(1, "", self.recusa)
        if args == ("create", "-f", "-"):
            objecto = json.loads(entrada)
            nome = objecto["metadata"]["name"]
            if nome in self.objectos:
                return self._r(1, "", f'Error from server (AlreadyExists): error when creating "STDIN": configmaps "{nome}" already exists')
            self.por(nome, objecto["data"])
            return self._r(0)
        assert args[:2] == ("patch", "configmap") and args[3:6] == ("--type", "merge", "-p"), args
        nome, remendo = args[2], json.loads(args[6])
        if remendo["metadata"]["resourceVersion"] != self.objectos[nome]["metadata"]["resourceVersion"]:
            return self._r(1, "", f'Error from server (Conflict): Operation cannot be fulfilled on configmaps "{nome}"')
        self.por(nome, {**self.dados(nome), **remendo["data"]})
        return self._r(0)

    @staticmethod
    def _r(codigo: int, saida: str = "", erro: str = "") -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess([], codigo, saida, erro)
