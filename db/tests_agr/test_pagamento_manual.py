"""O pagamento manual do AGR contra o PostgreSQL, com as cadeias do modulo (KAM-318).

Os ensaios de `services/agr/tests/test_pagamento_manual.py` correm sobre um
cursor falso que devolve linhas pelo texto do SQL: nao medem um predicado. Aqui
as funcoes de `kamba_agr.tls.pagamento_manual` correm como `kamba_app`, com a RLS
e a `0032` de verdade (achado 3 da revisao adversarial do KAM-318):

| Propriedade | O que partia sem a base |
|---|---|
| o cliente so declara a cobranca do proprio pedido | o `o.contact_id` do `SQL_COBRANCAS_DO_CONTACTO` |
| a declaracao abre a `confirmar_pagamento` do dono | o `CHECK` da `0100` e o `INSERT` como `kamba_app` |
| so o dono ve a pendente | o `_DO_DONO_VIGENTE` do `SQL_PENDENTES` |
| o valor do dono paga e publica o `payment.manual_confirmed` | a `manual_confirmar` e o mapa da `0035` |
| uma accao com o prazo passado ainda se confirma | o prazo fora do `SQL_PENDENTES` (achado 2) |
"""

from __future__ import annotations

import datetime
import uuid

import ligacao as ligacao_mod

import tests_agr.base  # noqa: F401 — poe o `kamba_agr` no caminho
from kamba_agr.tls import pagamento_manual as pm  # noqa: E402
from kamba_agr.tls import pagamentos_incompletos as incompletos  # noqa: E402
from kamba_core import tenant_guard  # noqa: E402
from tests import factories
from tests.factories import TECTO_DO_NIVEL_ZERO
from tests_pagamentos.base import VALOR
from tests_pagamentos.manual_base import ComConfirmacaoManual


class _ComPedidoAEspera(ComConfirmacaoManual):
    """A encomenda de quem comprou em `aguarda_pagamento`, o dono e a ligacao `kamba_app`."""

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

    def _aguardar_pagamento(self, encomenda: str | None = None) -> None:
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
                (self.tenant, encomenda or self.encomenda),
            )
            (versao,) = c.fetchone()
            c.execute(
                "INSERT INTO platform.order_state_log "
                "       (tenant_id, order_id, de, para, version, causa, evento_id, actor_kind, actor_id) "
                "VALUES (%s, %s, 'criada', 'aguarda_pagamento', %s, 'charge.issued', NULL, 'ops', 'ops-1')",
                (self.tenant, encomenda or self.encomenda, versao),
            )
            admin.commit()
        finally:
            admin.close()


