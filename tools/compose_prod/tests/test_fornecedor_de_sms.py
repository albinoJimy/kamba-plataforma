"""O fornecedor de SMS escolhido em `staging` e o mesmo nos tres servicos, e a saida de cada um esta aberta (KAM-609).

Trocar de fornecedor muda o `fornecedores.json`, o `x-sms` e as listas de saida. Esquecida uma lista, o `proxy-saida`
recusa o pedido e nenhum SMS sai: aqui ve-se antes de instalar. Vale tambem para uma saida que ficou do fornecedor antigo.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from compose_prod import lint
from kamba_yaml import load_file

RAIZ = Path(__file__).resolve().parents[3]
SAIDAS = {
    "onboarding-web": "services/onboarding-web/egress.yaml",
    "onboarding-lote": "infra/egress/onboarding-lote.yaml",
    "alertas-sms": "infra/egress/alertas-sms.yaml",
}


def destinos(caminho: str) -> set[str]:
    return {d["fqdn"] for d in load_file(RAIZ / caminho)["destinos"]}


class OFornecedorDeSms(unittest.TestCase):
    def setUp(self) -> None:
        self.perfis = json.loads((RAIZ / "packages/core-ts/src/sms/fornecedores.json").read_text(encoding="utf-8"))
        self.hosts = {nome: urlsplit(p["url"]).hostname for nome, p in self.perfis.items()}
        ficheiro = lint.ler(RAIZ).staging
        self.escolhas = {
            nome: valor for nome in ficheiro.servicos
            if (valor := lint._ambiente(ficheiro, ficheiro.servicos[nome][1]).get("KAMBA_SMS_PROVIDER")) is not None
        }

    def test_os_tres_servicos_tem_o_mesmo_e_ele_existe(self) -> None:
        self.assertEqual(set(self.escolhas), set(SAIDAS))
        (escolhido,) = set(self.escolhas.values())
        self.assertIn(escolhido, self.perfis)

    def test_a_saida_esta_aberta_para_o_escolhido_e_para_mais_nenhum(self) -> None:
        (escolhido,) = set(self.escolhas.values())
        for caminho in (*SAIDAS.values(), "infra/k3s/staging/saidas.yaml"):
            with self.subTest(caminho):
                self.assertEqual(destinos(caminho) & set(self.hosts.values()), {self.hosts[escolhido]})

    def test_o_nome_de_um_fornecedor_so_esta_nos_dados(self) -> None:
        """Um `if` com o nome dele voltava a prender o codigo a um fornecedor."""
        fontes = [*(RAIZ / "packages/core-ts/src").rglob("*.ts"), *(RAIZ / "services/onboarding-web/src").rglob("*.ts"),
                  *(RAIZ / "tools/k3s_staging").glob("*.py")]
        nomes = re.compile("|".join(rf"""["'`]{re.escape(x)}["'`]|{re.escape(h)}""" for x, h in self.hosts.items()))
        self.assertGreater(len(fontes), 100)
        com = [f.relative_to(RAIZ).as_posix() for f in fontes if nomes.search(f.read_text(encoding="utf-8"))]
        self.assertEqual(com, [])


if __name__ == "__main__":
    unittest.main()
