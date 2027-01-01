"""O portao do acesso de excepcao nos ensaios: o modulo, e a consola de pagamentos dele (KAM-484).

O `kamba_breakglass.py` corre no host, so com a biblioteca padrao, e nao e um pacote instalado: carrega-se
pelo caminho. A consola fala com a base pelo transporte do host, o `docker exec ... psql`.
"""

from __future__ import annotations

import importlib.util
import io
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ligacao

PORTAO = Path(__file__).resolve().parents[2] / "infra" / "modules" / "host-base" / "kamba_breakglass.py"


def _portao():
    especificacao = importlib.util.spec_from_file_location("kamba_breakglass", PORTAO)
    modulo = importlib.util.module_from_spec(especificacao)
    # O `dataclass` procura o modulo em `sys.modules` para resolver as anotacoes.
    sys.modules[especificacao.name] = modulo
    especificacao.loader.exec_module(modulo)
    return modulo


bg = _portao()


def base_do_ensaio() -> "bg.Base":
    """O contentor e o que o `db/gate_bd.py` levanta, com a imagem do PostgreSQL de `prod`
    (`ci/supply-chain/imagens.yaml`), e por isso com o mesmo `psql`. Sem o nome dele, falha, e nao salta."""
    contentor = os.environ.get("KAMBA_GATE_CONTENTOR")
    if not contentor:
        raise AssertionError("KAMBA_GATE_CONTENTOR por definir: corre pelo db/gate_bd.py")
    return bg.Base(contentor, ligacao.alvo().base, ligacao.credenciais("breakglass")[1])


def na_consola(pessoa: str, *linhas: str, gravar=None, actor: str = "SHA256:ensaio",
               perfil: str = "pagamentos", valores=None) -> tuple[int, str]:
    """`(codigo, o que se leu)` de uma sessao de `pessoa` que escreve `linhas` e fecha.

    Sem `gravar`, as linhas `breakglass.action` nao se escrevem: medem-se no `test_consola_de_pagamentos.py`,
    e aqui deixavam a cadeia de plataforma com linhas que as descidas de outros ensaios recusam.
    """
    escritas = iter(linhas)

    def ler_linha(_pergunta: str) -> str:
        try:
            return next(escritas)
        except StopIteration:
            raise EOFError from None

    dito = io.StringIO()
    codigo = bg.consola_de_pagamentos(
        bg.Sessao(
            sessao=uuid.uuid4().hex, actor=actor, perfil=perfil, ambiente="staging", host="kamba-staging-1",
            prazo=datetime.now(timezone.utc) + timedelta(hours=1), pessoa=pessoa),
        gravar or (lambda *_: None), base_do_ensaio().correr, ler_linha, dito, dito, valores=valores)
    return codigo, dito.getvalue()


def na_base(loja: str, sql: str, *valores: object) -> str:
    """Uma decisao pela funcao da base, como o portao a chama e com o papel dele."""
    conexao = ligacao.ligar("breakglass")
    try:
        cursor = conexao.cursor()
        cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (loja,))
        cursor.execute(sql, valores)
        desfecho = cursor.fetchone()[0]
        conexao.commit()
        return desfecho
    finally:
        conexao.close()
