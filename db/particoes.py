"""As particoes mensais de `platform.events_log` e `dat.llm_call_log` (KAM-071).

E o `db/eventos_particoes.py` que o `docs/eventos.md` §7 dava por fazer, com um
nome que cobre as duas tabelas: cria a particao de um mes e larga a de um mes
vencido. Quem decide **quais** e o *job* (`kamba_core.retencao.jobs`), como
`kamba_batch`; isto e so a mao que faz o DDL.

## Porque e que corre com a ligacao do dono

`CREATE TABLE ... PARTITION OF` e `DROP TABLE` de uma particao exigem ser dono
do pai, e o dono e o `kamba_migrator`. As duas alternativas foram pesadas e
recusadas:

* **uma funcao `SECURITY DEFINER`** que o `kamba_batch` chamasse: e DDL dinamico
  dentro de `$$`, que o *gate* 3b recusa por desenho
  (`tools/canon_lint/sql.py` — «uma funcao que cria tabelas ... nao pode criar
  nada»). Ensinar-lhe essa forma era afrouxar um *gate*;
* **dar ao `kamba_batch` a posse das tabelas**: com ela vinham `ALTER`, `DROP`
  do pai e `DISABLE TRIGGER` — e o `kamba_batch` e o papel que contorna a RLS.

## O que este modulo defende, mesmo com a ligacao mais forte

* **Duas tabelas, por lista fechada.** O nome da particao e derivado do mes, e
  nunca recebido.
* **Largar so o que passou o prazo, pelo relogio da base.** O prazo e o da
  politica do `kamba_core.retencao` — importado, e nao repetido: duas
  constantes com o mesmo significado em dois sitios divergem sem nenhum portao
  o ver (a licao do KAM-070).
* **Nao le linhas, e nao decide o hold.** O dono esta sujeito ao `FORCE` e veria
  zero; o hold verifica-o o *job* como `kamba_batch` antes de chamar aqui.
* **A particao nova nasce com RLS `ENABLE` + `FORCE` e a politica `tenant_iso`**
  do `db/rls.py` (o mesmo predicado, importado), e sem privilegio nenhum: quem
  le, le pelo pai. E o que o `verificar_particoes` do X-05 exige — a RLS do pai
  nao cobre quem le a particao directamente (medido no KAM-005).

## Sozinho, so cria (KAM-574)

    python db/particoes.py criar

Cria as dos dois meses seguintes nas duas tabelas, e mais nada: e o que corre em producao com a
`retencao-e-purga` parada. O mes corrente tambem, se ainda nao tiver linhas: e o da instalacao, com a base vazia. Com
linhas dele na `DEFAULT` fica como esta, e nao e uma falha: leva-as o `mover`. **Largar nao tem linha de comando**, para que ligar isto nunca apague nada.

## Um mes que ja tem linhas na `DEFAULT` (KAM-582)

    python db/particoes.py mover 2027-01

O PostgreSQL recusa criar esse mes (`23514`). Isto cria-o e leva para la as linhas dele, numa transaccao: ou fica tudo,
ou nada mudou. A tabela fica fechada a leituras e escritas enquanto dura. Quando se usa: `docs/runbooks/meses-da-base-por-criar.md`.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

_NUCLEO = str(Path(__file__).resolve().parents[1] / "libs" / "py-core" / "src")
if _NUCLEO not in sys.path:
    sys.path.insert(0, _NUCLEO)

from kamba_core.retencao import politica  # noqa: E402

import rls  # noqa: E402

#: tabela -> (esquema, pai, classe da politica).
ALVOS = {
    "platform.events_log": ("platform", "events_log", "events_log"),
    "dat.llm_call_log": ("dat", "llm_call_log", "llm_call_log"),
}


class ParticaoRecusada(ValueError):
    """A tabela nao e de particoes mensais, ou o mes nao se pode largar."""


class MesJaExiste(ParticaoRecusada):
    """O `mover` nao tem que fazer: um mes com particao nao tem linhas na `DEFAULT`."""


def _alvo(tabela: str) -> tuple[str, str, str]:
    try:
        return ALVOS[tabela]
    except KeyError:
        raise ParticaoRecusada(f"{tabela} nao tem particoes mensais") from None


def _limites(mes: date) -> tuple[datetime, datetime]:
    if mes.day != 1:
        raise ParticaoRecusada("o mes de uma particao e o primeiro dia do mes")
    desde = datetime(mes.year, mes.month, 1, tzinfo=timezone.utc)
    ano, m = (mes.year + 1, 1) if mes.month == 12 else (mes.year, mes.month + 1)
    return desde, datetime(ano, m, 1, tzinfo=timezone.utc)


def nome_da_particao(tabela: str, mes: date) -> str:
    _, pai, _ = _alvo(tabela)
    return f"{pai}_{mes:%Y_%m}"


#: Quanto o `mover` espera pela tabela antes de desistir sem mudar nada. ***Proposta***.
ESPERA_PELA_TRANCA = "10s"


def _nascer(cursor: Any, esquema: str, pai: str, nome: str, desde: datetime, ate: datetime) -> None:
    # Os limites sao literais: DDL nao aceita parametros, e os dois vem de um `date`, nunca de texto de quem chama.
    cursor.execute(
        f"CREATE TABLE {esquema}.{nome} PARTITION OF {esquema}.{pai} "
        f"FOR VALUES FROM ('{desde.isoformat()}') TO ('{ate.isoformat()}')"
    )


def _isolar(cursor: Any, esquema: str, nome: str) -> None:
    predicado = rls.predicado()
    cursor.execute(f"ALTER TABLE {esquema}.{nome} ENABLE ROW LEVEL SECURITY")
    cursor.execute(f"ALTER TABLE {esquema}.{nome} FORCE ROW LEVEL SECURITY")
    cursor.execute(
        f"CREATE POLICY {rls.POLITICA} ON {esquema}.{nome} "
        f"USING ({predicado}) WITH CHECK ({predicado})"
    )


class GestorDeParticoes:
    """A implementacao do `jobs.Particoes`, com a ligacao do dono."""

    def __init__(self, abrir_ligacao_do_dono: Callable[[], Any]) -> None:
        self.abrir = abrir_ligacao_do_dono

    def _transaccao(self, trabalho: Callable[[Any], None]) -> None:
        ligacao = self.abrir()
        try:
            cursor = ligacao.cursor()
            try:
                trabalho(cursor)
                ligacao.commit()
            except BaseException:
                ligacao.rollback()
                raise
        finally:
            ligacao.close()

    def criar(self, tabela: str, mes: date) -> None:
        """Cria a particao do mes, com a RLS dela. Idempotente."""
        esquema, pai, _ = _alvo(tabela)
        desde, ate = _limites(mes)
        nome = nome_da_particao(tabela, mes)

        def trabalho(cursor: Any) -> None:
            cursor.execute("SELECT to_regclass(%s) IS NOT NULL", (f"{esquema}.{nome}",))
            if cursor.fetchone()[0]:
                return
            _nascer(cursor, esquema, pai, nome, desde, ate)
            _isolar(cursor, esquema, nome)

        self._transaccao(trabalho)

    def mover(self, tabela: str, mes: date) -> int:
        """Cria a particao do mes e leva para la as linhas dele que cairam na `DEFAULT`. Devolve quantas.

        A `DEFAULT` sai da tabela, porque com ela posta o mes nao se cria, e volta no fim. Fora da tabela perde o
        gatilho que recusa apagar, e sem o `FORCE` o dono ve as linhas; as duas coisas voltam antes do `COMMIT`.
        """
        esquema, pai, _ = _alvo(tabela)
        desde, ate = _limites(mes)
        nome = nome_da_particao(tabela, mes)
        movidas = 0

        def trabalho(cursor: Any) -> None:
            nonlocal movidas
            # Sem isto, esperar pela tranca punha em fila todas as escritas da tabela.
            cursor.execute(f"SET LOCAL lock_timeout = '{ESPERA_PELA_TRANCA}'")
            cursor.execute(f"LOCK TABLE {esquema}.{pai} IN ACCESS EXCLUSIVE MODE")
            cursor.execute("SELECT to_regclass(%s) IS NOT NULL", (f"{esquema}.{nome}",))
            if cursor.fetchone()[0]:
                raise MesJaExiste(f"{nome} ja existe")
            cursor.execute(
                "SELECT p.partdefid::regclass::text, "
                "  (SELECT quote_ident(a.attname) FROM pg_attribute a "
                "    WHERE a.attrelid = p.partrelid AND a.attnum = p.partattrs[0]), "
                "  (SELECT string_agg(quote_ident(a.attname), ', ' ORDER BY a.attnum) FROM pg_attribute a "
                "    WHERE a.attrelid = p.partrelid AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated = '') "
                "  FROM pg_partitioned_table p WHERE p.partrelid = %s::regclass AND p.partdefid <> 0",
                (f"{esquema}.{pai}",),
            )
            linha = cursor.fetchone()
            if linha is None:
                raise ParticaoRecusada(f"{tabela} nao tem particao por omissao")
            omissao, chave, colunas = linha
            do_mes = f"{chave} >= '{desde.isoformat()}' AND {chave} < '{ate.isoformat()}'"
            cursor.execute(f"ALTER TABLE {esquema}.{pai} DETACH PARTITION {omissao}")
            cursor.execute(f"ALTER TABLE {omissao} NO FORCE ROW LEVEL SECURITY")
            cursor.execute(f"SELECT count(*), count(*) FILTER (WHERE {do_mes}) FROM {omissao}")
            total, esperadas = cursor.fetchone()
            _nascer(cursor, esquema, pai, nome, desde, ate)
            cursor.execute(
                f"INSERT INTO {esquema}.{nome} ({colunas}) OVERRIDING SYSTEM VALUE "
                f"SELECT {colunas} FROM {omissao} WHERE {do_mes}"
            )
            # Contam-se as que la estao, antes de se apagar o que quer que seja: uma linha a menos desfaz tudo.
            cursor.execute(f"SELECT count(*) FROM {esquema}.{nome}")
            movidas = cursor.fetchone()[0]
            if movidas != esperadas:
                raise ParticaoRecusada(f"{nome}: {movidas} linhas copiadas de {esperadas}")
            cursor.execute(f"TRUNCATE {omissao}" if total == esperadas else f"DELETE FROM {omissao} WHERE {do_mes}")
            cursor.execute(f"SELECT count(*) FROM {omissao}")
            if cursor.fetchone()[0] != total - esperadas:
                raise ParticaoRecusada(f"{nome}: a particao por omissao nao ficou com as outras linhas")
            _isolar(cursor, esquema, nome)
            cursor.execute(f"ALTER TABLE {omissao} FORCE ROW LEVEL SECURITY")
            cursor.execute(f"ALTER TABLE {esquema}.{pai} ATTACH PARTITION {omissao} DEFAULT")

        self._transaccao(trabalho)
        return movidas

    def largar(self, tabela: str, mes: date) -> None:
        """Larga a particao do mes, se ja passou o prazo da politica.

        Recusa um mes cujo fim nao esteja antes de `now() - prazo` pelo relogio
        da **base**: o *job* passa o mes, e um *job* com o relogio errado (ou um
        chamador enganado) largava o mes corrente. Idempotente: uma particao
        que ja nao existe nao e erro.
        """
        esquema, pai, classe = _alvo(tabela)
        _, ate = _limites(mes)
        prazo = politica.classe(classe).prazo
        nome = nome_da_particao(tabela, mes)

        def trabalho(cursor: Any) -> None:
            cursor.execute("SELECT now()")
            agora = cursor.fetchone()[0]
            if ate > prazo.antes_de(agora):
                raise ParticaoRecusada(f"{nome} ainda esta dentro do prazo de {classe}")
            cursor.execute(
                "SELECT EXISTS (SELECT 1 FROM pg_inherits i "
                "  JOIN pg_class c ON c.oid = i.inhrelid "
                "  JOIN pg_namespace n ON n.oid = c.relnamespace "
                " WHERE n.nspname = %s AND c.relname = %s "
                "   AND i.inhparent = %s::regclass)",
                (esquema, nome, f"{esquema}.{pai}"),
            )
            if cursor.fetchone()[0]:
                cursor.execute(f"DROP TABLE {esquema}.{nome}")

        self._transaccao(trabalho)


def meses_seguintes(hoje: date, quantos: int = 2) -> list[date]:
    """O primeiro dia de cada um dos `quantos` meses a seguir ao de `hoje`."""
    return [date(hoje.year + (hoje.month - 1 + n) // 12, (hoje.month - 1 + n) % 12 + 1, 1) for n in range(1, quantos + 1)]


def _codigo(erro: Exception) -> str:
    """O codigo do PostgreSQL (`23514`, `55P03`), ou o tipo do erro. Nunca a mensagem da base."""
    detalhe = erro.args[0] if erro.args else None
    return str(detalhe.get("C", type(erro).__name__)) if isinstance(detalhe, dict) else type(erro).__name__


#: O `check_violation`: a `DEFAULT` ja tem linhas do mes que se quer criar.
JA_TEM_LINHAS = "23514"


def criar_as_seguintes(gestor: GestorDeParticoes, hoje: date) -> list[str]:
    """Garante as particoes, uma a uma. Devolve as que falharam, pelo nome: uma falha nao impede as outras."""
    falhas = []
    corrente = hoje.replace(day=1)
    for tabela in ALVOS:
        for mes in (corrente, *meses_seguintes(hoje)):
            try:
                gestor.criar(tabela, mes)
            except Exception as erro:  # noqa: BLE001 — o nome da particao e o codigo, nunca a mensagem da base
                if mes == corrente and _codigo(erro) == JA_TEM_LINHAS:
                    continue
                falhas.append(f"{nome_da_particao(tabela, mes)} ({_codigo(erro)})")
    return falhas


def _mes(texto: str) -> date:
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", texto):
        raise argparse.ArgumentTypeError("o mes escreve-se aaaa-mm")
    return date(int(texto[:4]), int(texto[5:]), 1)


def mover_o_mes(gestor: GestorDeParticoes, mes: date) -> bool:
    """O mes, em cada tabela. Uma que ja o tenha fica como esta, e uma que falhe nao impede as outras."""
    correu = True
    for tabela in ALVOS:
        nome = nome_da_particao(tabela, mes)
        try:
            print(f"particoes: {nome} criada, com {gestor.mover(tabela, mes)} linhas que estavam na particao por omissao")
        except MesJaExiste as erro:
            print(f"particoes: {erro}")
        except ParticaoRecusada as erro:
            print(f"particoes: {erro}", file=sys.stderr)
            correu = False
        except Exception as erro:  # noqa: BLE001 — so o codigo, nunca a mensagem da base
            print(f"particoes: {nome} por mover ({_codigo(erro)}); nada mudou nela", file=sys.stderr)
            correu = False
    return correu


def main(argv: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(prog="particoes", description=__doc__.split("\n")[0])
    accoes = analisador.add_subparsers(dest="accao", required=True)
    accoes.add_parser("criar", help="cria as dos dois meses seguintes, e a do corrente se ainda nao tiver linhas")
    accoes.add_parser("mover", help="cria um mes que ja tem linhas na DEFAULT, e leva-as").add_argument("mes", type=_mes)
    pedido = analisador.parse_args(argv)
    # So aqui: a imagem do AGR leva este ficheiro para a purga diaria, e nao leva o `ligacao.py` (KAM-564).
    import ligacao

    if pedido.accao == "mover":
        return 0 if mover_o_mes(GestorDeParticoes(lambda: ligacao.ligar("migrator")), pedido.mes) else 1
    hoje = datetime.now(timezone.utc).date()
    falhas = criar_as_seguintes(GestorDeParticoes(lambda: ligacao.ligar("migrator")), hoje)
    if falhas:
        print("particoes: por criar: " + ", ".join(falhas), file=sys.stderr)
        return 1
    print("particoes: garantidas as de " + " e ".join(f"{m:%Y-%m}" for m in meses_seguintes(hoje)))
    return 0


__all__ = ["ALVOS", "GestorDeParticoes", "MesJaExiste", "ParticaoRecusada", "criar_as_seguintes", "meses_seguintes", "mover_o_mes", "nome_da_particao"]

if __name__ == "__main__":
    sys.exit(main())
