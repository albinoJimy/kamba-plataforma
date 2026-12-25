"""A segunda pessoa confirma um pagamento pelo WhatsApp, contra o PostgreSQL (KAM-433).

As cadeias do `kamba_agr.tls.segunda_pessoa` correm como `kamba_app`, com a RLS, a `0032` e a
`0117` de verdade. O dono ja confirma pelos ensaios do `test_pagamento_manual.py`; aqui mede-se o
que vem depois do `exige_segunda`.

| Classe de falha | O ensaio |
|---|---|
| repeticao | a mesma mensagem duas vezes da um pagamento e uma resposta |
| ordem | o dono repete antes da segunda pessoa, e a ronda nao se perde |
| parcial | a janela fechada: o dono fica a saber, e o pedido sai quando ela escreve |
| recusa da base | o valor errado, o limite diario |
| pessoa errada | quem comprou, quem nao pode, a outra loja, a desactivada |
| ambiguo | dois a espera, um valor solto, um numero de outro pedido |
| concorrencia | dois confirmadores ao mesmo tempo |
"""

from __future__ import annotations

import datetime
import threading
import uuid
from dataclasses import dataclass

import ligacao as ligacao_mod

import tests_agr.base  # noqa: F401 — poe o `kamba_agr` no caminho
from kamba_agr.tls import pagamento_manual as pm  # noqa: E402
from kamba_agr.tls import segunda_pessoa as sp  # noqa: E402
from tests import factories
from tests_agr.test_pagamento_manual import _ComConversaDoDono
from tests_pagamentos.base import VALOR

KZ = VALOR // 100


@dataclass(frozen=True)
class Mensagem:
    tenant_id: str
    contact_id: str
    conversation_id: str
    turn_id: str
    persona: str = "cliente"


class _ComDuasPessoas(_ComConversaDoDono):
    """Uma transferencia um centimo acima do limiar, e as duas conversas com a janela aberta."""

    incompletos = False

    def setUp(self) -> None:
        super().setUp()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1)
        self._abrir_a_janela()
        self.conversas = {self.dono: self.conversa_do_dono, self.segundo: self.conversa(self.segundo)}
        self.numero = self.numero_de(self.encomenda)

    def conversa(self, contacto: str) -> str:
        conversa = str(uuid.uuid4())
        self.semente.execute("SELECT id FROM platform.tenant_channels WHERE tenant_id = %s", (self.tenant,))
        canal = self.semente.fetchone()[0]
        self.semente.execute(
            "INSERT INTO platform.conversations "
            "(id, tenant_id, contact_id, channel_id, mode, last_inbound_at, window_expires_at) "
            "VALUES (%s, %s, %s, %s, 'bot', now(), now() + interval '24 hours')",
            (conversa, self.tenant, contacto, canal),
        )
        return conversa

    def numero_de(self, encomenda: str) -> str:
        self.semente.execute("SELECT numero_publico FROM platform.orders_mirror WHERE id = %s", (encomenda,))
        return self.semente.fetchone()[0]

    def em_numerario(self) -> tuple[str, str]:
        encomenda = self.criar_encomenda(self.tenant, total_minor=VALOR)
        self._aguardar_pagamento(encomenda)
        cobranca = self.criar_cobranca(
            self.tenant, self.conta, provider="manual", metodo="cod", order_id=encomenda, amount_minor=VALOR
        )
        return cobranca, self.numero_de(encomenda)

    def dono_confirma(self, valor: int = VALOR, pendente: pm.Pendente | None = None) -> pm.Confirmacao:
        if pendente is None:
            pendente = next(
                p for p in pm.pendentes(self.app, self.tenant, self.dono, self.agora)
                if p.numero_publico == self.numero
            )
        return sp.confirmar_pelo_dono(
            self.app, self.tenant, self.dono, pendente, f"wamid.{uuid.uuid4().hex}", valor, self.agora,
            numerario_ligado=True, incompletos=self.incompletos,
        )

    def primeira(self) -> pm.Confirmacao:
        self._declarar("wamid.paguei")
        return self.dono_confirma()

    def escreve(self, texto: str, contacto: str | None = None, msg: str | None = None, ligacao=None) -> bool:
        contacto = contacto or self.segundo
        if contacto not in self.conversas:
            self.conversas[contacto] = self.conversa(contacto)
        mensagem = Mensagem(self.tenant, contacto, self.conversas[contacto], msg or f"wamid.{uuid.uuid4().hex}")
        return sp.tratar(
            ligacao or self.app, mensagem, texto, self.agora, numerario_ligado=True, incompletos=self.incompletos
        )

    def estado(self, cobranca: str | None = None) -> str:
        self.semente.execute(
            "SELECT estado FROM platform.payment_charges WHERE id = %s", (cobranca or self.cobranca,)
        )
        return self.semente.fetchone()[0]

    def textos(self, contacto: str) -> list[str]:
        self.semente.execute(
            "SELECT texto FROM platform.agent_replies WHERE tenant_id = %s AND contact_id = %s "
            "ORDER BY criado_at, reply_id", (self.tenant, contacto))
        return [x[0] for x in self.semente.fetchall()]

    def dito(self, contacto: str, modelo: str, numero: str | None = None) -> int:
        return self.textos(contacto).count(modelo.format(numero_publico=numero or self.numero))


