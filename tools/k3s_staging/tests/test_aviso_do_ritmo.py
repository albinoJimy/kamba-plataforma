"""O aviso do ritmo em `staging` (KAM-603): o guiao sobre o do G2, e o veredicto com um Assistente falso."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from k3s_staging import aplicar, aviso_do_ritmo, carrinho, conversa, jornada

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}
AVISO = ["Recebi muitas mensagens seguidas. Espere um minuto e escreva outra vez.", "0"]


class Falhou(Exception):
    pass


def correr(*, sai_as: int = 41, repete: bool = False, volta: str = "Ola", texto: str = AVISO[0]) -> str | None:
    """O passo que falhou, ou `None`. O AGR falso avisa a mensagem `sai_as`."""
    cliente = mock.Mock(contacto="c", escritas=[])
    cliente.escrever.side_effect = lambda _texto: cliente.escritas.append("t")

    def sql(instrucao):
        if "q:ritmo" not in instrucao:
            return [["r", volta.encode().hex(), json.dumps([{"id": "menu:ver", "titulo": "Ver"}]).encode().hex()]]
        escritas = len(cliente.escritas)
        quantos = 0 if escritas < sai_as else 1 + (repete and escritas >= sai_as + 10)
        return [[texto, "0"]] * quantos

    def exigir(passo, ok, _razao, **_):
        if not ok:
            raise Falhou(passo)

    espaco = {"json": json, "Falhou": Falhou, "Cliente": lambda: cliente, "sql": sql, "TENANT": "t",
              "esperar": lambda f, _s=0: f(), "time": mock.Mock()}
    exec("import concurrent.futures\n" + carrinho.MEDICAO + aviso_do_ritmo.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
    espaco["exigir"] = exigir
    try:
        espaco["medir_o_aviso_do_ritmo"]()
    except Falhou as falha:
        return str(falha)
    return None


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = aviso_do_ritmo.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_o_aviso_do_ritmo()\n", texto)
        self.assertIn("limpeza = limpar()", texto)

    def test_um_g2_mudado_recusa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"), self.assertRaises(aplicar.Recusado):
            aviso_do_ritmo.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            aviso_do_ritmo.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class TestMedicao(unittest.TestCase):
    def test_certo_passa_com_uma_e_com_duas_replicas(self) -> None:
        self.assertIsNone(correr(sai_as=21))
        self.assertIsNone(correr(sai_as=41))

    def test_o_que_esta_errado_falha(self) -> None:
        self.assertEqual(correr(sai_as=10_000), "o aviso")
        self.assertEqual(correr(texto="Outra coisa"), "o aviso")
        self.assertEqual(correr(repete=True), "nao se repete")
        self.assertEqual(correr(volta=AVISO[0]), "passado o minuto")


if __name__ == "__main__":
    unittest.main()
