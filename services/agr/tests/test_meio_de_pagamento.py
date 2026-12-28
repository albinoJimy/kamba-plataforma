"""KAM-400: como o cliente paga, com a flag `KAMBA_MEIOS_DE_PAGAMENTO`.

As conversas correm no grafo inteiro, sobre o duplo do COM do `test_carrinho_de_varias_linhas` com
os meios por cima. As formas das respostas sao as do `services/com/src/api/encomendas.ts`; a regra
de cada recusa mede-se do lado de la (`services/com/tests/`, `db/tests_entrada/`).
"""

from __future__ import annotations

import asyncio
import dataclasses
import unittest
import uuid
from typing import Any
from unittest import mock

from kamba_agr import metricas as m
from kamba_agr import saida
from kamba_agr.escolhas import LISTA, BOTOES, Opcao, aberta_de, componente
from kamba_agr.eventos import encomenda as enc
from kamba_agr.eventos import handlers
from kamba_agr.meios_da_encomenda import MeioPorMudar, MeiosPeloCom
from kamba_agr.tls.com import RespostaDoCom
from kamba_agr.tls.contexto import Confirmation
from kamba_agr.tls.meios import MOTIVOS_DO_MEIO
from kamba_agr.verticais.vendedor import meios as meios_mod
from kamba_agr.verticais.vendedor import perguntas
from kamba_agr.verticais.vendedor.apoio import Dependencias
from kamba_agr.verticais.vendedor.encaminhadores import r_intent
from kamba_agr.verticais.vendedor.escolha import escolheu_por_escrito
from kamba_agr.verticais.vendedor.textos import (
    FRASE_COM_O_CARRINHO,
    FRASE_DO_AVISO,
    MSG_PEDIDO_REGISTADO,
    MEIO_POR_EXTENSO,
    TEXTOS_DOS_MEIOS as T,
)
from test_carrinho_de_varias_linhas import CAMISA, O_MESMO, ComDaLoja, ComVariasLinhas, _loja
from test_referencia_ao_cliente import (
    COBRANCA,
    LIDO_EM,
    NUMERO_PUBLICO,
    ORDEM,
    RESPOSTA,
    ContactoFixo,
    EncomendaFixa,
    OutboundEspiao,
    cobranca,
    com_conversa,
    corpo,
    envelope_de_paga,
    envelope_manual,
    leitura,
    leitura_manual,
    monta,
)

ROTA = "/internal/change-payment-method"
NUMERO = "K7Q2M9XA"


