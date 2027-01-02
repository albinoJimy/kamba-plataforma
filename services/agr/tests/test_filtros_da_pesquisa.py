"""O que o cliente le quando a pesquisa larga um filtro do pedido dele (KAM-386)."""

from __future__ import annotations

import dataclasses
import unittest

from kamba_agr.tls.erros import NOT_FOUND
from kamba_agr.tls.especificacoes import Pedido, Resposta
from kamba_agr.verticais.vendedor import nos as nos_mod
from kamba_agr.verticais.vendedor.arestas import AVISOS, AVISOS_DOS_FILTROS, NADA_COM_TUDO, NADA_NESSE_PRECO
from kamba_agr.verticais.vendedor.fakes import CATALOGO
from kamba_agr.verticais.vendedor.leitura import _SEM_ARTIGO
from kamba_core.idx.filtros import _DE_CONVERSA

from test_jornada_do_vendedor import MAIS, _BackendPaginado, _camisas
from test_vendedor import _Conversa


class _BackendQueLarga(_BackendPaginado):
    largados: tuple[str, ...] = ("preco",)

    def __init__(self, **extra) -> None:
        super().__init__(**extra)
        self.perguntas: list[str] = []

    def search_catalog(self, pedido: Pedido) -> Resposta:
        self.perguntas.append(pedido.args.query)
        resposta = super().search_catalog(pedido)
        return Resposta(data={**resposta.data, "filtros_largados": self.largados, "so_parecidos": True})


class TestAvisoDosFiltros(unittest.TestCase):
    def conversa(self, largados: tuple[str, ...] = ("preco",), catalogo=None, **extra) -> _Conversa:
        backend = _BackendQueLarga(catalogo=catalogo or _camisas(8))
        backend.largados = largados
        return _Conversa(backend=backend, jornada=True, paginacao=True, **extra)

    def test_o_aviso_diz_o_que_falhou_e_vem_antes_dos_parecidos(self) -> None:
        for largados, aviso in (
            (("preco",), NADA_NESSE_PRECO),
            (("marca",), NADA_COM_TUDO),
            (("caracteristicas", "preco"), NADA_COM_TUDO),
        ):
            with self.subTest(largados=largados):
                conversa = self.conversa(largados)
                final = conversa.turno("quanto custa a camisa azul")
                self.assertEqual(final["avisos"], (aviso,))
                self.assertEqual(len(final["ofertas"]), 5)
                texto = conversa.saida.textos[-1]
                self.assertLess(texto.index(nos_mod.FRASE_DO_AVISO[aviso]), texto.index("Camisa"))

    def test_a_pesquisa_recebe_o_pedido_inteiro_a_perguntar_e_a_comprar(self) -> None:
        """Os filtros saem da pergunta dentro do `search_catalog`: ela tem de la chegar inteira."""
        for texto in ("quanto custa um Frigorífico Samsung até 500 mil?", "quero comprar um Frigorífico Samsung até 500 mil"):
            with self.subTest(texto=texto):
                conversa = self.conversa()
                conversa.turno(texto)
                self.assertEqual(conversa.backend.perguntas, [texto])

    def test_o_ver_mais_nao_repete_o_aviso(self) -> None:
        conversa = self.conversa()
        conversa.turno("quanto custa a camisa azul")
        botao = next(linha["id"] for linha in conversa.saida.listas[-1] if linha["id"].startswith(MAIS))
        final = conversa.turno(botao, tipo="interactive")
        self.assertEqual(len(final["ofertas"]), 3)
        self.assertNotIn(NADA_NESSE_PRECO, final.get("avisos") or ())

    def test_uma_compra_mostra_os_parecidos_e_nao_poe_nenhum_no_carrinho(self) -> None:
        for varias in (False, True):
            with self.subTest(varias_linhas=varias):
                conversa = self.conversa(("caracteristicas",), varias_linhas=varias)
                final = conversa.turno("quero comprar 2 camisas azuis")
                self.assertEqual(final["intent"], "comprar")
                self.assertIsNone(final.get("cart"))
                self.assertIn(nos_mod.FRASE_DO_AVISO[NADA_COM_TUDO], conversa.saida.textos[-1])
                # Com o preco de agora, e a escolha na lista: o toque abre esse artigo.
                self.assertIn("price", {f.kind for f in final["facts"]})
                tocado = conversa.saida.listas[-1][0]["id"]
                self.assertTrue(tocado.startswith("opt:"))
                final = conversa.turno(tocado, tipo="interactive")
                self.assertEqual([o["sku"] for o in final["ofertas"]], [tocado.removeprefix("opt:")])

    def test_com_um_so_parecido_a_compra_seguinte_e_dele(self) -> None:
        conversa = self.conversa(("marca",), catalogo=CATALOGO[:1])
        self.assertIsNone(conversa.turno("quero comprar uma camisa Lua").get("cart"))
        final = conversa.turno("quero comprar 1")
        self.assertEqual(final["cart"]["items"], ((CATALOGO[0].sku, 1),))

    def test_numa_compra_o_que_so_esta_na_descricao_mostra_se_sem_aviso(self) -> None:
        conversa = self.conversa(())
        final = conversa.turno("quero comprar um iphone")
        self.assertIsNone(final.get("cart"))
        self.assertFalse(final.get("avisos"))
        self.assertTrue(conversa.saida.listas[-1][0]["id"].startswith("opt:"))

    def test_a_loja_em_baixo_nao_se_anuncia_uma_lista_nem_se_compra_o_que_nao_se_mostrou(self) -> None:
        conversa = self.conversa(("marca",), catalogo=CATALOGO[:1])
        conversa.backend.avarias["get_price_stock"] = ["UPSTREAM_DOWN"] * 9
        final = conversa.turno("quero comprar uma camisa Lua")
        self.assertNotIn(NADA_COM_TUDO, final["avisos"])
        self.assertIsNone(final.get("ultima_oferta"))

    def test_esgotado_o_unico_parecido_diz_se_que_nao_ha(self) -> None:
        esgotado = dataclasses.replace(CATALOGO[0], stock=0)
        final = self.conversa(("marca",), catalogo=(esgotado,)).turno("quero comprar uma camisa Lua")
        self.assertEqual(final["avisos"], (NOT_FOUND,))
        self.assertIsNone(final.get("cart"))

    def test_o_ver_mais_da_pesquisa_anterior_acaba(self) -> None:
        conversa = self.conversa()
        conversa.backend.largados = ()
        self.assertTrue(conversa.turno("quanto custa a camisa").get("paginacao"))
        conversa.backend.largados = ("marca",)
        self.assertIsNone(conversa.turno("quero comprar uma camisa Lua").get("paginacao"))
        self.assertFalse([l for l in conversa.saida.listas[-1] if l["id"].startswith(MAIS)])

    def test_as_palavras_de_compra_nunca_nomeiam_um_produto_da_descricao(self) -> None:
        """As duas listas dizem o mesmo: uma palavra so numa delas pos arroz no carrinho."""
        self.assertLessEqual(_SEM_ARTIGO, _DE_CONVERSA)

    def test_os_avisos_estao_no_dominio_e_tem_frase_sem_algarismos(self) -> None:
        for aviso in AVISOS_DOS_FILTROS:
            self.assertIn(aviso, AVISOS)
            self.assertFalse(any(c.isdigit() for c in nos_mod.FRASE_DO_AVISO[aviso]))


