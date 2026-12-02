"""A conferencia das pecas, a saude e as travas (KAM-281, criterios 3 e 4).

A corrida invalida por uma peca emulada prova-se aqui de ponta a ponta pelo CLI, com um
cluster falso: o `inicio` acusa a peca e sai com 1, o `medir` classifica a corrida
`invalido` e o `exportar` da a campanha `invalido`, e nao verde.
"""

from __future__ import annotations

import copy
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from compra_real import cli, cluster
from compra_real.tests.test_classificar import VERDE
from k3s_staging import aplicar, gerar, lint

RAIZ = Path(__file__).resolve().parents[3]
SANDBOX = cluster.base_do_facilitador(RAIZ)


def imagens_falsas() -> dict[str, str]:
    """Uma imagem por *digest* para cada origem que os manifestos pedem."""
    origens = {
        o["metadata"].get("annotations", {}).get(gerar.ORIGEM)
        for objectos in lint.ler(RAIZ).values() for o in objectos if o.get("kind") == "Deployment"
    }
    return {o: f"registo.local/{o.split('/')[1]}@sha256:{'a' * 64}" for o in origens if o}


def vivos(esperados: dict[str, list[str]]) -> list[dict]:
    """Os Deployments como o cluster os devolveria, a partir dos versionados completos."""
    resultado = []
    for objectos in lint.ler(RAIZ).values():
        for o in objectos:
            if o.get("kind") == "Deployment":
                d = copy.deepcopy(o)
                for i, c in enumerate(d["spec"]["template"]["spec"]["containers"]):
                    c["image"] = esperados[d["metadata"]["name"]][i]
                d["status"] = {"readyReplicas": d["spec"].get("replicas", 1)}
                resultado.append(d)
    return resultado


class TestConferir(unittest.TestCase):
    def setUp(self):
        self.esperados = cluster.esperado(RAIZ, imagens_falsas())
        self.vivos = vivos(self.esperados)

    def conferir(self, deployments=None, configmaps=()):
        return cluster.conferir(deployments if deployments is not None else self.vivos, list(configmaps),
                                self.esperados, SANDBOX)

    def mudar(self, nome: str):
        d = next(d for d in self.vivos if d["metadata"]["name"] == nome)
        return d["spec"]["template"]["spec"]["containers"][0]

    def test_a_pilha_versionada_nao_tem_achados(self):
        self.assertGreater(len(self.esperados), 20)
        self.assertEqual(self.conferir(), [])

    def test_a_sandbox_e_a_do_env_yaml(self):
        self.assertEqual(cluster.base_do_facilitador(RAIZ), SANDBOX)

    def test_o_simulador_da_meta(self):
        falso = copy.deepcopy(self.vivos[0])
        falso["metadata"]["name"] = "graph-falso"
        self.assertEqual([a.peca for a in self.conferir(self.vivos + [falso])], ["34"])

    def test_a_graph_trocada_por_variavel(self):
        self.mudar("worker-canal-consumidor").setdefault("env", []).append(
            {"name": cluster.VARIAVEL_DA_GRAPH, "value": "http://outro:1"})
        self.assertEqual([a.peca for a in self.conferir()], ["27"])

    def test_a_graph_trocada_num_molde(self):
        mapa = {"metadata": {"name": "x-segredos"}, "data": {"molde": f"{cluster.VARIAVEL_DA_GRAPH}=x"}}
        self.assertEqual([a.peca for a in self.conferir(configmaps=[mapa])], ["27"])

    def test_o_facilitador_fora_da_sandbox(self):
        self.mudar("gwy").setdefault("env", []).append(
            {"name": cluster.VARIAVEL_DO_FACILITADOR, "value": "http://facilitador-falso:8080"})
        self.assertEqual([a.peca for a in self.conferir()], ["17"])
        self.mudar("gwy")["env"][-1]["value"] = f"https://{SANDBOX}"
        self.assertEqual(self.conferir(), [])

    def test_o_adaptador_desligado(self):
        self.mudar("gwy").setdefault("env", []).append({"name": cluster.VARIAVEL_DO_ADAPTADOR, "value": "false"})
        self.assertEqual([a.peca for a in self.conferir()], ["16"])

    def test_outra_imagem(self):
        self.mudar("agr")["image"] = "outra/agr:latest"
        self.assertEqual([a.onde for a in self.conferir()], ["agr"])

    def test_um_deployment_a_mais_e_um_a_menos(self):
        extra = copy.deepcopy(self.vivos[0])
        extra["metadata"]["name"] = "pagamentos-de-ensaio"
        achados = self.conferir([d for d in self.vivos if d["metadata"]["name"] != "agr"] + [extra])
        self.assertEqual(sorted(a.onde for a in achados), ["agr", "pagamentos-de-ensaio"])


