"""KAM-387: o que o cliente recebe quando a pesquisa nao da nada, ou so da artigos esgotados.

Pelo grafo inteiro. O que a loja tem em vez disso, contra a base, esta em
`db/tests_produtos/test_ajuda.py`.
"""

from __future__ import annotations

import dataclasses
import unittest
from typing import Any
from unittest import mock

from kamba_agr import escolhas
from kamba_agr.contexto import _BOTAO
from kamba_agr.saida import PREFIXO_DA_CATEGORIA, TITULO_DA_CATEGORIA, id_da_categoria, titulo_do_botao
from kamba_agr.tls.erros import VALIDATION_ERROR
from kamba_agr.tls.especificacoes import ErroDeBackend, Pedido, Resposta
from kamba_agr.validador.render import MAXIMO_DO_TITULO_DE_LINHA
from kamba_agr.verticais.vendedor import ajuda, textos
from kamba_agr.verticais.vendedor import leitura as leitura_do_texto
from kamba_agr.verticais.vendedor.fakes import BackendDeEnsaio, Produto
from kamba_agr.degradacao import DetectorDeDegradacao
from kamba_agr.llm.erros import TempoEsgotado
from kamba_agr.verticais.vendedor.degradado.textos import MSG_SEM_CATALOGO
from kamba_core.catalogo.categorias import CATEGORIAS, NOMES, OUTRA
from kamba_core.idx.ajuda import codigos_de_barras, referencias
from test_vendedor import _Conversa

T = textos.TEXTOS_DA_AJUDA
COLEGA = "falar_com_humano"
AZUL = Produto("cam-azul", "Camisa Azul", "fixo", 1_250_000, 0)
BRANCA = Produto("cam-branca", "Blusa Branca", "fixo", 1_300_000, 7)
SAIA = Produto("saia", "Saia Comprida", "a_partir_de", 900_000, 4)
FATO = Produto("fato", "Fato Medida", "sob_consulta", None, None, "confirmar_dono")
MODA = (AZUL, BRANCA, SAIA, FATO)


class Loja(BackendDeEnsaio):
    """O duplo com a ajuda do executor real: `categorias` e `alternativas_a`."""

    categorias: tuple[str, ...] = ("moda", "mercearia", "beleza")
    alternativas: tuple[str, ...] = ()
    extra: dict[str, Any] | None = None
    #: O codigo de barras de cada artigo, em catorze algarismos (KAM-385).
    codigos: dict[str, str] = {}  # noqa: RUF012 — so se troca inteiro

    def __init__(self, **campos: Any) -> None:
        super().__init__(**campos)
        self.perguntas: list[tuple[str, dict[str, str]]] = []

    def search_catalog(self, pedido: Pedido) -> Resposta:
        filtros = dict(pedido.args.filtros)
        self.perguntas.append((pedido.args.query, filtros))
        pelo_codigo = [p for p in self.catalogo if self.codigos.get(p.sku) in codigos_de_barras(pedido.args.query)]
        if pelo_codigo and set(filtros) <= {"referencia"}:
            achados = [{"sku": p.sku, "nome": p.designacao, "preco_tipo": p.preco_tipo, "score": 1.0} for p in pelo_codigo]
            return Resposta(data={"candidatos": tuple(achados)})
        if not filtros:
            da_categoria = pedido.args.query in (*NOMES["moda"], "Camisas", "Camisas de homem")
            if da_categoria:
                achados = [{"sku": p.sku, "nome": p.designacao, "preco_tipo": p.preco_tipo, "score": 1.0} for p in self.catalogo]
                return Resposta(data={"candidatos": tuple(achados)})
            return Resposta(data={**super().search_catalog(pedido).data, **(self.extra or {})})
        self._avaria("ajuda")
        nomes = {p.sku: p for p in self.catalogo}
        if "pelo_preco" in filtros:
            tecto = int(filtros["pelo_preco"] or 10**12)
            vendem = sorted((p for p in self.catalogo if p.preco_minor and p.stock), key=lambda p: p.preco_minor)
            cabem = [p for p in vendem if p.preco_minor <= tecto]
            achados = tuple({"sku": p.sku, "nome": p.designacao, "preco_tipo": p.preco_tipo, "score": 1.0} for p in (cabem or vendem)[:3])
            return Resposta(data={"candidatos": achados, **({} if cabem or not vendem else {"filtros_largados": ("preco",)})})
        if "referencia" in filtros:
            tem = [s for s in referencias(pedido.args.query) if s in nomes]
            return Resposta(data={"candidatos": tuple({"sku": s} for s in tem)})
        candidatos = tuple(
            {"sku": s, "nome": nomes[s].designacao, "preco_tipo": nomes[s].preco_tipo, "score": 1.0}
            for s in (self.alternativas if "alternativas_a" in filtros else ())
        )
        return Resposta(data={"candidatos": candidatos, "categorias": () if candidatos else self.categorias})


class ComAjuda(unittest.TestCase):
    def conversa(self, catalogo: Any = MODA, *, categorias: Any = None, alternativas: Any = (), **portas: Any) -> _Conversa:
        loja = Loja(catalogo=tuple(catalogo))
        loja.alternativas = tuple(alternativas)
        if categorias is not None:
            loja.categorias = categorias
        portas = {"jornada": True, "tradutor": True, "ajuda_na_pesquisa": True, "opcoes_abertas": self._no_ecra, **portas}
        self.c = _Conversa(backend=loja, **portas)
        return self.c

    def _no_ecra(self, _estado: Any) -> Any:
        saida = self.c.saida
        if not saida.enviadas:
            return None
        botoes = [{"id": i, "titulo": titulo_do_botao(i)} for i in saida.enviadas[-1][2] if isinstance(i, str)]
        return escolhas.aberta_de(botoes, saida.listas[-1])

    @property
    def texto(self) -> str:
        return self.c.saida.textos[-1]

    @property
    def lista(self) -> list[str]:
        return [linha["id"] for linha in self.c.saida.listas[-1] or ()]

    def o_mesmo_de_sempre(self, frase: str, **portas: Any) -> None:
        """A resposta com a ajuda ligada e igual a de com ela desligada."""
        ditas = []
        for ligada in (True, False):
            avarias, extra = portas.pop("avarias", {}), portas.pop("extra", None)
            conversa = self.conversa(**{"ajuda_na_pesquisa": ligada, **portas})
            conversa.backend.avarias, conversa.backend.extra = {k: list(v) for k, v in avarias.items()}, extra
            conversa.turno(frase)
            ditas.append((conversa.saida.enviadas[-1][0], conversa.saida.enviadas[-1][2], conversa.saida.listas[-1]))
            portas = {**portas, "avarias": avarias, "extra": extra}
        self.assertEqual(*ditas)


