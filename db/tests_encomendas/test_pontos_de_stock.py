"""O stock por ponto da loja contra a base (KAM-391, revisao `0148`).

O que so uma base prova:

    sem pontos       a reserva, a libertacao e o consumo sao os de sempre
    a soma           o total da oferta e o dos pontos, e o que as separe nao se grava
    o ponto certo    reservar, libertar e consumir mexem no ponto da reserva, e so nele
    a ultima unidade duas encomendas pelo mesmo ponto: uma reserva
    a reparticao     as reservas por pagar ganham ponto, e as de levantamento o do ponto delas
    os papeis        a aplicacao nao escreve a quantidade, nem ve a loja do lado
"""

from __future__ import annotations

import concurrent.futures
import threading
import time
import uuid

import ligacao
from tests.base import (
    PRIVILEGIO_INSUFICIENTE,
    VIOLACAO_DE_CHECK,
    VIOLACAO_DE_FK,
    VIOLACAO_DE_UNICIDADE,
    alembic_ok,
    sqlstate,
)
from tests_encomendas.consultas import (
    SQL_CONSUMIR,
    SQL_DEVOLVER_STOCK,
    SQL_LIBERTAR,
    SQL_LIVRES_POR_PONTO,
    SQL_RESERVAR,
    SQL_TRANCAR_PARA_LIBERTAR,
)
from tests_encomendas.test_expiracao import ComUmaReserva
from tests_encomendas.test_reservas import STOCK

TRANCA_OCUPADA = "55P03"
REPARTIR = "SELECT stock_quantidade, stock_reservada FROM platform.stock_repartir(%s, %s::uuid[], %s::bigint[])"
DECLARAR = "SELECT stock_quantidade FROM platform.stock_declarar(%s, %s)"
INSERIR_PONTO = (
    "INSERT INTO platform.stock_points (tenant_id, nome, levantamento_ponto_id, activo, actor_type, actor_id) "
    "VALUES (%s, %s, %s, %s, 'owner', 'dono-1') RETURNING id::text"
)
INSERIR_RESERVA = (
    "INSERT INTO platform.stock_reservations (tenant_id, order_id, line_no, sku, qty, expira_at, ponto_id, parte) "
    "VALUES (%s, %s, %s, %s, %s, now() + interval '48 hours', %s, %s) RETURNING id::text"
)


