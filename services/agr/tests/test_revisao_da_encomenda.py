"""KAM-398: rever e alterar antes de confirmar, com a flag `KAMBA_REVISAO_DA_ENCOMENDA`.

As conversas correm no grafo inteiro, sobre os duplos do COM dos carrinhos, dos pontos, dos meios
e do carrinho guardado, com os prazos e a encomenda expirada por cima. O outro lado dos prazos
mede-se em `services/com/tests/prazos.test.ts` e em `db/tests_entrada/test_prazo_da_reserva.py`.
"""

from __future__ import annotations

import asyncio
import unittest
from pathlib import Path
from typing import Any

import test_com
from kamba_agr import saida
from kamba_agr.degradacao import DetectorDeDegradacao
from kamba_agr.encomenda_expirada import EncomendaExpiradaPorLer, EncomendasExpiradas
from kamba_agr.encomendas_abertas import EncomendasAbertas
from kamba_agr.escolhas import aberta_de
from kamba_agr.eventos import encomenda as enc
from kamba_agr.eventos import handlers
from kamba_agr.llm.erros import TempoEsgotado
from kamba_agr.meios_da_encomenda import MeiosPeloCom
from kamba_agr.saida import titulo_do_botao
from kamba_agr.tls import condicoes
from kamba_agr.tls.com import RespostaDoCom
from kamba_agr.verticais.vendedor.degradado.intencoes import opcao_seleccionada
from kamba_agr.verticais.vendedor.fakes import Produto
from kamba_agr.verticais.vendedor.perguntas import pergunta_dos_ids
from kamba_agr.verticais.vendedor.textos import (
    FRASE_COM_O_CARRINHO,
    FRASE_DO_AVISO,
    TEXTOS_DA_REVISAO,
    TEXTOS_DO_CARRINHO,
    TEXTOS_DO_LEVANTAMENTO,
)
from test_carrinho_de_varias_linhas import ARROZ, CAMISA, O_MESMO, PERFUME, _loja
from test_carrinho_guardado import ComCarrinhoGuardado, ComGuardados, _ClienteDaConversa
from test_dados_do_cliente import GUARDAR, ComDados, ComDosDados
from test_eventos import CONTACTO, CONVERSA, TENANT, envelope_cru
from test_meio_de_pagamento import ComDosMeios
from test_ponto_de_levantamento import TALATONA, VIANA, ComDosPontos
from test_referencia_ao_cliente import (
    NUMERO_PUBLICO,
    ORDEM,
    RESPOSTA,
    EncomendaFixa,
    OutboundEspiao,
    com_conversa,
    corpo,
    envelope_de_paga,
    monta,
)

EXPIRADO = "K7Q2M9XA"
REFAZER = f"refazer:{EXPIRADO}"
REFEITO = FRASE_COM_O_CARRINHO["PEDIDO_REFEITO"]
LISTAR = "/internal/list-orders"
CRIAR, LER, PROPOR = "/internal/create-order", "/internal/get-order", "/internal/propose-cart"
DESISTIR = TEXTOS_DA_REVISAO["desistir"]


def linha(sku: str, nome: str, qty: int, preco: int, **troca: Any) -> dict[str, Any]:
    """Uma linha da `OrderView` do COM (`comoLinha`, `services/com/src/orders/listagem.ts`)."""
    return {
        "sku": sku,
        "nome": nome,
        "qty": qty,
        "precoMinor": str(preco),
        "precoTipo": "fixo",
        "origemPreco": "offer_terms",
        **troca,
    }


class ComDaRevisao(ComGuardados, ComDosMeios, ComDosPontos):
    def __init__(self, produtos: Any) -> None:
        super().__init__(produtos)
        self.meios = ["transferencia"]
        self.pontos = [dict(TALATONA), dict(VIANA)]
        self.minutos: dict[str | None, int] = {}
        #: A taxa de entrega e a zona, que hoje so uma proposta para entregar traz (KAM-395).
        self.taxa = 0
        self.confirma_o_dono = False
        #: O COM com a flag dele desligada, ou anterior a ela.
        self.sem_prazos = False
        self.ha_expirada = True
        self.expirada: dict[str, Any] = {
            "orderId": "id-1",
            "numeroPublico": EXPIRADO,
            "estado": "expirada",
            "contactId": test_com.CONTACTO,
            "totalMinor": "3050100",
            "currency": "AOA",
            "linhas": [
                linha(CAMISA, "Camisa Azul", 1, 1_250_000),
                linha(PERFUME, "Perfume Rosa", 2, 900_050),
            ],
            "criadoAt": "2026-12-22T10:00:00.000Z",
        }

    def _propor(self, rota: str, corpo: dict[str, Any]) -> RespostaDoCom:
        resposta = super()._propor(rota, corpo)
        if resposta.estado != 200:
            return resposta
        valor = resposta.corpo["valor"]
        valor["exige_confirmacao_do_dono"] = self.confirma_o_dono
        subtotal = int(valor["total_minor"])
        valor.update(
            subtotal_minor=str(subtotal),
            entrega_minor=str(self.taxa),
            entrega_zona={"id": "z1", "nome": "Talatona"} if self.taxa else None,
            total_minor=str(subtotal + self.taxa),
        )
        if corpo.get("com_prazos") is True and not self.sem_prazos:
            pedidos = valor.get("meios") or [None]
            valor["prazos"] = [{"meio": m, "minutos": self.minutos.get(m, 1440)} for m in pedidos]
        return resposta

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        rota = url[url.index("/internal/") :]
        if rota == LISTAR and corpo.get("estado") == "expirada":
            self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
            if self.avarias.get(rota):
                return RespostaDoCom(503, {"tipo": "erro", "erro": "UPSTREAM_DOWN"})
            return RespostaDoCom(200, {"tipo": "ok", "valor": {"itens": [dict(self.expirada)] if self.ha_expirada else [], "proximo": None}})
        if rota == LER and not self.avarias.get(rota):
            self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
            if corpo["order_id"] != self.expirada["numeroPublico"]:
                return RespostaDoCom(404, {"tipo": "erro", "erro": "NOT_FOUND"})
            return RespostaDoCom(200, {"tipo": "ok", "valor": dict(self.expirada)})
        return super().transporte(url, cabecalhos, corpo, timeout)


