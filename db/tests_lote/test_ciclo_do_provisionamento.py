"""De um registo aprovado a uma loja, contra a base e pelo processo verdadeiro (KAM-530, KAM-537).

O ensaio e o `packages/core-ts/tests_bd/ciclo_do_provisionamento.bd.test.ts`. Corre num modulo seu, e o nome conta: vem
antes do `test_lote.py`, com a base ainda sem casos aprovados de outros ensaios.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

from tests.base import ComBase

from . import node

OBRIGATORIOS = (
    "um registo aprovado sem evento dá uma loja com tudo, pára em aguarda_es, e repetir não faz nada",
    "a loja nasce com uma conta para receber, vazia e uma só, e sem sinal de mudança de conta",
    "uma loja que já abriu, ou que a saga não criou, fica como está",
    "dois processos ao mesmo tempo e duas lojas dão uma de cada, sem misturar nada",
    "um caso que outro processo tem não se toca, e um que ele já acabou não se repete",
    "um processo morto entre o efeito e o registo dele não duplica nada, em cada passo",
    "um passo que falha espera, à terceira abre um caso com o passo e a causa, e uma pessoa repete-o",
    "desfazer apaga a chave, a conta e os segredos de uma loja a meio, e não toca na outra",
    "uma loja que falha antes de existir abre caso; repetida nasce, e desfeita não deixa nada",
    "uma loja rejeitada depois de aprovada desfaz-se, e o recurso ganho volta a criá-la",
    "a parar, a volta em curso acaba e não começa outro caso; e uma recusa ao desfazer diz a causa",
    "uma loja com canal, ou já aberta, nunca se cria nem se desfaz",
    "desligado ou sem configuração não cria nada nem gasta tentativas, e conta quem espera",
    "o processo de produção morto a criar a conta, e dois a seguir, dão uma loja; com o canal, sai um tenant.provisioned",
    "sem uma das configurações o processo diz qual falta, arranca, e não começa loja nenhuma",
)


class TestCicloDoProvisionamento(ComBase):
    def test_o_ensaio_passa_e_correu_inteiro(self) -> None:
        with tempfile.TemporaryDirectory(prefix="kamba-provisionamento-") as pasta:
            r = node.correr(
                ["--test", "--test-reporter=tap", "--test-reporter-destination=stdout",
                 "tests_bd/ciclo_do_provisionamento.bd.test.ts"],
                Path(pasta) / "provisionamento.tap",
            )
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-6000:])
        for nome in OBRIGATORIOS:
            with self.subTest(teste=nome):
                self.assertRegex(r.stdout, rf"(?m)^\s*ok \d+ - KAM-(?:530|537|595): {re.escape(nome)}$")
