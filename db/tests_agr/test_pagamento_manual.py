"""O pagamento manual do AGR contra o PostgreSQL, com as cadeias do modulo (KAM-318).

Os ensaios de `services/agr/tests/test_pagamento_manual.py` correm sobre um
cursor falso que devolve linhas pelo texto do SQL: nao medem um predicado. Aqui
as funcoes de `kamba_agr.tls.pagamento_manual` correm como `kamba_app`, com a RLS
e a `0032` de verdade (achado 3 da revisao adversarial do KAM-318):

| Propriedade | O que partia sem a base |
|---|---|
| o cliente so declara a cobranca do proprio pedido | o `o.contact_id` do `SQL_COBRANCAS_DO_CONTACTO` |
| a declaracao abre a `confirmar_pagamento` do dono | o `CHECK` da `0100` e o `INSERT` como `kamba_app` |
| so o dono ve a pendente | o `a.contact_id` do `SQL_PENDENTES` |
| o valor do dono paga e publica o `payment.manual_confirmed` | a `manual_confirmar` e o mapa da `0035` |
| uma accao com o prazo passado ainda se confirma | o prazo fora do `SQL_PENDENTES` (achado 2) |
"""

from __future__ import annotations

import datetime

import ligacao as ligacao_mod

import tests_agr.base  # noqa: F401 — poe o `kamba_agr` no caminho
from kamba_agr.tls import pagamento_manual as pm  # noqa: E402
from tests.factories import TECTO_DO_NIVEL_ZERO
from tests_pagamentos.base import VALOR
from tests_pagamentos.manual_base import ComConfirmacaoManual


