"""Um valor solto no WhatsApp depois de o dono responder no painel, contra o PostgreSQL (KAM-525).

O caminho inteiro: a pergunta do aviso, a confirmacao pela rota do painel e a mensagem do dono pelo
no `confirm` do grafo dele, com as funcoes da base de verdade. Dois clientes com pedidos do mesmo
valor: o dono confirma o primeiro no painel, e o valor que depois escreve no WhatsApp nao pode
confirmar o segundo.
"""

from __future__ import annotations

import asyncio
import datetime
import uuid
from types import SimpleNamespace
from unittest import mock

import ligacao as ligacao_mod

import tests_agr.base  # noqa: F401 — poe o `kamba_agr` no caminho
from kamba_agr.contexto import PERSONA_DONO
from kamba_agr.tls import pagamento_manual as pm
from kamba_agr.tls import resposta_no_painel as rp
from kamba_agr.tls import segunda_pessoa as sp
from kamba_agr.validador.normalizacao import kz_display
from kamba_agr.verticais.dono import nos
from tests.factories import contacto as novo_contacto
from tests_agr.test_pagamento_no_painel import _ComPainel
from tests_agr.test_segunda_pessoa import KZ
from tests_pagamentos.base import VALOR


class _DoisPedidos(_ComPainel):
    """O pedido de sempre, e o de outro cliente com o mesmo total."""

    incompletos = True

    def setUp(self) -> None:
        super().setUp()
        self.outro_cliente = novo_contacto(self.semente, self.tenant)
        self.semente.execute(
            "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot) "
            "VALUES (%s, %s, %s, %s, '[]'::jsonb) RETURNING id::text, numero_publico",
            (self.tenant, self.outro_cliente, f"intent-{uuid.uuid4().hex[:12]}", VALOR),
        )
        encomenda, self.outro_numero = self.semente.fetchone()
        self._encomendas.append(encomenda)
        self._aguardar_pagamento(encomenda)
        self.outra = self.criar_cobranca(
            self.tenant, self.conta, provider="manual", metodo="manual", order_id=encomenda, amount_minor=VALOR)

    def fechar_a_janela(self) -> None:
        self.semente.execute(
            "UPDATE platform.conversations SET last_inbound_at = now() - interval '25 hours', "
            "window_expires_at = now() - interval '1 hour' WHERE id = %s", (self.conversas[self.dono],))

    def outro_paga(self) -> None:
        pm.declarar(self.app, self.tenant, self.outro_cliente, "wamid.outro-paguei", None, self.agora, incompletos=True)

    def dono_escreve(self, texto: str, *, entrega: bool = False) -> str:
        """A mensagem chega e abre a janela; com `entrega`, os avisos retidos saem antes da resposta."""
        self.semente.execute(
            "UPDATE platform.conversations SET last_inbound_at = clock_timestamp(), "
            "window_expires_at = clock_timestamp() + interval '24 hours' WHERE id = %s", (self.conversas[self.dono],))
        if entrega:
            self.assertGreater(pm.entregar_avisos(self.app, self.tenant, self.dono, self.agora, incompletos=True), 0)
        porta = sp.PortaComSegundaPessoa(
            pm.PortaDePagamentoManual(lambda: ligacao_mod.ligar("app"), numerario=True, incompletos=True))
        estado = {
            "tenant_id": self.tenant, "contact_id": self.dono, "turn_id": f"wamid.{uuid.uuid4().hex}",
            "persona": PERSONA_DONO, "input_kind": "text", "messages": [{"role": "user", "content": texto}],
        }
        deps = SimpleNamespace(pagamentos_manuais=porta, orcamentos=None, tools=None)
        return asyncio.run(nos._confirmar_pagamento(deps, estado))["draft"]["texto"]


