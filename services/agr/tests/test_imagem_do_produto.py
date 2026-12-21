"""KAM-357 — a imagem do produto na apresentação ao cliente.

O validador já aceita o bloco `media` (#451). Aqui mede-se o resto do bloco do
ticket, de ponta a ponta pelo grafo do Vendedor: a oferta leva o `media_ref`, o
`compose` cita-o num bloco `media`, o *renderer* põe-no no rascunho, e sem imagem a
resposta sai só com texto. A entrega até à Meta é do KAM-362: o `send` ainda não
leva a imagem, e o ensaio prende isso também.
"""

from __future__ import annotations

import unittest

from kamba_agr.validador.render import BlocoInvalidoError, Oferta, renderizar
from kamba_agr.verticais.vendedor import nos as nos_mod
from kamba_agr.verticais.vendedor.fakes import CATALOGO, BackendDeEnsaio, Produto

from test_vendedor import correr, estado_de, montar

IMAGEM = "media://a1b2c3"


def _catalogo(**imagens: str) -> tuple[Produto, ...]:
    """O catálogo de ensaio com a imagem de cada `sku` indicado."""
    return tuple(
        Produto(p.sku, p.designacao, p.preco_tipo, p.preco_minor, p.stock, p.stock_modo,
                media_ref=imagens.get(p.sku.replace("-", "_")))
        for p in CATALOGO
    )


def _turno(texto: str, catalogo: tuple[Produto, ...], **extra):
    grafo, _, _, saida, _ = montar(backend=BackendDeEnsaio(catalogo=catalogo), **extra)
    final = correr(grafo, estado_de(texto))
    return final, saida


class TestComESemImagem(unittest.TestCase):
    """Critério 2: mostra-a quando existe e degrada a só-texto quando não."""

    def test_o_artigo_com_imagem_leva_o_bloco_e_o_media_ref_no_rascunho(self) -> None:
        final, saida = _turno("quanto custa a camisa azul?", _catalogo(SKU_100=IMAGEM))
        rascunho = final["draft"]
        self.assertTrue(rascunho["ok"])
        self.assertIn({"type": "media", "sku": "SKU-100"}, list(rascunho["blocos"]))
        self.assertEqual(rascunho["media_ref"], IMAGEM)
        self.assertEqual(len(saida.enviadas), 1)

    def test_sem_imagem_nao_ha_bloco_e_o_texto_e_o_mesmo(self) -> None:
        com, saida_com = _turno("quanto custa a camisa azul?", _catalogo(SKU_100=IMAGEM))
        sem, saida_sem = _turno("quanto custa a camisa azul?", CATALOGO)
        self.assertNotIn("media", [b["type"] for b in sem["draft"]["blocos"]])
        self.assertIsNone(sem["draft"]["media_ref"])
        # O bloco `media` não escreve linha: o texto ao cliente é o mesmo.
        self.assertEqual(saida_com.textos, saida_sem.textos)

    def test_o_send_ainda_nao_leva_a_imagem_do_catalogo(self) -> None:
        # KAM-362: a `agent_replies.media_ref` só aceita a classe `arte`. Se a
        # `media://` fosse no `media` do envio, o INSERT recusava a resposta inteira.
        _, saida = _turno("quanto custa a camisa azul?", _catalogo(SKU_100=IMAGEM))
        self.assertEqual(saida.medias, [None])

    def test_com_dois_artigos_nao_sai_imagem(self) -> None:
        catalogo = _catalogo(SKU_100=IMAGEM) + (
            Produto("SKU-101", "Camisa", "fixo", 1_300_000, 3, media_ref="media://outra"),
        )
        final, _ = _turno("quanto custa a camisa azul?", catalogo)
        self.assertGreaterEqual(len(final["ofertas"]), 2)
        self.assertNotIn("media", [b["type"] for b in final["draft"]["blocos"]])
        self.assertIsNone(final["draft"]["media_ref"])

    def test_no_carrinho_nao_sai_imagem(self) -> None:
        final, _ = _turno("quero comprar a camisa azul", _catalogo(SKU_100=IMAGEM))
        # A oferta do carrinho tem a imagem: e o carrinho que a cala, nao a falta dela.
        self.assertEqual(final["ofertas"][0]["media_ref"], IMAGEM)
        tipos = [b["type"] for b in final["draft"]["blocos"]]
        self.assertIn("total", tipos)
        self.assertNotIn("media", tipos)

    def test_um_media_ref_fora_da_forma_cai_e_o_turno_segue_so_com_texto(self) -> None:
        for ref in ("https://evil.example/x.jpg", "t/abc/arte/x.png", "media:/x"):
            with self.subTest(ref=ref):
                final, saida = _turno("quanto custa a camisa azul?", _catalogo(SKU_100=ref))
                self.assertTrue(final["draft"]["ok"])
                self.assertIsNone(final["draft"]["media_ref"])
                self.assertNotIn("media_ref", final["ofertas"][0])
                self.assertEqual(len(saida.enviadas), 1)
                self.assertIsNone(final.get("handoff_motivo"))

    def test_a_lembranca_da_jornada_nao_leva_a_imagem(self) -> None:
        final, _ = _turno("quanto custa a camisa azul?", _catalogo(SKU_100=IMAGEM), jornada=True)
        self.assertEqual(final["draft"]["media_ref"], IMAGEM)
        self.assertEqual(set(final["ultima_oferta"]), {"sku", "nome", "preco_tipo", "em"})


