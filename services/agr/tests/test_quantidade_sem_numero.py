"""KAM-679: um artigo que a loja vende sem garantir quantos ha leva uma lista de quantidades fixa."""

from __future__ import annotations

import unittest

from kamba_agr.degradacao import DetectorDeDegradacao
from kamba_agr.llm.erros import TempoEsgotado
from kamba_agr.tls.erros import OUT_OF_STOCK, Fact
from kamba_agr.validador.render import QUANTIDADES_SEM_NUMERO, BlocoInvalidoError, Oferta, renderizar
from kamba_agr.verticais.vendedor.fakes import Produto
from kamba_agr.verticais.vendedor.textos import (
    FRASE_DO_AVISO,
    TEXTOS_DA_JORNADA,
    TEXTOS_DAS_ESCOLHAS,
)
from test_escolhas import Conversa

SKU = "TM-001"
LISTA = [f"qty:{SKU}:{n}" for n in range(1, QUANTIDADES_SEM_NUMERO + 1)]
QUANTAS = TEXTOS_DAS_ESCOLHAS["quantas_na_lista_ou_mais"]


def rato(stock: int, modo: str = "indicativo", sku: str = SKU) -> Produto:
    return Produto(sku, "Rato Sem Fios", "fixo", 300_000, stock, modo)


def mostrado(produto: Produto, **extra: object) -> Conversa:
    c = Conversa(produto, **extra)
    c.turno("quanto custa o rato sem fios?")
    return c


class TestAListaFixa(unittest.TestCase):
    def test_a_resposta_e_a_mesma_com_uma_unidade_ou_com_novecentas(self) -> None:
        """A decisao A do KAM-334: o que se ve nao pode mudar com o que ha."""
        for modo in ("indicativo", "confirmar_dono"):
            pouco, muito = mostrado(rato(1, modo)), mostrado(rato(900, modo))
            with self.subTest(modo=modo):
                self.assertEqual(pouco.ids, LISTA)
                self.assertIn(QUANTAS, pouco.texto)
                self.assertEqual((pouco.texto, pouco.ids), (muito.texto, muito.ids))
                self.assertNotIn("stock", pouco.texto.lower())

    def test_o_toque_e_o_numero_escrito_chegam_ao_carrinho(self) -> None:
        for resposta in (lambda c: c.toca(f"qty:{SKU}:2"), lambda c: c.turno("quero 2"), lambda c: c.turno("2")):
            c = mostrado(rato(9))
            self.assertEqual(resposta(c)["cart"]["items"], ((SKU, 2),))

    def test_mais_do_que_ha_recusa_se_e_ha_por_onde_seguir(self) -> None:
        c = mostrado(rato(3))
        fim = c.toca(f"qty:{SKU}:5")
        self.assertFalse((fim.get("cart") or {}).get("items"))
        self.assertIn(FRASE_DO_AVISO[OUT_OF_STOCK], c.texto)
        self.assertNotRegex(c.texto, r"\b3\b", "a recusa nao diz quantas ha")
        self.assertIn(TEXTOS_DAS_ESCOLHAS["menos_na_lista"], c.texto)
        self.assertEqual(c.ids, LISTA[:4], "ate um abaixo do que pediu, e nao ate ao que ha")
        c.toca(LISTA[3])
        self.assertEqual(c.ids, LISTA[:3])
        self.assertEqual(c.turno("2")["cart"]["items"], ((SKU, 2),))

    def test_quem_pediu_muitas_sabe_que_pode_escrever(self) -> None:
        c = mostrado(rato(30))
        c.turno("quero 200")
        self.assertEqual(c.ids, LISTA)
        self.assertIn(TEXTOS_DAS_ESCOLHAS["menos_na_lista_ou_mais"], c.texto)

    def test_num_garantido_a_lista_curta_vai_ate_ao_que_ha(self) -> None:
        c = mostrado(rato(3, "garantido"))
        c.turno("quero 8")
        self.assertEqual(c.ids, LISTA[:3])

    def test_sem_nenhuma_nao_se_pergunta_outra_vez(self) -> None:
        for modo in ("indicativo", "garantido"):
            with self.subTest(modo=modo):
                c = mostrado(rato(9, modo))
                c.backend.catalogo = (rato(0, modo),)
                fim = c.turno("quero 200 rato sem fios")
                self.assertIn(FRASE_DO_AVISO[OUT_OF_STOCK], c.texto)
                self.assertEqual(c.ids, [])
                self.assertIsNone(fim["ultima_oferta"])

    def test_com_outro_artigo_no_carrinho_diz_se_como_pedir_menos(self) -> None:
        outro = Produto("TM-002", "Camisa Azul", "fixo", 500_000, 9)
        c = Conversa(rato(3), outro)
        c.turno("quanto custa a camisa azul?")
        c.toca("qty:TM-002:2")
        c.turno("quanto custa o rato sem fios?")
        c.toca(f"qty:{SKU}:5")
        self.assertIn(TEXTOS_DAS_ESCOLHAS["menos_por_escrito"], c.texto)
        self.assertEqual(set(c.turno("2")["cart"]["items"]), {("TM-002", 2), (SKU, 2)})

    def test_com_a_leitura_em_baixo_fica_a_recusa(self) -> None:
        c = mostrado(rato(3))
        c.backend.avarias["get_price_stock"] = ["UPSTREAM_DOWN"] * 5
        c.toca(f"qty:{SKU}:5")
        self.assertIn(FRASE_DO_AVISO[OUT_OF_STOCK], c.texto)

    def test_quem_garante_o_numero_fica_como_estava(self) -> None:
        self.assertEqual(mostrado(rato(3, "garantido")).ids, LISTA[:3])
        self.assertNotIn(LISTA[0], mostrado(rato(0, "garantido")).ids)

    def test_sem_o_tradutor_nada_muda(self) -> None:
        c = mostrado(rato(9), tradutor=False)
        self.assertEqual(c.ids, [])

    def test_com_a_loja_em_baixo_nao_ha_lista(self) -> None:
        c = Conversa(rato(9))
        c.backend.avarias["get_price_stock"] = ["UPSTREAM_DOWN"] * 5
        c.turno("quanto custa o rato sem fios?")
        self.assertNotIn(LISTA[0], c.ids)

    def test_um_sku_que_nao_cabe_num_id_escreve_se(self) -> None:
        c = mostrado(rato(9, sku="TM 01"))
        self.assertEqual(c.ids, [])
        self.assertIn(TEXTOS_DA_JORNADA["passo_seguinte"], c.texto)

    def test_com_o_modelo_em_baixo_ha_lista_e_nao_se_convida_a_escrever(self) -> None:
        c = Conversa(rato(9), degradacao=DetectorDeDegradacao(relogio=lambda: 0.0))
        c.turno("quanto custa o rato sem fios?")
        for _ in range(10):
            c.deps.degradacao.registar_falha(c.tenant, TempoEsgotado("x", "router", 504))
        c.toca(f"opt:{SKU}")
        self.assertEqual(c.ids, LISTA)
        self.assertIn(TEXTOS_DAS_ESCOLHAS["quantas_na_lista"], c.texto)


