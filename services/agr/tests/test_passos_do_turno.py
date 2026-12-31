"""KAM-612: quanto demora cada passo de um turno, e nada do cliente no registo."""

from __future__ import annotations

import asyncio
import io
import json
import os
import threading
import time
import unittest
import uuid
from unittest import mock

from apoio import TrancaFalsa, invocacao_crua
from kamba_agr import ligacao
from kamba_agr import passos_do_turno as passos
from kamba_agr.__main__ import VARIAVEL_DOS_PASSOS, escritor_dos_passos
from kamba_agr.admissao import Admissao, Tectos
from kamba_agr.checkpointer import CheckpointerDoAgr
from kamba_agr.contexto import ler_invocacao
from kamba_agr.llm.cliente import ClienteDeLlm
from kamba_agr.passos_do_turno import FILA, POR_ATRIBUIR, SO_A_GRAVAR, Passo, medido, medir_no, medir_turno, passo
from kamba_agr.saida import SaidaPorEvento
from kamba_agr.tls.camada import ToolLayer
from kamba_agr.turno import ExecutorDeTurnos, Palavra
from kamba_core.logger import Logger, id_opaco
from test_carrinho_de_varias_linhas import _loja
from test_estado_da_conversa import ComEstado


def nomes(turno) -> dict[str, tuple[int, int]]:
    return {nome: (ms, vezes) for nome, ms, vezes in turno.passos}


