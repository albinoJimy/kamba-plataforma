"""KAM-389: um produto com variantes so se compra depois de o cliente escolher uma combinacao com stock.

Pelo grafo inteiro. O que o COM responde e recusa, contra a base, esta em
`db/tests_produtos/test_variantes.py` e `db/tests_entrada/test_variantes.py`.
"""

from __future__ import annotations

import unittest
from typing import Any

from kamba_agr.degradacao import DetectorDeDegradacao
from kamba_agr.llm.erros import TempoEsgotado
from kamba_agr.tls.erros import NOT_FOUND, OUT_OF_STOCK, UPSTREAM_DOWN, VALIDATION_ERROR
from kamba_agr.tls.especificacoes import ErroDeBackend
from kamba_agr.variantes_do_produto import Combinacao, Eixo, Nomeado, Variantes, VariantesDoProduto, VariantesPorLer
from kamba_agr.verticais.vendedor.estado_da_venda import CONFIGURACAO_DE_PRODUTO, passo_do_turno
from kamba_agr.verticais.vendedor.fakes import Produto
from kamba_agr.verticais.vendedor.textos import FRASE_DO_AVISO, TEXTOS_DAS_ESCOLHAS, TEXTOS_DAS_VARIANTES
from kamba_agr.verticais.vendedor.variantes import chave_simples, decidir, ler_valores
from test_escolhas import Conversa
from test_ficha_do_produto import Fichas

T = TEXTOS_DAS_VARIANTES
QUANTAS = TEXTOS_DAS_ESCOLHAS["quantas_na_lista"]
CABO = Produto("cabo", "Cabo USB", "fixo", 300_000, 5)


def eixo(nome: str, *valores: str) -> Eixo:
    return Eixo(chave_simples(nome), nome, tuple(Nomeado(chave_simples(v), v) for v in valores))


def produto(sku: str, nome: str, eixos: tuple[Eixo, ...], stock: dict[tuple[str, ...], int]) -> Variantes:
    """As combinacoes de `stock`, com os valores pelo nome; uma fora dele nao existe."""
    return Variantes(
        sku,
        nome,
        eixos,
        tuple(
            Combinacao("-".join((sku, *map(chave_simples, v))), f"{nome} ({', '.join(v)})", tuple(map(chave_simples, v)), n > 0)
            for v, n in stock.items()
        ),
    )


POLO = produto(
    "polo",
    "Camisa Polo",
    (eixo("Cor", "Azul", "Preto"), eixo("Tamanho", "M", "L", "42")),
    {("Azul", "M"): 4, ("Azul", "42"): 2, ("Preto", "M"): 3, ("Preto", "L"): 0},
)
STOCK_DO_POLO = {"polo-azul-m": 4, "polo-azul-42": 2, "polo-preto-m": 3, "polo-preto-l": 0}


class Loja:
    """O COM de duplo: as variantes de cada produto, e o preco e o stock de cada combinacao."""

    def __init__(self, *produtos: Variantes) -> None:
        self.produtos = {p.sku: p for p in produtos}
        self.falhas = 0
        self.lidas: list[str] = []

    def ler(self, *, tenant_id: str, sku: str, turn_id: str) -> Variantes | None:
        self.lidas.append(sku)
        if self.falhas:
            self.falhas -= 1
            raise VariantesPorLer("com_indisponivel")
        for p in self.produtos.values():
            if sku == p.sku or any(sku == c.sku for c in p.combinacoes):
                return p
        return Variantes(sku, "simples")


def conversa(loja: Loja, stock: dict[str, int], *mais: Produto, **extra: Any) -> Conversa:
    linhas = []
    for p in loja.produtos.values():
        total = sum(stock.get(c.sku, 0) for c in p.combinacoes)
        linhas.append(Produto(p.sku, p.nome, "a_partir_de", 1_000_000, total))
        linhas += [Produto(c.sku, c.nome, "fixo", 1_000_000, stock.get(c.sku, 0)) for c in p.combinacoes]
    c = Conversa(*linhas, *mais, fichas=Fichas(), variantes=loja, **extra)
    pesquisar = c.backend.search_catalog
    filhas = {x.sku for p in loja.produtos.values() for x in p.combinacoes}

    def sem_as_filhas(pedido: Any) -> Any:
        resposta = pesquisar(pedido)
        so = tuple(x for x in resposta.data["candidatos"] if x["sku"] not in filhas)
        resposta.data["candidatos"] = so
        return resposta

    # O indice so tem o documento do produto; as combinacoes chegam pela referencia. O que o
    # duplo devolve filtra-se, porque o `Conversa` o escolhe pelo nome inteiro.
    c.backend.search_catalog = sem_as_filhas  # type: ignore[method-assign]
    return c


