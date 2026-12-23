"""O servico de pagamentos em `prod`, sem nenhum meio de pagamento activo (KAM-428).

Substitui o `test_pay_fora_de_prod.py` (KAM-288, criterio 7), que se dizia valido «so ate
ao PR que puser o servico em `prod`, com a autorizacao do fundador». A autorizacao e a de
2026-12-23, e cobre preparar o servico **sem o ligar**. Aqui prende-se a segunda metade.

O `services/pay/src/config.ts` tambem recusa arrancar com o ProxyPay ligado fora de
`staging`, e ensaia-se la. Isto e a outra trava: o que o ficheiro de `prod` diz.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from compose_prod import lint

RAIZ = Path(__file__).resolve().parents[3]
BORDA = RAIZ / "infra/compose/caddy/Caddyfile"

#: O que o ambiente do `pay` pode ter em `prod`. Lista fechada: uma chave de facilitador,
#: um endereco dele ou a conformidade aqui sao ligar o servico, e isso e ordem do fundador.
PERMITIDAS = {
    "NODE_ENV", "HOST", "PORT", "KAMBA_ENV", "KAMBA_COMMIT_SHA", "KAMBA_DATA_CLASS",
    "KAMBA_PAY_PROXYPAY_ENABLED", "KAMBA_PAY_DB_URL", "KAMBA_PAY_HOOKS_DB_URL", "KAMBA_QUEUE_URL",
}


def ligacoes(ambiente: dict[str, str], allowlist: set[str], borda: str) -> list[str]:
    """O que, em `prod`, ligava ou ajudava a ligar um meio de pagamento."""
    achados = [f"variavel {v}" for v in sorted(set(ambiente) - PERMITIDAS)]
    if ambiente.get("KAMBA_PAY_PROXYPAY_ENABLED") != "false":
        achados.append("ProxyPay sem o `false` escrito")
    achados += [f"saida {f}" for f in sorted(allowlist) if "proxypay" in f or "appypay" in f]
    if re.search(r"(?m)^\s*(?!#).*(?:/hooks/pay|\bpay:3030)", borda):
        achados.append("borda")
    return achados


class TestPayEmProd(unittest.TestCase):
    def setUp(self) -> None:
        self.dados = lint.ler(RAIZ)
        _, chaves = self.dados.prod.servicos["pay"]
        self.ambiente = lint._ambiente(self.dados.prod, chaves)
        self.borda = BORDA.read_text(encoding="utf-8")

    def test_esta_em_prod_e_nenhum_meio_esta_ligado(self) -> None:
        self.assertEqual(self.dados.manifesto["pay"].estado, "presente")
        self.assertEqual(ligacoes(self.ambiente, self.dados.allowlist, self.borda), [])

    def test_canario_de_cada_forma_de_o_ligar(self) -> None:
        nada = (self.ambiente, self.dados.allowlist, self.borda)
        casos = {
            "variavel KAMBA_SECRET_PROXYPAY_API_KEY": (
                self.ambiente | {"KAMBA_SECRET_PROXYPAY_API_KEY": "${X:-}"}, *nada[1:]),
            "variavel KAMBA_PAY_CONFORMIDADE": (self.ambiente | {"KAMBA_PAY_CONFORMIDADE": ""}, *nada[1:]),
            "ProxyPay sem o `false` escrito": (
                self.ambiente | {"KAMBA_PAY_PROXYPAY_ENABLED": "${KAMBA_PAY_PROXYPAY_ENABLED:-false}"}, *nada[1:]),
            "saida api.sandbox.proxypay.co.ao": (
                nada[0], nada[1] | {"api.sandbox.proxypay.co.ao"}, nada[2]),
            "borda": (*nada[:2], self.borda + "\n\t\thandle /hooks/pay/* {\n"),
        }
        for esperado, caso in casos.items():
            with self.subTest(esperado):
                self.assertEqual(ligacoes(*caso), [esperado])

    def test_a_sandbox_declarada_nao_conta_para_prod(self) -> None:
        self.assertNotIn("pay", self.dados.declarados)


if __name__ == "__main__":
    unittest.main()
