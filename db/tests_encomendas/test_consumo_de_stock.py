"""O consumo das reservas desce o stock (KAM-279, 6B do KAM-277; revisao `0094`).

A funcao `platform.stock_consumir_reservas` e a unica que desce a
`stock_quantidade`, e o `kamba_app` so tem `EXECUTE` nela. O que se mede aqui, contra
o PostgreSQL do *gate* 8, pelo `SQL_CONSUMIR` do modulo (lido do TypeScript):

    a descida       uma vez por encomenda paga, e a repeticao desce zero
    o disponivel    nao mexe: so o numero do dono desce
    a concorrencia  duas encomendas pela ultima unidade: uma reserva, uma paga
    o tenant        so o do contexto; sem ele 42501, e com o de outro zero linhas
    os privilegios  o `kamba_app` recusado num `UPDATE` directo da coluna, e os
                    outros papeis sem `EXECUTE`
    a divergencia   reservados abaixo da reserva: levanta e nada muda
"""

from __future__ import annotations

import concurrent.futures
import uuid

from tests_encomendas.consultas import SQL_CONSUMIR
from tests_encomendas.test_expiracao import ComUmaReserva
from tests_encomendas.test_reservas import STOCK

#: O SQLSTATE de um privilegio em falta, e o que a funcao da sem contexto.
SEM_PRIVILEGIO = "42501"

FUNCAO = "platform.stock_consumir_reservas(uuid)"


class TestADescida(ComUmaReserva):
    def test_desce_a_quantidade_e_os_reservados_uma_vez(self) -> None:
        self.criar_reserva(qty=3)
        self.assertEqual(self.stock_de(self.tenant, self.sku), (STOCK, 3))
        disponivel_antes = STOCK - 3

        linhas = self.no_app(SQL_CONSUMIR, self.tenant, self.encomenda)
        self.assertEqual(len(linhas), 1)
        self.assertEqual(self.stock_de(self.tenant, self.sku), (STOCK - 3, 0))
        quantidade, reservada = self.stock_de(self.tenant, self.sku)
        self.assertEqual(quantidade - reservada, disponivel_antes, "o disponivel nao mexe")

        for _ in range(3):
            self.assertEqual(self.no_app(SQL_CONSUMIR, self.tenant, self.encomenda), [])
        self.assertEqual(
            self.stock_de(self.tenant, self.sku), (STOCK - 3, 0), "a repeticao desce zero"
        )

    def test_duas_linhas_de_skus_diferentes_descem_cada_uma(self) -> None:
        outro = self.criar_oferta(self.tenant, "feijao-1kg")
        self.criar_reserva(qty=2)
        self.criar_reserva(qty=4, linha=1, sku=outro)
        self.assertEqual(len(self.no_app(SQL_CONSUMIR, self.tenant, self.encomenda)), 2)
        self.assertEqual(self.stock_de(self.tenant, self.sku), (STOCK - 2, 0))
        self.assertEqual(self.stock_de(self.tenant, outro), (STOCK - 4, 0))

    def test_so_as_reservas_desta_encomenda(self) -> None:
        outra = self.criar_encomenda(self.tenant)
        self.criar_reserva(qty=2)
        self.criar_reserva(qty=5, encomenda=outra)
        self.no_app(SQL_CONSUMIR, self.tenant, self.encomenda)
        self.assertEqual(self.stock_de(self.tenant, self.sku), (STOCK - 2, 5))

    def test_um_indicativo_sem_quantidade_so_desce_os_reservados(self) -> None:
        sku = self.criar_oferta(self.tenant, "milho-1kg", quantidade=None, modo="indicativo")
        self.criar_reserva(qty=2, sku=sku)
        self.no_app(SQL_CONSUMIR, self.tenant, self.encomenda)
        self.assertEqual(self.stock_de(self.tenant, sku), (None, 0))

    def test_reservados_abaixo_da_reserva_levanta_e_nada_muda(self) -> None:
        reserva = self.criar_reserva(qty=3)
        self.semente.execute(
            "UPDATE platform.offer_terms SET stock_reservada = 1 WHERE tenant_id = %s AND sku = %s",
            (self.tenant, self.sku),
        )
        conexao, cursor = self.ligar_app(self.tenant)
        with self.assertRaises(Exception) as erro:
            cursor.execute(SQL_CONSUMIR.sql, SQL_CONSUMIR.args(self.tenant, self.encomenda))
        conexao.rollback()
        self.assertIn("23514", str(erro.exception))
        self.assertEqual(self.estado_da_reserva(reserva)[0], "ativa")
        self.assertEqual(self.stock_de(self.tenant, self.sku), (STOCK, 1))


