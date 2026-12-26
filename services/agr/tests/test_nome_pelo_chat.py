"""KAM-303: o dono muda o nome de um artigo pelo chat, no rascunho e depois de publicado.

Escolhas da coordenacao de 2026-12-05 (reversiveis): o dono escreve «nome: ...»
(escolha 1, B), e o nome de um publicado muda no Registo pelo caminho do COM do
KAM-202, com o screening antes de escrever (escolha 2, via b).

* o prefixo, com as variacoes reais, e os textos que **nao** sao um nome novo;
  sempre com a referencia `PRD-…`: sem ela, «NOME: …» e a edicao do nome da
  marca no social (KAM-121), e continua a ser (achado 1 da revisao);
* o rascunho de ponta a ponta pela vertical do dono: o pipeline do KAM-049 com
  o screening e a completude outra vez, o resumo novo e o botao novo;
* o publicado: o screening permite, recusa, fica a espera de um humano, nao
  responde; a base tira o produto do catalogo; o preco do painel nao se desfaz;
* o aviso do KAM-301 com o caminho, e o nome novo que tambem nao sai;
* o botao de publicar antigo nao desfaz o nome (a guarda da recuperacao), e um
  Registo atrasado continua a receber o nome confirmado (achado 2);
* o que corre hoje continua a correr: as respostas, os ecos e o estado;
* um contacto que nao e o dono nao alcanca o caminho.

Os nomes recusados sao os do `test_nome_na_saida` (escritos a mao, nao tirados
da guarda). A recusa do screening e a do duplo do KAM-049: «cerveja» da `alcool`.
"""

from __future__ import annotations

import asyncio
import re
import unittest
from typing import Any

from test_catalogo_dono import A, B, Mundo, _ate_ao_rascunho, jpeg
from test_nome_na_saida import RECUSADO
from test_vendedor import PERSONA, estado_de

from kamba_core.catalogo import estados
from kamba_core.catalogo.pipeline import OfertaNoRegisto
from kamba_core.catalogo.screening import ResultadoDoScreen

from kamba_agr.catalogo import regras
from kamba_agr.tls.erros import NOT_FOUND
from kamba_agr.tls.especificacoes import ErroDeBackend
from kamba_agr.tls.registo_com import ROTA_DA_OFERTA, RegistoPeloCom, oferta_do_corpo
from kamba_agr.verticais.dono import catalogo as conversa
from kamba_agr.verticais.dono import social
from kamba_agr.verticais.vendedor import build_graph as grafo_do_vendedor
from kamba_agr.verticais.vendedor import nos as nos_do_vendedor

#: Um contacto do mesmo tenant que nao e o dono.
OUTRO_CONTACTO = "66666666-6666-4666-8666-666666666666"


def _nome(m: Mundo, ingestao: str) -> str:
    linha = m.repo.ler(A, ingestao)
    assert linha is not None
    return str(linha.campos["nome"].valor)


