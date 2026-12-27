"""A loja aceita ou recusa uma encomenda com o processo de producao (KAM-432).

As sete classes de falha do ticket que a base e o COM decidem: a encomenda nasce pelo `create-order`,
a resposta entra pela rota que o painel e o AGR usam, e o prazo acaba no varrimento do `CronJob`.

O que falta aqui mede-se ao lado: a conversa com o dono e com o cliente em
`services/agr/tests/test_aprovacao_da_loja.py`, o aviso ao dono em
`db/tests_agr/test_pagamento_avisos_ao_dono.py`, e a cobranca que se retoma do evento no `pay`
(`services/pay/tests/consumo.test.ts` e `db/tests_pagamentos/test_servico_pay.py`).
"""

from __future__ import annotations

import concurrent.futures
import datetime

from tests import factories
from tests_entrada import node
from tests_entrada.encomendas import SEGREDO, SKU, EncomendasDoCom
from tests_entrada.test_entrada import ARRANQUE, esperar_por

DESLIGADO = {"KAMBA_SECRET_SEGREDO_INTENTS": SEGREDO, "KAMBA_DEFINICOES_DA_LOJA": "ligada"}
LIGADO = {**DESLIGADO, "COM_APROVACAO_DO_DONO": "1", "COM_CANCELAMENTO": "1", "COM_PAINEL_DE_GESTAO": "1"}