def pod(servico: str, uid: str, reinicios: int = 0) -> dict:
    return {
        "metadata": {"uid": uid, "labels": {gerar.NOME: servico}, "ownerReferences": [{"kind": "ReplicaSet"}]},
        "status": {"containerStatuses": [{"restartCount": reinicios}]},
    }


class TestSaude(unittest.TestCase):
    def setUp(self):
        self.deps = vivos(cluster.esperado(RAIZ, imagens_falsas()))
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

    def test_um_por_pronto(self):
        deps = copy.deepcopy(self.deps)
        deps[0]["status"] = {"readyReplicas": 0}
        a = cluster.amostrar(deps, self.pods)
        self.assertEqual(cluster.resumo_da_saude(a, a, 10)["estado"], "vermelho")

    def test_menos_de_dez_minutos(self):
        a = cluster.amostrar(self.deps, self.pods)
        self.assertEqual(cluster.resumo_da_saude(a, a, 9.9)["estado"], "vermelho")

    def test_os_pods_dos_passos_nao_contam(self):
        passo = pod("passo-1", "j", 3)
        passo["metadata"]["ownerReferences"] = [{"kind": "Job"}]
        a = cluster.amostrar(self.deps, self.pods + [passo])
        self.assertEqual(cluster.resumo_da_saude(a, a, 10)["reinicios"], 0)


class ClusterFalso:
    """O `kubectl`, com o que a pilha teria. Recusa pedir um Secret."""

    def __init__(self, deployments: list[dict], ambiente: str = "staging") -> None:
        self.deployments = deployments
        self.ambiente = ambiente
        self.pedidos: list[tuple[str, ...]] = []

    def __call__(self, kubeconfig, contexto, espera):
        return self

    def exigir(self, *args: str, **_) -> str:
        self.pedidos.append(args)
        if "secret" in args or "secrets" in args:
            raise AssertionError("a medicao nunca pede um Secret")
        if args[:2] == ("get", "configmap") and aplicar.IDENTIDADE in args:
            return self.ambiente
        if args[:2] == ("get", "deployments"):
            return json.dumps({"items": self.deployments})
        if args[:2] == ("get", "configmaps"):
            return json.dumps({"items": []})
        if args[:2] == ("get", "pods"):
            return json.dumps({"items": [pod(d["metadata"]["name"], d["metadata"]["name"]) for d in self.deployments]})
        raise AssertionError(f"pedido inesperado: {args}")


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
        falso = ClusterFalso([], ambiente="prod")
        with self.assertRaises(cluster.Recusado):
            self.abrir(cluster_de=falso)

    def test_o_kubeconfig_da_maquina(self):
        with mock.patch.dict(os.environ, {"KUBECONFIG": str(self.kube)}), self.assertRaises(cluster.Recusado):
            self.abrir()


