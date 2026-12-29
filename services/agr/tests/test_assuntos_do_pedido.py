"""KAM-583: o que o cliente diz de um pedido ja feito, e as despedidas, nos dois modos do assistente."""

from __future__ import annotations

import unittest
from typing import Any

from kamba_agr.moradas_de_entrega import MoradaPorGuardar, MoradasPeloCom
from kamba_agr.verticais.vendedor import classificador, leitura_da_entrega
from kamba_agr.verticais.vendedor.assuntos import (
    CONTACTO,
    CORRIGIR_DADOS,
    DESPEDIDA,
    DO_MODELO,
    MUDAR_A_ENTREGA,
    PAGAR,
    POS_VENDA,
    TAXA,
    assunto,
)
from kamba_agr.verticais.vendedor.textos import MSG_FORA_DE_AMBITO, TEXTOS_DA_ENTREGA, TEXTOS_DOS_ASSUNTOS as T

from kamba_agr.tls.erros import ToolResult

from test_consulta_da_encomenda import A, B, Conversa, Tools
from test_regras_sem_modelo import REDUZIDO, em_baixo

COLEGA = "falar_com_humano"

FRASES = {
    DESPEDIDA: ("obrigado", "Muito obrigada!", "ok", "está bem, obrigado", "👍", "até amanhã", "valeu mano", "é só isso"),
    PAGAR: ("quero pagar", "como posso pagar?", "quanto tempo tenho para pagar?", "qual é o IBAN?", "até quando posso pagar"),
    POS_VENDA: ("quero devolver", "quero o meu dinheiro de volta", "a camisa veio rasgada", "quero reclamar",
                "preciso de factura", "tem factura?", "chegou o tamanho errado, está trocado"),
    MUDAR_A_ENTREGA: ("quero mudar a morada", "quero trocar o endereço", "a minha morada está errada",
                      "posso mudar o ponto de levantamento?"),
    CORRIGIR_DADOS: ("quero corrigir os meus dados", "o meu nome está errado", "mudei de número"),
    TAXA: ("quanto custa a entrega?", "qual é a taxa de entrega", "quanto é a entrega para Viana", "entregam em Viana?"),
    CONTACTO: ("quero os contactos da loja", "qual é o vosso número?"),
}
#: Compras, procuras e perguntas que ja tinham resposta. Nenhuma pode mudar de caminho.
DE_SEMPRE = (
    "quero uma camisa azul", "quanto custa a camisa azul?", "obrigado, quero mais uma camisa", "quero trocar de telefone",
    "quero 2", "sim", "não", "olá", "bom dia", "livro de facturas", "onde fica a loja?", "qual é a morada da loja?",
    "quando chega a minha entrega?", "já paguei", "quero cancelar", "quero pedir", "quanto tempo demora a entrega?",
    "...", "ok?", "quero levar a de 5 kg", "tem máquina de facturas?", "quero comprar e pagar amanhã",
)


class TestAsFrases(unittest.TestCase):
    def test_cada_frase_da_o_seu_assunto(self) -> None:
        for esperado, frases in FRASES.items():
            for frase in frases:
                with self.subTest(frase):
                    self.assertEqual(assunto(frase), esperado)

    def test_o_que_ja_tinha_resposta_fica_onde_estava(self) -> None:
        for frase in DE_SEMPRE:
            with self.subTest(frase):
                self.assertIsNone(assunto(frase))


