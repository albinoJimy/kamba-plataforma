"""O deploy em `staging` e a reversao automatica (KAM-078), contra um cluster falso."""

from __future__ import annotations

import argparse
import contextlib
import datetime
import http.client
import io
import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from k3s_staging import aplicar, gerar
from release import cli, puxar, staging
from release.rolling import PRAZO_DE_REVERSAO_S

QUEBRADA = "registo/gwy@sha256:" + "b" * 64
BOA = "registo/gwy@sha256:" + "a" * 64
NOVA = "registo/gwy@sha256:" + "c" * 64

#: O G2 (KAM-351) corre em cada `aplicar` que acaba em 0, e lancaria o guiao com o `kubectl` a serio. Os
#: ensaios dele sao o `test_jornada` e o `test_o_staging_do_puxar_corre_o_g2`; aqui fica de fora.
_SEM_G2 = mock.patch.object(aplicar, "g2", return_value=0)


def setUpModule() -> None:
    _SEM_G2.start()


def tearDownModule() -> None:
    _SEM_G2.stop()


class Relogio:
    def __init__(self) -> None:
        self.agora = 1000.0

    def __call__(self) -> float:
        return self.agora


class Falso(staging.ClusterMedido):
    """O `kubectl`, sobre um dicionario. Cada revisao guarda a imagem; uma imagem `QUEBRADA` nunca fica pronta.

    O `rollout status` que falha gasta a `espera` inteira, como o de verdade; o que passa, 5 s.
    """

    def __init__(self, estado: dict, relogio: Relogio, **falhas: bool) -> None:
        super().__init__(Path("kubeconfig"), "ctx", 60)
        self.estado = estado
        self.relogio_falso = relogio
        self.falhas = falhas
        self.pedidos: list[tuple[str, ...]] = []
        self.sono = lambda s: setattr(relogio, "agora", relogio.agora + s)
        self.job: dict | None = None
        self.entradas: list[str] = []

    def correr(self, *args: str, entrada: str | None = None, tempo: float = 0):
        self.pedidos.append(args)
        deps, jobs = self.estado["deployments"], self.estado["cronjobs"]
        if args[:2] == ("get", "deployments"):
            itens = []
            for n, d in deps.items():
                imagem = d["revs"][d["rev"]]
                itens.append({
                    "metadata": {"name": n, "annotations": {"deployment.kubernetes.io/revision": str(d["anotada"])}},
                    "spec": {"replicas": 2, "template": {"image": imagem}},
                    "status": {"readyReplicas": 0 if imagem == QUEBRADA else 2, "updatedReplicas": 2},
                })
            return self._ok(json.dumps({"items": itens}))
        if args[:2] == ("get", "deployment"):
            # O `alinhar_sondas` (KAM-423): aqui as sondas nunca mudam de tipo.
            return self._ok("")
        if args[:2] == ("get", "configmap"):
            if self.falhas.get("fotografia"):
                return subprocess.CompletedProcess(args, 1, "", "erro")
            if self.falhas.get("leitura") and any(p[0] == "rollout" for p in self.pedidos):
                return subprocess.CompletedProcess(args, 1, "", "erro")
            mapas = self.estado.get("mapas", {})
            achados = [
                {"metadata": {"name": n, "labels": {"de": n}}, "data": mapas[n]}
                for n in args[2:args.index("--ignore-not-found")] if n in mapas
            ]
            # Como o de verdade: nada, o objecto, ou a lista.
            return self._ok("" if not achados else json.dumps(achados[0] if len(achados) == 1 else {"items": achados}))
        if args[:2] == ("get", "cronjobs"):
            return self._ok(json.dumps({"items": [
                {"metadata": {"name": n}, "spec": {"jobTemplate": m, "schedule": "0 3 * * *",
                                                   "suspend": n not in self.estado.get("ligados", ())}}
                for n, m in jobs.items()
            ]}))
        if args[:2] == ("get", "job"):
            self.relogio_falso.agora += 30
            if self.falhas.get("prepull_nunca"):
                return self._ok(json.dumps({"status": {"active": 1}}))
            if self.falhas.get("prepull_prazo"):
                # O `DeadlineExceeded` com o `status.failed` ainda a 0: so a condicao o diz.
                return self._ok(json.dumps({"status": {"conditions": [{"type": "Failed", "status": "True"}]}}))
            return self._ok(json.dumps({"status": {"failed": 1} if self.falhas.get("prepull_falha") else {"succeeded": 1}}))
        if args[:2] == ("delete", "job"):
            self.job = None
            return self._ok("")
        if args[0] == "apply":
            self.entradas.append(entrada)
            if self.falhas.get("mapas") and "antigas" in entrada:
                return subprocess.CompletedProcess(args, 1, "", "erro")
            for o in json.loads(entrada)["items"]:
                if o["kind"] == "Job":
                    self.job = o
                if o["kind"] == "Deployment":
                    self._nova_revisao(o["metadata"]["name"], o["image"])
                if o["kind"] == "ConfigMap":
                    self.estado.setdefault("mapas", {})[o["metadata"]["name"]] = o["data"]
                if o["kind"] == "CronJob" and o.get("ligar"):
                    self.estado.setdefault("ligados", []).append(o["metadata"]["name"])
                elif o["kind"] == "CronJob":
                    jobs[o["metadata"]["name"]] = o["jobTemplate"]
            return self._ok("")
        if args[:2] == ("rollout", "undo"):
            self.relogio_falso.agora += 20
            if self.falhas.get("undo"):
                return subprocess.CompletedProcess(args, 1, "", "erro")
            nome = args[2].split("/")[1]
            alvo = int(args[3].split("=")[1])
            self._nova_revisao(nome, QUEBRADA if self.falhas.get("reposta_quebrada") else deps[nome]["revs"][alvo])
            return self._ok("")
        if args[:2] == ("rollout", "status"):
            d = deps[args[2].split("/")[1]]
            nome = args[2].split("/")[1]
            molde, linha, imagem = self.estado.get("exige", {}).get(nome, (None, None, None))
            # O Pod de `imagem` nao arranca se o molde pedir a `linha`: o Deployment dele nao monta esse valor.
            sem_valor = d["revs"][d["rev"]] == imagem and linha in self.estado["mapas"][molde]["segredos.env"]
            if d["revs"][d["rev"]] == QUEBRADA or sem_valor:
                self.relogio_falso.agora += self.espera
                return subprocess.CompletedProcess(args, 1, "", "x")
            self.relogio_falso.agora += 5
            return self._ok("")
        if args[:2] == ("patch", "cronjob"):
            if self.falhas.get("patch"):
                return subprocess.CompletedProcess(args, 1, "", "erro")
            assert args[args.index("--type") + 1] == "json"
            for troca in json.loads(args[args.index("-p") + 1]):
                assert troca["op"] == "add"
                if troca["path"] == "/spec/suspend" and troca["value"]:
                    self.estado["ligados"].remove(args[2])
                elif troca["path"] == "/spec/jobTemplate":
                    jobs[args[2]] = troca["value"]
            return self._ok("")
        if args[:2] == ("delete", "cronjob"):
            jobs.pop(args[2], None)
            return self._ok("")
        raise AssertionError(f"pedido inesperado: {args}")

    def _nova_revisao(self, nome: str, imagem: str) -> None:
        d = self.estado["deployments"].setdefault(nome, {"rev": 0, "anotada": 0, "revs": {}})
        if d["revs"].get(d["rev"]) == imagem:
            return
        d["rev"] = max(d["revs"], default=0) + 1
        d["revs"][d["rev"]] = imagem
        if not self.falhas.get("anotacao_atrasada"):
            d["anotada"] = d["rev"]

    @staticmethod
    def _ok(saida: str) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 0, saida, "")


