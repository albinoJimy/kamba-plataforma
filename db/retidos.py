"""Operacao dos pagamentos retidos por um limite: listar, libertar e recusar (KAM-433).

    python db/retidos.py listar
    python db/retidos.py libertar <id> --operador <nome> --motivo <texto>
    python db/retidos.py recusar  <id> --operador <nome> --motivo <texto>

A regra e da base (`platform.retido_decidir`, revisao `0129`): **libertar pede duas pessoas**, com o
motivo de cada uma, e a primeira chamada regista a aprovacao e sai com 1, como o descarte da
`db/dlq.py`. Recusar pede uma. Nenhuma das duas escreve o estado da cobranca: segue pelo caminho da
confirmacao de sempre.

Corre como `kamba_batch`. Codigos de saida: 0 feito, 1 recusado por regra, 2 erro de uso ou de ambiente.
"""

from __future__ import annotations

import argparse
import sys
import uuid

import ligacao
from dlq import SAIDA_ERRO, SAIDA_OK, SAIDA_RECUSA, formatar_idade

DECISOES = {"libertar": "liberta", "recusar": "recusa"}

#: O que se diz a quem opera, e com que codigo se sai.
DESFECHOS = {
    "pago": (SAIDA_OK, "libertado: o pedido {numero} esta pago. O cliente e a loja sao avisados."),
    "falta_a_segunda_pessoa": (
        SAIDA_OK,
        "libertado: falta a segunda pessoa da loja confirmar o pedido {numero}. Diga ao dono que escreva a "
        "loja, para o pedido de confirmacao sair.",
    ),
    "recusado": (
        SAIDA_OK,
        "recusado: o pedido {numero} volta a esperar pagamento. O dono so e avisado quando escrever a loja; "
        "o cliente, se a conversa dele ainda estiver aberta.",
    ),
    "recusado_expirada": (
        SAIDA_OK,
        "recusado: o pedido {numero} ja tinha fechado por prazo, e fica fechado. O cliente nao e avisado; o dono "
        "e-o quando escrever a loja.",
    ),
    "falta_outra_pessoa": (
        SAIDA_RECUSA,
        "aprovacao registada, e o pagamento **nao** foi libertado: falta outra pessoa. Repita o comando com o "
        "nome dela.",
    ),
    "sem_confirmador": (
        SAIDA_RECUSA,
        "quem confirmou ja nao pode confirmar pagamentos nesta loja, e nada mudou. So se pode recusar.",
    ),
    "fora_do_prazo": (
        SAIDA_RECUSA,
        "o pedido {numero} ja fechou por prazo, e este valor pede duas pessoas da loja. Nada mudou, e so se "
        "pode recusar. Se o dinheiro entrou, a loja devolve-o ou combina um pedido novo.",
    ),
    # KAM-495.
    "suspenso": (
        SAIDA_RECUSA,
        "as confirmacoes desta loja, ou de quem confirmou, estao paradas, e nada mudou. So se pode recusar. "
        "`python db/confirmacoes.py ver` mostra porque.",
    ),
    "nao_retido": (SAIDA_RECUSA, "este id nao esta retido, ou ja foi decidido. `python db/retidos.py listar` mostra os que estao."),
}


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


def decidir(cursor, confirmacao_id: str, decisao: str, motivo: str, operador: str) -> tuple[int, str]:
    cursor.execute(
        "SELECT tenant_id::text, coalesce(numero_publico, '-') FROM platform.pagamentos_retidos() WHERE confirmacao_id = %s",
        (confirmacao_id,),
    )
    linha = cursor.fetchone()
    if linha is None:
        return DESFECHOS["nao_retido"]
    loja, numero = linha
    cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (loja,))
    cursor.execute("SELECT platform.retido_decidir(%s, %s, %s, %s)", (confirmacao_id, decisao, motivo, operador))
    codigo, texto = DESFECHOS[cursor.fetchone()[0]]
    return codigo, texto.format(numero=numero)


def _analisador() -> argparse.ArgumentParser:
    analisador = argparse.ArgumentParser(prog="retidos", description=__doc__.split("\n")[0])
    comandos = analisador.add_subparsers(dest="comando", required=True)
    comandos.add_parser("listar", help="os pagamentos retidos, os mais antigos primeiro")
    for nome, ajuda in (("libertar", "aprova a libertacao; a segunda pessoa liberta"), ("recusar", "recusa a confirmacao")):
        comando = comandos.add_parser(nome, help=ajuda)
        comando.add_argument("id", type=uuid.UUID, help="o ID que o `listar` mostra")
        comando.add_argument("--operador", required=True, help="quem decide, pelo nome")
        comando.add_argument("--motivo", required=True, help="porque, em 5 a 300 letras, sem telefone nem IBAN")
    return analisador


def main(argv: list[str] | None = None) -> int:
    import pg8000.dbapi

    argumentos = _analisador().parse_args(argv)
    try:
        conexao = ligacao.ligar("batch")
    except ligacao.ConfiguracaoEmFalta as erro:
        print(f"retidos: {erro}", file=sys.stderr)
        return SAIDA_ERRO
    try:
        cursor = conexao.cursor()
        if argumentos.comando == "listar":
            print("\n".join(listar(cursor)))
            return SAIDA_OK
        codigo, texto = decidir(
            cursor, str(argumentos.id), DECISOES[argumentos.comando], argumentos.motivo, argumentos.operador
        )
        # Tambem quando sai com 1: a primeira aprovacao tem de ficar.
        conexao.commit()
        print(texto if codigo == SAIDA_OK else f"retidos: {texto}", file=sys.stdout if codigo == SAIDA_OK else sys.stderr)
        return codigo
    except pg8000.dbapi.DatabaseError as erro:
        conexao.rollback()
        detalhe = erro.args[0] if erro.args and isinstance(erro.args[0], dict) else {}
        if detalhe.get("n") == "retained_payment_reviews_motivo_ck":
            print("retidos: o motivo leva 5 a 300 letras, e nem telefone nem IBAN.", file=sys.stderr)
        elif detalhe.get("n") == "retained_payment_reviews_operador_ck":
            print("retidos: falta o nome de quem decide.", file=sys.stderr)
        else:
            print(f"retidos: a base recusou a operacao: {detalhe.get('M', erro)}", file=sys.stderr)
        return SAIDA_ERRO
    finally:
        conexao.close()


if __name__ == "__main__":
    sys.exit(main())
