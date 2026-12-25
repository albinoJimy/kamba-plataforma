"""Parar e retomar as confirmacoes de pagamento de uma loja (KAM-495).

    python db/confirmacoes.py lojas <parte do nome>
    python db/confirmacoes.py ver [<loja>]
    python db/confirmacoes.py suspender <loja> [--pessoa <contacto>] --operador <nome> --motivo <texto>
    python db/confirmacoes.py levantar <id> --operador <nome> --motivo <texto> --prova presencial|documento|chamada

A regra e da base (revisao `0139`). **Parar pede uma pessoa e vale logo**; sem `--pessoa`, ou com o
dono, para a loja toda. **Levantar pede duas**, cada uma com o motivo e por onde viu que o numero voltou
a ser da loja: a primeira chamada regista a aprovacao e sai com 1, como a `db/retidos.py`.

**Recusa fora de `dev` e `staging`.** Em producao uma pessoa nao usa a credencial do lote
(`docs/tecnica/08` §3.3, regra 5), e ate ao KAM-484 nada prova quem escreve o nome. Sem isso, uma loja
parada por engano ficava parada.

Codigos de saida: 0 feito, 1 recusado por regra, 2 erro de uso ou de ambiente.
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid

import ligacao
from dlq import SAIDA_ERRO, SAIDA_OK, SAIDA_RECUSA, formatar_idade

AMBIENTES = ("dev", "staging")
PROVAS = ("presencial", "documento", "chamada")

#: O que se diz a quem opera, e com que codigo se sai.
DESFECHOS = {
    "loja_suspensa": (
        SAIDA_OK,
        "paradas: ninguem confirma pagamentos nesta loja ate se levantar. Os pagamentos abertos ficam por "
        "confirmar e nao expiram. Um registo de segunda pessoa a meio foi cancelado.",
    ),
    "pessoa_suspensa": (
        SAIDA_OK,
        "parada: esta pessoa deixa de confirmar. O dono continua, e pode registar outra segunda pessoa.",
    ),
    "ja_suspensa": (SAIDA_OK, "ja estava parada, e nada mudou. `ver` mostra quem a parou e porque."),
    "aprovacao_anulada": (
        SAIDA_OK,
        "ja estava parada, e continua. A aprovacao de levantar que havia deixou de contar: voltam a ser precisas duas.",
    ),
    "loja_desconhecida": (SAIDA_RECUSA, "nao ha nenhuma loja com este id. `lojas <parte do nome>` procura-a."),
    "pessoa_desconhecida": (SAIDA_RECUSA, "esta pessoa nao confirma pagamentos nesta loja. `ver <loja>` mostra quem confirma."),
    "levantada": (
        SAIDA_OK,
        "levantada: volta a poder confirmar-se. Diga ao dono que escreva «ola» a loja, para receber os "
        "pagamentos que esperam por ele.",
    ),
    "falta_outra_pessoa": (
        SAIDA_RECUSA,
        "aprovacao registada, e as confirmacoes **continuam** paradas: falta outra pessoa. Repita o comando com o nome dela.",
    ),
    "nao_suspensa": (SAIDA_RECUSA, "esta suspensao nao existe, ou ja foi levantada. `ver` mostra as que estao em vigor."),
}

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


def suspender(cursor, loja: str, pessoa: str | None, motivo: str, operador: str) -> tuple[int, str]:
    cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (loja,))
    cursor.execute("SELECT platform.confirmacoes_suspender(%s::uuid, %s, %s)", (pessoa, motivo, operador))
    return DESFECHOS[cursor.fetchone()[0]]


def levantar(cursor, suspensao: str, motivo: str, prova: str, operador: str) -> tuple[int, str]:
    cursor.execute(
        "SELECT tenant_id::text FROM platform.payment_confirmation_suspensions WHERE id = %s::uuid", (suspensao,)
    )
    linha = cursor.fetchone()
    if linha is None:
        return DESFECHOS["nao_suspensa"]
    cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (linha[0],))
    cursor.execute(
        "SELECT platform.confirmacoes_levantar(%s::uuid, %s, %s, %s)", (suspensao, motivo, prova, operador)
    )
    return DESFECHOS[cursor.fetchone()[0]]


def _analisador() -> argparse.ArgumentParser:
    analisador = argparse.ArgumentParser(prog="confirmacoes", description=__doc__.split("\n")[0])
    comandos = analisador.add_subparsers(dest="comando", required=True)
    comandos.add_parser("lojas", help="procura o id de uma loja").add_argument("nome")
    comandos.add_parser("ver", help="o que esta parado, o mais antigo primeiro").add_argument("loja", type=uuid.UUID, nargs="?")
    parar = comandos.add_parser("suspender", help="para as confirmacoes, ja")
    parar.add_argument("loja", type=uuid.UUID, help="o id que o `lojas` mostra")
    parar.add_argument("--pessoa", type=uuid.UUID, help="so esta pessoa, pelo id que o `ver <loja>` mostra")
    retomar = comandos.add_parser("levantar", help="aprova o fim; a segunda pessoa levanta")
    retomar.add_argument("id", type=uuid.UUID, help="o id que o `ver` mostra")
    retomar.add_argument("--prova", required=True, choices=PROVAS, help="por onde viu que o numero voltou a ser da loja")
    for comando in (parar, retomar):
        comando.add_argument("--operador", required=True, help="quem decide, pelo nome")
        comando.add_argument("--motivo", required=True, help="porque, em 5 a 300 letras, sem telefone nem IBAN")
    return analisador


def main(argv: list[str] | None = None) -> int:
    import pg8000.dbapi

    argumentos = _analisador().parse_args(argv)
    ambiente = os.environ.get("KAMBA_ENV", "")
    if ambiente not in AMBIENTES:
        print(
            f"confirmacoes: KAMBA_ENV={ambiente or '(nao definida)'}: so corre em {' e '.join(AMBIENTES)}. "
            "Em producao espera pelo KAM-484.",
            file=sys.stderr,
        )
        return SAIDA_RECUSA
    try:
        conexao = ligacao.ligar("batch")
    except ligacao.ConfiguracaoEmFalta as erro:
        print(f"confirmacoes: {erro}", file=sys.stderr)
        return SAIDA_ERRO
    try:
        cursor = conexao.cursor()
        if argumentos.comando == "lojas":
            print("\n".join(lojas(cursor, argumentos.nome)))
            return SAIDA_OK
        if argumentos.comando == "ver":
            print("\n".join(ver(cursor, argumentos.loja and str(argumentos.loja))))
            return SAIDA_OK
        if argumentos.comando == "suspender":
            codigo, texto = suspender(
                cursor, str(argumentos.loja), argumentos.pessoa and str(argumentos.pessoa),
                argumentos.motivo, argumentos.operador,
            )
        else:
            codigo, texto = levantar(
                cursor, str(argumentos.id), argumentos.motivo, argumentos.prova, argumentos.operador
            )
        # Tambem quando sai com 1: a primeira aprovacao tem de ficar.
        conexao.commit()
        print(texto if codigo == SAIDA_OK else f"confirmacoes: {texto}", file=sys.stdout if codigo == SAIDA_OK else sys.stderr)
        return codigo
    except pg8000.dbapi.DatabaseError as erro:
        conexao.rollback()
        detalhe = erro.args[0] if erro.args and isinstance(erro.args[0], dict) else {}
        if detalhe.get("C") == "23514":
            print(
                "confirmacoes: nada mudou. Falta o nome de quem decide, ou o motivo: 5 a 300 letras, sem telefone nem IBAN.",
                file=sys.stderr,
            )
        else:
            print(f"confirmacoes: a base recusou a operacao: {detalhe.get('M', erro)}", file=sys.stderr)
        return SAIDA_ERRO
    finally:
        conexao.close()


if __name__ == "__main__":
    sys.exit(main())
