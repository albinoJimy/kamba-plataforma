"""Uma instalacao de producao de cada vez (KAM-574).

O registo `kamba-release` diz `em_curso` tanto com a instalacao a correr como com ela morta a meio. A tranca separa as
duas: quem instala renova-a de `BATIDA_S` em `BATIDA_S`, e uma que nao bate ha `MORTA_S` e de um processo que morreu.
Assim repetir o comando acaba o que ficou a meio, e dois operadores ao mesmo tempo nao se atropelam.
"""

from __future__ import annotations

import json
import secrets
import subprocess
import threading
import time
from collections.abc import Callable

NOME = "kamba-release-tranca"
BATIDA_S = 15
#: *Proposta*: quatro batidas falhadas.
MORTA_S = 60
#: Quem nao bate ha tanto da-se por vencido, antes de outro o dar por morto.
DESISTE_S = 40
#: Uma batida sao dois pedidos: com `DESISTE_S`, a ultima acaba antes de `MORTA_S`.
PEDIDO_S = 9


def agora() -> float:
    """Segundos que contam tambem o tempo em que a maquina esteve suspensa, onde o sistema os da."""
    return time.clock_gettime(time.CLOCK_BOOTTIME) if hasattr(time, "CLOCK_BOOTTIME") else time.time()


class Ocupada(RuntimeError):
    """Outra instalacao esta a correr."""


class Tranca:
    """`with Tranca(kubectl, espaco):`. O relogio e o deste lado: so se compara se a batida mudou, e nao as horas."""

    def __init__(self, kubectl: Callable, espaco: str, sono: Callable[[float], None] = time.sleep) -> None:
        self.kubectl, self.espaco, self.sono = kubectl, espaco, sono
        self.dono = secrets.token_hex(8)
        self.perdida = False
        #: O que parar se outro tomar a tranca: quem a perde nao pode continuar a escrever.
        self.ao_perder: Callable[[], object] = lambda: None
        self._parar = threading.Event()
        self._fio: threading.Thread | None = None
        self._n = 0
        self._boa = agora()
        #: O que a instalacao disse ter levado a reverter (`prod.na_arvore`).
        self.segundos_de_reversao: float | None = None

    def _ler(self) -> tuple[dict, str | None]:
        lido = self.kubectl("get", "configmap", NOME, "--ignore-not-found", "-o", "json")
        if lido.returncode != 0:
            raise OSError("a tranca da instalacao nao se leu")
        objecto = json.loads(lido.stdout) if lido.stdout.strip() else None
        return (objecto.get("data") or {}, objecto["metadata"]["resourceVersion"]) if objecto else ({}, None)

    def _escrever(self, dono: str, versao: str | None) -> bool:
        self._n += 1
        objecto = {
            "apiVersion": "v1", "kind": "ConfigMap",
            "metadata": {"name": NOME, "namespace": self.espaco} | ({"resourceVersion": versao} if versao else {}),
            "data": {"dono": dono, "batida": str(self._n)},
        }
        # Com o `resourceVersion`, o cluster recusa se alguem escreveu entretanto.
        return self.kubectl("replace" if versao else "create", "-f", "-", entrada=json.dumps(objecto)).returncode == 0

    def __enter__(self) -> "Tranca":
        dados, versao = self._ler()
        if dados.get("dono"):
            print(f"ha uma instalacao a correr ou cortada a meio: espera-se {MORTA_S} s por um sinal dela", flush=True)
            self.sono(MORTA_S)
            depois, versao = self._ler()
            if depois.get("dono") and depois != dados:
                raise Ocupada("outra instalacao esta a correr: nada se escreveu")
        if not self._escrever(self.dono, versao):
            raise Ocupada("outra instalacao comecou agora mesmo: nada se escreveu")
        self._boa = agora()
        self._fio = threading.Thread(target=self._bater, daemon=True)
        self._fio.start()
        return self

    def _bater(self) -> None:
        # Acorda mais vezes do que bate: ao voltar de uma suspensao, da por isso ao fim de um segundo.
        while not self._parar.wait(min(1, BATIDA_S)):
            if agora() - self._boa < BATIDA_S:
                continue
            tomada = agora() - self._boa > DESISTE_S
            if not tomada:
                antes = agora()
                try:
                    dados, versao = self._ler()
                    tomada = dados.get("dono") != self.dono
                    if not tomada and self._escrever(self.dono, versao):
                        self._boa = antes
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass  # tenta-se outra vez, ate `DESISTE_S`
            if tomada:
                self.perdida = True
                self.ao_perder()
                return

    def __exit__(self, *_: object) -> None:
        self._parar.set()
        if self._fio is not None:
            self._fio.join()
        try:
            dados, versao = self._ler()
            if dados.get("dono") == self.dono:
                self._escrever("", versao)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass  # por soltar, morre sozinha ao fim de `MORTA_S`
