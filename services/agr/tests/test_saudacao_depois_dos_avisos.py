"""KAM-380: a saudacao do dono solta os avisos retidos, e nao recebe a resposta de recurso a seguir.

O turno inteiro, pelo `ExecutorDeTurnos` e pelo grafo do dono; so a entrega dos avisos e um duplo.
"""

from __future__ import annotations

import asyncio
import unittest
from typing import Any
from unittest import mock

from langgraph.checkpoint.memory import InMemorySaver

from kamba_agr import turno
from kamba_agr.__main__ import _em_sequencia
from kamba_agr.contexto import ler_invocacao
from kamba_agr.saida import AVISOS_ENTREGUES
from kamba_agr.tls.camada import ToolLayer
from kamba_agr.tls.especificacoes import DISPENSAS_DO_PASSO_4, Catalogo, EspecificacaoDeTool
from kamba_agr.verticais.dono import build_graph as grafo_do_dono
from kamba_agr.verticais.dono import nos as nos_do_dono
from kamba_agr.verticais.vendedor import nos as nos_mod
from kamba_agr.verticais.vendedor.textos import MSG_CARTAO
from apoio import invocacao_crua
from test_mensagens import BaseDeMensagens, correr_lote, executor_com, invocacao_do_painel
from test_pagamento_manual import NUMERO, PortaEmMemoria, _pendente
from test_tls import _Ligacao
from test_vendedor import LOJA, PERSONA, Saida


async def _dois_avisos(_invocacao: Any) -> int:
    return 2


async def _nenhum(_invocacao: Any) -> int:
    return 0


class TestSaudacaoDepoisDosAvisos(unittest.TestCase):
    def _turno(
        self, *textos: str, gancho=_dois_avisos, canal: str = "whatsapp", pagamentos=None, com: str | None = None
    ) -> list[str]:
        """O que o dono recebe do grafo, com `textos` no mesmo lote, e uma mensagem do tipo `com`."""
        base, saida = BaseDeMensagens(), Saida()
        grafo = grafo_do_dono(
            nos_mod.Dependencias(
                tools=ToolLayer(Catalogo(()), abrir_ligacao=_Ligacao(outro=LOJA).nova_vaga),
                saida=saida,
                persona=PERSONA,
                pagamentos_manuais=pagamentos,
                tools_permitidas=nos_do_dono.TOOLS_DO_DONO,
                classificador=lambda _texto: "outro",
                checkpointer=InMemorySaver(),
            )
        )
        primeira = ler_invocacao(invocacao_do_painel())
        invocacoes = [primeira] + [
            ler_invocacao(invocacao_do_painel(tenant_id=primeira.tenant_id, contact_id=primeira.contact_id))
            for _ in textos[1:]
        ]
        for invocacao, texto in zip(invocacoes, textos, strict=True):
            base.gravar(invocacao, texto, canal=canal)
        if com is not None:
            invocacoes.append(ler_invocacao(invocacao_crua(
                tenant_id=primeira.tenant_id, contact_id=primeira.contact_id, persona="dono", type=com
            )))
        executor = executor_com(base, grafo)  # type: ignore[arg-type]
        executor._ao_cliente_escrever = gancho

        async def correr() -> list[Any]:
            resultados = await correr_lote(executor, invocacoes)
            self.assertEqual(AVISOS_ENTREGUES.get(), 0, "o turno seguinte nao herda a conta")
            return resultados

        for resultado in asyncio.run(correr()):
            self.assertEqual(getattr(resultado, "desfecho", resultado), "executado")
        return saida.textos

    def _recebe_o_recurso(self, enviadas: list[str]) -> None:
        self.assertEqual(len(enviadas), 1)
        self.assertIn(nos_do_dono.MSG_FORA_DE_AMBITO, enviadas[0])

    def test_so_a_saudacao_e_os_avisos_nao_leva_mais_nada(self) -> None:
        for texto in ("Olá", "bom dia", "Boa tarde, chefe"):
            with self.subTest(texto):
                self.assertEqual(self._turno(texto), [])
        self.assertEqual(self._turno("Olá", "boa tarde"), [], "duas saudacoes no mesmo lote")

    def test_sem_avisos_a_saudacao_continua_a_receber_o_recurso(self) -> None:
        self._recebe_o_recurso(self._turno("Olá", gancho=_nenhum))

    def test_um_pedido_fora_do_ambito_mantem_a_oferta_de_uma_pessoa(self) -> None:
        self._recebe_o_recurso(self._turno("que filme passa hoje na televisão"))
        self._recebe_o_recurso(self._turno("Olá", "que filme passa hoje na televisão"))

    def test_o_que_veio_ao_lado_e_nao_se_leu_tem_resposta(self) -> None:
        for tipo in ("audio", "document", "location"):
            with self.subTest(tipo):
                self._recebe_o_recurso(self._turno("Olá", com=tipo))
        self.assertEqual(self._turno("Olá", com="sticker"), [], "um autocolante nao pede nada")

    def test_a_confirmacao_do_pagamento_mantem_a_resposta(self) -> None:
        [texto] = self._turno("25 000 Kz", pagamentos=PortaEmMemoria([_pendente()]))
        self.assertIn(f"Pagamento do pedido {NUMERO} confirmado.", texto)

    def test_os_outros_textos_seguros_mantem_se(self) -> None:
        [texto] = self._turno("4111 1111 1111 1111")
        self.assertIn(MSG_CARTAO, texto)
        # Um texto seguro que nao e o fora de ambito ganha, mesmo que a mensagem seja so uma saudacao.
        estado = {
            "input_kind": "text", "messages": [{"role": "user", "content": "Olá"}],
            "guard": {"veredicto": "abuse"},
        }
        marca = AVISOS_ENTREGUES.set(2)
        try:
            resposta = asyncio.run(nos_do_dono.safe_reply(mock.Mock())(estado))
        finally:
            AVISOS_ENTREGUES.reset(marca)
        self.assertNotIn(resposta["draft"]["texto"], ("", nos_do_dono.MSG_FORA_DE_AMBITO))

    def test_com_o_prazo_estourado_ou_uma_falha_o_turno_segue_como_antes(self) -> None:
        """O turno nao sabe dos avisos, que podem sair noutro fio: antes o recurso a mais do que o silencio."""

        async def pendurado(_invocacao: Any) -> int:
            await asyncio.sleep(30)
            return 2

        async def falha(_invocacao: Any) -> int:
            raise RuntimeError("base em baixo")

        with mock.patch.object(turno, "PRAZO_DA_LIBERTACAO_S", 0.05):
            self._recebe_o_recurso(self._turno("Olá", gancho=pendurado))
        self._recebe_o_recurso(self._turno("Olá", gancho=falha))

    def test_na_pagina_do_assistente_ha_sempre_resposta(self) -> None:
        """Os avisos saem no WhatsApp: quem escreveu na pagina nao os ve ali."""
        self._recebe_o_recurso(self._turno("Olá", canal="painel"))

    def test_o_arranque_soma_os_avisos_e_so_eles(self) -> None:
        async def libertar(_invocacao: Any) -> list[str]:
            return ["proposta"]

        async def falha(_invocacao: Any) -> int:
            raise RuntimeError("base em baixo")

        gancho = _em_sequencia(libertar, _dois_avisos, falha, _dois_avisos)
        self.assertEqual(asyncio.run(gancho(None)), 4)
        self.assertEqual(self._turno("Olá", gancho=_em_sequencia(libertar, _dois_avisos)), [])
        self._recebe_o_recurso(self._turno("Olá", gancho=_em_sequencia(libertar, _nenhum)))


if __name__ == "__main__":
    unittest.main()
