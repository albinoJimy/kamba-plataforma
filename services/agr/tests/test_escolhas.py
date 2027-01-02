"""KAM-458: o tradutor de escolhas.

O ecra, a escolha do componente, a resposta escrita, os toques antigos, as mensagens de evento, o
corpo de 1024 caracteres e a contagem. O `TestTodaAPerguntaDeclaraAForma` e o portao: uma pergunta
nova sem forma declarada falha aqui.
"""

from __future__ import annotations

import ast
import asyncio
import json
import re
import unittest
from dataclasses import fields, replace
from pathlib import Path
from typing import Any
from unittest import mock

import ecras_do_vendedor as ecras
import test_saida
from kamba_agr import __main__ as principal, escolhas
from kamba_agr.degradacao import DetectorDeDegradacao
from kamba_agr.escolhas import Aberta, Opcao, Pergunta, componente, resolver, traduzir
from kamba_agr.eventos.notificacao import Notificacao
from kamba_agr.llm.erros import TempoEsgotado
from kamba_agr.metricas import METRICA_ESCOLHAS, MetricasDoAgr
from kamba_agr.opcoes_abertas import SQL_OPCOES_ABERTAS, leitor_de_opcoes
from kamba_agr.saida import MAXIMO_DO_TEXTO_COM_BOTOES, accao_que_cabe, emitir_resposta, titulo_do_botao
from kamba_agr.tls.erros import OUT_OF_STOCK
from kamba_agr.tls.especificacoes import Resposta
from kamba_agr.validador import render
from kamba_agr.verticais.vendedor import perguntas, textos
from kamba_agr.verticais.vendedor.apoio import Dependencias
from kamba_agr.verticais.vendedor.classificador import ClassificadorDeEscolha
from kamba_agr.verticais.vendedor.degradado import textos as textos_do_menu
from kamba_agr.verticais.vendedor.fakes import BackendDeEnsaio, Produto
from kamba_agr.verticais.vendedor.textos import TEXTOS_DAS_ESCOLHAS, TEXTOS_DO_CANCELAMENTO
from test_vendedor import _Conversa

VENDEDOR = Path(perguntas.__file__).parent
QUAL = TEXTOS_DAS_ESCOLHAS["qual_das_opcoes"]

AZUL = Produto("camisa-azul", "Camisa Azul", "fixo", 1_000_000, 12)
VERDE = Produto("camisa-verde", "Camisa Verde", "fixo", 1_100_000, 4)
CALCA = Produto("calca", "Calça de Ganga", "fixo", 2_000_000, 5)


class Loja(BackendDeEnsaio):
    """Devolve o catalogo inteiro a «roupa», e so o artigo de nome inteiro quando o ha."""

    def search_catalog(self, pedido: Any) -> Any:
        if "roupa" in pedido.args.query.lower():
            self._contar("search_catalog")
            return Resposta(
                data={
                    "candidatos": tuple(
                        {"sku": p.sku, "nome": p.designacao, "preco_tipo": p.preco_tipo, "score": 1.0}
                        for p in self.catalogo
                    )
                }
            )
        resposta = super().search_catalog(pedido)
        inteiros = tuple(c for c in resposta.data["candidatos"] if c["score"] == 1.0)
        return replace(resposta, data={**resposta.data, "candidatos": inteiros}) if inteiros else resposta


class Conversa(_Conversa):
    """Uma conversa com o tradutor ligado, em que o cliente ve o que a saida enviou."""

    def __init__(self, *catalogo: Produto, **extra: Any) -> None:
        self.contadas: list[str] = []
        #: As opcoes que um evento mandou depois do ultimo turno, ou `False` com a ultima perdida.
        self.fora_do_turno: Any = None
        super().__init__(
            jornada=True,
            backend=Loja(catalogo or (AZUL, VERDE, CALCA)),
            opcoes_abertas=self._no_ecra,
            registar_escolha=lambda _tenant, oque: self.contadas.append(oque),
            **{"varias_linhas": True, "tradutor": True, **extra},
        )

    def _no_ecra(self, _estado: Any) -> Aberta | None:
        if self.fora_do_turno is not None:
            return self.fora_do_turno or None
        for (_, _, botoes), lista in zip(
            reversed(self.saida.enviadas), reversed(self.saida.listas), strict=True
        ):
            if botoes or lista:
                pares = [b if isinstance(b, dict) else {"id": b, "titulo": titulo_do_botao(b)} for b in botoes]
                return escolhas.aberta_de(pares, lista)
        return None

    def turno(self, texto: str, *, tipo: str = "text") -> dict[str, Any]:
        """Como em producao, onde cada turno escreve o `botao` dele no estado."""
        if self._primeiro:
            return super().turno(texto, tipo=tipo)
        entrada = {
            "turn_id": f"wamid.{len(self.saida.enviadas)}.{texto}"[:60],
            "input_kind": tipo,
            "botao": None,
            "messages": [{"role": "user", "content": texto}],
        }
        return asyncio.run(self.grafo.ainvoke(entrada, self.config))

    def toca(self, botao: str) -> dict[str, Any]:
        return self.turno(botao, tipo="interactive")

    @property
    def texto(self) -> str:
        return self.saida.textos[-1]

    @property
    def ids(self) -> list[str]:
        return ecras.ids(self.saida)


# ----------------------------------------------------------------- a escolha do componente


def _opcoes(n: int, rotulo: str = "opção", detalhe: str = "") -> tuple[Opcao, ...]:
    return tuple(Opcao(f"x:{i}", rotulo, detalhe) for i in range(n))


