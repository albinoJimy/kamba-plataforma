"""Uma mensagem do cliente sem texto nao repete a ultima frase que ele escreveu.

Corre no `ExecutorDeTurnos` real, por cima do grafo do Vendedor: o defeito nascia entre os dois.
A janela chegava vazia, e os nos liam nela a frase do turno anterior. Uma imagem com «quero
comprar uma camisa azul» no carrinho juntava outra camisa.
"""

from __future__ import annotations

import asyncio
import re
import unittest
import uuid
from typing import Any

import test_com
from apoio import invocacao_crua
from kamba_agr.admissao import Tectos
from kamba_agr.contexto import ler_invocacao
from kamba_agr.estado import ENTRADA_SEM_TEXTO
from kamba_agr.mensagens import MensagemLida
from kamba_agr.metricas import METRICA_TURNOS, METRICAS
from kamba_agr.turno import sem_nada_que_ler
from kamba_agr.verticais.dono import nos as nos_do_dono
from kamba_agr.verticais.servicos import nos as nos_dos_servicos
from kamba_agr.verticais.vendedor.pagamento import declarou_pagamento
from kamba_agr.verticais.vendedor.textos import (
    MSG_SO_TEXTO,
    MSG_SO_TEXTO_POR_PAGAR,
    TEXTOS_DA_ENTREGA,
)
from test_carrinho_de_varias_linhas import CAMISA, ComVariasLinhas as _ComVariasLinhas
from test_entrega_ao_domicilio import LEVANTAR, RECEBER, ComEntrega as _ComEntrega
from test_turno import GrafoEspia, executor

#: Os que pedem resposta. O `outro` e o que o CHR da a um video ou a um contacto.
COM_RESPOSTA = ("image", "document", "location", "order", "unsupported", "outro")
SEM_RESPOSTA = ("reaction", "sticker")


def _invocacao(tipo: str, **troca: Any) -> Any:
    return ler_invocacao(
        invocacao_crua(tenant_id=test_com.TENANT, contact_id=test_com.CONTACTO, type=tipo, **troca)
    )


class _ComExecutor(unittest.TestCase):
    """O que as duas classes partilham: um lote pelo executor, com os textos que a base daria."""

    def correr(self, grafo: Any, *invocacoes: Any, textos: dict[str, str] | None = None) -> list[Any]:
        exec_, _, _ = executor(grafo=grafo, tectos=Tectos(coalescencia_ms=1_500))

        async def ler(invocacao: Any) -> MensagemLida:
            return MensagemLida(texto=(textos or {})[invocacao.message_id], canal="whatsapp")

        exec_._ler_mensagem = ler

        async def todas() -> list[Any]:
            return await asyncio.gather(*(exec_.correr(i) for i in invocacoes))

        return asyncio.run(todas())


class TestOCarrinhoNaoCresce(_ComVariasLinhas, _ComExecutor):
    def mandar(self, tipo: str) -> list[Any]:
        return self.correr(self.conversa.grafo, _invocacao(tipo))

    def no_carrinho(self) -> dict[str, int]:
        c = self.conversa
        return self.linhas(asyncio.run(c.grafo.aget_state(c.config)).values)

    def test_pede_se_por_escrito_e_o_carrinho_fica_como_estava(self) -> None:
        for tipo in COM_RESPOSTA:
            with self.subTest(tipo=tipo):
                self.setUp()
                self.diz("quero comprar uma camisa azul")
                self.diz("mais duas")
                botao = self.opcao("Confirmar")
                antes = len(self.conversa.saida.enviadas)
                self.mandar(tipo)
                self.mandar(tipo)
                self.assertEqual(len(self.conversa.saida.enviadas), antes + 2, "I1")
                self.assertEqual(self.texto, MSG_SO_TEXTO)
                self.assertEqual(self.no_carrinho(), {CAMISA: 3})
                # E a compra segue de onde estava: o botao do resumo continua a valer.
                self.toca(botao)
                self.assertEqual(sum(p["rota"].endswith("/create-order") for p in self.com.pedidos), 1)

    def test_com_uma_encomenda_por_pagar_diz_se_o_que_fazer_ao_comprovativo(self) -> None:
        for tipo in ("image", "document"):
            with self.subTest(tipo=tipo):
                self.setUp()
                self.diz("quero comprar uma camisa azul")
                self.toca(self.opcao("Confirmar"))
                self.mandar(tipo)
                self.assertEqual(self.texto, MSG_SO_TEXTO_POR_PAGAR)
                # O que o texto manda escrever, o assistente percebe.
                dito = re.search("«(.+?)»", self.texto)
                self.assertTrue(declarou_pagamento(dito.group(1) if dito else ""))

    def test_uma_reaccao_e_um_autocolante_contam_se_e_nao_se_respondem(self) -> None:
        for tipo in SEM_RESPOSTA:
            with self.subTest(tipo=tipo):
                self.setUp()
                self.diz("quero comprar uma camisa azul")
                antes = len(self.conversa.saida.enviadas)
                METRICAS.repor()
                (desfecho,) = self.mandar(tipo)
                self.assertEqual(desfecho.desfecho, "ignorado")
                self.assertEqual(METRICAS.ler()[f"{METRICA_TURNOS}:ignorado"], 1)
                self.assertEqual(len(self.conversa.saida.enviadas), antes)
                self.assertEqual(self.no_carrinho(), {CAMISA: 1})


