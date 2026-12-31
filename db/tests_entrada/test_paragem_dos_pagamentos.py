"""Uma encomenda ou um pagamento feitos enquanto o `pay` ou o `com-pagamentos` estao parados (KAM-464).

Numa instalacao em `staging` estes dois servicos param cerca de um minuto (`docs/evidencia/KAM-459.md`
§7). Aqui param-se os processos de producao, contra PostgreSQL e fila reais, e mede-se que o trabalho
espera na fila e se faz depois, com efeito uma so vez:

    parados              o evento sai publicado, ninguem o le, e o arranque seguinte aplica-o
    parados com ordem    `SIGTERM` com um trabalho a meio: acaba-o e sai com 0
    mortos a meio        `SIGKILL` antes do COMMIT: reverte, e a fila torna a entregar
    mortos depois        `SIGKILL` depois do COMMIT e antes de a fila o saber: a segunda entrega e um
                         duplicado, sem efeito

A cobranca e a da conta `manual`, que nao chama facilitador nenhum. O aviso de pagamento que se perde
com o `pay` parado e a fila do ProxyPay: ensaia-se com o servidor falso dele, em
`services/pay/tests/callback.test.ts`. Nada aqui e um dado real.
"""

from __future__ import annotations

import time
import uuid

import ligacao
from tests import factories
from tests_entrada import node
from tests_entrada.test_circuito_da_paga import QTY, STOCK, TOTAL, ComLojaEEncomenda
from tests_entrada.test_entrada import esperar_por
from tests_entrada.test_produtor import CONSUMER, PUBLICACAO
from tests_integracao.base import url_da_base

#: O BullMQ so torna a entregar um trabalho cujo processo morreu depois de a tranca dele caducar
#: (30 s) e da volta que o procura (30 s). Tolerancia, e nao alvo.
REENTREGA = 120
#: Quanto se olha para uma encomenda que nao se pode mexer, com o servico parado.
QUIETA = 3
#: Acima dos 3 s de um pedido e dos 5 s do consumo (`ligacoes_pg.ts`).
ALEM_DOS_LIMITES = 7


