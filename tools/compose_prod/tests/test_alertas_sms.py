"""Os alertas por SMS sao de `staging`, e so de `staging` (KAM-527).

`staging` tem o seu `alertmanager.yml` porque um `webhook_configs` nao se desliga por variavel. Duas arvores escritas
a mao afastam-se: aqui a de `staging` e a de `prod` com um notificador, e mais nada. O mesmo ensaio impede que a de
`prod` ganhe um: ligar la o SMS e ordem do fundador.
"""

from __future__ import annotations

import copy
import unittest
from pathlib import Path

from kamba_yaml import load_file

COMPOSE = Path(__file__).resolve().parents[3] / "infra" / "compose"
AVISO = [{"url": "http://alertas-sms:3017/alerta", "send_resolved": True}]


class OsAlertasPorSms(unittest.TestCase):
    def setUp(self) -> None:
        self.prod = load_file(COMPOSE / "alertmanager" / "alertmanager.yml")
        self.staging = load_file(COMPOSE / "staging" / "alertmanager.yml")

    def test_a_arvore_de_staging_e_a_de_prod_com_um_notificador_no_p1(self) -> None:
        esperada = copy.deepcopy(self.prod)
        p1 = [r for r in esperada["receivers"] if r["name"] == "primario-p1"]
        self.assertEqual(len(p1), 1)
        p1[0]["webhook_configs"] = AVISO
        self.assertEqual(self.staging, esperada)

    def test_em_prod_ninguem_e_avisado(self) -> None:
        self.assertEqual([set(r) for r in self.prod["receivers"]], [{"name"}] * 3)
        self.assertNotIn("alertas-sms", load_file(COMPOSE / "docker-compose.prod.yml")["services"])

    def test_cada_ambiente_monta_a_sua(self) -> None:
        def montada(ficheiro: str) -> list[str]:
            volumes = load_file(COMPOSE / ficheiro)["services"]["alertmanager"]["volumes"]
            return [str(v).split(":")[0] for v in volumes if "alertmanager.yml" in str(v)]

        self.assertEqual(montada("docker-compose.staging.yml"), ["./staging/alertmanager.yml"])
        self.assertEqual(montada("docker-compose.prod.yml"), ["./alertmanager/alertmanager.yml"])


if __name__ == "__main__":
    unittest.main()
