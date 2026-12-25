"""Os avisos das compras de ensaio nao chegam ao dono verdadeiro (KAM-493): o papel vai a um ficticio, e volta sempre."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from k3s_staging import jornada

RAIZ = Path(__file__).resolve().parents[3]
AQUI = Path(jornada.__file__).parent
#: As medicoes que nao desviam por inteiro, e porque.
NAO_DESVIAM = {
    "avisos_ao_dono": "poe o seu proprio ficticio no lugar do dono",
    "segunda_pessoa": "o aviso do registo tem de chegar ao WhatsApp: desvia so a compra",
    "numerario": "com `--telefone` o dono e o verdadeiro; sem ele, desvia",
    "conversa": "nao compra",
    "dados_do_cliente": "nao compra",
    "definicoes": "mede o dono verdadeiro da loja, e nao compra",
    "dias_marcados": "nao compra",
    "instalacao": "nada se confirma",
    "lembretes": "marcacoes, e nao encomendas",
    "passagem_falhada": "nao compra",
}


class Falhou(Exception):
    pass


class Base:
    """A loja, com o papel e os avisos. `morre` e a instrucao em que o processo cai."""

    def __init__(self, dono: str = "verdadeiro", confirmadores: int = 1, por_chegar: int = 0) -> None:
        self.dono, self.confirmadores, self.faltam = dono, confirmadores, por_chegar
        self.calados = 0
        self.passagens: list[str] = []
        self.parte = ""

    def sql(self, texto: str) -> list[list[str]]:
        rotulo = re.search(r"/\*q:(\w+)\*/", texto).group(1)
        if rotulo == self.parte:
            raise Falhou(f"a base recusou {rotulo}")
        if rotulo == "confirmador":
            return [["verdadeiro"]] * self.confirmadores
        if rotulo == "papel":
            return [[self.dono]]
        if rotulo == "passar":
            self.dono = re.search(r"owner_contact_id = '(\w+)'", texto).group(1)
            self.passagens.append(self.dono)
        elif rotulo == "calar_o_dono":
            assert self.dono == "ficticio", "calou depois de devolver o papel: um aviso pelo meio saia"
            self.calados += 1
        elif rotulo == "por_chegar":
            return [[str(self.faltam)]]
        elif rotulo == "relogio":
            return [["2026-12-25 10:00:00+00"]]
        return []

    def espaco(self) -> dict:
        base = self

        class Cliente:
            contacto = "ficticio"

            def consentir(self, _texto: str) -> None:
                if base.parte == "consentir":
                    raise Falhou("sem resposta")

        self.emitidos: dict[str, bool] = {}
        espaco = {"TENANT": "t", "Falhou": Falhou, "Cliente": Cliente, "sql": self.sql,
                  "um": lambda t: (self.sql(t) or [[""]])[0][0], "esperar": lambda c, *_: c(),
                  "emitir": lambda passo, ok, **_: self.emitidos.__setitem__(passo, bool(ok))}
        exec(jornada.A_REPOR + jornada.DESVIO, espaco)  # noqa: S102 - o guiao e nosso
        return espaco


class TestDesvio(unittest.TestCase):
    def test_durante_a_compra_o_dono_e_o_ficticio_e_depois_volta(self) -> None:
        base = Base()
        espaco = base.espaco()
        with espaco["dono_desviado"]():
            self.assertEqual(base.dono, "ficticio")
        self.assertEqual((base.dono, base.calados, espaco["POR_REPOR"]), ("verdadeiro", 1, []))
        self.assertTrue(base.emitidos["o dono verdadeiro reposto"])

    def test_volta_quando_a_medicao_falha_ou_e_interrompida(self) -> None:
        for erro in (Falhou, KeyboardInterrupt, BrokenPipeError):
            with self.subTest(erro=erro.__name__):
                base = Base()
                espaco = base.espaco()
                with self.assertRaises(erro), espaco["dono_desviado"]():
                    raise erro("a meio")
                self.assertEqual(base.dono, "verdadeiro")

    def test_volta_quando_os_avisos_nao_se_calam_e_o_lote_sabe(self) -> None:
        base = Base()
        espaco = base.espaco()
        with self.assertRaises(Falhou), espaco["dono_desviado"]():
            base.parte = "calar_o_dono"
        self.assertEqual((base.dono, espaco["POR_REPOR"]), ("verdadeiro", ["Falhou"]))

    def test_um_aviso_por_chegar_reprova(self) -> None:
        base = Base(por_chegar=2)
        with self.assertRaisesRegex(Falhou, "2 aviso"), base.espaco()["dono_desviado"]():
            pass
        self.assertEqual(base.dono, "verdadeiro")

    def test_sem_ficticio_nao_se_mexe_no_dono(self) -> None:
        base = Base()
        espaco = base.espaco()
        base.parte = "consentir"
        with self.assertRaises(Falhou), espaco["dono_desviado"]():
            self.fail("mediu")
        self.assertEqual((base.dono, base.passagens), ("verdadeiro", []))

    def test_o_papel_deixado_por_um_processo_que_morreu_volta_antes_de_medir(self) -> None:
        base = Base(dono="morto")
        with base.espaco()["dono_desviado"]():
            pass
        self.assertEqual(base.passagens, ["verdadeiro", "ficticio", "verdadeiro"])
        self.assertTrue(base.emitidos["o papel de dono estava desviado"])

    def test_sem_um_so_dono_que_confirme_recusa_sem_mexer(self) -> None:
        for quantos in (0, 2):
            with self.subTest(confirmadores=quantos):
                base = Base(confirmadores=quantos)
                with self.assertRaisesRegex(Falhou, "a quem o devolver"), base.espaco()["dono_desviado"]():
                    self.fail("mediu")
                self.assertEqual(base.passagens, [])

    def test_os_tipos_sao_os_do_agr(self) -> None:
        agr = (RAIZ / "services/agr/src/kamba_agr/eventos/handlers.py").read_text(encoding="utf-8")
        espaco = Base().espaco()
        lidos = re.search(r"^TIPOS_PARA_O_DONO: Final = \((.+)\)$", agr, re.M).group(1)
        self.assertEqual(tuple(re.findall(r'"([\w.]+)"', lidos)), espaco["AVISAM_O_DONO"])

    def test_cada_medicao_desvia_ou_diz_porque_nao(self) -> None:
        medicoes = {f.stem: f.read_text(encoding="utf-8") for f in AQUI.glob("*.py") if "LACO_DO_G2, " in f.read_text(encoding="utf-8")}
        self.assertGreater(len(medicoes), 20)
        inteiras = {n for n, t in medicoes.items() if re.search(r'LACO_DO_G2, "    with dono_desviado\(\):', t)}
        self.assertEqual(set(medicoes) - inteiras, set(NAO_DESVIAM))
        for nome in ("segunda_pessoa", "numerario"):
            self.assertIn("with dono_desviado():", medicoes[nome])


if __name__ == "__main__":
    unittest.main()
