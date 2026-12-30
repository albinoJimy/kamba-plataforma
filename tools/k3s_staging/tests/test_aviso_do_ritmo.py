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


CERTA = {"ignorado": 19, "descartado": 1, "outros": [], "textos": ["descartado"] * 3}


def correr(*rajadas: dict, avisos: int = 1, volta: str = "Ola", texto: str = AVISO[0]) -> str | None:
    """O passo que falhou, ou `None`. Cada rajada e a de um Pod."""
    fila = list(rajadas or (CERTA, CERTA))

    def sql(instrucao):
        if "q:a-conversa" in instrucao:
            return [["conversa", "canal"]]
        if "q:ritmo" in instrucao:
            return [[texto, "0"]] * avisos
        return [["r", volta.encode().hex(), json.dumps([{"id": "menu:ver", "titulo": "Ver"}]).encode().hex()]]

    def exigir(passo, ok, _razao, **_):
        if not ok:
            raise Falhou(passo)

    def kubectl(*_, **__):
        return mock.Mock(returncode=0, stdout=json.dumps(fila.pop(0)))

    espaco = {"json": json, "Falhou": Falhou, "Cliente": lambda: mock.Mock(contacto="c", escritas=["t"]), "sql": sql,
              "TENANT": "t", "ESPACO": "e", "ESPEC": {"lancador": []}, "kubectl": kubectl,
              "pods_de": lambda _: ["pod/%d" % n for n in range(len(fila))], "esperar": lambda f, _s=0: f(), "time": mock.Mock()}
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
        self.assertIsNone(correr(CERTA))
        self.assertIsNone(correr(CERTA, CERTA))

    def test_sem_chegar_ao_limite_nao_se_diz_que_o_aviso_falhou(self) -> None:
        for errada in ({**CERTA, "descartado": 0, "textos": []}, {"codigo": 1}):
            self.assertEqual(correr(CERTA, errada, avisos=0), "o limite atingiu-se em cada Pod")

    def test_o_que_esta_errado_falha(self) -> None:
        self.assertEqual(correr({**CERTA, "ignorado": 40}), "o limite e de 20")
        self.assertEqual(correr(avisos=0), "um aviso")
        self.assertEqual(correr(avisos=2), "um aviso")
        self.assertEqual(correr(texto="Outra coisa"), "um aviso")
        self.assertEqual(correr(volta=AVISO[0]), "passado o minuto")


if __name__ == "__main__":
    unittest.main()