class _BackendDoTipo(_BackendPaginado):
    """Uma loja com varios artigos do tipo que o cliente pede (KAM-668)."""

    paginas: tuple = ()

    def search_catalog(self, pedido: Pedido) -> Resposta:
        self.paginas = (*self.paginas, pedido.paginacao)
        resposta = super().search_catalog(pedido)
        candidatos = resposta.data["candidatos"]
        if not pedido.paginacao:
            candidatos = candidatos[:3]
        return Resposta(data={**resposta.data, "candidatos": candidatos, **({"por_escolher": True} if len(candidatos) > 1 else {})})


class TestQuemSoDisseOTipo(unittest.TestCase):
    def conversa(self, n: int = 8, **extra) -> _Conversa:
        return _Conversa(backend=_BackendDoTipo(catalogo=_camisas(n)), jornada=True, **{"paginacao": True, **extra})

    def test_a_compra_mostra_todos_com_o_ver_mais_e_nao_leva_o_primeiro(self) -> None:
        for varias in (False, True):
            with self.subTest(varias_linhas=varias):
                conversa = self.conversa(varias_linhas=varias)
                final = conversa.turno("quero comprar uma camisa")
                self.assertIsNone(final.get("cart"))
                self.assertFalse(final.get("avisos"))
                self.assertEqual(len(final["ofertas"]), 5)
                # A procura conta-se uma vez, e nao por cada leitura.
                self.assertEqual([bool(p and p.get("ja_contada")) for p in conversa.backend.paginas], [False, True])
                mais = next(l["id"] for l in conversa.saida.listas[-1] if l["id"].startswith(MAIS))
                self.assertEqual(len(conversa.turno(mais, tipo="interactive")["ofertas"]), 3)

    def test_o_toque_num_deles_abre_o(self) -> None:
        conversa = self.conversa()
        conversa.turno("quero comprar uma camisa")
        tocado = conversa.saida.listas[-1][1]["id"]
        final = conversa.turno(tocado, tipo="interactive")
        self.assertEqual([o["sku"] for o in final["ofertas"]], [tocado.removeprefix("opt:")])

    def test_sem_paginacao_mostram_se_os_tres(self) -> None:
        final = self.conversa(paginacao=False).turno("quero comprar uma camisa")
        self.assertIsNone(final.get("cart"))
        self.assertEqual(len(final["ofertas"]), 3)

    def test_com_um_so_a_compra_segue(self) -> None:
        self.assertIsNotNone(self.conversa(1).turno("quero comprar uma camisa").get("cart"))


if __name__ == "__main__":
    unittest.main()
