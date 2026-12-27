"""Quem prende varias ofertas prende-as pela mesma ordem (KAM-501, revisao `0150`).

A ordem e a dos bytes do codigo. Os dois codigos daqui separam-na da ordem da lingua da base: nos bytes a
`Zebra` vem antes do `abacate`, e em `en_US.utf8` vem depois. Com codigos so em minusculas as duas
coincidem, e foi por isso que o defeito nao se via.
"""

from __future__ import annotations

import threading
import time

from tests.base import ConsultaDoTypeScript
from tests_encomendas.consultas import (
    MODULO_DAS_RESERVAS,
    SQL_CONSUMIR,
    SQL_RESERVAR,
    SQL_TRANCAR_OFERTAS_DA_ENCOMENDA,
    SQL_TRANCAR_PARA_LIBERTAR,
)
from tests_encomendas.test_pontos_de_stock import ComPontos

SQL_JUNTAR_TODOS = ConsultaDoTypeScript(
    "SQL_JUNTAR_TODOS", ficheiro=MODULO_DAS_RESERVAS.parents[1] / "stock" / "pontos.ts")
PRIMEIRO, SEGUNDO = "Zebra", "abacate"
TRANCAR = "SELECT 1 FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s FOR UPDATE"


class TestOrdemDasTrancas(ComPontos):
    def setUp(self) -> None:
        super().setUp()
        # Ao contrario, para a ordem da tabela tambem nao servir.
        for linha, sku in enumerate((SEGUNDO, PRIMEIRO)):
            self.criar_oferta(self.tenant, sku=sku)
            self.criar_reserva(linha=linha, sku=sku)

    def em_fundo(self, sql: str, argumentos: tuple) -> tuple[threading.Thread, list]:
        """Corre noutra ligacao da aplicacao, e volta quando ela ja esta a espera de outra."""
        conexao, cursor = self.ligar_app(self.tenant)
        cursor.execute("SET LOCAL statement_timeout = '10s'")
        cursor.execute("SELECT pg_backend_pid()")
        quem = cursor.fetchone()[0]
        erros: list = []

        def correr() -> None:
            try:
                cursor.execute(sql, argumentos)
                conexao.commit()
            except Exception as erro:  # noqa: BLE001 - o ensaio le-o
                erros.append(erro)
                conexao.rollback()

        fio = threading.Thread(target=correr)
        fio.start()
        limite = time.monotonic() + 10
        while time.monotonic() < limite:
            self.semente.execute("SELECT cardinality(pg_blocking_pids(%s))", (quem,))
            if self.semente.fetchone()[0]:
                return fio, erros
            time.sleep(0.02)
        fio.join(10)
        self.fail(f"nao ficou a espera: {erros}")

    def espera_sem_nada_na_mao(self, sql: str, argumentos: tuple) -> None:
        """Com o primeiro artigo preso por outro, quem espera por ele ainda nao tem o segundo."""
        self.ensaio.execute(TRANCAR, (self.tenant, PRIMEIRO))
        fio, erros = self.em_fundo(sql, argumentos)
        try:
            self.ensaio.execute(f"{TRANCAR} SKIP LOCKED", (self.tenant, SEGUNDO))
            self.assertEqual(len(self.ensaio.fetchall()), 1, "trancou o segundo antes do primeiro")
        finally:
            self._ensaio.rollback()
            fio.join(10)
        self.assertEqual(erros, [])

    def da_encomenda(self, consulta: ConsultaDoTypeScript) -> None:
        self.espera_sem_nada_na_mao(consulta.sql, consulta.args(self.tenant, self.encomenda))

    def test_a_base_ordena_de_outra_maneira(self) -> None:
        """Se um dia a base ordenar pelos bytes, os outros ensaios deixam de provar o que dizem."""
        self.semente.execute(
            "SELECT array_agg(s ORDER BY s), array_agg(s ORDER BY s COLLATE \"C\") FROM unnest(%s::text[]) s",
            ([SEGUNDO, PRIMEIRO],))
        self.assertEqual(tuple(self.semente.fetchone()), ([SEGUNDO, PRIMEIRO], [PRIMEIRO, SEGUNDO]))

    def test_libertar_tranca_as_ofertas_pela_ordem_da_criacao(self) -> None:
        """KAM-391: repartir muda as reservas de sitio na tabela, e a libertacao trancava-as por essa ordem."""
        self.da_encomenda(SQL_TRANCAR_PARA_LIBERTAR)

    def test_consumir_tranca_as_ofertas_pela_ordem_da_criacao(self) -> None:
        self.da_encomenda(SQL_CONSUMIR)

    def test_o_pagamento_tardio_tranca_as_ofertas_pela_ordem_da_criacao(self) -> None:
        # Com uma ja libertada: e a que se vai voltar a reservar.
        self.semente.execute(
            "UPDATE platform.stock_reservations SET estado = 'libertada', motivo = 'expirada', libertada_at = now(), "
            "  version = version + 1 WHERE tenant_id = %s AND sku = %s", (self.tenant, SEGUNDO))
        self.da_encomenda(SQL_TRANCAR_OFERTAS_DA_ENCOMENDA)

    def test_juntar_todos_os_artigos_tranca_as_ofertas_pela_ordem_da_criacao(self) -> None:
        for sku in (SEGUNDO, PRIMEIRO):
            self.repartir((self.armazem, 7), (self.loja, 5), sku=sku)
        self.espera_sem_nada_na_mao(SQL_JUNTAR_TODOS.sql, SQL_JUNTAR_TODOS.args(self.tenant))
        self.semente.execute("SELECT count(*) FROM platform.stock_levels WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(self.semente.fetchone()[0], 0)

    def test_um_pagamento_e_uma_encomenda_nova_dos_mesmos_artigos_acabam_os_dois(self) -> None:
        """O defeito como acontecia: a encomenda nova a meio, e o pagamento da outra a chegar."""
        nova, cursor = self.ligar_app(self.tenant)
        cursor.execute(SQL_RESERVAR.sql, SQL_RESERVAR.args(self.tenant, PRIMEIRO, 1))
        fio, erros = self.em_fundo(SQL_CONSUMIR.sql, SQL_CONSUMIR.args(self.tenant, self.encomenda))
        try:
            cursor.execute(SQL_RESERVAR.sql, SQL_RESERVAR.args(self.tenant, SEGUNDO, 1))
            self.assertEqual(len(cursor.fetchall()), 1)
            nova.commit()
        finally:
            nova.rollback()
            fio.join(10)
        self.assertEqual(erros, [])
