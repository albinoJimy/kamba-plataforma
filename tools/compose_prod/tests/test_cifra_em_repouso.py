"""Os ficheiros nao ficam em claro no disco por uma chave que faltou (KAM-566).

Sem a chave, o SeaweedFS recusa cada escrita que peca cifra; com a chave escrita no compose, ela deixava de ser segredo.
Os dois compose exigem-na do cofre, e so o servidor de armazenamento a recebe.
"""

from __future__ import annotations

import unittest
from pathlib import Path

from compose_prod import lint
from supply_chain.arvore_yaml import No

RAIZ = Path(__file__).resolve().parents[3]
CHAVE = "KAMBA_SECRET_STORAGE_SSE_KEK"


def _valores(no: No) -> list[tuple[str, str]]:
    """As folhas de um bloco do compose, com o nome de cada uma."""
    return [(no.chave, no.valor), *(folha for filho in no.filhos for folha in _valores(filho))]


class ACifraEmRepouso(unittest.TestCase):
    def test_a_chave_vem_do_cofre_e_e_obrigatoria(self) -> None:
        dados = lint.ler(RAIZ)
        for ambiente, compose in (("prod", dados.prod), ("staging", dados.staging)):
            quem = {
                (servico, nome, valor.split(":?")[0])
                for servico, (bloco, _) in compose.servicos.items()
                for nome, valor in _valores(bloco)
                if CHAVE in valor
            }
            with self.subTest(ambiente):
                self.assertEqual(quem, {("seaweedfs", "WEED_S3_SSE_KEK", "${" + CHAVE)})


if __name__ == "__main__":
    unittest.main()
