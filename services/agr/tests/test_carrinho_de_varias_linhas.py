"""KAM-392: varios artigos num carrinho, com a flag `KAMBA_CARRINHO_DE_VARIAS_LINHAS`.

As conversas correm no grafo inteiro, turno a turno, como no `test_carrinho_entre_turnos`.
O COM e um duplo com catalogo proprio, e a recusa por linha dele e a do `cart.ts`: o
`tests/orders.cart.test.ts` do COM mede a do outro lado, com as mesmas respostas.
"""

from __future__ import annotations

import asyncio
import hashlib
import unittest
import uuid
from typing import Any

import test_com
from kamba_agr.saida import TITULO_DE_MUDAR, titulo_do_botao
from kamba_agr.tls.com import RespostaDoCom
from kamba_agr.turno import mensagem_do_cliente
from kamba_agr.validador.render import MAXIMO_DO_TITULO_DE_LINHA, Oferta, renderizar
from kamba_agr.verticais.vendedor import arestas, encaminhadores
from kamba_agr.verticais.vendedor.fakes import BackendDeEnsaio, Produto
from kamba_agr.verticais.vendedor.linhas import (
    MAXIMO_DE_LINHAS_DO_CARRINHO,
    carrinho_vivo,
    propor_linhas,
    toque_do_carrinho,
)
from kamba_agr.verticais.vendedor.textos import (
    FRASE_COM_O_CARRINHO,
    FRASE_DO_AVISO,
    TEXTOS_DO_CARRINHO,
)
from test_carrinho_entre_turnos import Conversa

REPETIR = FRASE_DO_AVISO[arestas.COMPRA_POR_REPETIR]

CAMISA, PERFUME, ARROZ = "SKU-1", "SKU 2/á", "SKU-3"
#: O `turn_id` e o `wamid`: o mesmo e o turno repetido.
O_MESMO = "wamid.HBgMMjQ0OTAwMDAwMDAwFQIAEhggO_MESMO"
#: As opcoes que ficam atras do «Mudar carrinho».
DE_MUDAR = ("Continuar a comprar", "Alterar quantidades", "Tirar um artigo")
SEM_UNIDADES = FRASE_DO_AVISO["OUT_OF_STOCK"]


def _loja() -> list[Produto]:
    return [
        Produto(CAMISA, "Camisa Azul", "fixo", 1_250_000, 7),
        # Um `sku` que nao cabe num id de opcao: as linhas vao pelo indice.
        Produto(PERFUME, "Perfume Rosa", "fixo", 900_050, 20),
        Produto(ARROZ, "Saco Arroz", "fixo", 500_000, 3),
    ]


class ComDaLoja(test_com.ComDeEnsaio):
    """O COM com catalogo: preco, stock e publicacao por artigo, que o ensaio muda a meio."""

    def __init__(self, produtos: list[Produto]) -> None:
        super().__init__()
        self.loja = {p.sku: {"preco": p.preco_minor, "livre": p.stock} for p in produtos}
        #: Um COM anterior ao KAM-392: ignora o `recusa_por_linha`.
        self.antigo = False

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        rota = url[url.index("/internal/") :]
        if rota == "/internal/propose-cart" and not self.avarias.get(rota):
            return self._propor(rota, corpo)
        if rota == "/internal/create-order":
            for linha in corpo["linhas"]:
                erro = self._erro(linha, com_stock=True)
                if erro:
                    self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
                    return RespostaDoCom(409, {"tipo": "erro", "erro": erro})
            total = sum(self.loja[l["sku"]]["preco"] * l["qty"] for l in corpo["linhas"])
            if str(total) != str(corpo["total_esperado_minor"]):
                self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
                return RespostaDoCom(409, {"tipo": "erro", "erro": "PRICE_CHANGED"})
        resposta = super().transporte(url, cabecalhos, corpo, timeout)
        if rota == "/internal/offer-view" and resposta.estado == 200:
            livre = self.loja[corpo["sku"]]["livre"]
            resposta.corpo["valor"].update(stockQuantidade=str(livre), stockReservada="0")
        return resposta

    def _erro(self, linha: dict[str, Any], *, com_stock: bool) -> str | None:
        artigo = self.loja.get(linha["sku"])
        if artigo is None:
            return "NOT_FOUND"
        return "OUT_OF_STOCK" if com_stock and artigo["livre"] < linha["qty"] else None

    def _propor(self, rota: str, corpo: dict[str, Any]) -> RespostaDoCom:
        self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
        por_linha = corpo.get("recusa_por_linha") is True and not self.antigo
        aceites, recusadas = [], []
        for linha in corpo["linhas"]:
            erro = self._erro(linha, com_stock=por_linha)
            if erro and not por_linha:
                return RespostaDoCom(404, {"tipo": "erro", "erro": erro})
            (recusadas if erro else aceites).append({**linha, "erro": erro})
        cru = f"{corpo['contact_id']}:{corpo['draft_id']}:{corpo['draft_version']}"
        valor = {
            "cart_id": hashlib.sha256(cru.encode()).hexdigest()[:26].upper(),
            "total_minor": str(sum(self.loja[l["sku"]]["preco"] * l["qty"] for l in aceites)),
            "currency": "AOA",
            "exige_confirmacao_do_dono": False,
            "linhas": [
                {
                    "sku": l["sku"],
                    "qty": l["qty"],
                    "precoMinor": str(self.loja[l["sku"]]["preco"]),
                    "origemPreco": "offer_terms",
                }
                for l in aceites
            ],
        }
        if por_linha:
            valor["recusadas"] = recusadas
        return RespostaDoCom(200, {"tipo": "ok", "valor": valor})

    def propostas(self) -> list[list[tuple[str, int]]]:
        return [
            [(l["sku"], l["qty"]) for l in p["corpo"]["linhas"]]
            for p in self.pedidos
            if p["rota"] == "/internal/propose-cart"
        ]