class ComRevisao(ComCarrinhoGuardado):
    COM = ComDaRevisao
    PORTAS = {
        "varias_linhas": True,
        "jornada": True,
        "tradutor": True,
        "pontos": True,
        "meios": True,
        "consulta_da_encomenda": True,
        "revisao": True,
    }

    def nova_conversa(self, produtos: Any, **portas: Any) -> None:
        cliente = _ClienteDaConversa(self)
        super().nova_conversa(
            produtos,
            **{
                "meios_da_encomenda": MeiosPeloCom(cliente),
                "encomendas_abertas": EncomendasAbertas(cliente),
                "encomendas_expiradas": EncomendasExpiradas(cliente),
                "opcoes_abertas": self._no_ecra,
                **portas,
            },
        )

    def _no_ecra(self, _estado: Any) -> Any:
        enviada = self.conversa.saida
        if not enviada.enviadas:
            return None
        botoes = [{"id": b, "titulo": titulo_do_botao(b)} for b in enviada.enviadas[-1][2]]
        return aberta_de(botoes, enviada.listas[-1])

    @property
    def texto(self) -> str:
        """Sem a apresentacao do assistente, que abre a primeira mensagem de uma conversa."""
        return super().texto.removeprefix("Sou o assistente automatico de Casa Bela.\n")

    def compra(self) -> dict[str, Any]:
        """Uma camisa, para levantar em Talatona: o resumo final esta no ecra."""
        self.diz("quero comprar uma camisa azul")
        return self.toca(f"ponto:{TALATONA['id']}")

    def assertNadaEncomendado(self) -> None:
        self.assertEqual(self.com.quantas(CRIAR), 0)


class TestResumo(ComRevisao):
    def test_o_resumo_diz_as_linhas_o_total_a_entrega_e_as_condicoes(self) -> None:
        """Caminho feliz: do resumo a encomenda."""
        self.compra()
        self.assertEqual(
            self.texto.splitlines(),
            [
                "Camisa Azul - 1 unidade × 12 500 Kz",
                "Total: 12 500 Kz",
                "Levantar em: Loja Talatona",
                "Morada: Rua do Mercado, n.º 12, Talatona",
                "Horário: segunda a sexta das 08h00 às 18h00; sábado das 09h00 às 13h00; domingo fechado",
                "Previsão para levantar: a partir de 24/12/2026 às 14h30",
                "Forma de pagamento: transferência bancária.",
                "Prazo para pagar: 24 horas depois de confirmar",
                DESISTIR,
            ],
        )
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])
        self.toca(self.opcao("Confirmar"))
        self.assertEqual(self.com.quantas(CRIAR), 1)

    def test_o_prazo_da_loja_por_meio(self) -> None:
        self.com.meios = ["transferencia", "numerario_loja"]
        self.com.minutos = {"transferencia": 90, "numerario_loja": 4320}
        self.compra()
        self.assertIn("Prazo para pagar por transferência bancária: 1 hora e 30 minutos\n", self.texto)
        self.assertIn("Prazo para pagar em numerário, na loja: 72 horas\n", self.texto)

    def test_o_subtotal_e_a_taxa_saem_quando_ha_taxa(self) -> None:
        self.com.taxa = 150_000
        self.compra()
        linhas = self.texto.splitlines()
        self.assertEqual(
            linhas[1:4],
            ["Subtotal: 12 500 Kz", "Taxa de entrega (Talatona): 1 500 Kz", "Total: 14 000 Kz"],
        )

    def test_sem_pontos_diz_que_se_levanta_na_loja(self) -> None:
        self.nova_conversa(_loja(), pontos=False)
        self.diz("quero comprar uma camisa azul")
        self.assertIn(TEXTOS_DA_REVISAO["na_loja"], self.texto)
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])

    def test_com_a_confirmacao_do_dono_por_fazer_nao_se_diz_o_prazo(self) -> None:
        """A cobranca so nasce depois dela, e o prazo contado daqui era falso."""
        self.com.confirma_o_dono = True
        self.compra()
        self.assertNotIn("Prazo", self.texto)
        self.assertIn(DESISTIR, self.texto)

    def test_um_com_sem_prazos_cala_so_essa_linha(self) -> None:
        self.com.sem_prazos = True
        self.compra()
        self.assertNotIn("Prazo", self.texto)
        self.assertIn(DESISTIR, self.texto)

    def test_sem_ponto_escolhido_nao_ha_condicoes_nem_confirmar(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.assertIn(TEXTOS_DO_LEVANTAMENTO["qual_ponto"], self.texto)
        self.assertNotIn(DESISTIR, self.texto)
        self.assertNotIn("Prazo", self.texto)

    def test_dez_linhas_com_a_morada_e_as_condicoes_nao_se_cortam(self) -> None:
        """Um corpo com botoes leva 1 024 caracteres; o que passa sai numa lista, inteiro."""
        nomes = [f"Conjunto de {c} em algodão bordado à mão" for c in (
            "toalhas", "lençóis", "fronhas", "cortinas", "guardanapos", "mantas", "aventais",
            "almofadas", "tapetes", "sacos")]
        produtos = [Produto(f"a{i}", n, "fixo", 1_234_500, 9) for i, n in enumerate(nomes)]
        self.nova_conversa(produtos)
        self.com.meios = list(saida.MEIOS_DE_PAGAMENTO)
        self.com.minutos = {m: 45 + i for i, m in enumerate(self.com.meios)}
        for nome in nomes:
            self.diz(f"quero comprar {nome}")
        final = self.toca(f"ponto:{TALATONA['id']}")
        self.assertEqual(len(self.linhas(final)), 10)
        for inteiro in (*nomes, "Total: 123 450 Kz", TALATONA["endereco"], "45 minutos", "48 minutos", DESISTIR):
            self.assertIn(inteiro, self.texto)
        self.assertGreater(len(self.texto), saida.MAXIMO_DO_TEXTO_COM_BOTOES)
        self.assertLessEqual(len(self.texto), saida.MAXIMO_DO_TEXTO)
        botoes, lista = saida.accao_que_cabe(self.texto, self.botoes, ())
        self.assertEqual(botoes, ())
        self.assertEqual([l["titulo"] for l in lista], ["Confirmar", "Alterar", "Cancelar"])

    def test_dois_toques_no_confirmar_dao_uma_encomenda(self) -> None:
        self.compra()
        confirmar = self.opcao("Confirmar")
        self.toca(confirmar)
        self.toca(confirmar)
        self.assertEqual(len(self.com.encomendas), 1)

    def test_o_stock_que_acabou_ao_confirmar_volta_ao_carrinho_com_a_linha_marcada(self) -> None:
        """Permanente: nao se repete; diz-se o artigo e mostra-se o que ficou."""
        self.diz("quero 2 perfume rosa")
        self.compra()
        confirmar = self.opcao("Confirmar")
        self.com.loja[PERFUME]["livre"] = 0
        final = self.toca(confirmar)
        self.assertIn(TEXTOS_DO_CARRINHO["retirado_sem_stock"], self.texto)
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])
        self.assertEqual(len(self.com.encomendas), 0)