class TestAConcorrencia(ComUmaReserva):
    def test_duas_encomendas_pela_ultima_unidade(self) -> None:
        """A ultima unidade: o predicado da reserva deixa passar uma, e paga-se uma vez."""
        sku = self.criar_oferta(self.tenant, "ultima-1", quantidade=1)
        encomendas = [self.criar_encomenda(self.tenant) for _ in range(2)]
        reservar = (
            "UPDATE platform.offer_terms SET stock_reservada = stock_reservada + 1 "
            " WHERE tenant_id = %s AND sku = %s AND stock_quantidade - stock_reservada >= 1 "
            "RETURNING sku"
        )

        def tentar(encomenda: str) -> bool:
            # A ligacao fecha-a o `tearDown` da base, que guarda as que abriu.
            conexao, cursor = self.ligar_app(self.tenant)
            cursor.execute(reservar, (self.tenant, sku))
            if not cursor.fetchall():
                conexao.rollback()
                return False
            cursor.execute(
                "INSERT INTO platform.stock_reservations "
                "(tenant_id, order_id, line_no, sku, qty, expira_at) "
                "VALUES (%s, %s, 0, %s, 1, now() + interval '48 hours')",
                (self.tenant, encomenda, sku),
            )
            conexao.commit()
            return True

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as piscina:
            ganhou = list(piscina.map(tentar, encomendas))
        self.assertEqual(sorted(ganhou), [False, True])
        vencedora = encomendas[ganhou.index(True)]
        self.assertEqual(self.stock_de(self.tenant, sku), (1, 1))
        self.no_app(SQL_CONSUMIR, self.tenant, vencedora)
        self.no_app(SQL_CONSUMIR, self.tenant, vencedora)
        self.assertEqual(self.stock_de(self.tenant, sku), (0, 0), "desce exactamente uma vez")


class TestOTenant(ComUmaReserva):
    def test_sem_contexto_recusa(self) -> None:
        self.criar_reserva(qty=2)
        conexao = self.ligar("app")
        cursor = conexao.cursor()
        with self.assertRaises(Exception) as erro:
            cursor.execute(f"SELECT * FROM platform.stock_consumir_reservas(%s)", (self.encomenda,))
        conexao.rollback()
        self.assertIn(SEM_PRIVILEGIO, str(erro.exception))
        self.assertEqual(self.stock_de(self.tenant, self.sku), (STOCK, 2))

    def test_com_o_contexto_de_outro_tenant_nao_encontra_nada(self) -> None:
        """O `DEFINER` nao atravessa o `FORCE`: o dono so ve o tenant do contexto."""
        self.criar_reserva(qty=2)
        outro = self.criar_tenant()
        conexao, cursor = self.ligar_app(outro)
        cursor.execute("SELECT * FROM platform.stock_consumir_reservas(%s)", (self.encomenda,))
        self.assertEqual(list(cursor.fetchall()), [])
        conexao.commit()
        self.assertEqual(self.stock_de(self.tenant, self.sku), (STOCK, 2))
        self.assertEqual(self.estado_da_reserva(self.criar_reserva(qty=1, linha=1))[0], "ativa")

    def test_uma_encomenda_inexistente_e_zero_linhas(self) -> None:
        self.assertEqual(self.no_app(SQL_CONSUMIR, self.tenant, str(uuid.uuid4())), [])


class TestOsPrivilegios(ComUmaReserva):
    def test_a_aplicacao_nao_escreve_a_quantidade_directamente(self) -> None:
        conexao, cursor = self.ligar_app(self.tenant)
        with self.assertRaises(Exception) as erro:
            cursor.execute(
                "UPDATE platform.offer_terms SET stock_quantidade = 0 WHERE tenant_id = %s AND sku = %s",
                (self.tenant, self.sku),
            )
        conexao.rollback()
        self.assertIn(SEM_PRIVILEGIO, str(erro.exception))

    def test_execute_so_do_kamba_app(self) -> None:
        self.semente.execute(
            "SELECT r.rolname FROM pg_roles r "
            " WHERE has_function_privilege(r.oid, %s, 'EXECUTE') "
            "   AND r.rolname LIKE 'kamba%%' AND NOT r.rolsuper "
            "   AND r.oid <> (SELECT proowner FROM pg_proc "
            "                  WHERE oid = %s::regprocedure)",
            (FUNCAO, FUNCAO),
        )
        self.assertEqual(sorted(str(x[0]) for x in self.semente.fetchall()), ["kamba_app"])

    def test_a_funcao_e_definer_e_sem_public(self) -> None:
        self.semente.execute(
            "SELECT prosecdef, proconfig FROM pg_proc WHERE oid = %s::regprocedure", (FUNCAO,)
        )
        definer, config = self.semente.fetchone()
        self.assertTrue(definer)
        self.assertIn("search_path=pg_catalog, platform", list(config))
