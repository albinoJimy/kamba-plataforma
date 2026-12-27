"""O «Já paguei» e o comprovativo do cliente, no que nao precisa de base (KAM-402).

O que se associa, declara e avisa mede-se em `db/tests_agr/test_comprovativo_do_cliente.py`.
"""

from __future__ import annotations

import re
import unittest
from types import SimpleNamespace

from kamba_agr import escolhas
from kamba_agr.contexto import PERSONA_CLIENTE
from kamba_agr.eventos import encomenda as enc
from kamba_agr.eventos import handlers
from kamba_agr.guardas.politica import PROMESSA_PAGO
from kamba_agr.saida import MAXIMO_DO_TITULO, titulo_do_botao
from kamba_agr.verticais.vendedor import comprovativo_do_cliente as cc
from kamba_agr.tls import dados_bancarios as banco
from kamba_agr.tls import pagamento_manual as pm
from kamba_agr.validador.normalizacao import sem_acento
from kamba_agr.verticais.vendedor import textos
from kamba_agr.verticais.vendedor.estado_da_venda import PAGAMENTO_EM_VERIFICACAO, passo_do_turno

COBRANCA = "6d1f0a52-3c0e-4a4e-9d55-0f1d2c3b4a59"
FICHEIRO = "0b8f7a1c-52f4-4f0e-8a57-6d9f1a2b3c4d"
NUMERO = "7K3M9QXA"
DADOS = enc.DadosBancarios("BFA", "Loja da Ana, Lda.", "AO44004000006729503010102")


def cobranca(**mudancas) -> enc.Cobranca:
    valores = {
        "charge_id": COBRANCA, "entidade": None, "referencia": None, "valor_minor": 2_450_000,
        "currency": "AOA", "valida_ate": "2026-12-03T13:30:00.000Z", "provider": "manual",
        "instrucoes": "Transfira para a conta antiga.", "metodo": "manual",
    }
    return enc.Cobranca(**{**valores, **mudancas})


class TestOsTextos(unittest.TestCase):
    def test_nenhum_promete_o_pagamento_por_causa_do_ficheiro(self) -> None:
        """So os dois que leem o estado da cobranca dizem que esta pago."""
        ditos = {**cc.TEXTOS, "imagem": textos.MSG_IMAGEM_OU_COMPROVATIVO, "pede": cc.PEDE_O_COMPROVATIVO}
        prometem = {
            nome for nome, texto in ditos.items()
            if any(re.search(p, sem_acento(texto.lower())) for p in PROMESSA_PAGO)
        }
        self.assertEqual(prometem, {"paga", "ficheiro_ja_paga"})

    def test_a_frase_do_toque_e_a_do_paguei_escrito(self) -> None:
        escrito = " ".join(
            textos.FRASE_DO_AVISO[a] for a in (textos.PAGAMENTO_DECLARADO, textos.PEDE_COMPROVATIVO)
        )
        self.assertEqual(cc.TEXTOS["declarado_com_pedido"], escrito)

    def test_os_botoes_tem_titulo_e_so_valem_tocados(self) -> None:
        for ident, titulo in (
            (f"paguei:{COBRANCA}", "Já paguei"),
            (f"anexo:{FICHEIRO}:{COBRANCA}", "É um comprovativo"),
        ):
            self.assertEqual(titulo_do_botao(ident), titulo)
            self.assertLessEqual(len(titulo), MAXIMO_DO_TITULO)
            self.assertTrue(escolhas.so_por_toque(ident))