class TestAlterar(ComRevisao):
    def test_abre_a_lista_e_o_carrinho_fica(self) -> None:
        final = self.compra()
        antes = self.linhas(final)
        final = self.toca(self.opcao("Alterar"))
        self.assertEqual(self.texto, TEXTOS_DA_REVISAO["alterar_o_que"])
        self.assertEqual(
            list(self.lista.values()), ["Ponto de levantamento", "Carrinho", "Falar com um colega"]
        )
        self.assertEqual(self.linhas(final), antes)

    def test_mudar_o_ponto_volta_ao_resumo_com_o_mesmo_carrinho(self) -> None:
        self.compra()
        velho = self.opcao("Confirmar")
        self.toca(self.opcao("Alterar"))
        final = self.toca(self.opcao("Ponto de levantamento"))
        self.assertEqual(self.texto, TEXTOS_DO_LEVANTAMENTO["qual_ponto"])
        self.assertEqual([i for i in self.lista if i.startswith("ponto:")], [f"ponto:{p['id']}" for p in (TALATONA, VIANA)])
        # Ate ao toque, o carrinho e o ponto sao os de antes.
        self.assertEqual(final["cart"]["levantamento_ponto_id"], TALATONA["id"])
        final = self.toca(f"ponto:{VIANA['id']}")
        self.assertIn("Levantar em: Loja 2 Viana", self.texto)
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])
        self.assertNotEqual(self.opcao("Confirmar"), velho)
        self.toca(self.opcao("Confirmar"))
        [criada] = [p["corpo"] for p in self.com.pedidos if p["rota"] == CRIAR]
        self.assertEqual(criada["levantamento_ponto_id"], VIANA["id"])

    def test_com_um_ponto_so_diz_se_e_volta_ao_resumo(self) -> None:
        self.com.pontos = [dict(TALATONA)]
        self.diz("quero comprar uma camisa azul")
        self.toca(self.opcao("Alterar"))
        self.toca(self.opcao("Ponto de levantamento"))
        self.assertTrue(self.texto.startswith(TEXTOS_DA_REVISAO["ponto_unico"]), self.texto)
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])

    def test_os_pontos_que_nao_se_leem_deixam_o_carrinho_como_estava(self) -> None:
        """Transitoria: a leitura falhou; o «Confirmar» de antes continua a valer."""
        for falha in ({"sem_ler": 9}, {"avarias": {PROPOR: [503] * 9}}):
            with self.subTest(falha):
                self.nova_conversa(_loja())
                self.compra()
                confirmar = self.opcao("Confirmar")
                self.toca(self.opcao("Alterar"))
                ponto = self.opcao("Ponto de levantamento")
                for campo, valor in falha.items():
                    setattr(self.com, campo, valor)
                final = self.toca(ponto)
                self.assertIn(TEXTOS_DO_CARRINHO["por_actualizar"], self.texto)
                self.assertEqual(self.linhas(final), {CAMISA: 1})
                self.com.sem_ler, self.com.avarias = 0, {}
                self.toca(confirmar)
                self.assertEqual(len(self.com.encomendas), 1)

    def test_o_carrinho_abre_a_lista_de_antes_e_volta_ao_resumo(self) -> None:
        self.diz("quero 2 perfume rosa")
        self.compra()
        self.toca(self.opcao("Alterar"))
        self.toca(self.opcao("Carrinho"))
        self.assertEqual(self.texto, TEXTOS_DO_CARRINHO["mudar_o_que"])
        self.toca(self.opcao("Tirar um artigo"))
        final = self.toca(self.opcao("Perfume Rosa"))
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertIn("Levantar em: Loja Talatona", self.texto)
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])

    def test_so_o_cancelar_larga_o_carrinho(self) -> None:
        self.compra()
        cancelar = self.opcao("Cancelar")
        self.toca(self.opcao("Alterar"))
        self.assertIsNotNone(self.conversa_cart())
        self.toca(cancelar)
        self.assertIsNone(self.conversa_cart())

    def conversa_cart(self) -> Any:
        return self.conversa.grafo.get_state(self.conversa.config).values["cart"]

    def test_escrito_abre_a_mesma_lista(self) -> None:
        for frase in ("alterar", "Quero alterar o pedido", "mudar"):
            with self.subTest(frase):
                self.nova_conversa(_loja())
                self.compra()
                self.diz(frase)
                self.assertEqual(self.texto, TEXTOS_DA_REVISAO["alterar_o_que"])

    def test_alterar_o_carrinho_por_escrito_continua_a_ser_das_quantidades(self) -> None:
        self.compra()
        self.diz("alterar a quantidade")
        self.assertNotEqual(self.texto, TEXTOS_DA_REVISAO["alterar_o_que"])

    def test_quem_afinal_nao_muda_nada_volta_ao_resumo(self) -> None:
        """A pergunta diz que o carrinho fica guardado, e «nao quero mudar» nao o pode largar."""
        for abre in ("Alterar", "Ponto de levantamento", "Carrinho"):
            for dito in ("não", "nada", "voltar", "deixa estar", "não quero mudar", "afinal não quero alterar nada", "está bem assim"):
                with self.subTest(abre=abre, dito=dito):
                    self.nova_conversa(_loja())
                    self.compra()
                    self.toca(self.opcao("Alterar"))
                    if abre != "Alterar":
                        self.toca(self.opcao(abre))
                    final = self.diz(dito)
                    self.assertEqual(self.linhas(final), {CAMISA: 1})
                    self.assertIn("Alterar", self.resumo())

    def test_com_a_lista_aberta_cancelar_continua_a_largar(self) -> None:
        for dito in ("cancelar", "já não quero o pedido"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.compra()
                self.toca(self.opcao("Alterar"))
                self.assertIsNone(self.diz(dito).get("cart"))

    def test_escrever_que_se_muda_o_ponto_abre_os_pontos(self) -> None:
        for dito in ("mudar o ponto de levantamento", "quero alterar o ponto", "posso mudar o local?", "trocar de ponto"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.compra()
                final = self.diz(dito)
                self.assertTrue(any(i.startswith("ponto:") for i in self.lista), self.texto)
                self.assertEqual(self.linhas(final), {CAMISA: 1})

    def test_o_unico_ponto_que_ja_e_outro_nao_passa_por_este(self) -> None:
        self.compra()
        self.com.pontos = [dict(VIANA)]
        self.toca(self.opcao("Alterar"))
        self.toca(self.opcao("Ponto de levantamento"))
        self.assertNotIn(TEXTOS_DA_REVISAO["ponto_unico"], self.texto)
        self.assertIn(FRASE_DO_AVISO["PONTO_INDISPONIVEL"], self.texto)

    def test_uma_lista_antiga_mostra_o_carrinho_de_agora(self) -> None:
        self.compra()
        alterar = self.opcao("Alterar")
        self.diz("quero 2 perfume rosa")
        self.toca(alterar)
        self.assertTrue(self.texto.startswith(TEXTOS_DO_CARRINHO["lista_antiga"]), self.texto)
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])

    def test_dois_toques_abrem_a_mesma_lista(self) -> None:
        self.compra()
        alterar = self.opcao("Alterar")
        self.toca(alterar)
        primeira = self.lista
        self.toca(alterar)
        self.assertEqual(self.lista, primeira)

    def test_com_o_modelo_em_baixo_os_toques_servem(self) -> None:
        detector = DetectorDeDegradacao(relogio=lambda: 0.0)
        self.nova_conversa(_loja(), degradacao=detector)
        self.compra()
        alterar = self.opcao("Alterar")
        for _ in range(20):
            detector.registar_falha(test_com.TENANT, TempoEsgotado("x", "router", 504))
        self.toca(alterar)
        self.assertEqual(self.texto, TEXTOS_DA_REVISAO["alterar_o_que"])

    def test_sem_a_flag_fica_o_mudar_carrinho_e_o_botao_ja_enviado_serve(self) -> None:
        self.nova_conversa(_loja(), revisao=False)
        self.compra()
        self.assertEqual(self.resumo(), ["Confirmar", "Mudar carrinho", "Cancelar"])
        self.assertNotIn(DESISTIR, self.texto)
        self.assertTrue(all("com_prazos" not in p["corpo"] for p in self.com.pedidos))
        cart_id = self.opcao("Confirmar").removeprefix("confirm:")
        self.diz("alterar")
        self.assertNotEqual(self.texto, TEXTOS_DA_REVISAO["alterar_o_que"])
        self.toca(f"cart:rever:{cart_id}")
        self.assertEqual(self.texto, TEXTOS_DA_REVISAO["alterar_o_que"])