class TestPagamentoManualDoAgr(_ComPedidoAEspera):
    def test_a_loja_so_com_a_conta_manual_cobra_pela_manual(self) -> None:
        """KAM-361: a regra do `emitirReferencia` do `pay`, lida como `kamba_app`."""
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, VALOR), True)

    def test_a_conta_do_facilitador_tira_a_manual(self) -> None:
        conta = self.criar_conta(self.tenant, provider="proxypay_rps")
        for estado, esperado, escolhida in (
            # KAM-400: escolhido um meio da manual, a do facilitador ja nao ganha.
            ("ativo", False, True),
            ("teste_sandbox_ok", False, True),
            # A suspensa nao abre a manual (achado 5 do `emissao.ts`), nem escolhida.
            ("suspenso", False, False),
            ("credenciais_recebidas", True, True),
        ):
            with self.subTest(estado=estado):
                self.semente.execute(
                    "UPDATE platform.payment_accounts SET estado = %s WHERE id = %s", (estado, conta)
                )
                self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, VALOR), esperado)
                self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, VALOR, escolhida=True), escolhida)

    def test_sem_conta_manual_nao_cobra_pela_manual(self) -> None:
        self.semente.execute(
            "UPDATE platform.payment_accounts SET estado = 'credenciais_recebidas' WHERE id = %s",
            (self.conta,),
        )
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, VALOR), False)

    def test_a_conta_vazia_de_uma_loja_nova_so_cobra_em_dinheiro(self) -> None:
        """KAM-595: sem para onde transferir, nao se anunciam instrucoes que o `pay` nao vai mandar."""
        def vale(**como: bool) -> bool:
            return pm.cobra_pela_manual(self.app, self.tenant, VALOR, **como)

        for instrucoes, transferencia in ((None, False), ("  ", False), ("Conta de ensaio", True)):
            with self.subTest(instrucoes=instrucoes):
                self.semente.execute(
                    "UPDATE platform.payment_accounts SET manual_instrucoes = %s WHERE id = %s", (instrucoes, self.conta))
                self.assertIs(vale(), transferencia)
                self.assertIs(vale(escolhida=True), transferencia)
                self.assertIs(vale(escolhida=True, numerario=True), True)

    def test_fora_dos_tectos_do_pay_nao_cobra_pela_manual(self) -> None:
        """Achado 2 da revisao do KAM-361: acima de um tecto o `emitirManual` recusa.

        E sem cobranca nao ha instrucoes: o registo nao as pode anunciar.
        """
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, TECTO_DO_NIVEL_ZERO), True)
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, TECTO_DO_NIVEL_ZERO + 1), False)
        # KAM-676: com o limite do que esta por entregar, quem paga em dinheiro so leva o do plano.
        self.semente.execute("UPDATE platform.trust_level SET por_entregar_max_minor = %s WHERE tenant_id = %s",
                             (TECTO_DO_NIVEL_ZERO * 5, self.tenant))
        self.dar_limites(self.tenant, manual_max_minor=TECTO_DO_NIVEL_ZERO + 1)
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, TECTO_DO_NIVEL_ZERO + 1), False)
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, TECTO_DO_NIVEL_ZERO + 1, numerario=True), True)
        self.assertIs(pm.cobra_pela_manual(self.app, self.tenant, TECTO_DO_NIVEL_ZERO + 2, numerario=True), False)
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
        # KAM-368, criterio 3: a accao fora do prazo fecha `expirada`, e nao fica `pendente`.
        self.semente.execute(
            "SELECT estado FROM platform.owner_actions WHERE action_id = %s", (pendente.action_id,)
        )
        self.assertEqual(self.semente.fetchone()[0], "expirada")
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


class TestONumerarioNaBase(_ComPedidoAEspera):
    """KAM-401: o dono acha o pedido pelo numero e confirma o dinheiro, com e sem «paguei»."""

    def setUp(self) -> None:
        super().setUp()
        self.pedido = self.criar_encomenda(self.tenant, total_minor=VALOR)
        self._aguardar_pagamento(self.pedido)
        self.numerario = self.criar_cobranca(
            self.tenant, self.conta, provider="manual", metodo="cod",
            order_id=self.pedido, amount_minor=VALOR,
        )
        self.semente.execute(
            "SELECT numero_publico, contact_id::text FROM platform.orders_mirror WHERE id = %s", (self.pedido,)
        )
        self.numero, self.quem_comprou = self.semente.fetchone()

    def procurar(self, numero: str | None = None, tenant: str | None = None):
        return pm.numerario_do_pedido(self.app, tenant or self.tenant, self.dono, numero or self.numero)

    def receber(self, pendente: pm.Pendente, valor: int = VALOR, msg: str = "wamid.recebi"):
        return pm.confirmar(
            self.app, self.tenant, self.dono, pendente, msg, valor, self.agora, numerario_ligado=True
        )

    def test_sem_paguei_o_dono_acha_o_pedido_e_confirma(self) -> None:
        lido = self.procurar(self.numero.lower())
        self.assertEqual(lido.pendente, pm.Pendente(None, self.numerario, self.numero, True))
        # Um engano nao move a cobranca, e a mensagem seguinte confirma.
        errado = self.receber(lido.pendente, VALOR - 100, "wamid.engano")
        self.assertEqual((errado.decisao, errado.motivo), ("rejeita", "valor_nao_bate"))
        certo = self.receber(self.procurar().pendente)
        self.assertEqual(
            certo, pm.Confirmacao("confirma", None, self.numero, False, True, estado="paga")
        )
        self.assertEqual(self.procurar(), pm.NumerarioDoPedido(self.numero, None, pago=True))

    def test_com_paguei_a_accao_do_dono_fecha(self) -> None:
        declarado = pm.declarar(
            self.app, self.tenant, self.quem_comprou, "wamid.paguei", self.numero, self.agora
        )
        self.assertEqual(declarado.desfecho, pm.DECLARADO)
        [pendente] = pm.pendentes(self.app, self.tenant, self.dono, self.agora)
        self.assertEqual(pendente, pm.Pendente(declarado.action_id, self.numerario, self.numero, True, self.dono))
        self.assertEqual(self.procurar().pendente, pendente)
        self.assertEqual(self.receber(pendente).decisao, "confirma")
        self.assertEqual(pm.pendentes(self.app, self.tenant, self.dono, self.agora), [])

    def test_o_paguei_depois_do_prazo_acha_o_pedido_fechado(self) -> None:
        def declarar(pedido=None, contacto=self.quem_comprou, com_prazo=True):
            return pm.declarar(
                self.app, self.tenant, contacto, "wamid.tarde", pedido, self.agora, com_prazo=com_prazo
            )

        with tenant_guard.tx(self.app, self.tenant) as cursor:
            cursor.execute(
                "SELECT estado_novo FROM platform.append_payment_event(p_charge_id => %s, "
                "p_tipo_evento => 'cobranca_expirada', p_account_id => %s, p_valor_minor => %s, "
                "p_authn_method => 'sistema', p_authn_ok => true, p_decisao => 'informativo', "
                "p_motivo => 'ensaio', p_actor_kind => 'sistema', p_payload => '{}'::jsonb)",
                (self.numerario, self.conta, VALOR),
            )
        fechado = pm.Declaracao(pm.FORA_DO_PRAZO, self.numero, order_id=self.pedido)
        self.assertEqual(declarar(), fechado)
        self.assertEqual(declarar(self.numero.lower()), fechado)
        # Sem a flag, e de outro contacto, fica como estava.
        for opcoes in ({"com_prazo": False}, {"contacto": self.cliente, "pedido": self.numero}):
            with self.assertRaises(pm.PagamentoManualRecusadoError):
                declarar(**opcoes)

    def test_a_transferencia_e_a_outra_loja_nao_se_acham(self) -> None:
        self.semente.execute(
            "SELECT numero_publico FROM platform.orders_mirror WHERE id = %s", (self.encomenda,)
        )
        self.assertIsNone(self.procurar(self.semente.fetchone()[0]))
        self.assertIsNone(self.procurar(tenant=self.criar_tenant()))


