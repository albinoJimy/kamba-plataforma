"""O projecto dos segredos do atendimento, espelhado em memoria (KAM-448).

Irmao do `packages/core-ts/src/secrets/espelho.ts`. A rota da retoma corre no
*event loop*, e uma descarga la dentro, com o Doppler pendurado, parava os turnos de
todas as lojas ate ao prazo dela. Aqui quem le **nunca vai a rede**: um fio a parte
renova a descarga de minuto a minuto.

Uma loja ligada agora le-se na renovacao seguinte. Com o Doppler em baixo serve-se
o que se tem durante `VALIDADE_S`, e depois levanta `CofreInacessivelError`.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Final

from kamba_core.secrets import CofreInacessivelError, DopplerSecretProvider

#: Entre duas renovacoes, depois de uma que falhou, e durante quanto se serve uma velha.
#: ***Propostas***, iguais as do `espelho.ts`, e um ensaio compara-as.
INTERVALO_DA_RENOVACAO_S: Final = 60.0
INTERVALO_DEPOIS_DE_FALHAR_S: Final = 10.0
VALIDADE_S: Final = 15 * 60.0


class EspelhoDoProjecto:
    """Um `SecretProvider` sobre a ultima descarga. `abrir` da um leitor **novo** de cada vez."""

    def __init__(
        self,
        abrir: Callable[[], DopplerSecretProvider],
        agora: Callable[[], float],
        ao_mudar: Callable[[str | None], None] = lambda _codigo: None,
    ) -> None:
        novo = abrir()
        self.nome = novo.nome
        self.ambiente = novo.ambiente
        self._abrir = abrir
        self._agora = agora
        self._ao_mudar = ao_mudar
        self._actual: tuple[DopplerSecretProvider, float] | None = None
        self._falha: str | None = None

    def renovar(self) -> bool:
        """Uma descarga nova. **Nunca levanta**: a que falha deixa a anterior."""
        falha: str | None = None
        try:
            novo = self._abrir()
            novo.health()
            self._actual = (novo, self._agora())
        except Exception as erro:  # noqa: BLE001 — so a classe, e a renovacao seguinte volta a tentar
            falha = type(erro).__name__
        if falha != self._falha:
            self._ao_mudar(falha)
        self._falha = falha
        return falha is None

    def manter(self) -> None:
        """A primeira descarga aqui, no arranque, e as seguintes num fio que nao segura o processo."""
        correu = self.renovar()
        threading.Thread(target=self._seguir, args=(correu,), name="espelho-atendimento", daemon=True).start()

    def _seguir(self, correu: bool) -> None:
        relogio = threading.Event()
        while True:
            relogio.wait(INTERVALO_DA_RENOVACAO_S if correu else INTERVALO_DEPOIS_DE_FALHAR_S)
            correu = self.renovar()

    def _cofre(self) -> DopplerSecretProvider:
        actual = self._actual
        if actual is None or self._agora() - actual[1] > VALIDADE_S:
            raise CofreInacessivelError(self.nome, "sem uma leitura recente do projecto")
        return actual[0]

    def health(self) -> None:
        self._cofre()

    def get(self, ref: str) -> str:
        return self._cofre().get(ref)  # kamba:secrets-inventory dinamico a porta a delegar no leitor do projecto; alcanca chatwoot_bot_secret

    def get_ring(self, ref: str) -> tuple[str, str | None]:
        return self._cofre().get_ring(ref)  # kamba:secrets-inventory dinamico a porta a delegar no leitor do projecto; alcanca chatwoot_bot_secret

    def versions(self, ref: str) -> tuple[str, ...]:
        return self._cofre().versions(ref)  # kamba:secrets-inventory dinamico a porta a delegar no leitor do projecto; alcanca chatwoot_bot_secret


__all__ = [
    "INTERVALO_DA_RENOVACAO_S",
    "INTERVALO_DEPOIS_DE_FALHAR_S",
    "VALIDADE_S",
    "EspelhoDoProjecto",
]
