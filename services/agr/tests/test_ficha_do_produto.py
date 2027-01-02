"""KAM-388: depois de escolher um artigo, «Comprar», «Ver detalhes» e «Outro produto»."""

from __future__ import annotations

import unittest
from typing import Any

from kamba_agr.degradacao import DetectorDeDegradacao
from kamba_agr.ficha_do_produto import FichaPorLer, FichasDoProduto
from kamba_agr.llm.erros import TempoEsgotado
from kamba_agr.verticais.vendedor.fakes import Produto
from kamba_agr.verticais.vendedor.textos import (
    BOTAO_HUMANO,
    MSG_DIGA_O_QUE_PROCURA,
    TEXTOS_DA_FICHA,
    TEXTOS_DAS_ESCOLHAS,
)
from test_escolhas import Conversa

POLO = Produto("cat-polo1", "Camisa Polo", "fixo", 1_000_000, 4)
SEM_STOCK = Produto("cat-esgotada", "Saia Esgotada", "fixo", 1_000_000, 0)
SOB_CONSULTA = Produto("cat-fato", "Fato de Linho", "sob_consulta", None, None)
INDICATIVO = Produto("cat-lenco", "Lenço de Seda", "fixo", 300_000, 9, "indicativo")
POR_CONFIRMAR = Produto("cat-vestido", "Vestido Longo", "fixo", 900_000, 9, "confirmar_dono")
FICHA = ("Camisa 100% algodão, corte direito.", "Marca: Nike", "Cor: azul", "Garantia: 12 meses")

COMPRAR, DETALHES, OUTRO = f"art:comprar:{POLO.sku}", f"art:detalhes:{POLO.sku}", "art:outro"
O_QUE_FAZER = TEXTOS_DA_FICHA["o_que_fazer"]
QUANTAS = TEXTOS_DAS_ESCOLHAS["quantas_na_lista"]


class Fichas:
    """O COM de duplo: a ficha de cada `sku`, e as leituras."""

    def __init__(self, *linhas: str, falha: bool = False) -> None:
        self.linhas, self.falha, self.lidas = linhas, falha, []

    def ler(self, *, tenant_id: str, sku: str, turn_id: str) -> tuple[str, ...]:
        self.lidas.append(sku)
        if self.falha:
            raise FichaPorLer("com_indisponivel")
        return self.linhas


class Orcamentos:
    async def activo(self, _tenant: str) -> bool:
        return True


def conversa(fichas: Any, *catalogo: Produto, **extra: Any) -> Conversa:
    return Conversa(*(catalogo or (POLO, SEM_STOCK, SOB_CONSULTA)), fichas=fichas, **extra)


class TestOsBotoesDoArtigo(unittest.TestCase):
    def test_com_ficha_sao_tres_e_sem_ficha_dois(self) -> None:
        for fichas, ids in (
            (Fichas(*FICHA), [COMPRAR, DETALHES, OUTRO]),
            (Fichas(), [COMPRAR, OUTRO]),
            (Fichas(*FICHA, falha=True), [COMPRAR, OUTRO]),
        ):
            with self.subTest(ids=ids):
                c = conversa(fichas)
                c.turno("quanto custa a camisa polo?")
                self.assertEqual(c.ids, ids)
                self.assertIn(O_QUE_FAZER, c.texto)
                self.assertNotIn(QUANTAS, c.texto)
                self.assertNotIn("algodão", c.texto, "a ficha so se mostra quando a pedem")
                self.assertEqual(fichas.lidas, [POLO.sku])

    def test_sem_a_flag_a_quantidade_pergunta_se_logo(self) -> None:
        c = conversa(None)
        c.turno("quanto custa a camisa polo?")
        self.assertIn(QUANTAS, c.texto)
        self.assertNotIn(COMPRAR, c.ids)

    def test_a_flag_sem_o_tradutor_ou_sem_a_jornada_nao_vale(self) -> None:
        fichas = Fichas(*FICHA)
        c = conversa(fichas, tradutor=False)
        c.turno("quanto custa a camisa polo?")
        self.assertNotIn(COMPRAR, c.ids)
        self.assertEqual(fichas.lidas, [])

    def test_dois_artigos_continuam_em_lista_e_nao_se_le_ficha(self) -> None:
        fichas = Fichas(*FICHA)
        c = conversa(fichas)
        c.turno("tem roupa?")
        self.assertIn(f"opt:{POLO.sku}", c.ids)
        self.assertEqual(fichas.lidas, [])
        c.toca(f"opt:{POLO.sku}")
        self.assertEqual(c.ids, [COMPRAR, DETALHES, OUTRO])

    def test_esgotado_nao_se_compra_mas_ha_o_que_fazer(self) -> None:
        c = conversa(Fichas(*FICHA))
        c.turno("quanto custa a saia esgotada?")
        self.assertEqual(c.ids, [f"art:detalhes:{SEM_STOCK.sku}", OUTRO])

    def test_um_stock_que_a_loja_confirma_compra_se_e_a_quantidade_toca_se(self) -> None:
        for produto in (INDICATIVO, POR_CONFIRMAR):
            with self.subTest(modo=produto.stock_modo):
                c = conversa(Fichas(*FICHA), produto)
                c.turno(f"quanto custa o {produto.designacao.lower()}?")
                self.assertEqual(c.ids, [f"art:comprar:{produto.sku}", f"art:detalhes:{produto.sku}", OUTRO])
                c.toca(f"art:comprar:{produto.sku}")
                # KAM-679: a lista e fixa, e nao diz quantos ha.
                self.assertEqual(c.ids, [f"qty:{produto.sku}:{n}" for n in range(1, 6)])
                self.assertNotIn(O_QUE_FAZER, c.texto)
                self.assertEqual(c.toca(c.ids[1])["cart"]["items"], ((produto.sku, 2),))

    def test_com_a_loja_em_baixo_fica_o_colega_e_nao_a_pergunta(self) -> None:
        c = conversa(Fichas(*FICHA))
        c.backend.avarias["get_price_stock"] = ["UPSTREAM_DOWN"] * 5
        c.turno("quanto custa a camisa polo?")
        self.assertNotIn(O_QUE_FAZER, c.texto)
        self.assertEqual(c.ids, [BOTAO_HUMANO])

    def test_sob_consulta_leva_o_colega(self) -> None:
        c = conversa(Fichas(*FICHA))
        c.turno("quanto custa o fato de linho?")
        self.assertEqual(c.ids, [f"art:detalhes:{SOB_CONSULTA.sku}", OUTRO, BOTAO_HUMANO])


