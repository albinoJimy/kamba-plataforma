"""O stock escrito pelo dono e a tabela das importacoes, contra o PostgreSQL (KAM-390).

As consultas sao as do modulo (`services/com/src/produtos/consultas.ts`). O
percurso inteiro, com o servidor do COM, esta em `db/tests_entrada/test_importacao.py`.
"""

from __future__ import annotations

import json

from tests.base import PRIVILEGIO_INSUFICIENTE, alembic_ok
from tests_produtos import consultas
from tests_produtos.base import SKU_PARTILHADO, ComOfertas

CHECK = "23514"
UNICIDADE = "23505"
SHA = "a" * 64


class TestStockDeclarar(ComOfertas):
    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.criar_oferta(self.tenant)

    def stock(self, tenant: str) -> tuple:
        self.semente.execute(
            "SELECT stock_quantidade, stock_reservada FROM platform.offer_terms WHERE tenant_id = %s", (tenant,)
        )
        return tuple(self.semente.fetchone())

    def test_o_kamba_app_declara_pela_funcao_e_nao_pela_coluna(self) -> None:
        c = self.cursor_app(self.tenant)
        self.assertErroSql(
            PRIVILEGIO_INSUFICIENTE, c, "UPDATE platform.offer_terms SET stock_quantidade = 7 WHERE sku = %s",
            (SKU_PARTILHADO,),
        )
        q = consultas.SQL_DECLARAR_STOCK
        c.execute(q.sql, q.args(self.tenant, SKU_PARTILHADO, 7))
        self.assertEqual([tuple(linha) for linha in c.fetchall()], [(SKU_PARTILHADO, 7, 0)])
        c.connection.commit()
        self.assertEqual(self.stock(self.tenant), (7, 0))

    def test_abaixo_do_reservado_a_base_recusa_e_no_reservado_aceita(self) -> None:
        self.semente.execute(
            "UPDATE platform.offer_terms SET stock_quantidade = 9, stock_reservada = 4 WHERE tenant_id = %s",
            (self.tenant,),
        )
        c = self.cursor_app(self.tenant)
        q = consultas.SQL_DECLARAR_STOCK
        self.assertErroSql(CHECK, c, q.sql, q.args(self.tenant, SKU_PARTILHADO, 3))
        c.execute(q.sql, q.args(self.tenant, SKU_PARTILHADO, 4))
        self.assertEqual(len(c.fetchall()), 1)

    def test_o_mesmo_sku_de_outra_loja_nao_muda(self) -> None:
        outra = self.criar_tenant()
        self.criar_oferta(outra)
        c = self.cursor_app(self.tenant)
        # Sem o `WHERE tenant_id = $1` do modulo: quem prende e o contexto.
        c.execute("SELECT count(*) FROM platform.stock_declarar(%s, 7)", (SKU_PARTILHADO,))
        self.assertEqual(c.fetchone()[0], 1)
        c.connection.commit()
        self.assertEqual(self.stock(self.tenant), (7, 0))
        self.assertEqual(self.stock(outra), (None, 0))

    def test_sem_contexto_e_com_quantidade_nula_levanta(self) -> None:
        sql = "SELECT * FROM platform.stock_declarar(%s, %s::bigint)"
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.cursor_app(None), sql, (SKU_PARTILHADO, 7))
        self.assertErroSql("22004", self.cursor_app(self.tenant), sql, (SKU_PARTILHADO, None))

    def test_os_outros_papeis_nao_a_executam(self) -> None:
        for papel in ("batch", "agr", "resolver", "identity", "audit"):
            with self.subTest(papel=papel):
                c = self.cursor_app(self.tenant, papel=papel)
                self.assertErroSql(
                    PRIVILEGIO_INSUFICIENTE, c, "SELECT * FROM platform.stock_declarar(%s, 7)", (SKU_PARTILHADO,)
                )

    def test_a_vista_diz_o_nivel_e_nunca_o_numero(self) -> None:
        casos = ((None, 0, "nao_declarado"), (5, 4, "com_stock"), (5, 5, "esgotado"), (0, 0, "esgotado"))
        c = self.cursor_app(self.tenant)
        for quantidade, reservada, nivel in casos:
            with self.subTest(nivel=nivel, quantidade=quantidade):
                self.semente.execute(
                    "UPDATE platform.offer_terms SET stock_quantidade = %s, stock_reservada = %s WHERE tenant_id = %s",
                    (quantidade, reservada, self.tenant),
                )
                c.execute("SELECT stock_nivel FROM platform.v_oferta_viva WHERE tenant_id = %s", (self.tenant,))
                self.assertEqual(c.fetchone()[0], nivel)