class TestAEscolhaDaCobrancaNaBase(_ComPedidoAEspera):
    """O «paguei» de 2026-12-16 em `staging`, contra a base (emenda ao KAM-318).

    O mesmo contacto com dois pedidos: o da manha ja declarado, o da tarde
    `emitida`. Corre como `kamba_app`, com a RLS, a `0032` e o `ORDER BY` do
    `SQL_COBRANCAS_DO_CONTACTO` de verdade.
    """

    def _outro_pedido(self, contacto: str, *, a_nascer: bool = False) -> tuple[str, str]:
        """Uma segunda encomenda do `contacto` a espera, com cobranca manual `emitida`.

        `a_nascer` (KAM-535): fica em `criada`, como antes de o COM saber da cobranca.
        """
        self.semente.execute(
            "INSERT INTO platform.orders_mirror "
            "(tenant_id, contact_id, intent_key, total_minor, lines_snapshot) "
            "VALUES (%s, %s, %s, %s, '[]'::jsonb) RETURNING id, numero_publico",
            (self.tenant, contacto, f"intent-{uuid.uuid4().hex[:12]}", VALOR),
        )
        encomenda, numero = self.semente.fetchone()
        encomenda = str(encomenda)
        self._encomendas.append(encomenda)
        if not a_nascer:
            self._aguardar_pagamento(encomenda)
        cobranca = self.criar_cobranca(
            self.tenant, self.conta, provider="manual", metodo="manual", order_id=encomenda
        )
        self.nova = encomenda
        return cobranca, numero

    def _estado(self, cobranca: str) -> str:
        self.semente.execute("SELECT estado FROM platform.payment_charges WHERE id = %s", (cobranca,))
        return self.semente.fetchone()[0]

    def _declarar(self, pedido: str | None = None, canal: str = "wamid.tarde"):
        return pm.declarar(
            self.app, self.tenant, self.comprador, canal, pedido, self.agora, escolher_por_declarar=True
        )

    def test_dois_pedidos_um_declarado_declara_o_outro(self) -> None:
        self.assertEqual(self._declarar(canal="wamid.manha").desfecho, pm.DECLARADO)
        tarde, numero = self._outro_pedido(self.comprador)
        declaracao = self._declarar()
        self.assertEqual((declaracao.desfecho, declaracao.numero_publico), (pm.DECLARADO, numero))
        self.assertEqual(self._estado(tarde), "pendente_confirmacao")
        self.assertEqual(self._estado(self.cobranca), "pendente_confirmacao")

    def test_sem_a_flag_o_mesmo_caso_pergunta_qual(self) -> None:
        self._declarar(canal="wamid.manha")
        tarde, _numero = self._outro_pedido(self.comprador)
        declaracao = pm.declarar(self.app, self.tenant, self.comprador, "wamid.tarde", None, self.agora)
        self.assertEqual(declaracao.desfecho, pm.QUAL_PEDIDO)
        self.assertEqual(self._estado(tarde), "emitida")

    def test_duas_emitidas_pergunta_qual(self) -> None:
        tarde, _numero = self._outro_pedido(self.comprador)
        self.assertEqual(self._declarar(), pm.Declaracao(pm.QUAL_PEDIDO))
        self.assertEqual(self._estado(tarde), "emitida")
        self.assertEqual(self._estado(self.cobranca), "emitida")

    def test_com_outro_pedido_a_nascer_pergunta_qual(self) -> None:
        """KAM-535: a cobranca do segundo ja nasceu, e a encomenda ainda nao espera pagamento."""
        tarde, numero = self._outro_pedido(self.comprador, a_nascer=True)
        qual = pm.Declaracao(pm.QUAL_PEDIDO, a_nascer=(numero,))
        # O PAY grava a `iniciada` numa transaccao e a `emitida` noutra.
        for estado in ("iniciada", "emitida"):
            self.semente.execute("UPDATE platform.payment_charges SET estado = %s WHERE id = %s", (estado, tarde))
            self.assertEqual(self._declarar(), qual, estado)
        self.assertEqual(self._declarar(pedido=numero), qual, "ainda nao se declara")
        self.assertEqual((self._estado(self.cobranca), self._estado(tarde)), ("emitida", "emitida"))
        # Quem diz o numero do primeiro declara esse; depois disso, sem numero, volta-se a perguntar.
        self.semente.execute("SELECT numero_publico FROM platform.orders_mirror WHERE id = %s", (self.encomenda,))
        self.assertEqual(self._declarar(pedido=self.semente.fetchone()[0]).desfecho, pm.DECLARADO)
        self.assertEqual(self._declarar(canal="wamid.outra"), qual)
        self._aguardar_pagamento(self.nova)
        declaracao = self._declarar(canal="wamid.fim")
        self.assertEqual((declaracao.desfecho, declaracao.numero_publico), (pm.DECLARADO, numero))

    def test_um_pedido_sem_cobranca_ou_de_outra_pessoa_nao_faz_perguntar(self) -> None:
        """O que espera que a loja confirme o preco fica horas em `criada`, e nao se pode pagar."""
        self._outro_pedido(self.cliente, a_nascer=True)
        sem_cobranca = self.criar_encomenda(self.tenant, total_minor=VALOR)
        self.semente.execute(
            "UPDATE platform.orders_mirror SET contact_id = %s WHERE id = %s", (self.comprador, sem_cobranca)
        )
        fechada, _numero = self._outro_pedido(self.comprador, a_nascer=True)
        self.semente.execute("UPDATE platform.payment_charges SET estado = 'cancelada' WHERE id = %s", (fechada,))
        self.assertEqual(self._declarar().desfecho, pm.DECLARADO)
        self.assertEqual(self._estado(self.cobranca), "pendente_confirmacao")

    def test_um_pedido_preso_deixa_de_fazer_perguntar(self) -> None:
        presa, _numero = self._outro_pedido(self.comprador, a_nascer=True)
        self.semente.execute(
            "UPDATE platform.payment_charges SET criado_at = now() - interval '11 minutes' WHERE id = %s", (presa,)
        )
        self.assertEqual(self._declarar().desfecho, pm.DECLARADO)

    def test_o_que_fechou_por_prazo_nao_responde_pelo_que_esta_a_nascer(self) -> None:
        self.semente.execute(
            "UPDATE platform.payment_charges SET estado = 'expirada', valid_until = %s WHERE id = %s",
            (self.agora, self.cobranca),
        )
        def declarar():
            return pm.declarar(
                self.app, self.tenant, self.comprador, "wamid.p", None, self.agora,
                escolher_por_declarar=True, com_prazo=True,
            )
        self.assertEqual(declarar().desfecho, pm.FORA_DO_PRAZO)
        self._outro_pedido(self.comprador, a_nascer=True)
        with self.assertRaises(pm.PagamentoManualRecusadoError):
            declarar()

    def test_o_que_fechou_ao_lado_de_um_por_pagar_faz_perguntar(self) -> None:
        """KAM-584: o aviso do prazo manda escrever «ja paguei», e declarava-se o outro pedido."""
        tarde, numero = self._outro_pedido(self.comprador)
        self.semente.execute(
            "UPDATE platform.payment_charges SET estado = 'expirada', valid_until = %s WHERE id = %s",
            (self.agora + datetime.timedelta(hours=1), self.cobranca),
        )
        self.semente.execute(
            "SELECT o.id::text, o.numero_publico FROM platform.orders_mirror o "
            "JOIN platform.payment_charges c ON c.order_id = o.id WHERE c.id = %s", (self.cobranca,)
        )
        fechado = pm.FechadoPorPrazo(*self.semente.fetchone())

        def declarar(pedido=None):
            return pm.declarar(
                self.app, self.tenant, self.comprador, "wamid.p584", pedido, self.agora,
                escolher_por_declarar=True, com_prazo=True,
            )

        self.assertEqual(declarar(), pm.Declaracao(pm.QUAL_PEDIDO, fora_do_prazo=(fechado,)))
        self.assertEqual(self._estado(tarde), "emitida")
        self.assertEqual(declarar(fechado.numero_publico).desfecho, pm.FORA_DO_PRAZO)
        # Quem fez o segundo pedido ja com o primeiro fechado fala do segundo.
        self.semente.execute(
            "UPDATE platform.payment_charges SET valid_until = criado_at - interval '1 minute' WHERE id = %s",
            (self.cobranca,),
        )
        self.semente.execute(
            "UPDATE platform.payment_charges SET criado_at = now() WHERE id = %s", (tarde,)
        )
        declarado = declarar()
        self.assertEqual((declarado.desfecho, declarado.numero_publico), (pm.DECLARADO, numero))

    def test_a_resposta_so_com_a_referencia_declara_esse(self) -> None:
        tarde, numero = self._outro_pedido(self.comprador)
        declaracao = self._declarar(pedido=numero.lower())
        self.assertEqual((declaracao.desfecho, declaracao.numero_publico), (pm.DECLARADO, numero))
        self.assertEqual(self._estado(tarde), "pendente_confirmacao")
        self.assertEqual(self._estado(self.cobranca), "emitida")

    def test_quem_se_fundiu_noutro_contacto_continua_a_dizer_que_pagou(self) -> None:
        """KAM-482: o pedido ficou com o contacto antigo, e quem escreve agora e o que ficou."""
        self.addCleanup(factories.desfazer_fusoes, self.semente, self.tenant)
        antigo, self.comprador = self.comprador, self.cliente
        with self.assertRaises(pm.PagamentoManualRecusadoError):
            self._declarar()
        factories.fundir_contacto(self.semente, self.tenant, antigo, self.cliente)
        self.assertEqual(self._declarar().desfecho, pm.DECLARADO)
        self.assertEqual(self._estado(self.cobranca), "pendente_confirmacao")

    def test_a_referencia_de_outro_contacto_nao_declara(self) -> None:
        """Com um pedido declarado e outro `emitida`, como a 16-12: a referencia
        alheia nao escolhe a `emitida` do proprio contacto (achado 1 da revisao)."""
        self._declarar(canal="wamid.manha")
        tarde, _numero = self._outro_pedido(self.comprador)
        alheia, numero_alheio = self._outro_pedido(self.cliente)
        self.assertEqual(self._declarar(pedido=numero_alheio), pm.Declaracao(pm.QUAL_PEDIDO))
        self.assertEqual(self._estado(tarde), "emitida")
        self.assertEqual(self._estado(alheia), "emitida")



