"""As variantes de um produto contra o PostgreSQL (KAM-389): o que cada linha pode ser, o que se mostra
do produto, e quem lhe muda os eixos. As consultas sao as do COM, lidas do TypeScript.
"""

from __future__ import annotations

import json

import ligacao
from tests import base
from tests.base import PRIVILEGIO_INSUFICIENTE, alembic, alembic_ok
from tests_produtos import consultas
from tests_produtos.base import ComOfertas, daqui_a

CHECK = "23514"
UNICIDADE = "23505"
FK = "23503"
EIXOS = [{"nome": "Cor", "valores": ["azul", "preto"]}, {"nome": "Tamanho", "valores": ["M", "42"]}]
[REVISAO] = sorted((base.DB / "migrations" / "versions").glob("*_variantes.py"))
DEFINIR = "SELECT platform.variantes_definir(%s, %s::jsonb)"


class ComVariantes(ComOfertas):
    def setUp(self) -> None:
        super().setUp()
        self.tenant = self.criar_tenant()
        self.criar_oferta(self.tenant, sku="polo", nome="Polo", preco_minor=500_000)
        self.eixos("polo", EIXOS)

    def eixos(self, sku: str, eixos: object, tenant: str | None = None) -> None:
        self.semente.execute(
            "UPDATE platform.offer_terms SET eixos = %s::jsonb WHERE tenant_id = %s AND sku = %s",
            (None if eixos is None else json.dumps(eixos), tenant or self.tenant, sku),
        )

    def filha(self, valores: list[str], *, stock: int | None = 5, reservada: int = 0, pai: str = "polo", **campos: object) -> str:
        sku = f"{pai}-{'-'.join(valores)}".lower()
        self.criar_oferta(self.tenant, sku=sku, nome=f"Polo ({', '.join(valores)})", **{"preco_minor": 500_000, **campos})
        self.semente.execute(
            "UPDATE platform.offer_terms SET variante_de = %s, variante_valores = %s::text[], "
            "       stock_quantidade = %s, stock_reservada = %s WHERE tenant_id = %s AND sku = %s",
            (pai, valores, stock, reservada, self.tenant, sku),
        )
        return sku

    def mudar(self, sku: str, sets: str, *args: object) -> None:
        self.semente.execute(
            f"UPDATE platform.offer_terms SET {sets} WHERE tenant_id = %s AND sku = %s", (*args, self.tenant, sku)
        )

    def vista(self, sku: str) -> dict:
        c = self.cursor_app(self.tenant)
        c.execute("SELECT * FROM platform.v_oferta_viva WHERE sku = %s", (sku,))
        nomes = [d[0] for d in c.description]
        linha = dict(zip(nomes, c.fetchone()))
        c.connection.rollback()
        return linha

    def termos(self, sku: str) -> dict:
        c = self.cursor_app(self.tenant)
        q = consultas.SQL_TERMOS
        c.execute(q.sql, q.args(self.tenant, sku))
        nomes = [d[0] for d in c.description]
        linha = dict(zip(nomes, c.fetchone()))
        c.connection.rollback()
        return linha