class TestPeloPreco(ComAjuda):
    """KAM-641, staging, 2027-01-01: as tres frases recebiam «Não encontrei esse artigo no catálogo»."""

    LUVAS = Produto("luvas", "Luvas Cinza", "fixo", 150_000, 9)

    def setUp(self) -> None:
        self.catalogo = (*MODA, self.LUVAS)

    def ditas(self) -> str:
        return self.texto + str(self.c.saida.listas[-1])

    def test_o_mais_barato_mostra_os_precos_mais_baixos(self) -> None:
        for frase in ("o mais barato", "qual é o mais barato que têm?", "quanto custa o mais em conta?", "qual o preço mais baixo?"):
            with self.subTest(frase):
                self.conversa(self.catalogo).turno(frase)
                self.assertEqual(self.c.backend.perguntas[-1][1], {"pelo_preco": ""})
                self.assertIn("Luvas Cinza", self.ditas())
                self.assertNotIn("Camisa Azul", self.ditas(), "esta esgotada")
                self.assertNotIn("Não encontrei", self.texto)

    def test_ate_um_valor_mostra_os_que_cabem(self) -> None:
        for frase in ("alguma coisa até 2000", "o que têm até 2 mil kz?", "algo por menos de dois mil kwanzas"):
            with self.subTest(frase):
                self.conversa(self.catalogo).turno(frase)
                self.assertEqual(self.c.backend.perguntas[-1][1], {"pelo_preco": "200000"})
                self.assertIn("Luvas Cinza", self.ditas())
                self.assertNotIn("Saia Comprida", self.ditas())

    def test_sem_nada_nesse_preco_diz_se_e_mostram_se_os_mais_baratos(self) -> None:
        final = self.conversa(self.catalogo).turno("alguma coisa até 500 kz")
        self.assertIn("NADA_NESSE_PRECO", final["avisos"])
        self.assertIn("Luvas Cinza", self.ditas())

    def test_a_frente_de_uma_lista_e_o_mais_barato_dela(self) -> None:
        c = self.conversa(self.catalogo)
        c.backend.categorias = ("moda",)
        c.turno("quanto custa uma bicicleta?")
        c.turno("cat:moda", tipo="interactive")
        pedidas = len(c.backend.perguntas)
        final = c.turno("o mais barato")
        self.assertEqual([o["sku"] for o in final["ofertas"]], ["luvas"])
        self.assertEqual(len(c.backend.perguntas), pedidas, "nao se pesquisa a loja inteira")

    def test_o_mais_barato_da_lista_salta_o_esgotado(self) -> None:
        c = self.conversa((*self.catalogo, Produto("cinto", "Cinto Preto", "fixo", 100_000, 0)))
        c.backend.categorias = ("moda",)
        c.turno("quanto custa uma bicicleta?")
        c.turno("cat:moda", tipo="interactive")
        self.assertIn("opt:cinto", self.lista)
        self.assertEqual([o["sku"] for o in c.turno("o mais barato")["ofertas"]], ["luvas"])

    def test_quem_nomeia_um_artigo_pesquisa_como_sempre(self) -> None:
        for frase in ("a camisa mais barata", "camisa até 2000", "até 20 dólares", "até amanhã", "até logo", "tem até 128?"):
            self.assertIsNone(leitura_do_texto.so_pelo_preco(frase), frase)

    def test_o_desconto_e_da_loja_e_nunca_do_assistente(self) -> None:
        for frase in ("faz desconto?", "têm desconto nesta camisa?", "dá para baixar o preço?"):
            with self.subTest(frase):
                self.conversa(self.catalogo).turno(frase)
                self.assertTrue(self.texto.endswith(textos.TEXTOS_DOS_ASSUNTOS["desconto"]), self.texto)
                self.assertEqual(self.c.saida.enviadas[-1][2], (COLEGA,))
        for frase in ("quanto custa a saia com desconto?", "quero a saia comprida com desconto", "têm saia comprida com desconto?", "qual o melhor preço da saia comprida?"):
            with self.subTest(frase):
                self.conversa(self.catalogo).turno(frase)
                self.assertIn("Saia Comprida", self.ditas())
                self.assertNotIn(textos.TEXTOS_DOS_ASSUNTOS["desconto"], self.texto)


