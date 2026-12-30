"""O limite diario de confirmacoes (KAM-496). A leitura contra o PostgreSQL esta em `db/tests_pagamentos/test_limite_do_lote.py`."""

from __future__ import annotations

import argparse
import ast
import contextlib
import importlib
import inspect
import io
import pkgutil
import re
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import k3s_staging
from k3s_staging import aplicar, limite, lote

RAIZ = Path(__file__).resolve().parents[3]
CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
#: As funcoes da base com que o dono confirma, pelo nome, e a rota do painel. Uma que escape a isto apanha-a o G1, que mede o gasto de cada corrida.
CONFIRMAM = re.compile(r"platform\.\w*(confirmar|receber)\(|/painel/confirmar-pagamento")
#: Nao correm num lote: nao usam o guiao do G2, nem confirmam pagamento nenhum.
NAO_SAO = {"acesso_ao_atendimento", "atendimento", "valores"}


def confirma(texto: str) -> bool:
    """O guiao chega a uma funcao que confirma? Segue as chamadas: muitos trazem pecas de outros que nunca correm."""
    arvore = ast.parse(texto)
    funcoes = {n.name: n for n in ast.walk(arvore) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
    por_ver = [n for n in arvore.body if not isinstance(n, (ast.FunctionDef, ast.ClassDef))]
    vistas: set[str] = set()
    while por_ver:
        for no in ast.walk(por_ver.pop()):
            if isinstance(no, ast.Constant) and isinstance(no.value, str) and CONFIRMAM.search(no.value):
                return True
            if isinstance(no, ast.Name) and no.id in funcoes and no.id not in vistas:
                vistas.add(no.id)
                por_ver.append(funcoes[no.id])
    return False


def guioes() -> dict[str, str]:
    modulos = {m.name: importlib.import_module(f"k3s_staging.{m.name}") for m in pkgutil.iter_modules(k3s_staging.__path__)
               if m.name != "__main__"}
    return {nome.replace("_", "-"): m.guiao("staging", ["k"], CONFIGURACAO) for nome, m in modulos.items()
            if hasattr(m, "comando") and hasattr(m, "guiao") and nome not in NAO_SAO}


class TestGasto(unittest.TestCase):
    def test_cada_medicao_que_confirma_diz_quanto_gasta(self) -> None:
        todos = guioes()
        self.assertGreater(len(todos), 25)
        self.assertEqual({nome for nome, texto in todos.items() if confirma(texto)}, set(limite.GASTO_MINOR))
        self.assertTrue(all(v > 0 for v in limite.GASTO_MINOR.values()))

    def test_cada_uma_da_tabela_e_travada_por_um_centimo(self) -> None:
        for nome, gasto in limite.GASTO_MINOR.items():
            with self.subTest(nome=nome):
                dito = io.StringIO()
                with contextlib.redirect_stdout(dito):
                    self.assertEqual(limite.porque_nao_cabe(nome, lambda g=gasto: g), "")
                self.assertIn(f"faltam {limite.kz(gasto)}", dito.getvalue())
                self.assertIn("precisa de", limite.porque_nao_cabe(nome, lambda g=gasto: g - 1))

    def test_a_causa_de_uma_leitura_falhada_fica_no_registo(self) -> None:
        def ler() -> int:
            raise aplicar.Recusado("a loja nao tem limite")

        erros = io.StringIO()
        with contextlib.redirect_stderr(erros):
            self.assertIn("não se soube", limite.porque_nao_cabe("pagamento", ler))
        self.assertIn("a loja nao tem limite", erros.getvalue())

    def test_o_lote_le_mesmo_a_base_por_omissao(self) -> None:
        self.assertIs(inspect.signature(lote.comando).parameters["falta"].default, limite.falta)


class TestLimitada(unittest.TestCase):
    def limitada(self, saida: str) -> bool:
        opcoes = argparse.Namespace(ambiente="staging", ssh="no", chave=Path("k"))
        return limite.limitada(RAIZ, opcoes, ["nada"], lambda *_, **__: subprocess.CompletedProcess([], 0, saida, ""))

    def test_as_que_criam_produtos_estao_na_lista(self) -> None:
        cria = re.compile(r"/internal/(upsert-product-draft|import-catalog)\b|INSERT INTO platform\.offer_terms\b")
        modulos = {f.stem.replace("_", "-"): f.read_text(encoding="utf-8") for f in Path(limite.__file__).parent.glob("*.py")}
        # A `catalogo-da-loja` escreve na loja que ela propria cria, e a limitacao e da loja de ensaio.
        self.assertEqual({n for n, t in modulos.items() if n in guioes() and cria.search(t)} - {"catalogo-da-loja"}, limite.CRIAM_PRODUTOS)

    def test_so_essas_param_com_a_loja_limitada(self) -> None:
        self.assertIn("limitada", limite.porque_nao_cria("variantes", lambda: True))
        self.assertEqual(limite.porque_nao_cria("variantes", lambda: False), "")
        self.assertEqual(limite.porque_nao_cria("pagamento", mock.Mock(side_effect=AssertionError)), "")

    def test_le_o_que_a_base_diz_e_sem_resposta_nao_mede(self) -> None:
        self.assertIs(self.limitada("kamba-limitacao:t\n"), True)
        self.assertIs(self.limitada("kamba-limitacao:f\n"), False)
        with self.assertRaises(aplicar.Recusado):
            self.limitada("kamba-limitacao:\n")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIn("não se soube", limite.porque_nao_cria("stock", mock.Mock(side_effect=aplicar.Recusado("x"))))

    def test_so_le(self) -> None:
        self.assertTrue(limite.SQL_DA_LIMITACAO.strip().startswith("SELECT"))
        self.assertIsNone(re.search(r"\b(INSERT|UPDATE|DELETE)\b", limite.SQL_DA_LIMITACAO))
        self.assertIs(inspect.signature(lote.comando).parameters["limitada"].default, limite.limitada)


class TestFalta(unittest.TestCase):
    def falta(self, saida: str, codigo: int = 0) -> int:
        opcoes = argparse.Namespace(ambiente="staging", ssh="no", chave=Path("k"))
        return limite.falta(RAIZ, opcoes, ["nada"], lambda *_, **__: subprocess.CompletedProcess([], codigo, saida, ""))

    def test_le_o_que_a_base_diz(self) -> None:
        self.assertEqual(self.falta("ruido\nkamba-limite:2150000\n"), 2_150_000)
        self.assertEqual(self.falta("kamba-limite:-100\n"), -100)

    def test_sem_uma_resposta_inteira_recusa(self) -> None:
        for saida, codigo in (("", 0), ("kamba-limite:\n", 0), ("kamba-limite:5\n", 1), ("kamba-limite:5\n" * 2, 0),
                              ("kamba-reposicao:5\n", 0)):
            with self.subTest(saida=saida, codigo=codigo), self.assertRaises(aplicar.Recusado):
                self.falta(saida, codigo)

    def test_so_le(self) -> None:
        self.assertTrue(limite.SQL.strip().startswith("SELECT"))
        self.assertIsNone(re.search(r"\b(INSERT|UPDATE|DELETE)\b", limite.SQL))


if __name__ == "__main__":
    unittest.main()