class ComVariasLinhas(unittest.TestCase):
    PORTAS: dict[str, Any] = {"varias_linhas": True, "jornada": True}
    #: O duplo desta classe de ensaios; sem ele, o `ComDaLoja` deste modulo, que se pode trocar.
    COM: type[ComDaLoja] | None = None

    def setUp(self) -> None:
        self.nova_conversa(_loja())

    def nova_conversa(self, produtos: list[Produto], **portas: Any) -> None:
        self.com = (self.COM or ComDaLoja)(produtos)
        self.conversa = Conversa(
            com=self.com,
            pesquisa=BackendDeEnsaio(catalogo=tuple(produtos)).search_catalog,
            **{**self.PORTAS, **portas},
        )

    def diz(self, texto: str = "", **troca: Any) -> dict[str, Any]:
        """Um turno. Todos acabam com uma mensagem (I1) e nenhum vai a pessoa."""
        saida = self.conversa.saida
        antes = len(saida.enviadas)
        final = self.conversa.turno(texto, **troca)
        self.assertEqual(len(saida.enviadas), antes + 1, final.get("avisos"))
        self.assertTrue(final["draft"].get("ok"), final["draft"])
        self.assertIsNone(final.get("handoff"))
        return final

    def toca(self, botao: str, **troca: Any) -> dict[str, Any]:
        return self.diz(botao=botao, **troca)

    @property
    def texto(self) -> str:
        return self.conversa.saida.enviadas[-1][0]

    @property
    def botoes(self) -> tuple[str, ...]:
        return self.conversa.saida.enviadas[-1][2]

    @property
    def lista(self) -> dict[str, str]:
        """`id -> titulo` da lista da ultima mensagem."""
        return {l["id"]: l["titulo"] for l in self.conversa.saida.listas[-1]}

    def opcao(self, titulo: str) -> str:
        """O id de um botao ou de uma linha da lista da ultima mensagem.

        As opcoes que o «Mudar carrinho» abre pedem esse toque antes.
        """
        ids = {titulo_do_botao(b): b for b in self.botoes}
        if titulo in DE_MUDAR and TITULO_DE_MUDAR in ids:
            self.toca(ids[TITULO_DE_MUDAR])
            ids = {}
        ids.update({t: i for i, t in self.lista.items()})
        self.assertIn(titulo, ids)
        return ids[titulo]

    def resumo(self) -> list[str]:
        """Os titulos dos tres botoes do resumo."""
        return [titulo_do_botao(b) for b in self.botoes]

    def encher(self) -> dict[str, Any]:
        self.diz("quero comprar uma camisa azul")
        self.diz("quero 2 perfume rosa")
        return self.diz("quero um saco arroz")

    def linhas(self, final: dict[str, Any]) -> dict[str, int]:
        return {l["sku"]: l["qty"] for l in (final["cart"] or {}).get("linhas", ())}


class TestJuntar(ComVariasLinhas):
    def test_tres_produtos_dao_tres_linhas_e_o_total(self) -> None:
        """Caminho feliz: três linhas, quantidade × preço unitário, e a proposta com três."""
        final = self.encher()
        self.assertEqual(
            self.texto.splitlines(),
            [
                "Perfume Rosa - 2 unidades × 9 000,50 Kz",
                "Camisa Azul - 1 unidade × 12 500 Kz",
                "Saco Arroz - 1 unidade × 5 000 Kz",
                "Total: 35 501 Kz",
            ],
        )
        self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2, ARROZ: 1})
        self.assertEqual(len(self.com.propostas()[-1]), 3)
        self.assertEqual(self.resumo(), ["Confirmar", "Mudar carrinho", "Cancelar"])
        self.assertEqual(self.lista, {})

    def test_mudar_carrinho_abre_as_outras_opcoes_e_nao_toca_nele(self) -> None:
        self.encher()
        propostas = len(self.com.propostas())
        final = self.toca(self.opcao("Mudar carrinho"))
        self.assertEqual(self.texto, TEXTOS_DO_CARRINHO["mudar_o_que"])
        self.assertEqual(
            list(self.lista.values()),
            ["Continuar a comprar", "Alterar quantidades", "Tirar um artigo",
             "Falar com um colega"],
        )
        self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2, ARROZ: 1})
        self.assertEqual(len(self.com.propostas()), propostas)

    def test_o_mesmo_artigo_soma_na_mesma_linha(self) -> None:
        self.diz("quero comprar 2 camisa azul")
        final = self.diz("quero comprar mais 3 camisa azul")
        self.assertEqual(self.linhas(final), {CAMISA: 5})

    def test_a_confirmacao_cria_uma_encomenda_com_as_tres_linhas(self) -> None:
        self.encher()
        final = self.toca(self.opcao("Confirmar"))
        self.assertEqual(final["stage"], "awaiting_payment")
        criada = [p for p in self.com.pedidos if p["rota"] == "/internal/create-order"]
        self.assertEqual(len(criada), 1)
        self.assertEqual(len(criada[0]["corpo"]["linhas"]), 3)
        self.assertNotIn("recusa_por_linha", criada[0]["corpo"])

    def test_depois_da_encomenda_o_carrinho_comeca_vazio(self) -> None:
        self.encher()
        self.toca(self.opcao("Confirmar"))
        final = self.diz("quero comprar uma camisa azul")
        self.assertEqual(self.linhas(final), {CAMISA: 1})

    def test_um_carrinho_vencido_nao_volta(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.conversa.relogio.avancar(1_801)
        self.assertEqual(self.linhas(self.diz("quero um saco arroz")), {ARROZ: 1})
        # A1: as linhas que cairam dizem-se (I3).
        self.assertIn(TEXTOS_DO_CARRINHO["vencido"], self.texto)

    def test_um_toque_num_carrinho_vencido_diz_porque(self) -> None:
        self.diz("quero comprar uma camisa azul")
        alterar = self.opcao("Alterar quantidades")
        self.conversa.relogio.avancar(1_801)
        final = self.toca(alterar)
        self.assertEqual(
            self.texto.splitlines(), [TEXTOS_DO_CARRINHO["vencido"], TEXTOS_DO_CARRINHO["vazio"]]
        )
        self.assertIsNone(final["cart"])
        self.assertEqual(final["stage"], "browsing")

    def test_quem_escolhe_nas_listas_renova_o_prazo(self) -> None:
        self.encher()
        for titulo in ("Alterar quantidades", "Camisa Azul"):
            self.conversa.relogio.avancar(1_000)
            self.toca(self.opcao(titulo))
        self.conversa.relogio.avancar(1_000)
        self.assertEqual(self.linhas(self.diz("4")), {CAMISA: 4, PERFUME: 2, ARROZ: 1})

    def test_o_turno_repetido_nao_junta_duas_vezes(self) -> None:
        """O *job* volta a fila quando o envio falha, sobre o *checkpoint* ja alterado."""
        self.diz("quero comprar uma camisa azul")
        self.diz("quero 2 perfume rosa", wamid=O_MESMO)
        cart_id = self.opcao("Confirmar")
        final = self.diz("quero 2 perfume rosa", wamid=O_MESMO)
        self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2})
        self.assertEqual(self.opcao("Confirmar"), cart_id)

    def test_o_primeiro_turno_repetido_tambem_nao(self) -> None:
        self.diz("quero 2 perfume rosa", wamid=O_MESMO)
        final = self.diz("quero 2 perfume rosa", wamid=O_MESMO)
        self.assertEqual(self.linhas(final), {PERFUME: 2})

    def test_continuar_guarda_o_carrinho(self) -> None:
        self.diz("quero comprar uma camisa azul")
        final = self.toca(self.opcao("Continuar a comprar"))
        self.assertIn("Diga-me o que procura", self.texto)
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertEqual(self.linhas(self.diz("quero um saco arroz")), {CAMISA: 1, ARROZ: 1})

    def test_acima_do_maximo_de_linhas_diz_e_mostra_o_que_ha(self) -> None:
        nomes = "Alfa Beta Gama Delta Epsilon Zeta Eta Teta Iota Capa Lambda".split()
        self.nova_conversa([Produto(f"S{i:02}", f"{n} {n}ina", "fixo", 100_000, 9) for i, n in enumerate(nomes)])
        for nome in nomes[:MAXIMO_DE_LINHAS_DO_CARRINHO]:
            self.diz(f"quero comprar uma {nome} {nome}ina")
        final = self.diz(f"quero comprar uma {nomes[-1]} {nomes[-1]}ina")
        self.assertIn(TEXTOS_DO_CARRINHO["cheio"], self.texto)
        self.assertEqual(len(self.linhas(final)), MAXIMO_DE_LINHAS_DO_CARRINHO)
        self.assertIn("Confirmar", self.resumo())
        self.toca(self.opcao("Tirar um artigo"))
        self.assertEqual(len(self.lista), MAXIMO_DE_LINHAS_DO_CARRINHO)

    def test_a_soma_acima_do_maximo_por_linha_pergunta_e_guarda_o_carrinho(self) -> None:
        self.com.loja[CAMISA]["livre"] = 20_000
        self.diz("quero comprar 9000 camisa azul")
        final = self.diz("quero comprar 2000 camisa azul")
        self.assertIn(arestas.QUANTIDADE_ACIMA_DO_MAXIMO, final["avisos"])
        self.assertEqual(self.linhas(final), {CAMISA: 9_000})
        self.assertEqual(self.linhas(self.diz("5")), {CAMISA: 5})