def estado_inicial() -> dict:
    return {
        "deployments": {"gwy": {"rev": 3, "anotada": 3, "revs": {2: "registo/gwy@sha256:" + "d" * 64, 3: BOA}},
                        "agr": {"rev": 4, "anotada": 4, "revs": {4: "registo/agr@sha256:" + "e" * 64}},
                        "postgres": {"rev": 1, "anotada": 1, "revs": {1: "pg@sha256:" + "f" * 64}}},
        "cronjobs": {"prazo-do-dono": {"spec": {"template": {"image": "antiga"}}}},
    }


def aplicar_falso(objectos: list[dict], escreve: bool = True, levanta: Exception | None = None,
                  imagens: tuple[str, ...] = ()):
    """O `aplicar.correr`: o estado primeiro (como o de verdade), depois os servicos, e se ficaram prontos."""

    def correr(raiz: Path, opcoes: argparse.Namespace, cluster_de) -> int:
        cluster = cluster_de(opcoes.kubeconfig, opcoes.contexto, opcoes.espera)
        cluster.imagens_da_release = imagens
        if not escreve:
            return 1
        cluster.aplicar([deployment("postgres", "pg@sha256:" + "f" * 64)])
        # Os passos da base vem entre o estado e os servicos, e nao contam para o tempo da release no ar.
        cluster.relogio_falso.agora += 500
        cluster.aplicar(objectos)
        if levanta is not None:
            raise levanta
        try:
            cluster.prontos([o["metadata"]["name"] for o in objectos if o["kind"] == "Deployment"])
        except staging.aplicar.Falhou:
            return 1
        return 0

    return correr


