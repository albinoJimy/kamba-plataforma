"""KAM-599: nenhum ecra fica sem saida, em nenhum ponto da compra.

**A tabela corre-se inteira**: treze pontos por vinte e cinco frases, sobre o grafo. Um no novo que responda sem
opcoes nao precisa de fazer nada, porque a regra esta no `send`; e uma resposta que lhe fuja falha aqui.
"""

from __future__ import annotations

import asyncio
import re
import unittest
from types import SimpleNamespace
from unittest import mock
from typing import Any, Final

from kamba_agr.escolhas import MAXIMO_DE_BOTOES, MAXIMO_DE_OPCOES, aberta_de
from kamba_agr.saida import MAXIMO_DO_TEXTO_COM_BOTOES, OPCAO_VER_O_MENU, accao_que_cabe, titulo_do_botao
from kamba_agr.saidas_do_ecra import COLEGA, O_PEDIDO, o_que_se_junta, so_de_saida
from kamba_agr.verticais.vendedor import ponto_da_compra as p
from kamba_agr.verticais.vendedor.envio import com_o_colega, com_saida, safe_reply
from kamba_agr.verticais.vendedor.leitura import pergunta_por_quem_responde
from kamba_agr.verticais.vendedor.menu import outra_vez_por_perceber
from kamba_agr.verticais.vendedor.textos import MSG_FORA_DE_AMBITO, TEXTOS_DA_ENTRADA as E, TEXTOS_DAS_ESCOLHAS, TEXTOS_DOS_MEIOS
from test_carrinho_de_varias_linhas import _loja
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
                    self.assertNotEqual(ids, [COLEGA], f"so o colega: {self.texto}")  # KAM-672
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
        for ponto in (p.MODALIDADE, p.BAIRRO, p.NOME, p.POR_CONFIRMAR):
            with self.subTest(ponto):
                final = self.ir_ate(ponto)
                abrir = f"cart:abrir:{final['cart']['cart_id']}"
                desde = len(self.conversa.saida.enviadas)
                self.fala("onde fica a loja?")
                self.assertEqual(self.ecra(desde)[0], [abrir, COLEGA])
                final = self.conversa.turno(botao=abrir)
                self.assertTrue(final["cart"]["linhas"])
                self.assertEqual(self.ponto(final), ponto)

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


