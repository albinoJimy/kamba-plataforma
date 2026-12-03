"""O funil da evidencia e o ensaio sobre a evidencia arquivada (KAM-281, criterio 7).

**O canario monta-se em execucao.** Um numero da serie ficticia 999 escrito como literal
mudava o inventario de numeros do *gate* 7, que conta cada ocorrencia na arvore; montado
aqui, o detector e exercitado e a arvore nao ganha nenhum. E o mesmo argumento do
`gate_fase0` (KAM-108).
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from compra_real import evidencia

RAIZ = Path(__file__).resolve().parents[3]


def canario() -> str:
    """Nove algarismos da serie ficticia 999, montados aqui."""
    return "9" * 3 + "".join(str(d) for d in (1, 2, 3, 4, 5, 6))


def com_separadores() -> str:
    numero = canario()
    return " ".join((numero[:3], numero[3:6], numero[6:]))


LIMPO = {
    "corrida": 1,
    "desde": "2026-12-02T13:08:00.123456Z",
    "order_id": "0190c0de-0000-7000-8000-000000000001",
    "primeira_resposta_s": 4.215,
    "razoes": ["todos os criterios"],
    "auditoria": {"order.transition": 3},
}


class TestCanario(unittest.TestCase):
    """O detector morde. Sem isto, um varrimento que devolvesse sempre vazio passava."""

    def test_o_canario_tem_a_forma_de_um_movel(self):
        self.assertEqual(len(canario()), 9)
        self.assertTrue(canario().startswith("999"))

    def test_num_valor(self):
        self.assertTrue(evidencia.achados_em(LIMPO | {"nota": f"ligar a {canario()}"}))

    def test_com_separadores(self):
        self.assertTrue(evidencia.achados_em(LIMPO | {"nota": com_separadores()}))

    def test_numa_chave(self):
        self.assertTrue(evidencia.achados_em(LIMPO | {"auditoria": {canario(): 1}}))

    def test_como_inteiro(self):
        self.assertTrue(evidencia.achados_em(LIMPO | {"contactos": int(canario())}))

    def test_com_indicativo(self):
        self.assertTrue(evidencia.achados_em(LIMPO | {"nota": "+244" + canario()}))

    def test_agrupado_de_outras_formas(self):
        n = canario()
        formas = (
            " ".join((n[:3], n[3:5], n[5:7], n[7:])),  # 3-2-2-2
            n[:5] + " " + n[5:],
            n[:6] + "." + n[6:],
            "+244 " + n[:3] + "-" + n[3:],
        )
        for forma in formas:
            with self.subTest(forma=len(forma)):
                self.assertTrue(evidencia.achados_em({"nota": forma}))
                self.assertTrue(evidencia.achados_no_texto(f"| 1 | {forma} |"))

    def test_o_achado_nao_leva_o_valor(self):
        achados = " ".join(evidencia.achados_em({"nota": canario()}))
        self.assertNotIn(canario(), achados)


class TestLimpo(unittest.TestCase):
    def test_carimbos_uuids_e_segundos_passam(self):
        self.assertEqual(evidencia.achados_em(LIMPO), [])

    def test_sete_digitos_soltos_recusam(self):
        self.assertTrue(evidencia.achados_em({"ref": "ab1234567"}))
        self.assertTrue(evidencia.achados_em({"nota": "o contacto e ab_123_4567, como disse"}))

    def test_datas_versoes_e_o_commit_passam(self):
        self.assertEqual(evidencia.achados_no_texto("| 1.58 | 2026-12-02 13:08 UTC | 93 revisoes |"), [])
        self.assertEqual(evidencia.achados_em({"commit": "0123456789abcdef0123456789abcdef01234567"}), [])

    def test_um_uuid_e_uma_lista_de_tickets_numa_frase_passam(self):
        razao = f"cobranca {LIMPO['order_id']}: `provider_indisponivel` (KAM-277, 9A; KAM-289)"
        self.assertEqual(evidencia.achados_em({"razoes": [razao]}), [])


class TestGravar(unittest.TestCase):
    def test_recusa_antes_de_abrir_o_ficheiro(self):
        with tempfile.TemporaryDirectory() as pasta:
            destino = Path(pasta) / "corrida-1.json"
            with self.assertRaises(evidencia.EvidenciaRecusada) as erro:
                evidencia.gravar(LIMPO | {"nota": canario()}, destino)
            self.assertFalse(destino.exists())
            self.assertNotIn(canario(), str(erro.exception))

    def test_grava_o_limpo_com_lf(self):
        with tempfile.TemporaryDirectory() as pasta:
            destino = evidencia.gravar(LIMPO, Path(pasta) / "x" / "corrida-1.json")
            self.assertNotIn(b"\r\n", destino.read_bytes())
            self.assertEqual(evidencia.ler(destino), LIMPO)


#: A evidencia arquivada deste ticket, e o guiao. O que corre no CI, para sempre.
ARQUIVADA = (
    "docs/evidencia/KAM-281.md",
    "docs/runbooks/compra-real-staging.md",
)


class TestEvidenciaArquivada(unittest.TestCase):
    """O ensaio do bloco: procura padroes de telefone na evidencia arquivada."""

    def arquivados(self) -> list[Path]:
        caminhos = [RAIZ / c for c in ARQUIVADA]
        caminhos += sorted((RAIZ / "docs" / "evidencia").glob("KAM-281*.json"))
        return caminhos

    def test_os_ficheiros_existem(self):
        for caminho in self.arquivados():
            self.assertTrue(caminho.is_file(), caminho)

    def test_nenhum_dado_pessoal(self):
        self.assertEqual(evidencia.varrer_ficheiros(self.arquivados()), [])

    def test_o_varrimento_morde_num_ficheiro(self):
        with tempfile.TemporaryDirectory() as pasta:
            md = Path(pasta) / "KAM-281.md"
            md.write_text(f"| 1 | {com_separadores()} |\n", encoding="utf-8")
            js = Path(pasta) / "KAM-281-campanha.json"
            js.write_text(json.dumps({"contactos": int(canario())}), encoding="utf-8")
            self.assertTrue(evidencia.varrer_ficheiros([md]))
            self.assertTrue(evidencia.varrer_ficheiros([js]))


if __name__ == "__main__":
    unittest.main()