class TestPagamentoManualDoAgr(ComConfirmacaoManual):
    def setUp(self) -> None:
        super().setUp()
        self.semente.execute(
            "SELECT contact_id::text FROM platform.orders_mirror WHERE id = %s", (self.encomenda,)
        )
        self.comprador = self.semente.fetchone()[0]
        self.semente.execute(
            "UPDATE platform.contacts SET papel = 'dono' WHERE tenant_id = %s AND contact_id = %s",
            (self.tenant, self.dono),
        )
        self._aguardar_pagamento()
        # Regista-se depois do `super().setUp()`, logo corre antes do
        # `_limpar_confirmacoes`: a FK da `owner_actions` prende o contacto dono.
        self.addCleanup(
            self.semente.execute,
            "DELETE FROM platform.owner_actions WHERE tenant_id = %s",
            (self.tenant,),
        )
        self.app = ligacao_mod.ligar("app")
        self.addCleanup(self.app.close)
        self.agora = datetime.datetime.now(datetime.timezone.utc)

    def _aguardar_pagamento(self) -> None:
        """`criada` -> `aguarda_pagamento`: o CAS e o registo, como o `transition` do COM.

        Numa ligacao propria e nao na `semente`, que e *autocommit*: o
        `order_estado_exige_log` exige os dois na mesma transaccao.
        """
        admin = ligacao_mod.ligar("admin")
        try:
            c = admin.cursor()
            c.execute(
                "UPDATE platform.orders_mirror SET estado = 'aguarda_pagamento', version = version + 1, "
                "       atualizado_at = now() "
                " WHERE tenant_id = %s AND id = %s AND estado = 'criada' RETURNING version",
                (self.tenant, self.encomenda),
            )
            (versao,) = c.fetchone()
            c.execute(
                "INSERT INTO platform.order_state_log "
                "       (tenant_id, order_id, de, para, version, causa, evento_id, actor_kind, actor_id) "
                "VALUES (%s, %s, 'criada', 'aguarda_pagamento', %s, 'charge.issued', NULL, 'ops', 'ops-1')",
                (self.tenant, self.encomenda, versao),
            )
            admin.commit()
        finally:
            admin.close()

    def test_a_loja_so_com_a_conta_manual_cobra_pela_manual(self) -> None:
        """KAM-361: a regra do `emitirReferencia` do `pay`, lida como `kamba_app`."""
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, VALOR), True)

    def test_a_conta_do_facilitador_tira_a_manual(self) -> None:
        conta = self.criar_conta(self.tenant, provider="proxypay_rps")
        for estado, esperado in (
            ("ativo", False),
            ("teste_sandbox_ok", False),
            # A suspensa nao abre a manual (achado 5 do `emissao.ts`).
            ("suspenso", False),
            ("credenciais_recebidas", True),
        ):
            with self.subTest(estado=estado):
                self.semente.execute(
                    "UPDATE platform.payment_accounts SET estado = %s WHERE id = %s", (estado, conta)
                )
                self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, VALOR), esperado)

    def test_sem_conta_manual_nao_cobra_pela_manual(self) -> None:
        self.semente.execute(
            "UPDATE platform.payment_accounts SET estado = 'credenciais_recebidas' WHERE id = %s",
            (self.conta,),
        )
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, VALOR), False)

    def test_fora_dos_tectos_do_pay_nao_cobra_pela_manual(self) -> None:
        """Achado 2 da revisao do KAM-361: acima de um tecto o `emitirManual` recusa.

        E sem cobranca nao ha instrucoes: o registo nao as pode anunciar.
        """
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, TECTO_DO_NIVEL_ZERO), True)
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, TECTO_DO_NIVEL_ZERO + 1), False)
        self.dar_limites(self.tenant, manual_max_minor=VALOR - 1)
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, VALOR), False)
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, VALOR - 1), True)
        # Sem o M-2 declarado, a `ten_tecto` da `NULL` e o `ManualProvider` recusa.
        self.dar_limites(self.tenant, manual_max_minor=None)
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, VALOR), False)

    def estado_da_cobranca(self) -> str:
        self.semente.execute("SELECT estado FROM platform.payment_charges WHERE id = %s", (self.cobranca,))
        return self.semente.fetchone()[0]

    def declarar(self, contacto: str):
        return pm.declarar(self.app, self.tenant, contacto, "wamid.declaracao", None, self.agora)

    def test_outro_contacto_nao_declara_a_cobranca_de_quem_comprou(self) -> None:
        with self.assertRaises(pm.PagamentoManualRecusadoError) as erro:
            self.declarar(self.cliente)
        self.assertEqual(erro.exception.codigo, pm.SEM_COBRANCA_MANUAL)
        self.assertEqual(self.estado_da_cobranca(), "emitida")

    def test_declarar_e_confirmar_pelas_cadeias_do_agr(self) -> None:
        declaracao = self.declarar(self.comprador)
        self.assertEqual(declaracao.desfecho, pm.DECLARADO)
        self.assertEqual(self.estado_da_cobranca(), "pendente_confirmacao")
        # Quem comprou nao ve a accao do dono; o dono ve-a.
        self.assertEqual(pm.pendentes(self.app, self.tenant, self.comprador, self.agora), [])
        [pendente] = pm.pendentes(self.app, self.tenant, self.dono, self.agora)
        self.assertEqual(pendente.charge_id, self.cobranca)
        self.assertEqual(pendente.action_id, declaracao.action_id)
        # Achado 2: com o prazo da accao passado, a pendente continua a ver-se.
        self.semente.execute(
            "UPDATE platform.owner_actions SET expira_at = now() - interval '1 hour' "
            " WHERE action_id = %s",
            (pendente.action_id,),
        )
        self.assertEqual(len(pm.pendentes(self.app, self.tenant, self.dono, self.agora)), 1)
        confirmacao = pm.confirmar(
            self.app, self.tenant, self.dono, pendente, "wamid.confirmacao", VALOR, self.agora
        )
        self.assertEqual(confirmacao.decisao, "confirma")
        self.assertEqual(self.estado_da_cobranca(), "paga")
        self.assertEqual(pm.pendentes(self.app, self.tenant, self.dono, self.agora), [])
        self.semente.execute(
            "SELECT envelope->'payload'->>'order_id' FROM platform.events_outbox "
            " WHERE tenant_id = %s AND tipo = 'payment.manual_confirmed'",
            (self.tenant,),
        )
        self.assertEqual([x[0] for x in self.semente.fetchall()], [self.encomenda])

    def test_quem_comprou_nao_confirma_o_proprio_pagamento(self) -> None:
        self.declarar(self.comprador)
        [pendente] = pm.pendentes(self.app, self.tenant, self.dono, self.agora)
        confirmacao = pm.confirmar(
            self.app, self.tenant, self.comprador, pendente, "wamid.confirmacao", VALOR, self.agora
        )
        self.assertEqual((confirmacao.decisao, confirmacao.motivo), ("rejeita", "cliente_nao_confirma"))
        # A rejeicao devolve a cobranca a `emitida` (desenho da `0032`), e nunca a paga.
        self.assertEqual(self.estado_da_cobranca(), "emitida")
