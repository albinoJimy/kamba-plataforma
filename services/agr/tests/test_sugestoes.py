"""KAM-413: ate tres produtos para juntar ao carrinho, uma vez por carrinho, com a flag `KAMBA_SUGESTOES`.

As conversas correm no grafo inteiro, sobre o duplo do COM do `test_carrinho_de_varias_linhas`. O que se
sugere e de que loja, contra a base, esta em `db/tests_produtos/test_sugestoes.py`.
"""

from __future__ import annotations

import json
import unittest
from typing import Any
from unittest import mock

from kamba_agr import __main__ as principal
from kamba_agr.escolhas import Aberta, Opcao, aberta_de
from kamba_agr.moradas_de_entrega import MoradasPeloCom
from kamba_agr.saida import titulo_do_botao
from kamba_agr.tls.especificacoes import Pedido, Resposta
from kamba_agr.verticais.vendedor import ajuda, estado_da_venda, sugestoes
from kamba_agr.verticais.vendedor.apoio import Dependencias
from kamba_agr.verticais.vendedor.entrega import separar_a_morada
from kamba_agr.verticais.vendedor.fakes import BackendDeEnsaio, Produto
from kamba_agr.verticais.vendedor.textos import TEXTOS_DA_ENTREGA, TEXTOS_DA_SUGESTAO, TEXTOS_DAS_ESCOLHAS, TEXTOS_DO_CARRINHO
from test_carrinho_de_varias_linhas import ARROZ, CAMISA, O_MESMO, ComDaLoja, ComVariasLinhas
from test_carrinho_entre_turnos import Conversa
from test_dados_do_cliente import pelo_turno
from test_entrega_ao_domicilio import LEVANTAR, RECEBER, ComDasEntregas
from test_ficha_do_produto import Fichas

T = TEXTOS_DA_SUGESTAO["juntar"]
QUAL = TEXTOS_DAS_ESCOLHAS["qual_das_opcoes"]
CINTO, SAIA, LENCO = "cinto", "saia", "lenco"
LOJA = (
    Produto(CAMISA, "Camisa Azul", "fixo", 1_250_000, 7),
    Produto(ARROZ, "Saco Arroz", "fixo", 500_000, 3),
    Produto(CINTO, "Cinto Couro", "fixo", 700_000, 5),
    Produto(SAIA, "Saia Comprida", "a_partir_de", 900_000, 4),
    Produto(LENCO, "Lenço Seda", "fixo", 300_000, 9),
    Produto("com espaco", "Boina Larga", "fixo", 300_000, 9),
)


class ComOsNomes(ComDaLoja):
    """O COM que tambem diz o nome e o preco de cada artigo."""

    def transporte(self, url, cabecalhos, corpo, timeout) -> Any:
        resposta = super().transporte(url, cabecalhos, corpo, timeout)
        if url.endswith("/internal/offer-view") and resposta.estado == 200:
            p = next(p for p in LOJA if p.sku == corpo["sku"])
            resposta.corpo["valor"].update(nome=p.designacao, precoMinor=str(self.loja[p.sku]["preco"]), precoTipo=p.preco_tipo)
        return resposta


class ComOsNomesEAsEntregas(ComOsNomes, ComDasEntregas):
    pass


class Pesquisa(BackendDeEnsaio):
    """O IDX de duplo: sugere `sugere`, menos o que ja esta no carrinho."""

    def __init__(self, sugere: tuple[str, ...]) -> None:
        super().__init__(catalogo=LOJA)
        self.sugere, self.perguntas = sugere, []
        self.falha: BaseException | None = None

    def search_catalog(self, pedido: Pedido) -> Resposta:
        carrinho = pedido.args.filtros.get("sugestoes_para")
        if carrinho is None:
            return super().search_catalog(pedido)
        self.perguntas.append(json.loads(carrinho))
        if self.falha is not None:
            raise self.falha
        nomes = {p.sku: p for p in LOJA}
        achados = [nomes[s] for s in self.sugere if s not in self.perguntas[-1]]
        return Resposta(data={"candidatos": tuple(
            {"sku": p.sku, "nome": p.designacao, "preco_tipo": p.preco_tipo, "score": 1.0} for p in achados)})