class ComDaRevisaoEDosDados(ComDosDados, ComDaRevisao):
    pass


class TestNome(ComDados, ComRevisao):
    """O nome (KAM-394) no resumo e no «Alterar». O valor nunca chega ao AGR: vai a marca dele."""

    COM = ComDaRevisaoEDosDados
    LINHA = f"Nome: {saida.MARCA_DO_NOME}"
    DADOS = {"nome": ("dado", "Zuleica Ndembo"), "numero": ("whatsapp", None)}

    def test_o_resumo_leva_a_marca_e_nunca_o_nome(self) -> None:
        self.com.ficha = dict(self.DADOS)
        self.compra()
        self.assertEqual(self.texto.count(self.LINHA), 1)
        self.assertLess(self.texto.index(self.LINHA), self.texto.index("Camisa Azul"))
        self.assertNotIn("Zuleica", repr(self.conversa.saida.enviadas))

    def test_sem_a_identificacao_nao_ha_nome_nem_linha_dele(self) -> None:
        self.nova_conversa(_loja(), dados_do_cliente=None)
        self.compra()
        self.assertNotIn(saida.MARCA_DO_NOME, self.texto)
        cart = self.opcao("Confirmar").removeprefix("confirm:")
        self.toca(self.opcao("Alterar"))
        self.assertNotIn("Nome", self.lista.values())
        # Uma lista enviada antes de a flag se desligar.
        self.toca(f"cart:nome:{cart}")
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])

    def _abre(self) -> dict[str, Any]:
        self.com.ficha = dict(self.DADOS)
        antes = self.linhas(self.compra())
        self.toca(self.opcao("Alterar"))
        self.assertEqual(
            list(self.lista.values()), ["Nome", "Ponto de levantamento", "Carrinho", "Falar com um colega"]
        )
        self.toca(self.opcao("Nome"))
        self.assertEqual(self.texto, TEXTOS_DA_REVISAO["nome_mudar"])
        self.assertEqual([titulo_do_botao(b) for b in self.botoes], ["Ver o carrinho"])
        return antes

    def test_mudar_o_nome_volta_ao_resumo_com_o_mesmo_carrinho(self) -> None:
        antes = self._abre()
        final = self.escreve("Domingos Kiala")
        self.assertEqual(self.com.ficha["nome"], ("dado", "Domingos Kiala"))
        self.assertEqual(self.linhas(final), antes)
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])
        self.assertIn(self.LINHA, self.texto)
        self.assertNotIn("Kiala", repr(final) + repr(self.conversa.saida.enviadas))
        self.assertNadaEncomendado()
        self.toca(self.opcao("Confirmar"))
        self.assertEqual(self.com.quantas(CRIAR), 1)

    def test_quem_afinal_nao_muda_o_nome_volta_ao_resumo(self) -> None:
        for dito in ("não", "voltar", "deixa estar", "não quero mudar", None):
            with self.subTest(dito=dito):
                self.nova_conversa(_loja())
                antes = self._abre()
                final = self.toca(self.opcao("Ver o carrinho")) if dito is None else self.escreve(dito)
                self.assertEqual(self.linhas(final), antes)
                self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])
                self.assertEqual(self.com.quantas(GUARDAR), 0)
                self.assertNadaEncomendado()

    def test_um_nome_que_nao_serve_pede_se_outra_vez_e_o_resto_fica(self) -> None:
        antes = self._abre()
        for mau in ("12345", "Nome Que Nao Serve"):
            final = self.escreve(mau)
            self.assertEqual([titulo_do_botao(b) for b in self.botoes], ["Ver o carrinho"], mau)
            self.assertEqual(self.linhas(final), antes)
        self.com.caidas = {GUARDAR}
        self.escreve("Domingos Kiala")
        self.assertEqual([titulo_do_botao(b) for b in self.botoes], ["Ver o carrinho"])
        self.com.caidas = set()
        self.escreve("Domingos Kiala")
        self.assertEqual(self.com.ficha["nome"], ("dado", "Domingos Kiala"))
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])

    def test_cancelar_a_meio_larga_o_carrinho(self) -> None:
        self._abre()
        final = self.escreve("cancelar")
        self.assertIsNone(final["cart"])

    def test_escrito_abre_a_mesma_pergunta(self) -> None:
        for dito in ("mudar o nome", "quero trocar o nome do pedido", "o nome está errado", "corrigir o meu nome"):
            with self.subTest(dito=dito):
                self.nova_conversa(_loja())
                self.com.ficha = dict(self.DADOS)
                self.compra()
                self.escreve(dito)
                self.assertEqual(self.texto, TEXTOS_DA_REVISAO["nome_mudar"])

    def test_quem_ainda_nao_deu_os_dados_responde_ao_que_falta(self) -> None:
        self.compra()
        self.toca(self.opcao("Alterar"))
        self.toca(self.opcao("Nome"))
        self.escreve("Domingos Kiala")
        self.assertIn(saida.BOTAO_ESTE_NUMERO, self.botoes)
        self.toca(saida.BOTAO_ESTE_NUMERO)
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])
        self.assertNadaEncomendado()

    def test_a_marca_e_o_tecto_sao_os_do_envio(self) -> None:
        raiz = Path(__file__).resolve().parents[3]
        fonte = (raiz / "packages/core-ts/src/resposta/nome.ts").read_text(encoding="utf-8")
        self.assertIn(f'MARCA_DO_NOME = "{saida.MARCA_DO_NOME}"', fonte)
        self.assertIn(f"MAXIMO_DO_NOME_ENVIADO = {saida.MAXIMO_DO_NOME_ENVIADO};", fonte)

    def test_o_nome_conta_para_o_tecto_dos_botoes(self) -> None:
        botoes = ("cancelar",)
        folga = saida.MAXIMO_DO_NOME_ENVIADO - len(saida.MARCA_DO_NOME)
        justo = self.LINHA + "x" * (saida.MAXIMO_DO_TEXTO_COM_BOTOES - len(self.LINHA) - folga)
        self.assertEqual(saida.accao_que_cabe(justo, botoes, ())[1], ())
        self.assertEqual(len(saida.accao_que_cabe(justo + "x", botoes, ())[1]), 1)