def polo(**extra: Any) -> Conversa:
    return conversa(Loja(POLO), STOCK_DO_POLO, CABO, **extra)


def ids(c: Conversa) -> list[str]:
    """Os ids do ecra, em botoes ou em lista."""
    return [i if isinstance(i, str) else i["id"] for i in c.ids]


def itens(final: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(tuple(i) for i in (final.get("cart") or {}).get("items") or ())


class TestUmEixoDeCadaVez(unittest.TestCase):
    def test_do_comprar_ao_carrinho_so_com_toques(self) -> None:
        c = polo(classificador=self.fail)
        c.turno("quanto custa a camisa polo?")
        final = c.toca("art:comprar:polo")
        self.assertEqual(ids(c), ["var:polo:cor:azul", "var:polo:cor:preto"])
        self.assertIn("Que cor quer?", c.texto)
        self.assertNotIn(QUANTAS, c.texto)
        self.assertIsNone(final.get("cart"))
        self.assertEqual(passo_do_turno(final, 0).estado, CONFIGURACAO_DE_PRODUTO)
        c.toca("var:polo:cor:azul")
        self.assertEqual(ids(c), ["var:polo:tamanho:m", "var:polo:tamanho:42"], "o L azul nao existe")
        self.assertIn("Cor: Azul\nQue tamanho quer?", c.texto)
        final = c.toca("var:polo:tamanho:42")
        self.assertIn("Camisa Polo (Azul, 42)", c.texto)
        self.assertIn(T["so_desta"], c.texto)
        self.assertEqual(ids(c), ["qty:polo-azul-42:1", "qty:polo-azul-42:2"])
        self.assertEqual(final["variante"]["versao"], 3)
        final = c.toca("qty:polo-azul-42:2")
        self.assertEqual(itens(final), (("polo-azul-42", 2),))
        self.assertIn("Camisa Polo (Azul, 42)", c.texto)

    def test_escrito_vale_pelo_toque(self) -> None:
        for cor, tamanho, sku in (
            ("azul", "42", "polo-azul-42"),
            ("quero a azul", "o 42", "polo-azul-42"),
            ("Azul, por favor", "tamanho 42", "polo-azul-42"),
            ("a primeira", "pode ser o M", "polo-azul-m"),
            ("tem em azul?", "m", "polo-azul-m"),
            ("azuis", "o segundo", "polo-azul-42"),
        ):
            with self.subTest(cor=cor, tamanho=tamanho):
                c = polo(classificador=lambda *_a: "outro")
                c.turno("quanto custa a camisa polo?")
                c.toca("art:comprar:polo")
                c.turno(cor)
                self.assertIn("Que tamanho quer?", c.texto)
                c.turno(tamanho)
                self.assertTrue(ids(c)[0].startswith(f"qty:{sku}:"), ids(c))

    def test_uma_compra_escrita_pergunta_o_que_falta(self) -> None:
        c = polo()
        final = c.turno("quero comprar 2 camisa polo")
        self.assertIn("Que cor quer?", c.texto)
        self.assertEqual(itens(final), ())
        c.turno("quero comprar a camisa polo azul")
        self.assertIn("Cor: Azul\nQue tamanho quer?", c.texto)

    def test_a_frase_que_diz_tudo_leva_a_quantidade_dela(self) -> None:
        for texto, esperado in (
            ("quero comprar 2 camisa polo azul tamanho 42", ("polo-azul-42", 2)),
            ("quero comprar a camisa polo preta tamanho M", ("polo-preto-m", 1)),
            ("quero comprar 3 camisa polo azul tamanho m", ("polo-azul-m", 3)),
        ):
            with self.subTest(texto=texto):
                self.assertEqual(itens(polo().turno(texto)), (esperado,))

    def test_a_resposta_com_a_quantidade_tambem_a_leva(self) -> None:
        c = polo()
        c.turno("quero comprar camisa polo azul")
        self.assertEqual(itens(c.turno("quero 2 do tamanho 42")), (("polo-azul-42", 2),))

    def test_um_numero_solto_a_frente_do_eixo_nao_e_uma_quantidade(self) -> None:
        c = polo()
        c.turno("quero comprar camisa polo azul")
        final = c.turno("quero 2")
        self.assertIn("Que tamanho quer?", c.texto)
        self.assertNotIn(T["inexistente"], c.texto)
        self.assertEqual(itens(final), ())

    def test_eixo_com_um_so_valor_diz_se_e_nao_se_pergunta(self) -> None:
        so_azul = produto("saia", "Saia", (eixo("Cor", "Azul"), eixo("Tamanho", "S", "M")), {("Azul", "S"): 1, ("Azul", "M"): 1})
        c = conversa(Loja(so_azul), {"saia-azul-s": 1, "saia-azul-m": 1})
        c.toca("art:comprar:saia")
        self.assertIn("Cor: Azul\nQue tamanho quer?", c.texto)
        self.assertNotIn("Que cor", c.texto)

    def test_so_uma_combinacao_segue_direita_a_quantidade(self) -> None:
        unica = produto("saia", "Saia", (eixo("Cor", "Azul"),), {("Azul",): 3})
        c = conversa(Loja(unica), {"saia-azul": 3})
        c.toca("art:comprar:saia")
        self.assertIn("Saia (Azul)", c.texto)
        self.assertEqual(ids(c), [f"qty:saia-azul:{n}" for n in (1, 2, 3)])

    def test_eixo_com_onze_valores_sai_em_paginas(self) -> None:
        for quantos, primeira, segunda in ((10, 10, 0), (11, 10, 2), (19, 10, 10), (20, 10, 10)):
            with self.subTest(quantos=quantos):
                numeros = [str(30 + n) for n in range(quantos)]
                tenis = produto("tenis", "Tenis", (eixo("Tamanho", *numeros),), {(n,): 1 for n in numeros})
                c = conversa(Loja(tenis), {f"tenis-{n}": 1 for n in numeros})
                c.toca("art:comprar:tenis")
                self.assertEqual(len(ids(c)), primeira)
                self.assertEqual(ids(c)[0], "var:tenis:tamanho:30")
                if not segunda:
                    continue
                self.assertEqual(ids(c)[-1], "var:tenis:tamanho:+38")
                c.toca(ids(c)[-1])
                self.assertEqual(ids(c)[0], "var:tenis:tamanho:39")
                self.assertEqual(len(ids(c)), segunda)
                c.turno("34")
                self.assertEqual(ids(c), ["qty:tenis-34:1"], "um valor da primeira pagina continua a servir")

    def test_o_ultimo_da_lista_nao_e_o_ver_mais(self) -> None:
        numeros = [str(30 + n) for n in range(12)]
        c = conversa(Loja(produto("tenis", "Tenis", (eixo("Tamanho", *numeros),), {(n,): 1 for n in numeros})), {f"tenis-{n}": 1 for n in numeros})
        c.toca("art:comprar:tenis")
        c.turno("o último")
        self.assertEqual(ids(c), ["qty:tenis-38:1"])


class TestOQueNaoSeVende(unittest.TestCase):
    def test_a_que_nao_existe_e_a_esgotada_dizem_porque_e_perguntam_outra_vez(self) -> None:
        for cor, toque, motivo in (("azul", "l", "inexistente"), ("preto", "l", "esgotado"), ("azul", "xs", "inexistente")):
            with self.subTest(cor=cor, toque=toque):
                c = polo()
                c.toca("art:comprar:polo")
                c.toca(f"var:polo:cor:{cor}")
                final = c.toca(f"var:polo:tamanho:{toque}")
                self.assertIn(T[motivo], c.texto)
                self.assertIn("Que tamanho quer?", c.texto)
                self.assertEqual(final["variante"]["escolhas"], {"cor": cor}, "a cor fica escolhida")
                self.assertIsNone(final.get("cart"))
                self.assertNotIn("propose_cart", c.backend.chamadas)

    def test_um_tamanho_que_nao_ha_escrito(self) -> None:
        c = polo()
        c.toca("art:comprar:polo")
        c.toca("var:polo:cor:azul")
        c.turno("38")
        self.assertIn(T["inexistente"], c.texto)
        self.assertIn("Que tamanho quer?", c.texto)

    def test_uma_cor_que_nao_ha_escrita(self) -> None:
        c = polo(classificador=lambda *_a: "outro")
        c.toca("art:comprar:polo")
        c.turno("verde")
        self.assertIn(f"{T['inexistente']}\nQue cor quer?", c.texto)
        self.assertEqual(ids(c), ["var:polo:cor:azul", "var:polo:cor:preto"])

    def test_esgotou_entre_a_escolha_e_o_carrinho(self) -> None:
        """O COM recusa, nada se escreve, e primeiro oferecem-se as outras combinacoes."""
        for varias in (True, False):
            with self.subTest(varias=varias):
                loja = Loja(POLO)
                c = conversa(loja, {**STOCK_DO_POLO, "polo-azul-42": 0}, varias_linhas=varias, ajuda_na_pesquisa=True)
                loja.produtos["polo"] = produto("polo", "Camisa Polo", POLO.eixos, {("Azul", "M"): 4, ("Azul", "42"): 0, ("Preto", "M"): 3})
                final = c.toca("qty:polo-azul-42:1")
                self.assertIn(FRASE_DO_AVISO[OUT_OF_STOCK], c.texto)
                self.assertIn("Cor: Azul\nQue tamanho quer?", c.texto)
                self.assertEqual(ids(c), ["var:polo:tamanho:m"])
                self.assertIsNone(final.get("cart"))

    def test_deixou_de_existir_entre_a_escolha_e_o_carrinho(self) -> None:
        loja = Loja(POLO)
        c = conversa(loja, STOCK_DO_POLO)
        c.toca("art:comprar:polo")
        c.toca("var:polo:cor:azul")
        c.toca("var:polo:tamanho:42")
        loja.produtos["polo"] = produto("polo", "Camisa Polo", POLO.eixos, {("Azul", "M"): 4})
        c.backend.catalogo = tuple(p for p in c.backend.catalogo if p.sku != "polo-azul-42")
        final = c.toca("qty:polo-azul-42:1")
        self.assertIn(FRASE_DO_AVISO[NOT_FOUND], c.texto)
        self.assertEqual(ids(c), ["var:polo:tamanho:m"])
        self.assertIsNone(final.get("cart"))

    def test_pedir_mais_do_que_ha_nao_oferece_outra(self) -> None:
        c = polo()
        c.turno("quero comprar 9 camisa polo azul tamanho m")
        self.assertIn(FRASE_DO_AVISO[OUT_OF_STOCK], c.texto)
        self.assertNotIn("Que tamanho", c.texto)

    def test_tudo_esgotado_nao_pergunta(self) -> None:
        nada = produto("polo", "Camisa Polo", POLO.eixos, {("Azul", "M"): 0})
        c = conversa(Loja(nada), {})
        c.turno("quero comprar camisa polo")
        self.assertIn(FRASE_DO_AVISO[OUT_OF_STOCK], c.texto)
        self.assertNotIn("Que cor", c.texto)

    def test_um_produto_que_passou_a_ter_variantes(self) -> None:
        """O COM recusa o produto do carrinho antigo, e o assistente pergunta a cor."""
        loja = Loja(POLO)
        c = conversa(loja, STOCK_DO_POLO)
        loja.falhas = 2
        c.backend.avarias["propose_cart"] = [VALIDATION_ERROR]
        c.turno("quero comprar camisa polo")
        self.assertIn("Que cor quer?", c.texto)


class TestORevisorMediu(unittest.TestCase):
    """As frases da revisao adversarial de 2026-12-27, cada uma com o que comprava antes."""

    def perguntou(self, c: Conversa, final: dict[str, Any], eixo_: str) -> None:
        self.assertIn(f"Que {eixo_} quer?", c.texto)
        self.assertEqual(itens(final), ())

    def test_o_tamanho_dito_com_a_cor_nao_e_uma_quantidade(self) -> None:
        for frase in ("preto 42", "preto, número 42", "preta tamanho 42", "preto 38"):
            with self.subTest(frase=frase):
                c = polo()
                c.toca("art:comprar:polo")
                self.perguntou(c, c.turno(frase), "tamanho")
                self.assertIn(T["inexistente"], c.texto)
        for frase in ("quero comprar a camisa polo preta 42", "quero comprar a camisa polo preta 38"):
            with self.subTest(frase=frase):
                c = polo()
                self.perguntou(c, c.turno(frase), "tamanho")
                self.assertIn(T["inexistente"], c.texto)

    def test_o_que_o_cliente_recusou_nao_se_escolhe(self) -> None:
        for frase in (
            "quero comprar a camisa polo, preta não",
            "quero comprar camisa polo que não seja preta",
            "quero comprar a camisa polo mas não azul",
            "quero comprar camisa polo sem ser azul",
        ):
            with self.subTest(frase=frase):
                c = polo()
                self.perguntou(c, c.turno(frase), "cor")
        for frase in ("o preto não", "azul não", "não quero a preta", "não quero azul"):
            with self.subTest(frase=frase):
                c = polo()
                c.toca("art:comprar:polo")
                final = c.turno(frase)
                self.perguntou(c, final, "cor")
                self.assertNotIn(T["inexistente"], c.texto)
        c = polo()
        c.toca("art:comprar:polo")
        c.turno("não quero azul, quero preto")
        self.assertEqual(ids(c)[0], "qty:polo-preto-m:1")

    def test_recusar_um_valor_nao_esvazia_o_carrinho(self) -> None:
        c = polo(varias_linhas=True)
        c.turno("quero comprar cabo usb")
        c.toca("art:comprar:polo")
        self.assertEqual(itens(c.turno("não quero a preta")), (("cabo", 1),))

    def test_outro_assunto_com_a_pergunta_aberta_nao_ouve_que_nao_ha_essa_opcao(self) -> None:
        for frase in ("quero pagar", "qual o preço?", "tem foto?", "obrigado", "têm sapatos?", "outro produto", "quanto custa o 42?"):
            with self.subTest(frase=frase):
                c, simples = polo(classificador=lambda *_a: "outro"), Conversa(CABO, fichas=Fichas(), classificador=lambda *_a: "outro")
                c.toca("art:comprar:polo")
                simples.toca("art:comprar:cabo")
                c.turno(frase)
                simples.turno(frase)
                self.assertNotIn(T["inexistente"], c.texto)
                self.assertTrue(c.texto)

    def test_um_numero_a_frente_de_uma_cor_nao_e_a_posicao(self) -> None:
        for frase in ("2", "quero 2", "sim", "ok", "pode ser", "tanto faz", "qualquer uma"):
            with self.subTest(frase=frase):
                c = polo(classificador=lambda *_a: "outro")
                c.toca("art:comprar:polo")
                self.perguntou(c, c.turno(frase), "cor")

    def test_dois_tamanhos_pedem_um_de_cada_vez(self) -> None:
        c = polo()
        c.toca("art:comprar:polo")
        c.toca("var:polo:cor:azul")
        self.perguntou(c, c.turno("42 e M"), "tamanho")
        self.assertNotIn(T["inexistente"], c.texto)

    def test_tamanhos_pequenos_e_quantidades(self) -> None:
        numeros = [str(n) for n in range(2, 7)]
        stock = {f"tenis-{n}": 9 for n in numeros}
        for frase in ("tamanho 4, 3 unidades", "3 pares do 4", "3 do tamanho 4"):
            with self.subTest(frase=frase):
                c = conversa(Loja(produto("tenis", "Tenis", (eixo("Tamanho", *numeros),), {(n,): 9 for n in numeros})), stock)
                c.toca("art:comprar:tenis")
                self.assertEqual(itens(c.turno(frase)), (("tenis-4", 3),))

    def test_a_resposta_com_quantidade_deixa_a_escolha_guardada(self) -> None:
        c = polo()
        c.turno("quero comprar camisa polo azul")
        self.assertEqual(c.turno("quero 2 do tamanho 42")["variante"]["escolhido"], "polo-azul-42")

    def test_um_artigo_simples_nao_paga_duas_leituras(self) -> None:
        loja = Loja(POLO)
        c = conversa(loja, STOCK_DO_POLO, CABO)
        loja.falhas = 9
        c.turno("quero comprar cabo usb")
        self.assertEqual(len(loja.lidas), 1)
        c.toca("qty:cabo:2")
        self.assertEqual(len(loja.lidas), 1, "quem recusa um produto com variantes e o COM")


class TestALojaNaoResponde(unittest.TestCase):
    def test_uma_falha_repete_se_e_o_cliente_nao_da_por_isso(self) -> None:
        loja = Loja(POLO)
        c = conversa(loja, STOCK_DO_POLO)
        c.toca("art:comprar:polo")
        loja.lidas.clear()
        loja.falhas = 1
        c.toca("var:polo:cor:azul")
        self.assertIn("Que tamanho quer?", c.texto)
        self.assertEqual(loja.lidas, ["polo", "polo"])

    def test_duas_falhas_dizem_que_tente_outra_vez_e_nada_se_adiciona(self) -> None:
        loja = Loja(POLO)
        c = conversa(loja, STOCK_DO_POLO)
        c.toca("art:comprar:polo")
        for resposta in ("toque", "azul"):
            with self.subTest(resposta=resposta):
                loja.falhas = 2
                c.contadas.clear()
                final = c.toca("var:polo:cor:azul") if resposta == "toque" else c.turno(resposta)
                self.assertIn("não respondeu", c.texto)
                self.assertIsNone(final.get("cart"))
                self.assertIsNotNone(final["queda_do_carrinho"], "conta como `UPSTREAM`")
                self.assertIn("variante_prazo", c.contadas)
        c.turno("azul")
        self.assertIn("Que tamanho quer?", c.texto, "a pergunta continua de pe")

    def test_um_artigo_simples_vende_se_na_mesma(self) -> None:
        loja = Loja(POLO)
        c = conversa(loja, STOCK_DO_POLO, CABO)
        loja.falhas = 2
        self.assertEqual(itens(c.turno("quero comprar cabo usb")), (("cabo", 1),))

    def test_o_comprar_com_a_leitura_em_baixo_nao_vende_o_produto(self) -> None:
        loja = Loja(POLO)
        c = conversa(loja, STOCK_DO_POLO)
        loja.falhas = 2
        c.toca("art:comprar:polo")
        self.assertEqual(ids(c)[0], "qty:polo:1")
        c.backend.avarias["propose_cart"] = [VALIDATION_ERROR]  # o que o COM diz do produto
        final = c.toca("qty:polo:1")
        self.assertIn("Que cor quer?", c.texto)
        self.assertIsNone(final.get("cart"))


class TestMudarDeIdeias(unittest.TestCase):
    def test_vale_a_ultima_escolha_e_a_versao_sobe(self) -> None:
        c = polo()
        c.toca("art:comprar:polo")
        c.toca("var:polo:cor:azul")
        final = c.toca("var:polo:cor:preto")
        self.assertEqual(final["variante"]["escolhas"], {"cor": "preto", "tamanho": "m"})
        self.assertEqual(ids(c)[0], "qty:polo-preto-m:1")
        antes = final["variante"]["versao"]
        self.assertEqual(c.toca("var:polo:cor:preto")["variante"]["versao"], antes, "um duplo toque nao conta")

    def test_trocar_larga_o_que_deixa_de_ter_combinacao(self) -> None:
        c = polo()
        c.toca("art:comprar:polo")
        c.toca("var:polo:cor:azul")
        c.toca("var:polo:tamanho:42")
        final = c.toca("var:polo:cor:preto")
        self.assertEqual(final["variante"]["escolhas"], {"cor": "preto"})
        self.assertIn("Cor: Preto\nQue tamanho quer?", c.texto)
        self.assertNotIn(T["esgotado"], c.texto)
        self.assertEqual(ids(c), ["var:polo:tamanho:m"])

    def test_outro_produto_larga_a_escolha(self) -> None:
        for frase in ("quanto custa o cabo usb?", "quero comprar cabo usb"):
            with self.subTest(frase=frase):
                c = polo()
                c.toca("art:comprar:polo")
                c.toca("var:polo:cor:azul")
                self.assertIsNone(c.turno(frase)["variante"])

    def test_um_toque_de_outro_produto_nao_se_aplica_ao_actual(self) -> None:
        saia = produto("saia", "Saia", (eixo("Cor", "Azul", "Verde"), eixo("Tamanho", "S", "M")), {("Azul", "S"): 1, ("Azul", "M"): 1, ("Verde", "S"): 1})
        c = conversa(Loja(POLO, saia), {**STOCK_DO_POLO, "saia-azul-s": 1, "saia-azul-m": 1, "saia-verde-s": 1})
        c.toca("art:comprar:saia")
        c.toca("art:comprar:polo")
        c.toca("var:polo:cor:azul")
        final = c.toca("var:saia:cor:azul")
        self.assertEqual((final["variante"]["sku"], final["variante"]["escolhas"]), ("saia", {"cor": "azul"}))
        self.assertEqual(ids(c), ["var:saia:tamanho:s", "var:saia:tamanho:m"])

    def test_cancelar_larga_a_escolha(self) -> None:
        c = polo()
        c.toca("art:comprar:polo")
        self.assertIsNone(c.turno("cancelar")["variante"])
        self.assertNotIn("Que cor", c.texto)

    def test_uma_pergunta_pelo_meio_nao_perde_a_escolha(self) -> None:
        c = polo()
        c.toca("art:comprar:polo")
        c.toca("var:polo:cor:azul")
        c.turno("a que horas abrem?")
        c.toca("var:polo:tamanho:42")
        self.assertEqual(ids(c)[0], "qty:polo-azul-42:1")

    def test_o_dono_mudou_os_eixos_a_meio(self) -> None:
        loja = Loja(POLO)
        c = conversa(loja, STOCK_DO_POLO)
        c.toca("art:comprar:polo")
        c.toca("var:polo:cor:azul")
        loja.produtos["polo"] = produto("polo", "Camisa Polo", (eixo("Tamanho", "M", "L"),), {("M",): 1, ("L",): 1})
        c.toca("var:polo:cor:preto")
        self.assertEqual(ids(c), ["var:polo:tamanho:m", "var:polo:tamanho:l"])
        loja.produtos["polo"] = Variantes("polo", "Camisa Polo")
        final = c.toca("var:polo:tamanho:m")
        self.assertIsNone(final["variante"])
        self.assertIn("Camisa Polo", c.texto)


class TestProdutoSimplesEFlag(unittest.TestCase):
    def test_sem_variantes_segue_o_caminho_de_hoje(self) -> None:
        ditas = []
        for variantes in (Loja(POLO), None):
            c = Conversa(CABO, fichas=Fichas(), variantes=variantes)
            c.turno("quanto custa o cabo usb?")
            c.toca("art:comprar:cabo")
            final = c.toca("qty:cabo:2")
            self.assertEqual(itens(final), (("cabo", 2),))
            c.turno("quero comprar 3 cabo usb")
            ditas.append((c.saida.textos, c.saida.listas))
        self.assertEqual(*ditas)

    def test_a_combinacao_achada_pela_referencia_compra_se_sem_perguntas(self) -> None:
        c = polo()
        c.toca("art:comprar:polo-azul-42")
        self.assertEqual(ids(c), ["qty:polo-azul-42:1", "qty:polo-azul-42:2"])
        self.assertNotIn("Que cor", c.texto)

    def test_sem_a_flag_ou_sem_a_ficha_nada_se_le(self) -> None:
        for extra in ({"variantes": None}, {"fichas": None}):
            with self.subTest(extra=extra):
                loja = Loja(POLO)
                c = Conversa(CABO, **{"fichas": Fichas(), "variantes": loja, **extra})
                c.turno("quero comprar cabo usb")
                self.assertEqual(loja.lidas, [])
                c.toca("var:cabo:cor:azul")
                self.assertTrue(c.texto)

    def test_com_o_modelo_em_baixo_os_toques_e_a_resposta_servem(self) -> None:
        c = polo(degradacao=DetectorDeDegradacao(relogio=lambda: 0.0))
        c.toca("art:comprar:polo")
        for _ in range(10):
            c.deps.degradacao.registar_falha(c.tenant, TempoEsgotado("x", "router", 504))
        c.turno("azul")
        self.assertIn("Que tamanho quer?", c.texto)
        c.toca("var:polo:tamanho:m")
        self.assertEqual(ids(c)[0], "qty:polo-azul-m:1")

    def test_o_var_antigo_continua_a_mostrar_o_artigo(self) -> None:
        c = polo()
        c.toca("var:cabo")
        self.assertIn("Cabo USB", c.texto)

    def test_o_que_o_dono_pode_escrever_passa_na_resposta(self) -> None:
        for nome, valores in (
            ("Capacidade", ("500 ml", "1 L", "1.5 L")),
            ("Medida", ('32"', "8x8", "50%")),
            ("Tamanho", ("P+", "42.5", "42 1/2")),
            ("Potência", ("220 V", "100 W")),
        ):
            with self.subTest(nome=nome):
                p = produto("art", "Artigo", (eixo(nome, *valores), eixo("Cor", "Azul", "Preto")), {(v, x): 1 for v in valores for x in ("Azul", "Preto")})
                c = conversa(Loja(p), {x.sku: 1 for x in p.combinacoes})
                c.toca("art:comprar:art")
                self.assertIn(f"Que {nome[0].lower()}{nome[1:]} quer?", c.texto)
                for valor in valores:
                    c.toca(f"var:art:{chave_simples(nome)}:{chave_simples(valor)}")
                    self.assertIn(f"{nome}: {valor}\nQue cor quer?", c.texto)


class TestRegras(unittest.TestCase):
    def test_ler_valores(self) -> None:
        cores = (eixo("Cor", "Azul", "Azul marinho", "Preto"), eixo("Tamanho", "M", "42", "2"))
        for texto, perguntado, esperado in (
            ("quero a azul marinho", None, {"cor": "azul-marinho"}),
            ("azul ou preto", None, {}),
            ("m", None, {}),
            ("2", None, {}),
            ("tam 42", None, {"tamanho": "42"}),
            ("quero 2 do tamanho 42", "tamanho", {"tamanho": "42"}),
            ("preta m", "cor", {"cor": "preto", "tamanho": "m"}),
            ("preta m", "tamanho", {"cor": "preto", "tamanho": "m"}),
            ("2 azuis 42", None, {"cor": "azul", "tamanho": "42"}),
            ("2 azuis", None, {"cor": "azul"}),
            ("azul 42 unidades", None, {"cor": "azul"}),
            ("42 azul", None, {"cor": "azul", "tamanho": "42"}),
            ("preto, numero 38", None, {"cor": "preto", "tamanho": "38"}),
            ("verde", "cor", {"cor": "verde"}),
            ("quero 12", "tamanho", {}),
            ("tamanho 42, 2 unidades", "tamanho", {"tamanho": "42"}),
            ("2 pares do 42", "tamanho", {"tamanho": "42"}),
            ("azul não, preto", "cor", {"cor": "preto"}),
            ("não tem em azul?", "cor", {"cor": "azul"}),
            ("não, o preto", "cor", {"cor": "preto"}),
            ("sem ser azul", "cor", {}),
        ):
            with self.subTest(texto=texto, perguntado=perguntado):
                self.assertEqual(ler_valores(texto, cores, perguntado=perguntado).escolhas, esperado)

    def test_o_que_se_recusa_ou_se_diz_em_dobro_pergunta_se(self) -> None:
        cores = (eixo("Cor", "Azul", "Preto"), eixo("Tamanho", "M", "42"))
        for texto, eixos in (("o preto não", {"cor"}), ("menos o preto", {"cor"}), ("42 e M", {"tamanho"}), ("azul", set())):
            with self.subTest(texto=texto):
                self.assertEqual(ler_valores(texto, cores, perguntado="tamanho").por_dizer, eixos)

    def test_uma_palavra_do_nome_nao_escolhe(self) -> None:
        cor = (eixo("Cor", "Preto", "Branco"),)
        self.assertEqual(ler_valores("quero o perfume preto", cor, nome="Perfume Preto").escolhas, {})
        self.assertEqual(ler_valores("quero o perfume preto cor preto", cor, nome="Perfume Preto").escolhas, {"cor": "preto"})

    def test_a_forma_simples_e_a_do_com(self) -> None:
        """Os mesmos casos de `chaveSimples` (`services/com/src/produtos/variantes.ts`)."""
        for texto, chave in (("Azul-Céu", "azul-ceu"), ("azul céu", "azul-ceu"), ("P+", "p-mais"), ("42½", "42-1-2"), ("42.5", "42-5")):
            self.assertEqual(chave_simples(texto), chave)

    def test_decidir_sem_stock_nenhum(self) -> None:
        passo = decidir(produto("p", "P", (eixo("Cor", "Azul"),), {("Azul",): 0}), {}, {})
        self.assertEqual((passo.eixo, passo.combinacao), (None, None))


class TestALeituraNoCom(unittest.TestCase):
    CORPO = {
        "sku": "polo",
        "nome": "Polo",
        "eixos": [{"nome": "Cor", "chave": "cor", "valores": [{"nome": "Azul", "chave": "azul"}]}],
        "combinacoes": [
            {"sku": "polo-azul", "nome": "Polo (Azul)", "valores": ["azul"], "comStock": True, "publicada": True},
            {"sku": "polo-verde", "nome": "Polo (Verde)", "valores": ["verde"], "comStock": True, "publicada": False},
        ],
    }

    def ler(self, resposta: Any) -> Variantes | None:
        class Cliente:
            def chamar(self, rota: str, ctx: Any, corpo: Any, tecto_ms: int) -> Any:
                assert (rota, ctx.tenant_id, corpo) == ("/internal/product-variants", "t", {"sku": "s"})
                if isinstance(resposta, Exception):
                    raise resposta
                return resposta

        return VariantesDoProduto(Cliente()).ler(tenant_id="t", sku="s", turn_id="w")

    def test_so_as_publicadas(self) -> None:
        lido = self.ler(self.CORPO)
        self.assertEqual([c.sku for c in lido.combinacoes], ["polo-azul"])
        self.assertEqual(lido.eixos[0].valores, (Nomeado("azul", "Azul"),))

    def test_nao_existe_e_diferente_de_nao_respondeu(self) -> None:
        self.assertIsNone(self.ler(ErroDeBackend(NOT_FOUND)))
        torta = {**self.CORPO, "combinacoes": [{**self.CORPO["combinacoes"][0], "valores": []}]}
        for resposta in (ErroDeBackend(UPSTREAM_DOWN), TimeoutError(), {}, {"sku": "s"}, torta):
            with self.subTest(resposta=resposta), self.assertRaises(VariantesPorLer):
                self.ler(resposta)


if __name__ == "__main__":
    unittest.main()