class TestASegundaPessoaConfirma(_ComDuasPessoas):
    def test_as_duas_pessoas_e_so_entao_esta_pago(self) -> None:
        primeira = self.primeira()
        self.assertEqual((primeira.decisao, primeira.segunda), ("exige_segunda", sp.AVISADA))
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual(self.dito(self.segundo, sp.PEDIDO_A_SEGUNDA), 1)
        # Nenhum texto diz o valor: ela tem de o ver por si.
        self.assertNotIn(str(KZ), " ".join(self.textos(self.segundo)))
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.estado(), "paga")
        self.assertEqual(self.fases(self.cobranca)[-1][0], "segunda_aprovacao")
        self.assertEqual(self.dito(self.segundo, sp.CONFIRMADO), 1)
        self.assertEqual(self.dito(self.dono, sp.CONFIRMADO_AO_DONO), 1)
        # A accao do dono fecha-se em nome dele.
        self.semente.execute("SELECT estado FROM platform.owner_actions WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual([x[0] for x in self.semente.fetchall()], ["confirmada"])

    def test_ate_ao_limiar_uma_pessoa_chega(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR)
        self.assertEqual((self.primeira().decisao, self.estado()), ("confirma", "paga"))
        self.assertEqual(self.textos(self.segundo), [])

    def test_as_formas_de_escrever(self) -> None:
        for forma in ("{n}: {v}", "Pedido {n} {v} Kz", "{v} {n}"):
            with self.subTest(forma):
                cobranca, numero = self.em_numerario()
                alvo = pm.numerario_do_pedido(self.app, self.tenant, self.dono, numero).pendente
                self.assertEqual(self.dono_confirma(pendente=alvo).decisao, "exige_segunda")
                self.assertTrue(self.escreve(forma.format(n=numero, v=KZ)))
                self.assertEqual(self.estado(cobranca), "paga")

    def test_a_mesma_mensagem_duas_vezes_da_um_pagamento_e_uma_resposta(self) -> None:
        self.primeira()
        for _ in range(2):
            self.assertTrue(self.escreve(f"{self.numero} {KZ}", msg="wamid.igual"))
        self.assertEqual(self.estado(), "paga")
        self.assertEqual([f[0] for f in self.fases(self.cobranca)].count("segunda_aprovacao"), 1)
        self.assertEqual(self.dito(self.segundo, sp.CONFIRMADO), 1)
        self.assertEqual(self.dito(self.segundo, sp.NAO_ESPERA), 0)

    def test_o_dono_repete_e_a_ronda_nao_se_perde(self) -> None:
        self.primeira()
        for valor in (VALOR, VALOR - 100):
            outra = self.dono_confirma(valor)
            self.assertEqual((outra.decisao, outra.segunda), ("exige_segunda", sp.AVISADA))
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual(self.dito(self.segundo, sp.PEDIDO_A_SEGUNDA), 1, "um aviso por dia")
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.estado(), "paga")

    def test_com_os_incompletos_o_dono_corrige_o_valor_que_escreveu_a_mais(self) -> None:
        """KAM-403. Sem isto, a segunda pessoa so fechava o pedido repetindo o engano dele."""
        self.incompletos = True
        self._declarar("wamid.paguei")
        self.assertEqual(self.dono_confirma(VALOR + 100).decisao, "rejeita")
        self.assertEqual(self.dono_confirma(VALOR + 100).segunda, sp.AVISADA)
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.estado(), "pendente_confirmacao", "o valor dela nao e o que ele disse")
        self.assertEqual(self.dono_confirma().segunda, sp.AVISADA)
        self.assertEqual(self.dono_confirma().decisao, "exige_segunda", "repetir continua a nao confirmar")
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.estado(), "paga")

    def test_o_valor_errado_da_segunda_pessoa_fecha_a_ronda_e_os_dois_sabem(self) -> None:
        self.primeira()
        self.assertTrue(self.escreve(f"{self.numero} {KZ + 1}"))
        self.assertEqual(self.estado(), "emitida")
        self.assertEqual(self.dito(self.segundo, sp.VALOR_NAO_BATE), 1)
        self.assertEqual(self.dito(self.dono, sp.VALOR_NAO_BATE_AO_DONO), 1)
        # A ronda nova comeca pelo dono: a aprovacao antiga ja nao vale.
        self._declarar("wamid.paguei-outra-vez")
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.dito(self.segundo, sp.NAO_ESPERA), 1)
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual(self.dono_confirma().segunda, sp.AVISADA)
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.estado(), "paga")

    def test_em_numerario_o_valor_errado_corrige_se_com_outra_mensagem(self) -> None:
        cobranca, numero = self.em_numerario()
        alvo = pm.numerario_do_pedido(self.app, self.tenant, self.dono, numero).pendente
        self.assertEqual(self.dono_confirma(pendente=alvo).segunda, sp.AVISADA)
        self.assertEqual(self.dito(self.segundo, sp.PEDIDO_A_SEGUNDA_EM_NUMERARIO, numero), 1)
        self.assertTrue(self.escreve(f"{numero} {KZ + 1}"))
        self.assertEqual((self.estado(cobranca), self.textos(self.dono)), ("pendente_confirmacao", []))
        self.assertTrue(self.escreve(f"{numero} {KZ}"))
        self.assertEqual(self.estado(cobranca), "paga")

    def test_o_limite_diario_retem_tambem_a_segunda(self) -> None:
        self.primeira()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1, manual_daily_max_minor=VALOR - 1)
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        self.assertEqual(self.estado(), "pendente_confirmacao")
        self.assertEqual((self.dito(self.segundo, pm.RETIDO), self.dito(self.dono, pm.RETIDO)), (1, 1))
        # Ela ja confirmou: o dono que insiste ouve isso, e a ela nao se pede outra vez.
        self.assertEqual(self.dono_confirma().decisao, "retem")
        self.agora += datetime.timedelta(days=1)
        self.assertFalse(self.escreve("olá"))
        self.assertEqual(self.dito(self.segundo, sp.PEDIDO_A_SEGUNDA), 1)

    def test_duas_confirmacoes_ao_mesmo_tempo_dao_um_pagamento(self) -> None:
        terceiro = self.criar_contacto(self.tenant)
        self.criar_confirmador(self.tenant, terceiro, papel="funcionario", segunda=True)
        self.conversas[terceiro] = self.conversa(terceiro)
        self.primeira()
        partida, erros = threading.Barrier(2), []

        def correr(contacto: str) -> None:
            ligacao = ligacao_mod.ligar("app")
            try:
                partida.wait()
                self.escreve(f"{self.numero} {KZ}", contacto, ligacao=ligacao)
            except Exception as erro:  # noqa: BLE001 — a que perde a corrida levanta, e o turno repete-se
                erros.append(erro)
            finally:
                ligacao.close()

        fios = [threading.Thread(target=correr, args=(c,)) for c in (self.segundo, terceiro)]
        for fio in fios:
            fio.start()
        for fio in fios:
            fio.join()
        self.assertEqual(self.estado(), "paga")
        self.assertEqual([f[0] for f in self.fases(self.cobranca)].count("segunda_aprovacao"), 1)
        # A repeticao de quem perdeu ouve que ja nao espera, e nao levanta outra vez.
        if erros:
            self.assertEqual(len(erros), 1)
            self.assertTrue(self.escreve(f"{self.numero} {KZ}", terceiro))
            self.assertEqual(self.estado(), "paga")


