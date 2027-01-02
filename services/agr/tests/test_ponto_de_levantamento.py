"""KAM-397: onde se levanta a encomenda, com a flag `KAMBA_PONTOS_DE_LEVANTAMENTO`.

As conversas correm no grafo inteiro, sobre o duplo do COM do `test_carrinho_de_varias_linhas` com
pontos por cima. A forma do `levantamento` e a do `services/com/src/levantamento/escolha.ts`, e o
`tests/levantamento.test.ts` de la mede a do outro lado: a previsao, o ponto de outra loja e a
recusa da criacao.
"""

from __future__ import annotations

import datetime
import unittest
from typing import Any
from unittest import mock

from kamba_agr.escolhas import aberta_de
from kamba_agr.saida import titulo_do_botao
from kamba_agr.tls import get_store_info, levantamento
from kamba_agr.tls.catalogo import catalogo_do_piloto
from kamba_agr.tls.com import RespostaDoCom
from kamba_agr.tls.contexto import ToolContext
from kamba_agr.tls.especificacoes import Pedido
from kamba_agr.tls.erros import Fact
from kamba_agr.validador.render import BlocoInvalidoError, renderizar
from kamba_agr.validador.veredicto import validar
from kamba_agr.verticais.vendedor import envio
from kamba_agr.verticais.vendedor.apoio import Dependencias
from kamba_agr.verticais.vendedor.textos import (
    FRASE_COM_O_CARRINHO,
    FRASE_DO_AVISO,
    MSG_PEDIDO_REGISTADO,
    TEXTOS_DO_LEVANTAMENTO,
)
from test_carrinho_de_varias_linhas import CAMISA, O_MESMO, ComDaLoja, ComVariasLinhas, _loja
from test_tls import _Ligacao

SEMANA = ["08:00-18:00"] * 5 + ["09:00-13:00", ""]
A, B = "11111111-aaaa-4aaa-8aaa-111111111111", "22222222-bbbb-4bbb-8bbb-222222222222"
#: Quarta-feira, 23 de Dezembro de 2026, 10h00 em Luanda.
QUARTA = datetime.datetime(2026, 12, 23, 9, 0, tzinfo=datetime.timezone.utc)


def ponto(id_: str, nome: str, endereco: str, **troca: Any) -> dict[str, Any]:
    return {
        "id": id_,
        "nome": nome,
        "endereco": endereco,
        "contactoPublico": "+244999000397",
        "horario": list(SEMANA),
        "diasMarcados": [],
        "preparacaoMin": 60,
        "activo": True,
        "versao": 1,
        **troca,
    }


TALATONA = ponto(A, "Loja Talatona", "Rua do Mercado, n.º 12, Talatona")
VIANA = ponto(B, "Loja 2 Viana", "Estrada de Catete, km 14, Viana", contactoPublico=None)


def _skus(corpo: dict[str, Any]) -> frozenset[str]:
    return frozenset(i["sku"] for i in corpo["linhas"])


class ComDosPontos(ComDaLoja):
    """O COM com os pontos da loja, que o ensaio muda a meio."""

    def __init__(self, produtos: list[Any], *pontos: dict[str, Any]) -> None:
        super().__init__(produtos)
        self.pontos = [dict(p) for p in pontos]
        #: Quantas leituras seguidas dos pontos passam o prazo.
        self.sem_ler = 0
        #: O COM com a flag dele desligada.
        self.desligado = False
        #: KAM-391: os pontos sem o carrinho inteiro, pela funcao que os diz de um carrinho.
        self.falta_em: Any = lambda _skus: ()
        #: Se a confirmacao ja nao consegue ler o ponto: so o nome.
        self.so_o_nome = False

    def _ponto(self, pedido: str | None, skus: frozenset[str]) -> dict[str, Any]:
        if self.sem_ler:
            self.sem_ler -= 1
            return {"motivo": "prazo", "pontos": []}
        activos = [p for p in self.pontos if p["activo"]]
        if not activos:
            return {"motivo": "loja_sem_pontos", "pontos": []}
        com_tudo = [p for p in activos if p["id"] not in self.falta_em(skus)]
        if pedido is not None and pedido not in [p["id"] for p in activos]:
            return {"motivo": "ponto_indisponivel", "pontos": com_tudo}
        if pedido is None and len(com_tudo) > 1:
            return {"motivo": "ponto_em_falta", "pontos": com_tudo}
        for p in com_tudo:
            if pedido in (None, p["id"]):
                campos = ("id", "nome", "endereco", "contactoPublico", "horario", "diasMarcados")
                return {**{c: p[c] for c in campos}, "prontoDesde": "2026-12-24T13:30:00.000Z"}
        return {"motivo": "ponto_sem_stock", "pontos": com_tudo}

    def _propor(self, rota: str, corpo: dict[str, Any]) -> RespostaDoCom:
        resposta = super()._propor(rota, corpo)
        if corpo.get("com_ponto") is True and resposta.estado == 200 and not self.desligado:
            resposta.corpo["valor"]["levantamento"] = self._ponto(corpo.get("levantamento_ponto_id"), _skus(corpo))
        return resposta

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        lido = None
        if url.endswith("/internal/create-order") and corpo.get("levantamento_ponto_id"):
            indisponivel = {"motivo": "ponto_indisponivel", "pontos": []}
            lido = indisponivel if self.desligado else self._ponto(corpo["levantamento_ponto_id"], _skus(corpo))
            if "motivo" in lido:
                self.pedidos.append({"rota": "/internal/create-order", "corpo": dict(corpo)})
                estado, erro = (504, "UPSTREAM_TIMEOUT") if lido["motivo"] == "prazo" else (400, "VALIDATION_ERROR")
                return RespostaDoCom(estado, {"tipo": "erro", "erro": erro, **lido})
        resposta = super().transporte(url, cabecalhos, corpo, timeout)
        if lido is not None and resposta.estado == 200:
            if self.so_o_nome:
                lido = {**dict.fromkeys(lido), "id": lido["id"], "nome": lido["nome"]}
            resposta.corpo["valor"]["levantamento"] = lido
        return resposta

    def criadas(self) -> list[dict[str, Any]]:
        return [p["corpo"] for p in self.pedidos if p["rota"] == "/internal/create-order"]