class TestImportacoes(ComOfertas):
    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()

    def criar(self, cursor, tenant: str, total: int = 2, relatorio: str = "[]") -> str:
        cursor.execute(
            "INSERT INTO platform.catalog_imports (tenant_id, ficheiro_sha256, publicar, "
            " confirmar_variacao, linhas, total, relatorio, criado_por) "
            "VALUES (%s, %s, false, false, %s::jsonb, %s, %s::jsonb, 'dono-1') RETURNING id",
            (tenant, SHA, json.dumps([{}] * total), total, relatorio),
        )
        return str(cursor.fetchone()[0])

    def correr(self, cursor, consulta, *args) -> list[dict]:
        cursor.execute(consulta.sql, consulta.args(*args))
        nomes = [d[0] for d in cursor.description]
        return [dict(zip(nomes, linha)) for linha in cursor.fetchall()]

    def test_o_percurso_de_uma_importacao(self) -> None:
        c = self.cursor_app(self.tenant)
        ident = self.criar(c, self.tenant)
        self.assertEqual(self.correr(c, consultas.SQL_LINHAS_DA_IMPORTACAO, self.tenant, ident)[0]["total"], 2)
        self.assertEqual(self.correr(c, consultas.SQL_TRANCAR_IMPORTACAO, self.tenant, ident), [{"proxima": 0}])
        # Por acabar, nao fecha.
        self.assertEqual(self.correr(c, consultas.SQL_CONCLUIR_IMPORTACAO, self.tenant, ident), [])
        self.correr(c, consultas.SQL_AVANCAR_IMPORTACAO, self.tenant, ident, 1, 0, 0, 1)
        recusa = json.dumps([{"numero": 3, "sku": "x", "motivo": "produto_arquivado"}])
        self.assertEqual(
            self.correr(c, consultas.SQL_RECUSAR_LINHA_DA_IMPORTACAO, self.tenant, ident, recusa), [{"proxima": 2}]
        )
        self.assertEqual(len(self.correr(c, consultas.SQL_CONCLUIR_IMPORTACAO, self.tenant, ident)), 1)
        fim = self.correr(c, consultas.SQL_ULTIMA_IMPORTACAO, self.tenant)[0]
        self.assertEqual(
            (fim["estado"], fim["criadas"], fim["por_publicar"], fim["proxima"], fim["parada"]),
            ("concluida", 1, 1, 2, False),
        )
        self.assertEqual(len(fim["relatorio"]), 1)
        self.assertEqual(self.correr(c, consultas.SQL_LINHAS_DA_IMPORTACAO, self.tenant, ident), [])

    def test_uma_em_curso_por_loja_e_so_por_loja(self) -> None:
        self.criar(self.semente, self.tenant)
        outra = self.criar_tenant()
        self.criar(self.semente, outra)
        c = self.cursor_app(self.tenant)
        self.assertErroSql(
            UNICIDADE, c,
            "INSERT INTO platform.catalog_imports (tenant_id, ficheiro_sha256, publicar, confirmar_variacao, "
            " linhas, total, relatorio, criado_por) VALUES (%s, %s, false, false, '[]', 0, '[]', 'd')",
            (self.tenant, SHA),
        )

    def test_parada_ha_mais_de_trinta_segundos(self) -> None:
        ident = self.criar(self.semente, self.tenant)
        c = self.cursor_app(self.tenant)
        for idade, parada in (("29 seconds", False), ("31 seconds", True)):
            self.semente.execute(
                "UPDATE platform.catalog_imports SET atualizado_at = clock_timestamp() - %s::interval WHERE id = %s",
                (idade, ident),
            )
            self.assertIs(self.correr(c, consultas.SQL_ULTIMA_IMPORTACAO, self.tenant)[0]["parada"], parada)

    def test_concluida_exige_todas_as_linhas_e_o_ficheiro_limpo(self) -> None:
        ident = self.criar(self.semente, self.tenant)
        self.semente.execute("BEGIN")
        try:
            for conjunto in (
                "estado = 'concluida', concluida_at = now(), linhas = NULL",
                "estado = 'concluida', concluida_at = now(), proxima = 2",
                "estado = 'concluida', linhas = NULL, proxima = 2",
                "linhas = NULL",
                "proxima = 3",
            ):
                with self.subTest(conjunto=conjunto):
                    self.assertErroSql(
                        CHECK, self.semente, f"UPDATE platform.catalog_imports SET {conjunto} WHERE id = %s", (ident,)
                    )
        finally:
            self.semente.execute("ROLLBACK")

    def test_a_outra_loja_nao_a_le_nem_a_avanca(self) -> None:
        ident = self.criar(self.semente, self.tenant)
        outra = self.criar_tenant()
        c = self.cursor_app(outra)
        self.assertEqual(self.correr(c, consultas.SQL_ULTIMA_IMPORTACAO, outra), [])
        self.assertEqual(self.correr(c, consultas.SQL_AVANCAR_IMPORTACAO, outra, ident, 1, 0, 0, 0), [])
        # Sem o predicado do modulo, a RLS.
        c.execute("SELECT count(*) FROM platform.catalog_imports")
        self.assertEqual(c.fetchone()[0], 0)

    def test_o_kamba_app_nao_apaga_nem_muda_de_quem_e(self) -> None:
        self.criar(self.semente, self.tenant)
        c = self.cursor_app(self.tenant)
        for sql in (
            "DELETE FROM platform.catalog_imports",
            "UPDATE platform.catalog_imports SET criado_por = 'outro'",
            "UPDATE platform.catalog_imports SET ficheiro_sha256 = repeat('b', 64)",
        ):
            with self.subTest(sql=sql):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, c, sql)


class TestDowngradeDa0108(ComOfertas):
    def test_desce_e_volta(self) -> None:
        self.addCleanup(alembic_ok, "upgrade", "head")
        alembic_ok("downgrade", "0107")
        self.semente.execute(
            "SELECT to_regclass('platform.catalog_imports'), to_regprocedure('platform.stock_declarar(text,bigint)'), "
            " (SELECT count(*) FROM information_schema.columns WHERE table_schema = 'platform' "
            "   AND table_name = 'v_oferta_viva'), "
            " has_table_privilege('kamba_app', 'platform.v_oferta_viva', 'SELECT')"
        )
        self.assertEqual(tuple(self.semente.fetchone()), (None, None, 9, True))
