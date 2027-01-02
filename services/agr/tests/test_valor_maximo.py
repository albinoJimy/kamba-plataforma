"""KAM-682: um pedido acima do valor maximo diz-se com o carrinho, e nao depois de tudo escolhido.

As conversas correm no grafo inteiro, sobre o duplo do COM com entregas. O valor que o COM devolve, contra a base, esta em
`db/tests_entrada/test_valor_maximo.py`.
"""

from __future__ import annotations

import unittest
from typing import Any

from kamba_agr.tls import condicoes
from kamba_agr.tls.com import RespostaDoCom
from kamba_agr.verticais.vendedor import estado_da_venda
from kamba_agr.verticais.vendedor.apoio import Dependencias
from kamba_agr.verticais.vendedor.ponto_da_compra import POR_CONFIRMAR, ponto_da_compra
from kamba_agr.verticais.vendedor.textos import FRASE_DO_AVISO, TEXTOS_DA_ENTREGA, TEXTOS_DO_CARRINHO, TEXTOS_DOS_DADOS
import test_dados_do_cliente
from test_carrinho_de_varias_linhas import CAMISA, O_MESMO, PERFUME, ComVariasLinhas
from test_entrega_ao_domicilio import LEVANTAR, MORADA, RECEBER, VIANA, ComDasEntregasEOsMeios, ComEntrega
from test_sugestoes import ComOsNomes, ComSugestoes

UNIDADES, PEDIDO, ARTIGO, ENTREGA = (
    TEXTOS_DO_CARRINHO[f"{k}_o_maximo"] for k in ("unidades_passam", "pedido_passa", "artigo_passa", "entrega_passa")
)
PASSA = "passa esse valor"


class _ComMaximo:
    """Diz o maximo so a quem o pede e so quando o pedido o passa, como o `registo_proprio`."""

    maximo: int | None = 3_000_000
    #: Um COM anterior ao KAM-682.
    antigo_no_maximo = False

    def _propor(self, rota: str, corpo: dict[str, Any]) -> RespostaDoCom:
        resposta = super()._propor(rota, corpo)  # type: ignore[misc]
        valor = resposta.corpo.get("valor") or {}
        if resposta.estado == 200:
            valor.setdefault("subtotal_minor", valor["total_minor"])
        if (
            corpo.get("com_maximo") is True
            and not self.antigo_no_maximo
            and self.maximo is not None
            and int(valor.get("total_minor") or 0) > self.maximo
        ):
            valor["maximo_minor"] = str(self.maximo)
        return resposta


class ComMaximoEEntregas(_ComMaximo, ComDasEntregasEOsMeios):
    meios = ("transferencia", "multicaixa_express")


class ComMaximoESugestoes(_ComMaximo, ComOsNomes):
    pass


def confirmar(botoes: Any) -> list[str]:
    return [b for b in botoes if b.startswith("confirm:")]


