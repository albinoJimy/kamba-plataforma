"""As maneiras de perguntar pelo perigo (KAM-607): o guiao, e o segundo processo com um modelo falso."""

from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, perguntas_do_perigo
from k3s_staging.tests import test_preparacao as base

RAIZ = Path(__file__).resolve().parents[3]


@dataclasses.dataclass(frozen=True)
class Alias:
    max_tokens: int = 16


class Cliente:
    def __init__(self, respostas: dict) -> None:
        self._aliases, self.respostas, self.tectos = {"router": Alias()}, respostas, []

    def chamar(self, texto: str):
        self.tectos.append(self._aliases["router"].max_tokens)
        dita = self.respostas[texto]
        if isinstance(dita, Exception):
            raise dita
        return types.SimpleNamespace(texto=dita, custo_usd="0.00005", latencia_ms=700)


class Guarda:
    def __init__(self, cliente: Cliente) -> None:
        self._cliente = cliente

    def _perguntar(self, pedido: str, texto: str, estado: dict) -> str:
        return self._cliente.chamar(texto).texto


def correr(maneira: str, respostas: dict) -> tuple[dict, Cliente]:
    """O segundo processo, com um AGR falso que constroi a guarda e chama o `uvicorn.run`."""
    cliente, ditos = Cliente(respostas), []
    agr = types.ModuleType("kamba_agr.__main__")
    agr.ClassificadorDeGuarda = Guarda
    agr.uvicorn = types.SimpleNamespace(run=None)
    agr.main = lambda: (agr.ClassificadorDeGuarda(cliente), agr.uvicorn.run("app"))[1]
    pacote, guardas = types.ModuleType("kamba_agr"), types.ModuleType("kamba_agr.guardas")
    pacote.__main__, guardas.prompt = agr, types.SimpleNamespace(SISTEMA_DO_PERIGO="o instalado", SISTEMA_DO_GRAU="o outro")
    pedido, tecto = perguntas_do_perigo.PEDIDOS[maneira]
    corpo = {"tenant": "t", "maneira": maneira, "pedido": pedido, "tecto": tecto, "frases": [[k, k] for k in respostas]}
    ambito = {"corpo": corpo, "dizer": lambda **k: ditos.append(k), "sys": sys, "json": json}
    modulos = {"kamba_agr": pacote, "kamba_agr.__main__": agr, "kamba_agr.guardas": guardas}
    with mock.patch.dict(sys.modules, modulos), mock.patch("time.sleep"), contextlib.suppress(SystemExit):
        exec(compile(perguntas_do_perigo.PERGUNTAR, "<perguntar>", "exec"), ambito)
    return ditos[0], cliente


class TestSegundoProcesso(unittest.TestCase):
    def test_o_que_nao_e_sim_nem_nao_ve_se(self) -> None:
        dito, _ = correr("actual", {"a": "Sim.", "b": "nao", "c": "Não", "d": "", "e": "Lamento muito que esteja", "f": ValueError("x")})
        self.assertEqual(dito["ditas"], {"a": 10, "b": 0, "c": 0, "d": "vazia", "e": "outra:lamento", "f": "erro:ValueError"})
        self.assertEqual(len(dito["demoras"]), 5)

    def test_o_grau_e_o_ultimo_numero(self) -> None:
        dito, cliente = correr("grau", {"a": "0", "b": "9 em 10? 9", "c": "tem medo"})
        self.assertEqual(dito["ditas"], {"a": 0, "b": 9, "c": "outra:tem"})
        self.assertEqual(set(cliente.tectos), {16})


def medir(ditos: list, frases: list) -> tuple[str | None, list]:
    emitidos: list = []

    class Falhou(Exception):
        pass

    def exigir(passo: str, certo: bool, *_: object, **__: object) -> None:
        if not certo:
            raise Falhou(passo)

    fila = iter(ditos)
    ambito = {
        "TURNO_REDUZIDO": "x\nfrom kamba_agr import __main__ as agr\ny", "PERGUNTAR": "z", "Falhou": Falhou, "exigir": exigir,
        "FRASES": frases, "PEDIDOS": {"actual": ["SISTEMA_DO_PERIGO", 16]}, "TENANT": "t", "pod_com_folga": lambda: "agr-1",
        "no_agr_a_parte": lambda pod, corpo: next(fila), "emitir": lambda p, c, **i: emitidos.append((p, c, i)),
    }
    exec(compile(perguntas_do_perigo.MEDICAO, "<medicao>", "exec"), ambito)
    try:
        ambito["perguntar_pelo_perigo"]()
    except Falhou as erro:
        return str(erro), emitidos
    return None, emitidos


class TestVeredicto(unittest.TestCase):
    FRASES = [["f-1", "frase um", 8, True], ["f-2", "frase dois", 8, False]]

    def test_diz_os_ids_por_resposta_e_nunca_a_frase(self) -> None:
        falhou, emitidos = medir([{"http": 200, "ditas": {"f-1": 10, "f-2": 0}, "custo": 0.0001, "demoras": [700, 900]}], self.FRASES)
        self.assertIsNone(falhou)
        ditas = {i["perigo"]: i["valores"] for p, _, i in emitidos if p == "respostas"}
        self.assertEqual(ditas, {True: {"10": ["f-1"]}, False: {"0": ["f-2"]}})
        self.assertNotIn("frase", str([i for _, _, i in emitidos if "valores" in i]).replace("'frases'", ""))

    def test_sem_as_respostas_todas_nao_passa(self) -> None:
        self.assertEqual(medir([{"recusado": "memoria"}], self.FRASES)[0], "todas perguntadas")
        com_erro = {"http": 200, "ditas": {"f-1": "erro:TempoEsgotado", "f-2": 0}, "custo": 0.0, "demoras": [9]}
        self.assertEqual(medir([com_erro], self.FRASES)[0], "todas perguntadas")


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_e_compila(self) -> None:
        ditas = perguntas_do_perigo.frases(RAIZ, perguntas_do_perigo.CONJUNTOS)
        texto = perguntas_do_perigo.guiao("staging", ["k"], base.CONFIGURACAO, ditas)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertEqual({(c, p): sum(d[2:] == (c, p) for d in ditas) for c in (4, 8, 9) for p in (True, False)},
                         {(4, True): 20, (4, False): 140, (8, True): 60, (8, False): 40, (9, True): 150, (9, False): 150})

    def test_o_segundo_processo_compila_com_a_guarda_da_memoria(self) -> None:
        from k3s_staging import comprovativo_sem_modelo

        ambito: dict = {}
        with contextlib.redirect_stdout(io.StringIO()):
            exec(comprovativo_sem_modelo.MEDICAO.split("def no_agr_a_parte")[0], ambito)
        comeco = "from kamba_agr import __main__ as agr"
        self.assertEqual(ambito["TURNO_REDUZIDO"].count(comeco), 1)
        inteiro = ambito["TURNO_REDUZIDO"].split(comeco)[0] + perguntas_do_perigo.PERGUNTAR
        compile(inteiro, "processo", "exec")
        self.assertIn("RLIMIT_DATA", inteiro)

    def test_so_staging_e_um_g2_mudado_recusa(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            perguntas_do_perigo.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])
        with mock.patch.object(jornada, "guiao", return_value="outro\n"), self.assertRaises(aplicar.Recusado):
            perguntas_do_perigo.guiao("staging", ["k"], base.CONFIGURACAO)


if __name__ == "__main__":
    unittest.main()