class _ComConversaDoDono(_ComPedidoAEspera):
    """A conversa do dono em modo `bot`, com a janela fechada ha uma hora."""

    def setUp(self) -> None:
        super().setUp()
        canal = factories.canal(self.semente, self.tenant)
        self.conversa_do_dono = str(uuid.uuid4())
        self.semente.execute(
            "INSERT INTO platform.conversations "
            "(id, tenant_id, contact_id, channel_id, mode, last_inbound_at, window_expires_at) "
            "VALUES (%s, %s, %s, %s, 'bot', now() - interval '25 hours', now() - interval '1 hour')",
            (self.conversa_do_dono, self.tenant, self.dono, canal),
        )
        # Antes do `_limpar_confirmacoes`, que apaga os contactos (as FK).
        self.addCleanup(self._limpar_conversa)

    def _limpar_conversa(self) -> None:
        for tabela in ("agent_replies", "conversations", "tenant_channels"):
            self.semente.execute(f"DELETE FROM platform.{tabela} WHERE tenant_id = %s", (self.tenant,))

    def _abrir_a_janela(self) -> None:
        self.semente.execute(
            "UPDATE platform.conversations SET last_inbound_at = now(), "
            "window_expires_at = now() + interval '24 hours' WHERE id = %s",
            (self.conversa_do_dono,),
        )

    def _declarar(self, canal: str):
        return pm.declarar(
            self.app, self.tenant, self.comprador, canal, None, self.agora, escolher_por_declarar=True
        )

    def _avisos(self) -> list[tuple[str, str]]:
        self.semente.execute(
            "SELECT chave, contact_id::text FROM platform.agent_replies WHERE tenant_id = %s",
            (self.tenant,),
        )
        return [tuple(linha) for linha in self.semente.fetchall()]

    def _chave(self) -> str:
        self.semente.execute(
            "SELECT id FROM platform.manual_confirmations WHERE charge_id = %s AND fase = 'declaracao_cliente'",
            (self.cobranca,),
        )
        return f"pagamento:{self.cobranca}:{self.semente.fetchone()[0]}:aviso_ao_dono"

    def _respostas_publicadas(self) -> int:
        self.semente.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s AND tipo = 'agent.replied'",
            (self.tenant,),
        )
        return self.semente.fetchone()[0]


