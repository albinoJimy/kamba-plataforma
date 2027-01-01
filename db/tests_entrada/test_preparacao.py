"""A preparacao da encomenda com os processos de producao (KAM-406).

As linhas da «Ramificacao do fluxo» do ticket que a base e o COM decidem, com a base, a
fila, o COM (`server.ts`) e o consumidor de pagamentos (`consumidor.ts`). O que o cliente
ouve mede-se na suite do AGR; o que so a base recusa, em `db/tests/test_preparacao_schema.py`.

Quem emite os `payment.*` e o ensaio, pela razao do `test_circuito_da_paga`.
"""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import unittest
import uuid

import ligacao
from tests import factories
from tests_entrada.encomendas import PRECO, SEGREDO, SKU, EncomendasDoCom
from tests_entrada.test_entrada import esperar_por
from tests_entrada.test_produtor import CONSUMER, PUBLICACAO, ComConsumidorDePagamentos

LIGADA = {"COM_PREPARACAO": "1"}
OUTRO = "OLEO-1"


class TestPreparacao(ComConsumidorDePagamentos):
    AMBIENTE_DO_CONSUMIDOR = LIGADA
    lancar_com = classmethod(EncomendasDoCom.lancar_com.__func__)
    nova_loja = EncomendasDoCom.nova_loja
    chamar = EncomendasDoCom.chamar

    @classmethod
    def _arrancar_processos(cls) -> None:
        super()._arrancar_processos()
        cls.com = cls.lancar_com({
            "KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO, "KAMBA_DEFINICOES_DA_LOJA": "ligada", **LIGADA})

    def setUp(self) -> None:
        super().setUp()
        self.nova_loja()
        self.cursor.execute(
            "UPDATE platform.offer_terms SET stock_quantidade = 50 WHERE tenant_id = %s AND sku = %s", (self.tenant, SKU))
        self.cursor.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, stock_modo, "
            "  stock_quantidade, estado) VALUES (%s, %s, 'Oleo 1 l', 'fixo', 100, 'garantido', 50, 'publicado')",
            (self.tenant, OUTRO))

    # ------------------------------------------------------------- passos

    def espera(self, condicao, mensagem: str, prazo: float = PUBLICACAO) -> None:
        self.assertTrue(esperar_por(condicao, prazo), f"{mensagem}{self._registos()}")

    def emitir(self, encomenda: str, tipo: str, **payload) -> None:
        self.cursor.execute(
            "SELECT platform.evt_emitir(%s, 1::smallint, %s::uuid, 'order', %s, %s::jsonb, p_produtor => 'ensaio')",
            (tipo, self.tenant, encomenda, json.dumps({"order_id": encomenda, **payload})))

    def a_espera(self, linhas: list[dict] | None = None, meio: str | None = None) -> str:
        """Uma encomenda a espera do pagamento."""
        corpo = {
            "contact_id": self.contacto, "draft_id": f"d-{uuid.uuid4().hex[:12]}", "draft_version": 1,
            "entrega_modo": "levantamento", "linhas": linhas or [{"sku": SKU, "qty": 1}],
        }
        proposta = self.valor("propose-cart", corpo, actor="agente")
        total = int(proposta["total_minor"])
        encomenda = str(self.valor(
            "create-order", {**corpo, "cart_id": proposta["cart_id"], "total_esperado_minor": proposta["total_minor"]},
            actor="agente")["orderId"])
        self.total = total
        fim = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)
        self.emitir(encomenda, "payment.reference_issued", provider="proxypay", referencia="000000406",
                    expira_at=fim.strftime("%Y-%m-%dT%H:%M:%SZ"), valor_minor=total, currency="AOA")
        self.espera(lambda: self.estado(encomenda) == "aguarda_pagamento", "a referencia nao foi aplicada")
        if meio is not None:
            self.cursor.execute("UPDATE platform.orders_mirror SET meio_pagamento = %s WHERE id = %s", (meio, encomenda))
        return encomenda

    def pagar(self, encomenda: str) -> None:
        factories.pagamento_confirmado(self.cursor, self.tenant, encomenda, "manual")
        self.emitir(encomenda, "payment.manual_confirmed", valor_minor=self.total, currency="AOA",
                    autenticacao={"authn_method": "manual", "authn_ok": True})

    def paga(self, linhas: list[dict] | None = None) -> str:
        encomenda = self.a_espera(linhas)
        self.pagar(encomenda)
        self.espera(lambda: self.estado(encomenda) == "paga", "o pagamento nao foi aplicado")
        return encomenda

    def valor(self, rota: str, corpo: dict | None = None, actor: str = "dono"):
        codigo, resposta = self.chamar(rota, corpo or {}, actor=actor)
        self.assertEqual(codigo, 200, f"{resposta}{self.com.diagnostico()}")
        return resposta["valor"]

    def passo(self, encomenda: str, para: str, version: int, actor: str = "dono") -> tuple[int, dict]:
        return self.chamar("transition", {"order_id": encomenda, "preparacao": para, "expected_version": version}, actor=actor)

    def pronta(self, encomenda: str) -> None:
        for para, version in (("em_conferencia", 1), ("pronta", 2)):
            codigo, r = self.passo(encomenda, para, version)
            self.assertEqual((codigo, r["valor"]["feito"]), (200, True), r)

    def definir(self, chave: str, valor: object) -> None:
        self.valor("update-store-setting", {"chave": f"encomendas.{chave}", "valor": valor, "versao": 0})

    def falta(self, encomenda: str, *linhas: tuple[str, int]) -> dict:
        return self.valor("report-missing-item", {
            "order_id": encomenda, "linhas": [{"sku": s, "qty": q} for s, q in linhas]})

    def escolher(self, falta_id: str, saida: str, contacto: str | None = None) -> dict:
        return self.valor("resolve-missing-item", {
            "falta_id": falta_id, "contact_id": contacto or self.contacto, "saida": saida}, actor="agente")

    # ------------------------------------------------------------- leituras

    def estado(self, encomenda: str) -> str:
        self.cursor.execute("SELECT estado FROM platform.orders_mirror WHERE id = %s", (encomenda,))
        return str(self.cursor.fetchone()[0])

    def preparacao(self, encomenda: str) -> tuple | None:
        self.cursor.execute(
            "SELECT estado, version FROM platform.order_preparations WHERE tenant_id = %s AND order_id = %s",
            (self.tenant, encomenda))
        linha = self.cursor.fetchone()
        return None if linha is None else (str(linha[0]), int(linha[1]))

    def registo(self, encomenda: str) -> list[tuple]:
        self.cursor.execute(
            "SELECT de, para, causa, actor_kind, actor_id FROM platform.order_preparation_log "
            " WHERE tenant_id = %s AND order_id = %s ORDER BY version", (self.tenant, encomenda))
        return [tuple(x) for x in self.cursor.fetchall()]

    def eventos(self, tipo: str) -> list[dict]:
        self.cursor.execute(
            "SELECT envelope->'payload' FROM platform.events_outbox WHERE tenant_id = %s AND tipo = %s ORDER BY id",
            (self.tenant, tipo))
        return [x[0] for x in self.cursor.fetchall()]

    def guardado(self, encomenda: str, tipo: str, estado: str) -> None:
        """Um aviso ao cliente que o AGR guardou (KAM-475)."""
        self.cursor.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id) VALUES (%s, %s, %s) RETURNING id",
            (self.tenant, self.contacto, factories.canal(self.cursor, self.tenant)))
        self.cursor.execute(
            "INSERT INTO platform.held_notices (tenant_id, consumer, event_id, destinatario, tipo, order_id, contact_id, "
            "  conversation_id, estado, motivo) "
            "VALUES (%s, 'agr_vendedor', gen_random_uuid(), 'cliente', %s, %s, %s, %s, %s, 'modo_humano')",
            (self.tenant, tipo, encomenda, self.contacto, self.cursor.fetchone()[0], estado))

    def mudar_aviso(self, sql: str, encomenda: str) -> None:
        self.cursor.execute(sql, (encomenda,))

    def da_loja(self, encomenda: str) -> dict:
        return next(e for e in self.valor("preparations")["encomendas"] if e["orderId"] == encomenda)

    def do_cliente(self, encomenda: str) -> dict:
        return self.valor("order-payment-reference", {"order_id": encomenda}, actor="agente")

    # ------------------------------------------------------------- 1. feliz

    def test_feliz_paga_prepara_confere_e_fica_pronta_com_quem_deu_cada_passo(self) -> None:
        encomenda = self.paga()
        self.assertEqual(self.preparacao(encomenda), ("em_preparacao", 1))
        vista = self.da_loja(encomenda)
        self.assertEqual((vista["estado"], vista["preparacao"]["estado"], vista["preparacao"]["atrasada"]),
                         ("paga", "em_preparacao", False))
        self.assertEqual([(l["nome"], l["qty"]) for l in vista["linhas"]], [("Arroz 5 kg", 1)])
        self.pronta(encomenda)
        self.assertEqual(self.registo(encomenda), [
            (None, "em_preparacao", "pagamento", "sistema", CONSUMER),
            ("em_preparacao", "em_conferencia", "loja", "dono", "agr-ensaio"),
            ("em_conferencia", "pronta", "loja", "dono", "agr-ensaio"),
        ])
        self.assertEqual([(e["preparacao"], e["causa"]) for e in self.eventos("order.preparation_changed")],
                         [("em_preparacao", "pagamento"), ("em_conferencia", "loja"), ("pronta", "loja")])
        # O estado da encomenda nao mudou com a preparacao, e a conversa ve os dois.
        lida = self.do_cliente(encomenda)
        self.assertEqual((lida["estado"], lida["preparacao"]["estado"]), ("paga", "pronta"))
        self.assertEqual(self.valor("get-order", {"order_id": encomenda}, actor="agente")["preparacao"], "pronta")

    # ----------------------------------------------------- 2. fora de ordem

    def test_um_passo_fora_de_ordem_recusa_se_com_o_estado(self) -> None:
        encomenda = self.paga()
        codigo, r = self.passo(encomenda, "pronta", 1)
        self.assertEqual((codigo, r["valor"]), (200, {"feito": False, "motivo": "conferencia_em_falta"}))
        self.assertEqual(self.passo(encomenda, "em_preparacao", 1)[1]["valor"]["motivo"], "passo_errado")
        codigo, r = self.passo(encomenda, "em_conferencia", 7)
        self.assertEqual((codigo, r["tipo"], r["valor"]["estado"], r["valor"]["version"]), (409, "conflito", "em_preparacao", 1))
        self.pronta(encomenda)
        self.assertEqual(self.passo(encomenda, "em_conferencia", 3)[1]["valor"]["motivo"], "passo_errado")
        self.assertEqual(self.passo(encomenda, "em_conferencia", 3, actor="agente")[0], 400)
        self.assertEqual(self.passo(str(uuid.uuid4()), "em_conferencia", 1)[0], 404)
        # As duas maquinas nao se misturam no mesmo pedido.
        codigo, _ = self.chamar("transition", {
            "order_id": encomenda, "preparacao": "pronta", "para": "cancelada", "expected_version": 1, "causa": "x"}, actor="dono")
        self.assertEqual(codigo, 400)
        self.assertEqual(len(self.registo(encomenda)), 3)

    def test_a_loja_salta_a_conferencia_por_definicao(self) -> None:
        self.definir("conferencia", False)
        encomenda = self.paga()
        self.assertTrue(self.passo(encomenda, "pronta", 1)[1]["valor"]["feito"])
        self.assertEqual(self.preparacao(encomenda), ("pronta", 2))

    # ----------------------------------------------------------- 3. timeout

    def test_passado_o_prazo_da_loja_o_painel_avisa_e_nada_muda(self) -> None:
        self.definir("preparacao_prazo_h", 2)
        encomenda = self.paga()
        self.cursor.execute(
            "SELECT round(extract(epoch FROM prazo_at - criada_at) / 3600) FROM platform.order_preparations "
            " WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual(int(self.cursor.fetchone()[0]), 2)
        self.cursor.execute(
            "UPDATE platform.order_preparations SET prazo_at = now() - interval '1 minute', version = version + 1, "
            "estado = 'em_conferencia' WHERE tenant_id = %s", (self.tenant,))
        self.assertTrue(self.da_loja(encomenda)["preparacao"]["atrasada"])
        self.assertTrue(self.passo(encomenda, "pronta", 2)[1]["valor"]["feito"])
        self.assertFalse(self.da_loja(encomenda)["preparacao"]["atrasada"])

    # ------------------------------------------------------- 4. numerario

    def test_numerario_prepara_se_por_pagar_e_o_pagamento_deixa_a_pronta(self) -> None:
        encomenda = self.a_espera(meio="numerario_loja")
        self.assertIsNone(self.preparacao(encomenda))
        self.assertTrue(self.passo(encomenda, "em_preparacao", 0)[1]["valor"]["feito"])
        self.pronta(encomenda)
        self.assertEqual(self.estado(encomenda), "aguarda_pagamento")
        vista = self.da_loja(encomenda)
        self.assertEqual((vista["estado"], vista["preparacao"]["estado"], vista["meioPagamento"]),
                         ("aguarda_pagamento", "pronta", "numerario_loja"))
        self.pagar(encomenda)
        self.espera(lambda: self.estado(encomenda) == "paga", "o pagamento nao foi aplicado")
        self.assertEqual(self.preparacao(encomenda), ("pronta", 3))
        self.assertEqual(len(self.eventos("order.preparation_changed")), 3)

    def test_por_pagar_fora_do_numerario_nao_entra_em_preparacao(self) -> None:
        for meio in (None, "transferencia"):
            with self.subTest(meio=meio):
                encomenda = self.a_espera(meio=meio)
                self.assertEqual(self.passo(encomenda, "em_preparacao", 0)[1]["valor"],
                                 {"feito": False, "motivo": "encomenda_nao_prepara"})
                self.assertIsNone(self.preparacao(encomenda))
        self.assertEqual(self.valor("preparations")["encomendas"], [])

    # ------------------------------------------------------- 5. repetido

    def test_um_pagamento_repetido_nao_muda_a_preparacao(self) -> None:
        encomenda = self.paga()
        self.pronta(encomenda)
        self.pagar(encomenda)
        self.espera(lambda: len(self.eventos("order.exception")) == 1, "o segundo pagamento nao foi tratado")
        self.assertEqual(self.preparacao(encomenda), ("pronta", 3))
        self.assertEqual(len(self.eventos("order.paid")), 1)

    # ------------------------------------------------------- 6. concorrente

    def test_concorrente_dois_operadores_o_segundo_recebe_o_estado_novo(self) -> None:
        encomenda = self.paga()
        with concurrent.futures.ThreadPoolExecutor(2) as fios:
            respostas = list(fios.map(lambda _: self.passo(encomenda, "em_conferencia", 1), range(2)))
        self.assertEqual(sorted(c for c, _ in respostas), [200, 409])
        perdeu = next(r for c, r in respostas if c == 409)
        self.assertEqual((perdeu["valor"]["estado"], perdeu["valor"]["version"]), ("em_conferencia", 2))
        self.assertEqual(len(self.registo(encomenda)), 2)

    def test_concorrente_comecar_a_mao_e_pagar_ao_mesmo_tempo_comeca_uma_vez(self) -> None:
        encomenda = self.a_espera(meio="numerario_loja")
        self.pagar(encomenda)
        codigo = self.passo(encomenda, "em_preparacao", 0)[0]
        self.assertIn(codigo, (200, 409))
        self.espera(lambda: self.estado(encomenda) == "paga", "o pagamento nao foi aplicado")
        self.assertEqual((self.preparacao(encomenda), len(self.registo(encomenda))), (("em_preparacao", 1), 1))

    def test_concorrente_pronta_espera_pelo_pagamento_a_meio(self) -> None:
        """A tranca da encomenda e a primeira: com o pagamento a meio, «pronta» espera e depois passa."""
        self.definir("conferencia", False)
        encomenda = self.a_espera(meio="numerario_loja")
        self.assertTrue(self.passo(encomenda, "em_preparacao", 0)[1]["valor"]["feito"])
        outra = ligacao.ligar("admin")
        self.addCleanup(outra.close)
        c = outra.cursor()
        c.execute("SELECT 1 FROM platform.orders_mirror WHERE id = %s FOR UPDATE", (encomenda,))
        with concurrent.futures.ThreadPoolExecutor(1) as fios:
            passo = fios.submit(self.passo, encomenda, "pronta", 1)
            self.assertTrue(esperar_por(self._alguem_espera, 10), "o passo nao pediu a tranca da encomenda")
            self.assertFalse(passo.done())
            outra.rollback()
            self.assertTrue(passo.result(30)[1]["valor"]["feito"])

    def test_concorrente_o_pagamento_espera_pelo_passo_e_deixa_a_pronta(self) -> None:
        """Ao contrario: com «pronta» a meio, o pagamento espera pela encomenda e nao mexe na preparacao."""
        encomenda = self.a_espera(meio="numerario_loja")
        self.passo(encomenda, "em_preparacao", 0)
        outra = ligacao.ligar("admin")
        self.addCleanup(outra.close)
        c = outra.cursor()
        c.execute("SELECT 1 FROM platform.orders_mirror WHERE id = %s FOR SHARE", (encomenda,))
        self.pagar(encomenda)
        self.espera(lambda: self._alguem_espera("%orders_mirror%"), "o pagamento nao pediu a tranca da encomenda")
        self.pronta(encomenda)
        self.assertEqual(self.estado(encomenda), "aguarda_pagamento")
        outra.rollback()
        self.espera(lambda: self.estado(encomenda) == "paga", "o pagamento nao foi aplicado")
        self.assertEqual((self.preparacao(encomenda), len(self.registo(encomenda))), (("pronta", 3), 3))

    def _alguem_espera(self, trecho: str = "%orders_mirror%FOR SHARE%") -> bool:
        self.cursor.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND query LIKE %s", (trecho,))
        return int(self.cursor.fetchone()[0]) > 0

    # ------------------------------------------------------- 7. parcial

    def test_parcial_sem_o_evento_o_passo_nao_fica(self) -> None:
        encomenda = self.paga()
        nome = f"kam406_{uuid.uuid4().hex[:12]}"
        self.cursor.execute(
            f"CREATE FUNCTION platform.{nome}() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN RAISE EXCEPTION 'paragem a meio (ensaio do KAM-406)'; END $$")
        self.cursor.execute(
            f"CREATE TRIGGER {nome} BEFORE INSERT ON platform.events_outbox FOR EACH ROW "
            f"WHEN (NEW.tenant_id = '{self.tenant}'::uuid) EXECUTE FUNCTION platform.{nome}()")
        try:
            self.assertGreaterEqual(self.passo(encomenda, "em_conferencia", 1)[0], 500)
        finally:
            self.cursor.execute(f"DROP TRIGGER {nome} ON platform.events_outbox")
            self.cursor.execute(f"DROP FUNCTION platform.{nome}()")
        self.assertEqual((self.preparacao(encomenda), len(self.registo(encomenda))), (("em_preparacao", 1), 1))
        self.assertTrue(self.passo(encomenda, "em_conferencia", 1)[1]["valor"]["feito"])

    def test_parcial_uma_preparacao_que_falha_nao_desfaz_o_pagamento(self) -> None:
        nome = f"kam406_{uuid.uuid4().hex[:12]}"
        self.cursor.execute(
            f"CREATE FUNCTION platform.{nome}() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN RAISE EXCEPTION 'avaria da preparacao (ensaio do KAM-406)'; END $$")
        self.cursor.execute(
            f"CREATE TRIGGER {nome} BEFORE INSERT ON platform.order_preparations FOR EACH ROW "
            f"WHEN (NEW.tenant_id = '{self.tenant}'::uuid) EXECUTE FUNCTION platform.{nome}()")
        try:
            encomenda = self.paga()
        finally:
            self.cursor.execute(f"DROP TRIGGER {nome} ON platform.order_preparations")
            self.cursor.execute(f"DROP FUNCTION platform.{nome}()")
        self.assertEqual((len(self.eventos("order.paid")), self.preparacao(encomenda)), (1, None))
        # Fica por comecar na lista, e a loja comeca-a a mao.
        self.assertIsNone(self.da_loja(encomenda)["preparacao"])
        self.assertTrue(self.passo(encomenda, "em_preparacao", 0)[1]["valor"]["feito"])

    # ---------------------------------------------------- 8. artigo em falta

    def test_falta_o_cliente_so_ve_as_saidas_que_a_loja_activou(self) -> None:
        encomenda = self.paga([{"sku": SKU, "qty": 2}, {"sku": OUTRO, "qty": 1}])
        r = self.falta(encomenda, (SKU, 1))
        self.assertTrue(r["feito"], r)
        (evento,) = self.eventos("order.exception")
        self.assertEqual(evento, {"order_id": encomenda, "excepcao": "artigo_em_falta", "falta_id": r["faltaId"]})
        lida = self.do_cliente(encomenda)["preparacao"]["falta"]
        self.assertEqual((lida["saidas"], [(l["sku"], l["qty"]) for l in lida["linhas"]]), ([], [(SKU, 1)]))
        # KAM-633: o painel le o mesmo, para nao dizer que o cliente «ainda nao decidiu».
        self.assertEqual(self.da_loja(encomenda)["falta"]["saidas"], [])
        # Nenhuma activa: o toque num botao que nao se ofereceu nao se cumpre.
        self.assertEqual(self.escolher(r["faltaId"], "seguir_sem_ele")["motivo"], "saida_indisponivel")
        self.definir("falta_seguir", True)
        self.assertEqual(self.do_cliente(encomenda)["preparacao"]["falta"]["saidas"], ["seguir_sem_ele"])
        self.definir("falta_reembolso", True)
        self.assertEqual(self.do_cliente(encomenda)["preparacao"]["falta"]["saidas"], ["seguir_sem_ele", "pedir_reembolso"])
        self.assertEqual(self.da_loja(encomenda)["falta"]["saidas"], ["seguir_sem_ele", "pedir_reembolso"])
        self.assertEqual(self.valor("preparations", {})["saidasActivas"], ["seguir_sem_ele", "pedir_reembolso"])
        # Com a falta por resolver a encomenda nao fica pronta, nem se regista outra.
        self.assertTrue(self.passo(encomenda, "em_conferencia", 1)[1]["valor"]["feito"])
        self.assertEqual(self.passo(encomenda, "pronta", 2)[1]["valor"]["motivo"], "artigo_em_falta")
        self.assertEqual(self.falta(encomenda, (OUTRO, 1))["motivo"], "falta_por_resolver")

    def test_falta_seguir_sem_ele_resolve_uma_vez_e_deixa_a_diferenca_a_vista(self) -> None:
        self.definir("falta_seguir", True)
        encomenda = self.paga([{"sku": SKU, "qty": 2}, {"sku": OUTRO, "qty": 1}])
        falta = self.falta(encomenda, (SKU, 1))["faltaId"]
        with concurrent.futures.ThreadPoolExecutor(2) as fios:
            toques = list(fios.map(lambda _: self.escolher(falta, "seguir_sem_ele"), range(2)))
        self.assertEqual([t["feito"] for t in toques], [True, True])
        self.assertEqual(self.escolher(falta, "pedir_reembolso")["motivo"], "falta_ja_resolvida")
        self.pronta(encomenda)
        self.assertEqual(int(self.da_loja(encomenda)["porDevolverMinor"]), PRECO)
        vista = self.da_loja(encomenda)
        self.assertEqual([(l["sku"], l["qty"]) for l in vista["linhas"]], [(SKU, 1), (OUTRO, 1)])
        self.assertEqual([(l["sku"], l["qty"]) for l in vista["semEle"]], [(SKU, 1)])
        # A loja so marca o valor que viu.
        devolver = {"order_id": encomenda, "valor_minor": str(PRECO - 1)}
        self.assertEqual(self.valor("resolve-missing-item", devolver), {"feito": False, "motivo": "diferenca_mudou"})
        devolver["valor_minor"] = str(PRECO)
        for _ in range(2):
            self.assertEqual(self.valor("resolve-missing-item", devolver), {"feito": True})
        vista = self.da_loja(encomenda)
        self.assertEqual((int(vista["porDevolverMinor"]), int(vista["devolvidoMinor"])), (0, PRECO))

    def test_falta_nao_se_diz_mais_do_que_o_que_resta(self) -> None:
        self.definir("falta_seguir", True)
        encomenda = self.paga([{"sku": SKU, "qty": 2}])
        for linhas in (((SKU, 3),), (("OUTRA", 1),), ((SKU, 1), (SKU, 1)), ((SKU, 0),), ()):
            with self.subTest(linhas=linhas):
                self.assertEqual(self.falta(encomenda, *linhas)["motivo"], "linhas_erradas")
        primeira = self.falta(encomenda, (SKU, 1))["faltaId"]
        self.assertTrue(self.escolher(primeira, "seguir_sem_ele")["feito"])
        self.assertEqual(self.falta(encomenda, (SKU, 2))["motivo"], "linhas_erradas")
        # Falta tudo o que resta: ja nao ha por onde seguir.
        self.assertTrue(self.falta(encomenda, (SKU, 1))["feito"])
        self.assertEqual(self.do_cliente(encomenda)["preparacao"]["falta"]["saidas"], [])

    def test_falta_pedir_reembolso_espera_pela_loja_que_o_abre(self) -> None:
        self.definir("falta_reembolso", True)
        encomenda = self.paga()
        falta = self.falta(encomenda, (SKU, 1))["faltaId"]
        self.assertTrue(self.escolher(falta, "pedir_reembolso")["feito"])
        vista = self.da_loja(encomenda)
        self.assertTrue(vista["falta"]["pedeReembolso"])
        lida = self.do_cliente(encomenda)["preparacao"]["falta"]
        self.assertEqual((lida["pedeReembolso"], lida["saidas"]), (True, []))
        self.valor("transition", {"order_id": encomenda, "para": "reembolso_pendente",
                                  "expected_version": vista["version"], "causa": "artigo_em_falta"})
        self.assertEqual(self.estado(encomenda), "reembolso_pendente")
        self.assertEqual([e["motivo"] for e in self.eventos("order.refund_requested")], ["disputa"])
        self.assertEqual(self.passo(encomenda, "em_conferencia", 1)[1]["valor"]["motivo"], "encomenda_nao_prepara")

    def test_falta_a_escolha_do_cliente_fica_mesmo_que_a_loja_encontre_o_artigo(self) -> None:
        self.definir("falta_reembolso", True)
        encomenda = self.paga()
        falta = self.falta(encomenda, (SKU, 1))["faltaId"]
        numero = self.escolher(falta, "pedir_reembolso")["numeroPublico"]
        self.assertEqual(numero, self.do_cliente(encomenda)["numeroPublico"])
        self.assertTrue(self.valor("resolve-missing-item", {"falta_id": falta})["feito"])
        self.cursor.execute(
            "SELECT escolha, escolhida_at IS NOT NULL, resolucao, resolvida_por "
            "  FROM platform.order_missing_items WHERE id = %s", (falta,))
        self.assertEqual(tuple(self.cursor.fetchone()), ("pedir_reembolso", True, "loja_resolveu", "agr-ensaio"))

    def test_falta_de_uma_parte_cotada_nao_oferece_seguir_sem_ela(self) -> None:
        """Uma cotacao e o preco da quantidade inteira: a diferenca de uma parte so a loja a sabe."""
        self.definir("falta_seguir", True)
        gatilho = "ALTER TABLE platform.orders_mirror"
        for qty, valor, saidas in ((3, 0, []), (10, 5_000, ["seguir_sem_ele"])):
            with self.subTest(qty=qty):
                encomenda = self.paga([{"sku": SKU, "qty": 10}, {"sku": OUTRO, "qty": 1}])
                # As linhas nao se mudam depois de criadas; o ensaio passa por cima para ter uma cotada.
                self.cursor.execute(f"{gatilho} DISABLE TRIGGER order_transicao_valida")
                self.cursor.execute(
                    "UPDATE platform.orders_mirror SET lines_snapshot = jsonb_set(jsonb_set(lines_snapshot, "
                    "  '{0,origem_preco}', '\"cotacao_dono\"'), '{0,preco_minor}', '5000') WHERE id = %s", (encomenda,))
                self.cursor.execute(f"{gatilho} ENABLE ALWAYS TRIGGER order_transicao_valida")
                self.assertTrue(self.falta(encomenda, (SKU, qty))["feito"])
                self.assertEqual(int(self.da_loja(encomenda)["falta"]["valorMinor"]), valor)
                self.assertEqual(self.do_cliente(encomenda)["preparacao"]["falta"]["saidas"], saidas)

    # ---------------------------------------------------- 9. a lista da loja

    def test_a_lista_poe_as_por_fazer_primeiro_e_diz_as_que_pararam(self) -> None:
        self.definir("falta_seguir", True)
        antiga, velha, com_diferenca, parada = (
            self.paga(), self.a_espera(meio="numerario_loja"),
            self.paga([{"sku": SKU, "qty": 2}]), self.a_espera(meio="numerario_loja"))
        self.pronta(antiga)
        falta = self.falta(com_diferenca, (SKU, 1))["faltaId"]
        self.escolher(falta, "seguir_sem_ele")
        self.pronta(com_diferenca)
        self.passo(parada, "em_preparacao", 0)
        recente = self.paga()
        self.pronta(recente)
        self.cursor.execute(
            "UPDATE platform.orders_mirror SET criado_at = now() - interval '15 days' WHERE id = %s", (velha,))
        self.cursor.execute(
            "UPDATE platform.orders_mirror SET meio_pagamento = 'transferencia' WHERE id = %s", (parada,))
        lista = self.valor("preparations")["encomendas"]
        self.assertEqual([e["orderId"] for e in lista], [com_diferenca, parada, recente, antiga])
        self.assertEqual([e["prepara"] for e in lista], [True, False, True, True])
        # Passados os dias de aviso, a que parou sai; com o reembolso inteiro, a diferenca tambem.
        self.cursor.execute(
            "UPDATE platform.orders_mirror SET atualizado_at = now() - interval '4 days' WHERE id = %s", (parada,))
        self.valor("transition", {"order_id": com_diferenca, "para": "reembolso_pendente",
                                  "expected_version": lista[0]["version"], "causa": "artigo_em_falta"})
        self.assertEqual([e["orderId"] for e in self.valor("preparations")["encomendas"]], [recente, antiga])

    def test_o_cliente_por_avisar_ve_se_no_painel_ate_o_aviso_deixar_de_fazer_falta(self) -> None:
        """KAM-475: guardado ou por avisar; e uma falta resolvida ja nao se avisa."""
        encomenda = self.paga()

        def ve() -> tuple[bool, bool]:
            lista = self.valor("list-orders", {"estado": "paga"})["itens"]
            [da_lista] = [e for e in lista if e["orderId"] == encomenda]
            return self.da_loja(encomenda)["clientePorAvisar"], da_lista.get("clientePorAvisar") is True

        self.assertEqual(ve(), (False, False))
        self.guardado(encomenda, "order.paid", "guardado")
        self.assertEqual(ve(), (True, True))
        self.mudar_aviso("UPDATE platform.held_notices SET estado = 'enviado' WHERE order_id = %s", encomenda)
        self.assertEqual(ve(), (False, False))
        self.guardado(encomenda, "order.preparation_changed", "por_avisar")
        self.assertEqual(ve(), (True, True))
        self.mudar_aviso(
            "UPDATE platform.held_notices SET mudado_at = now() - interval '8 days' WHERE order_id = %s", encomenda
        )
        self.assertEqual(ve(), (False, False), "ao fim de sete dias a loja ja decidiu")
        self.guardado(encomenda, "order.exception", "guardado")
        self.assertEqual(ve(), (False, False), "sem falta aberta nao ha o que perguntar")
        self.falta(encomenda, (SKU, 1))
        self.assertEqual(ve(), (True, True))

    def test_o_dinheiro_a_mais_fica_por_avisar_ate_a_loja_resolver_a_devolucao(self) -> None:
        """KAM-554: fora das 24 horas o aviso nao sai, e a loja tem de o dar. Tambem num pedido entregue."""
        encomenda = self.paga()
        self.pronta(encomenda)
        self.valor("transition", {"order_id": encomenda, "para": "entregue", "causa": "entregue_pela_loja",
                                  "expected_version": self.da_loja(encomenda)["version"]})

        def ve() -> bool:
            [linha] = [e for e in self.valor("list-orders", {"estado": "entregue"})["itens"] if e["orderId"] == encomenda]
            return linha.get("clientePorAvisar") is True

        self.cursor.execute(
            "INSERT INTO platform.refund_cases (tenant_id, order_id, motivo, valor_minor, estado, pedido_evento_id) "
            "VALUES (%s, %s, 'pagamento_duplicado', 5000, 'aberto', gen_random_uuid())", (self.tenant, encomenda))
        self.assertFalse(ve(), "sem aviso por dar")
        self.guardado(encomenda, "order.exception", "por_avisar")
        self.assertTrue(ve())
        self.cursor.execute(
            "UPDATE platform.refund_cases SET estado = 'recusado', fechado_at = now() WHERE order_id = %s", (encomenda,))
        self.assertFalse(ve(), "resolvida a devolucao")

    def test_falta_em_numerario_nao_oferece_saidas_e_a_loja_resolve(self) -> None:
        self.definir("falta_seguir", True)
        self.definir("falta_reembolso", True)
        encomenda = self.a_espera([{"sku": SKU, "qty": 1}, {"sku": OUTRO, "qty": 1}], meio="numerario_loja")
        self.passo(encomenda, "em_preparacao", 0)
        falta = self.falta(encomenda, (OUTRO, 1))["faltaId"]
        self.assertEqual(self.do_cliente(encomenda)["preparacao"]["falta"]["saidas"], [])
        self.assertEqual(self.da_loja(encomenda)["falta"]["saidas"], [])
        for _ in range(2):
            self.assertTrue(self.valor("resolve-missing-item", {"falta_id": falta})["feito"])
        self.pronta(encomenda)
        self.assertEqual(int(self.da_loja(encomenda)["porDevolverMinor"]), 0)
        self.assertEqual(self.falta(encomenda, (OUTRO, 1))["motivo"], "ja_pronta")

    def test_falta_so_responde_o_cliente_da_encomenda(self) -> None:
        self.definir("falta_seguir", True)
        encomenda = self.paga([{"sku": SKU, "qty": 2}])
        falta = self.falta(encomenda, (SKU, 1))["faltaId"]
        outro = factories.contacto(self.cursor, self.tenant)
        self.assertEqual(self.escolher(falta, "seguir_sem_ele", outro)["motivo"], "falta_desconhecida")
        self.nova_loja()
        self.assertEqual(self.escolher(falta, "seguir_sem_ele")["motivo"], "falta_desconhecida")
        self.assertEqual(self.valor("preparations")["encomendas"], [])


class TestDesligada(EncomendasDoCom):
    """Sem a `COM_PREPARACAO` nada disto se monta, e o resto da `transition` fica como era."""

    def test_as_rotas_dao_501(self) -> None:
        corpo = {"order_id": str(uuid.uuid4()), "preparacao": "pronta", "expected_version": 1}
        for rota in ("transition", "preparations", "report-missing-item", "resolve-missing-item"):
            with self.subTest(rota=rota):
                self.assertEqual(self.chamar(rota, corpo, actor="dono")[0], 501)
        encomenda = self.criar(self.confirmacao())["orderId"]
        self.assertNotIn("preparacao", self.chamar("order-payment-reference", {"order_id": encomenda})[1]["valor"])


if __name__ == "__main__":
    unittest.main()