class TestComponente(unittest.TestCase):
    LIVRE = Pergunta("p")
    SAIDA = (Opcao("falar_com_humano", "Falar com um colega"),)

    def test_as_fronteiras(self) -> None:
        casos = {
            "nenhuma": (self.LIVRE, _opcoes(0), (), "texto"),
            "nenhuma, com saida": (self.LIVRE, _opcoes(0), self.SAIDA, "botoes"),
            "uma": (self.LIVRE, _opcoes(1), self.SAIDA, "seguir"),
            "uma que cria": (Pergunta("p", efeito=True), _opcoes(1), (), "botoes"),
            "tres": (self.LIVRE, _opcoes(3), (), "botoes"),
            "tres e a saida": (self.LIVRE, _opcoes(3), self.SAIDA, "lista"),
            "quatro": (self.LIVRE, _opcoes(4), (), "lista"),
            "dez": (self.LIVRE, _opcoes(10), (), "lista"),
            "dez e a saida": (self.LIVRE, _opcoes(10), self.SAIDA, "agrupar"),
            "onze": (self.LIVRE, _opcoes(11), (), "agrupar"),
            "rotulo de 20": (self.LIVRE, _opcoes(2, "x" * 20), (), "botoes"),
            "rotulo de 21": (self.LIVRE, _opcoes(2, "x" * 21), (), "lista"),
            "com detalhe": (self.LIVRE, _opcoes(2, detalhe="10 Kz"), (), "lista"),
            "lista fixa com uma": (Pergunta("p", "lista", "razao"), _opcoes(1), (), "lista"),
            "texto fixo": (Pergunta("p", "texto", "razao"), _opcoes(2), (), "texto"),
        }
        for nome, (pergunta, opcoes, saidas, forma) in casos.items():
            with self.subTest(nome):
                self.assertEqual(componente(pergunta, opcoes, saidas), forma)

    def test_traduzir_da_botoes_ou_lista_e_recusa_o_que_nao_cabe(self) -> None:
        self.assertEqual(traduzir(self.LIVRE, _opcoes(2))[1], ())
        self.assertEqual(traduzir(self.LIVRE, _opcoes(4))[0], ())
        for n in (1, 11):
            with self.assertRaises(ValueError):
                traduzir(self.LIVRE, _opcoes(n))

    def test_uma_forma_fixa_leva_razao(self) -> None:
        with self.assertRaises(ValueError):
            Pergunta("p", "lista")
        with self.assertRaises(ValueError):
            Pergunta("p", "botoes", "razao")

    def test_o_tecto_e_o_do_renderer(self) -> None:
        self.assertEqual(escolhas.MAXIMO_DE_OPCOES, render.MAXIMO_DE_LINHAS)


# ------------------------------------------------------------------------------ os ecras


class TestOsEcras(unittest.TestCase):
    """O que saia antes do tradutor continua a sair: fixado antes de lhe mexer."""

    maxDiff = None

    def test_sem_a_flag_saem_iguais(self) -> None:
        self.assertEqual(ecras.todos(), ecras.esperados())

    def test_com_a_flag_so_muda_o_texto_das_quantidades_e_o_id_delas(self) -> None:
        trocas = {
            textos.TEXTOS_DA_JORNADA["passo_seguinte"]: "quantas_na_lista",
            textos.TEXTOS_DA_ENCOMENDA["quantas_unidades"]: "quantas_do_artigo",
        }
        esperados = ecras.esperados()
        for ecra in (e for guiao in esperados.values() for e in guiao):
            if ecra["texto"].endswith(textos.FRASE_DO_AVISO[OUT_OF_STOCK]):
                # KAM-679: pediu mais do que ha, e escolhe menos na lista.
                ecra["texto"] += f"\n{TEXTOS_DAS_ESCOLHAS['menos_na_lista_ou_mais']}"
                ecra["lista"] = [{"id": f"qty:arroz-5kg:{n}", "titulo": str(n)} for n in range(1, 11)]
                continue
            if not ecra["lista"] or not ecra["lista"][0]["titulo"].isdigit():
                continue
            mais = "_ou_mais" if len(ecra["lista"]) == 10 else ""
            for antes, depois in trocas.items():
                ecra["texto"] = ecra["texto"].replace(antes, TEXTOS_DAS_ESCOLHAS[depois + mais])
            for linha in ecra["lista"]:
                if linha["id"].startswith("qty:"):
                    sku = "SKU-C05" if "Camisa" in ecra["texto"] else "arroz-5kg"
                    linha["id"] = f"qty:{sku}:{linha['titulo']}"
        self.assertEqual(ecras.todos(tradutor=True), esperados)

    def test_com_o_modelo_em_baixo_o_texto_nao_convida_a_escrever(self) -> None:
        conversa = Conversa(degradacao=DetectorDeDegradacao(relogio=lambda: 0.0))
        conversa.turno("tem roupa?")
        for _ in range(10):
            conversa.deps.degradacao.registar_falha(conversa.tenant, TempoEsgotado("x", "router", 504))
        conversa.toca("opt:camisa-azul")
        self.assertIn(TEXTOS_DAS_ESCOLHAS["quantas_na_lista"], conversa.texto)


# ------------------------------------------------------------------- a resposta por escrito