class TestOReavisoAoDonoNaBase(_ComConversaDoDono):
    """O aviso perdido com a janela do dono fechada (`staging`, 2026-12-17; emenda ao KAM-318).

    A cobranca foi declarada com a janela fechada, e o `avisar_o_dono` nao
    escreveu nada; o «paguei» repetido dava `ja_declarado` sem o pedir outra vez.
    Aqui corre como `kamba_app`, com a `manual_confirmations` e o `ON CONFLICT`
    da `agent_replies` de verdade.
    """

    def test_o_aviso_perdido_sai_no_paguei_repetido(self) -> None:
        self.assertEqual(self._declarar("wamid.primeiro").desfecho, pm.DECLARADO)
        self.assertEqual(self._avisos(), [])
        self._abrir_a_janela()
        self.assertEqual(self._declarar("wamid.segundo").desfecho, pm.JA_DECLARADO)
        self.assertEqual(self._avisos(), [(self._chave(), self.dono)])
        self.assertEqual(self._respostas_publicadas(), 1)

    def test_o_aviso_ja_enviado_nao_se_repete(self) -> None:
        self._abrir_a_janela()
        self.assertEqual(self._declarar("wamid.primeiro").desfecho, pm.DECLARADO)
        self.assertEqual(self._avisos(), [(self._chave(), self.dono)])
        self.assertEqual(self._declarar("wamid.segundo").desfecho, pm.JA_DECLARADO)
        self.assertEqual(self._avisos(), [(self._chave(), self.dono)])
        self.assertEqual(self._respostas_publicadas(), 1)