class TestNaConversa(unittest.TestCase):
    def _nos_dois_modos(self, *lidas: Any):
        for modelo, extra in (({}, {}), (em_baixo(), REDUZIDO)):
            with self.subTest(reduzido=bool(extra)):
                yield Conversa(*(lidas or (A,)), **modelo), extra

    def test_quem_agradece_nao_passa_a_conversa_e_o_ok_a_seguir_tambem_nao(self) -> None:
        for c, extra in self._nos_dois_modos():
            final = c.diz("obrigado", **extra)
            self.assertEqual((final["intent"], c.ecra.endswith(T["de_nada"]), c.botoes), ("outro", True, ()))
            for frase in ("ok", "sim"):
                self.assertNotEqual(c.diz(frase, **extra)["intent"], "humano", frase)

    def test_quem_quer_pagar_ve_o_pedido_por_pagar(self) -> None:
        for c, extra in self._nos_dois_modos():
            self.assertEqual(c.diz("quero pagar", **extra)["intent"], "encomenda")
            self.assertIn("Pedido K7Q2M9XA", c.ecra)
            self.assertEqual(c.tools.de("declarar_pagamento"), [])

    def test_o_que_so_a_loja_faz_oferece_o_colega_e_o_sim_leva_la(self) -> None:
        for dito, texto in ((POS_VENDA, "pos_venda"), (MUDAR_A_ENTREGA, "mudar_a_entrega"), (CORRIGIR_DADOS, "corrigir_dados")):
            for c, extra in self._nos_dois_modos():
                self.assertEqual(c.diz(FRASES[dito][0], **extra)["intent"], "outro")
                self.assertIn(T[texto], c.ecra)
                self.assertEqual([b if isinstance(b, str) else b["id"] for b in c.botoes], [COLEGA])
                self.assertEqual(c.diz("sim", **extra)["intent"], "humano")

    def test_o_modelo_escolhe_da_lista_e_quem_responde_e_o_codigo(self) -> None:
        self.assertLessEqual(set(DO_MODELO), set(classificador.INTENCOES_DO_MODELO))
        for palavra, no_ecra in (("pos_venda", T["pos_venda"]), ("pagar", "Pedido K7Q2M9XA"), ("despedida", T["esta_bem"]),
                                 ("xpto", MSG_FORA_DE_AMBITO.split(".")[0])):
            with self.subTest(palavra):
                c = Conversa(A, classificador=lambda _t, palavra=palavra: palavra)
                c.diz("isto assim nao da kota")
                self.assertIn(no_ecra, c.ecra)
                self.assertEqual(c.tools.de("declarar_pagamento"), [])

    def test_dois_assuntos_na_mesma_mensagem_nao_se_adivinham(self) -> None:
        final = Conversa(A, B, tools=_ComLoja(), classificador=lambda _t: "outro").diz(
            "quero devolver\nquero mudar a morada"
        )
        self.assertIsNone((final.get("escolha_do_turno") or {}).get("assunto"))


class _Moradas:
    def __init__(self, *zonas: tuple[str, int], falha: bool = False) -> None:
        self.zonas, self.falha = zonas, falha

    def taxas(self, **_: Any) -> tuple[tuple[str, int], ...]:
        if self.falha:
            raise MoradaPorGuardar()
        return self.zonas


class _ComLoja(Tools):
    async def invoke(self, ctx: Any, nome: str, argumentos: dict[str, Any], **mais: Any) -> ToolResult:
        if nome == "get_store_info":
            return ToolResult(ok=True, data={"nome": "Casa Bela"})
        return await super().invoke(ctx, nome, argumentos, **mais)


class TestATaxaDeEntrega(unittest.TestCase):
    def _pergunta(self, moradas: Any, **portas: Any) -> str:
        c = Conversa(A, tools=_ComLoja(), moradas=moradas, **{"entrega": True, "varias_linhas": True, **portas})
        c.diz("quanto custa a entrega?")
        return c.ecra

    def test_diz_a_de_cada_zona(self) -> None:
        ecra = self._pergunta(_Moradas(("Maianga", 150_000), ("Viana Sede", 300_000)))
        self.assertIn(T["taxas"], ecra)
        self.assertIn("Maianga: 1 500 Kz", ecra)
        self.assertIn("Viana Sede: 3 000 Kz", ecra)

    def test_sem_leitura_nao_inventa_e_sem_zonas_diz_que_se_levanta(self) -> None:
        self.assertIn(T["taxas_por_ler"], self._pergunta(_Moradas(falha=True)))
        for portas in ({}, {"entrega": False}):
            self.assertIn(TEXTOS_DA_ENTREGA["so_levantamento"], self._pergunta(_Moradas(), **portas))

    def test_o_preco_vem_do_com_em_unidade_menor(self) -> None:
        class Cliente:
            def chamar(self, _rota: str, _ctx: Any, corpo: dict[str, Any], _tecto: int) -> dict[str, Any]:
                self.corpo = corpo
                return self.lido

        cliente = Cliente()
        cliente.lido = {"zonas": [{"nome": "Maianga", "precoMinor": "150000"}]}
        porta = MoradasPeloCom(cliente)
        self.assertEqual(porta.taxas(tenant_id="t", turn_id="x"), (("Maianga", 150_000),))
        self.assertEqual(cliente.corpo, {"todas": False})
        for torto in ({}, {"zonas": [{"nome": "Maianga"}]}, {"zonas": [{"nome": "M", "precoMinor": "mil"}]}):
            cliente.lido = torto
            with self.assertRaises(MoradaPorGuardar):
                porta.taxas(tenant_id="t", turn_id="x")


class TestAMoradaAntesDeConfirmar(unittest.TestCase):
    def test_querer_mudar_a_morada_nao_e_a_morada(self) -> None:
        for frase in ("quero mudar a morada", "quero trocar o endereço", "a minha morada está errada"):
            with self.subTest(frase):
                self.assertEqual(leitura_da_entrega.ler(frase).tipo, leitura_da_entrega.OUTRA_MORADA)
        self.assertNotEqual(
            leitura_da_entrega.ler("a morada é Rua 5, junto ao banco").tipo, leitura_da_entrega.OUTRA_MORADA
        )


if __name__ == "__main__":
    unittest.main()
