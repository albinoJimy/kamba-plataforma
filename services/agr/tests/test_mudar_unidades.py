"""KAM-689: as maneiras de mudar ou tirar quantidades. Sem certeza pergunta-se, e nunca se esvazia o carrinho."""

from __future__ import annotations

import unittest

from kamba_agr.verticais.vendedor.mudar_unidades import Mudanca, le_a_mudanca
from kamba_agr.verticais.vendedor.textos import TEXTOS_DAS_ESCOLHAS
from test_carrinho_de_varias_linhas import CAMISA, PERFUME, _loja
from test_estado_da_conversa import ComEstado
from test_ficar_ou_juntar import ComTresNoCarrinho

TRES = {"carregador": 3}

#: Com tres carregadores no carrinho: com quantos fica. Escritas como um cliente de Luanda as escreveria.
FICAM = {
    2: (
        "menos 1", "menos uma unidade", "quero menos 1", "1 a menos", "anula 1", "desisto de 1", "põe menos 1", "mete menos um", "menos um carregador de parede",
        "tira-me uma", "tire-me uma por favor", "tira lá 1", "epa tira 1", "mano tira 1", "tira 1 mano", "podes tirar 1?",
        "dá para tirar 1?", "quero tirar 1", "quero que tires 1", "desconta 1", "diminui uma unidade", "baixa 1", "reduz 1",
        "tira 1 e deixa o resto", "tira uma, deixa as outras", "tira 1 e deixa 2", "cancela-me 1", "cancela só 1",
        "reduz para 2", "baixa para 2", "troca para 2", "reduz os carregadores para 2",
        "deixa só 2", "deixa ficar 2", "fico com 2", "fica só com 2", "quero ficar com 2", "só 2 mesmo", "2 chegam", "basta-me 2",
        "não é 3, é 2", "enganei-me, são 2", "irmão, tira 1",
    ),
    1: ("tira 2 e deixa 1", "retira-me 2", "deixa só 1 carregador", "1 carregador chega", "baixa o carregador para 1"),
    4: ("põe mais 1", "mete mais 1 mano", "acrescenta 1", "aumenta 1", "junta mais um", "põe mais um carregador", "1 a mais", "agora são 4"),
}
PERGUNTAM_QUANTAS = (
    "menos", "quero menos", "põe menos", "diminui", "reduz a quantidade", "a quantidade está errada", "tira alguns", "tira uns",
    "tira metade", "não quero tantos", "não preciso de tantos", "não preciso de 3", "são muitos", "cancela o 1", "tira 2 e deixa 2",
    "menos 5", "fico com 50",
)
#: Falam de outra coisa: nao mudam o carrinho.
OUTRA_COISA = (
    "baixa 1000", "desconta 500", "quero desconto", "baixa o preço", "dá para menos?", "troco para 5000", "fico com 2000", "é muito",
    "tira 1 foto", "fica na rua 2", "moro na rua 2", "menos conversa", "mais tarde", "1 dúvida", "tens menos 1?", "mais informações",
    "deixa 2 no portão", "desconta 3%", "reduz 10%", "tira 10%", "mais 2%", "menos 2 por cento", "desconta 3", "podes baixar 1?",
    "enganei-me, 2", "já não quero a entrega", "cancela a morada", "passa às 3", "quantos ficam 2?",
)


class TestALeitura(unittest.TestCase):
    def test_o_que_fala_de_outra_coisa_nao_se_le(self) -> None:
        for frase in OUTRA_COISA:
            with self.subTest(frase):
                self.assertIsNone(le_a_mudanca(frase, 3, "Carregador de Parede"))

    def test_um_numero_do_nome_nao_sao_unidades(self) -> None:
        self.assertIsNone(le_a_mudanca("tira 1 perfume 212", 3, "Perfume 212 VIP"))
        self.assertIsNone(le_a_mudanca("mais 1 camisa senhora", 3, "Camisa Azul"))
        modelo = le_a_mudanca("fico com 14", 3, "iPhone 13")
        self.assertEqual(modelo and modelo.accao, "perguntar")
        self.assertEqual(le_a_mudanca("fico com 2", 3, "iPhone 13"), Mudanca("ficar", 2))