class TestAEntregaQuandoVoltaNaBase(_ComConversaDoDono):
    """KAM-368, via (b) do fundador: o aviso retido sai quando o dono escreve.

    O cliente declara com a janela do dono fechada e nao repete o «paguei»; o
    dono escreve (o CHR empurra-lhe a janela) e o `entregar_avisos` grava o aviso
    com a chave da declaracao. Como `kamba_app`, com a RLS, a `manual_confirmations`
    e o `ON CONFLICT` da `agent_replies` de verdade.
    """

    def _entregar(self, contacto: str | None = None) -> int:
        return pm.entregar_avisos(self.app, self.tenant, contacto or self.dono, self.agora)

    def test_o_aviso_retido_sai_quando_o_dono_volta(self) -> None:
        motivos: list[str] = []
        declaracao = pm.declarar(
            self.app, self.tenant, self.comprador, "wamid.paguei", None, self.agora, suprimido=motivos.append
        )
        self.assertEqual(declaracao.desfecho, pm.DECLARADO)
        # Criterio 1: o aviso que nao saiu deixa o motivo.
        self.assertEqual((self._avisos(), motivos), ([], [pm.orcamento.AVISO_JANELA_FECHADA]))
        # Com a janela ainda fechada, nada sai.
        self.assertEqual(self._entregar(), 0)
        self.assertEqual(self._avisos(), [])
        self._abrir_a_janela()
        self.assertEqual(self._entregar(), 1)
        self.assertEqual(self._avisos(), [(self._chave(), self.dono)])
        self.assertEqual(self._respostas_publicadas(), 1)
        # A mensagem seguinte do dono nao o repete.
        self.assertEqual(self._entregar(), 0)
        self.assertEqual(self._respostas_publicadas(), 1)

    def test_depois_do_silencio_o_dono_ainda_e_avisado_e_ainda_responde(self) -> None:
        """KAM-403: a cobranca volta a por pagar as 23 horas, e o dono que so aparece depois tem de a poder decidir."""
        pm.declarar(self.app, self.tenant, self.comprador, "wamid.paguei", None, self.agora)
        self.semente.execute(
            "UPDATE platform.manual_confirmations SET criado_at = criado_at - interval '23 hours' WHERE charge_id = %s",
            (self.cobranca,),
        )
        cursor = self.cursor_papel("pay_encomendas", self.tenant)
        cursor.execute("SELECT platform.confirmacao_manual_sem_resposta(%s)", (self.cobranca,))
        self.assertTrue(cursor.fetchone()[0])
        cursor.connection.commit()
        self._abrir_a_janela()
        self.assertEqual(self._entregar(), 0, "com a flag desligada, como antes")
        self.assertEqual(pm.pendentes(self.app, self.tenant, self.dono, self.agora), [])
        self.assertEqual(
            pm.entregar_avisos(self.app, self.tenant, self.dono, self.agora, incompletos=True), 1
        )
        [pendente] = pm.pendentes(self.app, self.tenant, self.dono, self.agora, incompletos=True)
        self.assertEqual(pendente.charge_id, self.cobranca)
        self.assertTrue(incompletos.recusar(self.app, self.tenant, self.dono, self.cobranca, "wamid.nao"))
        self.assertEqual(pm.pendentes(self.app, self.tenant, self.dono, self.agora, incompletos=True), [])

    def test_o_aviso_que_ja_saiu_nao_se_repete(self) -> None:
        self._abrir_a_janela()
        pm.declarar(self.app, self.tenant, self.comprador, "wamid.paguei", None, self.agora)
        self.assertEqual(self._entregar(), 0)
        self.assertEqual(self._respostas_publicadas(), 1)

    def test_so_o_dono_recebe(self) -> None:
        pm.declarar(self.app, self.tenant, self.comprador, "wamid.paguei", None, self.agora)
        self._abrir_a_janela()
        self.assertEqual(self._entregar(self.comprador), 0)
        self.assertEqual(self._avisos(), [])

    def _motivo(self) -> list[str]:
        motivos: list[str] = []
        pm.declarar(
            self.app, self.tenant, self.comprador, "wamid.paguei", None, self.agora, suprimido=motivos.append
        )
        return motivos

    def test_so_fora_do_modo_bot_o_motivo_e_esse(self) -> None:
        # Achado 4 da revisao: o `ORDER BY (c.mode = 'bot')` contra a base.
        self._abrir_a_janela()
        self.semente.execute(
            "UPDATE platform.conversations SET mode = 'humano' WHERE id = %s", (self.conversa_do_dono,)
        )
        self.assertEqual(self._motivo(), [pm.orcamento.AVISO_FORA_DO_BOT])
        self.assertEqual(self._avisos(), [])

    def test_sem_conversa_o_motivo_e_esse(self) -> None:
        self.semente.execute(
            "DELETE FROM platform.conversations WHERE id = %s", (self.conversa_do_dono,)
        )
        self.assertEqual(self._motivo(), [pm.orcamento.AVISO_SEM_CONVERSA])

    def test_uma_cobranca_confirmada_ja_nao_avisa(self) -> None:
        pm.declarar(self.app, self.tenant, self.comprador, "wamid.paguei", None, self.agora)
        [pendente] = pm.pendentes(self.app, self.tenant, self.dono, self.agora)
        pm.confirmar(self.app, self.tenant, self.dono, pendente, "wamid.confirmo", VALOR, self.agora)
        self._abrir_a_janela()
        self.assertEqual(self._entregar(), 0)
        self.assertEqual(self._avisos(), [])


