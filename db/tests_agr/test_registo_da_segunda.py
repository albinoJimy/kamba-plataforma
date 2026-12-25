"""Quem da a segunda confirmacao regista-se com um codigo e 72 h de espera, contra o PostgreSQL (KAM-433).

O AGR corre como `kamba_app`; o pedido abre-se como o painel (`kamba_identity`) e activa-se como o
lote (`kamba_batch`). O painel e o lote verdadeiros medem-se em `services/onboarding-web/tests_bd`.
"""

from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import ligacao as ligacao_mod
from kamba_agr.contexto import PERSONA_DONO
from kamba_agr.tls import registo_da_segunda as rs
from tests_agr.test_segunda_pessoa import VALOR, Mensagem, _ComDuasPessoas

CODIGO = "7KQ4M2XD"


class _ComPedido(_ComDuasPessoas):
    def setUp(self) -> None:
        super().setUp()
        self.nova = self.criar_contacto(self.tenant)
        self.conversas[self.nova] = self.conversa(self.nova)
        self.pedido = self.abrir()
        self.outro_tenant = self.criar_tenant()
        self.identidade = ligacao_mod.ligar("identity")
        self.addCleanup(self.identidade.close)

    def abrir(self, codigo: str = CODIGO, tenant: str | None = None, prazo: str = "1 hour") -> str:
        self.semente.execute(
            "INSERT INTO platform.payment_confirmer_requests (tenant_id, codigo_resumo, prazo) "
            "VALUES (%s, %s, now() + %s::interval) RETURNING id", (tenant or self.tenant, rs.resumo(codigo), prazo))
        return str(self.semente.fetchone()[0])

    def escreve_o_codigo(self, contacto: str | None = None, codigo: str = CODIGO, msg: str | None = None) -> None:
        contacto = contacto or self.nova
        rs.provar(
            self.app, Mensagem(self.tenant, contacto, self.conversas[contacto], msg or f"wamid.{uuid.uuid4().hex}"),
            codigo, self.agora)

    def linha(self) -> tuple:
        self.semente.execute(
            "SELECT estado, contact_id::text, prazo > now() + interval '71 hours 59 minutes', "
            "prazo <= now() + interval '72 hours' FROM platform.payment_confirmer_requests WHERE id = %s", (self.pedido,))
        return tuple(self.semente.fetchone())

    def fechar_a_janela_do_dono(self, fechada: bool = True) -> None:
        self.semente.execute(
            "UPDATE platform.conversations SET last_inbound_at = now() + %s::interval - interval '24 hours', "
            "window_expires_at = now() + %s::interval WHERE id = %s",
            (*["-1 hour" if fechada else "24 hours"] * 2, self.conversa_do_dono))


class TestOCodigo(_ComPedido):
    def test_o_codigo_certo_avisa_o_dono_e_comeca_as_72_horas_sem_registar_ninguem(self) -> None:
        self.escreve_o_codigo()
        self.assertEqual(self.linha(), ("em_espera", self.nova, True, True))
        self.assertEqual(self.textos(self.nova), [rs.TEXTOS["provado"]])
        self.assertEqual(self.textos(self.dono).count(rs.AVISO_AO_DONO), 1)
        self.semente.execute("SELECT count(*) FROM platform.payment_confirmers WHERE contact_id = %s", (self.nova,))
        self.assertEqual(self.semente.fetchone()[0], 0)

    def test_sem_o_aviso_entregue_as_72_horas_nao_comecam(self) -> None:
        self.fechar_a_janela_do_dono()
        self.escreve_o_codigo()
        self.assertEqual(self.linha()[0], "provado")
        self.assertFalse(rs.avisar(self.app, self.tenant, self.agora))
        self.fechar_a_janela_do_dono(False)
        self.assertTrue(rs.avisar(self.app, self.tenant, self.agora))
        self.assertEqual(self.linha(), ("em_espera", self.nova, True, True))
        # Uma vez so, e o prazo nao recomeca.
        self.assertFalse(rs.avisar(self.app, self.tenant, self.agora))
        self.assertEqual(self.textos(self.dono).count(rs.AVISO_AO_DONO), 1)

    def test_escrever_o_codigo_outra_vez_diz_que_ja_foi_aceite(self) -> None:
        for _ in range(2):
            self.escreve_o_codigo()
        self.assertEqual(self.textos(self.nova), [rs.TEXTOS["provado"], rs.TEXTOS["ja_provado"]])
        # A outra pessoa que o leia continua a ouvir que nao serve.
        self.escreve_o_codigo(self.segundo)
        self.assertEqual(self.textos(self.segundo)[-1], rs.TEXTOS["invalido"])
        self.assertEqual(self.linha()[:2], ("em_espera", self.nova))

    def test_a_mesma_mensagem_outra_vez_nao_muda_nada(self) -> None:
        for _ in range(2):
            self.escreve_o_codigo(msg="wamid.codigo")
        self.assertEqual(self.textos(self.nova), [rs.TEXTOS["provado"]])

    def test_o_que_nao_serve(self) -> None:
        self.escreve_o_codigo(codigo="ZZZZZZZZ")
        self.assertEqual((self.linha()[0], self.textos(self.nova)), ("pedido", [rs.TEXTOS["invalido"]]))
        self.escreve_o_codigo(self.dono)
        self.assertEqual((self.linha()[0], self.textos(self.dono)[-1]), ("pedido", rs.TEXTOS["e_o_dono"]))
        self.escreve_o_codigo(self.segundo)
        self.assertEqual((self.linha()[0], self.textos(self.segundo)[-1]), ("pedido", rs.TEXTOS["ja_confirma"]))
        self.semente.execute("UPDATE platform.payment_confirmer_requests SET prazo = now() WHERE id = %s", (self.pedido,))
        self.escreve_o_codigo()
        self.assertEqual((self.linha()[0], self.textos(self.nova)[-1]), ("pedido", rs.TEXTOS["invalido"]))

    def test_o_codigo_de_uma_loja_nao_serve_noutra(self) -> None:
        self.semente.execute("UPDATE platform.payment_confirmer_requests SET estado = 'cancelado' WHERE id = %s", (self.pedido,))
        self.abrir(tenant=self.outro_tenant)
        self.escreve_o_codigo()
        self.assertEqual(self.textos(self.nova), [rs.TEXTOS["invalido"]])


