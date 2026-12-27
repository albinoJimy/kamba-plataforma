"""KAM-459: uma queda curta do COM ou do IDX no `cart_build` nao entrega o cliente a uma pessoa.

A 2026-12-24, em `staging`, uma instalacao parou o `com` 92 segundos, e as duas mensagens que o
cliente escreveu nesse intervalo abriram duas passagens. As conversas correm no grafo inteiro,
turno a turno, com o `estado_inicial` em cada um, como no `test_carrinho_entre_turnos`.
"""

from __future__ import annotations

import unittest
from typing import Any

import test_vendedor as tv
from kamba_agr.estado import CAMPOS_DO_TURNO
from kamba_agr.tls.erros import UPSTREAM_DOWN, UPSTREAM_TIMEOUT, ErroDeTool
from kamba_agr.verticais.vendedor.arestas import FALHA_DE_MOMENTO
from kamba_agr.verticais.vendedor.carrinho import TOLERANCIA_DA_QUEDA_S
from kamba_agr.verticais.vendedor.textos import TEXTOS_DA_ENCOMENDA
from test_carrinho_entre_turnos import ComDoCarrinho, Conversa

ROTA = "/internal/propose-cart"
PEDIDO = "quero comprar uma camisa azul"
#: O `turn_id` e o `wamid`: o mesmo e o turno repetido.
REPETIDO = "wamid.HBgMMjQ0OTAwMDAwMDAwFQIAEhggREPETIDO"
FRASE = TEXTOS_DA_ENCOMENDA["falha_de_momento"]


