"""KAM-599: nenhum ecra fica sem saida, em nenhum ponto da compra.

**A tabela corre-se inteira**: treze pontos por vinte e cinco frases, sobre o grafo. Um no novo que responda sem
opcoes nao precisa de fazer nada, porque a regra esta no `send`; e uma resposta que lhe fuja falha aqui.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock
from typing import Any, Final

from kamba_agr.escolhas import MAXIMO_DE_BOTOES, MAXIMO_DE_OPCOES, aberta_de
from kamba_agr.saida import MAXIMO_DO_TEXTO_COM_BOTOES, OPCAO_VER_O_MENU, accao_que_cabe, titulo_do_botao
from kamba_agr.saidas_do_ecra import COLEGA, O_PEDIDO, o_que_se_junta, so_de_saida
from kamba_agr.verticais.vendedor import ponto_da_compra as p
from kamba_agr.verticais.vendedor.envio import com_saida
from test_tres_falhas_do_pedido import ComoEmProducao

FRASES: Final = (
    "olá", "menu", "voltar", "ajuda", "cancelar", "não quero", "deixa estar", "obrigado", "sim", "2", "quero mais uma",
    "tem perfume rosa?", "os meus pedidos", "ver carrinho", "onde fica a loja?", "Rua 9, portão azul", "xpto nada",
    "falar com um colega", "tem telemóvel?", "quanto custa a entrega?", "quero devolver", "já paguei",
    "quero apagar os meus dados", "vou ao banco fazer a transferência", "quero comprar 20000 camisas azuis",
)  # fmt: skip
#: Os toques que falam da compra em curso.
DA_COMPRA: Final = ("cart:", "confirm:", "modo:", "zona:", "bairro:", "morada:", "ponto:", "dados:", "meio:", "qty:", "cancelar")


class NosEcras(ComoEmProducao):
    def ecra(self, desde: int) -> tuple[list[str], int, bool]:
        """`(os ids, os botoes da mensagem com mais, se pede a localizacao)` do que saiu desde a mensagem `desde`."""
        saida = self.conversa.saida
        ids, maximo = [], 0
        for (_, _, botoes), lista in zip(saida.enviadas[desde:], saida.listas[desde:], strict=True):
            maximo = max(maximo, len(botoes))
            self.assertLessEqual(len(lista or ()), MAXIMO_DE_OPCOES)
            ids += [b if isinstance(b, str) else b["id"] for b in botoes] + [l["id"] for l in lista or ()]
        return ids, maximo, any(saida.localizacoes[desde:])


class TestTodosOsEcras(NosEcras):
    def _os_ecras(self, pontos: tuple[str, ...]) -> None:
        for ponto in pontos:
            for frase in (None, *FRASES):
                with self.subTest(ponto, frase=frase):
                    final = self.ir_ate(ponto)
                    desde = len(self.conversa.saida.enviadas) - (frase is None)
                    if frase is not None:
                        final = self.fala(frase)
                    ids, maximo, localizacao = self.ecra(desde)
                    if final.get("handoff"):
                        continue  # quem responde e uma pessoa
                    self.assertLessEqual(maximo, MAXIMO_DE_BOTOES)
                    if localizacao:
                        self.assertEqual(ids, [])  # o botao da Meta vai sozinho, e o texto diz «outra zona»
                        self.assertIn("outra zona", self.texto)
                        continue
                    self.assertTrue(ids, f"sem saida: {self.texto}")
                    if self.ponto(final) in p.COM_CARRINHO:
                        self.assertTrue(any(i.startswith(DA_COMPRA) for i in ids), f"sem voltar a compra: {ids} {self.texto}")

    def test_sem_carrinho(self) -> None:
        self._os_ecras((p.SEM_CARRINHO, p.VARIANTE, p.QUANTIDADE, p.POR_PAGAR))

    def test_na_entrega(self) -> None:
        self._os_ecras((p.MODALIDADE, p.ZONA, p.BAIRRO, p.MORADA, p.PONTO_DE_LEVANTAMENTO))

    def test_nos_dados_e_no_resumo(self) -> None:
        self._os_ecras((p.NOME, p.CONTACTO, p.OUTROS_DADOS, p.POR_CONFIRMAR))

    def test_a_conversa_de_antes_nao_muda(self) -> None:
        """Sem a `KAMBA_ESTADO_DA_CONVERSA`, a resposta sai como saia."""
        self.PORTAS = {**self.PORTAS, "estado_da_conversa": False}
        self.ir_ate(p.BAIRRO)
        desde = len(self.conversa.saida.enviadas)
        self.fala("onde fica a loja?")
        self.assertEqual(self.ecra(desde)[0], [])


class TestVoltarACompra(NosEcras):
    def test_o_carrinho_retoma_no_passo_em_que_se_estava(self) -> None:
        # O nome pede-se depois do «Confirmar»: o carrinho volta ao resumo, e confirmar pede-o outra vez.
        for ponto, volta in ((p.MODALIDADE,) * 2, (p.BAIRRO,) * 2, (p.NOME, p.POR_CONFIRMAR), (p.POR_CONFIRMAR,) * 2):
            with self.subTest(ponto):
                final = self.ir_ate(ponto)
                abrir = f"cart:abrir:{final['cart']['cart_id']}"
                desde = len(self.conversa.saida.enviadas)
                self.fala("onde fica a loja?")
                self.assertEqual(self.ecra(desde)[0], [abrir, COLEGA])
                final = self.conversa.turno(botao=abrir)
                self.assertTrue(final["cart"]["linhas"])
                self.assertEqual(self.ponto(final), volta)
                if ponto == p.NOME:
                    self.assertEqual(self.ponto(self.conversa.turno(botao=self.no_ecra("confirm:"))), ponto)

    def test_as_saidas_nao_contam_como_pergunta(self) -> None:
        self.ir_ate(p.SEM_CARRINHO)
        with mock.patch("kamba_agr.verticais.vendedor.envio.contar") as contar:
            self.fala("onde fica a loja?")
        self.assertEqual([c.args[2] for c in contar.call_args_list], [None])

    def test_o_segundo_continua_a_responder_a_lista(self) -> None:
        """O ecra de saidas nao perguntava nada: a posicao e a do bairro."""
        self.ir_ate(p.BAIRRO)
        self.fala("onde fica a loja?")
        final = self.fala("o segundo")
        self.assertEqual(self.ponto(final), p.MORADA, self.texto)


class TestARegra(unittest.TestCase):
    def test_o_que_se_junta(self) -> None:
        abrir = "cart:abrir:c1"
        casos = (
            # ids, em lista, carrinho, por pagar -> o que se junta
            ((), False, "c1", True, (abrir, COLEGA)),
            ((), False, None, True, (O_PEDIDO, COLEGA)),
            ((), False, None, False, (OPCAO_VER_O_MENU, COLEGA)),
            ((COLEGA,), False, "c1", False, (abrir,)),
            ((COLEGA,), False, None, False, ()),
            (("confirm:c1",), False, "c1", False, ()),
            (("desistir:sim:P", "desistir:nao:P"), False, "c1", True, ()),
            (("opt:a", "opt:b", COLEGA), False, "c1", False, ()),
            (tuple(f"opt:{n}" for n in range(9)), True, "c1", False, (abrir,)),
            (tuple(f"opt:{n}" for n in range(10)), True, "c1", False, ()),
        )
        for ids, em_lista, carrinho, por_pagar, esperado in casos:
            with self.subTest(ids=ids, em_lista=em_lista, carrinho=carrinho, por_pagar=por_pagar):
                self.assertEqual(o_que_se_junta(ids, em_lista=em_lista, cart_id=carrinho, por_pagar=por_pagar), esperado)

    def test_so_de_saida_e_o_que_a_regra_escreve_num_ecra_vazio(self) -> None:
        for carrinho, por_pagar in (("c1", False), (None, True), (None, False)):
            self.assertTrue(so_de_saida(o_que_se_junta((), em_lista=False, cart_id=carrinho, por_pagar=por_pagar)))
        for ids in ((), (COLEGA,), ("opt:a", COLEGA), (COLEGA, OPCAO_VER_O_MENU), (OPCAO_VER_O_MENU, COLEGA, "opt:a")):
            self.assertFalse(so_de_saida(ids), ids)

    def test_as_saidas_cabem_no_botao_da_meta(self) -> None:
        for i in ("cart:abrir:c1", O_PEDIDO, OPCAO_VER_O_MENU, COLEGA):
            self.assertLessEqual(len(titulo_do_botao(i)), 20)

    def test_o_que_nao_leva_saidas(self) -> None:
        deps = SimpleNamespace(jornada=True, estado_da_conversa=True, menu_de_entrada=True, relogio=lambda: 0.0)
        for nome, estado, rascunho, texto in (
            ("abuso", {"guard": {"veredicto": "abuse"}}, {}, "x"),
            ("pausa", {"guard": {"origem": "cooldown"}}, {}, "x"),
            ("localizacao", {}, {"pede_localizacao": True}, "x"),
            ("imagem", {}, {"media": "t/a"}, "x"),
        ):
            with self.subTest(nome):
                self.assertEqual(com_saida(deps, estado, rascunho, texto), ((), ()))
        deps.menu_de_entrada = False
        self.assertEqual(com_saida(deps, {}, {}, "x"), ((), ()), "sem o menu, «Ver o menu» nao leva a lado nenhum")

    def test_um_texto_comprido_leva_as_na_mesma(self) -> None:
        """Uma loja com dez moradas passa dos 1024 caracteres: os botoes passam a linhas de uma lista."""
        deps = SimpleNamespace(jornada=True, estado_da_conversa=True, menu_de_entrada=True, relogio=lambda: 0.0)
        comprido = "x" * (MAXIMO_DO_TEXTO_COM_BOTOES + 1)
        for rascunho in ({}, {"pede_localizacao": True}):  # a localizacao nao vai com um texto destes
            botoes, lista = com_saida(deps, {}, rascunho, comprido)
            self.assertEqual((botoes, lista), ((OPCAO_VER_O_MENU, COLEGA), ()))
        self.assertEqual([l["id"] for l in accao_que_cabe(comprido, botoes, lista)[1]], [OPCAO_VER_O_MENU, COLEGA])

    def test_o_modelo_nao_escolhe_entre_saidas(self) -> None:
        def para_o_modelo(*ids: str) -> list[str]:
            return [o.id for o in aberta_de([{"id": i, "titulo": titulo_do_botao(i)} for i in ids], None).para_o_modelo]

        self.assertEqual(para_o_modelo(COLEGA, "cart:abrir:c1"), [])
        self.assertEqual(len(para_o_modelo("menu:procurar", "cart:abrir:c1")), 2)


if __name__ == "__main__":
    unittest.main()