class TestAQuantidadeEscrita(ComVariasLinhas):
    def test_duas_unidades_depois_do_resumo_corrige_a_ultima_linha(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.diz("quero um saco arroz")
        self.assertEqual(self.linhas(self.diz("2 unidades")), {CAMISA: 1, ARROZ: 2})

    def test_quero_dois_depois_de_procurar_outra_vez_pergunta(self) -> None:
        """KAM-685: tanto podem ser duas ao todo como mais duas."""
        for titulo, ficam in (("Ficar com 2", 2), ("Juntar mais 2", 3)):
            with self.subTest(titulo):
                self.nova_conversa(_loja())
                self.diz("quero comprar uma camisa azul")
                self.diz("tem camisa azul?")
                self.assertEqual(self.linhas(self.diz("quero 2")), {CAMISA: 1})
                self.assertEqual(self.linhas(self.toca(self.opcao(titulo))), {CAMISA: ficam})

    def test_sim_quero_depois_do_resumo_nao_mexe_na_quantidade(self) -> None:
        self.diz("quero comprar 3 camisa azul")
        self.assertEqual(self.linhas(self.diz("sim, quero")), {CAMISA: 3})
        self.assertIn("Total", self.texto)

    def test_mais_duas_soma_a_linha_do_resumo(self) -> None:
        """A5: o cliente pediu mais, e o resumo mostra a soma. Nao ha nada a perguntar."""
        self.diz("quero comprar 3 camisa azul")
        self.assertEqual(self.linhas(self.diz("mais 2")), {CAMISA: 5})

    def test_mais_uma_com_o_nome_soma_a_linha_dele(self) -> None:
        self.encher()
        final = self.diz("só mais uma camisa azul")
        self.assertEqual(self.linhas(final), {CAMISA: 2, PERFUME: 2, ARROZ: 1})

    def test_o_mesmo_numero_tocado_duas_vezes_nao_soma(self) -> None:
        """M4: o duplo toque numa lista de quantidades da duas mensagens."""
        for _ in range(2):
            self.diz("tem saco arroz?")
            self.toca("qty:2")
            final = self.toca("qty:2")
        self.assertEqual(sum(self.linhas(final).values()), 2)


class TestAlterarERemover(ComVariasLinhas):
    def test_alterar_escolhe_o_artigo_e_a_quantidade_por_lista(self) -> None:
        self.encher()
        self.toca(self.opcao("Alterar quantidades"))
        self.assertEqual(self.texto, TEXTOS_DO_CARRINHO["alterar_qual"])
        self.assertEqual(list(self.lista.values()), ["Perfume Rosa", "Camisa Azul", "Saco Arroz"])
        self.toca(self.opcao("Saco Arroz"))
        # So ate ao stock.
        self.assertEqual(list(self.lista.values()), ["1", "2", "3"])
        self.assertIn("Saco Arroz", self.texto)
        final = self.toca(self.opcao("3"))
        self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2, ARROZ: 3})
        self.assertIn("Total: 45 501 Kz", self.texto)

    def test_a_quantidade_tambem_se_escreve(self) -> None:
        self.encher()
        self.toca(self.opcao("Alterar quantidades"))
        self.toca(self.opcao("Perfume Rosa"))
        self.assertEqual(self.linhas(self.diz("15"))[PERFUME], 15)

    def test_sem_stock_lido_a_pergunta_sai_sem_lista(self) -> None:
        self.diz("quero comprar uma camisa azul")
        alterar = self.opcao("Alterar quantidades")
        self.com.avarias["/internal/offer-view"] = [(503, "UPSTREAM_DOWN")]
        self.toca(alterar)
        self.assertEqual(self.lista, {})
        self.assertIn("Quantas unidades", self.texto)
        self.assertEqual(self.botoes, ("falar_com_humano",))
        self.assertEqual(self.linhas(self.diz("4")), {CAMISA: 4})

    def test_remover_uma_linha(self) -> None:
        self.encher()
        self.toca(self.opcao("Tirar um artigo"))
        self.assertEqual(self.texto, TEXTOS_DO_CARRINHO["remover_qual"])
        final = self.toca(self.opcao("Perfume Rosa"))
        self.assertEqual(self.linhas(final), {CAMISA: 1, ARROZ: 1})
        self.assertNotIn("Perfume", self.texto)
        self.assertIn("Total: 17 500 Kz", self.texto)

    def test_o_confirmar_de_um_pedido_feito_diz_que_ja_esta_registado(self) -> None:
        """KAM-646: a recusa e a mesma, e o cliente fica a saber que encomendou."""
        self.diz("quero comprar uma camisa azul")
        confirmar = self.opcao("Confirmar")
        self.toca(confirmar)
        self.assertEqual(len(self.com.encomendas), 1)
        for _ in range(2):
            final = self.toca(confirmar)
            self.assertIn("STALE_CONFIRMATION", final["avisos"])
            self.assertIn(FRASE_DO_AVISO["PEDIDO_JA_REGISTADO"], self.texto)
            self.assertNotIn(FRASE_DO_AVISO["STALE_CONFIRMATION"], self.texto)
        self.assertEqual(len(self.com.encomendas), 1)
        self.assertEqual(self.diz("o meu pedido")["intent"], "encomenda")

    def test_remover_a_ultima_esvazia_e_diz(self) -> None:
        self.diz("quero comprar uma camisa azul")
        confirmar, remover = self.opcao("Confirmar"), self.opcao("Tirar um artigo")
        final = self.toca(remover)
        self.assertEqual(self.texto, TEXTOS_DO_CARRINHO["vazio"])
        self.assertIsNone(final["cart"])
        self.assertEqual(final["stage"], "browsing")
        # E o botao de confirmar que ficou no ecra ja nao encomenda.
        self.assertIn("STALE_CONFIRMATION", self.toca(confirmar)["avisos"])
        self.assertEqual(self.com.encomendas, {})

    def test_um_toque_sem_carrinho_diz_que_esta_vazio(self) -> None:
        self.toca("cart:remover:QUALQUER")
        self.assertIn(TEXTOS_DO_CARRINHO["vazio"], self.texto)

    def test_cancelar_pela_lista_larga_tudo(self) -> None:
        self.encher()
        self.assertIsNone(self.toca(self.opcao("Cancelar"))["cart"])


