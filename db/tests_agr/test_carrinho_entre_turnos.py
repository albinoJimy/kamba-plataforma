"""Dois turnos de compra com o executor e o *checkpointer* verdadeiros (KAM-283).

O que so a base diz, e os ensaios de `services/agr/tests/test_carrinho_entre_turnos.py`
nao: que o `cart` que o `cart_build` escreveu sai da `lg.checkpoints` com a forma
que o `confirm_gate` e o `create_order` leem. Cada turno corre num executor, num
grafo, num *checkpointer* e numa ligacao **novos** — e o que um segundo processo
faria, e nada fica em memoria do primeiro.

O backend e o de ensaio: a encomenda na `orders_mirror` mede-se na pilha, com o
COM verdadeiro. O que aqui se conta na base e a invocacao que a cria: a linha da
`tool_audit` e a reserva da `tool_idempotency`.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from unittest import mock

import ligacao
from tests_agr import test_idempotencia as idem
from tests_agr.base import thread_id_de

from kamba_agr.admissao import Admissao, Tectos
from kamba_agr.checkpointer import CheckpointerDoAgr
from kamba_agr.contexto import InvocacaoDoAgente
from kamba_agr.conversa import leitor
from kamba_agr.mensagens import MensagemLida
from kamba_agr.tls.camada import (
    VARIAVEL_DE_TIMEOUT_ESCRITA,
    VARIAVEL_DE_TIMEOUT_READ,
    ToolLayer,
)
from kamba_agr.tls.catalogo import get_store_info
from kamba_agr.tls.especificacoes import Catalogo, EspecificacaoDeTool
from kamba_agr.tls.vendedor import especificacoes_do_vendedor
from kamba_agr.trancas import TrancaDeConversas
from kamba_agr.turno import ExecutorDeTurnos
from kamba_agr.verticais.vendedor import Dependencias, build_graph
from kamba_agr.verticais.vendedor import nos as nos_mod
from kamba_agr.verticais.vendedor.fakes import BackendDeEnsaio


class _Saida:
    def __init__(self) -> None:
        self.enviadas: list[tuple[str, tuple[str, ...]]] = []

    async def enfileirar(self, estado, texto, *, chave, botoes=(), media=None) -> None:
        self.enviadas.append((texto, tuple(botoes)))


class TestOCarrinhoEntreTurnos(idem._ComIdempotencia):
    def setUp(self) -> None:
        super().setUp()
        # Cada turno abre ligacoes novas: numa maquina carregada o tecto das
        # *tools* (2 s e 8 s) mordia, e o ensaio media a carga e nao o carrinho.
        tectos = mock.patch.dict(
            os.environ, {VARIAVEL_DE_TIMEOUT_READ: "60000", VARIAVEL_DE_TIMEOUT_ESCRITA: "60000"}
        )
        tectos.start()
        self.addCleanup(tectos.stop)
        self.loja = BackendDeEnsaio()
        self.saida = _Saida()
        self.thread = thread_id_de(self.conversa.tenant_id, self.conversa.contact_id)
        self.addCleanup(self._apagar_thread)

    def _apagar_thread(self) -> None:
        for tabela in ("checkpoint_writes", "checkpoints"):
            self.semente.execute(
                f"DELETE FROM lg.{tabela} WHERE thread_id = %s", (self.thread,)
            )

    def _tranca(self):
        conexao = self.tomada()
        conexao.autocommit = True
        return conexao

    def turno(self, texto: str = "", *, botao: str | None = None) -> dict:
        """Um turno num processo novo. Devolve o estado que ficou na base."""
        do_agr = ligacao.ligar("agr")
        camada = ToolLayer(
            Catalogo(
                especificacoes_do_vendedor(self.loja.executores())
                + (
                    EspecificacaoDeTool(
                        nome="get_store_info",
                        klass="read",
                        backend="plataforma",
                        modelo=get_store_info.ArgumentosDeGetStoreInfo,
                        executor=get_store_info.executar,
                    ),
                )
            ),
            abrir_ligacao=self.tomada,
            ligacoes=self.LIGACOES,
        )
        grafo = build_graph(
            Dependencias(
                tools=camada,
                saida=self.saida,
                persona={"apresentacao": "Sou o assistente automatico de {loja}."},
                checkpointer=CheckpointerDoAgr(do_agr),
            )
        )

        async def ler_mensagem(_invocacao):
            return MensagemLida(texto=texto, canal="whatsapp")

        async def reencaminhar(_invocacoes):
            raise AssertionError("o turno foi para o humano")

        executor = ExecutorDeTurnos(
            trancas=TrancaDeConversas(self._tranca),
            ler_palavra=leitor(self.tomada),
            grafos=lambda _i: grafo,
            reencaminhar=reencaminhar,
            admissao=Admissao(tectos=Tectos(coalescencia_ms=0, tecto_por_tenant=0)),
            ler_mensagem=ler_mensagem,
        )
        invocacao = InvocacaoDoAgente(
            tenant_id=self.conversa.tenant_id,
            contact_id=self.conversa.contact_id,
            conversation_id=self.conversa.conversation_id,
            channel_id=self.conversa.canal_id,
            wamid=f"wamid.ENSAIO.{uuid.uuid4().hex}",
            type="interactive" if botao else "text",
            modo="bot",
            thread_id=self.thread,
            vertical="vendedor",
            botao=botao,
            message_id=None if botao else str(uuid.uuid4()),
        )

        async def correr():
            desfecho = await executor.correr(invocacao)
            estado = await grafo.aget_state({"configurable": {"thread_id": self.thread}})
            await camada.fechar()
            return desfecho, dict(estado.values)

        try:
            desfecho, valores = asyncio.run(correr())
        finally:
            do_agr.close()
        self.assertEqual(desfecho.desfecho, "executado")
        return valores

    def propor(self, texto: str = "quero comprar uma camisa azul") -> str:
        self.turno(texto)
        botoes = [b for b in self.saida.enviadas[-1][1] if b.startswith("confirm:")]
        self.assertEqual(len(botoes), 1)
        return botoes[0]

    def _contar(self, consulta: str) -> int:
        self.semente.execute(consulta, (self.conversa.tenant_id,))
        return int(self.semente.fetchone()[0])

    def assertEncomendas(self, quantas: int) -> None:
        self.assertEqual(len(self.loja.encomendas), quantas)
        self.assertEqual(
            self._contar(
                "SELECT count(*) FROM platform.tool_audit "
                "WHERE tenant_id = %s AND tool = 'criar_pedido'"
            ),
            quantas,
        )
        self.assertEqual(
            self._contar("SELECT count(*) FROM platform.tool_idempotency WHERE tenant_id = %s"),
            quantas,
        )

    def test_o_botao_do_turno_anterior_cria_a_encomenda_e_a_resposta_sai(self) -> None:
        botao = self.propor()
        self.assertEncomendas(0)
        final = self.turno(botao=botao)
        self.assertEncomendas(1)
        self.assertEqual(final["stage"], "awaiting_payment")
        self.assertTrue(final["draft"]["ok"], final["draft"])
        self.assertEqual(len(self.saida.enviadas), 2)
        self.assertIn(nos_mod.MSG_PEDIDO_REGISTADO, self.saida.enviadas[-1][0])

    def test_repetir_o_botao_nao_cria_outra(self) -> None:
        botao = self.propor()
        for _ in range(3):
            final = self.turno(botao=botao)
        self.assertIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEncomendas(1)

    def test_o_botao_de_um_carrinho_substituido_nao_cria(self) -> None:
        velho = self.propor()
        self.assertNotEqual(self.propor("quero comprar 3 unidades da camisa azul"), velho)
        final = self.turno(botao=velho)
        self.assertIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEncomendas(0)

    def test_o_botao_de_um_carrinho_vencido_nao_cria(self) -> None:
        botao = self.propor()
        with mock.patch("time.time", return_value=time.time() + nos_mod.TTL_DO_CARRINHO_S):
            final = self.turno(botao=botao)
        self.assertIn("STALE_CONFIRMATION", final["avisos"])
        self.assertEncomendas(0)

    def test_o_botao_velho_nao_fecha_o_carrinho_novo(self) -> None:
        """KAM-290: propor, propor outro, tocar no velho e no novo da **uma**, a do novo.

        Com o *checkpointer* verdadeiro: o `stage` e o `cart` que a recusa deixa
        sao os que a base guarda, e o turno do botao novo le-os num processo novo.
        """
        velho = self.propor()
        novo = self.propor("quero comprar 3 unidades da camisa azul")
        self.assertNotEqual(novo, velho)

        recusa = self.turno(botao=velho)
        self.assertIn("STALE_CONFIRMATION", recusa["avisos"])
        self.assertEqual(recusa["stage"], "awaiting_confirm")
        self.assertEqual(f"confirm:{recusa['cart']['cart_id']}", novo)
        self.assertIn(novo, self.saida.enviadas[-1][1])
        self.assertEncomendas(0)

        final = self.turno(botao=novo)
        self.assertEqual(final["stage"], "awaiting_payment")
        self.assertEncomendas(1)
        # E o segundo toque no novo continua barrado.
        self.assertIn("STALE_CONFIRMATION", self.turno(botao=novo)["avisos"])
        self.assertEncomendas(1)
