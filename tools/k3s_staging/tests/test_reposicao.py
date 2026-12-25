"""A reposicao do stock (KAM-486). O que o SQL faz a base prova-o o `db/tests_produtos/test_reposicao_do_stock.py`."""

from __future__ import annotations

import argparse
import ast
import subprocess
import sys
import unittest
from pathlib import Path

from k3s_staging import aplicar, jornada, reposicao

RAIZ = Path(__file__).resolve().parents[3]


def feito(saida: str = "", codigo: int = 0, erro: str = ""):
    return subprocess.CompletedProcess([], codigo, saida, erro)


class TestRepor(unittest.TestCase):
    def repor(self, resposta, ambiente: str = "staging") -> list[str]:
        self.enviados: list[str] = []

        def correr(_transporte, input, **_):  # noqa: A002 - o nome e o do `subprocess.run`
            self.enviados.append(input)
            if isinstance(resposta, BaseException):
                raise resposta
            return resposta

        opcoes = argparse.Namespace(ambiente=ambiente, ssh="no", chave=Path("k"))
        return reposicao.repor(RAIZ, opcoes, ["nada"], correr)

    def test_diz_os_artigos_que_subiram(self) -> None:
        self.assertEqual(self.repor(feito("ruido\nkamba-reposicao:9|stg-cabo,stg-carregador\n")), ["stg-cabo", "stg-carregador"])
        self.assertEqual(self.repor(feito("kamba-reposicao:9|\n")), [])

    def test_sem_saber_que_ficou_reposto_recusa(self) -> None:
        for resposta in (feito(""), feito("kamba-reposicao:\n"), feito("kamba-reposicao:0|\n"), feito("kamba-reposicao:8|\n"),
                         feito("kamba-reposicao:9|\n", 1, "a base recusou"), feito("kamba-reposicao:9|\n" * 2),
                         subprocess.TimeoutExpired("ssh", 1)):
            with self.subTest(resposta=resposta), self.assertRaises(aplicar.Recusado):
                self.repor(resposta)

    def test_outro_ambiente_recusa_sem_mandar_nada(self) -> None:
        for ambiente in ("prod", "dev", ""):
            with self.subTest(ambiente=ambiente), self.assertRaises(aplicar.Recusado):
                self.repor(feito("kamba-reposicao:9|\n"), ambiente)
            self.assertEqual(self.enviados, [])

    def test_o_guiao_corre_e_diz_a_falha_da_base(self) -> None:
        """O texto mandado ao no, corrido aqui com um `kubectl` que e um programa pequeno."""
        config = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
        for programa, codigo, saida in (("import sys; assert 'offer_terms' in sys.stdin.read(); print('9|stg-cabo')", 0,
                                         "kamba-reposicao:9|stg-cabo\n"), ("import sys; sys.exit('ERROR:  porque\\ncommand terminated with exit code 3')", 1, "")):
            with self.subTest(codigo=codigo):
                texto = reposicao.guiao([sys.executable, "-c", programa], config)
                ast.parse(texto, feature_version=(3, 8))
                r = subprocess.run([sys.executable, "-"], input=texto, capture_output=True, text=True)
                self.assertEqual((r.returncode, r.stdout), (codigo, saida), r.stderr)
                self.assertEqual("porque" in r.stderr, codigo != 0, r.stderr)

    def test_so_a_loja_de_ensaio_e_os_artigos_dela(self) -> None:
        loja = ast.parse((RAIZ / "db" / "loja_staging.py").read_text(encoding="utf-8"))
        ditos = {no.targets[0].id: no.value for no in loja.body if isinstance(no, ast.Assign) and isinstance(no.targets[0], ast.Name)}
        self.assertEqual(ast.literal_eval(ditos["STOCK"]), reposicao.DISPONIVEL)
        self.assertEqual(ast.literal_eval(ditos["TENANT"]), jornada.TENANT)
        self.assertEqual(len(ast.literal_eval(ditos["OFERTAS"])), reposicao.ARTIGOS)
        self.assertEqual({sku.startswith(reposicao.PREFIXO) for sku, *_ in ast.literal_eval(ditos["OFERTAS"])}, {True})
        self.assertEqual(reposicao.SQL.count(f"tenant_id = '{jornada.TENANT}'"), 2)


if __name__ == "__main__":
    unittest.main()
