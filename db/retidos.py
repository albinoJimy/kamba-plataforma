"""Ver os pagamentos retidos por um limite (KAM-433).

    python db/retidos.py listar

**So le.** Libertar e recusar sao do acesso de excepcao, com a chave de cada pessoa (KAM-484):
`docs/runbooks/pagamento-retido.md`. Corre como `kamba_batch`, e por isso recusa fora de `dev` e
`staging`, como a `db/confirmacoes.py`.

Codigos de saida: 0 feito, 1 recusado por regra, 2 erro de uso ou de ambiente.
"""

from __future__ import annotations

import argparse
import sys

from confirmacoes import ler
from dlq import formatar_idade


def listar(cursor) -> list[str]:
    cursor.execute(
        "SELECT r.confirmacao_id::text, EXTRACT(EPOCH FROM (now() - r.retido_at))::bigint, "
        "       coalesce(r.numero_publico, '-'), r.metodo, r.amount_minor, r.currency, r.motivo, r.tenant_id::text, "
        "       coalesce((SELECT string_agg(d.operador || ' (' || d.motivo || ')', ', ' ORDER BY d.criado_at) "
        "          FROM platform.retained_payment_reviews d "
        "         WHERE d.confirmacao_id = r.confirmacao_id AND d.decisao = 'liberta'), '-') "
        "  FROM platform.pagamentos_retidos() r ORDER BY r.retido_at, r.confirmacao_id"
    )
    linhas = cursor.fetchall()
    if not linhas:
        return ["nao ha pagamentos retidos."]
    return [f"{'ID':<36} {'IDADE':>8} {'PEDIDO':<10} {'METODO':<14} {'VALOR':>16} {'RAZAO':<20} {'LOJA':<36} JA APROVOU"] + [
        f"{i:<36} {formatar_idade(idade):>8} {numero:<10} {metodo:<14} "
        f"{f'{valor // 100},{valor % 100:02d} {moeda}':>16} {motivo:<20} {loja:<36} {aprovou}"
        for i, idade, numero, metodo, valor, moeda, motivo, loja, aprovou in linhas
    ]


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(prog="retidos", description=__doc__.split("\n")[0])
    analisador.add_subparsers(dest="comando", required=True).add_parser(
        "listar", help="os pagamentos retidos, os mais antigos primeiro")
    analisador.parse_args(argv)
    return ler("retidos", listar)


if __name__ == "__main__":
    sys.exit(main())