def mapa(nome: str, dados: dict[str, str]) -> dict:
    return {"kind": "ConfigMap", "metadata": {"name": nome}, "data": dados}


def deployment(nome: str, imagem: str) -> dict:
    return {"kind": "Deployment", "metadata": {"name": nome}, "image": imagem}


class Ensaio(unittest.TestCase):
    def implantar(self, objectos: list[dict], *, escreve: bool = True, sonda=None, levanta=None, correr=None,
                  estado: dict | None = None, imagens: tuple[str, ...] = (), **falhas: bool):
        self.relogio = Relogio()
        self.estado = estado or estado_inicial()
        self.clusters: list[Falso] = []

        def de(*_args) -> Falso:
            c = Falso(self.estado, self.relogio, **falhas)
            self.clusters.append(c)
            return c

        opcoes = argparse.Namespace(kubeconfig=Path("k"), contexto="ctx", espera=60, sonda=sonda)
        with contextlib.redirect_stdout(io.StringIO()):
            return staging.implantar(
                Path("."), opcoes, correr or aplicar_falso(objectos, escreve, levanta, imagens), de, self.relogio
            )

    def escritas(self) -> list[tuple[str, ...]]:
        return [p for p in self.clusters[0].pedidos
                if p[0] in ("apply", "patch", "delete") or p[:2] == ("rollout", "undo")]

    def imagem(self, nome: str) -> str:
        d = self.estado["deployments"][nome]
        return d["revs"][d["rev"]]