class ComPontos(ComVariasLinhas):
    PORTAS = {"varias_linhas": True, "jornada": True, "tradutor": True, "pontos": True}
    PONTOS: tuple[dict[str, Any], ...] = (TALATONA, VIANA)

    def nova_conversa(self, produtos: list[Any], **portas: Any) -> None:
        def dependencias(**campos: Any) -> Dependencias:
            self.deps = Dependencias(**campos)
            return self.deps

        with (
            mock.patch(
                "test_carrinho_de_varias_linhas.ComDaLoja", lambda p: ComDosPontos(p, *self.PONTOS)
            ),
            mock.patch("test_carrinho_entre_turnos.Dependencias", dependencias),
        ):
            super().nova_conversa(produtos, opcoes_abertas=self._no_ecra, **portas)

    def _no_ecra(self, _estado: Any) -> Any:
        saida = self.conversa.saida
        if not saida.enviadas:
            return None
        botoes = [{"id": b, "titulo": self.titulo(b)} for b in saida.enviadas[-1][2]]
        return aberta_de(botoes, saida.listas[-1])

    @staticmethod
    def titulo(botao: str) -> str:
        from kamba_agr.saida import titulo_do_botao

        return titulo_do_botao(botao)

    def confirmar(self) -> str:
        return next(b for b in self.botoes if b.startswith("confirm:"))

    def assertPergunta(self, frase: str) -> None:
        """A pergunta, a lista dos pontos, e nenhum «Confirmar»."""
        self.assertIn(TEXTOS_DO_LEVANTAMENTO[frase], self.texto)
        self.assertTrue(any(i.startswith("ponto:") for i in self.lista))
        self.assertEqual(self.botoes, ())


