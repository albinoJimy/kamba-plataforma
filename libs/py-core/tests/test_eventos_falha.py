"""O codigo da ultima falha (KAM-456). Sem base: os erros sao os do `pg8000`, por nome."""

from __future__ import annotations

import unittest

from kamba_core.eventos.falha import codigo_da_falha, colunas_da_falha

TELEFONE = "923456789"
InterfaceError = type("InterfaceError", (Exception,), {"__module__": "pg8000.exceptions"})
DatabaseError = type("DatabaseError", (Exception,), {"__module__": "pg8000.exceptions"})


class TestCodigoDaFalha(unittest.TestCase):
    def test_a_ligacao_que_caiu_e_a_base_indisponivel(self) -> None:
        self.assertEqual(codigo_da_falha(InterfaceError("network error")), "base_indisponivel")

    def test_o_sqlstate_separa_a_base_em_baixo_da_base_que_recusa(self) -> None:
        for estado, codigo in {
            "08006": "base_indisponivel",
            "53300": "base_indisponivel",
            "57P01": "base_indisponivel",
            "40P01": "base_indisponivel",
            "55P03": "base_indisponivel",
            "55006": "base_recusou",
            "58030": "base_indisponivel",
            "23505": "base_recusou",
            "42501": "base_recusou",
        }.items():
            with self.subTest(estado=estado):
                erro = DatabaseError({"C": estado, "M": f"telefone {TELEFONE}"})
                self.assertEqual(codigo_da_falha(erro), codigo)
        self.assertEqual(codigo_da_falha(DatabaseError("sem campos")), "base_recusou")

    def test_um_nome_igual_de_outra_biblioteca_nao_e_da_base(self) -> None:
        alheio = type("InterfaceError", (Exception,), {"__module__": "outra"})
        self.assertEqual(codigo_da_falha(alheio()), "desconhecido:InterfaceError")

    def test_a_causa_embrulhada_encontra_se(self) -> None:
        fora = RuntimeError("fora")
        fora.__cause__ = InterfaceError("network error")
        self.assertEqual(codigo_da_falha(fora), "base_indisponivel")

    def test_a_classe_e_a_da_origem(self) -> None:
        fora = RuntimeError("a resposta nao ficou gravada")
        fora.__cause__ = KeyError("texto")
        self.assertEqual(codigo_da_falha(fora), "desconhecido:KeyError")

    def test_uma_cadeia_em_ciclo_acaba(self) -> None:
        a, b = RuntimeError("a"), ValueError("b")
        a.__cause__, b.__cause__ = b, a
        self.assertEqual(codigo_da_falha(a), "desconhecido:ValueError")

    def test_o_desconhecido_leva_a_classe_e_nunca_a_mensagem(self) -> None:
        self.assertEqual(codigo_da_falha(ValueError(TELEFONE)), "desconhecido:ValueError")

    def test_uma_classe_com_nome_que_nao_e_de_classe_cai(self) -> None:
        for nome in (f"Erro{TELEFONE}", "com espacos", "É", "A" * 65):
            with self.subTest(nome=nome):
                self.assertEqual(codigo_da_falha(type(nome, (Exception,), {})()), "desconhecido")

    def test_um_codigo_declarado_fora_da_lista_nao_passa(self) -> None:
        erro = RuntimeError()
        erro.codigo_da_falha = f"tel_{TELEFONE}"  # type: ignore[attr-defined]
        self.assertEqual(codigo_da_falha(erro), "desconhecido:RuntimeError")

    def test_a_classe_vai_para_a_coluna_dela(self) -> None:
        for falha, colunas in (
            ("desconhecido:ValueError", ("desconhecido", "ValueError")),
            ("sem_conversa", ("sem_conversa", None)),
            (None, (None, None)),
        ):
            with self.subTest(falha=falha):
                self.assertEqual(colunas_da_falha(falha), colunas)


if __name__ == "__main__":
    unittest.main()
