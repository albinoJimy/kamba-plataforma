"""A excepcao do ambiente de validacao: a marca e a opcao (KAM-274, ADR-L013 (h)).

Decisao do fundador de 2026-12-01, forma A: em `staging`, e so com as duas
variaveis abaixo, a porta aceita a linha `pendente` da loja ficticia para um
fornecedor e para as `FINALIDADES_DA_VALIDACAO` (a `classificacao_de_catalogo`, e a
`conversa` desde o KAM-363, e a `visao` desde o KAM-614). A base continua a dizer a
verdade — procedimento pendente, sem `apd_ref` — e a linha, sozinha, nao abre
nada em ambiente nenhum.

    KAMBA_DADOS_DA_LOJA             `ficticios`, e mais nenhum valor. Sem omissao.
    KAMBA_VALIDACAO_DESTINO_LLM     o nome de um fornecedor. Sem omissao.

**Presente e diferente de ter valor.** Em `prod` recusa-se a variavel que exista,
vazia incluida: um compose que a interpole para vazio ja a declarou, e a proxima
edicao enche-a.

**Um ambiente desconhecido e `prod`**, como no `golive.py`.

A opcao das fotos (ADR-L013 (i)) continua a nao existir: fora de `prod` so o desenho de
ensaio chega a visao, reconhecido pelo conteudo (KAM-614).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from .golive import AMBIENTE_DEV, AMBIENTE_PROD, AMBIENTE_STAGING
from .porta import ExcepcaoDeValidacao

#: A marca de dados ficticios (ADR-L013 (b4)). **Nao e o `KAMBA_DATA_CLASS`.**
VARIAVEL_DADOS_DA_LOJA: Final = "KAMBA_DADOS_DA_LOJA"
DADOS_FICTICIOS: Final = "ficticios"

#: A opcao: o fornecedor que a excepcao cobre.
VARIAVEL_DESTINO_LLM: Final = "KAMBA_VALIDACAO_DESTINO_LLM"

#: A forma da coluna `provider` da revisao `0036`.
FORMA_DO_FORNECEDOR: Final = re.compile(r"[a-z][a-z0-9_-]{1,62}")


class ValidacaoRecusada(RuntimeError):
    """A configuracao da validacao nao serve aqui. Nomeia a variavel, nunca o valor."""

    def __init__(self, variavel: str, motivo: str, razao: str) -> None:
        #: Para o `error_code` do arranque: a variavel em minusculas e o motivo.
        self.codigo = f"{variavel.lower()}_{motivo}"
        super().__init__(f"`{variavel}`: {razao} (KAM-274, ADR-L013)")


def _fora_de_prod(ambiente: str) -> bool:
    return ambiente in (AMBIENTE_DEV, AMBIENTE_STAGING)


def _recusar_em_prod(env: Mapping[str, str | None], variavel: str) -> None:
    if env.get(variavel) is not None:
        raise ValidacaoRecusada(
            variavel, "em_prod", f"definida em `{AMBIENTE_PROD}`, que a recusa com qualquer valor"
        )


def exigir_marca(ambiente: str, env: Mapping[str, str | None]) -> None:
    """Levanta se isto nao for `staging` com a marca de dados ficticios.

    E a trava de quem escreve dados de validacao: o comando deste modulo e o do
    KAM-276, que cria a loja.
    """
    if not _fora_de_prod(ambiente):
        _recusar_em_prod(env, VARIAVEL_DADOS_DA_LOJA)
    if ambiente != AMBIENTE_STAGING:
        raise ValidacaoRecusada(
            "KAMBA_ENV", "fora_de_staging", f"so `{AMBIENTE_STAGING}` tem dados de validacao"
        )
    marca = env.get(VARIAVEL_DADOS_DA_LOJA)
    if marca is None:
        raise ValidacaoRecusada(VARIAVEL_DADOS_DA_LOJA, "ausente", "nao esta definida")
    if marca != DADOS_FICTICIOS:
        raise ValidacaoRecusada(
            VARIAVEL_DADOS_DA_LOJA, "diferente", f"o unico valor e `{DADOS_FICTICIOS}`"
        )


def ler_excepcao(
    ambiente: str, env: Mapping[str, str | None]
) -> ExcepcaoDeValidacao | None:
    """A excepcao deste processo, ou `None`. Chama-se no arranque, e levanta.

    Sem a opcao devolve `None` e nada muda, nos tres ambientes; em `prod` a marca
    sozinha tambem se recusa, que e a linha (b) do ADR-L013.
    """
    if not _fora_de_prod(ambiente):
        _recusar_em_prod(env, VARIAVEL_DESTINO_LLM)
        _recusar_em_prod(env, VARIAVEL_DADOS_DA_LOJA)
        return None
    fornecedor = env.get(VARIAVEL_DESTINO_LLM)
    if fornecedor is None:
        return None
    if ambiente != AMBIENTE_STAGING:
        raise ValidacaoRecusada(
            VARIAVEL_DESTINO_LLM, "fora_de_staging", f"so vale em `{AMBIENTE_STAGING}`"
        )
    exigir_marca(ambiente, env)
    if FORMA_DO_FORNECEDOR.fullmatch(fornecedor) is None:
        raise ValidacaoRecusada(
            VARIAVEL_DESTINO_LLM, "invalida", "nao e o nome de um fornecedor"
        )
    return ExcepcaoDeValidacao(fornecedor)
