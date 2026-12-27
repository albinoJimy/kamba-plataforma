"""A morada de uma entrega, pelo COM contra a base real (KAM-395).

As linhas da «Ramificacao do fluxo» que sao da base e do COM. A conversa mede-se em
`services/agr/tests/test_entrega_ao_domicilio.py`, e o pin e o texto ao mesmo tempo em
`packages/core-ts/tests_bd/identity.bd.test.ts`.
"""

from __future__ import annotations

import concurrent.futures
import time
import unittest

import ligacao
from tests import factories
from tests_entrada import node
from tests_entrada.encomendas import PRECO, EncomendasDoCom, esperar_por
from tests_entrada.test_zonas_de_entrega import TAXA, TestZonasDeEntrega

REFERENCIA = "Rua Secreta 7, casa azul"


class TestMoradaDeEntrega(TestZonasDeEntrega):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        # As mesmas em todos os processos: outro `com` tem de abrir o que o primeiro cifrou.
        cls.chaves = getattr(cls, "chaves", None) or node.chaves_de_identidade()
        return super().lancar_com({
            "COM_MORADA_DE_ENTREGA": "1",
            "COM_PREPARACAO": "1",
            "KAMBA_IDENTIFICACAO_DO_CLIENTE": "ligada",
            "KAMBA_COM_IDENTITY_DB_URL": node.url_da_base("identity"),
            **cls.chaves,
            **segredos,
        })

    def guardar(self, esperado: int = 200, **campos) -> dict:
        codigo, resposta = self.chamar(
            "save-delivery-address", {"contact_id": self.contacto, "zona_id": self.zona, **campos})
        self.assertEqual(codigo, esperado, f"{resposta}{self.com.diagnostico()}")
        return resposta.get("valor", resposta)

    def para_entregar(self, zona: str | None = None) -> dict:
        """Os ensaios herdados das zonas correm todos com a morada, que passou a ser exigida."""
        corpo = super().para_entregar(zona)
        return {**corpo, "morada_id": self.guardar(zona_id=zona or self.zona, referencia=REFERENCIA)["morada_id"]}

    def moradas(self) -> list[tuple]:
        self.cursor.execute(
            "SELECT address_id::text, order_id::text FROM platform.delivery_addresses WHERE tenant_id = %s",
            (self.tenant,))
        return [tuple(x) for x in self.cursor.fetchall()]

    def assert_sem_a_morada_no_registo(self) -> None:
        for bocado in ("Secreta", "casa azul"):
            self.assertNotIn(bocado, self.com.diagnostico())

    def _por_confirmar(self, order_id: str) -> None:
        """Leva-a pelo caminho do grafo, sem o circuito do pagamento, que tem a sua suite."""
        self._passar(order_id, "criada", "aguarda_pagamento", "charge.issued")
        self._passar(order_id, "aguarda_pagamento", "pendente_confirmacao", "dono_declara")

    def _passar(self, order_id: str, de: str, para: str, causa: str) -> None:
        versao = {"aguarda_pagamento": 2}.get(para, 3)
        self.cursor.execute(
            "WITH mudada AS (UPDATE platform.orders_mirror SET estado = %s, version = %s "
            "                 WHERE tenant_id = %s AND id = %s RETURNING tenant_id, id) "
            "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, actor_kind) "
            "SELECT tenant_id, id, %s, %s, %s, %s, 'ops' FROM mudada",
            (para, versao, self.tenant, order_id, de, para, versao, causa))

    # --------------------------------------------------------------- ensaios

    def test_caminho_feliz_a_encomenda_leva_a_morada_cifrada_e_o_dono_le_a(self) -> None:
        corpo = self.para_entregar()
        criada = self.criar(corpo)
        self.assertEqual(criada["totalMinor"], str(PRECO + TAXA))
        self.assertEqual(self.moradas(), [(corpo["morada_id"], criada["orderId"])])
        self.cursor.execute(
            "SELECT referencia_enc FROM platform.delivery_addresses WHERE tenant_id = %s", (self.tenant,))
        self.assertNotIn(b"Secreta", bytes(self.cursor.fetchone()[0]))
        for tabela in ("events_outbox", "audit_log"):
            self.cursor.execute(
                f"SELECT count(*) FROM platform.{tabela} t WHERE tenant_id = %s AND t::text LIKE '%%Secreta%%'",
                (self.tenant,))
            self.assertEqual(self.cursor.fetchone()[0], 0, tabela)

        pedido = {"order_id": criada["orderId"]}
        codigo, vista = self.chamar("get-order", pedido, actor="dono")
        self.assertEqual((codigo, vista["valor"]["entrega"]), (200, {"zona": "Kilamba", "taxaMinor": str(TAXA)}))
        # Acabada de nascer, o dono ainda nao precisa dela.
        self.assertEqual(self.chamar("order-address", pedido, actor="dono")[0], 404)
        self._por_confirmar(criada["orderId"])
        codigo, lida = self.chamar("order-address", pedido, actor="dono")
        self.assertEqual(codigo, 200, f"{lida}{self.com.diagnostico()}")
        self.assertEqual((codigo, lida["valor"]), (
            200, {"orderId": criada["orderId"], "bairro": None, "referencia": REFERENCIA, "pin": None}))
        self.assertEqual(self.chamar("order-address", pedido)[0], 404)  # o Assistente nao a le
        self.cursor.execute(
            "SELECT count(*) FROM platform.audit_log WHERE tenant_id = %s AND action = 'order.address_view'",
            (self.tenant,))
        self.assertEqual(self.cursor.fetchone()[0], 1)
        # O mesmo toque outra vez devolve a mesma encomenda, com a morada ja usada.
        repetida = self.criar(corpo)
        self.assertEqual((repetida["orderId"], repetida["repeticao"]), (criada["orderId"], True))
        self.assert_sem_a_morada_no_registo()

    def _ve(self, order_id: str, com=None) -> tuple:
        """O que o dono le: a morada e o numero que o cliente deixou, ou o codigo da recusa."""
        lidos = []
        for rota, campo in (("order-address", lambda v: v["referencia"]),
                            ("order-contact", lambda v: v["dados"]["outroNumeroMascarado"])):
            codigo, r = self.chamar(rota, {"order_id": order_id}, com=com, actor="dono", ident="dono-1")
            lidos.append(campo(r["valor"]) if codigo == 200 else codigo)
        return tuple(lidos)

    A_VISTA = (REFERENCIA, "••• ••• 222")
    FECHADA = (404, 404)

    def _mudar_meio(self, order_id: str, meio: str) -> None:
        self.cursor.execute(
            "UPDATE platform.orders_mirror SET meio_pagamento = %s WHERE tenant_id = %s AND id = %s", (meio, self.tenant, order_id))

    def _por_pagar(self, meio: str) -> str:
        codigo, r = self.chamar("save-customer-detail", {
            "contact_id": self.contacto, "campo": "numero", "resposta": "dado", "valor": "999 111 222"})
        self.assertEqual(codigo, 200, f"{r}{self.com.diagnostico()}")
        encomenda = self.criar(self.para_entregar())["orderId"]
        self._mudar_meio(encomenda, meio)
        self._passar(encomenda, "criada", "aguarda_pagamento", "charge.issued")
        return encomenda

    def _preparar(self, order_id: str) -> None:
        codigo, r = self.chamar(
            "transition", {"order_id": order_id, "preparacao": "em_preparacao", "expected_version": 0}, actor="dono")
        self.assertEqual((codigo, r.get("valor", {}).get("feito")), (200, True), f"{r}{self.com.diagnostico()}")

    def test_em_dinheiro_na_entrega_ve_se_ao_comecar_a_preparar_e_deixa_de_se_ver_ao_fechar(self) -> None:
        """KAM-401, decisao do fundador de 2026-12-24."""
        encomenda = self._por_pagar("numerario_entrega")
        self.assertEqual(self._ve(encomenda), self.FECHADA)
        self._preparar(encomenda)
        self.assertEqual(self._ve(encomenda), self.A_VISTA, self.com.diagnostico())
        self.cursor.execute(
            "SELECT action, actor_type, actor_id FROM platform.audit_log WHERE tenant_id = %s AND entity_id = %s "
            "   AND action IN ('order.address_view', 'order.contact_view') ORDER BY action", (self.tenant, encomenda))
        self.assertEqual([tuple(x) for x in self.cursor.fetchall()], [
            ("order.address_view", "owner", "dono-1"), ("order.contact_view", "owner", "dono-1")])
        # O grafo so a cancela depois de expirar, e nem ai se volta a ver.
        self._passar(encomenda, "aguarda_pagamento", "expirada", "charge.expired")
        self.assertEqual(self._ve(encomenda), self.FECHADA)

    def test_mudar_para_transferencia_fecha_o_que_se_via(self) -> None:
        encomenda = self._por_pagar("numerario_entrega")
        self._preparar(encomenda)
        self.assertEqual(self._ve(encomenda), self.A_VISTA, self.com.diagnostico())
        self._mudar_meio(encomenda, "transferencia")
        self.assertEqual(self._ve(encomenda), self.FECHADA)

    def test_desligar_a_preparacao_fecha_o_que_se_via(self) -> None:
        encomenda = self._por_pagar("numerario_entrega")
        self._preparar(encomenda)
        self.assertEqual(self._ve(encomenda), self.A_VISTA, self.com.diagnostico())
        sem = self.lancar_com({**self.segredos, "COM_PREPARACAO": "0"})
        self.addCleanup(sem.parar)
        self.assertEqual(self._ve(encomenda, com=sem), self.FECHADA)
        self.assertNotIn("contactoAntesDePaga",
                         self.chamar("get-order", {"order_id": encomenda}, com=sem, actor="dono")[1]["valor"])

    def test_noutro_meio_preparar_nao_mostra_nada_antes_de_paga(self) -> None:
        encomenda = self._por_pagar("numerario_loja")
        self._preparar(encomenda)
        self.assertEqual(self._ve(encomenda), self.FECHADA)

    def test_validacao_pede_uma_coisa_de_cada_vez(self) -> None:
        zona = self.gravar("Zango", municipio="Viana", bairros=("Zango 1", "Zango 3"))["id"]
        self.assertEqual(self.guardar(zona_id=zona)["falta"], "bairro")
        aberta = self.guardar(zona_id=zona, referencia=REFERENCIA)
        self.assertEqual((aberta["falta"], aberta["tem_referencia"]), ("bairro", True))
        completa = self.guardar(zona_id=zona, morada_id=aberta["morada_id"], bairro="Zango 1")
        self.assertEqual((completa["falta"], completa["morada_id"]), (None, aberta["morada_id"]))
        self.assertEqual(self.guardar()["falta"], "referencia")
        self.assertEqual(self.guardar(referencia=" . ")["falta"], "referencia")

    def test_validacao_sem_morada_que_sirva_nao_ha_encomenda(self) -> None:
        corpo = super().para_entregar()
        incompleta = self.guardar()["morada_id"]
        outra_zona = self.gravar("Zango", municipio="Viana")["id"]
        for morada in (None, incompleta, "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a"):
            with self.subTest(morada=morada):
                codigo, resposta = self.chamar("create-order", {**corpo, "morada_id": morada})
                self.assertEqual((codigo, resposta["motivo"]), (400, "morada_em_falta"))
        # A de outra zona tem outro preco, e a de outro contacto e de outra pessoa.
        alheio = factories.contacto(self.cursor, self.tenant)
        for campos in ({"zona_id": outra_zona}, {"contact_id": alheio}):
            with self.subTest(campos=campos):
                morada = self.guardar(referencia=REFERENCIA, **campos)["morada_id"]
                codigo, resposta = self.chamar("create-order", {**corpo, "morada_id": morada})
                self.assertEqual((codigo, resposta["motivo"]), (400, "morada_em_falta"))
        self.assert_nada_criado()

    def test_validacao_um_bairro_de_outra_zona_diz_qual_e(self) -> None:
        self.gravar("Zango", municipio="Viana", bairros=("Zango 1",), preco=TAXA * 3)
        recusa = self.guardar(400, bairro="Zango 1")
        self.assertEqual((recusa["motivo"], recusa["zona"]["nome"]), ("bairro_de_outra_zona", "Zango"))
        self.assertEqual(self.moradas(), [])

    def test_timeout_uma_morada_vencida_nao_serve_e_pede_se_outra(self) -> None:
        corpo = self.para_entregar()
        self.cursor.execute(
            "UPDATE platform.delivery_addresses SET expira_at = now() - interval '1 minute' WHERE tenant_id = %s",
            (self.tenant,))
        codigo, resposta = self.chamar("create-order", corpo)
        self.assertEqual((codigo, resposta["motivo"]), (400, "morada_em_falta"))
        self.guardar(404, morada_id=corpo["morada_id"], referencia=REFERENCIA)
        nova = self.guardar(referencia=REFERENCIA)["morada_id"]
        self.criar({**corpo, "morada_id": nova})

    def test_validacao_sem_o_bairro_que_a_zona_pede_nao_nasce(self) -> None:
        zona = self.gravar("Zango", municipio="Viana", bairros=("Zango 1", "Zango 3"))["id"]
        corpo = self.para_entregar(zona)
        codigo, resposta = self.chamar("create-order", corpo)
        self.assertEqual((codigo, resposta["motivo"]), (400, "morada_em_falta"))
        self.guardar(zona_id=zona, morada_id=corpo["morada_id"], bairro="Zango 3")
        self.criar(corpo)

    def _com_a_morada_presa(self, corpo: dict, *, antes_de_soltar) -> tuple[int, dict]:
        """Confirma com a linha da morada trancada: a encomenda ja nasceu, e falta prende-la."""
        tranca = ligacao.ligar("admin")
        self.addCleanup(tranca.close)
        cursor = tranca.cursor()
        cursor.execute("SELECT 1 FROM platform.delivery_addresses WHERE tenant_id = %s FOR UPDATE", (self.tenant,))

        def a_espera(aplicacao: str):
            self.cursor.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE application_name = %s AND wait_event_type = 'Lock'",
                (aplicacao,))
            return self.cursor.fetchone()[0] == 1

        with concurrent.futures.ThreadPoolExecutor(2) as fios:
            try:
                criacao = fios.submit(self.chamar, "create-order", corpo)
                self.assertTrue(esperar_por(lambda: a_espera("com"), 20, 0.02))
                antes_de_soltar(fios, cursor, a_espera)
                tranca.commit()
            finally:
                tranca.rollback()
            return criacao.result(timeout=30)

    def test_concorrente_confirmar_e_escrever_mais_nao_esperam_um_pelo_outro(self) -> None:
        """Quem recolhe tranca o contacto e depois a morada: a encomenda tem de ir pela mesma ordem."""
        corpo = self.para_entregar()
        escritas = []

        def escreve(fios, _cursor, a_espera) -> None:
            escritas.append(fios.submit(self.chamar, "save-delivery-address", {
                "contact_id": self.contacto, "zona_id": self.zona, "morada_id": corpo["morada_id"],
                "referencia": "portao verde"}))
            self.assertTrue(esperar_por(lambda: a_espera("com:identidade"), 20, 0.02))

        codigo, criada = self._com_a_morada_presa(corpo, antes_de_soltar=escreve)
        self.assertEqual(codigo, 200, f"{criada}{self.com.diagnostico()}")
        # A morada ja deu encomenda: quem chama abre outra.
        self.assertEqual(escritas[0].result(timeout=30)[0], 404)
        self.assertEqual(self.moradas(), [(corpo["morada_id"], criada["valor"]["orderId"])])

    def test_concorrente_a_morada_larga_se_com_a_encomenda_a_nascer(self) -> None:
        """Mudou de zona noutra mensagem: a encomenda desfaz-se, e o mesmo carrinho segue com a nova."""
        corpo = self.para_entregar()
        codigo, resposta = self._com_a_morada_presa(
            corpo, antes_de_soltar=lambda _f, cursor, _e: cursor.execute(
                "DELETE FROM platform.delivery_addresses WHERE tenant_id = %s", (self.tenant,)))
        self.assertEqual((codigo, resposta["motivo"]), (400, "morada_em_falta"), self.com.diagnostico())
        self.assertEqual(self.recibos(), ["falhada"])
        self.assert_nada_criado()
        self.criar({**corpo, "morada_id": self.guardar(referencia=REFERENCIA)["morada_id"]})

    def test_transitoria_a_base_presa_nao_guarda_nem_avanca(self) -> None:
        tranca = ligacao.ligar("admin")
        self.addCleanup(tranca.close)
        tranca.cursor().execute("LOCK TABLE platform.delivery_addresses IN ACCESS EXCLUSIVE MODE")
        try:
            codigo, resposta = self.chamar(
                "save-delivery-address",
                {"contact_id": self.contacto, "zona_id": self.zona, "referencia": REFERENCIA})
        finally:
            tranca.rollback()
        self.assertGreaterEqual(codigo, 500, resposta)
        self.assertEqual(self.moradas(), [])
        self.assert_sem_a_morada_no_registo()
        self.guardar(referencia=REFERENCIA)

    def test_parcial_muda_para_levantamento_e_a_morada_fica_por_usar(self) -> None:
        morada = self.guardar(referencia=REFERENCIA)["morada_id"]
        criada = self.criar(self.confirmacao())
        self.assertEqual(criada["entregaMinor"], "0")
        self.cursor.execute(
            "SELECT order_id IS NULL, expira_at BETWEEN now() AND now() + interval '2 days' "
            "  FROM platform.delivery_addresses WHERE tenant_id = %s AND address_id = %s", (self.tenant, morada))
        self.assertEqual(tuple(self.cursor.fetchone()), (True, True))

    def test_a_proposta_diz_o_que_a_loja_oferece(self) -> None:
        base = self.confirmacao()
        rascunho = {c: base[c] for c in ("contact_id", "draft_id", "draft_version", "entrega_modo", "linhas")}
        _, sem_pedir = self.chamar("propose-cart", rascunho)
        self.assertNotIn("opcoes_de_entrega", sem_pedir["valor"])
        _, com = self.chamar("propose-cart", {**rascunho, "com_opcoes_de_entrega": True})
        opcoes = com["valor"]["opcoes_de_entrega"]
        self.assertEqual(opcoes["modalidades"], ["levantamento", "entrega"])
        self.assertEqual([(z["nome"], z["precoMinor"]) for z in opcoes["zonas"]], [("Kilamba", str(TAXA))])
        _, falta = self.chamar(
            "propose-cart", {**rascunho, "entrega_modo": "entrega", "com_opcoes_de_entrega": True})
        self.assertEqual(falta["valor"]["opcoes_de_entrega"]["motivo"], "zona_em_falta")
        self.gravar("Kilamba", ident=self.zona, versao=1, activa=False)
        _, so = self.chamar("propose-cart", {**rascunho, "com_opcoes_de_entrega": True})
        self.assertEqual(so["valor"]["opcoes_de_entrega"], {"modalidades": ["levantamento"], "zonas": [], "motivo": None})


