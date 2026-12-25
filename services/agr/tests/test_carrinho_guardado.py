"""KAM-393: o carrinho guardado no COM volta com o cliente, com `KAMBA_CARRINHO_GUARDADO`.

As conversas correm no grafo inteiro, como no `test_carrinho_de_varias_linhas`, e o COM e o
duplo dele com as tres rotas do carrinho guardado. O outro lado mede-se em
`db/tests_entrada/test_carrinho_guardado.py`, contra a base e com o `server.ts`.
"""

from __future__ import annotations

import asyncio
import unittest
import uuid
from typing import Any

import test_com
from kamba_agr.carrinhos_guardados import CarrinhoPorLer, CarrinhosGuardados
from kamba_agr.degradacao import DetectorDeDegradacao
from kamba_agr.llm.erros import TempoEsgotado
from kamba_agr.meios_da_encomenda import MeiosPeloCom
from kamba_agr.saida import titulo_do_botao
from kamba_agr.tls.com import RespostaDoCom
from kamba_agr.verticais.vendedor.guardado import (
    botao_do_lembrete,
    pede_o_carrinho,
    resposta_ao_lembrete,
)
from kamba_agr.verticais.vendedor.leitura import largou_o_carrinho
from kamba_agr.verticais.vendedor.textos import (
    FRASE_COM_O_CARRINHO,
    FRASE_DO_AVISO,
    TEXTOS_DA_JORNADA,
    TEXTOS_DO_CARRINHO,
)
from test_carrinho_de_varias_linhas import (
    ARROZ,
    CAMISA,
    O_MESMO,
    PERFUME,
    ComDaLoja,
    ComVariasLinhas,
    _loja,
)
from test_meio_de_pagamento import ComDosMeios
from test_ponto_de_levantamento import TALATONA, VIANA, ComDosPontos

GUARDADO = FRASE_COM_O_CARRINHO["CARRINHO_GUARDADO"]
VAZIO = FRASE_DO_AVISO["CARRINHO_VAZIO"]
LARGADO = FRASE_DO_AVISO["CARRINHO_LARGADO"]
MOMENTO = FRASE_DO_AVISO["FALHA_DE_MOMENTO"]
SAVE, SAVED, DROP = "/internal/save-cart", "/internal/saved-cart", "/internal/drop-cart"
UM_DIA = 86_400


class ComGuardados(ComDaLoja):
    """O `ComDaLoja` com as tres rotas, pelas regras do `carrinhos/guardados.ts`."""

    def __init__(self, produtos: Any) -> None:
        super().__init__(produtos)
        self.nomes = {p.sku: (p.designacao, p.preco_tipo) for p in produtos}
        self.registos: list[dict[str, Any]] = []
        self.caidas: set[str] = set()
        self.apagados: set[str] = set()
        self.lembrado = False
        #: O contacto encomendou depois de mexer no aberto: o COM ja nao o oferece.
        self.encomendou = False

    @property
    def aberto(self) -> dict[str, Any] | None:
        return next((r for r in self.registos if r["estado"] == "aberto"), None)

    def estados(self) -> list[str]:
        return [r["estado"] for r in self.registos]

    def quantas(self, rota: str) -> int:
        return sum(p["rota"] == rota for p in self.pedidos)

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        rota = url[url.index("/internal/") :]
        if rota in (SAVE, SAVED, DROP):
            self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
            if rota in self.caidas:
                return RespostaDoCom(503, {"tipo": "erro", "erro": "UPSTREAM_DOWN"})
            tratar = {SAVE: self._guardar, SAVED: self._ler, DROP: self._largar}[rota]
            return RespostaDoCom(200, {"tipo": "ok", "valor": tratar(corpo)})
        resposta = super().transporte(url, cabecalhos, corpo, timeout)
        aberto = self.aberto
        if rota == "/internal/create-order" and resposta.estado == 200 and aberto is not None:
            if aberto["draft_id"] == corpo["draft_id"]:
                aberto["estado"] = "encomendado"
            else:
                self.encomendou = True
        return resposta

    def _guardar(self, corpo: dict[str, Any]) -> dict[str, Any]:
        if any(r["draft_id"] == corpo["draft_id"] and r["estado"] == "encomendado" for r in self.registos):
            return {"guardadoId": None, "substituiu": False}
        aberto = self.aberto
        substituiu = False
        if aberto is not None and corpo["guardado_id"] != aberto["id"] and corpo["draft_id"] != aberto["draft_id"]:
            aberto["estado"] = "substituido"
            aberto, substituiu = None, not self.encomendou
        self.encomendou = False
        if aberto is None:
            aberto = {"id": str(uuid.uuid4()), "estado": "aberto"}
            self.registos.append(aberto)
        aberto.update(draft_id=corpo["draft_id"], total=corpo["total_minor"], linhas=corpo["linhas"])
        return {"guardadoId": aberto["id"], "substituiu": substituiu}

    def _ler(self, corpo: dict[str, Any]) -> dict[str, Any]:
        aberto = self.aberto
        if aberto is None or self.encomendou:
            return {"carrinho": None}
        return {
            "carrinho": {
                "guardadoId": aberto["id"],
                "totalMinor": aberto["total"],
                "mexidoAt": "2026-12-24T10:00:00.000Z",
                "expiraAt": "2026-12-31T10:00:00.000Z",
                "apagadas": sum(l["sku"] in self.apagados for l in aberto["linhas"]),
                "lembrado": self.lembrado,
                "linhas": [
                    {
                        "sku": l["sku"],
                        "nome": self.nomes[l["sku"]][0],
                        "precoTipo": self.nomes[l["sku"]][1],
                        "qty": l["qty"],
                        "precoMinor": l["preco_minor"],
                    }
                    for l in aberto["linhas"]
                    if l["sku"] not in self.apagados
                ],
            }
        }

    def _largar(self, corpo: dict[str, Any]) -> dict[str, Any]:
        pedido = corpo.get("guardado_id")
        aberto = self.aberto
        if aberto is None or pedido not in (None, aberto["id"]):
            return {"largado": any(r["id"] == pedido and r["estado"] == "largado" for r in self.registos)}
        aberto["estado"] = "largado"
        return {"largado": True}


