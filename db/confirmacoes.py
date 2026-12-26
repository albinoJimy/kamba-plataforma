"""Ver as confirmacoes de pagamento paradas, e quem confirma numa loja (KAM-495).

    python db/confirmacoes.py lojas <parte do nome>
    python db/confirmacoes.py ver [<loja>]

**So le.** Parar e retomar sao do acesso de excepcao, com a chave de cada pessoa (KAM-484):
`docs/runbooks/pagamento-retido.md` §6.

**Recusa fora de `dev` e `staging`.** Em producao uma pessoa nao usa a credencial do lote
(`docs/tecnica/08` §3.3, regra 5): o portao mostra o mesmo.

Codigos de saida: 0 feito, 1 recusado por regra, 2 erro de uso ou de ambiente.
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from collections.abc import Callable

import ligacao
from dlq import SAIDA_ERRO, SAIDA_OK, SAIDA_RECUSA, formatar_idade

AMBIENTES = ("dev", "staging")

SQL_VER = (
    "SELECT s.id::text, EXTRACT(EPOCH FROM (now() - s.criado_at))::bigint, "
    "       CASE WHEN s.contact_id IS NULL THEN 'loja' ELSE s.contact_id::text END, "
    "       s.tenant_id::text, t.nome, s.operador || ' (' || s.motivo || ')', "
    "       coalesce(s.aprovado_por || ' (' || s.aprovado_prova || ', ' || s.aprovado_motivo || ')', '-') "
    "  FROM platform.payment_confirmation_suspensions s JOIN platform.tenants t ON t.id = s.tenant_id "
    " WHERE s.levantado_at IS NULL AND (%s::uuid IS NULL OR s.tenant_id = %s::uuid) "
    " ORDER BY s.criado_at, s.id"
)
SQL_PESSOAS = (
    "SELECT p.contact_id::text, p.papel, p.ativo, p.pode_segunda_aprovacao "
    "  FROM platform.payment_confirmers p WHERE p.tenant_id = %s ORDER BY p.papel, p.criado_at"
)
#: Sem o valor: quem confirma ve-o no banco, e o que se le ao telefone chega a quem o roubou.
SQL_POR_CONFIRMAR = (
    "SELECT o.numero_publico, EXTRACT(EPOCH FROM (now() - max(m.criado_at)))::bigint, "
    "       coalesce(bool_or(m.decisao = 'exige_segunda'), false) "
    "  FROM platform.payment_charges c "
    "  JOIN platform.orders_mirror o ON o.tenant_id = c.tenant_id AND o.id = c.order_id "
    "  JOIN platform.manual_confirmations m ON m.tenant_id = c.tenant_id AND m.charge_id = c.id "
    "   AND m.fase <> 'comprovativo_cliente' "
    " WHERE c.tenant_id = %s AND c.provider = 'manual' AND c.estado = 'pendente_confirmacao' "
    " GROUP BY o.id, o.numero_publico ORDER BY max(m.criado_at)"
)
SQL_LOJAS = (
    "SELECT t.id::text, t.nome, t.estado FROM platform.tenants t "
    "WHERE strpos(lower(t.nome), lower(%s)) > 0 ORDER BY t.nome, t.id LIMIT 20"
)


def lojas(cursor, nome: str) -> list[str]:
    cursor.execute(SQL_LOJAS, (nome,))
    return [f"{i}  {estado}  {nome_da_loja}" for i, nome_da_loja, estado in cursor.fetchall()] or ["nenhuma loja com este nome."]


def ver(cursor, loja: str | None) -> list[str]:
    cursor.execute(SQL_VER, (loja, loja))
    linhas = [
        f"{i}  ha {formatar_idade(idade)}  loja {tenant} ({nome})  parado: {alvo}\n"
        f"    parou: {quem}\n    ja aprovou levantar: {aprovou}"
        for i, idade, alvo, tenant, nome, quem, aprovou in cursor.fetchall()
    ] or ["nada parado."]
    if loja is not None:
        cursor.execute(SQL_PESSOAS, (loja,))
        linhas += ["quem confirma nesta loja:"] + [
            f"    {contacto}  {papel}  {'activo' if ativo else 'inactivo'}{'  segunda pessoa' if segunda else ''}"
            for contacto, papel, ativo, segunda in cursor.fetchall()
        ]
        cursor.execute(SQL_POR_CONFIRMAR, (loja,))
        linhas += ["pagamentos por confirmar:"] + (
            [
                f"    {numero}  ha {formatar_idade(idade)}{'  ja teve uma primeira confirmacao' if primeira else ''}"
                for numero, idade, primeira in cursor.fetchall()
            ]
            or ["    nenhum"]
        )
    return linhas


def ler(nome: str, consulta: Callable[..., list[str]]) -> int:
    """Corre `consulta(cursor)` como `kamba_batch` e imprime-a. E tambem a da `db/retidos.py`."""
    import pg8000.dbapi

    ambiente = os.environ.get("KAMBA_ENV", "")
    if ambiente not in AMBIENTES:
        print(
            f"{nome}: KAMBA_ENV={ambiente or '(nao definida)'}: so corre em {' e '.join(AMBIENTES)}. "
            "Em producao, pelo acesso de excepcao: docs/runbooks/pagamento-retido.md.",
            file=sys.stderr,
        )
        return SAIDA_RECUSA
    try:
        conexao = ligacao.ligar("batch")
    except ligacao.ConfiguracaoEmFalta as erro:
        print(f"{nome}: {erro}", file=sys.stderr)
        return SAIDA_ERRO
    try:
        print("\n".join(consulta(conexao.cursor())))
        return SAIDA_OK
    except pg8000.dbapi.DatabaseError as erro:
        print(f"{nome}: a base recusou a operacao: {erro}", file=sys.stderr)
        return SAIDA_ERRO
    finally:
        conexao.close()


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(prog="confirmacoes", description=__doc__.split("\n")[0])
    comandos = analisador.add_subparsers(dest="comando", required=True)
    comandos.add_parser("lojas", help="procura o id de uma loja").add_argument("nome")
    comandos.add_parser("ver", help="o que esta parado, o mais antigo primeiro").add_argument("loja", type=uuid.UUID, nargs="?")
    argumentos = analisador.parse_args(argv)
    if argumentos.comando == "lojas":
        return ler("confirmacoes", lambda cursor: lojas(cursor, argumentos.nome))
    return ler("confirmacoes", lambda cursor: ver(cursor, argumentos.loja and str(argumentos.loja)))


if __name__ == "__main__":
    sys.exit(main())
