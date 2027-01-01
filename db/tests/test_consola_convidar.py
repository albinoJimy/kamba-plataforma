"""O comando `convidar` da consola: o convite com que um comerciante abre o registo da loja (KAM-649).

O `onboarding-web` verdadeiro a aceitar a ligacao mede-se no `tests_integracao/test_onboarding_web.py`.
"""

from __future__ import annotations

import base64
import secrets
import subprocess
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest import mock

import ligacao
from tests.base import ComBase
from tests.portao import bg, na_consola

CHAVE = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
PAGINAS = "https://registo.exemplo.test"
AGORA = datetime(2027, 1, 1, 23, 30, tzinfo=timezone.utc)
NOMES = ("KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA", "ONBOARDING_ORIGEM")


def ler(linha: str) -> bg.PedidoDeAccao:
    return bg.pedido_de_pagamentos(linha, lambda _: "", lambda: AGORA)


class TestOPedido(unittest.TestCase):
    def test_sem_mais_nada_e_um_convite_de_sete_dias(self) -> None:
        for linha, dados in (("convidar", ("convite", "2027-01-08T23:30:00Z")),
                             ("convidar 1", ("convite", "2027-01-02T23:30:00Z")),
                             ("convidar contabilista", ("contabilista", "2027-01-08T23:30:00Z")),
                             ("convidar anuncio 30", ("anuncio", "2027-01-31T23:30:00Z"))):
            with self.subTest(linha=linha):
                self.assertEqual(ler(linha), bg.PedidoDeAccao("convidar", dados=dados))

    def test_recusa_o_resto_sem_escrever_nem_ler_a_chave(self) -> None:
        for resto in ("0", "31", "365", "-1", "7.5", "amigo", "convite sete", "7 convite", "convite 7 rita", "+999900000000"):
            escritas, lidas = [], []
            with self.subTest(resto=resto):
                codigo, texto = na_consola("ana", f"convidar {resto}", gravar=lambda *l: escritas.append(l),
                                           valores=lambda *n: lidas.append(n))
                self.assertEqual((codigo, escritas, lidas), (bg.SAIDA_PEDIDO_INVALIDO, [], []))
                self.assertNotIn("entrar?c=", texto)

    def test_e_dos_pagamentos_e_dos_documentos_e_nao_dos_nomes(self) -> None:
        self.assertEqual({p for p, accoes in bg.ACCOES_DO_PERFIL.items() if "convidar" in accoes}, {"pagamentos", "documentos"})
        escritas: list = []
        codigo, texto = na_consola("ana", "convidar", perfil="nomes", gravar=lambda *l: escritas.append(l),
                                   valores=lambda *_: [CHAVE, PAGINAS])
        self.assertEqual((codigo, escritas, "entrar?c=" in texto), (bg.SAIDA_PEDIDO_INVALIDO, [], False))