class ComCarrinhoGuardado(ComVariasLinhas):
    COM = ComGuardados

    def nova_conversa(self, produtos: Any, **portas: Any) -> None:
        porta = CarrinhosGuardados(_ClienteDaConversa(self), aviso=self.registar)
        super().nova_conversa(produtos, **{"carrinhos_guardados": porta, **portas})

    def setUp(self) -> None:
        self.registados: list[str] = []
        super().setUp()

    def registar(self, motivo: str) -> None:
        self.registados.append(motivo)

    def passa(self, segundos: float = UM_DIA) -> None:
        self.conversa.relogio.agora += segundos

    def deixar_a_meio(self) -> str:
        """Tres artigos no carrinho, e o cliente cala-se um dia. Devolve o «Confirmar» velho."""
        self.encher()
        confirmar = self.opcao("Confirmar")
        self.passa()
        return confirmar


    def lote(self, *textos: str) -> None:
        entrada = self.conversa.entrada()
        ids = tuple(f"m{i}" for i in range(len(textos)))
        entrada["messages"] = [{"role": "user", "content": t, "id": m} for m, t in zip(ids, textos, strict=True)]
        entrada["mensagens_do_turno"] = ids
        asyncio.run(self.conversa.grafo.ainvoke(entrada, self.conversa.config))


class _ClienteDaConversa:
    """O cliente do COM desta conversa, que so nasce depois da porta."""

    def __init__(self, caso: ComCarrinhoGuardado) -> None:
        self.caso = caso

    def chamar(self, *args: Any) -> Any:
        return self.caso.com.cliente().chamar(*args)


