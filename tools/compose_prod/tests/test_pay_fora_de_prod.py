"""O servico de pagamentos fica fora de `prod` (KAM-288, criterio 7).

Duas coisas, e as duas tem de valer:

1. o `pay` **nao esta** no compose de `prod`, nem no manifesto do conjunto
   reduzido como `presente`;
2. se alguem o puser la sem passar pelo manifesto, o `compose_prod` recusa-o
   como servico nao declarado — o mesmo `conjunto-servico-nao-declarado` que o
   canario prova com um servico inventado, aqui com o nome que importa.

**Deixa de valer so no PR que puser o servico em `prod`**, com a autorizacao do
fundador (ADR-L013, linha (m)); e esse PR que tira este ficheiro, e di-lo.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from compose_prod import canario, lint

RAIZ = Path(__file__).resolve().parents[3]
SERVICO = "pay"


class TestPayForaDeProd(unittest.TestCase):
    def test_o_pay_nao_esta_no_compose_nem_no_manifesto(self) -> None:
        dados = lint.ler(RAIZ)
        self.assertNotIn(SERVICO, dados.prod.servicos)
        manifestado = dados.manifesto.get(SERVICO)
        self.assertTrue(manifestado is None or manifestado.estado != "presente")
        texto = (RAIZ / lint.PROD).read_text(encoding="utf-8")
        for marca in ("services/pay", "KAMBA_PAY_DB_URL", "KAMBA_PAY_HOOKS_DB_URL"):
            with self.subTest(marca=marca):
                self.assertNotIn(marca, texto)

    def test_posto_em_prod_sem_manifesto_e_recusado(self) -> None:
        with tempfile.TemporaryDirectory(prefix="compose-prod-pay-") as pasta:
            destino = Path(pasta)
            canario._copiar(RAIZ, destino)
            copia = canario.Copia(destino)
            copia.trocar(lint.PROD, r"^services:$", "services:" + canario._servico(SERVICO))
            achados, _ = lint.varrer(destino)
        recusas = [a for a in achados if a.regra == "conjunto-servico-nao-declarado"]
        self.assertEqual(len(recusas), 1, [str(a) for a in achados])
        self.assertIn(f"`{SERVICO}`", str(recusas[0]))


if __name__ == "__main__":
    unittest.main()
