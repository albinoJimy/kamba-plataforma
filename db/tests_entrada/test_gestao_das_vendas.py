"""A gestao das vendas pelo dono, com os processos de producao (KAM-411).

As linhas da «Ramificacao do fluxo» do ticket que a base e o COM decidem, com a base, a fila, o COM
(`server.ts`) e o consumidor de pagamentos. A conversa mede-se em
`services/agr/tests/test_correccao_da_encomenda.py`, o que so a base recusa em
`db/tests/test_gestao_schema.py`, e o prazo que o `pay` nao expira em `db/tests_pagamentos`.
"""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import unittest
import uuid

from tests import factories
from tests_entrada import node
from tests_entrada import test_preparacao as prep
from tests_entrada.encomendas import PRECO, SEGREDO, SKU, EncomendasDoCom
from tests_entrada.test_produtor import ComConsumidorDePagamentos

LIGADA = {**prep.LIGADA, "COM_CANCELAMENTO": "1", "COM_PAINEL_DE_GESTAO": "1"}
TUDO = {
    **LIGADA,
    "KAMBA_DEFINICOES_DA_LOJA": "ligada",
    "COM_ZONAS_DE_ENTREGA": "1",
    "COM_MORADA_DE_ENTREGA": "1",
    "COM_PONTOS_DE_LEVANTAMENTO": "1",
    "KAMBA_CARRINHO_GUARDADO": "ligada",
    "KAMBA_IDENTIFICACAO_DO_CLIENTE": "ligada",
}
OUTRO = "OLEO-1"
PRECO_DO_OUTRO = 100_000
TAXA = 200_000
_P = prep.TestPreparacao

#: Um prazo com a forma certa, para o que se recusa antes de o comparar.
QUALQUER = "2026-12-27T10:00:00Z"