class TestAEntrega(_ComEntrega, _ComExecutor):
    """KAM-395: o assistente pede a localizacao, e o que vier a meio nao lhe retira a pergunta."""

    def localizacao(self) -> None:
        for morada in self.com.moradas.values():
            morada["pin"] = "guardado"
        self.correr(self.conversa.grafo, _invocacao("location"))

    def test_a_localizacao_continua_a_servir_de_morada(self) -> None:
        for com_imagem in (False, True):
            with self.subTest(com_imagem=com_imagem):
                self.setUp()
                self.ate_a_referencia()
                if com_imagem:
                    self.correr(self.conversa.grafo, _invocacao("image"))
                self.localizacao()
                self.assertTrue(self.confirmar())

    def test_a_localizacao_antes_da_zona(self) -> None:
        self.comprar()
        self.toca(RECEBER)
        self.localizacao()
        self.assertIn(TEXTOS_DA_ENTREGA["pin_antes_da_zona"], self.texto)

    def test_quem_vai_a_loja_e_manda_a_localizacao_tem_resposta(self) -> None:
        self.comprar()
        self.toca(LEVANTAR)
        self.localizacao()
        self.assertEqual(self.texto, MSG_SO_TEXTO)

    def test_depois_de_uma_imagem_a_zona_escrita_ainda_se_percebe(self) -> None:
        for tipo in ("image", "audio"):
            respostas = []
            for vezes in (0, 2):
                self.setUp()
                self.comprar()
                self.toca(RECEBER)
                for _ in range(vezes):
                    self.correr(self.conversa.grafo, _invocacao(tipo))
                self.diz("é no Benfica")
                respostas.append(self.texto)
            with self.subTest(tipo=tipo):
                self.assertEqual(respostas[0], respostas[1])


class TestOQueEntraNoGrafo(_ComExecutor):
    def vistos(self, *invocacoes: Any, textos: dict[str, str] | None = None) -> list[tuple[Any, ...]]:
        vistos: list[tuple[Any, ...]] = []

        class Espia(GrafoEspia):
            async def ainvoke(self, estado: Any, config: Any) -> Any:
                vistos.append((estado["input_kind"], estado["turn_id"], [m["content"] for m in estado["messages"]]))
                return await super().ainvoke(estado, config)

        self.correr(Espia(), *invocacoes, textos=textos)
        return vistos

    def test_um_texto_no_mesmo_lote_decide_ele(self) -> None:
        for tipo in (*COM_RESPOSTA, *SEM_RESPOSTA):
            for primeiro in (True, False):
                with self.subTest(tipo=tipo, primeiro=primeiro):
                    mid = str(uuid.uuid4())
                    escrita, muda = _invocacao("text", message_id=mid), _invocacao(tipo)
                    lote = [escrita, muda] if primeiro else [muda, escrita]
                    self.assertEqual(
                        self.vistos(*lote, textos={mid: "duas"}), [("text", escrita.turn_id, ["duas"])]
                    )

    def test_um_texto_atras_de_uma_nota_de_voz_nao_se_perde(self) -> None:
        mid = str(uuid.uuid4())
        escrita = _invocacao("text", message_id=mid)
        self.assertEqual(
            self.vistos(_invocacao("audio"), escrita, textos={mid: "mais duas"}),
            [("text", escrita.turn_id, ["mais duas"])],
        )

    def test_uma_nota_de_voz_atras_de_um_autocolante_nao_se_perde(self) -> None:
        voz = _invocacao("audio")
        self.assertEqual(self.vistos(_invocacao("sticker"), voz), [("audio", voz.turn_id, [])])

    def test_uma_imagem_atras_de_uma_reaccao_tem_resposta(self) -> None:
        imagem = _invocacao("image")
        self.assertEqual(
            self.vistos(_invocacao("reaction"), imagem), [(ENTRADA_SEM_TEXTO, imagem.turn_id, [])]
        )

    def test_um_toque_e_a_foto_do_dono_entram_como_ate_aqui(self) -> None:
        self.assertFalse(sem_nada_que_ler(_invocacao("interactive", botao="falar_com_humano")))
        self.assertFalse(sem_nada_que_ler(_invocacao("image", persona="dono")))
        self.assertTrue(sem_nada_que_ler(_invocacao("document", persona="dono")))


class TestAsOutrasVerticais(unittest.TestCase):
    def test_o_dono_e_os_servicos_tambem_pedem_por_escrito(self) -> None:
        for modulo in (nos_do_dono, nos_dos_servicos):
            with self.subTest(modulo=modulo.__name__):
                no = modulo.ask_repeat(None)
                for tipo, texto in ((ENTRADA_SEM_TEXTO, MSG_SO_TEXTO), ("audio", modulo.MSG_REPETIR)):
                    self.assertEqual(asyncio.run(no({"input_kind": tipo}))["draft"]["texto"], texto)


if __name__ == "__main__":
    unittest.main()