class TestResolver(unittest.TestCase):
    LISTA = Aberta(
        (
            Opcao("opt:a", "Camisa Azul", "10 Kz"),
            Opcao("opt:b", "Camisa Verde", "11 Kz"),
            Opcao("opt:c", "Calça de Ganga", "20 Kz"),
            Opcao("mais:5", "Ver mais"),
        ),
        em_lista=True,
    )

    def ids(self, texto: str, aberta: Aberta | None = None, *, numero: bool = True) -> str:
        return " ".join(o.id for o in resolver(texto, aberta or self.LISTA, numero_e_posicao=numero))

    def test_refazer_pedido_escrito_com_varios_no_ecra_mostra_os_todos(self) -> None:
        """KAM-477: «Refazer pedido» era o rotulo do botao, e com varios deixa de casar com um so."""
        varios = Aberta(
            (Opcao("refazer:A1", "Refazer A1"), Opcao("refazer:B2", "Refazer B2"), Opcao("cart:largar", "Outra")),
            em_lista=False,
        )
        for texto in ("refazer pedido", "quero refazer o pedido"):
            self.assertEqual(self.ids(texto, varios), "refazer:A1 refazer:B2")
        self.assertEqual(self.ids("refazer b2", varios), "refazer:B2")

    def test_o_que_escolhe(self) -> None:
        for texto, esperado in {
            "o segundo": "opt:b",
            "Quero o segundo, por favor": "opt:b",
            "a primeira opção": "opt:a",
            "a 2ª": "opt:b",
            "quero o 2": "opt:b",
            "comprar o segundo": "opt:b",
            "o 3.º": "opt:c",
            "opção 3": "opt:c",
            "2": "opt:b",
            "o último": "opt:c",
            "camisa azul": "opt:a",
            "CALCA DE GANGA": "opt:c",
            "quero a camisa verde": "opt:b",
            "a azul": "opt:a",
            "ver mais": "mais:5",
        }.items():
            with self.subTest(texto):
                self.assertEqual(self.ids(texto), esperado)

    def test_o_que_casa_com_varias(self) -> None:
        self.assertEqual(self.ids("quero a camisa"), "opt:a opt:b")
        self.assertEqual(self.ids("o oitavo"), "opt:a opt:b opt:c")

    def test_o_que_nao_escolhe(self) -> None:
        for texto in (
            "camisa",
            "tem camisa preta?",
            "a azul tem bolso?",
            "quero 2 camisa azul",
            "quero 2",
            "levo 1",
            "a azul?",
            "quero comprar camisa azul",
            "cancelar",
            "qual é o horário?",
            "quero a preta",
            "sim",
            "",
            "🙂",
        ):
            with self.subTest(texto):
                self.assertEqual(self.ids(texto), "")

    def test_um_numero_que_esta_no_nome_e_na_posicao_mostra_os_dois(self) -> None:
        arroz = Aberta(
            tuple(Opcao(f"opt:{n}", f"Arroz de {n} kg") for n in (5, 3, 10)), em_lista=True
        )
        self.assertEqual(self.ids("quero o 3", arroz), "opt:3 opt:10")
        self.assertEqual(self.ids("o 10", arroz), "opt:10")
        self.assertEqual(self.ids("o de 3 kg", arroz), "opt:3")
        self.assertEqual(self.ids("o terceiro", arroz), "opt:10")
        fraldas = Aberta(tuple(Opcao(f"opt:{n}", f"Fralda T{n}") for n in (2, 3, 4)), em_lista=True)
        self.assertEqual(self.ids("quero o 3", fraldas), "opt:3 opt:4")

    def test_querer_um_artigo_nao_o_tira_do_carrinho(self) -> None:
        tirar = Aberta(
            (Opcao("cart:remover:c1:0", "Camisa Azul"), Opcao("cart:remover:c1:1", "Camisa Verde")),
            em_lista=True,
        )
        for texto in ("fico com a azul", "prefiro a azul", "quero a primeira"):
            with self.subTest(texto):
                self.assertEqual(self.ids(texto, tirar), "")
        self.assertEqual(self.ids("a azul", tirar), "cart:remover:c1:0")
        self.assertEqual(tirar.para_o_modelo, ())

    def test_o_modelo_nao_cancela(self) -> None:
        resumo = Aberta(
            (Opcao("confirm:c", "Confirmar"), Opcao("cart:mudar:c", "Mudar carrinho"), Opcao("cancelar", "Cancelar")),
            em_lista=False,
        )
        self.assertEqual(resumo.para_o_modelo, ())
        self.assertEqual([o.id for o in self.LISTA.para_o_modelo], [o.id for o in self.LISTA.opcoes])

    def test_um_numero_solto_com_artigo_a_vista_nao_e_posicao(self) -> None:
        self.assertEqual(self.ids("2", numero=False), "")
        self.assertEqual(self.ids("o segundo", numero=False), "opt:b")

    def test_confirmar_e_aceitar_so_por_toque(self) -> None:
        resumo = Aberta(
            (Opcao("confirm:c1", "Confirmar"), Opcao("aceitar_orcamento:O", "Aceito"), Opcao("cart:mudar:c1", "Mudar carrinho")),
            em_lista=False,
        )
        for texto in ("confirmar", "Confirmar", "aceito", "o primeiro", "1", "quero confirmar"):
            with self.subTest(texto):
                self.assertEqual(self.ids(texto, resumo), "")
                self.assertEqual(self.ids(texto, Aberta(resumo.opcoes[:2], em_lista=True)), "")
        self.assertEqual(self.ids("mudar carrinho", resumo), "cart:mudar:c1")

    def test_uma_lista_de_numeros_le_a_a_etapa_da_quantidade(self) -> None:
        numeros = Aberta(tuple(Opcao(f"qty:a:{n}", str(n)) for n in range(1, 4)), em_lista=True)
        self.assertEqual(self.ids("2", numeros), "")
        self.assertEqual(self.ids("o segundo", numeros), "")

    def test_um_nome_cortado_casa_pelo_nome_inteiro(self) -> None:
        aberta = Aberta((Opcao("opt:a", "Arroz Agulha Extra Long…"), Opcao("opt:b", "Óleo")), em_lista=True)
        self.assertEqual(self.ids("arroz agulha extra longo 5 kg", aberta), "opt:a")


