"""Cada imagem do inventario existe no registo (KAM-531). Sem rede: o registo e falso."""

from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest import mock

from supply_chain import registo
from supply_chain.cli import main
from supply_chain.registo import Resposta

from .base import D_FILA, D_NODE, D_PG, ComArvore

ESCRITO = "sha256:e52e6f2993b54546561fc1f574e5ceba98c05f1b09fc71474f54297cabb3f89b"
CERTO = "sha256:e52e6f2993b54546561fc1f574e5ceba98c05f1b09fc74471f54297cabb3f89b"
#: Os digests da arvore minima repetem um algarismo so, e nesses nao ha dois a trocar.
D_REAL = CERTO


class RegistoFalso:
    """Pede token como o Docker Hub, e so conhece os digests que lhe derem."""

    def __init__(self, conhecidos: set[str], falhas: list[Resposta] | None = None) -> None:
        self.conhecidos = conhecidos
        self.falhas = list(falhas or [])
        self.pedidos: list[tuple[str, str]] = []

    def __call__(self, metodo, endereco, cabecalhos) -> Resposta:
        self.pedidos.append((metodo, endereco))
        if endereco.startswith("https://auth.exemplo/token?"):
            return Resposta(200, corpo=json.dumps({"token": "t"}).encode())
        if cabecalhos.get("Authorization") != "Bearer t":
            return Resposta(401, {
                "www-authenticate": 'Bearer realm="https://auth.exemplo/token",'
                'service="exemplo",scope="repository:x/y:pull"'
            })
        if self.falhas:
            return self.falhas.pop(0)
        return Resposta(200 if endereco.rsplit("/", 1)[-1] in self.conhecidos else 404)

    def manifestos(self) -> list[str]:
        return [e for m, e in self.pedidos if m == "HEAD"]


class TestEndereco(unittest.TestCase):
    def test_cada_nome_vai_ao_seu_registo(self) -> None:
        casos = {
            "node": "https://registry-1.docker.io/v2/library/node/manifests/d",
            "docker.io/library/node": "https://registry-1.docker.io/v2/library/node/manifests/d",
            "clamav/clamav": "https://registry-1.docker.io/v2/clamav/clamav/manifests/d",
            "ghcr.io/anchore/grype": "https://ghcr.io/v2/anchore/grype/manifests/d",
            "registry.k8s.io/kubectl": "https://registry.k8s.io/v2/kubectl/manifests/d",
        }
        for nome, esperado in casos.items():
            with self.subTest(nome):
                self.assertEqual(registo.endereco_do_manifesto(nome, "d"), esperado)


class TestPerguntar(unittest.TestCase):
    def setUp(self) -> None:
        self.esperas: list[float] = []

    def _perguntar(self, falso: RegistoFalso) -> Resposta:
        return registo.perguntar("clamav/clamav", CERTO, falso, self.esperas.append)

    def test_uma_falha_que_passa_repete_se_e_passa(self) -> None:
        falso = RegistoFalso({CERTO}, [Resposta(503), Resposta(0, razao="sem rede")])
        self.assertEqual(self._perguntar(falso).codigo, 200)
        self.assertEqual(len(self.esperas), 2)

    def test_o_404_nao_se_repete(self) -> None:
        self.assertEqual(self._perguntar(RegistoFalso(set())).codigo, 404)
        self.assertEqual(self.esperas, [])

    def test_respeita_o_retry_after_ate_ao_tecto(self) -> None:
        falso = RegistoFalso(
            {CERTO}, [Resposta(429, {"retry-after": "7"}), Resposta(429, {"retry-after": "9999"})]
        )
        self.assertEqual(self._perguntar(falso).codigo, 200)
        self.assertEqual(self.esperas, [7.0, registo.ESPERA_MAXIMA_S])

    def test_um_token_que_nao_se_le_e_falha_do_fornecedor(self) -> None:
        def pedir(metodo, endereco, cabecalhos):
            if "token" in endereco:
                return Resposta(200, corpo=b"<html>")
            return Resposta(401, {"www-authenticate": 'Bearer realm="https://a/token"'})

        resposta = registo.perguntar("a/b", CERTO, pedir, self.esperas.append)
        self.assertEqual(resposta.codigo, 0)

    def test_nao_se_pede_o_token_a_um_endereco_sem_tls(self) -> None:
        pedidos = []

        def pedir(metodo, endereco, cabecalhos):
            pedidos.append(endereco)
            return Resposta(401, {"www-authenticate": 'Bearer realm="http://a/token"'})

        self.assertEqual(registo.perguntar("a/b", CERTO, pedir, self.esperas.append).codigo, 401)
        self.assertEqual(len(pedidos), 1)


class TestVerificar(ComArvore):
    def setUp(self) -> None:
        super().setUp()
        caminho = self.raiz / "ci/supply-chain/imagens.yaml"
        self.inventario = caminho
        caminho.write_text(caminho.read_text(encoding="utf-8").replace(D_PG, D_REAL), encoding="utf-8")
        self.todos = {D_REAL, D_NODE, D_FILA}

    def _regras(self, pedir) -> list[str]:
        achados, _ = registo.verificar(self.raiz, pedir, lambda _s: None)
        return [a.regra for a in achados]

    def test_todas_existem_e_a_troca_da_404(self) -> None:
        falso = RegistoFalso(self.todos)
        self.assertEqual(self._regras(falso), [])
        # Tres imagens e a prova, cada uma com o pedido sem token e o pedido com ele.
        self.assertEqual(len(falso.manifestos()), 8)

    def test_o_digest_do_incidente(self) -> None:
        texto = self.inventario.read_text(encoding="utf-8")
        self.inventario.write_text(texto.replace(CERTO, ESCRITO), encoding="utf-8")
        self.assertEqual(self._regras(RegistoFalso(self.todos)), ["imagem-inexistente"])

    def test_a_falha_do_fornecedor_diz_que_e_dele_e_falha(self) -> None:
        achados, _ = registo.verificar(
            self.raiz, lambda *_: Resposta(0, razao="ligacao recusada"), lambda _s: None
        )
        self.assertEqual({a.regra for a in achados}, {"registo-nao-respondeu"})
        self.assertIn("a falha e do fornecedor", achados[0].mensagem)
        self.assertIn("ligacao recusada", achados[0].mensagem)

    def test_uma_recusa_com_token_tem_a_sua_regra(self) -> None:
        self.assertEqual(
            set(self._regras(lambda *_: Resposta(403))), {"registo-recusou"}
        )

    def test_um_registo_que_diz_sim_a_tudo_nao_passa(self) -> None:
        self.assertEqual(self._regras(lambda *_: Resposta(200)), ["registo-nao-distingue"])

    def test_pela_linha_de_comandos(self) -> None:
        for conhecidos, esperado in ((self.todos, 0), (set(), 1)):
            saida = io.StringIO()
            verificar = registo.verificar
            falso = RegistoFalso(conhecidos)
            with (
                self.subTest(esperado),
                mock.patch.object(registo, "verificar", lambda raiz: verificar(raiz, falso)),
                contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida),
            ):
                self.assertEqual(main(["--root", str(self.raiz), "registo"]), esperado)


class TestTrocarDois(unittest.TestCase):
    def test_muda_e_continua_a_ser_um_digest(self) -> None:
        trocado = registo.trocar_dois(CERTO)
        self.assertNotEqual(trocado, CERTO)
        self.assertEqual(sorted(trocado), sorted(CERTO))


if __name__ == "__main__":
    unittest.main()
