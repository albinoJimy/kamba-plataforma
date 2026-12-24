"""O codigo da ultima falha de uma entrada da DLQ (KAM-456).

O `tentativas_esgotadas` diz que se desistiu, e nao porque. Este modulo da o porque:
um codigo de `CODIGOS_DA_FALHA`, que vai para `platform.events_dlq.ultima_falha`, e a
classe do que nao se conhece para a `ultima_falha_classe`.

**Nunca a mensagem da excepcao**, que pode citar um telefone, um texto de cliente ou
uma referencia de pagamento. O que nao se conhece fica `desconhecido:<Classe>`: o nome
da classe e deste codigo ou de uma biblioteca, e nao de quem escreveu a mensagem.

Quem conhece o seu erro di-lo na propria classe, no atributo `codigo_da_falha`; aqui
so se conhecem os erros da base, que sao os mesmos para todos os consumidores.
"""

from __future__ import annotations

from typing import Final

from kamba_core.logger.politica import codigo_com_classe

SEM_CONVERSA: Final = "sem_conversa"
SEM_CONTACTO: Final = "sem_contacto"
SEM_MARCACAO: Final = "sem_marcacao"
REFERENCIA_RECUSADA: Final = "referencia_recusada"
PRECONDICAO_POR_CUMPRIR: Final = "precondicao_por_cumprir"
ENVELOPE_EM_FALTA: Final = "envelope_em_falta"
BASE_INDISPONIVEL: Final = "base_indisponivel"
BASE_RECUSOU: Final = "base_recusou"
SERVICO_INDISPONIVEL: Final = "servico_indisponivel"
SERVICO_RECUSOU: Final = "servico_recusou"
DESCONHECIDO: Final = "desconhecido"

#: Lista **fechada** (dicionario §3.33, *proposta*).
#:
#: `sem_conversa`             o contacto existe e nao tem conversa neste *tenant*
#: `sem_contacto`             nao se sabe a quem falar
#: `sem_marcacao`             nao se sabe que marcacao e a do pagamento
#: `referencia_recusada`      a mensagem da referencia nao passou o *renderer*
#: `precondicao_por_cumprir`  esperou-se por um estado que nao chegou
#: `envelope_em_falta`        o arquivo nao tem o evento
#: `base_indisponivel`        a base nao respondeu, ou estava a cair, cheia ou ocupada
#: `base_recusou`             a base respondeu com um erro (restricao, privilegio, SQL)
#: `servico_indisponivel`     outro servico nao respondeu
#: `servico_recusou`          outro servico respondeu, e a resposta nao serve
#: `desconhecido`             tudo o resto, com o nome da classe a seguir a `:`
CODIGOS_DA_FALHA: Final = (
    SEM_CONVERSA,
    SEM_CONTACTO,
    SEM_MARCACAO,
    REFERENCIA_RECUSADA,
    PRECONDICAO_POR_CUMPRIR,
    ENVELOPE_EM_FALTA,
    BASE_INDISPONIVEL,
    BASE_RECUSOU,
    SERVICO_INDISPONIVEL,
    SERVICO_RECUSOU,
    DESCONHECIDO,
)

#: As classes de SQLSTATE em que a base nao esta em condicoes de responder: ligacao
#: (08), transaccao desfeita por concorrencia (40), recursos esgotados (53), intervencao
#: do operador (57) e erro do sistema (58). Em todas, repetir mais tarde pode servir.
_CLASSES_DE_INDISPONIVEL: Final = frozenset({"08", "40", "53", "57", "58"})
#: Uma tranca que nao se obteve a tempo; o resto da classe 55 nao passa com o tempo.
_TRANCA_OCUPADA: Final = "55P03"


def _da_base(erro: BaseException) -> str | None:
    """O codigo de um erro do `pg8000`, ou `None` se nao for dele.

    Pelo nome, sem importar o condutor: quem usa este pacote recebe a ligacao de fora.
    """
    nomes = {c.__name__ for c in type(erro).__mro__ if c.__module__.split(".")[0] == "pg8000"}
    if "InterfaceError" in nomes:
        return BASE_INDISPONIVEL
    if "DatabaseError" not in nomes:
        return None
    # O `pg8000` poe os campos da resposta do servidor num `dict`; o `C` e o SQLSTATE.
    campos = erro.args[0] if erro.args else None
    estado = campos.get("C") if isinstance(campos, dict) else None
    if isinstance(estado, str) and (
        estado[:2] in _CLASSES_DE_INDISPONIVEL or estado == _TRANCA_OCUPADA
    ):
        return BASE_INDISPONIVEL
    return BASE_RECUSOU


def codigo_da_falha(erro: BaseException) -> str:
    """O codigo de `erro`, pela primeira causa que se conheca na cadeia do `raise ... from`.

    A cadeia segue-se porque quem embrulha perde a causa: um `NotificacaoIndisponivel`
    levantado por a base ter caido e a base que caiu. Sem causa conhecida, a classe e a
    da **origem** e nao a de quem embrulhou, que seria a mesma para todos os defeitos.
    """
    vistos: set[int] = set()
    actual: BaseException | None = erro
    origem = erro
    while actual is not None and id(actual) not in vistos:
        vistos.add(id(actual))
        origem = actual
        declarado = getattr(actual, "codigo_da_falha", None)
        if isinstance(declarado, str) and declarado in CODIGOS_DA_FALHA:
            return declarado
        da_base = _da_base(actual)
        if da_base is not None:
            return da_base
        actual = actual.__cause__
    # A forma do nome e a do registo: um que nao a tenha cai, e fica so `desconhecido`.
    return str(codigo_com_classe(DESCONHECIDO, type(origem).__name__))


def colunas_da_falha(falha: str | None) -> tuple[str | None, str | None]:
    """`ultima_falha` e `ultima_falha_classe`: o `desconhecido:<Classe>` partido em dois."""
    if falha is None:
        return None, None
    codigo, _, classe = falha.partition(":")
    return codigo, classe or None