class TestRespostaEscrita(unittest.TestCase):
    def test_o_segundo_abre_o_segundo_sem_pesquisar_nem_perguntar_ao_modelo(self) -> None:
        ao_modelo: list[str] = []
        conversa = Conversa(classificador=lambda t: ao_modelo.append(t))
        conversa.turno("tem roupa?")
        antes = conversa.backend.chamadas["search_catalog"]
        final = conversa.turno("quero o segundo")
        self.assertIn("Camisa Verde", conversa.texto)
        self.assertNotIn("Camisa Azul", conversa.texto)
        self.assertEqual(conversa.backend.chamadas["search_catalog"], antes)
        self.assertEqual(ao_modelo, [])
        self.assertEqual(final["ultima_oferta"]["sku"], "camisa-verde")

    def test_sem_lista_no_ecra_a_frase_segue_o_caminho_de_sempre(self) -> None:
        conversa = Conversa()
        conversa.turno("quero o segundo")
        self.assertNotIn("Camisa", conversa.texto)
        self.assertNotIn(QUAL, conversa.texto)

    def test_a_guarda_cede_a_uma_escolha(self) -> None:
        conversa = Conversa(classificador_de_guarda=lambda _t, _e: "out_of_domain")
        conversa.turno("tem roupa?")
        conversa.turno("o segundo")
        self.assertIn("Camisa Verde", conversa.texto)
        conversa.turno("quem ganhou o jogo?")
        self.assertIn(textos.MSG_FORA_DE_AMBITO, conversa.texto)

    def test_a_guarda_nao_cede_ao_abuso(self) -> None:
        conversa = Conversa(classificador_de_guarda=lambda _t, _e: "abuse")
        conversa.turno("o segundo")
        self.assertIn(textos.MSG_ABUSO, conversa.texto)

    def test_o_segundo_escrito_e_depois_um_toque_compra_o_segundo(self) -> None:
        conversa = Conversa()
        conversa.turno("tem roupa?")
        conversa.turno("o segundo")
        final = conversa.toca(conversa.ids[1])
        self.assertEqual(final["cart"]["items"], (("camisa-verde", 2),))
        conversa.toca(conversa.saida.enviadas[-1][2][0])
        self.assertEqual(conversa.backend.chamadas["criar_pedido"], 1)

    def test_fico_com_a_azul_nao_a_tira_do_carrinho(self) -> None:
        conversa = Conversa()
        for toque in ("camisa azul", "camisa verde"):
            conversa.turno(f"quanto custa a {toque}?")
            final = conversa.toca(conversa.ids[0])
        conversa.toca(f"cart:remover:{final['cart']['cart_id']}")
        final = conversa.turno("fico com a azul")
        self.assertEqual(len(final["cart"]["items"]), 2)

    def test_comprar_pelo_nome_depois_da_lista_vai_ao_carrinho(self) -> None:
        conversa = Conversa()
        conversa.turno("tem roupa?")
        final = conversa.turno("quero comprar camisa azul")
        self.assertEqual(final["cart"]["items"], (("camisa-azul", 1),))
        self.assertIn("resultados_escrito", conversa.contadas)

    def test_ambigua_mostra_as_que_casam(self) -> None:
        conversa = Conversa()
        conversa.turno("tem roupa?")
        final = conversa.turno("quero a camisa")
        self.assertIn(QUAL, conversa.texto)
        self.assertEqual(conversa.ids, ["opt:camisa-azul", "opt:camisa-verde"])
        self.assertIsNone(final.get("cart"))
        self.assertIn("resultados_ambigua", conversa.contadas)
        conversa.turno("a segunda")
        self.assertIn("Camisa Verde", conversa.texto)

    def test_dois_com_o_artigo_a_vista_sao_duas_unidades(self) -> None:
        conversa = Conversa()
        conversa.turno("quero comprar camisa azul")
        self.assertEqual(len(conversa.ids), 3)
        final = conversa.turno("2")
        self.assertEqual(final["cart"]["items"], (("camisa-azul", 2),))

    def test_dois_depois_de_uma_lista_de_artigos_e_o_segundo(self) -> None:
        conversa = Conversa()
        conversa.turno("tem roupa?")
        final = conversa.turno("2")
        self.assertIn("Camisa Verde", conversa.texto)
        self.assertIsNone(final.get("cart"))

    def test_a_quantidade_escrita_por_cima_da_lista_continua(self) -> None:
        conversa = Conversa()
        conversa.turno("quanto custa a camisa azul?")
        final = conversa.turno("3")
        self.assertEqual(final["cart"]["items"], (("camisa-azul", 3),))
        self.assertEqual(conversa.contadas[-2:], ["quantidades_escrito", "confirmar_apresentada"])

    def test_confirmar_escrito_nao_cria_a_encomenda(self) -> None:
        conversa = Conversa()
        conversa.turno("quero comprar camisa azul")
        for texto in ("confirmar", "Confirmar", "confirmo", "o primeiro"):
            with self.subTest(texto):
                conversa.turno(texto)
                self.assertEqual(conversa.backend.chamadas.get("criar_pedido", 0), 0)

    def test_uma_pesquisa_nova_depois_da_lista_pesquisa(self) -> None:
        conversa = Conversa()
        conversa.turno("tem roupa?")
        antes = conversa.backend.chamadas["search_catalog"]
        conversa.turno("tem calça?")
        self.assertEqual(conversa.backend.chamadas["search_catalog"], antes + 1)
        self.assertIn("resultados_sem_correspondencia", conversa.contadas)

    def test_uma_lista_que_nao_chegou_nao_conta(self) -> None:
        conversa = Conversa()
        conversa.turno("tem roupa?")
        conversa.fora_do_turno = False
        conversa.turno("o segundo")
        self.assertNotIn("Camisa Verde", conversa.texto)

    def test_uma_leitura_que_falha_nao_tira_o_turno(self) -> None:
        def sem_base(_estado: Any) -> None:
            raise OSError("base em baixo")

        conversa = _Conversa(jornada=True, tradutor=True, opcoes_abertas=sem_base)
        conversa.turno("quanto custa a camisa azul?")
        self.assertIn("Camisa Azul", conversa.saida.textos[-1])

    def test_cancelar_escrito_continua_a_cancelar(self) -> None:
        conversa = Conversa()
        conversa.turno("quero comprar camisa azul")
        final = conversa.turno("cancelar")
        self.assertIn(TEXTOS_DO_CANCELAMENTO["so_havia_carrinho"], conversa.texto)
        self.assertIsNone(final["cart"])

    def test_sem_a_flag_nada_se_le_nem_se_resolve(self) -> None:
        lidas: list[Any] = []
        conversa = _Conversa(jornada=True, opcoes_abertas=lidas.append, backend=Loja((AZUL, VERDE)))
        conversa.turno("tem roupa?")
        final = conversa.turno("o segundo")
        self.assertEqual(lidas, [])
        self.assertIsNone(final["escolha_do_turno"])