class TestOPedidoJaPagoNaBase(_ComPedidoAEspera):
    """O numero de um pedido pago na resposta ao «qual pedido?» (emenda de 17-12 ao KAM-318).

    Corre como `kamba_app`, com a RLS e o `orders_mirror` de verdade. O comprador
    tem duas cobrancas `emitida` (por isso a pergunta) e um pedido ja pago.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tarde, _ = TestAEscolhaDaCobrancaNaBase._outro_pedido(self, self.comprador)  # type: ignore[arg-type]

    def _pedido_pago(self, contacto: str) -> str:
        """Uma encomenda do `contacto` ja `paga`: o estado escreve-se como `admin`, com o registo."""
        self.semente.execute(
            "INSERT INTO platform.orders_mirror "
            "(tenant_id, contact_id, intent_key, total_minor, lines_snapshot) "
            "VALUES (%s, %s, %s, %s, '[]'::jsonb) RETURNING id, numero_publico",
            (self.tenant, contacto, f"intent-{uuid.uuid4().hex[:12]}", VALOR),
        )
        encomenda, numero = self.semente.fetchone()
        encomenda = str(encomenda)
        self._encomendas.append(encomenda)
        self._aguardar_pagamento(encomenda)
        # `paga` exige um evento do PAY com recibo de consumo, a confirmacao no registo dele e actor `sistema`
        # (KAM-044): a semente de `tests_encomendas` faz o mesmo.
        evento = factories.recibo_do_pagamento(self.semente, self.tenant, encomenda)
        self.addCleanup(
            self.semente.execute, "DELETE FROM platform.events_consumed WHERE event_id = %s", (evento,)
        )
        admin = ligacao_mod.ligar("admin")
        try:
            c = admin.cursor()
            c.execute(
                "UPDATE platform.orders_mirror SET estado = 'paga', paga_at = now(), "
                "       paga_via = 'manual_auditado', version = version + 1, "
                "       atualizado_at = now() WHERE tenant_id = %s AND id = %s RETURNING version",
                (self.tenant, encomenda),
            )
            (versao,) = c.fetchone()
            c.execute(
                "INSERT INTO platform.order_state_log "
                "       (tenant_id, order_id, de, para, version, causa, evento_id, actor_kind, actor_id) "
                "VALUES (%s, %s, 'aguarda_pagamento', 'paga', %s, 'payment.confirmed', %s, 'sistema', 'pay')",
                (self.tenant, encomenda, versao, evento),
            )
            admin.commit()
        finally:
            admin.close()
        return numero

    def _declarar(self, pedido: str | None, escolher: bool = True):
        return pm.declarar(
            self.app, self.tenant, self.comprador, "wamid.resposta", pedido, self.agora,
            escolher_por_declarar=escolher,
        )

    def _emitidas(self) -> list[str]:
        self.semente.execute(
            "SELECT estado FROM platform.payment_charges WHERE id IN (%s, %s)", (self.cobranca, self.tarde)
        )
        return sorted(e for (e,) in self.semente.fetchall())

    def test_o_pedido_pago_do_proprio_contacto_e_ja_pago(self) -> None:
        numero = self._pedido_pago(self.comprador)
        self.assertEqual(self._declarar(numero.lower()), pm.Declaracao(pm.JA_PAGO, numero))
        self.assertEqual(self._emitidas(), ["emitida", "emitida"])

    def test_um_numero_que_nao_existe_continua_qual_pedido(self) -> None:
        self.assertEqual(self._declarar("ZZZZZZZZ"), pm.Declaracao(pm.QUAL_PEDIDO))

    def test_o_pedido_pago_de_outro_contacto_nao_se_revela(self) -> None:
        numero = self._pedido_pago(self.cliente)
        self.assertEqual(self._declarar(numero), pm.Declaracao(pm.QUAL_PEDIDO))
        self.assertEqual(self._emitidas(), ["emitida", "emitida"])

    def test_sem_a_flag_o_pedido_pago_continua_qual_pedido(self) -> None:
        numero = self._pedido_pago(self.comprador)
        self.assertEqual(self._declarar(numero, escolher=False), pm.Declaracao(pm.QUAL_PEDIDO))