class TestGuardar(ComCarrinhoGuardado):
    def test_cada_mudanca_guarda_no_mesmo_registo(self) -> None:
        final = self.encher()
        self.assertEqual(self.com.estados(), ["aberto"])
        self.assertEqual(
            self.com.aberto["linhas"],
            [
                {"sku": PERFUME, "qty": 2, "preco_minor": "900050"},
                {"sku": CAMISA, "qty": 1, "preco_minor": "1250000"},
                {"sku": ARROZ, "qty": 1, "preco_minor": "500000"},
            ],
        )
        self.assertEqual(self.com.aberto["total"], "3550100")
        self.assertEqual(final["cart"]["guardado_id"], self.com.aberto["id"])

    def test_remover_o_ultimo_artigo_larga_o_guardado(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.toca(self.opcao("Tirar um artigo"))
        self.assertEqual(self.com.estados(), ["largado"])

    def test_cancelar_larga_o_guardado_a_vista_ou_vencido(self) -> None:
        for espera in (0, UM_DIA):
            for forma in ({"botao": "cancelar"}, {"texto": "cancelar"}):
                with self.subTest(espera=espera, **forma):
                    self.nova_conversa(_loja())
                    self.encher()
                    self.passa(espera)
                    self.diz(**forma)
                    self.assertEqual(self.com.estados(), ["largado"])
                    self.assertNotIn("Não tem", self.texto)

    def test_a_encomenda_fecha_o_e_a_compra_seguinte_abre_outro(self) -> None:
        self.encher()
        self.toca(self.opcao("Confirmar"))
        self.assertEqual(self.com.estados(), ["encomendado"])
        self.diz("quero comprar uma camisa azul")
        self.assertEqual(self.com.estados(), ["encomendado", "aberto"])

    def test_o_com_em_baixo_a_guardar_nao_tira_a_resposta(self) -> None:
        """Falha de um lado so: o carrinho da conversa continua, e a mudanca seguinte guarda."""
        self.com.caidas.add(SAVE)
        final = self.diz("quero comprar uma camisa azul")
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertNotIn("guardado_id", final["cart"])
        self.assertEqual(self.registados, ["save-cart_por_responder"])
        self.com.caidas.clear()
        self.diz("quero 2 perfume rosa")
        self.assertEqual(len(self.com.aberto["linhas"]), 2)

    def test_uma_compra_que_nao_se_guardou_nao_deixa_o_carrinho_velho_para_oferecer(self) -> None:
        """Com o `save-cart` em baixo, a encomenda nasce de um rascunho que o COM nao tem."""
        self.deixar_a_meio()
        self.com.caidas = {SAVE}
        self.diz("olá")
        self.toca(self.opcao("Confirmar"))
        self.assertEqual(self.com.quantas("/internal/create-order"), 1)
        self.com.caidas.clear()
        self.passa()
        self.diz("olá")
        self.assertNotIn(GUARDADO, self.texto)
        self.assertIn(TEXTOS_DA_JORNADA["boas_vindas"], self.texto)

    def test_nao_quero_essa_nao_larga_um_carrinho_que_nao_esta_a_vista(self) -> None:
        self.deixar_a_meio()
        self.diz("tem perfume rosa?")
        self.diz("não quero essa")
        self.assertEqual(self.com.estados(), ["aberto"])
        self.assertNotIn(LARGADO, self.texto)

    def test_largar_por_escrito_larga_o_a_vista_e_o_guardado(self) -> None:
        for espera in (0, UM_DIA):
            for texto in ("larga o carrinho", "quero esvaziar o meu carrinho", "apaga o carrinho"):
                with self.subTest(espera=espera, texto=texto):
                    self.nova_conversa(_loja())
                    self.encher()
                    self.passa(espera)
                    final = self.diz(texto)
                    self.assertEqual(self.com.estados(), ["largado"])
                    self.assertIsNone(final["cart"])
                    if espera:
                        self.assertIn(LARGADO, self.texto)

    def test_cancelar_e_pedir_outra_coisa_diz_que_largou_o_que_nao_se_via(self) -> None:
        self.deixar_a_meio()
        self.lote("cancela", "quero comprar uma camisa azul")
        self.assertIn(LARGADO, self.texto)
        self.assertEqual(self.com.estados(), ["largado", "aberto"])

    def test_o_turno_repetido_guarda_no_mesmo_registo(self) -> None:
        for _ in range(2):
            self.diz("quero comprar uma camisa azul", wamid=O_MESMO)
        self.assertEqual(self.com.estados(), ["aberto"])

    def test_sem_a_porta_nada_se_guarda_nem_se_le(self) -> None:
        self.nova_conversa(_loja(), carrinhos_guardados=None)
        self.deixar_a_meio()
        self.diz("olá")
        self.assertEqual([self.com.quantas(r) for r in (SAVE, SAVED, DROP)], [0, 0, 0])
        self.assertIn(TEXTOS_DA_JORNADA["boas_vindas"], self.texto)

    def test_sem_o_carrinho_de_varias_linhas_a_porta_nao_se_liga(self) -> None:
        self.nova_conversa(_loja(), varias_linhas=False)
        self.diz("quero comprar uma camisa azul")
        self.assertEqual(self.com.quantas(SAVE), 0)


class TestVoltar(ComCarrinhoGuardado):
    def test_a_saudacao_oferece_o_carrinho_com_um_botao_novo_que_cria_a_encomenda(self) -> None:
        velho = self.deixar_a_meio()
        final = self.diz("Olá, boa tarde")
        self.assertEqual(
            self.texto.splitlines(),
            [
                GUARDADO,
                "Perfume Rosa - 2 unidades × 9 000,50 Kz",
                "Camisa Azul - 1 unidade × 12 500 Kz",
                "Saco Arroz - 1 unidade × 5 000 Kz",
                "Total: 35 501 Kz",
            ],
        )
        self.assertEqual(self.resumo(), ["Confirmar", "Mudar carrinho", "Cancelar"])
        self.assertNotEqual(self.opcao("Confirmar"), velho)
        self.assertEqual(self.com.estados(), ["aberto"], "o mesmo registo, e nao outro")
        self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2, ARROZ: 1})
        self.toca(self.opcao("Confirmar"))
        self.assertEqual(self.com.estados(), ["encomendado"])
        self.assertEqual(self.com.quantas("/internal/create-order"), 1)

    def test_pede_o_por_escrito_ou_por_um_botao_antigo(self) -> None:
        for forma in ({"texto": "quero ver o meu carrinho"}, {"texto": "continuar a compra"}, {"botao": "cart:mais"}, {"botao": "mudar"}):
            with self.subTest(**forma):
                self.nova_conversa(_loja())
                self.encher()
                if forma.get("botao") == "mudar":
                    forma = {"botao": self.opcao("Mudar carrinho")}
                self.passa()
                self.diz(**forma)
                self.assertTrue(self.texto.startswith(GUARDADO), self.texto)

    def test_o_confirmar_de_um_carrinho_vencido_mostra_e_nao_cria(self) -> None:
        velho = self.deixar_a_meio()
        self.toca(velho)
        self.assertTrue(self.texto.startswith(GUARDADO))
        self.assertEqual(self.com.quantas("/internal/create-order"), 0)

    def test_revalida_o_preco_e_o_stock(self) -> None:
        self.deixar_a_meio()
        self.com.loja[CAMISA]["preco"] = 1_300_000
        self.com.loja[ARROZ]["livre"] = 0
        final = self.diz("olá")
        self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2})
        self.assertIn(FRASE_COM_O_CARRINHO["PRICE_CHANGED"], self.texto)
        self.assertIn(FRASE_DO_AVISO["ARTIGO_RETIRADO_SEM_STOCK"], self.texto)
        self.assertIn("Camisa Azul - 1 unidade × 13 000 Kz", self.texto)
        self.assertIn("Total: 31 001 Kz", self.texto)
        self.assertEqual([l["sku"] for l in self.com.aberto["linhas"]], [PERFUME, CAMISA])

    def test_sem_nenhum_artigo_a_venda_diz_o_e_larga(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.passa()
        del self.com.loja[CAMISA]
        final = self.diz("olá")
        self.assertIsNone(final["cart"])
        self.assertNotIn(GUARDADO, self.texto)
        self.assertIn(FRASE_DO_AVISO["CARRINHO_GUARDADO"], self.texto)
        self.assertIn(VAZIO, self.texto)
        self.assertEqual(self.com.estados(), ["largado"])

    def test_quem_pede_outra_coisa_nao_recebe_o_carrinho(self) -> None:
        self.deixar_a_meio()
        self.diz("tem perfume rosa?")
        self.assertNotIn(GUARDADO, self.texto)
        self.assertEqual(self.com.quantas(SAVED), 0)

    def test_quem_sauda_e_pede_outra_coisa_no_mesmo_lote_quer_a_outra_coisa(self) -> None:
        self.deixar_a_meio()
        self.lote("bom dia", "tem perfume rosa?")
        self.assertNotIn(GUARDADO, self.texto)
        self.assertEqual(self.com.quantas(SAVED), 0)

    def test_um_artigo_novo_comeca_outro_carrinho_e_diz_que_o_velho_caiu(self) -> None:
        self.deixar_a_meio()
        final = self.diz("quero comprar uma camisa azul")
        self.assertIn(FRASE_DO_AVISO["CARRINHO_SUBSTITUIDO"], self.texto)
        self.assertNotIn(FRASE_DO_AVISO["CARRINHO_VENCIDO"], self.texto)
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertEqual(self.com.estados(), ["substituido", "aberto"])

    def test_substituir_diz_se_tambem_sem_carrinho_na_conversa_e_no_turno_repetido(self) -> None:
        self.com.registos.append(
            {"id": str(uuid.uuid4()), "estado": "aberto", "draft_id": "de-antes", "total": "500000",
             "linhas": [{"sku": ARROZ, "qty": 1, "preco_minor": "500000"}]}
        )
        for volta in ("primeira", "repetida"):
            with self.subTest(volta):
                self.diz("quero comprar uma camisa azul", wamid=O_MESMO)
                self.assertIn(FRASE_DO_AVISO["CARRINHO_SUBSTITUIDO"], self.texto)
        self.assertEqual(self.com.estados(), ["substituido", "aberto"])
        self.diz("mais um perfume rosa")
        self.assertNotIn(FRASE_DO_AVISO["CARRINHO_SUBSTITUIDO"], self.texto)

    def test_pedido_por_escrito_que_nao_se_consegue_mostrar_diz_porque(self) -> None:
        self.diz("ver carrinho")
        self.assertIn(VAZIO, self.texto)
        self.deixar_a_meio()
        self.com.caidas.add(SAVED)
        self.diz("ver carrinho")
        self.assertIn(MOMENTO, self.texto)

    def test_o_artigo_apagado_ou_de_nome_recusado_cai_sozinho_e_diz_se(self) -> None:
        for estraga in (
            lambda: self.com.apagados.add(ARROZ),
            lambda: self.com.nomes.update({ARROZ: ("Arroz a 5 000 Kz", "fixo")}),
        ):
            with self.subTest():
                self.nova_conversa(_loja())
                self.deixar_a_meio()
                estraga()
                final = self.diz("olá")
                self.assertTrue(self.texto.startswith(GUARDADO), self.texto)
                self.assertIn(FRASE_DO_AVISO["ARTIGO_FORA_DA_LOJA"], self.texto)
                self.assertNotIn(FRASE_COM_O_CARRINHO["PRICE_CHANGED"], self.texto)
                self.assertEqual(self.linhas(final), {CAMISA: 1, PERFUME: 2})

    def test_o_confirmar_de_um_orcamento_antigo_nao_traz_o_carrinho(self) -> None:
        self.deixar_a_meio()
        self.toca("confirm:orc_bcdfghjklmnpqrstvwxzbcdf")
        self.assertNotIn(GUARDADO, self.texto)
        self.assertEqual(self.com.quantas(SAVED), 0)

    def test_o_com_que_recusa_a_proposta_nao_deixa_um_carrinho_sem_id(self) -> None:
        self.deixar_a_meio()
        self.com.avarias["/internal/propose-cart"] = [(400, "VALIDATION_ERROR")] * 9
        final = self.diz("olá")
        self.assertIn(MOMENTO, self.texto)
        self.assertIsNone(final["cart"])

    def test_com_o_carrinho_a_vista_nao_se_le_o_guardado(self) -> None:
        self.encher()
        self.diz("olá")
        self.assertIn(TEXTOS_DA_JORNADA["boas_vindas"], self.texto)
        self.assertEqual(self.com.quantas(SAVED), 0)

    def test_o_com_em_baixo_na_saudacao_da_as_boas_vindas(self) -> None:
        self.deixar_a_meio()
        self.com.caidas.add(SAVED)
        self.diz("olá")
        self.assertIn(TEXTOS_DA_JORNADA["boas_vindas"], self.texto)
        self.assertEqual(self.registados, ["saved-cart_por_responder"])

    def test_o_com_que_cai_a_meio_da_volta_nao_deixa_um_carrinho_por_revalidar(self) -> None:
        self.deixar_a_meio()
        self.com.avarias["/internal/propose-cart"] = [(503, "UPSTREAM_DOWN")] * 9
        final = self.diz("olá")
        self.assertIn(MOMENTO, self.texto)
        self.assertIsNone(final["cart"])
        self.assertEqual(self.com.estados(), ["aberto"])
        self.com.avarias.clear()
        self.diz("olá")
        self.assertTrue(self.texto.startswith(GUARDADO))

    def test_o_turno_repetido_mostra_o_mesmo_carrinho_e_o_mesmo_botao(self) -> None:
        self.deixar_a_meio()
        self.diz("olá", wamid=O_MESMO)
        texto, confirmar = self.texto, self.opcao("Confirmar")
        self.diz("olá", wamid=O_MESMO)
        self.assertEqual((self.texto, self.opcao("Confirmar")), (texto, confirmar))

    def test_com_o_modelo_em_baixo_so_o_toque_traz_o_carrinho(self) -> None:
        detector = DetectorDeDegradacao(relogio=lambda: 0.0)
        self.nova_conversa(_loja(), degradacao=detector)
        self.deixar_a_meio()
        aberto = self.com.aberto["id"]
        for _ in range(20):
            detector.registar_falha(test_com.TENANT, TempoEsgotado("x", "router", 504))
        self.diz("olá")
        self.assertEqual(self.com.quantas(SAVED), 0)
        self.toca(f"cart:retomar:{aberto}")
        self.assertTrue(self.texto.startswith(GUARDADO))


class ComGuardadosEMeios(ComGuardados, ComDosMeios):
    def __init__(self, produtos: Any) -> None:
        super().__init__(produtos)
        self.meios = ["transferencia", "numerario_loja"]


class ComGuardadosEPontos(ComGuardados, ComDosPontos):
    def __init__(self, produtos: Any) -> None:
        super().__init__(produtos)
        self.pontos = [dict(TALATONA), dict(VIANA)]


class TestComOsMeios(ComCarrinhoGuardado):
    """KAM-400: «como quer pagar?» tambem confirma, e por isso tambem pode chegar tarde."""

    COM = ComGuardadosEMeios
    PORTAS = {**ComCarrinhoGuardado.PORTAS, "meios": True}

    def nova_conversa(self, produtos: Any, **portas: Any) -> None:
        porta = MeiosPeloCom(_ClienteDaConversa(self))
        super().nova_conversa(produtos, meios_da_encomenda=porta, **portas)

    def pergunta(self) -> str:
        self.encher()
        self.toca(self.opcao("Confirmar"))
        return next(b for b in self.botoes if b.startswith("meio:transferencia:"))

    def test_o_meio_de_um_carrinho_vencido_mostra_e_nao_cria(self) -> None:
        velho = self.pergunta()
        self.passa()
        self.toca(velho)
        self.assertTrue(self.texto.startswith(GUARDADO), self.texto)
        self.assertEqual(self.com.quantas("/internal/create-order"), 0)

    def test_o_meio_de_um_pedido_ja_criado_nao_traz_carrinho_nenhum(self) -> None:
        velho = self.pergunta()
        self.toca(velho)
        self.assertEqual(self.com.estados(), ["encomendado"])
        self.passa()
        lidos = self.com.quantas(SAVED)
        self.toca(velho.replace("transferencia", "numerario_loja"))
        self.assertEqual(self.com.quantas(SAVED), lidos)
        self.assertFalse(self.texto.startswith(GUARDADO), self.texto)
        self.assertEqual(self.com.quantas("/internal/create-order"), 1)


class TestComOsPontos(ComCarrinhoGuardado):
    """KAM-397: o ponto escolhido nao se guarda, e ao voltar pergunta-se outra vez."""

    COM = ComGuardadosEPontos
    PORTAS = {**ComCarrinhoGuardado.PORTAS, "pontos": True}

    def deixar_a_meio(self) -> str:
        self.encher()
        self.toca(f"ponto:{TALATONA['id']}")
        self.assertIn("Confirmar", [titulo_do_botao(b) for b in self.botoes])
        self.passa()
        return next(b for b in self.botoes if b.startswith("confirm:"))

    def test_ao_voltar_pergunta_se_o_ponto(self) -> None:
        self.deixar_a_meio()
        self.diz("bom dia")
        self.assertTrue(self.texto.startswith(TEXTOS_DO_CARRINHO["guardado_sem_artigos"]), self.texto)
        self.assertTrue(any(i.startswith("ponto:") for i in self.lista))
        self.assertEqual(self.botoes, ())

    def test_tocar_noutro_ponto_da_lista_antiga_traz_o_carrinho_com_ele(self) -> None:
        self.deixar_a_meio()
        self.toca(f"ponto:{VIANA['id']}")
        self.assertTrue(self.texto.startswith(GUARDADO), self.texto)
        self.assertIn("Loja 2 Viana", self.texto)
        self.assertEqual(self.com.quantas("/internal/create-order"), 0)


class TestLembrete(ComCarrinhoGuardado):
    """Os toques nos dois botoes que o COM poe no lembrete."""

    def test_ver_o_carrinho(self) -> None:
        self.deixar_a_meio()
        self.toca(f"cart:retomar:{self.com.aberto['id']}")
        self.assertTrue(self.texto.startswith(GUARDADO))
        self.assertIn("Total: 35 501 Kz", self.texto)
        self.assertEqual(self.resumo(), ["Confirmar", "Mudar carrinho", "Cancelar"])

    def test_a_resposta_escrita_vale_pelo_botao(self) -> None:
        for texto in ("sim quero", "Sim", "ainda quero", "quero confirmar", "sim, por favor"):
            with self.subTest(texto):
                self.nova_conversa(_loja())
                self.deixar_a_meio()
                self.com.lembrado = True
                self.diz(texto)
                self.assertTrue(self.texto.startswith(GUARDADO), self.texto)
                self.assertEqual(self.com.quantas("/internal/create-order"), 0)
        for texto in ("não, obrigado", "Já não quero", "não quero", "não", "largar", "esvaziar", "Esvaziar, por favor"):
            with self.subTest(texto):
                self.nova_conversa(_loja())
                self.deixar_a_meio()
                self.com.lembrado = True
                self.diz(texto)
                self.assertIn(LARGADO, self.texto)
                self.assertEqual(self.com.estados(), ["largado"])

    def test_um_sim_sem_lembrete_segue_as_regras_de_sempre(self) -> None:
        self.deixar_a_meio()
        self.diz("sim")
        self.assertNotIn(GUARDADO, self.texto)
        self.diz("não, obrigado")
        self.assertEqual(self.com.estados(), ["aberto"])

    def test_com_a_encomenda_por_verificar_nenhum_dos_dois_botoes_a_esconde(self) -> None:
        self.encher()
        aberto = self.com.aberto["id"]
        self.com.avarias["/internal/create-order"] = [(504, "UPSTREAM_TIMEOUT")] * 9
        self.conversa.turno("", botao=self.opcao("Confirmar"))
        for prefixo in ("cart:retomar:", "cart:largar:"):
            with self.subTest(prefixo):
                final = self.conversa.turno("", botao=f"{prefixo}{aberto}")
                self.assertIn(FRASE_DO_AVISO["PEDIDO_POR_VERIFICAR"], self.texto)
                self.assertTrue(final["cart"]["criacao_incerta"])
        self.assertEqual(self.com.estados(), ["aberto"])

    def test_largar_um_antigo_com_outro_guardado_mostra_o_outro(self) -> None:
        self.deixar_a_meio()
        velho = self.com.aberto["id"]
        self.diz("quero comprar uma camisa azul")
        self.passa()
        final = self.toca(f"cart:largar:{velho}")
        self.assertTrue(self.texto.startswith(GUARDADO), self.texto)
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertEqual(self.com.estados(), ["substituido", "aberto"])

    def test_largar_com_o_com_em_baixo_e_o_carrinho_a_vista_nao_diz_que_largou(self) -> None:
        self.encher()
        self.com.caidas = {DROP}
        final = self.toca(f"cart:largar:{self.com.aberto['id']}")
        self.assertIn(MOMENTO, self.texto)
        self.assertNotIn(LARGADO, self.texto)
        self.assertIsNotNone(final["cart"])

    def test_ver_com_o_carrinho_ainda_a_vista(self) -> None:
        self.encher()
        self.toca(f"cart:retomar:{self.com.aberto['id']}")
        self.assertNotIn(GUARDADO, self.texto)
        self.assertIn("Total: 35 501 Kz", self.texto)

    def test_ver_um_que_ja_nao_ha(self) -> None:
        self.toca(f"cart:retomar:{uuid.uuid4()}")
        self.assertIn(VAZIO, self.texto)

    def test_largar_e_o_toque_repetido(self) -> None:
        self.deixar_a_meio()
        aberto = self.com.aberto["id"]
        for volta in ("primeiro", "repetido"):
            with self.subTest(volta):
                final = self.toca(f"cart:largar:{aberto}")
                self.assertIn(LARGADO, self.texto)
                self.assertIsNone(final["cart"])
        self.assertEqual(self.com.estados(), ["largado"])
        self.diz("olá")
        self.assertIn(TEXTOS_DA_JORNADA["boas_vindas"], self.texto)

    def test_largar_um_antigo_nao_tira_o_novo(self) -> None:
        self.deixar_a_meio()
        velho = self.com.aberto["id"]
        self.diz("quero comprar uma camisa azul")
        final = self.toca(f"cart:largar:{velho}")
        self.assertIn(FRASE_DO_AVISO["LISTA_ANTIGA"], self.texto)
        self.assertEqual(self.linhas(final), {CAMISA: 1})
        self.assertEqual(self.com.estados(), ["substituido", "aberto"])

    def test_largar_depois_de_encomendado_nao_diz_que_largou(self) -> None:
        self.encher()
        guardado = self.com.aberto["id"]
        self.toca(self.opcao("Confirmar"))
        self.toca(f"cart:largar:{guardado}")
        self.assertNotIn(LARGADO, self.texto)
        self.assertEqual(self.com.estados(), ["encomendado"])

    def test_o_com_em_baixo_diz_se_e_oferece_o_colega(self) -> None:
        self.deixar_a_meio()
        aberto = self.com.aberto["id"]
        for prefixo, rota in (("cart:retomar:", SAVED), ("cart:largar:", DROP)):
            with self.subTest(prefixo):
                self.com.caidas = {rota}
                self.toca(f"{prefixo}{aberto}")
                self.assertIn(MOMENTO, self.texto)
                self.assertIn("falar_com_humano", self.botoes)
        self.assertEqual(self.com.estados(), ["aberto"])


class TestLeitura(unittest.TestCase):
    def test_os_dois_botoes_tem_titulo_e_so_um_uuid_serve(self) -> None:
        um = str(uuid.uuid4())
        self.assertEqual(titulo_do_botao(f"cart:retomar:{um}"), "Ver o carrinho")
        self.assertEqual(titulo_do_botao(f"cart:largar:{um}"), "Esvaziar carrinho")
        self.assertEqual(botao_do_lembrete(f"cart:largar:{um.upper()}"), ("cart:largar:", um))
        for mau in ("cart:largar:", "cart:largar:x", f"cart:ver:{um}", f"cart:largar:{um}:0", ""):
            self.assertIsNone(botao_do_lembrete(mau), mau)

    def test_o_carrinho_da_conversa_e_o_artigo_carrinho(self) -> None:
        for pede in ("ver carrinho", "Mostra-me o carrinho", "o meu carrinho", "retomar o carrinho", "quero finalizar a compra"):
            self.assertTrue(pede_o_carrinho(pede), pede)
        for outra in ("quero ver um carrinho de bebé", "ver carrinho de mão", "carrinhos", "quanto custa o carrinho", "finalizar"):
            self.assertFalse(pede_o_carrinho(outra), outra)

    def test_a_resposta_ao_lembrete_e_a_mensagem_inteira(self) -> None:
        for outra in ("sim, mas quanto custa?", "não sei", "agora não", "quero uma camisa", "obrigado", "quero falar com alguém",
                      "não esvazies"):
            self.assertIsNone(resposta_ao_lembrete(outra), outra)

    def test_largar_o_carrinho_nao_e_falar_de_um_carrinho_da_loja(self) -> None:
        for larga in ("larga o carrinho", "Esvaziar carrinho", "pode limpar o meu carrinho?", "cancela o carrinho"):
            self.assertTrue(largou_o_carrinho(larga), larga)
        for outra in ("cancela o carrinho de bebé", "não larguem o carrinho", "quero um carrinho", "ver carrinho"):
            self.assertFalse(largou_o_carrinho(outra), outra)

    def test_uma_resposta_ilegivel_do_com_nao_passa_por_carrinho(self) -> None:
        linha = {"sku": "A", "nome": "A", "precoTipo": "fixo", "qty": 1, "precoMinor": "100"}
        bom = {"guardadoId": "g", "totalMinor": "100", "linhas": [linha]}

        class Cliente:
            valor: Any = None

            def chamar(self, *_: Any) -> Any:
                return {"carrinho": self.valor}

        cliente = Cliente()
        porta = CarrinhosGuardados(cliente)
        quem = {"tenant_id": test_com.TENANT, "contact_id": test_com.CONTACTO, "turn_id": "t"}
        cliente.valor = bom
        self.assertEqual(porta.ler(**quem).linhas[0].preco_minor, 100)
        for mau in (
            "x",
            {**bom, "guardadoId": None},
            {**bom, "totalMinor": 100},
            {**bom, "linhas": [{**linha, "qty": True}]},
            {**bom, "linhas": [{**linha, "precoMinor": "1.5"}]},
            {**bom, "linhas": ["x"]},
        ):
            cliente.valor = mau
            with self.subTest(mau), self.assertRaises(CarrinhoPorLer):
                porta.ler(**quem)


if __name__ == "__main__":
    unittest.main()