class Queda(unittest.TestCase):
    PORTAS: dict[str, Any] = {}

    def setUp(self) -> None:
        self.com = ComDoCarrinho()
        self.hnd = tv.Handoff()
        self.pesquisa_em_baixo = False
        verdadeira = tv.BackendDeEnsaio().search_catalog

        def pesquisa(*args: Any, **kwargs: Any) -> Any:
            if self.pesquisa_em_baixo:
                raise ErroDeTool(UPSTREAM_DOWN, "em baixo")
            return verdadeira(*args, **kwargs)

        self.conversa = Conversa(
            com=self.com, pesquisa=pesquisa, hnd=self.hnd, **self.PORTAS
        )

    def diz(self, texto: str = PEDIDO, *, cai: str | None = None) -> dict[str, Any]:
        """Um turno; `cai` e o erro do `propose-cart` nas duas tentativas."""
        self.com.avarias[ROTA] = [(503, cai)] * 2 if cai else []
        return self.conversa.turno(texto)

    @property
    def ultima(self) -> tuple[str, tuple[str, ...]]:
        texto, _, botoes = self.conversa.saida.enviadas[-1]
        return texto, tuple(botoes)

    def assertFicaNoAssistente(self, final: dict[str, Any]) -> None:
        self.assertIn(FALHA_DE_MOMENTO, final["avisos"])
        self.assertIsNone(final.get("handoff"))
        self.assertEqual(self.hnd.abertos, {})
        self.assertIn(FRASE, self.ultima[0])
        self.assertEqual(self.ultima[1], ("falar_com_humano",))

    def assertVaiAUmaPessoa(self, final: dict[str, Any]) -> None:
        self.assertEqual(len(self.hnd.abertos), 1)
        self.assertEqual(final["handoff_motivo"], "upstream")
        self.assertEqual(self.hnd.recebido[-1]["motivo"], "upstream")
        self.assertIn("por uma falha no sistema.", self.hnd.recebido[-1]["resumo"])

    def test_a_queda_curta_diz_se_e_nao_abre_passagem(self) -> None:
        for codigo in (UPSTREAM_DOWN, UPSTREAM_TIMEOUT):
            with self.subTest(codigo):
                self.setUp()
                final = self.diz(cai=codigo)
                self.assertEqual(self.com.contar("propose-cart"), 2)
                self.assertFicaNoAssistente(final)
                self.assertIsNone(final.get("cart"))
                self.assertNotIn("Camisa", self.ultima[0])
                # Sem a jornada nao se lembra o artigo (KAM-358).
                self.assertEqual(bool(final.get("ultima_oferta")), bool(self.PORTAS))

    def test_insistir_na_mesma_queda_nao_a_faz_durar(self) -> None:
        """Conta o tempo, e nao as mensagens: o caso de `staging`, e mais tres pelo meio."""
        for _ in range(5):
            self.assertFicaNoAssistente(self.diz(cai=UPSTREAM_DOWN))
            self.conversa.relogio.avancar(20)

    def test_a_queda_que_dura_vai_a_uma_pessoa_com_o_motivo(self) -> None:
        self.diz(cai=UPSTREAM_DOWN)
        self.conversa.relogio.avancar(TOLERANCIA_DA_QUEDA_S - 1)
        self.assertFicaNoAssistente(self.diz(cai=UPSTREAM_DOWN))
        self.conversa.relogio.avancar(1)
        final = self.diz(cai=UPSTREAM_DOWN)
        self.assertVaiAUmaPessoa(final)

    def test_um_carrinho_feito_acaba_com_a_queda(self) -> None:
        self.diz(cai=UPSTREAM_DOWN)
        self.conversa.relogio.avancar(60)
        final = self.diz()
        self.assertEqual(final["stage"], "awaiting_confirm")
        self.assertNotIn(FRASE, self.ultima[0])
        self.assertIsNone(final["queda_do_carrinho"])
        self.conversa.relogio.avancar(TOLERANCIA_DA_QUEDA_S)
        self.com.avarias[ROTA] = [(503, UPSTREAM_DOWN)] * 2
        self.conversa.turno("quero comprar 2 camisa azul")
        self.assertEqual(self.hnd.abertos, {})

    def test_uma_recusa_do_com_tambem_acaba_com_a_queda(self) -> None:
        self.diz(cai=UPSTREAM_DOWN)
        self.conversa.relogio.avancar(60)
        self.com.avarias[ROTA] = [(409, "OUT_OF_STOCK")]
        self.conversa.turno(PEDIDO)
        self.conversa.relogio.avancar(600)
        self.assertFicaNoAssistente(self.diz(cai=UPSTREAM_DOWN))

    def test_uma_pergunta_nossa_nao_acaba_com_a_queda(self) -> None:
        """Perguntar a quantidade nao fala com o COM."""
        self.diz(cai=UPSTREAM_DOWN)
        self.conversa.relogio.avancar(TOLERANCIA_DA_QUEDA_S)
        self.conversa.turno("quero comprar 2 ou 3 camisa azul")
        self.assertVaiAUmaPessoa(self.diz("2", cai=UPSTREAM_DOWN))

    def test_depois_de_uma_pessoa_a_queda_recomeca(self) -> None:
        self.diz(cai=UPSTREAM_DOWN)
        self.conversa.turno(botao="falar_com_humano")
        self.conversa.relogio.avancar(TOLERANCIA_DA_QUEDA_S)
        final = self.diz(cai=UPSTREAM_DOWN)
        self.assertIn(FALHA_DE_MOMENTO, final["avisos"])
        self.assertEqual(len(self.hnd.abertos), 1)

    def test_o_turno_repetido_da_passagem_continua_passagem(self) -> None:
        """O HND nao aceitou e a fila repete o *job*: a mesma saida, e nao «daqui a pouco»."""
        self.hnd.disponivel = False
        self.diz(cai=UPSTREAM_DOWN)
        self.conversa.relogio.avancar(TOLERANCIA_DA_QUEDA_S)
        for _ in range(2):
            self.com.avarias[ROTA] = [(503, UPSTREAM_DOWN)] * 2
            final = self.conversa.turno(PEDIDO, wamid=REPETIDO)
            self.assertIn(UPSTREAM_DOWN, final["avisos"])
            self.assertEqual(final["handoff"]["status"], "degraded")
        # E a mensagem seguinte e outra queda.
        self.assertIn(FALHA_DE_MOMENTO, self.diz(cai=UPSTREAM_DOWN)["avisos"])

    def test_quem_pediu_varias_unidades_nao_fica_com_uma(self) -> None:
        self.diz("quero comprar 3 camisa azul", cai=UPSTREAM_DOWN)
        self.assertIsNone(self.diz("sim").get("cart"))
        self.assertEqual(self.diz("3")["cart"]["items"][0][1], 3)

    def test_uma_queda_de_outra_hora_nao_conta(self) -> None:
        self.diz(cai=UPSTREAM_DOWN)
        self.conversa.relogio.avancar(3600)
        self.assertFicaNoAssistente(self.diz(cai=UPSTREAM_DOWN))

    def test_a_pesquisa_em_baixo_tem_o_mesmo_tratamento(self) -> None:
        self.pesquisa_em_baixo = True
        self.assertFicaNoAssistente(self.diz())
        self.conversa.relogio.avancar(TOLERANCIA_DA_QUEDA_S)
        self.assertVaiAUmaPessoa(self.diz())

    def test_recupera_na_repeticao_sem_a_frase(self) -> None:
        self.com.avarias[ROTA] = [(503, UPSTREAM_DOWN)]
        final = self.conversa.turno(PEDIDO)
        self.assertEqual(final["stage"], "awaiting_confirm")
        self.assertNotIn(FRASE, self.ultima[0])
        self.assertIsNone(final.get("queda_do_carrinho"))

    def test_pedir_uma_pessoa_durante_a_queda_continua_pedido_humano(self) -> None:
        self.diz(cai=UPSTREAM_DOWN)
        final = self.conversa.turno(botao="falar_com_humano")
        self.assertEqual(len(self.hnd.abertos), 1)
        self.assertEqual(final["handoff_motivo"], "pedido_humano")

    def test_a_resposta_a_quantidade_nao_se_perde(self) -> None:
        """O «2» caiu com o COM: outro «2» daqui a pouco ainda e a resposta."""
        self.conversa.turno("quero comprar 2 ou 3 camisa azul")
        self.assertIn("Quantas unidades", self.ultima[0])
        self.assertFicaNoAssistente(self.diz("2", cai=UPSTREAM_DOWN))
        self.assertEqual(self.diz("2")["cart"]["items"][0][1], 2)

    def test_a_queda_atravessa_turnos(self) -> None:
        self.assertNotIn("queda_do_carrinho", CAMPOS_DO_TURNO)