# --------------------------------------------------------------------------- o modelo


class Modelo:
    """O `ClienteDeLlm`, a responder o que lhe derem."""

    def __init__(self, resposta: Any) -> None:
        self.resposta = resposta
        self.pedidos: list[str] = []

    def chamar(self, _papel: str, mensagens: Any, _ctx: Any) -> Any:
        self.pedidos.append(str(mensagens[1]))
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return type("R", (), {"texto": self.resposta})()


class TestDesempatePeloModelo(unittest.TestCase):
    FRASE = "aquela mais em conta"

    def conversa(self, resposta: Any) -> tuple[Conversa, Modelo]:
        modelo = Modelo(resposta)
        conversa = Conversa(
            classificador_de_escolha=ClassificadorDeEscolha(modelo),
            classificador=lambda _t: None,
            degradacao=DetectorDeDegradacao(relogio=lambda: 0.0),
        )
        conversa.turno("tem roupa?")
        conversa.turno(self.FRASE)
        return conversa, modelo

    def test_uma_letra_oferecida_escolhe(self) -> None:
        conversa, modelo = self.conversa("a")
        self.assertEqual(len(modelo.pedidos), 1)
        self.assertIn("quantidades_apresentada", conversa.contadas)
        self.assertIn("resultados_modelo", conversa.contadas)
        self.assertIn("Camisa Azul", conversa.texto)

    def test_o_nome_que_esta_no_ecra_nao_se_esconde_na_resposta(self) -> None:
        """KAM-604: «o Vestido Luena» chegava como «o Vestido PESSOA_1», ao lado da opcao com o nome inteiro."""
        modelo = Modelo("a")
        estado = {"tenant_id": "t", "thread_id": "t:c", "turn_id": "1"}
        opcoes = [Opcao("p:1", "Vestido Luena"), Opcao("p:2", "Vestido Kianda")]
        ClassificadorDeEscolha(modelo).escolher("quero o Vestido Luena", opcoes, estado)
        self.assertNotIn("PESSOA_1", str(modelo.pedidos))

    def test_o_que_nao_foi_oferecido_recusa_se(self) -> None:
        for inventado in ("z", "opt:camisa-preta", "d", "confirm:c1", "nenhum", ""):
            with self.subTest(inventado):
                conversa, _ = self.conversa(inventado)
                self.assertNotIn("resultados_modelo", conversa.contadas)
                self.assertNotIn("Camisa", conversa.texto)

    def test_o_modelo_que_nao_responde_volta_a_mostrar_as_opcoes(self) -> None:
        conversa, _ = self.conversa(TempoEsgotado("x", "router", 504))
        self.assertIn(QUAL, conversa.texto)
        self.assertEqual(len(conversa.ids), 3)
        self.assertIn("resultados_prazo", conversa.contadas)

    def test_so_por_toque_nunca_chega_ao_modelo(self) -> None:
        modelo = Modelo("a")
        conversa = Conversa(
            classificador_de_escolha=ClassificadorDeEscolha(modelo),
            classificador=lambda _t: None,
            degradacao=DetectorDeDegradacao(relogio=lambda: 0.0),
        )
        conversa.turno("quero comprar camisa azul")
        final = conversa.turno("bora la")
        self.assertEqual(modelo.pedidos, [], "com uma opcao so, nao ha o que desempatar")
        self.assertEqual(conversa.backend.chamadas.get("criar_pedido", 0), 0)
        self.assertIsNotNone(final["cart"])


# ------------------------------------------------------------------------- toques antigos