class TestAPorta(_ComPedido):
    """O que o AGR chama: a mensagem com um codigo nunca segue para o modelo, e as outras seguem."""

    class Dentro:
        def __init__(self, ensaio) -> None:
            self.ensaio, self.recebidas = ensaio, []

        def _com_ligacao(self, funcao, *args, **nomeados):
            return funcao(self.ensaio.app, *args, **nomeados)

        def _relogio(self):
            return self.ensaio.agora

        _aviso_ao_dono = None

        async def segunda_pessoa_escreveu(self, invocacao, texto) -> bool:
            self.recebidas.append(texto)
            return False

        async def ao_dono_escrever(self, invocacao) -> int:
            return 0

    def test_o_codigo_certo_ou_errado_fica_ca_e_o_resto_segue(self) -> None:
        dentro = self.Dentro(self)
        porta = rs.PortaComRegisto(dentro)
        mensagem = Mensagem(self.tenant, self.nova, self.conversas[self.nova], "wamid.a")
        self.assertFalse(asyncio.run(porta.segunda_pessoa_escreveu(mensagem, "equipa bermudas")))
        self.assertEqual(dentro.recebidas, ["equipa bermudas"])
        self.assertTrue(asyncio.run(porta.segunda_pessoa_escreveu(mensagem, "equipa 2222-2222")))
        mensagem = Mensagem(self.tenant, self.nova, self.conversas[self.nova], "wamid.b")
        self.assertTrue(asyncio.run(porta.segunda_pessoa_escreveu(mensagem, "Equipa 7kq4-m2xd")))
        self.assertEqual(len(dentro.recebidas), 1)
        self.assertEqual(self.textos(self.nova), [rs.TEXTOS["invalido"], rs.TEXTOS["provado"]])

    def test_uma_falha_da_base_levanta_e_o_turno_repete_se(self) -> None:
        dentro = self.Dentro(self)
        dentro._com_ligacao = lambda *_a, **_n: (_ for _ in ()).throw(OSError("sem base"))
        mensagem = Mensagem(self.tenant, self.nova, self.conversas[self.nova], "wamid.a")
        with self.assertRaises(OSError):
            asyncio.run(rs.PortaComRegisto(dentro).segunda_pessoa_escreveu(mensagem, "equipa 7kq4-m2xd"))
        self.assertEqual(dentro.recebidas, [])

    def test_o_aviso_por_entregar_sai_quando_o_dono_escreve(self) -> None:
        self.fechar_a_janela_do_dono()
        self.escreve_o_codigo()
        self.fechar_a_janela_do_dono(False)
        porta = rs.PortaComRegisto(self.Dentro(self))
        do_cliente = SimpleNamespace(tenant_id=self.tenant, persona="cliente")
        self.assertEqual(asyncio.run(porta.ao_dono_escrever(do_cliente)), 0)
        self.assertEqual(self.linha()[0], "provado")
        do_dono = SimpleNamespace(tenant_id=self.tenant, persona=PERSONA_DONO)
        self.assertEqual(asyncio.run(porta.ao_dono_escrever(do_dono)), 1)
        self.assertEqual(self.linha()[0], "em_espera")


