"""O botao que o dono carrega no painel (KAM-526), do lado do AGR.

O painel invoca com a credencial dele um turno `interactive` com o `botao` e o `wamid`
`painel.{reply_id}.{envio}`. Um `confirm:{action_id}` confirma uma accao sensivel, e por isso mede-se:

- a admissao: so esta forma, so com a flag, e qualquer outra da a 401 de uma credencial errada;
- a prova antes do grafo: um botao que o painel nao mostrou a este dono da 400 e nao corre nada;
- o canal: a resposta sai pelo painel;
- com o grafo do dono: o botao publica o produto, uma vez, e o texto dele nao publica.
"""

from __future__ import annotations

import asyncio
import json
import os
import unittest
import uuid
from typing import Any
from unittest import mock

from apoio import CREDENCIAL, TrancaFalsa, como_json, invocacao_crua, pedir
from test_catalogo_dono import A, CONTACTO_A, Mundo, _ate_ao_rascunho
from test_foto_do_painel import foto_do_painel
from test_mensagens import CREDENCIAL_DO_PAINEL, GrafoQueRegista, aplicacao, correr_lote, invocacao_do_painel
from test_vendedor import PERSONA, estado_de

from kamba_agr.admissao import Admissao, Tectos
from kamba_agr.api_interna import invocacao_do_painel_admitida
from kamba_agr.contexto import (
    VARIAVEL_DO_ASSISTENTE_NO_PAINEL,
    ler_invocacao,
    resposta_do_botao_do_painel,
)
from kamba_agr.mensagens import CODIGO_BOTAO_NAO_ENCONTRADO, LeituraDeMensagensPorLigarError
from kamba_agr.metricas import METRICAS
from kamba_agr.saida import CANAL_DO_TURNO, CANAL_PAINEL, CANAL_WHATSAPP
from kamba_agr.turno import ExecutorDeTurnos, Palavra, turno_do_botao_do_painel
from kamba_agr.verticais.dono import build_graph as grafo_do_dono
from kamba_agr.verticais.dono import nos as nos_do_dono
from kamba_agr.verticais.vendedor import nos as nos_mod


def botao_do_painel(**sobrepor: Any) -> dict[str, Any]:
    """A invocacao que o `invocacaoDoBotao` do core-ts monta."""
    campos: dict[str, Any] = {
        "persona": "dono",
        "type": "interactive",
        "botao": f"confirm:{uuid.uuid4()}",
        "wamid": f"painel.{uuid.uuid4()}.{uuid.uuid4().hex}",
    }
    campos.update(sobrepor)
    return invocacao_crua(**campos)


def com_a_flag(valor: str = "ligada") -> Any:
    return mock.patch.dict(os.environ, {VARIAVEL_DO_ASSISTENTE_NO_PAINEL: valor})


def executor_do_botao(grafo: GrafoQueRegista, *, mostrado: bool = True, porta: bool = True) -> ExecutorDeTurnos:
    lidas: list[Any] = []

    async def ler_palavra(_inv: Any) -> Palavra:
        return Palavra(modo="bot", handoff_a_espera=False)

    async def reencaminhar(_invs: Any) -> None:
        return None

    async def ler_botao(invocacao: Any) -> bool:
        lidas.append(invocacao)
        return mostrado

    executor = ExecutorDeTurnos(
        trancas=TrancaFalsa(),
        ler_palavra=ler_palavra,
        grafos=lambda _inv: grafo,
        reencaminhar=reencaminhar,
        admissao=Admissao(tectos=Tectos(coalescencia_ms=0)),
        ler_botao_do_painel=ler_botao if porta else None,
    )
    executor.lidas = lidas  # type: ignore[attr-defined]
    return executor