class TestAcimaDoMaximo(ComEntrega):
    COM = ComMaximoEEntregas
    PORTAS = {**ComEntrega.PORTAS, "revisao": True, "meios": True}

    def assertAvisa(self, texto: str, linha: str) -> None:
        self.assertIn(linha, self.texto.splitlines())
        self.assertIn(texto, self.texto)
        self.assertEqual(confirmar(self.botoes), [])
        self.assertIn("falar_com_humano", self.lista)

    def test_diz_se_logo_no_carrinho_e_antes_de_perguntar_a_entrega(self) -> None:
        self.diz("quero 3 camisa azul")
        self.assertAvisa(UNIDADES, "Valor máximo de um pedido por aqui: 30 000 Kz")
        self.assertIn("Camisa Azul - 3 unidades", self.texto)
        self.assertNotIn(TEXTOS_DA_ENTREGA["qual_modalidade"], self.texto)

    def test_menos_unidades_seguem_a_compra_ate_ao_fim(self) -> None:
        self.diz("quero 3 camisa azul")
        self.assertNotIn("modo:mudar", self.lista, "ainda nao escolheu entrega nenhuma")
        self.toca(next(i for i in self.lista if i.startswith("cart:alterar:")))
        final = self.toca(next(i for i in self.lista if i.endswith(":2")))
        self.assertEqual(self.linhas(final), {CAMISA: 2})
        self.assertNotIn(PASSA, self.texto)
        self.assertIn(TEXTOS_DA_ENTREGA["qual_modalidade"], self.texto)
        self.toca(LEVANTAR)
        self.toca(self.confirmar())
        self.toca(next(b for b in self.botoes if b.startswith("meio:transferencia:")))
        self.assertEqual(len(self.com.criadas()), 1)

    def test_uma_so_unidade_nao_manda_tirar_nada(self) -> None:
        self.com.maximo = 1_000_000
        self.diz("quero comprar uma camisa azul")
        self.assertAvisa(ARTIGO, "Valor máximo de um pedido por aqui: 10 000 Kz")

    def test_a_taxa_de_entrega_tambem_conta_e_diz_se(self) -> None:
        self.com.maximo = 2_600_000
        self.diz("quero 2 camisa azul")
        self.assertNotIn(PASSA, self.texto)
        self.toca(RECEBER)
        self.toca(f"zona:{VIANA['id']}")
        self.assertAvisa(ENTREGA, "Valor máximo de um pedido por aqui, com a entrega: 26 000 Kz")
        self.assertIn("Taxa de entrega (Viana Sede): 3 000 Kz", self.texto)
        self.assertIn("Camisa Azul - 2 unidades", self.texto)
        self.assertIn("Total: 28 000 Kz", self.texto)
        self.assertIn("modo:mudar", self.lista)
        self.assertNotIn(TEXTOS_DA_ENTREGA["referencia"], self.texto)
        # O que se escreve a seguir nao e a morada: nao se perguntou.
        self.conversa.turno("é muito caro")
        self.assertEqual([m["referencia"] for m in self.com.moradas.values() if m["referencia"]], [])
        final = self.diz("uma está bom")
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertEqual([m["referencia"] for m in self.com.moradas.values() if m["referencia"]], [])
        self.assertIn(TEXTOS_DA_ENTREGA["referencia"], self.texto)
        self.diz(MORADA)
        self.assertTrue(self.confirmar())

    def test_um_botao_de_antes_nao_confirma_e_diz_porque(self) -> None:
        """O limite desceu, ou o cliente juntou um artigo: o «Confirmar» antigo continua no ecra."""
        self.diz("quero 2 camisa azul")
        self.toca(LEVANTAR)
        antigo = self.confirmar()
        self.diz("quero 3 perfume rosa")
        self.assertIn(PASSA, self.texto)
        self.toca(antigo)
        self.assertIn(PASSA, self.texto)
        self.assertEqual(self.com.criadas(), [])

    def test_com_o_mesmo_carrinho_o_toque_em_confirmar_nao_cria(self) -> None:
        self.diz("quero 2 camisa azul")
        self.toca(LEVANTAR)
        self.diz("quero mais 3 camisa azul")
        self.assertIn(PASSA, self.texto)
        final = self.conversa.grafo.get_state(self.conversa.config).values
        self.toca(f"confirm:{final['cart']['cart_id']}")
        self.assertIn(PASSA, self.texto)
        self.assertEqual(self.com.criadas(), [])

    def test_o_ponto_e_o_passo_dizem_que_se_esta_no_carrinho(self) -> None:
        self.diz("quero 3 camisa azul")
        final = self.conversa.grafo.get_state(self.conversa.config).values
        deps = Dependencias(
            tools=None, saida=None, persona=None, relogio=self.conversa.relogio,
            varias_linhas=True, jornada=True, tradutor=True, entrega=True, moradas=object(),
        )
        self.assertEqual(ponto_da_compra(deps, final), POR_CONFIRMAR)
        self.assertEqual(estado_da_venda.passo_do_turno(final, self.conversa.relogio()).estado, estado_da_venda.CARRINHO)

    def linhas_depois_de(self, *frases: str) -> dict[str, int]:
        self.setUp()
        for frase in frases:
            final = self.diz(frase)
        return self.linhas(final)

    def test_pedir_menos_por_escrito_nunca_soma_nem_esvazia(self) -> None:
        pedido = "quero 4 camisa azul"
        for frase, ficam in (
            ("quero 1 camisa azul", 1), ("quero 2 camisa azul", 2), ("quero 2", 2), ("afinal são 1", 1), ("tira 2 camisas", 2),
            ("tira um artigo", 4), ("tira um", 4), ("menos unidades", 4), ("quero menos", 4), ("mais 1 camisa azul", 5),
            ("quero mais 1 camisa azul", 5), ("também quero 1 camisa azul", 5), ("quero 5 camisa azul", 5),
        ):
            with self.subTest(frase=frase):
                self.assertEqual(self.linhas_depois_de(pedido, frase), {CAMISA: ficam})
                if "menos" in frase or frase.startswith("tira um"):
                    self.assertTrue([i for i in self.lista if i.startswith("cart:qtd:")], self.texto)
        # Com o pedido a caber, «quero 1 camisa azul» pergunta se e o total ou mais uma (KAM-685).
        self.com.maximo = 10_000_000
        self.assertEqual(self.linhas_depois_de("quero 2 camisa azul", "quero 1 camisa azul"), {CAMISA: 2})
        self.assertIn(TEXTOS_DO_CARRINHO["ficar_ou_juntar"], self.texto)

    def test_repetir_a_mesma_frase_nao_dobra_o_pedido(self) -> None:
        # Medido em `staging` a 2027-01-02: confirmou-se o dobro do valor, porque entretanto o limite subiu.
        self.diz("quero 3 camisa azul")
        self.com.maximo = 10_000_000
        self.assertEqual(self.linhas(self.diz("quero 3 camisa azul")), {CAMISA: 3})

    def test_o_turno_que_se_repete_depois_do_aviso_nao_soma(self) -> None:
        self.diz("quero 3 camisa azul")
        self.diz("quero 1 camisa azul", wamid=O_MESMO)
        self.assertEqual(self.linhas(self.diz("quero 1 camisa azul", wamid=O_MESMO)), {CAMISA: 1})

    def test_com_dois_artigos_tirar_pergunta_qual(self) -> None:
        self.diz("quero 2 camisa azul")
        self.diz("quero 2 perfume rosa")
        self.assertAvisa(PEDIDO, "Valor máximo de um pedido por aqui: 30 000 Kz")
        final = self.diz("tira um artigo")
        self.assertEqual(len(self.linhas(final)), 2)
        self.assertTrue([i for i in self.lista if i.startswith("cart:")])

    def test_o_limite_que_desce_depois_do_resumo_diz_se_ao_confirmar(self) -> None:
        self.diz("quero 2 camisa azul")
        self.toca(LEVANTAR)
        self.toca(self.confirmar())
        self.com.maximo = 2_000_000
        self.com.avarias["/internal/create-order"] = [(429, "LIMIT_EXCEEDED")]
        self.toca(next(b for b in self.botoes if b.startswith("meio:transferencia:")))
        self.assertAvisa(UNIDADES, "Valor máximo de um pedido por aqui: 20 000 Kz")

    def test_sem_valor_para_dizer_a_recusa_final_fica_como_estava(self) -> None:
        self.diz("quero 2 camisa azul")
        self.toca(LEVANTAR)
        self.toca(self.confirmar())
        self.com.avarias["/internal/create-order"] = [(429, "LIMIT_EXCEEDED")]
        self.toca(next(b for b in self.botoes if b.startswith("meio:transferencia:")))
        self.assertIn(FRASE_DO_AVISO["LIMIT_EXCEEDED"], self.texto)

    def test_um_com_anterior_vende_como_antes(self) -> None:
        self.com.antigo_no_maximo = True
        self.diz("quero 3 camisa azul")
        self.toca(LEVANTAR)
        self.assertTrue(self.confirmar())