class TestSemResultados(ComAjuda):
    def test_as_categorias_da_loja_e_o_colega_no_fim(self) -> None:
        for desconhecida in (False, True):
            with self.subTest(palavra_desconhecida=desconhecida):
                conversa = self.conversa()
                conversa.backend.extra = {"pergunta": "TERMO_DESCONHECIDO"} if desconhecida else None
                conversa.turno("quanto custa uma bicicleta?")
                self.assertEqual(self.lista, ["cat:moda", "cat:mercearia", "cat:beleza", COLEGA])
                self.assertEqual(conversa.saida.enviadas[-1][2], (), "uma mensagem nao leva lista e botoes")
                self.assertTrue(self.texto.endswith(f"Não encontrei esse artigo no catálogo da loja. {T['categorias']}"))
                # A frase do cliente vai com o pedido: e dela que sai a categoria mais proxima.
                self.assertEqual(conversa.backend.perguntas[-1], ("quanto custa uma bicicleta?", {"categorias": "loja"}))

    def test_tocar_ou_escrever_uma_categoria_mostra_os_artigos_dela(self) -> None:
        for resposta, tipo in (("cat:moda", "interactive"), ("Moda", "text"), ("a primeira", "text")):
            with self.subTest(resposta=resposta):
                conversa = self.conversa()
                conversa.turno("quanto custa uma bicicleta?")
                conversa.turno(resposta, tipo=tipo)
                self.assertEqual(conversa.backend.perguntas[-1], ("moda", {}))
                self.assertIn(T["resultados"], self.texto)
                self.assertEqual(self.lista, ["opt:cam-azul", "opt:cam-branca", "opt:saia", "opt:fato"])

    def test_o_colega_da_lista_abre_a_passagem(self) -> None:
        conversa = self.conversa()
        conversa.turno("quanto custa uma bicicleta?")
        final = conversa.turno(self.lista[-1], tipo="interactive")
        self.assertEqual(final["intent"], "humano")

    def test_uma_compra_do_que_a_loja_nao_tem(self) -> None:
        for varias in (False, True):
            with self.subTest(varias_linhas=varias):
                final = self.conversa(varias_linhas=varias).turno("quero comprar uma bicicleta")
                self.assertIsNone(final.get("cart"))
                self.assertEqual(self.lista, ["cat:moda", "cat:mercearia", "cat:beleza", COLEGA])
                self.assertIn(T["categorias"], self.texto)

    def test_sem_categorias_ou_sem_as_ler_fica_como_era(self) -> None:
        for frase in ("quanto custa uma bicicleta?", "quero comprar uma bicicleta"):
            for caso in ({"categorias": ()}, {"categorias": ("outra", "inventada")}, {"avarias": {"ajuda": ["UPSTREAM_DOWN"] * 3}}):
                with self.subTest(frase=frase, **caso):
                    self.o_mesmo_de_sempre(frase, **caso)

    def test_uma_pergunta_por_fazer_ou_uma_falha_nossa_nao_e_um_nao_ha(self) -> None:
        for caso in (
            {"extra": {"pergunta": "TERMO_AMBIGUO"}},
            {"extra": {"pergunta": "MOEDA_ESTRANGEIRA"}},
            {"avarias": {"search_catalog": ["UPSTREAM_DOWN"] * 5}},
            {"avarias": {"search_catalog": ["VALIDATION_ERROR"] * 5}},
        ):
            with self.subTest(**caso):
                self.o_mesmo_de_sempre("quanto custa uma bicicleta?", **caso)

    def test_as_categorias_sao_as_da_politica_e_cabem_na_linha(self) -> None:
        self.assertEqual(set(TITULO_DA_CATEGORIA), set(CATEGORIAS) - {OUTRA})
        for ident, titulo in TITULO_DA_CATEGORIA.items():
            self.assertLessEqual(len(titulo), MAXIMO_DO_TITULO_DE_LINHA)
            self.assertEqual(titulo_do_botao(f"{PREFIXO_DA_CATEGORIA}{ident}"), titulo)
            self.assertTrue(NOMES[ident])

    def test_um_tipo_cabe_na_linha_e_diz_se_como_a_loja_o_escreveu(self) -> None:
        """KAM-668. Um com algarismos nao chega a lista."""
        for tipo, titulo in (
            ("Portáteis", "Portáteis"),
            ("Impressoras e scanners", "Impressoras e scanners"),
            ("Componentes de informática", "Componentes de informát…"),
            ("Cabos, fichas e extensões, e mais", "Cabos, fichas e extensõ…"),
        ):
            with self.subTest(tipo):
                self.assertEqual(titulo_do_botao(id_da_categoria(f"tipo:{tipo}")), titulo)
                self.assertLessEqual(len(titulo), MAXIMO_DO_TITULO_DE_LINHA)

    def test_um_id_que_nao_e_nosso_nao_pesquisa(self) -> None:
        for ident in ("cat:outra", "cat:", "cat:moda;x", "cat:tipo:", "cat:tipo:x", "cat:tipo:NTAwMCBLeg", "cat:tipo:_____w", "cat:portateis"):
            with self.subTest(ident=ident):
                conversa = self.conversa()
                conversa.turno(ident, tipo="interactive")
                self.assertEqual(conversa.backend.perguntas, [])


