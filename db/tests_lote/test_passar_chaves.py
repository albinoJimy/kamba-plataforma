"""Trocar as chaves de cifra da base duas vezes seguidas sem perder nada (KAM-577).

O ensaio e o `packages/core-ts/tests_bd/passar_chaves.bd.test.ts`, com o comando e os papeis verdadeiros.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from tests.base import ComBase

from . import node

OBRIGATORIOS = (
    "duas trocas seguidas de cada chave não perdem nada, e no fim a chave antiga não faz falta",
    "sem passar, a segunda troca deixa tudo ilegível, e o comando conta-o e não lhe toca",
    "cortada a meio, retoma onde ficou",
    "um contacto apagado a meio fica apagado, e um telefone gravado a meio fica o novo",
    "duas trocas da chave de pesquisa: cada contacto continua a ser encontrado, só com a chave nova",
    "duas trocas da chave do registo: o dono continua a entrar e o NIF repetido continua a ver-se, só com a nova",
    "a pesquisa que não se pode refazer conta-se, não se toca, e a chave antiga não sai",
    "dois registos vivos com o mesmo NIF, um de cada chave: o segundo fica por passar e o resto passa",
    "uma pesquisa mudada a meio fica a nova, e uma passagem cortada não deixa a loja a meio",
    "uma loja por aprovar também passa: a lista não é só a das lojas que já nasceram",
    "com o papel errado recusa, em vez de ler zero e dizer que acabou",
    "quem passa o registo só mexe na loja do contexto",
    "o comando: a lista das lojas sai de um processo e entra no outro, e nenhum valor aparece",
)


class TestPassarChaves(ComBase):
    def test_o_ensaio_passa_e_correu_inteiro(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kamba-passar-chaves-") as pasta:
            r = node.correr(
                ["--test", "--test-reporter=tap", "--test-reporter-destination=stdout", "tests_bd/passar_chaves.bd.test.ts"],
                Path(pasta) / "passar_chaves.tap",
            )
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-6000:])
        for nome in OBRIGATORIOS:
            with self.subTest(teste=nome):
                self.assertRegex(r.stdout, rf"(?m)^\s*ok \d+ - {re.escape(nome)}$")