class TestToquesAntigos(unittest.TestCase):
    def test_um_sku_que_nao_cabe_no_id_pede_se_por_escrito(self) -> None:
        """Sem o artigo no id, a lista de um comprava o outro, ou nao comprava nada."""
        conversa = Conversa(Produto("CAM 01", "Camisa Longa", "fixo", 1_000_000, 5))
        conversa.turno("quanto custa a camisa longa?")
        self.assertEqual(conversa.ids, [])
        self.assertIn(textos.TEXTOS_DA_JORNADA["passo_seguinte"], conversa.texto)
        final = conversa.turno("quero 2")
        self.assertEqual(final["cart"]["items"], (("CAM 01", 2),))

    def test_uma_quantidade_antiga_compra_o_artigo_dela(self) -> None:
        for varias in (True, False):
            with self.subTest(varias=varias):
                conversa = Conversa(varias_linhas=varias)
                conversa.turno("quanto custa a camisa azul?")
                antiga = conversa.ids[1]
                conversa.turno("quanto custa a camisa verde?")
                final = conversa.toca(antiga)
                self.assertEqual(antiga, "qty:camisa-azul:2")
                self.assertEqual(final["cart"]["items"], (("camisa-azul", 2),))

    def test_um_id_de_antes_da_flag_mostra_o_artigo_a_vista_e_nao_compra(self) -> None:
        conversa = Conversa()
        conversa.turno("quanto custa a camisa verde?")
        final = conversa.toca("qty:3")
        self.assertIsNone(final.get("cart"))
        self.assertIn("Camisa Verde", conversa.texto)
        self.assertEqual(conversa.ids[0], "qty:camisa-verde:1")

    def test_um_id_de_antes_da_flag_sem_artigo_a_vista_pergunta_qual(self) -> None:
        conversa = Conversa()
        conversa.turno("ola")
        final = conversa.toca("qty:3")
        self.assertIsNone(final.get("cart"))
        self.assertIn(textos.TEXTOS_DA_JORNADA["qual_artigo"], conversa.texto)

    def test_desligar_a_flag_nao_mata_as_listas_que_ela_deixou(self) -> None:
        conversa = _Conversa(jornada=True, backend=Loja((AZUL, VERDE)))
        conversa.turno("quanto custa a camisa verde?")
        final = conversa.turno("qty:camisa-azul:2", tipo="interactive")
        self.assertEqual(final["cart"]["items"], (("camisa-azul", 2),))

    def test_um_artigo_que_saiu_mostra_os_outros_da_lista(self) -> None:
        conversa = Conversa()
        conversa.turno("tem roupa?")
        conversa.backend.catalogo = (VERDE, CALCA)
        conversa.toca("opt:camisa-azul")
        self.assertEqual(conversa.ids, ["opt:camisa-verde", "opt:calca"])
        self.assertIn(textos.FRASE_DO_AVISO["NOT_FOUND"], conversa.texto)

    def test_uma_quantidade_de_um_artigo_que_saiu_nao_compra(self) -> None:
        conversa = Conversa()
        conversa.turno("quanto custa a camisa azul?")
        antiga = conversa.ids[0]
        conversa.turno("quanto custa a camisa verde?")
        conversa.backend.catalogo = (VERDE, CALCA)
        final = conversa.toca(antiga)
        self.assertIsNone(final.get("cart"))
        self.assertIn(textos.FRASE_DO_AVISO["NOT_FOUND"], conversa.texto)

    def test_uma_quantidade_antiga_com_o_com_em_baixo_diz_se_e_nao_vai_a_uma_pessoa(self) -> None:
        """O KAM-459 vale tambem para a leitura do artigo que a lista antiga nomeia."""
        conversa = Conversa()
        conversa.turno("quanto custa a camisa azul?")
        antiga = conversa.ids[1]
        conversa.turno("quanto custa a camisa verde?")
        conversa.backend.avarias["get_price_stock"] = ["UPSTREAM_DOWN"] * 9
        final = conversa.toca(antiga)
        self.assertIsNone(final.get("cart"))
        self.assertIn(textos.TEXTOS_DA_ENCOMENDA["falha_de_momento"], conversa.texto)
        self.assertEqual(conversa.saida.enviadas[-1][2], ("falar_com_humano",))

    def test_dois_toques_seguidos_na_mesma_quantidade_dao_uma_linha(self) -> None:
        conversa = Conversa()
        conversa.turno("quanto custa a camisa azul?")
        toque = conversa.ids[1]
        conversa.toca(toque)
        final = conversa.toca(toque)
        self.assertEqual(final["cart"]["items"], (("camisa-azul", 2),))

    def test_formas_do_id(self) -> None:
        from kamba_agr.verticais.vendedor.degradado.intencoes import opcao_seleccionada

        for botao, esperado in {
            "qty:3": ("qty:", "3"),
            "qty:a-b.c:3": ("qty:", "a-b.c:3"),
            "qty::3": None,
            "qty:a:0": None,
            "qty:a:11": None,
            "qty:a b:2": None,
            "qty:a:b:2": None,
            "qty:a:": None,
        }.items():
            with self.subTest(botao):
                self.assertEqual(opcao_seleccionada(botao), esperado)


class TestModeloEmBaixo(unittest.TestCase):
    def test_a_escolha_escrita_segue_e_o_texto_livre_recebe_o_menu(self) -> None:
        conversa = Conversa(degradacao=DetectorDeDegradacao(relogio=lambda: 0.0))
        conversa.turno("tem roupa?")
        for _ in range(10):
            conversa.deps.degradacao.registar_falha(conversa.tenant, TempoEsgotado("x", "router", 504))
        conversa.turno("quero a camisa")
        self.assertIn(QUAL, conversa.texto)
        conversa.turno("a segunda")
        self.assertIn("Camisa Verde", conversa.texto)
        conversa.turno("tem sapatos?")
        self.assertEqual(conversa.ids, ["menu:pedido", "menu:loja", "menu:humano"])


# ---------------------------------------------------------------------- fora de um turno


class TestMensagemDeEvento(unittest.TestCase):
    OPCOES = (
        Opcao("menu:pedido", "Ver o meu pedido", "a caminho"),
        Opcao("menu:loja", "Ver a morada"),
        Opcao("falar_com_humano", "Falar com um colega"),
    )

    def nota(self, **campos: Any) -> Notificacao:
        return Notificacao("c", "v", "O seu pedido vai a caminho.", "t", **campos)

    def test_leva_lista_pelo_mesmo_tradutor(self) -> None:
        botoes, lista = self.nota(opcoes=self.OPCOES).accao()
        self.assertEqual(botoes, ())
        self.assertEqual([l["id"] for l in lista], [o.id for o in self.OPCOES])
        self.assertEqual(self.nota(opcoes=self.OPCOES[1:]).accao()[1], ())
        self.assertEqual(self.nota().accao(), ((), ()))

    def test_o_aceito_continua_num_botao(self) -> None:
        self.assertEqual(
            self.nota(botoes=("aceitar_orcamento:ORC-A",)).accao(),
            (({"id": "aceitar_orcamento:ORC-A", "titulo": "Aceito"},), ()),
        )

    def test_opcoes_mal_declaradas_levantam_ao_construir(self) -> None:
        for campos in (
            {"opcoes": _opcoes(11)},
            {"opcoes": _opcoes(1)},
            {"opcoes": _opcoes(2), "botoes": ("cancelar",)},
        ):
            with self.subTest(campos), self.assertRaises(ValueError):
                self.nota(**campos)

    def test_responde_se_por_toque_e_por_escrito(self) -> None:
        for escrito in (True, False):
            with self.subTest(escrito=escrito):
                conversa = Conversa()
                conversa.turno("ola")
                conversa.fora_do_turno = escolhas.aberta_de(*self.nota(opcoes=self.OPCOES).accao())
                final = conversa.turno("o segundo") if escrito else conversa.toca("menu:loja")
                self.assertEqual(final["intent"], "info_loja")

    def test_a_ambigua_de_um_evento_repete_as_mesmas_opcoes(self) -> None:
        conversa = Conversa()
        conversa.turno("ola")
        conversa.fora_do_turno = Aberta(
            (Opcao("menu:pedido", "Pedido de ontem"), Opcao("menu:loja", "Pedido de hoje")), em_lista=True
        )
        conversa.turno("o pedido")
        self.assertIn(QUAL, conversa.texto)
        self.assertEqual([b["id"] for b in conversa.saida.enviadas[-1][2]], ["menu:pedido", "menu:loja"])