class ComSugestoes(ComVariasLinhas):
    PORTAS = {"varias_linhas": True, "jornada": True, "tradutor": True, "sugestoes": True}

    def setUp(self) -> None:
        self.abrir()

    def abrir(self, *sugere: str, **portas: Any) -> None:
        self.com = (self.COM or ComOsNomes)(list(LOJA))
        self.idx = Pesquisa(sugere or (CINTO, SAIA, LENCO))
        self.ao_modelo: list[str] = []
        self.sem_leitura = False

        def modelo(texto: str, *_: Any) -> str:
            self.ao_modelo.append(texto)
            return "outro"

        self.conversa = Conversa(
            com=self.com,
            pesquisa=self.idx.search_catalog,
            **{"opcoes_abertas": self._no_ecra, "classificador": modelo, "fichas": Fichas(), **self.PORTAS, **portas},
        )

    def _no_ecra(self, _estado: Any) -> Any:
        """A ultima resposta **com opcoes**, como a `SQL_OPCOES_ABERTAS`: uma sem elas nao as tira do ecra."""
        saida = self.conversa.saida
        if self.sem_leitura:
            return None
        for enviada, lista in reversed(list(zip(saida.enviadas, saida.listas, strict=True))):
            botoes = [b if isinstance(b, str) else b["id"] for b in enviada[2]]
            if botoes or lista:
                return aberta_de([{"id": b, "titulo": titulo_do_botao(b)} for b in botoes], lista)
        return None

    def conversa_em_lote(self, *textos: str) -> dict[str, Any]:
        """Varias mensagens a menos de 1,5 s, que correm num turno so, como em producao."""
        self.vezes = getattr(self, "vezes", 0) + 1
        return pelo_turno(self.conversa, f"m{self.vezes}", textos, dados=None, morada=separar_a_morada)

    def escreve_lote(self, *textos: str) -> dict[str, Any]:
        antes = len(self.conversa.saida.enviadas)
        final = self.conversa_em_lote(*textos)
        self.assertEqual(len(self.conversa.saida.enviadas), antes + 1, final.get("avisos"))
        self.assertIsNone(final.get("handoff"))
        return final

    def comprar(self) -> dict[str, Any]:
        return self.diz("quero comprar uma camisa azul")

    @property
    def seguir(self) -> str:
        return next(i for i in self.lista if i.startswith("cart:seguir:"))

    def confirma_se(self) -> None:
        """O carrinho a frente, pronto a confirmar e sem sugestao nenhuma."""
        self.assertNotIn(T, self.texto)
        self.assertIn("Total:", self.texto)
        self.assertEqual(self.resumo()[0], "Confirmar")