class TestOAviso(_ComDuasPessoas):
    def _fechar(self, contacto: str | None = None) -> None:
        self.semente.execute(
            "UPDATE platform.conversations SET last_inbound_at = now() - interval '25 hours', "
            "window_expires_at = now() - interval '1 hour' WHERE id = %s",
            (self.conversas[contacto or self.segundo],),
        )

    def test_com_a_conversa_dela_entregue_a_um_colega_o_dono_nao_ouve_que_basta_um_ola(self) -> None:
        conversa = self.conversas[self.segundo]
        for modo, a_espera in (("dono", False), ("bot", True)):
            with self.subTest(modo):
                self.semente.execute("UPDATE platform.conversations SET mode = %s WHERE id = %s", (modo, conversa))
                if a_espera:
                    self.addCleanup(
                        self.semente.execute,
                        "DELETE FROM platform.handoffs WHERE tenant_id = %s", (self.tenant,),
                    )
                    self.semente.execute(
                        "INSERT INTO platform.handoffs (handoff_id, tenant_id, conversation_id, status, motivo) "
                        "VALUES (%s, %s, %s, 'waiting', 'ensaio')",
                        (f"h-{uuid.uuid4().hex}", self.tenant, conversa),
                    )
                self.assertEqual((self.primeira() if modo == "dono" else self.dono_confirma()).segunda, sp.FORA_DO_BOT)
                self.assertEqual(self.textos(self.segundo), [])

    def test_o_desfecho_com_a_janela_do_dono_fechada_sai_quando_ele_escreve(self) -> None:
        self.primeira()
        self._fechar(self.dono)
        self.assertTrue(self.escreve(f"{self.numero} {KZ + 1}"))
        self.assertEqual(self.dito(self.dono, sp.VALOR_NAO_BATE_AO_DONO), 0)
        self._abrir_a_janela()
        for entregues in (1, 0):
            self.assertEqual(sp.entregar_desfechos(self.app, self.tenant, self.dono, self.agora), entregues)
        self.assertEqual(self.dito(self.dono, sp.VALOR_NAO_BATE_AO_DONO), 1)

    def test_um_desfecho_que_deixou_de_ser_verdade_nao_sai(self) -> None:
        self.primeira()
        self._fechar(self.dono)
        self.escreve(f"{self.numero} {KZ + 1}")
        self._declarar("wamid.paguei-outra-vez")
        self._abrir_a_janela()
        self.assertEqual(sp.entregar_desfechos(self.app, self.tenant, self.dono, self.agora), 0)

    def test_com_a_janela_fechada_o_dono_sabe_e_o_pedido_sai_quando_ela_escreve(self) -> None:
        self._fechar()
        self.assertEqual(self.primeira().segunda, sp.POR_AVISAR)
        self.assertEqual(self.textos(self.segundo), [])
        # «ola» nao confirma nada: sai o aviso, e a mensagem segue como conversa de cliente.
        self.assertFalse(self.escreve("olá"))
        self.assertFalse(self.escreve("tem arroz?"))
        self.assertEqual(self.dito(self.segundo, sp.PEDIDO_A_SEGUNDA), 1)

    def test_sem_outra_pessoa_o_dono_sabe(self) -> None:
        self.semente.execute(
            "UPDATE platform.payment_confirmers SET ativo = false WHERE contact_id = %s", (self.segundo,)
        )
        self.assertEqual(self.primeira().segunda, sp.SEM_NINGUEM)
        self.assertEqual(self.estado(), "pendente_confirmacao")