class TestDeploy(Ensaio):
    def test_release_valida_fica_implantada_sem_reverter(self):
        desfecho = self.implantar([deployment("gwy", NOVA)])
        self.assertEqual(desfecho.estado, "implantado", desfecho.registo)
        self.assertIn("consola do servidor", desfecho.registo[-1])
        self.assertIsNone(desfecho.segundos_de_reversao)
        self.assertFalse([p for p in self.escritas() if p[0] != "apply"])
        self.assertEqual(self.imagem("gwy"), NOVA)

    def test_release_invalida_e_revertida_sem_intervencao_para_a_revisao_de_antes(self):
        desfecho = self.implantar([deployment("gwy", QUEBRADA)])
        self.assertEqual(desfecho.estado, "revertido", desfecho.registo)
        # A revisao de antes era a 3 (`BOA`), e nao a 2, que e o «anterior» de uma revisao a contar para tras.
        self.assertIn(("rollout", "undo", "deployment/gwy", "--to-revision=3"), self.clusters[0].pedidos)
        self.assertEqual(self.imagem("gwy"), BOA)
        # O agr nao mudou, e nao se lhe toca.
        self.assertFalse([p for p in self.clusters[0].pedidos if "deployment/agr" in p])

    def test_a_reversao_mede_o_tempo_desde_a_escrita_dos_servicos(self):
        desfecho = self.implantar([deployment("gwy", QUEBRADA)])
        # 60 s da espera que falhou, 20 s do undo, 5 s da espera que passou; nao os 500 da base.
        self.assertEqual(desfecho.segundos_de_reversao, 85.0)
        self.assertTrue(desfecho.dentro_do_prazo)

    def test_o_tecto_e_inclusivo(self):
        self.assertTrue(staging.Desfecho("revertido", [], PRAZO_DE_REVERSAO_S).dentro_do_prazo)
        desfecho = staging.Desfecho("revertido", [], PRAZO_DE_REVERSAO_S + 0.001)
        self.assertFalse(desfecho.dentro_do_prazo)
        self.assertFalse(json.loads(desfecho.como_json())["dentro_do_prazo"])

    def test_a_espera_por_omissao_cabe_no_tecto(self):
        analisador = argparse.ArgumentParser()
        staging.argumentos(analisador)
        espera = analisador.parse_args(["--ambiente", "staging", "--kubeconfig", "k", "--contexto", "c"]).espera
        self.assertEqual(espera, staging.ESPERA_S)
        # So para Deployments de uma replica: com duas, a espera dobra e o tecto pode passar (KAM-424), e o `litellm` tem tres (KAM-567).
        self.assertLessEqual(2 * espera, PRAZO_DE_REVERSAO_S)

    def test_aceita_a_opcao_do_job_que_puxa(self):
        # KAM-328: o `release staging` chama o `aplicar.argumentos`, e a opcao chega ao `aplicar`.
        analisador = argparse.ArgumentParser()
        staging.argumentos(analisador)
        base = ["--ambiente", "staging", "--kubeconfig", "k", "--contexto", "c"]
        self.assertTrue(analisador.parse_args([*base, "--sem-objectos-do-cluster"]).sem_objectos_do_cluster)
        self.assertFalse(analisador.parse_args(base).sem_objectos_do_cluster)

    def test_anotacao_atrasada_nao_esconde_o_que_mudou(self):
        # O controlador ainda nao escreveu a revisao nova: compara-se o modelo, e reverte-se na mesma.
        desfecho = self.implantar([deployment("gwy", QUEBRADA)], anotacao_atrasada=True)
        self.assertIn("repor deployment/gwy na revisao 3", desfecho.registo)

    def test_undo_que_falha_e_reversao_falhou(self):
        desfecho = self.implantar([deployment("gwy", QUEBRADA)], undo=True)
        self.assertEqual(desfecho.estado, "reversao_falhou")
        self.assertIn("reposicao-falhou deployment/gwy", desfecho.registo)

    def test_reposto_e_nao_pronto_e_reversao_falhou(self):
        desfecho = self.implantar([deployment("gwy", QUEBRADA)], reposta_quebrada=True)
        self.assertEqual(desfecho.estado, "reversao_falhou")
        self.assertTrue(any(linha.startswith("reposto e nao pronto") for linha in desfecho.registo))

    def test_deployment_novo_nao_tem_para_onde_voltar(self):
        desfecho = self.implantar([deployment("gwy", QUEBRADA), deployment("novo", QUEBRADA)])
        self.assertEqual(desfecho.estado, "reversao_falhou")
        self.assertIn("sem-anterior deployment/novo", desfecho.registo)

    def test_cronjob_que_mudou_volta_ao_modelo_de_antes_inteiro(self):
        novo = {"kind": "CronJob", "metadata": {"name": "prazo-do-dono"}, "jobTemplate": {"spec": {"x": 1}}}
        desfecho = self.implantar([deployment("gwy", QUEBRADA), novo])
        self.assertEqual(desfecho.estado, "revertido", desfecho.registo)
        self.assertEqual(self.estado["cronjobs"]["prazo-do-dono"], {"spec": {"template": {"image": "antiga"}}})

    def test_cronjob_que_falha_a_repor_e_reversao_falhou(self):
        novo = {"kind": "CronJob", "metadata": {"name": "prazo-do-dono"}, "jobTemplate": {"spec": {"x": 1}}}
        desfecho = self.implantar([deployment("gwy", QUEBRADA), novo], patch=True)
        self.assertEqual(desfecho.estado, "reversao_falhou")
        self.assertIn("reposicao-falhou cronjob/prazo-do-dono", desfecho.registo)

    def test_um_cronjob_que_a_release_liga_volta_a_parar(self):
        # A `retencao-e-purga` esta parada em producao: ligada por uma release que falhou, apagava as 03:00 (KAM-574).
        desfecho = self.implantar([deployment("gwy", QUEBRADA), {"kind": "CronJob", "metadata": {"name": "prazo-do-dono"}, "ligar": True}])
        self.assertEqual(desfecho.estado, "revertido", desfecho.registo)
        self.assertEqual(self.estado["ligados"], [])

    def test_cronjob_novo_sai_na_reversao(self):
        novo = {"kind": "CronJob", "metadata": {"name": "novo"}, "jobTemplate": {"spec": {}}}
        desfecho = self.implantar([deployment("gwy", QUEBRADA), novo])
        self.assertEqual(desfecho.estado, "revertido", desfecho.registo)
        self.assertNotIn("novo", self.estado["cronjobs"])

    def test_aplicar_que_para_antes_de_escrever_nao_reverte_nada(self):
        desfecho = self.implantar([deployment("gwy", NOVA)], escreve=False)
        self.assertEqual(desfecho.estado, "falhou_antes_dos_servicos")
        self.assertEqual(self.escritas(), [])

    def test_excepcao_depois_de_escrever_reverte(self):
        desfecho = self.implantar([deployment("gwy", QUEBRADA)], levanta=KeyError("x"))
        self.assertEqual(desfecho.estado, "revertido", desfecho.registo)
        self.assertEqual(self.imagem("gwy"), BOA)

    def test_excepcao_na_reversao_e_reversao_falhou(self):
        with mock.patch.object(staging, "reverter", side_effect=staging.aplicar.Falhou("kubectl get saiu com 1")):
            desfecho = self.implantar([deployment("gwy", QUEBRADA)])
        self.assertEqual(desfecho.estado, "reversao_falhou")

    ROTAS = "proxy-tls-ficheiros"

    def com_rotas(self, dados: str, gwy: str = QUEBRADA, **falhas: bool):
        estado = estado_inicial() | {"mapas": {self.ROTAS: {"0-Caddyfile": "antigas"}}}
        return self.implantar([mapa(self.ROTAS, {"0-Caddyfile": dados}), deployment("gwy", gwy)], estado=estado, **falhas)

    def test_a_reversao_repoe_as_rotas_da_entrada_antes_dos_servicos(self):
        """KAM-490: a entrada antiga fica de pe; com o ficheiro errado no cluster, caia no reinicio seguinte."""
        desfecho = self.com_rotas("erradas")
        self.assertEqual(desfecho.estado, "revertido", desfecho.registo)
        self.assertEqual(self.estado["mapas"], {self.ROTAS: {"0-Caddyfile": "antigas"}})
        self.assertEqual([p[0] for p in self.escritas()][-2:], ["apply", "rollout"])

    def test_mapas_iguais_nao_se_escrevem_e_os_de_uma_release_boa_ficam(self):
        desfecho = self.com_rotas("antigas")
        self.assertFalse([x for x in desfecho.registo if self.ROTAS in x])
        self.assertEqual(self.com_rotas("novas", NOVA).estado, "implantado")
        self.assertEqual(self.estado["mapas"], {self.ROTAS: {"0-Caddyfile": "novas"}})

    def test_mapas_que_nao_se_repoem_nao_sao_uma_reversao(self):
        self.assertEqual(self.com_rotas("erradas", mapas=True).estado, "reversao_falhou")
        # Os servicos nem mudaram: mesmo assim nao se cala.
        self.assertEqual(self.com_rotas("erradas", BOA, mapas=True, levanta=RuntimeError("x")).estado, "reversao_falhou")

    def test_mapas_que_nao_se_leem_na_reversao_repoem_se_todos(self):
        desfecho = self.com_rotas("erradas", leitura=True)
        self.assertEqual(desfecho.estado, "revertido", desfecho.registo)
        self.assertEqual(self.estado["mapas"], {self.ROTAS: {"0-Caddyfile": "antigas"}})
        self.assertEqual(self.imagem("gwy"), BOA)

    def test_um_mapa_que_nao_se_fotografa_nao_se_escreve(self):
        with self.assertRaises(staging.aplicar.Falhou):
            cluster = Falso(estado_inicial(), Relogio(), fotografia=True)
            cluster.aplicar([mapa(self.ROTAS, {"0-Caddyfile": "erradas"})])
        self.assertNotIn("apply", [p[0] for p in cluster.pedidos])

    def com_molde(self, *, servico: str = QUEBRADA):
        """KAM-560: a 2026-12-28 o molde novo pedia um nome que o Deployment de antes nao monta."""
        estado = estado_inicial() | {
            "mapas": {"gwy-segredos": {"segredos.env": 'A="${A:?}"'}, "agr-segredos": {"segredos.env": "igual"}},
            "exige": {"gwy": ("gwy-segredos", 'B="${B:?}"', BOA)},
        }
        return self.implantar([
            mapa("gwy-segredos", {"segredos.env": 'A="${A:?}"\nB="${B:?}"'}), mapa("agr-segredos", {"segredos.env": "igual"}),
            mapa("novo-segredos", {"segredos.env": "novo"}), deployment("gwy", servico),
        ], estado=estado)

    def test_um_nome_obrigatorio_novo_no_molde_nao_deixa_o_servico_de_antes_em_baixo(self):
        desfecho = self.com_molde()
        self.assertEqual(desfecho.estado, "revertido", desfecho.registo)
        self.assertEqual(self.estado["mapas"]["gwy-segredos"], {"segredos.env": 'A="${A:?}"'})
        # So o que mudou, com as etiquetas dele; o que a release trouxe fica, e ninguem o monta.
        (reposto,) = json.loads(self.clusters[0].entradas[-1])["items"]
        self.assertEqual((reposto["metadata"]["name"], reposto["metadata"]["labels"]), ("gwy-segredos", {"de": "gwy-segredos"}))
        self.assertIn("novo-segredos", self.estado["mapas"])

    def test_a_fotografia_de_um_mapa_e_a_de_antes_da_primeira_escrita_dele(self):
        def correr(raiz, opcoes, cluster_de):
            cluster = cluster_de(opcoes.kubeconfig, opcoes.contexto, opcoes.espera)
            for dados in ("primeira", "segunda"):
                cluster.aplicar([mapa(self.ROTAS, {"0-Caddyfile": dados})])
            return 1

        self.implantar([], correr=correr, estado=estado_inicial() | {"mapas": {self.ROTAS: {"0-Caddyfile": "antigas"}}})
        self.assertEqual(self.estado["mapas"], {self.ROTAS: {"0-Caddyfile": "antigas"}})

    def test_o_molde_de_um_passo_e_a_marca_da_base_nao_se_repoem(self):
        """A marca reposta deixava arrancar Pods sobre uma base por preparar."""
        self.assertEqual(staging.a_repor([mapa("passo-1-segredos", {}), {"kind": "Job", "metadata": {"name": "passo-1"}}]), [])
        self.assertEqual(staging.a_repor([mapa(gerar.MARCA, {}), mapa("lancador", {})]), ["lancador"])

    def test_verificacao_pos_deploy_com_um_por_pronto_reverte(self):
        def correr(raiz, opcoes, cluster_de):
            # O aplicar diz 0, mas o gwy ficou na imagem que nao fica pronta.
            cluster = cluster_de(opcoes.kubeconfig, opcoes.contexto, opcoes.espera)
            cluster.aplicar([deployment("gwy", QUEBRADA)])
            return 0

        desfecho = self.implantar([], correr=correr)
        self.assertEqual(desfecho.estado, "revertido", desfecho.registo)
        self.assertIn("nao pronto depois do deploy: deployment/gwy", desfecho.registo)

    def test_verificacao_pos_deploy_exige_as_replicas_actualizadas(self):
        registo: list[str] = []
        cluster = mock.Mock()
        cluster.exigir.return_value = json.dumps({"items": [{
            "metadata": {"name": "gwy"}, "spec": {"replicas": 2},
            "status": {"readyReplicas": 2, "updatedReplicas": 1},
        }]})
        self.assertFalse(staging.verificar(cluster, None, registo))

    def test_sonda_externa_que_falha_reverte(self):
        # Porta 9 (discard) em 127.0.0.1: ninguem a serve, e a sonda nao e 200.
        desfecho = self.implantar([deployment("gwy", NOVA)], sonda="http://127.0.0.1:9/healthz")
        self.assertEqual(desfecho.estado, "revertido", desfecho.registo)
        self.assertTrue(any(linha.startswith("sonda externa:") for linha in desfecho.registo))

    def test_a_fotografia_e_a_de_antes_da_primeira_escrita_e_so_dela(self):
        # O falso escreve o postgres e depois os servicos: a fotografia e a de antes do postgres.
        self.implantar([deployment("gwy", NOVA)])
        pedidos = self.clusters[0].pedidos
        primeira_escrita = next(i for i, p in enumerate(pedidos) if p[0] == "apply")
        self.assertIn(("get", "deployments", "-o", "json"), pedidos[:primeira_escrita])
        self.assertEqual(sum(p == ("get", "cronjobs", "-o", "json") for p in pedidos), 1)

    def test_o_estado_nao_conta_para_a_release_no_ar(self):
        self.implantar([deployment("gwy", NOVA)])
        # O postgres escreveu-se aos 1000 s; os servicos, depois dos 500 da base.
        self.assertEqual(self.clusters[0].no_ar, 1500.0)

    def test_a_release_no_ar_e_a_primeira_escrita_dos_servicos_e_nao_a_ultima(self):
        # O `aplicar` escreve ainda os `CronJob` depois dos servicos prontos: nao mexe no relogio da release.
        relogio = Relogio()
        cluster = Falso(estado_inicial(), relogio)
        cluster.relogio = relogio
        with contextlib.redirect_stdout(io.StringIO()):
            cluster.aplicar([deployment("gwy", NOVA)])
            relogio.agora += 100
            cluster.aplicar([deployment("agr", NOVA)])
        self.assertEqual(cluster.no_ar, 1000.0)


