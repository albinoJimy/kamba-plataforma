"""A zona e a taxa de entrega na encomenda, pelo COM contra a base real (KAM-396).

As sete linhas da «Ramificacao do fluxo» do ticket tem aqui um caso cada, menos a
transitoria: a repeticao sem ligacao a base esta em `services/com/tests/orders.saga.test.ts`,
que a provoca no instante exacto. O que so aqui se mede e o prazo de uma leitura presa numa
tranca, o preco que muda entre as duas transaccoes da criacao, e uma ligacao que morre com
a encomenda ja escrita.
"""

from __future__ import annotations

import concurrent.futures
import time
import unittest

import ligacao
from tests import factories
from tests_entrada.encomendas import PRECO, SKU, EncomendasDoCom
from tests_entrada.test_entrada import esperar_por

TAXA = 150_000


class TestZonasDeEntrega(EncomendasDoCom):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({"COM_ZONAS_DE_ENTREGA": "1", **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        self.zona = self.gravar("Kilamba")["id"]

    def gravar(self, nome: str, *, preco: int = TAXA, ident: str | None = None, versao: int = 0,
               activa: bool = True, bairros: tuple[str, ...] = (), municipio: str = "Belas") -> dict:
        codigo, resposta = self.chamar("save-delivery-zone", {
            "id": ident, "versao": versao, "nome": nome, "provincia": "Luanda", "municipio": municipio,
            "bairros": list(bairros), "preco_minor": str(preco), "currency": "AOA", "activa": activa,
        }, actor="dono")
        self.assertEqual(codigo, 200, f"{resposta}{self.com.diagnostico()}")
        return resposta["valor"]

    def para_entregar(self, zona: str | None = None) -> dict:
        """O que o AGR confirma: o carrinho proposto com a zona, a taxa e o total que o cliente viu."""
        base = self.confirmacao()
        rascunho = {k: base[k] for k in ("contact_id", "draft_id", "draft_version", "linhas")}
        rascunho |= {"entrega_modo": "entrega", "entrega_zona_id": zona or self.zona}
        codigo, proposta = self.chamar("propose-cart", rascunho)
        self.assertEqual(codigo, 200, proposta)
        valor = proposta["valor"]
        return {**rascunho, "cart_id": valor["cart_id"], "total_esperado_minor": valor["total_minor"],
                "entrega_esperada_minor": valor["entrega_minor"]}

    def assert_nada_criado(self) -> None:
        self.assertEqual((self.contar("orders_mirror"), self.contar("stock_reservations")), (0, 0))
        self.cursor.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s AND tipo = 'order.created'", (self.tenant,))
        self.assertEqual(self.cursor.fetchone()[0], 0)

    def _prender_o_commit_do_recibo(self) -> None:
        """A primeira transaccao pára no `COMMIT`, com a taxa ja lida, ate a tranca 396 se soltar."""
        def soltar() -> None:
            self.cursor.execute("DROP TRIGGER IF EXISTS ensaio_kam396 ON platform.order_intents")
            self.cursor.execute("DROP FUNCTION IF EXISTS platform.ensaio_kam396()")

        self.addCleanup(soltar)
        self.cursor.execute(
            "CREATE FUNCTION platform.ensaio_kam396() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN PERFORM pg_advisory_xact_lock(396); RETURN NULL; END $$")
        self.cursor.execute(
            "CREATE CONSTRAINT TRIGGER ensaio_kam396 AFTER INSERT ON platform.order_intents "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION platform.ensaio_kam396()")

    # --------------------------------------------------------------- ensaios

    def test_caminho_feliz_a_taxa_entra_no_total_e_fica_na_encomenda(self) -> None:
        corpo = self.para_entregar()
        self.assertEqual((corpo["entrega_esperada_minor"], corpo["total_esperado_minor"]), (str(TAXA), str(PRECO + TAXA)))
        criada = self.criar(corpo)
        self.assertEqual(
            (criada["subtotalMinor"], criada["entregaMinor"], criada["totalMinor"], criada["entregaZona"]),
            (str(PRECO), str(TAXA), str(PRECO + TAXA), {"id": self.zona, "nome": "Kilamba"}))
        self.cursor.execute(
            "SELECT total_minor, entrega_minor, entrega_zona_id::text, entrega_zona_nome "
            "  FROM platform.orders_mirror WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(tuple(self.cursor.fetchone()), (PRECO + TAXA, TAXA, self.zona, "Kilamba"))
        # O evento que leva a cobranca diz o total com a entrega.
        self.cursor.execute(
            "SELECT (envelope->'payload'->>'total_minor')::bigint FROM platform.events_outbox "
            " WHERE tenant_id = %s AND tipo = 'order.created'", (self.tenant,))
        self.assertEqual([x[0] for x in self.cursor.fetchall()], [PRECO + TAXA])
        repetida = self.criar(corpo)
        self.assertEqual({**repetida, "repeticao": False}, criada)

    def test_validacao_zona_desligada_ou_de_outra_loja(self) -> None:
        corpo = self.para_entregar()
        outra_loja = factories.tenant(self.cursor)
        self.cursor.execute(
            "INSERT INTO platform.delivery_zones (tenant_id, nome, provincia, municipio, preco_minor, actor_type, actor_id) "
            "VALUES (%s, 'Viana', 'Luanda', 'Viana', 1, 'owner', 'd') RETURNING id::text", (outra_loja,))
        alheia = self.cursor.fetchone()[0]
        self.gravar("Kilamba", ident=self.zona, versao=1, activa=False)
        self.gravar("Zango", municipio="Viana")
        for zona in (self.zona, alheia):
            with self.subTest(zona=zona):
                codigo, resposta = self.chamar("create-order", {**corpo, "entrega_zona_id": zona})
                self.assertEqual((codigo, resposta["erro"], resposta["motivo"]),
                                 (400, "VALIDATION_ERROR", "zona_indisponivel"))
                self.assertEqual([z["nome"] for z in resposta["zonas"]], ["Zango"])
        self.assertEqual(self.recibos(), [])
        self.assert_nada_criado()

    def test_permanente_uma_loja_sem_zonas(self) -> None:
        corpo = self.para_entregar()
        self.gravar("Kilamba", ident=self.zona, versao=1, activa=False)
        codigo, resposta = self.chamar("delivery-zones", {})
        self.assertEqual((codigo, resposta["valor"]["zonas"]), (200, []))
        codigo, resposta = self.chamar("create-order", corpo)
        self.assertEqual((codigo, resposta["motivo"], resposta["zonas"]), (400, "loja_sem_zonas", []))
        self.assert_nada_criado()

    def test_timeout_a_leitura_das_zonas_presa_nao_confirma(self) -> None:
        corpo = self.para_entregar()
        tranca = ligacao.ligar("admin")
        self.addCleanup(tranca.close)
        tranca.cursor().execute("LOCK TABLE platform.delivery_zones IN ACCESS EXCLUSIVE MODE")
        try:
            antes = time.monotonic()
            codigo, resposta = self.chamar("create-order", corpo)
            demorou = time.monotonic() - antes
        finally:
            tranca.rollback()
        self.assertEqual((codigo, resposta["erro"], resposta["motivo"]), (504, "UPSTREAM_TIMEOUT", "prazo"))
        self.assertTrue(0.9 < demorou < 3, f"o prazo e de um segundo, e demorou {demorou:.2f}")
        self.assertEqual(self.recibos(), [])
        self.assert_nada_criado()
        self.assertIn('"error_code":"prazo"', self.com.diagnostico().replace(" ", ""))
        # Repetir o mesmo toque cria.
        self.criar(corpo)

    def test_concorrente_a_taxa_muda_entre_as_duas_transaccoes(self) -> None:
        corpo = self.para_entregar()
        self._prender_o_commit_do_recibo()
        tranca = ligacao.ligar("admin")
        self.addCleanup(tranca.close)
        tranca.cursor().execute("SELECT pg_advisory_xact_lock(396)")
        with concurrent.futures.ThreadPoolExecutor(1) as fios:
            try:
                criacao = fios.submit(self.chamar, "create-order", corpo)

                def presa() -> bool:
                    self.cursor.execute(
                        "SELECT count(*) FROM pg_stat_activity WHERE application_name = 'com' AND wait_event = 'advisory'")
                    return self.cursor.fetchone()[0] == 1

                self.assertTrue(esperar_por(presa, 20, 0.02))
                # A primeira ja leu a taxa antiga; a segunda ainda nao comecou.
                self.gravar("Kilamba", ident=self.zona, versao=1, preco=TAXA * 2)
            finally:
                tranca.rollback()
            codigo, resposta = criacao.result(timeout=30)
        self.assertEqual((codigo, resposta["erro"], resposta["motivo"]), (409, "PRICE_CHANGED", "taxa_mudada"))
        self.assertEqual([z["precoMinor"] for z in resposta["zonas"]], [str(TAXA * 2)])
        self.assertEqual(self.recibos(), ["falhada"])
        self.assert_nada_criado()
        # Aceite a taxa nova, o mesmo carrinho segue sem esperar.
        nova = {**corpo, "entrega_esperada_minor": str(TAXA * 2), "total_esperado_minor": str(PRECO + TAXA * 2)}
        self.assertEqual(self.criar(nova)["entregaMinor"], str(TAXA * 2))

    def test_a_taxa_mudou_entre_o_resumo_e_a_confirmacao(self) -> None:
        corpo = self.para_entregar()
        self.gravar("Kilamba", ident=self.zona, versao=1, preco=TAXA + 1)
        codigo, resposta = self.chamar("create-order", corpo)
        self.assertEqual((codigo, resposta["erro"], resposta["motivo"]), (409, "PRICE_CHANGED", "taxa_mudada"))
        self.assertEqual(self.recibos(), [])
        self.assert_nada_criado()

    def test_parcial_a_ligacao_morre_com_a_encomenda_escrita_e_nao_fica_nada(self) -> None:
        corpo = self.para_entregar()
        tranca = ligacao.ligar("admin")
        self.addCleanup(tranca.close)
        # A reserva do stock corre depois do INSERT da encomenda, e pára nesta linha.
        tranca.cursor().execute(
            "SELECT 1 FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s FOR UPDATE", (self.tenant, SKU))
        presas = ("SELECT pid FROM pg_stat_activity WHERE application_name = 'com' AND wait_event_type = 'Lock' "
                  "AND query LIKE '%%offer_terms%%'")
        with concurrent.futures.ThreadPoolExecutor(1) as fios:
            try:
                criacao = fios.submit(self.chamar, "create-order", corpo)

                def presa() -> bool:
                    self.cursor.execute(presas)
                    return self.cursor.fetchone() is not None

                self.assertTrue(esperar_por(presa, 20, 0.02))
                self.cursor.execute(f"SELECT pg_terminate_backend(pid) FROM ({presas}) AS p")
                codigo, _ = criacao.result(timeout=30)
            finally:
                tranca.rollback()
        self.assertGreaterEqual(codigo, 500)
        self.assert_nada_criado()

    def test_um_destino_escrito_casa_com_uma_nenhuma_ou_duas(self) -> None:
        self.gravar("Zango", municipio="Viana", bairros=("Zango 1", "Zango 3"))
        self.gravar("Viana centro", municipio="Viana", bairros=("Vila de Viana",))
        for destino, esperado in (("bairro do kilamba", "uma"), ("Zango 3, Viana", "uma"), ("Talatona", "nenhuma"),
                                  ("Viana", "varias")):
            with self.subTest(destino=destino):
                codigo, resposta = self.chamar("delivery-zones", {"destino": destino})
                self.assertEqual((codigo, resposta["valor"]["destino"]["resultado"]), (200, esperado))
        self.assertNotIn("kilamba", self.com.diagnostico().lower())

    def test_dez_activas_e_a_decima_primeira_recusada(self) -> None:
        for n in range(9):
            self.gravar(f"Zona {n}")
        codigo, resposta = self.chamar("save-delivery-zone", {
            "id": None, "versao": 0, "nome": "Zona 10", "provincia": "Luanda", "municipio": "Belas", "bairros": [],
            "preco_minor": "1", "currency": "AOA", "activa": True}, actor="dono")
        self.assertEqual((codigo, resposta["erro"]), (429, "LIMIT_EXCEEDED"))

    def test_o_levantamento_nao_muda(self) -> None:
        criada = self.criar(self.confirmacao())
        self.assertEqual((criada["entregaMinor"], criada["entregaZona"], criada["totalMinor"]), ("0", None, str(PRECO)))


if __name__ == "__main__":
    unittest.main()
