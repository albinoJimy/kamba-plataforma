"""O *job* que mede em `staging` (KAM-608): o que não mede, o que não repete, e o que nunca se perde.

Sem rede nem cluster: o `cosign` e o `kubectl` passam por um duplo que lê o comando; o GitHub é um servidor HTTP daqui.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import http.server
import io
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import reserva, valores, yaml_estrito
from k3s_staging.tests.cluster_falso import Cluster
from release import cli, medir, puxar
from release.tests.apoio import COMMIT, RAIZ, digest
from release.tests.test_puxar import EMISSOR, IDENTIDADE, OUTRA, REFERENCIA, D, envelope, predicado

AGORA = dt.datetime(2026, 12, 30, 12, 0, tzinfo=dt.timezone.utc)
MANIFESTO = RAIZ / "infra/k3s/release/medir.yaml"


def pedidos(*lista: tuple[str, ...]) -> tuple[list[dict], str]:
    return [{"pedido": nome, "medicoes": medicoes} for nome, *medicoes in lista], ""


class Mundo:
    def __init__(self, pasta: Path) -> None:
        self.pasta = pasta
        self.release = {"digest": D, "commit": COMMIT, "staging": "implantado"}
        self.registo: dict | None = {}
        self.historia: list[dict] = []
        self.reservas = Cluster()
        self.assinou, self.atestado = IDENTIDADE, envelope(predicado())
        self.pedido = pedidos(("lote-66", "carrinho", "frases"))
        self.lote: list[tuple[int, str]] = [(0, "Todas correram.\n")]
        self.lotes: list[list[str]] = []
        self.comentarios: list[str] = []
        self.github_falha = False
        self.extraidas: list[str] = []
        self.grava = 0

    def correr(self, comando: list[str], entrada=None, ambiente=None, pasta=None):
        if comando[0] == "cosign":
            assert comando[1] == "verify-attestation" and EMISSOR in comando and comando[-1] == f"{REFERENCIA}@{self.release['digest']}"
            certo = comando[comando.index("--certificate-identity") + 1] == self.assinou
            return self._r(0, self.atestado) if certo else self._r(1)
        assert comando[0] == "kubectl", comando
        args = comando[comando.index("-n") + 2:]
        if args[0] == "get":
            dados = {puxar.REGISTO: self.release, medir.REGISTO: self.registo}.get(args[2], ...)
            if dados is ...:
                return self.reservas.kubectl(*args)
            return self._r(0, "" if dados is None else json.dumps({"data": dados, "metadata": {"resourceVersion": "1"}}))
        assert args[0] == "apply" and "--server-side" in args, args
        objecto = json.loads(entrada)
        assert (objecto["kind"], objecto["metadata"]["name"]) == ("ConfigMap", medir.REGISTO), objecto
        assert all(isinstance(v, str) for v in objecto["data"].values())
        if self.grava:
            self.grava -= 1
            return self._r(1)
        self.registo = objecto["data"]
        self.historia.append(dict(self.registo))
        return self._r(0)

    def extrair(self, referencia: str, destino: Path) -> Path:
        self.extraidas.append(referencia)
        return destino

    def medir(self, _arvore, configuracao, medicoes, _pasta) -> tuple[int, str]:
        assert Path(configuracao).exists()
        self.estado_a_medir = dict(self.registo)
        self.lotes.append(medicoes)
        return self.lote.pop(0) if len(self.lote) > 1 else self.lote[0]

    def comentar(self, repositorio, assunto, _chave, texto) -> None:
        assert (repositorio, assunto) == ("dono/repo", 819)
        if self.github_falha:
            raise OSError("401 Bearer segredo-da-chave")
        self.comentarios.append(texto)

    @staticmethod
    def _r(codigo: int, saida: str = "") -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess([], codigo, saida, "")


class TestMedir(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        esperas = mock.patch.object(medir.time, "sleep")
        esperas.start()
        self.addCleanup(esperas.stop)
        self.m = Mundo(Path(pasta.name))

    def medir(self) -> int:
        opcoes = argparse.Namespace(referencia=REFERENCIA, identidade=IDENTIDADE, emissor=EMISSOR, repositorio="dono/repo",
                                    assunto=819, chave_do_github="/nao/existe")
        saida = io.StringIO()
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            codigo = medir.medir(opcoes, self.m.correr, self.m.extrair, lambda _a: self.m.pedido, self.m.medir, self.m.comentar,
                                 lambda: AGORA)
        self.saida = saida.getvalue()
        return codigo

    def test_mede_o_que_a_release_pede_e_publica(self) -> None:
        self.assertEqual(self.medir(), 0)
        self.assertEqual(self.m.lotes, [["carrinho", "frases"]])
        self.assertEqual(self.m.extraidas, [f"{REFERENCIA}@{D}"])
        self.assertEqual(self.m.estado_a_medir["estado"], medir.EM_CURSO)
        (texto,) = self.m.comentarios
        self.assertIn("`lote-66`", texto)
        self.assertIn(COMMIT[:12], texto)
        self.assertIn("Todas correram.", texto)
        self.assertEqual({k: self.m.registo[k] for k in ("pedido", "digest", "estado", "publicado")},
                         {"pedido": "lote-66", "digest": D, "estado": medir.ACABOU, "publicado": "sim"})

    def test_a_segunda_volta_nao_repete_nem_extrai(self) -> None:
        self.medir()
        self.assertEqual(self.medir(), 0)
        self.assertEqual((len(self.m.lotes), len(self.m.extraidas), len(self.m.comentarios)), (1, 1, 1))

    def test_outra_release_com_o_mesmo_pedido_nao_mede(self) -> None:
        self.medir()
        self.m.release["digest"] = digest("9")
        self.m.atestado = envelope(predicado(), sha="9" * 64)
        self.assertEqual(self.medir(), 0)
        self.assertEqual((len(self.m.lotes), len(self.m.comentarios)), (1, 1))
        self.assertEqual((self.m.registo["digest"], self.m.registo["pedido"]), (digest("9"), "lote-66"))
        self.m.pedido = pedidos(("lote-66", "carrinho", "frases"), ("lote-67", "frases"))
        self.m.release["digest"] = digest("8")
        self.m.atestado = envelope(predicado(), sha="8" * 64)
        self.assertEqual(self.medir(), 0)
        self.assertEqual(self.m.lotes[-1], ["frases"])

    def test_dois_pedidos_medem_se_um_por_corrida_e_nenhum_se_perde(self) -> None:
        """Uma release instalada antes de a anterior se medir: o pedido desta ainda vem no ficheiro."""
        self.m.pedido = pedidos(("lote-66", "carrinho"), ("lote-67", "frases"))
        self.assertEqual([self.medir() for _ in range(4)], [0] * 4)
        self.assertEqual(self.m.lotes, [["carrinho"], ["frases"]])
        self.assertEqual((len(self.m.comentarios), len(self.m.extraidas)), (2, 2))
        self.assertEqual((self.m.registo["medidos"], self.m.registo["digest"]), ("lote-66 lote-67", D))

    def test_um_ficheiro_que_nao_serve_nao_faz_esquecer_o_que_se_mediu(self) -> None:
        self.medir()
        for sinal, pedido in (("9", ([], "nao e JSON")), ("8", pedidos(("lote-66", "carrinho")))):
            self.m.release["digest"], self.m.pedido, self.m.atestado = digest(sinal), pedido, envelope(predicado(), sha=sinal * 64)
            self.medir()
        self.assertEqual((len(self.m.lotes), self.m.registo["medidos"]), (1, "lote-66"))

    def test_o_cluster_que_nao_guarda_no_fim_nao_perde_o_relatorio(self) -> None:
        medir_bem = self.m.medir

        def e_o_cluster_cai(*args):
            self.m.grava = self.vezes
            return medir_bem(*args)

        for self.vezes, codigo, estado in ((3, 0, medir.ACABOU), (99, 2, medir.EM_CURSO)):
            with self.subTest(vezes=self.vezes):
                self.m.registo, self.m.comentarios, self.m.grava = {}, [], 0
                self.m.medir = e_o_cluster_cai
                self.assertEqual(self.medir(), codigo)
                self.assertIn("Todas correram.", self.m.comentarios[0])
                self.assertEqual(self.m.registo["estado"], estado)

    def test_sem_pedido_nao_mede_nem_comenta(self) -> None:
        self.m.pedido = pedidos()
        self.assertEqual(self.medir(), 0)
        self.assertEqual((self.m.lotes, self.m.comentarios, self.m.registo["digest"]), ([], [], D))

    def test_so_mede_o_que_ficou_implantado(self) -> None:
        for estado in ("em_curso", "revertido", "reversao_falhou", "erro", ""):
            with self.subTest(estado=estado):
                self.m.release["staging"] = estado
                self.assertEqual(self.medir(), 0)
        self.m.release = None
        self.assertEqual(self.medir(), 0)
        self.assertEqual((self.m.extraidas, self.m.historia), ([], []))

    def test_com_a_reserva_tomada_espera_sem_escrever(self) -> None:
        for tipo in (reserva.MEDICAO, reserva.INSTALACAO, reserva.URGENTE):
            with self.subTest(tipo=tipo):
                self.m.reservas = Cluster()
                reserva.tomar(self.m.reservas.kubectl, tipo, "x", "y", AGORA, commit=COMMIT)
                self.assertEqual(self.medir(), 0)
        self.assertEqual((self.m.extraidas, self.m.historia), ([], []))

    def test_negativo_uma_release_que_nao_e_nossa_nao_corre(self) -> None:
        for nome, muda in {
            "outra identidade": lambda m: setattr(m, "assinou", OUTRA),
            "outro digest": lambda m: setattr(m, "atestado", envelope(predicado(), sha="9" * 64)),
            "outro commit": lambda m: m.release.update(commit="b" * 40),
        }.items():
            with self.subTest(nome=nome):
                self.m = Mundo(self.m.pasta)
                muda(self.m)
                self.assertEqual(self.medir(), 1)
                self.assertEqual((self.m.extraidas, self.m.lotes, self.m.historia), ([], [], []))

    def test_o_relatorio_por_publicar_sai_antes_de_se_medir_outra_vez(self) -> None:
        self.m.github_falha = True
        self.assertEqual(self.medir(), 2)
        self.assertNotIn("segredo-da-chave", self.saida)
        self.assertEqual((self.m.registo["publicado"], self.m.registo["relatorio"]), ("nao", "Todas correram.\n"))
        self.m.release["digest"], self.m.pedido = digest("9"), pedidos(("lote-67", "frases"))
        self.m.atestado = envelope(predicado(), sha="9" * 64)
        self.assertEqual(self.medir(), 2)
        self.assertEqual(len(self.m.lotes), 1)
        self.m.github_falha = False
        self.assertEqual(self.medir(), 1)
        self.assertIn("lote-66", self.m.comentarios[0])
        self.assertEqual(self.medir(), 0)
        self.assertIn("lote-67", self.m.comentarios[1])

    def test_uma_corrida_que_morreu_a_meio_diz_se_e_nao_se_repete(self) -> None:
        self.m.registo = {"pedido": "lote-66", "medidos": "lote-66", "digest": D, "commit": COMMIT, "estado": medir.EM_CURSO}
        self.assertEqual(self.medir(), 1)
        self.assertIn("o Pod morreu a meio", self.m.comentarios[0])
        self.assertEqual(self.m.registo["estado"], medir.INTERROMPIDA)
        self.assertEqual(self.medir(), 0)
        self.assertEqual((self.m.lotes, len(self.m.comentarios)), ([], 1))

    def test_um_lote_que_nao_comecou_tenta_se_outra_vez_e_por_fim_diz_se(self) -> None:
        antigo = {"pedido": "lote-65", "digest": digest("9"), "estado": medir.ACABOU, "publicado": "sim"}
        self.m.registo, self.m.lote = dict(antigo), [(2, "")]
        for _ in range(medir.TENTATIVAS - 1):
            self.assertEqual(self.medir(), 1)
            self.assertEqual({k: self.m.registo[k] for k in antigo}, antigo)
            self.assertEqual(self.m.comentarios, [])
        self.assertEqual(self.medir(), 1)
        self.assertIn("saiu com 2", self.m.comentarios[0])
        self.assertEqual(self.medir(), 0)
        self.assertEqual(len(self.m.lotes), medir.TENTATIVAS)

    def test_o_que_se_recusou_por_azar_mede_na_volta_seguinte(self) -> None:
        self.m.lote = [(2, ""), (0, "Todas correram.\n")]
        self.assertEqual([self.medir(), self.medir(), self.medir()], [1, 0, 0])
        self.assertEqual((len(self.m.lotes), len(self.m.comentarios)), (2, 1))
        self.assertNotIn("tentativas", self.m.registo)

    def test_uma_medicao_vermelha_publica_se_e_sai_1(self) -> None:
        for lote in ((1, "| `frases` | falhou |"), (1, ""), (2, "Parou")):
            with self.subTest(lote=lote):
                self.m = Mundo(self.m.pasta)
                self.m.lote = [lote]
                self.assertEqual(self.medir(), 1)
                self.assertEqual((len(self.m.comentarios), self.m.registo["publicado"]), (1, "sim"))

    def test_um_pedido_que_nao_serve_diz_se_uma_vez(self) -> None:
        self.m.pedido = ([], "medicoes.json: nao conheco `x`")
        self.assertEqual([self.medir(), self.medir()], [1, 0])
        self.assertEqual((self.m.lotes, len(self.m.comentarios)), ([], 1))
        self.assertIn("nao conheco `x`", self.m.comentarios[0])

    def test_sem_gravar_que_comecou_nao_mede(self) -> None:
        self.m.grava = 99
        self.assertEqual(self.medir(), 2)
        self.assertEqual((self.m.lotes, self.m.comentarios), ([], []))


class TestDeVerdade(unittest.TestCase):
    """O que o duplo esconde: o pedido lido desta árvore, o lote num processo, e o pedido HTTP."""

    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))
        self.pasta = Path(pasta.name)

    def test_o_pedido_desta_arvore(self) -> None:
        self.assertEqual(medir.ler_o_pedido(RAIZ), (json.loads((RAIZ / "infra/k3s/staging/medicoes.json").read_text()), ""))
        self.assertTrue(medir.ler_o_pedido(self.pasta / "nada")[1] if (self.pasta / "nada/tools").mkdir(parents=True) is None else "")

    def test_so_a_recusa_do_proprio_ficheiro_sai_para_o_comentario(self) -> None:
        for erro, dito in (("Traceback\nOSError: 10.0.0.1 999900000001", "o porquê está no registo do Pod"),
                           (f"recusado: {medir.PEDIDO}: nao conheco `x`", f"{medir.PEDIDO}: nao conheco `x`")):
            with mock.patch.object(medir.subprocess, "run", return_value=subprocess.CompletedProcess([], 2, "", erro)):
                self.assertEqual(medir.ler_o_pedido(self.pasta), ([], dito))

    def test_o_lote_corre_a_arvore_com_o_k3s_do_atalho(self) -> None:
        """Uma árvore de imitação: o `k3s kubectl X` dela chega ao `kubectl` com o kubeconfig, e o relatório volta."""
        modulo = self.pasta / "arvore/tools/k3s_staging"
        modulo.mkdir(parents=True)
        (modulo / "__init__.py").touch()
        (modulo / "__main__.py").write_text(
            "import subprocess, sys, pathlib\n"
            "a = sys.argv\n"
            "dito = subprocess.run(['k3s', 'kubectl', 'get', 'a b'], capture_output=True, text=True).stdout\n"
            "pathlib.Path(a[a.index('--relatorio') + 1]).write_text(dito + ' '.join(a[3:12]))\nsys.exit(1)\n", encoding="utf-8")
        falso = self.pasta / "falso"
        falso.mkdir()
        kubectl = falso / "kubectl"
        kubectl.write_text('#!/bin/sh\nprintf "[%s]" "$@"\n', encoding="utf-8")
        kubectl.chmod(kubectl.stat().st_mode | stat.S_IXUSR)
        with mock.patch.dict("os.environ", {"PATH": f"{falso}:/usr/bin:/bin"}):
            codigo, texto = medir.medir_o_lote(self.pasta / "arvore", "/c/kubeconfig", ["frases", "menu"], self.pasta)
        self.assertEqual(codigo, 1)
        self.assertIn("[--kubeconfig][/c/kubeconfig][--context][kamba-release][get][a b]", texto)
        self.assertIn("lote --medicoes frases,menu --ambiente staging --ssh aqui --chave /dev/null", texto)

    def test_uma_ordem_para_parar_chega_ao_lote_e_o_relatorio_volta(self) -> None:
        """A cadeia verdadeira por baixo do `medir`: o `cli` do lote desta árvore e um guião que repõe antes de sair."""
        modulo = self.pasta / "arvore/tools/k3s_staging"
        modulo.mkdir(parents=True)
        (modulo / "__init__.py").touch()
        guiao = "import os, signal, time\ntry:\n    os.kill(int(os.environ['O_MEDIR']), signal.SIGTERM)\n    time.sleep(30)\nfinally:\n    print('reposto')\n"
        (modulo / "__main__.py").write_text(
            f"import pathlib, sys\nsys.path.insert(0, {str(RAIZ / 'tools')!r})\ndel sys.modules['k3s_staging']\n"
            "import contextlib, io\nfrom k3s_staging import valores\nvalores.esperar_pelo_guiao()\nsaida = io.StringIO()\n"
            f"with contextlib.redirect_stdout(saida):\n    codigo = valores.correr_no_no(valores.DAQUI, {guiao!r})\n"
            "pathlib.Path(sys.argv[sys.argv.index('--relatorio') + 1]).write_text(f'{codigo} {valores.parado()} {saida.getvalue()}')\n",
            encoding="utf-8")
        with mock.patch.dict("os.environ", {"O_MEDIR": str(os.getpid())}):
            self.assertEqual(medir.medir_o_lote(self.pasta / "arvore", "/c", ["frases"], self.pasta), (0, "143 True reposto\n"))

    def test_o_comentario(self) -> None:
        vistos: list[tuple] = []
        respostas = [201, 201, 401, 200]

        validades = ["2027-03-30 12:00:00 UTC", ""]

        class Servidor(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                self.send_response(200)
                self.send_header("github-authentication-token-expiration", validades[0] if len(respostas) == 4 else validades[1])
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                corpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                vistos.append((self.path, self.headers["Authorization"], corpo))
                self.send_response(respostas.pop(0))
                self.end_headers()

            def log_message(self, *_: object) -> None:
                pass

        servidor = http.server.HTTPServer(("127.0.0.1", 0), Servidor)
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        chave = self.pasta / "chave"
        chave.write_text("valor\n", encoding="utf-8")
        with mock.patch.object(medir, "API_DO_GITHUB", f"http://127.0.0.1:{servidor.server_port}"), \
                mock.patch.dict("os.environ", {"no_proxy": "127.0.0.1"}):
            medir.comentar("d/r", 819, chave, "olá")
            medir.comentar("d/r", 819, chave, "olá")
            for _ in range(2):
                with self.assertRaises(OSError):
                    medir.comentar("d/r", 819, chave, "olá")
            for ma in (" \n", "valor\nnota", "valor nota", "valór"):
                chave.write_text(ma, encoding="utf-8")
                with self.subTest(ma=ma), self.assertRaises(OSError) as visto:
                    medir.comentar("d/r", 819, chave, "olá")
                self.assertNotIn("nota", str(visto.exception))
        self.assertEqual(vistos[0], ("/repos/d/r/issues/819/comments", "Bearer valor", {"body": "olá\n" + medir.LINHA_DA_CHAVE.format(dia="2027-03-30")}))
        self.assertIn("não disse quando caduca", vistos[1][2]["body"])
        self.assertEqual(len(vistos), 4)


class TestManifesto(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.itens = yaml_estrito.ler(MANIFESTO.read_text(encoding="utf-8"))["items"]

    def do_tipo(self, tipo: str) -> list[dict]:
        return [o for o in self.itens if o["kind"] == tipo]

    def test_a_conta_so_tem_role_e_nada_que_pare_apague_ou_leia_segredos(self) -> None:
        self.assertEqual(self.do_tipo("ClusterRole") + self.do_tipo("ClusterRoleBinding") + self.do_tipo("Secret"), [])
        self.assertEqual({o["metadata"]["namespace"] for o in self.do_tipo("Role")}, {"kamba-staging", "kube-system"})
        for role in self.do_tipo("Role"):
            for regra in role["rules"]:
                self.assertNotIn("secrets", regra["resources"])
                self.assertNotIn("*", regra["verbs"] + regra["resources"] + regra["apiGroups"])
                self.assertFalse({"delete", "update", "deletecollection"} & set(regra["verbs"]))
                if "create" in regra["verbs"]:
                    self.assertEqual(regra["resources"], ["pods/exec"])
                if "patch" in regra["verbs"]:
                    self.assertEqual((regra["resources"], regra["resourceNames"]),
                                     (["configmaps"], [reserva.NOME, medir.REGISTO, "kamba-dono-desviado"]))
        for ligacao in self.do_tipo("RoleBinding"):
            self.assertEqual(ligacao["subjects"], [{"kind": "ServiceAccount", "name": "medidor", "namespace": "kamba-medir"}])
            self.assertEqual(ligacao["roleRef"]["kind"], "Role")

    def test_o_que_a_conta_escreve_ja_existe(self) -> None:
        self.assertEqual({o["metadata"]["name"] for o in self.do_tipo("ConfigMap")}, {medir.REGISTO, "kamba-dono-desviado"})
        self.assertFalse(any("data" in o for o in self.do_tipo("ConfigMap")))

    def test_o_cronjob(self) -> None:
        (cron,) = self.do_tipo("CronJob")
        self.assertEqual(cron["spec"]["concurrencyPolicy"], "Forbid")
        trabalho = cron["spec"]["jobTemplate"]["spec"]
        self.assertEqual(trabalho["backoffLimit"], 0)
        pod = trabalho["template"]["spec"]
        self.assertEqual((pod["serviceAccountName"], pod["restartPolicy"]), ("medidor", "Never"))
        (contentor,) = pod["containers"]
        self.assertEqual(contentor["securityContext"], puxar.gerar.endurecimento(65534, 65534))
        self.assertEqual(pod["securityContext"], puxar.gerar.do_pod(65534))
        self.assertNotIn("image", contentor)
        (conta,) = self.do_tipo("ServiceAccount")
        self.assertIs(conta["automountServiceAccountToken"], False)
        # A chave entra por ficheiro, e nunca pelo ambiente nem pela linha de comandos.
        self.assertEqual([e["name"] for e in contentor["env"]], ["HOME"])
        (segredo,) = [v["secret"] for v in pod["volumes"] if "secret" in v]
        self.assertEqual((segredo["secretName"], segredo["optional"], segredo["defaultMode"]), ("medir-github", True, 0o440))
        self.assertGreaterEqual(trabalho["activeDeadlineSeconds"] - medir.PRAZO_S, 1200)
        self.assertGreaterEqual(pod["terminationGracePeriodSeconds"] - valores.ESPERA_DA_REPOSICAO_S, 120)
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))
        with mock.patch.object(medir, "medir", return_value=0) as chamado:
            self.assertEqual(cli.main(contentor["command"][3:]), 0)
        opcoes = chamado.call_args.args[0]
        self.assertEqual((opcoes.repositorio, opcoes.chave_do_github), ("albinoJimy/kamba-plataforma", "/run/kamba/github/chave"))
        self.assertIn(opcoes.chave_do_github.rsplit("/", 1)[0], [m["mountPath"] for m in contentor["volumeMounts"]])
        puxador = next(o for o in yaml_estrito.ler((RAIZ / "infra/k3s/release/puxar.yaml").read_text(encoding="utf-8"))["items"]
                       if o["kind"] == "CronJob")
        do_puxar = puxador["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["command"]
        self.assertEqual([opcoes.referencia, opcoes.identidade], [do_puxar[5], do_puxar[7]])

    def test_a_rede_nega_por_omissao(self) -> None:
        (politica,) = self.do_tipo("NetworkPolicy")
        self.assertEqual((politica["metadata"]["namespace"], politica["spec"]["podSelector"]), ("kamba-medir", {}))
        self.assertEqual(politica["spec"]["policyTypes"], ["Ingress", "Egress"])
        self.assertNotIn("ingress", politica["spec"])
        self.assertEqual({p["port"] for r in politica["spec"]["egress"] for p in r["ports"]}, {53, 443, 6443})

    def test_a_referencia_e_so_o_repositorio(self) -> None:
        for referencia in ("ghcr.io/d/release:staging", f"ghcr.io/d/release@{D}"):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["medir", "--referencia", referencia, "--identidade", "i", "--repositorio", "d/r",
                                           "--assunto", "1", "--chave-do-github", "f"]), 2)


if __name__ == "__main__":
    sys.exit(unittest.main())