class TestASugestao(ComSugestoes):
    def test_a_lista_com_o_preco_e_nao_obrigado_no_fim(self) -> None:
        final = self.comprar()
        self.assertEqual(self.texto.splitlines()[1:], ["Camisa Azul - 1 unidade × 12 500 Kz", "Total: 12 500 Kz", *T.splitlines()])
        self.assertEqual(self.botoes, (), "uma mensagem nao leva lista e botoes")
        self.assertEqual(
            [(l["titulo"], l.get("descricao")) for l in self.conversa.saida.listas[-1]],
            [("Cinto Couro", "7 000 Kz"), ("Saia Comprida", "a partir de 9 000 Kz"), ("Lenço Seda", "3 000 Kz"), ("Não, obrigado", None)],
        )
        self.assertEqual(list(self.lista)[:3], ["opt:cinto", "opt:saia", "opt:lenco"])
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertEqual(self.idx.perguntas, [[CAMISA]])
        self.assertEqual(estado_da_venda.passo_do_turno(final, self.conversa.relogio()).estado, estado_da_venda.CARRINHO)

    def test_nao_obrigado_segue_e_nao_repete(self) -> None:
        self.comprar()
        final = self.toca(self.seguir)
        self.confirma_se()
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.diz("quero um saco arroz")
        self.confirma_se()
        self.assertEqual(len(self.idx.perguntas), 1)
        self.toca(self.botoes[0])
        self.assertEqual(len([p for p in self.com.pedidos if p["rota"] == "/internal/create-order"]), 1)

    def test_uma_por_carrinho_ainda_que_se_ignore(self) -> None:
        self.comprar()
        for frase in ("quero um saco arroz", "quero mais 2 camisa azul", "tira o arroz", "ver carrinho"):
            with self.subTest(frase=frase):
                self.diz(frase)
                self.confirma_se()
        self.assertEqual(len(self.idx.perguntas), 1)

    def test_depois_da_encomenda_o_carrinho_novo_volta_a_ter_uma(self) -> None:
        self.comprar()
        self.toca(self.seguir)
        self.toca(self.botoes[0])
        self.comprar()
        self.assertIn(T, self.texto)

    def test_tocar_numa_abre_o_produto_e_mantem_o_carrinho(self) -> None:
        self.comprar()
        final = self.toca("opt:cinto")
        self.assertIn("Cinto Couro", self.texto)
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertEqual(self.resumo(), ["Comprar", "Ver o carrinho"])
        voltar = self.botoes[1]
        # Comprar junta ao mesmo carrinho, sem outra sugestao.
        self.toca("art:comprar:cinto")
        final = self.toca("qty:cinto:2")
        self.assertEqual(self.linhas(final), {CAMISA: 1, CINTO: 2})
        self.confirma_se()
        # O «Ver o carrinho» de antes diz que o carrinho mudou, e mostra-o.
        self.toca(voltar)
        self.assertEqual(self.resumo()[0], "Confirmar")

    def test_ver_o_carrinho_a_partir_do_produto(self) -> None:
        self.comprar()
        self.toca("opt:saia")
        self.toca(self.botoes[1])
        self.confirma_se()

    def test_um_produto_que_nao_se_sugeriu_leva_outro_produto(self) -> None:
        self.comprar()
        self.toca(f"opt:{ARROZ}")
        self.assertEqual(self.resumo(), ["Comprar", "Outro produto"])

    def test_um_toque_numa_lista_antiga_mostra_o_carrinho_de_agora(self) -> None:
        self.comprar()
        antigo = self.seguir
        self.diz("quero um saco arroz")
        final = self.toca(antigo)
        self.confirma_se()
        self.assertNotIn(TEXTOS_DO_CARRINHO["lista_antiga"], self.texto)
        self.assertEqual(self.linhas(final), {CAMISA: 1, ARROZ: 1})

    def test_o_turno_repetido_da_a_mesma_resposta(self) -> None:
        self.diz("quero comprar uma camisa azul", wamid=O_MESMO)
        antes = (self.texto.split("\n", 1)[1], self.lista)  # a primeira linha e a apresentacao
        self.diz("quero comprar uma camisa azul", wamid=O_MESMO)
        self.assertEqual((self.texto, self.lista), antes)