class ComDosMeios(ComDaLoja):
    """O COM com os meios da loja, que o ensaio muda a meio."""

    def __init__(self, produtos: list[Any], *meios: str) -> None:
        super().__init__(produtos)
        self.meios = list(meios)
        #: O COM com a flag dele desligada.
        self.desligado = False
        #: `None` antes de haver encomenda; depois, o meio dela.
        self.da_encomenda: str | None = None
        self.em_curso = ""
        #: O meio com que a encomenda ja existia, se o COM a criou sem o dizer.
        self.meio_da_repeticao: str | None = None

    def _recusa(self, motivo: str) -> RespostaDoCom:
        meios = [] if self.desligado else self.meios
        return RespostaDoCom(400, {"tipo": "erro", "erro": "VALIDATION_ERROR", "motivo": motivo, "meios": meios})

    def _propor(self, rota: str, corpo: dict[str, Any]) -> RespostaDoCom:
        resposta = super()._propor(rota, corpo)
        if corpo.get("com_meios") is True and resposta.estado == 200 and not self.desligado:
            resposta.corpo["valor"]["meios"] = list(self.meios)
        return resposta

    def _serve(self, meio: str) -> RespostaDoCom | None:
        if self.desligado or not self.meios:
            return self._recusa("loja_sem_meios")
        return None if meio in self.meios else self._recusa("meio_inactivo")

    def transporte(self, url, cabecalhos, corpo, timeout) -> RespostaDoCom:
        rota = url[url.index("/internal/") :]
        if rota == "/internal/list-orders":
            itens = [
                {
                    "orderId": "id-1",
                    "numeroPublico": NUMERO,
                    "estado": "aguarda_pagamento",
                    "contactId": corpo["contact_id"],
                    "totalMinor": "1250000",
                    "currency": "AOA",
                }
            ]
            return RespostaDoCom(200, {"tipo": "ok", "valor": {"itens": itens if self.da_encomenda else []}})
        if rota == ROTA and not self.avarias.get(rota):
            self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
            return self._mudar(corpo)
        meio = corpo.get("meio_pagamento")
        if rota == "/internal/create-order" and meio and not self.encomendas and not self.avarias.get(rota):
            recusa = self._serve(meio)
            if recusa is not None:
                self.pedidos.append({"rota": rota, "corpo": dict(corpo)})
                return recusa
        resposta = super().transporte(url, cabecalhos, corpo, timeout)
        if rota == "/internal/create-order" and resposta.estado == 200 and self.da_encomenda is None:
            self.da_encomenda = self.meio_da_repeticao or meio
            resposta.corpo["valor"]["meioPagamento"] = self.da_encomenda
        return resposta

    def _mudar(self, corpo: dict[str, Any]) -> RespostaDoCom:
        meio = corpo.get("meio")
        mudou = meio is not None and meio != self.da_encomenda
        if mudou:
            recusa = self._recusa(self.em_curso) if self.em_curso else self._serve(meio)
            if recusa is not None:
                return recusa
            self.da_encomenda = meio
        meios = [] if self.em_curso or self.desligado else self.meios
        valor = {
            "order_id": corpo["order_id"],
            "numero_publico": NUMERO,
            "meio": self.da_encomenda,
            "meios": meios,
            "mudou": mudou,
        }
        return RespostaDoCom(200, {"tipo": "ok", "valor": valor})

    def corpos(self, rota: str) -> list[dict[str, Any]]:
        return [p["corpo"] for p in self.pedidos if p["rota"] == rota]

    def criadas(self) -> list[dict[str, Any]]:
        return self.corpos("/internal/create-order")

    def mudancas(self) -> list[str]:
        return [c["meio"] for c in self.corpos(ROTA) if c.get("meio")]


