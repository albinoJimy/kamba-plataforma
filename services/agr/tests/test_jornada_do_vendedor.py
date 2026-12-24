"""KAM-358 — as tres respostas erradas da conversa de staging de 2026-12-15.

Cada familia mede o caso com a flag `jornada` ligada **e** desligada: desligada,
o comportamento e o de antes (o ensaio que falharia com o codigo actual e o
ligado; o desligado prova que a flag e a unica porta).
"""

from __future__ import annotations

from langgraph.checkpoint.memory import InMemorySaver

import unittest

from kamba_agr.degradacao import FALHAS_PARA_ABRIR, DetectorDeDegradacao
from kamba_agr.llm.erros import TempoEsgotado
from kamba_agr.metricas import MetricasDoAgr
from kamba_agr.tls.erros import Fact
from kamba_agr.tls.especificacoes import Pedido, Resposta
from kamba_agr.validador.render import Oferta, renderizar
from kamba_agr.validador.veredicto import Policy, validar
from kamba_agr.verticais.vendedor import nos as nos_mod
from kamba_agr.verticais.vendedor import pesquisa
from kamba_agr.verticais.vendedor.arestas import ARTIGO_EM_FALTA, AVISOS, PESQUISA_EXPIRADA
from kamba_agr.verticais.vendedor.degradado.textos import OPCOES
from kamba_agr.verticais.vendedor.fakes import BackendDeEnsaio, Produto
from kamba_agr.verticais.vendedor.textos import BOTAO_CANCELAR, TEXTOS_DO_CANCELAMENTO

from test_vendedor import Relogio, _Conversa, correr, estado_de, montar

BOAS_VINDAS = nos_mod.TEXTOS_DA_JORNADA["boas_vindas"]
QUAL_ARTIGO = nos_mod.TEXTOS_DA_JORNADA["qual_artigo"]
PASSO_SEGUINTE = nos_mod.TEXTOS_DA_JORNADA["passo_seguinte"]
PESQUISA_EXPIROU = nos_mod.TEXTOS_DA_JORNADA["pesquisa_expirou"]
MAIS = pesquisa.PREFIXO_DE_MAIS


class _BackendPaginado(BackendDeEnsaio):
    """Um catálogo de camisas iguais, paginado em cinco (KAM-356).

    O `search_catalog` honra o canal `paginacao` do `Pedido`: devolve a fatia
    `[cursor, cursor+limite]`, com `ha_mais`/`proximo_cursor`. O cursor é só o
    índice em texto — o nó não lê o conteúdo, só compara com o que guardou. Sem
    `paginacao` (flag desligada) devolve tudo, como antes.
    """

    def search_catalog(self, pedido: Pedido) -> Resposta:  # noqa: N805
        self._contar("search_catalog")
        todos = [
            {"sku": p.sku, "nome": p.designacao, "preco_tipo": p.preco_tipo, "score": 1.0}
            for p in self.catalogo
        ]
        pag = pedido.paginacao
        if not pag:
            return Resposta(data={"candidatos": tuple(todos)})
        limite = int(pag.get("limite") or pesquisa.LIMITE_DA_PAGINA)
        inicio = int(pag["cursor"]) if pag.get("cursor") else 0
        fatia = todos[inicio : inicio + limite]
        ha_mais = inicio + limite < len(todos)
        return Resposta(
            data={
                "candidatos": tuple(fatia),
                "ha_mais": ha_mais,
                "proximo_cursor": str(inicio + limite) if ha_mais else None,
            }
        )


def _camisas(n: int) -> tuple[Produto, ...]:
    return tuple(Produto(f"SKU-C{i:02d}", "Camisa", "fixo", 1_000_000 + i, 9) for i in range(n))


class TestSaudacao(unittest.TestCase):
    """Defeito 1: «ola» recebia o fora de ambito com o botao de colega."""

    def test_ola_recebe_as_boas_vindas_sem_botao_de_colega(self) -> None:
        chamadas: list[str] = []
        grafo, _, _, saida, _ = montar(jornada=True, classificador=chamadas.append)
        correr(grafo, estado_de("Ola"))
        texto, _, botoes = saida.enviadas[-1]
        self.assertIn(BOAS_VINDAS, texto)
        self.assertNotIn(nos_mod.MSG_FORA_DE_AMBITO, texto)
        self.assertEqual(botoes, ())
        # A saudacao nao vai ao modelo.
        self.assertEqual(chamadas, [])

    def test_sem_a_flag_fica_o_fora_de_ambito(self) -> None:
        grafo, _, _, saida, _ = montar()
        correr(grafo, estado_de("ola"))
        texto, _, botoes = saida.enviadas[-1]
        self.assertIn(nos_mod.MSG_FORA_DE_AMBITO, texto)
        self.assertEqual(botoes, ("falar_com_humano",))

    def test_saudacao_com_pedido_segue_o_pedido(self) -> None:
        grafo, _, _, saida, _ = montar(jornada=True)
        correr(grafo, estado_de("ola, quanto custa a camisa azul?"))
        self.assertNotIn(BOAS_VINDAS, saida.textos[-1])
        self.assertIn("Camisa Azul", saida.textos[-1])

    def test_formas_de_saudacao(self) -> None:
        for texto in ("ola", "Olá!", "oi", "Bom dia", "boa tarde, tudo bem?", "boas 👋", "  OI  "):
            with self.subTest(texto=texto):
                self.assertTrue(nos_mod.e_saudacao(texto))
        for texto in ("ola, tem camisas?", "bom dia quero comprar", "olaria", "", "obrigado"):
            with self.subTest(texto=texto):
                self.assertFalse(nos_mod.e_saudacao(texto))


