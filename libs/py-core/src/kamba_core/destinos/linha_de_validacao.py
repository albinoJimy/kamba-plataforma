"""A linha da loja ficticia em `tenant_destinations` (KAM-274, forma A).

    python -m kamba_core.destinos.linha_de_validacao --loja <uuid> \\
        --fornecedor <nome> --pais <AA> --retencao-zero sim|nao --sem-treino sim|nao \\
        --finalidade classificacao_de_catalogo|conversa|visao
    python -m kamba_core.destinos.linha_de_validacao --loja <uuid> \\
        --fornecedor <nome> --pais <AA> --finalidade classificacao_de_catalogo|conversa|visao --retirar

Escreve **uma** linha `pendente`, da loja e nunca global, com a finalidade
`classificacao_de_catalogo`, `conversa` (KAM-363) ou `visao` (KAM-614), dita sempre no argumento, e sem
`apd_ref` nem contrato. Os dois booleanos sao o
que o fornecedor confirmou, mesmo que seja «nao» (resposta 3 do fundador), e nao
tem omissao. A linha nao autoriza nada sem a opcao do `validacao.py`.

Corre como `kamba_batch` — o papel que a revisao `0036` deixa escrever a tabela —
com a imagem do AGR, que traz o `kamba_core` e o `pg8000`. A linha do `audit_log`
vai na **mesma transaccao**: sem ela nao ha destino escrito.

**Duas travas independentes.** A primeira le o ambiente, antes de abrir ligacao:
so `staging`, e so com a marca de dados ficticios (`exigir_marca`). A segunda
pergunta a base: a loja existe, e nenhuma outra esta aberta (ADR-L013 (a)). O `--retirar` so pede
a primeira, porque fechar uma linha nao depende de quantas lojas ha.

**Nao corrige nem substitui.** Havendo outra linha da loja para a mesma finalidade,
ou a mesma com outro conteudo, recusa; a linha que ja la esta igual da 0 sem
escrever. O `--retirar` so apaga uma `pendente` sem `apd_ref` nem contrato **que
tenha no `audit_log` a escrita deste comando**: a `pendente` de um procedimento
por submeter tem a mesma forma, e essa nao se toca.

Retirar tira o efeito em 60 s, que e o TTL da porta.

Codigos de saida: 0 feito (ou ja estava), 1 recusa, 2 configuracao ou base.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from .. import tenant_guard
from ..logger import instalar
from .porta import ESTADO_PENDENTE, FINALIDADE_CLASSIFICACAO, FINALIDADES_DA_VALIDACAO
from .validacao import FORMA_DO_FORNECEDOR, ValidacaoRecusada, exigir_marca

SERVICO: Final = "destino-de-validacao"
JOB: Final = "destino_de_validacao"
PAPEL: Final = "kamba_batch"
VAR_SENHA: Final = "KAMBA_SECRET_DB_BATCH_PASSWORD"
ACTOR: Final = "kamba_batch:destino_de_validacao"
#: A forma da coluna `country` da revisao `0036`.
FORMA_DO_PAIS: Final = re.compile(r"[A-Z]{2}")

#: A pedida, e qualquer outra que ja tenha aberto e nao tenha encerrado. As que as medicoes deixam por abrir ou
#: encerradas nao conversam com clientes, e nao contam (KAM-614).
SQL_LOJAS: Final = (
    "SELECT t.id::text FROM platform.tenants t WHERE t.id = %s::uuid OR t.estado NOT IN ('onboarding', 'encerrado')"
)

SQL_LINHAS: Final = """
  SELECT d.id::text, d.provider, d.country, d.status, d.retencao_zero, d.sem_treino,
         d.apd_ref IS NULL AND d.contrato_ref IS NULL AND EXISTS (
           SELECT 1 FROM platform.audit_log a
            WHERE a.tenant_id = d.tenant_id AND a.actor_id = %s
              AND a.entity = 'tenant_destinations' AND a.entity_id = d.id::text
         )
    FROM platform.tenant_destinations d
   WHERE d.tenant_id = %s::uuid AND d.purpose = %s
"""

SQL_ESCREVER: Final = """
  INSERT INTO platform.tenant_destinations
         (tenant_id, provider, country, purpose, status, retencao_zero, sem_treino)
  VALUES (%s::uuid, %s, %s, %s, %s, %s, %s)
  RETURNING id::text
"""

SQL_RETIRAR: Final = """
  DELETE FROM platform.tenant_destinations
   WHERE id = %s::uuid AND tenant_id = %s::uuid AND purpose = %s AND status = %s
     AND apd_ref IS NULL AND contrato_ref IS NULL
  RETURNING id::text