class TestAMedida(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.turnos: list = []

    def turno(self, turn_id: str = "t", fila_s: float = 0.0):
        return medir_turno(self.turnos.append, turn_id, fila_s=fila_s)

    def test_o_que_ficou_por_atribuir_conta_se_pela_uniao(self) -> None:
        # 1 s de turno: 0,1 a 0,5 num no, 0,2 a 0,4 no modelo dentro dele, e 0,45 a 0,6 a gravar por cima.
        with self.turno(fila_s=0.03):
            registo = passos._TURNO.get()
            zero = registo.comecou = time.monotonic() - 1.0
            registo.intervalos += [
                ("no_a", zero + 0.1, zero + 0.5),
                ("modelo", zero + 0.2, zero + 0.4),
                ("gravar_o_estado", zero + 0.45, zero + 0.55),
                ("gravar_o_estado", zero + 0.45, zero + 0.6),
            ]
        (turno,) = self.turnos
        medidos = nomes(turno)
        self.assertAlmostEqual(turno.total_ms, 1_000, delta=20)
        self.assertEqual(medidos["no_a"], (400, 1))
        self.assertEqual(medidos["modelo"], (200, 1))
        self.assertEqual(medidos["gravar_o_estado"], (150, 2))  # duas a espera da mesma ligacao nao contam a dobrar
        self.assertEqual(medidos[SO_A_GRAVAR], (100, 1))
        self.assertEqual(medidos[FILA], (30, 1))
        self.assertAlmostEqual(medidos[POR_ATRIBUIR][0], 500, delta=20)

    def test_o_mesmo_passo_duas_vezes_junta_se_e_conta_se(self) -> None:
        with self.turno():
            for _ in range(2):
                with passo(Passo.LIGAR_A_BASE):
                    time.sleep(0.01)
        ms, vezes = nomes(self.turnos[0])["ligar_a_base"]
        self.assertEqual(vezes, 2)
        self.assertGreaterEqual(ms, 20)

    def test_um_nome_fora_da_lista_nao_se_escreve(self) -> None:
        with self.turno(), passo("o meu numero e 923456789"):
            pass
        self.assertEqual(set(nomes(self.turnos[0])), {FILA, SO_A_GRAVAR, POR_ATRIBUIR})

    async def test_as_tarefas_e_as_threads_de_dois_turnos_nao_se_misturam(self) -> None:
        @medido(Passo.FERRAMENTA)
        def na_thread() -> None:
            time.sleep(0.005)

        async def um(turn_id: str, vezes: int) -> None:
            with self.turno(turn_id):
                await asyncio.gather(*(asyncio.create_task(asyncio.to_thread(na_thread)) for _ in range(vezes)))

        await asyncio.gather(um("a", 2), um("b", 3))
        self.assertEqual({t.turn_id: nomes(t)["ferramenta"][1] for t in self.turnos}, {"a": 2, "b": 3})

    async def test_o_no_fica_com_a_assinatura_que_o_langgraph_le(self) -> None:
        async def no(state: dict, config: dict) -> dict:
            """o no"""
            return {"x": state["x"] + config["y"]}

        medido_ = medir_no("classify", no)
        self.assertEqual((medido_.__name__, medido_.__doc__), ("no", "o no"))
        with self.turno():
            self.assertEqual(await medido_({"x": 1}, {"y": 2}), {"x": 3})
        self.assertIn("no_classify", nomes(self.turnos[0]))
        objecto = object()
        self.assertIs(medir_no("x", objecto), objecto)

    def test_o_erro_diz_o_passo_mais_de_dentro(self) -> None:
        medir_no("classify", lambda s: s)
        with self.assertRaises(RuntimeError), self.turno(), passo("no_classify"):
            with self.assertRaises(ValueError), passo(Passo.LIGAR_A_BASE):
                raise ValueError  # apanhado a meio: nao foi aqui que o turno parou
            with passo(Passo.MODELO):
                raise RuntimeError
        self.assertEqual(self.turnos[0].parou_em, "modelo")

    async def test_um_turno_cortado_pelo_tempo_diz_onde_ia(self) -> None:
        async def correr() -> None:
            with self.turno(), passo(Passo.MODELO):
                await asyncio.sleep(5)

        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(correr(), 0.02)
        self.assertEqual(self.turnos[0].parou_em, "modelo")

    def test_uma_falha_a_escrever_nao_parte_o_turno(self) -> None:
        def rebenta(_turno) -> None:
            raise OSError

        with medir_turno(rebenta, "t", fila_s=0.0):
            feito = True
        self.assertTrue(feito)

    def test_sem_a_flag_nada_se_mede(self) -> None:
        with medir_turno(None, "t", fila_s=0.0), passo(Passo.MODELO):
            self.assertIsNone(passos._TURNO.get())

    async def test_uma_thread_que_sobrevive_ao_turno_conta_so_ate_ao_fim(self) -> None:
        soltar = threading.Event()

        @medido(Passo.FERRAMENTA)
        def pendurada() -> None:
            soltar.wait(5)

        with self.turno():
            tarefa = asyncio.create_task(asyncio.to_thread(pendurada))
            await asyncio.sleep(0.01)
        soltar.set()
        await tarefa
        self.assertNotIn("ferramenta", nomes(self.turnos[0]))
        self.assertGreaterEqual(nomes(self.turnos[0])[POR_ATRIBUIR][0], 5)


class TestOQueSeMede(ComEstado):
    def test_os_nos_do_grafo_verdadeiro(self) -> None:
        self.nova_conversa(_loja())
        turnos: list = []
        with medir_turno(turnos.append, "t", fila_s=0.0):
            self.fala("quero comprar uma camisa azul")
        self.assertLessEqual({"no_guard_in", "no_classify", "no_send"}, set(nomes(turnos[0])))

    def test_as_portas(self) -> None:
        for funcao in (
            ligacao._ligar,
            CheckpointerDoAgr.aget_tuple,
            CheckpointerDoAgr.aput,
            CheckpointerDoAgr.aput_writes,
            ClienteDeLlm.chamar,
            ClienteDeLlm.ver,
            ClienteDeLlm.embeber,
            SaidaPorEvento.enfileirar,
            ToolLayer.invoke,
        ):
            with self.subTest(funcao.__qualname__):
                self.assertTrue(hasattr(funcao, "__wrapped__"))


del ComEstado  # os ensaios dela correm no ficheiro dela


class TestNoTurno(unittest.IsolatedAsyncioTestCase):
    """O executor verdadeiro, com o *logger* verdadeiro em modo estrito: um campo que ele recuse nao se ve de outra forma."""

    async def correr(self, grafo) -> tuple[list[dict], str, str]:
        saida = io.StringIO()
        with mock.patch.dict(os.environ, {VARIAVEL_DOS_PASSOS: "ligada"}):
            escrever = escritor_dos_passos(Logger("agr", destino=saida, estrito=True))
        recusadas: list[Exception] = []

        def a_vista(turno) -> None:
            try:
                escrever(turno)
            except Exception as erro:  # o `medir_turno` cala-a de proposito, e aqui quer-se ver
                recusadas.append(erro)
                raise

        async def ler_palavra(_invocacao):
            return Palavra(modo="bot", handoff_a_espera=False)

        async def reencaminhar(_invocacoes):
            raise AssertionError

        executor = ExecutorDeTurnos(
            trancas=TrancaFalsa(),
            ler_palavra=ler_palavra,
            grafos=lambda _i: grafo,
            reencaminhar=reencaminhar,
            admissao=Admissao(tectos=Tectos(coalescencia_ms=0)),
            escrever_os_passos=a_vista,
        )
        invocacao = ler_invocacao(
            invocacao_crua(tenant_id=str(uuid.uuid4()), contact_id=str(uuid.uuid4()), wamid="wamid.HBgMMjQ0OTIzNDU2Nzg5")
        )
        try:
            await executor.correr(invocacao)
        except RuntimeError:
            pass
        await asyncio.sleep(0.01)
        self.assertEqual(recusadas, [])
        return [json.loads(linha) for linha in saida.getvalue().splitlines()], saida.getvalue(), invocacao.turn_id

    async def test_cada_passo_tem_a_sua_linha_ligada_ao_turno_e_sem_o_wamid(self) -> None:
        class Grafo:
            async def ainvoke(self, _estado, _config):
                with passo(Passo.MODELO):
                    await asyncio.sleep(0.01)
                return {}

        linhas, texto, turn_id = await self.correr(Grafo())
        self.assertEqual({linha["turn_id"] for linha in linhas}, {id_opaco(turn_id)})
        self.assertNotIn("wamid", texto)
        self.assertEqual([x["outcome"] for x in linhas].count("turno_medido"), 1)
        self.assertNotIn("error_code", linhas[0])
        passos_ = {x["tool"]: x for x in linhas[1:]}
        self.assertLessEqual(
            {"fila", "por_atribuir", "ler_mensagens", "ler_palavra", "avisos_retidos", "escolher_o_grafo", "modelo"},
            set(passos_),
        )
        self.assertGreaterEqual(passos_["modelo"]["latency_ms"], 10)
        self.assertEqual(passos_["modelo"]["error_code"], "vezes_1")
        for linha in linhas:
            self.assertLessEqual(set(linha), {"ts", "level", "svc", "turn_id", "outcome", "tool", "latency_ms", "error_code"})

    async def test_um_turno_que_falha_tambem_se_escreve(self) -> None:
        class Grafo:
            async def ainvoke(self, _estado, _config):
                with passo(Passo.FERRAMENTA):
                    raise RuntimeError("923456789")

        linhas, texto, _ = await self.correr(Grafo())
        self.assertEqual(linhas[0]["error_code"], "parou_em_ferramenta")
        self.assertNotIn("923456789", texto)

    def test_so_ligada_a_liga(self) -> None:
        for valor in ("", "sim", "desligada"):
            with mock.patch.dict(os.environ, {VARIAVEL_DOS_PASSOS: valor}):
                self.assertIsNone(escritor_dos_passos(Logger("agr", destino=io.StringIO())))


if __name__ == "__main__":
    unittest.main()