class TestCorridaInvalida(unittest.TestCase):
    """O teste requerido: a corrida invalida por uma peca emulada, provada."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.kube = base / "kubeconfig"
        self.kube.write_text("{}", encoding="utf-8")
        self.pasta = base / "campanha"
        self.imagens = imagens_falsas()
        deps = vivos(cluster.esperado(RAIZ, self.imagens))
        consumidor = next(d for d in deps if d["metadata"]["name"] == "worker-canal-consumidor")
        consumidor["spec"]["template"]["spec"]["containers"][0].setdefault("env", []).append(
            {"name": cluster.VARIAVEL_DA_GRAPH, "value": "http://graph-de-ensaio:1"})
        self.falso = ClusterFalso(deps)
        medido = copy.deepcopy(VERDE)
        medido["encomenda"]["referencias_sha256"] = [cli._resumo("REF")]
        self.lido = {
            "inicio": {"desde": "2026-12-02T13:00:00.000000Z", "tenant_id": "t", "stock": {}},
            "medir": medido,
        }

    def tearDown(self):
        self.tmp.cleanup()

    def correr(self, *argv, entrada=None):
        comuns = ["--ambiente", "staging", "--kubeconfig", str(self.kube), "--contexto", "c", "--pasta", str(self.pasta)]
        with mock.patch.object(cluster, "imagens_esperadas", lambda raiz, de: cluster.esperado(raiz, self.imagens)), \
             mock.patch.object(cluster, "ler_base", lambda raiz, c, conf, de, passo, *a: copy.deepcopy(self.lido[passo])), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KAMBA_ENV", None)
            os.environ.pop("KAMBA_AMBIENTE", None)
            return cli.main(["--root", str(RAIZ), argv[0], *comuns, *argv[1:]], cluster_de=self.falso, entrada=entrada)

    def test_a_peca_emulada_torna_a_campanha_invalida(self):
        self.assertEqual(self.correr("conferir"), 1)
        self.assertEqual(self.correr("inicio"), 1)
        self.assertEqual(self.correr("medir", "--referencia-stdin", entrada=io.StringIO("REF\n")), 1)
        registo = json.loads((self.pasta / "corrida-1.json").read_text(encoding="utf-8"))
        self.assertEqual(registo["veredicto"]["estado"], "invalido")
        self.assertIs(registo["referencia_vista_igual"], True)
        self.assertNotIn("referencias_sha256", registo["medido"]["encomenda"])
        saida = Path(self.tmp.name) / "campanha.json"
        self.assertEqual(cli.main(["--root", str(RAIZ), "exportar", "--pasta", str(self.pasta),
                                   "--saida", str(saida)]), 1)
        self.assertEqual(json.loads(saida.read_text(encoding="utf-8"))["campanha"]["estado"], "invalido")

    def test_sem_a_peca_emulada_a_mesma_corrida_e_verde(self):
        """O controlo: a mesma corrida, sem a variavel, da verde. Sem ele, o de cima nao prova nada."""
        for d in self.falso.deployments:
            for c in d["spec"]["template"]["spec"]["containers"]:
                c["env"] = [v for v in c.get("env", []) if v["name"] != cluster.VARIAVEL_DA_GRAPH]
        self.lido["inicio"]["stock"] = {"stg-cabo": {"quantidade": 20, "reservada": 0, "disponivel": 20},
                                        "stg-carregador": {"quantidade": 20, "reservada": 0, "disponivel": 20}}
        self.assertEqual(self.correr("conferir"), 0)
        self.assertEqual(self.correr("inicio"), 0)
        self.assertEqual(self.correr("medir", "--referencia-stdin", entrada=io.StringIO("REF\n")), 0)

    def test_a_pasta_dentro_do_repositorio_recusa(self):
        self.pasta = RAIZ / "campanha-de-ensaio"
        self.assertEqual(self.correr("conferir"), 2)
        self.assertFalse(self.pasta.exists())

    def test_medir_sem_inicio_recusa(self):
        self.assertEqual(self.correr("medir"), 2)


if __name__ == "__main__":
    unittest.main()