class TestAParagemDosPagamentos(ComLojaEEncomenda):
    @classmethod
    def _arrancar_processos(cls) -> None:
        cls.addClassCleanup(cls._apagar_subscricao_do_pay)
        cursor = cls._admin.cursor()
        # As linhas que o `db/subscricoes.py` poe para o `pay`.
        for tipo in ("order.created", "order.cancelled", "order.expired"):
            cursor.execute(
                "INSERT INTO platform.evt_subscricoes "
                "(consumer, tipo, versao_max, finalidade, activo, exige_ordem) "
                "VALUES ('pay', %s, 1, 'transacao', true, false) ON CONFLICT DO NOTHING",
                (tipo,),
            )
        super()._arrancar_processos()
        # O `payment.reference_issued` do `pay` e o da v2, como em `db/subscricoes.py`.
        cursor.execute(
            "UPDATE platform.evt_subscricoes SET versao_max = 2 WHERE consumer = %s AND tipo = %s",
            (CONSUMER, "payment.reference_issued"),
        )
        cls.pay = cls._lancar_pay()

    @classmethod
    def _apagar_subscricao_do_pay(cls) -> None:
        admin = ligacao.ligar("admin")
        try:
            admin.cursor().execute("DELETE FROM platform.evt_subscricoes WHERE consumer = 'pay'")
            admin.commit()
        finally:
            admin.close()

    @classmethod
    def _lancar_pay(cls) -> node.Processo:
        return cls._lancar("services/pay", "src/server.ts", "pay", "PORT", {
            "KAMBA_PAY_DB_URL": url_da_base("pay_encomendas"),
            "KAMBA_PAY_HOOKS_DB_URL": url_da_base("pay_hooks"),
            "HOST": "127.0.0.1",
        })

    @classmethod
    def _lancar_consumidor(cls) -> node.Processo:
        return cls._lancar(
            "services/com", "src/payments/consumidor.ts", "compag", "COM_PAGAMENTOS_PORT",
            {
                "KAMBA_COM_PAGAMENTOS_CONSUMER": CONSUMER,
                "KAMBA_COM_DB_URL": node.url_da_base("app"),
                "KAMBA_COM_OPS_DB_URL": node.url_da_base("batch"),
            },
        )

    def setUp(self) -> None:
        super().setUp()
        # Um ensaio que falhou a meio deixa um deles parado: o seguinte nao herda isso.
        if not self.pay.vivo():
            type(self).pay = self._lancar_pay()
        if not self.consumidor.vivo():
            type(self).consumidor = self._lancar_consumidor()

    # ------------------------------------------------------------- sementes

    def _loja_manual(self) -> tuple[str, str]:
        """A loja do circuito, com o nivel de confianca e a conta `manual` que o `pay` cobra."""
        tenant, contacto = self._loja()
        factories.confianca(self.cursor, tenant)
        self.cursor.execute(
            "INSERT INTO platform.payment_accounts (id, beneficiary_kind, tenant_id, provider, webhook_token, "
            " liquidacao_destino, estado, manual_instrucoes) "
            "VALUES (%s, 'pme', %s, 'manual', gen_random_uuid()::text, 'conta_pme_fora_plataforma', 'ativo', "
            " 'Conta de ensaio')",
            (str(uuid.uuid4()), tenant),
        )
        return tenant, contacto

    def _confirmar(self, tenant: str, encomenda: str) -> None:
        self._emitir(tenant, encomenda, "payment.confirmed", {
            "provider": "manual", "referencia": "ensaio-464", "valor_minor": TOTAL, "currency": "AOA",
            "autenticacao": {"authn_method": "hmac", "authn_ok": True},
        })

    # ------------------------------------------------------------- leituras

    def _cobrancas(self, encomenda: str) -> list[tuple]:
        self.cursor.execute(
            "SELECT estado, provider FROM platform.payment_charges WHERE order_id = %s", (encomenda,),
        )
        return [tuple(linha) for linha in self.cursor.fetchall()]

    def _exigir_estado(self, tenant: str, encomenda: str, estado: str, prazo: float) -> None:
        self.assertTrue(
            esperar_por(lambda: self._estado(encomenda) == estado, prazo),
            f"nao chegou a {estado}: {self._fotografia(tenant, encomenda)}{self._registos()}",
        )

    def _exigir_uma_cobranca(self, tenant: str, encomenda: str) -> None:
        self.assertEqual(self._cobrancas(encomenda), [("emitida", "manual")], self._registos())
        foto = self._fotografia(tenant, encomenda)
        self.assertEqual(foto["eventos"].get("payment.reference_issued"), 1, foto)
        self.assertEqual(foto["reservas"], [("ativa", QTY, True)], foto)
        self.assertEqual(foto["dlq"], 0, foto)

    def _exigir_uma_paga(self, tenant: str, encomenda: str) -> None:
        foto = self._fotografia(tenant, encomenda)
        self.assertEqual([p[1] for p in foto["passos"]], ["aguarda_pagamento", "paga"], foto)
        self.assertEqual(foto["reservas"], [("consumida", QTY, True)], foto)
        self.assertEqual(foto["stock"], (STOCK - QTY, 0), foto)
        self.assertEqual(foto["eventos"].get("order.paid"), 1, foto)
        self.assertEqual(foto["dlq"], 0, foto)

    def _publicado(self, tenant: str) -> None:
        self.assertTrue(
            esperar_por(lambda: self._nao_publicados(tenant) == 0, PUBLICACAO),
            f"o publicador nao publicou{self._registos()}",
        )

    # ----------------------------------------------------- prender a meio

    def _prender(self, sql: str, argumentos: tuple = ()):
        """Uma transaccao de ensaio que segura uma tranca: o consumo fica a meio, a espera dela."""
        presa = ligacao.ligar("admin")
        self.addCleanup(presa.close)
        presa.cursor().execute(sql, argumentos)
        return presa

    def _prender_encomenda(self, encomenda: str):
        return self._prender("SELECT 1 FROM platform.orders_mirror WHERE id = %s FOR UPDATE", (encomenda,))

    def _prender_ledger(self):
        """Deixa gravar a cobranca (transaccao propria) e para no facto, que e a do consumo."""
        return self._prender("LOCK TABLE platform.payment_events IN SHARE MODE")

    def _maior_espera(self, aplicacao: str, segundos: float) -> float:
        """A espera mais longa por uma tranca, vista durante `segundos`."""
        maior, fim = 0.0, time.monotonic() + segundos
        while time.monotonic() < fim:
            self.cursor.execute(
                "SELECT coalesce(max(extract(epoch FROM clock_timestamp() - query_start)), 0) FROM pg_stat_activity "
                " WHERE application_name = %s AND wait_event_type = 'Lock'",
                (aplicacao,),
            )
            maior = max(maior, float(self.cursor.fetchone()[0]))
            time.sleep(0.1)
        return maior

    def _exigir_a_meio(self, *aplicacoes: str) -> None:
        """Todas presas **ao mesmo tempo**: cada uma desiste da tranca aos 5 s e volta a tentar (KAM-494)."""

        def presas() -> bool:
            self.cursor.execute(
                "SELECT count(DISTINCT application_name) FROM pg_stat_activity "
                " WHERE application_name = ANY(%s) AND wait_event_type = 'Lock'",
                (list(aplicacoes),),
            )
            return int(self.cursor.fetchone()[0]) == len(aplicacoes)

        self.assertTrue(esperar_por(presas, PUBLICACAO), f"{aplicacoes} nao ficaram a meio{self._registos()}")

    # -------------------------------------------------------------- ensaios

    def test_parados_a_encomenda_e_o_pagamento_esperam_e_fazem_se_uma_vez(self) -> None:
        tenant, contacto = self._loja_manual()

        self.pay.parar()
        encomenda = self._criar_encomenda(tenant, contacto)
        self._publicado(tenant)
        time.sleep(QUIETA)
        self.assertEqual(self._estado(encomenda), "criada")
        self.assertEqual(self._cobrancas(encomenda), [])
        type(self).pay = self._lancar_pay()
        self._exigir_estado(tenant, encomenda, "aguarda_pagamento", PUBLICACAO)
        self._exigir_uma_cobranca(tenant, encomenda)

        self.consumidor.parar()
        self._confirmar(tenant, encomenda)
        self._publicado(tenant)
        time.sleep(QUIETA)
        self.assertEqual(self._estado(encomenda), "aguarda_pagamento")
        type(self).consumidor = self._lancar_consumidor()
        self._exigir_estado(tenant, encomenda, "paga", PUBLICACAO)
        self._exigir_uma_paga(tenant, encomenda)

    def test_a_ordem_de_parar_a_meio_deixa_acabar_o_trabalho(self) -> None:
        tenant, contacto = self._loja_manual()

        presa = self._prender_ledger()
        encomenda = self._criar_encomenda(tenant, contacto)
        self._exigir_a_meio("pay")
        self.addCleanup(self.pay.parar)
        self.pay.pedir_que_pare()
        time.sleep(1)
        presa.rollback()
        self.assertEqual(self.pay.popen.wait(timeout=30), 0, self.pay.diagnostico())
        self.assertEqual(self._cobrancas(encomenda), [("emitida", "manual")], self.pay.diagnostico())
        self._exigir_estado(tenant, encomenda, "aguarda_pagamento", PUBLICACAO)
        self._exigir_uma_cobranca(tenant, encomenda)

        self._provar(tenant, encomenda)
        presa = self._prender_encomenda(encomenda)
        self._confirmar(tenant, encomenda)
        self._exigir_a_meio("com:pagamentos")
        self.addCleanup(self.consumidor.parar)
        self.consumidor.pedir_que_pare()
        time.sleep(1)
        presa.rollback()
        self.assertEqual(self.consumidor.popen.wait(timeout=30), 0, self.consumidor.diagnostico())
        self.assertEqual(self._estado(encomenda), "paga", self.consumidor.diagnostico())
        self._exigir_uma_paga(tenant, encomenda)

    def test_presos_alem_do_prazo_desistem_e_fazem_se_uma_vez(self) -> None:
        """KAM-539: a base presa mais tempo do que os limites. A fila repete, e o dinheiro conta uma vez."""
        tenant, contacto = self._loja_manual()
        presa = self._prender_ledger()
        encomenda = self._criar_encomenda(tenant, contacto)
        self._exigir_a_meio("pay")
        time.sleep(ALEM_DOS_LIMITES)
        presa.rollback()
        self._exigir_estado(tenant, encomenda, "aguarda_pagamento", REENTREGA)
        self._exigir_uma_cobranca(tenant, encomenda)

        # E antes de a cobranca se gravar, que e numa ligacao do conjunto do `pay`: nenhuma espera passa dos 3 s.
        outra, contacto = self._loja_manual()
        presa = self._prender("LOCK TABLE platform.payment_charges IN SHARE MODE")
        a_cobrar = self._criar_encomenda(outra, contacto)
        self._exigir_a_meio("pay")
        self.assertLess(self._maior_espera("pay", ALEM_DOS_LIMITES), 4, self.pay.diagnostico())
        presa.rollback()
        self._exigir_estado(outra, a_cobrar, "aguarda_pagamento", REENTREGA)
        self._exigir_uma_cobranca(outra, a_cobrar)

        self._provar(tenant, encomenda)
        presa = self._prender_encomenda(encomenda)
        self._confirmar(tenant, encomenda)
        self._exigir_a_meio("com:pagamentos")
        time.sleep(ALEM_DOS_LIMITES)
        presa.rollback()
        self._exigir_estado(tenant, encomenda, "paga", REENTREGA)
        self._exigir_uma_paga(tenant, encomenda)

    def test_mortos_antes_de_gravar_a_fila_torna_a_entregar(self) -> None:
        paga, contacto = self._loja_manual()
        a_pagar = self._criar_encomenda(paga, contacto)
        self._exigir_estado(paga, a_pagar, "aguarda_pagamento", PUBLICACAO)
        self._provar(paga, a_pagar)
        nova, contacto = self._loja_manual()

        ledger = self._prender_ledger()
        a_cobrar = self._criar_encomenda(nova, contacto)
        self._exigir_a_meio("pay")
        encomenda = self._prender_encomenda(a_pagar)
        self._confirmar(paga, a_pagar)
        self._exigir_a_meio("com:pagamentos")

        self.pay.matar()
        self.consumidor.matar()
        ledger.rollback()
        encomenda.rollback()
        # A cobranca gravou-se antes, na transaccao dela; o facto e o consumo reverteram.
        self.assertEqual(self._cobrancas(a_cobrar), [("iniciada", "manual")])
        self.assertEqual(self._estado(a_pagar), "aguarda_pagamento")

        type(self).pay = self._lancar_pay()
        type(self).consumidor = self._lancar_consumidor()
        self._exigir_estado(paga, a_pagar, "paga", REENTREGA)
        self._exigir_uma_paga(paga, a_pagar)
        self._exigir_estado(nova, a_cobrar, "aguarda_pagamento", REENTREGA)
        self._exigir_uma_cobranca(nova, a_cobrar)

    def test_mortos_depois_de_gravar_a_segunda_entrega_nao_repete(self) -> None:
        paga, contacto = self._loja_manual()
        a_pagar = self._criar_encomenda(paga, contacto)
        self._exigir_estado(paga, a_pagar, "aguarda_pagamento", PUBLICACAO)
        self._provar(paga, a_pagar)
        nova, contacto = self._loja_manual()

        ledger = self._prender_ledger()
        a_cobrar = self._criar_encomenda(nova, contacto)
        self._exigir_a_meio("pay")
        encomenda = self._prender_encomenda(a_pagar)
        self._confirmar(paga, a_pagar)
        self._exigir_a_meio("pay", "com:pagamentos")

        # A fila deixa de aceitar escritas: os dois gravam, e nenhum consegue dize-lo a fila.
        self.fila.comando("CLIENT", "PAUSE", "60000", "WRITE")
        try:
            ledger.rollback()
            encomenda.rollback()
            self._exigir_estado(paga, a_pagar, "paga", 10)
            self.assertTrue(
                esperar_por(lambda: self._cobrancas(a_cobrar) == [("emitida", "manual")], 10),
                self._registos(),
            )
            self.pay.matar()
            self.consumidor.matar()
        finally:
            self.fila.comando("CLIENT", "UNPAUSE")

        type(self).pay = self._lancar_pay()
        type(self).consumidor = self._lancar_consumidor()
        # A segunda entrega diz-se no registo de cada um: sem ela, este ensaio nao media nada.
        for processo in (self.pay, self.consumidor):
            self.assertTrue(
                esperar_por(
                    lambda p=processo: any(l.get("outcome") == "consumo_duplicado" for l in p.linhas()), REENTREGA,
                ),
                f"nao houve segunda entrega{processo.diagnostico()}",
            )
        self._exigir_uma_paga(paga, a_pagar)
        self._exigir_estado(nova, a_cobrar, "aguarda_pagamento", PUBLICACAO)
        self._exigir_uma_cobranca(nova, a_cobrar)
