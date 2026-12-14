"""A invariante I4 do cliente (KAM-346, E1), gerada do codigo do AGR.

**Nenhum id de idempotencia deriva de um contador mutavel do *checkpoint* sem
semente estavel.** Os contadores vem do `contadores_ast.py`, que le a fonte; a
lista nao se escreve a mao. Um contador novo num id entra sozinho nas duas
afirmacoes abaixo.
"""

from __future__ import annotations

import unittest

from apoio import invocacao_crua
from contadores_ast import contadores_de_ids, escritas_sem_semente
from kamba_agr.contexto import ler_invocacao
from kamba_agr.estado import ConversaState, estado_inicial

#: Um no com o defeito do KAM-333, para o canario: o leitor tem de o ver.
_CANARIO = '''
import hashlib
def _id(estado):
    return hashlib.sha256(f"{estado['thread_id']}:{estado.get('x_seq') or 0}".encode()).hexdigest()
def no(estado):
    return {"x_seq": int(estado.get("x_seq") or 0) + 1}
'''


class TestI4ContadoresDosIds(unittest.TestCase):
    def test_o_leitor_encontra_os_contadores_e_morde_o_canario(self) -> None:
        # Sem isto, um leitor que nao encontra nada passava as duas afirmacoes
        # abaixo em vazio.
        self.assertLessEqual({"turn_seq", "handoff_seq"}, contadores_de_ids())
        self.assertEqual(contadores_de_ids([("canario.py", _CANARIO)]), {"x_seq"})
        self.assertEqual(
            escritas_sem_semente({"x_seq"}, [("canario.py", _CANARIO)]),
            ["canario.py:6 x_seq"],
        )

    def test_nenhum_contador_de_id_nasce_no_estado_inicial(self) -> None:
        # O defeito do `turn_seq` (KAM-114) e do `handoff_seq` (KAM-333): o
        # `estado_inicial` corre em cada turno e sobrescreve o *checkpoint*.
        estado = estado_inicial(ler_invocacao(invocacao_crua()))
        for chave in sorted(contadores_de_ids()):
            with self.subTest(chave=chave):
                self.assertNotIn(chave, estado)
                self.assertIn(chave, ConversaState.__annotations__)

    @unittest.expectedFailure
    def test_nenhum_contador_de_id_recomeca_numa_constante(self) -> None:
        # DEFEITO (KAM-346, aberto): o `handoff_seq` recomeca em 0
        # (`verticais/vendedor/nos.py`, `_handoff_id` e as duas escritas
        # `int(estado.get("handoff_seq") or 0) + 1`). Depois de a retencao apagar
        # o *checkpoint*, o primeiro pedido de humano da conversa volta a
        # `sha256(thread_id:0)` e colide com a passagem antiga no `ON CONFLICT
        # (handoff_id) DO NOTHING` do HND — a degradacao de staging de
        # 2026-12-14. O `turn_seq` tem semente (`primeiro_ordinal`, KAM-291).
        # A correccao espera pela decisao do fundador; quando entrar, este
        # ensaio passa e o `expectedFailure` parte a suite: tira-o.
        self.assertEqual(escritas_sem_semente(contadores_de_ids()), [])


if __name__ == "__main__":
    unittest.main()