class TestOQueVende(ComAjuda):
    """KAM-670, staging, 2027-01-02: «o que vendem?» recebia «Não encontrei esse artigo no catálogo»."""

    TODAS = ("moda", "mercearia", "beleza", "electronica")

    def conversa(self, *partes: Any, **portas: Any) -> _Conversa:
        self.modelo: list[str] = []
        portas = {"categorias": self.TODAS, "classificador": lambda texto: self.modelo.append(texto) or "outro", **portas}
        return super().conversa(*partes, **portas)

    def test_a_pergunta_abre_todas_as_categorias_sem_modelo(self) -> None:
        for frase in (
            "o que vendem?", "O que é que vocês vendem?", "olá, o que vendem?", "que produtos têm?", "quais são os vossos produtos?",
            "mostra o catálogo", "quero ver os produtos", "manda-me o catálogo por favor", "catálogo", "o que têm?",
            "o que têm à venda?", "vendem o quê?", "queria saber o que vendem", "que tipo de produtos têm?", "o que é que têm?",
            "mostra o que têm", "vocês têm catálogo?", "olá, tudo bem? o que vendem?", "oque vendem?", "que produtos tens?",
            "podem mostrar o catálogo?", "o que vende a loja?", "estão a vender o quê?", "boa tarde\ntudo bem?\no que vendem?",
            "que produtos têm?\nmostra o catálogo", "o que vendem? que produtos têm?", "o que vendem? 😊", "que produtos têm?? bom dia", "que cenas têm aí?", "têm catálogo?", "podes mostrar o que vendem?",
        ):
            with self.subTest(frase):
                conversa = self.conversa()
                conversa.turno(frase)
                self.assertEqual(conversa.backend.perguntas, [("produtos", {"categorias": "todas"})])
                self.assertEqual(self.lista, [*(f"cat:{c}" for c in self.TODAS), COLEGA])
                self.assertTrue(self.texto.endswith(T["o_que_vende"]), self.texto)
                self.assertNotIn("Não encontrei", self.texto)
                self.assertEqual(self.modelo, [])

    def test_quem_diz_o_que_quer_pesquisa_como_sempre(self) -> None:
        for frase in (
            "que produtos têm para bebé?", "o que têm até 2000?", "mostra a camisa azul", "têm camisas?", "o que tem?", "produto",
            "o que é que a camisa tem?", "vendem arroz?", "quero 2 produtos", "qual é o produto mais barato?", "o que vendem de moda?",
            "o que vendem na outra loja?", "já vi os produtos", "pode enviar os produtos?", "mandem os produtos", "manda as coisas por favor", "olá\nobrigado",
            "o que vendem?\ntêm camisas?", "o que vendem? têm camisas?", "não quero ver os produtos", "ver o menu", "o meu pedido",
        ):
            self.assertFalse(leitura_do_texto.pergunta_o_que_vende(frase), frase)
        self.conversa().turno("têm blusa branca?")
        self.assertIn("Blusa Branca", self.texto)

    def test_com_um_carrinho_ver_os_artigos_pode_ser_os_dele(self) -> None:
        for frase in ("ver os artigos", "os artigos todos", "quero os produtos"):
            with self.subTest(frase):
                self.assertTrue(leitura_do_texto.pergunta_o_que_vende(frase))
                self.assertFalse(leitura_do_texto.pergunta_o_que_vende(frase, ja_escolheu=True))
                conversa = self.conversa()
                self.assertIsNotNone(conversa.turno("quero 1 blusa branca").get("cart"))
                conversa.turno(frase)
                self.assertNotIn(T["o_que_vende"], self.texto)
        self.conversa().turno("quero 1 blusa branca")
        self.c.turno("o que vendem?")
        self.assertIn(T["o_que_vende"], self.texto)

    def test_com_uma_so_uma_avaria_nao_e_um_nao_ha(self) -> None:
        for avarias, vazia, espera in ((["UPSTREAM_DOWN"] * 5, False, textos.FRASE_DO_AVISO["FALHA_DE_MOMENTO"]), ([], True, T["sem_categorias"])):
            with self.subTest(vazia=vazia):
                conversa = self.conversa(() if vazia else MODA, categorias=("moda",))
                if avarias:
                    original = Loja.search_catalog

                    def procura(loja: Any, pedido: Pedido) -> Resposta:
                        if not dict(pedido.args.filtros):
                            raise ErroDeBackend("UPSTREAM_DOWN", "em baixo")
                        return original(loja, pedido)

                    with mock.patch.object(Loja, "search_catalog", procura):
                        conversa = self.conversa(categorias=("moda",))
                        conversa.turno("o que vendem?")
                else:
                    conversa.turno("o que vendem?")
                self.assertIn(espera, self.texto)
                self.assertNotIn("Não encontrei", self.texto)

    def test_os_tipos_da_loja_saem_com_o_texto_dela_e_abrem_os_seus_artigos(self) -> None:
        """KAM-668. Toque, nome escrito ou posicao: pesquisa-se o texto do tipo."""
        CAMISAS = id_da_categoria("tipo:Camisas de homem")  # noqa: N806
        self.assertRegex(CAMISAS, _BOTAO)  # com um espaco ou um acento, o canal largava o toque
        tipos = ("tipo:Camisas de homem", "moda", "tipo:5000 Kz")
        for resposta, modo in ((CAMISAS, "interactive"), ("camisas de homem", "text"), ("a primeira", "text")):
            with self.subTest(resposta):
                conversa = self.conversa(categorias=tipos)
                conversa.turno("o que vendem?")
                self.assertEqual(self.lista, [CAMISAS, "cat:moda", COLEGA])
                self.assertEqual(conversa.saida.listas[-1][0]["titulo"], "Camisas de homem")
                if modo == "interactive":
                    # No duplo, o toque a seguir ao «o que vendem?» lia o `botao` desse turno.
                    conversa = self.conversa(categorias=tipos)
                conversa.turno(resposta, tipo=modo)
                self.assertEqual(conversa.backend.perguntas[-1], ("Camisas de homem", {}))

    def test_um_texto_que_nao_e_um_tipo_nao_chega_a_lista(self) -> None:
        """KAM-668. Uma loja pode escrever ali uma promessa, ou o nome de um botao nosso."""
        conversa = self.conversa(
            categorias=("tipo:Pagamento confirmado", "tipo:Falar com um colega", "tipo:Ver o menu", "tipo:Camisas", "moda"))
        conversa.turno("o que vendem?")
        self.assertEqual(self.lista, [id_da_categoria("tipo:Camisas"), "cat:moda", COLEGA])

    def test_dois_tipos_com_o_mesmo_titulo_cortado_distinguem_se(self) -> None:
        tipos = ("Componentes de informática usados", "Componentes de informática novos")
        conversa = self.conversa(categorias=(*(f"tipo:{t}" for t in tipos), "moda"))
        conversa.turno("o que vendem?")
        linhas = conversa.saida.listas[-1]
        self.assertEqual(linhas[0]["titulo"], linhas[1]["titulo"])
        self.assertEqual([l.get("descricao") for l in linhas], [*tipos, None, None])

    def test_com_um_so_tipo_abrem_se_os_artigos_dele(self) -> None:
        conversa = self.conversa(categorias=("tipo:Camisas",))
        conversa.turno("o que vendem?")
        self.assertEqual([q for q, _ in conversa.backend.perguntas], ["produtos", "Camisas"])
        self.assertIn("Camisa Azul", self.texto + str(conversa.saida.listas[-1]))

    def test_tocar_numa_mostra_os_artigos_dela(self) -> None:
        conversa = self.conversa()
        conversa.turno("o que vendem?")
        conversa.turno("moda")
        self.assertEqual(self.lista, ["opt:cam-azul", "opt:cam-branca", "opt:saia", "opt:fato"])

    def test_com_uma_so_abrem_se_logo_os_artigos_dela(self) -> None:
        for frase, tipo in (("o que vendem?", "text"), ("menu:vende", "interactive")):
            with self.subTest(frase):
                conversa = self.conversa(categorias=("moda",))
                conversa.turno(frase, tipo=tipo)
                self.assertEqual(conversa.backend.perguntas[-1], ("moda", {}))
                self.assertEqual(self.lista, ["opt:cam-azul", "opt:cam-branca", "opt:saia", "opt:fato"])
                self.assertIn(T["resultados"], self.texto)

    def test_com_uma_so_e_muitos_artigos_ha_ver_mais(self) -> None:
        muitos = tuple(Produto(f"p-{n}", f"Blusa {'abcdefg'[n]}", "fixo", 100_000, 3) for n in range(7))
        with mock.patch.object(Loja, "search_catalog", autospec=True) as procura:
            achados = tuple({"sku": p.sku, "nome": p.designacao, "preco_tipo": p.preco_tipo, "score": 1.0} for p in muitos)

            def pagina(_loja: Any, pedido: Pedido) -> Resposta:
                if dict(pedido.args.filtros):
                    return Resposta(data={"candidatos": (), "categorias": ("moda",)})
                self.assertEqual(pedido.args.query, "moda")
                if (pedido.paginacao or {}).get("cursor"):
                    return Resposta(data={"candidatos": achados[5:], "ha_mais": False, "proximo_cursor": None})
                return Resposta(data={"candidatos": achados[:5], "ha_mais": True, "proximo_cursor": "c-seguinte"})

            procura.side_effect = pagina
            conversa = self.conversa(muitos, categorias=("moda",), paginacao=True)
            conversa.turno("o que vendem?")
            mais = [i for i in (*self.lista, *conversa.saida.enviadas[-1][2]) if str(i).startswith("mais:")]
            self.assertEqual(len(mais), 1, self.lista)
            conversa.turno("ver mais")
            self.assertEqual([i for i in self.lista if i.startswith("opt:")], ["opt:p-5", "opt:p-6"])

    def test_sem_categorias_ou_sem_as_ler_pede_se_o_que_procura(self) -> None:
        for caso in ({"categorias": ()}, {"categorias": ("outra",)}, {"avarias": ["UPSTREAM_DOWN"] * 3}):
            with self.subTest(**caso):
                conversa = self.conversa(categorias=caso.get("categorias", self.TODAS))
                conversa.backend.avarias = {"ajuda": caso.get("avarias", [])}
                conversa.turno("o que vendem?")
                self.assertIn(T["sem_categorias"], self.texto)
                self.assertNotIn("Não encontrei", self.texto)
                self.assertEqual(self.lista, [])

    def test_a_pergunta_larga_o_artigo_de_que_se_falava(self) -> None:
        conversa = self.conversa()
        conversa.turno("quanto custa a blusa branca?")
        self.assertIsNone(conversa.turno("o que vendem?")["ultima_oferta"])
        self.assertIsNone(conversa.turno("quero 2").get("cart"))

    def test_sem_a_flag_fica_como_era(self) -> None:
        conversa = self.conversa(ajuda_na_pesquisa=False)
        conversa.turno("o que vendem?")
        self.assertNotIn(T["o_que_vende"], self.texto)
        self.assertEqual(self.lista, [])

    def test_com_o_modelo_em_baixo_diz_se_que_o_catalogo_nao_se_consulta(self) -> None:
        detector = DetectorDeDegradacao(relogio=lambda: 0.0)
        conversa = self.conversa(degradacao=detector)
        for _ in range(20):
            detector.registar_falha(conversa.tenant, TempoEsgotado("x", "router", 504))
        for frase, tipo in (("o que vendem?", "text"), ("menu:vende", "interactive")):
            with self.subTest(frase):
                conversa.turno(frase, tipo=tipo)
                self.assertIn(MSG_SEM_CATALOGO, self.texto)


