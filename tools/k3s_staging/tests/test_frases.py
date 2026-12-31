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
    def _medir(self, trocada: str = "", flag: str = "", saidas: tuple[str, ...] = ("cart:abrir:c1",), **respostas: str) -> list[tuple[str, bool]]:
        do_estado = {
            "nao quero esta cor": "Quer esvaziar o carrinho?",
            "mano, chama ai um kota de carne e osso": "Prefere falar com um colega da loja?",
            "quero comprar um carregador e um submarino": "Ainda não juntei tudo o que pediu. Carregador",
            **{k.replace("_", " "): v for k, v in respostas.items()},
        }
        emitidos: list[tuple[str, bool]] = []
        self.consultas: list[str] = []

        def exigir(rotulo: str, certo: bool, porque: str, **_: Any) -> None:
            emitidos.append((rotulo, certo))
            if not certo:
                raise Falhou(porque)

        def escrever(_cliente: Any, frase: str) -> dict[str, Any]:
            esperada = next((e for f, e, _ in espaco["FRASES"] if f == frase), None)
            if esperada is None:
                return {"id": "r", "texto": do_estado.get(frase, "Carregador"), "opcoes": {i: i for i in saidas}}
            nome = "fora_de_ambito" if frase == trocada else esperada
            return {"id": "r", "texto": espaco["RESPOSTAS"][nome][0]}

        espaco: dict[str, Any] = {
            "flag_do_pod": lambda _s, _n: flag, "um": lambda q: "900" if "q:demora" in q else "agora", "TENANT": "t", "Cliente": lambda: mock.Mock(escritas=["agora"]), "exigir": exigir, "escrever": escrever,
            "tocar": lambda _c, _r, _t: {"id": "r", "texto": "Carregador"},
            "emitir": lambda rotulo, certo, **_: emitidos.append((rotulo, certo)),
            "sql": lambda q: self.consultas.append(q) or [["classify", "ok", "7", "900", "20", "0.001", "800"]],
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
        self.assertEqual([r for r, _ in emitidos[-2:]], ["as frases todas", "o estado da conversa"])
        self.assertIn(("o estado da conversa por medir", True), emitidos)
        self.assertIn(("a demora", True), emitidos)

    def test_com_a_flag_um_carrinho_esvaziado_por_uma_frase_vaga_falha(self) -> None:
        """KAM-587."""
        self.assertEqual(self._medir(flag="ligada")[-1], ("o estado da conversa", True))
        vistas = sum("q:a-vista" in q for q in self.consultas)
        self.assertEqual(vistas, 5, "a Meta recusa o numero ficticio: cada pergunta da-se como entregue")
        self.assertEqual(self._medir(flag="ligada", ver_carrinho="O carrinho est\u00e1 vazio.")[-1], ("o estado da conversa", False))
        calado = self._medir(flag="ligada", quero_comprar_um_carregador_e_um_submarino="Carregador")
        self.assertEqual(calado[-1], ("o estado da conversa", False), "KAM-598")
        self.assertEqual(self._medir(flag="ligada", saidas=())[-1], ("o estado da conversa", False), "KAM-599")

    def test_uma_errada_falha_e_as_outras_medem_se_na_mesma(self) -> None:
        emitidos = self._medir("quero devolver")
        self.assertEqual(sum(r == "frase" for r, _ in emitidos), len(self._medir()) - 5)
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
