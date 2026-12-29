"""KAM-563: em modo reduzido, o que as regras ja reconhecem tem a mesma resposta que em modo normal.

A regra corre-se nos dois modos, pelo grafo inteiro, e compara-se o que o cliente le. O modelo rebenta se
alguem o chamar.
"""

from __future__ import annotations

import datetime
import unittest
from typing import Any

from kamba_agr.degradacao import DetectorDeDegradacao
from kamba_agr.llm.erros import TempoEsgotado
from kamba_agr.orcamento import regras
from kamba_agr.verticais.vendedor import nos
from kamba_agr.verticais.vendedor.degradado.textos import MSG_SEM_CATALOGO, OPCAO_HUMANO

from test_comprovativo_da_venda import PAGO, VER, conversa
from test_consulta_da_encomenda import A, B, QUAL_PEDIDO, TENANT, Conversa, Tools
from test_orcamento_grafos import HOJE, PortaEmMemoria, _ultimo

COLEGA = "falar_com_humano"
REDUZIDO = {"degradado": {"motivo": "breaker"}}


class ModeloProibido:
    """Um classificador que ninguem pode chamar em modo reduzido."""

    def classificar(self, *_: Any, **__: Any) -> str:
        raise AssertionError("o modelo foi chamado em modo reduzido")

    __call__ = escolher = classificar


def em_baixo() -> dict[str, Any]:
    degradacao = DetectorDeDegradacao(relogio=lambda: 0.0)
    for _ in range(50):
        degradacao.registar_falha(TENANT, TempoEsgotado("t"))
    return {"degradacao": degradacao, "classificador": ModeloProibido(), "classificador_de_escolha": ModeloProibido()}


def ids(c: Conversa) -> list[str]:
    return [b if isinstance(b, str) else b["id"] for b in c.botoes]


class TestOComprovativo(unittest.TestCase):
    def test_quem_o_pede_recebe_o_pedido_com_o_botao_como_em_modo_normal(self) -> None:
        for frase in ("quero o comprovativo", "manda-me o recibo", "preciso de um recibo"):
            with self.subTest(frase=frase):
                normal, reduzido = conversa(PAGO), conversa(PAGO, **em_baixo())
                normal.diz(frase)
                final = reduzido.diz(frase, **REDUZIDO)
                self.assertTrue(final["degradado"])
                self.assertEqual((reduzido.ecra, ids(reduzido)), (normal.ecra, [VER, COLEGA]))

    def test_o_que_mais_se_pediu_na_mesma_mensagem_vem_primeiro(self) -> None:
        for frase, intencao in (
            ("quero falar com um colega, preciso do recibo", "humano"),
            ("quero comprar 2 camisas e manda o recibo", "comprar"),
            ("a que horas fecham? preciso do recibo", conversa(PAGO).diz("a que horas fecham? preciso do recibo")["intent"]),
        ):
            with self.subTest(frase=frase):
                self.assertEqual(conversa(PAGO, **em_baixo()).diz(frase, **REDUZIDO)["intent"], intencao)

    def test_com_a_flag_desligada_nada_muda(self) -> None:
        c = conversa(PAGO, comprovativo=False, **em_baixo())
        c.diz("quero o comprovativo", **REDUZIDO)
        self.assertIn(MSG_SEM_CATALOGO, c.ecra)
        self.assertIn(OPCAO_HUMANO, ids(c))
        self.assertEqual(c.encomendas.pedidos, [])