class TestPorPerceber(NosEcras):
    """KAM-672. Tres ecras diferentes a tres mensagens seguidas que nao se percebem."""

    def test_a_segunda_da_exemplos_e_a_terceira_pergunta_pelo_colega(self) -> None:
        self.ir_ate(p.POR_PAGAR)
        ditos = [(self.fala("xpto"), self.texto)[1] for _ in range(4)]
        self.assertEqual(ditos[1:], [E["por_exemplo_com_opcoes"], *(E["continuo_sem_perceber"],) * 2])
        self.assertNotIn(ditos[0], ditos[1:])
        self.assertTrue(self.fala("sim").get("handoff"), "o «sim» chama o colega")

    def test_as_opcoes_ficam_na_segunda(self) -> None:
        self.ir_ate(p.POR_PAGAR)
        ecras = []
        for _ in range(3):
            desde = len(self.conversa.saida.enviadas)
            self.fala("xpto")
            ecras.append(self.ecra(desde)[0])
        self.assertEqual(ecras, [ecras[0]] * 3)
        self.assertIn(COLEGA, ecras[2])
        self.assertGreater(len(ecras[0]), 2)

    def test_a_terceira_junta_o_colega_ao_que_ja_la_estava(self) -> None:
        opcoes = [{"id": f"var:{n}", "rotulo": "M", "detalhe": ""} for n in range(9)]
        self.assertEqual([o["id"] for o in com_o_colega(opcoes)][-2:], ["var:8", COLEGA])
        self.assertEqual(len(com_o_colega([*opcoes, {"id": "var:9", "rotulo": "L", "detalhe": ""}])), MAXIMO_DE_OPCOES)
        self.ir_ate(p.VARIANTE)
        for _ in range(3):
            desde = len(self.conversa.saida.enviadas)
            self.fala("xpto")
        self.assertEqual(self.texto, E["continuo_sem_perceber"])
        ids = self.ecra(desde)[0]
        self.assertIn(COLEGA, ids)
        self.assertGreater(len(ids), 2, "os tamanhos ficam")

    def test_uma_escolha_por_desempatar_nao_conta(self) -> None:
        """«quero pagar», com dois pedidos: percebeu-se, e falta dizer qual."""
        deps = SimpleNamespace(jornada=True, estado_da_conversa=True, menu_de_entrada=True, ajuda_na_pesquisa=True, relogio=lambda: 0.0)
        qual = TEXTOS_DAS_ESCOLHAS["qual_das_opcoes"]
        opcoes = tuple({"id": f"retomar:{n}", "rotulo": n, "detalhe": ""} for n in "AB")
        estado = {
            "intent": "outro", "escolha_do_turno": {"repetir": opcoes, "frase": "qual_das_opcoes"},
            "messages": [{"role": "assistant", "content": qual}, {"id": "b", "role": "user", "content": "pagar"}], "mensagens_do_turno": ("b",),
        }  # fmt: skip
        resposta = asyncio.run(safe_reply(deps)(estado))
        self.assertEqual(resposta["draft"]["texto"], qual)

    def test_o_nao_ao_colega_abre_por_onde_continuar(self) -> None:
        for ponto, abre in ((p.POR_PAGAR, "menu:procurar"), (p.POR_CONFIRMAR, "confirm:")):
            for nao in ("não", "não, obrigado"):
                with self.subTest(ponto, nao=nao):
                    self.ir_ate(ponto)
                    for _ in range(3):
                        self.fala("xpto")
                    self.assertEqual(self.texto, E["continuo_sem_perceber"])
                    desde = len(self.conversa.saida.enviadas)
                    self.fala(nao)
                    self.assertNotIn("colega da loja?", self.texto)
                    self.assertTrue(any(i.startswith(abre) for i in self.ecra(desde)[0]), self.texto)

    def test_o_turno_repetido_nao_conta_duas_vezes(self) -> None:
        deps = SimpleNamespace(estado_da_conversa=True, menu_de_entrada=True)
        janela = [{"id": "a", "role": "user", "content": "xpto"}, {"role": "assistant", "content": MSG_FORA_DE_AMBITO}]
        self.assertIsNone(outra_vez_por_perceber(deps, {"messages": janela, "mensagens_do_turno": ("a",)}))
        seguinte = [*janela, {"id": "b", "role": "user", "content": "xpto"}]
        self.assertEqual(outra_vez_por_perceber(deps, {"messages": seguinte, "mensagens_do_turno": ("b",)}), E["por_exemplo"])

    def test_uma_que_se_perceba_volta_ao_principio(self) -> None:
        self.ir_ate(p.POR_PAGAR)
        for frase in ("xpto", "xpto", "onde fica a loja?", "xpto"):
            self.fala(frase)
        self.assertIn(self.texto, (TEXTOS_DAS_ESCOLHAS["o_que_quer"], TEXTOS_DAS_ESCOLHAS["qual_das_opcoes"]))

    def test_fora_de_ambito_tambem_conta(self) -> None:
        deps = SimpleNamespace(estado_da_conversa=True, menu_de_entrada=True)
        for ultima, com_opcoes, espera in (
            ("Olá!", False, None),
            (MSG_FORA_DE_AMBITO, False, "por_exemplo"),
            (E["por_exemplo"], False, "continuo_sem_perceber"),
            (E["por_exemplo"], True, "continuo_sem_perceber"),
        ):
            with self.subTest(ultima, com_opcoes=com_opcoes):
                estado = {"messages": [{"role": "assistant", "content": ultima}, {"role": "user", "content": "xpto"}]}
                lido = outra_vez_por_perceber(deps, estado, com_opcoes=com_opcoes)
                self.assertEqual(lido, None if espera is None else E[espera])

    def test_o_que_a_guarda_barra_conta_da_mesma_maneira(self) -> None:
        self.nova_conversa(_loja(), classificador_de_guarda=lambda _t, _e: "out_of_domain")
        ecras = []
        for frase in ("xpto", "xpto", "xpto", "isto é um robô?"):
            desde = len(self.conversa.saida.enviadas)
            self.fala(frase)
            ecras.append((self.texto, self.ecra(desde)[0][:2]))
        so_saidas = [OPCAO_VER_O_MENU, COLEGA]
        self.assertEqual(ecras[:3], [(MSG_FORA_DE_AMBITO, so_saidas), (E["por_exemplo"], so_saidas), (E["continuo_sem_perceber"], so_saidas)])
        self.assertIn(E["sou_automatico"], ecras[3][0])

    def test_os_exemplos_percebem_se(self) -> None:
        for frase in re.findall("«([^»]+)»", E["por_exemplo"] + E["por_exemplo_com_opcoes"]):
            with self.subTest(frase):
                self.ir_ate(p.POR_PAGAR)
                self.fala("xpto")
                self.fala("xpto")
                self.fala(frase)
                self.assertNotIn(self.texto, (E["continuo_sem_perceber"], MSG_FORA_DE_AMBITO))