class ComPontos(ComUmaReserva):
    """Uma loja com um armazem e uma loja onde se levanta, e um artigo com `STOCK` unidades."""

    def setUp(self) -> None:
        super().setUp()
        self.levantar = self.ponto_de_levantamento("Loja da Maianga")
        self.armazem = self.ponto("Armazem")
        self.loja = self.ponto("Loja", self.levantar)

    def _limpar(self) -> None:
        for tenant in self._tenants:
            for tabela in ("stock_reservations", "stock_levels", "stock_points", "orders_mirror", "pickup_points"):
                self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (tenant,))
        super()._limpar()

    def ponto_de_levantamento(self, nome: str, tenant: str | None = None) -> str:
        self.semente.execute(
            "INSERT INTO platform.pickup_points "
            "(tenant_id, nome, endereco, horario, preparacao_min, actor_type, actor_id) "
            "VALUES (%s, %s, 'Rua de ensaio', '{08:00-18:00,\"\",\"\",\"\",\"\",\"\",\"\"}', 0, 'owner', 'dono-1') "
            "RETURNING id::text",
            (tenant or self.tenant, nome),
        )
        return self.semente.fetchone()[0]

    def ponto(self, nome: str, levantamento: str | None = None, tenant: str | None = None, activo: bool = True) -> str:
        self.semente.execute(INSERIR_PONTO, (tenant or self.tenant, nome, levantamento, activo))
        return self.semente.fetchone()[0]

    def correr(self, sql: str, argumentos: tuple, tenant: str | None = None) -> list:
        """Como a aplicacao, e confirma. Uma recusa desfaz e levanta."""
        conexao, cursor = self.ligar_app(tenant or self.tenant)
        try:
            # Uma espera por outra ligacao do ensaio nao acabava, e a suite ficava parada.
            cursor.execute("SET LOCAL statement_timeout = '10s'")
            cursor.execute(sql, argumentos)
            linhas = [tuple(x) for x in cursor.fetchall()] if cursor.description else []
            conexao.commit()
            return linhas
        except Exception:
            conexao.rollback()
            raise

    def recusa(self, codigo: str, restricao: str | None, sql: str, argumentos: tuple) -> None:
        with self.assertRaises(Exception) as erro:
            self.correr(sql, argumentos)
        self.assertEqual(sqlstate(erro.exception), codigo, erro.exception)
        if restricao is not None:
            self.assertEqual(erro.exception.args[0].get("n"), restricao)

    def repartir(self, *pares: tuple[str, int], sku: str | None = None) -> list:
        return self.correr(REPARTIR, (sku or self.sku, [p for p, _ in pares], [q for _, q in pares]))

    def recusa_repartir(self, restricao: str, *pares: tuple[str, int]) -> None:
        self.recusa(VIOLACAO_DE_CHECK, restricao, REPARTIR, (self.sku, [p for p, _ in pares], [q for _, q in pares]))

    def niveis(self) -> dict[str, tuple[int, int]]:
        self.semente.execute(
            "SELECT ponto_id::text, quantidade, reservada FROM platform.stock_levels WHERE tenant_id = %s AND sku = %s",
            (self.tenant, self.sku),
        )
        return {p: (int(q), int(r)) for p, q, r in self.semente.fetchall()}

    def encomenda_a_levantar(self, ponto: str) -> str:
        return self.criar_encomenda(
            self.tenant, entrega_modo="levantamento", levantamento_ponto_id=ponto, levantamento_ponto_nome="Loja da Maianga"
        )

    def reservar_no_ponto(self, ponto: str | None, qty: int, encomenda: str | None = None, parte: int = 0) -> str:
        """O que o `reserveStock` faz: o total pelo `SQL_RESERVAR`, e a reserva com o ponto."""
        conexao, cursor = self.ligar_app(self.tenant)
        try:
            cursor.execute(SQL_RESERVAR.sql, SQL_RESERVAR.args(self.tenant, self.sku, qty))
            self.assertEqual(len(cursor.fetchall()), 1, "o total chega")
            cursor.execute(
                INSERIR_RESERVA, (self.tenant, encomenda or self.encomenda, 0, self.sku, qty, ponto, parte)
            )
            reserva = cursor.fetchone()[0]
            conexao.commit()
            return reserva
        except Exception:
            conexao.rollback()
            raise

    def libertar(self, encomenda: str) -> None:
        for linha in self.no_app(SQL_LIBERTAR, self.tenant, encomenda, "cancelada"):
            self.no_app(SQL_DEVOLVER_STOCK, self.tenant, linha[2], linha[3])


class TestSemReparticao(ComPontos):
    def test_uma_loja_com_pontos_e_um_artigo_por_repartir_e_como_hoje(self) -> None:
        self.assertEqual(self.no_app(SQL_LIVRES_POR_PONTO, self.tenant, self.sku, self.encomenda), [])
        self.reservar_no_ponto(None, 3)
        self.no_app(SQL_CONSUMIR, self.tenant, self.encomenda)
        self.assertEqual(self.stock_de(self.tenant, self.sku), (STOCK - 3, 0))
        self.assertEqual(self.correr(DECLARAR, (self.sku, 20)), [(20,)])
        self.assertEqual(self.niveis(), {})

    def test_com_um_so_ponto_nao_se_reparte(self) -> None:
        self.semente.execute("UPDATE platform.stock_points SET activo = false WHERE id = %s", (self.loja,))
        self.recusa_repartir("stock_levels_ponto_activo", (self.armazem, 5))