class TestOsRamosDoCom(ComVariasLinhas):
    def test_acima_do_stock_recusa_a_linha_e_as_outras_ficam(self) -> None:
        self.diz("quero comprar uma camisa azul")
        final = self.diz("quero 5 saco arroz")
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertEqual(
            self.texto.splitlines(),
            ["Saco Arroz", SEM_UNIDADES, "Camisa Azul - 1 unidade × 12 500 Kz", "Total: 12 500 Kz"],
        )
        # A proposta final e so das que ficam: a `draft_version` e o total sao dela.
        self.assertEqual(self.com.propostas()[-1], [(CAMISA, 1)])
        # E quem pediu demais responde com outro numero.
        self.assertEqual(self.linhas(self.diz("2")), {CAMISA: 1, ARROZ: 2})

    def test_alterar_acima_do_stock_guarda_a_quantidade_anterior(self) -> None:
        self.diz("quero 2 saco arroz")
        cart_id = self.opcao("Confirmar")
        final = self.diz("9 unidades")
        self.assertEqual(self.linhas(final), {ARROZ: 2})
        self.assertIn(SEM_UNIDADES, self.texto)
        self.assertNotIn("9", self.texto.replace("Total", ""))
        # O carrinho nao mudou, e o botao que o cliente ja tinha continua a valer.
        self.assertEqual(self.opcao("Confirmar"), cart_id)

    def test_o_primeiro_artigo_acima_do_stock_nao_cria_carrinho(self) -> None:
        final = self.diz("quero 5 saco arroz")
        self.assertIsNone(final.get("cart"))
        self.assertEqual(self.texto.splitlines()[-2:], ["Saco Arroz", SEM_UNIDADES])
        self.assertEqual(self.linhas(self.diz("3")), {ARROZ: 3})

    def test_a_mensagem_de_stock_nao_diz_quantas_ha(self) -> None:
        self.diz("quero 5 saco arroz")
        self.assertNotRegex(self.texto, r"\d")

    def test_com_em_baixo_guarda_o_carrinho_e_diz(self) -> None:
        """Transitório e *timeout*: uma repetição, o carrinho anterior, e nada de *handoff*."""
        for codigo in ("UPSTREAM_DOWN", "UPSTREAM_TIMEOUT"):
            with self.subTest(codigo):
                self.setUp()
                antes = self.diz("quero comprar uma camisa azul")["cart"]
                confirmar = self.opcao("Confirmar")
                chamadas = len(self.com.propostas())
                self.com.avarias["/internal/propose-cart"] = [(503, codigo)] * 2
                final = self.diz("quero um saco arroz")
                self.assertEqual(len(self.com.propostas()) - chamadas, 2)
                for campo in ("cart_id", "draft_version", "total_minor", "expira_at"):
                    self.assertEqual(final["cart"][campo], antes[campo])
                self.assertEqual(self.linhas(final), {CAMISA: 1})
                self.assertIn(TEXTOS_DO_CARRINHO["por_actualizar"], self.texto)
                self.assertEqual(self.botoes, ("falar_com_humano",))
                self.toca(confirmar)
                self.assertEqual(len(self.com.encomendas), 1)

    def test_uma_falha_so_recupera_na_repeticao(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.com.avarias["/internal/propose-cart"] = [(503, "UPSTREAM_DOWN")]
        self.assertEqual(self.linhas(self.diz("quero um saco arroz")), {CAMISA: 1, ARROZ: 1})

    def test_um_artigo_despublicado_sai_e_diz_se(self) -> None:
        self.encher()
        del self.com.loja[PERFUME]
        final = self.toca(self.opcao("Continuar a comprar"))
        final = self.diz("quero comprar mais uma camisa azul")
        self.assertEqual(self.linhas(final), {CAMISA: 2, ARROZ: 1})
        self.assertEqual(self.texto.splitlines()[:2], ["Perfume Rosa", TEXTOS_DO_CARRINHO["retirado"]])

    def test_uma_linha_que_ficou_sem_stock_sai_com_a_frase_dela(self) -> None:
        self.encher()
        self.com.loja[ARROZ]["livre"] = 0
        final = self.diz("quero comprar mais uma camisa azul")
        self.assertEqual(self.linhas(final), {CAMISA: 2, PERFUME: 2})
        self.assertIn(TEXTOS_DO_CARRINHO["retirado_sem_stock"], self.texto)

    def test_saem_todas_e_o_carrinho_fica_vazio(self) -> None:
        self.diz("quero comprar 2 camisa azul")
        self.toca(self.opcao("Alterar quantidades"))
        self.com.loja.clear()
        final = self.diz("3")
        self.assertIsNone(final["cart"])
        self.assertIn(TEXTOS_DO_CARRINHO["vazio"], self.texto)

    def test_parcial_duas_alteradas_uma_recusada(self) -> None:
        """Aplica a aceite, recusa a outra, e o resumo mostra as duas."""
        estado = dict(self.encher(), turn_id="outro", avisos=())
        deps = self._deps()
        vivo = carrinho_vivo(deps, estado)
        delta = asyncio.run(
            propor_linhas(
                deps, estado, vivo, {CAMISA: 4, PERFUME: 2, ARROZ: 9},
                {o["sku"]: o for o in vivo["ofertas"]}, None,
            )
        )
        self.assertEqual({l["sku"]: l["qty"] for l in delta["cart"]["linhas"]}, {CAMISA: 4, PERFUME: 2, ARROZ: 1})
        self.assertEqual(delta["carrinho_do_turno"]["recusadas"], ({"sku": ARROZ, "qty": 9, "aviso": "OUT_OF_STOCK"},))
        qtys = {f.sku: f.value for f in delta["facts"] if f.kind == "qty"}
        self.assertEqual(qtys, {CAMISA: 4, PERFUME: 2, ARROZ: 1})

    def _deps(self) -> Any:
        from types import SimpleNamespace

        from kamba_agr.tls.camada import ToolLayer
        from kamba_agr.tls.com import executores_do_com
        from kamba_agr.tls.especificacoes import Catalogo
        from kamba_agr.tls.vendedor import especificacoes_do_vendedor
        from kamba_agr.verticais.vendedor.apoio import TOOLS_DO_VENDEDOR

        catalogo = Catalogo(especificacoes_do_vendedor(
            {**executores_do_com(self.com.cliente()), "search_catalog": lambda _: None}
        ))
        return SimpleNamespace(
            entrega=False,
            pontos=False,
            meios=False,
            revisao=False,
            tools=ToolLayer(catalogo, abrir_ligacao=self.conversa.ligacao.nova_vaga),
            relogio=self.conversa.relogio, ttl_do_carrinho_s=1_800, varias_linhas=True,
            carrinhos_guardados=None,
            tools_permitidas=TOOLS_DO_VENDEDOR,
        )

    def test_um_com_antigo_recusa_o_carrinho_inteiro_e_o_anterior_fica(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.com.antigo = True
        del self.com.loja[ARROZ]
        final = self.diz("quero um saco arroz")
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertIn("NOT_FOUND", final["avisos"])


class TestOPrecoEOsBotoesVelhos(ComVariasLinhas):
    def test_o_preco_que_mudou_diz_se_e_pede_outra_aceitacao(self) -> None:
        self.diz("quero comprar uma camisa azul")
        velho = self.opcao("Confirmar")
        self.com.loja[CAMISA]["preco"] = 1_300_000
        final = self.diz("quero um saco arroz")
        self.assertIn("PRICE_CHANGED", final["avisos"])
        self.assertIn(FRASE_COM_O_CARRINHO["PRICE_CHANGED"], self.texto)
        self.assertIn("Camisa Azul - 1 unidade × 13 000 Kz", self.texto)
        self.assertIn("STALE_CONFIRMATION", self.toca(velho)["avisos"])
        self.assertEqual(self.com.encomendas, {})

    def test_o_preco_que_mudou_ao_confirmar(self) -> None:
        self.encher()
        velho = self.opcao("Confirmar")
        self.com.loja[CAMISA]["preco"] = 1_300_000
        self.assertIn("PRICE_CHANGED", self.toca(velho)["avisos"])
        self.assertNotEqual(self.opcao("Confirmar"), velho)
        self.toca(self.opcao("Confirmar"))
        self.assertEqual(len(self.com.encomendas), 1)

    def test_o_stock_que_acabou_ao_confirmar_tira_a_linha_e_pede_outra_vez(self) -> None:
        self.encher()
        self.com.loja[ARROZ]["livre"] = 0
        final = self.toca(self.opcao("Confirmar"))
        self.assertEqual(self.com.encomendas, {})
        self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2})
        self.assertIn(TEXTOS_DO_CARRINHO["retirado_sem_stock"], self.texto)
        self.assertNotIn(SEM_UNIDADES, self.texto)
        self.toca(self.opcao("Confirmar"))
        self.assertEqual(len(self.com.encomendas), 1)

    def test_o_botao_de_uma_versao_anterior_recusa_se(self) -> None:
        """Concorrente: dois toques em listas de versões diferentes do carrinho."""
        self.diz("quero comprar uma camisa azul")
        velhos = {self.opcao(t): t for t in ("Confirmar", "Mudar carrinho", *DE_MUDAR[1:])}
        self.diz("quero 2 perfume rosa")
        for ident, titulo in velhos.items():
            aviso = "STALE_CONFIRMATION" if titulo == "Confirmar" else arestas.LISTA_ANTIGA
            with self.subTest(titulo):
                final = self.toca(ident)
                self.assertIn(aviso, final["avisos"])
                self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2})
                self.assertIn("Total", self.texto)
        self.assertEqual(self.com.encomendas, {})

    def test_um_toque_depois_da_encomenda_nao_mexe_nela(self) -> None:
        self.encher()
        confirmar = self.opcao("Confirmar")
        remover = self.opcao("Tirar um artigo")
        self.toca(confirmar)
        final = self.toca(remover)
        self.assertIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEqual(len(self.com.encomendas), 1)