class TestArtigoDoTurnoAnterior(unittest.TestCase):
    """Defeito 2: «quero comprar 1» pesquisava a frase e respondia `NOT_FOUND`."""

    def test_quero_comprar_um_usa_o_artigo_mostrado_antes(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        final = conversa.turno("quero comprar 1")
        self.assertNotIn("NOT_FOUND", final["avisos"])
        self.assertEqual(final["cart"]["items"], (("SKU-100", 1),))
        self.assertEqual(final["stage"], "awaiting_confirm")

    def test_a_quantidade_reclamada_vale(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        final = conversa.turno("quero 3")
        self.assertEqual(final["cart"]["items"], (("SKU-100", 3),))

    def test_sem_a_flag_continua_not_found(self) -> None:
        conversa = _Conversa()
        conversa.turno("quanto custa a camisa azul?")
        final = conversa.turno("quero comprar 1")
        self.assertIn("NOT_FOUND", final["avisos"])

    def test_sem_artigo_anterior_pergunta_qual(self) -> None:
        conversa = _Conversa(jornada=True)
        final = conversa.turno("quero comprar 1")
        self.assertEqual(final["avisos"], (ARTIGO_EM_FALTA,))
        self.assertIn(QUAL_ARTIGO, conversa.saida.textos[-1])
        self.assertIsNone(final.get("cart"))

    def test_o_artigo_anterior_expira_com_o_prazo_do_carrinho(self) -> None:
        relogio = Relogio()
        conversa = _Conversa(jornada=True, relogio=relogio)
        conversa.turno("quanto custa a camisa azul?")
        relogio.avancar(nos_mod.TTL_DO_CARRINHO_S + 1)
        final = conversa.turno("quero comprar 1")
        self.assertEqual(final["avisos"], (ARTIGO_EM_FALTA,))

    def test_um_artigo_nomeado_que_nao_existe_continua_not_found(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        final = conversa.turno("quero comprar sapatos")
        self.assertIn("NOT_FOUND", final["avisos"])
        self.assertIsNone(final.get("cart"))

    def test_com_dois_artigos_mostrados_pergunta_qual(self) -> None:
        conversa = _Conversa(jornada=True)
        meio = conversa.turno("quanto custa a camisa azul e o vestido de festa?")
        self.assertEqual(len(meio["ofertas"]), 2)
        final = conversa.turno("quero comprar 1")
        self.assertEqual(final["avisos"], (ARTIGO_EM_FALTA,))

    def test_um_turno_sem_artigos_nao_apaga_o_anterior(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        conversa.turno("ola")
        final = conversa.turno("quero comprar 1")
        self.assertEqual(final["cart"]["items"], (("SKU-100", 1),))

    def test_palavras_que_nao_nomeiam_artigo(self) -> None:
        for texto in ("quero comprar 1", "levo esse", "sim, quero duas", "quero 2 unidades"):
            with self.subTest(texto=texto):
                self.assertFalse(nos_mod.nomeia_artigo(texto))
        for texto in ("quero comprar sapatos", "quero a camisa", "levo o carregador"):
            with self.subTest(texto=texto):
                self.assertTrue(nos_mod.nomeia_artigo(texto))

    def test_o_aviso_novo_esta_no_dominio_e_tem_frase(self) -> None:
        self.assertIn(ARTIGO_EM_FALTA, AVISOS)
        self.assertEqual(nos_mod.FRASE_DO_AVISO[ARTIGO_EM_FALTA], QUAL_ARTIGO)


class TestPassoSeguinte(unittest.TestCase):
    """Defeito 3: a listagem do artigo acabava sem passo seguinte."""

    def test_artigo_com_stock_propoe_encomendar(self) -> None:
        grafo, _, _, saida, _ = montar(jornada=True)
        correr(grafo, estado_de("quanto custa a camisa azul?"))
        self.assertIn(PASSO_SEGUINTE, saida.textos[-1])

    def test_sem_a_flag_nao_ha_passo_seguinte(self) -> None:
        grafo, _, _, saida, _ = montar()
        correr(grafo, estado_de("quanto custa a camisa azul?"))
        self.assertNotIn(PASSO_SEGUINTE, saida.textos[-1])

    def test_artigo_sem_fact_de_stock_nao_propoe(self) -> None:
        # O `sob_consulta` tem stock zero e a oferta de orcamento com botoes.
        grafo, _, _, saida, _ = montar(jornada=True)
        correr(grafo, estado_de("quanto custa o fato por medida?"))
        self.assertNotIn(PASSO_SEGUINTE, saida.textos[-1])

    def test_com_o_carrinho_no_turno_nao_propoe(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quero comprar uma camisa azul")
        self.assertNotIn(PASSO_SEGUINTE, conversa.saida.textos[-1])

    def test_os_textos_propostos_nao_levam_digitos(self) -> None:
        for chave, texto in nos_mod.TEXTOS_DA_JORNADA.items():
            with self.subTest(chave=chave):
                self.assertNotRegex(texto, r"\d")

    # Achados 5, 6 e 9 da revisao: o `_jornada` medido directamente, com o *fact*
    # de stock positivo que o turno do carrinho nao tem.
    @staticmethod
    def _passo(ofertas, facts, blocos=None, tem_o_total=False):
        _, deps, _, _, _ = montar(jornada=True)
        blocos = list(blocos or [])
        delta = nos_mod._jornada(deps, tuple(ofertas), tuple(facts), blocos, tem_o_total)
        tem = any(b.get("text") == PASSO_SEGUINTE for b in blocos)
        return delta, tem

    CAMISA = {"sku": "SKU-100", "nome": "Camisa Azul", "preco_tipo": "fixo"}
    STOCK = Fact(fact_id="f1", kind="stock", value=7, retrieved_at="2026-12-15T00:00:00Z", sku="SKU-100")

    def test_o_passo_sai_com_um_artigo_com_stock(self) -> None:
        delta, tem = self._passo([self.CAMISA], [self.STOCK])
        self.assertTrue(tem)
        self.assertEqual(delta["ultima_oferta"]["sku"], "SKU-100")

    def test_o_passo_nao_sai_com_o_total(self) -> None:
        self.assertFalse(self._passo([self.CAMISA], [self.STOCK], tem_o_total=True)[1])

    def test_o_passo_nao_sai_com_botoes(self) -> None:
        botoes = [{"type": "buttons", "ids": ["falar_com_humano"]}]
        self.assertFalse(self._passo([self.CAMISA], [self.STOCK], blocos=botoes)[1])

    def test_o_passo_nao_sai_com_dois_artigos(self) -> None:
        vestido = {"sku": "SKU-200", "nome": "Vestido de Festa", "preco_tipo": "a_partir_de"}
        delta, tem = self._passo([self.CAMISA, vestido], [self.STOCK])
        self.assertFalse(tem)
        self.assertIsNone(delta["ultima_oferta"])

    def test_sob_consulta_com_stock_nao_propoe_nem_fica_lembrado(self) -> None:
        fato = {"sku": "SKU-300", "nome": "Fato por medida", "preco_tipo": "sob_consulta"}
        stock = Fact(fact_id="f2", kind="stock", value=5, retrieved_at="2026-12-15T00:00:00Z", sku="SKU-300")
        delta, tem = self._passo([fato], [stock])
        self.assertFalse(tem)
        self.assertIsNone(delta["ultima_oferta"])

    def test_sem_artigos_nao_mexe_na_lembranca(self) -> None:
        self.assertEqual(self._passo([], [self.STOCK]), ({}, False))


class TestAchadosDaRevisao(unittest.TestCase):
    """Os achados confirmados da revisao adversarial do KAM-358."""

    def _depois_da_camisa(self, texto: str) -> dict:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        return conversa.turno(texto)

    def test_um_artigo_de_nome_curto_nao_compra_a_camisa(self) -> None:
        for texto in ("quero comprar 1 tv", "quero comprar um pc", "quero 2 ps5"):
            with self.subTest(texto=texto):
                final = self._depois_da_camisa(texto)
                self.assertIn("NOT_FOUND", final["avisos"])
                self.assertIsNone(final.get("cart"))

    def test_a_quantidade_por_extenso_vale(self) -> None:
        self.assertEqual(self._depois_da_camisa("quero duas")["cart"]["items"], (("SKU-100", 2),))

    def test_quero_esse_e_um_numero_solto_compram_a_camisa(self) -> None:
        for texto, qty in (("quero esse", 1), ("sim, quero", 1), ("2", 2), ("levo", 1)):
            with self.subTest(texto=texto):
                self.assertEqual(
                    self._depois_da_camisa(texto)["cart"]["items"], (("SKU-100", qty),)
                )

    def test_um_numero_solto_sem_artigo_lembrado_nao_e_compra(self) -> None:
        conversa = _Conversa(jornada=True)
        final = conversa.turno("2")
        self.assertIsNone(final.get("cart"))
        self.assertNotEqual(final["intent"], "comprar")

    def test_uma_pesquisa_sem_resultado_larga_o_artigo_anterior(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        conversa.turno("tem sapatos?")
        final = conversa.turno("quero 2")
        self.assertEqual(final["avisos"], (ARTIGO_EM_FALTA,))
        self.assertIsNone(final.get("cart"))

    def test_um_turno_sem_pesquisa_nao_larga_o_artigo(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        conversa.turno("qual e o horario da loja?")
        final = conversa.turno("quero comprar 1")
        self.assertEqual(final["cart"]["items"], (("SKU-100", 1),))

    def test_o_sob_consulta_mostrado_nao_vira_nao_existe(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa o fato por medida?")
        final = conversa.turno("quero comprar 1")
        self.assertNotIn("NOT_FOUND", final["avisos"])
        self.assertEqual(final["avisos"], (ARTIGO_EM_FALTA,))

    def test_tudo_bem_a_meio_nao_e_saudacao(self) -> None:
        for texto in ("tudo bem", "tudo bom", "como vai"):
            with self.subTest(texto=texto):
                self.assertFalse(nos_mod.e_saudacao(texto))
        for texto in ("boa tarde mano", "bom dia mana", "bom dia, tudo bem consigo?", "olaa",
                      "oii", "bom diaaa", "ola boa tarde amigo", "boa noite senhor", "salve"):
            with self.subTest(texto=texto):
                self.assertTrue(nos_mod.e_saudacao(texto))

    def test_a_encomenda_feita_larga_o_artigo(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        carrinho = conversa.turno("quero comprar 1")["cart"]
        final = conversa.turno(f"confirm:{carrinho['cart_id']}", tipo="interactive")
        self.assertIsNone(final.get("ultima_oferta"))


class TestSemSkuNemStockAoCliente(unittest.TestCase):
    """Decisao do fundador de 2026-12-15, «Esconder os dois» (KAM-358)."""

    OFERTAS = (
        Oferta(sku="SKU-100", nome="Camisa Azul", preco_tipo="fixo"),
        Oferta(sku="SKU-500", nome="Calca Preta", preco_tipo="fixo"),
    )

    @staticmethod
    def _fact(kind, valor, sku, fact_id):
        return Fact(fact_id=fact_id, kind=kind, value=valor, retrieved_at="2026-12-15T00:00:00Z", sku=sku)

    def _facts(self):
        return (
            self._fact("price", 1_250_000, "SKU-100", "p1"),
            self._fact("price", 900_000, "SKU-500", "p5"),
            self._fact("stock", 18, "SKU-100", "s1"),
            self._fact("stock", 0, "SKU-500", "s5"),
        )

    def test_a_linha_mostra_nome_e_preco_e_nao_o_sku_nem_o_stock(self) -> None:
        grafo, _, _, saida, _ = montar(jornada=True)
        correr(grafo, estado_de("quanto custa a camisa azul?"))
        texto = saida.textos[-1]
        self.assertIn("Camisa Azul - 12 500 Kz", texto)
        self.assertNotIn("SKU-100", texto)
        self.assertNotRegex(texto, r"\d+ unidades?")

    def test_o_renderer_entrega_o_vinculo_e_a_camada_2_aceita(self) -> None:
        r = renderizar([{"type": "item", "sku": "SKU-100", "show": ["name", "price"]}],
                       self._facts(), self.OFERTAS)
        self.assertEqual(r.texto, "Camisa Azul - 12 500 Kz")
        self.assertEqual(r.vinculos, (("Camisa Azul - 12 500 Kz", "SKU-100"),))
        self.assertTrue(validar(r.texto, self._facts(), Policy(), self.OFERTAS, vinculos=r.vinculos).ok)

    def test_produto_errado_com_preco_certo_continua_recusado(self) -> None:
        # O preco da Calca na linha ligada a Camisa: o risco do ADR-007.
        texto = "Camisa Azul - 9 000 Kz"
        veredicto = validar(texto, self._facts(), Policy(), self.OFERTAS,
                            vinculos=((texto, "SKU-100"),))
        self.assertIn("sku_price_mismatch", veredicto.codigos)

    def test_nome_de_outro_produto_na_linha_continua_recusado(self) -> None:
        texto = "Calca Preta - 12 500 Kz"
        veredicto = validar(texto, self._facts(), Policy(), self.OFERTAS,
                            vinculos=((texto, "SKU-100"),))
        self.assertIn("name_sku_mismatch", veredicto.codigos)

    def test_sem_vinculo_a_linha_de_preco_recusa(self) -> None:
        veredicto = validar("Camisa Azul - 12 500 Kz", self._facts(), Policy(), self.OFERTAS)
        self.assertFalse(veredicto.ok)

    def test_um_vinculo_para_sku_fora_das_ofertas_nao_liga(self) -> None:
        texto = "Camisa Azul - 12 500 Kz"
        veredicto = validar(texto, self._facts(), Policy(), (self.OFERTAS[1],),
                            vinculos=((texto, "SKU-100"),))
        self.assertFalse(veredicto.ok)

    def test_o_stock_so_aparece_quando_falta(self) -> None:
        facts = self._facts()
        self.assertEqual(nos_mod._mostrar_de({"sku": "SKU-100"}, facts), ["name", "price"])
        self.assertEqual(nos_mod._mostrar_de({"sku": "SKU-500"}, facts), ["name", "price", "stock"])
        r = renderizar([{"type": "item", "sku": "SKU-500", "show": ["name", "price", "stock"]}],
                       facts, self.OFERTAS)
        self.assertEqual(r.texto, "Calca Preta - 9 000 Kz - sem stock")
        self.assertTrue(validar(r.texto, facts, Policy(), self.OFERTAS, vinculos=r.vinculos).ok)


class TestPaginacaoVerMais(unittest.TestCase):
    """KAM-356: páginas de cinco, até quinze, com o botão «ver mais»."""

    @staticmethod
    def _mais(saida) -> str | None:
        """O «ver mais» do ultimo envio: um botao, ou desde o KAM-375 a ultima
        linha da lista de resultados (uma mensagem nao leva botoes e lista)."""
        _, _, botoes = saida.enviadas[-1]
        ids = [*botoes, *(linha["id"] for linha in saida.listas[-1])]
        return next((b for b in ids if b.startswith(MAIS)), None)

    def _conversa(self, n: int = 20, **extra) -> _Conversa:
        extra.setdefault("paginacao", extra.get("jornada", False))
        return _Conversa(backend=_BackendPaginado(catalogo=_camisas(n)), **extra)

    def test_a_primeira_pagina_mostra_cinco_e_o_botao(self) -> None:
        conversa = self._conversa(jornada=True)
        final = conversa.turno("quanto custa a camisa")
        self.assertEqual(len(final["ofertas"]), 5)
        self.assertIsNotNone(self._mais(conversa.saida))
        self.assertEqual(final["paginacao"]["total"], 5)

    def test_ver_mais_traz_a_pagina_seguinte_sem_repetir(self) -> None:
        conversa = self._conversa(jornada=True)
        p1 = conversa.turno("quanto custa a camisa")
        p2 = conversa.turno(self._mais(conversa.saida), tipo="interactive")
        self.assertEqual(len(p2["ofertas"]), 5)
        self.assertEqual(
            {o["sku"] for o in p1["ofertas"]} & {o["sku"] for o in p2["ofertas"]}, set()
        )
        self.assertEqual(p2["paginacao"]["total"], 10)

    def test_o_total_para_nas_tres_paginas(self) -> None:
        conversa = self._conversa(jornada=True)
        conversa.turno("quanto custa a camisa")  # página 1, total 5
        conversa.turno(self._mais(conversa.saida), tipo="interactive")  # página 2, total 10
        botao = self._mais(conversa.saida)
        self.assertIsNotNone(botao)
        p3 = conversa.turno(botao, tipo="interactive")  # página 3, total 15
        self.assertEqual(len(p3["ofertas"]), 5)
        self.assertIsNone(self._mais(conversa.saida))  # tecto de quinze: sem quarta
        self.assertIsNone(p3["paginacao"])

    def test_ver_mais_velho_da_pesquisa_expirou(self) -> None:
        conversa = self._conversa(jornada=True)
        conversa.turno("quanto custa a camisa")
        final = conversa.turno(f"{MAIS}999", tipo="interactive")  # outro cursor
        self.assertEqual(final["avisos"], (PESQUISA_EXPIRADA,))
        self.assertIn(PESQUISA_EXPIROU, conversa.saida.textos[-1])
        self.assertEqual(final["ofertas"], ())

    def test_ver_mais_fora_do_prazo_expira(self) -> None:
        relogio = Relogio()
        conversa = self._conversa(jornada=True, relogio=relogio)
        conversa.turno("quanto custa a camisa")
        botao = self._mais(conversa.saida)
        relogio.avancar(nos_mod.TTL_DO_CARRINHO_S + 1)
        final = conversa.turno(botao, tipo="interactive")
        self.assertEqual(final["avisos"], (PESQUISA_EXPIRADA,))

    def test_sem_a_flag_nao_ha_ver_mais(self) -> None:
        conversa = self._conversa()  # flag desligada
        final = conversa.turno("quanto custa a camisa")
        self.assertIsNone(self._mais(conversa.saida))
        self.assertIsNone(final.get("paginacao"))

    def test_so_a_jornada_sem_a_paginacao_nao_pagina(self) -> None:
        # O gate de latencia: a jornada ligada em staging nao liga a paginacao.
        conversa = self._conversa(jornada=True, paginacao=False)
        final = conversa.turno("quanto custa a camisa")
        self.assertIsNone(self._mais(conversa.saida))
        self.assertIsNone(final.get("paginacao"))
        self.assertGreater(len(final["ofertas"]), pesquisa.LIMITE_DA_PAGINA)  # sem pagina pedida
        # Um «mais:» tocado nao e lido como continuacao nem da «expirou».
        final = conversa.turno(f"{MAIS}5", tipo="interactive")
        self.assertEqual(final["intent"], "outro")
        self.assertNotIn(PESQUISA_EXPIRADA, final.get("avisos") or ())

    def test_estado_velho_de_staging_com_a_paginacao_desligada(self) -> None:
        # Uma thread que paginou, e o AGR reiniciado com a flag desligada.
        cp = InMemorySaver()
        conversa = self._conversa(jornada=True, checkpointer=cp)
        conversa.turno("quanto custa a camisa")
        botao = self._mais(conversa.saida)
        self.assertIsNotNone(botao)
        conversa.grafo, conversa.deps, *_ = montar(
            checkpointer=cp, backend=conversa.backend, saida=conversa.saida,
            jornada=True, paginacao=False,
        )
        final = conversa.turno(botao, tipo="interactive")
        self.assertEqual(final["intent"], "outro")
        self.assertNotIn(PESQUISA_EXPIRADA, final.get("avisos") or ())
        final = conversa.turno("quanto custa a camisa")
        self.assertIsNone(self._mais(conversa.saida))
        self.assertIsNone(final.get("paginacao"))

    def test_o_aviso_novo_esta_no_dominio_e_tem_frase(self) -> None:
        self.assertIn(PESQUISA_EXPIRADA, AVISOS)
        self.assertEqual(nos_mod.FRASE_DO_AVISO[PESQUISA_EXPIRADA], PESQUISA_EXPIROU)


class TestSelectFirst(unittest.TestCase):
    """KAM-375 (P13 *select-first*): o id tocado numa `lista` resolve-se antes do LLM."""

    def test_um_opt_mostra_esse_sku_sem_pesquisar_e_sem_modelo(self) -> None:
        chamadas: list[str] = []
        conversa = _Conversa(jornada=True, classificador=chamadas.append)
        final = conversa.turno("opt:SKU-100", tipo="interactive")
        self.assertEqual(final["intent"], "produto")
        self.assertEqual([o["sku"] for o in final["ofertas"]], ["SKU-100"])
        self.assertIn("Camisa Azul", conversa.saida.textos[-1])
        self.assertEqual(chamadas, [], "um id de conjunto dinamico nunca chega ao modelo")
        self.assertNotIn("search_catalog", conversa.backend.chamadas)

    def test_um_var_e_um_resultado_tambem(self) -> None:
        conversa = _Conversa(jornada=True)
        final = conversa.turno("var:SKU-200", tipo="interactive")
        self.assertEqual([o["sku"] for o in final["ofertas"]], ["SKU-200"])

    def test_um_opt_de_um_sku_que_o_catalogo_nao_tem_nao_inventa_artigo(self) -> None:
        conversa = _Conversa(jornada=True)
        final = conversa.turno("opt:SKU-999", tipo="interactive")
        self.assertEqual(final["ofertas"], ())
        self.assertIn("NOT_FOUND", final["avisos"])

    def test_um_qty_compra_o_artigo_mostrado_com_esse_numero(self) -> None:
        chamadas: list[str] = []
        conversa = _Conversa(jornada=True, classificador=chamadas.append)
        conversa.turno("opt:SKU-100", tipo="interactive")
        final = conversa.turno("qty:4", tipo="interactive")
        self.assertEqual(final["intent"], "comprar")
        self.assertEqual(final["cart"]["items"], (("SKU-100", 4),))
        self.assertEqual(final["stage"], "awaiting_confirm")
        self.assertEqual(chamadas, [])

    def test_um_qty_sem_artigo_mostrado_pergunta_qual(self) -> None:
        conversa = _Conversa(jornada=True)
        final = conversa.turno("qty:2", tipo="interactive")
        self.assertIn(ARTIGO_EM_FALTA, final["avisos"])
        self.assertIsNone(final.get("cart"))

    def test_um_id_com_o_prefixo_e_sem_a_forma_nao_e_nosso(self) -> None:
        """`qty:0`, `qty:11` ou um `sku` com espacos: botao desconhecido, `outro`."""
        for botao in ("qty:0", "qty:11", "qty:x", "opt:", "opt:SKU 100"):
            with self.subTest(botao=botao):
                chamadas: list[str] = []
                conversa = _Conversa(jornada=True, classificador=chamadas.append)
                final = conversa.turno(botao, tipo="interactive")
                self.assertEqual(final["intent"], "outro")
                self.assertEqual(chamadas, [])

    def test_o_grafo_que_apresenta_opcoes_tem_as_arestas_de_sempre(self) -> None:
        """`pares_do_compilado`: o *select-first* reusa as arestas 11 e 12, nenhuma nova."""
        from kamba_agr.verticais.vendedor.arestas import pares, pares_do_compilado

        grafo, *_ = montar(jornada=True)
        self.assertEqual(pares_do_compilado(grafo), frozenset(pares()))

    def test_dois_resultados_saem_tambem_como_lista_de_opt(self) -> None:
        conversa = _Conversa(jornada=True, backend=_BackendPaginado(catalogo=_camisas(3)))
        conversa.turno("quanto custa a camisa")
        _, _, botoes = conversa.saida.enviadas[-1]
        self.assertEqual(botoes, ())
        ids = [linha["id"] for linha in conversa.saida.listas[-1]]
        self.assertEqual(ids, ["opt:SKU-C00", "opt:SKU-C01", "opt:SKU-C02"])
        self.assertTrue(all(linha["descricao"].endswith("Kz") for linha in conversa.saida.listas[-1]))

    def test_o_ver_mais_e_a_ultima_linha_da_lista(self) -> None:
        conversa = _Conversa(
            jornada=True, paginacao=True, backend=_BackendPaginado(catalogo=_camisas(8))
        )
        conversa.turno("quanto custa a camisa")
        ids = [linha["id"] for linha in conversa.saida.listas[-1]]
        self.assertEqual(len(ids), 6)
        self.assertTrue(ids[-1].startswith(MAIS))

    def test_um_artigo_com_stock_oferece_a_lista_de_quantidades(self) -> None:
        conversa = _Conversa(jornada=True)
        conversa.turno("quanto custa a camisa azul?")
        ids = [linha["id"] for linha in conversa.saida.listas[-1]]
        # O `stock` da Camisa Azul no duplo e sete: sete linhas, de qty:1 a qty:7.
        self.assertEqual(ids, [f"qty:{n}" for n in range(1, 8)])

    def test_sem_a_flag_nao_ha_lista(self) -> None:
        conversa = _Conversa(backend=_BackendPaginado(catalogo=_camisas(3)))
        conversa.turno("quanto custa a camisa")
        self.assertEqual(conversa.saida.listas[-1], ())

    def test_da_pesquisa_a_compra_so_com_toques(self) -> None:
        """O caminho *select-first* inteiro, sem modelo: pesquisa, `opt:`, `qty:`, `confirm:`."""
        chamadas: list[str] = []
        conversa = _Conversa(jornada=True, classificador=chamadas.append)
        conversa.turno("quanto custa a camisa azul?")
        conversa.turno("opt:SKU-100", tipo="interactive")
        final = conversa.turno("qty:2", tipo="interactive")
        self.assertEqual(final["cart"]["items"], (("SKU-100", 2),))
        confirmar = next(b for b in conversa.saida.enviadas[-1][2] if b.startswith("confirm:"))
        final = conversa.turno(confirmar, tipo="interactive")
        self.assertEqual(final["intent"], "confirmar")
        self.assertEqual(chamadas, [])


    def test_um_sku_que_nao_cabe_num_id_tira_a_lista_e_fica_o_texto(self) -> None:
        catalogo = (
            Produto("CAMISA AZUL M", "Camisa", "fixo", 1_000_000, 9),
            Produto("SKU-C01", "Camisa", "fixo", 1_000_001, 9),
        )
        conversa = _Conversa(jornada=True, backend=_BackendPaginado(catalogo=catalogo))
        conversa.turno("quanto custa a camisa")
        self.assertEqual(conversa.saida.listas[-1], ())
        self.assertTrue(conversa.saida.enviadas[-1][0])


class TestToquesComOModeloEmBaixo(unittest.TestCase):
    """KAM-458: um toque num id nosso nao precisa do modelo, e serve-se sem ele.

    O `det` nasce com o disjuntor aberto: cada turno ja nasce degradado.
    """

    def _conversa(self, *, em_baixo: bool = True, paginacao: bool = True, **extra) -> _Conversa:
        self.det = DetectorDeDegradacao(admissao=None, relogio=Relogio(0.0), metricas=MetricasDoAgr())
        self.chamadas: list[str] = []
        conversa = _Conversa(
            jornada=True, paginacao=paginacao, degradacao=self.det,
            classificador=self.chamadas.append, **extra,
        )
        if em_baixo:
            self._cai_o_modelo(conversa)
        return conversa

    def _cai_o_modelo(self, conversa: _Conversa) -> None:
        for _ in range(FALHAS_PARA_ABRIR):
            self.det.registar_falha(conversa.tenant, TempoEsgotado("tempo", "router"))

    def test_um_produto_tocado_mostra_se(self) -> None:
        for botao in ("opt:SKU-100", "var:SKU-100"):
            with self.subTest(botao):
                conversa = self._conversa()
                final = conversa.turno(botao, tipo="interactive")
                self.assertTrue(final["degradado"])
                self.assertEqual([o["sku"] for o in final["ofertas"]], ["SKU-100"])
                self.assertIn("Camisa Azul", conversa.saida.textos[-1])
                self.assertTrue(conversa.saida.listas[-1][0]["id"].startswith("qty:"))
                self.assertEqual(self.chamadas, [])

    def test_o_ver_mais_traz_a_pagina_seguinte(self) -> None:
        conversa = self._conversa(em_baixo=False, backend=_BackendPaginado(catalogo=_camisas(8)))
        conversa.turno("quanto custa a camisa")
        self._cai_o_modelo(conversa)
        final = conversa.turno(conversa.saida.listas[-1][-1]["id"], tipo="interactive")
        self.assertTrue(final["degradado"])
        self.assertEqual([o["sku"] for o in final["ofertas"]], ["SKU-C05", "SKU-C06", "SKU-C07"])

    def test_uma_compra_inteira_so_com_toques(self) -> None:
        for varias in (False, True):
            with self.subTest(varias_linhas=varias):
                conversa = self._conversa(varias_linhas=varias)
                conversa.turno("opt:SKU-100", tipo="interactive")
                final = conversa.turno("qty:2", tipo="interactive")
                self.assertTrue(final["degradado"])
                self.assertEqual(final["cart"]["items"], (("SKU-100", 2),))
                confirmar = next(
                    b for b in conversa.saida.enviadas[-1][2] if b.startswith("confirm:")
                )
                conversa.turno(confirmar, tipo="interactive")
                self.assertEqual(conversa.backend.chamadas["criar_pedido"], 1)
                self.assertEqual(self.chamadas, [])

    def test_o_cancelar_tocado_diz_que_cancelou(self) -> None:
        conversa = self._conversa()
        conversa.turno("opt:SKU-100", tipo="interactive")
        conversa.turno("qty:2", tipo="interactive")
        final = conversa.turno(BOTAO_CANCELAR, tipo="interactive")
        self.assertTrue(final["degradado"])
        self.assertIsNone(final["cart"])
        self.assertEqual(conversa.saida.textos[-1], TEXTOS_DO_CANCELAMENTO["so_havia_carrinho"])

    def test_o_toque_que_ja_nao_vale_diz_o_mesmo_que_em_modo_normal(self) -> None:
        for botao, aviso in (
            ("opt:SKU-999", "NOT_FOUND"),
            ("qty:2", ARTIGO_EM_FALTA),
            (f"{MAIS}999", PESQUISA_EXPIRADA),
        ):
            with self.subTest(botao):
                textos = []
                for em_baixo in (False, True):
                    conversa = self._conversa(em_baixo=em_baixo)
                    final = conversa.turno(botao, tipo="interactive")
                    self.assertEqual(bool(final.get("degradado")), em_baixo)
                    self.assertIn(aviso, final["avisos"])
                    textos.append(conversa.saida.textos[-1])
                self.assertEqual(*textos)

    def test_o_texto_livre_e_o_id_sem_forma_continuam_no_menu(self) -> None:
        for texto, tipo in (
            ("quanto custa a camisa azul?", "text"),
            ("quero comprar a camisa azul", "text"),
            ("opt:SKU-100", "text"),
            ("qty:11", "interactive"),
            ("opt:SKU 100", "interactive"),
        ):
            with self.subTest(texto):
                conversa = self._conversa()
                conversa.turno(texto, tipo=tipo)
                self.assertEqual(conversa.saida.enviadas[-1][2], OPCOES)
                self.assertNotIn("search_catalog", conversa.backend.chamadas)

    def test_sem_a_flag_da_paginacao_o_ver_mais_vai_ao_menu(self) -> None:
        conversa = self._conversa(paginacao=False)
        conversa.turno(f"{MAIS}5", tipo="interactive")
        self.assertEqual(conversa.saida.enviadas[-1][2], OPCOES)


if __name__ == "__main__":
    unittest.main()