class TestAprovacao(EncomendasDoCom):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.com.parar()
        cls.com = cls.lancar_com(LIGADO)

    # ------------------------------------------------------------- passos

    def valor(self, rota: str, corpo: dict, actor: str = "dono", com=None) -> dict:
        codigo, resposta = self.chamar(rota, corpo, com, actor)
        self.assertEqual(codigo, 200, f"{resposta}{(com or self.com).diagnostico()}")
        return resposta["valor"]

    def aprovar_todas(self, prazo: int | None = None) -> None:
        for chave, valor in (("aprovar", True), ("aprovacao_prazo_min", prazo)):
            if valor is not None:
                self.valor("update-store-setting", {"chave": f"encomendas.{chave}", "valor": valor, "versao": 0})

    def nova(self) -> dict:
        return self.criar(self.confirmacao())

    def responder(self, encomenda: str, aceite: bool = True, actor: str = "dono", **corpo) -> dict:
        return self.valor("decide-order", {"order_id": encomenda, "aceite": aceite, **corpo}, actor)

    def dono(self) -> str:
        return factories.contacto(self.cursor, self.tenant, papel="dono")

    def varrer(self) -> None:
        corrida = node.lancar(
            "services/com", "src/orders/varrer_prazo_do_dono.ts",
            {"KAMBA_COM_DB_URL": node.url_da_base("app"), "KAMBA_COM_OPS_DB_URL": node.url_da_base("batch"),
             "KAMBA_ENV": "dev"},
            "prazo-do-dono")
        try:
            self.assertTrue(esperar_por(lambda: not corrida.vivo(), ARRANQUE), corrida.diagnostico())
            self.assertEqual(corrida.popen.poll(), 0, corrida.diagnostico())
        finally:
            corrida.parar()

    # ------------------------------------------------------------- leituras

    def linha(self, encomenda: str) -> tuple:
        self.cursor.execute(
            "SELECT estado, confirmacao_dono, confirmacao_dono_at IS NOT NULL FROM platform.orders_mirror WHERE id = %s",
            (encomenda,))
        return tuple(self.cursor.fetchone())

    def minutos(self, encomenda: str) -> int | None:
        self.cursor.execute(
            "SELECT confirmacao_dono_ate - criado_at FROM platform.orders_mirror WHERE id = %s", (encomenda,))
        intervalo = self.cursor.fetchone()[0]
        return None if intervalo is None else round(intervalo / datetime.timedelta(minutes=1))

    def reservada(self) -> int:
        self.cursor.execute(
            "SELECT stock_reservada FROM platform.offer_terms WHERE tenant_id = %s AND sku = %s", (self.tenant, SKU))
        return int(self.cursor.fetchone()[0])

    def eventos(self, tipo: str) -> list[dict]:
        self.cursor.execute(
            "SELECT envelope->'payload' FROM platform.events_outbox WHERE tenant_id = %s AND tipo = %s ORDER BY id",
            (self.tenant, tipo))
        return [x[0] for x in self.cursor.fetchall()]

    def motivos(self) -> list[str]:
        return [e["motivo"] for e in self.eventos("order.cancelled")]

    def auditoria(self) -> list[tuple]:
        self.cursor.execute(
            "SELECT actor_type, actor_id FROM platform.audit_log "
            " WHERE tenant_id = %s AND action = 'order.owner_decide' ORDER BY id", (self.tenant,))
        return [tuple(x) for x in self.cursor.fetchall()]

    def test_o_prazo_de_pagar_conta_do_mesmo_instante_que_a_reserva(self) -> None:
        """Com 72 horas para pagar, um milissegundo a mais passava o tecto da reserva, e nada se cobrava."""
        self.aprovar_todas()
        encomenda = self.nova()["orderId"]
        self.assertEqual(self.responder(encomenda)["desfecho"], "aceite")
        self.cursor.execute(
            "SELECT o.confirmacao_dono_at = r.criado_at FROM platform.orders_mirror o "
            "  JOIN platform.stock_reservations r ON r.tenant_id = o.tenant_id AND r.order_id = o.id "
            " WHERE o.id = %s", (encomenda,))
        self.assertEqual([x[0] for x in self.cursor.fetchall()], [True])

    # ---------------------------------------------------------- 1. feliz

    def test_aceite_reserva_e_deixa_cobrar_uma_so_vez(self) -> None:
        self.aprovar_todas()
        nova = self.nova()
        encomenda = nova["orderId"]
        self.assertEqual(self.linha(encomenda), ("criada", "pendente", False))
        self.assertEqual((self.minutos(encomenda), self.reservada()), (720, 0))
        [espera] = self.valor("pending-approvals", {})["itens"]
        self.assertEqual((espera["orderId"], espera["linhas"]), (encomenda, [{"nome": "Arroz 5 kg", "qty": 1}]))
        self.assertEqual(self.eventos("order.owner_confirmed"), [])

        self.assertEqual(self.responder(encomenda)["desfecho"], "aceite")
        self.assertEqual(self.linha(encomenda), ("criada", "confirmada", True))
        self.assertEqual(self.reservada(), 1)
        # O mesmo botao outra vez diz o que ficou, e nao pede outra cobranca.
        repetida = self.responder(encomenda)
        self.assertEqual((repetida["desfecho"], repetida["mudou"]), ("aceite", False))
        self.assertEqual(self.eventos("order.owner_confirmed"), [{"order_id": encomenda}])
        self.assertEqual(self.auditoria(), [("owner", "agr-ensaio")])
        self.assertEqual(self.valor("pending-approvals", {})["itens"], [])

    # ------------------------------------------------------ 2. validacao

    def test_so_o_dono_desta_loja_responde(self) -> None:
        self.aprovar_todas()
        encomenda, dono = self.nova()["orderId"], self.dono()
        # Uma resposta que chega sem dizer por quem, ou por quem nao e o dono, nao entra.
        for contacto, esperado in ((None, 400), (self.contacto, 404)):
            with self.subTest(contacto=contacto):
                corpo = {"order_id": encomenda, "aceite": True, "contact_id": contacto}
                self.assertEqual(self.chamar("decide-order", corpo, actor="agente")[0], esperado)
        minha = self.tenant
        self.nova_loja()
        corpo = {"order_id": encomenda, "aceite": True}
        self.assertEqual(self.chamar("decide-order", corpo, actor="dono")[0], 404)
        self.assertEqual(self.valor("pending-approvals", {})["itens"], [])
        # O dono de outra loja tambem nao, mesmo a falar pelo assistente.
        self.assertEqual(self.chamar("decide-order", {**corpo, "contact_id": dono}, actor="agente")[0], 404)
        self.tenant = minha
        self.assertEqual(self.linha(encomenda), ("criada", "pendente", False))
        self.assertEqual(self.auditoria(), [])

        self.assertEqual(self.responder(encomenda, actor="agente", contact_id=dono)["desfecho"], "aceite")
        # Na auditoria fica o dono, e nao o assistente que levou a resposta.
        self.assertEqual(self.auditoria(), [("owner", dono)])

    # -------------------------------------------------------- 3. timeout

    def test_sem_resposta_expira_no_prazo_da_loja_e_nao_antes(self) -> None:
        self.aprovar_todas(prazo=60)
        encomenda, noutra = self.nova()["orderId"], self.nova()["orderId"]
        self.assertEqual(self.minutos(encomenda), 60)
        self.cursor.execute(
            "UPDATE platform.orders_mirror SET criado_at = criado_at - interval '61 minutes', "
            " confirmacao_dono_ate = confirmacao_dono_ate - interval '61 minutes' WHERE id = %s", (encomenda,))
        # Ja passaram os quinze minutos do KAM-280 pela segunda, que continua no prazo que a loja deu.
        self.cursor.execute(
            "UPDATE platform.orders_mirror SET atualizado_at = atualizado_at - interval '20 minutes' WHERE id = %s", (noutra,))
        self.varrer()
        self.assertEqual(self.linha(encomenda), ("cancelada", "expirada", False))
        self.assertEqual(self.linha(noutra), ("criada", "pendente", False))
        self.assertEqual(self.motivos(), ["ttl"])
        tarde = self.responder(encomenda)
        self.assertEqual((tarde["desfecho"], tarde["mudou"]), ("expirada", False))
        self.assertEqual(self.eventos("order.owner_confirmed"), [])

    # ----------------------------------------------------- 5. permanente

    def test_aceite_sem_stock_cancela_e_nao_cobra(self) -> None:
        self.aprovar_todas()
        encomenda = self.nova()["orderId"]
        self.oferta(stock_quantidade=0)
        self.assertEqual(self.responder(encomenda)["desfecho"], "sem_stock")
        self.assertEqual(self.linha(encomenda)[0], "cancelada")
        self.assertEqual((self.motivos(), self.reservada()), (["aceite_sem_stock"], 0))
        self.assertEqual(self.eventos("order.owner_confirmed"), [])
        self.assertEqual(self.responder(encomenda)["desfecho"], "sem_stock")

    def test_duas_encomendas_e_uma_so_unidade_a_segunda_nao_se_cobra(self) -> None:
        self.aprovar_todas()
        primeira, segunda = self.nova()["orderId"], self.nova()["orderId"]
        with concurrent.futures.ThreadPoolExecutor(2) as tarefas:
            respostas = list(tarefas.map(self.responder, (primeira, segunda)))
        self.assertEqual(sorted(r["desfecho"] for r in respostas), ["aceite", "sem_stock"])
        self.assertEqual((self.reservada(), len(self.eventos("order.owner_confirmed"))), (1, 1))

    # ----------------------------------------------------- 7. concorrente

    def test_o_telefone_e_o_painel_ao_mesmo_tempo_so_um_decide(self) -> None:
        self.aprovar_todas()
        encomenda, dono = self.nova()["orderId"], self.dono()
        with concurrent.futures.ThreadPoolExecutor(6) as tarefas:
            futuros = [
                tarefas.submit(self.responder, encomenda, actor="agente", contact_id=dono) if i % 2
                else tarefas.submit(self.responder, encomenda, aceite=False, motivo="sem_stock")
                for i in range(6)
            ]
            respostas = [f.result() for f in futuros]
        self.assertEqual(len({r["desfecho"] for r in respostas}), 1)
        self.assertEqual(sum(r["mudou"] for r in respostas), 1)
        self.assertEqual(len(self.auditoria()), 1)
        aceite = respostas[0]["desfecho"] == "aceite"
        self.assertEqual(self.linha(encomenda), ("criada", "confirmada", True) if aceite else ("cancelada", "recusada", False))
        self.assertEqual(
            (len(self.eventos("order.owner_confirmed")), len(self.motivos()), self.reservada()),
            (1, 0, 1) if aceite else (0, 1, 0))

    # ------------------------------------------------ recusa e desistencia

    def test_o_cliente_desiste_ao_mesmo_tempo_que_a_loja_aceita(self) -> None:
        self.aprovar_todas()
        encomenda = self.nova()["orderId"]
        desistir = {"order_id": encomenda, "contact_id": self.contacto}
        with concurrent.futures.ThreadPoolExecutor(2) as tarefas:
            aceite = tarefas.submit(self.responder, encomenda)
            tarefas.submit(self.valor, "cancel-order", desistir, "agente").result()
            aceite.result()
        # Por qualquer ordem: por pagar, o cliente cancela sempre, e nada fica guardado.
        self.assertEqual((self.linha(encomenda)[0], self.reservada(), len(self.motivos())), ("cancelada", 0, 1))
        # Quem chega depois nao le que foi aceite.
        depois = self.responder(encomenda)
        self.assertEqual((depois["desfecho"], depois["mudou"]), ("cancelada", False))

    def test_a_aceite_nao_a_apanha_o_varrimento_do_prazo_da_resposta(self) -> None:
        self.aprovar_todas(prazo=60)
        encomenda = self.nova()["orderId"]
        self.responder(encomenda)
        self.cursor.execute(
            "UPDATE platform.orders_mirror SET criado_at = criado_at - interval '61 minutes', "
            " confirmacao_dono_ate = confirmacao_dono_ate - interval '61 minutes' WHERE id = %s", (encomenda,))
        self.varrer()
        self.assertEqual(self.linha(encomenda), ("criada", "confirmada", True))
        self.assertEqual((self.motivos(), self.reservada()), ([], 1))

    def test_so_se_corrige_depois_de_aceite(self) -> None:
        """A proposta nao parava o prazo da resposta: a encomenda caia com o cliente a pensar nela."""
        self.aprovar_todas()
        self.oferta(stock_quantidade=5)
        encomenda = self.nova()["orderId"]
        mudanca = {"order_id": encomenda, "motivo": "outro", "linhas": [{"sku": SKU, "qty": 2}]}
        recusada = self.valor("propose-correction", mudanca)
        self.assertEqual((recusada["feito"], recusada["motivo"]), (False, "por_aceitar"))
        self.responder(encomenda)
        self.assertTrue(self.valor("propose-correction", mudanca)["feito"])

    def test_recusada_cancela_com_a_razao_que_o_cliente_ouve(self) -> None:
        self.aprovar_todas()
        for motivo, causa in (
            ("sem_stock", "dono_recusa_sem_stock"), ("loja_fechada", "dono_recusa_loja_fechada"),
            ("entrega", "dono_recusa_entrega"), (None, "dono_recusa"),
        ):
            with self.subTest(motivo=motivo):
                encomenda = self.nova()["orderId"]
                corpo = {} if motivo is None else {"motivo": motivo}
                self.assertEqual(self.responder(encomenda, aceite=False, **corpo)["desfecho"], "recusada")
                self.assertEqual(self.linha(encomenda), ("cancelada", "recusada", False))
                self.assertEqual(self.motivos()[-1], causa)
        self.assertEqual(self.eventos("order.owner_confirmed"), [])
        codigo, _ = self.chamar(
            "decide-order", {"order_id": encomenda, "aceite": False, "motivo": "porque sim"}, actor="dono")
        self.assertEqual(codigo, 400)

    # ------------------------------------------------ a loja sem aprovacao

    def test_a_loja_que_nao_escolheu_vende_como_antes(self) -> None:
        encomenda = self.nova()["orderId"]
        self.assertEqual(self.linha(encomenda), ("criada", "nao_aplicavel", False))
        self.assertEqual((self.minutos(encomenda), self.reservada()), (None, 1))
        self.assertEqual(self.chamar("decide-order", {"order_id": encomenda, "aceite": True}, actor="dono")[0], 404)

    def test_um_artigo_a_confirmar_espera_mesmo_na_loja_que_nao_escolheu(self) -> None:
        self.oferta(stock_modo="confirmar_dono")
        encomenda = self.nova()["orderId"]
        self.assertEqual((self.linha(encomenda)[1], self.minutos(encomenda)), ("pendente", 720))
        self.assertEqual(self.responder(encomenda)["desfecho"], "aceite")
        self.assertEqual(self.eventos("order.owner_confirmed"), [{"order_id": encomenda}])

    def test_com_a_flag_desligada_nada_muda(self) -> None:
        self.aprovar_todas()
        desligado = self.lancar_com(DESLIGADO)
        encomenda = self.criar(self.confirmacao(), desligado)["orderId"]
        self.assertEqual((self.linha(encomenda)[1], self.minutos(encomenda)), ("nao_aplicavel", None))
        codigo, _ = self.chamar("decide-order", {"order_id": encomenda, "aceite": True}, desligado, "dono")
        self.assertEqual(codigo, 404)

    def test_desligar_a_flag_nao_deixa_presa_a_que_ja_esperava(self) -> None:
        self.aprovar_todas()
        encomenda = self.nova()["orderId"]
        desligado = self.lancar_com(DESLIGADO)
        [espera] = self.valor("pending-approvals", {}, com=desligado)["itens"]
        self.assertEqual(espera["orderId"], encomenda)
        resposta = self.valor("decide-order", {"order_id": encomenda, "aceite": True}, com=desligado)
        self.assertEqual(resposta["desfecho"], "aceite")
        self.assertEqual(self.eventos("order.owner_confirmed"), [{"order_id": encomenda}])