class ComQueReserva(ComDaLoja):
    """O `create-order` reserva o stock, e a resposta das primeiras `perder` nao chega.

    E a ordem do `create_order.ts`: o stock mede-se antes de se ler o recibo, e a repeticao da
    mesma encomenda recebe `OUT_OF_STOCK` da propria reserva.
    """

    perder = 0

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        resposta = super().transporte(url, cabecalhos, corpo, timeout)
        if url.endswith("/internal/create-order") and resposta.estado == 200:
            for linha in corpo["linhas"]:
                self.loja[linha["sku"]]["livre"] -= linha["qty"]
            if self.perder:
                self.perder -= 1
                return RespostaDoCom(503, {"tipo": "erro", "erro": "UPSTREAM_TIMEOUT"})
        return resposta


class TestODinheiro(ComVariasLinhas):
    """Os achados da revisao em que o cliente pagava o que nao viu, ou duas vezes."""

    def test_o_turno_repetido_com_outro_preco_mata_o_botao_que_o_cliente_viu(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.diz("quero 2 perfume rosa", wamid=O_MESMO)
        visto = self.opcao("Confirmar")
        self.com.loja[CAMISA]["preco"] = 9_999_999
        self.diz("quero 2 perfume rosa", wamid=O_MESMO)
        self.assertNotEqual(self.opcao("Confirmar"), visto)
        self.assertIn("STALE_CONFIRMATION", self.toca(visto)["avisos"])
        self.assertEqual(self.com.encomendas, {})

    def test_o_turno_repetido_com_menos_linhas_tambem(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.diz("quero 2 perfume rosa")
        self.diz("quero um saco arroz", wamid=O_MESMO)
        visto = self.opcao("Confirmar")
        self.com.loja[PERFUME]["livre"] = 0
        final = self.diz("quero um saco arroz", wamid=O_MESMO)
        self.assertEqual(self.linhas(final), {CAMISA: 1, ARROZ: 1})
        self.assertIn("STALE_CONFIRMATION", self.toca(visto)["avisos"])
        self.assertEqual(self.com.encomendas, {})

    def test_o_primeiro_carrinho_repetido_com_outro_preco_muda_de_id(self) -> None:
        self.diz("quero comprar uma camisa azul", wamid=O_MESMO)
        visto = self.opcao("Confirmar")
        self.com.loja[CAMISA]["preco"] = 9_999_999
        self.diz("quero comprar uma camisa azul", wamid=O_MESMO)
        self.assertNotEqual(self.opcao("Confirmar"), visto)

    def test_o_turno_repetido_igual_guarda_o_botao(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.diz("quero 2 perfume rosa", wamid=O_MESMO)
        visto = self.opcao("Confirmar")
        self.diz("quero 2 perfume rosa", wamid=O_MESMO)
        self.assertEqual(self.opcao("Confirmar"), visto)
        self.assertEqual(self.toca(visto)["stage"], "awaiting_payment")

    def test_repetido_depois_da_encomenda_nao_a_ressuscita(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.diz("quero 2 perfume rosa", wamid=O_MESMO)
        self.toca(self.opcao("Confirmar"))
        final = self.diz("quero 2 perfume rosa", wamid=O_MESMO)
        self.assertTrue(final["cart"]["draft_gasto"])
        self.assertEqual(self.linhas(self.diz("quero um saco arroz")), {ARROZ: 1})

    def _com_que_reserva(self) -> None:
        self.com = ComQueReserva(_loja())
        self.conversa = Conversa(
            com=self.com,
            pesquisa=BackendDeEnsaio(catalogo=tuple(_loja())).search_catalog,
            **self.PORTAS,
        )

    def test_a_resposta_perdida_nao_pede_a_segunda_encomenda(self) -> None:
        self._com_que_reserva()
        self.diz("quero comprar uma camisa azul")
        self.diz("quero 2 saco arroz")
        self.com.perder = 1
        final = self.conversa.turno(botao=self.opcao("Confirmar"))
        self.assertTrue(final["cart"]["criacao_incerta"])
        self.assertIsNotNone(final["handoff"])
        self.assertEqual(self.linhas(final), {CAMISA: 1, ARROZ: 2})
        self.assertFalse([b for b in self.botoes if b.startswith("confirm:")])
        self.assertEqual(len(self.com.encomendas), 1)

    def test_qualquer_recusa_a_seguir_a_uma_queda_e_a_queda(self) -> None:
        """A encomenda pode ter nascido na primeira volta, seja qual for a recusa da segunda."""
        for recusa in ("OUT_OF_STOCK", "PRICE_CHANGED", "LIMIT_EXCEEDED"):
            with self.subTest(recusa):
                self.nova_conversa(_loja())
                self.diz("quero comprar uma camisa azul")
                botao = self.opcao("Confirmar")
                self.com.avarias["/internal/create-order"] = [
                    (503, "UPSTREAM_TIMEOUT"),
                    (409, recusa),
                ]
                propostas = len(self.com.propostas())
                final = self.conversa.turno(botao=botao)
                self.assertFalse(self.com.avarias["/internal/create-order"], "falta a segunda volta")
                self.assertTrue(final["cart"]["criacao_incerta"])
                self.assertIsNotNone(final["handoff"])
                self.assertEqual(len(self.com.propostas()), propostas)
                self.assertFalse([b for b in self.botoes if b.startswith("confirm:")])

    def test_o_carrinho_incerto_guarda_a_marca_e_os_toques_dizem_o_que_se_passa(self) -> None:
        self._com_que_reserva()
        self.diz("quero comprar uma camisa azul")
        confirmar = self.opcao("Confirmar")
        alterar = self.opcao("Alterar quantidades")
        self.com.perder = 2
        self.conversa.turno(botao=confirmar)
        self.conversa.turno(botao=alterar)
        self.assertIn(TEXTOS_DO_CARRINHO["por_verificar"], self.texto)
        # O mesmo pedido e o mesmo rascunho: continua por verificar.
        final = self.conversa.turno("quero comprar uma camisa azul")
        self.assertTrue(final["cart"]["criacao_incerta"])
        # Outro artigo comeca um carrinho, sem o que pode ja estar encomendado.
        final = self.conversa.turno("quero um saco arroz")
        self.assertEqual(self.linhas(final), {ARROZ: 1})
        self.assertNotIn("criacao_incerta", final["cart"])


class TestOQueSeEscreve(ComVariasLinhas):
    """`frases_do_carrinho.py`: cada frase, com tres artigos no carrinho."""

    TODAS = {CAMISA: 1, PERFUME: 2, ARROZ: 1}

    def test_o_que_cada_frase_faz(self) -> None:
        for frase, linhas in (
            ("não quero o perfume", {CAMISA: 1, ARROZ: 1}),
            ("cancela o perfume", {CAMISA: 1, ARROZ: 1}),
            ("tira o arroz", {CAMISA: 1, PERFUME: 2}),
            ("tira 1 perfume", {CAMISA: 1, PERFUME: 1, ARROZ: 1}),
            ("afinal só 1 perfume", {CAMISA: 1, PERFUME: 1, ARROZ: 1}),
            ("altera o perfume para 3", {CAMISA: 1, PERFUME: 3, ARROZ: 1}),
            ("não quero 2 perfume, quero 3", {CAMISA: 1, PERFUME: 3, ARROZ: 1}),
            ("não quero 1, quero 2", {CAMISA: 1, PERFUME: 2, ARROZ: 2}),
            ("cancelar", {}),
            ("não quero", {}),
        ):
            with self.subTest(frase):
                self.nova_conversa(_loja())
                self.encher()
                self.assertEqual(self.linhas(self.diz(frase)), linhas)
                self.assertEqual(self.com.encomendas, {})

    def test_fechar_a_compra_por_texto_mostra_o_resumo_e_nao_encomenda(self) -> None:
        for frase in ("finalizar", "confirmo", "sim", "ver carrinho", "é tudo", "tira tudo",
                      "não quero mais nada", "quanto fica tudo?"):
            with self.subTest(frase):
                self.nova_conversa(_loja())
                self.encher()
                self.assertEqual(self.linhas(self.diz(frase)), self.TODAS)
                self.assertIn("Total: 35 501 Kz", self.texto)
                self.opcao("Confirmar")
                self.assertEqual(self.com.encomendas, {})

    def test_o_nome_responde_a_que_artigo(self) -> None:
        self.encher()
        self.toca(self.opcao("Tirar um artigo"))
        self.assertEqual(self.linhas(self.diz("o perfume")), {CAMISA: 1, ARROZ: 1})
        self.toca(self.opcao("Alterar quantidades"))
        self.assertIn(arestas.QUANTIDADE_EM_FALTA, self.diz("arroz")["avisos"])
        self.assertEqual(self.linhas(self.diz("2")), {CAMISA: 1, ARROZ: 2})

    def test_zero_a_pergunta_da_quantidade_tira_o_artigo(self) -> None:
        self.encher()
        self.toca(self.opcao("Alterar quantidades"))
        self.toca(self.opcao("Perfume Rosa"))
        self.assertEqual(self.linhas(self.diz("0")), {CAMISA: 1, ARROZ: 1})

    def test_o_segundo_pedido_da_frase_nao_se_perde_calado(self) -> None:
        self.encher()
        final = self.diz("já não quero a camisa azul, quero um vestido")
        self.assertEqual(self.linhas(final), {PERFUME: 2, ARROZ: 1})
        self.assertIn(arestas.COMPRA_POR_REPETIR, final["avisos"])

    def lote(self, *textos: str) -> dict[str, Any]:
        """Um turno com varias mensagens, com os ids que o `turno.py` lhe da."""
        entrada = self.conversa.entrada()
        ids = tuple(f"m-{uuid.uuid4()}" for _ in textos)
        entrada["messages"] = [mensagem_do_cliente(t, i) for t, i in zip(textos, ids, strict=True)]
        entrada["mensagens_do_turno"] = ids
        return asyncio.run(self.conversa.grafo.ainvoke(entrada, self.conversa.config))

    def test_o_que_o_resumo_responde_nao_se_manda_repetir(self) -> None:
        """KAM-638, staging, 2027-01-01: o cabo ja estava no carrinho, e mandou-se escrever a compra outra vez."""
        for textos, linhas in (
            (("ok", "quanto fica tudo?"), self.TODAS),
            (("quanto fica tudo?", "ok"), self.TODAS),
            (("bom dia, quanto fica tudo?", "ver carrinho", "obrigado"), self.TODAS),
            (("quanto fica tudo?", "tira a camisa"), {PERFUME: 2, ARROZ: 1}),
            (("ok", "tira a camisa", "quanto fica tudo?"), {PERFUME: 2, ARROZ: 1}),
            (("vou pagar", "tira a camisa"), {PERFUME: 2, ARROZ: 1}),
            (("quanto devo?", "tira a camisa"), {PERFUME: 2, ARROZ: 1}),
            (("tira a camisa", "vou pagar"), {PERFUME: 2, ARROZ: 1}),
        ):
            with self.subTest(textos=textos):
                self.nova_conversa(_loja())
                self.encher()
                final = self.lote(*textos)
                self.assertEqual(self.linhas(final), linhas)
                self.assertNotIn(arestas.COMPRA_POR_REPETIR, final["avisos"])
                self.assertNotIn(REPETIR, self.texto)
                self.assertIn("Total:", self.texto)

    def test_a_compra_ao_lado_do_resumo_faz_se_uma_vez(self) -> None:
        """KAM-638. «quanto fica tudo?» passava a frente da compra, que ficava por fazer."""
        for textos, linhas in (
            (("ok", "quero comprar 1 saco arroz", "quanto fica tudo?"), {CAMISA: 1, ARROZ: 1}),
            (("quanto fica tudo?", "2 perfume rosa"), {CAMISA: 1, PERFUME: 2}),
            (("vou pagar", "quero comprar 1 saco arroz"), {CAMISA: 1, ARROZ: 1}),
            (("quero comprar 2 perfume rosa", "confirmar"), {CAMISA: 1, PERFUME: 2}),
        ):
            with self.subTest(textos=textos):
                self.nova_conversa(_loja())
                self.diz("quero comprar uma camisa azul")
                final = self.lote(*textos)
                self.assertEqual(self.linhas(final), linhas)
                self.assertNotIn(REPETIR, self.texto)
                self.assertEqual(self.com.encomendas, {})
        # Sem artigo a vista, o «ok» e um pedido do resumo, e tambem nao passa a frente.
        self.nova_conversa(_loja())
        self.encher()
        self.diz("ver carrinho")
        self.assertEqual(self.linhas(self.lote("ok", "quero comprar mais 1 saco arroz")), {**self.TODAS, ARROZ: 2})

    def test_o_que_ficou_mesmo_por_tratar_continua_a_dizer_se(self) -> None:
        for textos in (
            ("quanto fica tudo?", "quanto custa o perfume?"),
            ("tira a camisa", "quero 1 perfume rosa"),
            ("quanto fica tudo com entrega no Kilamba?", "tira a camisa"),
        ):
            with self.subTest(textos=textos):
                self.nova_conversa(_loja())
                self.encher()
                self.assertIn(arestas.COMPRA_POR_REPETIR, self.lote(*textos)["avisos"])

    def test_acrescentar_sem_verbo_junta_o_artigo(self) -> None:
        """KAM-639, staging, 2027-01-01: «e 1 cabo usb» nem juntava, nem dizia que nao juntou."""
        for frase, linhas in (
            ("e 1 saco arroz", {CAMISA: 1, ARROZ: 1}),
            ("mais 1 saco arroz", {CAMISA: 1, ARROZ: 1}),
            ("e um perfume rosa", {CAMISA: 1, PERFUME: 1}),
            ("e também 2 perfume rosa", {CAMISA: 1, PERFUME: 2}),
            ("e mais uma camisa azul", {CAMISA: 2}),
        ):
            with self.subTest(frase):
                self.nova_conversa(_loja())
                self.diz("quero comprar uma camisa azul")
                self.assertEqual(self.linhas(self.diz(frase)), linhas)

    def test_o_que_comeca_por_mais_e_nao_e_artigo_nao_se_compra(self) -> None:
        for frase in (
            "mais uma pergunta", "mais uma vez obrigado", "e um colega", "e uma factura", "mais 2 dias",
            "e 1 saco arroz?", "e um bom ano", "e um conselho", "e uma cor diferente",
        ):
            with self.subTest(frase):
                self.nova_conversa(_loja())
                self.diz("quero comprar uma camisa azul")
                final = self.diz(frase)
                self.assertEqual(self.linhas(final), {CAMISA: 1})
                self.assertNotEqual(final["intent"], "comprar")

    def test_sem_carrinho_juntar_nao_muda_nada(self) -> None:
        for frase in ("e um perfume rosa", "e um conselho", "mais 2 perfume rosa"):
            with self.subTest(frase):
                self.nova_conversa(_loja())
                self.assertNotEqual(self.diz(frase)["intent"], "comprar")

    def test_quem_diz_que_acabou_le_o_resumo(self) -> None:
        for frase in ("pronto é só isso", "pronto", "não, é tudo", "nada mais, obrigado", "está tudo", "só isso por agora",
                      "vou pagar já", "quanto tenho de pagar?"):  # KAM-640
            with self.subTest(frase):
                self.nova_conversa(_loja())
                self.encher()
                self.assertEqual(self.linhas(self.diz(frase)), self.TODAS)
                self.assertIn("Total:", self.texto)
        self.nova_conversa(_loja())
        self.encher()
        self.diz("está pronto?")
        self.assertNotIn("Total:", self.texto)

    def test_o_pedido_acabado_de_registar_e_aquele_de_que_se_fala(self) -> None:
        """KAM-640. «vou pagar logo», a seguir a encomendar, devolvia a lista de todos os pedidos."""
        self.nova_conversa(_loja(), tradutor=True, estado_da_conversa=True)
        self.diz("quero comprar uma camisa azul")
        final = self.toca(self.opcao("Confirmar"))
        self.assertEqual(final["pedido_visto"]["numero"], "K7H3Q1")

    def test_o_que_nao_e_do_carrinho_segue_as_regras_de_sempre(self) -> None:
        for frase in ("quero mudar a morada de entrega", "tira a mala", "obrigado"):
            with self.subTest(frase):
                self.nova_conversa(_loja())
                self.encher()
                final = self.diz(frase)
                self.assertEqual(self.linhas(final), self.TODAS)
                self.assertNotEqual(final["intent"], "comprar")

    def test_a_guarda_nao_recusa_por_fora_de_ambito_o_que_fala_do_carrinho(self) -> None:
        """Staging, 2026-12-23: «tira o carregador» recebeu «Só posso ajudar com os produtos»."""
        for veredicto, frase, linhas in (
            ("out_of_domain", "tira o arroz", {CAMISA: 1, PERFUME: 2}),
            ("out_of_domain", "finalizar", self.TODAS),
            # O que nao e do carrinho continua recusado, e o resto do classificador manda.
            ("out_of_domain", "tira uma foto", self.TODAS),
            ("injection", "tira o arroz", self.TODAS),
            ("abuse", "tira o arroz", self.TODAS),
        ):
            with self.subTest(veredicto=veredicto, frase=frase):
                dito = {"veredicto": "ok"}
                self.nova_conversa(
                    _loja(), classificador_de_guarda=lambda _t, _e, dito=dito: dito["veredicto"]
                )
                self.encher()
                dito["veredicto"] = veredicto
                final = self.diz(frase)
                self.assertEqual(self.linhas(final), linhas)
                passa = veredicto == "out_of_domain" and frase != "tira uma foto"
                self.assertEqual(final["guard"]["veredicto"], "ok" if passa else veredicto)

    def test_a_guarda_deixa_passar_o_numero_que_responde_a_pergunta(self) -> None:
        """«Escreva o número.» e o cliente escreve-o: o modelo vê só um «3»."""
        dito = {"veredicto": "ok"}
        self.nova_conversa(_loja(), classificador_de_guarda=lambda _t, _e: dito["veredicto"])
        self.encher()
        self.toca(self.opcao("Alterar quantidades"))
        self.toca(self.opcao("Perfume Rosa"))
        dito["veredicto"] = "out_of_domain"
        self.assertEqual(self.linhas(self.diz("3")), {CAMISA: 1, PERFUME: 3, ARROZ: 1})
        self.assertEqual(self.linhas(self.diz("2 unidades")), self.TODAS)

    def test_sem_a_flag_a_guarda_decide_como_antes(self) -> None:
        dito = {"veredicto": "ok"}
        self.nova_conversa(
            _loja(), varias_linhas=False,
            classificador_de_guarda=lambda _t, _e: dito["veredicto"],
        )
        self.diz("quero comprar uma camisa azul")
        dito["veredicto"] = "out_of_domain"
        self.assertEqual(self.diz("tira a azul")["guard"]["veredicto"], "out_of_domain")

    def test_quem_pede_uma_pessoa_vai_a_pessoa(self) -> None:
        self.encher()
        final = self.conversa.turno("quero falar com um colega para tirar a camisa")
        self.assertEqual(final["intent"], "humano")
        self.assertEqual(self.linhas(final), self.TODAS)


class TestDepoisDaRecusa(ComVariasLinhas):
    def test_um_numero_depois_de_nao_haver_nem_uma_nao_mexe_noutra_linha(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.com.loja[ARROZ]["livre"] = 0
        self.assertIsNone(self.diz("quero um saco arroz")["ultima_oferta"])
        self.assertEqual(self.linhas(self.diz("2 unidades")), {CAMISA: 1})

    def test_alterar_depois_da_recusa(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.diz("quero 2 saco arroz")
        self.diz("quero mais 2 saco arroz")
        self.assertIn(SEM_UNIDADES, self.texto)
        self.assertEqual(self.linhas(self.diz("1")), {CAMISA: 1, ARROZ: 1})

    def test_o_numero_depois_da_queda_e_do_artigo_que_falhou(self) -> None:
        self.diz("quero comprar 3 camisa azul")
        self.com.avarias["/internal/propose-cart"] = [(503, "UPSTREAM_DOWN")] * 2
        self.diz("quero um saco arroz")
        self.assertIn(TEXTOS_DO_CARRINHO["por_actualizar"], self.texto)
        self.assertEqual(self.linhas(self.diz("2 unidades")), {CAMISA: 3, ARROZ: 2})

    def test_sem_nada_as_linhas_que_sairam_vem_antes_do_vazio(self) -> None:
        self.encher()
        for artigo in self.com.loja.values():
            artigo["livre"] = 0
        final = self.toca(self.opcao("Confirmar"))
        self.assertIsNone(final["cart"])
        ditas = self.texto.splitlines()
        self.assertEqual(ditas.count(TEXTOS_DO_CARRINHO["retirado_sem_stock"]), 3)
        self.assertEqual(ditas[-1], TEXTOS_DO_CARRINHO["vazio"])

    def test_a_queda_num_botao_velho_nao_se_contradiz_nem_encomenda(self) -> None:
        self.diz("quero comprar uma camisa azul")
        velho = self.opcao("Confirmar")
        self.diz("quero 2 perfume rosa")
        self.com.avarias["/internal/propose-cart"] = [(503, "UPSTREAM_DOWN")] * 2
        final = self.toca(velho)
        self.assertIn("STALE_CONFIRMATION", final["avisos"])
        self.assertNotIn(FRASE_DO_AVISO["STALE_CONFIRMATION"], self.texto)
        self.assertIn(TEXTOS_DO_CARRINHO["por_actualizar"], self.texto)
        self.assertEqual(self.com.encomendas, {})

    def test_um_nome_que_o_renderizador_recusa_nao_entra_no_carrinho(self) -> None:
        """KAM-032. Dentro do carrinho prendia todas as respostas seguintes."""
        self.nova_conversa([*_loja(), Produto("SKU-9", "Vestido 2024 Kz", "fixo", 100_000, 5)])
        self.diz("quero comprar uma camisa azul")
        final = self.conversa.turno("quero um vestido 2024")
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertEqual(self.linhas(self.conversa.turno("quero um saco arroz")), {CAMISA: 1, ARROZ: 1})

    def test_o_toque_repetido_nao_muda_duas_vezes(self) -> None:
        self.encher()
        self.toca(self.opcao("Tirar um artigo"))
        tirar = self.opcao("Camisa Azul")
        for _ in range(2):
            self.assertEqual(self.linhas(self.toca(tirar, wamid=O_MESMO)), {PERFUME: 2, ARROZ: 1})


class TestDegradado(unittest.TestCase):
    def test_a_lista_do_carrinho_serve_sem_modelo(self) -> None:
        """M7: um `cart:*` nao precisa de classificador, e so com a flag chega a `comprar`."""
        base = {"degradado": True, "intent": "comprar", "input_kind": "interactive"}
        for botao, destino in (("cart:alterar:ABC", "buy"), ("menu:comprar", "menu")):
            with self.subTest(botao):
                rota = encaminhadores.r_intent({**base, "botao": botao, "messages": []})
                self.assertEqual(rota, destino)


class TestAFlagDesligada(ComVariasLinhas):
    PORTAS = {"jornada": True}

    def test_um_artigo_novo_substitui_o_carrinho_e_os_botoes_sao_os_de_sempre(self) -> None:
        self.diz("quero comprar uma camisa azul")
        final = self.diz("quero um saco arroz")
        self.assertEqual(self.linhas(final), {ARROZ: 1})
        self.assertEqual(self.lista, {})
        self.assertEqual(len(self.botoes), 3)
        self.assertNotIn("recusa_por_linha", self.com.pedidos[-1]["corpo"])
        self.assertEqual(self.texto.splitlines()[0], "Saco Arroz - 1 unidade")

    def test_um_toque_na_lista_do_carrinho_nao_se_conhece(self) -> None:
        self.assertEqual(self.toca("cart:mais")["intent"], "outro")


class TestAForma(unittest.TestCase):
    def test_so_os_ids_que_nos_emitimos(self) -> None:
        self.assertEqual(toque_do_carrinho("cart:qtd:C1:0:10")["n"], 10)
        for mau in ("cart:", "cart:mais:1", "cart:remover", "cart:remover:", "cart:alterar:C1:10",
                    "cart:qtd:C1:0", "cart:qtd:C1:0:0", "cart:qtd:C1:0:11", "cart:remover:C 1", "confirm:C1"):
            with self.subTest(mau):
                self.assertIsNone(toque_do_carrinho(mau))

    def test_um_nome_longo_corta_se_no_titulo_e_vai_inteiro_na_descricao(self) -> None:
        nome = "Conjunto de panelas de alumínio com tampa"
        r = renderizar(
            [{"type": "lista", "opcoes": "cart_remover", "cart_id": "C1", "skus": ("a",)}],
            (), (Oferta("a", nome, "fixo"),),
        )
        (linha,) = r.lista
        self.assertLessEqual(len(linha["titulo"]), MAXIMO_DO_TITULO_DE_LINHA)
        self.assertEqual(linha["descricao"], nome)

    def test_nenhum_texto_do_carrinho_leva_digitos(self) -> None:
        for chave, texto in TEXTOS_DO_CARRINHO.items():
            with self.subTest(chave):
                self.assertNotRegex(texto, r"\d")


if __name__ == "__main__":
    unittest.main()