class TestSemStock(ComAjuda):
    ALTERNATIVAS = ("cam-branca", "saia", "fato")

    def test_as_alternativas_com_o_preco_e_o_colega_no_fim(self) -> None:
        for frase, tipo in (("quanto custa a camisa azul?", "text"), ("opt:cam-azul", "interactive")):
            with self.subTest(frase=frase):
                conversa = self.conversa(alternativas=self.ALTERNATIVAS)
                final = conversa.turno(frase, tipo=tipo)
                self.assertEqual(self.lista, ["opt:cam-branca", "opt:saia", "opt:fato", COLEGA])
                detalhes = [linha.get("descricao", "") for linha in conversa.saida.listas[-1]]
                self.assertIn("13 000 Kz", detalhes[0].replace("\xa0", " ").replace("13.000", "13 000"))
                self.assertIn("consulta", detalhes[2])
                self.assertEqual(detalhes[3], "")
                antes, depois = self.texto.split(T["alternativas"])
                self.assertIn("Camisa Azul", antes)
                self.assertIn("sem stock", antes)
                self.assertIn("Blusa Branca", depois)
                # Decisao de 2026-12-15: nunca se diz quantas ha.
                self.assertNotRegex(self.texto + " ".join(detalhes), r"\b[74]\b|unidades")
                self.assertNotIn(T["resultados"], self.texto)
                self.assertIsNone(final["ultima_oferta"])
                self.assertIsNone(final.get("orcamento_oferecido"))

    def test_o_toque_numa_alternativa_abre_a(self) -> None:
        conversa = self.conversa(alternativas=self.ALTERNATIVAS)
        conversa.turno("quanto custa a camisa azul?")
        final = conversa.turno("a segunda")
        self.assertEqual([o["sku"] for o in final["ofertas"]], ["saia"])

    def test_a_que_esgotou_entretanto_nao_se_oferece(self) -> None:
        catalogo = (AZUL, dataclasses.replace(BRANCA, stock=0), SAIA)
        self.conversa(catalogo, alternativas=("cam-branca", "saia")).turno("quanto custa a camisa azul?")
        self.assertEqual(self.lista, ["opt:saia", COLEGA])
        self.assertNotIn("Blusa Branca", self.texto)

    def test_sem_alternativas_as_categorias(self) -> None:
        self.conversa().turno("quanto custa a camisa azul?")
        self.assertEqual(self.lista, ["cat:moda", "cat:mercearia", "cat:beleza", COLEGA])
        self.assertIn("sem stock", self.texto)
        self.assertIn(T["categorias_sem_stock"], self.texto)

    def test_sem_nada_a_oferecer_fica_como_era(self) -> None:
        esgotadas = tuple(dataclasses.replace(p, stock=0) for p in (AZUL, BRANCA))
        for varias in (False, True):
            for frase in ("quanto custa a camisa azul?", "quero comprar uma camisa azul", "quero comprar 3 camisa azul"):
                for caso in (
                    {"categorias": ()},
                    {"catalogo": esgotadas, "alternativas": ("cam-branca",)},
                    {"avarias": {"ajuda": ["UPSTREAM_TIMEOUT"] * 3}},
                ):
                    with self.subTest(frase=frase, varias_linhas=varias, **caso):
                        self.o_mesmo_de_sempre(frase, varias_linhas=varias, **caso)

    def test_havendo_um_com_stock_a_lista_e_a_de_sempre(self) -> None:
        catalogo = (AZUL, Produto("cam-verde", "Camisa Verde", "fixo", 1_100_000, 2))
        conversa = self.conversa(catalogo, alternativas=("cam-verde",))
        conversa.turno("quanto custa a camisa?")
        self.assertEqual(self.lista, ["opt:cam-azul", "opt:cam-verde"])
        self.assertEqual(len(conversa.backend.perguntas), 1)

    def test_uma_compra_do_que_esgotou(self) -> None:
        for varias in (False, True):
            for frase in ("quero comprar uma camisa azul", "quero comprar 3 camisa azul"):
                with self.subTest(varias_linhas=varias, frase=frase):
                    conversa = self.conversa(alternativas=("cam-branca", "saia"), varias_linhas=varias)
                    final = conversa.turno(frase)
                    self.assertIsNone(final.get("cart"))
                    self.assertEqual(self.lista, ["opt:cam-branca", "opt:saia", COLEGA])
                    self.assertLess(self.texto.index("Camisa Azul"), self.texto.index(T["alternativas"]))
                    self.assertEqual(self.texto.count("Blusa Branca"), 1)
                    # «2» a seguir ja nao pode ser da camisa que nao ha.
                    self.assertIsNone(final["ultima_oferta"])

    def test_pedir_mais_do_que_ha_nao_e_estar_esgotado(self) -> None:
        for varias in (False, True):
            with self.subTest(varias_linhas=varias):
                self.o_mesmo_de_sempre(
                    "quero comprar 9 blusa branca", alternativas=("saia",), varias_linhas=varias
                )

    def test_com_um_carrinho_a_accao_e_a_dele(self) -> None:
        conversa = self.conversa(alternativas=("cam-branca",), varias_linhas=True)
        conversa.turno("quero comprar uma saia comprida")
        final = conversa.turno("quero comprar uma camisa azul")
        self.assertEqual([l["sku"] for l in final["cart"]["linhas"]], ["saia"])
        self.assertNotIn(T["alternativas"], self.texto)

    def test_os_detalhes_de_um_esgotado_continuam_a_ser_os_detalhes(self) -> None:
        fichas = mock.Mock()
        fichas.ler.return_value = ("Tecido: Algodão",)
        conversa = self.conversa(alternativas=("cam-branca",), fichas=fichas)
        conversa.turno("art:detalhes:cam-azul", tipo="interactive")
        self.assertIn("Tecido: Algodão", self.texto)
        self.assertNotIn(T["alternativas"], self.texto)


