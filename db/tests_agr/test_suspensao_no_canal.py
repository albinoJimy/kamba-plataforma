"""O que ouve cada um quando a KAMBA parou as confirmacoes, contra o PostgreSQL (KAM-495).

Que ninguem confirma mede-se no `tests_pagamentos/test_suspensao_das_confirmacoes.py`. Aqui mede-se a
conversa: nao se pede uma confirmacao que se vai recusar, e o que ficou por pedir sai depois.

**O nome conta**: deixa encomendas e linhas na `audit_log`, que as descidas dos ensaios desta suite recusam. Tem de
correr depois do ultimo deles.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import confirmacoes as operacao
import ligacao as ligacao_mod
import tests_agr.base  # noqa: F401 — poe o `kamba_agr` no caminho
from kamba_agr.contexto import PERSONA_DONO
from kamba_agr.tls import confirmacoes_paradas as cp
from kamba_agr.tls import pagamento_manual as pm
from kamba_agr.tls import retidos
from kamba_agr.tls import segunda_pessoa as sp
from kamba_agr.verticais.dono import nos
from tests_agr.test_retidos_ao_dono import TestODonoOuveOQueAKambaDecidiu as _ComRetidos
from tests_agr.test_segunda_pessoa import KZ, VALOR, _ComDuasPessoas


class _ComParadas(_ComDuasPessoas):
    def parar(self, pessoa: str | None = None) -> None:
        conexao = ligacao_mod.ligar("batch")
        try:
            operacao.suspender(conexao.cursor(), self.tenant, pessoa, "whatsapp roubado", "ana")
            conexao.commit()
        finally:
            conexao.close()

    def levantar(self) -> None:
        self.semente.execute(
            "SELECT id::text FROM platform.payment_confirmation_suspensions "
            "WHERE tenant_id = %s AND levantado_at IS NULL", (self.tenant,))
        viva = self.semente.fetchone()[0]
        for quem in ("ana", "rui"):
            conexao = ligacao_mod.ligar("batch")
            try:
                operacao.levantar(conexao.cursor(), viva, "numero recuperado", "presencial", quem)
                conexao.commit()
            finally:
                conexao.close()

    def avisos(self) -> int:
        return pm.entregar_avisos(self.app, self.tenant, self.dono, self.agora)


class TestComALojaParada(_ComParadas):
    def test_o_dono_nao_recebe_o_pedido_e_recebe_o_depois_de_levantada(self) -> None:
        self.parar()
        motivos: list[str] = []
        self._declarar("wamid.paguei")
        self.assertEqual(self.textos(self.dono), [])
        self.assertEqual(
            pm.entregar_avisos(self.app, self.tenant, self.dono, self.agora, 10, motivos.append), 0)
        self.assertEqual(motivos, ["confirmacoes_paradas"])
        self.levantar()
        self.assertEqual((self.avisos(), self.avisos()), (1, 0))
        self.assertIn(self.numero, self.textos(self.dono)[0])

    def test_o_dono_que_confirma_ouve_que_esta_parada_e_o_pagamento_fica_como_estava(self) -> None:
        self._declarar("wamid.paguei")
        self.parar()
        feita = self.dono_confirma()
        self.assertEqual((feita.decisao, feita.motivo), ("rejeita", cp.MOTIVO))
        self.assertEqual(nos.frase_do_pagamento(feita), cp.PARADAS)
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.levantar()
        self.assertEqual(self.dono_confirma().decisao, "exige_segunda")

    def test_o_cliente_que_diz_que_pagou_tem_resposta(self) -> None:
        self.parar()
        self.assertEqual(self._declarar("wamid.paguei").desfecho, pm.DECLARADO)
        # A tentativa recusada nao devolve a cobranca a por pagar, que o faria ouvir que falhou.
        self.assertEqual(self.dono_confirma().motivo, cp.MOTIVO)
        self.assertEqual(self._declarar("wamid.outra-vez").desfecho, pm.JA_DECLARADO)
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual(self.textos(self.comprador), [])
        self.semente.execute(
            "SELECT count(*) FROM platform.events_outbox WHERE tenant_id = %s AND tipo = 'payment.not_completed'",
            (self.tenant,))
        self.assertEqual(self.semente.fetchone()[0], 0)

    def test_o_dono_que_repete_nao_pede_a_segunda_pessoa(self) -> None:
        self.primeira()
        self.parar()
        repetida = self.dono_confirma()
        self.assertEqual((repetida.decisao, repetida.motivo), ("rejeita", cp.MOTIVO))
        self.assertEqual(self.dito(self.segundo, sp.PEDIDO_A_SEGUNDA), 1)

    def test_a_segunda_pessoa_ouve_que_esta_parada(self) -> None:
        self.primeira()
        self.parar()
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertTrue(self.escreve(f"sobre o pedido {self.numero}"))
        self.assertEqual(self.dito(self.segundo, cp.PARADAS), 2)
        self.assertEqual(self.dito(self.segundo, sp.COMO_CONFIRMAR), 0)
        self.assertEqual(self.estado(), "pendente_confirmacao")
        # Ela tambem compra na loja: o resto da conversa segue.
        self.assertFalse(self.escreve("quero duas gravatas"))
        self.levantar()
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.estado(), "paga")

    def test_a_janela_que_ela_abre_nao_traz_o_pedido_enquanto_esta_parada(self) -> None:
        self.semente.execute(
            "UPDATE platform.conversations SET last_inbound_at = now() - interval '25 hours', "
            "window_expires_at = now() - interval '1 hour' WHERE id = %s",
            (self.conversas[self.segundo],))
        self.assertEqual(self.primeira().segunda, sp.POR_AVISAR)
        self.parar()
        self.assertFalse(self.escreve("olá"))
        self.assertEqual(self.textos(self.segundo), [])
        self.levantar()
        self.assertFalse(self.escreve("olá"))
        self.assertEqual(self.dito(self.segundo, sp.PEDIDO_A_SEGUNDA), 1)

    def test_a_porta_do_dono_diz_que_esta_parada(self) -> None:
        porta = pm.PortaDePagamentoManual(lambda: ligacao_mod.ligar("app"), incompletos=True, numerario=True)
        self._declarar("wamid.paguei")
        self.parar()
        for texto in ("não recebi", f"{self.numero} não recebi", "recebi"):
            with self.subTest(texto=texto):
                estado = {
                    "tenant_id": self.tenant, "contact_id": self.dono, "turn_id": f"wamid.{texto}",
                    "messages": [], "persona": PERSONA_DONO,
                }
                deps = SimpleNamespace(pagamentos_manuais=porta)
                original, nos._texto_do_cliente = nos._texto_do_cliente, lambda _e, t=texto: t
                try:
                    dito = asyncio.run(nos._confirmar_pagamento(deps, estado))
                finally:
                    nos._texto_do_cliente = original
                self.assertEqual(dito["draft"]["texto"], cp.PARADAS)
        self.assertEqual(self.estado(), "pendente_confirmacao")


class TestSoASegundaPessoaParada(_ComParadas):
    def test_o_dono_sabe_que_e_a_outra_pessoa_e_ela_nao_e_chamada(self) -> None:
        self.parar(self.segundo)
        self.assertEqual(self.primeira().segunda, sp.SEGUNDA_PARADA)
        self.assertEqual(self.textos(self.segundo), [])
        self.assertIn(self.numero, sp.AO_DONO[sp.SEGUNDA_PARADA].format(numero_publico=self.numero))
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.dito(self.segundo, cp.PARADAS), 1)
        self.assertEqual(self.estado(), "pendente_confirmacao")

    def test_com_outra_pessoa_registada_pede_se_a_essa(self) -> None:
        outra = self.criar_contacto(self.tenant)
        self.criar_confirmador(self.tenant, outra, "funcionario", segunda=True)
        self.conversas[outra] = self.conversa(outra)
        self.parar(self.segundo)
        self.assertEqual(self.primeira().segunda, sp.AVISADA)
        self.assertEqual(self.dito(outra, sp.PEDIDO_A_SEGUNDA), 1)
        self.assertEqual(self.textos(self.segundo), [])


class TestOLibertadoEspera(_ComParadas):
    reter, decidir, entregar = _ComRetidos.reter, _ComRetidos.decidir, _ComRetidos.entregar

    def test_libertado_antes_de_parar_so_pede_a_segunda_depois(self) -> None:
        self.reter(limiar=VALOR - 1)
        self.decidir("liberta")
        self.parar()
        self.assertEqual(self.entregar(), 0)
        self.assertEqual(self.textos(self.segundo), [])
        self.levantar()
        self.assertEqual(self.entregar(), 1)
        self.assertEqual(self.dito(self.segundo, sp.PEDIDO_A_SEGUNDA), 1)


del _ComRetidos