class TestAReparticao(ComPontos):
    def test_o_total_e_a_soma(self) -> None:
        self.assertEqual(self.repartir((self.armazem, 7), (self.loja, 5)), [(12, 0)])
        self.assertEqual(self.niveis(), {self.armazem: (7, 0), self.loja: (5, 0)})
        self.assertEqual(self.repartir((self.armazem, 1)), [(1, 0)], "o que nao vem fica a zero")
        self.assertEqual(self.niveis(), {self.armazem: (1, 0), self.loja: (0, 0)})

    def test_sem_pontos_volta_a_um_so_total(self) -> None:
        self.repartir((self.armazem, 7), (self.loja, 5))
        reserva = self.reservar_no_ponto(self.loja, 2)
        self.assertEqual(self.repartir(), [(12, 2)])
        self.assertEqual(self.niveis(), {})
        self.semente.execute("SELECT ponto_id FROM platform.stock_reservations WHERE id = %s", (reserva,))
        self.assertIsNone(self.semente.fetchone()[0])
        self.libertar(self.encomenda)
        self.assertEqual(self.stock_de(self.tenant, self.sku), (12, 0))

    def test_as_reservas_de_antes_ganham_ponto(self) -> None:
        a_levantar = self.encomenda_a_levantar(self.levantar)
        self.criar_reserva(qty=4)
        self.criar_reserva(qty=2, encomenda=a_levantar)
        self.recusa_repartir("stock_levels_reservas_por_caber", (self.armazem, 9), (self.loja, 1))
        self.assertEqual(self.niveis(), {}, "a recusa nao deixa nada")
        self.repartir((self.armazem, 5), (self.loja, 3))
        self.assertEqual(self.niveis(), {self.armazem: (5, 4), self.loja: (3, 2)})
        self.assertEqual(self.stock_de(self.tenant, self.sku), (8, 6))

    def test_as_de_antes_cabem_quando_ha_um_arranjo_simples(self) -> None:
        """Tres, duas e duas em quatro e tres: a maior vai para onde sobra menos."""
        for quantas in (3, 2, 2):
            self.criar_reserva(qty=quantas, encomenda=self.criar_encomenda(self.tenant))
        self.repartir((self.armazem, 4), (self.loja, 3))
        self.assertEqual(self.niveis(), {self.armazem: (4, 4), self.loja: (3, 3)})

    def test_um_reservado_que_nao_e_o_das_encomendas_recusa_se_e_diz_se(self) -> None:
        self.semente.execute(
            "UPDATE platform.offer_terms SET stock_reservada = 1 WHERE tenant_id = %s AND sku = %s", (self.tenant, self.sku))
        self.recusa_repartir("stock_levels_reservas_divergem", (self.armazem, 9), (self.loja, 1))

    def test_libertar_tranca_as_ofertas_pela_ordem_da_criacao(self) -> None:
        """Repartir muda as reservas de sitio na tabela, e a libertacao trancava-as por essa ordem."""
        outro = self.criar_oferta(self.tenant, sku="acucar-1kg", quantidade=5)
        antes, depois = sorted((self.sku, outro))
        for linha, sku in enumerate((depois, antes)):
            self.semente.execute(INSERIR_RESERVA, (self.tenant, self.encomenda, linha, sku, 1, None, 0))
        self.ensaio.execute(
            "SELECT 1 FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s FOR UPDATE", (self.tenant, antes))
        conexao, cursor = self.ligar_app(self.tenant)
        cursor.execute("SELECT pg_backend_pid()")
        quem = cursor.fetchone()[0]
        trancar = threading.Thread(target=cursor.execute, args=(
            SQL_TRANCAR_PARA_LIBERTAR.sql, SQL_TRANCAR_PARA_LIBERTAR.args(self.tenant, self.encomenda)))
        trancar.start()
        try:
            limite = time.monotonic() + 10
            while time.monotonic() < limite:
                self.semente.execute("SELECT cardinality(pg_blocking_pids(%s))", (quem,))
                if self.semente.fetchone()[0]:
                    break
                time.sleep(0.02)
            self.ensaio.execute(
                "SELECT 1 FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s FOR UPDATE SKIP LOCKED", (self.tenant, depois))
            self.assertEqual(len(self.ensaio.fetchall()), 1, "trancou a segunda antes da primeira")
        finally:
            self._ensaio.rollback()
            trancar.join(10)
            conexao.rollback()

    def test_nao_desce_abaixo_do_reservado_num_ponto(self) -> None:
        self.repartir((self.armazem, 7), (self.loja, 5))
        self.reservar_no_ponto(self.loja, 3)
        self.recusa_repartir("stock_levels_nao_sobrevende_ck", (self.armazem, 100), (self.loja, 2))
        self.recusa_repartir("stock_levels_nao_sobrevende_ck", (self.armazem, 100))
        self.assertEqual(self.niveis(), {self.armazem: (7, 0), self.loja: (5, 3)})

    def test_recusa_um_ponto_desligado_alheio_ou_repetido(self) -> None:
        outra = self.criar_tenant()
        for caso, ponto in {
            "alheio": self.ponto("Armazem", tenant=outra),
            "desligado": self.ponto("Antigo", activo=False),
            "inventado": str(uuid.uuid4()),
        }.items():
            with self.subTest(caso=caso):
                self.recusa_repartir("stock_levels_ponto_activo", (self.armazem, 1), (ponto, 1))
        self.recusa_repartir("stock_levels_ponto_activo", (self.armazem, 1), (self.armazem, 1))
        self.recusa("22004", None, REPARTIR, (self.sku, [self.armazem], [1, 2]))
        self.assertEqual(self.repartir((self.armazem, 1), sku="nao-existe"), [])

    def test_uma_reserva_a_mudar_nao_prende_a_reparticao(self) -> None:
        """Quem liberta tranca a reserva e depois a oferta: a reparticao recusa em vez de esperar."""
        reserva = self.criar_reserva(qty=2)
        self.ensaio.execute("SELECT 1 FROM platform.stock_reservations WHERE id = %s FOR UPDATE", (reserva,))
        try:
            self.recusa(TRANCA_OCUPADA, None, REPARTIR, (self.sku, [self.armazem], [9]))
        finally:
            self._ensaio.rollback()
        self.repartir((self.armazem, 9))

    def test_declarar_um_total_num_artigo_repartido(self) -> None:
        self.repartir((self.armazem, 7), (self.loja, 5))
        self.recusa(VIOLACAO_DE_CHECK, "stock_levels_repartido", DECLARAR, (self.sku, 13))
        self.assertEqual(self.correr(DECLARAR, (self.sku, 12)), [(12,)], "o mesmo total passa")
        self.assertEqual(self.niveis(), {self.armazem: (7, 0), self.loja: (5, 0)})
        self.repartir((self.armazem, 7))
        self.semente.execute("UPDATE platform.stock_points SET activo = false WHERE id = %s", (self.loja,))
        self.assertEqual(self.correr(DECLARAR, (self.sku, 13)), [(13,)], "com um so ponto volta a um total")
        self.assertEqual(self.niveis(), {})