class TestQuandoNaoSugere(ComSugestoes):
    def test_com_a_flag_desligada_nem_pergunta(self) -> None:
        for falta in ("sugestoes", "tradutor"):
            with self.subTest(falta=falta):
                self.abrir(**{falta: False})
                self.comprar()
                self.confirma_se()
                self.assertEqual(self.idx.perguntas, [])

    def test_uma_leitura_que_falha_ou_demora_da_a_resposta_de_sempre(self) -> None:
        self.idx.falha = RuntimeError("base em baixo")
        self.comprar()
        self.confirma_se()
        # A falha nao gasta a sugestao: fica para o artigo seguinte.
        self.idx.falha = None
        with mock.patch.object(ajuda, "PRAZO_DA_AJUDA_S", -1.0):
            self.diz("quero um saco arroz")
        self.confirma_se()

    def test_a_falha_fica_para_o_artigo_seguinte(self) -> None:
        self.idx.falha = RuntimeError("base em baixo")
        self.comprar()
        self.idx.falha = None
        self.diz("quero um saco arroz")
        self.assertIn(T, self.texto)
        self.assertEqual(self.idx.perguntas[-1], [ARROZ, CAMISA])

    def test_o_que_esgotou_ou_nao_cabe_num_id_fica_de_fora(self) -> None:
        self.abrir(CINTO, "com espaco", SAIA)
        self.com.loja[CINTO]["livre"] = 0
        self.comprar()
        self.assertEqual(list(self.lista)[:-1], ["opt:saia"])

    def test_sem_nada_a_sugerir_e_a_resposta_de_sempre(self) -> None:
        self.abrir("com espaco")
        self.comprar()
        self.confirma_se()

    def test_uma_recusa_ou_uma_alteracao_nao_levam_sugestao(self) -> None:
        self.diz("quero comprar 50 camisa azul")
        self.assertNotIn(T, self.texto)
        self.assertEqual(self.idx.perguntas, [])
        self.idx.falha = RuntimeError("base em baixo")
        self.comprar()
        self.idx.falha = None
        for frase in ("2 unidades", "ver carrinho", "mais 1"):
            with self.subTest(frase=frase):
                self.diz(frase)
                self.confirma_se()

    def test_um_carrinho_guardado_que_volta_nao_leva_sugestao(self) -> None:
        from kamba_agr.verticais.vendedor.guardado import _como_carrinho

        linha = mock.Mock(sku=CAMISA, nome="Camisa Azul", preco_tipo="fixo", preco_minor=1, qty=1)
        deps = mock.Mock(relogio=lambda: 0.0, ttl_do_carrinho_s=10)
        lido = mock.Mock(linhas=(linha,), apagadas=0, guardado_id="g", total_minor=1)
        self.assertTrue(_como_carrinho(deps, {"turn_id": "t"}, lido)["sugestao"])


