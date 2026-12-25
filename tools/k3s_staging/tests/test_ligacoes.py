"""KAM-494: a soma das ligacoes a base, sobre a arvore de verdade e sobre copias com um defeito de cada vez."""

from __future__ import annotations

import copy
import unittest
from pathlib import Path
from unittest import mock

from kamba_yaml import load_file
from k3s_staging import ligacoes

RAIZ = Path(__file__).resolve().parents[3]


class TestLigacoes(unittest.TestCase):
    def setUp(self):
        self.conta = copy.deepcopy(load_file(RAIZ / ligacoes.FICHEIRO))
        self.pods = {nome: ligacoes.pods(RAIZ, nome) for nome in ("staging", "prod")}

    def achados(self):
        return list(ligacoes.achados(RAIZ, self.conta, self.pods))

    def test_a_arvore_cabe_nos_dois_ambientes(self):
        self.assertEqual(set(self.pods), {"staging", "prod"})
        self.assertEqual(self.achados(), [])

    def test_conta_as_replicas_a_dobrar_quando_os_pods_se_sobrepoem(self):
        self.assertEqual(self.pods["prod"]["agr"], 4)
        self.assertEqual(self.pods["prod"]["com"], 2)
        self.assertEqual(self.pods["prod"]["pay"], 1)
        self.assertEqual(self.pods["prod"]["lembretes"], 1)
        self.assertNotIn("postgres", self.pods["prod"])
        self.assertNotIn("gwy", self.pods["prod"], "nao liga a base")
        self.assertIn("com-reembolsos", self.pods["staging"])

    def test_um_servico_que_ninguem_contou(self):
        self.pods["prod"]["novo"] = 1
        self.assertEqual(self.achados(), ["prod: o novo liga a base e nao esta no infra/ligacoes.yaml"])

    def test_mais_replicas_passam_a_soma(self):
        self.pods["prod"]["agr"] = 8
        [achado] = self.achados()
        self.assertRegex(achado, r"^prod: os servicos podem abrir \d+ ligacoes, e com a folga cabem 332$")

    def com(self, ficheiro, antes, depois):
        """A arvore com uma troca num ficheiro de codigo."""
        ler = Path.read_text

        def trocado(caminho, *a, **k):
            texto = ler(caminho, *a, **k)
            if caminho != RAIZ / ficheiro:
                return texto
            self.assertEqual(texto.count(antes), 1)
            return texto.replace(antes, depois)

        return mock.patch.object(Path, "read_text", trocado)

    def test_as_dezasseis_ligacoes_por_consumidor_de_antes_nao_cabiam(self):
        """O defeito de 2026-12-25, com o maximo da base que ela tinha."""
        self.conta["max_connections"] = 100
        with self.com("packages/core-ts/src/ligacoes_pg.ts", "LIGACOES_POR_CONSUMIDOR = 4;", "LIGACOES_POR_CONSUMIDOR = 16;"):
            self.assertGreater(
                ligacoes.soma(RAIZ, self.conta, self.pods["staging"]), 3 * ligacoes.tecto(self.conta),
            )

    def test_um_maximo_maior_no_codigo_passa_a_soma(self):
        """Muda-se num sitio so, e a soma ve-o: em Python tambem."""
        for ficheiro, antes, depois in (
            ("services/pay/src/server.ts", "const LIGACOES = 10;", "const LIGACOES = 60;"),
            ("libs/py-core/src/kamba_core/idx/processo.py", "ENTREGAS_AO_MESMO_TEMPO: Final = 4", "ENTREGAS_AO_MESMO_TEMPO: Final = 90"),
        ):
            with self.subTest(ficheiro=ficheiro), self.com(ficheiro, antes, depois):
                achados = self.achados()
                self.assertEqual(len(achados), 2)
                self.assertRegex(achados[0], "os servicos podem abrir")

    def test_um_maximo_que_ja_nao_esta_no_codigo(self):
        with self.com("services/pay/src/server.ts", "const LIGACOES = 10;", "const LIGACOES = lidas();"):
            with self.assertRaisesRegex(ValueError, "«const LIGACOES = #;» esta 0 vezes em services/pay"):
                self.achados()

    def test_um_consumidor_que_perde_o_maximo_leve(self):
        with self.com("services/worker-canal/src/entrada.ts", "    maximoDeLigacoes: LIGACOES_DE_UM_CONSUMIDOR_LEVE,\n", ""):
            [achado] = self.achados()
        self.assertIn("('services/worker-canal/src/entrada.ts', 'LIGACOES_POR_CONSUMIDOR')", achado)

    def test_uma_ligacao_nova_em_python(self):
        with self.com("libs/py-core/src/kamba_core/idx/__main__.py", "        ligacao = pg8000.dbapi.connect(",
                      "        outra = pg8000.dbapi.connect()\n        ligacao = pg8000.dbapi.connect("):
            self.assertEqual(
                self.achados(),
                ["libs/py-core/src/kamba_core/idx/__main__.py: abre ligacoes em 2 sitio(s), e o infra/ligacoes.yaml conta 1"],
            )

    def test_um_sitio_novo_que_abre_ligacoes(self):
        reais = ligacoes.aberturas(RAIZ)
        with mock.patch.object(ligacoes, "aberturas", return_value={**reais, "services/pay/src/server.ts": 4}):
            self.assertEqual(
                self.achados(),
                ["services/pay/src/server.ts: abre ligacoes em 4 sitio(s), e o infra/ligacoes.yaml conta 3"],
            )

    def test_a_base_que_arranca_com_outro_numero(self):
        self.conta["max_connections"] = 500
        self.assertEqual(
            self.achados(), [f"{a}: a base nao arranca com max_connections=500" for a in self.pods],
        )

    def test_um_servico_que_ja_nao_existe(self):
        self.conta["servicos"]["antigo"] = [{"nome": "x", "maximo": 1, "porque": "y"}]
        self.assertEqual(
            self.achados(), ["o antigo esta no infra/ligacoes.yaml e nao liga a base em nenhum ambiente"],
        )


if __name__ == "__main__":
    unittest.main()
