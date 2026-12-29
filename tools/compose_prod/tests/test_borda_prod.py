"""A borda de `prod` (KAM-285): a forma de *staging*, sem o `pay`.

Le-se com o mesmo leitor da borda de *staging* (`borda_staging.py`), que levanta com
qualquer forma que nao conhece. O que precisa da imagem a correr esta no
`ensaio_borda_prod.py`, ao lado.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from compose_prod.tests import arranque_staging as arranque
from compose_prod.tests import borda_staging as borda
from supply_chain import arvore_yaml

RAIZ = Path(__file__).resolve().parents[3]
PROD = (RAIZ / "infra/compose/caddy/Caddyfile").read_text(encoding="utf-8")
STAGING = (RAIZ / "infra/compose/staging/Caddyfile").read_text(encoding="utf-8")
COMPOSE = (RAIZ / "infra/compose/docker-compose.prod.yml").read_text(encoding="utf-8")

#: O que `prod` serve pela borda: o `pay` nao tem rota (KAM-428).
DE_PROD = ("gwy", "onboarding-web")
FORA = {s: dict(borda.FORA_DA_BORDA[s]) for s in DE_PROD}
#: KAM-557: sem o `gwy-canais` e sem a app da Meta, a pagina de ligar o numero nao se monta em `prod`.
FORA["onboarding-web"] |= dict.fromkeys(borda.DO_GUIA, "ninguem corre o `gwy-canais` em `prod` (KAM-102)")
URI = "\t\t\trequest>uri regexp \\?.*$ ?\n"
REFERER = "\t\t\trequest>headers>Referer delete\n"
LOCATION = "\t\t\tresp_headers>Location regexp \\?.*$ ?\n"


def _desacordos(texto: str, fora=FORA, rotas: dict | None = None) -> list[str]:
    rotas = {s: borda.rotas_de(borda.PASTAS[s]) for s in DE_PROD} if rotas is None else rotas
    return borda.desacordos(texto, fora, rotas)


def _mal_classificadas(texto: str) -> list[str]:
    """Os caminhos que a expressao da recusa, lida do Caddyfile, classifica mal.

    A expressao e RE2 no Caddy; a desta forma le-se igual no `re` (o `caddy adapt`
    da a mesma cadeia, com `\\\\` a ser a barra invertida).
    """
    expressao = re.search(r"@forma_estranha vars_regexp \{http\.request\.orig_uri\} (\S+)", texto)
    padrao = re.compile(expressao[1])
    simples = list(borda.FORMAS_SIMPLES) + [p.replace("*", "x") + "?c=a.b/c" for _, p, _ in borda.regras(PROD)]
    return [f for f in borda.FORMAS_ESTRANHAS if not padrao.search(f)] + [s for s in simples if padrao.search(s)]


def _servicos() -> dict:
    documento = arvore_yaml.ler(COMPOSE)
    return documento.mapa(documento.mapa(documento.raiz)["services"])


def _de_staging() -> list:
    """A borda de *staging* sem o que so la existe: o `pay`, a privacidade (KAM-310)
    e a pagina que liga o numero (KAM-557)."""
    return [
        r for r in borda.regras(STAGING)
        if r[2] not in ("pay", "privacidade")
        and not (r[2] == "onboarding-web" and r[1] in borda.DO_GUIA)
    ]


class TestFormaDoCaminho(unittest.TestCase):
    """So um caminho na forma simples se encaminha, e a recusa vem antes de qualquer rota."""

    def test_a_recusa_vem_primeiro(self):
        borda.regras(PROD)  # levanta sem a recusa, ou com ela fora do primeiro lugar

    def test_a_recusa_casa_as_formas_e_deixa_as_simples(self):
        self.assertEqual(_mal_classificadas(PROD), [])

    def test_canario_do_comportamento(self):
        """Cada peca da expressao tem um caso que a mede, e nao so o texto."""
        mutacoes = {
            "sem a caixa": ("(?i)^", "^"),
            "sem a barra invertida": ("|\\\\|", "|"),
            "sem o fim do segmento": ("(/|\\?|$)", "/"),
            "sem a ancora": ("(?i)^[^?]*(", "(?i)("),
            "sem a barra dupla": ("|//", ""),
            "sem o ponto codificado": ("|%2e", ""),
        }
        for nome, (velho, novo) in mutacoes.items():
            with self.subTest(nome):
                self.assertEqual(PROD.count(velho), 1)
                self.assertNotEqual(_mal_classificadas(PROD.replace(velho, novo)), [])

    def test_canario(self):
        mutacoes = {
            "sem a recusa": re.sub(r"(?s)\t\t@forma_estranha.*?\n\t\t\}\n", "", PROD),
            "a recusa mais fraca": PROD.replace("|//", ""),
            "a recusa a encaminhar": PROD.replace(
                "handle @forma_estranha {\n\t\t\trespond 404", "handle @forma_estranha {\n\t\t\treverse_proxy gwy:3000"),
            "a recusa depois do webhook": PROD.replace("\troute {", "\thandle {"),
        }
        for nome, mutada in mutacoes.items():
            with self.subTest(nome):
                self.assertNotEqual(mutada, PROD)
                with self.assertRaises(borda.BordaInesperada):
                    borda.regras(mutada)


class TestRegisto(unittest.TestCase):
    """Os dois registos, o global e o do sitio, guardam o caminho e o `Location` sem a consulta, e sem o `Referer`."""

    def test_os_dois_registos(self):
        for linha in (URI, REFERER, LOCATION):
            with self.subTest(linha):
                self.assertEqual(PROD.count(linha), 2)
                self.assertEqual(STAGING.count(linha), 2)
        borda.regras(PROD)

    def test_canario(self):
        for nome, mutada in {
            "global sem a consulta": PROD.replace(URI, "", 1),
            "sitio sem a consulta": PROD[::-1].replace(URI[::-1], "", 1)[::-1],
            "global com o Referer": PROD.replace(REFERER, "", 1),
            "sitio com o Referer": PROD[::-1].replace(REFERER[::-1], "", 1)[::-1],
            "global com a consulta do Location": PROD.replace(LOCATION, "", 1),
            "sitio com a consulta do Location": PROD[::-1].replace(LOCATION[::-1], "", 1)[::-1],
            "o Location apagado": PROD.replace(LOCATION, "\t\t\tresp_headers>Location delete\n"),
            "o registo sem filtro": PROD.replace("format filter {", "format json {", 1),
        }.items():
            with self.subTest(nome):
                self.assertNotEqual(mutada, PROD)
                with self.assertRaises(borda.BordaInesperada):
                    borda.regras(mutada)


def _sem_a_da_borda(texto: str) -> list[borda.Regra]:
    """As regras pela ordem delas, sem a pagina que a propria borda serve (KAM-593)."""
    return [r for r in borda.regras(texto) if r != borda.DA_BORDA]


class TestRotas(unittest.TestCase):
    """A borda de `prod` chega ao que os servicos servem, e so a isso."""

    def test_e_a_de_staging_sem_o_pay_e_sem_a_privacidade(self):
        # KAM-310: a pagina de *staging* so existe la. KAM-593: a de `prod` serve-a a propria borda.
        self.assertIn(borda.DA_BORDA, borda.regras(PROD))
        self.assertEqual(_sem_a_da_borda(PROD), _de_staging())

    def test_a_borda_encaminha_o_que_os_servicos_servem(self):
        self.assertEqual(_desacordos(PROD), [])

    def test_o_painel_do_atendimento_abre_e_a_administracao_nao(self):
        # KAM-590: o que a pagina pede chega ao Chatwoot; a consola, a API de plataforma e o resto nao.
        for nome, texto in (("prod", PROD), ("staging", STAGING)):
            with self.subTest(nome):
                self.assertEqual([r for r in borda.regras(texto) if r[2] == "chatwoot"], borda.DO_CHATWOOT)
                self.assertEqual([c for c in borda.DO_CHATWOOT_FORA if borda.destinos(borda.regras(texto), c)], [])

    def test_canario_o_forwarded_de_quem_pede(self):
        # Sem isto, quem inventasse o cabecalho nunca chegava ao limite de entradas falhadas.
        aberta = PROD.replace("\t\t\t\theader_up -Forwarded\n", "")
        self.assertNotEqual(aberta, PROD)
        with self.assertRaises(borda.BordaInesperada):
            borda.regras(aberta)

    def test_canario_a_consola_do_chatwoot_na_borda(self):
        aberta = PROD.replace("path /app/* /auth/*", "path /app/* /super_admin/* /auth/*")
        self.assertNotEqual(aberta, PROD)
        self.assertEqual(borda.destinos(borda.regras(aberta), "/super_admin/sign_in"), ["chatwoot"])
        self.assertEqual(_desacordos(aberta), ["/super_admin/*: a borda encaminha o que ninguem serve"])

    def test_as_portas_sao_as_do_compose(self):
        for servico in DE_PROD:
            self.assertEqual(arranque.ambiente_de(COMPOSE, servico)["PORT"].strip('"'), borda.PORTAS[servico])

    def test_cada_servico_de_prod_tem_rota_ou_razao(self):
        alvos = {s for _, _, s in borda.regras(PROD)}
        # O `seaweedfs` so para ler um objecto por URL assinado (KAM-255, `borda.STO`).
        self.assertEqual(alvos, {"gwy", "onboarding-web", "chatwoot", "seaweedfs", "borda"})
        self.assertLessEqual(
            set(_servicos()) - alvos, set(borda.SERVICOS_FORA_DA_BORDA) | set(borda.SO_SEM_ROTA_EM_PROD)
        )

    def test_prod_monta_esta_borda(self):
        self.assertEqual(COMPOSE.count("      - ./caddy/Caddyfile:/etc/caddy/Caddyfile:ro\n"), 1)

    def test_canario(self):
        casos = (
            (" /painel/foto ", " ", ["onboarding-web /painel/foto: a borda nao a encaminha, e nao esta na lista"]),
            (" /entrar ", " /entrar /metrics ", ["onboarding-web /metrics: na lista fechada, e a borda encaminha-a"]),
            ("handle /wa/webhook", "handle /webhooks", [
                "gwy /wa/webhook: a borda nao a encaminha, e nao esta na lista",
                "/webhooks: a borda encaminha o que ninguem serve",
            ]),
        )
        for velho, novo, esperado in casos:
            with self.subTest(novo):
                self.assertEqual(PROD.count(velho), 1)
                self.assertEqual(_desacordos(PROD.replace(velho, novo)), esperado)
        rotas = {s: borda.rotas_de(borda.PASTAS[s]) for s in DE_PROD}
        rotas["onboarding-web"] |= {"/painel/interno"}
        self.assertEqual(
            _desacordos(PROD, rotas=rotas),
            ["onboarding-web /painel/interno: a borda nao a encaminha, e nao esta na lista"],
        )

    def test_canario_sem_cortar_o_prefixo(self):
        inteiro = PROD.replace("handle_path /onboarding/*", "handle /onboarding/*")
        self.assertNotEqual(inteiro, PROD)
        with self.assertRaises(borda.BordaInesperada):
            borda.regras(inteiro)

    def test_canario_o_pay_em_prod(self):
        com_pay = PROD.replace(
            "\t\t# O painel de atendimento", "\t\thandle /hooks/pay/* {\n\t\t\treverse_proxy pay:3030\n\t\t}\n\n\t\t# O painel de atendimento"
        )
        self.assertNotEqual(com_pay, PROD)
        de_staging = _de_staging()
        self.assertEqual(_sem_a_da_borda(PROD), de_staging)
        self.assertNotEqual(_sem_a_da_borda(com_pay), de_staging)

    def test_canario_a_privacidade_em_prod(self):
        # KAM-310: a pagina da politica de *staging* na borda de `prod` avermelha.
        com_privacidade = PROD.replace(
            "\t\t# O painel de atendimento",
            "\t\thandle /privacidade {\n\t\t\treverse_proxy privacidade:8080\n\t\t}\n\n\t\t# O painel de atendimento",
        )
        self.assertNotEqual(com_privacidade, PROD)
        self.assertNotEqual(_sem_a_da_borda(com_privacidade), _de_staging())
        self.assertIn("privacidade", {s for _, _, s in borda.regras(com_privacidade)})

    def test_a_politica_de_prod_so_pelo_caminho_exacto_e_de_um_ficheiro_so(self):
        """KAM-593: outra forma da rota, ou um ficheiro a mais ao alcance dela, levanta."""
        self.assertEqual(borda.destinos(borda.regras(PROD), "/privacidade"), ["borda"])
        for caminho in ("/privacidade/", "/privacidade.html", "/privacidade/LEIA-ME.md", "/onboarding/privacidade"):
            with self.subTest(caminho):
                self.assertEqual(borda.destinos(borda.regras(PROD), caminho), [])
        for nome, velho, novo in (
            ("um prefixo", "handle /privacidade {", "handle /privacidade* {"),
            ("a pasta toda", "\t\t\trewrite * /privacidade.html\n", ""),
            ("outra pasta", "root * /srv/publico", "root * /"),
            ("a listar", "\t\t\tfile_server\n", "\t\t\tfile_server browse\n"),
        ):
            with self.subTest(nome):
                self.assertEqual(PROD.count(velho), 1)
                with self.assertRaises(borda.BordaInesperada):
                    borda.regras(PROD.replace(velho, novo))


if __name__ == "__main__":
    unittest.main()