class TestOQueCadaLinhaPodeSer(ComVariantes):
    def recusa(self, codigo: str, sets: str, *args: object, sku: str = "polo") -> None:
        c = self.ligar("admin").cursor()
        self.assertErroSql(
            codigo, c, f"UPDATE platform.offer_terms SET {sets} WHERE tenant_id = %s AND sku = %s", (*args, self.tenant, sku)
        )

    def test_o_produto_com_variantes_nao_tem_stock_nem_reserva(self) -> None:
        self.recusa(CHECK, "stock_quantidade = 0")
        self.recusa(CHECK, "stock_reservada = 1")

    def test_os_eixos_sao_uma_lista_de_um_a_tres(self) -> None:
        for eixos in ("[]", "{}", "null", '"cor"', json.dumps([EIXOS[0]] * 4)):
            with self.subTest(eixos=eixos):
                self.recusa(CHECK, "eixos = %s::jsonb", eixos)

    def test_uma_combinacao_tem_um_valor_por_eixo_e_um_produto_com_eixos(self) -> None:
        self.criar_oferta(self.tenant, sku="solta")
        for pai, valores in (("polo", ["azul"]), ("polo", ["azul", "M", "x"]), ("polo", ["azul", None]), ("solta", ["azul", "M"]),
                             ("nenhum", ["azul", "M"]), ("polo", None), (None, ["azul", "M"])):
            with self.subTest(pai=pai, valores=valores):
                self.recusa(CHECK, "variante_de = %s, variante_valores = %s::text[]", pai, valores, sku="solta")

    def test_uma_combinacao_nao_tem_combinacoes(self) -> None:
        filha = self.filha(["azul", "M"])
        self.recusa(CHECK, "eixos = %s::jsonb, stock_quantidade = NULL", json.dumps(EIXOS), sku=filha)

    def test_duas_vivas_nao_tem_os_mesmos_valores_e_a_arquivada_larga_os(self) -> None:
        filha = self.filha(["azul", "M"])
        self.criar_oferta(self.tenant, sku="outra")
        valores = "variante_de = 'polo', variante_valores = '{azul,M}'"
        self.recusa(UNICIDADE, valores, sku="outra")
        self.mudar(filha, "estado = 'arquivado'")
        self.mudar("outra", valores)

    def test_o_pai_nao_se_apaga_com_combinacoes(self) -> None:
        self.filha(["azul", "M"])
        c = self.ligar("admin").cursor()
        self.assertErroSql(FK, c, "DELETE FROM platform.offer_terms WHERE tenant_id = %s AND sku = 'polo'", (self.tenant,))