class TestComDoisArtigosNaFrase(TestAcimaDoMaximo):
    PORTAS = {**TestAcimaDoMaximo.PORTAS, "estado_da_conversa": True}

    def test_repetir_a_frase_de_dois_artigos_nao_dobra_o_pedido(self) -> None:
        for frase, ficam in (
            ("quero 2 camisa azul e 2 perfume rosa", {CAMISA: 2, PERFUME: 2}),
            ("quero 2 camisa azul, 2 perfume rosa e 1 camisa azul", {CAMISA: 3, PERFUME: 2}),
        ):
            with self.subTest(frase=frase):
                self.assertEqual(self.linhas_depois_de(frase, frase), ficam)


class ComMaximoEDados(_ComMaximo, test_dados_do_cliente.ComDosDados):
    maximo = 3_000_000


class TestComOsDadosPorDizer(test_dados_do_cliente.ComDados):
    COM = ComMaximoEDados

    def test_o_nome_escrito_guarda_se_e_o_resto_so_se_pergunta_quando_couber(self) -> None:
        self.confirmar()
        self.assertIn(TEXTOS_DOS_DADOS["nome"], self.texto)
        self.escreve("quero 3")
        self.assertIn(PASSA, self.texto)
        self.escreve("Domingos Kiala")
        self.assertEqual(self.com.escritas, [("nome", "dado", "Domingos Kiala")])
        self.assertIn(PASSA, self.texto)
        self.assertNotIn(TEXTOS_DOS_DADOS["numero"], self.texto)
        self.escreve("quero 1")
        self.assertIn(TEXTOS_DOS_DADOS["numero"], self.texto)


class TestSemVariasLinhas(ComVariasLinhas):
    """Sem a lista do «Mudar carrinho», a saida e um colega."""

    COM = ComMaximoESugestoes
    PORTAS = {"jornada": True}

    def test_a_saida_e_um_colega(self) -> None:
        self.diz("quero 3 camisa azul")
        self.assertIn(PASSA, self.texto)
        self.assertEqual(list(self.botoes), ["falar_com_humano"])


class TestSemSugestoes(ComSugestoes):
    COM = ComMaximoESugestoes

    def test_nao_se_sugere_mais_nada_a_quem_ja_passou_o_valor(self) -> None:
        self.diz("quero 3 camisa azul")
        self.assertIn(PASSA, self.texto)
        self.assertEqual(self.idx.perguntas, [])
        self.abrir()
        self.diz("quero 2 camisa azul")
        self.assertEqual(len(self.idx.perguntas), 1)


class TestALinha(unittest.TestCase):
    def test_o_que_nao_se_le_cala_se(self) -> None:
        for maximo in (None, "", "-5", "50 000", 5_000_000, "٥"):
            self.assertEqual(condicoes.linhas_do_maximo({"maximo_minor": maximo}), (), maximo)

    def test_os_textos_nao_falam_da_confianca_nem_de_erro(self) -> None:
        linha = condicoes.linhas_do_maximo({"maximo_minor": "5000000", "entrega_minor": "0"})[0]
        for dito in (UNIDADES, PEDIDO, ARTIGO, ENTREGA, linha):
            for palavra in ("limite", "confiança", "segurança", "nova", "recus", "?"):
                self.assertNotIn(palavra, dito.lower())


if __name__ == "__main__":
    unittest.main()
