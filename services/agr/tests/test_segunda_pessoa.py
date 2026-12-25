"""A segunda pessoa confirma um pagamento (KAM-433): o turno, a porta e as frases.

A escolha da cobranca, os avisos e a decisao correm contra a base em
`db/tests_agr/test_segunda_pessoa.py`. Aqui, o que nao precisa dela.
"""

from __future__ import annotations

import datetime
import os
import unittest
import uuid
from unittest import mock

from kamba_agr.admissao import Admissao, Pendente, Tectos
from kamba_agr.contexto import ler_invocacao
from kamba_agr.mensagens import MensagemLida
from kamba_agr.tls import pagamento_manual as pm
from kamba_agr.tls import segunda_pessoa as sp
from kamba_agr.tls.registo_da_segunda import PortaComRegisto
from kamba_agr.tls.retidos import PortaComRetidos
from kamba_agr.turno import ExecutorDeTurnos, Palavra
from kamba_agr.verticais.dono.nos import frase_do_pagamento

from apoio import TrancaFalsa, invocacao_crua

AGORA = datetime.datetime(2026, 12, 24, 20, 0, tzinfo=datetime.UTC)


class GrafoQueGuarda:
    def __init__(self) -> None:
        self.estados: list[dict] = []

    async def ainvoke(self, estado, _config):
        self.estados.append(estado)
        return estado

    async def aget_state(self, _config):
        return None


class TestOTurno(unittest.IsolatedAsyncioTestCase):
    """So a mensagem que confirma sai do caminho: o resto do lote e conversa de cliente."""

    def executor(self, textos: dict[str, str], segunda=None, modo: str = "bot", separar=None):
        self.grafo = GrafoQueGuarda()
        self.reencaminhadas: list = []

        async def ler_palavra(_invocacao):
            return Palavra(modo=modo, handoff_a_espera=False)

        async def reencaminhar(invocacoes):
            self.reencaminhadas.extend(invocacoes)

        async def ler_mensagem(i):
            return MensagemLida(texto=textos[i.message_id], canal="whatsapp")

        return ExecutorDeTurnos(
            trancas=TrancaFalsa(),
            ler_palavra=ler_palavra,
            grafos=lambda _i: self.grafo,
            reencaminhar=reencaminhar,
            admissao=Admissao(tectos=Tectos(coalescencia_ms=0)),
            ler_mensagem=ler_mensagem,
            segunda_pessoa=segunda,
            separar_dados=separar,
        )

    async def correr(self, escritos: list[str], segunda=None, **opcoes):
        """Um lote com estas mensagens, por ordem. Guarda as invocacoes."""
        quem = {"tenant_id": str(uuid.uuid4()), "contact_id": str(uuid.uuid4())}
        self.invocacoes = [
            ler_invocacao(invocacao_crua(**quem, message_id=str(uuid.uuid4()))) for _ in escritos
        ]
        textos = {i.message_id: t for i, t in zip(self.invocacoes, escritos, strict=True)}
        executor = self.executor(textos, segunda, **opcoes)
        lote = [Pendente(invocacao=i, chegou_em=0.0) for i in self.invocacoes]
        await executor._correr_lote(lote[0].invocacao.thread_id, lote)
        return [await p.espera for p in lote]

    async def test_a_confirmacao_nao_entra_no_grafo(self) -> None:
        porta = mock.AsyncMock(return_value=True)
        [desfecho] = await self.correr(["7K3M9QXA 25000"], porta)
        self.assertEqual((desfecho.desfecho, self.grafo.estados), ("executado", []))
        self.assertEqual(porta.await_args.args[1], "7K3M9QXA 25000")

    async def test_o_resto_do_lote_segue_sem_ela(self) -> None:
        async def porta(_invocacao, texto):
            return texto.startswith("7K3M9QXA")

        desfechos = await self.correr(["7K3M9QXA 25000", "tem arroz?"], porta)
        self.assertEqual(len(desfechos), 2)
        [estado] = self.grafo.estados
        self.assertEqual([m["id"] for m in estado["messages"]], [self.invocacoes[1].message_id])
        self.assertEqual(estado["mensagens_do_turno"], (self.invocacoes[1].message_id,))
        self.assertEqual(estado["turn_id"], self.invocacoes[1].turn_id)

    async def test_os_dados_do_cliente_separam_se_no_que_fica(self) -> None:
        """KAM-394: os textos crus saem do lote com a mensagem, e o emparelhamento nao rebenta."""
        async def porta(_invocacao, texto):
            return texto.startswith("7K3M9QXA")

        separar = mock.Mock(return_value=(False,))
        await self.correr(["7K3M9QXA 25000", "Maria João"], porta, separar=separar)
        self.assertEqual(separar.call_args.args[2], ["Maria João"])
        self.assertEqual(len(self.grafo.estados), 1)

    async def test_desligada_tudo_entra_no_grafo(self) -> None:
        await self.correr(["7K3M9QXA 25000"])
        self.assertEqual(len(self.grafo.estados), 1)

    async def test_a_falha_da_porta_repete_o_turno(self) -> None:
        with self.assertRaises(ConnectionError):
            await self.correr(["7K3M9QXA 25000"], mock.AsyncMock(side_effect=ConnectionError))
        self.assertEqual(self.grafo.estados, [])

    async def test_com_uma_pessoa_na_conversa_nada_se_confirma(self) -> None:
        porta = mock.AsyncMock(return_value=True)
        await self.correr(["7K3M9QXA 25000"], porta, modo="humano")
        porta.assert_not_awaited()
        self.assertEqual(len(self.reencaminhadas), 1)


