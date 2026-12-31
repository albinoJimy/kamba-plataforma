"""Instalar a producao e repor a anterior (KAM-574): as recusas, o registo, a tranca e as migracoes.

O codigo da release corre aqui por um duplo (`dentro`), que diz o desfecho; a instalacao verdadeira ensaia-se num
cluster descartavel (`docs/evidencia/KAM-574.md`).
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar
from k3s_staging.ambiente import PROD
from release import cli, imagem, migracoes, prod, puxar, staging, tranca
from release.tests.apoio import RAIZ, digest
from release.tests.test_puxar import envelope, predicado

REPOSITORIO = "ghcr.io/dono/kamba/release"
CHAVE = imagem.Assinatura(chave="ensaio.pub")


class ClusterEmMemoria(aplicar.Cluster):
    """Os ConfigMap com `resourceVersion`, e os Deployments que o ensaio disser."""

    def __init__(self, *args) -> None:
        super().__init__(Path("k"), "c", 1)
        self.mapas: dict[tuple[str, str], dict] = {("kube-system", "kamba-ambiente"): {"data": {"ambiente": "prod"}}}
        self.por(PROD.nomes_do_segredo, {"versao": "1", "nomes": ""})
        self.por("base-preparada", {"passos": "x"})
        self.n = 0
        self.escritas: list[str] = []
        self.alertas: list[tuple[str, bool]] = []
        self.por_pronto = 0
        self.antes_de_escrever = lambda: None

    def por(self, nome: str, dados: dict) -> None:
        self.mapas[PROD.espaco, nome] = {"data": dados}

    def dados(self, nome: str) -> dict:
        return self.mapas.get((PROD.espaco, nome), {}).get("data", {})

    @property
    def registo(self) -> dict:
        return json.loads(self.dados("kamba-release").get("registo", "{}"))

    def _guardar(self, objecto: dict) -> None:
        self.n += 1
        nome = objecto["metadata"]["name"]
        self.escritas.append(nome)
        self.mapas[PROD.espaco, nome] = {**objecto, "metadata": {"name": nome, "resourceVersion": str(self.n)}}

    def correr(self, *args, entrada=None, tempo=0):
        def r(codigo=0, saida=""):
            return subprocess.CompletedProcess(args, codigo, saida, "")

        if args[:2] == ("get", "configmap"):
            espaco = args[args.index("-n") + 1] if "-n" in args else PROD.espaco
            objecto = self.mapas.get((espaco, args[2]))
            forma = args[args.index("-o") + 1]
            if forma.startswith("jsonpath={.data."):
                return r(0, (objecto or {"data": {}})["data"].get(forma[len("jsonpath={.data."):-1], ""))
            return r(0, json.dumps(objecto) if objecto else "")
        if args[:2] == ("get", "deployments"):
            return r(0, json.dumps({"items": [{
                "metadata": {"name": "com"}, "spec": {"replicas": 1},
                "status": {"readyReplicas": 1 - self.por_pronto, "updatedReplicas": 1},
            }]}))
        if args[0] == "exec":
            nome = next(a for a in args if a.startswith("alertname=")).partition("=")[2]
            self.alertas.append((nome, "resumo=resolvido" not in " ".join(args)))
            return r()
        self.antes_de_escrever()
        if args[0] == "apply":
            for objecto in json.loads(entrada)["items"]:
                self._guardar(objecto)
            return r()
        objecto = json.loads(entrada)
        vivo = self.mapas.get((PROD.espaco, objecto["metadata"]["name"]))
        if args[0] == "create" and vivo:
            return r(1)
        if args[0] == "replace" and objecto["metadata"]["resourceVersion"] != vivo["metadata"]["resourceVersion"]:
            return r(1)
        self._guardar(objecto)
        return r()


class Ensaio(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        self.kubeconfig = self.pasta / "kubeconfig"
        self.kubeconfig.write_text("{}")
        self.cluster = ClusterEmMemoria()
        #: {letra do digest: (corrida, revisoes)}
        self.releases = {"a": (1, {"0001_a.py": ""}), "b": (2, {"0001_a.py": "", "0002_b.py": 'fase = "expand"'}),
                         "c": (3, {"0001_a.py": "", "0002_b.py": 'fase = "expand"'})}
        self.sem_assinatura = ""
        self.desfechos: list[str] = []
        self.corridas: list[tuple[str, bool, dict]] = []

    def correr_falso(self, comando, entrada=None):
        referencia = comando[-1]
        if comando[1] == "verify-attestation":
            letra = referencia[-1]
            if letra == self.sem_assinatura:
                return subprocess.CompletedProcess(comando, 1, "", "no signatures")
            return subprocess.CompletedProcess(
                comando, 0, envelope(predicado(corrida=self.releases[letra][0]), sha=letra * 64), "")
        return subprocess.CompletedProcess(comando, 1 if self.sem_assinatura == "imagens" else 0, "", "")

    def extrair(self, referencia: str, destino: Path) -> Path:
        pasta = destino / migracoes.PASTA
        pasta.mkdir(parents=True)
        for nome, texto in self.releases[referencia[-1]][1].items():
            (pasta / nome).write_text(texto)
        return destino

    def dentro(self, arvore, args, presa):
        self.corridas.append((args[args.index("--digest") + 1][-1], "--repor" in args, self.cluster.registo))
        estado = self.desfechos.pop(0) if self.desfechos else ("reposto" if "--repor" in args else "implantado")
        if estado == "corte":
            raise KeyboardInterrupt
        return estado

    def comando(self, *args: str, **opcoes) -> tuple[int, str]:
        analisador = argparse.ArgumentParser()
        prod.argumentos(analisador)
        opcoes_ = analisador.parse_args([args[0], "--kubeconfig", str(self.kubeconfig), "--contexto", "c", *args[1:]])
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            codigo = prod.comando(RAIZ, opcoes_, assinatura=CHAVE, correr=self.correr_falso, extrair=self.extrair,
                                  cluster_de=lambda *_: self.cluster, dentro=self.dentro, sono=lambda _: None)
        return codigo, saida.getvalue()

    def instalar(self, letra: str, versao: str, *mais: str) -> tuple[int, str]:
        return self.comando("instalar", "--referencia", f"{REPOSITORIO}@{digest(letra)}", "--versao", versao, *mais)

    def recusa_sem_escrever(self, resultado: tuple[int, str], texto: str) -> None:
        self.assertEqual(resultado[0], 1, resultado[1])
        self.assertIn(texto, resultado[1])


class TestInstalar(Ensaio):
    def test_a_primeira_fica_registada_e_marcada(self):
        codigo, texto = self.instalar("a", "v0.1.0")
        self.assertEqual(codigo, 0, texto)
        self.assertEqual(self.corridas[0][2]["estado"], "em_curso")
        self.assertEqual((self.cluster.registo["estado"], self.cluster.registo["anterior"]), ("instalado", None))
        marca = self.cluster.mapas[PROD.espaco, "kamba-release-v0.1.0"]
        self.assertTrue(marca["immutable"])
        self.assertIn("servicos", marca["data"]["release.lock"])

    def test_repetir_nao_escreve_nada(self):
        self.instalar("a", "v0.1.0")
        antes = len(self.cluster.escritas)
        codigo, texto = self.instalar("a", "v0.1.0")
        self.assertEqual((codigo, len(self.cluster.escritas), len(self.corridas)), (0, antes, 1), texto)
        self.assertIn("nada a mudar", texto)
        self.assertIn("consola do servidor", texto)

    def test_um_valor_novo_ou_um_servico_por_pronto_reaplica(self):
        self.instalar("a", "v0.1.0")
        self.cluster.por(PROD.nomes_do_segredo, {"versao": "2"})
        self.assertEqual(self.instalar("a", "v0.1.0")[0], 0)
        self.assertEqual(self.cluster.registo["valores"], "2")
        self.cluster.por_pronto = 1
        self.instalar("a", "v0.1.0")
        self.assertEqual(len(self.corridas), 3)

    def test_uma_que_reverte_deixa_a_de_antes_e_avisa(self):
        self.instalar("a", "v0.1.0")
        for estado in ("revertido", "falhou_antes_dos_servicos", "prepull_falhou", "recusado"):
            with self.subTest(estado=estado):
                self.cluster.alertas.clear()
                self.desfechos = [estado]
                self.assertEqual(self.instalar("b", "v0.2.0")[0], 1)
                registo = self.cluster.registo
                self.assertEqual((registo["versao"], registo["estado"]), ("v0.1.0", "instalado"))
                self.assertEqual(registo["ultima_tentativa"], {"digest": digest("b"), "estado": estado})
                self.assertEqual(self.cluster.alertas, [("release_revertida", True)])
        self.assertEqual(self.cluster.dados("kamba-release-v0.2.0"), {})

    def test_uma_reversao_que_nao_chega_repoe_a_anterior_sozinha(self):
        # Uma versao que traz um servico novo e falha acaba sempre aqui: a reversao nao o sabe retirar.
        for estado in ("reversao_falhou", "erro"):
            with self.subTest(estado=estado):
                self.setUp()
                self.instalar("a", "v0.1.0")
                self.desfechos = [estado]
                self.assertEqual(self.instalar("b", "v0.2.0")[0], 1)
                self.assertEqual(self.corridas[-1][:2], ("a", True))
                self.assertEqual((self.cluster.registo["versao"], self.cluster.registo["estado"]), ("v0.1.0", "instalado"))
                self.assertIn(("release_revertida", True), self.cluster.alertas)

    def test_uma_reversao_e_uma_reposicao_que_falham_avisam_e_so_deixam_repor_ou_repetir(self):
        self.instalar("a", "v0.1.0")
        self.desfechos = ["reversao_falhou", "reposicao_falhou"]
        self.assertEqual(self.instalar("b", "v0.2.0")[0], 1)
        self.assertEqual(self.cluster.alertas[-1], ("reversao_falhou", True))
        self.recusa_sem_escrever(self.instalar("c", "v0.3.0"), "ficou a meio")
        codigo, texto = self.comando("repor")
        self.assertEqual(codigo, 0, texto)
        self.assertEqual(self.corridas[-1][:2], ("a", True))
        self.assertEqual(self.cluster.alertas[-1], ("reversao_falhou", False))

    def test_cortada_a_meio_a_repeticao_acaba(self):
        self.instalar("a", "v0.1.0")
        self.desfechos = ["corte"]
        with self.assertRaises(KeyboardInterrupt):
            self.instalar("b", "v0.2.0")
        self.assertEqual(self.cluster.registo["estado"], "em_curso")
        self.assertEqual(self.instalar("b", "v0.2.0")[0], 0)
        self.assertEqual(self.cluster.registo["anterior"]["versao"], "v0.1.0")

    def test_cortada_a_meio_e_a_repeticao_que_falha_reinstala_a_anterior(self):
        self.instalar("a", "v0.1.0")
        self.desfechos = ["corte", "revertido"]
        with self.assertRaises(KeyboardInterrupt):
            self.instalar("b", "v0.2.0")
        self.assertEqual(self.instalar("b", "v0.2.0")[0], 1)
        self.assertEqual(self.corridas[-1][:2], ("a", True))
        self.assertEqual(self.cluster.registo["versao"], "v0.1.0")

    def test_uma_reaplicacao_cortada_nao_desce_para_a_mais_velha(self):
        self.instalar("a", "v0.1.0")
        self.instalar("b", "v0.2.0")
        self.desfechos = ["corte", "revertido"]
        with self.assertRaises(KeyboardInterrupt):
            self.instalar("b", "v0.2.0", "--reaplicar")
        self.assertEqual(self.instalar("b", "v0.2.0")[0], 1)
        self.assertEqual([c[:2] for c in self.corridas if c[1]], [])
        self.assertEqual(self.cluster.registo["estado"], "reversao_falhou")

    def test_a_primeira_que_falha_fica_por_acabar_e_aceita_uma_corrigida(self):
        self.desfechos = ["reversao_falhou"]
        self.assertEqual(self.instalar("a", "v0.1.0")[0], 1)
        self.assertEqual(self.cluster.registo["estado"], "por_acabar")
        self.assertEqual(self.instalar("b", "v0.1.0")[0], 0)
        self.assertIsNone(self.cluster.registo["anterior"])


class TestRecusas(Ensaio):
    def setUp(self) -> None:
        super().setUp()
        self.instalar("b", "v0.2.0")
        self.escritas = len(self.cluster.escritas)

    def recusa_sem_escrever(self, resultado, texto):
        super().recusa_sem_escrever(resultado, texto)
        self.assertEqual((len(self.cluster.escritas), len(self.corridas)), (self.escritas, 1))

    def test_o_cluster_de_staging_recusa(self):
        for ambiente in ("staging", ""):
            self.cluster.mapas["kube-system", "kamba-ambiente"] = {"data": {"ambiente": ambiente}}
            for args in (("repor",), ("estado",)):
                with self.subTest(ambiente=ambiente, args=args):
                    self.recusa_sem_escrever(self.instalar("c", "v0.3.0"), "so `prod`")
                    self.recusa_sem_escrever(self.comando(*args), "so `prod`")

    def test_um_processo_que_diz_staging_recusa(self):
        with mock.patch.dict(os.environ, {"KAMBA_ENV": "staging"}):
            self.recusa_sem_escrever(self.instalar("c", "v0.3.0"), "KAMBA_ENV")

    def test_o_comando_de_staging_continua_a_recusar_prod(self):
        with contextlib.redirect_stderr(io.StringIO()) as erro:
            codigo = cli.main(["--root", str(RAIZ), "staging", "--ambiente", "prod", "--kubeconfig", str(self.kubeconfig),
                               "--contexto", "c"])
        self.assertEqual(codigo, 2)
        self.assertIn("so `staging`", erro.getvalue())

    def test_uma_etiqueta_recusa(self):
        self.recusa_sem_escrever(
            self.comando("instalar", "--referencia", f"{REPOSITORIO}:staging", "--versao", "v0.3.0"), "uma etiqueta")

    def test_sem_assinatura_recusa(self):
        self.sem_assinatura = "c"
        self.recusa_sem_escrever(self.instalar("c", "v0.3.0"), "nao se verifica")
        self.sem_assinatura = "imagens"
        self.recusa_sem_escrever(self.instalar("c", "v0.3.0"), "sem assinatura")

    def test_uma_mais_antiga_recusa(self):
        self.recusa_sem_escrever(self.instalar("a", "v0.3.0"), "prod repor")

    def test_uma_versao_que_nao_vem_depois_ou_ja_usada_recusa(self):
        self.recusa_sem_escrever(self.instalar("c", "v0.1.9"), "nao vem depois")
        self.recusa_sem_escrever(self.instalar("c", "v0.2.0"), "ja e de outra release")
        self.recusa_sem_escrever(self.instalar("b", "v0.3.0"), "e a v0.2.0")
        self.recusa_sem_escrever(self.instalar("c", "0.3"), "vX.Y.Z")

    def test_sem_os_valores_recusa(self):
        self.cluster.por(PROD.nomes_do_segredo, {})
        self.recusa_sem_escrever(self.instalar("c", "v0.3.0"), "valores-de-prod")

    def test_sem_uma_anterior_nao_ha_o_que_repor(self):
        self.recusa_sem_escrever(self.comando("repor"), "nao ha uma versao anterior")

    def test_por_dentro_sem_o_registo_recusa(self):
        imagens = self.pasta / "imagens.json"
        imagens.write_text("{}")
        with (mock.patch.object(prod, "_morrer_com_quem_chamou"),
              mock.patch.object(aplicar, "ler_imagens", return_value=collections.defaultdict(str)),
              mock.patch.object(aplicar, "exigir_da_release"),
              mock.patch.object(prod, "ClusterDeReposicao", lambda *_: self.cluster),
              contextlib.redirect_stderr(io.StringIO()) as erro):
            codigo = cli.main(["--root", str(RAIZ), "prod", "por-dentro", "--kubeconfig", str(self.kubeconfig), "--contexto",
                               "c", "--imagens", str(imagens), "--digest", digest("b"), "--repor"])
        self.assertEqual(codigo, prod.RECUSOU, erro.getvalue())
        self.assertIn("RECUSADO", erro.getvalue())


class TestPorDentro(Ensaio):
    """O codigo que corre na arvore da release, com a instalacao por um duplo: o que ele diz e a marca da base."""

    def por_dentro(self, *mais: str, instalar=0, implantar=None) -> tuple[int, str]:
        imagens = self.pasta / "imagens.json"
        imagens.write_text("{}")

        def no_cluster(raiz, opcoes, cluster_de, configuracao, provar, travar, com_base):
            travar(self.cluster)
            self.marca_ao_por = self.cluster.dados("base-preparada")
            return instalar

        def implantar_(raiz, opcoes, correr):
            correr(raiz, opcoes, None)
            return implantar(self)

        with (mock.patch.object(prod, "_morrer_com_quem_chamou"), mock.patch.object(prod, "_podar", return_value=True),
              mock.patch.object(aplicar, "por_no_cluster", no_cluster), mock.patch.object(staging, "implantar", implantar_),
              contextlib.redirect_stdout(io.StringIO()) as saida, contextlib.redirect_stderr(saida)):
            codigo = cli.main(["--root", str(RAIZ), "prod", "por-dentro", "--kubeconfig", str(self.kubeconfig), "--contexto",
                               "c", "--imagens", str(imagens), "--digest", digest("a"), *mais])
        return codigo, saida.getvalue().strip().splitlines()[-1]

    def registar(self, **registo) -> None:
        self.cluster.por("kamba-release", {"registo": json.dumps(registo)})

    def test_uma_pagina_da_politica_que_nao_e_a_aprovada_recusa_e_nao_trava_o_repor(self):
        """KAM-593: dizia-se «404» e servia-se a que la estava."""
        for falha in ({"return_value": ("404", ["existe sem texto aprovado"])},
                      {"side_effect": prod.pagina_publica.NaoSeLeu("x")}):
            with self.subTest(falha=str(falha)), mock.patch.object(prod.pagina_publica, "conferir", **falha):
                self.registar(estado="em_curso", digest=digest("a"))
                codigo, ultima = self.por_dentro(implantar=lambda _: self.fail("nao chega a aplicar"))
                self.assertEqual((codigo, "RECUSADO" in ultima), (prod.RECUSOU, True))
                self.registar(estado="a_repor", anterior={"digest": digest("a")})
                with mock.patch.object(staging, "verificar", return_value=True):
                    self.assertEqual(self.por_dentro("--repor")[0], 0)

    def test_repor_devolve_a_marca_da_base_antes_dos_servicos(self):
        self.registar(estado="a_repor", anterior={"digest": digest("a")})
        del self.cluster.mapas[PROD.espaco, "base-preparada"]
        codigo, ultima = self.por_dentro("--repor")
        self.assertEqual((codigo, json.loads(ultima)["estado"]), (0, "reposto"))
        self.assertTrue(self.marca_ao_por)

    def test_um_passo_da_base_que_falha_devolve_a_marca(self):
        self.registar(estado="em_curso", digest=digest("a"))

        def falhar(_):
            del self.cluster.mapas[PROD.espaco, "base-preparada"]
            return staging.Desfecho("falhou_antes_dos_servicos", [])

        codigo, ultima = self.por_dentro(implantar=falhar)
        self.assertEqual((codigo, json.loads(ultima)["estado"]), (1, "falhou_antes_dos_servicos"))
        self.assertEqual(self.cluster.dados("base-preparada"), {"passos": "x"})

    def test_a_rede_que_cai_no_fim_nao_apaga_o_desfecho(self):
        # Um codigo de «recusado» aqui fazia o registo dizer a versao de antes, com a nova de pe.
        self.registar(estado="em_curso", digest=digest("a"))
        for dito, esperado in (("implantado", "implantado"), ("revertido", "reversao_falhou")):
            with self.subTest(dito=dito), mock.patch.object(
                    aplicar.Cluster, "aplicar", side_effect=aplicar.Falhou("apply saiu com 1", "")):
                codigo, ultima = self.por_dentro(implantar=lambda _, d=dito: staging.Desfecho(d, []))
                self.assertEqual(json.loads(ultima)["estado"], esperado)
                self.assertNotEqual(codigo, prod.RECUSOU)


class TestRegistoMexido(Ensaio):
    """Quem escreve o ConfigMap do registo nao escolhe o que se instala nem o que aqui se abre."""

    def mexer(self, **mudancas) -> None:
        registo = self.cluster.registo
        registo["anterior"] |= mudancas
        self.cluster.por("kamba-release", {"registo": json.dumps(registo)})

    def test_repor_uma_que_nao_condiz_com_a_assinada_recusa(self):
        for mudancas in ({"corrida": 9}, {"commit": "0" * 40}, {"digest": digest("c")},
                         {"referencia": f"{REPOSITORIO}@{digest('c')}", "digest": digest("c"), "corrida": 3}):
            with self.subTest(**mudancas):
                self.setUp()
                self.instalar("a", "v0.1.0")
                self.instalar("b", "v0.2.0")
                self.mexer(**mudancas)
                corridas = len(self.corridas)
                codigo, texto = self.comando("repor")
                self.assertEqual((codigo, len(self.corridas)), (1, corridas), texto)
                self.assertIn("nao condiz", texto)

    def test_uma_instalada_sem_assinatura_nao_se_descarrega(self):
        self.instalar("a", "v0.1.0")
        self.sem_assinatura = "a"
        with mock.patch.object(self, "extrair", side_effect=AssertionError("descarregou")):
            self.recusa_sem_escrever(self.instalar("b", "v0.2.0"), "nao se verifica")


class TestRepor(Ensaio):
    def test_repoe_a_anterior_e_a_seguinte_volta_a_entrar(self):
        self.instalar("a", "v0.1.0")
        self.instalar("b", "v0.2.0")
        codigo, texto = self.comando("repor")
        self.assertEqual(codigo, 0, texto)
        self.assertEqual(self.corridas[-1][:2], ("a", True))
        self.assertEqual(self.corridas[-1][2]["estado"], "a_repor")
        self.assertEqual((self.cluster.registo["versao"], self.cluster.registo["anterior"]), ("v0.1.0", None))
        self.assertEqual(self.instalar("b", "v0.2.0")[0], 0)

    def test_uma_reposicao_que_falha_avisa_e_repete_se(self):
        self.instalar("a", "v0.1.0")
        self.instalar("b", "v0.2.0")
        self.desfechos = ["reposicao_falhou"]
        self.assertEqual(self.comando("repor")[0], 1)
        self.assertEqual(self.cluster.alertas[-1], ("reversao_falhou", True))
        self.assertEqual(self.comando("repor")[0], 0)
        self.assertEqual(self.cluster.registo["versao"], "v0.1.0")


class TestMigracoes(Ensaio):
    def tentar(self, **revisoes: str) -> tuple[int, str]:
        self.releases["b"] = (2, {"0001_a.py": ""} | {f"{n}.py": t for n, t in revisoes.items()})
        self.instalar("a", "v0.1.0")
        return self.instalar("b", "v0.2.0")

    def test_uma_que_tira_o_que_a_instalada_usa_recusa(self):
        for texto, queixa in (
            ('fase = "contract"', "nao diz `depois_de`"),
            ('fase = "contract"\ndepois_de = "0002"', "a versao instalada ainda usa"),
            ("", "nao diz a fase"),
            ('fase = "a" + "b"', "nao diz a fase"),
        ):
            with self.subTest(texto=texto):
                self.cluster = ClusterEmMemoria()
                self.corridas.clear()
                self.recusa_sem_escrever(self.tentar(**{"0002_b": 'fase = "expand"', "0003_c": texto}), queixa)
                self.assertEqual(len(self.corridas), 1)

    def test_uma_expand_que_se_ve_a_tirar_recusa(self):
        for corpo, passa in (
            ('def upgrade():\n    op.execute("ALTER TABLE x DROP COLUMN y")', False),
            ('SQL = "ALTER TABLE x\\n  RENAME y TO z"\ndef upgrade():\n    op.execute(SQL)', False),
            ('def _tirar():\n    op.drop_table("x")\ndef upgrade():\n    _tirar()', False),
            ('def upgrade():\n    op.execute("ALTER TABLE x ADD y int")\ndef downgrade():\n    op.drop_column("x", "y")', True),
            ('def upgrade():\n    op.execute("ALTER TABLE x DROP CONSTRAINT c")', True),
        ):
            with self.subTest(corpo=corpo):
                self.setUp()
                codigo, texto = self.tentar(**{"0002_b": 'fase = "expand"\n' + corpo})
                self.assertEqual(codigo == 0, passa, texto)

    def test_as_expand_que_ja_ca_estao_passam(self):
        for ficheiro in sorted((RAIZ / migracoes.PASTA).glob("*.py")):
            if prod._literais(ficheiro).get("fase") in ("expand", "expand-only"):
                self.assertIsNone(prod._que_tira(ficheiro), ficheiro.name)

    def test_uma_que_tira_o_que_ja_ninguem_usa_passa(self):
        self.assertEqual(self.tentar(**{"0003_c": 'fase = "contract"\ndepois_de = "0001"'})[0], 0)

    def test_uma_release_sem_uma_revisao_instalada_recusa(self):
        self.releases["c"] = (3, {"0001_a.py": ""})
        self.instalar("b", "v0.2.0")
        self.recusa_sem_escrever(self.instalar("c", "v0.3.0"), "0002_b.py")


class TestTranca(unittest.TestCase):
    def setUp(self) -> None:
        self.cluster = ClusterEmMemoria()

    def trancar(self, sono=lambda _: None) -> tranca.Tranca:
        return tranca.Tranca(self.cluster.correr, PROD.espaco, sono)

    def test_uma_que_bate_nao_se_toma(self):
        with self.trancar() as primeira:
            def bater(_):
                primeira._escrever(primeira.dono, primeira._ler()[1])

            with self.assertRaises(tranca.Ocupada), contextlib.redirect_stdout(io.StringIO()):
                self.trancar(bater).__enter__()

    def test_uma_morta_toma_se_e_a_de_antes_para_o_que_corria(self):
        morta = self.trancar()
        morta._escrever(morta.dono, None)
        parou = []
        morta.ao_perder = lambda: parou.append(True)
        with contextlib.redirect_stdout(io.StringIO()), self.trancar(), mock.patch.object(tranca, "BATIDA_S", 0):
            morta._bater()
        self.assertTrue(morta.perdida and parou)

    def test_quem_nao_consegue_bater_desiste_antes_de_outro_o_dar_por_morto(self):
        relogio = iter(range(0, 10_000, 5))
        parou = []
        with mock.patch.object(tranca, "agora", lambda: next(relogio)), mock.patch.object(tranca, "BATIDA_S", 0.001):
            presa = self.trancar()
            presa._escrever(presa.dono, None)
            presa.ao_perder = lambda: parou.append(True)
            presa.kubectl = mock.Mock(side_effect=OSError("sem rede"))
            presa._bater()
        self.assertTrue(presa.perdida and parou)
        # Do ultimo sinal ao fim do ultimo pedido, cabe tudo antes de `MORTA_S`.
        self.assertLess(tranca.DESISTE_S + 2 * tranca.PEDIDO_S, tranca.MORTA_S)

    def test_duas_ao_mesmo_tempo_so_passa_uma(self):
        outra = self.trancar()
        primeira = self.trancar()

        def chegar():
            self.cluster.antes_de_escrever = lambda: None
            outra._escrever(outra.dono, None)

        self.cluster.antes_de_escrever = chegar
        with self.assertRaises(tranca.Ocupada):
            primeira.__enter__()

    def test_solta_no_fim(self):
        with self.trancar():
            self.assertTrue(self.cluster.dados(tranca.NOME)["dono"])
        self.assertEqual(self.cluster.dados(tranca.NOME)["dono"], "")


class TestNaArvore(unittest.TestCase):
    """O processo de dentro morre com o de fora, e o estado e o codigo tem de concordar."""

    def correr(self, corpo: str, presa: tranca.Tranca | None = None) -> str:
        with tempfile.TemporaryDirectory() as pasta:
            modulo = Path(pasta) / "tools" / "release"
            modulo.mkdir(parents=True)
            (modulo / "__init__.py").write_text("")
            (modulo / "__main__.py").write_text(corpo)
            presa = presa or tranca.Tranca(ClusterEmMemoria().correr, PROD.espaco)
            with contextlib.redirect_stdout(io.StringIO()):
                return prod.na_arvore(Path(pasta), [], presa)

    def test_o_estado_le_se_da_ultima_linha(self):
        for corpo, estado in (
            ('print("x")\nprint(\'{"estado": "implantado"}\')', "implantado"),
            ('print(\'{"estado": "implantado"}\')\nraise SystemExit(1)', "erro"),
            ('print(\'{"estado": "revertido"}\')\nraise SystemExit(1)', "revertido"),
            ("raise SystemExit(3)", "recusado"), ("raise SystemExit(2)", "erro"), ("raise SystemExit(1)", "erro"),
        ):
            with self.subTest(corpo=corpo):
                self.assertEqual(self.correr(corpo), estado)

    def test_perder_a_tranca_mata_tambem_o_que_ele_lancou(self):
        with tempfile.TemporaryDirectory() as pasta:
            escrito = Path(pasta) / "escrito"
            neto = f"import time; time.sleep(2); open({str(escrito)!r}, 'w').write('x')"
            presa = tranca.Tranca(ClusterEmMemoria().correr, PROD.espaco)
            threading.Timer(1, lambda: presa.ao_perder()).start()
            self.correr(f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {neto!r}])", presa)
            time.sleep(2)
            self.assertFalse(escrito.exists())

    def test_o_de_dentro_sai_bem_e_morre_quando_o_de_fora_desaparece(self):
        # No primeiro ensaio, a tranca da entrada rebentava a saida de uma instalacao boa.
        inicio = "import sys, time; from release import prod; prod._morrer_com_quem_chamou(); "
        for fim, fechar, codigo in (("time.sleep(0.2)", False, 0), ("time.sleep(60)", True, 1)):
            with self.subTest(fim=fim), subprocess.Popen(
                [sys.executable, "-c", inicio + fim], stdin=subprocess.PIPE, cwd=RAIZ / "tools",
            ) as processo:
                if fechar:
                    processo.stdin.close()
                self.assertEqual(processo.wait(30), codigo)


if __name__ == "__main__":
    unittest.main()
