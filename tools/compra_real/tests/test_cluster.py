"""A conferencia das pecas, a saude, as travas e o Job das leituras (KAM-281, criterios 3 e 4).

A corrida invalida por uma peca emulada prova-se aqui de ponta a ponta pelo CLI, com um
cluster falso: o `inicio` acusa a peca e sai com 1, o `medir` classifica a corrida
`invalido` e o `exportar` da a campanha `invalido`, e nao verde. O controlo e a mesma
campanha sem a peca, que da verde pelo CLI.
"""

from __future__ import annotations

import collections
import copy
import io
import json
import os
import subprocess
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from compra_real import base, cli, cluster
from compra_real.tests.test_classificar import VERDE
from k3s_staging import aplicar, fonte, gerar, lint

RAIZ = Path(__file__).resolve().parents[3]
SANDBOX = cluster.base_do_facilitador(RAIZ)


def imagens_falsas() -> dict[str, str]:
    """Uma imagem por *digest* para cada origem que os manifestos pedem, e a da base."""
    origens = {
        o["metadata"].get("annotations", {}).get(gerar.ORIGEM)
        for objectos in lint.ler(RAIZ).values() for o in objectos if o.get("kind") in ("Deployment", "CronJob")
    } | {aplicar.DB}
    return {o: f"registo.local/{o.split('/')[1]}@sha256:{'a' * 64}" for o in origens if o}


IMAGENS = imagens_falsas()
ESPERADO = cluster.versionado(RAIZ, IMAGENS)
SERVICOS = fonte.ler(RAIZ)
MARCAS = collections.defaultdict(lambda: "x")


def vivos(tipo: str = "Deployment") -> list[dict]:
    """As cargas de um tipo como o cluster as devolveria: as versionadas, com a imagem e o estado.

    Os `CronJob` (KAM-280) levam a imagem no Pod do `jobTemplate`, como no `aplicar.completar`.
    """
    resultado = []
    for objectos in lint.ler(RAIZ).values():
        for o in objectos:
            if o.get("kind") == tipo:
                d = copy.deepcopy(o)
                modelo = d["spec"]["jobTemplate"]["spec"] if tipo == "CronJob" else d["spec"]
                # As imagens que o proprio `aplicar` poe, e nao uma copia da regra dele (KAM-459).
                completo = aplicar.completar(d, IMAGENS, "192.0.2.53", MARCAS, SERVICOS["postgres"].imagem)
                do_aplicar = completo["spec"]["jobTemplate"]["spec"] if tipo == "CronJob" else completo["spec"]
                for lista in ("containers", "initContainers"):
                    for c, posto in zip(modelo["template"]["spec"].get(lista, []), do_aplicar["template"]["spec"].get(lista, [])):
                        if "image" in posto:
                            c["image"] = posto["image"]
                if tipo == "Deployment":
                    d["status"] = {"readyReplicas": d["spec"].get("replicas", 1)}
                resultado.append(d)
    return resultado


def mapas() -> list[dict]:
    return [{"metadata": {"name": n}, "data": dict(d)} for n, d in ESPERADO.configmaps.items()]


def pod(servico: str, uid: str, reinicios: int = 0, dono: str = "ReplicaSet", imagem: str = "x") -> dict:
    return {
        "metadata": {"name": f"{servico}-{uid}", "uid": uid, "labels": {gerar.NOME: servico},
                     "ownerReferences": [{"kind": dono}]},
        "spec": {"containers": [{"image": imagem}]},
        "status": {"containerStatuses": [{"restartCount": reinicios}]},
    }