class TestNaConversa(ComTresNoCarrinho):
    def test_ficam_as_que_diz(self) -> None:
        for quantas, frases in FICAM.items():
            for frase in frases:
                with self.subTest(frase):
                    self.abrir()
                    self.assertEqual(self.linhas(self.conversa.turno(frase)), {"carregador": quantas})

    def test_sem_dizer_quantas_pergunta(self) -> None:
        for frase in PERGUNTAM_QUANTAS:
            with self.subTest(frase):
                self.abrir()
                final = self.conversa.turno(frase)
                self.assertEqual(self.linhas(final), TRES)
                self.assertIn("QUANTIDADE_EM_FALTA", final["avisos"])
                self.assertEqual(self.linhas(self.conversa.turno("2")), {"carregador": 2})

    def test_o_que_fala_de_outra_coisa_nao_mexe_no_carrinho(self) -> None:
        for frase in OUTRA_COISA:
            with self.subTest(frase):
                self.abrir()
                final = self.conversa.turno(frase)
                self.assertEqual(self.linhas(final), TRES)
                self.assertNotIn("TIRAR_OU_MANTER", final["avisos"])

    def test_cancelar_o_que_nao_esta_la_pergunta_em_vez_de_esvaziar(self) -> None:
        for frase in ("cancela 1 cabo", "cancela o cabo", "já não quero o cabo", "desisto do cabo", "cancela o caregador",
                      "cancela o pedido do cabo", "cancela, por favor, 1 cabo", "cancela mano, o cabo"):
            with self.subTest(frase):
                self.abrir()
                final = self.conversa.turno(frase)
                self.assertEqual(self.linhas(final), TRES)
                self.assertIn("TIRAR_OU_MANTER", final["avisos"])
                self.assertEqual(self.linhas(self.conversa.turno("manter")), TRES)
                self.assertEqual(self.linhas(self.conversa.turno("cancelar")), {})

    def test_quem_quer_mesmo_esvaziar_esvazia(self) -> None:
        for frase in ("cancela", "cancela tudo", "cancela isso mano", "cancela irmão", "cancela está caro", "cancela por enquanto", "já não quero continuar",
                      "cancela tudo o que pedi", "já não quero nada disso", "já não quero, obrigado",
                      "já não quero porque está caro", "cancela o pedido", "esvazia o carrinho", "desisto da compra", "já não quero a minha encomenda", "cancela as minhas compras"):
            with self.subTest(frase):
                self.abrir()
                self.assertEqual(self.linhas(self.conversa.turno(frase)), {})

    def test_por_2_carregadores_pode_ser_o_total_ou_mais_dois(self) -> None:
        self.abrir()
        self.assertPergunta(self.conversa.turno("põe 4 carregadores"))

    def test_com_dois_artigos(self) -> None:
        for frase in ("menos 1", "mano, tira-me 1", "fico com 2", "põe menos", "cancela o rato"):
            with self.subTest(frase):
                self.abrir(com_cabo=True)
                final = self.conversa.turno(frase)
                self.assertEqual(self.linhas(final), TRES | {"cabo": 1})
                self.assertTrue({"ALTERAR_QUAL", "REMOVER_QUAL"} & set(final["avisos"]))
        for frase, quantas in {"menos 1": 2, "fico com 2": 2, "mano, tira-me 2": 1}.items():
            with self.subTest(frase, resposta="carregador"):
                self.abrir(com_cabo=True)
                self.conversa.turno(frase)
                self.assertEqual(self.linhas(self.conversa.turno("carregador")), {"carregador": quantas, "cabo": 1})
        self.abrir(com_cabo=True)
        self.assertEqual(self.linhas(self.conversa.turno("menos 1 carregador")), {"carregador": 2, "cabo": 1})
        # «mais 1» logo a seguir ao resumo e do artigo que ele mostrou.
        self.abrir(com_cabo=True)
        self.assertEqual(self.linhas(self.conversa.turno("põe mais 1")), TRES | {"cabo": 2})


class TestComoNaLoja(ComEstado):
    """Com a `KAMBA_ESTADO_DA_CONVERSA`, como em `staging`."""

    def test_as_mesmas_frases(self) -> None:
        for frase, quantas in {"menos 1": 2, "mano, tira-me uma": 2, "fico com 2": 2, "põe mais 1": 4, "cancela a saia": 3}.items():
            with self.subTest(frase):
                self.nova_conversa(_loja())
                self.fala("quero 3 camisa azul")
                self.assertEqual(self.carrinho(self.fala(frase)), {CAMISA: quantas})

    def test_nao_quero_uma_coisa_que_nao_esta_la_pergunta_se_e_para_esvaziar(self) -> None:
        self.fala("quero 3 camisa azul")
        self.assertEqual(self.carrinho(self.fala("não quero a saia")), {CAMISA: 3})
        self.assertEqual(self.texto, TEXTOS_DAS_ESCOLHAS["quer_esvaziar"])

    def test_um_artigo_mostrado_que_ainda_nao_esta_no_carrinho(self) -> None:
        self.fala("quero 3 camisa azul")
        self.fala("tem perfume rosa?")
        self.assertEqual(self.carrinho(self.fala("já não quero o perfume")), {CAMISA: 3})
        self.assertNotIn(PERFUME, self.carrinho(self.fala("menos 1")))


if __name__ == "__main__":
    unittest.main()