class TestAlterarNoCarrinho(unittest.TestCase):
    def test_alterar_a_quantidade_leva_a_lista_fixa(self) -> None:
        c = mostrado(rato(3))
        vivo = c.toca(f"qty:{SKU}:1")["cart"]
        fim = c.toca(f"cart:alterar:{vivo['cart_id']}:0")
        de = fim["cart"]["cart_id"]
        self.assertEqual(c.ids, [f"cart:qtd:{de}:0:{n}" for n in range(1, QUANTIDADES_SEM_NUMERO + 1)])
        self.assertIn(TEXTOS_DAS_ESCOLHAS["quantas_do_artigo_ou_mais"], c.texto)
        self.assertEqual(c.toca(c.ids[1])["cart"]["items"], ((SKU, 2),))


class TestORenderizador(unittest.TestCase):
    OFERTAS = (Oferta(sku=SKU, nome="Rato", preco_tipo="fixo"),)

    def _linhas(self, *facts: Fact, **campos: object) -> list[str]:
        bloco = {"type": "lista", "opcoes": "qty", "sku": SKU, **campos}
        return [x["titulo"] for x in renderizar([bloco], facts, self.OFERTAS).lista]

    def test_sem_a_marca_e_sem_fact_continua_a_recusar(self) -> None:
        with self.assertRaises(BlocoInvalidoError):
            self._linhas()

    def test_havendo_fact_manda_ele(self) -> None:
        def stock(n: int) -> Fact:
            return Fact("f1", "stock", n, "2027-01-02T10:00:00Z", SKU)

        self.assertEqual(self._linhas(stock(2), stock_por_confirmar=True), ["1", "2"])
        with self.assertRaises(BlocoInvalidoError):
            self._linhas(stock(0), stock_por_confirmar=True)
        self.assertEqual(self._linhas(stock_por_confirmar=True), ["1", "2", "3", "4", "5"])


if __name__ == "__main__":
    unittest.main()