class TestConferir(unittest.TestCase):
    def setUp(self):
        self.deps = vivos()
        self.mapas = mapas()
        self.pods = [pod(d["metadata"]["name"], str(i)) for i, d in enumerate(self.deps)]
        self.cronjobs = vivos("CronJob")

    def conferir(self):
        cargas = {"deployments": self.deps, "statefulsets": [], "daemonsets": [], "cronjobs": self.cronjobs}
        return cluster.conferir(cargas, self.mapas, self.pods, ESPERADO, SANDBOX)

    def dep(self, nome: str) -> dict:
        return next(d for d in self.deps if d["metadata"]["name"] == nome)

    def contentor(self, nome: str) -> dict:
        return self.dep(nome)["spec"]["template"]["spec"]["containers"][0]

    def test_a_pilha_versionada_nao_tem_achados(self):
        self.assertGreater(len(ESPERADO.cargas), 20)
        self.assertGreater(len(ESPERADO.configmaps), 20)
        self.assertEqual(self.conferir(), [])

    def test_o_nome_publico_escrito_pelo_aplicar_nao_e_um_achado(self):
        """KAM-522: a entrada que o cluster diz ter entra no esperado, e outra continua a ser um achado."""
        def com(nome: str) -> cluster.Versionado:
            lido = subprocess.CompletedProcess([], 0, nome, "")
            return cluster.versionado(RAIZ, IMAGENS, types.SimpleNamespace(tentar=lambda *_: lido))

        escritos = com("loja.exemplo.test")
        self.mapas = [{"metadata": {"name": n}, "data": dict(d)} for n, d in escritos.configmaps.items()]
        cargas = {"deployments": self.deps, "statefulsets": [], "daemonsets": [], "cronjobs": self.cronjobs}
        self.assertEqual(cluster.conferir(cargas, self.mapas, self.pods, escritos, SANDBOX), [])
        self.assertEqual({a.onde for a in cluster.conferir(cargas, self.mapas, self.pods, com("outra.exemplo.test"), SANDBOX)},
                         {"configmap/prometheus-ficheiros", "configmap/proxy-saida-ficheiros"})

    def test_o_simulador_da_meta(self):
        falso = copy.deepcopy(self.deps[0])
        falso["metadata"]["name"] = "graph-falso"
        self.deps.append(falso)
        self.assertEqual([a.peca for a in self.conferir()], ["34"])

    def test_o_simulador_num_contentor_de_arranque(self):
        self.dep("agr")["spec"]["template"]["spec"]["initContainers"] = [{"name": "i", "image": "meta-sim:1"}]
        self.assertEqual([a.peca for a in self.conferir()], ["34"])

    def test_a_graph_trocada_por_variavel(self):
        self.contentor("worker-canal-consumidor").setdefault("env", []).append(
            {"name": cluster.VARIAVEL_DA_GRAPH, "value": "http://outro:1"})
        self.assertEqual([a.peca for a in self.conferir()], ["27"])

    def test_a_graph_numa_chave_de_um_configmap_por_envfrom(self):
        self.contentor("worker-canal-consumidor").setdefault("envFrom", []).append({"configMapRef": {"name": "x"}})
        self.mapas.append({"metadata": {"name": "x"}, "data": {cluster.VARIAVEL_DA_GRAPH: "http://outro:1"}})
        self.assertEqual(sorted(a.peca for a in self.conferir()), ["-", "27"])

    def test_o_facilitador_num_molde(self):
        molde = next(m for m in self.mapas if m["metadata"]["name"].endswith("-segredos"))
        chave = next(iter(molde["data"]))
        molde["data"][chave] += '\nKAMBA_PAY_PROXYPAY_BASE="http://facilitador-falso"\n'
        self.assertEqual([a.onde for a in self.conferir()], [f"configmap/{molde['metadata']['name']}"])

    def test_o_resolvedor_mudado(self):
        corefile = next(m for m in self.mapas if m["metadata"]["name"] == f"{gerar.DNS}-ficheiros")
        corefile["data"]["Corefile"] += "\nhosts { 10.0.0.1 graph.facebook.com }\n"
        self.assertEqual([a.onde for a in self.conferir()], [f"configmap/{gerar.DNS}-ficheiros"])

    def test_outro_programa_com_a_mesma_imagem(self):
        self.contentor("agr")["args"] = ["python", "-m", "outro"]
        achados = self.conferir()
        self.assertEqual([a.onde for a in achados], ["agr"])
        self.assertIn("args", achados[0].razao)

    def test_o_proxy_de_saida_trocado(self):
        for v in self.contentor("agr").get("env", []):
            if v["name"] in ("HTTPS_PROXY", "https_proxy"):
                v["value"] = "http://outro-proxy:3128"
        self.contentor("agr").setdefault("env", []).append({"name": "HTTPS_PROXY", "value": "http://outro:1"})
        self.assertEqual([a.onde for a in self.conferir()], ["agr"])

    def test_o_facilitador_fora_da_sandbox_e_o_adaptador_desligado(self):
        env = self.contentor("gwy").setdefault("env", [])
        env.append({"name": cluster.VARIAVEL_DO_FACILITADOR, "value": "http://facilitador-falso:8080"})
        env.append({"name": cluster.VARIAVEL_DO_ADAPTADOR, "value": "false"})
        self.assertEqual(sorted(a.peca for a in self.conferir()), ["16", "17", "17"])

    def test_outra_imagem(self):
        self.contentor("agr")["image"] = "outra/agr:latest"
        self.assertEqual([a.onde for a in self.conferir()], ["agr"])

    def test_cargas_a_mais_e_a_menos(self):
        extra = copy.deepcopy(self.deps[0])
        extra["metadata"]["name"] = "pagamentos-de-ensaio"
        self.deps = [d for d in self.deps if d["metadata"]["name"] != "agr"] + [extra]
        self.cronjobs.append({"metadata": {"name": "tarefa"}, "spec": {"jobTemplate": {"spec": {"template": {
            "spec": {"containers": [{"name": "t", "image": "y"}]}}}}}})
        self.assertEqual(sorted(a.onde for a in self.conferir()),
                         ["CronJob/tarefa", "Deployment/agr", "Deployment/pagamentos-de-ensaio"])

    def test_um_cronjob_versionado_com_outra_imagem(self):
        """Os `CronJob` do KAM-280 comparam-se pelo Pod do `jobTemplate`, como o `aplicar` os completa."""
        self.assertTrue(self.cronjobs)
        alvo = self.cronjobs[0]
        alvo["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["image"] = "outra@sha256:" + "b" * 64
        self.assertEqual([a.onde for a in self.conferir()], [alvo["metadata"]["name"]])
        self.cronjobs = self.cronjobs[1:]
        self.assertEqual([a.razao for a in self.conferir()], ["uma carga dos manifestos nao esta no cluster"])

    def test_um_pod_solto_e_um_passo(self):
        self.pods.append(pod("solto", "s", dono="Node"))
        self.pods.append(pod("passo-1", "p", dono="Job"))
        self.assertEqual([a.onde for a in self.conferir()], ["pod/solto-s"])
        self.pods.append(pod("passo-2", "q", dono="Job", imagem="meta-sim:1"))
        self.assertIn("34", [a.peca for a in self.conferir()])


class TestSaude(unittest.TestCase):
    def setUp(self):
        self.deps = vivos()
        self.pods = [pod(d["metadata"]["name"], f"u{i}") for i, d in enumerate(self.deps)]

    def test_verde(self):
        a = cluster.amostrar(self.deps, self.pods)
        self.assertEqual(a.sem_sonda, ())
        resumo = cluster.resumo_da_saude(a, a, 10)
        self.assertEqual((resumo["estado"], resumo["falhas"]), ("verde", []))

    def test_um_reinicio(self):
        a = cluster.amostrar(self.deps, self.pods)
        b = cluster.amostrar(self.deps, self.pods[:-1] + [pod("agr", self.pods[-1]["metadata"]["uid"], 1)])
        self.assertEqual(cluster.resumo_da_saude(a, b, 10)["estado"], "vermelho")

    def test_um_pod_trocado(self):
        a = cluster.amostrar(self.deps, self.pods)
        b = cluster.amostrar(self.deps, self.pods[:-1] + [pod("agr", "novo")])
        self.assertIn("trocados", " ".join(cluster.julgar_saude(a, b)))

    def test_uma_replica_por_pronta(self):
        deps = copy.deepcopy(self.deps)
        deps[0]["status"] = {"readyReplicas": 0}
        a = cluster.amostrar(deps, self.pods)
        self.assertEqual(cluster.resumo_da_saude(a, a, 10)["estado"], "vermelho")

    def test_um_servico_sem_sonda(self):
        deps = copy.deepcopy(self.deps)
        deps[0]["spec"]["template"]["spec"]["containers"][0].pop("readinessProbe")
        a = cluster.amostrar(deps, self.pods)
        self.assertEqual(cluster.resumo_da_saude(a, a, 10)["estado"], "vermelho")

    def test_menos_de_dez_minutos(self):
        a = cluster.amostrar(self.deps, self.pods)
        self.assertIn("min entre as amostras", " ".join(cluster.resumo_da_saude(a, a, 9.9)["falhas"]))

    def test_os_pods_dos_passos_nao_contam(self):
        a = cluster.amostrar(self.deps, self.pods + [pod("passo-1", "j", 3, dono="Job")])
        self.assertEqual(cluster.resumo_da_saude(a, a, 10)["reinicios"], 0)


class ClusterFalso:
    """O `kubectl`, com o que a pilha teria. Falha o ensaio se lhe pedirem um Secret."""

    def __init__(self, deployments: list[dict], ambiente: str = "staging", leituras=None) -> None:
        self.deployments = deployments
        self.ambiente = ambiente
        self.leituras = leituras or {}
        self.pedidos: list[tuple[str, ...]] = []
        self.aplicados: list[dict] = []
        self.jobs: set[str] = set()
        #: O que o comando da sandbox responde no Pod do `pay` (KAM-297): saida e stdout.
        self.sandbox: tuple[int, str] = (0, "")
        self.execs: list[tuple[str, ...]] = []

    def __call__(self, kubeconfig, contexto, espera):
        return self

    def correr(self, *args: str, entrada=None, tempo=1800) -> subprocess.CompletedProcess:
        if args[:2] != ("exec", "deployment/pay"):
            raise AssertionError(f"correr inesperado: {args}")
        self.execs.append(args)
        saida, texto = self.sandbox
        return subprocess.CompletedProcess(args, saida, texto, "um erro com a chave abcdefghijklmnopqrstu0123")

    def tentar(self, *args, **_):
        self.exigir(*args)
        return subprocess.CompletedProcess(args, 0, "", "")

    def aplicar(self, objectos):
        for o in objectos:
            if o["kind"] == "Secret":
                raise AssertionError("o Job das leituras nao escreve Secrets")
            if o["kind"] == "Job":
                self.jobs.add(o["metadata"]["name"])
        self.aplicados += objectos

    def exigir(self, *args: str, **_) -> str:
        self.pedidos.append(args)
        if "secret" in args or "secrets" in args:
            raise AssertionError("a medicao nunca pede um Secret")
        if args[:2] == ("get", "configmap") and aplicar.IDENTIDADE in args:
            return self.ambiente
        if args[:2] == ("get", "configmap"):  # o dos nomes do Secret (KAM-294)
            return json.dumps({"data": {"nomes": " ".join(self.nomes), "versao": "1"}})
        if args[:2] == ("get", "service"):
            return "10.0.0.10"
        if args[:2] == ("get", "ingress"):
            return ""
        if args[:2] == ("get", "deployments"):
            return json.dumps({"items": self.deployments})
        if args[:2] == ("get", "configmaps"):
            return json.dumps({"items": mapas()})
        if args[:2] == ("get", "cronjobs"):
            return json.dumps({"items": vivos("CronJob")})
        if args[:2] in (("get", "statefulsets"), ("get", "daemonsets")):
            return json.dumps({"items": []})
        if args[:2] == ("get", "pods"):
            return json.dumps({"items": [pod(d["metadata"]["name"], d["metadata"]["name"]) for d in self.deployments]})
        if args[:2] == ("get", "job"):
            return json.dumps({"status": {"succeeded": 1}})
        if args[0] == "logs":
            return "linha do arranque\n" + json.dumps(self.leituras.get("resposta", {}))
        if args[0] == "delete":
            if args[1] == "job":
                self.jobs.discard(args[2])
            return ""
        raise AssertionError(f"pedido inesperado: {args}")

    @property
    def nomes(self) -> list[str]:
        from k3s_staging import fonte, valores

        return sorted(valores.Classificacao(RAIZ, fonte.ler(RAIZ), valores.Configuracao(RAIZ)).base)


class TestJobDasLeituras(unittest.TestCase):
    def test_compra_n_sem_secret_e_apagado(self):
        falso = ClusterFalso([], leituras={"resposta": {"desde": "x"}})
        with tempfile.TemporaryDirectory() as pasta:
            imagens = Path(pasta) / "imagens.json"
            imagens.write_text(json.dumps(IMAGENS), encoding="utf-8")
            from k3s_staging import valores

            lido = cluster.ler_base(RAIZ, falso, valores.Configuracao(RAIZ), imagens, "inicio")
        self.assertEqual(lido, {"desde": "x"})
        jobs = [o["metadata"]["name"] for o in falso.aplicados if o["kind"] == "Job"]
        self.assertEqual(jobs, ["compra-1"])
        self.assertEqual(falso.jobs, set(), "o Job ficou no cluster")
        apagados = [p[2] for p in falso.pedidos if p[0] == "delete"]
        self.assertIn("compra-1-segredos", apagados)
        job = next(o for o in falso.aplicados if o["kind"] == "Job")
        self.assertIn(json.dumps(cluster.FONTE.read_text(encoding="utf-8"))[1:-1], json.dumps(job))
        molde = next(o for o in falso.aplicados if o["kind"] == "ConfigMap")
        texto = json.dumps(molde)
        for nome in cluster.DA_BASE[1:]:
            self.assertIn(nome, texto)
        self.assertNotIn("POSTGRES_PASSWORD", texto)


class TestTravas(unittest.TestCase):
    def setUp(self):
        self.pasta = tempfile.TemporaryDirectory()
        self.kube = Path(self.pasta.name) / "kubeconfig"
        self.kube.write_text("{}", encoding="utf-8")

    def tearDown(self):
        self.pasta.cleanup()

    def abrir(self, ambiente="staging", cluster_de=None, processo=None):
        return cluster.abrir(RAIZ, ambiente, self.kube, "c", 1, cluster_de or ClusterFalso([]), processo or {})

    def test_so_staging(self):
        for outro in ("prod", "dev"):
            with self.subTest(outro), self.assertRaises(cluster.Recusado):
                self.abrir(outro)

    def test_o_processo_nao_diz_outro(self):
        with self.assertRaises(cluster.Recusado):
            self.abrir(processo={"KAMBA_ENV": "prod"})

    def test_o_cluster_diz_outro(self):
        with self.assertRaises(cluster.Recusado):
            self.abrir(cluster_de=ClusterFalso([], ambiente="prod"))

    def test_o_kubeconfig_da_maquina(self):
        with mock.patch.dict(os.environ, {"KUBECONFIG": str(self.kube)}), self.assertRaises(cluster.Recusado):
            self.abrir()


class Campanha(unittest.TestCase):
    """O CLI de ponta a ponta, com o cluster falso e as leituras da base substituidas."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        raiz_tmp = Path(self.tmp.name)
        self.kube = raiz_tmp / "kubeconfig"
        self.kube.write_text("{}", encoding="utf-8")
        self.pasta = raiz_tmp / "campanha"
        self.falso = ClusterFalso(vivos())
        self.stock = {"stg-cabo": {"quantidade": 20, "reservada": 0, "disponivel": 20},
                      "stg-carregador": {"quantidade": 20, "reservada": 0, "disponivel": 20}}
        self.vista = "REF"

    def tearDown(self):
        self.tmp.cleanup()

    def ler_base(self, raiz, c, conf, de, passo, *args):
        if passo == "inicio":
            return {"desde": "2026-12-02T13:00:00.000000Z", "tenant_id": "t", "stock": copy.deepcopy(self.stock)}
        medido = copy.deepcopy(VERDE)
        medido["encomenda"]["referencias_pagas"] = [base.resumo("REF", args[1])]
        return medido

    def correr(self, comando, *extra, entrada=None):
        comuns = ["--ambiente", "staging", "--kubeconfig", str(self.kube), "--contexto", "c", "--pasta", str(self.pasta)]
        with mock.patch.object(cluster, "esperado_da_arvore", lambda raiz, de, _: ESPERADO), \
             mock.patch.object(cluster, "ler_base", self.ler_base), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KAMBA_ENV", None)
            os.environ.pop("KAMBA_AMBIENTE", None)
            if comando == "saude":
                opcoes = cli.analisador().parse_args(["--root", str(RAIZ), "saude", *comuns])
                relogio = iter([0.0, 600.0])
                return cli.saude(RAIZ, opcoes, self.falso, dormir=lambda s: None, relogio=lambda: next(relogio))
            return cli.main(["--root", str(RAIZ), comando, *comuns, *extra], cluster_de=self.falso, entrada=entrada)

    def corrida(self, vista="REF\n"):
        self.assertEqual(self.correr("inicio"), 0)
        return self.correr("medir", "--referencia-stdin", entrada=io.StringIO(vista))

    def exportar(self) -> str:
        saida = Path(self.tmp.name) / "campanha.json"
        cli.main(["--root", str(RAIZ), "exportar", "--pasta", str(self.pasta), "--saida", str(saida)])
        return json.loads(saida.read_text(encoding="utf-8"))["campanha"]["estado"]

    def emular(self):
        consumidor = next(d for d in self.falso.deployments if d["metadata"]["name"] == "worker-canal-consumidor")
        consumidor["spec"]["template"]["spec"]["containers"][0].setdefault("env", []).append(
            {"name": cluster.VARIAVEL_DA_GRAPH, "value": "http://graph-de-ensaio:1"})


class TestPagamentoSimulado(Campanha):
    """KAM-297: o `pagar` e o `cancelamento`, pelo CLI, com o Pod do `pay` falso."""

    PAGO = ["sandbox_cobranca_emitida", "sandbox_post_payments_200", "sandbox_pagar_aceite"]

    def responder(self, saida: int, outcomes: list[str]) -> None:
        """O stdout do comando: linhas do *logger* do `pay`, entre outras que nao sao dele."""
        linhas = ["o node escreveu isto antes",
                  json.dumps({"level": "info", "svc": "outro", "outcome": "sandbox_pagar_aceite"}),
                  json.dumps({"level": "info", "svc": "pay", "outcome": "cofre_indisponivel_no_arranque"})]
        linhas += [json.dumps({"ts": "2026-12-04T00:00:00.000Z", "level": "info", "svc": "pay", "outcome": o})
                   for o in outcomes]
        self.falso.sandbox = (saida, "\n".join(linhas) + "\n")

    def test_paga_a_corrida_aberta_pelo_pod_do_pay(self):
        self.assertEqual(self.correr("inicio"), 0)
        self.responder(0, self.PAGO)
        self.assertEqual(self.correr("pagar"), 0)
        (exe,) = self.falso.execs
        self.assertEqual(exe[: len(cluster.NO_POD_DO_PAY)], cluster.NO_POD_DO_PAY)
        self.assertEqual(exe[len(cluster.NO_POD_DO_PAY):], ("pagar", "--loja", base.TENANT))
        gravado = json.loads((self.pasta / "corrida-1.pagamento.json").read_text(encoding="utf-8"))
        self.assertEqual(gravado, {"outcomes": self.PAGO, "corrida": 1})
        # Uma corrida paga-se uma vez.
        self.assertEqual(self.correr("pagar"), 2)
        self.assertEqual(len(self.falso.execs), 1)

    def test_a_cobranca_nomeada_vai_ao_comando(self):
        self.assertEqual(self.correr("inicio"), 0)
        self.responder(0, self.PAGO)
        cobranca = "00000000-0000-4000-8000-000000000297"
        self.assertEqual(self.correr("pagar", "--cobranca", cobranca), 0)
        self.assertEqual(self.falso.execs[0][-2:], ("--cobranca", cobranca))

    def test_a_cobranca_que_nao_e_uuid_nao_chega_ao_cluster(self):
        self.assertEqual(self.correr("inicio"), 0)
        with self.assertRaises(SystemExit), mock.patch("sys.stderr", io.StringIO()):
            self.correr("pagar", "--cobranca", "1; rm -rf /")
        self.assertEqual(self.falso.execs, [])

    def test_sem_corrida_aberta_recusa_sem_ir_ao_cluster(self):
        self.assertEqual(self.correr("pagar"), 2)
        self.assertEqual(self.falso.pedidos, [])

    def test_fora_de_staging_recusa_sem_ir_ao_cluster(self):
        self.assertEqual(self.correr("inicio"), 0)
        pedidos = len(self.falso.pedidos)
        comuns = ["--ambiente", "prod", "--kubeconfig", str(self.kube), "--contexto", "c", "--pasta", str(self.pasta)]
        for comando in ("pagar", "cancelamento"):
            with self.subTest(comando):
                self.assertEqual(cli.main(["--root", str(RAIZ), comando, *comuns], cluster_de=self.falso), 2)
        self.assertEqual(len(self.falso.pedidos), pedidos)
        self.assertEqual(self.falso.execs, [])

    def test_o_cluster_que_nao_e_de_staging_recusa_antes_do_exec(self):
        self.assertEqual(self.correr("inicio"), 0)
        self.falso.ambiente = "prod"
        self.assertEqual(self.correr("pagar"), 2)
        self.assertEqual(self.falso.execs, [])

    def test_a_recusa_do_comando_fora_da_sandbox_nao_grava(self):
        self.assertEqual(self.correr("inicio"), 0)
        self.responder(2, ["sandbox_recusado_fora_da_sandbox"])
        with mock.patch("sys.stderr", io.StringIO()) as erro:
            self.assertEqual(self.correr("pagar"), 2)
        self.assertIn("sandbox_recusado_fora_da_sandbox", erro.getvalue())
        self.assertFalse((self.pasta / "corrida-1.pagamento.json").exists())

    def test_o_pagamento_recusado_pela_sandbox_nao_grava_e_pode_repetir(self):
        self.assertEqual(self.correr("inicio"), 0)
        self.responder(1, ["sandbox_cobranca_emitida", "sandbox_post_payments_404", "sandbox_pagar_recusado"])
        self.assertEqual(self.correr("pagar"), 1)
        self.assertFalse((self.pasta / "corrida-1.pagamento.json").exists())
        self.responder(0, self.PAGO)
        self.assertEqual(self.correr("pagar"), 0)

    def test_uma_resposta_que_nao_e_a_linha_e_falha_redigida(self):
        self.assertEqual(self.correr("inicio"), 0)
        self.falso.sandbox = (1, "Error: Cannot find module services/pay/src/sandbox.ts\n")
        with mock.patch("sys.stderr", io.StringIO()) as erro:
            self.assertEqual(self.correr("pagar"), 1)
        self.assertIn("nao respondeu", erro.getvalue())
        self.assertNotIn("abcdefghijklmnopqrstu0123", erro.getvalue())

    def test_sem_desfecho_do_comando_e_falha(self):
        """Linhas do `pay` sem o `outcome` que fecha (um pedido a meio, e o processo morreu)."""
        self.assertEqual(self.correr("inicio"), 0)
        self.responder(0, ["sandbox_cobranca_emitida", "sandbox_post_payments_200"])
        with mock.patch("sys.stderr", io.StringIO()) as erro:
            self.assertEqual(self.correr("pagar"), 1)
        self.assertIn("nao respondeu", erro.getvalue())
        self.assertFalse((self.pasta / "corrida-1.pagamento.json").exists())

    def test_o_tempo_esgotado_e_falha(self):
        self.assertEqual(self.correr("inicio"), 0)

        def lento(*args, **_):
            raise subprocess.TimeoutExpired(args, 1)

        with mock.patch.object(self.falso, "correr", lento), mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(self.correr("pagar"), 1)

    def test_o_cancelamento_grava_cada_medicao(self):
        pedidos = ["sandbox_post_reference_ids_200", "sandbox_put_references_204", "sandbox_post_payments_200",
                   "sandbox_delete_references_204"]
        self.responder(0, pedidos + ["sandbox_delete_references_404", "sandbox_post_payments_404",
                                     "sandbox_get_payments_200", "sandbox_delete_payments_204",
                                     "sandbox_fila_limpa", "sandbox_cancelamento_verificado"])
        self.assertEqual(self.correr("cancelamento"), 0)
        self.responder(1, pedidos + ["sandbox_delete_references_204", "sandbox_post_payments_200",
                                     "sandbox_get_payments_503", "sandbox_fila_por_limpar",
                                     "sandbox_cancelamento_nao_cancela"])
        with mock.patch("sys.stdout", io.StringIO()) as saida:
            self.assertEqual(self.correr("cancelamento"), 1)
        self.assertIn("nao sao de cobranca nossa", saida.getvalue())
        um = json.loads((self.pasta / "cancelamento-1.json").read_text(encoding="utf-8"))
        dois = json.loads((self.pasta / "cancelamento-2.json").read_text(encoding="utf-8"))
        self.assertEqual((um["saida"], dois["saida"]), (0, 1))
        self.assertEqual(um["outcomes"][-1], "sandbox_cancelamento_verificado")
        self.assertEqual(self.falso.execs[0][len(cluster.NO_POD_DO_PAY):], ("cancelamento", "--loja", base.TENANT))

    def test_o_cancelamento_recusado_nao_grava(self):
        self.responder(2, ["sandbox_recusado_chave_vazia"])
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(self.correr("cancelamento"), 2)
        self.assertEqual(list(self.pasta.glob("cancelamento-*.json")), [])


class TestCorridaInvalida(Campanha):
    """O teste requerido: a corrida invalida por uma peca emulada, provada."""

    def test_a_peca_emulada_torna_a_campanha_invalida(self):
        self.emular()
        self.assertEqual(self.correr("conferir"), 1)
        self.assertEqual(self.correr("inicio"), 1)
        self.assertEqual(self.correr("medir", "--referencia-stdin", entrada=io.StringIO("REF\n")), 1)
        registo = json.loads((self.pasta / "corrida-1.json").read_text(encoding="utf-8"))
        self.assertEqual(registo["veredicto"]["estado"], "invalido")
        self.assertIs(registo["referencia_vista_igual"], True)
        self.assertNotIn("referencias_pagas", registo["medido"]["encomenda"])
        self.assertEqual(self.exportar(), "invalido")

    def test_a_peca_emulada_so_no_fim_da_corrida(self):
        self.assertEqual(self.correr("inicio"), 0)
        self.emular()
        self.assertEqual(self.correr("medir", "--referencia-stdin", entrada=io.StringIO("REF\n")), 1)
        registo = json.loads((self.pasta / "corrida-1.json").read_text(encoding="utf-8"))
        self.assertEqual(registo["veredicto"]["estado"], "invalido")

    def test_a_peca_emulada_so_no_inicio(self):
        self.emular()
        self.assertEqual(self.correr("inicio"), 1)
        consumidor = next(d for d in self.falso.deployments if d["metadata"]["name"] == "worker-canal-consumidor")
        consumidor["spec"]["template"]["spec"]["containers"][0]["env"].pop()
        self.assertEqual(self.correr("medir", "--referencia-stdin", entrada=io.StringIO("REF\n")), 1)
        registo = json.loads((self.pasta / "corrida-1.json").read_text(encoding="utf-8"))
        self.assertEqual(registo["veredicto"]["estado"], "invalido")


class TestCampanhaPeloCli(Campanha):
    def test_verde_com_tres_corridas(self):
        """O controlo: sem a peca, a campanha inteira da verde pelo CLI."""
        self.assertEqual(self.correr("conferir"), 0)
        self.assertEqual(self.correr("saude"), 0)
        for _ in range(3):
            self.assertEqual(self.corrida(), 0)
        self.assertEqual(self.exportar(), "verde")
        registo = json.loads((self.pasta / "corrida-1.inicio.json").read_text(encoding="utf-8"))
        self.assertRegex(registo["commit"], r"^[0-9a-f]{40}$")

    def test_a_referencia_vista_e_outra(self):
        self.assertEqual(self.correr("conferir"), 0)
        self.assertEqual(self.corrida(vista="OUTRA\n"), 1)
        registo = json.loads((self.pasta / "corrida-1.json").read_text(encoding="utf-8"))
        self.assertIs(registo["referencia_vista_igual"], False)
        self.assertEqual(registo["veredicto"]["estado"], "vermelho")

    def test_a_referencia_com_espacos_e_a_mesma(self):
        self.assertEqual(self.correr("conferir"), 0)
        self.assertEqual(self.corrida(vista=" R E F \n"), 0)

    def test_uma_corrida_apagada_da_pasta(self):
        self.assertEqual(self.correr("conferir"), 0)
        self.assertEqual(self.correr("saude"), 0)
        for _ in range(4):
            self.corrida()
        for nome in ("corrida-2.inicio.json", "corrida-2.json"):
            (self.pasta / nome).unlink()
        self.assertEqual(self.exportar(), "invalido")

    def test_sem_saude_nao_e_verde(self):
        self.assertEqual(self.correr("conferir"), 0)
        for _ in range(3):
            self.corrida()
        self.assertEqual(self.exportar(), "vermelho")

    def test_dados_reais_ditos_por_quem_testa(self):
        self.assertEqual(self.correr("inicio"), 0)
        self.assertEqual(self.correr("medir", "--referencia-stdin", "--dados-reais",
                                     entrada=io.StringIO("REF\n")), 1)

    def test_a_pasta_dentro_de_um_repositorio_recusa(self):
        self.pasta = RAIZ / "campanha-de-ensaio"
        self.assertEqual(self.correr("conferir"), 2)
        self.assertFalse(self.pasta.exists())

    def test_medir_sem_inicio_recusa(self):
        self.assertEqual(self.correr("medir"), 2)


if __name__ == "__main__":
    unittest.main()
