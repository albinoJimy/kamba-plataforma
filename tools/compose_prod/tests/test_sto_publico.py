"""O STO pela borda (KAM-255), sem Docker.

O que corre a imagem do servidor e das bordas esta no `ensaio_sto_publico.py`, ao lado.
Aqui:

- **a forma do pedido**: a expressao da borda, lida do Caddyfile, aceita o URL que a
  porta do STO assina para um objecto da classe `arte`, e recusa uma escrita, uma
  listagem, outra classe, um parametro a mais e um caminho estranho. A expressao e RE2
  no Caddy; esta forma le-se igual no `re`, menos o `$` antes de uma mudanca de linha no
  fim, que o `re` aceita e o RE2 nao (e o caminho de um pedido HTTP nao a tem);
- **nenhum URL assinado em `http` fora de `dev`**: em `prod` e em *staging* o endpoint
  publico nao tem omissao em `http`, e no cluster e a entrada, em `https`;
- **a rede `sto`**: interna, e so com a borda e o armazenamento, nos dois compose.
"""

from __future__ import annotations

import datetime
import re
import sys
import unittest
import uuid
from pathlib import Path

from compose_prod import lint
from compose_prod.tests import borda_staging as borda
from supply_chain import arvore_yaml

RAIZ = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RAIZ / "libs/py-core/src"))
from kamba_core.storage import sigv4  # noqa: E402

BORDAS = {
    "prod": RAIZ / "infra/compose/caddy/Caddyfile",
    "staging": RAIZ / "infra/compose/staging/Caddyfile",
    "k3s": RAIZ / "infra/k3s/staging/Caddyfile",
}
COMPOSES = {"prod": RAIZ / lint.PROD, "staging": RAIZ / lint.STAGING}
VARIAVEL = "KAMBA_STORAGE_ENDPOINT_PUBLICO"


def _expressao(texto: str) -> re.Pattern[str]:
    achado = re.search(r"\n\t\t\tvars_regexp \{http\.request\.orig_uri\} (\S+)\n\t\t\tnot header", texto)
    assert achado is not None
    return re.compile(achado[1])


def _assinado(chave: str, acesso: str = "K" * 20, endpoint: str = "https://sto.kamba.invalid") -> str:
    url = sigv4.presignar_get(
        url=f"{endpoint}/kamba-staging/{chave}",
        credenciais=sigv4.Credenciais(acesso, "s" * 40),
        regiao="staging",
        agora=datetime.datetime(2026, 12, 5, 10, 0, tzinfo=datetime.UTC),
        expira_s=300,
    )
    return url.removeprefix(endpoint)


def _chave(classe: str = "arte") -> str:
    return f"t/{uuid.uuid4()}/{classe}/2026/12/{uuid.uuid4()}"


class TestFormaDoPedido(unittest.TestCase):
    def setUp(self) -> None:
        self.expressoes = {n: _expressao(c.read_text(encoding="utf-8")) for n, c in BORDAS.items()}

    def test_as_tres_bordas_tem_a_mesma_expressao_e_a_do_leitor(self):
        self.assertEqual({e.pattern for e in self.expressoes.values()}, {borda.STO_URI})

    def test_o_url_que_a_porta_assina_passa(self):
        # O par gerado no no (`token_urlsafe`) e um par de cofre com caracteres que se codificam.
        for acesso in ("K" * 20, "Ab-_9" * 8, "chave+com/barra="):
            url = _assinado(_chave(), acesso)
            for nome, expressao in self.expressoes.items():
                with self.subTest(nome, acesso=acesso):
                    self.assertIsNotNone(expressao.search(url), url)

    def test_o_que_nao_e_um_url_de_leitura_de_uma_arte_fica_na_borda(self):
        url = _assinado(_chave())
        caminho, _, consulta = url.partition("?")
        tenant = caminho.split("/")[3]
        recusados = {
            "outra classe": _assinado(_chave("media_imagem")),
            "a classe a meio": _assinado(f"t/{uuid.uuid4()}/arte_x/2026/12/{uuid.uuid4()}"),
            "sem consulta": caminho,
            "sem assinatura": url.rpartition("&")[0],
            "um parametro a mais no fim": url + "&response-content-type=text%2Fhtml",
            "um parametro a mais no inicio": f"{caminho}?acl&{consulta}",
            "a consulta por outra ordem": f"{caminho}?{'&'.join(sorted(consulta.split('&'), reverse=True))}",
            "outros cabecalhos assinados": url.replace("X-Amz-SignedHeaders=host", "X-Amz-SignedHeaders=host%3Brange"),
            "o bucket": f"/kamba-staging?{consulta}",
            "a raiz": f"/?{consulta}",
            "o prefixo do tenant": f"/kamba-staging/t/{tenant}/?{consulta}",
            "o prefixo da classe": f"/kamba-staging/t/{tenant}/arte/2026/12/?{consulta}",
            "um segmento a mais": caminho + "/x?" + consulta,
            "uma barra a mais": caminho.replace("/t/", "//t/") + "?" + consulta,
            "um ponto-ponto": caminho.replace("/arte/", "/arte/../arte/") + "?" + consulta,
            "maiusculas no uuid": caminho.upper().replace("/KAMBA-STAGING/T/", "/kamba-staging/t/").replace("/ARTE/", "/arte/") + "?" + consulta,
            "a consola": "/ui/index.html",
            "o estado do servidor": "/cluster/status",
        }
        for nome, caminho_recusado in recusados.items():
            for borda_, expressao in self.expressoes.items():
                with self.subTest(nome, borda=borda_):
                    self.assertIsNone(expressao.search(caminho_recusado), caminho_recusado)


class TestNenhumHttpForaDeDev(unittest.TestCase):
    def test_os_compose_de_prod_e_de_staging_nao_tem_omissao(self):
        for nome, caminho in COMPOSES.items():
            texto = caminho.read_text(encoding="utf-8")
            with self.subTest(nome):
                self.assertEqual(re.findall(rf"{VARIAVEL}: (.*)", texto), [f"${{{VARIAVEL}:-}}"])
                self.assertNotRegex(texto, rf"{VARIAVEL}[^\n]*http:")

    def test_no_cluster_e_a_entrada_em_https(self):
        configuracao = (RAIZ / "infra/k3s/staging/configuracao.yaml").read_text(encoding="utf-8")
        self.assertIn(f"\n  {VARIAVEL}: entrada\n", configuracao)
        self.assertNotRegex(configuracao, rf"{VARIAVEL}[^\n]*http:")
        guiao = (RAIZ / "tools/k3s_staging/valores.py").read_text(encoding="utf-8")
        self.assertIn('return "https://" + nome if nome else ""', guiao)


class TestARedeSto(unittest.TestCase):
    def test_interna_e_so_com_a_borda_e_o_armazenamento(self):
        for nome, caminho in COMPOSES.items():
            documento = arvore_yaml.ler(caminho.read_text(encoding="utf-8"))
            topo = documento.mapa(documento.raiz)
            redes = documento.mapa(documento.resolver(topo["networks"]))
            corpo = documento.mapa(documento.resolver(redes["sto"]))
            servicos = documento.mapa(topo["services"])
            membros = {
                s for s, no in servicos.items()
                if "networks" in documento.mapa(no)
                and "sto" in documento.itens(documento.mapa(no)["networks"])
            }
            with self.subTest(nome):
                self.assertEqual(documento.resolver(corpo["internal"]).texto(), "true")
                self.assertEqual(membros, set(lint.SO_NA_STO))


if __name__ == "__main__":
    unittest.main()
