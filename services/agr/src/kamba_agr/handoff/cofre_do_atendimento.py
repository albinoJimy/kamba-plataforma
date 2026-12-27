"""De onde o AGR le o `chatwoot_bot_secret` de cada loja (KAM-448).

O nome leva o `tenant_id`, e por isso nenhum compose o declara: em producao vive
no projecto Doppler dos segredos do atendimento, que o `onboarding-lote` escreve
e o `worker-canal-hnd` le (`packages/core-ts/src/secrets/atendimento.ts`). O AGR
le so este, para conferir quem lhe pede a retoma de uma conversa.

Ler nao vai a rede: ver `espelho_do_projecto.py`. Sem o *token* de leitura, le-se do ambiente, como antes: e assim que a loja de
ensaio de `staging` o tem. Uma referencia que nao existe continua a levantar
`SecretAusenteError`, e o `verificador` recusa. Fecha, e nao abre.
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Callable, Mapping
from typing import Final

from kamba_core.secrets import (
    CONFIGURACAO_DO_DOPPLER,
    DopplerSecretProvider,
    SecretAusenteError,
    Secrets,
    Transporte,
    transporte_http_de_leitura,
)

from .espelho_do_projecto import EspelhoDoProjecto

#: O *token* so de leitura do projecto (`ops/secrets-inventory.yaml`).
REF_DA_LEITURA_DO_ATENDIMENTO: Final = "doppler_atendimento_leitura"
#: O nome do projecto e a variavel que o muda: os do `atendimento.ts`, e um ensaio compara-os.
PROJECTO_DO_ATENDIMENTO_POR_OMISSAO: Final = "kamba-atendimento"
VARIAVEL_DO_PROJECTO_DO_ATENDIMENTO: Final = "KAMBA_ATENDIMENTO_PROJECTO"


def leitor_do_atendimento(
    ambiente: str,
    segredos: Secrets,
    *,
    servico: str,
    ambiente_do_processo: Mapping[str, str] | None = None,
    transporte: Transporte = transporte_http_de_leitura,
    agora: Callable[[], float] = time.monotonic,
    ao_mudar: Callable[[str | None], None] = lambda _codigo: None,
) -> tuple[Callable[[str], str], str]:
    """Devolve `(ler, motivo)`, como o `leitor_das_chaves`. O motivo e uma etiqueta fixa."""
    env = os.environ if ambiente_do_processo is None else ambiente_do_processo
    try:
        token = segredos.get(REF_DA_LEITURA_DO_ATENDIMENTO)  # kamba:secrets-inventory dinamico a constante REF_DA_LEITURA_DO_ATENDIMENTO deste ficheiro e a dona do nome; alcanca doppler_atendimento_leitura
    except SecretAusenteError:
        return segredos.get, "atendimento_do_ambiente"
    projecto = env.get(VARIAVEL_DO_PROJECTO_DO_ATENDIMENTO, "").strip() or PROJECTO_DO_ATENDIMENTO_POR_OMISSAO
    espelho = EspelhoDoProjecto(
        lambda: DopplerSecretProvider(
            ambiente, projecto, CONFIGURACAO_DO_DOPPLER[ambiente], token, transporte, ttl_descarga_s=math.inf, agora=agora
        ),
        agora,
        ao_mudar,
    )
    espelho.manter()
    fachada = Secrets(
        servico=servico,
        provider=espelho,
        obrigatorios=(),
        agora=agora,
    )
    return fachada.get, "atendimento_do_projecto_proprio"


__all__ = [
    "PROJECTO_DO_ATENDIMENTO_POR_OMISSAO",
    "REF_DA_LEITURA_DO_ATENDIMENTO",
    "VARIAVEL_DO_PROJECTO_DO_ATENDIMENTO",
    "leitor_do_atendimento",
]