class TestAPorta(unittest.IsolatedAsyncioTestCase):
    def porta(self, abrir) -> tuple[sp.PortaComSegundaPessoa, list[str]]:
        avisos: list[str] = []
        porta = pm.PortaDePagamentoManual(abrir, relogio=lambda: AGORA, aviso=avisos.append)
        return sp.PortaComSegundaPessoa(porta), avisos

    async def test_so_levanta_no_que_tem_forma_de_confirmacao(self) -> None:
        porta, avisos = self.porta(mock.Mock(side_effect=ConnectionError))
        cliente = mock.Mock(persona="cliente")
        # Uma quantidade de um cliente qualquer nao lhe custa a resposta.
        for texto in ("tem arroz?", "2", "25 000 Kz"):
            self.assertFalse(await porta.segunda_pessoa_escreveu(cliente, texto))
        for texto in ("7K3M9QXA 25000", "25000 7K3M9QXA"):
            with self.assertRaises(ConnectionError):
                await porta.segunda_pessoa_escreveu(cliente, texto)
        self.assertEqual(avisos, ["segunda_pessoa_falhou"] * 5)

    async def test_o_desfecho_que_falha_nao_custa_a_mensagem_do_dono(self) -> None:
        dentro = mock.Mock(ao_dono_escrever=mock.AsyncMock(return_value=2))
        dentro._com_ligacao.side_effect = ConnectionError
        porta = sp.PortaComSegundaPessoa(dentro)
        self.assertEqual(await porta.ao_dono_escrever(mock.Mock(persona="cliente")), 2)
        dentro._com_ligacao.assert_not_called()
        self.assertEqual(await porta.ao_dono_escrever(mock.Mock(persona="dono")), 2)
        dentro._aviso_ao_dono.assert_called_once_with(pm.AVISO_ENTREGA_FALHOU)

    async def test_a_mensagem_do_dono_nao_vai_a_base(self) -> None:
        abrir = mock.Mock()
        porta, _avisos = self.porta(abrir)
        self.assertFalse(await porta.segunda_pessoa_escreveu(mock.Mock(persona="dono"), "25000"))
        abrir.assert_not_called()


class TestOArranque(unittest.TestCase):
    """O `main()` real: a flag liga a porta e o gancho juntos, e desligada nao liga nenhum."""

    def arrancar(self, valor: str | None):
        import test_grafos

        with mock.patch.dict("os.environ"):
            os.environ.pop("KAMBA_SEGUNDA_PESSOA", None)
            if valor is not None:
                os.environ["KAMBA_SEGUNDA_PESSOA"] = valor
            arranque = test_grafos.TestLigacaoDoArranque("test_o_arranque_passa")
            arranque.setUp()
            self.addCleanup(arranque.doCleanups)
        self.assertEqual(arranque.codigo, 0)
        return (
            arranque.capturado["compilar"][0][1]["pagamentos_manuais"],
            arranque.capturado["ExecutorDeTurnos"][1]["segunda_pessoa"],
        )

    def test_so_ligada_a_liga(self) -> None:
        porta, gancho = self.arrancar("ligada")
        self.assertIsInstance(porta, PortaComRetidos)
        registo = porta._porta
        self.assertIsInstance(registo, PortaComRegisto)
        self.assertIsInstance(registo._porta, sp.PortaComSegundaPessoa)
        self.assertIs(gancho.__self__, registo)
        for valor in (None, "1"):
            porta, gancho = self.arrancar(valor)
            self.assertIsInstance(porta, pm.PortaDePagamentoManual)
            self.assertIsNone(gancho)


class TestAsFrases(unittest.TestCase):
    def test_o_dono_ouve_o_que_falta_e_sem_a_flag_a_frase_de_sempre(self) -> None:
        for segunda, modelo in (*sp.AO_DONO.items(), (None, pm.SEGUNDA)):
            with self.subTest(segunda):
                confirmacao = pm.Confirmacao("exige_segunda", None, "7K3M9QXA", segunda=segunda)
                self.assertEqual(frase_do_pagamento(confirmacao), modelo.format(numero_publico="7K3M9QXA"))


if __name__ == "__main__":
    unittest.main()
