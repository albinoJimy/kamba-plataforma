"""Os alertas por SMS: iguais em `staging` e em `prod`, onde o envio esta desligado (KAM-527, KAM-592).

Duas arvores escritas a mao afastam-se: aqui a de `staging` e a de `prod` sem o `ingress_parado` a mandar, e mais nada.
O mesmo ensaio impede que em `prod` o SMS se ligue por engano: e ordem do fundador.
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
        # Numa loja de teste parada, o `ingress_parado` nao e avaria: nao da SMS nem inibe os outros.
        parado = 'alertname="ingress_parado"'
        esperada["route"]["routes"].insert(0, {"matchers": [parado], "receiver": "registo-p3"})
        self.assertEqual([r["source_matchers"] for r in esperada.pop("inhibit_rules")], [[parado]])
        self.assertEqual(self.staging, esperada)

    def test_em_prod_os_p1_chegam_ao_servico_e_o_envio_esta_desligado(self) -> None:
        self.assertEqual({r["name"]: r.get("webhook_configs") for r in self.prod["receivers"]},
                         {"primario-p1": AVISO, "primario-p2": None, "registo-p3": None})
        ficheiro = lint.ler(RAIZ).prod
        ambiente = lint._ambiente(ficheiro, ficheiro.servicos["alertas-sms"][1])
        self.assertEqual(ambiente["KAMBA_SMS_ENVIO"], "desligado")
        # A saida para a Kassala continua fechada em `prod`: abri-la faz parte de ligar.
        (destino,) = load_file(RAIZ / "infra/egress/alertas-sms.yaml")["destinos"]
        self.assertEqual(destino["so_em"], "staging")
        self.assertNotIn(destino["fqdn"], (RAIZ / "infra/compose/envoy/envoy.yaml").read_text(encoding="utf-8"))

    def test_cada_ambiente_monta_a_sua(self) -> None:
        dados = lint.ler(RAIZ)
        for ficheiro, esperada in ((dados.staging, "./staging/alertmanager.yml"), (dados.prod, "./alertmanager/alertmanager.yml")):
            with self.subTest(esperada):
                volumes = lint._lista(ficheiro, ficheiro.servicos["alertmanager"][1], "volumes")
                self.assertEqual([v.split(":")[0] for v in volumes if "alertmanager.yml" in v], [esperada])


if __name__ == "__main__":
    unittest.main()
