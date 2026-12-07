"""Nenhuma entrada do `NO_PROXY` tira do proxy um destino declarado (KAM-076).

Medido a 2026-12-06 em `staging`: o servico `com` estava no `NO_PROXY` da ancora `*saida`.
O Python (urllib, httpx, aiohttp) e o undici leem cada entrada como sufixo de dominio, e o
`com` tirava do proxy todo o `*.com`. O `litellm` e o `worker-canal-consumidor` iam
directo a `api.anthropic.com` e a `graph.facebook.com`, e o resolvedor do cluster, que so
resolve pela lista, devolvia `ENOTFOUND`. A loja recebia e nao respondia.

O oraculo e o `proxy_bypass_environment` da biblioteca padrao, e nao uma copia da regra:
o que se pergunta e o que o Python dos servicos faz com o valor.
"""

from __future__ import annotations

import re
import unittest
import urllib.request
from pathlib import Path

from compose_prod import lint

RAIZ = Path(__file__).resolve().parents[3]
COMPOSES = ("infra/compose/docker-compose.staging.yml", "infra/compose/docker-compose.prod.yml")
MANIFESTOS = "infra/k3s/staging/manifestos"

_DO_COMPOSE = re.compile(r"^\s*NO_PROXY:\s*\"?([^\"\n]+?)\"?\s*$", re.M)
_DO_MANIFESTO = re.compile(r"-\s*name:\s*\"NO_PROXY\"\s*\n\s*value:\s*\"([^\"]*)\"")


def valores() -> dict[str, list[str]]:
    """Cada `NO_PROXY` da arvore, por ficheiro: os dois compose e os manifestos gerados."""
    achados: dict[str, list[str]] = {}
    for relativo in COMPOSES:
        achados[relativo] = _DO_COMPOSE.findall((RAIZ / relativo).read_text(encoding="utf-8"))
    for caminho in sorted((RAIZ / MANIFESTOS).glob("*.yaml")):
        encontrados = _DO_MANIFESTO.findall(caminho.read_text(encoding="utf-8"))
        if encontrados:
            achados[caminho.relative_to(RAIZ).as_posix()] = encontrados
    return achados


def destinos() -> set[str]:
    """Os destinos declarados por cada servico e a allowlist do proxy de saida."""
    declarados, allowlist = lint._ler_saidas(RAIZ)
    return set().union(*declarados.values()) | allowlist


def engolidos(valor: str, fqdns: set[str]) -> list[str]:
    """Os destinos que este `NO_PROXY` tira do proxy, pelo Python que os servicos correm."""
    return sorted(f for f in fqdns if urllib.request.proxy_bypass_environment(f, {"no": valor}))


class TestNoProxy(unittest.TestCase):
    def test_ha_o_que_medir(self):
        """Um verde sobre nada nao prova nada: os dois compose e os manifestos dao valores."""
        achados = valores()
        for relativo in COMPOSES:
            self.assertTrue(achados.get(relativo), relativo)
        self.assertGreaterEqual(sum(1 for r in achados if r.startswith(MANIFESTOS)), 5, sorted(achados))
        self.assertLessEqual({"api.anthropic.com", "graph.facebook.com"}, destinos())

    def test_nenhum_no_proxy_tira_do_proxy_um_destino_declarado(self):
        fqdns = destinos()
        for relativo, lista in valores().items():
            for valor in lista:
                with self.subTest(ficheiro=relativo):
                    self.assertEqual(engolidos(valor, fqdns), [], valor)

    def test_canario_o_com_de_volta(self):
        """O valor de antes da correccao: o `com` engole a Graph e o LLM."""
        valor = valores()[COMPOSES[0]][0].replace(",agr,", ",agr,com,")
        self.assertIn(",com,", valor)
        self.assertLessEqual({"api.anthropic.com", "graph.facebook.com"}, set(engolidos(valor, destinos())))

    def test_canario_uma_entrada_interna_continua_a_passar(self):
        """O controlo: os nomes internos ficam fora do proxy, e nao engolem destino nenhum."""
        valor = valores()[COMPOSES[0]][0]
        for interno in ("postgres", "litellm", "agr", "proxy-tls", "x.internal"):
            self.assertTrue(urllib.request.proxy_bypass_environment(interno, {"no": valor}), interno)


if __name__ == "__main__":
    unittest.main()