class TestALeitura(unittest.TestCase):
    def test_o_que_a_legenda_diz(self) -> None:
        for texto, fala in (
            ("Segue o comprovativo", True), ("comprovante da transferência", True), ("já paguei, pode ver?", True),
            ("é este o comprovativo?", False), ("não tenho o comprovativo", False), ("tem em azul", False),
            ("amanhã envio o comprovativo", False), ("ainda vou pagar, depois mando o comprovativo", False),
            ("quero o recibo", False), ("preciso de um recibo", False), ("envio o comprovativo", True),
        ):
            with self.subTest(texto):
                self.assertIs(cc._fala_do_pagamento(texto), fala)

    def test_o_toque_escrito(self) -> None:
        for texto, vale in (
            ("É um comprovativo", True), ("sim, é o comprovativo.", True), ("é comprovativo da transferência", True),
            ("isto é o meu comprovativo", True), ("não é um comprovativo", False), ("é um comprovativo?", False),
            ("onde envio o comprovativo", False),
        ):
            with self.subTest(texto):
                self.assertIs(cc._e_um_comprovativo(texto), vale)

    def test_o_pedido_escrito(self) -> None:
        for texto, numero in (
            ("K7Q2M9X0", "K7Q2M9X0"), ("pedido k7q2m9x0", "K7Q2M9X0"), ("é do K7Q2M9X0.", "K7Q2M9X0"),
            ("quero uma camisa", None), ("camisa", None), ("já paguei o K7Q2M9X0", None),
        ):
            with self.subTest(texto):
                self.assertEqual(cc._so_o_pedido(texto), numero)

    def test_o_codigo_da_conta(self) -> None:
        for texto, codigo in (
            ("CONTA 7KQ4-M2XD", "7KQ4M2XD"), ("conta: 7kq4m2xd.", "7KQ4M2XD"),
            ("conta poupança", None), ("conta bermudas", None), ("a conta 7KQ4-M2XD", None),
        ):
            with self.subTest(texto):
                self.assertEqual(banco.ler_codigo(texto), codigo)


class TestAMensagemDaTransferencia(unittest.TestCase):
    def test_leva_os_dados_do_painel_o_valor_e_a_referencia_e_nao_as_instrucoes_antigas(self) -> None:
        texto = handlers.texto_das_instrucoes(cobranca(dados_bancarios=DADOS), NUMERO)
        for parte in ("BFA", "Loja da Ana, Lda.", f"\n{DADOS.iban}\n", f"Referência da transferência: {NUMERO}", "24 500 Kz"):
            self.assertIn(parte, texto)
        self.assertNotIn("conta antiga", texto)

    def test_sem_eles_vao_as_instrucoes_de_sempre(self) -> None:
        self.assertTrue(handlers.texto_das_instrucoes(cobranca(), NUMERO).startswith("Transfira para a conta antiga."))

    def test_o_com_so_os_da_completos(self) -> None:
        completo = {"banco": "BFA", "titular": "Ana", "iban": DADOS.iban}
        self.assertEqual(enc._dados_bancarios(completo), enc.DadosBancarios(**completo))
        for corpo in (None, {}, {**completo, "iban": None}, {**completo, "titular": " "}):
            self.assertIsNone(enc._dados_bancarios(corpo))

    def test_o_botao_e_o_desta_cobranca_e_so_na_transferencia(self) -> None:
        self.assertEqual(handlers.botao_de_paguei(cobranca()), (f"paguei:{COBRANCA}",))
        self.assertEqual(handlers.botao_de_paguei(cobranca(metodo="cod")), ())
        self.assertEqual(handlers.botao_de_paguei(cobranca(referencia="123456789", provider="proxypay_rps")), ())


class TestAVenda(unittest.TestCase):
    def test_o_toque_poe_a_venda_em_verificacao_como_o_paguei(self) -> None:
        invocacao = SimpleNamespace(vertical="vendedor", persona=PERSONA_CLIENTE)
        passo = passo_do_turno(cc.Tratado(declarado=NUMERO).fim(invocacao), 0.0)
        self.assertEqual((passo.estado, passo.encomenda), (PAGAMENTO_EM_VERIFICACAO, NUMERO))


class TestATool(unittest.TestCase):
    def test_so_pede_o_comprovativo_com_a_flag_e_fora_do_numerario(self) -> None:
        from unittest import mock

        for ligada, numerario, pede in ((True, False, True), (False, False, False), (True, True, False)):
            declaracao = pm.Declaracao(pm.DECLARADO, NUMERO, "a", numerario=numerario)
            pedido = SimpleNamespace(
                ligacao=object(), args=pm.ArgumentosDeDeclararPagamento(),
                ctx=SimpleNamespace(tenant_id="t", contact_id="c", turn_id="w"),
            )
            with mock.patch.object(pm, "declarar", return_value=declaracao):
                dados = pm.executores(comprovativo=ligada)["declarar_pagamento"](pedido).data
            self.assertEqual("pede_comprovativo" in dados, pede)


if __name__ == "__main__":
    unittest.main()