class TestPrepull(Ensaio):
    """KAM-422: as imagens novas chegam ao no antes da primeira escrita, e o Job sai sempre."""

    IMAGENS = (NOVA, "registo/agr@sha256:" + "9" * 64)

    def test_o_job_vem_antes_da_primeira_escrita_e_da_fotografia(self):
        desfecho = self.implantar([deployment("gwy", NOVA)], imagens=self.IMAGENS)
        self.assertEqual(desfecho.estado, "implantado", desfecho.registo)
        pedidos = self.clusters[0].pedidos
        aplicados = [i for i, p in enumerate(pedidos) if p[0] == "apply"]
        fotografia = pedidos.index(("get", "deployments", "-o", "json"))
        sucesso = pedidos.index(("get", "job", staging.TRABALHO_DO_PREPULL, "-o", "json"))
        # O primeiro `apply` e so o Job; a primeira escrita da release (o segundo) vem depois do sucesso e da fotografia.
        self.assertEqual(json.loads(self.clusters[0].entradas[0])["items"][0]["kind"], "Job")
        self.assertLess(sucesso, fotografia)
        self.assertLess(fotografia, aplicados[1])
        self.assertIsNone(self.clusters[0].job, "o Job tem de sair no fim")
        self.assertIn("pre-pull: 2 imagens em 30 s", desfecho.registo)

    def test_o_job_leva_as_imagens_e_as_regras(self):
        job = staging.trabalho_de_prepull(self.IMAGENS)
        spec = job["spec"]["template"]["spec"]
        self.assertEqual([c["image"] for c in spec["containers"]], list(self.IMAGENS))
        self.assertEqual(job["spec"]["activeDeadlineSeconds"], staging.PRAZO_DO_PREPULL_S)
        self.assertEqual(job["spec"]["backoffLimit"], 0)
        self.assertEqual(spec["restartPolicy"], "Never")
        self.assertFalse(spec["automountServiceAccountToken"])
        for c in spec["containers"]:
            self.assertEqual(c["command"], ["/bin/sh", "-c", "exit 0"])
            self.assertEqual(c["resources"]["limits"], {"cpu": "100m", "memory": "64Mi"})
            self.assertTrue(c["securityContext"]["readOnlyRootFilesystem"])

    def test_um_job_que_falha_nao_deixa_escrever_nada(self):
        desfecho = self.implantar([deployment("gwy", NOVA)], imagens=self.IMAGENS, prepull_falha=True)
        self.assertEqual(desfecho.estado, "prepull_falhou", desfecho.registo)
        self.assertEqual(self.imagem("gwy"), BOA)
        self.assertFalse([p for p in self.clusters[0].pedidos if p[:2] == ("rollout", "undo")])
        self.assertIsNone(self.clusters[0].job)
        self.assertIsNone(desfecho.segundos_de_reversao)

    def test_um_job_que_nao_acaba_para_no_tecto(self):
        desfecho = self.implantar([deployment("gwy", NOVA)], imagens=self.IMAGENS, prepull_nunca=True)
        self.assertEqual(desfecho.estado, "prepull_falhou", desfecho.registo)
        self.assertIn(f"nao acabou em {staging.PRAZO_DO_PREPULL_S} s", " ".join(desfecho.registo))
        self.assertEqual(self.imagem("gwy"), BOA)
        self.assertIsNone(self.clusters[0].job)

    def test_o_prazo_do_kubernetes_tambem_conta_como_falha(self):
        desfecho = self.implantar([deployment("gwy", NOVA)], imagens=self.IMAGENS, prepull_prazo=True)
        self.assertEqual(desfecho.estado, "prepull_falhou", desfecho.registo)
        self.assertIn("o Job do pre-pull falhou", " ".join(desfecho.registo))

    def test_sem_imagens_nao_ha_job(self):
        desfecho = self.implantar([deployment("gwy", NOVA)])
        self.assertEqual(desfecho.estado, "implantado")
        self.assertFalse([p for p in self.clusters[0].pedidos if "job" in p])

    def test_o_puxar_conhece_o_desfecho(self):
        from release import puxar
        self.assertIn("prepull_falhou", puxar.ESTADOS_DO_STAGING)