class TestRespostaEscrita(ComSugestoes):
    def test_um_nao_segue_com_o_carrinho_que_se_tem(self) -> None:
        for frase in (
            "não", "Não, obrigado", "não quero", "não quero nada", "nenhum", "nenhuma dessas", "agora não", "deixa estar",
            "nada", "só isso", "mais nada", "continuar", "obrigada", "quero continuar com o pedido",
            "não quero esse", "não quero este", "não quero juntar mais nada", "não quero mais", "não quero outros produtos",
            "não quero mais sugestões", "eu não quero", "esse não", "não gostei", "nada mais", "só isso mesmo", "é isso",
            "não, só isso", "não, é só", "nenhum, confirma", "não, confirma", "deixa estar, confirma", "tira esses",
            "esquece isso", "quero pagar", "quero finalizar", "não quero confirma", "não quero, só a camisa",
        ):
            for sem_leitura in (False, True):
                with self.subTest(frase=frase, sem_leitura=sem_leitura):
                    self.abrir()
                    self.comprar()
                    self.sem_leitura = sem_leitura
                    final = self.diz(frase)
                    self.assertEqual(self.linhas(final), {CAMISA: 1})
                    self.confirma_se()
                    self.assertEqual(self.ao_modelo, [])

    def test_uma_recusa_que_nomeia_o_sugerido_nao_mexe_no_carrinho(self) -> None:
        for frase in ("não quero o cinto", "não quero a saia comprida", "não quero o lenço nem o cinto"):
            with self.subTest(frase=frase):
                self.abrir()
                self.comprar()
                self.assertEqual(self.linhas(self.diz(frase)), {CAMISA: 1})
                self.confirma_se()

    def test_uma_recusa_que_nomeia_o_do_carrinho_tira_o(self) -> None:
        self.comprar()
        self.assertEqual(self.linhas(self.diz("não quero a camisa")), {})
        self.abrir()
        self.comprar()
        self.assertEqual(self.linhas(self.diz("não quero 2, quero 3")), {CAMISA: 3})

    def test_a_recusa_com_outro_pedido_trata_o_pedido_e_guarda_o_carrinho(self) -> None:
        for textos, no_texto, linhas in (
            (("não quero", "quero um saco arroz"), "Saco Arroz", {CAMISA: 1, ARROZ: 1}),
            (("não quero, quero 2 saco arroz",), "Saco Arroz", {CAMISA: 1, ARROZ: 2}),
            (("não quero", "quanto custa o saco arroz?"), "5 000 Kz", {CAMISA: 1}),
            (("não quero, quanto custa o saco arroz?",), "5 000 Kz", {CAMISA: 1}),
            (("deixa estar", "qual a morada?"), "Luanda", {CAMISA: 1}),
            (("não quero", "já paguei"), "número do pedido", {CAMISA: 1}),
            (("não quero o cinto, quero a saia",), "Saia Comprida", {CAMISA: 1}),
            (("não quero", "2"), "2 unidades", {CAMISA: 2}),
            (("não quero", "tira a camisa"), "vazio", {}),
            (("não quero", "cancela tudo"), "esvaziei", {}),
        ):
            with self.subTest(textos=textos):
                self.abrir()
                self.comprar()
                final = self.escreve_lote(*textos)
                self.assertIn(no_texto, self.texto)
                self.assertEqual(self.linhas(dict(final, cart=final.get("cart"))), linhas)

    def test_a_recusa_com_um_colega_pede_o_colega(self) -> None:
        for textos in (("não quero", "quero falar com um colega"), ("não quero, quero falar com um colega",)):
            with self.subTest(textos=textos):
                self.abrir()
                self.comprar()
                final = self.conversa_em_lote(*textos)
                self.assertEqual(final["intent"], "humano")
                self.assertTrue(final["handoff"])
                self.assertEqual(self.linhas(final), {CAMISA: 1})

    def test_as_recusas_ficam_no_estado_por_indice_e_sem_texto(self) -> None:
        self.comprar()
        final = self.escreve_lote("não quero, quanto custa o saco arroz?")
        self.assertEqual([tuple(r) for r in final["escolha_do_turno"]["recusas"]], [(0, 0)])
        self.assertNotIn("quero", str(final["escolha_do_turno"]))
        self.assertIsNone(self.diz("ver carrinho")["escolha_do_turno"])

    def test_com_um_sugerido_aberto_a_recusa_volta_ao_carrinho(self) -> None:
        for toques in (("opt:cinto",), ("opt:cinto", "art:comprar:cinto")):
            for frase in ("não quero", "deixa estar", "não", "não quero esse", "não quero o cinto"):
                with self.subTest(toques=toques, frase=frase):
                    self.abrir()
                    self.comprar()
                    for toque in toques:
                        self.toca(toque)
                    self.assertEqual(self.linhas(self.diz(frase)), {CAMISA: 1})
                    self.confirma_se()

    def test_com_o_carrinho_largado_a_lista_ja_nao_responde(self) -> None:
        for largar in ("cancela", "tira a camisa"):
            for frase in ("sim", "ok", "não"):
                with self.subTest(largar=largar, frase=frase):
                    self.abrir()
                    self.comprar()
                    self.diz(largar)
                    self.diz(frase)
                    self.assertNotIn(QUAL, self.texto)
                    self.assertNotIn(TEXTOS_DO_CARRINHO["lista_antiga"], self.texto)

    def test_varios_de_uma_vez_pergunta_por_qual_e_nao_muda_a_quantidade(self) -> None:
        for frase in ("quero os três", "os dois", "quero 2 desses", "todos", "quero esses"):
            with self.subTest(frase=frase):
                self.abrir()
                self.comprar()
                final = self.diz(frase)
                self.assertIn(QUAL, self.texto)
                self.assertEqual(self.linhas(final), {CAMISA: 1})

    def test_cancelar_continua_a_cancelar(self) -> None:
        for frase in ("cancelar", "já não quero", "cancela tudo", "esvazia o carrinho"):
            with self.subTest(frase=frase):
                self.abrir()
                self.comprar()
                self.assertIsNone(self.diz(frase)["cart"])

    def test_confirmar_escrito_mostra_o_carrinho_e_nao_cria_nada(self) -> None:
        self.comprar()
        self.diz("confirmar")
        self.confirma_se()
        self.assertEqual([p for p in self.com.pedidos if p["rota"] == "/internal/create-order"], [])

    def test_o_nome_ou_a_posicao_abre_o_produto(self) -> None:
        for frase, nome in (("Saia Comprida", "Saia Comprida"), ("o segundo", "Saia Comprida"), ("a saia", "Saia Comprida"), ("o último", "Lenço Seda")):
            with self.subTest(frase=frase):
                self.abrir()
                self.comprar()
                final = self.diz(frase)
                self.assertIn(nome, self.texto)
                self.assertEqual(self.resumo(), ["Comprar", "Ver o carrinho"])
                self.assertEqual(self.linhas(final), {CAMISA: 1})

    def test_um_sim_abre_a_unica_e_com_varias_pergunta_qual(self) -> None:
        self.abrir(SAIA)
        self.comprar()
        self.diz("sim")
        self.assertIn("Saia Comprida", self.texto)
        self.abrir()
        self.comprar()
        ids = list(self.lista)
        final = self.diz("sim, quero")
        self.assertIn(QUAL, self.texto)
        self.assertEqual(list(self.lista), ids)
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.diz("não")
        self.confirma_se()

    def test_a_lista_repetida_leva_o_preco_e_o_stock_de_agora(self) -> None:
        self.comprar()
        self.com.loja[CINTO]["preco"] = 800_000
        self.diz("sim")
        self.assertIn("8 000 Kz", self.texto)
        self.assertNotIn("7 000 Kz", str((self.texto, self.conversa.saida.listas[-1])))
        self.assertEqual(self.conversa.saida.listas[-1][-1]["titulo"], "Não, obrigado")

    def test_um_numero_e_a_quantidade_do_que_entrou(self) -> None:
        self.comprar()
        self.assertEqual(self.linhas(self.diz("3")), {CAMISA: 3})

    def test_um_nao_que_ja_nao_responde_a_sugestao_vale_o_de_sempre(self) -> None:
        self.comprar()
        self.toca(self.seguir)
        self.assertIsNone(self.diz("não quero")["cart"])

    def test_o_desempate_do_modelo_tambem_a_ve(self) -> None:
        aberta = Aberta((Opcao("opt:a", "A"), Opcao("cart:seguir:c", "Não, obrigado")), True)
        self.assertEqual(len(aberta.para_o_modelo), 2)