class TestVerDetalhes(unittest.TestCase):
    def test_o_toque_mostra_a_ficha_sem_sku_nem_stock(self) -> None:
        c = conversa(Fichas(*FICHA))
        c.turno("quanto custa a camisa polo?")
        c.toca(DETALHES)
        for linha in FICHA:
            self.assertIn(f"\n{linha}\n", c.texto)
        self.assertNotIn(POLO.sku, c.texto)
        self.assertNotIn("stock", c.texto.lower())
        self.assertEqual(c.ids, [COMPRAR, OUTRO], "o que ja esta a vista nao se oferece")

    def test_escrito_vale_pelo_toque(self) -> None:
        for texto in ("ver detalhes", "quero ver os detalhes", "detalhes", "mais detalhes"):
            with self.subTest(texto=texto):
                c = conversa(Fichas(*FICHA))
                c.turno("quanto custa a camisa polo?")
                c.turno(texto)
                self.assertIn(FICHA[0], c.texto)

    def test_um_toque_antigo_sem_ficha_di_lo_e_segue(self) -> None:
        c = conversa(Fichas())
        c.turno("quanto custa a camisa polo?")
        c.toca(DETALHES)
        self.assertIn(TEXTOS_DA_FICHA["sem_detalhes"], c.texto)
        self.assertEqual(c.ids, [COMPRAR, OUTRO])

    def test_uma_linha_que_a_guarda_recusa_nao_cala_as_outras(self) -> None:
        c = conversa(Fichas("O pagamento está confirmado.", f"Código: {POLO.sku}", "Cor: azul"))
        c.turno("quanto custa a camisa polo?")
        c.toca(DETALHES)
        self.assertIn("Cor: azul", c.texto)
        self.assertNotIn("confirmado", c.texto)
        self.assertNotIn(POLO.sku, c.texto)

    def test_duas_linhas_que_so_juntas_a_guarda_recusa(self) -> None:
        c = conversa(Fichas("Aceita pagamento em mão.", "Selo: validado", "Cor: azul"))
        c.turno("quanto custa a camisa polo?")
        c.toca(DETALHES)
        self.assertIn("Aceita pagamento em mão.", c.texto)
        self.assertNotIn("validado", c.texto)
        self.assertIn("Cor: azul", c.texto)

    def test_ler_os_detalhes_nao_gasta_o_orcamento_oferecido(self) -> None:
        c = conversa(Fichas(*FICHA), orcamentos=Orcamentos())
        c.turno("quanto custa 5 fato de linho?")
        [pedir] = [i for i in c.ids if i.startswith("confirm:")]
        final = c.toca(f"art:detalhes:{SOB_CONSULTA.sku}")
        self.assertIn(pedir, c.ids)
        self.assertEqual(final["orcamento_oferecido"]["quantidade"], 5)

    def test_um_toque_com_a_loja_em_baixo_nao_diz_que_o_artigo_nao_existe(self) -> None:
        c = conversa(Fichas(*FICHA))
        c.turno("quanto custa a camisa polo?")
        c.backend.avarias["get_price_stock"] = ["UPSTREAM_DOWN"] * 5
        c.toca(DETALHES)
        self.assertIn("não respondeu", c.texto)
        self.assertEqual(c.ids, [BOTAO_HUMANO])

    def test_a_ficha_maxima_cabe_com_os_botoes(self) -> None:
        linhas = ("Um tecido leve. " * 18, *(f"Medida do lado {n}: " + "largo " * 6 for n in "abcdefgh"))
        self.assertGreater(sum(map(len, linhas)), 600)
        c = conversa(Fichas(*linhas))
        c.turno("quanto custa a camisa polo?")
        c.toca(DETALHES)
        self.assertLess(len(c.texto), 1024)
        self.assertEqual(c.ids, [COMPRAR, OUTRO])

    def test_com_o_modelo_em_baixo_o_toque_continua_a_servir(self) -> None:
        c = conversa(Fichas(*FICHA), degradacao=DetectorDeDegradacao(relogio=lambda: 0.0))
        c.turno("quanto custa a camisa polo?")
        for _ in range(10):
            c.deps.degradacao.registar_falha(c.tenant, TempoEsgotado("x", "router", 504))
        c.toca(DETALHES)
        self.assertIn(FICHA[0], c.texto)