class TestCli(unittest.TestCase):
    def test_recusa_fora_de_staging_com_2_sem_falar_com_o_cluster(self):
        with contextlib.redirect_stderr(io.StringIO()):
            codigo = cli.main(["staging", "--ambiente", "prod", "--kubeconfig", "nao-existe", "--contexto", "c"])
        self.assertEqual(codigo, 2)

    def test_so_implantado_sai_com_0(self):
        argumentos = ["staging", "--ambiente", "staging", "--kubeconfig", "k", "--contexto", "c"]
        for estado, esperado in (("implantado", 0), ("revertido", 1), ("reversao_falhou", 1),
                                 ("falhou_antes_dos_servicos", 1)):
            with self.subTest(estado=estado), mock.patch.object(
                staging, "implantar", return_value=staging.Desfecho(estado, [])
            ), mock.patch.object(puxar, "alertar") as alertar, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(argumentos), esperado)
                # KAM-562: so uma instalacao boa fecha o alerta.
                self.assertEqual(alertar.call_count, estado == "implantado")

    def implantado(self, **alertar) -> tuple[int, list[str], mock.Mock]:
        saida = io.StringIO()
        with mock.patch.object(staging, "implantar", return_value=staging.Desfecho("implantado", [])), \
                mock.patch.object(puxar, "alertar", **alertar) as pedido, contextlib.redirect_stdout(saida):
            codigo = cli.main(["staging", "--ambiente", "staging", "--kubeconfig", "k", "--contexto", "c"])
        return codigo, saida.getvalue().splitlines(), pedido

    def test_uma_instalacao_boa_fecha_o_alerta_que_a_anterior_acendeu(self):
        """KAM-562: a 2026-12-28 o alerta ficou aceso horas depois de a release seguinte ficar bem."""
        _, linhas, pedido = self.implantado()
        ((url, corpo), _) = pedido.call_args
        agora = datetime.datetime.now(datetime.timezone.utc)
        (aceso,) = json.loads(puxar.alerta("d", "c", agora, "x"))
        (fechado,) = json.loads(corpo)
        self.assertEqual(url, puxar.ALERTMANAGER)
        self.assertEqual(fechado["labels"], aceso["labels"])
        # Escritas a mao: a versao instalada do `puxar` acende com estas, e nao com as da release.
        self.assertEqual(fechado["labels"], {
            "alertname": "reversao_falhou", "severity": "P1", "componente": "release", "ambiente": "staging",
        })
        inicio, fim = (datetime.datetime.fromisoformat(fechado[c]) for c in ("startsAt", "endsAt"))
        self.assertLess(inicio, fim)
        self.assertLessEqual(fim, agora)
        self.assertEqual(json.loads(linhas[-1])["estado"], "implantado")

    def test_um_alertmanager_que_nao_responde_nao_falha_a_instalacao(self):
        for erro in (OSError("recusada"), TimeoutError(), http.client.BadStatusLine("x")):
            with self.subTest(type(erro).__name__):
                codigo, linhas, _ = self.implantado(side_effect=erro)
                self.assertEqual(codigo, 0)
                # A ultima linha e a que o `puxar` le.
                self.assertEqual(json.loads(linhas[-1])["estado"], "implantado")
                self.assertTrue(any("nao se fechou" in linha for linha in linhas))


if __name__ == "__main__":
    unittest.main()