class TestLeituraDaBase(unittest.TestCase):
    def test_le_a_ultima_entregue_da_conversa_e_nunca_a_deste_turno(self) -> None:
        pedidos: list[Any] = []
        entregue = True

        class Cursor:
            def execute(self, sql: str, parametros: Any = ()) -> None:
                pedidos.append((sql, parametros))

            def fetchone(self) -> Any:
                return ([], [{"id": "opt:a", "titulo": "Camisa", "descricao": "10 Kz"}], entregue)

            def close(self) -> None: ...

        class Ligacao:
            fechada = False
            autocommit = False

            def cursor(self) -> Cursor:
                return Cursor()

            def commit(self) -> None: ...

            def rollback(self) -> None: ...

            def close(self) -> None:
                Ligacao.fechada = True

        tenant = "11111111-1111-4111-8111-111111111111"
        lida = leitor_de_opcoes(Ligacao, prazo_s=1800)(
            {"tenant_id": tenant, "conversation_id": "v", "turn_id": "wamid.1"}
        )
        self.assertEqual(lida, Aberta((Opcao("opt:a", "Camisa", "10 Kz"),), em_lista=True))
        sql, parametros = next(p for p in pedidos if p[0] == SQL_OPCOES_ABERTAS)
        self.assertEqual(parametros, (tenant, "v", 1800, "wamid.1:"))
        self.assertTrue(Ligacao.fechada)
        entregue = False  # a ultima esta por entregar: nem ela, nem a de antes
        self.assertIsNone(
            leitor_de_opcoes(Ligacao, prazo_s=1800)(
                {"tenant_id": tenant, "conversation_id": "v", "turn_id": "wamid.1"}
            )
        )


# ------------------------------------------------------------------------ o corpo de 1024


class TestCorpoComBotoes(unittest.TestCase):
    BOTOES = ("confirm:c1", "cart:mudar:c1", "cancelar")

    def test_as_duas_margens_do_tecto(self) -> None:
        self.assertEqual(MAXIMO_DO_TEXTO_COM_BOTOES, 1024)
        cabe = "x" * 1024
        self.assertEqual(accao_que_cabe(cabe, self.BOTOES, ()), (self.BOTOES, ()))
        botoes, lista = accao_que_cabe(cabe + "x", self.BOTOES, ())
        self.assertEqual(botoes, ())
        self.assertEqual(
            lista,
            (
                {"id": "confirm:c1", "titulo": "Confirmar"},
                {"id": "cart:mudar:c1", "titulo": "Mudar carrinho"},
                {"id": "cancelar", "titulo": "Cancelar"},
            ),
        )

    def test_sem_botoes_o_texto_longo_nao_ganha_lista(self) -> None:
        self.assertEqual(accao_que_cabe("x" * 3000, (), ()), ((), ()))

    def test_na_linha_gravada_o_texto_vai_inteiro(self) -> None:
        base = test_saida.Base()
        texto = "Arroz - 4 500 Kz\n" * 70 + "Total: 315 000 Kz"
        emitir_resposta(
            test_saida.Ligacao(base), test_saida.estado(), texto, chave="k:9", botoes=self.BOTOES
        )
        linha = base.respostas[-1]
        self.assertEqual(linha["texto"], texto)
        self.assertEqual([l["id"] for l in linha["lista"]], list(self.BOTOES))


# ---------------------------------------------------------------------------- a contagem


class TestContagem(unittest.TestCase):
    def test_apresentada_toque_e_escrito_por_pergunta(self) -> None:
        metricas = MetricasDoAgr()
        conversa = Conversa(metricas=metricas)
        conversa.turno("tem roupa?")
        conversa.toca("opt:calca")
        conversa.toca(conversa.ids[0])
        self.assertEqual(
            conversa.contadas,
            [
                "resultados_apresentada",
                "resultados_toque",
                "quantidades_apresentada",
                "quantidades_toque",
                "confirmar_apresentada",
            ],
        )
        lidas = metricas.ler()
        for como in ("resultados_apresentada", "resultados_toque", "quantidades_toque"):
            chaves = [k for k in lidas if METRICA_ESCOLHAS in k and como in k]
            self.assertEqual([lidas[k] for k in chaves], [1], como)

    def test_sem_a_flag_nao_se_conta(self) -> None:
        contadas: list[str] = []
        conversa = _Conversa(jornada=True, registar_escolha=lambda _t, o: contadas.append(o))
        conversa.turno("quanto custa a camisa azul?")
        self.assertEqual(contadas, [])

    def test_de_que_pergunta_e_cada_id(self) -> None:
        for identificador, nome in {
            "confirm:c1": "confirmar",
            "confirm:orc_abc": "orcamento",
            "cart:alterar:c1": "carrinho_mudar",
            "cart:alterar:c1:0": "carrinho_alterar",
            "cart:qtd:c1:0:2": "quantidades",
            "qty:a:2": "quantidades",
            "nada": None,
        }.items():
            with self.subTest(identificador):
                self.assertEqual(perguntas.pergunta_do_id(identificador), nome)