class TestReferencia(ComAjuda):
    """So a referencia de um artigo **da loja** e uma pesquisa: a forma tem-na tambem um codigo de pagamento."""

    def test_a_referencia_de_um_artigo_pesquisa_sem_o_modelo(self) -> None:
        for ligada in (True, False):
            for frase in ("ref. cam-branca", "cam-branca", "Referência: CAM-BRANCA", "a referência é cam-branca",
                          "tem a referência cam-branca?"):
                with self.subTest(ligada=ligada, frase=frase):
                    modelo: list[str] = []
                    conversa = self.conversa(
                        ajuda_na_pesquisa=ligada, classificador=lambda texto, m=modelo: m.append(texto) or "outro"
                    )
                    final = conversa.turno(frase)
                    self.assertEqual(final["intent"] == "produto", ligada)
                    self.assertFalse(ligada and modelo)

    def test_o_que_a_loja_nao_tem_segue_o_caminho_de_sempre(self) -> None:
        for frase in ("AB12-CD34", "TRX123456789", "10h-12h", "5000akz", "www.loja24.com", "K7Q2M9XA", "923456789",
                      "a referência do pagamento não chegou", "referência: 88-12"):
            with self.subTest(frase=frase):
                fins = []
                for ligada in (True, False):
                    final = self.conversa(ajuda_na_pesquisa=ligada, classificador=lambda _t: "outro").turno(frase)
                    fins.append((final["intent"], self.texto))
                self.assertEqual(*fins)

    def test_quem_fala_de_pagar_nao_procura_um_artigo(self) -> None:
        for frase in ("já paguei com a referência cam-branca", "a referência cam-branca é para pagar?"):
            with self.subTest(frase=frase):
                self.assertNotEqual(self.conversa().turno(frase)["intent"], "produto")

    def test_uma_leitura_que_falha_nao_e_uma_referencia(self) -> None:
        conversa = self.conversa(classificador=lambda _t: "outro")
        conversa.backend.avarias = {"ajuda": [VALIDATION_ERROR]}
        self.assertEqual(conversa.turno("cam-branca")["intent"], "outro")

    def test_a_guarda_nao_a_da_como_fora_de_ambito(self) -> None:
        guarda = mock.Mock(spec=["__call__"], return_value="out_of_domain")
        for frase, passa in (("ref. cam-branca", True), ("ref. zz-999", False), ("quem ganhou o jogo?", False)):
            with self.subTest(frase=frase):
                conversa = self.conversa(classificador_de_guarda=guarda)
                final = conversa.turno(frase)
                self.assertEqual(final["guard"]["veredicto"] == "ok", passa)