class TestComprar(unittest.TestCase):
    def test_leva_a_quantidade_e_a_quantidade_ao_carrinho(self) -> None:
        for passo in ("toque", "comprar", "quero comprar"):
            with self.subTest(passo=passo):
                fichas = Fichas(*FICHA)
                c = conversa(fichas)
                c.turno("quanto custa a camisa polo?")
                c.toca(COMPRAR) if passo == "toque" else c.turno(passo)
                self.assertIn(QUANTAS, c.texto)
                self.assertEqual(c.ids, [f"qty:{POLO.sku}:{n}" for n in range(1, 5)])
                self.assertEqual(fichas.lidas, [POLO.sku], "para perguntar a quantidade nao se le a ficha")
                final = c.toca(f"qty:{POLO.sku}:2")
                self.assertEqual(final["cart"]["items"], ((POLO.sku, 2),))

    def test_quem_escreve_logo_a_quantidade_nao_passa_pelos_botoes(self) -> None:
        for texto in ("quero 2", "2"):
            with self.subTest(texto=texto):
                c = conversa(Fichas(*FICHA))
                c.turno("quanto custa a camisa polo?")
                self.assertEqual(c.turno(texto)["cart"]["items"], ((POLO.sku, 2),))

    def test_esgotou_entre_os_dois_toques(self) -> None:
        c = conversa(Fichas(*FICHA))
        c.toca(f"art:comprar:{SEM_STOCK.sku}")
        self.assertIn("sem stock", c.texto)
        self.assertEqual(c.ids, [OUTRO])


class TestOutroProduto(unittest.TestCase):
    def test_pergunta_o_que_procura_e_larga_o_artigo(self) -> None:
        for passo in ("toque", "outro produto", "quero outro produto", "quero outro", "outro"):
            with self.subTest(passo=passo):
                c = conversa(Fichas(*FICHA))
                c.turno("quanto custa a camisa polo?")
                final = c.toca(OUTRO) if passo == "toque" else c.turno(passo)
                self.assertEqual(c.texto, MSG_DIGA_O_QUE_PROCURA)
                self.assertIsNone(final["ultima_oferta"])

    def test_nao_larga_o_carrinho_que_espera(self) -> None:
        c = conversa(Fichas(*FICHA))
        c.turno("quanto custa a camisa polo?")
        c.turno("quero 2")
        final = c.toca(OUTRO)
        self.assertEqual([tuple(i) for i in final["cart"]["items"]], [(POLO.sku, 2)])


class TestAPorta(unittest.TestCase):
    class _Cliente:
        def __init__(self, resposta: Any) -> None:
            self.resposta, self.pedidos = resposta, []

        def chamar(self, rota: str, ctx: Any, corpo: dict[str, Any], tecto_ms: int) -> Any:
            self.pedidos.append((rota, ctx.tenant_id, ctx.vertical, corpo))
            if isinstance(self.resposta, Exception):
                raise self.resposta
            return self.resposta

    def _ler(self, resposta: Any) -> tuple[str, ...]:
        self.cliente = self._Cliente(resposta)
        return FichasDoProduto(self.cliente).ler(tenant_id="t", sku="s", turn_id="w")

    def test_as_linhas_pela_ordem_do_ecra(self) -> None:
        ficha = {
            "descricao": "Leve.", "garantia": "12 meses", "versao": "v", "doDono": True,
            "caracteristicas": [{"nome": "Cor", "valor": "azul"}],
        }
        self.assertEqual(self._ler(ficha), ("Leve.", "Cor: azul", "Garantia: 12 meses"))
        self.assertEqual(self.cliente.pedidos, [("/internal/product-details", "t", "vendedor", {"sku": "s"})])
        self.assertEqual(self._ler({"descricao": None, "garantia": None, "caracteristicas": []}), ())

    def test_uma_resposta_que_nao_serve_levanta(self) -> None:
        for resposta in (RuntimeError("x"), None, {}, {"caracteristicas": None}):
            with self.subTest(resposta=resposta), self.assertRaises(FichaPorLer):
                self._ler(resposta)


if __name__ == "__main__":
    unittest.main()