class TestOValorSoltoDepoisDoPainel(_DoisPedidos):
    def test_nao_confirma_o_pedido_de_outro_cliente(self) -> None:
        self._declarar("wamid.paguei")
        self.outro_paga()
        self.assertEqual(self.no_painel(incompletos=True)["decisao"], "confirma")
        for _ in range(2):  # insistir nao confirma, nem conta como uma parte
            dito = self.dono_escreve(str(KZ))
            self.assertEqual(self.estado(self.outra), "pendente_confirmacao", dito)
            self.assertIn(f"{self.outro_numero} <valor>", dito)
        # Com o numero do pedido, confirma-se.
        self.assertIn(self.outro_numero, self.dono_escreve(f"{self.outro_numero} {KZ}"))
        self.assertEqual(self.estado(self.outra), "paga")

    def test_depois_de_uma_parte_no_painel_tambem_nao(self) -> None:
        self._declarar("wamid.paguei")
        self.outro_paga()
        for _ in range(2):
            feito = self.no_painel(VALOR - 100, incompletos=True)
        self.assertEqual(feito["decisao"], "parcial")
        self.assertIn(f"{self.outro_numero} <valor>", self.dono_escreve(str(KZ)))
        self.assertEqual(self.estado(self.outra), "pendente_confirmacao")

    def test_de_uma_parte_o_dono_ouve_o_que_registou_e_a_soma_mas_nunca_o_que_falta(self) -> None:
        """KAM-645: os valores vem da base, e o que falta nao se diz (KAM-403)."""
        self._declarar("wamid.paguei")
        numero = self.numero
        for valor, soma in ((1000, 1000), (500, 1500)):
            # A primeira vez e engano, a segunda regista.
            self.assertNotIn("Registei", self.dono_escreve(f"{numero} {valor}"))
            dito = self.dono_escreve(f"{numero} {valor}")
            self.assertIn(f"Registei {kz_display(valor * 100)} do pagamento", dito)
            self.assertIn(f"Ao todo já recebeu {kz_display(soma * 100)},", dito)
            falta = VALOR - soma * 100
            self.assertNotIn(str(falta // 100), dito.replace(" ", ""))

    def test_uma_pergunta_mais_nova_do_que_a_resposta_no_painel_responde_se_como_sempre(self) -> None:
        self._declarar("wamid.paguei")
        self.no_painel(incompletos=True)
        self.outro_paga()
        self.assertIn(self.outro_numero, self.dono_escreve(str(KZ)))
        self.assertEqual(self.estado(self.outra), "paga")

    def test_uma_pergunta_que_o_dono_ainda_nao_leu_nao_se_responde_com_um_valor_solto(self) -> None:
        """A janela fecha depois da primeira pergunta, e a segunda so sai no turno em que ele escreve."""
        self._declarar("wamid.paguei")
        self.fechar_a_janela()
        self.assertEqual(self.no_painel(incompletos=True)["decisao"], "confirma")
        self.outro_paga()
        self.assertIn(f"{self.outro_numero} <valor>", self.dono_escreve(str(KZ), entrega=True))
        self.assertEqual(self.estado(self.outra), "pendente_confirmacao")
        # Agora ja a leu, e e a ultima que tem a frente.
        self.dono_escreve(str(KZ))
        self.assertEqual(self.estado(self.outra), "paga")

    def test_o_valor_errado_no_painel_tambem_deixa_a_pergunta_dele(self) -> None:
        """Sem os pagamentos incompletos, a recusa tira o primeiro da espera, e sobrava o outro."""
        self._declarar("wamid.paguei")
        self.outro_paga()
        self.assertEqual(self.no_painel(VALOR - 100)["decisao"], "rejeita")
        self.assertIn(f"{self.outro_numero} <valor>", self.dono_escreve(str(KZ)))
        self.assertEqual(self.estado(self.outra), "pendente_confirmacao")

    def test_sem_nada_a_espera_ouve_que_ja_respondeu(self) -> None:
        self._declarar("wamid.paguei")
        self.no_painel(incompletos=True)
        self.assertEqual(
            self.dono_escreve(str(KZ)), f"{rp.NADA_MUDOU} {rp.DE_QUALQUER_OUTRO}".format(respondido=self.numero))
        amanha = self.agora + rp.VALIDADE_DA_RESPOSTA + datetime.timedelta(minutes=5)
        self.assertIsNone(rp.ler(self.app, self.tenant, self.dono, None, amanha))

    def test_o_sim_pede_o_numero_do_pedido_e_nao_so_o_valor(self) -> None:
        self._declarar("wamid.paguei")
        self.outro_paga()
        self.no_painel(incompletos=True)
        self.assertIn(f"{self.outro_numero} <valor>", self.dono_escreve("sim, está pago"))

    def test_o_que_se_confirmou_no_whatsapp_nao_conta(self) -> None:
        self._declarar("wamid.paguei")
        self.outro_paga()
        self.dono_escreve(f"{self.numero} {KZ}")
        self.assertIsNone(rp.ler(self.app, self.tenant, self.dono, self.outra, self.agora))

    def test_a_loja_ao_lado_nao_le_a_resposta_desta(self) -> None:
        self._declarar("wamid.paguei")
        self.no_painel(incompletos=True)
        self.assertIsNone(rp.ler(self.app, str(uuid.uuid4()), self.dono, None, self.agora))


class TestAConversaDizQueJaRespondeu(_DoisPedidos):
    def test_depois_de_confirmar_no_painel_a_pergunta_deixa_de_ser_a_ultima(self) -> None:
        self._declarar("wamid.paguei")
        self.assertIn(pm.DESAFIO, self.textos(self.dono)[-1])
        chave = str(uuid.uuid4())
        for _ in range(2):  # o mesmo pedido repetido nao o diz duas vezes
            self.no_painel(chave=chave, incompletos=True)
        self.assertEqual(self.textos(self.dono)[-1], rp.CONFIRMADO.format(numero_publico=self.numero))
        self.assertEqual(self.dito(self.dono, rp.CONFIRMADO), 1)

    def test_o_valor_errado_deixa_a_pergunta_por_responder(self) -> None:
        self._declarar("wamid.paguei")
        self.no_painel(VALOR - 100, incompletos=True)
        self.assertEqual(len(self.textos(self.dono)), 1)
        self.no_painel(VALOR - 100, incompletos=True)
        self.assertEqual(self.dito(self.dono, rp.PARTE), 1)

    def test_acima_do_limiar_diz_que_ainda_nao_esta_pago(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1)
        self._declarar("wamid.paguei")
        self.no_painel(incompletos=True)
        self.assertEqual(self.dito(self.dono, rp.POR_CONCLUIR), 1)

    def test_sem_a_pergunta_ter_saido_nada_se_diz(self) -> None:
        self.fechar_a_janela()
        self._declarar("wamid.paguei")
        self._abrir_a_janela()
        self.assertEqual(self.no_painel(incompletos=True)["decisao"], "confirma")
        self.assertEqual(self.textos(self.dono), [])

    def test_uma_falha_ao_dizer_nao_desfaz_a_confirmacao(self) -> None:
        self._declarar("wamid.paguei")
        with mock.patch.object(rp, "dizer_na_conversa", side_effect=RuntimeError("a base caiu")):
            self.assertEqual(self.no_painel(incompletos=True)["decisao"], "confirma")
        self.assertEqual(self.estado(), "paga")

    def test_em_numerario_retido_manda_confirmar_outra_vez_amanha(self) -> None:
        self._declarar("wamid.paguei")
        for numerario, texto in ((True, rp.RETIDO_EM_NUMERARIO), (False, rp.POR_CONCLUIR)):
            rp.dizer_na_conversa(self.app, self.tenant, self.dono, self.cobranca, self.numero, "retem", numerario,
                                 f"painel.pagamento.{uuid.uuid4()}", self.agora)
            self.assertEqual(self.dito(self.dono, texto), 1)