class TestCodigoDeBarras(ComAjuda):
    """KAM-385: um codigo de barras que a loja tem e uma pesquisa, e nunca se repete ao cliente."""

    CODIGO = "4006381333931"

    def com_codigo(self, **portas: Any) -> tuple[_Conversa, list[str]]:
        modelo: list[str] = []
        conversa = self.conversa(
            **{"codigo_do_artigo": True, "classificador": lambda t: modelo.append(t) or "outro", **portas}
        )
        conversa.backend.codigos = {"cam-branca": self.CODIGO.zfill(14)}
        return conversa, modelo

    def test_o_codigo_pesquisa_sem_o_modelo_e_nao_sai_na_resposta(self) -> None:
        for frase in (self.CODIGO, "4 006381 333931", f"tem o {self.CODIGO}?", f"código {self.CODIGO}"):
            with self.subTest(frase=frase):
                conversa, modelo = self.com_codigo()
                self.assertEqual(conversa.turno(frase)["intent"], "produto")
                self.assertEqual(modelo, [])
                self.assertIn("Blusa Branca", self.texto)
                for escondido in (self.CODIGO, "cam-branca", "333931"):
                    self.assertNotIn(escondido, self.texto.lower())

    def test_com_uma_quantidade_e_uma_compra_dessa_quantidade(self) -> None:
        for frase, quantas in (
            (f"quero comprar 2 do {self.CODIGO}", 2),
            (f"2 {self.CODIGO}", 2),
            ("quero comprar 3 do 4 006381 333931", 3),
            # O 4 e o primeiro algarismo do codigo, e nao quatro unidades.
            ("quero comprar 4 006381 333931", 1),
        ):
            with self.subTest(frase=frase):
                conversa, _modelo = self.com_codigo()
                final = conversa.turno(frase)
                self.assertEqual(final["intent"], "comprar")
                self.assertEqual(final["cart"]["items"], (("cam-branca", quantas),))

    SAIA = "036000291452"

    def com_dois(self, *antes: str, **portas: Any) -> _Conversa:
        conversa, _modelo = self.com_codigo(**portas)
        conversa.backend.codigos = {"cam-branca": self.CODIGO.zfill(14), "saia": self.SAIA.zfill(14)}
        for frase in antes:
            conversa.turno(frase)
        return conversa

    def test_o_codigo_ganha_ao_artigo_que_esta_a_vista(self) -> None:
        for antes in ("quanto custa a blusa branca?", self.CODIGO, "quero comprar umas blusa branca"):
            for frase, quantas in (("quero comprar 2 do 036000291452", 2), ("3 036000291452", 3), ("036000291452 x2", 2),
                                   ("quero comprar 24 036000291452", 4)):
                with self.subTest(antes=antes, frase=frase):
                    conversa = self.com_dois(antes)
                    if quantas == 4:  # vinte e quatro, e a loja so tem quatro: nada vai ao carrinho
                        self.assertNotIn("Blusa", repr(conversa.turno(frase).get("cart")))
                        continue
                    self.assertEqual(conversa.turno(frase)["cart"]["items"], (("saia", quantas),))

    def test_mais_do_codigo_soma_ao_artigo_dele(self) -> None:
        conversa = self.com_dois("quero comprar uma blusa branca", "quero comprar uma saia comprida", varias_linhas=True)
        final = conversa.turno(f"quero comprar mais 2 do {self.CODIGO}")
        self.assertEqual({l["sku"]: l["qty"] for l in final["cart"]["linhas"]}, {"cam-branca": 3, "saia": 1})

    def test_um_codigo_que_a_loja_nao_tem_nao_compra_o_artigo_de_antes(self) -> None:
        # O segundo tem um algarismo trocado.
        for frase in ("quero comprar o 5601234567892", "quero comprar 2 do 5601234567898", "2 5601234567892"):
            with self.subTest(frase=frase):
                conversa = self.com_dois("quanto custa a blusa branca?")
                self.assertIsNone(conversa.turno(frase).get("cart"))

    def test_uma_data_um_telefone_e_um_valor_compram_o_artigo_a_vista(self) -> None:
        """Os quatro acertam no algarismo de controlo se lidos seguidos (achado da revisao)."""
        for frase in ("quero esse para 17-01-2027", "quero comprar esse para 24-01-2027", "quero esse por 12 500 000",
                      "quero esse 244923456784"):
            with self.subTest(frase=frase):
                final = self.com_dois("quanto custa a blusa branca?").turno(frase)
                self.assertEqual(final["cart"]["items"], (("cam-branca", 1),))

    def test_uma_reclamacao_com_o_codigo_nao_e_uma_pesquisa(self) -> None:
        for frase in (f"o {self.CODIGO} veio rasgado", f"comprei o {self.CODIGO} ontem e chegou estragado"):
            with self.subTest(frase=frase):
                conversa, modelo = self.com_codigo()
                # KAM-583: uma queixa le-se por regra, e ja nao vai ao modelo.
                self.assertEqual(conversa.turno(frase)["intent"], "outro")
                self.assertEqual(modelo, [])
                # Sem a regra da queixa, a leitura do codigo tambem nao a faz uma compra.
                self.assertIsNone(ajuda.quantas_do_codigo(frase))
        self.assertEqual(ajuda.quantas_do_codigo(f"tem o {self.CODIGO}?"), 1)

    def test_com_a_flag_desligada_nem_se_repara_nele(self) -> None:
        """Nenhuma leitura muda com ela desligada: o codigo marca-se so com a flag."""
        with mock.patch("kamba_agr.verticais.vendedor.apoio.marcar_codigos", side_effect=AssertionError):
            conversa = self.com_dois("quanto custa a blusa branca?", codigo_do_artigo=False)
            conversa.turno(f"quero comprar 2 do {self.CODIGO}")

    def test_o_que_a_loja_nao_tem_segue_o_caminho_de_sempre(self) -> None:
        """A regressao do KAM-387: a forma de um codigo tem-na um pagamento, um telefone e um IBAN."""
        for frase in ("96385074", "036000291452", "244923456789", "AO06 0040 0000 1234 5678 1012 3", "AB12-CD34"):
            with self.subTest(frase=frase):
                fins = []
                for ligada in (True, False):
                    conversa, modelo = self.com_codigo(codigo_do_artigo=ligada)
                    final = conversa.turno(frase)
                    fins.append((final["intent"], self.texto, modelo))
                self.assertEqual(*fins)

    def test_quem_fala_de_pagar_nao_procura_um_artigo(self) -> None:
        for frase in (f"já paguei, a referência é {self.CODIGO}", f"paguei com a referência {self.CODIGO}"):
            with self.subTest(frase=frase):
                conversa, _modelo = self.com_codigo()
                self.assertNotEqual(conversa.turno(frase)["intent"], "produto")