class TestUmPonto(ComPontos):
    PONTOS = (TALATONA,)

    def test_nao_se_pergunta_diz_se_qual_e(self) -> None:
        final = self.diz("quero comprar uma camisa azul")
        self.assertEqual(
            self.texto.splitlines()[1:],  # a primeira e a apresentacao do assistente
            [
                "Camisa Azul - 1 unidade × 12 500 Kz",
                "Total: 12 500 Kz",
                "Levantar em: Loja Talatona",
                "Morada: Rua do Mercado, n.º 12, Talatona",
                "Horário: segunda a sexta das 08h00 às 18h00; sábado das 09h00 às 13h00; domingo fechado",
                "Previsão para levantar: a partir de 24/12/2026 às 14h30",
            ],
        )
        self.assertEqual(self.resumo(), ["Confirmar", "Mudar carrinho", "Cancelar"])
        self.assertEqual(final["cart"]["levantamento_ponto_id"], A)

    def test_o_ponto_vai_na_encomenda_e_a_confirmacao_diz_o(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.toca(self.confirmar())
        self.assertEqual([c["levantamento_ponto_id"] for c in self.com.criadas()], [A])
        self.assertEqual(
            self.texto.splitlines(),
            [
                MSG_PEDIDO_REGISTADO,
                "Levantar em: Loja Talatona",
                "Morada: Rua do Mercado, n.º 12, Talatona",
                "Horário: segunda a sexta das 08h00 às 18h00; sábado das 09h00 às 13h00; domingo fechado",
                "Contacto da loja: +244 999 000 397",
                "Previsão para levantar: a partir de 24/12/2026 às 14h30",
            ],
        )

    def test_a_confirmacao_usa_o_horario_do_momento(self) -> None:
        """Ramo concorrente: o dono mudou o horario com o carrinho no ecra."""
        self.diz("quero comprar uma camisa azul")
        self.com.pontos[0]["horario"] = ["10:00-16:00"] * 7
        self.toca(self.confirmar())
        self.assertIn("Horário: todos os dias das 10h00 às 16h00", self.texto)

    def test_a_confirmacao_diz_o_dia_que_o_dono_acabou_de_fechar(self) -> None:
        """KAM-474, o mesmo ramo com um dia marcado."""
        self.diz("quero comprar uma camisa azul")
        self.assertNotIn("Fechado", self.texto)
        hoje = datetime.datetime.now(levantamento.LUANDA).date()
        self.com.pontos[0]["diasMarcados"] = [f"{hoje}/{hoje}="]
        self.toca(self.confirmar())
        self.assertIn(f"\nFechado a {hoje.day} de ", self.texto)

    def test_sem_ler_o_ponto_a_confirmacao_sai_com_o_nome(self) -> None:
        """Ramo parcial: a encomenda existe, e o que nao se leu cala-se."""
        self.diz("quero comprar uma camisa azul")
        self.com.so_o_nome = True
        final = self.toca(self.confirmar())
        self.assertEqual(self.texto.splitlines(), [MSG_PEDIDO_REGISTADO, "Levantar em: Loja Talatona"])
        self.assertEqual(final["stage"], "awaiting_payment")

    def test_a_confirmacao_repetida_leva_a_mesma_morada(self) -> None:
        """A `tool_idempotency` guarda os dados e nao os *facts*."""
        self.diz("quero comprar uma camisa azul")
        botao = self.confirmar()
        self.toca(botao, wamid=O_MESMO)
        primeira = self.texto
        self.toca(botao, wamid=O_MESMO)
        self.assertEqual(self.texto, primeira)
        self.assertEqual(len(self.com.encomendas), 1)

    def test_o_mesmo_ponto_nao_muda_o_carrinho(self) -> None:
        self.diz("quero comprar uma camisa azul")
        antes = self.confirmar()
        self.diz("ver carrinho")
        self.assertEqual(self.confirmar(), antes)

    def test_o_turno_repetido_guarda_o_botao(self) -> None:
        self.diz("quero comprar uma camisa azul", wamid=O_MESMO)
        antes = self.confirmar()
        self.diz("quero comprar uma camisa azul", wamid=O_MESMO)
        self.assertEqual(self.confirmar(), antes)

    def test_o_ponto_desligado_troca_se_por_outro_so_com_o_sim_do_cliente(self) -> None:
        """Mesmo que so reste um: o cliente viu outra morada."""
        self.diz("quero comprar uma camisa azul")
        velho = self.confirmar()
        self.com.pontos = [dict(VIANA)]
        self.toca(velho)
        self.assertPergunta("ponto_indisponivel")
        self.assertEqual(self.com.encomendas, {})
        self.diz("ver carrinho")
        self.assertPergunta("ponto_indisponivel")
        self.toca(f"ponto:{B}")
        self.assertIn("Levantar em: Loja 2 Viana", self.texto)
        self.assertNotEqual(self.confirmar(), velho)
        self.toca(velho)
        self.assertEqual(self.com.encomendas, {})


class TestDoisPontos(ComPontos):
    def test_pergunta_e_a_escolha_vai_na_encomenda(self) -> None:
        """Caminho feliz: a lista leva a morada e as horas, e o toque fecha o resumo."""
        self.diz("quero comprar uma camisa azul")
        self.assertPergunta("qual_ponto")
        self.assertIn("Total: 12 500 Kz", self.texto)
        self.assertEqual(
            self.lista,
            {f"ponto:{A}": "Loja Talatona", f"ponto:{B}": "Loja 2 Viana", "falar_com_humano": "Falar com um colega"},
        )
        detalhes = [l.get("descricao", "") for l in self.conversa.saida.listas[-1]]
        self.assertTrue(detalhes[0].startswith("Rua do Mercado, n.º 12, Talatona · hoje "), detalhes)
        self.toca(f"ponto:{B}")
        self.assertIn("Levantar em: Loja 2 Viana", self.texto)
        self.toca(self.confirmar())
        self.assertEqual(self.com.criadas()[-1]["levantamento_ponto_id"], B)
        self.assertNotIn("Contacto", self.texto)

    def test_a_escolha_escrita_vale_pelo_toque(self) -> None:
        for dito in ("Loja Talatona", "a primeira"):
            with self.subTest(dito):
                self.nova_conversa(_loja())
                self.diz("quero comprar uma camisa azul")
                final = self.diz(dito)
                self.assertEqual((final["cart"] or {}).get("levantamento_ponto_id"), A, self.texto)

    def test_trocar_de_ponto_na_lista_antiga_muda_o_botao(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.toca(f"ponto:{A}")
        velho = self.confirmar()
        self.toca(f"ponto:{B}")
        novo = self.confirmar()
        self.assertNotEqual(novo, velho)
        self.toca(velho)
        self.assertEqual(self.com.encomendas, {})
        self.assertIn(FRASE_COM_O_CARRINHO["STALE_CONFIRMATION"], self.texto)
        self.assertIn("Levantar em: Loja 2 Viana", self.texto)

    def test_o_ponto_fica_quando_o_carrinho_muda(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.toca(f"ponto:{B}")
        final = self.diz("quero 2 perfume rosa")
        self.assertEqual(final["cart"]["levantamento_ponto_id"], B)
        self.assertIn("Levantar em: Loja 2 Viana", self.texto)

    def test_o_ponto_fica_quando_o_preco_muda(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.toca(f"ponto:{B}")
        self.com.loja[CAMISA]["preco"] = 1_300_000
        final = self.toca(self.confirmar())
        self.assertIn("Levantar em: Loja 2 Viana", self.texto)
        self.assertEqual(final["cart"]["levantamento_ponto_id"], B)

    def test_o_escolhido_ja_desligado_volta_a_mostrar_os_activos(self) -> None:
        """Ramo de validacao."""
        self.diz("quero comprar uma camisa azul")
        self.com.pontos[0]["activo"] = False
        self.toca(f"ponto:{A}")
        self.assertPergunta("ponto_indisponivel")
        self.assertEqual([i for i in self.lista if i.startswith("ponto:")], [f"ponto:{B}"])

    def test_desligado_entre_o_resumo_e_o_confirmar(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.toca(f"ponto:{A}")
        self.com.pontos[0]["activo"] = False
        self.toca(self.confirmar())
        self.assertPergunta("ponto_indisponivel")
        self.assertEqual(self.com.encomendas, {})

    def test_enquanto_nao_escolhe_o_carrinho_continua_vivo(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.diz("ver carrinho")
        self.assertPergunta("qual_ponto")
        final = self.diz("quero um saco arroz")
        self.assertPergunta("qual_ponto")
        self.assertEqual(len(self.linhas(final)), 2)

    def test_dez_pontos_enchem_a_lista(self) -> None:
        self.com.pontos = [ponto(f"{n}{A[1:]}", f"Loja {n}", "Rua do Mercado, Luanda") for n in range(10)]
        self.diz("quero comprar uma camisa azul")
        self.assertEqual(len(self.lista), 10)

    def test_com_o_modelo_em_baixo_o_toque_serve(self) -> None:
        from kamba_agr.verticais.vendedor.encaminhadores import r_intent

        estado = {"intent": "comprar", "degradado": True, "botao": f"ponto:{A}", "input_kind": "interactive"}
        self.assertEqual(r_intent(estado), "buy")

    def test_um_toque_sem_carrinho_ou_com_forma_estranha_tem_resposta(self) -> None:
        self.toca(f"ponto:{A}")
        self.assertIn(FRASE_DO_AVISO["CARRINHO_VAZIO"], self.texto)
        self.toca("ponto:nada")
        self.assertEqual(self.com.propostas(), [])

    def test_cancelar_larga_o_carrinho_sem_ponto(self) -> None:
        self.diz("quero comprar uma camisa azul")
        final = self.diz("cancelar")
        self.assertIsNone(final["cart"])


class TestStockPorPonto(ComPontos):
    """KAM-391: nem todos os pontos tem o carrinho inteiro."""

    def test_so_se_mostram_os_que_tem_tudo_e_um_so_nao_se_pergunta(self) -> None:
        self.com.falta_em = lambda _skus: (A,)
        final = self.diz("quero comprar uma camisa azul")
        self.assertIn("Levantar em: Loja 2 Viana", self.texto)
        self.assertEqual(final["cart"]["levantamento_ponto_id"], B)

    def test_o_escolhido_que_ficou_sem_o_artigo_da_os_outros(self) -> None:
        """Ramo concorrente: outra encomenda levou a ultima unidade daquele ponto."""
        self.diz("quero comprar uma camisa azul")
        self.toca(f"ponto:{A}")
        self.com.falta_em = lambda _skus: (A,)
        self.toca(self.confirmar())
        self.assertPergunta("ponto_sem_tudo")
        self.assertEqual([i for i in self.lista if i.startswith("ponto:")], [f"ponto:{B}"])
        self.assertEqual(self.com.encomendas, {})
        self.toca(f"ponto:{B}")
        self.toca(self.confirmar())
        self.assertEqual(self.com.criadas()[-1]["levantamento_ponto_id"], B)

    def test_sem_nenhum_com_tudo_muda_se_o_carrinho_na_mesma_mensagem(self) -> None:
        """Ramo de validacao: cada ponto tem um artigo, e nenhum os dois."""
        self.com.falta_em = lambda skus: (A, B) if len(skus) > 1 else ()
        self.diz("quero comprar uma camisa azul")
        self.toca(f"ponto:{A}")
        self.diz("quero 2 perfume rosa")
        self.assertIn(TEXTOS_DO_LEVANTAMENTO["nenhum_com_tudo"], self.texto)
        self.assertNotIn("na lista", self.texto)
        self.assertIn("falar_com_humano", self.lista)
        self.assertEqual([b for b in self.botoes if b.startswith("confirm:")], [])
        self.toca(next(i for i in self.lista if i.startswith("cart:remover:")))
        final = self.toca(next(i for i, nome in self.lista.items() if "Perfume" in nome))
        self.assertEqual(list(self.linhas(final)), [CAMISA])
        self.assertIn("Levantar em: Loja Talatona", self.texto)
        self.assertTrue(self.confirmar())


    def test_um_so_artigo_que_nenhum_ponto_tem_diz_o_que_se_pode_fazer(self) -> None:
        """So ha no armazem: mudar a quantidade nao resolve, e a saida esta escrita."""
        self.com.falta_em = lambda _skus: (A, B)
        self.diz("quero comprar uma camisa azul")
        self.assertIn(TEXTOS_DO_LEVANTAMENTO["nenhum_com_o_artigo"], self.texto)
        self.assertIn("falar_com_humano", self.lista)

    def test_a_recusa_da_reserva_nao_desmente_a_dos_pontos(self) -> None:
        """Ramo concorrente: o ponto esgota entre a leitura dele e a reserva, e o artigo ha noutro."""
        self.diz("quero comprar uma camisa azul")
        self.toca(f"ponto:{A}")
        botao = self.confirmar()
        self.com.avarias["/internal/create-order"] = [(409, "OUT_OF_STOCK")]
        ler = self.com._ponto

        def esgota_depois(pedido, skus):
            lido = ler(pedido, skus)
            self.com.falta_em = lambda _skus: (A,)
            return lido

        self.com._ponto = esgota_depois
        self.toca(botao)
        self.assertPergunta("ponto_sem_tudo")
        self.assertNotIn(FRASE_DO_AVISO["OUT_OF_STOCK"], self.texto)


class TestSemPonto(ComPontos):
    PONTOS = ()

    def test_loja_sem_pontos_oferece_o_colega(self) -> None:
        """Ramo permanente."""
        self.diz("quero comprar uma camisa azul")
        self.assertIn(TEXTOS_DO_LEVANTAMENTO["sem_pontos"], self.texto)
        self.assertEqual(self.botoes, ("falar_com_humano",))

    def test_quando_a_loja_declara_um_ponto_o_carrinho_segue(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.com.pontos = [dict(TALATONA)]
        self.diz("ver carrinho")
        self.assertIn("Levantar em: Loja Talatona", self.texto)
        self.assertTrue(self.confirmar())


class TestPrazo(ComPontos):
    def test_sem_ler_os_pontos_nao_avanca_e_pede_para_tentar(self) -> None:
        self.com.sem_ler = 1
        self.diz("quero comprar uma camisa azul")
        self.assertIn(TEXTOS_DO_LEVANTAMENTO["ponto_por_ler"], self.texto)
        ver, colega = self.botoes
        self.assertEqual((titulo_do_botao(ver), colega), ("Ver o carrinho", "falar_com_humano"))
        self.toca(ver)
        self.assertPergunta("qual_ponto")

    def test_ver_o_carrinho_enquanto_a_leitura_falha_volta_a_oferecer_se(self) -> None:
        self.com.sem_ler = 1
        self.diz("quero comprar uma camisa azul")
        self.com.sem_ler = 1
        self.toca(self.botoes[0])
        self.assertIn(TEXTOS_DO_LEVANTAMENTO["ponto_por_ler"], self.texto)
        self.diz("ver carrinho")  # escrito, continua a servir
        self.assertPergunta("qual_ponto")

    def test_ver_o_carrinho_ja_sem_carrinho_tem_resposta(self) -> None:
        self.com.sem_ler = 1
        self.diz("quero comprar uma camisa azul")
        ver = self.botoes[0]
        self.diz("cancelar")
        self.toca(ver)
        self.assertTrue(self.texto)
        self.assertNotIn(ver, self.botoes)

    def test_na_confirmacao_repete_se_uma_vez_e_o_botao_volta(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.toca(f"ponto:{A}")
        botao = self.confirmar()
        self.com.sem_ler = 2
        final = self.toca(botao)
        self.assertEqual(len(self.com.criadas()), 2)
        self.assertEqual(self.com.encomendas, {})
        self.assertIn(TEXTOS_DO_LEVANTAMENTO["por_confirmar_outra_vez"], self.texto)
        self.assertFalse(final["cart"].get("criacao_incerta"))
        self.assertEqual(self.confirmar(), botao)
        self.toca(botao)
        self.assertEqual(len(self.com.encomendas), 1)

    def test_o_com_em_baixo_repete_e_diz_se(self) -> None:
        """Ramo transitorio: a repeticao e a do §6.5, e o texto o da queda (KAM-459)."""
        self.com.avarias["/internal/propose-cart"] = [(503, "UPSTREAM_DOWN")]
        self.diz("quero comprar uma camisa azul")
        self.assertPergunta("qual_ponto")
        self.com.avarias["/internal/propose-cart"] = [(503, "UPSTREAM_DOWN")] * 2
        self.toca(f"ponto:{A}")
        self.assertIn(FRASE_DO_AVISO["CARRINHO_POR_ACTUALIZAR"], self.texto)


class TestSemAFlag(ComPontos):
    PORTAS = {**ComPontos.PORTAS, "pontos": False}

    def test_nada_muda(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.toca(self.confirmar())
        self.assertEqual(self.texto, MSG_PEDIDO_REGISTADO)
        self.assertNotIn("com_ponto", self.com.pedidos[0]["corpo"])
        self.assertNotIn("levantamento_ponto_id", self.com.criadas()[0])

    def test_desligar_a_do_agr_larga_o_ponto_do_carrinho(self) -> None:
        """Sem isto, o COM recusava o ponto e o mesmo botao voltava sempre, sem explicacao."""
        for toca_ja in (True, False):
            with self.subTest(confirma_logo=toca_ja):
                self.nova_conversa(_loja(), pontos=True)
                self.diz("quero comprar uma camisa azul")
                self.toca(f"ponto:{A}")
                self.com.pontos = []
                object.__setattr__(self.deps, "pontos", False)  # o mesmo carrinho, outro arranque
                if not toca_ja:
                    self.diz("ver carrinho")
                self.toca(self.confirmar())
                self.assertIn(MSG_PEDIDO_REGISTADO, self.texto)
                self.assertNotIn("levantamento_ponto_id", self.com.criadas()[-1])

    def test_desligar_a_do_com_larga_o_ponto_e_diz_o(self) -> None:
        self.nova_conversa(_loja(), pontos=True)
        self.diz("quero comprar uma camisa azul")
        self.toca(f"ponto:{A}")
        self.com.desligado = True
        self.toca(self.confirmar())
        self.assertIn(TEXTOS_DO_LEVANTAMENTO["por_confirmar_outra_vez"], self.texto)
        self.toca(self.confirmar())
        self.assertIn(MSG_PEDIDO_REGISTADO, self.texto)

    def test_um_com_sem_pontos_nao_trava_a_venda(self) -> None:
        self.nova_conversa(_loja(), pontos=True)
        self.com.desligado = True
        self.diz("quero comprar uma camisa azul")
        self.assertTrue(self.confirmar())


class TestAsLinhas(unittest.TestCase):
    def test_a_semana(self) -> None:
        for horario, dito in (
            (["08:00-18:00"] * 7, "todos os dias das 08h00 às 18h00"),
            (["00:00-24:00"] * 7, "todos os dias a qualquer hora"),
            (
                ["08:00-12:30,14:00-18:00"] * 5 + ["", ""],
                "segunda a sexta das 08h00 às 12h30 e 14h00 às 18h00; sábado e domingo fechado",
            ),
            (
                ["", "08:00-18:00", "", "", "", "09:00-24:00", "09:00-24:00"],
                "segunda fechado; terça das 08h00 às 18h00; quarta a sexta fechado; "
                "sábado e domingo das 09h00 às 24h00",
            ),
        ):
            with self.subTest(dito):
                self.assertEqual(levantamento.horario_da_semana(horario), dito)

    def test_o_detalhe_cabe_na_linha_da_meta(self) -> None:
        comprida = "Avenida Comandante Che Guevara, prédio 1234, loja 56, Maculusso, Ingombota, Luanda"
        for horario in (["08:00-12:30,14:00-18:00"] * 7, SEMANA, [""] * 7):
            dito = levantamento.detalhe({"endereco": comprida, "horario": horario}, QUARTA)
            self.assertLessEqual(len(dito), 72)
            self.assertIn("…", dito)
        self.assertTrue(levantamento.detalhe(TALATONA, QUARTA).endswith(" · hoje 08h00-18h00"))

    def test_o_dia_de_hoje_e_o_de_luanda(self) -> None:
        # 23h30 de sabado em UTC ja e domingo em Luanda.
        sabado = datetime.datetime(2026, 12, 26, 23, 30, tzinfo=datetime.timezone.utc)
        self.assertEqual(levantamento.horario_de_hoje({"horario": SEMANA}, sabado), "hoje fechado")

    def test_hoje_e_o_dia_marcado_e_nao_o_da_semana(self) -> None:
        marcados = ["2026-12-20/2026-12-22=", "2026-12-23/2026-12-23=08:00-12:00", "2026-12-24/2026-12-27="]
        for hora, dito in (("2026-12-22T22:30", "hoje fechado"), ("2026-12-22T23:30", "hoje 08h00-12h00")):
            with self.subTest(hora):
                agora = datetime.datetime.fromisoformat(f"{hora}+00:00")
                self.assertEqual(levantamento.horario_de_hoje({**TALATONA, "diasMarcados": marcados}, agora), dito)

    def test_os_dias_marcados_que_ai_vem(self) -> None:
        """Quarta, 23 de Dezembro: de hoje a 30."""
        for marcados, dito in (
            ([], None),
            (["2026-12-25/2026-12-25="], "Fechado a 25 de Dezembro"),
            (["2026-12-23/2026-12-23="], "Fechado a 23 de Dezembro"),
            (["2026-12-30/2027-01-02="], "Fechado de 30 de Dezembro a 2 de Janeiro"),
            (["2026-12-20/2026-12-26="], "Fechado até 26 de Dezembro"),
            (["2026-12-24/2026-12-24=", "2026-12-25/2026-12-26="], "Fechado de 24 a 26 de Dezembro"),
            (
                ["2026-12-24/2026-12-24=08:00-12:00", "2026-12-25/2026-12-25=", "2026-12-27/2026-12-28=00:00-24:00"],
                "A 24 de Dezembro das 08h00 às 12h00; fechado a 25 de Dezembro; de 27 a 28 de Dezembro a qualquer hora",
            ),
            (["2026-12-20/2026-12-22=", "2026-12-31/2027-01-01="], None),
        ):
            with self.subTest(dito):
                self.assertEqual(levantamento.dias_diferentes({"diasMarcados": marcados}, QUARTA), dito)

    def test_um_com_anterior_nao_manda_os_dias(self) -> None:
        antigo = {c: v for c, v in TALATONA.items() if c != "diasMarcados"}
        self.assertEqual(levantamento.linhas_do_ponto(antigo, QUARTA), levantamento.linhas_do_ponto(TALATONA, QUARTA))

    def test_fechada_por_muito_tempo_sai_sem_previsao(self) -> None:
        fechada = {**TALATONA, "diasMarcados": ["2026-12-23/2027-02-20="], "prontoDesde": None}
        linhas = levantamento.linhas_do_ponto(fechada, QUARTA)
        self.assertEqual(linhas[-1], "Fechado de 23 de Dezembro a 20 de Fevereiro")


class TestOValidadorEAGuarda(unittest.TestCase):
    LINHAS = levantamento.linhas_do_ponto(
        {**TALATONA, "prontoDesde": None, "diasMarcados": ["2026-12-25/2026-12-25="]}, QUARTA, com_contacto=True
    )
    FACTS = levantamento.factos_das_linhas(LINHAS, iter("abcdef").__next__, "")

    def test_a_linha_so_vale_inteira(self) -> None:
        texto = renderizar([{"type": "linhas_da_loja", "fact_ids": [f.fact_id for f in self.FACTS]}], self.FACTS).texto
        self.assertEqual(texto.splitlines(), list(self.LINHAS))
        self.assertTrue(validar(texto, self.FACTS).ok)
        self.assertFalse(validar(texto.replace("n.º 12", "n.º 13"), self.FACTS).ok)
        self.assertFalse(validar(texto, ()).ok)

    def test_sem_o_fact_nao_ha_linha(self) -> None:
        for facts in ((), (Fact("a", "store_line", "duas\nlinhas", ""),), (Fact("a", "total", 5, ""),)):
            with self.subTest(facts), self.assertRaises(BlocoInvalidoError):
                renderizar([{"type": "linhas_da_loja", "fact_ids": ["a"]}], facts)

    def test_a_guarda_so_deixa_sair_o_contacto_da_loja(self) -> None:
        import asyncio

        def violacao(texto: str) -> Any:
            estado = {"draft": {"texto": texto}, "facts": self.FACTS}
            deps = mock.Mock(metricas=None, dominios_permitidos=())
            return (asyncio.run(envio.guard_out(deps)(estado)).get("draft") or {}).get("violacao")

        contacto = "\n".join(self.LINHAS)
        self.assertIsNone(violacao(contacto))
        self.assertEqual(violacao(contacto + "\nLigue 999 000 398"), "fuga")


class TestInformacaoDaLoja(unittest.TestCase):
    LOJA = (("nome", "zona", "plus_code", "fuso_horario"), [("Casa Kianda", "Luanda", "6GCR2F", "Africa/Luanda")])
    COLUNAS = ("nome", "endereco", "contacto_publico", "horario", "dias_marcados")

    def _linhas(self, *pontos: tuple[Any, ...]) -> list[str]:
        ligacao = _Ligacao(outro=self.LOJA, pickup_points=(self.COLUNAS, [p if len(p) == 5 else (*p, []) for p in pontos]))
        ctx = ToolContext(
            tenant_id="11111111-1111-4111-8111-111111111111", channel_id="c1", contact_id="k1",
            conversation_id="v1", turn_id="t1", vertical="vendedor", run_id="r1", graph_version="1",
        )
        pedido = Pedido(ctx=ctx, args=get_store_info.ArgumentosDeGetStoreInfo(), timeout_ms=2000, ligacao=ligacao)
        resposta = get_store_info.executar_com_pontos(pedido)
        self.assertEqual(resposta.data["nome"], "Casa Kianda")
        return [f.value for f in resposta.facts]

    def test_um_ponto_e_a_loja(self) -> None:
        self.assertEqual(
            self._linhas(("Loja Talatona", "Rua do Mercado, n.º 12", "+244999000397", ["00:00-24:00"] * 7)),
            [
                "Agora está aberto",
                "Morada: Rua do Mercado, n.º 12",
                "Horário: todos os dias a qualquer hora",
                "Contacto da loja: +244 999 000 397",
            ],
        )

    def test_varios_pontos_levam_o_nome(self) -> None:
        linhas = self._linhas(
            ("Loja Talatona", "Rua do Mercado", None, SEMANA), ("Loja 2 Viana", "Estrada de Catete", None, SEMANA)
        )
        self.assertEqual(
            [l for l in linhas if l.startswith("Ponto")],
            ["Ponto de levantamento: Loja Talatona", "Ponto de levantamento: Loja 2 Viana"],
        )

    def test_dez_pontos_cabem_na_mensagem(self) -> None:
        """Com a semana de cada um passava dos 4 096 caracteres, e o cliente ficava sem resposta."""
        semana = ["08:00-12:30,14:00-18:00", "08:00-18:00"] * 3 + [""]
        linhas = self._linhas(*[(f"Ponto {n}" + "a" * 16, "R" * 120, "+244999000397", semana) for n in range(10)])
        self.assertLess(len("\n".join(linhas)), 3_000)
        self.assertEqual(sum(l.startswith("Horário: hoje ") for l in linhas), 10)

    def test_quatro_pontos_com_tudo_diferente_cabem(self) -> None:
        """KAM-474: o pior caso com a semana escrita, com um dia marcado diferente em cada dia."""
        horas = [f"08:0{n}-12:30,14:00-18:00" for n in range(8)]
        hoje = datetime.datetime.now(levantamento.LUANDA).date()
        dias = [(hoje + datetime.timedelta(days=n)).isoformat() for n in range(8)]
        marcados = [f"{d}/{d}={h}" for d, h in zip(dias, horas, strict=True)]
        cheio = ("R" * 120, "+244999000397", horas[:7], marcados)
        linhas = self._linhas(*[(f"Ponto {n}" + "a" * 16, *cheio) for n in range(4)])
        self.assertLess(len("\n".join(linhas)), 3_100)
        self.assertTrue(any(l.startswith("Horário: hoje ") for l in linhas))

    def test_a_loja_diz_o_dia_marcado_que_le_da_base(self) -> None:
        hoje = datetime.datetime.now(levantamento.LUANDA).date()
        fechado = ("Loja", "Rua do Mercado", None, SEMANA, [f"{hoje}/{hoje}="])
        self.assertIn(f"Fechado a {hoje.day} de {levantamento.MESES[hoje.month - 1]}", self._linhas(fechado))
        self.assertEqual(self._linhas(*[fechado] * 10).count("Horário: hoje fechado"), 10)

    def test_sem_pontos_fica_o_que_havia(self) -> None:
        self.assertEqual(self._linhas(), [])

    def test_o_arranque_escolhe_o_executor(self) -> None:
        def executor(catalogo: Any) -> Any:
            return catalogo["get_store_info"].executor

        self.assertIs(executor(catalogo_do_piloto()), get_store_info.executar)
        com = catalogo_do_piloto({"get_store_info": get_store_info.executar_com_pontos})
        self.assertIs(executor(com), get_store_info.executar_com_pontos)


# Os ensaios herdados do `ComVariasLinhas` sao so o andaime: nenhum corre aqui.
del ComVariasLinhas, ComPontos

if __name__ == "__main__":
    unittest.main()