class TestOPrefixo(unittest.TestCase):
    """A escolha 1: «nome: ...», com as variacoes que um dono escreve."""

    def _lido(self, texto: str) -> str | None:
        return regras.nome_novo_no_texto(texto)

    def test_as_variacoes_reais_leem_o_nome(self) -> None:
        casos = {
            "nome: Camisa de linho": "Camisa de linho",
            "Nome: Camisa de linho": "Camisa de linho",
            "NOME: Camisa de linho": "Camisa de linho",
            "nome : Camisa de linho": "Camisa de linho",
            "Nome : Sumo de maçã": "Sumo de maçã",
            "nome:Camisa": "Camisa",
            "  nome:   Camisa   azul  ": "Camisa azul",
            "PRD-ABCDEFGH nome: Camisa": "Camisa",
            "nome: Camisa PRD-ABCDEFGH": "Camisa",
            "prd-abcdefgh\nNome : Camisa azul": "Camisa azul",
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                self.assertEqual(self._lido(texto), esperado)

    def test_o_que_nao_e_um_nome_novo_nao_se_le(self) -> None:
        for texto in (
            "o nome do produto é bom?",
            "o nome do produto e bom?",
            "qual e o nome?",
            "nome do produto: camisa",
            "nomes: camisa",
            "meu nome: Ana",
            "Camisa polo",
            "entrega em Luanda",
            "45k",
            "quantos produtos tenho?",
            "nome",
        ):
            with self.subTest(texto=texto):
                self.assertIsNone(self._lido(texto))

    def test_o_prefixo_sem_nome_le_se_vazio(self) -> None:
        # Sem nome depois do prefixo (so caracteres que a limpeza do KAM-049
        # tira, ou nada): `""`, e a vertical pede o nome, em vez de o apagar.
        self.assertEqual(regras.ler_nome_novo("nome: \u200b\u202e"), "")
        # Achado 5: os dois pontos do fim contam (o `referencia_no_texto` tira-os).
        self.assertEqual(self._lido("PRD-ABCDEFGH nome:"), "")
        self.assertEqual(self._lido("PRD-ABCDEFGH Nome :"), "")

    def test_um_nome_e_uma_linha(self) -> None:
        # Achado 4: as linhas seguintes nao entram no nome; pede-se outra vez.
        for texto in (
            "PRD-ABCDEFGH nome: Camisa azul\npreco: 15 mil",
            "PRD-ABCDEFGH\nNome : Camisa\nazul",
        ):
            with self.subTest(texto=texto):
                self.assertEqual(self._lido(texto), "")

    def test_so_com_a_referencia_o_nome_vai_ao_catalogo(self) -> None:
        self.assertTrue(conversa.e_do_catalogo({}, "PRD-ABCDEFGH nome: Camisa"))
        self.assertTrue(conversa.e_do_catalogo({}, "Nome : Camisa PRD-ABCDEFGH"))
        self.assertFalse(conversa.e_do_catalogo({}, "o nome do produto é bom?"))
        # Achado 1: sem referencia, «NOME: …» e a edicao do nome da marca (KAM-121).
        for texto in ("nome: Camisa", "NOME: Casa Bela Modas"):
            with self.subTest(texto=texto):
                self.assertFalse(conversa.e_do_catalogo({}, texto))
                self.assertTrue(social.e_comando_social({}, texto))
                self.assertEqual(social.edicao(texto), ("nome", texto.split(":", 1)[1].strip()))

    def test_os_textos_novos_nao_levam_digitos(self) -> None:
        for nome in (
            "MSG_NOME_NAO_SAI", "MSG_COMO_MUDAR_O_NOME", "MSG_NOME_VAZIO", "MSG_NOME_SEM_REFERENCIA",
            "MSG_NOME_POR_AGORA_NAO", "MSG_NOME_MUDADO", "MSG_NOME_FORA_DO_CATALOGO", "MSG_NOME_RECUSADO",
            "MSG_NOME_EM_REVISAO", "MSG_NOME_POR_CONFIRMAR", "MSG_NOME_FORA_DO_PUBLICADO",
        ):
            with self.subTest(nome=nome):
                self.assertIsNone(re.search(r"\d", getattr(conversa, nome)))


class _ComOMundo(unittest.TestCase):
    def _diz(self, texto: str, frase: str) -> None:
        """A resposta e so esta frase (depois da apresentacao, quando a ha)."""
        self.assertTrue(texto == frase or texto.endswith("\n" + frase), (texto, frase))

    def _publicacao_por_acabar(self) -> tuple[str, str, str]:
        """Publicado na ingestao, e nao no Registo: a primeira publicacao no COM falhou.

        E o unico caso em que o botao de publicar antigo chega ao `confirmar`: o
        toque que correu bem fica na idempotencia da ToolLayer, e o seguinte
        devolve-o sem executar.
        """
        real = self.m.registo.publicar
        falhas = [1]

        def publicar(*a: Any, **k: Any) -> None:
            if falhas:
                falhas.pop()
                raise RuntimeError("registo em baixo")
            real(*a, **k)

        self.m.registo.publicar = publicar  # type: ignore[method-assign]
        ingestao, _texto, botoes = self._ate_ao_resumo()
        _f, texto, _ = self.m.turno(botao=botoes[0])
        self.assertNotIn(conversa.MSG_PUBLICADO, texto)
        linha = self.m.repo.ler(A, ingestao)
        assert linha is not None and linha.sku
        self.assertEqual(linha.estado, estados.PUBLICADA)
        self.assertEqual(self._oferta(linha.sku).estado, "rascunho")
        return ingestao, linha.sku, botoes[0]

    def _publicado_sem_resposta(self) -> tuple[str, str, str]:
        """Publicado na ingestao e no Registo, mas o toque nao teve resposta.

        O `publicar` do COM grava e a resposta perde-se: a ToolLayer nao guarda
        o resultado, e o toque seguinte no mesmo botao chega a recuperacao do
        `confirmar` com a oferta ja `publicado`.
        """
        real = self.m.registo.publicar
        falhas = [1]

        def publicar(*a: Any, **k: Any) -> None:
            real(*a, **k)
            if falhas:
                falhas.pop()
                raise RuntimeError("resposta perdida")

        self.m.registo.publicar = publicar  # type: ignore[method-assign]
        ingestao, _texto, botoes = self._ate_ao_resumo()
        _f, texto, _ = self.m.turno(botao=botoes[0])
        self.assertNotIn(conversa.MSG_PUBLICADO, texto)
        linha = self.m.repo.ler(A, ingestao)
        assert linha is not None and linha.sku
        self.assertEqual(linha.estado, estados.PUBLICADA)
        self.assertEqual(self._oferta(linha.sku).estado, "publicado")
        return ingestao, linha.sku, botoes[0]

    def setUp(self) -> None:
        self.m = Mundo(medias={"m1": jpeg(b"P1"), "m2": jpeg(b"P2")})
        self.addCleanup(self.m.fechar)

    def _ate_ao_resumo(self, media: str = "m1") -> tuple[str, str, tuple]:
        """O rascunho de ponta a ponta pelo grafo, como o dono o faz (KAM-119)."""
        ingestao = self.m.invocar("create_product_draft", {"media_id": media}).data["ingestao"]
        self.m.turno("e fixo")
        _f, _t, botoes = self.m.turno("12 mil")
        self.m.turno(botao=botoes[0])
        self.m.turno("garantido")
        _f, _t, botoes = self.m.turno("5")
        self.m.turno(botao=botoes[0])
        _f, texto, botoes = self.m.turno("entrega em Luanda")
        self.assertIn(conversa.MSG_RESUMO, texto)
        return ingestao, texto, botoes

    def _publicado(self) -> tuple[str, str, str]:
        """`(ingestao, sku, botao de publicar)` de um produto publicado pelo grafo."""
        ingestao, _texto, botoes = self._ate_ao_resumo()
        _f, texto, _ = self.m.turno(botao=botoes[0])
        self.assertIn(conversa.MSG_PUBLICADO, texto)
        linha = self.m.repo.ler(A, ingestao)
        assert linha is not None and linha.sku
        self.assertEqual(linha.estado, estados.PUBLICADA)
        return ingestao, linha.sku, botoes[0]

    def _oferta(self, sku: str) -> OfertaNoRegisto:
        oferta = self.m.registo.ofertas[(A, sku)]
        return oferta


class TestNoRascunho(_ComOMundo):
    """Criterio 1: com o rascunho gravado, o nome muda pelo chat, de ponta a ponta."""

    def test_o_nome_novo_reescreve_o_rascunho_e_volta_o_resumo_com_botao_novo(self) -> None:
        ingestao, _texto, antigos = self._ate_ao_resumo()
        pedidos_antes = len(self.m.screening.pedidos)
        final, texto, botoes = self.m.turno(f"{regras.referencia_do_produto(ingestao)} Nome : Camisa de linho")
        self.assertEqual(final["intent"], "catalogo")
        self.assertIn(conversa.MSG_RESUMO, texto)
        self.assertIn("Camisa de linho", texto)
        self.assertEqual(len(botoes), 1)
        self.assertTrue(botoes[0].startswith("confirm:"))
        self.assertNotEqual(botoes, antigos)
        self.assertEqual(_nome(self.m, ingestao), "Camisa de linho")
        # O screening correu outra vez sobre o nome novo, e o Registo recebeu o rascunho.
        self.assertGreater(len(self.m.screening.pedidos), pedidos_antes)
        self.assertIn("Camisa de linho", self.m.screening.pedidos[-1][3])
        self.assertEqual(self.m.registo.rascunhos[-1][2]["nome"].valor, "Camisa de linho")
        # O botao antigo ja nao publica; o novo publica o nome novo.
        _f, texto, _ = self.m.turno(botao=antigos[0])
        self.assertIn(conversa.MSG_RESUMO_DESACTUALIZADO, texto)
        _f, texto, _ = self.m.turno(botao=botoes[0])
        self.assertIn(conversa.MSG_PUBLICADO, texto)
        sku = self.m.registo.publicados[-1][1]
        self.assertEqual((self._oferta(sku).nome, self._oferta(sku).estado), ("Camisa de linho", "publicado"))

    def test_o_nome_recusado_pelo_screening_bloqueia_o_rascunho(self) -> None:
        ingestao, _texto, _b = self._ate_ao_resumo()
        self.m.screening.decisao_forcada = ResultadoDoScreen("bloqueada", ("alcool",), "1.0.0+m.2", 1.0)
        _f, texto, botoes = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho")
        self.assertIn(conversa.MSG_CATEGORIA_RECUSADA, texto)
        self.assertEqual(botoes, ())
        self.assertEqual(self.m.repo.ler(A, ingestao).estado, estados.BLOQUEADA_CATEGORIA)  # type: ignore[union-attr]
        self.assertEqual(self.m.registo.publicados, [])

    def test_sem_referencia_e_o_nome_da_marca_e_com_ela_nao_mistura(self) -> None:
        a = self.m.invocar("create_product_draft", {"media_id": "m1"}).data["ingestao"]
        _ate_ao_rascunho(self.m, a)
        b = self.m.invocar("create_product_draft", {"media_id": "m2"}).data["ingestao"]
        _ate_ao_rascunho(self.m, b)
        nome_de_a, nome_de_b = _nome(self.m, a), _nome(self.m, b)
        rascunhos = len(self.m.registo.rascunhos)
        # Achado 1: com rascunhos a espera, «NOME: …» continua a ir ao social.
        final, _texto, _ = self.m.turno("NOME: Casa Bela Modas")
        self.assertEqual(final["intent"], "social")
        self.assertEqual((_nome(self.m, a), _nome(self.m, b)), (nome_de_a, nome_de_b))
        self.assertEqual(len(self.m.registo.rascunhos), rascunhos)
        _f, texto, _ = self.m.turno(f"{regras.referencia_do_produto(b)} nome: Camisa de linho")
        self.assertIn(conversa.MSG_RESUMO, texto)
        self.assertEqual(_nome(self.m, b), "Camisa de linho")
        self.assertEqual(_nome(self.m, a), nome_de_a)

class TestOAvisoDoKam301(_ComOMundo):
    """Criterio 3: o aviso diz como mudar o nome, sem digitos; o nome novo que nao sai leva-o outra vez."""

    def test_o_aviso_leva_o_caminho_e_a_referencia(self) -> None:
        ingestao, _texto, _b = self._ate_ao_resumo()
        _f, texto, _ = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: {RECUSADO}")
        self.assertIn(conversa.MSG_REVER_NOME, texto)
        self.assertIn(conversa.MSG_COMO_MUDAR_O_NOME, texto)
        self.assertIn(regras.referencia_do_produto(ingestao), texto)
        # O caminho que o aviso descreve e o que funciona: a referencia, e «nome:».
        _f, texto, _ = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Sapatilha azul")
        self.assertNotIn(conversa.MSG_REVER_NOME, texto)
        self.assertEqual(_nome(self.m, ingestao), "Sapatilha azul")

    def test_a_mensagem_de_publicado_leva_a_referencia_quando_o_nome_nao_sai(self) -> None:
        ingestao, _texto, _b = self._ate_ao_resumo()
        _f, _t, botoes = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: {RECUSADO}")
        _f, texto, _ = self.m.turno(botao=botoes[0])
        self.assertIn(conversa.MSG_PUBLICADO, texto)
        self.assertIn(conversa.MSG_NOME_NAO_SAI, texto)
        self.assertIn(conversa.MSG_COMO_MUDAR_O_NOME, texto)
        self.assertIn(regras.referencia_do_produto(ingestao), texto)

    def test_a_mensagem_de_publicado_sem_aviso_quando_o_nome_sai(self) -> None:
        _ingestao, _texto, botoes = self._ate_ao_resumo()
        _f, texto, _ = self.m.turno(botao=botoes[0])
        self._diz(texto, conversa.MSG_PUBLICADO)


class TestNoPublicado(_ComOMundo):
    """Criterio 2: o publicado muda de nome no Registo, e so com o screening a permitir."""

    def test_o_nome_permitido_fica_publicado_e_a_ingestao_nao_muda(self) -> None:
        ingestao, sku, _botao = self._publicado()
        antes = _nome(self.m, ingestao)
        referencia = regras.referencia_do_produto(ingestao)
        final, texto, botoes = self.m.turno(f"{referencia} nome: Camisa de linho")
        self.assertEqual(final["intent"], "catalogo")
        self._diz(texto, conversa.MSG_NOME_MUDADO)
        self.assertEqual(botoes, ())
        self.assertEqual((self._oferta(sku).nome, self._oferta(sku).estado), ("Camisa de linho", "publicado"))
        # A entrada do screening e a da publicacao: o sku, a categoria do tenant, so o nome.
        self.assertEqual(self.m.screening.pedidos[-1], (A, sku, "", ("Camisa de linho",)))
        linha = self.m.repo.ler(A, ingestao)
        assert linha is not None
        self.assertEqual((linha.estado, _nome(self.m, ingestao)), (estados.PUBLICADA, antes))

    def test_num_publicado_sem_referencia_o_nome_nao_muda(self) -> None:
        _ingestao, sku, _botao = self._publicado()
        antes, rascunhos = self._oferta(sku), len(self.m.registo.rascunhos)
        final, _texto, _ = self.m.turno("nome: Camisa de linho")
        self.assertEqual(final["intent"], "social")
        self.assertEqual(len(self.m.registo.rascunhos), rascunhos)
        self.assertEqual(self._oferta(sku), antes)

    def test_o_nome_vazio_ou_de_varias_linhas_pede_outra_vez(self) -> None:
        ingestao, sku, _botao = self._publicado()
        antes, rascunhos = self._oferta(sku), len(self.m.registo.rascunhos)
        referencia = regras.referencia_do_produto(ingestao)
        for texto in (f"{referencia} nome:", f"{referencia} nome: Camisa azul\npreco: 15 mil"):
            with self.subTest(texto=texto):
                _f, resposta, _ = self.m.turno(texto)
                self._diz(resposta, conversa.MSG_NOME_VAZIO)
        self.assertEqual(len(self.m.registo.rascunhos), rascunhos)
        self.assertEqual(self._oferta(sku), antes)

    def test_uma_referencia_desconhecida_nao_muda_nada(self) -> None:
        _ingestao, sku, _botao = self._publicado()
        antes = self._oferta(sku)
        _f, texto, _ = self.m.turno("PRD-ABCDEFGH nome: Camisa de linho")
        self._diz(texto, conversa.MSG_REFERENCIA_DESCONHECIDA)
        self.assertEqual(self._oferta(sku), antes)

    def test_o_nome_que_o_screening_recusa_nao_se_escreve(self) -> None:
        ingestao, sku, _botao = self._publicado()
        antes, rascunhos = self._oferta(sku), len(self.m.registo.rascunhos)
        self.m.screening.decisao_forcada = ResultadoDoScreen("bloqueada", ("alcool",), "1.0.0+m.2", 1.0)
        _f, texto, _ = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho")
        self._diz(texto, conversa.MSG_NOME_RECUSADO)
        self.assertEqual(len(self.m.registo.rascunhos), rascunhos)
        self.assertEqual(self._oferta(sku), antes)
        self.assertEqual(self._oferta(sku).estado, "publicado")

    def test_a_condicional_a_espera_de_um_humano_nao_se_escreve(self) -> None:
        ingestao, sku, _botao = self._publicado()
        antes, rascunhos = self._oferta(sku), len(self.m.registo.rascunhos)
        self.m.screening.decisao_forcada = ResultadoDoScreen(
            "condicional", ("moda", "classificador_parcial"), "1.0.0+m.2", 0.0
        )
        _f, texto, _ = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho")
        self._diz(texto, conversa.MSG_NOME_EM_REVISAO)
        self.assertEqual(len(self.m.registo.rascunhos), rascunhos)
        self.assertEqual(self._oferta(sku), antes)

    def test_o_classificador_sem_resposta_nao_escreve_e_pede_para_repetir(self) -> None:
        ingestao, sku, _botao = self._publicado()
        antes, rascunhos = self._oferta(sku), len(self.m.registo.rascunhos)
        self.m.screening.decisao_forcada = ResultadoDoScreen(
            "condicional", ("moda", "classificador_indisponivel"), "1.0.0+m.2", 0.0
        )
        _f, texto, _ = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho")
        self._diz(texto, conversa.MSG_NOME_POR_CONFIRMAR)
        self.assertEqual(len(self.m.registo.rascunhos), rascunhos)
        self.assertEqual(self._oferta(sku), antes)

    def test_o_screening_em_baixo_nao_escreve(self) -> None:
        ingestao, sku, _botao = self._publicado()
        antes, rascunhos = self._oferta(sku), len(self.m.registo.rascunhos)
        self.m.screening.falhar = True
        _f, texto, _ = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho")
        self._diz(texto, conversa.MSG_NOME_POR_CONFIRMAR)
        self.assertEqual(len(self.m.registo.rascunhos), rascunhos)
        self.assertEqual(self._oferta(sku), antes)

    def test_a_base_tira_o_produto_do_catalogo_e_o_dono_sabe(self) -> None:
        ingestao, sku, _botao = self._publicado()
        self.m.registo.despublicar_nome_novo = True
        _f, texto, _ = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho")
        self._diz(texto, conversa.MSG_NOME_FORA_DO_CATALOGO)
        self.assertEqual((self._oferta(sku).nome, self._oferta(sku).estado), ("Camisa de linho", "rascunho"))

    def test_o_registo_que_nao_confirma_diz_por_confirmar(self) -> None:
        ingestao, sku, _botao = self._publicado()
        self.m.registo.falhar_rascunho = True
        _f, texto, _ = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho")
        self._diz(texto, conversa.MSG_NOME_POR_CONFIRMAR)
        self.assertNotEqual(self._oferta(sku).nome, "Camisa de linho")

    def test_o_preco_que_o_painel_mudou_nao_se_desfaz(self) -> None:
        ingestao, sku, _botao = self._publicado()
        antes = self._oferta(sku)
        self.assertEqual(antes.preco_minor, "1200000")
        # O painel mudou o preco do publicado (`alterarOferta`): a ingestao nao sabe.
        self.m.registo.ofertas[(A, sku)] = OfertaNoRegisto(
            antes.nome, antes.estado, antes.preco_tipo, "1500000", antes.stock_modo
        )
        self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho")
        enviado = self.m.registo.rascunhos[-1][2]
        self.assertEqual((enviado["nome"].valor, enviado["preco"].valor), ("Camisa de linho", "1500000"))
        self.assertEqual(self._oferta(sku).preco_minor, "1500000")

    def test_o_nome_novo_que_tambem_nao_sai_leva_o_mesmo_aviso(self) -> None:
        ingestao, sku, _botao = self._publicado()
        referencia = regras.referencia_do_produto(ingestao)
        _f, texto, _ = self.m.turno(f"{referencia} nome: {RECUSADO}")
        self.assertIn(conversa.MSG_NOME_MUDADO, texto)
        self.assertIn(conversa.MSG_NOME_NAO_SAI, texto)
        self.assertIn(conversa.MSG_COMO_MUDAR_O_NOME, texto)
        self.assertIn(referencia, texto)
        self.assertEqual(self._oferta(sku).nome, RECUSADO)
        # E o caminho repete-se: outro nome, sem aviso.
        _f, texto, _ = self.m.turno(f"{referencia} nome: Sapatilha azul")
        self._diz(texto, conversa.MSG_NOME_MUDADO)

    def test_o_mesmo_nome_outra_vez_e_seguro(self) -> None:
        ingestao, sku, _botao = self._publicado()
        referencia = regras.referencia_do_produto(ingestao)
        _f, texto, _ = self.m.turno(f"{referencia} nome: Camisa de linho")
        self._diz(texto, conversa.MSG_NOME_MUDADO)
        pedidos, rascunhos = len(self.m.screening.pedidos), len(self.m.registo.rascunhos)
        # Achado 6: a mesma mensagem outra vez nao repete o screening nem escreve,
        # mesmo com o screening em baixo.
        self.m.screening.falhar = True
        _f, texto, _ = self.m.turno(f"{referencia} nome: Camisa de linho")
        self._diz(texto, conversa.MSG_NOME_MUDADO)
        self.assertEqual((len(self.m.screening.pedidos), len(self.m.registo.rascunhos)), (pedidos, rascunhos))
        self.assertEqual((self._oferta(sku).nome, self._oferta(sku).estado), ("Camisa de linho", "publicado"))


class TestABotaoAntigoNaoDesfazONome(_ComOMundo):
    """A guarda da recuperacao do `confirmar`: o nome do Registo manda."""

    def test_o_botao_de_publicar_antigo_nao_reenvia_o_nome_da_ingestao(self) -> None:
        ingestao, sku, botao = self._publicado_sem_resposta()
        _f, texto, _ = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho")
        self._diz(texto, conversa.MSG_NOME_MUDADO)
        rascunhos = len(self.m.registo.rascunhos)
        _f, texto, _ = self.m.turno(botao=botao)
        self.assertIn(conversa.MSG_PUBLICADO, texto)
        # Sem a guarda, o rascunho reenviado levava o nome antigo da ingestao.
        self.assertEqual(len(self.m.registo.rascunhos), rascunhos)
        self.assertEqual((self._oferta(sku).nome, self._oferta(sku).estado), ("Camisa de linho", "publicado"))

    def test_num_produto_que_o_registo_nao_tem_publicado_o_nome_nao_muda(self) -> None:
        # Achado 2: a publicacao nao chegou ao Registo, e o nome nao muda la;
        # o botao antigo publica depois o nome que o dono confirmou.
        ingestao, sku, botao = self._publicacao_por_acabar()
        nome = _nome(self.m, ingestao)
        antes, rascunhos = self._oferta(sku), len(self.m.registo.rascunhos)
        pedidos = len(self.m.screening.pedidos)
        _f, texto, _ = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho")
        self._diz(texto, conversa.MSG_NOME_FORA_DO_PUBLICADO)
        self.assertEqual(self._oferta(sku), antes)
        self.assertEqual((len(self.m.registo.rascunhos), len(self.m.screening.pedidos)), (rascunhos, pedidos))
        _f, texto, _ = self.m.turno(botao=botao)
        self.assertIn(conversa.MSG_PUBLICADO, texto)
        self.assertEqual((self._oferta(sku).nome, self._oferta(sku).estado), (nome, "publicado"))

    def test_um_registo_atrasado_recebe_o_nome_que_o_dono_confirmou(self) -> None:
        # Achado 2: o nome novo do rascunho nao chegou ao Registo (o upsert do
        # `responder` falhou), e a primeira publicacao tambem nao. O toque
        # seguinte reenvia o nome confirmado, em vez de publicar o antigo.
        ingestao, _texto, _b = self._ate_ao_resumo()
        # O COM em baixo duas vezes: no rascunho do nome novo, e na publicacao.
        # O executor engole o `ErroDeBackend` do Registo, como o do COM real.
        real = self.m.registo.rascunho
        falhas = [1, 2]

        def rascunho(*a: Any, **k: Any) -> None:
            if falhas:
                falhas.pop()
                raise ErroDeBackend("UPSTREAM_DOWN", "registo em baixo")
            real(*a, **k)

        self.m.registo.rascunho = rascunho  # type: ignore[method-assign]
        _f, texto, botoes = self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho")
        self.assertIn("Camisa de linho", texto)
        self.assertEqual(len(botoes), 1)
        self.assertEqual(_nome(self.m, ingestao), "Camisa de linho")
        _f, texto, _ = self.m.turno(botao=botoes[0])
        self.assertNotIn(conversa.MSG_PUBLICADO, texto)
        linha = self.m.repo.ler(A, ingestao)
        assert linha is not None and linha.sku
        self.assertEqual(linha.estado, estados.PUBLICADA)
        self.assertNotEqual(self._oferta(linha.sku).nome, "Camisa de linho")
        self.assertEqual(self._oferta(linha.sku).estado, "rascunho")
        _f, texto, _ = self.m.turno(botao=botoes[0])
        self.assertIn(conversa.MSG_PUBLICADO, texto)
        self.assertEqual(
            (self._oferta(linha.sku).nome, self._oferta(linha.sku).estado), ("Camisa de linho", "publicado")
        )

    def test_sem_mudanca_de_nome_a_recuperacao_reenvia_como_antes(self) -> None:
        ingestao, sku, botao = self._publicacao_por_acabar()
        nome = _nome(self.m, ingestao)
        rascunhos = len(self.m.registo.rascunhos)
        _f, texto, _ = self.m.turno(botao=botao)
        self.assertIn(conversa.MSG_PUBLICADO, texto)
        self.assertEqual(len(self.m.registo.rascunhos), rascunhos + 1)
        self.assertEqual((self._oferta(sku).nome, self._oferta(sku).estado), (nome, "publicado"))

    def test_o_registo_que_nao_le_nao_recebe_o_nome_antigo(self) -> None:
        ingestao, sku, botao = self._publicado_sem_resposta()
        self.m.turno(f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho")
        self.assertEqual(self._oferta(sku).nome, "Camisa de linho")
        rascunhos = len(self.m.registo.rascunhos)
        self.m.registo.falhar_oferta = True
        _f, texto, _ = self.m.turno(botao=botao)
        self.assertNotIn(conversa.MSG_PUBLICADO, texto)
        self.assertEqual(len(self.m.registo.rascunhos), rascunhos)
        self.assertEqual(self._oferta(sku).nome, "Camisa de linho")


class TestOQueNaoMudaONome(_ComOMundo):
    """Criterio 4: um texto que nao e um nome novo corre como hoje, e o nome fica."""

    def test_uma_pergunta_sobre_o_nome_nao_o_muda(self) -> None:
        ingestao, _texto, _b = self._ate_ao_resumo()
        antes = _nome(self.m, ingestao)
        rascunhos = len(self.m.registo.rascunhos)
        self.m.turno("o nome do produto é bom?")
        self.assertEqual(_nome(self.m, ingestao), antes)
        self.assertEqual(len(self.m.registo.rascunhos), rascunhos)

    def test_a_resposta_a_uma_pergunta_em_aberto_nao_muda_o_nome(self) -> None:
        ingestao = self.m.invocar("create_product_draft", {"media_id": "m1"}).data["ingestao"]
        antes = _nome(self.m, ingestao)
        self.m.turno("e fixo")
        self.assertEqual(self.m.repo.ler(A, ingestao).campos["preco_tipo"].valor, "fixo")  # type: ignore[union-attr]
        self.assertEqual(_nome(self.m, ingestao), antes)

    def test_o_eco_do_preco_e_do_stock_correm_como_hoje(self) -> None:
        ingestao = self.m.invocar("create_product_draft", {"media_id": "m1"}).data["ingestao"]
        antes = _nome(self.m, ingestao)
        self.m.turno("e fixo")
        _f, texto, botoes = self.m.turno("45k")
        self.assertIn("45.000 Kz?", texto)
        self.assertEqual(len(botoes), 2)
        self.m.turno(botao=botoes[0])
        self.m.turno("garantido")
        _f, texto, botoes = self.m.turno("5")
        self.assertIn("5 unidades?", texto)
        self.assertEqual(_nome(self.m, ingestao), antes)

    def test_o_estado_do_catalogo_corre_como_hoje(self) -> None:
        ingestao, _sku, _botao = self._publicado()
        antes = _nome(self.m, ingestao)
        final, texto, _ = self.m.turno("quantos produtos tenho no catalogo?")
        self.assertIn(final["intent"], ("catalogo", "modulos"))
        self.assertIn(conversa.MSG_PUBLICADOS, texto)
        self.assertEqual(_nome(self.m, ingestao), antes)

    def test_o_estado_do_catalogo_devolve_os_publicados_so_deste_tenant(self) -> None:
        ingestao, _sku, _botao = self._publicado()
        dados = self.m.invocar("get_catalog_status", {}).data
        self.assertEqual([p["ingestao"] for p in dados["publicadas"]], [ingestao])
        self.assertEqual(dados["publicadas"][0]["referencia"], regras.referencia_do_produto(ingestao))
        de_b = self.m.invocar("get_catalog_status", {}, ctx=self.m.ctx(tenant=B))
        self.assertEqual(de_b.data["publicadas"], [])


class TestSoODono(_ComOMundo):
    """Criterio 5: o caminho corre no grafo do dono; um contacto que nao e o dono nao o alcanca."""

    def test_o_grafo_do_cliente_nao_muda_o_nome(self) -> None:
        ingestao, sku, _botao = self._publicado()
        antes, rascunhos = self._oferta(sku), len(self.m.registo.rascunhos)
        deps = nos_do_vendedor.Dependencias(tools=self.m.camada, saida=self.m.saida, persona=PERSONA)
        texto = f"{regras.referencia_do_produto(ingestao)} nome: Camisa de linho"
        asyncio.run(
            grafo_do_vendedor(deps).ainvoke(
                estado_de(texto, persona="cliente", tenant_id=A, contact_id=OUTRO_CONTACTO)
            )
        )
        self.assertEqual(self._oferta(sku), antes)
        self.assertEqual(len(self.m.registo.rascunhos), rascunhos)
        self.assertNotIn(conversa.MSG_NOME_MUDADO, [t for t, _c, _b in self.m.saida.enviadas])

    def test_a_tool_recusa_a_quem_tem_as_tools_do_cliente(self) -> None:
        ingestao, sku, _botao = self._publicado()
        antes = self._oferta(sku)
        r = self.m.invocar(
            "create_product_draft",
            {"ingestao": ingestao, "respostas": {"nome": "Camisa de linho"}},
            ctx=self.m.ctx(contacto=OUTRO_CONTACTO),
            allowed=nos_do_vendedor.TOOLS_DO_VENDEDOR,
        )
        self.assertEqual(r.error.codigo, "TOOL_NOT_ALLOWED")
        self.assertEqual(self._oferta(sku), antes)


class TestALeituraDaOferta(unittest.TestCase):
    """O `RegistoPeloCom.oferta`, pela rota `/internal/get-offer` do COM."""

    def _registo(self, resposta: Any) -> tuple[RegistoPeloCom, list[tuple[str, dict]]]:
        chamadas: list[tuple[str, dict]] = []

        class _Com:
            def chamar(self, rota: str, ctx: Any, corpo: dict[str, Any], timeout_ms: int) -> Any:
                chamadas.append((rota, dict(corpo)))
                if isinstance(resposta, Exception):
                    raise resposta
                return resposta

        return RegistoPeloCom(cliente=_Com()), chamadas  # type: ignore[arg-type]

    def test_le_o_nome_o_estado_e_os_termos(self) -> None:
        registo, chamadas = self._registo(
            {"sku": "cat-1", "nome": "Camisa", "estado": "publicado", "precoTipo": "fixo",
             "precoMinor": "1200000", "stockModo": "garantido"}
        )
        self.assertEqual(
            registo.oferta(A, "cat-1"), OfertaNoRegisto("Camisa", "publicado", "fixo", "1200000", "garantido")
        )
        self.assertEqual(chamadas, [(ROTA_DA_OFERTA, {"sku": "cat-1"})])

    def test_not_found_e_nenhuma_e_outra_falha_levanta(self) -> None:
        registo, _ = self._registo(ErroDeBackend(NOT_FOUND, "x"))
        self.assertIsNone(registo.oferta(A, "cat-1"))
        registo, _ = self._registo(ErroDeBackend("UPSTREAM_DOWN", "x"))
        with self.assertRaises(ErroDeBackend):
            registo.oferta(A, "cat-1")

    def test_um_corpo_fora_da_forma_levanta(self) -> None:
        for corpo in (
            {},
            {"nome": "Camisa", "estado": "publicado", "precoTipo": "outro", "precoMinor": None},
            {"nome": "Camisa", "estado": "publicado", "precoTipo": "fixo", "precoMinor": "12a"},
        ):
            with self.subTest(corpo=corpo), self.assertRaises(ErroDeBackend):
                oferta_do_corpo(corpo)
        sob_consulta = oferta_do_corpo(
            {"nome": "Camisa", "estado": "rascunho", "precoTipo": "sob_consulta", "precoMinor": None}
        )
        self.assertEqual((sob_consulta.preco_minor, sob_consulta.stock_modo), (None, None))


if __name__ == "__main__":
    unittest.main()