class TestQuemNaoConfirma(_ComDuasPessoas):
    """Nada disto chega a base: uma rejeicao dela obrigava o cliente a declarar outra vez."""

    def _nao_mexe(self, contacto: str, tratada: bool = False) -> None:
        antes = self.fases(self.cobranca)
        self.assertEqual(self.escreve(f"{self.numero} {KZ}", contacto), tratada)
        self.assertEqual((self.estado(), self.fases(self.cobranca)), ("pendente_confirmacao", antes))

    def test_quem_nao_esta_registado_ou_nao_pode_e_um_cliente(self) -> None:
        sem_poder, desactivada = self.criar_contacto(self.tenant), self.criar_contacto(self.tenant)
        self.criar_confirmador(self.tenant, sem_poder, papel="funcionario")
        self.criar_confirmador(self.tenant, desactivada, papel="funcionario", segunda=True, ativo=False)
        self.primeira()
        for contacto in (self.cliente, sem_poder, desactivada, self.dono):
            self._nao_mexe(contacto)

    def test_quem_comprou_nao_confirma_nem_e_avisado(self) -> None:
        self.criar_confirmador(self.tenant, self.comprador, papel="funcionario", segunda=True)
        self.conversas[self.comprador] = self.conversa(self.comprador)
        self.primeira()
        self.assertEqual(self.dito(self.comprador, sp.PEDIDO_A_SEGUNDA), 0)
        self._nao_mexe(self.comprador, tratada=True)
        self.assertEqual(self.dito(self.comprador, sp.NAO_ESPERA), 1)

    def test_quem_comprou_em_numerario_sem_dizer_que_pagou_tambem_nao(self) -> None:
        cobranca, numero = self.em_numerario()
        self.semente.execute(
            "SELECT contact_id::text FROM platform.orders_mirror WHERE tenant_id = %s AND numero_publico = %s",
            (self.tenant, numero),
        )
        comprou = self.semente.fetchone()[0]
        self.criar_confirmador(self.tenant, comprou, papel="funcionario", segunda=True)
        self.conversas[comprou] = self.conversa(comprou)
        alvo = pm.numerario_do_pedido(self.app, self.tenant, self.dono, numero).pendente
        self.dono_confirma(pendente=alvo)
        self.assertEqual(self.dito(comprou, sp.PEDIDO_A_SEGUNDA_EM_NUMERARIO, numero), 0)
        antes = self.fases(cobranca)
        self.assertTrue(self.escreve(f"{numero} {KZ}", comprou))
        self.assertEqual(self.dito(comprou, sp.NAO_ESPERA, numero), 1)
        self.assertEqual((self.estado(cobranca), self.fases(cobranca)), ("pendente_confirmacao", antes))

    def test_quem_comprou_com_a_ficha_que_se_fundiu_na_dela_tambem_nao(self) -> None:
        """KAM-482: o pedido diz a ficha antiga, e a segunda pessoa e quem comprou."""
        self.addCleanup(factories.desfazer_fusoes, self.semente, self.tenant)
        cobranca, numero = self.em_numerario()
        self.semente.execute(
            "SELECT contact_id::text FROM platform.orders_mirror WHERE tenant_id = %s AND numero_publico = %s",
            (self.tenant, numero),
        )
        factories.fundir_contacto(self.semente, self.tenant, self.semente.fetchone()[0], self.segundo)
        self.dono_confirma(pendente=pm.numerario_do_pedido(self.app, self.tenant, self.dono, numero).pendente)
        self.assertEqual(self.dito(self.segundo, sp.PEDIDO_A_SEGUNDA_EM_NUMERARIO, numero), 0)
        self.assertTrue(self.escreve(f"{numero} {KZ}", self.segundo))
        self.assertEqual(self.dito(self.segundo, sp.NAO_ESPERA, numero), 1)
        self.assertEqual(self.estado(cobranca), "pendente_confirmacao")

    def test_antes_de_o_dono_confirmar_nao_ha_nada_a_confirmar(self) -> None:
        self._declarar("wamid.paguei")
        self._nao_mexe(self.segundo, tratada=True)
        self.assertEqual(self.dito(self.segundo, sp.NAO_ESPERA), 1)

    def test_a_segunda_pessoa_de_outra_loja(self) -> None:
        self.primeira()
        outra = self.criar_tenant()
        alheio = self.criar_contacto(outra)
        self.criar_confirmador(outra, alheio, papel="funcionario", segunda=True)
        # No contexto da loja dela nao ve o pedido desta; no desta, nao e ninguem.
        mensagem = Mensagem(outra, alheio, str(uuid.uuid4()), "wamid.alheio")
        self.assertFalse(sp.tratar(self.app, mensagem, f"{self.numero} {KZ}", self.agora))
        do_lado_de_ca = Mensagem(self.tenant, alheio, str(uuid.uuid4()), "wamid.alheio-2")
        self.assertFalse(sp.tratar(self.app, do_lado_de_ca, f"{self.numero} {KZ}", self.agora))
        self.assertEqual(self.estado(), "pendente_confirmacao")