class TestLigacaoDoProcesso(unittest.TestCase):
    """O que o `__main__` da as `Dependencias`, com a flag desligada e ligada."""

    def test_desligado_nao_da_porta_nenhuma(self) -> None:
        self.assertEqual(principal.portas_do_tradutor(object(), None, ligado=False, classificadores=True), {})

    def test_ligado_da_portas_que_as_dependencias_aceitam(self) -> None:
        for classificadores in (True, False):
            with self.subTest(classificadores=classificadores):
                registo = mock.Mock()
                portas = principal.portas_do_tradutor(
                    object(), registo, ligado=True, classificadores=classificadores
                )
                self.assertLessEqual(set(portas), {c.name for c in fields(Dependencias)})
                self.assertEqual("classificador_de_escolha" in portas, classificadores)
                portas["registar_escolha"]("11111111-1111-4111-8111-111111111111", "resultados_toque")
                registo.info.assert_called_once()


# ------------------------------------------------------------------------------ o portao

#: Uma frase que pede alguma coisa ao cliente.
_PEDE = re.compile(r"\?|\b(?:diga-me|escreva|escolha)\b", re.IGNORECASE)


def textos_que_pedem(modulo: Any) -> dict[str, str]:
    """Os textos de um modulo que fazem uma pergunta, pelo nome."""
    achados: dict[str, str] = {}
    for nome, valor in vars(modulo).items():
        if nome.startswith(("MSG_", "TEXTO_")) and isinstance(valor, str):
            achados[nome] = valor
        elif nome.startswith(("TEXTOS_", "FRASE_")) and isinstance(valor, dict):
            achados.update({str(k): v for k, v in valor.items() if isinstance(v, str)})
    return {nome: valor for nome, valor in achados.items() if _PEDE.search(valor)}


def por_declarar(pedem: dict[str, str]) -> list[str]:
    declarados = {t for p in perguntas.PERGUNTAS.values() for t in p.textos}
    todos = {
        **vars(textos),
        **textos.FRASE_DO_AVISO,
        **textos.TEXTOS_DA_JORNADA,
        **textos.TEXTOS_DA_ENCOMENDA,
        **textos.TEXTOS_DO_CARRINHO,
        **textos.TEXTOS_DAS_ESCOLHAS,
        **textos.TEXTOS_DO_CANCELAMENTO,
        **textos.TEXTOS_DE_CANCELAR_A_ENCOMENDA,
        **textos.TEXTOS_DA_CONSULTA,
        **textos.TEXTOS_DO_LEVANTAMENTO,
        **textos.TEXTOS_DOS_MEIOS,
        **textos.TEXTOS_DOS_DADOS,
        **textos.TEXTOS_DA_ENTREGA,
        **textos.TEXTOS_DA_REVISAO,
        **textos.TEXTOS_DA_FICHA,
        **textos.TEXTOS_DA_ENTRADA,
        **textos.TEXTOS_DA_AJUDA,
        **textos.TEXTOS_DAS_VARIANTES,
        **textos.TEXTOS_DA_SUGESTAO,
        **textos.TEXTOS_DOS_ASSUNTOS,
    }
    cobertas = {todos[t] for t in declarados}
    return sorted(nome for nome, valor in pedem.items() if valor not in cobertas)


def blocos_a_mao(fonte: str) -> list[int]:
    """As linhas que montam botoes ou uma lista sem passar pelo `perguntar`."""
    return [
        no.lineno
        for no in ast.walk(ast.parse(fonte))
        if isinstance(no, ast.Dict)
        for chave, valor in zip(no.keys, no.values, strict=True)
        if isinstance(chave, ast.Constant)
        and chave.value == "type"
        and isinstance(valor, ast.Constant)
        and valor.value in ("buttons", "lista")
    ]


class TestTodaAPerguntaDeclaraAForma(unittest.TestCase):
    def test_os_textos_que_perguntam_estao_declarados(self) -> None:
        self.assertEqual(por_declarar(textos_que_pedem(textos)), [])

    def test_uma_pergunta_por_declarar_e_apanhada(self) -> None:
        self.assertEqual(por_declarar({"MSG_NOVA": "Em que zona mora?"}), ["MSG_NOVA"])

    def test_os_blocos_passam_pelo_tradutor(self) -> None:
        a_mao = {
            f.name: linhas
            for f in sorted(VENDEDOR.glob("*.py"))
            if (linhas := blocos_a_mao(f.read_text(encoding="utf-8")))
        }
        self.assertEqual(a_mao, {})

    def test_um_bloco_a_mao_e_apanhado(self) -> None:
        self.assertEqual(blocos_a_mao('x = {"type": "buttons", "ids": []}'), [1])

    def test_a_de_texto_livre_diz_a_razao(self) -> None:
        livres = [p for p in perguntas.PERGUNTAS.values() if p.forma == "texto"]
        self.assertTrue(livres)
        for pergunta in livres:
            self.assertGreater(len(pergunta.razao), 10, pergunta.nome)

    def test_o_bloco_vai_no_checkpoint_so_com_valores_simples(self) -> None:
        bloco = perguntas.perguntar("quantidades", opcoes="qty", sku="a", com_sku=True)
        self.assertEqual(json.loads(json.dumps(bloco))["forma"], "lista")


if __name__ == "__main__":
    unittest.main()