class TestALinhaDoPrecoNaoTrocaAImagem(unittest.TestCase):
    """Achado da revisao: o `tools_read` junta a linha do `get_price_stock` a oferta."""

    def test_um_media_ref_na_linha_nao_substitui_o_da_pesquisa(self) -> None:
        class ComImagemNaLinha(BackendDeEnsaio):
            def get_price_stock(self, pedido):  # noqa: N805
                resposta = super().get_price_stock(pedido)
                linhas = tuple({**l, "media_ref": "https://x"} for l in resposta.data["linhas"])
                return type(resposta)(data={**resposta.data, "linhas": linhas}, facts=resposta.facts)

        grafo, _, _, _, _ = montar(backend=ComImagemNaLinha(catalogo=_catalogo(SKU_100=IMAGEM)))
        final = correr(grafo, estado_de("quanto custa a camisa azul?"))
        self.assertEqual(final["draft"]["media_ref"], IMAGEM)


class TestOValidadorBarraAImagemAlheia(unittest.TestCase):
    """Critério 4: uma imagem que não cite um produto do *output* não sai."""

    OFERTAS = (Oferta(sku="SKU-100", nome="Camisa Azul", preco_tipo="fixo", media_ref=IMAGEM),)

    def test_o_sku_de_outro_produto_levanta(self) -> None:
        with self.assertRaises(BlocoInvalidoError):
            renderizar([{"type": "media", "sku": "SKU-999"}], (), self.OFERTAS)

    def test_no_grafo_o_bloco_alheio_vai_pelo_caminho_do_bloco_invalido(self) -> None:
        grafo, deps, *_ = montar()
        validar = nos_mod.validate(deps)
        estado = estado_de("x")
        estado["ofertas"] = ({"sku": "SKU-100", "nome": "Camisa Azul", "preco_tipo": "fixo",
                              "media_ref": IMAGEM},)
        estado["draft"] = {"blocos": ({"type": "media", "sku": "SKU-999"},)}
        import asyncio

        delta = asyncio.run(validar(estado))
        self.assertEqual(delta["draft"]["erros"], ("bloco_invalido",))
        self.assertIsNone(delta["draft"]["media_ref"])
        self.assertEqual(delta["draft"]["texto"], "")


if __name__ == "__main__":
    unittest.main()