class TestOQueSeMostra(ComVariantes):
    def resumo(self) -> tuple:
        v, t = self.vista("polo"), self.termos("polo")
        # A pesquisa le a vista e a venda le os termos: tem de dizer o mesmo.
        self.assertEqual((v["preco_tipo"], v["preco_minor"], v["publicado"]), (t["preco_tipo"], t["preco_minor"], t["estado"] == "publicado"))
        return v["preco_tipo"], v["preco_minor"], v["stock_nivel"], t["stock_quantidade"], t["stock_reservada"]

    def test_o_mesmo_preco_em_todas_e_fixo_e_o_stock_e_a_soma(self) -> None:
        self.filha(["azul", "M"], stock=5, reservada=2)
        self.filha(["preto", "M"], stock=3)
        self.assertEqual(self.resumo(), ("fixo", 500_000, "com_stock", 8, 2))

    def test_precos_diferentes_dao_a_partir_do_mais_baixo_com_stock(self) -> None:
        self.filha(["azul", "M"], preco_minor=400_000, stock=1, reservada=1)
        self.filha(["preto", "M"], preco_minor=600_000)
        self.filha(["preto", "42"], preco_minor=700_000)
        self.assertEqual(self.resumo(), ("a_partir_de", 600_000, "com_stock", 10, 0))

    def test_sem_stock_em_nenhuma_mostra_se_esgotado_com_o_preco_de_todas(self) -> None:
        self.filha(["azul", "M"], preco_minor=400_000, stock=1, reservada=1)
        self.filha(["preto", "M"], stock=0)
        self.assertEqual(self.resumo(), ("a_partir_de", 400_000, "esgotado", 1, 1))

    def test_o_que_nao_esta_a_venda_nao_conta(self) -> None:
        self.filha(["azul", "M"])
        for i, campos in enumerate(({"estado": "rascunho"}, {"estado": "arquivado"}, {"deleted_at": daqui_a(horas=-1)}, {"categoria_restrita": "farmacia"})):
            self.filha([f"cor{i}", "M"], preco_minor=100, **campos)
        self.assertEqual(self.resumo(), ("fixo", 500_000, "com_stock", 5, 0))

    def test_um_preco_fora_de_prazo_ou_a_partir_de_nao_e_fixo(self) -> None:
        filha = self.filha(["azul", "M"])
        for sets in ("preco_valido_ate = now() - interval '1 hour'", "preco_valido_ate = NULL, preco_tipo = 'a_partir_de'"):
            with self.subTest(sets=sets):
                self.mudar(filha, sets)
                self.assertEqual(self.resumo()[:2], ("a_partir_de", 500_000))

    def test_sem_preco_em_nenhuma_e_sob_consulta(self) -> None:
        self.filha(["azul", "M"], preco_tipo="sob_consulta", preco_minor=None)
        self.assertEqual(self.resumo()[:2], ("sob_consulta", None))

    def test_uma_sem_numero_declarado_deixa_o_produto_sem_numero(self) -> None:
        self.filha(["azul", "M"], stock=None)
        self.filha(["preto", "M"], stock=0)
        self.assertEqual(self.resumo()[2:], ("nao_declarado", None, 0))

    def test_sem_combinacoes_a_venda_o_produto_nao_se_mostra(self) -> None:
        self.assertFalse(self.vista("polo")["publicado"])
        self.assertEqual(self.termos("polo")["estado"], "pausado")

    def test_a_combinacao_so_se_vende_com_o_produto_e_volta_com_ele(self) -> None:
        filha = self.filha(["azul", "M"])
        for sets, vende in (("estado = 'pausado'", False), ("estado = 'publicado'", True),
                            ("categoria_restrita = 'farmacia'", False), ("categoria_restrita = NULL, deleted_at = now()", False)):
            with self.subTest(sets=sets):
                self.mudar("polo", sets)
                self.assertEqual((self.vista(filha)["publicado"], self.termos(filha)["estado"]), (vende, "publicado" if vende else "pausado"))

    def test_um_produto_simples_le_se_como_antes(self) -> None:
        self.criar_oferta(self.tenant, sku="saia", preco_minor=300_000, preco_valido_ate=daqui_a(horas=-1))
        t = self.termos("saia")
        self.assertEqual((t["preco_tipo"], t["preco_minor"], t["estado"], t["com_variantes"], t["variante_de"]), ("fixo", 300_000, "publicado", False, None))
        self.assertIsNotNone(t["preco_valido_ate"])

    def test_as_listas_mostram_o_produto_e_nao_as_combinacoes(self) -> None:
        self.filha(["azul", "M"])
        c = self.cursor_app(self.tenant)
        for q, args in ((consultas.SQL_LISTAR_OFERTAS, (self.tenant, 10)), (consultas.SQL_PESQUISAR, (self.tenant, "Polo", "Polo", 10))):
            with self.subTest(q=q.nome):
                c.execute(q.sql, q.args(*args))
                i = [d[0] for d in c.description].index("sku")
                self.assertEqual([linha[i] for linha in c.fetchall()], ["polo"])