class TestComAEntrega(ComSugestoes):
    """KAM-395: a pergunta «levantar ou receber?» vem depois da sugestao, e nao se perde."""

    COM = ComOsNomesEAsEntregas
    PORTAS = {**ComSugestoes.PORTAS, "entrega": True}

    def abrir(self, *sugere: str, **portas: Any) -> None:
        class Porta:
            """A ligada em producao, sobre o COM do ensaio, que ainda nao existe aqui."""

            def __getattr__(_self, nome: str) -> Any:
                return getattr(MoradasPeloCom(self.com.cliente()), nome)

        super().abrir(*sugere, **{"moradas": Porta(), **portas})

    def gravado(self) -> str:
        c = self.conversa
        return repr([(p.checkpoint, p.metadata, p.pending_writes) for p in c.grafo.checkpointer.list(c.config)])

    def test_a_morada_escrita_a_sugestao_e_lida_e_nao_fica_na_conversa(self) -> None:
        for textos in (("Bairro Cassenda, rua 21 de Janeiro, casa 12",), ("não quero", "Bairro Cassenda, rua 21 de Janeiro, casa 12")):
            with self.subTest(textos=textos):
                self.abrir()
                self.comprar()
                final = self.escreve_lote(*textos)
                self.assertEqual(self.ao_modelo, [])
                self.assertNotIn("21 de Janeiro", self.gravado())
                self.assertEqual(self.linhas(final), {CAMISA: 1})
                self.assertNotIn(T, self.texto)

    def test_a_zona_escrita_a_sugestao_escolhe_a_zona(self) -> None:
        self.comprar()
        final = self.escreve_lote("moro na Maianga")
        self.assertEqual(final["cart"]["entrega"]["modo"], "entrega")
        self.assertEqual(self.ao_modelo, [])

    def test_o_nome_de_um_sugerido_nao_e_um_bairro(self) -> None:
        for frase in ("Saia Comprida", "a saia", "o segundo", "não quero a saia", "não"):
            with self.subTest(frase=frase):
                self.abrir()
                self.comprar()
                final = self.escreve_lote(frase)
                self.assertIsNone(final["cart"]["entrega"].get("modo"))
                self.assertIn(TEXTOS_DA_ENTREGA["qual_modalidade"] if frase.startswith("não") else "Saia Comprida", self.texto)

    def test_nao_obrigado_pergunta_como_se_recebe(self) -> None:
        self.comprar()
        self.assertIn(T, self.texto)
        self.assertNotIn(TEXTOS_DA_ENTREGA["qual_modalidade"], self.texto)
        self.toca(self.seguir)
        self.assertIn(TEXTOS_DA_ENTREGA["qual_modalidade"], self.texto)
        self.toca(LEVANTAR)
        self.assertEqual(self.resumo()[0], "Confirmar")

    def test_depois_de_escolher_como_se_recebe_ja_nao_ha_sugestao(self) -> None:
        self.comprar()
        self.toca(LEVANTAR)
        self.assertEqual(self.resumo()[0], "Confirmar")
        self.diz("quero um saco arroz")
        self.confirma_se()


    def test_com_a_zona_escolhida_o_nome_de_um_sugerido_nao_e_a_morada(self) -> None:
        for frase in ("a saia", "Saia Comprida", "o segundo"):
            with self.subTest(frase=frase):
                self.abrir()
                self.idx.falha = RuntimeError("base em baixo")
                self.comprar()
                self.idx.falha = None
                self.toca(RECEBER)
                self.toca(next(i for i in self.lista or self.botoes if i.startswith("zona:")))
                self.diz("quero um saco arroz")
                self.assertIn(T, self.texto)
                self.escreve_lote(frase)
                self.assertIn("Saia Comprida", self.texto)
                self.assertEqual(self.resumo(), ["Comprar", "Ver o carrinho"])


class TestFlag(unittest.TestCase):
    def test_so_ligada_com_os_filtros(self) -> None:
        for ambiente, ligada in (
            ({}, False),
            ({"KAMBA_SUGESTOES": "ligada"}, False),
            ({"KAMBA_SUGESTOES": "1", "KAMBA_FILTROS_DA_PESQUISA": "ligada"}, False),
            ({"KAMBA_SUGESTOES": "ligada", "KAMBA_FILTROS_DA_PESQUISA": "ligada"}, True),
        ):
            with self.subTest(ambiente=ambiente), mock.patch.dict("os.environ", ambiente, clear=True):
                self.assertEqual(principal.sugestoes_ligadas(), ligada)

    def test_so_vale_com_a_jornada_o_tradutor_e_as_varias_linhas(self) -> None:
        todas = {"jornada": True, "tradutor": True, "varias_linhas": True}
        self.assertTrue(Dependencias(tools=None, saida=None, sugestoes=True, **todas).sugestoes)
        for falta in todas:
            with self.subTest(falta=falta):
                self.assertFalse(Dependencias(tools=None, saida=None, sugestoes=True, **{**todas, falta: False}).sugestoes)


if __name__ == "__main__":
    unittest.main()