class TestAGuardaDa0032(_ComPedido):
    """A `kamba_app` diz quem escreveu o codigo, e mais nada."""

    def recusa(self, sql: str, *valores: object) -> None:
        with self.assertRaises(Exception) as recusado:
            with rs.tenant_guard.tx(self.app, self.tenant) as cursor:
                cursor.execute(sql, valores)
        self.assertEqual(recusado.exception.args[0]["C"], "42501", sql)

    def test_a_aplicacao_nao_regista_nem_abre_nem_le_nem_retira(self) -> None:
        self.recusa("INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel) VALUES (%s, %s, 'funcionario')",
                    self.tenant, self.nova)
        self.recusa("INSERT INTO platform.payment_confirmer_requests (tenant_id, codigo_resumo, prazo) VALUES (%s, %s, now())",
                    self.tenant, "0" * 64)
        self.recusa("SELECT codigo_resumo FROM platform.payment_confirmer_requests")
        self.recusa("UPDATE platform.payment_confirmer_requests SET estado = 'activo'")
        self.recusa("SELECT platform.confirmador_retirar(%s, 'caso-a')", self.segundo)


class TestRetirar(_ComPedido):
    def retirar(self, contacto: str) -> str:
        """Como o painel: `kamba_identity`, com o tenant da sessao."""
        with rs.tenant_guard.tx(self.identidade, self.tenant) as cursor:
            cursor.execute("SELECT platform.confirmador_retirar(%s, 'caso-a')", (contacto,))
            return cursor.fetchone()[0]

    def test_com_um_pagamento_por_confirmar_recusa_e_com_outra_pessoa_deixa(self) -> None:
        self.primeira()
        self.assertEqual(self.retirar(self.segundo), "com_pagamentos")
        self.semente.execute(
            "INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel, pode_segunda_aprovacao) "
            "VALUES (%s, %s, 'funcionario', true)", (self.tenant, self.nova))
        self.assertEqual(self.retirar(self.segundo), "retirado")
        self.assertEqual(self.retirar(self.nova), "com_pagamentos")

    def test_a_outra_pessoa_que_comprou_nao_conta_como_outra(self) -> None:
        self.primeira()
        self.semente.execute(
            "INSERT INTO platform.payment_confirmers (tenant_id, contact_id, papel, pode_segunda_aprovacao) "
            "SELECT tenant_id, contact_id, 'funcionario', true FROM platform.orders_mirror WHERE id = %s", (self.encomenda,))
        self.assertEqual(self.retirar(self.segundo), "com_pagamentos")

    def test_uma_encomenda_ainda_sem_cobranca_prende(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR)
        encomenda = self.criar_encomenda(self.tenant, total_minor=VALOR + 1)
        self.assertEqual(self.retirar(self.segundo), "com_pagamentos")
        self.semente.execute(
            "UPDATE platform.orders_mirror SET meio_pagamento = 'multicaixa_express' WHERE id = %s", (encomenda,))
        self.assertEqual(self.retirar(self.segundo), "retirado")

    def test_o_que_a_kamba_esta_a_verificar_diz_se_a_parte(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=VALOR - 1, manual_daily_max_minor=1)
        self.primeira()
        self.assertEqual(self.retirar(self.segundo), "com_retidos")

    def test_so_abaixo_do_limiar_nao_prende(self) -> None:
        self.dar_limites(self.tenant, manual_dupla_acima_minor=10**9)
        self.primeira()
        self.assertEqual(self.retirar(self.segundo), "retirado")
        self.assertEqual(self.retirar(self.segundo), "nao_existe")

    def test_nao_retira_o_dono_nem_a_pessoa_de_outra_loja(self) -> None:
        self.assertEqual(self.retirar(self.dono), "nao_existe")
        with rs.tenant_guard.tx(self.identidade, self.outro_tenant) as cursor:
            cursor.execute("SELECT platform.confirmador_retirar(%s, 'caso-a')", (self.segundo,))
            self.assertEqual(cursor.fetchone()[0], "nao_existe")


class TestAMensagem(_ComPedido):
    def test_as_formas_de_escrever(self) -> None:
        for forma in ("EQUIPA 7KQ4M2XD", "equipa 7kq4-m2xd", " Equipa: 7KQ4 M2XD.", "equipa-7KQ4M2XD"):
            self.assertEqual(rs.ler_codigo(forma), CODIGO, forma)
        for forma in ("equipa bermudas", "Equipa quer este", "equipa presente", "equipa", "a equipa 7KQ4M2XD", "equipa do Benfica", "7KQ4M2XD", "equipa 7KQ4M2X0"):
            self.assertIsNone(rs.ler_codigo(forma), forma)