class TestAsOutrasRegras(unittest.TestCase):
    def test_o_sim_a_prefere_falar_com_um_colega_chama_o_colega(self) -> None:
        for reduzido in (False, True):
            with self.subTest(reduzido=reduzido):
                c = Conversa(**(em_baixo() if reduzido else {}))
                extra = REDUZIDO if reduzido else {}
                c.diz("quero cancelar a minha encomenda", **extra)
                self.assertIn("Prefere falar com um colega da loja?", c.ecra)
                final = c.diz("sim", **extra)
                self.assertEqual((final["intent"], final["handoff_motivo"]), ("humano", nos.MOTIVO_PEDIDO))

    def test_um_sim_sem_essa_pergunta_nao_chama_ninguem(self) -> None:
        self.assertEqual(Conversa(**em_baixo()).diz("sim", **REDUZIDO)["intent"], "outro")

    def test_o_numero_do_pedido_dentro_de_uma_frase_mostra_o(self) -> None:
        for frase in ("K7Q2M9XA por favor", "e o K7Q2M9XA, já saiu?", "o K7Q2M9XA está onde"):
            with self.subTest(frase=frase):
                normal, reduzido = Conversa(A, B), Conversa(A, B, **em_baixo())
                normal.diz(frase)
                reduzido.diz(frase, **REDUZIDO)
                self.assertIn("Pedido K7Q2M9XA", reduzido.ecra)
                self.assertEqual(reduzido.ecra, normal.ecra)

    def test_a_referencia_depois_de_qual_pedido_declara_esse(self) -> None:
        for frase in ("quero pagar o K7Q2M9XA", "foi o K7Q2M9XA"):
            with self.subTest(frase=frase):
                tools = Tools(lambda a: "declarado" if a.get("pedido") == "K7Q2M9XA" else QUAL_PEDIDO)
                c = Conversa(A, B, tools=tools, **em_baixo())
                c.diz("ja paguei", **REDUZIDO)
                c.diz(frase, **REDUZIDO)
                self.assertEqual(c.tools.de("declarar_pagamento")[-1], {"pedido": "K7Q2M9XA"})

    def test_negar_adiar_ou_perguntar_nao_declara_o_pagamento(self) -> None:
        """Achado da revisao, nos dois modos: declarar avisa o dono de um pagamento que nao houve."""
        for modelo, extra in (({}, {}), (em_baixo(), REDUZIDO)):
            for frase in ("não foi o K7Q2M9XA, foi o outro", "o K7Q2M9XA ainda não, vou pagar amanhã",
                          "e o K7Q2M9XA, já saiu?", "vou pagar o K7Q2M9XA amanhã"):
                with self.subTest(frase=frase, reduzido=bool(extra)):
                    c = Conversa(A, B, tools=Tools(lambda a: "declarado" if a else QUAL_PEDIDO), **modelo)
                    c.diz("ja paguei", **extra)
                    antes = len(c.tools.de("declarar_pagamento"))
                    c.diz(frase, **extra)
                    self.assertEqual(len(c.tools.de("declarar_pagamento")), antes)
                    self.assertIn("Pedido K7Q2M9XA", c.ecra)

    def test_responder_e_pedir_que_confirmem_declara(self) -> None:
        for frase in ("K7Q2M9XA", "foi o K7Q2M9XA, não o outro", "não, foi o K7Q2M9XA", "o K7Q2M9XA, pode confirmar?"):
            with self.subTest(frase=frase):
                c = Conversa(A, B, tools=Tools(lambda a: "declarado" if a else QUAL_PEDIDO), **em_baixo())
                c.diz("ja paguei", **REDUZIDO)
                c.diz(frase, **REDUZIDO)
                self.assertEqual(c.tools.de("declarar_pagamento")[-1], {"pedido": "K7Q2M9XA"})

    def test_a_capacidade_de_uma_bateria_nao_e_um_pedido(self) -> None:
        for frase in ("powerbank 10000mah", "carregador 20000mAh preto"):
            with self.subTest(frase=frase):
                c = Conversa(A, B, **em_baixo())
                self.assertEqual(c.diz(frase, **REDUZIDO)["intent"], "outro")
                self.assertIn(OPCAO_HUMANO, ids(c))

    def test_o_aceito_de_uma_proposta_valida_vai_ao_dono(self) -> None:
        c = Conversa(orcamentos=PortaEmMemoria(_ultimo(regras.ENVIADO)), **em_baixo())
        final = c.diz("aceito", **REDUZIDO)
        self.assertEqual((final["intent"], final["handoff_motivo"]), ("humano", nos.MOTIVO_ORCAMENTO_ACEITE))

    def test_o_aceito_de_uma_proposta_vencida_da_o_menu_com_o_colega(self) -> None:
        ontem = HOJE - datetime.timedelta(days=1)
        c = Conversa(orcamentos=PortaEmMemoria(_ultimo(regras.ENVIADO, validade=ontem)), **em_baixo())
        self.assertEqual(c.diz("aceito", **REDUZIDO)["intent"], "outro")
        self.assertIn(OPCAO_HUMANO, ids(c))


class TestOQueFicaDeFora(unittest.TestCase):
    def test_uma_compra_ou_uma_pesquisa_escritas_recebem_o_texto_de_sempre(self) -> None:
        for frase in ("tem camisas azuis?", "quero comprar 2 camisas", "quanto custa a camisa?", "quero o WH1000XM"):
            with self.subTest(frase=frase):
                c = conversa(PAGO, **em_baixo())
                c.diz(frase, **REDUZIDO)
                self.assertIn(MSG_SEM_CATALOGO, c.ecra)
                self.assertEqual(c.encomendas.pedidos, [])

    def test_um_toque_que_nao_conhecemos_nao_le_o_texto_antigo(self) -> None:
        c = conversa(PAGO, **em_baixo())
        c.diz("quero o comprovativo", **REDUZIDO)
        self.assertEqual(c.diz("", "interactive", botao="xpto:1", **REDUZIDO)["intent"], "outro")


if __name__ == "__main__":
    unittest.main()
