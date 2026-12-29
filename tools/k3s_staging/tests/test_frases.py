"""As frases em `staging` (KAM-583): o guiao sobre o do G2 e o veredicto, com um no falso."""

from __future__ import annotations

import time
import unittest
from typing import Any
from unittest import mock

from k3s_staging import aplicar, conversa, frases, jornada

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class Falhou(Exception):
    pass


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = frases.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_as_frases()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                frases.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            frases.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class TestVeredicto(unittest.TestCase):
    def _medir(self, trocada: str = "") -> list[tuple[str, bool]]:
        emitidos: list[tuple[str, bool]] = []

        def exigir(rotulo: str, certo: bool, porque: str, **_: Any) -> None:
            emitidos.append((rotulo, certo))
            if not certo:
                raise Falhou(porque)

        def escrever(_cliente: Any, frase: str) -> dict[str, Any]:
            esperada = next(e for f, e, _ in espaco["FRASES"] if f == frase)
            nome = "fora_de_ambito" if frase == trocada else esperada
            return {"id": "r", "texto": espaco["RESPOSTAS"][nome][0]}

        espaco: dict[str, Any] = {
            "um": lambda _q: "agora", "TENANT": "t", "Cliente": mock.Mock, "exigir": exigir, "escrever": escrever,
            "emitir": lambda rotulo, certo, **_: emitidos.append((rotulo, certo)),
            "sql": lambda _q: [["classify", "ok", "7", "900", "20", "0.001", "800"]],
            "time": mock.Mock(sleep=lambda _s: None, time=time.time),
        }
        exec(compile(frases.MEDICAO, "<medicao>", "exec"), espaco)  # noqa: S102 — o guiao e do repositorio
        try:
            espaco["medir_as_frases"]()
        except Falhou:
            pass
        return emitidos

    def test_todas_certas_passa(self) -> None:
        emitidos = self._medir()
        self.assertTrue(all(certo for _, certo in emitidos))
        self.assertEqual(emitidos[-1][0], "as frases todas")

    def test_uma_errada_falha_e_as_outras_medem_se_na_mesma(self) -> None:
        emitidos = self._medir("quero devolver")
        self.assertEqual(sum(r == "frase" for r, _ in emitidos), len(self._medir()) - 2)
        self.assertEqual(emitidos[-1], ("as frases todas", False))

    def test_cada_marca_e_de_um_texto_do_assistente(self) -> None:
        espaco: dict[str, Any] = {}
        exec(compile(frases.MEDICAO, "<medicao>", "exec"), espaco)  # noqa: S102
        fonte = (aplicar.Path(__file__).parents[3] / "canon" / "textos-ao-cliente.yaml").read_text(encoding="utf-8")
        for marcas in espaco["RESPOSTAS"].values():
            for marca in marcas:
                self.assertIn(marca, fonte)


if __name__ == "__main__":
    unittest.main()