class TestOQueNaoEConfirmacao(_ComDuasPessoas):
    """A segunda pessoa tambem compra na loja."""

    def test_um_numero_solto_nunca_decide_e_um_telefone_segue(self) -> None:
        self.primeira()
        antes = self.fases(self.cobranca)
        for texto in ("2", "gravatas 2", "quero 2 sacos", "sim", "923 456 789"):
            self.assertFalse(self.escreve(texto), texto)
        # Do tamanho do que se lhe pediu, certo ou errado: explica-se como se escreve.
        for valor in (KZ, KZ + 1):
            self.assertTrue(self.escreve(str(valor)))
        self.assertEqual(self.dito(self.segundo, sp.COMO_CONFIRMAR), 2)
        self.assertEqual(self.fases(self.cobranca), antes)

    def test_repetir_uma_mensagem_ja_respondida_nao_a_volta_a_ler(self) -> None:
        self.primeira()
        self.assertTrue(self.escreve(str(KZ), msg="wamid.solto"))
        self.assertTrue(self.escreve(f"{self.numero} {KZ}"))
        # Ja nada espera: sem a resposta gravada, seguia para o Vendedor como quantidade.
        self.assertTrue(self.escreve(str(KZ), msg="wamid.solto"))

    def test_sem_limiar_declarado_um_numero_solto_segue(self) -> None:
        self.primeira()
        self.dar_limites(self.tenant, manual_dupla_acima_minor=None)
        self.assertFalse(self.escreve(str(KZ)))
        self.assertEqual(self.estado(), "pendente_confirmacao")

    def test_com_o_numerario_desligado_o_dinheiro_a_espera_nao_prende_o_turno(self) -> None:
        cobranca, numero = self.em_numerario()
        alvo = pm.numerario_do_pedido(self.app, self.tenant, self.dono, numero).pendente
        self.dono_confirma(pendente=alvo)
        mensagem = Mensagem(self.tenant, self.segundo, self.conversas[self.segundo], "wamid.desligado")
        self.assertTrue(sp.tratar(self.app, mensagem, f"{numero} {KZ}", self.agora))
        self.assertEqual(self.dito(self.segundo, sp.NAO_ESPERA, numero), 1)
        self.assertEqual(self.estado(cobranca), "pendente_confirmacao")

    def test_falar_do_pedido_sem_a_forma_explica_como(self) -> None:
        self.primeira()
        self.assertTrue(self.escreve(f"sim, o {self.numero} está pago"))
        self.assertEqual(self.dito(self.segundo, sp.COMO_CONFIRMAR), 1)
        self.assertEqual(self.estado(), "pendente_confirmacao")

    def test_dois_a_espera_pedem_o_numero(self) -> None:
        self.primeira()
        cobranca, numero = self.em_numerario()
        alvo = pm.numerario_do_pedido(self.app, self.tenant, self.dono, numero).pendente
        self.dono_confirma(pendente=alvo)
        self.assertTrue(self.escreve(str(KZ)))
        self.assertIn(sp.QUAL_PEDIDO, self.textos(self.segundo))
        self.assertEqual({self.estado(), self.estado(cobranca)}, {"pendente_confirmacao"})
        self.assertTrue(self.escreve(f"{numero} {KZ}"))
        self.assertEqual((self.estado(), self.estado(cobranca)), ("pendente_confirmacao", "paga"))


if __name__ == "__main__":
    import unittest

    unittest.main()