class TestVariantesDefinir(ComVariantes):
    def definir(self, sku: str, eixos: object, tenant: str | None = None) -> str:
        c = self.cursor_app(tenant or self.tenant)
        c.execute(DEFINIR, (sku, None if eixos is None else json.dumps(eixos)))
        [saida] = c.fetchone()
        c.connection.commit()
        return saida

    def linha(self, sku: str) -> tuple:
        self.semente.execute(
            "SELECT eixos, stock_quantidade FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s", (self.tenant, sku)
        )
        return tuple(self.semente.fetchone())

    def test_passa_a_ter_variantes_e_volta_a_simples_sem_stock(self) -> None:
        self.criar_oferta(self.tenant, sku="saia")
        self.mudar("saia", "stock_quantidade = 7")
        self.assertEqual(self.definir("saia", EIXOS), "definido")
        self.assertEqual(self.linha("saia"), (EIXOS, None))
        self.assertEqual(self.definir("saia", None), "definido")
        self.assertEqual(self.linha("saia"), (None, 0))
        self.mudar("saia", "stock_quantidade = 7")
        self.assertEqual(self.definir("saia", None), "definido")
        self.assertEqual(self.linha("saia"), (None, 7), "um produto simples nao perde o stock")

    def test_com_reservas_ou_repartido_nao_passa_a_ter(self) -> None:
        self.criar_oferta(self.tenant, sku="saia")
        self.mudar("saia", "stock_quantidade = 7, stock_reservada = 1")
        self.assertEqual(self.definir("saia", EIXOS), "reservado")
        self.assertEqual(self.linha("saia"), (None, 7))

    def test_com_combinacoes_muda_os_nomes_mas_nao_o_numero_de_eixos(self) -> None:
        filha = self.filha(["azul", "M"])
        novos = [{**EIXOS[0], "nome": "Cores"}, EIXOS[1]]
        self.assertEqual(self.definir("polo", novos), "definido")
        self.assertEqual(self.linha("polo")[0], novos)
        for eixos in (None, novos[:1]):
            with self.subTest(eixos=eixos):
                c = self.cursor_app(self.tenant)
                self.assertErroSql(CHECK, c, DEFINIR, ("polo", None if eixos is None else json.dumps(eixos)))
                c.connection.rollback()
        self.mudar(filha, "estado = 'arquivado'")
        self.assertEqual(self.definir("polo", None), "definido")

    def test_nem_uma_combinacao_nem_outra_loja_nem_um_arquivado(self) -> None:
        outra = self.criar_tenant()
        self.assertEqual(self.definir("polo", None, tenant=outra), "inexistente")
        self.assertEqual(self.definir(self.filha(["azul", "M"]), EIXOS), "inexistente")
        self.criar_oferta(self.tenant, sku="saia", estado="arquivado")
        self.assertEqual(self.definir("saia", EIXOS), "inexistente")

    def test_sem_contexto_levanta_e_os_outros_papeis_nao_a_executam(self) -> None:
        self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.cursor_app(None), DEFINIR, ("polo", None))
        for papel in ("batch", "agr", "resolver", "identity", "audit"):
            with self.subTest(papel=papel):
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, self.cursor_app(self.tenant, papel=papel), DEFINIR, ("polo", None))

    def test_o_kamba_app_nao_escreve_os_eixos_nem_o_pai_a_mao(self) -> None:
        for sets in ("eixos = NULL", "variante_de = 'x'"):
            with self.subTest(sets=sets):
                c = self.cursor_app(self.tenant)
                self.assertErroSql(PRIVILEGIO_INSUFICIENTE, c, f"UPDATE platform.offer_terms SET {sets} WHERE sku = 'polo'", ())
                c.connection.rollback()


class TestADescida(ComVariantes):
    def test_com_variantes_recusa_e_sem_elas_desce_e_volta(self) -> None:
        [linha] = [x for x in REVISAO.read_text(encoding="utf-8").splitlines() if x.startswith("down_revision")]
        anterior = linha.split('"')[1]
        resultado = alembic("downgrade", anterior)
        self.assertNotEqual(resultado.returncode, 0, "o downgrade devia recusar")
        self.assertIn(f"downgrade da {REVISAO.name[:4]} recusado", resultado.stderr)
        alembic_ok("upgrade", "head")
        self.eixos("polo", None)
        alembic_ok("downgrade", anterior)
        try:
            conexao = ligacao.ligar("admin")
            c = conexao.cursor()
            c.execute("SELECT array_agg(column_name::text ORDER BY ordinal_position) FROM information_schema.columns "
                      "WHERE table_schema = 'platform' AND table_name = 'v_oferta_viva'")
            self.assertEqual(c.fetchone()[0][-1], "stock_nivel")
            conexao.close()
        finally:
            alembic_ok("upgrade", "head")