class TestALigacao(unittest.TestCase):
    def test_a_linha_sai_antes_e_diz_quem_e_ate_quando(self) -> None:
        ordem: list = []

        def valores(*nomes):
            ordem.append(nomes)
            return [CHAVE, f"{PAGINAS}/"]

        codigo, texto = na_consola("ana", "convidar contabilista 3", gravar=lambda *l: ordem.append(l), valores=valores)
        self.assertEqual((codigo, len(ordem), ordem[1]), (0, 2, NOMES))
        accao, actor, entidade, _resumo = ordem[0]
        self.assertEqual((accao, actor), ("breakglass.action", "SHA256:ensaio"))
        self.assertRegex(entidade, r"^staging/kamba-staging-1/convite/contabilista/ate/\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ/por/ana$")
        self.assertRegex(texto, rf"(?m)^(.*> )?{PAGINAS}/entrar\?c=[A-Za-z0-9_-]+\.[A-Za-z0-9_-]{{43}}$")
        ate = datetime.strptime(entidade.split("/")[5], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        self.assertIn(f"{ate.astimezone(bg.LUANDA):%Y-%m-%d %H:%M} de Luanda", texto)
        self.assertNotIn(CHAVE, texto)

    def test_sem_a_linha_nao_ha_convite(self) -> None:
        def sem_base(*_linha):
            raise RuntimeError("a base nao respondeu")

        lidas: list = []
        codigo, texto = na_consola("ana", "convidar", gravar=sem_base, valores=lambda *n: lidas.append(n))
        self.assertEqual((codigo, lidas, "entrar?c=" in texto), (bg.SAIDA_SEM_REGISTO, [], False))

    def test_sem_a_chave_certa_nao_ha_convite_nem_se_mostra_o_que_se_leu(self) -> None:
        curta = base64.b64encode(b"curta-demais").decode()

        def falha(*_nomes):
            raise subprocess.CalledProcessError(1, ["k3s"], output=CHAVE)

        for nome, valores in (("sem cluster", None), ("kubectl falhou", falha), ("curta", lambda *_: [curta, PAGINAS]),
                              ("nao e base64", lambda *_: ["nao*e*base64", PAGINAS]), ("http", lambda *_: [CHAVE, "http://registo.exemplo.test"]),
                              ("com caminho", lambda *_: [CHAVE, f"{PAGINAS}/x?y="])):
            with self.subTest(nome=nome):
                codigo, texto = na_consola("ana", "convidar", valores=valores)
                self.assertEqual((codigo, "nao ha convite" in texto, "entrar?c=" in texto), (1, True, False))
                for segredo in (CHAVE, curta, "nao*e*base64"):
                    self.assertNotIn(segredo, texto)

    def test_a_chave_sem_o_igual_do_fim_serve(self) -> None:
        """O `onboarding-web` aceita-a, e por isso ela pode estar assim no cofre."""
        with mock.patch.object(bg.secrets, "token_bytes", return_value=bytes(8)):
            com, sem = (bg.ligacao_do_convite("convite", "2027-01-08T23:30:00Z", c, PAGINAS) for c in (CHAVE, CHAVE.rstrip("=")))
        self.assertEqual(com, sem)

    def test_cada_convite_e_diferente(self) -> None:
        ate = "2027-01-08T23:30:00Z"
        self.assertNotEqual(*(bg.ligacao_do_convite("convite", ate, CHAVE, PAGINAS) for _ in range(2)))


class TestOsValoresDoCluster(unittest.TestCase):
    def pedir(self, devolvido: str) -> tuple[list[str], list[str]]:
        corridos: list = []

        def executar(comando, **opcoes):
            corridos.append(comando)
            self.assertTrue(opcoes["check"] and opcoes["capture_output"] and opcoes["timeout"])
            return mock.Mock(stdout=devolvido)

        return bg.Base("postgres", "kamba", "x", "kamba-prod").valores("A", "B", executar=executar), corridos[0]

    def test_le_so_o_que_se_pede_do_secret_da_pilha(self) -> None:
        lidos, comando = self.pedir("um\ndois")
        self.assertEqual(lidos, ["um", "dois"])
        self.assertEqual(comando[:7], ["/usr/local/bin/k3s", "kubectl", "-n", "kamba-prod", "get", "secret", "kamba-prod-valores"])
        self.assertEqual(comando[-1], 'go-template={{index .data "A" | base64decode}}{{"\\n"}}{{index .data "B" | base64decode}}')

    def test_um_que_falte_levanta(self) -> None:
        for devolvido in ("um\n", "\ndois", "um", "um\ndois\ntres"):
            with self.subTest(devolvido=devolvido), self.assertRaises(ValueError):
                self.pedir(devolvido)


class TestALinhaNaBase(ComBase):
    def test_a_base_aceita_a_linha(self) -> None:
        """A funcao verdadeira aceita a linha de um convite. Desfaz-se no fim."""
        prazo = datetime.now(timezone.utc) + timedelta(hours=1)
        sessao = bg.Sessao(uuid.uuid4().hex, "SHA256:ensaio", "documentos", "staging", "kamba-staging-1", prazo, "ana")
        linha = (bg.ACCAO_DA_SESSAO, sessao.actor, sessao.entidade_de(ler("convidar")), bytes(32))
        bg.variaveis_da_linha(*linha)
        conexao = ligacao.ligar("breakglass")
        self.addCleanup(conexao.close)
        cursor = conexao.cursor()
        cursor.execute("SELECT platform.breakglass_registar(%s, %s, %s, %s)", linha)
        conexao.rollback()
        self.assertEqual(linha[2], "staging/kamba-staging-1/convite/convite/ate/2027-01-08T23:30:00Z/por/ana")


if __name__ == "__main__":
    unittest.main()
