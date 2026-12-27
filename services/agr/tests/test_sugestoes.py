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
from kamba_agr.saida import titulo_do_botao
from kamba_agr.tls.especificacoes import Pedido, Resposta
from kamba_agr.verticais.vendedor import ajuda, estado_da_venda, sugestoes
from kamba_agr.verticais.vendedor.apoio import Dependencias
from kamba_agr.verticais.vendedor.fakes import BackendDeEnsaio, Produto
from kamba_agr.verticais.vendedor.textos import TEXTOS_DA_ENTREGA, TEXTOS_DA_SUGESTAO, TEXTOS_DAS_ESCOLHAS, TEXTOS_DO_CARRINHO
from test_carrinho_de_varias_linhas import ARROZ, CAMISA, O_MESMO, ComDaLoja, ComVariasLinhas
from test_carrinho_entre_turnos import Conversa
from test_entrega_ao_domicilio import LEVANTAR, ComDasEntregas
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
            resposta.corpo["valor"].update(nome=p.designacao, precoMinor=str(p.preco_minor), precoTipo=p.preco_tipo)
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
        saida = self.conversa.saida
        if self.sem_leitura or not saida.enviadas:
            return None
        botoes = [b if isinstance(b, str) else b["id"] for b in saida.enviadas[-1][2]]
        return aberta_de([{"id": b, "titulo": titulo_do_botao(b)} for b in botoes], saida.listas[-1])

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
        for frase in ("quero um saco arroz", "quero 2 camisa azul", "tira o arroz", "ver carrinho"):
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

    def test_cancelar_continua_a_cancelar(self) -> None:
        for frase in ("cancelar", "já não quero", "cancela tudo"):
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
        self.assertEqual((self.texto, list(self.lista)), (QUAL, ids))
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.diz("não")
        self.confirma_se()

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

    def test_nao_quero_e_outro_pedido_no_mesmo_lote_nao_larga_o_carrinho(self) -> None:
        mensagens = [{"role": "user", "content": t, "id": str(n)} for n, t in enumerate(("não quero", "quero um saco arroz"))]
        aberta = Aberta((Opcao("opt:saia", "Saia"), Opcao("cart:seguir:c1", "Não, obrigado")), True)
        estado = {"messages": mensagens, "mensagens_do_turno": ["0", "1"], "input_kind": "text"}
        self.assertEqual(sugestoes.o_que_a_resposta_escolhe(estado, aberta), ())
        self.assertEqual(sugestoes.recusou_e_pediu_mais(estado, aberta).id, "cart:seguir:c1")
        mensagens[0]["content"] = "cancela tudo"
        self.assertIsNone(sugestoes.recusou_e_pediu_mais(estado, aberta))


class TestComAEntrega(ComSugestoes):
    """KAM-395: a pergunta «levantar ou receber?» vem depois da sugestao, e nao se perde."""

    COM = ComOsNomesEAsEntregas
    PORTAS = {**ComSugestoes.PORTAS, "entrega": True, "moradas": object()}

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