"""

#: Na cadeia da loja. `batch.run` e o «uso de kamba_batch» do `docs/tecnica/08` §6.
SQL_AUDITAR: Final = """
  SELECT platform.audit_append(
           %s::uuid, 'system', %s, 'batch.run', 'tenant_destinations', %s, NULL,
           sha256(%s::bytea)
         )
"""

ESCRITA: Final = "destino_de_validacao_escrito"
JA_ESTAVA: Final = "destino_de_validacao_ja_estava"
RETIRADA: Final = "destino_de_validacao_retirado"
NADA_A_RETIRAR: Final = "destino_de_validacao_nada_a_retirar"


class Recusa(RuntimeError):
    """O pedido nao se faz. O `codigo` vai para o registo; a frase, nunca com valores."""

    def __init__(self, codigo: str, frase: str) -> None:
        self.codigo = codigo
        super().__init__(frase)


class ConfiguracaoEmFalta(Recusa):
    """Uma variavel da ligacao em falta ou ilegivel: codigo de saida 2."""


@dataclass(frozen=True)
class Pedido:
    loja: str
    fornecedor: str
    pais: str
    #: `None` no `--retirar`, que nao os usa.
    retencao_zero: bool | None = None
    sem_treino: bool | None = None
    #: Uma de `FINALIDADES_DA_VALIDACAO` (KAM-363).
    finalidade: str = FINALIDADE_CLASSIFICACAO


def _auditar(cursor: Any, pedido: Pedido, destino: str, accao: str) -> None:
    resumo = json.dumps(
        {
            "accao": accao,
            "country": pedido.pais,
            "provider": pedido.fornecedor,
            "purpose": pedido.finalidade,
            "retencao_zero": pedido.retencao_zero,
            "sem_treino": pedido.sem_treino,
            "status": ESTADO_PENDENTE,
        },
        sort_keys=True,
    ).encode()
    cursor.execute(SQL_AUDITAR, (pedido.loja, ACTOR, destino, resumo))


def _linhas(cursor: Any, pedido: Pedido) -> list[tuple]:
    cursor.execute(SQL_LINHAS, (ACTOR, pedido.loja, pedido.finalidade))
    return [tuple(linha) for linha in cursor.fetchall()]


def escrever(cursor: Any, pedido: Pedido) -> str:
    """A linha e a auditoria dela, na transaccao de quem chama."""
    cursor.execute(SQL_LOJAS, (pedido.loja,))
    lojas = [linha[0] for linha in cursor.fetchall()]
    if pedido.loja not in lojas:
        raise Recusa("loja_inexistente", "a loja indicada nao existe nesta base")
    if len(lojas) != 1:
        raise Recusa("outra_loja", "a base tem outra loja aberta: nao e a de validacao")
    existentes = _linhas(cursor, pedido)
    if existentes:
        igual = (
            pedido.fornecedor, pedido.pais, ESTADO_PENDENTE,
            pedido.retencao_zero, pedido.sem_treino, True,
        )
        if len(existentes) == 1 and existentes[0][1:] == igual:
            return JA_ESTAVA
        raise Recusa(
            "outra_linha", "a loja ja tem outra linha para esta finalidade: nao se substitui"
        )
    cursor.execute(
        SQL_ESCREVER,
        (
            pedido.loja, pedido.fornecedor, pedido.pais, pedido.finalidade,
            ESTADO_PENDENTE, pedido.retencao_zero, pedido.sem_treino,
        ),
    )
    _auditar(cursor, pedido, cursor.fetchone()[0], "escrever")
    return ESCRITA


def retirar(cursor: Any, pedido: Pedido) -> str:
    """Apaga a linha que este comando escreveu, e audita. Nunca outra."""
    alvo = [
        linha for linha in _linhas(cursor, pedido)
        if linha[1:3] == (pedido.fornecedor, pedido.pais)
    ]
    if not alvo:
        return NADA_A_RETIRAR
    if not alvo[0][6]:
        raise Recusa("linha_de_procedimento", "a linha nao e a que este comando escreveu")
    cursor.execute(
        SQL_RETIRAR, (alvo[0][0], pedido.loja, pedido.finalidade, ESTADO_PENDENTE)
    )
    if cursor.fetchone() is None:
        raise Recusa("linha_de_procedimento", "a linha nao e a que este comando escreveu")
    _auditar(cursor, pedido, alvo[0][0], "retirar")
    return RETIRADA


def executar(abrir: Callable[[], Any], pedido: Pedido, fechar_a_linha: bool) -> str:
    """Uma ligacao, uma transaccao: confirma tudo ou desfaz tudo."""
    ligacao = abrir()
    try:
        with tenant_guard.tx_batch(ligacao, JOB) as cursor:
            return (retirar if fechar_a_linha else escrever)(cursor, pedido)
    finally:
        ligacao.close()


def _exigir(ambiente: Mapping[str, str], nome: str) -> str:
    valor = (ambiente.get(nome) or "").strip()
    if not valor:
        raise ConfiguracaoEmFalta(f"falta_{nome.lower()}", f"a variavel de ambiente {nome} nao esta definida")
    return valor


def ligador(ambiente: Mapping[str, str]) -> Callable[[], Any]:
    """A fabrica da ligacao, com o `application_name` proprio (KAM-282)."""
    base, senha = _exigir(ambiente, "KAMBA_DB_NAME"), _exigir(ambiente, VAR_SENHA)
    porta = ambiente.get("KAMBA_DB_PORT", "5432")
    if not porta.isdigit():
        raise ConfiguracaoEmFalta("porta_invalida", "KAMBA_DB_PORT tem de ser um numero de porta")

    def ligar() -> Any:
        import pg8000.dbapi

        ligacao = pg8000.dbapi.connect(
            user=PAPEL,
            password=senha,
            host=ambiente.get("KAMBA_DB_HOST", "127.0.0.1"),
            port=int(porta),
            database=base,
            application_name=f"kamba-{SERVICO}",
        )
        ligacao.autocommit = False
        return ligacao

    return ligar


def _uuid(valor: str) -> str:
    return str(uuid.UUID(valor))


def _forma(padrao: re.Pattern[str]) -> Callable[[str], str]:
    def conferir(valor: str) -> str:
        if padrao.fullmatch(valor) is None:
            raise argparse.ArgumentTypeError("forma invalida")
        return valor

    return conferir


def _sim_ou_nao(valor: str) -> bool:
    if valor not in ("sim", "nao"):
        raise argparse.ArgumentTypeError("e `sim` ou `nao`")
    return valor == "sim"


def ler_argumentos(argv: Sequence[str] | None) -> tuple[Pedido, bool]:
    leitor = argparse.ArgumentParser(prog="python -m kamba_core.destinos.linha_de_validacao")
    leitor.add_argument("--loja", required=True, type=_uuid)
    leitor.add_argument("--fornecedor", required=True, type=_forma(FORMA_DO_FORNECEDOR))
    leitor.add_argument("--pais", required=True, type=_forma(FORMA_DO_PAIS))
    leitor.add_argument("--retencao-zero", type=_sim_ou_nao, metavar="sim|nao")
    leitor.add_argument("--sem-treino", type=_sim_ou_nao, metavar="sim|nao")
    leitor.add_argument("--retirar", action="store_true")
    # Sem omissao (KAM-363, achado 7 da revisao): um `--retirar` sem ela tirava a
    # linha do catalogo a quem queria tirar a da conversa.
    leitor.add_argument("--finalidade", required=True, choices=FINALIDADES_DA_VALIDACAO)
    a = leitor.parse_args(argv)
    if not a.retirar and (a.retencao_zero is None or a.sem_treino is None):
        leitor.error("--retencao-zero e --sem-treino sao obrigatorios: diga o que o fornecedor confirmou")
    if a.retirar and not (a.retencao_zero is None and a.sem_treino is None):
        leitor.error("--retirar nao leva --retencao-zero nem --sem-treino")
    return Pedido(a.loja, a.fornecedor, a.pais, a.retencao_zero, a.sem_treino, a.finalidade), a.retirar


def main(
    argv: Sequence[str] | None = None,
    ambiente: Mapping[str, str] | None = None,
    abrir: Callable[[], Any] | None = None,
) -> int:
    ambiente = os.environ if ambiente is None else ambiente
    pedido, fechar_a_linha = ler_argumentos(argv)
    log = instalar(SERVICO)
    try:
        # Antes de abrir ligacao, e sem omissao: um `KAMBA_ENV` ausente nao e staging.
        exigir_marca(ambiente.get("KAMBA_ENV", ""), ambiente)
        resultado = executar(abrir or ligador(ambiente), pedido, fechar_a_linha)
    except (ValidacaoRecusada, Recusa) as exc:
        log.excepcao(exc, exc.codigo)
        return 2 if isinstance(exc, ConfiguracaoEmFalta) else 1
    except Exception as exc:  # noqa: BLE001 — o registo leva a classe, nunca a mensagem
        log.excepcao(exc, "destino_de_validacao_falhou")
        return 2
    log.info(outcome=resultado)
    return 0


if __name__ == "__main__":
    sys.exit(main())