#: As formas que nao sao a do botao do painel, todas `agent_invocation` validos.
def outras_formas() -> dict[str, dict[str, Any]]:
    resposta = str(uuid.uuid4())
    return {
        "persona cliente": botao_do_painel(persona="cliente"),
        "wamid sem envio": botao_do_painel(wamid=f"painel.{resposta}"),
        "envio fora da forma": botao_do_painel(wamid=f"painel.{resposta}.x"),
        "resposta fora da forma": botao_do_painel(wamid=f"painel.nao-e-uuid.{uuid.uuid4().hex}"),
        "mais uma parte": botao_do_painel(wamid=f"painel.{resposta}.{uuid.uuid4().hex}.1"),
        "wamid do whatsapp": botao_do_painel(wamid="wamid.HBgMMjQ0OTAwMDAwMDAwFQIAEhgg" + uuid.uuid4().hex[:8]),
        "com message_id": botao_do_painel(message_id=str(uuid.uuid4())),
        "interactive sem botao": {k: v for k, v in botao_do_painel().items() if k != "botao"},
    }


class TestAAdmissao(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        METRICAS.repor()
        self.grafo = GrafoQueRegista()
        self.executor = executor_do_botao(self.grafo)

    async def pedir(self, corpo: dict[str, Any], credencial: str | None = CREDENCIAL_DO_PAINEL):
        cabecalhos = {} if credencial is None else {"x-kamba-interno": credencial}
        estado, _, resposta = await pedir(
            aplicacao(self.executor.correr), "/internal/turn", "POST", como_json(corpo), cabecalhos
        )
        return estado, resposta

    async def test_o_botao_do_painel_corre_o_turno(self) -> None:
        corpo = botao_do_painel()
        with com_a_flag():
            estado, resposta = await self.pedir(corpo)
        self.assertEqual((estado, json.loads(resposta)["outcome"]), (200, "executado"))
        self.assertEqual([e["botao"] for e in self.grafo.entradas], [corpo["botao"]])
        self.assertEqual(self.grafo.canais, ["painel"])

    async def test_sem_a_flag_e_a_mesma_401(self) -> None:
        _, referencia = await self.pedir(invocacao_crua(), None)
        for valor in ("", "1", "desligada"):
            with self.subTest(valor), com_a_flag(valor):
                self.assertEqual(await self.pedir(botao_do_painel()), (401, referencia))
        self.assertEqual(self.grafo.entradas, [])

    async def test_outra_forma_e_a_mesma_401(self) -> None:
        _, referencia = await self.pedir(invocacao_crua(), None)
        for nome, corpo in outras_formas().items():
            with self.subTest(nome), com_a_flag():
                ler_invocacao(corpo)
                self.assertEqual(await self.pedir(corpo), (401, referencia))
        self.assertEqual(self.grafo.entradas, [])

    def test_o_texto_e_a_foto_continuam_admitidos(self) -> None:
        for valor in ("", "ligada"):
            for corpo in (invocacao_do_painel(), foto_do_painel()):
                with self.subTest(valor=valor, tipo=corpo["type"]), com_a_flag(valor):
                    self.assertTrue(invocacao_do_painel_admitida(ler_invocacao(corpo)))

    async def test_o_shim_continua_a_passar_o_botao_do_whatsapp(self) -> None:
        corpo = invocacao_crua(persona="dono", type="interactive", botao=f"confirm:{uuid.uuid4()}")
        estado, _ = await self.pedir(corpo, CREDENCIAL)
        self.assertEqual(estado, 200)
        self.assertEqual(self.executor.lidas, [], "o botao do WhatsApp nao passa pela prova do painel")
        self.assertEqual(self.grafo.canais, [None])

    def test_a_resposta_le_se_do_wamid(self) -> None:
        resposta = str(uuid.uuid4())
        self.assertEqual(resposta_do_botao_do_painel(f"painel.{resposta}.{uuid.uuid4().hex}"), resposta)
        for corpo in (outras_formas()[n] for n in ("wamid sem envio", "mais uma parte", "wamid do whatsapp")):
            self.assertIsNone(resposta_do_botao_do_painel(corpo["wamid"]))
        self.assertFalse(turno_do_botao_do_painel(ler_invocacao(foto_do_painel())))


class TestAProvaAntesDoGrafo(unittest.IsolatedAsyncioTestCase):
    async def test_um_botao_que_o_painel_nao_mostrou_da_400_e_nao_corre(self) -> None:
        grafo = GrafoQueRegista()
        corpo = botao_do_painel()
        with com_a_flag():
            estado, _, resposta = await pedir(
                aplicacao(executor_do_botao(grafo, mostrado=False).correr),
                "/internal/turn",
                "POST",
                como_json(corpo),
                {"x-kamba-interno": CREDENCIAL_DO_PAINEL},
            )
        self.assertEqual(estado, 400)
        self.assertEqual(
            json.loads(resposta), {"outcome": "invocacao_invalida", "error_code": CODIGO_BOTAO_NAO_ENCONTRADO}
        )
        self.assertNotIn(corpo["botao"], resposta.decode())
        self.assertEqual(grafo.entradas, [])

    async def test_sem_a_porta_o_turno_nao_corre(self) -> None:
        grafo = GrafoQueRegista()
        (resultado,) = await correr_lote(executor_do_botao(grafo, porta=False), [ler_invocacao(botao_do_painel())])
        self.assertIsInstance(resultado, LeituraDeMensagensPorLigarError)
        self.assertEqual(grafo.entradas, [])


class TestDoBotaoAoProduto(unittest.IsolatedAsyncioTestCase):
    """Com o grafo do dono: o botao do painel publica o produto, e duas vezes e um produto."""

    async def test_o_botao_publica_uma_vez(self) -> None:
        mundo = await asyncio.to_thread(self._mundo)
        grafo = grafo_do_dono(
            nos_mod.Dependencias(
                tools=mundo.camada,
                saida=mundo.saida,
                persona=PERSONA,
                accoes_do_dono=mundo.accoes,
                tools_permitidas=nos_do_dono.TOOLS_DO_DONO,
            )
        )
        executor = executor_do_botao(grafo)  # type: ignore[arg-type]
        for vez in (1, 2):
            invocacao = ler_invocacao(
                botao_do_painel(botao=f"confirm:{self.accao}", tenant_id=A, contact_id=CONTACTO_A)
            )
            (resultado,) = await correr_lote(executor, [invocacao])
            self.assertEqual(getattr(resultado, "desfecho", resultado), "executado", vez)
        self.assertEqual(len(mundo.registo.publicados), 1)

    def _mundo(self) -> Mundo:
        mundo = Mundo()
        self.addCleanup(mundo.fechar)
        ingestao = mundo.invocar("create_product_draft", {"media_id": "m1"}).data["ingestao"]
        self.accao = _ate_ao_rascunho(mundo, ingestao).data["action_id"]
        return mundo


class TestPedirUmaPessoa(unittest.TestCase):
    def test_pedir_uma_pessoa_no_painel_responde_e_a_conversa_continua(self) -> None:
        """Quem so tem o painel nao via a passagem nem quem lhe respondesse, e ficava sem o Assistente."""
        for canal, abertas in ((CANAL_PAINEL, 0), (CANAL_WHATSAPP, 1)):
            with self.subTest(canal):
                mundo, hnd = Mundo(), mock.Mock()
                self.addCleanup(mundo.fechar)
                hnd.abrir.return_value = "ref"
                grafo = grafo_do_dono(nos_mod.Dependencias(
                    tools=mundo.camada, saida=mundo.saida, persona=PERSONA, hnd=hnd,
                    tools_permitidas=nos_do_dono.TOOLS_DO_DONO,
                ))
                marca = CANAL_DO_TURNO.set(canal)
                try:
                    fim = asyncio.run(grafo.ainvoke(
                        estado_de("quero falar com uma pessoa", persona="dono", tenant_id=A, contact_id=CONTACTO_A),
                        {"configurable": {"thread_id": "t"}},
                    ))
                finally:
                    CANAL_DO_TURNO.reset(marca)
                self.assertEqual(hnd.abrir.call_count, abertas)
                if canal == CANAL_PAINEL:
                    self.assertNotIn("__interrupt__", fim)
                    self.assertIn("só responde o assistente", mundo.saida.enviadas[-1][0])


if __name__ == "__main__":
    unittest.main()
