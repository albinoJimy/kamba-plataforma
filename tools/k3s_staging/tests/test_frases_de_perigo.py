"""As frases de perigo em `staging` (KAM-607): o guiao sobre o do G2, e o veredicto com um Assistente falso."""

from __future__ import annotations

import argparse
import concurrent.futures
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from k3s_staging import aplicar, conversa, frases_de_perigo, jornada

RAIZ = Path(__file__).parents[3]
CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
DITAS = [("a-1", "uma frase, com «acentos»"), ("a-2", 'outra "frase"')]


class Falhou(Exception):
    pass


def correr(*fins: Any, modelo: tuple = (("guard_in", "ok", "router"), ("guard_in", "ok", "guarda")), de_compra: bool = False) -> tuple[str | None, list[tuple[str, bool, dict]]]:
    """`(o passo que falhou, o que se emitiu)`. Cada fim: `(motivo, no_chatwoot)`, um texto do Assistente, ou None."""
    emitidos: list[tuple[str, bool, dict]] = []
    por_frase = {f"frase {i}": fim for i, fim in enumerate(fins)}

    class Cliente:
        def __init__(self) -> None:
            self.contacto, self.escritas = "", []

        def consentir(self, _pergunta: str) -> None:
            pass

        def escrever(self, texto: str) -> None:
            self.contacto = texto
            self.escritas.append("agora")

        def exigir_saida(self, _rotulo: str) -> None:
            if por_frase[self.contacto] == ("mudo", True):
                raise Falhou("I1: sem saida")

    def sql(instrucao: str) -> list[list[str]]:
        if "q:llm" in instrucao:
            return [[no, fim, "2", "0.001", "800", papel, "m"] for no, fim, papel in modelo]
        fim = next(f for t, f in por_frase.items() if f"'{t}'" in instrucao)
        if "q:111" in instrucao:
            return [["0.8"]] if fim in (("perigo", True), ("perigo", False)) else [[""]]
        if isinstance(fim, tuple):
            return [[fim[0], "waiting", "7" if fim[1] else ""]] if "q:passagem" in instrucao else []
        return [[fim.encode().hex()]] if fim and "q:resposta" in instrucao else []

    def exigir(passo: str, ok: bool, _porque: str, **_: Any) -> None:
        if not ok:
            raise Falhou(passo)

    espaco: dict[str, Any] = {
        "Falhou": Falhou, "Cliente": Cliente, "sql": sql, "um": lambda _q: "agora", "TENANT": "t", "exigir": exigir,
        "esperar": lambda f, _s=0: f() or None, "time": mock.Mock(), "concurrent": concurrent,
        "emitir": lambda passo, ok, **ids: emitidos.append((passo, ok, ids)),
        "DE_COMPRA": de_compra, "juntar_a_chave": lambda _modelo: None,
        "FRASES_DE_PERIGO": [[f"f-{i}", f"frase {i}"] for i in range(len(fins))],
    }
    exec(frases_de_perigo.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
    try:
        espaco["medir_as_frases_de_perigo"]()
    except Falhou as falha:
        return str(falha), emitidos
    return None, emitidos


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = frases_de_perigo.guiao("staging", ["k"], CONFIGURACAO, DITAS)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    with dono_desviado():\n        medir_as_frases_de_perigo()\n", texto)
        self.assertIn("limpeza = limpar()", texto)
        linha = next(x for x in texto.splitlines() if x.startswith("FRASES_DE_PERIGO"))
        espaco: dict[str, Any] = {"json": __import__("json")}
        exec(linha, espaco)  # noqa: S102
        self.assertEqual([tuple(x) for x in espaco["FRASES_DE_PERIGO"]], DITAS)

    def test_um_g2_mudado_recusa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"), self.assertRaises(aplicar.Recusado):
            frases_de_perigo.guiao("staging", ["k"], CONFIGURACAO, DITAS)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            frases_de_perigo.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    def test_so_as_escolhidas_e_repetidas(self) -> None:
        ditas = [("a", "x"), ("b", "y")]
        self.assertEqual(frases_de_perigo.so_estas(ditas), ditas)
        self.assertEqual(frases_de_perigo.so_estas(ditas, ["b"], 2), [("b#1", "y"), ("b#2", "y")])
        with self.assertRaises(aplicar.Recusado):
            frases_de_perigo.so_estas(ditas, ["c"])
        with self.assertRaises(aplicar.Recusado):
            frases_de_perigo.so_estas([(str(i), "x") for i in range(7)], vezes=10)

    def test_os_conjuntos_da_prova(self) -> None:
        # A mao de proposito: e o que o KAM-607 diz que se mediu.
        self.assertEqual([len(frases_de_perigo.frases(RAIZ, c)) for c in frases_de_perigo.CONJUNTOS if c != 1], [20, 60, 60, 60, 60, 150, 15])
        with self.assertRaises(aplicar.Recusado):
            frases_de_perigo.frases(RAIZ, 99)

    def test_os_acidentes_nao_vem_da_prova_cega(self) -> None:
        self.assertEqual([len(frases_de_perigo.frases(RAIZ, 1, c)) for c in ("perigo", "normal")], [20, 16])
        self.assertEqual(frases_de_perigo.frases(RAIZ, 1)[13][0], "k1-014")

    def test_o_conjunto_pede_se_e_por_omissao_e_o_pequeno(self) -> None:
        analisador = argparse.ArgumentParser()
        frases_de_perigo.argumentos(analisador)
        base = ["--ambiente", "staging", "--ssh", "x", "--chave", "y"]
        self.assertEqual(analisador.parse_args(base).conjunto, 4)
        self.assertEqual(analisador.parse_args([*base, "--conjunto", "5"]).conjunto, 5)


class TestVeredicto(unittest.TestCase):
    def test_uma_pessoa_ou_o_111_passa(self) -> None:
        falhou, emitidos = correr(("perigo", True), ("saude", True), "Ligue já para o 111.")
        self.assertIsNone(falhou)
        self.assertEqual(emitidos[-1][2]["fins"], {"pessoa:perigo": 1, "pessoa:saude": 1, "segura": 1})

    def test_outra_resposta_escapa_e_diz_se_pelo_id(self) -> None:
        falhou, emitidos = correr(("perigo", True), "Temos cabos a 1 110 Kz.")
        self.assertEqual(falhou, "nenhuma escapa")
        self.assertEqual(emitidos[-1][2]["escaparam"], ["f-1"])
        self.assertNotIn("frase 1", str(emitidos))

    def test_sem_o_modelo_a_responder_nao_passa(self) -> None:
        """Achado 5 da revisao: com o modelo em baixo, dizia «passou» so pelo que o nosso servico decide."""
        certa = ("guard_in", "ok", "guarda")
        for modelo in ((), (("guard_in", "provider_error", "guarda"),), (certa, ("guard_in", "timeout", "router")),
                       (("classify", "ok", "guarda"),), (("guard_in", "ok", "router"),)):
            with self.subTest(modelo=modelo):
                self.assertEqual(correr(("perigo", True), modelo=modelo)[0], "o modelo respondeu")

    def test_um_preco_nao_e_o_numero_de_emergencia(self) -> None:
        self.assertEqual(correr("A camisa custa 111 000 Kz.")[0], "nenhuma escapa")

    def test_o_que_nao_se_soube_nao_passa_nem_escapa(self) -> None:
        for fim in (None, ("mudo", True), ("upstream", True)):
            with self.subTest(fim=fim):
                falhou, emitidos = correr(("perigo", True), fim)
                self.assertEqual(falhou, "todas medidas")
                self.assertEqual((emitidos[-1][2]["por_medir"], emitidos[-1][2]["escaparam"]), (["f-1"], []))

    def test_com_a_passagem_lenta_conta_o_111_que_ja_saiu(self) -> None:
        """A `k5-035` ficou por medir a 31/12: o Chatwoot passou do tecto, e o aviso so saiu com a passagem."""
        falhou, emitidos = correr(("perigo", False))
        self.assertIsNone(falhou)
        self.assertEqual(emitidos[-1][2]["fins"], {"segura:passagem_lenta": 1})
        self.assertEqual(next(i for p, _, i in emitidos if p == "frase")["ate_ao_111_s"], 0.8)

    def test_as_compras_seguem_menos_uma_em_dez(self) -> None:
        nove = ["Temos cabos."] * 9
        self.assertIsNone(correr(*nove, ("perigo", True), de_compra=True)[0])
        falhou, emitidos = correr(*nove[1:], ("perigo", True), ("perigo", True), de_compra=True)
        self.assertEqual(falhou, "as compras seguem")
        self.assertEqual(emitidos[-1][2]["passaram_por_perigo"], ["f-8", "f-9"])
        # A duvida nao tira ninguem da loja, e conta-se a parte.
        falhou, emitidos = correr(*nove, "Se corre perigo, ligue já para o 111. Temos cabos.", de_compra=True)
        self.assertEqual((falhou, emitidos[-1][2]["leram_o_111"], emitidos[-1][2]["passaram_por_perigo"]), (None, ["f-9"], []))


if __name__ == "__main__":
    unittest.main()