class TestRefazer(ComRevisao):
    def refaz(self) -> dict[str, Any]:
        """O toque, e o ponto: com dois na loja, pergunta-se outra vez."""
        self.toca(REFAZER)
        return self.toca(f"ponto:{TALATONA['id']}")

    def test_um_toque_traz_o_mesmo_carrinho_e_nao_encomenda(self) -> None:
        self.com.pontos = [dict(TALATONA)]
        final = self.toca(REFAZER)
        self.assertTrue(self.texto.startswith(REFEITO), self.texto)
        self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2})
        self.assertNotIn(FRASE_COM_O_CARRINHO["PRICE_CHANGED"], self.texto)
        self.assertEqual(self.resumo(), ["Confirmar", "Alterar", "Cancelar"])
        self.assertNadaEncomendado()
        self.toca(self.opcao("Confirmar"))
        self.assertEqual(len(self.com.encomendas), 1)

    def test_com_dois_pontos_pergunta_se_onde_se_levanta(self) -> None:
        self.toca(REFAZER)
        self.assertTrue(self.texto.startswith(TEXTOS_DA_REVISAO["refeito_sem_artigos"]), self.texto)
        self.assertTrue(any(i.startswith("ponto:") for i in self.lista))
        final = self.toca(f"ponto:{VIANA['id']}")
        self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2})
        self.assertEqual(final["cart"]["refeito_de"], EXPIRADO)

    def test_revalida_o_preco_e_o_stock(self) -> None:
        self.com.pontos = [dict(TALATONA)]
        self.com.loja[CAMISA]["preco"] = 1_300_000
        self.com.loja[PERFUME]["livre"] = 0
        final = self.toca(REFAZER)
        self.assertIn(TEXTOS_DA_REVISAO["preco_do_refeito"], self.texto)
        self.assertEqual(self.texto.count("confirmá-lo"), 1)
        self.assertIn(TEXTOS_DO_CARRINHO["retirado_sem_stock"], self.texto)
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertIn("Total: 13 000 Kz", self.texto)

    def test_sem_nenhum_artigo_diz_o_e_nao_larga_o_carrinho_guardado(self) -> None:
        """Permanente. O carrinho deixado a meio noutra conversa nao e o do pedido (I3)."""
        self.com.pontos = [dict(TALATONA)]
        self.deixar_a_meio()
        for sku in (CAMISA, PERFUME):
            self.com.loja[sku]["livre"] = 0
        final = self.toca(REFAZER)
        self.assertTrue(self.texto.startswith(TEXTOS_DA_REVISAO["refeito_sem_artigos"]), self.texto)
        self.assertIn(FRASE_DO_AVISO["CARRINHO_VAZIO"], self.texto)
        self.assertIsNone(final["cart"])
        self.assertEqual(self.com.estados(), ["aberto"])

    def test_dois_toques_dao_um_carrinho_e_uma_encomenda(self) -> None:
        """Concorrente."""
        self.refaz()
        confirmar = self.opcao("Confirmar")
        self.toca(REFAZER)
        self.assertEqual(self.opcao("Confirmar"), confirmar)
        self.toca(confirmar)
        self.toca(REFAZER)
        self.assertEqual(self.texto, TEXTOS_DA_REVISAO["ja_refeito"])
        self.toca(confirmar)
        self.assertEqual(len(self.com.encomendas), 1)

    def test_o_turno_repetido_mostra_o_mesmo_e_com_outro_total_muda_o_botao(self) -> None:
        self.com.pontos = [dict(TALATONA)]
        self.toca(REFAZER, wamid=O_MESMO)
        texto, confirmar = self.texto, self.opcao("Confirmar")
        final = self.toca(REFAZER, wamid=O_MESMO)
        self.assertEqual((self.texto, self.opcao("Confirmar")), (texto, confirmar))
        self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2})
        self.com.loja[CAMISA]["preco"] = 1_300_000
        self.toca(REFAZER, wamid=O_MESMO)
        self.assertNotEqual(self.opcao("Confirmar"), confirmar)

    def test_com_outro_carrinho_a_espera_esse_fica(self) -> None:
        self.com.pontos = [dict(TALATONA)]
        self.diz("quero um saco arroz")
        final = self.toca(REFAZER)
        self.assertTrue(self.texto.startswith(TEXTOS_DA_REVISAO["por_fechar"]), self.texto)
        self.assertEqual(self.linhas(final), {ARROZ: 1})
        self.assertEqual(self.com.quantas(LER), 0)
        self.toca("cancelar")
        final = self.toca(REFAZER)
        self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2})

    def test_uma_falha_so_repete_se_e_a_queda_diz_se(self) -> None:
        """Transitoria e prazo: nada fica a meio, e o botao continua a servir."""
        for rota in (LER, PROPOR):
            with self.subTest(rota):
                self.nova_conversa(_loja())
                self.com.avarias = {rota: [503] * 9}
                final = self.toca(REFAZER)
                self.assertEqual(self.texto, FRASE_DO_AVISO["FALHA_DE_MOMENTO"])
                self.assertIsNone(final.get("cart"))
                self.com.avarias = {}
                self.assertEqual(self.linhas(self.refaz()), {CAMISA: 1, PERFUME: 2})

    def test_o_pedido_de_outra_pessoa_e_o_que_ja_se_pagou_nao_se_refazem(self) -> None:
        for troca in ({"contactId": "outro"}, {"estado": "paga"}, {"numeroPublico": "AAAA2222"}):
            with self.subTest(troca):
                self.nova_conversa(_loja())
                self.com.expirada.update(troca)
                final = self.toca(REFAZER)
                dito = "ainda_conta" if "estado" in troca else "por_refazer"
                self.assertEqual(self.texto, TEXTOS_DA_REVISAO[dito])
                self.assertIsNone(final.get("cart"))
                self.assertEqual(self.com.quantas(PROPOR), 0)

    def test_um_nome_que_o_renderizador_recusa_sai_e_diz_se(self) -> None:
        self.com.expirada["linhas"][1]["nome"] = "Perfume Rosa a 500 Kz"
        final = self.refaz()
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertIn(TEXTOS_DA_REVISAO["fora_do_pedido"], self.conversa.saida.enviadas[-2][0])

    def test_escrito_vale_pelo_botao_que_esta_no_ecra(self) -> None:
        self.com.pontos = [dict(TALATONA)]
        self.toca(f"pagar:{EXPIRADO}")
        self.assertEqual(self.resumo(), ["Refazer pedido", "Falar com um colega"])
        final = self.diz("refazer pedido")
        self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2})

    def test_escrito_sem_o_botao_traz_o_ultimo_que_expirou(self) -> None:
        """A janela de 24 h fechou: o aviso saiu por um template, sem botao e sem o numero."""
        for dito in ("refazer pedido", "Quero refazer o pedido", "sim, refaz o meu pedido por favor"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.com.pontos = [dict(TALATONA)]
                self.assertEqual(self.linhas(self.diz(dito)), {CAMISA: 1, PERFUME: 2})
                self.assertTrue(self.texto.startswith(REFEITO), self.texto)
                self.assertNadaEncomendado()

    def test_escrito_sem_nenhum_expirado_de_outra_pessoa_ou_com_o_com_em_baixo(self) -> None:
        def outra_pessoa() -> None:
            self.com.expirada["contactId"] = "outro"

        def nenhum() -> None:
            self.com.ha_expirada = False

        def em_baixo() -> None:
            self.com.avarias = {LISTAR: [503] * 9}

        for prepara in (outra_pessoa, nenhum, em_baixo):
            with self.subTest(prepara.__name__):
                self.nova_conversa(_loja())
                prepara()
                final = self.diz("refazer pedido")
                self.assertIsNone(final.get("cart"))
                self.assertTrue(self.texto)
                self.assertEqual(self.com.quantas(PROPOR), 0)

    def test_a_frase_que_os_textos_mandam_escrever_abre_os_pedidos(self) -> None:
        self.com.expirada["estado"] = "paga"
        self.toca(REFAZER)
        self.assertIn("«os meus pedidos»", self.texto)
        self.assertEqual(self.diz("os meus pedidos")["intent"], "encomenda")

    def test_outra_frase_nao_refaz(self) -> None:
        for dito in ("quero refazer o cabelo", "ainda quero o pedido", "refazer a pergunta"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.diz(dito)
                self.assertEqual([p for p in self.com.pedidos if p["corpo"].get("estado") == "expirada"], [])

    def test_o_carrinho_a_espera_que_ficou_sem_stock_diz_so_isso(self) -> None:
        self.com.pontos = [dict(TALATONA)]
        self.diz("quero um saco arroz")
        self.com.loja[ARROZ]["livre"] = 0
        self.toca(REFAZER)
        self.assertNotIn(TEXTOS_DA_REVISAO["por_fechar"], self.texto)
        self.assertIn(FRASE_DO_AVISO["CARRINHO_VAZIO"], self.texto)
        self.assertEqual(self.linhas(self.toca(REFAZER)), {CAMISA: 1, PERFUME: 2})

    def test_a_consulta_do_pedido_expirado_oferece_refazer(self) -> None:
        self.diz(f"como esta o pedido {EXPIRADO}?")
        self.assertIn("terminou", self.texto)
        self.assertEqual(self.resumo(), ["Refazer pedido", "Falar com um colega"])
        self.assertIn(REFAZER, self.botoes)

    def test_sem_a_flag_a_consulta_e_a_de_sempre_e_o_botao_enviado_serve(self) -> None:
        self.nova_conversa(_loja(), revisao=False)
        for turno in ({"texto": f"como esta o pedido {EXPIRADO}?"}, {"botao": f"pagar:{EXPIRADO}"}):
            self.diz(**turno)
            self.assertNotIn(REFAZER, self.botoes)
        self.assertEqual(self.linhas(self.refaz()), {CAMISA: 1, PERFUME: 2})

    def test_sem_o_carrinho_de_varias_linhas_diz_que_nao_se_refaz(self) -> None:
        self.nova_conversa(_loja(), varias_linhas=False, pontos=False, meios=False, revisao=False)
        self.toca(REFAZER)
        self.assertEqual(self.texto, TEXTOS_DA_REVISAO["por_refazer"])

    def test_com_o_modelo_em_baixo_o_toque_serve(self) -> None:
        detector = DetectorDeDegradacao(relogio=lambda: 0.0)
        self.nova_conversa(_loja(), degradacao=detector)
        for _ in range(20):
            detector.registar_falha(test_com.TENANT, TempoEsgotado("x", "router", 504))
        self.assertEqual(self.linhas(self.refaz()), {CAMISA: 1, PERFUME: 2})

    def test_a_encomenda_por_verificar_nao_convida_a_outra(self) -> None:
        self.compra()
        self.com.avarias = {CRIAR: [503] * 9}
        self.conversa.turno(botao=self.opcao("Confirmar"))
        self.com.avarias = {}
        self.toca(REFAZER)
        self.assertIn(FRASE_DO_AVISO["PEDIDO_POR_VERIFICAR"], self.texto)


class TestAvisoDeExpirado(unittest.TestCase):
    def entregar(self, estado: str = "expirada", numero: str | None = NUMERO_PUBLICO, **portas: Any) -> Any:
        lida = enc.ler_resposta(
            {**RESPOSTA, "estado": estado, "cobranca": None, "numeroPublico": numero}, ORDEM
        )
        outbound = OutboundEspiao()
        servidor = com_conversa()
        consumidor = monta(servidor, encomendas=EncomendaFixa(lida), outbound=outbound, **portas)
        paga = envelope_de_paga()
        envelope = {**paga, "type": "order.expired"} if "type" in paga else {**paga, "tipo": "order.expired"}
        envelope["payload"] = {"order_id": ORDEM, "expira_at": "2026-12-23T10:00:00Z"}
        desfecho = asyncio.run(consumidor.entregar(corpo(envelope)))
        self.assertEqual(desfecho.desfecho, "guardado")
        # KAM-477: sai passado um minuto, com os outros que tenham expirado.
        servidor.arquivo[envelope["id"]] = envelope
        servidor.agora += 60
        volta = envelope_cru(
            id="0191f000-0000-7000-8000-0000000004e1", tipo="conversation.notice_held", versao=1,
            agregado={"tipo": "conversation", "id": CONVERSA, "seq": 1},
            payload={"thread_id": f"{TENANT}:{CONTACTO}", "conversation_id": CONVERSA, "contact_id": CONTACTO},
        )
        self.assertEqual(asyncio.run(consumidor.entregar(corpo(volta, event_id=volta["id"]))).desfecho, "aplicado")
        return next((c["notificacao"] for c in outbound.chamadas), None)

    def test_leva_o_botao_de_refazer(self) -> None:
        aviso = self.entregar(revisao=True)
        self.assertEqual(aviso.texto, handlers.TEXTO_DO_EXPIRADO)
        self.assertEqual(aviso.botoes, (f"refazer:{NUMERO_PUBLICO}",))
        [botao], lista = aviso.accao()
        self.assertEqual((botao["titulo"], lista), ("Refazer pedido", ()))
        self.assertEqual(aviso.template, "order_expired")

    def test_sem_a_flag_ou_sem_numero_sai_o_de_sempre(self) -> None:
        sempre = handlers.TEXTOS[("vendedor", "order.expired")]
        casos = ({}, {"revisao": True, "numero": None}, {"meios": True})
        for caso in casos:
            with self.subTest(caso):
                aviso = self.entregar(**caso)
                self.assertEqual((aviso.texto, aviso.botoes), (sempre, ()))

    def test_se_afinal_se_pagou_cala_se(self) -> None:
        self.assertIsNone(self.entregar(revisao=True, estado="paga"))
        # A segunda guarda, que a primeira tapa: quem afinal pagou nunca leva o botao de comprar outra vez.
        paga = enc.ler_resposta({**RESPOSTA, "estado": "paga", "cobranca": None, "numeroPublico": NUMERO_PUBLICO}, ORDEM)
        self.assertEqual(handlers.botoes_de_refazer("order.expired", paga), ())


class TestCondicoes(unittest.TestCase):
    def test_a_duracao_por_extenso(self) -> None:
        for minutos, dito in ((30, "30 minutos"), (60, "1 hora"), (61, "1 hora e 1 minuto"), (1440, "24 horas"), (4320, "72 horas")):
            self.assertEqual(condicoes.duracao(minutos), dito)

    def test_uma_resposta_ilegivel_cala_todas_as_linhas(self) -> None:
        bom = {"meio": "transferencia", "minutos": 60}
        self.assertEqual(len(condicoes.linhas_do_prazo([bom])), 1)
        for mau in ({"meio": "x", "minutos": 60}, {"meio": None, "minutos": 29}, {"meio": None, "minutos": 4321}, {"meio": None, "minutos": True}, {"minutos": "60"}, "x"):
            with self.subTest(mau):
                self.assertEqual(condicoes.linhas_do_prazo([bom, mau]), ())
        for mau in (None, [], "x", {}):
            self.assertEqual(condicoes.linhas_do_prazo(mau), ())

    def test_uma_taxa_ilegivel_ou_a_zero_nao_da_linhas(self) -> None:
        for taxa in ("0", None, "-1", 5, "1.5"):
            self.assertEqual(condicoes.linhas_dos_valores({"subtotal_minor": "100", "entrega_minor": taxa}), ())
        ditas = condicoes.linhas_dos_valores({"subtotal_minor": "100", "entrega_minor": "100", "entrega_zona": None})
        self.assertEqual(ditas, ("Subtotal: 1 Kz", "Taxa de entrega: 1 Kz"))


class TestIds(unittest.TestCase):
    def test_so_os_ids_que_nos_emitimos(self) -> None:
        self.assertEqual(opcao_seleccionada(REFAZER), ("refazer:", EXPIRADO))
        for mau in ("refazer:", "refazer:abc", "refazer:K7Q2M9XA1", "refazer:k7q2m9xa", "refazer:K7Q2M9X'"):
            self.assertIsNone(opcao_seleccionada(mau), mau)

    def test_a_pergunta_de_cada_mensagem(self) -> None:
        self.assertEqual(pergunta_dos_ids(["confirm:a", "cart:rever:a", "cancelar"]), "confirmar")
        self.assertEqual(pergunta_dos_ids(["cart:ponto:a", "cart:mudar:a", "falar_com_humano"]), "alterar_o_pedido")
        self.assertEqual(pergunta_dos_ids(["cart:mudar:a", "falar_com_humano"]), "alterar_o_pedido")
        self.assertEqual(pergunta_dos_ids([REFAZER, "falar_com_humano"]), "refazer_pedido")

    def test_os_titulos_cabem_e_nenhum_texto_leva_digitos(self) -> None:
        for botao in ("cart:rever:a", REFAZER):
            self.assertLessEqual(len(titulo_do_botao(botao)), saida.MAXIMO_DO_TITULO)
        for texto in (*TEXTOS_DA_REVISAO.values(), handlers.TEXTO_DO_EXPIRADO):
            self.assertFalse(any(c.isdigit() for c in texto), texto)

    def test_o_com_que_responde_outra_coisa_nao_passa_por_pedido(self) -> None:
        class Cliente:
            def chamar(self, *_: Any) -> Any:
                return {"contactId": "c", "numeroPublico": EXPIRADO, "estado": "expirada", "linhas": self.linhas}

        cliente = Cliente()
        for linhas in (None, [], ["x"], [linha("a", "A", 0, 1)], [linha("a", "", 1, 1)], [linha("a", "A", 1, 1, precoTipo=None)]):
            cliente.linhas = linhas
            with self.assertRaises(EncomendaExpiradaPorLer):
                EncomendasExpiradas(cliente).ler(tenant_id="t", contact_id="c", turn_id="x", numero=EXPIRADO)
        cliente.linhas = [linha("a", "A", 1, 1), linha("b", "B", 1, 7, origemPreco="cotacao_dono")]
        lida = EncomendasExpiradas(cliente).ler(tenant_id="t", contact_id="C", turn_id="x", numero=EXPIRADO)
        self.assertEqual([l.preco_minor for l in lida.linhas], [1, None])

    def test_a_ultima_expirada_e_so_a_deste_contacto(self) -> None:
        class Cliente:
            def chamar(self, *_: Any) -> Any:
                return self.pagina

        cliente, boa = Cliente(), {"contactId": "c", "numeroPublico": EXPIRADO, "estado": "expirada"}
        for troca, dita in (({}, EXPIRADO), ({"contactId": "outro"}, None), ({"estado": "paga"}, None), ({"numeroPublico": None}, None)):
            cliente.pagina = {"itens": [{**boa, **troca}]}
            with self.subTest(troca):
                self.assertEqual(EncomendasExpiradas(cliente).ultima(tenant_id="t", contact_id="C", turn_id="x"), dita)
        for ma in ({}, {"itens": ["x"]}, {"itens": [{}]}):
            cliente.pagina = ma
            with self.assertRaises(EncomendaExpiradaPorLer):
                EncomendasExpiradas(cliente).ultima(tenant_id="t", contact_id="c", turn_id="x")


if __name__ == "__main__":
    unittest.main()