class QuedaComAJornada(Queda):
    PORTAS = {"jornada": True}

    def test_quero_esse_e_o_artigo_que_caiu(self) -> None:
        self.assertEqual(self.diz(cai=UPSTREAM_DOWN)["ultima_oferta"]["sku"], "SKU-100")
        self.assertEqual(self.diz("quero esse")["cart"]["items"][0][0], "SKU-100")

    def test_a_pesquisa_em_baixo_sem_artigo_guarda_o_anterior(self) -> None:
        self.diz()
        self.pesquisa_em_baixo = True
        final = self.diz("quero comprar")
        self.assertFicaNoAssistente(final)
        self.assertEqual(final["ultima_oferta"]["sku"], "SKU-100")

    def test_com_a_pesquisa_em_baixo_esquece_se_o_artigo_anterior(self) -> None:
        self.diz()
        self.pesquisa_em_baixo = True
        final = self.diz("quero comprar um perfume")
        self.assertIsNone(final["ultima_oferta"])


class QuedaComVariasLinhas(QuedaComAJornada):
    PORTAS = {"jornada": True, "varias_linhas": True}

    def test_um_toque_na_lista_nao_acaba_com_a_queda(self) -> None:
        """O `cart:mais` renova o prazo do carrinho sem falar com o COM."""
        self.diz()
        self.pesquisa_em_baixo = True
        self.assertFicaNoAssistente(self.diz("quero comprar um perfume"))
        self.conversa.turno(botao="cart:mais")
        self.conversa.relogio.avancar(TOLERANCIA_DA_QUEDA_S)
        self.assertVaiAUmaPessoa(self.diz("quero comprar um perfume"))


if __name__ == "__main__":
    unittest.main()