class TestQuemResponde(NosEcras):
    """KAM-672. «o que sabes fazer?» e «isto é um robô?» tem resposta, com o menu aberto."""

    def test_abre_o_menu_e_diz_quem_e(self) -> None:
        for frase, chave in (("O que sabes fazer?", "o_que_faco"), ("como funciona?", "o_que_faco"), ("Isto é um robô?", "sou_automatico"),
                             ("olá, quem és?", "sou_automatico"), ("estou a falar com uma pessoa?", "sou_automatico")):
            with self.subTest(frase):
                self.ir_ate(p.SEM_CARRINHO)
                desde = len(self.conversa.saida.enviadas)
                self.fala(frase)
                self.assertIn(E[chave], self.texto)
                self.assertIn("menu:procurar", self.ecra(desde)[0])

    def test_prefiro_uma_pessoa_chama_a_e_nao_fica_como_nome(self) -> None:
        for ponto in (p.SEM_CARRINHO, p.NOME, p.POR_CONFIRMAR):
            for frase in ("prefiro uma pessoa", "sim, prefiro uma pessoa", "quero uma pessoa", "prefiro falar com gente"):
                with self.subTest(ponto, frase=frase):
                    self.ir_ate(ponto)
                    self.fala("isto é um robô?")
                    self.assertTrue(self.fala(frase).get("handoff"), self.texto)

    def test_com_os_tamanhos_a_vista_o_menu_nao_os_tapa(self) -> None:
        self.ir_ate(p.VARIANTE)
        desde = len(self.conversa.saida.enviadas)
        self.fala("isto é um robô?")
        self.assertTrue(so_de_saida(self.ecra(desde)[0]))

    def test_a_meio_da_compra_a_lista_de_antes_continua_a_valer(self) -> None:
        self.ir_ate(p.PONTO_DE_LEVANTAMENTO)
        desde = len(self.conversa.saida.enviadas)
        self.fala("isto é um robô?")
        self.assertTrue(so_de_saida(self.ecra(desde)[0]))
        self.fala("o segundo")
        self.assertIn("Loja 2 Viana", self.texto)

    def test_as_maneiras_de_perguntar(self) -> None:
        for frase in (
            "com quem estou a falar?", "com quem falo?", "estou a falar com alguém?", "estou a falar com uma pessoa ou com um robô?",
            "tem alguém aí?", "está aí alguém?", "quem está a falar comigo?", "isto é automático?", "isto é um robô, não é?",
            "és um robô né?", "vc é robô?", "vocês são robôs?", "boa tarde mano, isto é robô?", "é uma pessoa?",
        ):
            with self.subTest(frase):
                self.assertEqual(pergunta_por_quem_responde(frase), "sou_automatico")
        for frase in ("o que vocês fazem?", "o que fazem?", "como funciona a loja?", "podes ajudar-me?", "ajuda", "para que serve isto?",
                      "em que me podes ajudar?", "o que é que fazes?", "como é que isto funciona?"):
            with self.subTest(frase):
                self.assertEqual(pergunta_por_quem_responde(frase), "o_que_faco")
        for frase in ("para que serve?", "como funciona isto?", "como isto funciona?", "o que consegue fazer?", "isto é mesmo uma máquina?"):
            with self.subTest(frase, com_artigo=True):
                self.assertIsNone(pergunta_por_quem_responde(frase, com_artigo=True))
        for frase in ("o que é que fazes?", "isto é um robô?", "podes ajudar-me?"):
            with self.subTest(frase, com_artigo=True):
                self.assertIsNotNone(pergunta_por_quem_responde(frase, com_artigo=True))

    def test_com_o_nome_por_dizer_o_nome_ainda_se_le(self) -> None:
        self.ir_ate(p.NOME)
        desde = len(self.conversa.saida.enviadas)
        self.assertEqual(self.ponto(self.fala("isto é um robô?")), p.NOME)
        self.assertTrue(any(i.startswith("cart:abrir:") for i in self.ecra(desde)[0]))
        self.assertEqual(self.ponto(self.fala("Zuleica Ndembo")), p.CONTACTO)

    def test_a_meio_da_compra_o_ponto_fica(self) -> None:
        for ponto in (p.MODALIDADE, p.ZONA, p.BAIRRO, p.MORADA, p.PONTO_DE_LEVANTAMENTO, p.CONTACTO, p.POR_CONFIRMAR):
            with self.subTest(ponto):
                self.ir_ate(ponto)
                self.assertEqual(self.ponto(self.fala("isto é um robô?")), ponto)
                self.assertIn(E["sou_automatico_a_meio"], self.texto)

    def test_com_um_artigo_a_vista_como_funciona_e_sobre_ele(self) -> None:
        self.ir_ate(p.QUANTIDADE)
        self.fala("como funciona?")
        self.assertNotIn(E["o_que_faco"], self.texto)

    def test_o_que_nao_pergunta_por_quem_responde(self) -> None:
        for frase in ("tem robô de cozinha?", "como funciona a entrega?", "como funciona o carregador?", "quero falar com uma pessoa",
                      "é uma máquina de lavar?", "o que tem para bebé?", "que produtos têm?", "quem entrega?", "podes ajudar-me com o pedido?",
                      "há uma pessoa a perseguir-me", "o que posso fazer para pagar?"):
            with self.subTest(frase):
                self.assertIsNone(pergunta_por_quem_responde(frase))