class TestAReservaNoPonto(ComPontos):
    def setUp(self) -> None:
        super().setUp()
        self.repartir((self.armazem, 7), (self.loja, 5))

    def test_reservar_libertar_e_consumir_mexem_so_no_ponto(self) -> None:
        self.reservar_no_ponto(self.loja, 2)
        self.assertEqual(self.niveis(), {self.armazem: (7, 0), self.loja: (5, 2)})
        conexao, cursor = self.ligar_app(self.tenant)
        cursor.execute(SQL_LIBERTAR.sql, SQL_LIBERTAR.args(self.tenant, self.encomenda, "cancelada"))
        cursor.fetchall()
        cursor.execute(SQL_DEVOLVER_STOCK.sql, SQL_DEVOLVER_STOCK.args(self.tenant, self.sku, 2))
        conexao.commit()
        self.assertEqual(self.niveis(), {self.armazem: (7, 0), self.loja: (5, 0)})
        self.reservar_no_ponto(self.armazem, 3)
        self.no_app(SQL_CONSUMIR, self.tenant, self.encomenda)
        self.assertEqual(self.niveis(), {self.armazem: (4, 0), self.loja: (5, 0)})
        self.assertEqual(self.stock_de(self.tenant, self.sku), (9, 0))
        self.assertEqual(self.no_app(SQL_CONSUMIR, self.tenant, self.encomenda), [], "a repeticao nao desce")
        self.assertEqual(self.niveis(), {self.armazem: (4, 0), self.loja: (5, 0)})

    def test_uma_linha_sai_de_dois_pontos_e_nao_se_repete(self) -> None:
        self.reservar_no_ponto(self.armazem, 7)
        self.reservar_no_ponto(self.loja, 2, parte=1)
        self.assertEqual(self.niveis(), {self.armazem: (7, 7), self.loja: (5, 2)})
        with self.assertRaises(Exception) as erro:
            self.reservar_no_ponto(self.loja, 1)
        self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_UNICIDADE)
        self.no_app(SQL_CONSUMIR, self.tenant, self.encomenda)
        self.assertEqual(self.niveis(), {self.armazem: (0, 0), self.loja: (3, 0)})
        self.assertEqual(self.stock_de(self.tenant, self.sku), (3, 0))

    def test_o_total_nao_chega_o_ponto_tem_de_ter(self) -> None:
        with self.assertRaises(Exception) as erro:
            self.reservar_no_ponto(self.loja, 6)
        self.assertEqual(erro.exception.args[0]["n"], "stock_levels_nao_sobrevende_ck")
        self.assertEqual(self.stock_de(self.tenant, self.sku), (12, 0))

    def test_uma_reserva_sem_ponto_num_artigo_repartido_nao_se_grava(self) -> None:
        """A imagem do COM de antes desta: reserva sem dizer o ponto."""
        with self.assertRaises(Exception) as erro:
            self.reservar_no_ponto(None, 1)
        self.assertEqual(erro.exception.args[0]["n"], "stock_levels_soma")
        with self.assertRaises(Exception) as erro:
            self.semente.execute(
                "UPDATE platform.offer_terms SET stock_quantidade = 50 WHERE tenant_id = %s AND sku = %s",
                (self.tenant, self.sku),
            )
        self.assertEqual(erro.exception.args[0]["n"], "stock_levels_soma")

    def test_o_ponto_que_serve_uma_encomenda(self) -> None:
        def livres(encomenda: str) -> list:
            return [tuple(x) for x in self.no_app(SQL_LIVRES_POR_PONTO, self.tenant, self.sku, encomenda)]

        self.assertEqual(
            [(str(p), int(q), s) for p, q, s in livres(self.encomenda)],
            [(self.armazem, 7, True), (self.loja, 5, True)],
            "uma entrega sai de qualquer um, e o que tem mais vem primeiro",
        )
        self.assertEqual([s for _, _, s in livres(self.encomenda_a_levantar(self.levantar))], [False, True])
        sem_stock_proprio = self.ponto_de_levantamento("Quiosque")
        self.assertEqual([s for _, _, s in livres(self.encomenda_a_levantar(sem_stock_proprio))], [False, False])

    def test_a_ultima_unidade_de_um_ponto(self) -> None:
        self.repartir((self.armazem, 7), (self.loja, 1))
        encomendas = [self.criar_encomenda(self.tenant) for _ in range(2)]

        def tentar(encomenda: str) -> str | None:
            try:
                self.reservar_no_ponto(self.loja, 1, encomenda=encomenda)
                return None
            except Exception as erro:  # noqa: BLE001 — a restricao confere-se abaixo
                return erro.args[0].get("n", sqlstate(erro))

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as piscina:
            resultado = list(piscina.map(tentar, encomendas))
        self.assertCountEqual(resultado, [None, "stock_levels_nao_sobrevende_ck"])
        self.assertEqual(self.niveis(), {self.armazem: (7, 0), self.loja: (1, 1)})
        self.assertEqual(self.stock_de(self.tenant, self.sku), (8, 1))

    def test_o_varrimento_liberta_no_ponto(self) -> None:
        """O `kamba_batch` liberta sem contexto de tenant, e o gatilho corre com o papel dele."""
        reserva = self.reservar_no_ponto(self.loja, 2)
        conexao = ligacao.ligar("batch")
        try:
            cursor = conexao.cursor()
            cursor.execute(
                "UPDATE platform.stock_reservations SET estado = 'libertada', motivo = 'expirada', "
                "libertada_at = now(), version = version + 1 WHERE id = %s", (reserva,))
            cursor.execute(
                "UPDATE platform.offer_terms SET stock_reservada = stock_reservada - 2 WHERE tenant_id = %s AND sku = %s",
                (self.tenant, self.sku))
            conexao.commit()
        finally:
            conexao.close()
        self.assertEqual(self.niveis(), {self.armazem: (7, 0), self.loja: (5, 0)})