class TestGestaoDasVendas(ComConsumidorDePagamentos):
    # Os passos da preparacao servem aqui tal como estao, sem herdar os ensaios dela.
    AMBIENTE_DO_CONSUMIDOR = prep.LIGADA
    lancar_com = classmethod(EncomendasDoCom.lancar_com.__func__)
    nova_loja, chamar = EncomendasDoCom.nova_loja, EncomendasDoCom.chamar
    espera, emitir, a_espera, pagar, paga, valor = _P.espera, _P.emitir, _P.a_espera, _P.pagar, _P.paga, _P.valor
    estado, eventos, do_cliente = _P.estado, _P.eventos, _P.do_cliente
    definir, falta, escolher = _P.definir, _P.falta, _P.escolher

    @classmethod
    def _arrancar_processos(cls) -> None:
        super()._arrancar_processos()
        cls.segredos = {
            "KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO, "KAMBA_COM_IDENTITY_DB_URL": node.url_da_base("identity"),
            **node.chaves_de_identidade(), **TUDO}
        cls.com = cls.lancar_com(cls.segredos)

    def setUp(self) -> None:
        super().setUp()
        self.nova_loja()
        self.cursor.execute("UPDATE platform.offer_terms SET stock_quantidade = 10 WHERE tenant_id = %s", (self.tenant,))
        self.cursor.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, stock_modo, "
            "  stock_quantidade, estado) VALUES (%s, %s, 'Oleo 1 l', 'fixo', %s, 'garantido', 10, 'publicado')",
            (self.tenant, OUTRO, PRECO_DO_OUTRO))
        factories.confianca(self.cursor, self.tenant)

    # ------------------------------------------------------------- passos

    def cobrar(self, encomenda: str, horas: float = 24, provider: str = "manual", tentativa: int = 1) -> str:
        """A cobranca que o servico de pagamentos abre, com o prazo dado."""
        self.cursor.execute(
            "INSERT INTO platform.payment_accounts (beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado) VALUES ('pme', %s, %s, gen_random_uuid()::text, "
            " 'conta_pme_fora_plataforma', 'ativo') ON CONFLICT DO NOTHING", (self.tenant, provider))
        conta = self.um("SELECT id FROM platform.payment_accounts WHERE tenant_id = %s AND provider = %s", self.tenant, provider)[0]
        self.cursor.execute(
            "INSERT INTO platform.payment_charges (tenant_id, order_id, provider, account_id, metodo, amount_minor, valid_until, "
            " tentativa, referencia) VALUES (%s, %s, %s, %s, %s, %s, now() + make_interval(mins => %s), %s, %s) RETURNING id",
            (self.tenant, encomenda, provider, conta,
             "manual" if provider == "manual" else "referencia", self.total, int(horas * 60),
             tentativa, None if provider == "manual" else "000000411"))
        cobranca = self.cursor.fetchone()[0]
        self.cursor.execute("UPDATE platform.payment_charges SET estado = 'emitida' WHERE id = %s", (cobranca,))
        return str(cobranca)

    def corrigir(self, encomenda: str, *linhas: tuple[str, int], entrega: dict | None = None, **resto) -> dict:
        return self.valor("propose-correction", {
            "order_id": encomenda, "motivo": "pedido_do_cliente",
            "linhas": [{"sku": s, "qty": q} for s, q in linhas], "entrega": entrega, **resto})

    def proposta(self, encomenda: str, *linhas: tuple[str, int], **resto) -> str:
        r = self.corrigir(encomenda, *linhas, **resto)
        self.assertTrue(r["feito"], r)
        return r["correccaoId"]

    def responder(self, correccao: str, aceite: bool = True, contacto: str | None = None) -> dict:
        return self.valor("answer-correction", {
            "correccao_id": correccao, "contact_id": contacto or self.contacto, "aceite": aceite}, actor="agente")

    def zona(self, nome: str = "Kilamba", taxa: int = TAXA) -> str:
        self.cursor.execute(
            "INSERT INTO platform.delivery_zones (tenant_id, nome, provincia, municipio, preco_minor, actor_type, actor_id) "
            "VALUES (%s, %s, 'Luanda', 'Belas', %s, 'owner', 'd') RETURNING id::text", (self.tenant, nome, taxa))
        return self.cursor.fetchone()[0]

    def ponto(self, nome: str) -> str:
        self.cursor.execute(
            "INSERT INTO platform.pickup_points (tenant_id, nome, endereco, horario, preparacao_min, actor_type, actor_id) "
            "VALUES (%s, %s, 'Rua 1', %s, 0, 'owner', 'd') RETURNING id::text", (self.tenant, nome, ["00:00-24:00"] * 7))
        return self.cursor.fetchone()[0]

    def prolongar(self, encomenda: str, horas: int, prazo: str | None = None) -> dict:
        prazo = prazo or (self.activa(encomenda) or {}).get("prazoAt") or QUALQUER
        return self.valor("extend-reservation", {"order_id": encomenda, "horas": horas, "prazo": prazo})

    def maximo(self, encomenda: str) -> int:
        return int(self.valor("order-corrections", {"order_id": encomenda})["maximoMinor"])

    def devolver(self, encomenda: str, valor: int, visto: int | None = None) -> dict:
        return self.valor("request-partial-refund", {
            "order_id": encomenda, "valor_minor": valor, "motivo": "sem_stock",
            "maximo_minor": self.maximo(encomenda) if visto is None else visto})

    # ------------------------------------------------------------- leituras

    def um(self, sql: str, *valores):
        self.cursor.execute(sql, valores)
        return self.cursor.fetchone()

    def reservada(self, sku: str = SKU) -> int:
        return int(self.um(
            "SELECT stock_reservada FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s", self.tenant, sku)[0])

    def causa(self, encomenda: str) -> str:
        return self.um(
            "SELECT causa FROM platform.order_state_log WHERE tenant_id = %s AND order_id = %s ORDER BY version DESC LIMIT 1",
            self.tenant, encomenda)[0]

    def auditadas(self) -> list[tuple]:
        self.cursor.execute(
            "SELECT action, actor_type, actor_id, entity_id FROM platform.audit_log "
            " WHERE tenant_id = %s AND action = ANY(ARRAY['reservation.release', 'reservation.extend', 'order.correct', "
            "       'customer.record_view']) ORDER BY id", (self.tenant,))
        return [tuple(x) for x in self.cursor.fetchall()]

    def activa(self, encomenda: str) -> dict | None:
        linhas = self.valor("active-reservations")["linhas"]
        return next((l for l in linhas if l["orderId"] == encomenda), None)

    def encomenda(self, encomenda: str) -> dict:
        self.cursor.execute(
            "SELECT to_jsonb(o) FROM platform.orders_mirror o WHERE tenant_id = %s AND id = %s", (self.tenant, encomenda))
        return self.cursor.fetchone()[0]

    def nova_de(self, encomenda: str) -> str:
        return str(self.um(
            "SELECT nova_order_id FROM platform.order_corrections WHERE tenant_id = %s AND order_id = %s AND estado = 'aceite'",
            self.tenant, encomenda)[0])

    # ------------------------------------------------------------ libertar

    def test_libertar_cancela_devolve_o_stock_e_fica_auditado(self) -> None:
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}])
        vista = self.activa(encomenda)
        self.assertEqual((vista["artigos"], vista["naoLiberta"]), ([{"nome": "Arroz 5 kg", "qty": 2}], None))
        self.assertNotIn("totalMinor", vista)  # por pagar, a loja nao ve o valor (KAM-410)
        self.assertEqual(self.reservada(), 2)
        self.assertTrue(self.valor("release-reservation", {"order_id": encomenda})["feito"])
        self.assertEqual((self.estado(encomenda), self.causa(encomenda), self.reservada()), ("cancelada", "loja_liberta", 0))
        self.assertEqual([e["motivo"] for e in self.eventos("order.cancelled")], ["loja_liberta"])
        self.assertIsNone(self.activa(encomenda))
        self.assertEqual(self.auditadas(), [("reservation.release", "owner", "agr-ensaio", encomenda)])
        self.assertEqual(self.valor("release-reservation", {"order_id": encomenda}), {"feito": False, "motivo": "ja_fechada"})

    def test_com_o_pagamento_a_caminho_ou_feito_nao_se_liberta(self) -> None:
        dita, paga = self.a_espera(), self.paga()
        cobranca = self.cobrar(dita)
        self.cursor.execute("UPDATE platform.payment_charges SET estado = 'pendente_confirmacao' WHERE id = %s", (cobranca,))
        # E uma em que a loja ja recebeu uma parte: libertar deixava esse dinheiro sem encomenda.
        parte = self.a_espera()
        self.cursor.execute(
            "INSERT INTO platform.manual_confirmations (tenant_id, charge_id, fase, actor_contact_id, canal_msg_id, "
            " valor_declarado_minor, valor_bate, decisao) VALUES (%s, %s, 'confirmacao', %s, 'm-411', 1000, false, 'parcial')",
            (self.tenant, self.cobrar(parte), self.contacto))
        for encomenda, motivo in ((dita, "em_verificacao"), (paga, "ja_paga"), (parte, "com_recebido")):
            for rota, corpo in (("release-reservation", {}), ("extend-reservation", {"horas": 6, "prazo": QUALQUER})):
                with self.subTest(motivo=motivo, rota=rota):
                    self.assertEqual(self.valor(rota, {"order_id": encomenda, **corpo}), {"feito": False, "motivo": motivo})
        self.assertEqual(self.auditadas(), [])

    # ----------------------------------------------------------- prolongar

    def test_prolongar_da_mais_horas_a_reserva_e_ao_pagamento(self) -> None:
        encomenda = self.a_espera()
        self.cobrar(encomenda)
        antes = datetime.datetime.fromisoformat(self.activa(encomenda)["prazoAt"])
        r = self.prolongar(encomenda, 6)
        ate = datetime.datetime.fromisoformat(r["ate"])
        self.assertEqual(ate - antes, datetime.timedelta(hours=6))
        self.assertEqual(self.activa(encomenda)["prazoAt"], r["ate"])
        fim = self.um("SELECT expira_at FROM platform.stock_reservations WHERE order_id = %s", encomenda)[0]
        self.assertEqual(fim - ate, datetime.timedelta(minutes=15))
        # O cliente le o prazo novo, e o servico de pagamentos ja nao a expira.
        self.assertEqual(self.do_cliente(encomenda)["cobranca"]["validaAte"], r["ate"])
        self.assertEqual([(e["excepcao"], e["order_id"]) for e in self.eventos("order.exception")],
                         [("prazo_prolongado", encomenda)])
        self.assertEqual(self.auditadas(), [("reservation.extend", "owner", "agr-ensaio", encomenda)])

    def test_prolongar_para_nas_72_horas_desde_a_reserva(self) -> None:
        encomenda = self.a_espera()
        self.cobrar(encomenda)
        limite = self.activa(encomenda)["limiteAt"]
        self.assertEqual(self.prolongar(encomenda, 72)["ate"], limite)
        self.assertEqual(self.prolongar(encomenda, 1),
                         {"feito": False, "motivo": "no_limite"})
        self.assertEqual(self.activa(encomenda)["naoProlonga"], "no_limite")

    def test_a_referencia_e_a_que_ainda_nao_tem_cobranca_nao_se_prolongam(self) -> None:
        sem, referencia = self.a_espera(), self.a_espera()
        self.cobrar(referencia, provider="proxypay")
        for encomenda, motivo in ((sem, "sem_cobranca"), (referencia, "por_referencia")):
            with self.subTest(motivo=motivo):
                self.assertEqual(self.activa(encomenda)["naoProlonga"], motivo)
                self.assertEqual(self.prolongar(encomenda, 6),
                                 {"feito": False, "motivo": motivo})

    def test_o_prazo_dado_nao_passa_para_uma_referencia(self) -> None:
        """O cliente mudou de transferencia para referencia, que acaba quando o facilitador diz."""
        encomenda = self.a_espera()
        antiga = self.cobrar(encomenda)
        dado = self.prolongar(encomenda, 40)["ate"]
        self.cursor.execute("UPDATE platform.payment_charges SET estado = 'cancelada' WHERE id = %s", (antiga,))
        nova = self.cobrar(encomenda, provider="proxypay", tentativa=2)
        dela = self.um("SELECT valid_until FROM platform.payment_charges WHERE id = %s", nova)[0]
        for lido in (self.activa(encomenda)["prazoAt"], self.do_cliente(encomenda)["cobranca"]["validaAte"]):
            self.assertNotEqual(lido, dado)
            self.assertLess(abs(datetime.datetime.fromisoformat(lido) - dela), datetime.timedelta(seconds=1))

    # ------------------------------------------------------------ corrigir

    def test_a_versao_nova_so_vale_quando_o_cliente_a_aceita(self) -> None:
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}])
        self.cursor.execute("UPDATE platform.offer_terms SET preco_minor = preco_minor * 2 WHERE tenant_id = %s", (self.tenant,))
        correccao = self.proposta(encomenda, (SKU, 3), (OUTRO, 1))
        self.assertEqual((self.estado(encomenda), self.reservada()), ("aguarda_pagamento", 2))
        lida = self.do_cliente(encomenda)["correccao"]
        # A linha que ja estava guarda o preco com que ele a aceitou; a nova leva o de agora.
        total = 3 * PRECO + 2 * PRECO_DO_OUTRO
        self.assertEqual((lida["id"], lida["totalMinor"], lida["entregaMuda"]), (correccao, str(total), False))
        self.assertEqual([(l["nome"], l["qty"]) for l in lida["linhas"]], [("Arroz 5 kg", 3), ("Oleo 1 l", 1)])
        r = self.responder(correccao)
        nova = self.nova_de(encomenda)
        self.assertEqual((r["feito"], r["aceite"], r["numeroPublico"]), (True, True, self.encomenda(nova)["numero_publico"]))
        self.assertEqual((self.estado(encomenda), self.causa(encomenda)), ("cancelada", "correccao_aceite"))
        self.assertEqual((self.estado(nova), self.encomenda(nova)["total_minor"]), ("criada", total))
        self.assertEqual((self.reservada(), self.reservada(OUTRO)), (3, 1))
        self.assertEqual([e["order_id"] for e in self.eventos("order.created")], [encomenda, nova])
        # O segundo toque responde o mesmo, e nao nasce outra.
        self.assertEqual(self.responder(correccao), r)
        self.assertEqual(len(self.eventos("order.created")), 2)
        self.assertEqual([a[:3] for a in self.auditadas()], [("order.correct", "owner", "agr-ensaio")])
        motivo = self.um("SELECT motivo, actor_kind, actor_id FROM platform.order_corrections WHERE id = %s", correccao)
        self.assertEqual(tuple(motivo), ("pedido_do_cliente", "dono", "agr-ensaio"))
        # A loja nao a conta como perdida: continua na encomenda nova.
        self.assertEqual(self.valor("lost-sales")["perdidas"]["linhas"], [])

    def test_recusar_deixa_a_encomenda_como_estava(self) -> None:
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}])
        correccao = self.proposta(encomenda, (SKU, 1))
        for _ in range(2):
            self.assertEqual(self.responder(correccao, aceite=False),
                             {"feito": True, "aceite": False, "numeroPublico": self.encomenda(encomenda)["numero_publico"]})
        self.assertEqual((self.estado(encomenda), self.reservada()), ("aguarda_pagamento", 2))
        [vista] = self.valor("order-corrections", {"order_id": encomenda})["correccoes"]
        self.assertEqual((vista["estado"], vista["nova"]), ("recusada", None))
        self.assertNotIn("correccao", self.do_cliente(encomenda))

    def test_manter_um_pedido_que_ja_fechou_nao_diz_que_fica_como_estava(self) -> None:
        encomenda = self.a_espera()
        correccao = self.proposta(encomenda, (SKU, 2))
        self.pagar(encomenda)
        self.espera(lambda: self.estado(encomenda) == "paga", "o pagamento nao entrou")
        self.assertEqual(self.responder(correccao, aceite=False)["motivo"], "ja_nao_vale")

    def test_manter_depois_de_aceitar_diz_o_numero_que_vale(self) -> None:
        correccao = self.proposta(self.a_espera(), (SKU, 2))
        aceite = self.responder(correccao)
        self.assertEqual(self.responder(correccao, aceite=False), aceite)

    def test_uma_proposta_de_cada_vez_e_a_retirada_ja_nao_vale(self) -> None:
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}])
        primeira = self.proposta(encomenda, (SKU, 1))
        segunda = self.proposta(encomenda, (SKU, 3))
        self.assertEqual(self.responder(primeira)["motivo"], "ja_nao_vale")
        self.assertEqual(self.valor("withdraw-correction", {"correccao_id": segunda}), {"feito": True})
        self.assertEqual(self.valor("withdraw-correction", {"correccao_id": segunda}), {"feito": False})
        self.assertEqual(self.responder(segunda)["motivo"], "ja_nao_vale")
        self.assertEqual(self.estado(encomenda), "aguarda_pagamento")

    def test_o_artigo_que_se_esgotou_entretanto_deixa_tudo_como_estava(self) -> None:
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}])
        correccao = self.proposta(encomenda, (SKU, 1), (OUTRO, 5))
        self.cursor.execute(
            "UPDATE platform.offer_terms SET stock_quantidade = 4 WHERE tenant_id = %s AND sku = %s", (self.tenant, OUTRO))
        self.assertEqual(self.responder(correccao)["motivo"], "sem_stock")
        self.assertEqual((self.estado(encomenda), self.reservada(), self.reservada(OUTRO)), ("aguarda_pagamento", 2, 0))
        self.assertEqual((len(self.eventos("order.created")), self.eventos("order.cancelled")), (1, []))

    def test_as_unidades_da_propria_encomenda_contam(self) -> None:
        """Com dez em stock e oito nesta, passar a dez cabe; passar a onze nao."""
        encomenda = self.a_espera([{"sku": SKU, "qty": 8}])
        self.assertEqual(self.corrigir(encomenda, (SKU, 11)), {"feito": False, "motivo": "sem_stock", "sku": SKU})
        self.assertTrue(self.responder(self.proposta(encomenda, (SKU, 10)))["feito"])
        self.assertEqual(self.reservada(), 10)

    def test_o_que_nao_se_propoe(self) -> None:
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}])
        zona = self.zona()
        self.assertEqual(self.corrigir(encomenda, (SKU, 2))["motivo"], "sem_mudanca")
        self.assertEqual(self.corrigir(encomenda, ("NAO-HA", 1)),
                         {"feito": False, "motivo": "artigo_indisponivel", "sku": "NAO-HA"})
        self.assertEqual(self.corrigir(encomenda, (SKU, 1), entrega={"modo": "entrega", "zona_id": zona})["motivo"], "sem_morada")
        self.assertEqual(self.corrigir(self.paga(), (SKU, 3))["motivo"], "ja_paga")
        for corpo in ({"linhas": []}, {"linhas": [{"sku": SKU, "qty": 0}]}, {"linhas": [{"sku": SKU, "qty": 1}] * 2},
                      {"linhas": [{"sku": SKU, "qty": 1}], "motivo": "porque_sim"}):
            with self.subTest(corpo=corpo):
                codigo, _ = self.chamar(
                    "propose-correction", {"order_id": encomenda, "motivo": "outro", **corpo}, actor="dono")
                self.assertEqual(codigo, 400)

    def test_o_mesmo_artigo_em_duas_linhas_conta_o_que_elas_somam(self) -> None:
        self.cursor.execute("UPDATE platform.offer_terms SET stock_quantidade = 5 WHERE tenant_id = %s AND sku = %s", (self.tenant, SKU))
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}, {"sku": SKU, "qty": 3}])
        self.proposta(encomenda, (SKU, 4))
        self.assertTrue(self.responder(self.proposta(encomenda, (SKU, 5), (OUTRO, 1)))["feito"])
        self.assertEqual(self.reservada(), 5)

    def test_uma_opcao_que_saiu_da_venda_diz_se_a_loja_antes_de_propor(self) -> None:
        """Aceitar voltava a reserva-la, e o cliente ouvia que se esgotou."""
        self.cursor.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, stock_modo, estado, eixos) "
            "VALUES (%s, 'POLO', 'Polo', 'fixo', 1000, 'garantido', 'publicado', %s::jsonb)",
            (self.tenant, json.dumps([{"nome": "Cor", "valores": ["azul"]}])))
        self.cursor.execute(
            "INSERT INTO platform.offer_terms (tenant_id, sku, nome, preco_tipo, preco_minor, stock_modo, stock_quantidade, "
            " estado, variante_de, variante_valores) VALUES (%s, 'POLO-azul', 'Polo (azul)', 'fixo', 1000, 'garantido', 3, "
            " 'publicado', 'POLO', %s)", (self.tenant, ["azul"]))
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}, {"sku": "POLO-azul", "qty": 1}])
        self.cursor.execute(
            "UPDATE platform.offer_terms SET estado = 'arquivado' WHERE tenant_id = %s AND sku = 'POLO-azul'", (self.tenant,))
        self.assertEqual(self.corrigir(encomenda, (SKU, 1), ("POLO-azul", 1)),
                         {"feito": False, "motivo": "artigo_indisponivel", "sku": "POLO-azul"})
        self.assertTrue(self.corrigir(encomenda, (SKU, 1))["feito"])

    def test_um_preco_combinado_so_vale_para_a_quantidade_dele(self) -> None:
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}])
        # As linhas nao se mudam depois de criadas; o ensaio passa por cima para ter uma cotada.
        gatilho = "ALTER TABLE platform.orders_mirror"
        self.cursor.execute(f"{gatilho} DISABLE TRIGGER order_transicao_valida")
        self.cursor.execute(
            "UPDATE platform.orders_mirror SET lines_snapshot = jsonb_set(lines_snapshot, '{0,origem_preco}', '\"cotacao_dono\"') "
            " WHERE id = %s", (encomenda,))
        self.cursor.execute(f"{gatilho} ENABLE ALWAYS TRIGGER order_transicao_valida")
        self.assertEqual(self.corrigir(encomenda, (SKU, 3)), {"feito": False, "motivo": "preco_combinado", "sku": SKU})
        self.assertTrue(self.corrigir(encomenda, (SKU, 2), (OUTRO, 1))["feito"])

    def test_a_entrega_muda_de_zona_e_leva_a_morada(self) -> None:
        zona, outra = self.zona(), self.zona("Talatona", TAXA * 2)
        morada = self.valor("save-delivery-address", {
            "contact_id": self.contacto, "zona_id": zona, "referencia": "Rua 7"}, actor="agente")["morada_id"]
        corpo = {"contact_id": self.contacto, "draft_id": uuid.uuid4().hex, "draft_version": 1, "entrega_modo": "entrega",
                 "entrega_zona_id": zona, "linhas": [{"sku": SKU, "qty": 1}]}
        proposta = self.valor("propose-cart", corpo, actor="agente")
        encomenda = self.valor("create-order", {
            **corpo, "cart_id": proposta["cart_id"], "total_esperado_minor": proposta["total_minor"],
            "entrega_esperada_minor": str(TAXA), "morada_id": morada}, actor="agente")["orderId"]
        self.assertEqual(self.corrigir(encomenda, (SKU, 1), entrega={"modo": "entrega", "zona_id": str(uuid.uuid4())})["motivo"],
                         "zona_indisponivel")
        correccao = self.proposta(encomenda, (SKU, 1), entrega={"modo": "entrega", "zona_id": outra})
        lida = self.do_cliente(encomenda)["correccao"]
        self.assertEqual((lida["zona"], lida["entregaMuda"], lida["totalMinor"]), ("Talatona", True, str(PRECO + TAXA * 2)))
        self.responder(correccao)
        nova = self.encomenda(self.nova_de(encomenda))
        self.assertEqual((nova["entrega_zona_id"], nova["entrega_minor"], nova["total_minor"]), (outra, TAXA * 2, PRECO + TAXA * 2))
        self.assertEqual(self.um("SELECT order_id::text FROM platform.delivery_addresses WHERE address_id = %s", morada)[0], nova["id"])
        # E dai para levantar: a taxa sai, e a morada fica na que ja nao se entrega.
        levantar = self.proposta(nova["id"], (SKU, 1), entrega={"modo": "levantamento"})
        self.responder(levantar)
        ultima = self.encomenda(self.nova_de(nova["id"]))
        self.assertEqual((ultima["entrega_modo"], ultima["entrega_zona_id"], ultima["total_minor"]), ("levantamento", None, PRECO))
        self.assertEqual(self.um("SELECT order_id::text FROM platform.delivery_addresses WHERE address_id = %s", morada)[0], nova["id"])

    def test_o_levantamento_muda_de_ponto(self) -> None:
        encomenda, ponto = self.a_espera(), self.ponto("Loja do Zango")
        self.responder(self.proposta(encomenda, (SKU, 1), entrega={"modo": "levantamento", "ponto_id": ponto}))
        nova = self.encomenda(self.nova_de(encomenda))
        self.assertEqual((nova["levantamento_ponto_id"], nova["levantamento_ponto_nome"]), (ponto, "Loja do Zango"))
        self.assertEqual(self.corrigir(self.a_espera(), (SKU, 1), entrega={
            "modo": "levantamento", "ponto_id": str(uuid.uuid4())})["motivo"], "ponto_indisponivel")

    def test_a_proposta_e_do_cliente_da_encomenda(self) -> None:
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}])
        correccao = self.proposta(encomenda, (SKU, 1))
        outro = factories.contacto(self.cursor, self.tenant)
        corpo = {"correccao_id": correccao, "aceite": True}
        self.assertEqual(self.chamar("answer-correction", {**corpo, "contact_id": outro}, actor="agente")[0], 404)
        self.assertEqual(self.chamar("answer-correction", {**corpo, "contact_id": self.contacto}, actor="dono")[0], 400)
        self.assertEqual(self.chamar("propose-correction", {
            "order_id": encomenda, "motivo": "outro", "linhas": [{"sku": SKU, "qty": 1}]}, actor="agente")[0], 400)
        self.assertEqual(self.estado(encomenda), "aguarda_pagamento")

    def test_dois_toques_ao_mesmo_tempo_fazem_uma_encomenda(self) -> None:
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}])
        correccao = self.proposta(encomenda, (SKU, 1))
        with concurrent.futures.ThreadPoolExecutor(4) as tarefas:
            respostas = list(tarefas.map(lambda _: self.responder(correccao), range(4)))
        self.assertEqual(len({r["numeroPublico"] for r in respostas}), 1)
        self.assertEqual((len(self.eventos("order.created")), self.reservada()), (2, 1))

    def test_aceitar_e_pagar_ao_mesmo_tempo_nunca_deixa_dinheiro_sem_dono(self) -> None:
        for volta in range(3):
            with self.subTest(volta=volta):
                encomenda = self.a_espera([{"sku": SKU, "qty": 2}])
                correccao = self.proposta(encomenda, (SKU, 1))
                with concurrent.futures.ThreadPoolExecutor(1) as tarefas:
                    toque = tarefas.submit(self.responder, correccao)
                    self.pagar(encomenda)
                    feito = toque.result()["feito"]
                if feito:
                    self.espera(lambda: any(e["order_id"] == encomenda for e in self.eventos("order.refund_requested")),
                                "ficou dinheiro por tratar")
                    self.assertEqual(self.estado(encomenda), "cancelada")
                else:
                    self.espera(lambda: self.estado(encomenda) == "paga", "o pagamento perdeu-se")

    # ------------------------------------------------- depois do pagamento

    def test_depois_de_paga_so_se_devolve_uma_parte(self) -> None:
        encomenda = self.paga([{"sku": SKU, "qty": 2}])
        maximo = 2 * PRECO - 1
        self.assertEqual(self.valor("order-corrections", {"order_id": encomenda})["maximoMinor"], str(maximo))
        self.assertEqual(self.devolver(encomenda, 2 * PRECO), {
            "feito": False, "motivo": "valor_a_mais", "maximoMinor": str(maximo), "currency": "AOA"})
        self.assertTrue(self.devolver(encomenda, PRECO)["feito"])
        [evento] = self.eventos("order.refund_requested")
        self.assertEqual((evento["motivo"], evento["valor_minor"]), ("correccao_da_loja", PRECO))
        self.assertEqual(self.estado(encomenda), "paga")
        # A segunda conta com a primeira.
        self.assertEqual(self.devolver(encomenda, PRECO)["maximoMinor"], str(PRECO - 1))
        self.assertEqual([a[0] for a in self.auditadas()], ["order.correct"])
        por_pagar = self.a_espera()
        self.assertEqual(self.devolver(por_pagar, 1), {"feito": False, "motivo": "por_pagar"})

    def test_o_pedido_repetido_nao_devolve_nem_prolonga_duas_vezes(self) -> None:
        """A resposta perdeu-se depois de gravar, e o painel volta a mandar o mesmo."""
        encomenda = self.paga([{"sku": SKU, "qty": 4}])
        visto = self.maximo(encomenda)
        self.assertTrue(self.devolver(encomenda, PRECO, visto)["feito"])
        self.assertEqual(self.devolver(encomenda, PRECO, visto), {"feito": False, "motivo": "mudou"})
        self.assertEqual(len(self.eventos("order.refund_requested")), 1)
        por_pagar = self.a_espera()
        self.cobrar(por_pagar)
        prazo = self.activa(por_pagar)["prazoAt"]
        ate = self.prolongar(por_pagar, 6, prazo)["ate"]
        self.assertEqual(self.prolongar(por_pagar, 6, prazo), {"feito": False, "motivo": "mudou"})
        self.assertEqual(self.activa(por_pagar)["prazoAt"], ate)

    def test_a_falta_e_a_devolucao_juntas_nunca_passam_do_que_se_pagou(self) -> None:
        self.definir("falta_seguir", True)
        encomenda = self.paga([{"sku": SKU, "qty": 2}])
        cheio = self.maximo(encomenda)
        # Uma falta por resolver ja conta: o cliente ainda pode seguir sem o artigo.
        falta = self.falta(encomenda, (SKU, 1))["faltaId"]
        self.assertEqual(self.maximo(encomenda), cheio - PRECO)
        self.assertTrue(self.valor("resolve-missing-item", {"falta_id": falta})["feito"])
        self.assertEqual(self.maximo(encomenda), cheio)
        # Ao contrario: devolvida quase toda, seguir sem o artigo ja nao se oferece.
        self.assertTrue(self.devolver(encomenda, cheio)["feito"])
        falta = self.falta(encomenda, (SKU, 1))["faltaId"]
        self.assertEqual(self.escolher(falta, "seguir_sem_ele")["motivo"], "saida_indisponivel")

    def test_quem_cancela_ve_a_parte_que_ja_mandou_devolver(self) -> None:
        encomenda = self.paga([{"sku": SKU, "qty": 2}])
        self.devolver(encomenda, PRECO)
        self.assertEqual(self.valor("get-order", {"order_id": encomenda})["devolvidoMinor"], str(PRECO))

    def test_a_ficha_desconta_o_que_a_loja_devolveu(self) -> None:
        encomenda = self.paga([{"sku": SKU, "qty": 2}])
        self.devolver(encomenda, PRECO)
        pago = lambda: self.valor("customer-record", {"order_id": encomenda})["totais"]["pagoMinor"]
        self.assertEqual(pago(), str(2 * PRECO), "ainda por devolver")
        evento = self.um("SELECT pedido_evento_id FROM platform.order_corrections WHERE order_id = %s", encomenda)[0]
        self.cursor.execute(
            "INSERT INTO platform.refund_cases (tenant_id, order_id, motivo, valor_minor, estado, pedido_evento_id) "
            "VALUES (%s, %s, 'correccao_da_loja', %s, 'aberto', %s) ON CONFLICT DO NOTHING", (self.tenant, encomenda, PRECO, evento))
        self.cursor.execute(
            "INSERT INTO platform.refund_decisions (tenant_id, refund_case_id, desfecho, prova_ref, actor_type, actor_id) "
            "SELECT tenant_id, id, 'reembolsado', 'TRF-1', 'owner', 'd' FROM platform.refund_cases WHERE pedido_evento_id = %s",
            (evento,))
        self.assertEqual(pago(), str(PRECO))

    # ------------------------------------------------------ listas e ficha

    def test_as_perdidas_e_os_carrinhos_parados(self) -> None:
        cancelada = self.a_espera()
        self.valor("cancel-order", {"order_id": cancelada, "contact_id": self.contacto}, actor="agente")
        # A de antes da correccao cancelou-se, mas a venda continua na nova: nao se perdeu.
        self.assertTrue(self.responder(self.proposta(self.a_espera(), (SKU, 2)))["feito"])
        parado, recente = factories.contacto(self.cursor, self.tenant), factories.contacto(self.cursor, self.tenant)
        for contacto in (parado, recente, self.contacto):
            self.valor("save-cart", {
                "contact_id": contacto, "draft_id": uuid.uuid4().hex, "total_minor": str(PRECO),
                "linhas": [{"sku": SKU, "qty": 2, "preco_minor": str(PRECO)}]}, actor="agente")
        # O deste contacto e de antes da encomenda dele: ja nao esta parado, encomendou.
        self.cursor.execute(
            "UPDATE platform.saved_carts SET mexido_at = now() - interval '2 hours' WHERE tenant_id = %s AND contact_id <> %s",
            (self.tenant, recente))
        lidas = self.valor("lost-sales")
        [perdida] = lidas["perdidas"]["linhas"]
        self.assertEqual((perdida["orderId"], perdida["causa"], perdida["artigos"]),
                         (cancelada, "cliente_desiste", [{"nome": "Arroz 5 kg", "qty": 1}]))
        [carrinho] = lidas["carrinhos"]["linhas"]
        self.assertEqual((carrinho["artigos"], carrinho["vencido"]), ([{"nome": "Arroz 5 kg", "qty": 2}], False))
        self.assertNotIn(parado, str(lidas))

    def test_a_ficha_do_cliente_le_se_auditada_e_sem_mais_do_que_ele_deu(self) -> None:
        paga, aberta = self.paga(), self.a_espera()
        self.valor("save-customer-detail", {
            "contact_id": self.contacto, "campo": "nome", "resposta": "dado", "valor": "Ana Domingos"}, actor="agente")
        self.valor("save-customer-detail", {
            "contact_id": self.contacto, "campo": "numero", "resposta": "dado", "valor": "999 111 222"}, actor="agente")
        self.cursor.execute(
            "INSERT INTO platform.conversations (tenant_id, contact_id, channel_id) VALUES (%s, %s, %s) RETURNING id",
            (self.tenant, self.contacto, factories.canal(self.cursor, self.tenant)))
        self.cursor.execute(
            "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, status, motivo) "
            "VALUES (%s, %s, %s, 'waiting', 'saude')", (uuid.uuid4().hex, self.tenant, self.cursor.fetchone()[0]))
        ficha = self.valor("customer-record", {"order_id": aberta})
        self.assertEqual(ficha["nome"], "Ana Domingos")
        self.assertEqual([(e["orderId"], e["pagou"]) for e in ficha["encomendas"]["linhas"]], [(aberta, False), (paga, True)])
        self.assertEqual(ficha["totais"], {"encomendas": 2, "pagas": 1, "pagoMinor": str(PRECO)})
        self.assertEqual([p["motivo"] for p in ficha["passagens"]["linhas"]], ["outro"], "a saude nao vai para a ficha")
        self.assertNotIn("111", str(ficha).replace(paga, "").replace(aberta, ""))
        self.assertEqual(self.auditadas(), [("customer.record_view", "owner", "agr-ensaio", aberta)])
        self.assertNotIn("Ana", self.com.diagnostico())

    # -------------------------------------------------------- outra loja e flag

    def test_a_encomenda_de_outra_loja_nao_existe(self) -> None:
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}])
        correccao = self.proposta(encomenda, (SKU, 1))
        self.nova_loja()
        ler = {"order_id": encomenda}
        for rota, corpo in (
            ("release-reservation", ler), ("extend-reservation", {**ler, "horas": 6, "prazo": QUALQUER}), ("order-corrections", ler),
            ("propose-correction", {**ler, "motivo": "outro", "linhas": [{"sku": SKU, "qty": 1}]}),
            ("withdraw-correction", {"correccao_id": correccao}),
            ("request-partial-refund", {**ler, "valor_minor": 1, "motivo": "outro", "maximo_minor": 1}), ("customer-record", ler)):
            with self.subTest(rota=rota):
                self.assertEqual(self.chamar(rota, corpo, actor="dono")[0], 404)
        self.assertEqual(self.valor("active-reservations")["linhas"], [])
        self.assertEqual((self.estado(encomenda), self.auditadas()), ("aguarda_pagamento", []))

    def test_sem_a_flag_nada_responde_nem_se_diz_ao_cliente(self) -> None:
        encomenda = self.a_espera([{"sku": SKU, "qty": 2}])
        self.proposta(encomenda, (SKU, 1))
        sem = self.lancar_com({**self.segredos, "COM_PAINEL_DE_GESTAO": "0"})
        self.addCleanup(sem.parar)
        for rota in ("active-reservations", "lost-sales", "release-reservation", "answer-correction"):
            self.assertEqual(self.chamar(rota, {}, com=sem, actor="dono")[0], 501)
        lida = self.chamar("order-payment-reference", {"order_id": encomenda}, com=sem)[1]["valor"]
        self.assertNotIn("correccao", lida)


# Sem isto o carregador corria aqui, outra vez, os ensaios da preparacao.
del _P


if __name__ == "__main__":
    unittest.main()