class ComMeios(ComVariasLinhas):
    PORTAS = {
        "varias_linhas": True,
        "jornada": True,
        "tradutor": True,
        "meios": True,
        "consulta_da_encomenda": True,
    }
    MEIOS: tuple[str, ...] = ("transferencia", "multicaixa_express", "numerario_loja")

    def nova_conversa(self, produtos: list[Any], **portas: Any) -> None:
        def dependencias(**campos: Any) -> Dependencias:
            from kamba_agr.encomendas_abertas import EncomendasAbertas

            cliente = self.com.cliente()
            campos["meios_da_encomenda"] = MeiosPeloCom(cliente)
            campos["encomendas_abertas"] = EncomendasAbertas(cliente)
            self.deps = Dependencias(**campos)
            return self.deps

        with (
            mock.patch(
                "test_carrinho_de_varias_linhas.ComDaLoja", lambda p: ComDosMeios(p, *self.MEIOS)
            ),
            mock.patch("test_carrinho_entre_turnos.Dependencias", dependencias),
        ):
            super().nova_conversa(produtos, opcoes_abertas=self._no_ecra, **portas)

    def _no_ecra(self, _estado: Any) -> Any:
        """Como a base: a ultima resposta **com opcoes**, mesmo com outra sem elas a seguir."""
        enviada = self.conversa.saida
        for i in reversed(range(len(enviada.enviadas))):
            aberta = aberta_de(self._botoes_crus(i), enviada.listas[i])
            if aberta is not None:
                return aberta
        return None

    def _botoes_crus(self, qual: int = -1) -> list[dict[str, str]]:
        crus = self.conversa.saida.enviadas[qual][2]
        return [b if isinstance(b, dict) else {"id": b, "titulo": saida.titulo_do_botao(b)} for b in crus]

    @property
    def ids(self) -> list[str]:
        return [b["id"] for b in self._botoes_crus()]

    @property
    def titulos(self) -> list[str]:
        return [b["titulo"] for b in self._botoes_crus()]

    def confirmar(self) -> str:
        return next(b for b in self.ids if b.startswith("confirm:"))

    def do_meio(self, meio: str) -> str:
        return next(b for b in (*self.ids, *self.lista) if b.split(":")[1:2] == [meio])

    def ate_a_pergunta(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.toca(self.confirmar())

    def encomendar(self, meio: str = "transferencia") -> list[str]:
        """Escolhe o `meio`, e devolve os botoes da pergunta, que ficam no ecra."""
        self.ate_a_pergunta()
        ids = self.ids
        self.toca(self.do_meio(meio))
        self.assertEqual(self.com.da_encomenda, meio)
        return ids


class TestEscolher(ComMeios):
    def test_com_mais_de_um_pergunta_e_a_encomenda_leva_o_escolhido(self) -> None:
        """Caminho feliz."""
        self.diz("quero comprar uma camisa azul")
        self.assertNotIn("Forma de pagamento", self.texto)
        botao = self.confirmar()
        self.toca(botao)
        self.assertEqual(self.texto, T["qual_meio"])
        self.assertEqual(self.titulos, ["Transferência", "Multicaixa Express", "Numerário na loja"])
        self.assertEqual(self.com.criadas(), [])
        final = self.toca(self.do_meio("multicaixa_express"))
        [criada] = self.com.criadas()
        self.assertEqual(criada["meio_pagamento"], "multicaixa_express")
        self.assertEqual(criada["cart_id"], botao.removeprefix("confirm:"))
        self.assertIn(MSG_PEDIDO_REGISTADO, self.texto)
        self.assertEqual(final["stage"], "awaiting_payment")

    def test_o_mesmo_turno_repetido_nao_cria_outra_nem_muda(self) -> None:
        """Ramo do prazo: o *job* volta a fila."""
        self.ate_a_pergunta()
        botao = self.do_meio("transferencia")
        self.toca(botao, wamid=O_MESMO)
        self.toca(botao, wamid=O_MESMO)
        self.assertIn(MSG_PEDIDO_REGISTADO, self.texto)
        self.assertEqual(len(self.com.encomendas), 1)
        self.assertEqual(self.com.mudancas(), [])

    def test_um_carrinho_vencido_nao_se_paga(self) -> None:
        self.ate_a_pergunta()
        botao = self.do_meio("transferencia")
        self.conversa.relogio.agora += 10**6
        self.toca(botao)
        self.assertIn(FRASE_DO_AVISO["STALE_CONFIRMATION"], self.texto)
        self.assertEqual(self.com.encomendas, {})

    def test_o_botao_de_outro_carrinho_nao_cria(self) -> None:
        self.ate_a_pergunta()
        velho = self.do_meio("transferencia")
        self.diz("quero 2 perfume rosa")
        self.toca(velho)
        self.assertEqual(self.com.encomendas, {})
        self.assertIn(FRASE_COM_O_CARRINHO["STALE_CONFIRMATION"], self.texto)
        self.assertTrue(self.confirmar())

    def test_escrito_mostra_os_botoes_outra_vez_e_nao_cria(self) -> None:
        self.ate_a_pergunta()
        esperados = self.titulos
        for dito in ("Transferência", "numerário", "pode ser em dinheiro?", "Quero pagar por transferência, por favor", "o segundo"):
            with self.subTest(dito):
                self.diz(dito)
                self.assertEqual(self.com.encomendas, {})
                self.assertEqual(self.titulos, esperados, self.texto)
                self.assertEqual(self.texto, "Para registar o pedido, toque numa destas opções.")

    def test_mudar_o_meio_por_escrito_nao_fala_em_registar(self) -> None:
        """KAM-480: o pedido ja esta registado; o toque so muda a forma de pagamento."""
        ids = self.encomendar("transferencia")
        self.com.meios.remove("multicaixa_express")
        self.toca(ids[1])
        esperados = self.titulos
        self.diz("numerário")
        self.assertEqual(self.texto, "Para escolher, toque numa destas opções.")
        self.assertEqual(self.titulos, esperados)
        self.assertEqual(self.com.da_encomenda, "transferencia")

    def test_o_que_so_fala_de_um_meio_nao_e_a_resposta(self) -> None:
        """Achado da revisao: a pergunta fica no ecra, e engolia o que o cliente dizia a seguir."""
        ditos = (
            "transferência feita",
            "segue o comprovativo da transferência",
            "quero falar com uma pessoa sobre a transferência",
            "qual é o IBAN para a transferência?",
            "quanto custa o carregador em dinheiro?",
        )
        self.ate_a_pergunta()
        aberta, estado = self._no_ecra({}), {"cart": {"cart_id": "C"}}
        for dito in ditos:
            self.assertFalse(meios_mod.escreveu_um_meio(self.deps, estado, aberta, dito), dito)
        self.assertTrue(meios_mod.escreveu_um_meio(self.deps, estado, aberta, "transferência"))
        # Com o pedido feito a pergunta acabou, ainda que continue a ser a ultima com opcoes.
        self.toca(self.do_meio("transferencia"))
        self.diz("transferência")
        self.assertNotIn(T["qual_meio"], self.texto)
        self.assertNotIn("Multicaixa Express", self.titulos)

    def test_a_guarda_cede_a_resposta_escrita(self) -> None:
        self.ate_a_pergunta()
        estado = {"cart": {"cart_id": "C"}, "input_kind": "text"}
        for dito, esperado in (("em dinheiro", True), ("quem ganhou o jogo?", False)):
            self.assertIs(asyncio.run(escolheu_por_escrito(self.deps, estado, dito)), esperado)

    def test_com_o_modelo_em_baixo_o_toque_serve(self) -> None:
        for botao, destino in (("meio:transferencia:C", "confirm"), (f"forma:{NUMERO}", "pay")):
            intencao = "confirmar" if destino == "confirm" else "encomenda"
            estado = {"intent": intencao, "degradado": True, "botao": botao, "input_kind": "interactive"}
            self.assertEqual(r_intent(estado), destino)


class TestUmSo(ComMeios):
    MEIOS = ("multicaixa_express",)

    def test_usa_o_e_di_lo_sem_perguntar(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.assertIn("Forma de pagamento: Multicaixa Express.", self.texto)
        self.toca(self.confirmar())
        self.assertEqual([c["meio_pagamento"] for c in self.com.criadas()], ["multicaixa_express"])
        self.assertIn(MSG_PEDIDO_REGISTADO, self.texto)


class TestNenhum(ComMeios):
    MEIOS = ()

    def test_nao_deixa_confirmar_e_oferece_o_colega(self) -> None:
        """Ramo permanente."""
        self.diz("quero comprar uma camisa azul")
        self.assertIn(T["sem_meios"], self.texto)
        self.assertEqual(self.ids, ["falar_com_humano"])

    def test_o_botao_de_antes_tambem_nao_confirma(self) -> None:
        self.com.meios = ["transferencia"]
        self.diz("quero comprar uma camisa azul")
        botao = self.confirmar()
        self.com.meios = []
        self.toca(botao)
        self.assertIn(T["sem_meios"], self.texto)
        self.assertEqual(self.com.encomendas, {})
        self.toca(botao)
        self.assertEqual(self.ids, ["falar_com_humano"])
        self.com.meios = ["transferencia"]
        self.diz("ver carrinho")
        self.toca(self.confirmar())
        self.assertEqual(len(self.com.encomendas), 1)


class TestDesligadoAMeio(ComMeios):
    def test_o_meio_desligado_volta_a_mostrar_os_activos(self) -> None:
        """Ramo de validacao."""
        self.ate_a_pergunta()
        botao = self.do_meio("transferencia")
        self.com.meios.remove("transferencia")
        self.toca(botao)
        self.assertEqual(self.com.encomendas, {})
        self.assertIn(T["meio_indisponivel"], self.texto)
        self.assertIn("Total: 12 500 Kz", self.texto)
        self.assertIn(T["qual_meio"], self.texto)
        self.assertEqual(self.titulos, ["Multicaixa Express", "Numerário na loja"])
        self.toca(self.do_meio("numerario_loja"))
        self.assertEqual(self.com.da_encomenda, "numerario_loja")

    def test_se_fica_um_so_diz_se_e_confirma_se_no_botao(self) -> None:
        self.ate_a_pergunta()
        botao = self.do_meio("transferencia")
        self.com.meios = ["numerario_loja"]
        self.toca(botao)
        self.assertIn(T["meio_indisponivel"], self.texto)
        self.assertIn("Forma de pagamento: numerário, na loja.", self.texto)
        self.toca(self.confirmar())
        self.assertEqual(self.com.da_encomenda, "numerario_loja")

    def test_com_o_preco_mudado_volta_o_confirmar(self) -> None:
        """O valor novo confirma-se por si, e nao por baixo da escolha do meio."""
        self.ate_a_pergunta()
        botao = self.do_meio("transferencia")
        self.com.meios.remove("transferencia")
        self.com.loja[CAMISA]["preco"] = 1_300_000
        self.toca(botao)
        self.assertIn("Total: 13 000 Kz", self.texto)
        self.assertTrue(self.confirmar())

    def test_desligar_a_flag_do_com_nao_trava_a_venda(self) -> None:
        self.ate_a_pergunta()
        self.com.desligado = True
        self.toca(self.do_meio("transferencia"))
        self.toca(self.confirmar())
        self.assertIn(MSG_PEDIDO_REGISTADO, self.texto)
        self.assertNotIn("meio_pagamento", self.com.criadas()[-1])

    def test_desligar_a_do_agr_a_meio_segue_como_antes(self) -> None:
        self.diz("quero comprar uma camisa azul")
        botao = self.confirmar()
        object.__setattr__(self.deps, "meios", False)
        self.toca(botao)
        self.assertIn(MSG_PEDIDO_REGISTADO, self.texto)
        self.assertNotIn("meio_pagamento", self.com.criadas()[0])


class TestMudar(ComMeios):
    def test_outro_toque_na_mesma_pergunta_muda_a_encomenda(self) -> None:
        """Ramo concorrente: uma encomenda, e o servico de pagamentos troca a cobranca."""
        ids = self.encomendar("transferencia")
        final = self.toca(ids[1])
        self.assertEqual(self.com.mudancas(), ["multicaixa_express"])
        self.assertEqual(len(self.com.encomendas), 1)
        self.assertEqual(self.texto, T["mudou"].format(meio="Multicaixa Express"))
        self.assertEqual(final["stage"], "awaiting_payment")
        self.assertEqual(self.ids, [f"pagar:{NUMERO}"])
        self.toca(ids[2])
        self.assertEqual(self.texto, T["mudou_para_numerario"].format(meio="numerário, na loja"))

    def test_a_encomenda_que_nasceu_com_o_primeiro_meio_di_lo(self) -> None:
        """O COM criou e nao respondeu; o cliente toca noutro meio, e vem a encomenda do primeiro."""
        self.ate_a_pergunta()
        botao = self.do_meio("multicaixa_express")
        self.com.meio_da_repeticao = "transferencia"
        self.toca(botao)
        self.assertIn(T["ficou_com"].format(meio="transferência bancária"), self.texto)
        self.assertTrue(self.ids[0].startswith("forma:"), self.ids)

    def test_com_a_flag_desligada_o_botao_antigo_tem_saida(self) -> None:
        self.encomendar("transferencia")
        object.__setattr__(self.deps, "meios", False)
        self.toca(f"forma:{NUMERO}")
        self.assertEqual(self.com.mudancas(), [])
        self.assertEqual((self.texto, self.ids), (T["ja_nao_muda"], ["falar_com_humano"]))

    def test_o_mesmo_meio_outra_vez_nao_muda_nada(self) -> None:
        ids = self.encomendar("transferencia")
        self.toca(ids[0])
        self.assertEqual(self.texto, T["ja_e_essa"])
        self.assertEqual(self.ids, [f"pagar:{NUMERO}", "falar_com_humano"])
        self.assertEqual(len(self.com.encomendas), 1)

    def test_pela_consulta_do_pedido(self) -> None:
        self.encomendar("transferencia")
        self.diz("como está a minha encomenda?")
        self.assertEqual(self.titulos, ["Ver como pagar", "Mudar pagamento", "Falar com um colega"])
        self.toca(f"forma:{NUMERO}")
        self.assertEqual(self.texto, T["mudar_para"])
        self.assertEqual(self.titulos, ["Multicaixa Express", "Numerário na loja"])
        self.toca(self.do_meio("numerario_loja"))
        self.assertEqual(self.com.da_encomenda, "numerario_loja")

    def test_com_um_meio_so_a_consulta_nao_oferece_mudar(self) -> None:
        self.encomendar("transferencia")
        self.com.meios = ["transferencia"]
        self.diz("como está a minha encomenda?")
        self.assertEqual(self.titulos, ["Ver como pagar", "Falar com um colega"])
        self.toca(f"forma:{NUMERO}")
        self.assertEqual(self.texto, T["nao_ha_outra"])

    def test_um_meio_desligado_mostra_os_que_ha(self) -> None:
        ids = self.encomendar("transferencia")
        self.com.meios.remove("multicaixa_express")
        self.toca(ids[1])
        self.assertEqual(self.texto, T["indisponivel_no_pedido"])
        self.assertEqual(self.titulos, ["Numerário na loja"])
        self.assertEqual(self.com.da_encomenda, "transferencia")

    def test_quando_ja_nao_se_muda_oferece_o_colega(self) -> None:
        ids = self.encomendar("transferencia")
        for motivo, texto in (("pagamento_em_curso", "ja_nao_muda"), ("por_aceitar", "por_aceitar")):
            self.com.em_curso = motivo
            self.toca(ids[1])
            self.assertEqual(self.texto, T[texto])
            self.assertEqual(self.ids, ["falar_com_humano"])

    def test_o_com_em_baixo_repete_uma_vez_e_depois_diz_se(self) -> None:
        """Ramo transitorio."""
        ids = self.encomendar("transferencia")
        self.com.avarias[ROTA] = [(503, "UPSTREAM_DOWN")]
        self.toca(ids[1])
        self.assertEqual(self.com.da_encomenda, "multicaixa_express")
        self.com.avarias[ROTA] = [(503, "UPSTREAM_DOWN")] * 3
        self.toca(ids[2])
        self.assertEqual(self.texto, T["por_mudar"])
        self.assertEqual(len(self.com.avarias[ROTA]), 1)

    def test_um_pedido_que_nao_e_do_contacto_nao_se_muda(self) -> None:
        self.encomendar("transferencia")
        self.toca("forma:numerario_loja:3HJKMNPQ")
        self.assertEqual(self.com.mudancas(), [])


class TestSemAFlag(ComMeios):
    PORTAS = {**ComMeios.PORTAS, "meios": False}

    def test_nada_muda(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.assertNotIn("Forma de pagamento", self.texto)
        self.toca(self.confirmar())
        self.assertIn(MSG_PEDIDO_REGISTADO, self.texto)
        self.assertNotIn("com_meios", self.com.pedidos[0]["corpo"])
        self.assertNotIn("meio_pagamento", self.com.criadas()[0])

    def test_um_toque_no_meio_nao_cria(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.toca(f"meio:transferencia:{self.confirmar().removeprefix('confirm:')}")
        self.assertEqual(self.com.encomendas, {})


class TestAsFormas(unittest.TestCase):
    def test_tres_em_botoes_e_quatro_em_lista(self) -> None:
        meios = [Opcao(f"meio:{x}:C", saida.titulo_do_botao(f"meio:{x}:C")) for x in saida.MEIOS_DE_PAGAMENTO]
        pergunta = perguntas.PERGUNTAS["meio"]
        self.assertEqual([componente(pergunta, meios[:n]) for n in (2, 3, 4)], [BOTOES, BOTOES, LISTA])

    def test_a_confirmacao_so_autoriza_o_carrinho_que_cita(self) -> None:
        for botao, referencia in {
            "meio:transferencia:C7H3": "C7H3",
            "meio:cheque:C7H3": "",
            "meio:transferencia:": "",
            "meio:transferencia": "",
            "forma:transferencia:C7H3": "",
        }.items():
            with self.subTest(botao):
                self.assertEqual(Confirmation(botao, "c", "t").referencia, referencia)

    def test_os_titulos_cabem_e_todos_os_meios_tem_nome(self) -> None:
        self.assertEqual(set(MEIO_POR_EXTENSO), set(saida.TITULO_DO_MEIO))
        for x in (f"forma:{NUMERO}", *(f"forma:{x}:{NUMERO}" for x in saida.MEIOS_DE_PAGAMENTO)):
            self.assertLessEqual(len(saida.titulo_do_botao(x)), saida.MAXIMO_DO_TITULO)

    def test_as_listas_sao_as_do_com(self) -> None:
        """O oraculo e o proprio `index.ts`."""
        import re
        from pathlib import Path

        fonte = Path(__file__).resolve().parents[2] / "com/src/meios/index.ts"
        texto = fonte.read_text(encoding="utf-8")
        for nome, nossos in (("MEIOS_DE_PAGAMENTO", saida.MEIOS_DE_PAGAMENTO), ("MOTIVOS_DO_MEIO", MOTIVOS_DO_MEIO)):
            bloco = re.search(rf"export const {nome} = \[(.*?)\] as const", texto, re.DOTALL)
            assert bloco is not None
            self.assertEqual(tuple(re.findall(r'"(\w+)"', bloco[1])), nossos)

    def test_a_porta_recusa_uma_resposta_ilegivel(self) -> None:
        for lido in ({}, {"meios": None}, []):
            porta = MeiosPeloCom(mock.Mock(chamar=mock.Mock(return_value=lido)))
            with self.assertRaises(MeioPorMudar):
                porta.pedir(tenant_id="t", contact_id="c", order_id="o", turn_id="w")


class TestPagoENumerario(unittest.TestCase):
    PAGO = {"valorMinor": "2450000", "currency": "AOA"}

    def setUp(self) -> None:
        m.METRICAS.repor()

    def entregar(self, resposta: Any, envelope: dict[str, Any], **portas: Any) -> str:
        outbound = OutboundEspiao()
        consumidor = monta(com_conversa(), encomendas=EncomendaFixa(resposta), outbound=outbound, **portas)
        desfecho = asyncio.run(consumidor.entregar(corpo(envelope)))
        self.assertEqual(desfecho.desfecho, "aplicado")
        [chamada] = outbound.chamadas
        return chamada["notificacao"].texto

    def lida(self, **troca: Any) -> enc.LeituraDaEncomenda:
        cru = {**RESPOSTA, "estado": "paga", "cobranca": None, "numeroPublico": NUMERO_PUBLICO, "pago": self.PAGO}
        return enc.ler_resposta({**cru, **troca}, ORDEM)

    def test_o_pagamento_confirmado_leva_o_pedido_o_valor_e_o_estado(self) -> None:
        texto = self.entregar(self.lida(), envelope_de_paga(), meios=True)
        self.assertEqual(
            texto.splitlines(),
            [
                "Recebemos o seu pagamento.",
                f"Pedido: {NUMERO_PUBLICO}",
                "Valor recebido: 24 500 Kz",
                "O pedido está pago, e vamos prepará-lo.",
            ],
        )

    def test_sem_a_flag_ou_sem_os_numeros_sai_o_texto_de_sempre(self) -> None:
        sempre = handlers.TEXTOS[("vendedor", "order.paid")]
        self.assertEqual(self.entregar(self.lida(), envelope_de_paga()), sempre)
        dolares = {"valorMinor": "1", "currency": "USD"}
        for troca in ({"pago": None}, {"numeroPublico": None}, {"pago": dolares}):
            with self.subTest(troca):
                self.assertEqual(self.entregar(self.lida(**troca), envelope_de_paga(), meios=True), sempre)

    def test_em_numerario_nao_se_manda_o_iban(self) -> None:
        for meio, inicio in handlers.TEXTOS_DO_NUMERARIO.items():
            with self.subTest(meio):
                lida = leitura_manual(metodo="cod")
                lida = enc.LeituraDaEncomenda(
                    **{c: getattr(lida, c) for c in lida.__slots__ if c != "meio_pagamento"}, meio_pagamento=meio
                )
                texto = self.entregar(lida, envelope_manual())
                self.assertEqual(
                    texto,
                    f"{inicio}\n\nPedido: {NUMERO_PUBLICO}\nValor a pagar: 24 500 Kz",
                )

    def test_em_numerario_nao_ha_prazo(self) -> None:
        """KAM-471: a cobranca tem 24 h por dentro, e nada fecha o pedido por elas passarem."""
        for metodo, sai in (("cod", 1), ("manual", 0)):
            with self.subTest(metodo):
                lida = leitura_manual(metodo=metodo, valida_ate="2026-12-02T09:59:59.000Z")
                outbound = OutboundEspiao()
                consumidor = monta(com_conversa(), encomendas=EncomendaFixa(lida), outbound=outbound)
                asyncio.run(consumidor.entregar(corpo(envelope_manual())))
                self.assertEqual(len(outbound.chamadas), sai)

    def test_com_a_flag_o_numerario_diz_ate_quando_e_passa_do_prazo(self) -> None:
        """KAM-401: com a `KAMBA_NUMERARIO` ligada, a encomenda fecha mesmo na hora da cobranca."""
        sem = leitura_manual(metodo="cod")
        com = dataclasses.replace(sem, cobranca=dataclasses.replace(sem.cobranca, numerario_com_prazo=True))
        com = dataclasses.replace(com, meio_pagamento="numerario_entrega")
        texto = self.entregar(com, envelope_manual())
        self.assertEqual(texto.splitlines()[-2], "Valor a pagar: 24 500 Kz")
        self.assertTrue(texto.splitlines()[-1].startswith(f"{handlers.TEXTO_DO_PRAZO} "), texto)
        vencida = dataclasses.replace(
            com, cobranca=dataclasses.replace(com.cobranca, valida_ate="2026-12-02T09:59:59.000Z")
        )
        outbound = OutboundEspiao()
        consumidor = monta(com_conversa(), encomendas=EncomendaFixa(vencida), outbound=outbound)
        asyncio.run(consumidor.entregar(corpo(envelope_manual())))
        self.assertEqual(outbound.chamadas, [])

    def test_a_flag_chega_a_cobranca_pela_porta_do_com(self) -> None:
        class Com:
            def chamar(self, *_a: Any) -> Any:
                return {**RESPOSTA, "cobranca": {**RESPOSTA["cobranca"], "metodo": "cod"}}

        for ligada in (False, True):
            with self.subTest(ligada):
                porta = enc.EncomendaPeloCom(Com(), numerario_com_prazo=ligada)
                lida = porta.ler(tenant_id=str(uuid.uuid4()), order_id=ORDEM, event_id="e")
                self.assertEqual(lida.cobranca.numerario_com_prazo, ligada)

    def test_pago_em_numerario_nao_promete_preparar(self) -> None:
        for meio in handlers.TEXTOS_DO_NUMERARIO:
            texto = self.entregar(self.lida(meioPagamento=meio), envelope_de_paga(), meios=True)
            self.assertEqual(texto.splitlines()[1:], [f"Pedido: {NUMERO_PUBLICO}", "Valor recebido: 24 500 Kz", "O pedido está pago."])

    def test_a_cobranca_do_meio_que_ja_se_trocou_nao_se_manda(self) -> None:
        """Vem a do meio novo a seguir; esta vai anular-se."""
        self.assertEqual(
            enc.METODO_DO_MEIO,
            {
                "transferencia": "manual",
                "multicaixa_express": "referencia",
                "numerario_loja": "cod",
                "numerario_entrega": "cod",
            },
        )
        for meio, metodo, sai in (
            ("multicaixa_express", "manual", False),
            ("numerario_loja", "manual", False),
            ("transferencia", "manual", True),
            (None, "manual", True),
            ("multicaixa_express", None, True),
        ):
            with self.subTest(meio=meio, metodo=metodo):
                lida = leitura_manual(metodo=metodo)
                lida = enc.LeituraDaEncomenda(
                    **{c: getattr(lida, c) for c in lida.__slots__ if c != "meio_pagamento"}, meio_pagamento=meio
                )
                self.assertIs(lida.cobranca_do_meio, sai)
                outbound = OutboundEspiao()
                consumidor = monta(com_conversa(), encomendas=EncomendaFixa(lida), outbound=outbound)
                asyncio.run(consumidor.entregar(corpo(envelope_manual())))
                self.assertEqual(len(outbound.chamadas), int(sai))

    def test_a_leitura_traz_o_meio_e_o_metodo(self) -> None:
        cobranca_crua = {**RESPOSTA["cobranca"], "metodo": "cod"}
        lida = self.lida(cobranca=cobranca_crua, meioPagamento="numerario_loja")
        self.assertEqual((lida.meio_pagamento, lida.cobranca.metodo, lida.pago_minor), ("numerario_loja", "cod", 2_450_000))


if __name__ == "__main__":
    unittest.main()