class TestOsPontos(ComPontos):
    def test_nomes_limites_e_ligacoes(self) -> None:
        for nome in ("", "a" * 25, "923 456 789", "Loja, centro", "Loja "):
            with self.subTest(nome=nome):
                self.recusa(VIOLACAO_DE_CHECK, "stock_points_nome_ck", INSERIR_PONTO, (self.tenant, nome, None, True))
        self.recusa(VIOLACAO_DE_UNICIDADE, "stock_points_nome_uq", INSERIR_PONTO, (self.tenant, "ARMAZEM", None, True))
        self.recusa(VIOLACAO_DE_UNICIDADE, "stock_points_levantamento_uq", INSERIR_PONTO,
                    (self.tenant, "Outra", self.levantar, True))
        outra = self.criar_tenant()
        self.recusa(VIOLACAO_DE_FK, None, INSERIR_PONTO,
                    (self.tenant, "Outra", self.ponto_de_levantamento("Loja", outra), True))
        for n in range(8):
            self.ponto(f"Armazem {n}")
        self.recusa(VIOLACAO_DE_CHECK, "stock_points_dez_activos", INSERIR_PONTO, (self.tenant, "Mais um", None, True))
        self.ponto("Mais um", activo=False)

    def test_um_ponto_com_stock_nao_se_desliga(self) -> None:
        self.repartir((self.armazem, 7), (self.loja, 5))
        desligar = "UPDATE platform.stock_points SET activo = false WHERE id = %s RETURNING versao"
        self.recusa(VIOLACAO_DE_CHECK, "stock_points_com_stock", desligar, (self.loja,))
        self.repartir((self.armazem, 12))
        self.assertEqual(self.correr(desligar, (self.loja,)), [(2,)])

    def test_um_artigo_arquivado_nao_prende_o_ponto(self) -> None:
        """Ja nao se reparte: o dono nao tinha como tirar de la as unidades."""
        self.repartir((self.armazem, 7), (self.loja, 5))
        self.semente.execute(
            "UPDATE platform.offer_terms SET estado = 'arquivado' WHERE tenant_id = %s AND sku = %s", (self.tenant, self.sku))
        self.assertEqual(
            self.correr("UPDATE platform.stock_points SET activo = false WHERE id = %s RETURNING versao", (self.loja,)), [(2,)])

    def test_cada_escrita_da_aplicacao_audita_se(self) -> None:
        (ident,), = self.correr(INSERIR_PONTO, (self.tenant, "Novo", None, True))
        self.semente.execute(
            "SELECT actor_id, action, entity, entity_id FROM platform.audit_log WHERE tenant_id = %s ORDER BY id DESC LIMIT 1",
            (self.tenant,))
        self.assertEqual(tuple(self.semente.fetchone()), ("dono-1", "settings.update", "stock_points", f"{ident}:1"))

    def test_o_que_a_aplicacao_nao_pode(self) -> None:
        self.repartir((self.armazem, 7), (self.loja, 5))
        for sql in ("UPDATE platform.stock_levels SET quantidade = 99", "DELETE FROM platform.stock_levels",
                    "INSERT INTO platform.stock_levels (tenant_id, sku, ponto_id, quantidade) SELECT tenant_id, sku, "
                    "ponto_id, 1 FROM platform.stock_levels", "DELETE FROM platform.stock_points",
                    "UPDATE platform.stock_points SET versao = 9"):
            with self.subTest(sql=sql):
                self.recusa(PRIVILEGIO_INSUFICIENTE, None, sql, ())
        outra = self.criar_tenant()
        self.assertEqual(self.correr(REPARTIR, (self.sku, [], []), tenant=outra), [], "a loja do lado nao a acha")
        self.assertEqual(self.correr("SELECT 1 FROM platform.stock_levels", (), tenant=outra), [])
        self.assertEqual(self.niveis(), {self.armazem: (7, 0), self.loja: (5, 0)})
        conexao = self.ligar("app")
        with self.assertRaises(Exception) as erro:
            conexao.cursor().execute(REPARTIR, (self.sku, [], []))
        conexao.rollback()
        self.assertEqual(sqlstate(erro.exception), PRIVILEGIO_INSUFICIENTE, "sem contexto recusa")
        for papel in ("batch", "identity", "audit", "resolver"):
            with self.subTest(papel=papel):
                self.semente.execute(
                    "SELECT has_function_privilege(%s, 'platform.stock_repartir(text, uuid[], bigint[])', 'EXECUTE')",
                    (f"kamba_{papel}",))
                self.assertFalse(self.semente.fetchone()[0])


class TestDowngrade(ComPontos):
    def test_desce_com_os_totais_e_junta_as_partes_de_uma_linha(self) -> None:
        self.repartir((self.armazem, 7), (self.loja, 5))
        self.reservar_no_ponto(self.armazem, 7)
        self.reservar_no_ponto(self.loja, 2, parte=1)
        self._fechar_conexoes()
        alembic_ok("downgrade", "0143")
        try:
            self.assertEqual(self.stock_de(self.tenant, self.sku), (12, 9))
            self.semente.execute("SELECT qty FROM platform.stock_reservations WHERE tenant_id = %s", (self.tenant,))
            self.assertEqual([x[0] for x in self.semente.fetchall()], [9])
            self.no_app(SQL_CONSUMIR, self.tenant, self.encomenda)
            self.assertEqual(self.correr(DECLARAR, (self.sku, 20)), [(20,)])
            self._fechar_conexoes()
        finally:
            alembic_ok("upgrade", "head")
