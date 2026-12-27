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
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import test_com
from apoio import invocacao_crua
from kamba_agr import turno
from kamba_agr.admissao import Tectos
from kamba_agr.contexto import ler_invocacao
from kamba_agr.estado import ENTRADA_SEM_TEXTO
from kamba_agr.mensagens import MensagemLida
from kamba_agr.metricas import METRICA_TURNOS, METRICAS
from kamba_agr.saida import BOTAO_PROCURAR
from kamba_agr.verticais.vendedor.comprovativo_do_cliente import Tratado
from kamba_agr.turno import sem_nada_que_ler
from kamba_agr.verticais.dono import nos as nos_do_dono
from kamba_agr.verticais.servicos import nos as nos_dos_servicos
from kamba_agr.verticais.vendedor.encaminhadores import r_intent
from kamba_agr.verticais.vendedor.pagamento import declarou_pagamento
from kamba_agr.verticais.vendedor.textos import (
    BOTAO_HUMANO,
    MSG_DIGA_O_QUE_PROCURA,
    MSG_IMAGEM_OU_COMPROVATIVO,
    MSG_IMAGEM_POR_PAGAR,
    MSG_IMAGEM_RECEBIDA,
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


class TestAImagemGuardada(_ComVariasLinhas, _ComExecutor):
    """KAM-384: a imagem que o CHR guardou chega com `asset_id`, e com a legenda por `message_id`."""

    def imagem(self, legenda: str | None = None) -> str:
        asset = str(uuid.uuid4())
        mid = str(uuid.uuid4()) if legenda else None
        extra = {"message_id": mid} if mid else {}
        self.correr(
            self.conversa.grafo, _invocacao("image", asset_id=asset, **extra), textos={mid: legenda} if mid else None
        )
        return asset

    def estado(self) -> dict[str, Any]:
        c = self.conversa
        return dict(asyncio.run(c.grafo.aget_state(c.config)).values)

    def test_sem_legenda_nao_repete_a_frase_antiga_e_oferece_dois_toques(self) -> None:
        self.diz("quero comprar uma camisa azul")
        asset = self.imagem()
        self.assertEqual(self.texto, MSG_IMAGEM_RECEBIDA)
        self.assertEqual(self.botoes, (BOTAO_PROCURAR, BOTAO_HUMANO))
        self.assertEqual(self.linhas(self.estado()), {CAMISA: 1})
        self.assertEqual(self.estado()["asset_id"], asset)

    def test_a_legenda_e_o_texto_do_turno(self) -> None:
        self.imagem("quero comprar uma camisa azul")
        self.assertEqual(self.linhas(self.estado()), {CAMISA: 1})
        self.assertNotIn(BOTAO_PROCURAR, self.botoes)

    def test_a_referencia_e_so_deste_turno(self) -> None:
        self.assertEqual(self.imagem("quero comprar uma camisa azul"), self.estado()["asset_id"])
        self.diz("mais duas")
        self.assertIsNone(self.estado()["asset_id"])

    def test_procurar_produto_pergunta_o_que_e_e_nao_mexe_no_carrinho(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.imagem()
        self.toca(BOTAO_PROCURAR)
        self.assertEqual(self.texto, MSG_DIGA_O_QUE_PROCURA)
        self.assertEqual(self.linhas(self.estado()), {CAMISA: 1})

    def test_o_colega_por_toque(self) -> None:
        self.imagem()
        self.correr(self.conversa.grafo, _invocacao("interactive", botao=BOTAO_HUMANO))
        self.assertIsNotNone(self.estado().get("handoff"))

    def test_com_um_pedido_por_pagar_a_imagem_nao_e_prova_de_nada(self) -> None:
        self.diz("quero comprar uma camisa azul")
        self.toca(self.opcao("Confirmar"))
        antes = len(self.com.pedidos)
        self.imagem()
        self.assertEqual(self.texto, MSG_IMAGEM_POR_PAGAR)
        self.assertEqual(self.botoes, (BOTAO_PROCURAR, BOTAO_HUMANO))
        self.assertEqual(self.com.pedidos[antes:], [], "nem o COM nem o PAY ouvem falar dela")


    def com_anexo(self, anexo: str | None, *invocacoes: Any, respondidas: tuple[Any, ...] = ()) -> list[Any]:
        """O lote pelo executor com a porta do KAM-402, que aqui responde o que o ensaio diz."""
        exec_, _, _ = executor(grafo=self.conversa.grafo, tectos=Tectos(coalescencia_ms=1_500))
        self.vistos: list[Any] = []

        async def tratar(lote: Any, textos: Any) -> Tratado:
            self.vistos.append((len(lote), dict(textos)))
            return Tratado(frozenset(i.wamid for i in respondidas), anexo)

        exec_._comprovativos = tratar

        async def todas() -> list[Any]:
            return await asyncio.gather(*(exec_.correr(i) for i in invocacoes))

        return asyncio.run(todas())

    def test_com_cobranca_aberta_a_imagem_leva_o_toque_do_comprovativo(self) -> None:
        """KAM-402."""
        self.diz("quero comprar uma camisa azul")
        botao = f"anexo:{uuid.uuid4()}:{uuid.uuid4()}"
        self.com_anexo(botao, _invocacao("image", asset_id=str(uuid.uuid4())))
        self.assertEqual(self.texto, MSG_IMAGEM_OU_COMPROVATIVO)
        self.assertEqual(self.botoes, (botao, BOTAO_PROCURAR, BOTAO_HUMANO))
        # O botao e so deste turno.
        with patch.object(turno, "INTERVALO_DO_ALBUM_S", -1.0):
            self.com_anexo(None, _invocacao("image", asset_id=str(uuid.uuid4())))
        self.assertEqual(self.botoes, (BOTAO_PROCURAR, BOTAO_HUMANO))

    def test_a_que_ainda_nao_se_guardou_leva_o_toque_na_mesma(self) -> None:
        """KAM-402: a descarga repete-se em fundo, e o botao ja traz a referencia reservada."""
        botao = f"anexo:{uuid.uuid4()}:{uuid.uuid4()}"
        self.com_anexo(botao, _invocacao("image"))
        self.assertIn(MSG_IMAGEM_OU_COMPROVATIVO, self.texto)
        self.assertEqual(self.botoes, (botao, BOTAO_PROCURAR, BOTAO_HUMANO))

    def test_o_que_a_porta_respondeu_nao_entra_no_grafo(self) -> None:
        self.diz("quero comprar uma camisa azul")
        antes, imagem = self.texto, _invocacao("image", asset_id=str(uuid.uuid4()))
        [desfecho] = self.com_anexo(None, imagem, respondidas=(imagem,))
        self.assertEqual((desfecho.desfecho, self.texto), ("executado", antes))
        self.assertIsNone(self.estado()["asset_id"])

    def test_uma_legenda_que_nao_pede_nada_com_um_pedido_por_pagar_fala_da_imagem(self) -> None:
        for legenda in ("segue o comprovativo", "aqui está"):
            with self.subTest(legenda=legenda):
                self.setUp()
                self.diz("quero comprar uma camisa azul")
                self.toca(self.opcao("Confirmar"))
                antes = len(self.com.pedidos)
                self.imagem(legenda)
                self.assertEqual(self.texto, MSG_IMAGEM_POR_PAGAR)
                self.assertEqual(self.botoes, (BOTAO_PROCURAR, BOTAO_HUMANO))
                self.assertEqual(self.com.pedidos[antes:], [])

    def test_procurar_produto_serve_com_o_modelo_em_baixo(self) -> None:
        estado = {"intent": "outro", "degradado": True, "botao": BOTAO_PROCURAR, "input_kind": "interactive"}
        self.assertNotEqual(r_intent(estado), "menu")


class TestUmAlbum(_ComVariasLinhas):
    """KAM-384: cada fotografia espera pela descarga, e pode calhar a uma replica diferente do AGR."""

    def respostas(self, *passos: tuple[float, Any], replicas: int = 2) -> list[str]:
        """Os desfechos, com cada passo na replica seguinte. So o *checkpoint* e comum."""
        relogio = [1_000.0]

        async def ler(_invocacao: Any) -> MensagemLida:
            return MensagemLida(texto="quero uma camisa", canal="whatsapp")

        executores = []
        for _ in range(replicas):
            exec_, _, _ = executor(grafo=self.conversa.grafo, tectos=Tectos(coalescencia_ms=0))
            exec_._hora, exec_._ler_mensagem = lambda: relogio[0], ler
            executores.append(exec_)

        async def todas() -> list[str]:
            vistos = []
            for n, (espera, invocacao) in enumerate(passos):
                relogio[0] += espera
                vistos.append((await executores[n % replicas].correr(invocacao)).desfecho)
            return vistos

        return asyncio.run(todas())

    def foto(self) -> Any:
        return _invocacao("image", asset_id=str(uuid.uuid4()))

    def test_da_uma_so_resposta_ate_o_cliente_dizer_outra_coisa(self) -> None:
        for replicas in (1, 2):
            with self.subTest(replicas=replicas):
                self.setUp()
                texto = _invocacao("text", message_id=str(uuid.uuid4()))
                self.assertEqual(
                    self.respostas(
                        (0, self.foto()), (8.8, self.foto()), (2.8, self.foto()), (1, texto), (1, self.foto()),
                        (31, self.foto()), replicas=replicas,
                    ),
                    ["executado", "ignorado", "ignorado", "executado", "executado", "executado"],
                )
                self.assertEqual(sum(MSG_IMAGEM_RECEBIDA in t for t in self.conversa.saida.textos), 3)

    def test_o_intervalo_conta_da_que_teve_resposta(self) -> None:
        """Quem manda uma fotografia de vinte em vinte segundos nao fica calado para sempre."""
        passos = [(20 if n else 0, self.foto()) for n in range(4)]
        self.assertEqual(self.respostas(*passos), ["executado", "ignorado", "executado", "ignorado"])

    def test_uma_que_nao_se_guardou_tem_a_sua_resposta(self) -> None:
        self.assertEqual(
            self.respostas((0, self.foto()), (1, _invocacao("image"))), ["executado", "executado"]
        )

    def test_noutra_conversa_do_mesmo_contacto_ha_resposta(self) -> None:
        outra = _invocacao("image", asset_id=str(uuid.uuid4()), conversation_id=str(uuid.uuid4()))
        self.assertEqual(self.respostas((0, self.foto()), (5, outra)), ["executado", "executado"])

    def test_o_mesmo_turno_entregue_outra_vez_nao_renova_o_tempo(self) -> None:
        foto = self.foto()
        self.assertEqual(
            self.respostas((0, foto), (40, foto), (20, self.foto())), ["executado", "ignorado", "executado"]
        )

    def test_a_primeira_que_morreu_a_meio_nao_cala_a_seguinte(self) -> None:
        """I3: sem resposta entregue, nao ha resposta que valha para as duas."""
        saida, envia = self.conversa.saida, self.conversa.saida.enfileirar

        async def rebenta(*_: Any, **__: Any) -> None:
            raise RuntimeError("outbound_em_baixo")

        saida.enfileirar = rebenta
        with self.assertRaises(RuntimeError):
            self.respostas((0, self.foto()))
        saida.enfileirar = envia
        self.assertEqual(self.respostas((1, self.foto())), ["executado"])
        self.assertIn(MSG_IMAGEM_RECEBIDA, self.texto)


class TestUmAlbumPorAprovar(unittest.IsolatedAsyncioTestCase):
    async def test_o_rascunho_a_espera_vale_para_o_album_e_o_turno_que_morreu_nao(self) -> None:
        exec_, _, _ = executor()
        exec_._hora = lambda: 1_005.0
        foto = [_invocacao("image", asset_id=str(uuid.uuid4()))]
        for interrupts, vale in ((("aprovar",), True), ((), False)):
            with self.subTest(interrupts=interrupts):
                valores = {"imagem_em": 1_000.0, "conversation_id": foto[0].conversation_id}
                lida = SimpleNamespace(values=valores, next=("draft_wait",), interrupts=interrupts)
                grafo = SimpleNamespace(aget_state=AsyncMock(return_value=lida))
                self.assertIs(await exec_._do_mesmo_album(grafo, {}, foto), vale)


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

    def test_a_legenda_vai_como_texto_e_a_imagem_junta_se_ao_texto_que_veio_com_ela(self) -> None:
        mid, asset = str(uuid.uuid4()), str(uuid.uuid4())
        com_legenda = _invocacao("image", asset_id=asset, message_id=mid)
        textos = {mid: "tem este em azul?"}
        self.assertEqual(self.vistos(com_legenda, textos=textos), [("text", com_legenda.turn_id, [textos[mid]])])
        muda, escrita = _invocacao("image", asset_id=asset), _invocacao("text", message_id=mid)
        for lote in ([muda, escrita], [escrita, muda]):
            with self.subTest(primeiro=lote[0].type):
                assets: list[Any] = []

                class Espia(GrafoEspia):
                    async def ainvoke(self, estado: Any, config: Any) -> Any:
                        assets.append((estado["input_kind"], estado["asset_id"]))
                        return await super().ainvoke(estado, config)

                self.correr(Espia(), *lote, textos=textos)
                self.assertEqual(assets, [("text", asset)])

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