class TestARegra(unittest.TestCase):
    def test_o_que_se_junta(self) -> None:
        abrir = "cart:abrir:c1"
        casos = (
            # ids, em lista, carrinho, por pagar -> o que se junta
            ((), False, "c1", True, (abrir, COLEGA)),
            ((), False, None, True, (O_PEDIDO, COLEGA)),
            ((), False, None, False, (OPCAO_VER_O_MENU, COLEGA)),
            ((COLEGA,), False, "c1", False, (abrir, COLEGA)),
            ((COLEGA,), False, None, False, (OPCAO_VER_O_MENU, COLEGA)),
            ((COLEGA,), False, None, True, (OPCAO_VER_O_MENU, COLEGA)),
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

    def test_um_ecra_so_com_o_colega(self) -> None:
        """KAM-672. Quem esta travado por abuso e o dono da loja ficam como estavam."""
        deps = SimpleNamespace(jornada=True, estado_da_conversa=True, menu_de_entrada=True, relogio=lambda: 0.0)
        for estado, espera in (
            ({}, (OPCAO_VER_O_MENU, COLEGA)),
            ({"guard": {"veredicto": "abuse"}}, (COLEGA,)),
            ({"guard": {"origem": "cooldown"}}, (COLEGA,)),
            ({"persona": "dono"}, (COLEGA,)),
        ):
            with self.subTest(estado):
                self.assertEqual(com_saida(deps, estado, {"botoes": (COLEGA,)}, "x"), (espera, ()))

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


class TestQuemPerguntaComoSePagaAMeioDaCompra(NosEcras):
    """KAM-681. Nem um IBAN solto, nem «esse sítio não está nas zonas»: o que falta, e as opcoes outra vez."""

    def test_na_zona_e_na_confirmacao_voltam_as_opcoes(self) -> None:
        for ponto in (p.ZONA, p.POR_CONFIRMAR):
            with self.subTest(ponto):
                self.ir_ate(ponto)
                n = len(self.conversa.saida.enviadas)
                self.fala("manda o IBAN")
                self.assertIn(TEXTOS_DAS_ESCOLHAS["paga_se_depois"], self.texto)
                self.assertTrue(self.ecra(n)[0])

    def test_na_morada_diz_se_e_ve_se_o_carrinho(self) -> None:
        self.ir_ate(p.MORADA)
        self.fala("para onde transfiro?")
        self._diz_como_se_paga()

    def test_quem_pergunta_por_um_meio_nao_leva_so_as_opcoes(self) -> None:
        self.ir_ate(p.POR_CONFIRMAR)
        self.fala("aceitam multicaixa?")
        self._diz_como_se_paga()

    def _diz_como_se_paga(self) -> None:
        self.assertIn(TEXTOS_DOS_MEIOS["os_dados_vem_com_o_pedido"], self.texto)
        self.assertNotIn("zonas de entrega", self.texto)


if __name__ == "__main__":
    unittest.main()
