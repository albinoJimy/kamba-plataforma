"""O dono confirma um pagamento no painel, contra o PostgreSQL (KAM-410).

A rota do `kamba_agr.tls.pagamento_no_painel` com as portas do processo e as funcoes da base de
verdade, como `kamba_app`. As regras do valor, dos limites e da segunda pessoa medem-se nas suites
delas; aqui, que o painel passa por elas.
"""

from __future__ import annotations

import asyncio
import uuid

import ligacao as ligacao_mod

import tests_agr.base  # noqa: F401 — poe o `kamba_agr` no caminho
from kamba_agr.tls import pagamento_manual as pm  # noqa: E402
from kamba_agr.tls import pagamento_no_painel as pn  # noqa: E402
from kamba_agr.tls import segunda_pessoa as sp  # noqa: E402
from tests import factories
from tests_agr.test_segunda_pessoa import _ComDuasPessoas
from tests_pagamentos.base import VALOR


class _ComPainel(_ComDuasPessoas):
    def setUp(self) -> None:
        super().setUp()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR)

    def painel(self, incompletos: bool = False) -> pn.PagamentoNoPainel:
        abrir = lambda: ligacao_mod.ligar("app")  # noqa: E731
        porta = pm.PortaDePagamentoManual(abrir, numerario=True, incompletos=incompletos)
        return pn.PagamentoNoPainel(sp.PortaComSegundaPessoa(porta), abrir)

    def no_painel(self, valor: int = VALOR, *, chave: str | None = None, tenant: str | None = None,
                  numero: str | None = None, incompletos: bool = False) -> dict:
        return asyncio.run(self.painel(incompletos).confirmar(
            tenant or self.tenant, numero or self.numero, valor, pn.PREFIXO_DO_PAINEL + (chave or str(uuid.uuid4()))))


class TestPagamentoNoPainel(_ComPainel):
    def confirmacoes(self) -> list[tuple]:
        self.semente.execute(
            "SELECT actor_contact_id::text, canal_msg_id, valor_declarado_minor, decisao FROM platform.manual_confirmations "
            "WHERE charge_id = %s AND fase <> 'declaracao_cliente' ORDER BY criado_at", (self.cobranca,))
        return [tuple(x) for x in self.semente.fetchall()]

    def test_a_confirmacao_fica_auditada_como_a_do_whatsapp(self) -> None:
        self._declarar("wamid.paguei")
        chave = str(uuid.uuid4())
        feito = self.no_painel(chave=chave)
        self.assertEqual((feito["outcome"], feito["decisao"], self.estado()), ("decidido", "confirma", "paga"))
        # Quem, por onde, quanto disse e o que se decidiu.
        self.assertEqual(self.confirmacoes(), [(self.dono, f"painel.pagamento.{chave}", VALOR, "confirma")])
        # O mesmo passo no livro dos pagamentos, e a accao do dono fechada.
        self.assertEqual(self.no_livro(), 1)
        self.semente.execute("SELECT estado FROM platform.owner_actions WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual([x[0] for x in self.semente.fetchall()], ["confirmada"])

    def no_livro(self) -> int:
        self.semente.execute(
            "SELECT count(*) FROM platform.payment_events WHERE charge_id = %s AND tipo_evento = 'pagamento_confirmado'", (self.cobranca,))
        return self.semente.fetchone()[0]

    def test_a_mesma_chave_outra_vez_diz_o_mesmo_e_nao_confirma_duas_vezes(self) -> None:
        self._declarar("wamid.paguei")
        chave = str(uuid.uuid4())
        primeira, repetida = self.no_painel(chave=chave), self.no_painel(chave=chave)
        self.assertEqual(repetida, primeira)
        self.assertEqual((len(self.confirmacoes()), self.no_livro()), (1, 1))

    def test_o_valor_errado_nao_confirma(self) -> None:
        self._declarar("wamid.paguei")
        feito = self.no_painel(VALOR - 100)
        self.assertEqual((feito["decisao"], feito["motivo"]), ("rejeita", "valor_nao_bate"))
        self.assertNotEqual(self.estado(), "paga")

    def test_o_mesmo_valor_outra_vez_e_uma_parte(self) -> None:
        """KAM-403: uma chave nova e outra mensagem do dono, e a mesma chave nao."""
        self._declarar("wamid.paguei")
        chave = str(uuid.uuid4())
        for _ in range(2):
            self.assertEqual(self.no_painel(VALOR - 100, chave=chave, incompletos=True)["decisao"], "rejeita")
        self.assertEqual(self.no_painel(VALOR - 100, incompletos=True)["decisao"], "parcial")

    def test_acima_do_limiar_falta_a_segunda_pessoa(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1)
        self._declarar("wamid.paguei")
        feito = self.no_painel()
        self.assertEqual((feito["decisao"], feito["segunda"]), ("exige_segunda", sp.AVISADA))
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual(self.dito(self.segundo, sp.PEDIDO_A_SEGUNDA), 1)

    def test_sem_o_cliente_dizer_que_pagou_uma_transferencia_nao_se_confirma(self) -> None:
        self.assertEqual(self.no_painel(), {"outcome": "nao_encontrado"})
        self.assertEqual(self.confirmacoes(), [])

    def test_a_loja_ao_lado_nao_confirma_este_pedido(self) -> None:
        self._declarar("wamid.paguei")
        chave = str(uuid.uuid4())
        vizinha = factories.tenant(self.semente)
        self.addCleanup(self.semente.execute, "DELETE FROM platform.tenants WHERE id = %s", (vizinha,))
        dono = factories.contacto(self.semente, vizinha)
        self.addCleanup(self.semente.execute, "DELETE FROM platform.contacts WHERE tenant_id = %s", (vizinha,))
        self.semente.execute("UPDATE platform.contacts SET papel = 'dono' WHERE contact_id = %s", (dono,))
        self.assertEqual(self.no_painel(tenant=vizinha), {"outcome": "nao_encontrado"})
        self.assertEqual((self.confirmacoes(), self.estado()), ([], "pendente_confirmacao"))
        # Nem com a chave que a loja certa ja usou.
        self.no_painel(chave=chave)
        self.assertEqual(self.no_painel(tenant=vizinha, chave=chave), {"outcome": "nao_encontrado"})