class TestMoradaComPontos(EncomendasDoCom):
    """O COM com as moradas e os pontos do KAM-397, como em `staging`."""

    gravar_zona = TestZonasDeEntrega.gravar

    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({
            "COM_MORADA_DE_ENTREGA": "1",
            "COM_ZONAS_DE_ENTREGA": "1",
            "COM_PONTOS_DE_LEVANTAMENTO": "1",
            "KAMBA_COM_IDENTITY_DB_URL": node.url_da_base("identity"),
            **node.chaves_de_identidade(),
            **segredos,
        })

    def test_timeout_os_pontos_presos_leem_se_uma_so_vez(self) -> None:
        """A segunda leitura presa somava outro segundo, e a proposta passava o prazo do Vendedor."""
        self.gravar_zona("Kilamba")
        base = self.confirmacao()
        rascunho = {c: base[c] for c in ("contact_id", "draft_id", "draft_version", "entrega_modo", "linhas")}
        tranca = ligacao.ligar("admin")
        self.addCleanup(tranca.close)
        tranca.cursor().execute("LOCK TABLE platform.pickup_points IN ACCESS EXCLUSIVE MODE")
        try:
            antes = time.monotonic()
            codigo, lida = self.chamar("propose-cart", {**rascunho, "com_ponto": True, "com_opcoes_de_entrega": True})
            demorou = time.monotonic() - antes
        finally:
            tranca.rollback()
        self.assertEqual(codigo, 200, f"{lida}{self.com.diagnostico()}")
        self.assertEqual(lida["valor"]["opcoes_de_entrega"]["modalidades"], ["levantamento", "entrega"])
        self.assertEqual(lida["valor"]["levantamento"]["motivo"], "prazo")
        self.assertTrue(0.9 < demorou < 1.9, f"o prazo e de um segundo, e demorou {demorou:.2f}")


    def test_sem_ponto_com_o_carrinho_a_loja_continua_a_dar_a_levantar(self) -> None:
        """KAM-391: tirar o levantamento das modalidades fazia o cliente ouvir que a loja so entrega."""
        self.gravar_zona("Kilamba")
        base = self.confirmacao()
        rascunho = {c: base[c] for c in ("contact_id", "draft_id", "draft_version", "entrega_modo", "linhas")}
        codigo, lida = self.chamar("save-pickup-point", {
            "id": None, "versao": 0, "nome": "Maianga", "endereco": "Rua de ensaio", "contacto_publico": None,
            "horario": ["08:00-18:00"] * 7, "preparacao_min": 0, "activo": True}, actor="dono")
        self.assertEqual(codigo, 200, lida)
        self.cursor.execute(
            "INSERT INTO platform.stock_points (tenant_id, nome, actor_type, actor_id) "
            "VALUES (%s, 'Armazem', 'owner', 'dono-1'), (%s, 'Outro', 'owner', 'dono-1')", (self.tenant, self.tenant))
        self.cursor.execute(
            "SELECT count(*) FROM (SELECT set_config('app.tenant_id', %s, false)) c, platform.stock_repartir(%s, "
            "ARRAY(SELECT id FROM platform.stock_points WHERE tenant_id = %s::uuid AND nome = 'Armazem'), '{9}'::bigint[])",
            (self.tenant, rascunho["linhas"][0]["sku"], self.tenant))
        _, lida = self.chamar("propose-cart", {**rascunho, "com_ponto": True, "com_opcoes_de_entrega": True})
        self.assertEqual(lida["valor"]["opcoes_de_entrega"]["modalidades"], ["levantamento", "entrega"])
        self.assertEqual(lida["valor"]["levantamento"], {"motivo": "ponto_sem_stock", "pontos": []})


# A base herda-se para correr os ensaios das zonas **com a morada ligada**; no modulo dela correm sem.
del TestZonasDeEntrega

if __name__ == "__main__":
    unittest.main()
