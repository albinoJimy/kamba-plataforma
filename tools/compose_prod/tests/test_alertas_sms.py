"""Os alertas por SMS sao de `staging`, e so de `staging` (KAM-527).

`staging` tem o seu `alertmanager.yml` porque um `webhook_configs` nao se desliga por variavel. Duas arvores escritas
a mao afastam-se: aqui a de `staging` e a de `prod` com um notificador e sem o `ingress_parado` a mandar, e mais nada. O mesmo ensaio impede que a de
`prod` ganhe um: ligar la o SMS e ordem do fundador.
"""

from __future__ import annotations

import copy
import unittest
from pathlib import Path

from compose_prod import lint
from kamba_yaml import load_file

RAIZ = Path(__file__).resolve().parents[3]
COMPOSE = RAIZ / "infra" / "compose"
AVISO = [{"url": "http://alertas-sms:3017/alerta", "send_resolved": True}]


class OsAlertasPorSms(unittest.TestCase):
    def setUp(self) -> None:
        self.prod = load_file(COMPOSE / "alertmanager" / "alertmanager.yml")
        self.staging = load_file(COMPOSE / "staging" / "alertmanager.yml")

    def test_a_arvore_de_staging_e_a_de_prod_menos_o_que_se_diz(self) -> None:
        esperada = copy.deepcopy(self.prod)
        p1 = [r for r in esperada["receivers"] if r["name"] == "primario-p1"]
        self.assertEqual(len(p1), 1)
        p1[0]["webhook_configs"] = AVISO
        # Numa loja de teste parada, o `ingress_parado` nao e avaria: nao da SMS nem inibe os outros.
        parado = 'alertname="ingress_parado"'
        esperada["route"]["routes"].insert(0, {"matchers": [parado], "receiver": "registo-p3"})
        self.assertEqual([r["source_matchers"] for r in esperada.pop("inhibit_rules")], [[parado]])
        self.assertEqual(self.staging, esperada)

    def test_em_prod_ninguem_e_avisado(self) -> None:
        self.assertEqual([set(r) for r in self.prod["receivers"]], [{"name"}] * 3)
        self.assertNotIn("alertas-sms", lint.ler(RAIZ).prod.servicos)

    def test_cada_ambiente_monta_a_sua(self) -> None:
        dados = lint.ler(RAIZ)
        for ficheiro, esperada in ((dados.staging, "./staging/alertmanager.yml"), (dados.prod, "./alertmanager/alertmanager.yml")):
            with self.subTest(esperada):
                volumes = lint._lista(ficheiro, ficheiro.servicos["alertmanager"][1], "volumes")
                self.assertEqual([v.split(":")[0] for v in volumes if "alertmanager.yml" in v], [esperada])


if __name__ == "__main__":
    unittest.main()