class TestDepoisDaAjuda(ComAjuda):
    """O que o cliente escreve a seguir a lista (achados da revisao)."""

    PERGUNTA = "quanto custa a camisa azul?"

    def test_esse_e_a_unica_alternativa_e_nunca_o_esgotado(self) -> None:
        for frase, quantas in (("quero esse", 1), ("sim, quero", 1), ("quero 2", 2)):
            with self.subTest(frase=frase):
                conversa = self.conversa(alternativas=("cam-branca",))
                conversa.turno(self.PERGUNTA)
                linhas = conversa.turno(frase)["cart"]["linhas"]
                self.assertEqual([(l["sku"], l["qty"]) for l in linhas], [("cam-branca", quantas)])

    def test_com_varias_pergunta_qual(self) -> None:
        conversa = self.conversa(alternativas=("cam-branca", "saia"))
        conversa.turno(self.PERGUNTA)
        final = conversa.turno("quero esse")
        self.assertIsNone(final.get("cart"))
        self.assertIn(textos.TEXTOS_DAS_ESCOLHAS["qual_das_opcoes"], self.texto)
        self.assertEqual(self.lista[:2], ["opt:cam-branca", "opt:saia"])

    def test_um_numero_escolhe_a_categoria_e_nao_unidades_do_esgotado(self) -> None:
        conversa = self.conversa()
        conversa.turno(self.PERGUNTA)
        self.assertEqual(self.lista[1], "cat:mercearia")
        final = conversa.turno("2")
        self.assertIsNone(final.get("cart"))
        self.assertEqual(conversa.backend.perguntas[-2][0], NOMES["mercearia"][0])

    def test_uma_frase_sem_artigo_nao_leva_as_categorias(self) -> None:
        conversa = self.conversa()
        conversa.turno("quero esse")
        self.assertNotIn("cat:moda", self.lista)

    def test_um_nome_que_a_guarda_recusa_nao_cala_a_resposta(self) -> None:
        com_preco = Produto("b-5000", "Blusa 5 000 Kz", "fixo", 500_000, 3)
        conversa = self.conversa((*MODA, com_preco), alternativas=("b-5000", "cam-branca"))
        conversa.turno(self.PERGUNTA)
        self.assertEqual(self.lista, ["opt:cam-branca", COLEGA])

    def test_havendo_mais_para_ver_o_ver_mais_fica(self) -> None:
        from test_jornada_do_vendedor import MAIS, _BackendPaginado, _camisas

        esgotadas = tuple(dataclasses.replace(c, stock=0) for c in _camisas(8))
        conversa = _Conversa(
            backend=_BackendPaginado(catalogo=esgotadas), jornada=True, tradutor=True, paginacao=True, ajuda_na_pesquisa=True
        )
        conversa.turno("quanto custa a camisa?")
        self.assertTrue(any(l["id"].startswith(MAIS) for l in conversa.saida.listas[-1]))

    def test_passado_o_prazo_sai_a_resposta_de_sempre(self) -> None:
        with mock.patch.object(ajuda, "PRAZO_DA_AJUDA_S", -1.0):
            conversa = self.conversa(alternativas=("cam-branca",))
            conversa.turno(self.PERGUNTA)
        self.assertNotIn("opt:cam-branca", self.lista)
        self.assertIn("Camisa Azul", self.texto)


class TestTextos(ComAjuda):
    def test_a_pergunta_da_pesquisa_diz_o_que_se_pode_escrever(self) -> None:
        for ligada in (True, False):
            with self.subTest(ligada=ligada):
                conversa = self.conversa(ajuda_na_pesquisa=ligada, menu_de_entrada=True)
                conversa.turno("menu:procurar", tipo="interactive")
                self.assertEqual(self.texto.endswith(T["procurar_com_dica"]), ligada)
                conversa = self.conversa(ajuda_na_pesquisa=ligada)
                conversa.turno("Olá")
                self.assertEqual(self.texto.endswith(f"Que produto procura? {T['dica']}"), ligada)

    def test_a_lista_apresenta_se_uma_vez_e_sem_outro_aviso(self) -> None:
        conversa = self.conversa((BRANCA, dataclasses.replace(BRANCA, sku="b2")))
        conversa.turno("quanto custa a blusa branca?")
        self.assertEqual(self.texto.count(T["resultados"]), 1)
        conversa = self.conversa((BRANCA, dataclasses.replace(BRANCA, sku="b2")))
        conversa.backend.extra = {"filtros_largados": ("preco",)}
        conversa.turno("quanto custa a blusa branca até 5 mil?")
        self.assertNotIn(T["resultados"], self.texto)
        conversa = self.conversa((BRANCA,))
        conversa.turno("quanto custa a blusa branca?")
        self.assertNotIn(T["resultados"], self.texto, "um artigo so nao e uma lista")

    def test_o_ver_mais_nao_repete_a_apresentacao(self) -> None:
        from test_jornada_do_vendedor import MAIS, _BackendPaginado, _camisas

        conversa = _Conversa(
            backend=_BackendPaginado(catalogo=_camisas(8)), jornada=True, tradutor=True, paginacao=True, ajuda_na_pesquisa=True
        )
        conversa.turno("quanto custa a camisa?")
        self.assertIn(T["resultados"], conversa.saida.textos[-1])
        botao = next(l["id"] for l in conversa.saida.listas[-1] if l["id"].startswith(MAIS))
        conversa.turno(botao, tipo="interactive")
        self.assertNotIn(T["resultados"], conversa.saida.textos[-1])

    def test_nenhum_leva_algarismos(self) -> None:
        for texto in (*T.values(), *TITULO_DA_CATEGORIA.values()):
            self.assertFalse(any(c.isdigit() for c in texto), texto)

    def test_so_vale_com_a_jornada_e_o_tradutor(self) -> None:
        for falta in ("jornada", "tradutor"):
            self.assertFalse(self.conversa(**{falta: False}).deps.ajuda_na_pesquisa)


if __name__ == "__main__":
    unittest.main()
